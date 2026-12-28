#!/usr/bin/env python3
"""Narrow TCP/VSOCK relays for ARTEX and one configured libvirt VM.

No relay accepts commands or file paths from clients. Connections carry raw
bytes, so HTTP streaming and WebSocket upgrades remain transparent.
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import select
import socket
import stat
import subprocess
import sys
import threading
from uuid import UUID
import xml.etree.ElementTree as ET


LOG = logging.getLogger("artex-vm-relay")
HOST_CID = socket.VMADDR_CID_HOST
ANY_CID = socket.VMADDR_CID_ANY
MAX_CONNECTIONS = 64
CONNECT_TIMEOUT_SECONDS = 5
MAX_MODEL_BODY = 64 * 1024 * 1024


def live_guest_cid(vm_name: str, vm_uuid: str, libvirt_uri: str, virsh: str) -> int:
    """Read the CID assigned to the running VM, including auto-assigned CIDs."""
    identity = subprocess.run(
        [virsh, "-c", libvirt_uri, "domuuid", vm_name],
        capture_output=True, text=True, timeout=5, check=False,
    )
    if identity.returncode or str(UUID(identity.stdout.strip())) != vm_uuid:
        raise RuntimeError("configured VM identity changed")
    state = subprocess.run(
        [virsh, "-c", libvirt_uri, "domstate", vm_name],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if state.returncode or state.stdout.strip().lower() != "running":
        raise RuntimeError("configured VM is not running")
    result = subprocess.run(
        [virsh, "-c", libvirt_uri, "dumpxml", vm_name],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("configured VM live XML is unavailable")
    document = ET.fromstring(result.stdout)
    if str(UUID(document.findtext("./uuid", ""))) != vm_uuid:
        raise RuntimeError("configured VM live identity changed")
    cid_element = document.find("./devices/vsock/cid")
    if cid_element is None or not cid_element.get("address"):
        raise RuntimeError("configured VM has no live VSOCK CID")
    cid = int(cid_element.get("address"))
    if not HOST_CID < cid < 2**32:
        raise RuntimeError("configured VM has an invalid guest CID")
    return cid


def read_model_key(path: Path) -> str:
    """Read a private, owner-controlled key without following a file symlink."""
    if not path.is_absolute():
        raise ValueError("model key path must be absolute")
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("model key must be a regular owner-owned 0600 file")
        data = os.read(descriptor, 4097)
        if len(data) > 4096:
            raise ValueError("model key is too large")
        key = data.decode("ascii").strip()
        if not key or any(not 0x21 <= ord(char) <= 0x7e for char in key):
            raise ValueError("model key has invalid characters")
        return key
    finally:
        os.close(descriptor)


def tcp_listener(host: str, port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    listener.listen(128)
    return listener


def vsock_listener(port: int) -> socket.socket:
    listener = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    listener.bind((ANY_CID, port))
    listener.listen(128)
    return listener


def connect_tcp(host: str, port: int) -> socket.socket:
    connection = socket.create_connection((host, port), CONNECT_TIMEOUT_SECONDS)
    connection.settimeout(None)
    return connection


def connect_vsock(cid: int, port: int) -> socket.socket:
    connection = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    connection.settimeout(CONNECT_TIMEOUT_SECONDS)
    try:
        connection.connect((cid, port))
        connection.settimeout(None)
        return connection
    except BaseException:
        connection.close()
        raise


def relay_streams(left: socket.socket, right: socket.socket) -> None:
    """Forward full-duplex streams, preserving independent half-closes."""
    peers = {left: right, right: left}
    reading = [left, right]
    while reading:
        ready, _, _ = select.select(reading, [], [])
        for source in ready:
            destination = peers[source]
            data = source.recv(64 * 1024)
            if data:
                destination.sendall(data)
            else:
                reading.remove(source)
                try:
                    destination.shutdown(socket.SHUT_WR)
                except OSError:
                    pass


def relay_model_streams(client: socket.socket, upstream: socket.socket, remaining: int) -> None:
    """Forward exactly one request body while streaming its response back."""
    while True:
        readers = [upstream]
        if remaining:
            readers.append(client)
        ready, _, _ = select.select(readers, [], [])
        for source in ready:
            if source is client:
                data = client.recv(min(64 * 1024, remaining))
                if data:
                    upstream.sendall(data)
                    remaining -= len(data)
                else:
                    remaining = 0
                    upstream.shutdown(socket.SHUT_WR)
            else:
                data = upstream.recv(64 * 1024)
                if not data:
                    return
                client.sendall(data)


def forward_model_headers(client: socket.socket, upstream: socket.socket, key: str) -> int:
    """Authorize one HTTP/1.1 request without sending the model key to the VM.

    ARTEX opens ordinary HTTP connections to the guest loopback relay. We only
    alter the request header; the body and streamed response remain raw bytes.
    The caller forwards only the declared body length after this header.
    """
    client.settimeout(10)
    try:
        data = bytearray()
        while b"\r\n\r\n" not in data:
            chunk = client.recv(4096)
            if not chunk:
                raise ValueError("incomplete HTTP request")
            data.extend(chunk)
            if len(data) > 65536:
                raise ValueError("HTTP header too large")
    finally:
        client.settimeout(None)
    head, body_start = bytes(data).split(b"\r\n\r\n", 1)
    lines = head.split(b"\r\n")
    # The upstream may accept bare CR/LF as HTTP framing. Reject residual
    # controls in every line so a guest cannot smuggle another request past
    # the single-path check and injected Authorization header.
    if any(any(byte < 0x20 or byte == 0x7f for byte in line) for line in lines):
        raise ValueError("control character in model HTTP header")
    parts = lines[0].split(b" ")
    if len(parts) != 3 or parts[0] not in (b"GET", b"POST") or parts[2] != b"HTTP/1.1":
        raise ValueError("unsupported model HTTP request")
    path = parts[1].split(b"?", 1)[0]
    allowed_paths = {
        b"/health", b"/v1/models", b"/v1/chat/completions",
        b"/v1/completions", b"/v1/responses", b"/v1/embeddings",
    }
    if path not in allowed_paths or b"#" in parts[1] or b"%" in path:
        raise ValueError("model path is not allowed")
    filtered = [lines[0]]
    body_length = None
    for line in lines[1:]:
        if b":" not in line:
            raise ValueError("malformed model HTTP header")
        name, value = line.split(b":", 1)
        name = name.strip().lower()
        if name == b"content-length":
            value = value.strip()
            if body_length is not None or not value.isdigit():
                raise ValueError("invalid model body length")
            body_length = int(value)
        if name in (b"transfer-encoding", b"expect"):
            raise ValueError("unsupported model transfer encoding")
        if name not in (b"authorization", b"proxy-authorization", b"connection", b"proxy-connection"):
            filtered.append(line)
    if body_length is None:
        if parts[0] == b"POST":
            raise ValueError("model POST requires Content-Length")
        body_length = 0
    if body_length > MAX_MODEL_BODY or len(body_start) > body_length:
        raise ValueError("model body length is invalid")
    if "\r" in key or "\n" in key or not key:
        raise ValueError("invalid model key")
    filtered.extend((b"Authorization: Bearer " + key.encode("ascii"), b"Connection: close"))
    upstream.sendall(b"\r\n".join(filtered) + b"\r\n\r\n" + body_start)
    return body_length - len(body_start)


def unavailable(client: socket.socket, message: str) -> None:
    body = message.encode("utf-8")
    try:
        client.sendall(
            b"HTTP/1.1 503 Service Unavailable\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            + f"Content-Length: {len(body)}\r\n".encode("ascii")
            + b"Connection: close\r\n\r\n"
            + body
        )
    except OSError:
        pass


def serve_client(client: socket.socket, args: argparse.Namespace) -> None:
    upstream = None
    streaming = False
    try:
        if args.mode == "host-model":
            expected_cid = live_guest_cid(args.vm_name, args.vm_uuid, args.libvirt_uri, args.virsh)
            peer_cid = client.getpeername()[0]
            if peer_cid != expected_cid:
                LOG.warning("rejected model connection from CID %s", peer_cid)
                return
            upstream = connect_tcp(args.model_host, args.model_port)
            remaining = forward_model_headers(client, upstream, args.model_key)
            streaming = True
            relay_model_streams(client, upstream, remaining)
            return
        elif args.mode == "guest-model":
            upstream = connect_vsock(HOST_CID, args.vsock_port)
        elif args.mode == "guest-ui":
            peer_cid = client.getpeername()[0]
            if peer_cid != HOST_CID:
                LOG.warning("rejected UI connection from CID %s", peer_cid)
                return
            upstream = connect_tcp("127.0.0.1", args.guest_ui_port)
        elif args.mode == "host-ui":
            guest_cid = live_guest_cid(args.vm_name, args.vm_uuid, args.libvirt_uri, args.virsh)
            upstream = connect_vsock(guest_cid, args.vsock_port)
        streaming = True
        relay_streams(client, upstream)
    except (OSError, RuntimeError, ET.ParseError, ValueError, subprocess.TimeoutExpired) as exc:
        LOG.info("%s connection unavailable: %s", args.mode, exc)
        if not streaming and args.mode == "host-ui":
            unavailable(client, "VM is unavailable.")
        elif not streaming and args.mode == "guest-ui":
            unavailable(client, "ARTEX is starting.")
    finally:
        if upstream is not None:
            upstream.close()
        client.close()


def serve(args: argparse.Namespace) -> None:
    listener = (
        vsock_listener(args.vsock_port)
        if args.mode in ("host-model", "guest-ui")
        else tcp_listener("127.0.0.1", args.tcp_port)
    )
    capacity = threading.BoundedSemaphore(MAX_CONNECTIONS)
    LOG.info("listening in %s mode", args.mode)
    with listener:
        while True:
            client, _ = listener.accept()
            if not capacity.acquire(blocking=False):
                LOG.warning("connection limit reached")
                client.close()
                continue

            def work(connection: socket.socket = client) -> None:
                try:
                    serve_client(connection, args)
                finally:
                    capacity.release()

            threading.Thread(target=work, daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("host-model", "guest-model", "guest-ui", "host-ui"))
    parser.add_argument("--vm-name")
    parser.add_argument("--vm-uuid")
    parser.add_argument("--libvirt-uri", default="qemu:///session")
    parser.add_argument("--virsh", default="/usr/bin/virsh")
    parser.add_argument("--vsock-port", type=int)
    parser.add_argument("--tcp-port", type=int)
    parser.add_argument("--model-host")
    parser.add_argument("--model-port", type=int)
    parser.add_argument("--model-key-file")
    parser.add_argument("--guest-ui-port", type=int, default=8787)
    args = parser.parse_args(argv)
    if args.vsock_port is None:
        args.vsock_port = 18084 if args.mode in ("host-model", "guest-model") else 18787
    if args.tcp_port is None:
        args.tcp_port = 18084 if args.mode == "guest-model" else 18787
    if not 1024 <= args.vsock_port <= 2**32 - 1:
        parser.error("VSOCK port must be at least 1024")
    if not 1024 <= args.tcp_port <= 65535:
        parser.error("TCP port must be between 1024 and 65535")
    if not 1024 <= args.guest_ui_port <= 65535:
        parser.error("guest UI port must be between 1024 and 65535")
    if args.mode.startswith("host-"):
        if not args.vm_name or not args.vm_uuid:
            parser.error("host modes require --vm-name and --vm-uuid")
        try:
            args.vm_uuid = str(UUID(args.vm_uuid))
        except ValueError:
            parser.error("--vm-uuid must be a valid UUID")
    if args.mode == "host-model":
        if not args.model_host or not args.model_port or not args.model_key_file:
            parser.error("host-model requires --model-host, --model-port and --model-key-file")
        if not 1 <= args.model_port <= 65535:
            parser.error("model port must be between 1 and 65535")
        try:
            args.model_key = read_model_key(Path(args.model_key_file))
        except (OSError, ValueError, UnicodeError) as exc:
            parser.error(str(exc))
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    serve(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
