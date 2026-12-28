#!/usr/bin/env python3
"""Power control for one configured libvirt guest over a private Unix socket.

The only API is GET /status and POST /power. Requests cannot select a domain,
run a command, or read or write a file. Run this as the user who owns the VM.
"""

from __future__ import annotations

from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socketserver
import stat
import subprocess
import threading
from uuid import UUID


@dataclass(frozen=True)
class Config:
    name: str
    uuid: str
    uri: str
    socket_path: Path
    virsh_path: str = "/usr/bin/virsh"


def load_config(environ: dict[str, str] | None = None) -> Config:
    env = os.environ if environ is None else environ
    name = env.get("ARTEX_VM_NAME", "").strip()
    raw_uuid = env.get("ARTEX_VM_UUID", "").strip()
    raw_socket = env.get("ARTEX_VM_HELPER_SOCKET", "").strip()
    if not name or not raw_uuid or not raw_socket:
        raise ValueError("ARTEX_VM_NAME, ARTEX_VM_UUID and ARTEX_VM_HELPER_SOCKET are required")
    if any(ord(char) < 32 for char in name):
        raise ValueError("ARTEX_VM_NAME contains a control character")
    vm_uuid = str(UUID(raw_uuid))
    path = Path(raw_socket)
    if not path.is_absolute():
        raise ValueError("ARTEX_VM_HELPER_SOCKET must be an absolute path")
    uri = env.get("ARTEX_VM_LIBVIRT_URI", "qemu:///session").strip()
    if not uri:
        raise ValueError("ARTEX_VM_LIBVIRT_URI must not be empty")
    return Config(name, vm_uuid, uri, path)


def virsh(config: Config, *args: str) -> str:
    result = subprocess.run(
        [config.virsh_path, "-c", config.uri, *args],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
    )
    return result.stdout.strip()


def checked_state(config: Config) -> str:
    """Check the configured domain's identity on each status or power request."""
    if str(UUID(virsh(config, "domuuid", config.name))) != config.uuid:
        raise RuntimeError("configured VM identity changed")
    return virsh(config, "domstate", config.name).lower()


def request_shutdown(config: Config) -> None:
    try:
        virsh(config, "shutdown", "--mode", "agent", config.name)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        virsh(config, "shutdown", "--mode", "acpi", config.name)


class Handler(BaseHTTPRequestHandler):
    server: "Server"

    def log_message(self, *_args: object) -> None:
        pass

    def respond(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def status(self, state: str) -> dict:
        return {"name": self.server.config.name, "state": state, "running": state == "running"}

    def do_GET(self) -> None:
        if self.path != "/status":
            self.respond(404, {"error": "Not found"})
            return
        try:
            self.respond(200, self.status(checked_state(self.server.config)))
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            self.respond(503, {"error": "VM control unavailable"})

    def do_POST(self) -> None:
        if self.path != "/power":
            self.respond(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 128:
                raise ValueError("invalid request size")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or set(payload) != {"action"}:
                raise ValueError("invalid request fields")
            action = payload["action"]
            if action not in ("start", "shutdown", "force_off"):
                raise ValueError("unsupported power action")
        except (ValueError, TypeError):
            self.respond(400, {"error": "Invalid power request"})
            return

        try:
            with self.server.power_lock:
                state = checked_state(self.server.config)
                if action == "start" and state == "shut off":
                    virsh(self.server.config, "start", self.server.config.name)
                elif action == "shutdown" and state == "running":
                    request_shutdown(self.server.config)
                elif action == "force_off" and state == "running":
                    virsh(self.server.config, "destroy", self.server.config.name)
                elif not ((action == "start" and state == "running") or
                          (action in ("shutdown", "force_off") and state == "shut off")):
                    self.respond(409, {"error": "VM state does not allow that action"})
                    return
                self.respond(200, self.status(checked_state(self.server.config)))
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            self.respond(503, {"error": "VM control unavailable"})


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, config: Config):
        self.config = config
        self.power_lock = threading.Lock()
        super().__init__(str(config.socket_path), Handler)


def prepare_socket(path: Path) -> None:
    directory = path.parent
    if directory.is_symlink():
        raise RuntimeError("socket directory must not be a symlink")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise RuntimeError("socket directory must be owned by this user and private")
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise RuntimeError("refusing to replace existing socket path")
        path.unlink()


def main() -> None:
    config = load_config()
    prepare_socket(config.socket_path)
    os.umask(0o077)
    with Server(config) as server:
        config.socket_path.chmod(0o600)
        try:
            server.serve_forever()
        finally:
            config.socket_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
