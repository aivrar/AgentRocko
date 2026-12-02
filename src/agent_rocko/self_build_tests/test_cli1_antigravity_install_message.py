"""CLI1: Antigravity missing-install message must not KeyError."""

import unittest

from agent_rocko.live_primary_configuration import installation_message


class _Worker:
    def __init__(self, provider_name, installed=None):
        self.provider_name = provider_name
        if installed is not None:
            self.software_installed = lambda: installed


class TestCli1AntigravityInstallMessage(unittest.TestCase):
    def test_antigravity_missing_software_message(self):
        try:
            message = installation_message(_Worker("antigravity", False))
        except KeyError as exc:
            self.fail(f"KeyError: {exc}")
        self.assertEqual(message, "Saved. Install Antigravity software to use it.")

    def test_claude_sdk_codex_grok_still_map(self):
        expected = {
            "claude-sdk": "Saved. Install Claude software to use it.",
            "codex": "Saved. Install Codex software to use it.",
            "grok": "Saved. Install Grok software to use it.",
        }
        for provider, text in expected.items():
            try:
                message = installation_message(_Worker(provider, False))
            except KeyError as exc:
                self.fail(f"KeyError: {exc}")
            self.assertEqual(message, text)

    def test_software_installed_true_returns_none(self):
        self.assertIsNone(installation_message(_Worker("antigravity", True)))

    def test_worker_without_software_installed_returns_none(self):
        self.assertIsNone(installation_message(_Worker("antigravity")))
