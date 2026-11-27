"""Maintain the installed implementation index outside startup and model requests."""
from contextlib import contextmanager
from functools import cached_property
import os
from pathlib import Path
import re
import threading
import time
import sqlite3

from .bounded_json import read_bounded_json
from .harness_settings_live import live_env
from .history_pages import encoded_size
from .implementation_graph import IMPLEMENTATION_ANALYSIS_VERSION, ImplementationGraphBusy


def _retained_paths(report):
    return [row["path"] for row in report.get("retained_differences", ())
            if isinstance(row, dict) and isinstance(row.get("path"), str)
            and row["path"].isprintable() and not str(row.get("reason", "")).startswith("not compared:")]


class SelfIndexMonitor:
    participant_id = "self-index"
    interval = 5
    metadata_interval = 300

    def __init__(self, fabric):
        self.fabric = fabric
        fabric.implementation_graph.state_provider = self.state
        self.next_metadata = 0.0
        self.stopping = threading.Event()
        self.worker = None
        self.building = False
        self.pending = False
        self.failure = None
        self.refresh_lock = threading.RLock()

    def revision(self):
        path = self.fabric.state_root / "application-updates" / "active.json"
        try:
            record = read_bounded_json(path, max_bytes=65536)
        except FileNotFoundError:
            return self.fabric.build_id
        if record.get("base_build_id") != self.fabric.build_id:
            return self.fabric.build_id
        revision = record.get("source_revision")
        if not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{64}", revision):
            raise ValueError("installed source revision is unreadable")
        return revision

    def start(self):
        if self.worker is None:
            self.pending = True
            try:
                self.worker = threading.Thread(name="ar-self-index", target=self._run, daemon=True)
                self.worker.start()
            except (OSError, RuntimeError) as exc:
                self.worker = None
                self.pending = False
                self.fail(exc)
        return self

    def stop(self):
        self.stopping.set()
        if self.worker is not None:
            self.worker.join(2)
        stopped = self.worker is None or not self.worker.is_alive()
        if stopped:
            self.fabric.implementation_graph.watch_publication = (None, None)
        return {"self_index_stopped": stopped}

    def fail(self, exc):
        if self.stopping.is_set():
            return
        reason = (str(exc) or type(exc).__name__)[:240]
        if self.failure is None:
            self.failure = reason
            self.fabric._implementation_refresh_error = type(exc).__name__
            self.fabric._emit(level="ERROR", event_type="awareness.implementation.refresh_failed",
                              message="Implementation index refresh failed.",
                              details={"reason": reason}, outcome="failed")

    @contextmanager
    def refresh(self):
        if not self.refresh_lock.acquire(blocking=False):
            raise ImplementationGraphBusy("implementation index refresh is already active")
        outer = not self.building
        self.building = True
        try:
            yield
            if outer:
                self.failure = None
        except ImplementationGraphBusy:
            raise
        except Exception as exc:
            self.fail(exc)
            raise
        finally:
            if outer:
                self.building = False
            self.refresh_lock.release()

    def _needs_refresh(self, graph, first):
        publication = graph.publication()
        generation = int(publication["generation"])
        if (first or self.revision() != publication.get("source_revision")
                or publication.get("analysis_version") != IMPLEMENTATION_ANALYSIS_VERSION
                or publication.get("reconciled_revision") != publication.get("source_revision")
                or publication.get("reconciled_generation") != str(generation)
                or graph.observed_changed_generation == generation):
            return True
        notification = graph.notification_state(generation)
        if notification is False or (notification is None and time.monotonic() < self.next_metadata):
            return False
        self.next_metadata = time.monotonic() + self.metadata_interval
        return graph.metadata_changed()

    def _run(self):
        first = True
        while not self.stopping.is_set():
            try:
                # Park after a failure. A successful explicit refresh clears it under refresh_lock.
                if not self.failure and not self.building:
                    graph = self.fabric.implementation_graph
                    graph.ensure_open()
                    if live_env("AR_HARNESS_SELF_INDEX", "self_index") == "on_demand":
                        first = True
                    else:
                        if self._needs_refresh(graph, first):
                            self.fabric.refresh_and_reconcile_capabilities()
                            self.next_metadata = time.monotonic() + self.metadata_interval
                        first = False
            except ImplementationGraphBusy:
                pass
            except Exception as exc:
                first = False
                self.fail(exc)
            finally:
                self.pending = False
            self.stopping.wait(self.interval)

    @cached_property
    def _retained_source_report(self):
        root = os.environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT")
        if not root:
            raise FileNotFoundError
        report = read_bounded_json(Path(root) / "retained-differences.json", max_bytes=65536)
        if not isinstance(report, dict) or not isinstance(report.get("retained_differences", []), list):
            raise ValueError("invalid retained source summary")
        return report

    def retained_source_note(self, *, model=False):
        try:
            report = self._retained_source_report
        except (OSError, ValueError, RecursionError):
            return None
        if report.get("startup_refusal") or report.get("checkout_conflict") is True:
            return None
        paths = _retained_paths(report)
        total = report.get("retained_total")
        exact_total = type(total) is int and len(paths) <= total <= 60000
        count = total if exact_total else len(paths)
        if not count:
            return None
        qualifier = "At least " if report.get("truncated") and not exact_total else ""
        files, verb = ("file", "differs") if count == 1 else ("files", "differ")
        message = (f"{qualifier}{count} {files} in your Agent Rocko folder {verb} from the installed app. "
                   "The installed app stays as it is until a full app update. No action is needed.")
        details = "See guardian-state/application-source/retained-details.json for the complete list."
        for shown in range(min(5, len(paths)) if model else len(paths), -1, -1):
            lines = [message, *paths[:shown]]
            if count > shown:
                lines.append(f"and {count - shown} more. {details}")
            elif qualifier:
                lines.append(details)
            note = "\n".join(lines)
            if not model or encoded_size(note) <= 600:
                return note
        return None

    def state(self, generation=None):
        graph = self.fabric.implementation_graph
        if not graph.is_open:
            if self.failure or graph.open_error:
                return f"failed: {self.failure or graph.open_error}. Use action refresh to retry."
            if self.building or self.pending:
                return "building. Index is opening. Wait and repeat this request."
            return "behind. Index has not opened. Use action refresh."
        try:
            meta = graph.publication()
        except (sqlite3.Error, OSError, RuntimeError) as exc:
            return f"failed: {str(exc)[:240]}. Use action refresh to retry."
        published = int(meta["generation"])
        empty = generation == 0 or published == 0 or meta.get("file_count") == "0"
        warning = " Index is empty; absence is not evidence." if empty else ""
        if self.failure:
            return f"failed: {self.failure}.{warning} Retry at next start or use action refresh."
        try:
            revision = self.revision()
        except (OSError, ValueError, AttributeError) as exc:
            return f"failed: cannot verify installed revision ({str(exc)[:120]}). Check active.json and refresh."
        notification = graph.notification_state(published)
        behind = (meta.get("reconciled_generation") != str(published) or meta.get("reconciled_revision") != revision
                  or notification or meta.get("analysis_version") != IMPLEMENTATION_ANALYSIS_VERSION
                  or meta.get("source_revision") != revision or graph.observed_changed_generation == published
                  or generation not in (None, published))
        if self.building or self.pending:
            return "building." + warning + " Results precede this refresh. Wait and repeat this request."
        if empty or behind:
            previous = meta.get("source_revision") or "unknown"
            return (f"behind (indexed revision {previous}, installed {revision})." + warning
                    + " Use action refresh and repeat the request.")
        state = f"current for revision {revision} (manifest {meta['manifest'][:16]})"
        if notification is not None:
            return state
        if self.worker is None or live_env("AR_HARNESS_SELF_INDEX", "self_index") == "on_demand":
            return state + ". This reader has no active source watch. Refresh to verify local edits."
        return state + f". Without a source watch, local metadata is checked every {self.metadata_interval // 60} minutes."
