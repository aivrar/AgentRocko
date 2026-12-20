"""storage-engine part 2 (storage design sections 2-3): the storage.manage capability over the cleanup engine.

One small service object, built once at start (cli.py serve block) with the engine's readers; nothing runs at start.
The Storage panel on Settings > System and Rocko's application.storage.manage tools call the same actions:

- inventory, plan, status: reads; no approval anywhere. inventory and plan run in the background (one at a time) and
  their answer is read with status, or waited for in the same call with wait_seconds (at most MAX_WAIT_SECONDS).
  A plan's item list stays here under its plan_id; answers carry counts, bytes and reason words, never paths, file
  names or artifact IDs.
- apply: an effect; it needs plan_id and that plan's review_sha256 and runs one plan once. It is taken from two
  places only: the page's own authenticated session (the person's click and confirm), and Rocko's effect tool after
  the person's approval card (a Full auto grant is refused: task_execution_authorization keeps this call for the card).
  Every other caller (a remote client, the command line, a Full auto grant) is refused.

One run at a time: a second inventory, plan or apply while one runs is answered storage.busy. A run is bounded in
time (RUN_DEADLINE_SECONDS, APPLY_DEADLINE_SECONDS); its last answer stays in memory until AR restarts.

Rework 3: the service is a shutdown participant (as the project copy clearing pass is). stop() ends a check or
preview at once (its time bound reads as passed) and an apply between items, never during one, and waits for it.
The engine adds what each removed item freed to the freed counter at once. Every apply writes LAST_RUN at the top of
the state root: "running" when it starts, and the whole account in a finally (who asked, categories, counts and bytes
freed, kept and failed by reason, whether it was cut short and why), so status after a restart shows what the last
cleanup did; a record still "running" after a restart means AR stopped before it could finish writing. A plan is
single-use: it is gone once its apply starts, even when that apply is cut short.

Giving disk space back to Windows (disk_shrink, owner decision 2026-11-24): shrink_status reads, per disk, what can come
back and how long a shrink takes; shrink leaves the person's request for the Windows guardian, from the same two places
as apply. A cleanup that frees space carries give_back, the offer, when enough can come back.

Round 4 (live check): inventory answers the cleanable categories only, in INVENTORY_DEADLINE_SECONDS; the
measured-only folders (cli-jobs, self-build, application-updates, own-tools-source) are shown from FOLDER_SIZES, their
last measured size with its time, and are measured again in a background thread of their own (never the runner, so
the buttons stay free) when the person asks (refresh_sizes) or the saved size is older than FOLDER_SIZES_MAX_AGE_MS,
each folder in FOLDER_BUDGET_SECONDS and the engine's entry bound. The automatic keeper (storage_keeper) runs its
categories through keeper_category: the engine's plan by the saved keep settings and apply on that plan, in this
runner, so a keeper pass and a page run never overlap.
"""
from __future__ import annotations

import inspect
import json
import os
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Mapping

from . import disk_shrink, storage_cleanup
from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceError,
)

STORAGE_CAPABILITY = "storage.manage"
READ_ACTIONS = frozenset({"inventory", "plan", "status", "shrink_status"})
EFFECT_ACTIONS = frozenset({"apply", "shrink"})
STORAGE_ACTIONS = READ_ACTIONS | EFFECT_ACTIONS
RUN_DEADLINE_SECONDS = 600.0  # plan: the engine stops and says incomplete past this.
INVENTORY_DEADLINE_SECONDS = 60.0  # inventory (cleanable categories only): past this its sizes are lower bounds.
FOLDER_BUDGET_SECONDS = 20.0  # One measured-only folder's walk; past it (or the entry bound) a lower bound.
FOLDER_SIZES_MAX_AGE_MS = 24 * 3600 * 1000  # A saved folder size older than this is measured again at a check.
FOLDER_SIZES = "storage-folder-sizes.json"  # At the top of the state root (harness_retention_preview.LOOSE).
KEEPER_LAST_RUN = "storage-keeper-last-run.json"  # The keeper's own last pass, also at the top of the state root.
STOP_WAIT_SECONDS = 5.0  # Keeper fix 4: stop() waits at most this long for its threads, all of them together.
RECORD_LOCK_SECONDS = 2.0  # Keeper fix 5: the record files' one lock is never waited on for longer than this.
REQUESTERS = ("page", "assistant", "keeper")
APPLY_DEADLINE_SECONDS = 900.0  # The retention preview's bound; items past it stay and say not_done_deadline.
MAX_WAIT_SECONDS = 30
MAX_PLANS = 8  # Plans kept for apply; the oldest goes first. A plan is also refused past the engine's age limit.
PLAN_ID_PREFIX = "storage-plan-"
LAST_RUN = "storage-last-run.json"  # At the top of the state root (harness_retention_preview.LOOSE).
MAX_LAST_RUN_BYTES = 65536
_FIELDS = {
    "inventory": {"action", "wait_seconds", "refresh_sizes"},
    "plan": {"action", "categories", "limits", "wait_seconds"},
    "status": {"action", "plan_id"},
    "apply": {"action", "plan_id", "review_sha256", "wait_seconds"},
    "shrink_status": {"action"},
    "shrink": {"action", "disks", "restart", "cancel", "automatic"},
}


