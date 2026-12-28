"""The guest setup must recover after agent creation without erasing later edits."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import finish_guest


CONFIG = Path(__file__).with_name("config.example.json")


class TTY:
    def isatty(self) -> bool:
        return True


class GuestSetupRetryTest(unittest.TestCase):
    def test_retry_finishes_partial_agent_and_then_preserves_edits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "agent-setup"
            state = {"created": False, "fail_config": True, "config_puts": 0, "prompt_puts": 0}

            def request(path, *, method="GET", body=None, token=""):
                if path == "/api/auth/login":
                    return {"token": "test-session"}
                if path == "/api/llm/profiles" and method == "GET":
                    return {"profiles": [{"id": "1", "name": "Local model (host GPU)", "is_default": True}]}
                if path == "/api/llm/profiles" and method == "POST":
                    return {"id": 1}
                if path == "/api/llm/profiles/active":
                    return {"ok": True}
                if path == "/api/agents" and method == "GET":
                    return {"agents": [{"key": "vm_coder", "builtin": False}] if state["created"] else []}
                if path == "/api/agents" and method == "POST":
                    state["created"] = True
                    return {"key": "vm_coder"}
                if path == "/api/agents/vm_coder" and method == "GET":
                    return {"agent": {"key": "vm_coder"}, "prompt": {"template": "generic or user edited"}}
                if path == "/api/agents/vm_coder/config" and method == "PUT":
                    if state["fail_config"]:
                        raise finish_guest.SetupError("simulated interruption")
                    state["config_puts"] += 1
                    return {"ok": True}
                if path == "/api/agents/vm_coder/prompt" and method == "PUT":
                    state["prompt_puts"] += 1
                    return {"ok": True}
                raise AssertionError(f"unexpected request: {method} {path}")

            with (
                patch.object(finish_guest, "MARKER_PATH", marker),
                patch.object(finish_guest, "load_config", return_value=finish_guest.load_config(CONFIG)),
                patch.object(finish_guest, "wait_for_artex"),
                patch.object(finish_guest.getpass, "getpass", return_value="test-password"),
                patch.object(finish_guest.sys, "stdin", TTY()),
                patch.object(finish_guest.sys, "argv", ["finish_guest.py", str(CONFIG)]),
                patch.object(finish_guest, "request", side_effect=request),
                redirect_stdout(StringIO()),
            ):
                with self.assertRaises(finish_guest.SetupError) as failure:
                    finish_guest.main()
                self.assertIn("simulated interruption", str(failure.exception))
                self.assertEqual(marker.read_text().strip(), "pending:vm_coder")
                state["fail_config"] = False
                finish_guest.main()
                self.assertEqual(marker.read_text().strip(), "complete:vm_coder")
                self.assertEqual((state["config_puts"], state["prompt_puts"]), (1, 1))
                finish_guest.main()
                self.assertEqual((state["config_puts"], state["prompt_puts"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
