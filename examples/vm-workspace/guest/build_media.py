#!/usr/bin/env python3
"""Build a secret-free, read-only ARTEX guest bootstrap ISO.

The ISO contains an ARTEX executable, generic bootstrap scripts, a local
model alias, and a manifest. No password or model API key is accepted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from guest_config import load_config


GUEST_DIR = Path(__file__).resolve().parent
REPO_DIR = GUEST_DIR.parents[2]
SOURCES = {
    "restore.sh": GUEST_DIR / "restore.sh",
    "install_guest.sh": GUEST_DIR / "install_guest.sh",
    "configure_db.py": GUEST_DIR / "configure_db.py",
    "finish_guest.py": GUEST_DIR / "finish_guest.py",
    "guest_config.py": GUEST_DIR / "guest_config.py",
    "relay.py": REPO_DIR / "examples/vm-workspace/relay.py",
    "auth/install.sh": REPO_DIR / "scripts/pam-helper/install.sh",
    "auth/artex_pam_helper.py": REPO_DIR / "scripts/pam-helper/artex_pam_helper.py",
}


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def safe_regular(path: Path) -> None:
    if path.is_symlink() or not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError(f"not a regular non-symlink file: {path}")


def build(config_path: Path, binary: Path, output: Path) -> None:
    config = load_config(config_path)
    safe_regular(binary)
    for source in SOURCES.values():
        safe_regular(source)
    if output.exists() and output.is_symlink():
        raise ValueError("refusing to replace a symlinked ISO path")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".artex-vm-media-", dir=output.parent) as temp_dir:
        root = Path(temp_dir)
        tree = root / "tree"
        tree.mkdir()
        files = {**SOURCES, "payload/artex": binary}
        manifest = []
        for relative, source in sorted(files.items()):
            dest = tree / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
            dest.chmod(0o755 if relative in {"restore.sh", "install_guest.sh", "payload/artex", "auth/install.sh"} else 0o644)
            manifest.append({"path": relative, "sha256": digest(dest), "bytes": dest.stat().st_size})
        dest = tree / "config.json"
        dest.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        dest.chmod(0o644)
        manifest.append({"path": "config.json", "sha256": digest(dest), "bytes": dest.stat().st_size})
        (tree / "MANIFEST.json").write_text(json.dumps({"files": manifest}, indent=2) + "\n", encoding="utf-8")
        image = root / "artex-bootstrap.iso"
        subprocess.run(
            ["xorriso", "-as", "mkisofs", "-R", "-J", "-V", "ARTEX_BOOT", "-o", str(image), str(tree)],
            check=True, capture_output=True, text=True,
        )
        if image.stat().st_size == 0:
            raise RuntimeError("xorriso produced an empty ISO")
        image.chmod(0o600)
        os.replace(image, output)
    print(f"Built {output} (sha256 {digest(output)})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="secret-free guest JSON config")
    parser.add_argument("--artex-binary", type=Path, required=True, help="ARTEX Linux executable")
    parser.add_argument("--output", type=Path, required=True, help="output ISO path")
    args = parser.parse_args()
    build(args.config, args.artex_binary, args.output)


if __name__ == "__main__":
    main()
