#!/usr/bin/env python3
"""Validate secret-free guest media settings and render systemd units."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlparse

FIELDS = {
    "config_version", "admin_user", "model_name", "model_profile_name",
    "model_base_url", "guest_model_port", "model_vsock_port", "guest_ui_port",
    "guest_proxy_port", "ui_vsock_port", "guest_url", "postgres_version",
    "postgres_cluster", "agent_key", "agent_name",
}
PORT_FIELDS = ("guest_model_port", "model_vsock_port", "guest_ui_port", "guest_proxy_port", "ui_vsock_port")


def load_config(path: str | Path) -> dict:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict) or set(config) != FIELDS:
        raise ValueError("guest config has missing or unknown fields")
    if type(config["config_version"]) is not int or config["config_version"] != 1:
        raise ValueError("unsupported guest config version")
    admin = config["admin_user"]
    if not isinstance(admin, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", admin) or admin in {"root", "postgres", "artex"}:
        raise ValueError("admin_user must be a non-system Linux account name")
    for key in PORT_FIELDS:
        port = config[key]
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError(f"{key} must be a non-privileged TCP/VSOCK port")
    if len({config[key] for key in ("guest_model_port", "guest_ui_port", "guest_proxy_port")}) != 3:
        raise ValueError("guest TCP ports must differ")
    if config["model_vsock_port"] == config["ui_vsock_port"]:
        raise ValueError("model and UI VSOCK ports must differ")
    for key, pattern, limit in (
        ("model_name", r"[A-Za-z0-9][A-Za-z0-9._:/-]*", 128),
        ("agent_key", r"[a-z][a-z0-9_]*", 64),
        ("postgres_cluster", r"[a-zA-Z0-9_]+", 32),
    ):
        value = config[key]
        if not isinstance(value, str) or len(value) > limit or not re.fullmatch(pattern, value):
            raise ValueError(f"invalid {key}")
    for key in ("model_profile_name", "agent_name"):
        value = config[key]
        if not isinstance(value, str) or not 1 <= len(value) <= 100 or any(ord(c) < 32 for c in value):
            raise ValueError(f"invalid {key}")
    version = config["postgres_version"]
    if not isinstance(version, str) or (version != "auto" and not re.fullmatch(r"[0-9]{1,3}", version)):
        raise ValueError("postgres_version must be auto or a numeric version")
    model_value = config["model_base_url"]
    if (not isinstance(model_value, str)
            or model_value != f"http://127.0.0.1:{config['guest_model_port']}/v1"):
        raise ValueError("model_base_url must target the guest relay at http://127.0.0.1:<guest_model_port>/v1")
    guest_value = config["guest_url"]
    if not isinstance(guest_value, str) or not re.fullmatch(r"[\x21-\x7e]+", guest_value):
        raise ValueError("guest_url must contain printable URL characters")
    guest_url = urlparse(guest_value)
    if (guest_url.scheme != "http" or guest_url.hostname not in {"localhost", "127.0.0.1"}
            or not guest_url.port or guest_url.path not in {"", "/"}
            or guest_url.username or guest_url.password or guest_url.query or guest_url.fragment):
        raise ValueError("guest_url must be an unauthenticated localhost URL")
    return config


def render_units(config: dict, pg_version: str) -> dict[str, str]:
    if not re.fullmatch(r"[0-9]{1,3}", pg_version):
        raise ValueError("PostgreSQL cluster version must be numeric")
    cluster_unit = f"postgresql@{pg_version}-{config['postgres_cluster']}.service"
    admin = config["admin_user"]
    model_port = config["guest_model_port"]
    return {
        "artex.service": f"""[Unit]
Description=ARTEX inside a VM workspace
Requires={cluster_unit} artex-pam.service
After={cluster_unit} artex-pam.service
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=simple
User={admin}
WorkingDirectory=/opt/artex
Environment=ARTEX_CONFIG=/opt/artex/config.json
Environment=ARTEX_JWT_KEY_DIR=/opt/artex/keys
Environment=ARTEX_SANDBOX=off
Environment=ARTEX_ALLOW_UNISOLATED=1
Environment=ARTEX_GUEST_FULL_VM_TOOLS=1
Environment=ARTEX_DEFAULT_CHAT_AGENT={config['agent_key']}
Environment=ARTEX_PAM_ADMIN_USER={admin}
Environment=ARTEX_PAM_SOCKET=/run/artex-pam/auth.sock
Environment=ARTEX_LLM_PROVIDER=openai
Environment=ARTEX_LLM_MODEL={config['model_name']}
Environment=ARTEX_LLM_BASE_URL={config['model_base_url']}
Environment=ARTEX_LLM_API_KEY=guest-relay-placeholder
Environment=ARTEX_LLM_PRIVATE_ENDPOINTS=127.0.0.1:{model_port}
ExecStart=/opt/artex/artex -addr 127.0.0.1:{config['guest_ui_port']} -proxy 127.0.0.1:{config['guest_proxy_port']}
Restart=on-failure
RestartSec=5s
TimeoutStopSec=30s
KillSignal=SIGTERM
KillMode=control-group
UMask=0077
StandardOutput=journal
StandardError=journal
SyslogIdentifier=artex

[Install]
WantedBy=multi-user.target
""",
        "artex-guest-model-relay.service": f"""[Unit]
Description=ARTEX guest loopback model relay over VSOCK

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/libexec/artex-vm-relay.py guest-model --tcp-port {model_port} --vsock-port {config['model_vsock_port']}
Restart=on-failure
RestartSec=2
DynamicUser=yes
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
""",
        "artex-guest-ui-vsock.service": f"""[Unit]
Description=ARTEX guest UI relay over VSOCK

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/libexec/artex-vm-relay.py guest-ui --guest-ui-port {config['guest_ui_port']} --vsock-port {config['ui_vsock_port']}
Restart=on-failure
RestartSec=2
DynamicUser=yes
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
""",
    }


def install_units(config: dict, pg_version: str, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in render_units(config, pg_version).items():
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix=f".{name}.", dir=directory, delete=False) as out:
            temp = Path(out.name)
            out.write(content)
        try:
            os.chmod(temp, 0o644)
            os.replace(temp, directory / name)
        finally:
            temp.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "get", "install-units"))
    parser.add_argument("config", type=Path)
    parser.add_argument("extra", nargs="*")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.action == "check":
        if args.extra:
            parser.error("check takes no extra arguments")
        print("Guest media config validated (no credential fields)")
    elif args.action == "get":
        if len(args.extra) != 1 or args.extra[0] not in FIELDS:
            parser.error("get requires a known field name")
        print(config[args.extra[0]])
    else:
        if os.geteuid() != 0 or len(args.extra) != 2:
            parser.error("install-units requires root, <postgres-version> and <unit-directory>")
        install_units(config, args.extra[0], Path(args.extra[1]))


if __name__ == "__main__":
    main()
