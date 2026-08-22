"""Tests for the foundation validation command."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.cli import main
from agent_rocko.foundation_registry import (
    DEFAULT_REGISTRY_PATH,
    FoundationRegistryValidationError,
    ValidationIssue,
)


class CliTests(unittest.TestCase):
    def test_validate_returns_zero_for_default_registry(self):
        output = io.StringIO()
        with patch("agent_rocko.cli.load_foundation_registry") as load_registry:
            with contextlib.redirect_stdout(output):
                result = main(["validate"])
        load_registry.assert_called_once_with(DEFAULT_REGISTRY_PATH)
        self.assertEqual(result, 0)
        self.assertIn("foundation registry valid", output.getvalue())

    def test_foundation_validate_uses_default_registry(self):
        output = io.StringIO()
        with patch("agent_rocko.cli.load_foundation_registry") as load_registry:
            with contextlib.redirect_stdout(output):
                result = main(["foundation", "validate"])
        load_registry.assert_called_once_with(DEFAULT_REGISTRY_PATH)
        self.assertEqual(result, 0)
        self.assertIn("foundation registry valid", output.getvalue())

    def test_module_entrypoint_uses_same_main_function(self):
        from agent_rocko.__main__ import main as module_main

        self.assertIs(module_main, main)

    def test_module_entrypoint_returns_nonzero_for_invalid_input(self):
        repository_root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "agent_rocko",
                "foundation",
                "validate",
                "/tmp/missing-service-registry.json",
            ],
            cwd=repository_root,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("registry not found", result.stderr)

    def test_validate_reports_missing_registry(self):
        stderr = io.StringIO()
        with patch(
            "agent_rocko.cli.load_foundation_registry",
            side_effect=FileNotFoundError,
        ):
            with contextlib.redirect_stderr(stderr):
                result = main(["validate"])
        self.assertNotEqual(result, 0)
        self.assertIn("registry not found", stderr.getvalue())

    def test_foundation_validate_reports_missing_registry(self):
        stderr = io.StringIO()
        missing_path = "/tmp/missing-service-registry.json"
        with patch(
            "agent_rocko.cli.load_foundation_registry",
            side_effect=FileNotFoundError,
        ):
            with contextlib.redirect_stderr(stderr):
                result = main(["foundation", "validate", missing_path])
        self.assertNotEqual(result, 0)
        self.assertIn(f"registry not found: {missing_path}", stderr.getvalue())

    def test_validate_reports_invalid_json(self):
        stderr = io.StringIO()
        with patch(
            "agent_rocko.cli.load_foundation_registry",
            side_effect=ValueError("invalid registry payload"),
        ):
            with contextlib.redirect_stderr(stderr):
                result = main(["validate"])
        self.assertNotEqual(result, 0)
        self.assertIn("invalid registry payload", stderr.getvalue())

    def test_validate_reports_registry_failure(self):
        error = FoundationRegistryValidationError(
            [ValidationIssue("$.services", "INVALID", "must be an object")]
        )
        stderr = io.StringIO()
        with patch("agent_rocko.cli.load_foundation_registry", side_effect=error):
            with contextlib.redirect_stderr(stderr):
                result = main(["validate"])
        self.assertNotEqual(result, 0)
        self.assertIn("$.services: must be an object", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
