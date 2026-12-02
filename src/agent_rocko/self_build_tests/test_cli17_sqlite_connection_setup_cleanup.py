"""CLI17: SQLite _connection() must close on setup PRAGMA failure across 6 stores."""

from __future__ import annotations

import importlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.comfy_workflow_recovery import ComfyWorkflowRecoveryJournal
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.remote_ingress import RemoteIngressAuthority
from agent_rocko.vme_application_services import VmeApplicationAuthority
from agent_rocko.vme_media_upload import VmeMediaUploadStore
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore


def _pragma_matches(sql: str, kind: str) -> bool:
    compact = "".join(sql.split()).upper()
    token = "".join(kind.split()).upper()
    return compact.startswith("PRAGMA" + token)


class _RecordingSqliteConnection:
    def __init__(self, real: sqlite3.Connection, inject_kind: str | None, inject_exc: BaseException | None) -> None:
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_inject_kind", inject_kind)
        object.__setattr__(self, "_inject_exc", inject_exc)
        object.__setattr__(self, "executed", [])
        object.__setattr__(self, "close_count", 0)
        object.__setattr__(self, "_closed", False)

    def execute(self, sql, *args, **kwargs):
        text = sql if isinstance(sql, str) else str(sql)
        self.executed.append(text)
        if self._inject_kind is not None and _pragma_matches(text, self._inject_kind):
            raise self._inject_exc
        return self._real.execute(sql, *args, **kwargs)

    def close(self) -> None:
        self.close_count += 1
        if not self._closed:
            self._real.close()
            object.__setattr__(self, "_closed", True)

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __setattr__(self, name, value) -> None:
        if name in {"executed", "close_count"} or name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        setattr(self._real, name, value)


def _make_job_document_store(root: Path) -> DurableJobDocumentStore:
    return DurableJobDocumentStore(root / "job-documents.sqlite3")


def _make_canvas_authority(root: Path) -> CanvasAuthority:
    return CanvasAuthority(root / "canvas.sqlite3")


def _make_comfy_recovery(root: Path) -> ComfyWorkflowRecoveryJournal:
    return ComfyWorkflowRecoveryJournal(root / "comfy-recovery.sqlite3")


def _make_remote_ingress(root: Path) -> RemoteIngressAuthority:
    return RemoteIngressAuthority(root / "remote-ingress.sqlite3")


def _make_vme_application(root: Path) -> VmeApplicationAuthority:
    return VmeApplicationAuthority(
        AgentRockoVmeProjectStore(root / "vme-state"),
        ProductArtifactStore(root / "vme-artifacts"),
        root / "vme-application.sqlite3",
    )


def _make_vme_media_upload(root: Path) -> VmeMediaUploadStore:
    return VmeMediaUploadStore(
        root / "media-uploads",
        ProductArtifactStore(root / "media-artifacts"),
        allowed_media_types=frozenset({"image/png"}),
        signature_matches=lambda _media_type, _payload: True,
    )


STORE_SPECS = (
    ("job_document_store", "agent_rocko.job_document_store", _make_job_document_store),
    ("canvas_authority", "agent_rocko.canvas_authority", _make_canvas_authority),
    ("comfy_workflow_recovery", "agent_rocko.comfy_workflow_recovery", _make_comfy_recovery),
    ("remote_ingress", "agent_rocko.remote_ingress", _make_remote_ingress),
    ("vme_application_services", "agent_rocko.vme_application_services", _make_vme_application),
    ("vme_media_upload", "agent_rocko.vme_media_upload", _make_vme_media_upload),
)

PRAGMA_KINDS = ("synchronous", "busy_timeout")


def _new_injected_exceptions() -> tuple[BaseException, ...]:
    return (
        sqlite3.OperationalError("database is locked"),
        KeyboardInterrupt("interrupted"),
    )


class Cli17SqliteConnectionSetupCleanupTests(unittest.TestCase):
    def _patch_connect(self, module, inject_kind: str | None, inject_exc: BaseException | None):
        original = module.sqlite3.connect
        state = {"proxy": None, "real": None}

        def wrapper(*args, **kwargs):
            real = original(*args, **kwargs)
            proxy = _RecordingSqliteConnection(real, inject_kind, inject_exc)
            state["real"] = real
            state["proxy"] = proxy
            return proxy

        return original, state, wrapper

    def _close_unclosed(self, state: dict) -> None:
        proxy = state.get("proxy")
        real = state.get("real")
        if real is None:
            return
        if proxy is None or not proxy._closed:
            try:
                real.close()
            except sqlite3.Error:
                pass
            if proxy is not None:
                object.__setattr__(proxy, "_closed", True)

    def _assert_setup_failure_closes(
        self,
        store,
        module_name: str,
        pragma_kind: str,
        injected: BaseException,
    ) -> None:
        module = importlib.import_module(module_name)
        original, state, wrapper = self._patch_connect(module, pragma_kind, injected)
        yielded = False
        caught: BaseException | None = None
        try:
            module.sqlite3.connect = wrapper
            try:
                with store._connection() as _connection:
                    yielded = True
            except BaseException as exc:
                caught = exc
        finally:
            module.sqlite3.connect = original
            self._close_unclosed(state)
        proxy = state["proxy"]
        self.assertIsNotNone(proxy)
        self.assertIs(caught, injected)
        self.assertFalse(yielded)
        self.assertEqual(proxy.close_count, 1)

    def test_setup_pragma_failures_close_once_without_yielding(self) -> None:
        for store_name, module_name, factory in STORE_SPECS:
            for pragma_kind in PRAGMA_KINDS:
                for injected in _new_injected_exceptions():
                    with self.subTest(
                        store=store_name,
                        pragma=pragma_kind,
                        exc=type(injected).__name__,
                    ):
                        temporary = tempfile.TemporaryDirectory()
                        try:
                            store = factory(Path(temporary.name))
                            self._assert_setup_failure_closes(
                                store, module_name, pragma_kind, injected
                            )
                        finally:
                            temporary.cleanup()

    def test_remote_ingress_busy_timeout_precedes_wal(self) -> None:
        module = importlib.import_module("agent_rocko.remote_ingress")
        original, state, wrapper = self._patch_connect(module, None, None)
        temporary = tempfile.TemporaryDirectory()
        yielded = False
        try:
            store = _make_remote_ingress(Path(temporary.name))
            module.sqlite3.connect = wrapper
            try:
                with store._connection() as _connection:
                    yielded = True
            finally:
                module.sqlite3.connect = original
                self._close_unclosed(state)
            proxy = state["proxy"]
            self.assertIsNotNone(proxy)
            self.assertTrue(yielded)
            self.assertEqual(proxy.close_count, 1)
            self.assertIn("PRAGMA busy_timeout = 5000", proxy.executed)
            self.assertIn("PRAGMA journal_mode = WAL", proxy.executed)
            busy_index = proxy.executed.index("PRAGMA busy_timeout = 5000")
            wal_index = proxy.executed.index("PRAGMA journal_mode = WAL")
            self.assertLess(busy_index, wal_index)
        finally:
            temporary.cleanup()


def test_cli17_sqlite_connection_setup_cleanup():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(
        Cli17SqliteConnectionSetupCleanupTests
    )
    result = unittest.TestResult()
    suite.run(result)
    if result.testsRun < 1:
        raise AssertionError("CLI17 sqlite connection cleanup tests did not run")
    if not result.wasSuccessful():
        details = []
        for case, traceback_text in list(result.failures) + list(result.errors):
            details.append(f"{case}\n{traceback_text}")
        raise AssertionError("\n".join(details))


if __name__ == "__main__":
    unittest.main()