FREED_MEANING = ("Space that cleanups have freed inside AR's disk file since this count began. The disk file itself "
                 "has not been made smaller by them: the space is reused for AR's own new files, and the Windows drive "
                 "gets it back only when the disk file is shrunk (Give disk space back to Windows, in the Storage "
                 "panel; action shrink).")


def freed_view(counter):
    """The freed counter as the page and Rocko read it, with what it means said plainly."""
    return {**(counter or {"readable": False}), "meaning": FREED_MEANING}


def _count(value) -> bool:
    return type(value) is int and 0 <= value < (1 << 63)


def _counts(value) -> bool:
    return isinstance(value, dict) and len(value) <= 64 and all(
        isinstance(key, str) and len(key) <= 120 and _count(number) for key, number in value.items())


def _optional(value, check) -> bool:
    return value is None or check(value)


_RUN_FIELDS = {
    "schema_version": lambda v: type(v) is int and v == 1,
    "state": lambda v: v in ("running", "ended"),
    "requested_by": lambda v: v in REQUESTERS,
    "plan_id": lambda v: _optional(v, lambda s: isinstance(s, str) and len(s) <= 64),
    "started_at_ms": _count,
    "categories": lambda v: isinstance(v, list) and len(v) <= 64 and all(c in storage_cleanup.CLEANABLE for c in v),
    # The account written when a run ends.
    "finished_at_ms": _count,
    "freed_bytes": _count,
    "cut_short": lambda v: type(v) is bool,
    "cut_reason": lambda v: _optional(v, lambda s: isinstance(s, str) and len(s) <= 80),
    "by_category": lambda v: isinstance(v, dict) and all(
        category in storage_cleanup.CLEANABLE and isinstance(row, dict) and set(row) == {
            "title", "deleted", "freed_bytes", "kept", "failed", "not_done"}
        and isinstance(row["title"], str) and _count(row["deleted"]) and _count(row["freed_bytes"])
        and _counts(row["kept"]) and _counts(row["failed"]) and _count(row["not_done"])
        for category, row in v.items()),
    # A keeper pass's own words.
    "trigger": lambda v: v in ("schedule", "disk_low"),
    "disk_low": lambda v: type(v) is bool,
    "free_bytes_before": lambda v: _optional(v, _count),
    "free_bytes_after": lambda v: _optional(v, _count),
    "min_free_bytes": _count,
    "categories_done": lambda v: isinstance(v, list) and len(v) <= 64 and all(
        c in storage_cleanup.CLEANABLE for c in v),
    "settings_unreadable": lambda v: type(v) is bool,
    "still_low": lambda v: type(v) is bool,
    "disk_low_words": lambda v: isinstance(v, str) and len(v) <= 300,
}
_RUN_STARTED = ("schema_version", "state", "requested_by", "plan_id", "started_at_ms", "categories")
_RUN_ENDED = _RUN_STARTED + ("finished_at_ms", "freed_bytes", "cut_short", "cut_reason", "by_category")


def valid_run_record(record) -> bool:
    """Keeper fix 6: a last-run record is used only when every field is one this code writes, of its type."""
    if not isinstance(record, dict) or not set(record) <= set(_RUN_FIELDS):
        return False
    needed = _RUN_ENDED if record.get("state") == "ended" else _RUN_STARTED
    return all(field in record for field in needed) and all(_RUN_FIELDS[key](value) for key, value in record.items())


def _takes_subdir_cache(measure) -> bool:
    """Whether an engine's folder_size takes subdir_cache (named, or passed on through **options)."""
    try:
        parameters = inspect.signature(measure).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(item.name == "subdir_cache" or item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters)


def valid_folder_size(value) -> bool:
    if not isinstance(value, dict) or not set(value) <= {"bytes", "complete", "entries", "seconds", "note",
                                                         "measured_at_ms"}:
        return False
    return (_optional(value.get("bytes"), _count) and type(value.get("complete")) is bool
            and _count(value.get("entries")) and _count(value.get("measured_at_ms"))
            and _optional(value.get("seconds"), lambda s: type(s) in (int, float) and 0 <= s < 1e9)
            and _optional(value.get("note"), lambda s: isinstance(s, str) and len(s) <= 200))


def items_words(count) -> str:
    return f"{count} item" if count == 1 else f"{count} items"


