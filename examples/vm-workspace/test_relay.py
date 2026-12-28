"""Boundary tests for VM identity, model routes and key isolation."""

from argparse import Namespace
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import relay


VM_UUID = "12345678-1234-4234-8234-123456789abc"


def result(stdout: str, code: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout, "")


class RelayTests(unittest.TestCase):
    def test_model_relay_rejects_other_guest_cid_before_opening_model(self):
        class Client:
            closed = False

            def getpeername(self):
                return (99, 18084)

            def close(self):
                self.closed = True

        args = Namespace(mode="host-model", vm_name="example-vm", vm_uuid=VM_UUID,
                         libvirt_uri="qemu:///session", virsh="/usr/bin/virsh")
        client = Client()
        with patch.object(relay, "live_guest_cid", return_value=7), \
             patch.object(relay, "connect_tcp") as connect:
            relay.serve_client(client, args)
        connect.assert_not_called()
        self.assertTrue(client.closed)

    def test_rejects_wrong_domain_identity_before_reading_cid(self):
        with patch.object(relay.subprocess, "run", return_value=result("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")) as run:
            with self.assertRaises(RuntimeError):
                relay.live_guest_cid("example-vm", VM_UUID, "qemu:///session", "/usr/bin/virsh")
        run.assert_called_once()

    def test_rejects_cid_from_changed_live_xml_identity(self):
        xml = "<domain><uuid>aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa</uuid><devices><vsock><cid address='7'/></vsock></devices></domain>"
        with patch.object(relay.subprocess, "run", side_effect=[result(VM_UUID), result("running"), result(xml)]):
            with self.assertRaises(RuntimeError):
                relay.live_guest_cid("example-vm", VM_UUID, "qemu:///session", "/usr/bin/virsh")

    def test_reads_auto_assigned_cid_for_same_running_guest(self):
        xml = f"<domain><uuid>{VM_UUID}</uuid><devices><vsock><cid address='7'/></vsock></devices></domain>"
        with patch.object(relay.subprocess, "run", side_effect=[result(VM_UUID), result("running"), result(xml)]):
            self.assertEqual(relay.live_guest_cid("example-vm", VM_UUID, "qemu:///session", "/usr/bin/virsh"), 7)

    def test_model_key_requires_owner_regular_0600_file_with_no_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key"
            path.write_text("test-model-key\n", encoding="ascii")
            path.chmod(0o600)
            self.assertEqual(relay.read_model_key(path), "test-model-key")
            link = Path(directory) / "link"
            link.symlink_to(path)
            with self.assertRaises(OSError):
                relay.read_model_key(link)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                relay.read_model_key(path)

    def test_model_relay_replaces_client_auth_and_rejects_other_routes(self):
        client, client_peer = socket.socketpair()
        upstream, upstream_peer = socket.socketpair()
        try:
            client_peer.sendall(b"POST /v1/chat/completions HTTP/1.1\r\nHost: local\r\nAuthorization: Bearer guest-value\r\nContent-Length: 2\r\n\r\n{}")
            relay.forward_model_headers(client, upstream, "host-value")
            forwarded = upstream_peer.recv(4096)
            self.assertIn(b"Authorization: Bearer host-value", forwarded)
            self.assertNotIn(b"guest-value", forwarded)
            self.assertTrue(forwarded.endswith(b"\r\n\r\n{}"))
        finally:
            client.close(); client_peer.close(); upstream.close(); upstream_peer.close()

        for route in (b"/admin", b"/v1/../admin", b"http://localhost/v1/models"):
            with self.subTest(route=route):
                client, client_peer = socket.socketpair()
                upstream, upstream_peer = socket.socketpair()
                try:
                    client_peer.sendall(b"GET " + route + b" HTTP/1.1\r\nHost: local\r\n\r\n")
                    with self.assertRaises(ValueError):
                        relay.forward_model_headers(client, upstream, "host-value")
                finally:
                    client.close(); client_peer.close(); upstream.close(); upstream_peer.close()

    def test_model_relay_rejects_pipelined_second_request(self):
        client, client_peer = socket.socketpair()
        upstream, upstream_peer = socket.socketpair()
        try:
            client_peer.sendall(
                b"POST /v1/chat/completions HTTP/1.1\r\n"
                b"Content-Length: 2\r\n\r\n{}GET /admin HTTP/1.1\r\n\r\n"
            )
            with self.assertRaises(ValueError):
                relay.forward_model_headers(client, upstream, "host-value")
            upstream_peer.settimeout(0.1)
            with self.assertRaises(TimeoutError):
                upstream_peer.recv(1)
        finally:
            client.close(); client_peer.close(); upstream.close(); upstream_peer.close()

    def test_model_relay_rejects_bare_newline_in_header(self):
        client, client_peer = socket.socketpair()
        upstream, upstream_peer = socket.socketpair()
        try:
            client_peer.sendall(
                b"GET /v1/models HTTP/1.1\r\n"
                b"X-Note: value\nGET /admin HTTP/1.1\r\n"
                b"Host: local\r\n\r\n"
            )
            with self.assertRaises(ValueError):
                relay.forward_model_headers(client, upstream, "host-value")
            upstream_peer.settimeout(0.1)
            with self.assertRaises(TimeoutError):
                upstream_peer.recv(1)
        finally:
            client.close(); client_peer.close(); upstream.close(); upstream_peer.close()


if __name__ == "__main__":
    unittest.main()
