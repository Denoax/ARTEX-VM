#!/usr/bin/env python3
"""Small contract tests for the public, credential-free guest media."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from build_media import build
from guest_config import load_config, render_units


EXAMPLE = Path(__file__).with_name("config.example.json")


class GuestMediaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = json.loads(EXAMPLE.read_text())

    def write_config(self) -> Path:
        path = self.root / "config.json"
        path.write_text(json.dumps(self.config))
        return path

    def test_example_and_rendered_units(self) -> None:
        config = load_config(self.write_config())
        units = render_units(config, "17")
        self.assertIn("User=artexadmin", units["artex.service"])
        self.assertIn("postgresql@17-main.service", units["artex.service"])
        self.assertIn("--vsock-port 18787", units["artex-guest-ui-vsock.service"])
        self.assertIn("ARTEX_ALLOW_UNISOLATED=1", units["artex.service"])

    def test_credentials_and_non_loopback_model_are_rejected(self) -> None:
        self.config["api_key"] = "example-secret"
        with self.assertRaises(ValueError):
            load_config(self.write_config())
        del self.config["api_key"]
        self.config["model_base_url"] = "http://192.0.2.1:18084/v1"
        with self.assertRaises(ValueError):
            load_config(self.write_config())
        self.config["model_base_url"] = "http://127.0.0.1:18084/v1\nEnvironment=ARTEX_SANDBOX=off"
        with self.assertRaises(ValueError):
            load_config(self.write_config())

    def test_iso_contains_nonsecret_config_and_manifest(self) -> None:
        if shutil.which("xorriso") is None:
            self.skipTest("xorriso is unavailable")
        binary = self.root / "artex"
        binary.write_bytes(b"#!/bin/sh\nexit 0\n")
        binary.chmod(0o755)
        image = self.root / "bootstrap.iso"
        build(self.write_config(), binary, image)
        self.assertGreater(image.stat().st_size, 0)
        extracted = self.root / "extracted"
        extracted.mkdir()
        subprocess.run(
            ["xorriso", "-osirrox", "on", "-indev", str(image), "-extract", "/", str(extracted)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.assertEqual(json.loads((extracted / "config.json").read_text()), self.config)
        subprocess.run(["sh", str(extracted / "restore.sh"), "check"], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
