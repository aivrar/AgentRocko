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
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Mapping

from . import storage_cleanup
from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceError,
)

STORAGE_CAPABILITY = "storage.manage"
READ_ACTIONS = frozenset({"inventory", "plan", "status"})
EFFECT_ACTIONS = frozenset({"apply"})
STORAGE_ACTIONS = READ_ACTIONS | EFFECT_ACTIONS
RUN_DEADLINE_SECONDS = 600.0  # inventory and plan: the engine stops and says incomplete past this.
APPLY_DEADLINE_SECONDS = 900.0  # The retention preview's bound; items past it stay and say not_done_deadline.
MAX_WAIT_SECONDS = 30
MAX_PLANS = 8  # Plans kept for apply; the oldest goes first. A plan is also refused past the engine's age limit.
PLAN_ID_PREFIX = "storage-plan-"
LAST_RUN = "storage-last-run.json"  # At the top of the state root (harness_retention_preview.LOOSE).
MAX_LAST_RUN_BYTES = 65536
_FIELDS = {
    "inventory": {"action", "wait_seconds"},
    "plan": {"action", "categories", "limits", "wait_seconds"},
    "status": {"action", "plan_id"},
    "apply": {"action", "plan_id", "review_sha256", "wait_seconds"},
}


def size_words(value) -> str:
    """Bytes in plain words, as the page shows them (1024 steps, one decimal)."""
    if not isinstance(value, int) or value < 0:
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

    def stop(self):
        """Shutdown: no new run; a check or preview ends at once, an apply after its current item. Waits for it."""
        self._stopping.set()
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join()
        return {"storage_cleanup_stopped": True}

    def _clock(self):
        """The engine's time bound reads as passed once AR is stopping, so a check or preview ends at once."""
        return float("inf") if self._stopping.is_set() else time.monotonic()

    # --- the last cleanup's record ------------------------------------------------------------------------------

    def _write_last_run(self, record):
        path = self.state_root / LAST_RUN
        temporary = path.with_name(LAST_RUN + ".tmp")
        data = json.dumps(record, sort_keys=True).encode("utf-8")
        if len(data) > MAX_LAST_RUN_BYTES:
            raise OSError("the storage run record exceeds its bound")
        with open(temporary, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)

    def last_run(self):
        """The last cleanup's record as saved, or None. One still "running" while no apply runs here was cut short by
        AR stopping before it could write its account."""
        try:
            with open(self.state_root / LAST_RUN, "rb") as stream:
                record = json.loads(stream.read(MAX_LAST_RUN_BYTES + 1).decode("utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, UnicodeError):
            return {"readable": False}
        if not isinstance(record, dict) or record.get("schema_version") != 1:
            return {"readable": False}
        with self._lock:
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

    def inventory(self, wait=0):
        def work():
            value = self.engine.inventory(self.state_root, artifact_store=self.artifact_store,
                                          owner_state=self.owner_state, deadline_seconds=self.run_deadline_seconds,
                                          clock=self._clock)
            return {key: value[key] for key in ("categories", "complete", "seconds", "no_generation_record",
                                                 "settings", "free_bytes", "freed_since_shrink")}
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
                return apply_view(plan_id, result)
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
                  "freed_since_shrink": self.engine.freed_since_shrink(self.state_root),
                  "categories": [{"id": category, "title": storage_cleanup.TITLES[category],
                                  "cleanable": category in storage_cleanup.CLEANABLE,
                                  **({"why_not_cleaned": storage_cleanup.INVENTORY_ONLY[category]}
                                     if category in storage_cleanup.INVENTORY_ONLY else {})}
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
    summary = {category: {**numbers, "title": storage_cleanup.TITLES[category]}
               for category, numbers in value["summary"].items()}
    imported = storage_cleanup.IMPORTED in value["summary"]
    return {"plan_id": plan_id, "review_sha256": value["review_sha256"], "created_at_ms": created_ms,
            "expires_at_ms": created_ms + storage_cleanup.PLAN_MAX_AGE_NS // 1_000_000,
            "categories": list(value["basis"]["categories"]), "limits": value["basis"]["limits"],
            "summary": summary, "total_count": value["total_count"], "total_bytes": value["total_bytes"],
            "truncated": value["truncated"], "rows": value["rows"], "not_cleanable": value["not_cleanable"],
            "settings_unreadable": value["settings_unreadable"], "includes_imported": imported,
            "card_words": card_words(value["summary"], value["total_count"], value["total_bytes"], imported)}


def card_words(summary, total_count, total_bytes, imported) -> str:
    """The plain words the approval card and the page's confirm show."""
    parts = [f"{storage_cleanup.TITLES[category]}: {numbers['count']} items, {size_words(numbers['bytes'])}"
             for category, numbers in summary.items() if numbers["count"]]
    words = (f"Remove {total_count} items ({size_words(total_bytes)}): " + "; ".join(parts) + "."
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
            "categories": categories, "freed_since_shrink": result["freed_since_shrink"],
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
        if action not in STORAGE_ACTIONS:
            raise ApplicationServiceError("storage.action_unsupported", "Storage actions are inventory, plan, status "
                                          "and apply", status=400)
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
                return service.inventory(_wait(payload))
            if action == "plan":
                return service.plan(payload.get("categories"), payload.get("limits"), _wait(payload))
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
            raise ApplicationServiceError("storage.busy", f"A storage {busy.args[0]} is running; wait for it to "
                                          "finish (read status), then ask again.", status=409) from None
        except ValueError as error:
            raise _invalid(str(error)[:300]) from None

    return ApplicationServiceBinding(STORAGE_CAPABILITY, handle, status, actions=STORAGE_ACTIONS)


def build_storage_application_service_bindings(state_root, *, artifact_store, operation_directory, hosted_media):
    """Built once in the serve block: (bindings, service). The service is a shutdown participant; None when it could
    not be built. A failure here never stops the start: the capability says unavailable and why."""
    try:
        owner_state = storage_cleanup.combine_owner_states(
            storage_cleanup.operation_directory_owner_state(operation_directory),
            storage_cleanup.hosted_media_owner_state(hosted_media))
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
           "card_words", "last_run_record", "plan_view", "size_words", "LAST_RUN"]
