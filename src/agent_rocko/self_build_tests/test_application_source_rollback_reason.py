"""Regression tests for Issue #13: advisory Windows guardian rollback_reason metadata."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from agent_rocko.application_source_update import (
    HEADER,
    ROLLBACK_REASON_HEADER,
    ROLLBACK_REASONS,
    ApplicationSourceUpdates,
)


class _StubHelper:
    class Installation:
        def __init__(self, control: Path | None = None):
            self.control = control or Path("/nonexistent-control-path")

        def build_id(self) -> str:
            return "build-" + "a" * 64

    @staticmethod
    def plain(path: Path) -> Path:
        if path.is_symlink():
            raise ValueError("Refusing linked path")
        return path

    @staticmethod
    def read_json(path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def encoded(value) -> bytes:
        return json.dumps(value).encode("utf-8")

    @staticmethod
    def atomic(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


class _StubResourceBroker:
    @staticmethod
    def snapshot() -> dict:
        return {"active_count": 0}


class _StubAppServices:
    @staticmethod
    def end_application_maintenance() -> None:
        return None


class _StubLease:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _StubEventStore:
    @staticmethod
    def acquire_execution_lease(_name: str) -> _StubLease:
        return _StubLease()


class _StubSelfBuild:
    def __init__(self, state_root: Path):
        self.state_root = state_root


class _StubFabric:
    def __init__(self, state_root: Path):
        self.resource_broker = _StubResourceBroker()
        self._active_chat_cancellations = {}
        self._application_services = _StubAppServices()
        self.self_build = _StubSelfBuild(state_root)
        self.event_store = _StubEventStore()


class _StubController:
    def __init__(self, fabric: _StubFabric):
        self.fabric = fabric


class _StubWorkflow:
    delivery = None

    def __init__(self, state_root: Path):
        self.controller = _StubController(_StubFabric(state_root))

    @staticmethod
    def snapshot() -> dict:
        return {"active_count": 0}


def _make_receipt(row: dict, status: str) -> bytes:
    return (
        f"{HEADER}\n"
        f"request_id\t{row['request_id']}\n"
        f"base_build_id\t{row['base_build_id']}\n"
        f"manifest_sha256\t{row['source_revision']}\n"
        f"checkpoint_id\t{row['checkpoint_id']}\n"
        f"status\t{status}\n"
    ).encode("ascii")


def _make_sidecar(request_id: str, receipt: bytes, code: str) -> bytes:
    digest = hashlib.sha256(receipt).hexdigest()
    return (
        f"{ROLLBACK_REASON_HEADER}\n"
        f"request_id\t{request_id}\n"
        f"receipt_sha256\t{digest}\n"
        f"reason\t{code}\n"
    ).encode("ascii")


class ApplicationSourceRollbackReasonTests(unittest.TestCase):
    def _build_updater(self, root: Path, host: Path) -> ApplicationSourceUpdates:
        updater = ApplicationSourceUpdates(_StubWorkflow(root.parent))
        updater.root = root
        updater._helper = lambda: (host, _StubHelper())
        updater._start_notice = lambda row: None
        return updater

    def _base_row(self, request_id: str = "req-13", state: str = "rolled_back", *, settled: bool = True) -> dict:
        return {
            "request_id": request_id,
            "candidate_id": "cand-13",
            "checkpoint_id": "chk-13",
            "base_build_id": "build-" + "a" * 64,
            "source_revision": "b" * 64,
            "state": state,
            "notice_settled": settled,
            "created_at_ns": time.time_ns(),
        }

    def test_settled_rolled_back_rows_expose_all_six_valid_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for code in sorted(ROLLBACK_REASONS):
                req_id = f"req-{code}"
                root = base / f"root-{code}"
                host = base / f"host-{code}"
                root.mkdir()
                (host / "results").mkdir(parents=True)
                (host / "rollback-reasons").mkdir(parents=True)
                row = self._base_row(request_id=req_id, state="rolled_back", settled=True)
                (root / "request.json").write_text(json.dumps(row), encoding="utf-8")
                receipt = _make_receipt(row, "rolled_back")
                (host / "results" / f"{req_id}.guard").write_bytes(receipt)
                (host / "rollback-reasons" / f"{req_id}.v1").write_bytes(_make_sidecar(req_id, receipt, code))

                updater = self._build_updater(root, host)
                st = updater.status()
                self.assertEqual(st["state"], "rolled_back")
                self.assertEqual(st.get("rollback_reason"), code)
                self.assertIsNone(st["failure"])

    def test_late_rollback_scan_transitions_state_and_exposes_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            host = base / "host"
            root.mkdir()
            (host / "results").mkdir(parents=True)
            (host / "rollback-reasons").mkdir(parents=True)
            row = self._base_row(request_id="req-late", state="restarting", settled=False)
            (root / "request.json").write_text(json.dumps(row), encoding="utf-8")
            receipt = _make_receipt(row, "rolled_back")
            (host / "results" / "req-late.guard").write_bytes(receipt)
            (host / "rollback-reasons" / "req-late.v1").write_bytes(
                _make_sidecar("req-late", receipt, "health-failed")
            )

            updater = self._build_updater(root, host)
            old_env = os.environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT")
            os.environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"] = str(host)
            try:
                updater.scan_page()
                st = updater.status()
            finally:
                if old_env is None:
                    os.environ.pop("AGENT_ROCKO_SOURCE_UPDATE_ROOT", None)
                else:
                    os.environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"] = old_env
            self.assertEqual(st["state"], "rolled_back")
            self.assertEqual(st.get("rollback_reason"), "health-failed")
            self.assertIsNone(st["failure"])

    def test_invalid_missing_oversized_linked_and_mismatched_metadata_are_ignored_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            row = self._base_row(request_id="req-bad", state="rolled_back", settled=True)
            receipt = _make_receipt(row, "rolled_back")
            cases = {
                "missing": None,
                "unknown_code": _make_sidecar("req-bad", receipt, "invented-reason"),
                "wrong_id": _make_sidecar("req-other", receipt, "health-failed"),
                "wrong_digest": _make_sidecar("req-bad", receipt + b"x", "health-failed"),
                "extra_line": _make_sidecar("req-bad", receipt, "health-failed") + b"extra\t1\n",
                "oversized": b"x" * 513,
                "non_ascii": b"\xff\xfe\xfd",
            }
            for name, payload in cases.items():
                root = base / f"root-{name}"
                host = base / f"host-{name}"
                root.mkdir()
                (host / "results").mkdir(parents=True)
                (host / "rollback-reasons").mkdir(parents=True)
                (root / "request.json").write_text(json.dumps(row), encoding="utf-8")
                (host / "results" / "req-bad.guard").write_bytes(receipt)
                if payload is not None:
                    (host / "rollback-reasons" / "req-bad.v1").write_bytes(payload)
                updater = self._build_updater(root, host)
                updater.failure = "existing-failure"
                st = updater.status()
                self.assertEqual(st["state"], "rolled_back", name)
                self.assertNotIn("rollback_reason", st, name)
                self.assertEqual(st["failure"], "existing-failure", name)

            # Symlinked metadata must also be ignored without altering status or failure.
            if hasattr(os, "symlink"):
                root = base / "root-link"
                host = base / "host-link"
                root.mkdir()
                (host / "results").mkdir(parents=True)
                (host / "rollback-reasons").mkdir(parents=True)
                (root / "request.json").write_text(json.dumps(row), encoding="utf-8")
                (host / "results" / "req-bad.guard").write_bytes(receipt)
                target = base / "real-sidecar.v1"
                target.write_bytes(_make_sidecar("req-bad", receipt, "setup-failed"))
                try:
                    os.symlink(target, host / "rollback-reasons" / "req-bad.v1")
                except OSError:
                    pass
                else:
                    updater = self._build_updater(root, host)
                    st = updater.status()
                    self.assertNotIn("rollback_reason", st)
                    self.assertIsNone(st["failure"])

    def test_completed_and_cancelled_rows_never_expose_rollback_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for state in ("completed", "cancelled"):
                root = base / f"root-{state}"
                host = base / f"host-{state}"
                root.mkdir()
                (host / "results").mkdir(parents=True)
                (host / "rollback-reasons").mkdir(parents=True)
                row = self._base_row(request_id=f"req-{state}", state=state, settled=True)
                (root / "request.json").write_text(json.dumps(row), encoding="utf-8")
                receipt = _make_receipt(row, "completed" if state == "completed" else "rolled_back")
                (host / "results" / f"req-{state}.guard").write_bytes(receipt)
                (host / "rollback-reasons" / f"req-{state}.v1").write_bytes(
                    _make_sidecar(f"req-{state}", receipt, "apply-failed")
                )
                updater = self._build_updater(root, host)
                st = updater.status()
                self.assertEqual(st["state"], state)
                self.assertNotIn("rollback_reason", st)

    def test_malformed_primary_receipt_still_sets_scanner_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            host = base / "host"
            root.mkdir()
            (host / "results").mkdir(parents=True)
            row = self._base_row(request_id="req-corrupt", state="restarting", settled=False)
            (root / "request.json").write_text(json.dumps(row), encoding="utf-8")
            (host / "results" / "req-corrupt.guard").write_bytes(
                _make_receipt(row, "rolled_back") + b"reason\thealth-failed\n"
            )
            updater = self._build_updater(root, host)
            old_env = os.environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT")
            os.environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"] = str(host)
            try:
                updater.scan_page()
            finally:
                if old_env is None:
                    os.environ.pop("AGENT_ROCKO_SOURCE_UPDATE_ROOT", None)
                else:
                    os.environ["AGENT_ROCKO_SOURCE_UPDATE_ROOT"] = old_env
            self.assertIsNotNone(updater.failure)
            self.assertIn("Native update result differs", updater.failure)

    def test_linux_startup_outcome_accepts_six_line_receipt_with_or_without_sidecar_and_rejects_seventh_line(self):
        script_path = Path(__file__).resolve().parents[3] / "packaging" / "linux" / "update_application_source.py"
        if not script_path.is_file():
            self.skipTest("packaging/linux/update_application_source.py not present in installed wheel layout")
        spec = importlib.util.spec_from_file_location("ar_linux_update_source", script_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        Installation = module.Installation

        with tempfile.TemporaryDirectory() as tmp:
            host = Path(tmp)
            (host / "results").mkdir(parents=True)
            req_id = "startup-" + "c" * 64 + "-1"
            req_body = (
                f"{HEADER}\n"
                f"request_id\t{req_id}\n"
                f"base_build_id\tbuild-{'a' * 64}\n"
                f"manifest_sha256\t{'b' * 64}\n"
                f"checkpoint_id\tchk-1\n"
            )
            prior = {"request_id": req_id, "request": req_body}
            receipt = req_body.encode("ascii") + b"status\trolled_back\n"
            result_path = host / "results" / f"{req_id}.guard"
            result_path.write_bytes(receipt)
            self.assertEqual(Installation._startup_outcome(prior, host), "rolled_back")

            (host / "rollback-reasons").mkdir(parents=True)
            (host / "rollback-reasons" / f"{req_id}.v1").write_bytes(
                _make_sidecar(req_id, receipt, "interrupted-update")
            )
            self.assertEqual(Installation._startup_outcome(prior, host), "rolled_back")

            result_path.write_bytes(receipt + b"reason\tinterrupted-update\n")
            with self.assertRaises(ValueError):
                Installation._startup_outcome(prior, host)


if __name__ == "__main__":
    unittest.main()
