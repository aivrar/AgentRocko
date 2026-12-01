"""Exercise Codex bootstrap and argv construction without executing a model."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import patch

from agent_rocko.harness_bootstrap import _adapter
from agent_rocko.native_cli_provider import CodexCliModelAdapter
from agent_rocko.model_provider import ModelMessage, ModelRequest


class CodexReasoningEffortTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "workspace"
        self.scratch = self.root / "scratch"
        self.workspace.mkdir()
        self.scratch.mkdir()
        environment = {}
        for role in ("WORKER", "REVIEWER"):
            prefix = f"AR_HARNESS_{role}"
            environment.update({
                f"{prefix}_TRANSPORT": "codex_cli",
                f"{prefix}_MODEL": "gpt-6-astra",
                f"{prefix}_EXECUTABLE": sys.executable,
            })
        for guard in (
            patch.dict(os.environ, environment, clear=True),
            patch("agent_rocko.harness_bootstrap._cli_environment", return_value={}),
            patch("agent_rocko.harness_bootstrap._native_mcp_executable", return_value=None),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        spawn = patch("subprocess.Popen", side_effect=AssertionError("Unexpected subprocess"))
        self.spawn = spawn.start()
        self.addCleanup(spawn.stop)

    def tearDown(self):
        self.spawn.assert_not_called()

    def bootstrap(self, role):
        adapter = _adapter(
            f"AR_HARNESS_{role}", timeout_seconds=30, state_root=self.root
        )
        self.assertIsInstance(adapter, CodexCliModelAdapter)
        return adapter

    def direct(self, **options):
        return CodexCliModelAdapter(
            model="gpt-6-astra",
            executable=sys.executable,
            workspace_root=self.workspace,
            scratch_root=self.scratch,
            environment={},
            **options,
        )

    def assert_command(self, adapter, effort):
        command = adapter._command(
            ModelRequest("reasoning-fixture", (ModelMessage("user", "fixture"),)), None
        )
        self.assertEqual(command[:5], [
            adapter.executable, "exec", "--json", "--ephemeral",
            "--ignore-user-config",
        ])
        for flag, value in (("--sandbox", "read-only"), ("--color", "never"),
                            ("--cd", str(adapter.workspace_root))):
            self.assertEqual(command.count(flag), 1)
            self.assertEqual(command[command.index(flag) + 1], value)
        self.assertEqual(command.count("--skip-git-repo-check"), 1)
        configs = [command[index + 1] for index, value in enumerate(command)
                   if value == "--config"]
        configuration = tomllib.loads("\n".join(configs))
        transport = configuration["model_providers"][configuration["model_provider"]]
        self.assertIs(transport["requires_openai_auth"], True)
        self.assertIs(transport["supports_websockets"], False)
        self.assertEqual(transport["wire_api"], "responses")
        tail = ["--model", "gpt-6-astra"]
        if getattr(adapter, "_host_mediated", False):
            for feature in ("shell_tool", "apps", "plugins", "goals"):
                tail.extend(["--config", f"features.{feature}=false"])
        tail.append("-")
        self.assertEqual(command[-len(tail):], tail)
        settings = [item for item in command if item.startswith("model_reasoning_effort=")]
        if effort is None:
            self.assertEqual(settings, [])
        else:
            setting = f'model_reasoning_effort="{effort}"'
            self.assertEqual(settings, [setting])
            self.assertEqual(command[command.index(setting) - 1], "--config")
        return command

    def test_role_specific_reasoning_reaches_command(self):
        os.environ["AR_HARNESS_WORKER_REASONING_EFFORT"] = "medium"
        os.environ["AR_HARNESS_REVIEWER_REASONING_EFFORT"] = "high"
        worker = self.bootstrap("WORKER")
        reviewer = self.bootstrap("REVIEWER")
        self.assert_command(worker, "medium")
        self.assert_command(reviewer, "high")
        self.assert_command(worker, "medium")

    def test_blank_and_unset_omit_setting_without_role_leakage(self):
        os.environ["AR_HARNESS_REVIEWER_REASONING_EFFORT"] = "high"
        for value in (None, "", "   "):
            with self.subTest(value=value):
                if value is None:
                    os.environ.pop("AR_HARNESS_WORKER_REASONING_EFFORT", None)
                else:
                    os.environ["AR_HARNESS_WORKER_REASONING_EFFORT"] = value
                # Source314a: a blank or unset level sends medium, and still takes nothing from the other role.
                self.assert_command(self.bootstrap("WORKER"), "medium")
                self.assert_command(self.bootstrap("REVIEWER"), "high")
        self.assert_command(self.direct(), "medium")

    def test_exact_supported_values_and_invalid_types(self):
        for effort in (None, "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
            with self.subTest(effort=effort):
                self.assert_command(self.direct(reasoning_effort=effort), effort or "medium")  # Source314a
        for effort in ("", " ", "unsupported", "Medium", " medium ", 1, True, [], {}):
            with self.subTest(effort=effort):
                with self.assertRaises(ValueError):
                    self.direct(reasoning_effort=effort)

    def test_invalid_bootstrap_values_are_rejected(self):
        for role in ("WORKER", "REVIEWER"):
            for effort in ("Medium", "unsupported"):
                with self.subTest(role=role, effort=effort):
                    os.environ[f"AR_HARNESS_{role}_REASONING_EFFORT"] = effort
                    with self.assertRaises(ValueError):
                        self.bootstrap(role)

    def test_none_effort_is_codex_only(self):
        from agent_rocko.account_model_pool import KNOWN_EFFORTS
        self.assertIn("none", KNOWN_EFFORTS["codex_cli"])
        self.assertNotIn("none", KNOWN_EFFORTS["claude_agent_sdk"])
        self.assertNotIn("none", KNOWN_EFFORTS["grok_cli"])
        os.environ["AR_HARNESS_WORKER_REASONING_EFFORT"] = "none"
        self.assert_command(self.bootstrap("WORKER"), "none")

    def test_reasoning_preserves_mcp_configuration(self):
        command = self.assert_command(
            self.direct(reasoning_effort="medium", mcp_executable=sys.executable),
            "medium",
        )
        configs = [command[index + 1] for index, value in enumerate(command)
                   if value == "--config"]
        self.assertTrue(any(value.startswith("mcp_servers.agent_rocko.command=")
                            for value in configs))
        for setting in (
            "mcp_servers.agent_rocko.args=[]",
            "mcp_servers.agent_rocko.enabled=true",
            "mcp_servers.agent_rocko.required=true",
            "mcp_servers.agent_rocko.startup_timeout_sec=30",
        ):
            self.assertIn(setting, configs)


if __name__ == "__main__":
    unittest.main()
