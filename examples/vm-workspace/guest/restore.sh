#!/bin/sh
# Run from a read-only bootstrap ISO in the guest: sudo sh restore.sh full
set -eu

MEDIA_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)

verify_media() {
    python3 - "$MEDIA_DIR" <<'PY'
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import sys

root = Path(sys.argv[1])
manifest = json.loads((root / "MANIFEST.json").read_text())
entries = manifest.get("files")
if not isinstance(entries, list) or not entries:
    raise SystemExit("Invalid bootstrap manifest")
seen = set()
for entry in entries:
    rel = PurePosixPath(entry["path"])
    if rel.is_absolute() or not rel.parts or ".." in rel.parts or str(rel).casefold() in seen:
        raise SystemExit("Invalid path in bootstrap manifest")
    seen.add(str(rel).casefold())
    path = root.joinpath(*rel.parts)
    if path.is_symlink() or not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise SystemExit(f"Missing bootstrap file: {rel}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != entry["sha256"] or path.stat().st_size != entry["bytes"]:
        raise SystemExit(f"Bootstrap digest mismatch: {rel}")
print("Bootstrap ISO payload verified")
PY
}

case "${1:-full}" in
    check) verify_media; exit 0 ;;
    relay|full) ;;
    *) echo "Usage: $0 [check|relay|full]" >&2; exit 2 ;;
esac
if [ "$(id -u)" -ne 0 ]; then
    echo "Run this command with sudo inside the guest." >&2
    exit 1
fi
verify_media
python3 "$MEDIA_DIR/guest_config.py" check "$MEDIA_DIR/config.json"
install -d -m 0755 /usr/local/libexec
install -m 0755 "$MEDIA_DIR/relay.py" /usr/local/libexec/artex-vm-relay.py

if [ "${1:-full}" = relay ]; then
    echo "Relay executable installed; run 'full' to install and start guest services."
else
    sh "$MEDIA_DIR/install_guest.sh" "$MEDIA_DIR"
fi
