"""Antigravity job cooling distinguishes unconfirmed sign-outs from confirmed account failures."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent_rocko import model_route_cooling as cooling


AGY = "google.antigravity-cli"
ACCOUNT = "provider_account_unavailable"


class SignedOutGrace(unittest.TestCase):
    def setUp(self):
        for name in ("_rows", "_last_failure", "_last_failure_facts", "_unsaved", "_path"):
            self.enter_patch(cooling, name, None if name == "_path" else {})
        self.now = 1000
        self.enter_patch(cooling.time, "time", lambda: self.now)
        self.counted = []
        mark_out = cooling.mark_out

        def record(provider, **kwargs):
            self.counted.append(cooling._COUNTED.get())
            return mark_out(provider, **kwargs)

        self.enter_patch(cooling, "mark_out", record)

    def enter_patch(self, target, name, value):
        change = patch.object(target, name, value)
        change.start()
        self.addCleanup(change.stop)

    def job(self, provider=AGY, code=ACCOUNT, stopped_by="signed_out", **attrs):
        cooling.note_job(provider, SimpleNamespace(code=code, stopped_by=stopped_by, **attrs))

    def check_out(self, provider):
        self.assertGreater(cooling.left(provider), 0)
        self.assertEqual(cooling.held_reason(provider), "account")
        self.assertEqual(next(iter(cooling._rows.values()))["state"], "out")

    def check_pair(self, first):
        self.check_out(AGY)
        self.assertEqual([[(f["at"], f["code"]) for f in pair] for pair in self.counted],
                         [[(first, ACCOUNT), (self.now, ACCOUNT)]])

    def test_success_clears_unconfirmed(self):
        for attrs in ({}, {"http_status": None}, {"http_status": "401"}, {"http_status": True}):
            with self.subTest(attrs=attrs):
                self.job(**attrs)
                self.assertEqual(cooling.left(AGY), 0)
                self.assertIn(AGY, cooling._last_failure)
                self.assertNotIn("status", cooling._last_failure_facts[AGY])
                self.job(ok=True)
                self.assertNotIn(AGY, cooling._last_failure)
                self.assertNotIn(AGY, cooling._last_failure_facts)

    def test_window_inclusive(self):
        first = self.now
        self.job()
        self.now += cooling.REPEAT_WINDOW_SECONDS
        self.job()
        self.check_pair(first)

    def test_expired_strike(self):
        self.job()
        self.now += cooling.REPEAT_WINDOW_SECONDS + 1
        first = self.now
        self.job()
        self.assertEqual(cooling.left(AGY), 0)
        self.now += 1
        self.job()
        self.check_pair(first)

    def test_transient_before_sign_out(self):
        cooling.note_call(AGY, SimpleNamespace(code="provider_unavailable"))
        self.now += 1
        first = self.now
        self.job()
        self.assertEqual(cooling.left(AGY), 0)
        self.now += 1
        self.job()
        self.check_pair(first)

    def test_confirmed_and_quota(self):
        for status in (401, 402, 403, None):
            with self.subTest(status=status):
                cooling._rows.clear()
                self.counted.clear()
                self.job(http_status=status, stopped_by="quota" if status is None else "signed_out")
                self.check_out(AGY)
                self.assertEqual([[f.get("status") for f in pair] for pair in self.counted], [[status]])

    def test_other_logins(self):
        for provider in ("openai.codex-cli", "anthropic.claude-sdk"):
            with self.subTest(provider=provider):
                cooling._rows.clear()
                self.job(provider)
                self.check_out(provider)

    def test_other_job_status_ignored(self):
        provider = "openai.codex-cli"
        for status in (403, 429):
            with self.subTest(status=status):
                self.job(provider, code="provider_unavailable", stopped_by=None, http_status=status)
                self.assertEqual(cooling.left(provider), 0)
                self.job(provider, ok=True)