def size_words(value) -> str:
    """Bytes in plain words, as the page shows them (1024 steps, one decimal)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return "unknown size"
    size, unit = float(value), "bytes"
    for name in ("KB", "MB", "GB", "TB"):
        if size < 1024:
            break
        size, unit = size / 1024, name
    return f"{value} bytes" if unit == "bytes" else f"{size:.1f} {unit}"


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _thaw(value):
    from .contract_spine.json_value import thaw_json_value
    return thaw_json_value(value)


def _invalid(message: str) -> ApplicationServiceError:
    return ApplicationServiceError("storage.invalid_request", message, status=400)


def _wait(payload) -> int:
    value = payload.get("wait_seconds", 0)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_WAIT_SECONDS:
        raise _invalid(f"wait_seconds must be a whole number from 0 to {MAX_WAIT_SECONDS}")
    return value


def page_session(context) -> bool:
    """The page's own authenticated session (server_application_services._local_operator's rule)."""
    principal = context.principal
    return (principal.authenticated and not principal.remote and principal.transport == "http"
            and principal.principal_id.startswith("first-party-ui:") and context.mediated_workload_id is None)


def approved_model_call(context) -> bool:
    """Rocko's effect tool after the person's card: the host's mediated call, not a Full auto grant."""
    principal = context.principal
    return (principal.transport == "internal" and context.mediated_tool_call is True
            and context.mediated_workload_id is not None and context.task_grant is None)


class StorageBusy(Exception):
    pass


