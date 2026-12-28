"""Boundary tests for the fixed-domain host power helper."""

import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import vm_control


VM_UUID = "12345678-1234-4234-8234-123456789abc"


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: Path):
        super().__init__("localhost")
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(str(self.path))


class VMControlTests(unittest.TestCase):
    def config(self, path: Path) -> vm_control.Config:
        return vm_control.Config("example-vm", VM_UUID, "qemu:///session", path)

    def test_identity_mismatch_prevents_state_lookup(self):
        config = self.config(Path("/tmp/unused.sock"))
        with patch.object(vm_control, "virsh", return_value="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa") as virsh:
            with self.assertRaises(RuntimeError):
                vm_control.checked_state(config)
        virsh.assert_called_once_with(config, "domuuid", "example-vm")

    def test_power_api_cannot_select_another_domain_or_command(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "control.sock"
            config = self.config(path)
            state = "shut off"
            calls = []

            def fake_virsh(_config, *args):
                nonlocal state
                calls.append(args)
                if args[0] == "domuuid":
                    return VM_UUID
                if args[0] == "domstate":
                    return state
                if args == ("start", "example-vm"):
                    state = "running"
                    return ""
                raise AssertionError(f"unexpected virsh invocation: {args}")

            with patch.object(vm_control, "virsh", side_effect=fake_virsh):
                with vm_control.Server(config) as server:
                    worker = threading.Thread(target=server.serve_forever, daemon=True)
                    worker.start()
                    try:
                        def request(method, route, payload):
                            connection = UnixHTTPConnection(path)
                            connection.request(method, route, body=json.dumps(payload),
                                               headers={"Content-Type": "application/json"})
                            response = connection.getresponse()
                            response.read()
                            code = response.status
                            connection.close()
                            return code

                        self.assertEqual(request("POST", "/power", {"action": "start", "domain": "other"}), 400)
                        self.assertEqual(request("POST", "/run", {"action": "start"}), 404)
                        self.assertEqual(calls, [])
                        self.assertEqual(request("POST", "/power", {"action": "start"}), 200)
                        self.assertEqual(state, "running")
                        self.assertIn(("start", "example-vm"), calls)
                    finally:
                        server.shutdown()
                        worker.join(timeout=2)

    def test_socket_directory_must_be_private(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            private = base / "private"
            private.mkdir(mode=0o700)
            link = base / "link"
            link.symlink_to(private, target_is_directory=True)
            with self.assertRaises(RuntimeError):
                vm_control.prepare_socket(link / "control.sock")


if __name__ == "__main__":
    unittest.main()
