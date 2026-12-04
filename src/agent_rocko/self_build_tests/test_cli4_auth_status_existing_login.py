"""CLI4: cli.auth.status reports an existing on-disk CLI login as present (unverified) without a guided record."""

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from agent_rocko.cli_job_sandbox import LOGIN_FILES
from agent_rocko.native_cli_auth import NativeCliAuth

_SECRET = "cli4-test-not-a-real-token"
_LOGIN_KEYS = {"codex_cli": "codex", "grok_cli": "grok", "claude_agent_sdk": "claude-sdk",
               "antigravity_cli": "antigravity"}


def _clean_env():
    return {key: value for key, value in os.environ.items() if not key.startswith("AR_HARNESS_")}


class TestCli4AuthStatusExistingLogin(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        env = mock.patch.dict(os.environ, _clean_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)

    def _login_path(self, transport, role="worker"):
        home = self.root / "harness/native-cli" / role / "home"
        return home / LOGIN_FILES[_LOGIN_KEYS[transport]]

    def _write_login(self, transport, role="worker", content=_SECRET):
        path = self._login_path(transport, role)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _status(self):
        auth = NativeCliAuth(SimpleNamespace(state_root=str(self.root), resource_broker=None,
                                             resource_configuration=None))
        result = auth.status(None)
        return result, {row["transport"]: row for row in result["providers"]}

    def test_existing_claude_login_reports_credential_present(self):
        self._write_login("claude_agent_sdk")
        result, rows = self._status()
        row = rows["claude_agent_sdk"]
        self.assertEqual(row["account_status"], "credential_present")
        self.assertIn("worker", row.get("credential_profiles", []))
        # Presence is not a guided completion: nothing is recorded or claimed as signed in.
        self.assertEqual(row["completed_profiles"], {})
        self.assertFalse((self.root / "cli-sign-in.json").exists())
        self.assertNotIn(_SECRET, json.dumps(result))
        self.assertEqual(rows["codex_cli"]["account_status"], "not_checked")

    def test_existing_login_for_each_transport(self):
        for transport in _LOGIN_KEYS:
            self._write_login(transport)
        _, rows = self._status()
        for transport in _LOGIN_KEYS:
            with self.subTest(transport=transport):
                self.assertEqual(rows[transport]["account_status"], "credential_present")
                self.assertEqual(rows[transport]["completed_profiles"], {})

    def test_reviewer_profile_login_reported_for_that_role(self):
        self._write_login("codex_cli", role="reviewer")
        _, rows = self._status()
        self.assertEqual(rows["codex_cli"]["account_status"], "credential_present")
        self.assertEqual(rows["codex_cli"].get("credential_profiles"), ["reviewer"])

    def test_missing_login_stays_not_checked(self):
        _, rows = self._status()
        for transport, row in rows.items():
            with self.subTest(transport=transport):
                self.assertEqual(row["account_status"], "not_checked")
                self.assertEqual(row.get("credential_profiles", []), [])
                self.assertEqual(row["completed_profiles"], {})

    def test_empty_login_file_stays_not_checked(self):
        self._write_login("claude_agent_sdk", content="")
        _, rows = self._status()
        self.assertEqual(rows["claude_agent_sdk"]["account_status"], "not_checked")
        self.assertEqual(rows["claude_agent_sdk"].get("credential_profiles", []), [])

    def test_directory_at_login_path_stays_not_checked(self):
        self._login_path("grok_cli").mkdir(parents=True)
        _, rows = self._status()
        self.assertEqual(rows["grok_cli"]["account_status"], "not_checked")

    def test_symlinked_login_file_stays_not_checked(self):
        target = self.root / "elsewhere.json"
        target.write_text(_SECRET, encoding="utf-8")
        path = self._login_path("codex_cli")
        path.parent.mkdir(parents=True)
        path.symlink_to(target)
        _, rows = self._status()
        self.assertEqual(rows["codex_cli"]["account_status"], "not_checked")

    def test_custom_override_profile_not_reported(self):
        self._write_login("codex_cli")
        with mock.patch.dict(os.environ, {"AR_HARNESS_WORKER_EXECUTABLE": "/opt/custom/codex"}):
            _, rows = self._status()
        self.assertEqual(rows["codex_cli"]["account_status"], "not_checked")
        self.assertEqual(rows["codex_cli"].get("credential_profiles", []), [])

    def test_guided_record_takes_precedence(self):
        self._write_login("claude_agent_sdk")
        completed_at_ns = 1_700_000_000_000_000_000
        (self.root / "cli-sign-in.json").write_text(json.dumps({"claude_agent_sdk": {
            "worker": {"completed_at_ns": completed_at_ns, "verified": False}}}), encoding="utf-8")
        _, rows = self._status()
        row = rows["claude_agent_sdk"]
        self.assertEqual(row["account_status"], "sign_in_completed")
        self.assertEqual(row["completed_profiles"], {"worker": completed_at_ns // 1_000_000})
        self.assertEqual(row.get("credential_profiles", []), [])

    def test_guided_record_for_one_role_still_reports_the_other_roles_login(self):
        # FC7: a guided Primary record must not hide an existing Review login (or the reverse).
        completed_at_ns = 1_700_000_000_000_000_000
        for guided, other in (("worker", "reviewer"), ("reviewer", "worker")):
            with self.subTest(guided=guided):
                for role in (guided, other):
                    self._write_login("codex_cli", role=role)
                (self.root / "cli-sign-in.json").write_text(json.dumps({"codex_cli": {
                    guided: {"completed_at_ns": completed_at_ns, "verified": False}}}), encoding="utf-8")
                result, rows = self._status()
                row = rows["codex_cli"]
                self.assertEqual(row["account_status"], "sign_in_completed")
                self.assertEqual(row["completed_profiles"], {guided: completed_at_ns // 1_000_000})
                self.assertEqual(row["credential_profiles"], [other])
                self.assertEqual(row["verified_profiles"], [])
                self.assertNotIn(_SECRET, json.dumps(result))
                self._login_path("codex_cli", other).unlink()
                _, rows = self._status()
                self.assertEqual(rows["codex_cli"]["credential_profiles"], [])

    def test_claude_shared_login_is_covered_by_either_guided_record(self):
        # Claude's portable profiles share one login file: a guided record for either role already accounts for it.
        self._write_login("claude_agent_sdk")
        for guided in ("worker", "reviewer"):
            with self.subTest(guided=guided):
                (self.root / "cli-sign-in.json").write_text(json.dumps({"claude_agent_sdk": {
                    guided: {"completed_at_ns": 1_700_000_000_000_000_000, "verified": False}}}), encoding="utf-8")
                _, rows = self._status()
                row = rows["claude_agent_sdk"]
                self.assertEqual(row["account_status"], "sign_in_completed")
                self.assertEqual(list(row["completed_profiles"]), [guided])
                self.assertEqual(row["credential_profiles"], [])

    def test_guided_record_without_login_is_still_invalidated(self):
        (self.root / "cli-sign-in.json").write_text(json.dumps({"codex_cli": {
            "worker": {"completed_at_ns": 1_700_000_000_000_000_000, "verified": True}}}), encoding="utf-8")
        _, rows = self._status()
        self.assertEqual(rows["codex_cli"]["account_status"], "not_checked")
        self.assertEqual(rows["codex_cli"]["completed_profiles"], {})


if __name__ == "__main__":
    unittest.main()
