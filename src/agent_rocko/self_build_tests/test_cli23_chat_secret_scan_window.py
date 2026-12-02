"""CLI23: chat secret scan uses a 20s cold-I/O window and call-time secret_files defaults."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import chat_native_turn


def _clock(start: float = 100.0, step: float = 2.0):
    """Deterministic monotonic clock. The first call is `start`; each later call adds `step`."""
    state = {"now": start}

    def monotonic() -> float:
        value = state["now"]
        state["now"] += step
        return value

    return monotonic


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class TestCli23ChatSecretScanWindow(unittest.TestCase):
    def test_scan_window_constants(self) -> None:
        self.assertGreaterEqual(chat_native_turn.SCAN_SECONDS, 20.0)
        self.assertEqual(chat_native_turn.SCAN_ENTRIES, 20_000)
        self.assertEqual(chat_native_turn.MAX_HIDDEN, 500)

    def test_secret_files_honors_runtime_scan_seconds_without_keywords(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "plain.txt")
            with mock.patch.object(chat_native_turn, "SCAN_SECONDS", 1.0):
                with mock.patch.object(chat_native_turn.time, "monotonic", _clock()):
                    self.assertIsNone(chat_native_turn.secret_files(root))

    def test_secret_files_honors_runtime_scan_entries_without_keywords(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "plain.txt")
            with mock.patch.object(chat_native_turn, "SCAN_ENTRIES", 0):
                self.assertIsNone(chat_native_turn.secret_files(root))

    def test_secret_files_keyword_overrides_still_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "plain.txt")
            self.assertIsNone(chat_native_turn.secret_files(root, entries=0))
            with mock.patch.object(chat_native_turn.time, "monotonic", _clock()):
                self.assertIsNone(chat_native_turn.secret_files(root, seconds=1.0))

    def test_secret_files_detects_sorted_secrets_and_skips_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            visible = root / "visible"
            nested = visible / "nested"
            outside_secret = _write(outside / ".env", "hidden")
            env = _write(visible / ".env", "a")
            nested_env = _write(nested / ".env", "b")
            _write(visible / "readme.txt", "ok")
            (visible / "file-link").symlink_to(outside_secret)
            (visible / ".env-link").symlink_to(outside_secret)
            (visible / "dir-link").symlink_to(outside)
            found = chat_native_turn.secret_files(visible)
            self.assertEqual(found, tuple(sorted((env, nested_env))))

    def test_secret_files_fail_closed_on_limits_and_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / ".env", "a")
            _write(root / "other.env", "b")
            _write(root / "plain.txt", "ok")
            with mock.patch.object(chat_native_turn, "MAX_HIDDEN", 1):
                self.assertIsNone(chat_native_turn.secret_files(root))
            self.assertIsNone(chat_native_turn.secret_files(root, entries=1))
            with mock.patch.object(chat_native_turn.time, "monotonic", _clock()):
                self.assertIsNone(chat_native_turn.secret_files(root, seconds=1.0))
            self.assertIsNone(chat_native_turn.secret_files(root / "missing"))