class StorageService:
    """The engine's three calls behind one runner, and a shutdown participant; see the module note."""

    participant_id = "storage-cleanup"

    def __init__(self, state_root, artifact_store, owner_state, *, engine=storage_cleanup, log=None,
                 run_deadline_seconds=RUN_DEADLINE_SECONDS, apply_deadline_seconds=APPLY_DEADLINE_SECONDS):
        self.state_root = Path(state_root)
        if not self.state_root.is_dir():
            raise ValueError("The state root is not a folder")
        self.artifact_store, self.owner_state, self.engine, self.log = artifact_store, owner_state, engine, log
        self.run_deadline_seconds, self.apply_deadline_seconds = run_deadline_seconds, apply_deadline_seconds
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._running: dict | None = None
        self._run = 0
        self._last: dict[str, dict] = {}
        self._error: dict | None = None
        self._plans: OrderedDict[str, dict] = OrderedDict()
        self._stopping = threading.Event()
        self._sizing: threading.Thread | None = None
        self._sizes_lock = threading.Lock()  # One writer of FOLDER_SIZES at a time.
        self._subdir_cache: dict = {}  # Settled folders' sizes between measures (storage_cleanup.SIZE_CACHE_FOLDERS).
        self.keeper = None  # The automatic keeper, once storage_keeper starts it; status shows its state.
        self.keeper_pass_running = False  # Set by the keeper for a whole pass (its record says "running").
        self._files_lock = threading.Lock()  # Keeper fix 5: the one writer path of every record file.
        self._noted: set[str] = set()  # Record files already noted as invalid since this start.

    stop_wait_seconds = STOP_WAIT_SECONDS

    def stop(self):
        """Shutdown: no new run; a check or preview ends at once, an apply after its current item. Waits for them at
        most stop_wait_seconds in all (keeper fix 4); a thread still in its item then is a daemon thread that ends
        with its item or with the process, and the answer says so."""
        self._stopping.set()
        with self._lock:
            threads = [thread for thread in (self._thread, self._sizing) if thread is not None]
        ends = time.monotonic() + self.stop_wait_seconds
        for thread in threads:
            thread.join(max(ends - time.monotonic(), 0.0))
        left = [thread.name for thread in threads if thread.is_alive()]
        return {"storage_cleanup_stopped": not left, **({"still_in_an_item": left} if left else {})}

    def _clock(self):
        """The engine's time bound reads as passed once AR is stopping, so a check or preview ends at once."""
        return float("inf") if self._stopping.is_set() else time.monotonic()

    # --- the last cleanup's record ------------------------------------------------------------------------------

    def _write_file(self, name, record):
        """The one writer of the record files (keeper fix 5): under one lock, through a temporary file of its own
        name, removed again when the write fails."""
        path = self.state_root / name
        data = json.dumps(record, sort_keys=True).encode("utf-8")
        if len(data) > MAX_LAST_RUN_BYTES:
            raise OSError("the storage record exceeds its bound")
        if not self._files_lock.acquire(timeout=RECORD_LOCK_SECONDS):
            raise OSError("the storage record files are busy")
        temporary = path.with_name(f"{name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
        try:
            with open(temporary, "xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
            self._files_lock.release()
        self._noted.discard(name)

    def _bad_record(self, name):
        """A record file that is not one this code writes: read as none, noted once per start, replaced next run."""
        if name in self._noted:
            return
        self._noted.add(name)
        try:
            from .log_failure_note import note_failure
            note_failure("storage.record_invalid", f"The storage record {name} is not valid; it is read as no record "
                         "and replaced by the next run.", component="storage.manage", error=ValueError(name),
                         code="storage_record_invalid")
        except Exception:  # noqa: BLE001 - a log row never changes the answer
            pass

    def _write_last_run(self, record):
        """LAST_RUN; a keeper pass's record also goes to KEEPER_LAST_RUN, so the page can say what the keeper last
        did even after a later cleanup from the page."""
        self._write_file(LAST_RUN, record)
        if record.get("requested_by") == "keeper":
            self._write_file(KEEPER_LAST_RUN, record)

    def keeper_last_run(self):
        return self.last_run(KEEPER_LAST_RUN)

    def last_run(self, name=LAST_RUN):
        """The last cleanup's record as saved, or None. One still "running" while no apply or keeper pass runs here
        was cut short by AR stopping before it could write its account."""
        try:
            with open(self.state_root / name, "rb") as stream:
                record = json.loads(stream.read(MAX_LAST_RUN_BYTES + 1).decode("utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, UnicodeError, RecursionError):
            record = None
        if not valid_run_record(record):
            self._bad_record(name)
            return None
        with self._lock:
            if record.get("requested_by") == "keeper":
                running = self.keeper_pass_running
            else:
                running = self._running is not None and self._running["action"] == "apply"
        if record.get("state") == "running" and not running:
            record = {**record, "state": "ended", "cut_short": True, "cut_reason": "ar_stopped"}
        return {"readable": True, **record}

    # --- the runner -----------------------------------------------------------------------------------------------

    def _start(self, action, work):
        with self._lock:
            if self._stopping.is_set():
                raise ApplicationServiceError("storage.stopping", "Agent Rocko is stopping; storage runs start again "
                                              "after the next start.", status=503)
            if self._thread is not None and self._thread.is_alive():
                raise StorageBusy((self._running or {"action": "run"})["action"])
            self._run += 1
            run = self._run
            self._running = {"action": action, "started_at_ms": _now_ms(), "run": run}

            def body():
                try:
                    view, error = work(), None
                except storage_cleanup.StorageCleanupConflict as failure:
                    view, error = None, {"code": "storage.plan_changed", "message": str(failure)[:300]}
                except ValueError as failure:
                    view, error = None, {"code": "storage.invalid_request", "message": str(failure)[:300]}
                except Exception as failure:  # noqa: BLE001 - shown to the page and Rocko; the run ends
                    view, error = None, {"code": "storage.failed", "message": type(failure).__name__}
                    self._note(action, failure)
                with self._lock:
                    if view is not None:
                        self._last[action] = {**view, "run": run, "finished_at_ms": _now_ms()}
                    self._error = None if error is None else {**error, "action": action, "run": run,
                                                              "at_ms": _now_ms()}
                    self._running = None
            self._thread = threading.Thread(target=body, name=f"storage-{action}", daemon=True)
            self._thread.start()
            return run, self._thread

    def _note(self, action, failure):
        try:
            from .log_failure_note import note_failure
            note_failure("storage.manage.failed", f"A storage {action} stopped with an error; nothing more was done.",
                         component="storage.manage", error=failure, code="storage_run_failed")
        except Exception:  # noqa: BLE001 - a log row never changes the answer
            pass

    def _answer(self, action, run, thread, wait):
        if wait:
            thread.join(wait)
        with self._lock:
            last = self._last.get(action)
            error = self._error
            done = self._running is None or self._running["run"] != run
        answer = {"schema_version": 1, "action": action, "run": run, "running": not done, "mutates": action == "apply"}
        if done and last is not None and last["run"] == run:
            answer["result"] = last
        elif done and error is not None and error["run"] == run:
            answer["error"] = error
        else:
            answer["note"] = "Running in the background; read it with {\"action\":\"status\"}."
        return answer

    # --- the actions ----------------------------------------------------------------------------------------------

    # --- the measured-only folders (round 4) ------------------------------------------------------------------------

    folder_budget_seconds = FOLDER_BUDGET_SECONDS
    inventory_deadline_seconds = INVENTORY_DEADLINE_SECONDS

    def _saved_folder_sizes(self):
        try:
            with open(self.state_root / FOLDER_SIZES, "rb") as stream:
                saved = json.loads(stream.read(MAX_LAST_RUN_BYTES + 1).decode("utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, UnicodeError, RecursionError):
            saved = None
        if not (isinstance(saved, dict) and set(saved) == {"schema_version", "folders"}
                and saved["schema_version"] == 1 and isinstance(saved["folders"], dict)
                and all(category in storage_cleanup.INVENTORY_ONLY and valid_folder_size(value)
                        for category, value in saved["folders"].items())):
            self._bad_record(FOLDER_SIZES)
            return {}
        return dict(saved["folders"])

    def folder_sizes(self):
        """{measuring, folders: {category: {bytes, complete, entries, seconds, measured_at_ms}}}: the last measured
        sizes as saved; a folder never measured is absent. complete False: bytes is a lower bound."""
        with self._lock:
            measuring = self._sizing is not None and self._sizing.is_alive()
        return {"measuring": measuring, "folders": self._saved_folder_sizes(),
                "budget_seconds_each": self.folder_budget_seconds, "max_age_ms": FOLDER_SIZES_MAX_AGE_MS}

    def _size_folders(self, refresh):
        """Start the background measure of the measured-only folders when asked or when a saved size is missing or
        old. Never the runner: a check, preview or cleanup can run meanwhile. One at a time; a stop ends it. True when
        a measure is going on after this call."""
        saved = self._saved_folder_sizes()
        now = _now_ms()
        chosen = [category for category in storage_cleanup.INVENTORY_ONLY
                  if refresh or not (category in saved
                                     and 0 <= now - saved[category]["measured_at_ms"] < FOLDER_SIZES_MAX_AGE_MS)]
        with self._lock:
            if self._sizing is not None and self._sizing.is_alive():
                return True
            if self._stopping.is_set() or not chosen:
                return False
            if refresh:
                self._subdir_cache.clear()  # A manual refresh re-walks settled folders too: deep edits show at once.
            cached = {"subdir_cache": self._subdir_cache} if _takes_subdir_cache(self.engine.folder_size) else {}

            def body():
                for category in chosen:  # Only the missing or old ones, unless asked for all.
                    if self._stopping.is_set():
                        return
                    try:
                        measured = self.engine.folder_size(self.state_root, category,
                                                           deadline_seconds=self.folder_budget_seconds,
                                                           clock=self._clock, **cached)
                    except Exception as error:  # noqa: BLE001 - the next folder is still measured
                        self._note("folder size", error)
                        continue
                    if self._stopping.is_set():
                        return  # Cut by the stop, not by its budget: the saved size stays as it was.
                    with self._sizes_lock:
                        folders = self._saved_folder_sizes()
                        folders[category] = {**measured, "measured_at_ms": _now_ms()}
                        try:
                            self._write_file(FOLDER_SIZES, {"schema_version": 1, "folders": folders})
                        except OSError as error:
                            self._note("folder size", error)
            self._sizing = threading.Thread(target=body, name="storage-folder-sizes", daemon=True)
            self._sizing.start()
        return True

    def _with_folder_sizes(self, rows, measuring):
        saved = self._saved_folder_sizes()
        shown = []
        for row in rows:
            if row.get("measured") is False:
                last = saved.get(row["id"])
                row = {**row, "measuring": measuring}
                if last is not None:
                    row.update({"bytes": last.get("bytes"), "size_complete": bool(last.get("complete")),
                                "measured_at_ms": last["measured_at_ms"], "size_from": "last_measured"})
                else:
                    row["size_from"] = "not_measured_yet"
            shown.append(row)
        return shown

    def inventory(self, wait=0, refresh_sizes=False):
        if not isinstance(refresh_sizes, bool):
            raise ValueError("refresh_sizes must be true or false")

        def work():
            value = self.engine.inventory(self.state_root, artifact_store=self.artifact_store,
                                          owner_state=self.owner_state,
                                          deadline_seconds=self.inventory_deadline_seconds, clock=self._clock,
                                          measure_folders=False)
            measuring = self._size_folders(refresh_sizes)
            view = {key: value[key] for key in ("complete", "seconds", "no_generation_record", "settings",
                                                 "free_bytes")}
            view["categories"] = self._with_folder_sizes(value["categories"], measuring)
            view["freed_by_cleanups"] = freed_view(value["freed_since_shrink"])
            view["folder_sizes_note"] = (
                "Measured-only folders show their last measured size and when (measured_at_ms); they are measured "
                "again in the background " + ("now" if measuring else "when older than a day or when asked with "
                                              "refresh_sizes true") + "; read status for the new sizes.")
            return view
        run, thread = self._start("inventory", work)
        return self._answer("inventory", run, thread, wait)

    def plan(self, categories=None, limits=None, wait=0):
        chosen = storage_cleanup._categories(categories)  # Checked now, so a wrong request is answered at once.
        checked = storage_cleanup._limits(limits)
        if storage_cleanup.IMPORTED in chosen and (checked is None or checked["older_than_days"] is None):
            raise ValueError("Your own uploaded files (media.imported) are planned only with older_than_days")

        def work():
            value = self.engine.plan(self.state_root, list(chosen), limits, artifact_store=self.artifact_store,
                                     owner_state=self.owner_state, deadline_seconds=self.run_deadline_seconds,
                                     clock=self._clock)
            plan_id = PLAN_ID_PREFIX + secrets.token_hex(16)
            with self._lock:
                self._plans[plan_id] = value
                while len(self._plans) > MAX_PLANS:
                    self._plans.popitem(last=False)
            return plan_view(plan_id, value)
        run, thread = self._start("plan", work)
        return self._answer("plan", run, thread, wait)

    def _plan(self, plan_id):
        if not isinstance(plan_id, str) or not plan_id.startswith(PLAN_ID_PREFIX) or len(plan_id) > 64:
            raise _invalid("plan_id must be the plan_id a plan returned")
        with self._lock:
            value = self._plans.get(plan_id)
        if value is None:
            raise ApplicationServiceError("storage.plan_unknown", "No such storage plan: it was never made, was "
                                          "already applied, or AR restarted since. Make a new plan.", status=404)
        created = value["basis"]["created_at_ns"]
        if time.time_ns() - created > storage_cleanup.PLAN_MAX_AGE_NS:
            raise ApplicationServiceError("storage.plan_expired", "This storage plan is older than an hour; make a "
                                          "new plan and check it again.", status=409)
        return value

    def apply(self, plan_id, review_sha256, wait=0, requested_by="page"):
        value = self._plan(plan_id)
        if not isinstance(review_sha256, str) or review_sha256 != value["review_sha256"]:
            raise ApplicationServiceError("storage.plan_changed", "review_sha256 is not this plan's hash; nothing "
                                          "was removed. Read the plan again and use its own hash.", status=409)

        def work():
            with self._lock:
                taken = self._plans.pop(plan_id, None)  # One plan runs once.
            if taken is None:
                raise storage_cleanup.StorageCleanupConflict("The storage plan was already applied; plan again")
            totals, result, failure = {}, None, None
            record = {"schema_version": 1, "state": "running", "requested_by": requested_by, "plan_id": plan_id,
                      "started_at_ms": _now_ms(), "categories": list(taken["basis"]["categories"])}
            try:
                self._write_last_run(record)
            except OSError as error:  # The cleanup still runs; its account is tried again at the end.
                self._note("record", error)
            try:
                result = self.engine.apply(self.state_root, taken, review_sha256, artifact_store=self.artifact_store,
                                           owner_state=self.owner_state, log=self.log,
                                           deadline_seconds=self.apply_deadline_seconds,
                                           stop_check=self._stopping.is_set, totals=totals)
                view = apply_view(plan_id, result)
                # Everything a cleanup removes is under the state root, on the main disk.
                note = disk_shrink.delete_note("app", state_root=self.state_root) if result["freed_bytes"] else None
                return {**view, "give_back": note} if note else view
            except BaseException as error:
                failure = error
                raise
            finally:
                try:
                    self._write_last_run(last_run_record(record, totals, result, failure))
                except OSError as error:
                    self._note("record", error)
        run, thread = self._start("apply", work)
        return self._answer("apply", run, thread, wait)

    def keeper_category(self, categories, totals, deadline_seconds, stop_check):
        """One keeper step in this runner: the engine's plan by the saved keep settings (limits None) for these
        categories (all generated media are one step, so a size cap is applied once across them, keeper fix 1), then
        apply on that exact plan; nothing else. Returns its view; StorageBusy while another run goes on.
        stop_check: the keeper's stop or new work, asked with AR's stop before each item; the plan's time bound reads
        as passed then. Waits for the step, but once a stop is asked at most stop_wait_seconds more (fix 4)."""
        categories = list(categories)
        if not categories or any(category not in storage_cleanup.CLEANABLE or category == storage_cleanup.IMPORTED
                                 for category in categories):
            raise ValueError("The keeper plans cleanable categories only, never media.imported")

        def stopped():
            return self._stopping.is_set() or bool(stop_check())

        def clock():
            return float("inf") if stopped() else time.monotonic()

        def work():
            value = self.engine.plan(self.state_root, categories, None, artifact_store=self.artifact_store,
                                     owner_state=self.owner_state, deadline_seconds=deadline_seconds, clock=clock)
            truncated = bool(value.get("truncated"))
            view = {"categories": categories, "planned": value["total_count"], "planned_bytes": value["total_bytes"],
                    "settings_unreadable": value["settings_unreadable"], "applied": False, "freed_bytes": 0,
                    "stopped": stopped() or truncated}
            if value["settings_unreadable"] or not value["total_count"] or stopped():
                return view
            result = self.engine.apply(self.state_root, value, value["review_sha256"],
                                       artifact_store=self.artifact_store, owner_state=self.owner_state,
                                       log=self.log, deadline_seconds=deadline_seconds, stop_check=stopped,
                                       totals=totals)
            return {**view, "applied": True, "freed_bytes": result["freed_bytes"],
                    "stopped": bool(result.get("stopped")) or truncated}
        run, thread = self._start("keeper", work)
        stop_seen = None
        while thread.is_alive():
            thread.join(0.2)
            if stop_seen is None and stopped():
                stop_seen = time.monotonic()
            if stop_seen is not None and time.monotonic() - stop_seen > self.stop_wait_seconds:
                return {"categories": categories, "planned": 0, "planned_bytes": 0, "settings_unreadable": False,
                        "applied": False, "freed_bytes": 0, "stopped": True, "left_in_an_item": True}
        with self._lock:
            last, error = self._last.get("keeper"), self._error
        if last is not None and last["run"] == run:
            return last
        raise RuntimeError((error or {}).get("message") or "the keeper's step did not finish")

    def _switch(self):
        from .storage_keeper import read_switch  # Here, not at the top: storage_keeper imports this module.
        return read_switch(self.state_root)

    def status(self, plan_id=None):
        with self._lock:
            running = None if self._running is None else {
                key: self._running[key] for key in ("action", "started_at_ms", "run")}
            last = {action: self._last.get(action) for action in ("inventory", "plan", "apply")}
            error = self._error
            plan = None if plan_id is None else self._plans.get(plan_id)
        answer = {"schema_version": 1, "running": running, "last_inventory": last["inventory"],
                  "last_plan": last["plan"], "last_apply": last["apply"], "last_error": error,
                  "last_run": self.last_run(),
                  "keep_settings": self.engine.read_keep_settings(self.state_root),
                  # storage-keep: what an unset value means, and the automatic cleanup's switch even when it is not
                  # running here (true, false, or null when the settings cannot be read).
                  "keep_defaults": dict(storage_cleanup.KEEP_DEFAULTS),
                  "automatic_cleanup": self._switch(),
                  "freed_by_cleanups": freed_view(self.engine.freed_since_shrink(self.state_root)),
                  "folder_sizes": self.folder_sizes(),
                  "keeper": None if self.keeper is None else self.keeper.view(),
                  "categories": [{"id": category, "title": storage_cleanup.TITLES[category],
                                  "cleanable": category in storage_cleanup.CLEANABLE,
                                  # The person chooses it: the page starts it unticked.
                                  "chosen_only": category in storage_cleanup.CHOSEN_ONLY,
                                  **({"why_not_cleaned": storage_cleanup.INVENTORY_ONLY[category]}
                                     if category in storage_cleanup.INVENTORY_ONLY else {}),
                                  **({"about": storage_cleanup.ABOUT[category]}
                                     if category in storage_cleanup.ABOUT else {})}
                                 for category in storage_cleanup.CATEGORIES],
                  "mutates": False}
        if plan_id is not None:
            if plan is None:
                answer["plan"] = None
                answer["plan_note"] = "No such plan now: never made, already applied, or AR restarted since."
            else:
                answer["plan"] = plan_view(plan_id, plan)
        return answer


def plan_view(plan_id: str, value: Mapping[str, Any]) -> dict:
    """What a plan shows: counts, bytes and reason words. The item list stays in the service."""
    created_ms = value["basis"]["created_at_ns"] // 1_000_000
    summary = {category: {**numbers, "title": storage_cleanup.TITLES[category],
                          **({"about": storage_cleanup.ABOUT[category]} if category in storage_cleanup.ABOUT else {})}
               for category, numbers in value["summary"].items()}
    imported = storage_cleanup.IMPORTED in value["summary"]
    return {"plan_id": plan_id, "review_sha256": value["review_sha256"], "created_at_ms": created_ms,
            "expires_at_ms": created_ms + storage_cleanup.PLAN_MAX_AGE_NS // 1_000_000,
            "categories": list(value["basis"]["categories"]), "limits": value["basis"]["limits"],
            "summary": summary, "total_count": value["total_count"], "total_bytes": value["total_bytes"],
            "truncated": value["truncated"], "rows": value["rows"], "not_cleanable": value["not_cleanable"],
            "settings_unreadable": value["settings_unreadable"], "includes_imported": imported,
            "choice_words": choice_words(value["basis"]["limits"]),
            "card_words": card_words(value["summary"], value["total_count"], value["total_bytes"], imported)}


def choice_words(limits) -> str:
    """Which of the page's three choices a plan used, in words (round 4: Rocko echoes it)."""
    if limits is None:
        return "By the keep settings (limits null): only what the saved keep settings allow."
    days, cap = limits.get("older_than_days"), limits.get("max_total_gb")
    parts = []
    if days == 0:
        parts.append("Everything that is not protected (older_than_days 0)")
    elif days is not None:
        parts.append(f"Older than {days:g} days (older_than_days {days:g})")
    if cap is not None:
        parts.append(f"generated media down to {cap:g} GB in total (max_total_gb {cap:g})")
    return "; ".join(parts) + ", whatever the keep settings say."


def card_words(summary, total_count, total_bytes, imported) -> str:
    """The plain words the approval card and the page's confirm show."""
    parts = [f"{storage_cleanup.TITLES[category]}: {items_words(numbers['count'])}, {size_words(numbers['bytes'])}"
             + (f" ({storage_cleanup.ABOUT[category].rstrip('.')})" if category in storage_cleanup.ABOUT else "")
             for category, numbers in summary.items() if numbers["count"]]
    words = (f"Remove {items_words(total_count)} ({size_words(total_bytes)}): " + "; ".join(parts) + "."
             if total_count else "Nothing would be removed.")
    if imported:
        words += " This includes your own uploaded files."
    return words


def last_run_record(started: Mapping[str, Any], totals: Mapping[str, Any], result, failure) -> dict:
    """The account an apply leaves behind, finished or not: counts, bytes and reason words, no item names."""
    by_category = {category: {"title": storage_cleanup.TITLES[category], **{
        key: total[key] for key in ("deleted", "freed_bytes", "kept", "failed", "not_done")}}
        for category, total in totals.items()}
    not_done = sum(total["not_done"] for total in totals.values())
    if failure is not None:
        reason = "error:" + type(failure).__name__
    elif result is not None and result.get("stopped"):
        reason = "ar_stopping"
    elif not_done:
        reason = "time_limit"
    else:
        reason = None
    return {**started, "state": "ended", "finished_at_ms": _now_ms(), "by_category": by_category,
            "freed_bytes": sum(total["freed_bytes"] for total in totals.values()),
            "cut_short": reason is not None, "cut_reason": reason}


def apply_view(plan_id: str, result: Mapping[str, Any]) -> dict:
    """What an apply shows: per category deleted, freed, kept and failed by reason. No item IDs or names."""
    categories = {category: {"title": storage_cleanup.TITLES[category], **{
        key: total[key] for key in ("deleted", "freed_bytes", "kept", "failed", "not_done")}}
        for category, total in result["categories"].items()}
    return {"plan_id": plan_id, "review_sha256": result["review_sha256"], "freed_bytes": result["freed_bytes"],
            "categories": categories, "freed_by_cleanups": freed_view(result["freed_since_shrink"]),
            "counter_problem": result["counter_problem"], "stopped": result.get("stopped", False),
            "seconds": result["seconds"]}


def build_storage_application_service_binding(service: StorageService | None, *,
                                              unavailable_reason: str | None = None) -> ApplicationServiceBinding:
    """The storage.manage binding. With no service, the capability says unavailable and why."""

    def status():
        if service is None:
            return ApplicationCapabilityStatus(
                STORAGE_CAPABILITY, "unavailable", "blocked", "blocked", False,
                reason=unavailable_reason or "Storage cleanup could not be prepared at start")
        return ApplicationCapabilityStatus(STORAGE_CAPABILITY, "available", "ready", "qualified_with_limits", True,
                                           reason="Storage inventory, plans and reviewed cleanup")

    def handle(context, payload):
        if service is None:
            raise ApplicationServiceError("storage.unavailable", unavailable_reason or "Storage cleanup is unavailable",
                                          status=503)
        payload = _thaw(payload)
        action = payload.get("action", "status")
        if not isinstance(action, str) or action not in STORAGE_ACTIONS:
            raise ApplicationServiceError("storage.action_unsupported", "Storage actions are inventory, plan, status, "
                                          "apply, shrink_status and shrink", status=400)
        unknown = set(payload) - _FIELDS[action]
        if unknown:
            raise _invalid(f"{action} does not take: {', '.join(sorted(unknown))}")
        try:
            if action == "status":
                plan_id = payload.get("plan_id")
                if plan_id is not None and not isinstance(plan_id, str):
                    raise _invalid("plan_id must be text")
                return service.status(plan_id)
            if action == "inventory":
                return service.inventory(_wait(payload), payload.get("refresh_sizes", False))
            if action == "plan":
                return service.plan(payload.get("categories"), payload.get("limits"), _wait(payload))
            if action == "shrink_status":
                return disk_shrink.status(state_root=service.state_root)
            if action == "shrink":
                if not (page_session(context) or approved_model_call(context)):
                    raise ApplicationServiceError(
                        "storage.shrink_not_allowed", "Giving disk space back to Windows is asked for only from the "
                        "Storage panel on this computer or by Rocko after the person approves its card; Full auto, "
                        "remote clients and the command line cannot ask for it.", status=403)
                return disk_shrink.request(disks=payload.get("disks"), restart=payload.get("restart", False),
                                           cancel=payload.get("cancel", False), automatic=payload.get("automatic"),
                                           state_root=service.state_root)
            if not (page_session(context) or approved_model_call(context)):
                raise ApplicationServiceError(
                    "storage.apply_not_allowed", "A cleanup runs only from the Storage panel on this computer or from "
                    "Rocko after the person approves its card; Full auto, remote clients and the command line cannot "
                    "run it.", status=403)
            if "plan_id" not in payload or "review_sha256" not in payload:
                raise _invalid("apply needs plan_id and review_sha256 from a plan")
            return service.apply(payload["plan_id"], payload["review_sha256"], _wait(payload),
                                 requested_by="page" if page_session(context) else "assistant")
        except StorageBusy as busy:
            what = "the automatic cleanup" if busy.args[0] == "keeper" else f"a storage {busy.args[0]}"
            raise ApplicationServiceError("storage.busy", f"{what[0].upper()}{what[1:]} is running; wait for it to "
                                          "finish (read status), then ask again.", status=409) from None
        except ValueError as error:
            raise _invalid(str(error)[:300]) from None

    return ApplicationServiceBinding(STORAGE_CAPABILITY, handle, status, actions=STORAGE_ACTIONS)


def build_storage_application_service_bindings(state_root, *, artifact_store, operation_directory, hosted_media,
                                                other_owners=()):
    """Built once in the serve block: (bindings, service). The service is a shutdown participant; None when it could
    not be built. A failure here never stops the start: the capability says unavailable and why. other_owners (piece
    4): more owner-state readers (creator productions, speech batches), combined with the two above."""
    try:
        owner_state = storage_cleanup.combine_owner_states(
            storage_cleanup.operation_directory_owner_state(operation_directory),
            storage_cleanup.hosted_media_owner_state(hosted_media), *other_owners)
        if artifact_store is None or operation_directory is None:
            raise ValueError("no artifact store or operation directory")
        service = StorageService(state_root, artifact_store, owner_state)
    except Exception as error:  # noqa: BLE001 - the start goes on
        return (build_storage_application_service_binding(
            None, unavailable_reason=f"Storage cleanup could not be prepared at start ({type(error).__name__}: "
                                     f"{str(error)[:120]})"),), None
    return (build_storage_application_service_binding(service),), service


__all__ = ["EFFECT_ACTIONS", "READ_ACTIONS", "STORAGE_ACTIONS", "STORAGE_CAPABILITY", "StorageService",
           "apply_view", "build_storage_application_service_binding", "build_storage_application_service_bindings",
           "card_words", "choice_words", "freed_view", "items_words", "last_run_record", "plan_view", "size_words",
           "valid_folder_size", "valid_run_record", "FOLDER_SIZES", "KEEPER_LAST_RUN", "LAST_RUN"]
