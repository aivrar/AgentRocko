"""Phase 2: a workflow's project-editing worker, and its reviewer, as a CLI job with the CLI's own tools.

The settled plan (auditor letters 152009, 183000 and the answers to 185341): only workers that edit the project copy
go own-tools, and only on a CLI route whose setting says "own" ("Workers on CLI routes use", default AR tools, with a
per-route override; "Reviewers on CLI routes use", default AR tools). The setting is read when the step starts.

A worker job runs in a whole-project clone (copy B, cli_job_runner.make_job_copy). Afterwards AR reads the changed
files from the copy as data and writes the ones inside the assignment's editable files into the experiment tree, the
same tree AR's own tools write, so testing, review and promotion are unchanged. Changes outside scope are listed as
"changed outside scope, not included". A repair round is a fresh session on the kept copy with the last handoff note,
the findings, the work so far and the full test output; a backup after a stopped job starts from a fresh copy with the
stopped job's patch applied in the sandbox (continue_copy).

A reviewer job reads a fresh clone with the captured candidate written in, bound read-only, plus the candidate patch
and the test output as files. It returns only its judgment; AR fills the identities and hashes and the strict parser
checks the result. An answer that does not parse gets one fresh retry, then the usual backup.
"""

from __future__ import annotations

import collections.abc
import contextvars
import errno
import hashlib
import json
import os
import re
import stat
import threading
import time
import uuid
import weakref
from collections.abc import Mapping
from pathlib import Path

from .log_failure import failure_fields
from .log_failure_note import note_failure
from .model_provider import ModelExecutionResult, ModelProviderError, ModelStreamEvent, ModelUsage
from .orchestration_review import REVIEW_BLOCK_RULE

EDIT_PHASE = "operation.workspace-edit.worker"
SELF_BUILD_AUTHOR_PHASE = "operation.repository-author.worker"  # staged_self_build.AUTHOR_PHASE (a test pins it).
MAX_HANDOFF_CHARS = 20000
MAX_TEST_FILE_BYTES = 4 * 1024 * 1024
MAX_RUNS_KEPT = 50
MAX_STATE_BYTES = 1024 * 1024
OUTSIDE_SCOPE = "changed outside scope, not included"
# Source318a (baby step 5, build 2): a run AR started and never ended, found after its AR process was gone.
INTERRUPTED, AR_RESTARTED = "cli_job_interrupted", "ar_restarted"
MAX_MARKERS_READ = 256
MAX_STOPS_SAID = 16


class OwnToolsError(ModelProviderError):
    """A job that ended without a usable result; the usual retry-or-backup rule for the route applies."""


# --- Which tools a step uses -----------------------------------------------------------------------------------------

class OwnToolsExecutor:
    """The route's executor for an own-tools step: the same route, identity and limits. It binds no review format (the
    job returns a judgment that AR fills and the strict parser checks), so Codex and Grok reviewers aren't refused."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        if name == "bind_review_contract":
            raise AttributeError(name)
        return getattr(self._inner, name)


def same_provider(reviewer_identity, author_identity) -> bool:
    """Decision 4: an own-tools reviewer must be on a different provider (codex, grok, claude-sdk, or any other) from
    the work it reviews, not only a different login or model. Identities are ModelRoute.review_identity values."""
    return reviewer_identity[1][0] == author_identity[1][0]


def cli_route_executor(executor):
    from .gateway_cli_routes import _CliExecutor
    return executor if isinstance(executor, _CliExecutor) else None


def _settings(cli) -> dict:
    from .harness_settings import HarnessSettingsStore
    try:
        return dict(HarnessSettingsStore(Path(cli.owner.root)).snapshot()["settings"])
    except Exception as noted:
        note_failure("cli_job.settings_read_failed",
                     "The harness settings could not be read; AR's tools and the job defaults were used.",
                     component="cli_job_fabric", error=noted, code="settings_unreadable")
        return {"cli_tools": {"all": "ar"}}


def step_tools(executor, *, role: str, spec, workspace_task=None, reviews_edit: bool = False,
               author_job: bool = False, exact=False) -> str:
    """Which execution path owns this step. Host test commands stay with the host."""
    cli = cli_route_executor(executor)
    if cli is None or "test_command" in spec or role not in ("worker", "reviewer"):
        return "ar"
    if spec.get("routing_phase") == SELF_BUILD_AUTHOR_PHASE:
        if not author_job:
            return "ar"
        role = "author"
    elif role == "worker" and spec.get("routing_phase") and (spec["routing_phase"] != EDIT_PHASE or workspace_task is None):
        role = "other_worker"
    elif role == "reviewer" and not reviews_edit:
        role = "other_reviewer"
    mode = toolset_for(cli, role)
    return "own" if mode == "both" and not exact else mode


def toolset_for(cli, role):
    from .harness_settings import cli_toolset
    provider = getattr(getattr(cli, "adapter", None), "provider_name", None)
    return cli_toolset(_settings(cli), provider, role, getattr(cli, "row", {}).get("id"))


def tool_status(cli, mode, reason=None):
    report = getattr(getattr(cli, "owner", None), "note_tool_status", None)
    if report:
        from .gateway_cli_routes import PREFIX
        ref = getattr(cli, "activity_route_ref", "")
        report(ref.removeprefix(PREFIX) if ref.startswith(PREFIX) else cli.row["id"], mode, reason)


def unavailable_tools(cli, mode):
    from .cli_job_sandbox import JobSandbox
    if not JobSandbox.available() or not cli.adapter.process_group_recovery_supported:
        return "The Linux job sandbox is unavailable"
    from .cli_job_runner import job_tools_python
    if mode == "both" and not job_tools_python():
        return "The system Python for AR's tool bridge is unavailable"
    return None


def own_tools_step(fabric, executor, *, capsule_id: str, role: str, spec, workspace_task=None,
                   reviews_edit: bool = False, author_job: bool = False, report=True, exact=False):
    """(tools, executor) for one workflow step. Source301 (auditor, trial run 3-bis): a step on a role-default route
    (model-route:worker or :reviewer) whose model is a CLI login runs on the harness's own executor, not a CLI route's,
    so the own-tools setting never reached it. Such a step is judged, and run, on that login's published CLI route.
    The published executor supplies the same grant checks on both execution paths."""
    route = executor
    if cli_route_executor(executor) is None:
        route = _published_cli_route(fabric, executor, capsule_id)
    if route is None:
        fallback = unpublished_account_tools(fabric, executor, "author" if spec.get("routing_phase") == SELF_BUILD_AUTHOR_PHASE else role, capsule_id, report)
        return fallback or "ar", executor
    setting = step_tools(route, role=role, spec=spec, workspace_task=workspace_task, reviews_edit=reviews_edit,
                         author_job=author_job, exact=True)
    mode = "own" if setting == "both" and not exact else setting
    if setting in ("both", "own"):
        reason = unavailable_tools(route, setting)
        if reason:
            provider = getattr(getattr(route, "adapter", None), "provider_name", None)
            mode = "ar" if setting == "both" and provider != "antigravity" else "none"
            if report:
                tool_status(route, mode, reason)
            return mode, route
    if report:
        tool_status(route, setting)
    return mode, route


def unpublished_account_tools(fabric, executor, role, capsule_id, report=True, *, request_id=None):
    """A fixed harness account can still answer when its sandbox route isn't published."""
    from .harness_settings import CLI_AGENTS, HarnessSettingsStore, cli_toolset
    agent = getattr(executor, "provider_name", None)
    if agent not in CLI_AGENTS:
        return None
    root = getattr(fabric, "state_root", None)
    try:
        settings = HarnessSettingsStore(Path(root)).snapshot()["settings"] if root is not None else {}
        wanted = cli_toolset(settings, agent, role)
    except (OSError, ValueError):
        wanted = "ar"
    mode = "ar" if wanted in ("ar", "both") and agent != "antigravity" else "none"
    if report and wanted in ("own", "both"):
        if role == "chat" and request_id is not None:
            from .chat_native_turn import FALLBACK_WORDS, _fallback
            gateway = getattr(getattr(fabric, "model_route_execution_resolver", None), "cli_routes", None)
            if hasattr(gateway, "harness_catalog_ref"):
                ref = gateway.harness_catalog_ref(executor)
                if ref:
                    from .gateway_cli_routes import PREFIX
                    gateway.note_tool_status(ref.removeprefix(PREFIX), mode, FALLBACK_WORDS["route_unavailable"])
            _fallback(fabric, capsule_id, request_id, "route_unavailable", mode=mode, provider=agent)
            return mode
        note_failure("cli_job.route_unavailable", "The account has no available published route for sandboxed tools.",
                     component="cli_job_fabric", code="route_unavailable", outcome="fallback",
                     correlation={"capsule_id": capsule_id}, log=getattr(fabric, "operation_log", None),
                     agent=agent, mode=mode)
    return mode


def _published_cli_route(fabric, executor, capsule_id: str):
    """The CLI route executor for the login a role-default executor runs, or None when it isn't a published CLI login."""
    from .gateway_cli_routes import PREFIX
    provider_id = getattr(getattr(executor, "route", None), "provider_id", None)
    resolver = getattr(fabric, "model_route_execution_resolver", None)
    catalog = getattr(resolver, "configured_model_routes", None)
    if provider_id is None or not callable(catalog):
        return None
    from .orchestrator_fabric import ModelRouteExecutionUnavailable
    gateway = getattr(resolver, "cli_routes", None)
    if getattr(executor, "harness_profile", None) in ("worker", "reviewer") and hasattr(gateway, "primary_executor"):
        return gateway.primary_executor(executor, owner=capsule_id)
    try:
        published = catalog()
    except (OSError, ModelRouteExecutionUnavailable):
        return None
    rows = [row for row in published if row.get("provider_id") == provider_id
            and str(row.get("route_ref", "")).startswith(PREFIX)]
    model = getattr(executor.route, "model", None)
    match = next((row for row in rows if row.get("model") == model), None)
    if match is None and len(rows) == 1:
        match = rows[0]
    ref = match["route_ref"] if match else None
    if ref is None:
        return None
    try:
        found = resolver.resolve(ref, capsule_id=capsule_id, dispatch_id="own-tools-" + capsule_id)
    except (OSError, ModelRouteExecutionUnavailable):
        return None
    return found if cli_route_executor(found) is not None else None


def _job_settings(cli, *, public_web=False):
    from .cli_job_runner import JobSettings, tools_providers
    from .cli_job_watch import JobLimits
    from .harness_settings import cli_own_hosts
    settings = _settings(cli)
    provider = cli.adapter.provider_name
    # Source320a: how long a job's commands may work without new ground is a setting (start: an hour).
    minutes = settings.get("cli_job_command_minutes")
    return JobSettings(internet=public_web and settings.get("cli_job_internet", True) is not False,
                       discovery_seconds=settings.get("cli_tool_discovery_seconds", 20),
                       allowed_hosts=cli_own_hosts(settings, provider), tools_providers=tools_providers(settings),
                       limits=JobLimits() if minutes is None else JobLimits(command_seconds=60.0 * minutes))


# --- Job areas and AR's own record of them ---------------------------------------------------------------------------

def _token(value: str) -> str:
    """A fixed-length folder name for any id, so a job's proxy socket stays inside Linux's 108-byte limit."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _area(cli, experiment_id: str, capsule_id: str) -> Path:
    area = Path(cli.owner.root) / "cli-jobs" / _token(experiment_id) / _token(capsule_id)
    area.mkdir(parents=True, exist_ok=True, mode=0o700)
    names = area / "names.json"  # Which experiment and agent the hashed folder is for, for people reading it.
    if not names.exists():
        names.write_text(json.dumps({"experiment_id": experiment_id, "for": capsule_id}) + "\n", encoding="utf-8")
    return area


def _cache_root(cli) -> Path:
    """copycache1: the job copies' clone cache, in the same state root as the job areas (cli_job_copy_cache)."""
    from .cli_job_copy_cache import cache_root_of
    return cache_root_of(cli.owner.root)


def _read_state(area: Path) -> dict:
    path = area / "state.json"
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return {"copy": None, "runs": []}
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_STATE_BYTES:
        raise ValueError("AR's record of this agent's jobs is not a small regular file")
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("runs"), list):
        raise ValueError("AR's record of this agent's jobs is malformed")
    return state


def _write_state(area: Path, state: dict) -> None:
    # Source321a: a run whose private folder is still there stays in the record past the trim, until it is gone;
    # its row is what AR's next start reads to try the removal again (_remove_left_folders).
    runs = state["runs"]
    state["runs"] = [run for run in runs[:-MAX_RUNS_KEPT] if isinstance(run, dict)
                     and run.get("private_folder_left") is True] + runs[-MAX_RUNS_KEPT:]
    text = _fitting(state)
    # wave8: a temporary name of this write's own, so two writers of one area never share (and lose) a temp file.
    temporary = area / f"state.{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, area / "state.json")
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _next_run_number(state: dict) -> int:
    runs = state.get("runs") or ()
    highest = max((r.get("run") for r in runs if isinstance(r, dict) and type(r.get("run")) is int), default=0)
    return max(len(runs), highest) + 1


def _write_state_locked(area: Path, state: dict) -> None:
    """wave8: _write_state under the area's lock, so a job's own write never lands in the middle of a recovery's
    read and write of the same record. The lock is not reentrant: never call this while holding _area_lock(area)."""
    held = _area_lock(area)  # Kept while the lock is held (_area_lock).
    with held.lock:
        _write_state(area, state)


SLIMMED = ("handoff", "step_labels", "captured", "context")  # A row's long parts; only the newest run's are read.


def _fitting(state: dict) -> str:
    """Source327a (item 6): the record's text, never longer than the read accepts (MAX_STATE_BYTES). Before, the
    write had no bound of its own: fifty runs with long handoff notes, or the rows kept past the trim for a folder
    still there, could write a record the next read refused, and the step could then start no job at all.
    Over the limit, the oldest rows give up their long parts (SLIMMED; a next job reads those of the newest run
    only), in place and marked "slimmed", one by one until it fits; never the newest row. If it still does not fit
    (a newest row too large by itself, or thousands of rows kept for folders still there), nothing is written
    (ValueError) and the record on disk stays the readable one it was."""
    def text() -> str:
        return json.dumps(state, indent=1, default=str)
    written = text()
    if len(written.encode("utf-8")) <= MAX_STATE_BYTES:
        return written
    runs = state["runs"]
    for run in runs[:-1]:
        if isinstance(run, dict) and any(name in run for name in SLIMMED):
            for name in SLIMMED:
                run.pop(name, None)
            run["slimmed"] = True
            written = text()
            if len(written.encode("utf-8")) <= MAX_STATE_BYTES:
                return written
    raise ValueError("AR's record of this agent's jobs would be too large to read back; it was not written")


END_FAILED, END_UNRECORDED = "end_failed", "end_not_recorded"
# Source327a (item 11): the job itself had finished (its own summary is in its records) when AR's process ended;
# only the step's result was never saved. Its code is the restart's (the step runs again, at no cost), its word
# says which of the two it was.
RESULT_UNSAVED = "result_not_saved"
RECOVERY_FAILED = "AR could not read what the interrupted job changed"
MAX_MARKER_BYTES = 4096


class _AreaLock:
    __slots__ = ("lock", "__weakref__")

    def __init__(self) -> None:
        self.lock = threading.Lock()


_GUARD = threading.Lock()
_AREA_LOCKS: "weakref.WeakValueDictionary[str, _AreaLock]" = weakref.WeakValueDictionary()
_LOCKS_PROVEN: dict[str, bool] = {}  # Per markers folder, once per process: does a file lock really exclude here?


def _area_lock(area: Path) -> _AreaLock:
    """One recovery of a step's area at a time in this process; a job's read of its own record waits for that one
    only, never for another area's. The caller keeps the object for as long as it holds the lock.
    storage-engine piece 4: keyed by the area's real path (links resolved), so the storage cleanup (which names the area
    from its own state root, storage_cleanup._apply_job_copy) takes the very lock a job's start takes, whatever
    spelling of the state root either side holds. The lock is in-process only: every job start and the cleanup run in
    the one server process."""
    key = os.path.realpath(area)
    with _GUARD:
        found = _AREA_LOCKS.get(key)
        if found is None:
            found = _AREA_LOCKS[key] = _AreaLock()
        return found


def _say(log, event_type: str, message: str, **details) -> None:
    """A line for the operation log through the caller's `log(event_type, message, details)`. Never fails."""
    if log is None:
        return
    try:
        log(event_type, message, details)
    except Exception:
        pass


def _route_log(cli):
    """The CLI routes owner's operation log, as a `log` for the functions below; None when it has none."""
    operation_log = getattr(getattr(cli, "owner", None), "operation_log", None)
    if operation_log is None:
        return None
    return lambda event_type, message, details: operation_log.emit(
        level="WARNING", event_type=event_type, component="harness.native-cli", message=message, details=details)


def _flock(handle) -> bool | None:
    """True: this handle now holds the file's lock. False: another holder has it. None: no file locks here."""
    try:
        import fcntl
    except ImportError:
        return None
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _locks_exclude(folder: Path, log=None) -> bool:
    """Whether a marker's lock tells a running job from an interrupted one in this folder, proven once per process:
    a second handle on a file this process holds locked must be refused. Where it is not (no fcntl, or a mount where
    a lock does nothing) every run would look interrupted, so nothing is recovered there, and the log says so."""
    key = str(folder)
    with _GUARD:
        known = _LOCKS_PROVEN.get(key)
    if known is not None:
        return known
    probe = folder / f".lock-proof-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    try:
        with open(probe, "a+", encoding="utf-8") as first, open(probe, "a+", encoding="utf-8") as second:
            proven = _flock(first) is True and _flock(second) is False
    except OSError as noted:
        note_failure("cli_job.lock_proof_write_failed",
                     "The job markers folder could not be written; no interrupted job was recovered this time.",
                     component="cli_job_fabric", error=noted, code="lock_proof_unwritable")
        return False  # The folder can't be written now: no recovery this time, and the question stays open.
    finally:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
    with _GUARD:
        _LOCKS_PROVEN[key] = proven
    if not proven:
        _say(log, "cli_job.recovery_off", "A file lock does not exclude in the folder that holds the job markers, so "
             "interrupted own-tools jobs are not recovered in this AR process.")
    return proven


def _within(path, root: Path) -> Path | None:
    """`path` as a plain path under `root`: absolute, no "..", and no symbolic link at any step from `root` down to
    it. None otherwise. What AR's record names goes through this before anything is removed or made there."""
    if not isinstance(path, (str, Path)):
        return None
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or root not in path.parents:
        return None
    step = root
    for part in path.relative_to(root).parts:
        step = step / part
        try:
            if stat.S_ISLNK(os.lstat(step).st_mode):
                return None
        except FileNotFoundError:
            break  # Nothing below a missing folder exists either.
        except OSError:
            return None
    return path


def _named_inside(value, folder: Path, jobs_root: Path) -> Path | None:
    """The entry of `folder` that a recorded path names, taken by its last name only, so nothing outside `folder`
    can be reached whatever the record says. None when the record names another folder, the name is not a plain
    one, or a symbolic link stands anywhere from cli-jobs down to the entry."""
    if not isinstance(value, str) or not value:
        return None
    recorded = Path(value)
    if recorded.name in ("", ".", "..") or recorded.parent.name != folder.name:
        return None
    return _within(folder / recorded.name, jobs_root)


def _claim(marker: Path, *, create: bool = True):
    """The open marker of a run with this process's lock on it. None while another holder (the AR process running
    that job) has it. A lock ends with its process, so a marker nobody holds is a run nobody is running.
    `create=False` is for recovery: None as well when the marker is not there any more (its run has ended)."""
    try:
        if create:
            marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle = open(marker, "a+" if create else "r+", encoding="utf-8")
    except OSError:
        if create:
            raise
        return None
    if _flock(handle) is False:
        handle.close()
        return None
    if not create:
        # A job's end removes its marker and then lets go of it: the path must still be this very file.
        try:
            same = os.path.samestat(os.fstat(handle.fileno()), os.lstat(marker))
        except OSError:
            same = False
        if not same:
            handle.close()
            return None
    return handle


def _release(marker: Path, claim) -> None:
    try:
        marker.unlink(missing_ok=True)
    finally:
        claim.close()


def _begin_run(area: Path, state: dict, run: dict):
    """Source318a: the run goes into AR's record before its job starts, with a marker this process holds for as long
    as it runs the job. Returns the claim to give back to _end_run or _drop_run."""
    marker = area.parent.parent / "running" / f"{area.parent.name}-{area.name}-{Path(run['job_root']).name}.json"
    claim = _whole_marker(marker, json.dumps({"area": str(area)}))
    if claim is None:
        raise OwnToolsError("cli_job_failed", "Another job already holds this run's marker")
    run.update(marker=str(marker), ended=False, started_at_ns=time.time_ns())
    state["runs"].append(run)
    try:
        _write_state_locked(area, state)
    except BaseException:
        # Source327a (review F4): no run is in the record, so its marker goes before the error goes up. Before, the
        # marker stayed, held by this process until it ended.
        state["runs"].remove(run)
        _release(marker, claim)
        raise
    _run_row("cli_job.run.started", "An own-tools CLI job started", run, "started")  # Source338a (B7)
    return claim


MARKER_PART = ".part"  # A marker being written: never a marker's own name (those end in .json).
# A part file lives for a moment (made, written, locked, named, removed). The start scan leaves one this young alone,
# so it can never take the lock of a job that is starting right now, between its file's making and its locking.
PART_GRACE_SECONDS = 60.0
# (Review F5) Held while a marker is made, written and locked, and while the start scan removes a marker that names
# no area: the scan of this process can never take a file a job of this process has made and not yet locked.
_MARKER_MAKING = threading.Lock()


def _whole_marker(marker: Path, text: str):
    """Source327a (item 5): a new marker, complete from the moment it has its name, with this process's lock on it.
    It is written under another name first and given its own name by a hard link, which refuses a name that is
    taken; the lock is on the file itself, so it comes along. Before, the marker was made empty and then written:
    AR killed between the two left an empty marker that named no area, and nothing ever removed it.
    None when the name is taken (another job's marker). A part file a kill leaves is removed by the start scan."""
    with _MARKER_MAKING:
        return _whole_marker_locked(marker, text)


def _whole_marker_locked(marker: Path, text: str):
    marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = marker.with_name(f"{marker.name}.{uuid.uuid4().hex[:8]}{MARKER_PART}")
    handle = open(part, "x+", encoding="utf-8")
    try:
        handle.write(text)
        handle.flush()
        if _flock(handle) is False:
            raise OSError("a marker nobody else knows is locked")
        try:
            os.link(part, marker)
        except FileExistsError:
            handle.close()
            return None
        except OSError:
            # No hard links on this filesystem. (Review F5) Never a rename, which would replace a marker another
            # job made a moment ago: the name is taken by an exclusive create, which refuses one that is there,
            # then locked and written. (A kill between the create and the write leaves an empty marker nobody
            # holds; the start scan removes that.)
            handle.close()
            try:
                own = open(marker, "x+", encoding="utf-8")
            except FileExistsError:
                return None
            try:
                if _flock(own) is False:
                    raise OSError("a marker nobody else knows is locked")
                own.write(text)
                own.flush()
            except BaseException:
                own.close()
                raise
            return own
        return handle
    except BaseException:
        handle.close()
        raise
    finally:
        try:
            os.unlink(part)
        except OSError:
            pass


def _unreadable_marker(path: Path) -> bool:
    """Whether a file in the markers folder can name no area at all: a part file a kill left (older than
    PART_GRACE_SECONDS), or a marker that is not {"area": text} (an empty one, made before Source327a wrote markers whole). A marker that names an area,
    even one that is gone or another install's, is readable: False. So is anything that is not a small regular
    file, or that cannot be opened now."""
    try:
        info = os.lstat(path)
        if path.name.endswith(MARKER_PART):
            return stat.S_ISREG(info.st_mode) and time.time() - info.st_mtime > PART_GRACE_SECONDS
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_MARKER_BYTES:
            return False
        return not isinstance(json.loads(path.read_text(encoding="utf-8"))["area"], str)
    except (ValueError, KeyError, TypeError):
        return True
    except OSError:
        return False


def _private_left(job_root: Path) -> bool:
    """Whether any of a run's private folders is still there (nothing in them is opened)."""
    from .cli_job_runner import PRIVATE_FOLDERS
    return any(os.path.lexists(job_root / name) for name in PRIVATE_FOLDERS)


def _release_or_keep(run: dict, marker: str | Path | None, claim) -> None:
    """Source321a: a run whose private folder could not be removed keeps its marker file, held by nobody, so AR's
    next start still finds its area and tries the removal again (_remove_left_folders). Any other run's marker goes."""
    if claim is None:
        return
    if not marker or run.get("private_folder_left") is True:
        claim.close()
    else:
        _release(Path(marker), claim)


def _end_run(area: Path, state: dict, run: dict, claim, log=None, passes_on: dict | None = None) -> dict | None:
    """STEP1-G (G-1): returns the end row as written (_run_row), else None; what the run's record does is unchanged.
    Review H9: `passes_on`, a row of this job's end written just before that holds its reason (_refused_row)."""
    run.update(ended=True, ended_at_ns=time.time_ns())
    if "image_left" not in run:  # Line 4 (fix 2b): an image still recorded after the server's stop is named in the
        _image_left(run, Path(run["job_root"]))  # row, for the next look with AR's services to cancel.
    if run.get("private_folder_left") is not True and _private_left(Path(run["job_root"])):
        # Source321a: the job's own end removes its private folder without raising; here it is looked at.
        run["private_folder_left"] = True
        _say(log, "cli_job.private_folder_left", "An ended own-tools job's private folder is still there: it could "
             "not be removed completely, or its refreshed login copy has not been taken back yet.",
             run=str(Path(run["job_root"]).name), area=str(area.name))
    # Source338a (B7; L7: once the private folder has been looked at, so the row can say it was left).
    ended = _run_row("cli_job.run.ended", "An own-tools CLI job ended", run,
                     "completed" if run.get("ok") is True else "failed",
                     **({"passes_on": passes_on} if passes_on is not None else {}))
    written = False
    try:
        _write_state_locked(area, state)
        written = True
    finally:
        # The job has ended whether or not AR could write that down. Its marker goes either way, so no later look
        # takes a finished job for an interrupted one: a row with no end and no marker is closed at its own step's
        # next start as "AR could not record how it ended" (_recover_interrupted).
        # Source321a: a left folder keeps the marker only when this end is in the record. An end that could not be
        # written lets it go like any other, so the next start never reads a finished job as a crashed one.
        _release_or_keep(run if written else {}, run.get("marker"), claim)
    return ended


def _counted(error, end_row) -> None:
    """STEP1-G (G-1): the job's end row was written and counts this failure: the error the step raises carries its
    mark (failure_mark), so a row further out passes it on. Nothing when the row was not written. Never raises."""
    try:
        if end_row is not None:
            from .failure_mark import written
            written(error, **end_row)
    except Exception:
        pass


def _left_rows_in_order(rows: list, provider: str | None = None) -> list:
    """Source328a (item f): the order a bounded look takes the rows in. First the runs whose home is kept for a
    login copy that has not gone back (the newest first: the step's next job copies the login right after this
    look), then the rest in no fixed order, so rows that cannot be removed never hide the others for ever.
    (Review R7) The very first is the newest kept home of `provider`, the login the job that is starting is about
    to copy: newer kept homes of other logins never come before it."""
    import random
    waiting = sorted((run for run in rows if run.get("login") == "failed"),
                     key=lambda run: run.get("run") if type(run.get("run")) is int else 0, reverse=True)
    own = next((run for run in waiting if provider is not None and run.get("provider") == provider), None)
    rest = [run for run in rows if run.get("login") != "failed"]
    random.shuffle(rest)
    return [*([] if own is None else [own]), *(run for run in waiting if run is not own), *rest]


def _remove_left_folders(area: Path, state: dict, log=None, *, seconds: float | None = None,
                         provider: str | None = None) -> set[str]:
    """Source321a: every ended run in this area's record whose private folder could not be removed is tried again
    (at AR's start, under the area's lock: recover_interrupted_jobs; Source323a: and at the step's own next start,
    _record_at_start). Source323a (A1): a home whose refreshed login copy could not go back ("failed": an error, or
    the login's lock was busy) stays, unopened, and is tried again at the next look; a removed folder's marker goes
    with it. First 319a's copy-back rule, unchanged
    (login_back_after_restart: only a copy the job refreshed beside a real file nothing else touched goes back); then
    the folders, whole, nothing in them opened. Returns the marker names of the runs whose folder is still there.
    A row nothing can act on (it names no folder plainly inside its own area, or no provider) is said once, by name,
    and not looked at again: nothing is removed for it, and its marker goes.
    The record is written by a job's own start and end outside this lock, so the rows are settled on the record as it
    is after the slow work, read fresh; `state` is brought up to date in place.
    Source328a (item f): `seconds` bounds one look (a job's start: _record_at_start). Rows it did not get to stay
    flagged as they are and wait for the next look. Before, a job's start tried every left folder again, however
    many there were and however long each took. AR's own start has no bound, as before.
    (Review R7) The bound is checked between rows: one row's own copy-back and removal is never cut half way. The
    newest kept home of `provider` (the login the starting job copies next) is looked at first and always,
    whatever the bound; the bound is for the rest."""
    import shutil
    from .cli_job_runner import PRIVATE_FOLDERS, installation_login_roots, login_back_after_restart

    def row_of(run) -> str:
        return json.dumps([run.get("marker"), run.get("job_root")], default=str)
    jobs_root, still, settled, gone = area.parent.parent, set(), {}, []
    rows = [run for run in state["runs"] if isinstance(run, dict) and run.get("private_folder_left") is True
            and run.get("ended") is True]
    ends = None if seconds is None else time.monotonic() + seconds
    ordered = rows if ends is None else _left_rows_in_order(rows, provider)
    always = ordered[0] if (ends is not None and ordered and ordered[0].get("login") == "failed"
                            and provider is not None and ordered[0].get("provider") == provider) else None
    for run in ordered:
        if ends is not None and run is not always and time.monotonic() >= ends:
            still.add(Path(str(run.get("marker"))).name)  # Not looked at this time.
            continue
        job_root = _named_inside(run.get("job_root"), area, jobs_root)
        if job_root is None or not isinstance(run.get("provider"), str):
            settled[row_of(run)] = None
            _say(log, "cli_job.private_folder_not_reachable", "An ended own-tools job's record names no private "
                 "folder inside its own area, so nothing was removed and it is not looked at again.",
                 run=str(Path(str(run.get("job_root"))).name)[:128], area=str(area.name))
            continue
        login = login_back_after_restart(run["provider"], job_root, installation_login_roots(jobs_root.parent))
        for name in PRIVATE_FOLDERS:
            if name == "home" and login == "failed":
                continue  # Source323a (A1): not taken back yet.
            shutil.rmtree(job_root / name, ignore_errors=True)
        if _private_left(job_root):
            still.add(Path(str(run.get("marker"))).name)
            continue
        settled[row_of(run)] = login
        gone.append(_named_inside(run.get("marker"), jobs_root / "running", jobs_root))
        _say(log, "cli_job.private_folder_removed", "An ended own-tools job's private folder, left at its "
             "end, was removed at a later look.", run=str(job_root.name), area=str(area.name), login=login)
    if settled:
        fresh = _read_state(area)  # The record as it is now: a job of this step may have started or ended meanwhile.
        state.clear()
        state.update(fresh)
        for run in state["runs"]:
            if isinstance(run, dict) and run.get("private_folder_left") is True and row_of(run) in settled:
                run["private_folder_left"] = False
                if settled[row_of(run)] is not None and run.get("login") in (None, "failed"):
                    # What became of its login copy, in a job's end's word. A final word it already has stands.
                    run["login"] = settled[row_of(run)]
        _write_state(area, state)
        for marker in gone:  # Only after the record says so: the marker of a folder that is gone goes too.
            claim = None if marker is None else _claim(marker, create=False)
            if claim is not None:
                _release(marker, claim)
    return still


def _drop_run(area: Path, state: dict, run: dict, claim) -> None:
    """A job that never ran (the route was busy, the sandbox refused, the wait was cancelled) leaves no run, as
    before."""
    try:
        state["runs"] = [row for row in state["runs"] if row is not run]
        _write_state_locked(area, state)
    finally:
        _release_or_keep({}, run.get("marker"), claim)


def _call_of(request, cli) -> dict:
    """Source319a: which model call a run is the job of (the step's own request id, made from its operation, step and
    attempt), and the two facts that call's own failure record would say: whether its route's exchange is host-only,
    and that the call is an own-tools job (every run in this record is one: only the job path writes rows). After a
    restart the supervisor asks for the run of exactly this call (interrupted_run) and the end record carries both."""
    request_id = getattr(request, "request_id", None)
    return {"request_id": request_id if isinstance(request_id, str) else None,
            "host_only_exchange": getattr(cli, "host_only_exchange", None) is True, "own_tools_job": True}


def _kept(run: dict, diff) -> None:
    """What a run's diff step kept, into its record: the patch, how many files it changes, or why there is none.
    Source323a (A2): the patch in a run's records is always a whole one (a diff step writes its patch elsewhere and
    moves it in only when it is complete, over the one before). So when a recovery's own diff gave none, an earlier
    patch of this same run stands and carries on; before, it was removed first and the work was gone."""
    diff = diff if isinstance(diff, dict) else {}
    records = run.get("records")
    patch = Path(records) / "diff.patch" if isinstance(records, (str, Path)) and records else None
    info = os.lstat(patch) if patch is not None and os.path.lexists(patch) else None
    there = info is not None and stat.S_ISREG(info.st_mode)  # As before: the patch file itself is what carries on.
    run["patch"] = str(patch) if there else None
    run["patch_bytes"] = info.st_size if there else None
    # (An empty result is no reading at all: a run closed at its step's next start keeps its own patch as it is.)
    failed = bool(diff) and "skipped" not in diff and (bool(diff.get("error")) or "patch_bytes" not in diff)
    problem = str(diff.get("detail") or diff.get("error")
                  or "the step that reads the job's changes gave no result")[:300]
    run["diff_problem"] = None if there or "skipped" in diff else problem
    # Source327a (item 8): the patch that stands is from an earlier capture of this run, and the last one failed.
    # Before, the row said only "kept": the later failure was hidden behind the earlier patch.
    run["patch_older_than_failure"] = problem if there and failed else None
    # Source327a (item 12): files the job made that the project ignores are in no patch. Counted, never kept.
    ignored = diff.get("ignored_files")
    if type(ignored) is int and ignored > 0:
        run["ignored_files"] = ignored
    try:
        run["patch_files"] = len(_changed_names(Path(run["records"]))) if run["patch_bytes"] else 0
    except (ValueError, OSError):
        run["patch_files"] = None


def _reread(area: Path, run: dict, job_root: Path, copy: Path, log=None) -> dict:
    """What a run changed, read afresh after its job is gone: its private folders are removed whole (nothing in them
    is opened), then the copy's changes are read in a new sandbox. Never raises; a failure is in the answer, with the
    error's type only (no path reaches the lead's text). Source323a (A1): a home whose refreshed login copy could not
    go back stays; the row is flagged as any left folder is, and a later look tries again (_remove_left_folders)."""
    from .cli_job_runner import installation_login_roots, recover_interrupted_job
    _remove_old_scratch(area, int(run.get("run") or 0), log)
    try:
        diff = recover_interrupted_job(provider=run["provider"], copy=copy, job_root=job_root, base=run.get("base"),
                                       reviewer=run.get("role") == "reviewer",
                                       # The state root is three folders up: <state>/cli-jobs/<copy>/<step>.
                                       login_roots=installation_login_roots(area.parent.parent.parent),
                                       # Source319a: what became of a copied login, in the word a job's end records.
                                       said_login=lambda word: run.__setitem__("login", word),
                                       work_root=_fresh(area, "recover", int(run.get("run") or 0)))
    except Exception as error:  # The copy is gone, or no sandbox: the run still ends, with nothing kept.
        note_failure("cli_job.recovery_failed",
                     "An ended own-tools job's changes could not be read again; the run closed with nothing kept.",
                     component="cli_job_fabric", error=error, code="recovery_failed",
                     correlation={"job_id": getattr(job_root, "name", None)})
        diff = {"error": "recovery_failed", "detail": f"{RECOVERY_FAILED} ({type(error).__name__})"}
    if _private_left(job_root):
        run["private_folder_left"] = True
        _say(log, "cli_job.private_folder_left", "An ended own-tools job's private folder is still there: it could "
             "not be removed completely, or its refreshed login copy has not been taken back yet.",
             run=str(job_root.name), area=str(area.name), login=run.get("login"))
    return diff


SCRATCH_REMOVAL_SECONDS = 10.0  # What one recovery spends on scratch folders earlier recoveries left.


def _remove_old_scratch(area: Path, number: int, log=None) -> None:
    """Source327a (item 7): a recovery reads a run's changes in a scratch folder of its own (recover-<run>-<random>),
    removed when it is done. AR killed during a recovery left that folder, and each later recovery of the same run
    made a new one beside it. So before a recovery makes its own, the earlier ones of the same run go, whole,
    nothing in them opened. Only one recovery of an area runs at a time (its lock here, the run's marker across
    processes), so a folder found here belongs to no recovery that is still going. Never raises."""
    import random
    import shutil
    try:
        names = [name for name in os.listdir(area) if name.startswith(f"recover-{number}-")]
    except OSError:
        return
    # (Review F6) The work is bounded by time, not by a count of names, and the names are taken in no fixed order:
    # before, only the first 64 by name were tried, so 64 that could not be removed hid every other one for ever.
    random.shuffle(names)
    ends = time.monotonic() + SCRATCH_REMOVAL_SECONDS
    for name in names:
        if time.monotonic() >= ends:
            break
        try:
            old = _within(area / name, area.parent.parent)
            if old is None or not stat.S_ISDIR(os.lstat(old).st_mode):
                continue
            shutil.rmtree(old, ignore_errors=True)
            _say(log, "cli_job.recovery_scratch_removed", "A scratch folder an earlier, interrupted recovery left "
                 "was removed.", area=str(area.name), folder=name[:64], gone=not os.path.lexists(old))
        except OSError:
            continue


def _recover_interrupted(area: Path, state: dict, *, own_start: bool = False, log=None, cancel_images=None) -> int:
    """Source318a: every run in this area's record with a start and no end whose marker nobody holds. Its AR process
    ended under it, so: its private folder is removed whole, its changes are read in a new sandbox, and it is
    recorded as stopped, "AR restarted", with what was kept. A run whose marker is held is still running and is left
    alone. The caller holds the area's lock; `state` is brought up to date in place.
    Nothing is removed or made outside this area: the folders the record names are checked first (_within).
    `own_start` (the step's own next job): a run with no end and no marker either had ended, and only AR's record of
    that could not be written (_end_run); it is closed as such, with the patch its own diff step left.
    Line 4 (fix 2): a recovered run whose tool server had submitted an image it never saw settled names it
    (image_left: its operation id and capsule, from the job's records); `cancel_images` (image_canceller, from a
    caller that has AR's services; AR's own start has none yet) cancels it, here or at the next look that has them."""
    try:
        return _recover_runs(area, state, own_start=own_start, log=log)
    finally:
        if cancel_images is not None:
            _cancel_left_images(area, state, cancel_images, log)


IMAGE_CANCEL_TRIES = 3  # Looks that try to cancel an image an interrupted job left, before it is left as failed.


def _image_left(run: dict, job_root: Path) -> None:
    from .job_tool_server import read_pending
    left = read_pending(job_root / "records")
    if left is not None:
        run["image_left"] = left


def _cancel_left_images(area: Path, state: dict, cancel, log=None) -> None:
    """Fix 2: each recovered run's unsettled image, cancelled as its job's own capsule; the row says how it went.
    Never raises; a record that cannot be written is tried again at the next look."""
    from .job_tool_server import IMAGE_PENDING
    changed = False
    for run in state.get("runs", ()):
        left = run.get("image_left") if isinstance(run, dict) else None
        if not isinstance(left, dict) or run.get("image_cancel") in ("sent", "failed"):
            continue
        tries = int(run.get("image_cancel_tries") or 0) + 1
        sent = cancel(left.get("capsule_id"), left.get("operation_id")) is True
        run["image_cancel_tries"] = tries
        if sent or tries >= IMAGE_CANCEL_TRIES:
            run["image_cancel"] = "sent" if sent else "failed"
        if sent and isinstance(run.get("records"), str):
            try:
                os.unlink(Path(run["records"]) / IMAGE_PENDING)
            except OSError:
                pass
        _say(log, "cli_job.image_cancel_after_restart", "An image an interrupted job had asked AR for was cancelled."
             if sent else "AR could not cancel an image an interrupted job had asked for.",
             operation=str(left.get("operation_id"))[:64], tries=tries)
        changed = True
    if changed and area is not None:  # None: the caller writes the record (a job's end).
        try:
            _write_state(area, state)
        except (OSError, ValueError):
            pass


def _image_at_end(run: dict, fabric, log=None) -> None:
    """Fix 2b: at the job's end, an image its server still records (its cancel failed twice) is cancelled once more
    by AR's services; the row says so, and the record goes when the cancel was accepted. Its end writes the row."""
    if run.get("job_root") is None:
        return
    _image_left(run, Path(run["job_root"]))
    cancel = image_canceller(fabric)
    if cancel is not None and isinstance(run.get("image_left"), dict):
        _cancel_left_images(None, {"runs": [run]}, cancel, log)


def _images_left_at_start(area: Path, state: dict, fabric, log=None) -> None:
    """Fix 2: at a step's start, an image its interrupted run left is cancelled (the step has AR's services; AR's own
    start had none). Under the area's lock, on the record as it is now; `state` follows it."""
    cancel = image_canceller(fabric)
    if cancel is None or not any(isinstance(run, dict) and isinstance(run.get("image_left"), dict)
                                 and run.get("image_cancel") not in ("sent", "failed") for run in state["runs"]):
        return
    held = _area_lock(area)  # Kept while the lock is held (_area_lock).
    unread = None
    with held.lock:
        try:
            fresh = _read_state(area)
        except (OSError, ValueError) as noted:
            unread = noted  # Check (3): the note is written after the lock is let go.
        else:
            _cancel_left_images(area, fresh, cancel, log)
            state.clear()
            state.update(fresh)
    if unread is not None:
        note_failure("cli_job.image_cancel_record_unreadable",
                     "A step's job record could not be read before cancelling an image an interrupted job left; "
                     "the cancel was not tried this time.",
                     component="cli_job_fabric", error=unread, code="job_record_unreadable",
                     correlation={"step_area": area.name})


def _recover_runs(area: Path, state: dict, *, own_start: bool = False, log=None) -> int:
    jobs_root = area.parent.parent
    names = [run.get("marker") for run in state["runs"] if isinstance(run, dict) and run.get("ended") is False]
    recovered = 0
    for name in names:
        marker = _named_inside(name, jobs_root / "running", jobs_root)
        if marker is not None and not os.path.lexists(marker):
            if own_start:
                run = next((row for row in state["runs"] if isinstance(row, dict) and row.get("marker") == name
                            and row.get("ended") is False), None)
                job_root = None if run is None else _named_inside(run.get("job_root"), area, jobs_root)
                if job_root is not None:
                    run.update(ok=False, code="cli_job_failed", stopped_by=END_UNRECORDED, ended=True,
                               ended_at_ns=time.time_ns(), records=str(job_root / "records"))
                    if _work_in_project(run):
                        run["work_in_project"] = True  # (Review F4, F8) See _worker_job.
                    if _private_left(job_root):
                        # Source323a (A1): its end kept the home (a login copy not taken back) and could not write
                        # that down either. Flagged here, so the step's start that follows tries the copy-back.
                        run["private_folder_left"] = True
                    _image_left(run, job_root)  # Line 4 (fix 2).
                    _kept(run, {})
                    _write_state(area, state)
            continue
        if marker is not None:
            if not _locks_exclude(jobs_root / "running", log):
                return recovered
            claim = _claim(marker, create=False)
            if claim is None:
                continue  # Still running, or it ended a moment ago.
        else:
            claim = None  # The record names no marker of this install: nothing can be told from it, or removed.
        done, run = False, None
        try:
            fresh = _read_state(area)  # The record as it is now, with the marker in hand.
            state.clear()
            state.update(fresh)
            run = next((row for row in state["runs"] if isinstance(row, dict) and row.get("marker") == name
                        and row.get("ended") is False), None)
            if run is None:
                done = True  # No run without an end names this marker any more.
                continue
            job_root = _named_inside(run.get("job_root"), area, jobs_root)
            copy = _named_inside(run.get("copy"), area, jobs_root)
            if marker is None or job_root is None or copy is None or not isinstance(run.get("provider"), str):
                diff = {"error": "recovery_failed", "detail": RECOVERY_FAILED + ": its record names a folder that is "
                        "not plainly inside its own area, so nothing was removed"}
            else:
                run["records"] = str(job_root / "records")
                diff = _reread(area, run, job_root, copy, log)
                _image_left(run, job_root)  # Line 4 (fix 2).
            run.update(ok=False, code=INTERRUPTED, ended=True, ended_at_ns=time.time_ns(),
                       stopped_by=RESULT_UNSAVED if _job_had_finished(run) else AR_RESTARTED,
                       handoff="", step_labels=[], seconds=None)
            if _work_in_project(run):
                run["work_in_project"] = True  # (Review F8) See _worker_job.
            _kept(run, diff)
            # Source339a F1: the end row before the record, as _end_run writes it: AR ending between the two leaves
            # a run that the next look closes again (a second row), never one with no end row at all. The row says
            # recovery closed the run, so a reader tells it from the end row _end_run may have written already.
            run["closed_by_recovery"] = True
            _closed_row(run)
            _write_state(area, state)
            recovered += 1
            done = True
        finally:
            if claim is not None:
                if done:
                    _release_or_keep(run or {}, marker, claim)
                else:
                    claim.close()  # The record could not be read or written: the marker stays for the next look.
    return recovered


CAPTURE_RECORD = "capture.json"  # In a run's records: written once the job's changes were taken into the project.
CAPTURE_STARTED = "capture-started.json"  # In a run's records: written immediately before the capture begins.


def _work_in_project(run: dict) -> bool:
    """Source327a (review F8): whether AR had already taken this run's changes into the project when its row was
    left without an end: its capture record is there (written right after the capture, before the row's end).
    (Review F9) Or its "capture started" note is: the capture had begun, and may have taken none, some or all of
    the files when AR's process ended. The kept copy holds the job's whole work and the capture writes whole files
    naming what is there, so carrying on in the kept copy is right in each case. Only the names are looked at."""
    for name in (CAPTURE_RECORD, CAPTURE_STARTED):
        try:
            if stat.S_ISREG(os.lstat(Path(run["records"]) / name).st_mode):
                return True
        except (OSError, KeyError, TypeError, ValueError):
            pass
    return False


def _job_had_finished(run: dict) -> bool:
    """Source327a (item 11): whether the job of a run with no end had itself finished: its summary (job.json) is
    the last thing a job writes into its records, after its changes were read. Only its name is looked at."""
    try:
        return stat.S_ISREG(os.lstat(Path(run["records"]) / "job.json").st_mode)
    except (OSError, KeyError, TypeError, ValueError):
        return False


def _marker_area(marker: Path, jobs_root: Path) -> Path | None:
    """The step area a marker names, when it is one of this install's (cli-jobs/<copy>/<step>); None otherwise."""
    try:
        info = os.lstat(marker)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_MARKER_BYTES:
            return None
        named = Path(json.loads(marker.read_text(encoding="utf-8"))["area"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if {named.name, named.parent.name} & {"", ".", "..", "running"}:
        return None
    area = _within(jobs_root / named.parent.name / named.name, jobs_root)  # By its two names, inside this cli-jobs.
    return area if area is not None and area.is_dir() else None


def recover_interrupted_jobs(jobs_root: Path, *, log=None) -> int:
    """Source318a: every area that has a marker under cli-jobs/running. Called at AR's start, on a background thread
    (gateway_cli_routes), so an interrupted run's private folder does not wait for its own step to run again.
    Reads a short folder listing. A marker is removed only after its area's record was read and no run without an
    end names it (AR ended between its two writes); an unreadable record leaves its markers where they are.
    Source327a (item 5): a marker that names no area (a part file, or an empty marker of before) and that nobody
    holds is removed; before, it stayed for ever."""
    jobs_root = Path(jobs_root)
    folder = jobs_root / "running"
    try:
        names = sorted(name for name in os.listdir(folder)
                       if name.endswith((".json", MARKER_PART)))[:MAX_MARKERS_READ]
    except OSError:
        return 0
    if not names or not _locks_exclude(folder, log):
        return 0
    recovered, areas = 0, {}
    for name in names:
        area = None if name.endswith(MARKER_PART) else _marker_area(folder / name, jobs_root)
        if area is not None:
            areas.setdefault(area, []).append(folder / name)
        else:
            # Source327a (item 5): it names no area, so no record will ever answer for it. Held by nobody, it goes
            # (a job that is starting right now holds its part file's lock; review F5: and while one is between
            # making its file and locking it, this waits).
            with _MARKER_MAKING:
                claim = _claim(folder / name, create=False) if _unreadable_marker(folder / name) else None
                if claim is not None:
                    _release(folder / name, claim)
                    _say(log, "cli_job.unreadable_marker_removed", "A job marker that named no area, held by "
                         "nobody, was removed.", marker=name[:128])
    for area, markers in areas.items():
        held = _area_lock(area)
        unread = None
        with held.lock:
            try:
                state = _read_state(area)
                recovered += _recover_interrupted(area, state, log=log)
                left = _remove_left_folders(area, state, log)  # Source321a: a folder left at an end is tried again.
            except (ValueError, OSError) as noted:
                # An unreadable record: its markers stay, for its own step's next start to report. Check (3): the
                # note is written after the lock is let go.
                unread = noted
            else:
                named = left | {Path(run["marker"]).name for run in state["runs"] if isinstance(run, dict)
                                and run.get("ended") is False and isinstance(run.get("marker"), str)}
                for marker in markers:
                    if marker.name not in named:
                        claim = _claim(marker, create=False)
                        if claim is not None:
                            _release(marker, claim)  # Nobody runs it and no run without an end names it.
        if unread is not None:
            note_failure("cli_job.start_recovery_record_unreadable",
                         "A step's job record could not be read or recovered at AR's start; its interrupted "
                         "runs were left for the step's next start.",
                         component="cli_job_fabric", error=unread, code="job_record_unreadable",
                         correlation={"step_area": area.name})
    return recovered


def _record_at_start(area: Path, log=None, provider: str | None = None) -> dict:
    """A step's record as its next job reads it: after this step's own interrupted run is recovered, and never while
    another thread's recovery of it is half done. It waits for no other area's recovery.
    Source323a (A1): a private folder an ended run of this step left is tried again here too (before, only AR's
    start did), so a login copy that could not go back is taken back before this step's next job copies the login."""
    held = _area_lock(area)
    with held.lock:
        state = _read_state(area)
        _recover_interrupted(area, state, own_start=True, log=log)
        if any(isinstance(run, dict) and run.get("private_folder_left") is True for run in state["runs"]):
            # Source328a (item f): bounded, as a recovery's own cleanup of old scratch folders is.
            _remove_left_folders(area, state, log, seconds=SCRATCH_REMOVAL_SECONDS, provider=provider)
        return state


def _end_failed(area: Path, state: dict, run: dict, claim, log=None) -> None:
    """Source318a: the CLI ran and AR's own end of the job failed (a step after the job raised, or its outcome could
    not be written). The run stays in the record as stopped, with what it changed read afresh, as an interrupted
    run's is, instead of being dropped with its work."""
    job_root = Path(run["job_root"])
    run["records"] = str(job_root / "records")
    diff = _reread(area, run, job_root, Path(run["copy"]), log)
    run.update(ok=False, code="cli_job_failed", stopped_by=END_FAILED, handoff="", step_labels=[], seconds=None)
    _kept(run, diff)
    _end_run(area, state, run, claim, log)


def _job_raised(area: Path, state: dict, run: dict, claim, error: BaseException, log=None) -> None:
    """What an error out of _run_job leaves in the record. Only a job that never ran leaves no run."""
    if not getattr(error, "job_ran", False):
        _drop_run(area, state, run, claim)
    elif isinstance(error, Exception):
        _end_failed(area, state, run, claim, log)
        try:
            error.recorded = True
        except AttributeError:
            pass
    else:
        claim.close()  # AR itself is being stopped: the run keeps its marker and is recovered at the next start.


def jobs_root_of(fabric) -> Path | None:
    """cli-jobs under the state root, as the CLI routes' owner holds it; None for a fabric with no workspace store."""
    try:
        return Path(fabric.workspace_experiments.database_path).parents[1] / "cli-jobs"
    except (AttributeError, IndexError, TypeError):
        return None


# --- What each stop was and what it kept, in plain words ----------------------------------------------------------------

_REASON_WORDS = {
    AR_RESTARTED: "AR restarted while it was running",
    RESULT_UNSAVED: "it had finished, but AR restarted before its step's result was saved",
    "nothing_new": "it was busy but did nothing new for a whole watch period",
    "long_command": "its commands kept working, with no new result, for as long as commands may",
    "learned_quiet": "its model went quiet for longer than this route's learned limit",
    "no_progress": "it made no progress",
    "job_ceiling": "it reached the job's time ceiling",
    "lease_end": "its resource lease could not be extended",
    "looping": "it repeated the same step with the same result",
    "waiting_for_input": "it was waiting for input nobody could give",
    "retrying": "it could not reach its model",
    "never_connected": "it never connected to its model",
    "connection_gone": "its connection to its model was gone",
    # Source321a: what the CLI itself reported, and how its process ended. The lead read the bare word before.
    "rate_limited": "its provider said the rate limit was reached",
    "signed_out": "its CLI was not signed in, or its sign-in was refused",
    "quota": "its provider reported a billing or quota problem",
    "context_full": "its conversation no longer fit the model's context window",
    "model_unavailable": "its provider did not have the model it asked for",
    "provider_failed": "its provider reported a failed turn",
    "approval_requested": "it asked for an approval nobody could give",
    # 60588d5 / 06ccab4: the CLI's own tools and AR's tool server in a job. The lead read the bare word before.
    "config_refused": "its CLI refused the job's tool settings",
    "disallowed_tool": "its CLI used a tool or did something this job does not allow",
    "second_agent": "it tried to start a second agent, which a job may not do",
    "bridge_refused": "its CLI refused AR's tool server",
    "response_before_list": "its CLI began answering before AR had given it its tools",
    "model_access_refused": "its provider refused it access to the model it asked for",
    "cancelled": "it was cancelled",
    "cli_not_found": "the CLI's program was not found",
    "cli_permission_denied": "AR was not allowed to start the CLI",
    "cli_start_busy": "the system was too busy to start the CLI",
    "cli_start_failed": "the CLI could not be started",
    "cli_io_failed": "AR could not pass the CLI its input or read its output",
    "workflow_deadline": "the workflow's time limit ended it",
    "application_deadline": "the request's time limit ended it",
    "user_cancelled": "the person pressed Stop",
    "host_stopping": "AR was stopping",
    "caller_cancelled": "its caller was cancelled",
    "cli_job_capture_failed": "it finished, but AR could not take what it changed into the project",
    "cli_job_copy_failed": "AR could not prepare its copy of the project",
    "cli_job_project_changed": "the project changed since the first job, so its work could not be carried on",
    "cli_sandbox_unavailable": "it could not be contained here, so it was not run",
    "cli_job_failed": "the CLI job could not run",
    "cli_job_host_failed": "AR's own machine could not do its part (a full disk or a like fault), so no other "
                           "route was tried",
    "cli_exit_error": "the CLI ended with an error",
    "cli_job_grant_gone": "the task's permission to change the project was gone, so its work was not taken into the "
                          "project",  # GRANT_GONE, defined further down with its reader.
    "review_contract_invalid": "its judgment could not be read, twice",
    "capture_clash": "its work clashed with other work in the same files: AR took what merged and sent the step to "
                     "its repair round",  # merge1: CAPTURE_CLASH.
    "worker_no_change": "in a fix round it changed nothing twice while its open findings (review, failed test or "
                        "clash) stood, so the step ended without another review",  # imgfix2 (C3): NO_CHANGE.
    # way2-2 fix 3: the host refused the self-build author's finished work (_author_refused); the run's own words say
    # why (its stop_said), these are said when they can't be read.
    "self_build_job_refused": "AR did not take the self-build author's work, so no candidate was sealed and no "
                              "other route was tried",
    # sbfix1 (1): the author's job ended well but changed no file of AR's source; another login may take the step.
    "author_no_change": "the self-build author's job changed no file of AR's source, so there was nothing to seal; "
                        "another login may take the step",
    # sbfix1 (3): this request's self-build candidate limit is used up (task_build_authorization's ledger).
    "candidate_limit_reached": "this request's self-build candidate limit is used up, so no candidate was sealed",
    INTERRUPTED: "AR restarted while it was running",
    END_FAILED: "it ran, but AR could not finish the job's end",
    END_UNRECORDED: "AR could not record how it ended",
}


def _patch_there(path) -> bool:
    """Whether a run's saved patch is still a regular file (nothing is opened). Unknown (an error) counts as there."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False
    except (OSError, TypeError, ValueError):
        return True


def stop_said(run: dict) -> dict:
    """One stopped run for the lead's result text: the reason and what was kept, in plain words."""
    word = run.get("stopped_by") or run.get("code") or "unknown"
    reason = _REASON_WORDS.get(word) or _REASON_WORDS.get(run.get("code")) or str(word)
    if isinstance(run.get("stop_said"), str) and run["stop_said"] and word in _REASON_WORDS:
        reason = run["stop_said"]  # Source320a: the watch's own words for this stop (its real length, and whose).
    elif run.get("stopped_by") is None and type(run.get("signal")) is int and run["signal"] in _SIGNALS_READ:
        # Source338a (B7): a process no stop of AR's ended, and a signal is known or likely: said in what is known.
        name = f"signal {run['signal']} ({_SIGNALS_READ[run['signal']]})"
        if run.get("signal_from") == "process_signal":
            reason = f"its CLI's process was ended by {name}, with no stop or cancel of AR's recorded for it"
        else:  # L3: 128 + N is the code a process ended by signal N leaves, but a CLI can also return it itself.
            reason = (f"its CLI ended with exit code {run.get('returncode')}, the code a process ended by {name} "
                      "leaves, with no stop or cancel of AR's recorded for it")
    if run.get("no_job_ran"):
        kept = "no job ran, so there is nothing to keep"
    elif run.get("role") == "reviewer":
        kept = "nothing to keep (a review changes no file)"
    elif run.get("patch") and not _patch_there(run["patch"]):
        # Source327a (item 8): looked at now, not only when the run ended. A patch file that is gone is not kept.
        kept = "nothing is kept: the patch AR had saved for it is no longer there"
    elif run.get("patch") and run.get("patch_bytes"):
        files = run.get("patch_files")
        kept = ("its changes so far are kept as a patch" + (f" ({files} file{'s' if files != 1 else ''} changed)"
                                                            if isinstance(files, int) and files else ""))
        if run.get("patch_older_than_failure"):
            kept += ("; that patch is from before AR's last reading of its changes, which failed ("
                     + str(run["patch_older_than_failure"])[:160] + "), so later changes may be missing")
    elif run.get("patch"):
        kept = "nothing to keep (it had changed no file)"
    else:
        kept = "nothing was kept: " + str(run.get("diff_problem") or "it left no patch")
    ignored = run.get("ignored_files")
    if type(ignored) is int and ignored > 0 and not run.get("no_job_ran") and run.get("role") != "reviewer":
        # Source327a (item 12): said, not kept. Before, a job that made only such files "had changed no file".
        if kept == "nothing to keep (it had changed no file)":
            kept = "nothing to keep (it changed no file the project keeps)"
        kept += (f"; {ignored} file{'' if ignored == 1 else 's'} it made that the project ignores "
                 f"{'was' if ignored == 1 else 'were'} not kept")
    code = str(run.get("code") or "unknown")
    return {"workload_id": str(run.get("operation") or "")[:128], "role": str(run.get("role") or "worker"),
            "provider": str(run.get("provider") or "")[:64], "code": code[:64], "reason": reason[:300],
            "kept": kept[:400],
            "line": (f"The {run.get('role') or 'worker'} job on {run.get('provider')} for step "
                     f"{run.get('operation') or '?'} stopped: {reason}. Kept: {kept}.")[:800]}


def jobs_seen(fabric, steps, since_ns: int) -> tuple[list[dict], list[str], list[str]]:
    """Source318a: the stopped own-tools runs of a workflow's steps since it began, oldest first. `steps` is
    (workload_id, experiment_id) pairs. These steps' own interrupted runs are recovered first, so a restart's stop
    is in the list.
    Source322a: and, from the same one read of each step's record, the step of each run that has no end yet (a job
    still running or still ending, or one whose end could not be written), oldest first. A run is in one list or
    the other, never in both.
    Source323a (A5): and third, each step whose record could not be read (in the order given). Before, such a step
    was left out without a word, so its stopped jobs were missing from the report and nothing said so."""
    root = jobs_root_of(fabric)
    if root is None or not root.is_dir():
        return [], [], []
    found, no_end, unread = [], [], []
    for workload_id, experiment_id in steps:
        area = root / _token(experiment_id) / _token("workload-" + workload_id)
        if not area.is_dir():
            continue
        held = _area_lock(area)
        try:
            with held.lock:
                state = _read_state(area)
                _recover_interrupted(area, state, cancel_images=image_canceller(fabric))
                _cancel_left_workspace_images(area, image_canceller(fabric))  # imgtool1
            runs = state["runs"]
        except (ValueError, OSError) as noted:
            note_failure("cli_job.job_report_record_unreadable",
                         "A step's job record could not be read or recovered for the job report; its stopped jobs "
                         "may be missing from the report.",
                         component="cli_job_fabric", error=noted, code="job_record_unreadable",
                         correlation={"workload_id": workload_id})
            unread.append(str(workload_id)[:128])
            continue
        for run in runs:
            started = run.get("started_at_ns")
            if (isinstance(run, dict) and run.get("ok") is False and run.get("ended") is True
                    and type(started) is int and started >= since_ns):
                found.append((started, stop_said({**run, "operation": run.get("operation") or workload_id})))
            elif (isinstance(run, dict) and run.get("ended") is False and type(started) is int
                  and started >= since_ns):
                no_end.append((started, str(run.get("operation") or workload_id)[:128]))
    return ([said for _, said in sorted(found, key=lambda pair: pair[0])],
            [step for _, step in sorted(no_end, key=lambda pair: pair[0])], unread)


def _run_of_call(fabric, *, experiment_id: str, workload_id: str, request_id: str) -> dict | None:
    """AR's row for the run of exactly this model call, or None (no such run, no record, or one that cannot be read).
    The step's own interrupted run is recovered first under its area's lock, as jobs_seen does, so this never races
    the recovery thread of AR's start: whoever holds the lock first closes the row and the other finds it closed.
    Never raises."""
    root = jobs_root_of(fabric)
    if root is None or not isinstance(request_id, str) or not request_id:
        return None
    area = root / _token(experiment_id) / _token("workload-" + workload_id)
    try:
        if not area.is_dir():
            return None
        held = _area_lock(area)
        with held.lock:
            state = _read_state(area)
            _recover_interrupted(area, state, cancel_images=image_canceller(fabric))
            _cancel_left_workspace_images(area, image_canceller(fabric))  # imgtool1
    except (ValueError, OSError) as noted:
        note_failure("cli_job.run_record_read_failed",
                     "The job record for one model call could not be read or recovered; the step stays as it was.",
                     component="cli_job_fabric", error=noted, code="job_record_unreadable",
                     correlation={"workload_id": workload_id})
        return None
    return next((row for row in reversed(state["runs"])
                 if isinstance(row, dict) and row.get("request_id") == request_id), None)


def interrupted_run(fabric, *, experiment_id: str, workload_id: str, request_id: str) -> dict | None:
    """Source319a (baby step 5, build 2b): the run of exactly this model call, when AR's record shows it closed as
    interrupted by a restart; None otherwise (no such run, or one still running).
    Source327a (item 11): and when the record shows it ended in any other way. The question is only asked about
    a step found running with nobody running it, so an end in the record means the job is over and the step's own
    result was never saved (AR's process ended between the two). Before, such a step stayed running for ever, its
    result "unknown". Now it is answered like the restart it is: the step runs again, from what the job kept.
    Never raises: a record that cannot be read answers None, and the step stays as it was."""
    run = _run_of_call(fabric, experiment_id=experiment_id, workload_id=workload_id, request_id=request_id)
    if run is None or run.get("ended") is not True:
        return None
    return dict(run)


def died_unnamed(fabric, code: str, *, spec, workflow_context, original_by_id, operation_id: str,
                 attempt: int) -> bool:
    """Source325a (baby step 5): whether the own-tools job of exactly this attempt of a step died with no reason AR
    names. Asked by the failed-step path about a failure whose own record says it was an own-tools job; `code` is that
    record's code. Two ends say only "it died":
    - cli_exit_error: the CLI's process ended with an error and nothing of AR's had stopped it. A stop of the watch's,
      a failure line the CLI printed included, is normally raised before this code is given
      (cli_job_runner.run_cli_job). A last line the CLI printed as it exited can be missed (its reader may deliver it
      after the process loop's last look): that job then gets one retry it did not need.
    - provider_failed whose stop word in AR's row for that job is the code itself: the CLI reported a failure the
      job's parsers have no name for. A named one has a code of its own (rate limit, sign-in or quota, a full
      context) or a word of its own ("model_unavailable").
    The row is found as interrupted_step finds it. False in every other case, also when the row is not there, has
    no end or cannot be read: the step then moves on as it did before. Asking changes nothing of the job it asks
    about; reading the record can close a run of that step that a restart interrupted, as every reader of it does
    (_run_of_call). Never raises."""
    if code == "cli_exit_error":
        return True
    if code != "provider_failed":
        return False
    try:
        experiment_id = step_experiment(fabric, spec, workflow_context, original_by_id)
        if experiment_id is None:
            return False
        from .model_harness_runtime import recursive_request_id
        run = _run_of_call(fabric, experiment_id=experiment_id, workload_id=spec["workload_id"],
                           request_id=recursive_request_id(operation_id, spec["workload_id"], attempt))
    except Exception as noted:
        note_failure("cli_job.death_lookup_failed",
                     "Whether the job died with no named reason could not be looked up; the step moves on as before.",
                     component="cli_job_fabric", error=noted, code="death_lookup_failed",
                     correlation={"workload_id": spec.get("workload_id") if isinstance(spec, dict) else None})
        return False
    return (run is not None and run.get("ended") is True and run.get("code") == code
            and run.get("stopped_by") == code)


def step_experiment(fabric, spec, workflow_context, original_by_id) -> str | None:
    """Source319a: the project copy whose record holds this step's own-tools runs, found as the step itself finds it:
    an editing worker's own copy (run_worker), a reviewer's the copy of the one editing worker it reviews
    (run_reviewer). None for any other step: a host test, a worker that edits no project copy."""
    authority = getattr(fabric, "task_workspace_authority", None)
    if authority is None or workflow_context is None or "test_command" in spec:
        return None
    owner = None
    if spec.get("role") == "worker" and spec.get("routing_phase") == EDIT_PHASE:
        owner = spec
    elif spec.get("role") == "reviewer":
        original = original_by_id.get(spec["workload_id"]) or {}
        edits = [key for key in original.get("depends_on", ()) if key in original_by_id
                 and original_by_id[key].get("routing_phase") == EDIT_PHASE
                 and "test_command" not in original_by_id[key]]
        if len(edits) == 1:
            owner = original_by_id[edits[0]]
    if owner is None:
        return None
    task = authority.assignment_context(owner["capsule_id"], workflow_context.get("original_request"))
    experiment = None if task is None else task["options"].get("experiment_id")
    return experiment if isinstance(experiment, str) and experiment else None


def interrupted_step(fabric, *, workloads, workload_id: str, capsule_of, workflow_context, original_by_id,
                     operation_id: str, attempt: int):
    """Source319a (baby step 5, build 2b): the supervisor's question about a step it found running with nobody
    running it. When AR's record shows the own-tools job of exactly this attempt closed as interrupted by a restart,
    the answer is that failure code and `record`, the call that writes the end record the attempt's model call never
    had. The supervisor calls `record` only after it has proven the dead process's hold on capacity gone; the step
    then fails like any other and the ordinary failed-step path runs it again, from the kept patch (_worker_job).
    None in every other case, and the step stays as it was. The end record carries the row's own two facts (the
    route's exchange, and that the call was an own-tools job), so the failed-step path treats every route alike.
    Asking writes nothing. Neither this nor `record` ever raises: any error is one log line and the answer None
    (or False), so the worst case is the restart's own stop.
    Source331a: first, a step whose attempt was refused at its start (refused_attempt): the answer is that refusal, as
    its record proves it, with a `record` that writes nothing (the attempt's end is already in that record)."""
    def session_of():
        # Source331a (review F1): the agent's session, read only once a refuse command is found, so a step with no
        # refusal reads nothing more than before and one error stays one line.
        return capsule_of(next(row for row in workloads if row["workload_id"] == workload_id)).session
    try:
        refusal = refused_attempt(fabric, session_of=session_of, operation_id=operation_id, workload_id=workload_id,
                                  attempt=attempt)
    except Exception as error:
        _step_not_read(fabric, workload_id, attempt, "refusal", error)
        refusal = None
    if refusal is not None:
        return refusal, _already_recorded
    try:
        spec = next(row for row in workloads if row["workload_id"] == workload_id)
        experiment_id = step_experiment(fabric, spec, workflow_context, original_by_id)
        if experiment_id is None:
            return None
        from .model_harness_runtime import recursive_request_id
        run = interrupted_run(fabric, experiment_id=experiment_id, workload_id=workload_id,
                              request_id=recursive_request_id(operation_id, workload_id, attempt))
        if run is None:
            return None
        session = capsule_of(spec).session
    except Exception as error:
        _step_not_read(fabric, workload_id, attempt, "asking", error)
        return None

    def record() -> bool:
        try:
            return fabric.harness.runtime.record_interrupted_attempt(
                session, operation_id=operation_id, workload_id=workload_id, attempt=attempt,
                error=OwnToolsError(INTERRUPTED, "AR restarted while this step's own-tools job was running"
                                    if run.get("stopped_by") == AR_RESTARTED else
                                    "AR restarted after this step's own-tools job had ended and before the step's "
                                    "result was saved"),
                exchange_host_only=run.get("host_only_exchange") is True,
                own_tools_job=run.get("own_tools_job") is True) is True
        except Exception as error:
            _step_not_read(fabric, workload_id, attempt, "recording", error)
            return False
    return INTERRUPTED, record


_REFUSED_RECORD = ("recursive.model.accepted", "recursive.model.started", "recursive.model.failed")


def refused_attempt(fabric, *, session_of, operation_id: str, workload_id: str, attempt: int):
    """Source331a (baby step 5): the refusal this attempt's own record proves, or None. A step refused at its start
    (the reviewer the run refuses, Source329a; a route gone at the step's start, or changed since the round's admission,
    Source330a) has its call's accept, start and failed end written by one command, recursive.model.refuse.<request
    id>, and nothing is sent (model_harness_runtime.execute_borrowed_role). That command is the proof: it exists, it
    wrote to this attempt's stream, and what it wrote is exactly this attempt's three events, in that order. A call
    whose end came in a second append had started, and something may have been sent: it has no such command and the
    answer is None, as for every other record. The answer is the refusal as its record restores it (its route code).
    `session_of()` gives the agent's session; it is called only when the refuse command exists.
    Reads only; may raise on a store that cannot be read (the caller answers None then)."""
    from .model_harness_runtime import _hash_id, operation_stream_id, recursive_request_id
    from .orchestrator_fabric import ModelRouteExecutionUnavailable
    from .provider_failure_receipts import restore_provider_failure
    store = fabric.harness.runtime.store
    correlation_id = f"recursive-model/{workload_id}/{attempt}"
    # The command's id is the one the runtime gives it (model_harness_runtime._append), from its name and correlation.
    # One indexed read; with no refuse command (every step that was not refused) nothing else is read.
    command = store.read_command_range(_hash_id(
        "command", "recursive.model.refuse." + recursive_request_id(operation_id, workload_id, attempt), correlation_id))
    if command is None:
        return None
    stream_id = operation_stream_id(session_of(), operation_id)
    if command[0] != stream_id:
        return None
    events = store.read_correlation(stream_id, correlation_id)
    if (tuple(event.event_type for event in events) != _REFUSED_RECORD
            or [event.sequence for event in events] != list(range(command[1], command[2] + 1))):
        return None
    failed = events[2].payload
    error = restore_provider_failure(failed.get("provider_failure"))
    if (not isinstance(error, ModelRouteExecutionUnavailable) or failed.get("error_code") != error.code
            or failed.get("error_type") != "ModelRouteExecutionUnavailable"
            or failed.get("workload_id") != workload_id or failed.get("attempt") != attempt):
        return None
    return error


def _already_recorded() -> bool:
    """Source331a: the `record` of a refused attempt. Its end is already in its record (the refusal's one append), so
    nothing is written."""
    return True


def _step_not_read(fabric, workload_id, attempt, stage: str, error) -> None:
    """One log line for a step whose interrupted job could not be checked or recorded. Best effort."""
    try:
        log = getattr(fabric, "operation_log", None)
        if log is not None:
            log.emit(level="WARNING", event_type="cli_job.interrupted_step.not_read", component="harness.native-cli",
                     message="A step left running by a restart could not be checked for an interrupted own-tools "
                             "job; it stays as it was",
                     details={"workload_id": str(workload_id)[:128], "attempt": attempt, "stage": stage,
                              "error_type": type(error).__name__})
    except Exception:
        pass


def _project_lay(authority, experiment_id: str, changes=None):
    """sw24 (the auditor's decisions A and E of 11-18): what a job copy's base holds at the project's paths: the
    project as AR's copy holds it now. With `changes` (a reviewer's candidate), those paths hold the checkpoint's
    bytes instead, so the candidate written after the base commit makes the copy what the host's test step reads."""
    from .cli_job_runner import ProjectLay
    from .workspace_materialization import experiment_root, read_experiment
    checkpoint = authority.get_snapshot(read_experiment(authority, experiment_id)["checkpoint_id"])
    rows = {row["path"]: row for row in checkpoint["files"]}
    held = {item["path"]: (item["old"], bool(int(rows.get(item["path"], {}).get("mode") or 0) & 0o111))
            for item in changes or ()}
    return ProjectLay(root=experiment_root(authority, experiment_id), known=frozenset(rows), held=held)


def _project_source(authority, experiment_id: str) -> tuple[Path, str]:
    """Copy B's source: the top of the git repo the project came from (a folder the person listed), else AR's own
    project copy (a blank project, a folder that isn't a repo's top, or a non-git folder: bounded, already selected)."""
    from .workspace_materialization import experiment_root, project_git_source, read_experiment
    checkpoint = authority.get_snapshot(read_experiment(authority, experiment_id)["checkpoint_id"])
    git = project_git_source(authority, checkpoint)
    if git is not None and git.prefix == "" and (Path(git.command[2]) / ".git").exists():
        return Path(git.command[2]), "git"
    return experiment_root(authority, experiment_id), "project_copy"


# --- The live view ---------------------------------------------------------------------------------------------------

class _Activity:
    """The job's watch states as rows in the existing activity view; every row says the tools are the CLI's own."""

    def __init__(self, on_stream_event, role: str, provider: str):
        self.on_stream_event, self.role, self.provider, self.count = on_stream_event, role, provider, 0

    def __call__(self, row: dict, status: str = "running") -> None:
        if self.on_stream_event is None:
            return
        from .chat_activity import activity_event
        label = f"Own tools ({self.provider}): {row.get('state', '')}"
        if row.get("note"):
            label += f", {row['note']}"
        details = {"tools": "own", "role": self.role, **{key: row[key] for key in (
            "step", "for_seconds", "steps", "retries", "message") if row.get(key) is not None}}
        event = activity_event(f"cli-job-{self.role}", "model", status, label, details=details)
        self.count += 1
        try:
            self.on_stream_event(ModelStreamEvent(sequence=self.count, event_type=event.event_type,
                                                  activity=event.activity))
        except Exception:
            pass  # The view never fails the job.


# --- Reading a job-written copy as data ------------------------------------------------------------------------------

def _read_copy_file(copy: Path, relative: str, limit: int) -> bytes | None:
    """One regular file's bytes from a copy a job wrote, never following a link; None for anything else or too big."""
    current = Path(copy)
    for part in relative.split("/"):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode):
            return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        return None
    with os.fdopen(os.open(current, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)),
                   "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            return None
        data = handle.read(limit + 1)
    return None if len(data) > limit else data


def _diff_readable(outcome) -> None:
    """The job's changes as AR reads them: the diff step ran, and a non-empty patch has its names list."""
    diff = outcome.diff if isinstance(outcome.diff, dict) else {}
    if diff.get("error") or "patch_bytes" not in diff:
        # Source318a: in plain words (job_diff's detail), with the code after it.
        raise ValueError(f"{diff.get('detail') or 'the step that reads the job changes gave no result'} "
                         f"({diff.get('error') or 'no result'})")
    if diff["patch_bytes"]:
        from .cli_job_runner import NAMES_NEXT
        records = Path(outcome.records)
        if not any(os.path.lexists(records / name) and stat.S_ISREG(os.lstat(records / name).st_mode)
                   for name in ("diff.names", NAMES_NEXT)):
            raise ValueError("the job's list of changed files is missing or too large")
        _changed_names(records)  # Source328a (item h): and it is this patch's own (ValueError otherwise).


def _names_list(path: Path) -> tuple[list[tuple[str, str]], str | None] | None:
    """One names file: its (status, path) pairs, and the sha256 of the patch it says it is of (None: a list of
    before Source328a, which says none). None when there is no such file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    from .cli_job_runner import MAX_NAMES_BYTES, NAMES_OF_PATCH
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_NAMES_BYTES + 128:  # The list, and its last pair.
        raise ValueError("the job's list of changed files is not a small regular file")
    fields = path.read_bytes().split(b"\0")
    pairs, of_patch = [], None
    if len(fields) >= 3 and fields[-3] == NAMES_OF_PATCH.encode():
        of_patch = fields[-2].decode("ascii", "replace")
        fields = fields[:-3] + [b""]
    for index in range(0, len(fields) - 1, 2):
        status, name = fields[index].decode("ascii", "replace"), fields[index + 1].decode("utf-8", "replace")
        if status and name:
            pairs.append((status[:1], name))
    return pairs, of_patch


def _changed_names(records: Path) -> list[tuple[str, str]]:
    """(status, path) pairs from the job's name-status list, made by git inside the job's sandbox.
    Source328a (item h): only the list of the patch that is there. A list says which patch it is of; the one on its
    way in (AR ended before it got its name) is read when it is this patch's; a list that says another patch is not
    read at all (ValueError: the count is then "not known", never the count of another reading). A list of before
    this build says no patch and is read as before.
    (Review R10) [] only when there is no list file at all. A list that was found and not accepted, with no other
    that is, raises the same ValueError: before, a lone list on its way in that named another patch read as "no
    changed files" for a patch that has bytes."""
    from .cli_job_runner import NAMES_NEXT, _file_sha256
    patch = records / "diff.patch"
    try:
        there = stat.S_ISREG(os.lstat(patch).st_mode)
    except FileNotFoundError:
        there = False
    patch_sha256, not_accepted = None, False
    for name in (NAMES_NEXT, "diff.names"):
        read = _names_list(records / name)
        if read is None:
            continue
        pairs, of_patch = read
        if of_patch is None:
            if name == "diff.names":
                return pairs
            not_accepted = True  # A list on its way in always says its patch; one that does not is nothing AR wrote.
            continue
        if there and patch_sha256 is None:
            patch_sha256 = _file_sha256(patch)
        if of_patch == patch_sha256:
            return pairs
        not_accepted = True
    if not_accepted:
        raise ValueError("the job's list of changed files is from another reading than its patch")
    return []


def capture(fabric, *, experiment_id: str, principal_id: str, copy: Path, records: Path, workspace_task,
            workload=None, workflow=None, finishing=False, original_request=None) -> dict:
    """Check and reserve the whole native diff before merging any file into the experiment."""
    from .cli_job_runner import read_job_base, read_project_record
    from .task_workspace_authorization import canonical_task_path
    from .workspace_file_edits import MAX_EDIT_BYTES
    from .workspace_materialization import IMAGE_SUFFIXES, MAX_IMAGE_BYTES, image_kind
    options = workspace_task["options"]
    open_task = bool(workspace_task.get("open"))
    editable, deletable = set(options["editable_paths"]), set(options.get("deletable_paths") or ())
    included, outside, saved, takes = [], [], [], []
    for status, path in _changed_names(records):
        # Only additions are disposable. Tracked changes and removals still consume grants.
        if status == "A" and path not in editable and (
                path.endswith((".pyc", ".pyo"))
                or {"__pycache__", ".pytest_cache", ".ruff_cache"}.intersection(path.split("/")[:-1])):
            continue
        change = {"A": "added", "D": "deleted", "M": "modified", "T": "type changed"}.get(status, status)
        if not canonical_task_path(path) or not (open_task and not editable or path in editable):  # imgfix2 (C2)
            outside.append({"path": path, "change": change, "reason": "not one of the assignment's editable files"})
            continue
        if status == "D":
            if path not in deletable and not (open_task and path in editable):
                outside.append({"path": path, "change": change, "reason": "a removal this assignment does not allow"})
                continue
            content = _Image(None) if path.lower().endswith(IMAGE_SUFFIXES) else None
        elif path.lower().endswith(IMAGE_SUFFIXES) and image_kind(
                path, image := _read_copy_file(copy, path, MAX_IMAGE_BYTES) or b""):
            content = _Image(image)  # Step 4b: a real image, as bytes, never merged. Any other bytes: as before.
        else:
            data = _read_copy_file(copy, path, MAX_EDIT_BYTES)
            if data is None:
                outside.append({"path": path, "change": change,
                                "reason": "a link, not a regular file, or over 512 KiB"})
                continue
            try:
                content = data.decode("utf-8")
            except UnicodeDecodeError:
                outside.append({"path": path, "change": change, "reason": "not UTF-8 text"})
                continue
        takes.append((path, change, content))
    if outside:
        raise ValueError("Nothing published. Files outside the write grant or unsupported: " +
                         ", ".join(row["path"] + " (" + row["reason"] + ")" for row in outside))
    paths = [path for path, _, _ in takes]
    maximum = options.get("max_writes")
    if maximum is not None and len(paths) > maximum:
        raise ValueError(f"Nothing published. max_writes is {maximum} for: " + ", ".join(paths))
    # Both None: a copy made before sw24 and merge1, taken as before (counted as "unmerged").
    started, base = read_project_record(copy), read_job_base(copy)
    with _capture_lock(fabric, experiment_id):  # sw24b (point 4): from the first read to the last write or undo.
        # merge1b: the files AR's record holds as written with marks (fix 5), and of those, the ones this same step
        # wrote (fix 4: a capture being finished never merges into them again).
        marked = _read_clashes(_clash_record(fabric.workspace_experiments, experiment_id))["marked"]
        own_marked = frozenset(path for path, entry in marked.items() if finishing and isinstance(entry, dict)
                               and entry.get("workload") == _step_label(workload)
                               and entry.get("workflow") == workflow)
        if paths:
            authority = getattr(fabric, "task_workspace_authority", None)
            if authority is None or not original_request:
                raise ValueError("Nothing published. No workspace write grant for: " + ", ".join(paths))
            authority.reserve_capture(principal_id.removeprefix("capsule/"), original_request, experiment_id,
                                      str(Path(records).resolve()), paths)
        return _take(fabric, experiment_id, principal_id, takes, included, outside, saved, copy=copy, base=base,
                     started=started, records=records, step=_step_label(workload), workflow=workflow,
                     own_marked=own_marked, recorded=frozenset(marked))


def _take(fabric, experiment_id, principal_id, takes, included, outside, saved, *, copy, base, started, records,
          step, workflow, own_marked=frozenset(), recorded=frozenset()) -> dict:
    """Merge the reserved changes and roll back writes if a file cannot be saved."""
    authority = fabric.workspace_experiments
    clashes, written = [], []
    counts = dict.fromkeys(TAKEN_HOW, 0)
    for file_index, (path, change, content) in enumerate(takes):
        # Source296 (kick-off 1): an allowed edit AR can't save fails the whole capture, and the files it already saved
        # go back to what they were, so no job is "ok" with an assigned edit missing or half its edits in the copy.
        try:
            if isinstance(content, _Image):
                how, done, marks = _take_image(fabric, experiment_id, principal_id, path, content.data, base=base,
                                               started=started)
            else:
                how, done, marks = _take_file(fabric, experiment_id, principal_id, path, content, copy=copy,
                                              base=base, started=started, step=step, workflow=workflow,
                                              own_marked=own_marked, recorded=recorded, file_index=file_index,
                                              scratch=Path(records) / ("merge-" + uuid.uuid4().hex[:8]))
        except (ValueError, RuntimeError, OSError) as error:  # RuntimeError: WorkspaceExperimentConflict.
            undone = _undo_saved(authority, fabric, experiment_id, principal_id, saved)
            raise ValueError(f"AR could not save {path}: {type(error).__name__}: {str(error)[:200]}" + (
                "" if not undone else "; and could not put back " + ", ".join(undone[:10]))) from error
        counts[how] += 1
        if done is not None:
            saved.append(done)
            written.append({"path": path, "sha256": done[2], "how": how, "marks": marks})
        if how in ("marked", "not_written"):
            clashes.append({"path": path, "change": change, "marks": how == "marked"})
        if how != "not_written":  # "same" (already there, as a capture cut short leaves it) is included, as in sw24.
            included.append({"path": path, "change": change, **({"how": how} if how not in ("written", "same") else {})})
    captured = {"included": included, "outside": outside, "clashes": clashes, "counts": counts, "written": written}
    try:
        note_clashes(fabric, experiment_id, workload=step, workflow=workflow, captured=captured)
    except (ValueError, OSError) as error:
        # The record is what keeps marks from being accepted or written back, so no capture stands without it.
        undone = _undo_saved(authority, fabric, experiment_id, principal_id, saved)
        raise ValueError(f"AR could not save its record of clash marks: {type(error).__name__}" + (
            "" if not undone else "; and could not put back " + ", ".join(undone[:10]))) from error
    return captured


# --- merge1: the merge at capture, and AR's record of the files it wrote with clash marks -----------------------------

CAPTURE_CLASH = "capture_clash"  # A step whose capture met a clash: it goes to its repair round, never another route.
TAKEN_HOW = ("written", "merged", "same", "marked", "not_written", "unmerged")
_MARKS = re.compile(r"^(?:<<<<<<< AR-merge:project|>>>>>>> AR-merge:[A-Za-z0-9_.:-]+)\r?$", re.M)
CLASH_RECORDS = "clashes"  # Under cli-jobs: one record per project copy, kept only while it holds something.
_CLASH_GUARD = threading.Lock()


def has_marks(text) -> bool:
    """Whether a file's text still holds a clash region AR wrote (its own labelled lines, not any "<<<<<<<")."""
    return isinstance(text, str) and _MARKS.search(text) is not None


def _base_of(copy, base, started, path, project, authority=None):
    """("equal", None) when the project's file is still what the job's copy started from, ("bytes", that start)
    when AR saved it (b"" for a file that did not exist then), ("unknown", None) when AR knows only that it
    differs (sw24's start hash, and no bytes saved or stored for it), and ("unmerged", None) for a copy made
    before merge1 and sw24."""
    from .cli_job_runner import base_bytes
    if base is None and started is None:
        return "unmerged", None
    entry = (base or {"files": {}})["files"].get(path)
    if entry is not None and "sha256" in entry:
        if project is not None and hashlib.sha256(project).hexdigest() == entry["sha256"]:
            return "equal", None
        return "bytes", base_bytes(copy, entry)
    if started is None and entry is None:
        return "unmerged", None  # No record names this path's start (a copy made without a lay): taken as before.
    start = None if started is None else started.get(path)  # A path sw24's record does not name was not there.
    if (entry is not None and entry.get("absent")) or (entry is None and start is None):
        return ("equal", None) if project is None else ("bytes", b"")
    if project is not None and start is not None and hashlib.sha256(project).hexdigest() == start:
        return "equal", None
    stored = None if authority is None else _stored_bytes(authority, start)
    return ("bytes", stored) if stored is not None else ("unknown", None)


def _stored_bytes(authority, digest) -> bytes | None:
    """merge1b (the one answer): a file's start by its hash, when AR's store holds those bytes. A project copy's
    source checkpoint keeps each file as artifact sha256:<hash> (workspace_experiments), so a file two jobs of an
    open task both changed from the project's own start is merged. None when the store does not hold them (a file a
    capture had changed before the copy was made): such a file stays not_written."""
    from .workspace_file_edits import MAX_EDIT_BYTES
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        return None
    if digest == hashlib.sha256(b"").hexdigest():
        return b""
    store = getattr(authority, "artifact_store", None)
    try:
        manifest = None if store is None else store.get("sha256:" + digest)
        if manifest is None or not 0 < manifest.size_bytes <= MAX_EDIT_BYTES:
            return None
        data = b"".join(store.iter_range("sha256:" + digest, start=0, end_exclusive=manifest.size_bytes))
    except (KeyError, ValueError, OSError, RuntimeError, AttributeError) as noted:
        note_failure("cli_job.stored_file_read_failed",
                     "A file's start could not be read from AR's store; the file was left as the project has it.",
                     component="cli_job_fabric", error=noted, code="stored_file_unreadable",
                     correlation={"artifact_id": digest})
        return None
    return data if hashlib.sha256(data).hexdigest() == digest else None


def _take_file(fabric, experiment_id, principal_id, path, content, *, copy, base, started, scratch, step,
               workflow=None, own_marked=frozenset(), recorded=frozenset(), file_index=None):
    """merge1: one file of a finished job into the project copy, against what the job's copy started from (B), the
    project's file now (P) and the job's (J; None for a removal). P already J: "same", nothing written. P still B:
    J is written. Otherwise git merges the three: a clean merge is written ("merged"); a clash is written with its
    regions marked ("marked"). A removal against a change, or a file AR can't merge, stays as the project has it
    ("not_written"). Every write is the same compare-and-swap against P; when P moved in between, it is read and
    merged once more. Returns (how, (path, P's text or None, written sha) or None, whether the text has marks).
    merge1b: a write into a file AR's record holds as marked (`recorded`) whose text still has AR's marks is "marked"
    too (fix 5: a clean merge into, or a write over, a file that still has a clash's marks is a clash, so no test or
    review counts on it; text that merely holds the words, in a file AR never marked, is not), and a path is in AR's
    record before text with marks is written to it (fix 3). `own_marked` (fix 4, a capture being finished): a file this same step already wrote
    with marks and that still has them is never merged a second time; it counts as marked."""
    from .cli_job_runner import merge_three
    from .workspace_experiments import WorkspaceExperimentConflict
    from .workspace_file_edits import MAX_EDIT_BYTES, read_file, write_file
    authority = fabric.workspace_experiments
    job = None if content is None else content.encode("utf-8")
    for attempt in (1, 2):
        current = read_file(authority, fabric, experiment_id, path, principal_id=principal_id)
        there = bool(current.get("exists"))
        if there and "picture" in current:  # planfix1: a picture's read has no text to merge into.
            raise ValueError(f"{path} is a picture in the project; a text change can't be merged into it")
        project = current["content"].encode("utf-8") if there else None
        if path in own_marked and there and has_marks(current["content"]):
            return "marked", None, True
        if project == job:
            return "same", None, False
        known, start = _base_of(copy, base, started, path, project, authority)
        if known == "unknown" or (known == "bytes" and (job is None or project is None)):
            return "not_written", None, False
        how, text = ("written" if known == "equal" else "unmerged"), content
        if known == "bytes":
            try:
                clashed, merged = merge_three(project, start, job, scratch=scratch, step=step)
                text = merged.decode("utf-8")
            except (RuntimeError, UnicodeDecodeError) as noted:
                note_failure("cli_job.merge_failed",
                             "A file could not be merged; it was left as the project has it.",
                             component="cli_job_fabric", error=noted, code="merge_failed",
                             correlation={"experiment_id": experiment_id, "file_index": file_index})
                return "not_written", None, False
            if len(merged) > MAX_EDIT_BYTES:
                return "not_written", None, False
            if merged == project:
                return "same", None, False
            how = "marked" if clashed else "merged"
        if how != "marked" and path in recorded and has_marks(text):
            how = "marked"  # merge1b (fix 5)
        if how == "marked":
            _pre_note(fabric, experiment_id, path, workload=step, workflow=workflow)  # merge1b (fix 3)
        try:
            written = write_file(authority, fabric, experiment_id, path, principal_id=principal_id,
                                 expected_sha256=current["sha256"] if there else None, content=text)
        except WorkspaceExperimentConflict:
            if attempt == 2:
                raise
            continue
        return how, (path, current["content"] if there else None, written["sha256"]), has_marks(text)


class _Image:
    """Step 4b: an image file of a job's capture, its bytes (None: removed). Taken by _take_image, never merged."""
    __slots__ = ("data",)

    def __init__(self, data):
        self.data = data


def _image_start(base, started, path, project) -> str:
    """Step 4b: "equal" when the project's image is still what the job's copy started from (by sw24's and merge1's
    records of the start, as _base_of reads them), "moved" when it is not or AR cannot tell, "unmerged" for a copy
    made before both records (taken as before)."""
    if base is None and started is None:
        return "unmerged"
    digest = None if project is None else hashlib.sha256(project).hexdigest()
    entry = (base or {"files": {}})["files"].get(path)
    if entry is not None and "sha256" in entry:
        return "equal" if digest == entry["sha256"] else "moved"
    if started is None and entry is None:
        return "unmerged"
    start = None if started is None else started.get(path)
    if (entry is not None and entry.get("absent")) or (entry is None and start is None):
        return "equal" if project is None else "moved"
    return "equal" if digest is not None and digest == start else "moved"


def _take_image(fabric, experiment_id, principal_id, path, data, *, base, started):
    """Step 4b: one image of a finished job into the project copy, as bytes. The project's image already the job's:
    "same". Still what the job started from: written ("written"; "unmerged" for an old copy). Otherwise it is never
    merged: it stays as the project has it ("not_written"), and the step's repair round gets its change, as for any
    file AR could not take. The same compare-and-swap as a text file; when the project moved in between, once more."""
    from .workspace_experiments import WorkspaceExperimentConflict
    from .workspace_file_edits import read_image, write_image
    authority = fabric.workspace_experiments
    for attempt in (1, 2):
        current = read_image(authority, fabric, experiment_id, path, principal_id=principal_id)
        project = current["data"] if current.get("exists") else None
        if project == data:
            return "same", None, False
        known = _image_start(base, started, path, project)
        if known == "moved":
            return "not_written", None, False
        try:
            written = write_image(authority, fabric, experiment_id, path, principal_id=principal_id,
                                  expected_sha256=current["sha256"] if project is not None else None, data=data)
        except WorkspaceExperimentConflict:
            if attempt == 2:
                raise
            continue
        return ("written" if known == "equal" else "unmerged"), (path, project, written["sha256"]), False


def _clash_record(experiments, experiment_id: str) -> Path | None:
    """Where AR keeps its record of clash marks for one project copy (beside the job areas); None with no store."""
    try:
        root = Path(experiments.database_path).parents[1]
    except (AttributeError, IndexError, TypeError):
        return None
    return root / "cli-jobs" / CLASH_RECORDS / (_token(experiment_id) + ".json")


def _read_clashes(path: Path | None) -> dict:
    if path is None:
        return {"marked": {}, "steps": {}}  # No store, so no record.
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return {"marked": {}, "steps": {}}
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_STATE_BYTES:
        raise ValueError("AR's record of clash marks is not a small regular file")
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not isinstance(record.get("marked"), dict) or not isinstance(
            record.get("steps"), dict):
        raise ValueError("AR's record of clash marks is malformed")
    return record


def _step_key(workflow, workload) -> str:
    """merge1b (fix 6): a step in AR's record of clashes is named by its workflow and its own name together, so two
    workflows of one project copy with a step of the same name never read or replace each other's entry."""
    return json.dumps([workflow if isinstance(workflow, str) else None, _step_label(workload)], separators=(",", ":"))


def _change_record(path: Path, experiment_id: str, change) -> None:
    """One change to AR's record of clash marks, under its lock (two captures of one copy, in two processes)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _CLASH_GUARD, open(path.with_name(path.name + ".lock"), "a+", encoding="utf-8") as lock:
        try:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        except ImportError:
            pass
        record = _read_clashes(path)
        change(record)
        if not record["marked"] and not record["steps"]:
            path.unlink(missing_ok=True)
            return
        record.update(experiment_id=experiment_id)
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(record), encoding="utf-8")
        os.replace(part, path)


def _pre_note(fabric, experiment_id: str, path: str, *, workload, workflow) -> None:
    """merge1b (fix 3): a path is in AR's record before text with marks is written to the project, so AR ending
    between the write and note_clashes never leaves marks no record knows. An entry whose file then holds no marks
    (the write did not happen, or was put back) is harmless: only a recorded file that still has marks counts."""
    record = _clash_record(fabric.workspace_experiments, experiment_id)
    if record is None:
        raise ValueError("AR has no place for its record of clash marks")
    _change_record(record, experiment_id, lambda held: held["marked"].setdefault(
        path, {"workload": _step_label(workload), "workflow": workflow, "sha256": None}))


def note_clashes(fabric, experiment_id: str, *, workload: str, workflow, captured: dict) -> None:
    """merge1 (addition 2): AR knows a clash by its own record, never by finding marks in a file's text. A path a
    capture wrote with marks goes in; a later capture that writes that path with no marks left in it takes it out.
    The step's own list of clashed files (for its repair finding) is replaced by each capture of that step.
    merge1b (fix 2): so a file the capture left as the project has it (not_written) stays in the step's entry until
    that step's next capture ends, and until then the workflow is not accepted (kept_left)."""
    path = _clash_record(fabric.workspace_experiments, experiment_id)
    noted = bool(captured.get("clashes")) or any(row["marks"] for row in captured.get("written", ()))
    if path is None:
        if noted:
            raise ValueError("AR has no place for its record of clash marks")
        return
    if not noted and not (path.exists() or path.is_symlink()):
        return  # Nothing to note and nothing to clear: no record is made.
    key = _step_key(workflow, workload)

    def change(record):
        marked, steps = record["marked"], record["steps"]
        for row in captured.get("written", ()):
            if row["how"] == "marked" or (row["marks"] and row["path"] in marked):
                marked[row["path"]] = {"workload": workload, "workflow": workflow, "sha256": row["sha256"]}
            else:
                marked.pop(row["path"], None)
        if captured.get("clashes"):
            steps[key] = {"workflow": workflow,
                          "marked": [row["path"] for row in captured["clashes"] if row["marks"]][:64],
                          "not_written": [row["path"] for row in captured["clashes"] if not row["marks"]][:64]}
        else:
            steps.pop(key, None)
    _change_record(path, experiment_id, change)


def _save_copy_start(copy: Path, workspace_task) -> None:
    """merge1: AR's record of a new copy's start (cli_job_runner.save_job_base), before any job runs in it. A failure
    is a failed copy, typed as one (_prepare)."""
    from .cli_job_runner import save_job_base
    _prepare(lambda: save_job_base(copy, workspace_task["options"]["editable_paths"]))


def _merge_row(log, captured: dict, *, workflow_id, workload_id) -> int:
    """merge1: one operation-log row when a capture merged, clashed or had no saved start; counts only, no file names.
    Returns how many files clashed."""
    counts = captured.get("counts") or {}
    clashed = len(captured.get("clashes") or ())
    event = ("cli_job.capture.clash" if clashed else "cli_job.capture.merged" if counts.get("merged")
             else "cli_job.capture.base_not_saved" if counts.get("unmerged") else None)
    if event is not None:
        _say(log, event, "A finished job's files were merged with other work in the project copy"
             + (f"; {clashed} clashed and the step goes to its repair round." if clashed else
                "; its copy had no saved start, so its files were taken as before." if event.endswith("not_saved")
                else "."), workflow_id=workflow_id, workload_id=workload_id,
             **{name: value for name, value in counts.items() if value})
    return clashed


def clash_paths(experiments, experiment_id: str) -> list[str]:
    """The files AR's record holds as written with clash marks in this project copy (ValueError: not readable)."""
    return sorted(_read_clashes(_clash_record(experiments, experiment_id))["marked"])


def _step_label(workload) -> str:
    """A step's name as its side of a clash is labelled, and as AR's record of clashes keys it."""
    return re.sub(r"[^A-Za-z0-9_.:-]", "-", str(workload or "step"))[:128]


def step_clashes(fabric, experiment_id: str, workload: str, workflow) -> dict:
    """The files the newest capture of this step (of this workflow) could not take cleanly: {"marked": written with
    both sides marked, "not_written": left as the project has them}."""
    step = _read_clashes(_clash_record(fabric.workspace_experiments, experiment_id))["steps"].get(
        _step_key(workflow, workload))  # merge1b (fix 6): by workflow and step.
    if not isinstance(step, dict) or step.get("workflow") != workflow:
        return {"marked": [], "not_written": []}
    return {"marked": list(step.get("marked") or ()), "not_written": list(step.get("not_written") or ())}


def kept_left(fabric, experiment_id: str, workflow) -> list[str]:
    """merge1b (fix 2b): the files a step of this workflow changed that its newest capture left as the project has
    them (not_written), still waiting for that step's next capture. A record that cannot be read counts as one."""
    try:
        steps = _read_clashes(_clash_record(fabric.workspace_experiments, experiment_id))["steps"]
    except (ValueError, OSError) as noted:
        note_failure("cli_job.kept_left_record_unreadable",
                     "AR's record of clash marks could not be read; it was counted as one file left.",
                     component="cli_job_fabric", error=noted, code="clash_record_unreadable")
        return ["(AR's record of clash marks could not be read)"]
    left = []
    for step in steps.values():
        if isinstance(step, dict) and step.get("workflow") == workflow:
            left.extend(path for path in step.get("not_written") or () if isinstance(path, str))
    return sorted(set(left))


CLASH_HEAD = ("AR could not merge this step's change with other work done in the project copy since its job's copy "
              "was made. ")


def clash_detail(workload: str, files) -> str:
    """merge1: the repair finding of a step whose capture met a clash, for the worker that repairs it (the one place
    file names are said). At most 1024 bytes: file names are left off the end, with how many, to fit."""
    label = _step_label(workload)
    head = CLASH_HEAD
    tail = ("Read each file as it is now, keep what both changes need, remove every mark line, and redo any change "
            "of yours that was not taken.")
    if files is None:
        return (head + "AR's record of which files could not be read; look in your files for lines "
                f"'<<<<<<< AR-merge:project' and '>>>>>>> AR-merge:{label}'. " + tail)[:1000]
    marked, kept = list(files.get("marked") or ()), list(files.get("not_written") or ())
    for shown in range(len(marked) + len(kept), -1, -1):
        mark_names, kept_names = marked[:shown], kept[:max(0, shown - len(marked))]
        hidden = len(marked) + len(kept) - len(mark_names) - len(kept_names)
        text = (head + (f"Files AR wrote with both sides kept, the project's between a '<<<<<<< AR-merge:project' line "
                        f"and a '=======' line, yours between that and a '>>>>>>> AR-merge:{label}' line: "
                        + ", ".join(mark_names) + ". " if marked else "")
                + ("Files left as the project has them (a removal against a change, or a file AR could not "
                   "merge): " + ", ".join(kept_names) + "; this step's change to them is given to its repair session "
                   "in /tmp/ar-previous.patch when AR kept it. " if kept else "")
                + (f"({hidden} more file{'s' if hidden != 1 else ''} not named here.) " if hidden else "") + tail)
        if len(text.encode("utf-8")) <= 1024:
            return text
    return (head + tail)[:1000]


def clash_marks_left(fabric, experiment_id: str, *, principal_id: str) -> list[str]:
    """merge1 (addition 3): of the files AR's record holds, those whose text still has AR's marks (only those paths
    are read). A record or file that cannot be read counts as marks left."""
    from .workspace_experiments import WorkspaceExperimentCancellationError, WorkspaceExperimentConflict
    from .workspace_file_edits import read_file
    try:
        paths = clash_paths(fabric.workspace_experiments, experiment_id)
    except (ValueError, OSError) as noted:
        note_failure("cli_job.clash_marks_record_unreadable",
                     "AR's record of clash marks could not be read; it was counted as one file left.",
                     component="cli_job_fabric", error=noted, code="clash_record_unreadable")
        return ["(AR's record of clash marks could not be read)"]
    left = []
    for file_index, path in enumerate(paths):
        try:
            current = read_file(fabric.workspace_experiments, fabric, experiment_id, path, principal_id=principal_id)
        except (ValueError, RuntimeError, OSError, PermissionError) as file_error:
            # A revoked grant, a Stop, or a file changed while it was read is a normal event, not a failure.
            if not isinstance(file_error, (PermissionError, WorkspaceExperimentConflict,
                                           WorkspaceExperimentCancellationError)):
                note_failure("cli_job.clash_marks_file_unreadable",
                             "A file that may hold AR's clash marks could not be read; it was counted as marks left.",
                             component="cli_job_fabric", error=file_error, code="file_unreadable",
                             correlation={"experiment_id": experiment_id, "file_index": file_index})  # One row per file (check 2), never its name.
            left.append(path)
            continue
        if current.get("exists") and has_marks(current["content"]):
            left.append(path)
    return left


def _finish_capture(fabric, run, experiment_id, capsule_id, workspace_task, log, *, workload=None,
                    workflow=None, original_request=None) -> bool:
    """sw24: a run whose capture AR's own end cut short (its work is partly in the project, no capture.json) has the
    rest of its work only in its kept copy. A next round starts from a fresh copy, so that capture is finished first,
    from the kept copy as it was taken (files it already took are left as they are), and nothing of it is lost.
    sw24b (the auditor's points 1 to 3): True only when it was finished. It is never finished when the kept copy is
    gone, when the copy has no record of the project it started from (a run of before sw24: its writes would not
    be checked against that start), or when an earlier finish failed. A finish that fails now (another job's work
    taken meanwhile, or a file AR could not save) is recorded on the run (finish_failed), so no later try attempts
    it again. In each case the caller takes the patch route. A fault of the machine itself still stops the step.
    merge1: the rest is merged as any capture is (under the step's own label and workflow). A clash there is written
    with marks or left as the project has it, recorded on the run (finish_clashes) and in AR's record of clash marks,
    and said in a row; the finish counts as done, so it is never tried again, and the marks keep the work from being
    accepted until a later round resolves them."""
    from .cli_job_runner import read_project_record
    if run.get("finish_failed"):
        return False
    copy = Path(run.get("copy") or "")
    reason = ("copy_gone" if not run.get("copy") or not copy.is_dir() else
              "no_start_record" if read_project_record(copy) is None else None)
    if reason is None:
        try:
            captured = capture(fabric, experiment_id=experiment_id, principal_id="capsule/" + capsule_id, copy=copy,
                               records=Path(run["records"]), workspace_task=workspace_task, workload=workload,
                               workflow=workflow, finishing=True, original_request=original_request)
            (Path(run["records"]) / CAPTURE_RECORD).write_text(json.dumps(captured, indent=1), encoding="utf-8")
        except (ValueError, OSError) as error:
            if _host_fault(error):
                raise OwnToolsError(HOST_FAILED, "AR could not finish taking an earlier run's work into the "
                                    "project: " + str(error)[:300]) from error
            note_failure("cli_job.capture_finish_failed",
                         "An earlier run's cut-short capture could not be saved; its kept patch is carried on instead.",
                         component="cli_job_fabric", error=error, code="not_saved")
            run["finish_failed"] = "not_saved"
        else:
            clashed = len(captured.get("clashes") or ())
            if clashed:
                run["finish_clashes"] = clashed
            _say(log, "cli_job.capture_finished", "An earlier run's capture that was cut short was finished"
                 + (f"; {clashed} of its files clashed with other work and are marked or left as the project has "
                    "them" if clashed else ""), run=run.get("run"), files=len(captured["included"]), clashed=clashed)
            return True
    _say(log, "cli_job.capture_not_finished", "An earlier run's capture was cut short and could not be finished; "
         "its kept patch is carried on instead where git takes it", run=run.get("run"), reason=reason)
    return False


CAPTURE_LOCK_SECONDS = 120.0
CAPTURE_LOCK = "capture.lock"
_STAND_IN_LOCKS: dict = {}


class _capture_lock:
    """sw24b (the auditor's point 4): one capture at a time per project copy, across AR's processes: an exclusive
    flock on cli-jobs/<project copy>/capture.lock in AR's own area, held from the check against the job's start to
    the last write or the end of the undo. A bounded wait, then a plain failure (the job's patch stays kept). A store
    with no state root (a stand-in) has an in-process lock per project copy instead."""

    def __init__(self, fabric, experiment_id: str):
        self.root, self.key, self.descriptor = jobs_root_of(fabric), experiment_id, None

    def __enter__(self):
        ends = time.monotonic() + CAPTURE_LOCK_SECONDS
        if self.root is None:
            self.descriptor = _STAND_IN_LOCKS.setdefault(self.key, threading.Lock())
            if not self.descriptor.acquire(timeout=CAPTURE_LOCK_SECONDS):
                raise ValueError(_LOCK_WORDS)
            return self
        import fcntl
        folder = self.root / _token(self.key)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(folder / CAPTURE_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.descriptor = descriptor
                return self
            except BlockingIOError:
                if time.monotonic() >= ends:
                    os.close(descriptor)
                    raise ValueError(_LOCK_WORDS) from None
                time.sleep(0.05)

    def __exit__(self, *exc):
        if isinstance(self.descriptor, int):
            os.close(self.descriptor)  # Closing it ends the lock.
        elif self.descriptor is not None:
            self.descriptor.release()
        return False


_LOCK_WORDS = (f"another capture into this project did not end within {CAPTURE_LOCK_SECONDS:.0f} seconds, so this "
               "one did not start")
MAX_PREVIOUS_PATCH_BYTES = 8 * 1024 * 1024  # The house patch bound (workspace_materialization.MAX_PATCH_BYTES).


def _previous_patch(run: dict) -> dict[str, bytes]:
    """sw24b (the auditor's point 1): a capture cut short whose rest could not be taken: the run's whole change, for
    the next session to compare with its folder. {} when there is none, or it is not a regular file, or too large."""
    try:
        path = Path(run.get("patch") or "")
        info = os.lstat(path)
        if not run.get("patch") or not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_PREVIOUS_PATCH_BYTES:
            return {}
        return {"ar-previous.patch": path.read_bytes()}
    except (OSError, TypeError, ValueError) as noted:
        note_failure("cli_job.previous_patch_read_failed",
                     "A run's kept patch could not be read; the next session gets no earlier patch.",
                     component="cli_job_fabric", error=noted, code="previous_patch_unreadable")
        return {}


def _kept_change(run: dict, paths) -> dict[str, bytes]:
    """merge1b (fix 2a): the run's kept patch limited to exactly `paths` (the files its capture left as the project
    has them), at /tmp/ar-previous.patch for the round that repairs them: each of git's file sections whose old or
    new side names one of them. {} when there is none of them in it."""
    whole = _previous_patch(run).get("ar-previous.patch")
    wanted = {path for path in paths or () if isinstance(path, str)}
    if not whole or not wanted:
        return {}
    sides = {f"--- a/{path}" for path in wanted} | {f"+++ b/{path}" for path in wanted}
    # Step 4b: a binary section (an image; the job's diff is --binary) has no ---/+++ lines, only its header.
    headers = {f"diff --git a/{path} b/{path}" for path in wanted}
    kept = []
    for section in re.split(rb"(?m)^(?=diff --git )", whole):
        lines = section.decode("utf-8", "replace").splitlines()
        if lines and lines[0].startswith("diff --git ") and (lines[0] in headers or sides.intersection(lines)):
            kept.append(section)
    return {"ar-previous.patch": b"".join(kept)} if kept else {}


def _undo_saved(authority, fabric, experiment_id, principal_id, saved) -> list[str]:
    """Each file a failed capture saved, back to what it held before (newest first, the same compare-and-swap
    writes). Returns the paths that could not be put back."""
    from .workspace_file_edits import write_file, write_image
    from .workspace_materialization import IMAGE_SUFFIXES
    failed = []
    for path, before, after in reversed(saved):
        try:
            if path.lower().endswith(IMAGE_SUFFIXES) and not isinstance(before, str):
                # Step 4b: what _take_image saved (its earlier bytes, or none). Fix 5: the project's own earlier
                # bytes go back whatever they are; a text file under an image name was taken as text (str).
                write_image(authority, fabric, experiment_id, path, principal_id=principal_id,
                            expected_sha256=after, data=before, restore=True)
            else:
                write_file(authority, fabric, experiment_id, path, principal_id=principal_id,
                           expected_sha256=after, content=before)
        except (ValueError, RuntimeError, OSError):
            failed.append(path)
    return failed


# --- The worker ------------------------------------------------------------------------------------------------------

def _test_command_text(workflow_context, spec) -> str | None:
    for row in (workflow_context or {}).get("original_workloads", ()):
        if "test_command" in row and spec["workload_id"] in row.get("depends_on", ()):
            command = row["test_command"]
            return " ".join([command["runtime"], *command["arguments"]])
    return None


def saved_outputs(fabric, receipts) -> dict[str, bytes]:
    """Each step's full saved output (a host test's result), as a file for the job's /tmp."""
    from .harness_artifacts import ImmutableHarnessArtifact
    files = {}
    for workload_id, receipt in receipts.items():
        if not isinstance(receipt, dict) or not isinstance(receipt.get("artifact"), dict):
            continue
        try:
            data = fabric.artifact_store.read(ImmutableHarnessArtifact(**receipt["artifact"]))
        except Exception as noted:
            note_failure("cli_job.test_output_read_failed",
                         "A host test step's saved output could not be read; it was left out of the job's files.",
                         component="cli_job_fabric", error=noted, code="test_output_unreadable",
                         correlation={"workload_id": workload_id})
            continue  # A missing output is left out; the evidence in the prompt still holds it.
        files["ar-test-" + re.sub(r"[^A-Za-z0-9._-]", "-", workload_id)[:40] + ".txt"] = data[:MAX_TEST_FILE_BYTES]
    return files


def _test_outputs(fabric, workflow_context, spec) -> dict[str, bytes]:
    """The full saved output of each host test step on this worker's work, from the last round, as files."""
    tests = {row["workload_id"] for row in (workflow_context or {}).get("original_workloads", ())
             if "test_command" in row and spec["workload_id"] in row.get("depends_on", ())}
    return saved_outputs(fabric, {workload_id: receipt for workload_id, receipt in
                                  ((workflow_context or {}).get("prior_outputs") or {}).items() if workload_id in tests})


def _reason_word(last: dict) -> str:
    """A stopped run's reason for the next session: the record's own word, and a restart in plain words."""
    word = last.get("stopped_by") or last.get("code")
    return {AR_RESTARTED: "AR restarted", RESULT_UNSAVED: "AR restarted before its result was saved",
            END_FAILED: "AR could not finish the job's end",
            END_UNRECORDED: "AR could not record how it ended"}.get(word) or str(word)


IMAGE_TOOLS_LINE = ("AR's image tools are here as MCP tools: image_nodes (the image nodes AR can run) and "
                    "image_generate (makes one image into a .png, .jpg or .webp file of this folder; AR starts "
                    "ComfyUI for it when it is not running). Make any picture the goal names with image_generate, "
                    "not by hand and not with code. It says plainly when it can't, and then you finish without the "
                    "image.")  # imgfix2 (B)
# imgfix2 (C1): the spin of vme-media-52: a worker wrote its own patch file into the folder.
PATCH_IS_AR_LINE = ("AR itself saves your changes as the patch the person gets: do not write a patch or diff file of "
                    "your own work into this folder.")
# imgfix2 (C3): the one more run a fix round gets after a run that changed nothing; fix round (6): in the words of
# the open findings that run was given (_findings_given).
_GIVEN_WORDS = {"review": "the review findings", "test": "the failed test", "clash": "the merge clash AR reported"}


def _given_said(kinds) -> str:
    return " and ".join(_GIVEN_WORDS[kind] for kind in ("review", "test", "clash") if kind in kinds) or (
        "the open findings")


def nothing_changed_line(kinds) -> str:
    return (f"Your last run in this round changed nothing in this folder, while {_given_said(kinds)} given "
            "below still stand unanswered. Change the files so they answer them; if one can't be answered by a "
            "change here, say why in your handoff note. A second run that changes nothing ends this step.")


def _findings_given(workflow_context, workload_id, finding=None) -> list:
    """imgfix2 fix round (6): the kinds of open findings this run of the step is given: "review" (a reviewer's),
    "test" (a failed host test or generate step, workflow_test_stage.failure_detail's words) or "clash" (a capture's
    merge clash: clash_detail's words, or the finding a clash at the finish carries). Empty: a first round."""
    kinds = set()
    for item in (workflow_context or {}).get("blocking_findings") or ():
        if not isinstance(item, dict) or item.get("workload_id") != workload_id:
            continue
        detail = str(item.get("detail") or "")
        kinds.add("clash" if detail.startswith(CLASH_HEAD) else
                  "test" if detail.startswith(("Host test ", "Host generate step ")) else "review")
    if finding:
        kinds.add("clash")
    return sorted(kinds)
JOB_TOOL_SERVICES = ("comfy.manage", "comfy.workflows", "artifacts.content")  # All the image tools call (4a).
JOB_SUBMIT_TOOL = "application.comfy.workflows"
JOB_START_TOOL = "application.comfy.manage"  # imgfix2 (A): the start, checked as Rocko's own start is.


class JobServiceRefused(Exception):
    """A refusal of AR's service to a job's tool call, with the service's own code and words (job_tool_server reads
    them)."""

    def __init__(self, code, message, request_id=None):
        super().__init__(message)
        self.code, self.message = code, message
        self.request_id = request_id  # imgfix6 (C): the service request's id; its capability row carries the same.


def job_tool_hooks(fabric, job_context, capsule_id):
    """Step 4b: (authorize, service) for one worker job's tool server, or None when AR can't give them (no Full auto
    reader, no services, no step context). Both act as the job's own capsule and nothing wider.
    authorize(capability, action, operation): only comfy.workflows submit, by the image's own operation id, through
    the existing Full auto check (TaskExecutionAuthorization.authorize, with an invocation built as a model's tool
    call is, mediated_tool_invocation_for_binding), so the submit is checked and counted exactly like Rocko's own.
    Anything else, a refusal or a check that fails: False (the tool says "Needs Full auto"; a job never shows a card).
    service(caller, capability, payload, timeout): AR's application service, as a mediated tool call reaches it (the
    capability's own scopes, the step's lease and fence), only for the image tools' three services."""
    try:
        context, binding = job_context
        operation_id, attempt = context.operation_id, context.attempt
        workload_id = context.workload.request.workload_id
        lease_id, fencing_token = context.receipt.lease_id, context.receipt.fencing_token
    except (TypeError, ValueError, AttributeError):
        return None
    checker = getattr(fabric, "task_execution_authority", None)
    registry = getattr(fabric, "_application_services", None)
    if checker is None or registry is None or binding is None:
        return None
    principal = "capsule/" + capsule_id

    def authorize(capability, action, operation, payload):
        if (capability, action) == ("comfy.manage", "start"):
            # imgfix2 (A): a job's own ComfyUI start, by its own id, the whole payload checked as a model's call is.
            if (not isinstance(operation, str) or re.fullmatch(r"job-comfy-start-[0-9a-f]{32}", operation) is None
                    or not isinstance(payload, dict) or set(payload) != {"action", "configuration", "dry_run"}
                    or payload.get("action") != "start" or payload.get("dry_run") is not False):
                return False
            tool_id = JOB_START_TOOL
        elif (capability, action) != ("comfy.workflows", "submit") or not isinstance(operation, str) or re.fullmatch(
                r"job-image-[0-9a-f]{32}", operation) is None:
            return False
        elif (not isinstance(payload, dict) or payload.get("action") != "submit"
                or payload.get("operation_id") != operation or payload.get("idempotency_key") != operation):
            return False  # Fix 4: only this submit, and the check is given all of it (plan, instance, key).
        else:
            tool_id = JOB_SUBMIT_TOOL
        try:
            from .mediated_application_services import APPLICATION_SERVICE_TOOL_VERSION
            from .mediated_tool_builtin import mediated_tool_invocation_for_binding
            invocation = mediated_tool_invocation_for_binding(
                invocation_id=operation, operation_id=operation_id, workload_id=workload_id,
                workload_attempt=attempt, tool_id=tool_id, tool_version=APPLICATION_SERVICE_TOOL_VERSION,
                arguments={"payload_json": json.dumps(payload, separators=(",", ":"))},
                binding=binding, lease_id=lease_id, fencing_token=fencing_token, created_at_ns=time.time_ns())
            return checker.authorize(invocation) is not None
        except Exception as noted:
            from .mediated_tool_contracts import MediatedToolInvalidArguments, MediatedToolPermissionDenied
            # A refusal (not Full auto, follow-ups off, no automatic actions left, a malformed call) is a decision.
            if not isinstance(noted, (PermissionError, MediatedToolPermissionDenied, MediatedToolInvalidArguments)):
                note_failure("cli_job.image_authorization_failed",
                             "The Full auto check for a job's image call failed; the tool was told it needs "
                             "Full auto.",
                             component="cli_job_fabric", error=noted, code="authorization_not_given")
            return False

    def service(caller, capability, payload, timeout):
        from .application_services import ApplicationPrincipal, ApplicationServiceContext
        definition = registry.definition(capability) if capability in JOB_TOOL_SERVICES else None
        if caller != principal or definition is None:
            raise JobServiceRefused("job_tools.refused", "Not a service AR's job tools use.")
        request_id = "job-tool/" + uuid.uuid4().hex
        result = registry.invoke(capability, ApplicationServiceContext(
            request_id=request_id, principal=ApplicationPrincipal.internal(
                principal, definition.required_scopes), operation_id=operation_id,
            deadline_monotonic_ns=time.monotonic_ns() + int(max(1.0, timeout) * 1_000_000_000),
            mediated_workload_id=workload_id, mediated_lease_id=lease_id, mediated_fencing_token=fencing_token),
            payload)
        if not result.ok:
            raise JobServiceRefused(result.error_code or "failed", result.error_message or "", request_id)
        return _plain_json(result.result or {})  # imgfix3 (F1): every reader behind this hook gets plain values.
    return authorize, service


def plain_json(value):
    """imgtool1: _plain_json, for callers outside this module."""
    return _plain_json(value)


WORKSPACE_IMAGE_ROW = "workspace_tools.image"  # imgstart1
WORKSPACE_IMAGE_MARK = "workspace-image-"  # imgtool1: <prefix><operation>.json in the step's job area.
_WORKSPACE_IMAGES_LIVE: set = set()  # Process-only: images a workspace call of this process is making now.
_WORKSPACE_IMAGES_LOCK = threading.Lock()


def workspace_image_hooks(fabric, context, experiment_id):
    """imgtool1: (authorize, service, mark, unmark) for application.workspaces.image_generate, or None when AR can't
    give them. authorize and service are job_tool_hooks' own, for the calling step: its routing binding (host-only,
    ApplicationServiceContext.routing_binding), operation, workload, lease and fence from the service context, and the
    workload's attempt read from the operation only when that workload still holds this lease and fence (a retried
    step has a new one), so the submit is checked and counted exactly as a job's and as Rocko's own.
    mark/unmark: the image about to be submitted, in the step's job area (where jobs_seen and _run_of_call look), so a
    restart's recovery cancels it as it does a job's (fix 2)."""
    try:
        operation_id, workload_id = context.operation_id, context.mediated_workload_id
        lease_id, fencing_token = context.mediated_lease_id, context.mediated_fencing_token
        binding, principal = context.routing_binding, context.principal.principal_id
        if not (operation_id and workload_id and lease_id and fencing_token is not None and binding is not None
                and isinstance(principal, str) and principal.startswith("capsule/")):
            return None
        snapshot = fabric._operation_authority(operation_id).snapshot()
        workload = next(item for item in snapshot.workloads if item.workload_id == workload_id
                        and item.lease_id == lease_id and item.fencing_token == fencing_token)
    except Exception as noted:
        if not isinstance(noted, StopIteration):  # The step no longer holds this lease and fence (retried): normal.
            note_failure("cli_job.workspace_image_hooks_failed",
                         "The step's operation and lease could not be looked up for the workspace image tool; the "
                         "tool got no hooks.",
                         component="cli_job_fabric", error=noted, code="step_lookup_failed")
        return None
    from types import SimpleNamespace
    step = SimpleNamespace(operation_id=operation_id, attempt=workload.attempt,
                           workload=SimpleNamespace(request=SimpleNamespace(workload_id=workload_id)),
                           receipt=SimpleNamespace(lease_id=lease_id, fencing_token=fencing_token))
    capsule = principal.removeprefix("capsule/")
    hooks = job_tool_hooks(fabric, (step, binding), capsule)
    root = jobs_root_of(fabric)
    if hooks is None or root is None:
        return None
    area = root / _token(experiment_id) / _token("workload-" + workload_id)
    current = []

    def mark(operation):
        path = area / f"{WORKSPACE_IMAGE_MARK}{operation}.json"
        with _WORKSPACE_IMAGES_LOCK:
            _WORKSPACE_IMAGES_LIVE.add(operation)  # Before the file: a recovery never takes a live image.
        current.append(operation)
        area.mkdir(parents=True, exist_ok=True, mode=0o700)
        part = path.with_name(path.name + ".part")
        descriptor = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"operation_id": operation, "capsule_id": capsule}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)

    def unmark():
        while current:
            operation = current.pop()
            try:
                os.unlink(area / f"{WORKSPACE_IMAGE_MARK}{operation}.json")
            except FileNotFoundError:
                pass
            finally:
                with _WORKSPACE_IMAGES_LOCK:
                    _WORKSPACE_IMAGES_LIVE.discard(operation)

    def end():
        """Fix round (1): the call is over. An image still marked (its cancel failed) is no longer live: its mark
        stays for the step's recovery, which may now take it."""
        with _WORKSPACE_IMAGES_LOCK:
            _WORKSPACE_IMAGES_LIVE.difference_update(current)
        current.clear()
    # imgstart1: the job tool's own start, for the workflow of this step (None outside one: NOT_RUNNING as before).
    comfy = comfy_starter(fabric, capsule, STEP_WORKFLOW.get(), hooks[0], hooks[1])
    return hooks[0], hooks[1], mark, unmark, end, comfy


def record_workspace_image(row) -> None:
    """imgstart1: one row per workspace image call (outcome, seconds, comfy_start), as a job's image call has one."""
    _tool_row(WORKSPACE_IMAGE_ROW, row)


def _cancel_left_workspace_images(area: Path, cancel, log=None) -> None:
    """imgtool1: each image a workspace call of an earlier process marked and did not settle, cancelled as its caller's
    capsule (image_canceller); the mark goes when the cancel was accepted or after IMAGE_CANCEL_TRIES looks. Never
    an image a call of this process is making. Never raises."""
    if cancel is None:
        return
    try:
        names = sorted(name for name in os.listdir(area)
                       if name.startswith(WORKSPACE_IMAGE_MARK) and name.endswith(".json"))[:MAX_MARKERS_READ]
    except OSError:
        return
    for name in names:
        path = area / name
        try:
            left = json.loads(path.read_text(encoding="utf-8")) if path.stat().st_size <= 1024 else None
            tries = int(left.get("tries") or 0) + 1 if isinstance(left, dict) else IMAGE_CANCEL_TRIES
        except (OSError, ValueError, TypeError) as noted:
            if not isinstance(noted, FileNotFoundError):  # A call that just finished took its own mark: normal.
                note_failure("cli_job.workspace_image_mark_unreadable",
                             "A workspace image mark could not be read; the image was treated as spent and never "
                             "cancelled again.",
                             component="cli_job_fabric", error=noted, code="image_mark_unreadable",
                             correlation={"operation_id": name[len(WORKSPACE_IMAGE_MARK):-len(".json")]})
            left, tries = None, IMAGE_CANCEL_TRIES
        operation = name[len(WORKSPACE_IMAGE_MARK):-len(".json")]
        with _WORKSPACE_IMAGES_LOCK:
            if operation in _WORKSPACE_IMAGES_LIVE:
                continue
        valid = left is not None and left.get("operation_id") == operation and read_pending_ok(left)
        sent = valid and cancel(left["capsule_id"], operation) is True
        try:
            if sent or tries >= IMAGE_CANCEL_TRIES:
                os.unlink(path)
            else:
                path.write_text(json.dumps({**left, "tries": tries}), encoding="utf-8")
        except OSError:
            pass
        _say(log, "cli_job.workspace_image_cancel_after_restart", "An image a workspace call had asked AR for was "
             "cancelled." if sent else "AR could not cancel an image a workspace call had asked for.",
             operation=operation[:64], tries=tries)


def read_pending_ok(value) -> bool:
    """imgtool1: a workspace image mark's fields, as job_tool_server.read_pending checks a job's."""
    operation, capsule = value.get("operation_id"), value.get("capsule_id")
    return (isinstance(operation, str) and re.fullmatch(r"job-image-[0-9a-f]{32}", operation) is not None
            and isinstance(capsule, str) and bool(capsule) and "/" not in capsule and len(capsule) <= 256)


def _plain_json(value):
    """imgfix3 (F1): a service result is frozen (application_services._freeze_json: mappings read-only, lists tuples).
    The job tools write replies out as JSON and read them as dicts and lists, so they get one plain deep copy: every
    mapping a dict, every list or tuple a list, all the way down."""
    if isinstance(value, Mapping):
        return {key: _plain_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_json(item) for item in value]
    return value


def job_tools(fabric, provider, capsule_id, job_context):
    """Step 4b: the maker of one worker job's tool server, job_tools(socket, copy, deadline), or None: a CLI with no
    tool entry (Grok until verified), no python3 under /usr for the bridge, or no hooks (job_tool_hooks)."""
    return job_tools_given(fabric, provider, capsule_id, job_context)[0]


def _missing_hook(fabric, job_context) -> str:
    """gpufix1 (A): which of job_tool_hooks' needs is missing, in its own order."""
    try:
        context, binding = job_context
        context.operation_id, context.attempt, context.workload.request.workload_id
        context.receipt.lease_id, context.receipt.fencing_token
    except (TypeError, ValueError, AttributeError):
        return "step_context"
    if getattr(fabric, "task_execution_authority", None) is None:
        return "task_execution_authority"
    if getattr(fabric, "_application_services", None) is None:
        return "application_services"
    return "binding" if binding is None else "unknown"


def _comfy_installed(fabric) -> bool:
    """markfix1 fix round (4): ComfyUI installed, read from the fabric's supervisors as the marks read it."""
    comfy = getattr(fabric, "comfy_supervisors", None)
    try:
        return comfy is not None and comfy.installed() is True
    except Exception as noted:
        note_failure("cli_job.comfy_installed_check_failed",
                     "Whether ComfyUI is installed could not be checked; it was treated as not installed.",
                     component="cli_job_fabric", error=noted, code="comfy_check_failed")
        return False


def job_tools_given(fabric, provider, capsule_id, job_context, workflow_id=None, providers=None):
    """gpufix1 (A): (job_tools' maker or None, the run row's "ar_tools"): "offered" (the end row then says "given",
    "start_failed" or "not_started"), or the check that failed, in job_tools' order: "no_step_context", "provider",
    "no_python", "no_hooks:<the missing hook>". imgfix2 (A): with the step's workflow, the server may start ComfyUI
    (comfy_starter); the started instance is that workflow's, stopped at its end (stop_workflow_comfy)."""
    from .cli_job_runner import TOOLS_PROVIDERS, job_tools_python
    if job_context is None:
        return None, "no_step_context"
    if provider not in (TOOLS_PROVIDERS if providers is None else providers):  # codextools1 (C): the job's tools_providers when given.
        return None, "provider"
    if job_tools_python() is None:
        return None, "no_python"
    if not _comfy_installed(fabric):  # markfix1 fix round (4): the server's two tools are pictures (no mark here).
        return None, "no_comfyui"
    hooks = job_tool_hooks(fabric, job_context, capsule_id)
    if hooks is None:
        return None, "no_hooks:" + _missing_hook(fabric, job_context)
    authorize, service = hooks

    def make(socket_path, copy, deadline):
        from .job_tool_server import IMAGE_PENDING, JobToolServer
        # Fix 2: the job's own records folder (<job root>/run/tools.sock -> <job root>/records), kept after the job.
        pending = Path(socket_path).parent.parent / "records" / IMAGE_PENDING
        comfy = comfy_starter(fabric, capsule_id, workflow_id, authorize, service)
        return JobToolServer(socket_path, capsule_id=capsule_id, copy=copy, deadline=deadline, service=service,
                             authorize=authorize, record=_tool_row, pending=pending,
                             start_comfy=None if comfy is None else comfy[0],
                             claim_comfy=None if comfy is None else comfy[1])
    return make, "offered"


# --- imgfix2 (A): a worker's image tool starts ComfyUI; the instance is the workflow's, stopped at its end ------------

COMFY_START_SETTING = "worker_image_starts_comfy"  # Default on; an explicit false turns it off (read at the call).
COMFY_START_LOCK = "comfy-start.lock"  # One start at a time per installation (in <state>/cli-jobs).
# imgfix2 fix round (1-3): the owners' records are read and written only under this lock, held for moments (never
# across a start or a stop), so a workflow's end, a start's own check after it and a second workflow's use agree.
COMFY_OWNERS_LOCK = "comfy-owners.lock"
COMFY_STARTED = "comfy-started"  # <state>/cli-jobs/comfy-started/<sha16(workflow)>.json: the instances it names.
COMFY_START_ROW = "job_tools.comfy_start"
COMFY_STOP_ROW = "job_tools.comfy_stop"
COMFY_ENDED_KEEP_NS = 24 * 3600 * 1_000_000_000  # An ended record with nothing left goes after a day (see _sweep).
JOB_COMFY_PREFIX = "job-comfy-"  # The instance ids this path starts; never an id a person or Rocko chose.
# imgfix3 (B): a start the resource broker refused (comfy.admission_refused) is asked again inside the start's own
# bound when its reason is one that waiting can change. The first wait, 4 s, is past the broker's 3 s refusal hold
# (host_resource_pressure._REFUSAL_SECONDS: a look inside it gets the same refusal back) and as long as one Windows
# counter look (windows_resource_counter, 4 s); each wait doubles, at most 30 s, so a slow counter start (kept up to
# 60 s) or a model load that ends is met within half a minute, about ten tries in the tool's 300 s.
ADMISSION_CODE = "admission_refused"
ADMISSION_FIRST_WAIT = 4.0
ADMISSION_MAX_WAIT = 30.0
# The broker's reason kinds that waiting can change: host pressure (unread, being read, stale, a model loading, CPU,
# RAM, VRAM, commit, an interrupted look), a chat first in line, resources in use, a workspace held. Every other kind
# ends the tries at once: a request larger than the machine (the pressure guard's host_capacity_exceeded), an unknown
# GPU or provider, an unsupported class, a used or ended request id, a provider quota, an unexplained refusal. The
# broker's own insufficient_resources is the class's room now, so it is tried until the bound.
ADMISSION_WAITS = frozenset({
    "host_pressure_unknown", "host_pressure_sampling", "host_pressure_stale", "host_pressure_loading",
    "host_pressure_cpu", "host_pressure_ram", "host_pressure_vram", "host_pressure_commit",
    "host_pressure_interrupted", "interactive_first", "insufficient_resources", "exclusive_workspace_conflict"})


def _named_for_retry(fabric, record: Path, workflow_id, instance_id, principal) -> str | None:
    """imgfix3 fix round (1): before a start is asked again, its workflow's record under the owners' lock. Ended:
    "workflow_ended" (no further start is asked: nothing would own it). Its row gone on a live workflow: named again
    first, so the workflow's end stops what the next try starts (as after a start, fix round (1) of imgfix2)."""
    with _Flock(fabric, COMFY_OWNERS_LOCK):
        owned = _read_started(record)
        if owned.get("ended") is not None:
            return "workflow_ended"
        if all(row["instance_id"] != instance_id for row in owned["instances"]):
            owned.update(workflow_id=workflow_id)
            owned["instances"].append({"instance_id": instance_id, "started_by": principal,
                                       "started_at_ns": time.time_ns()})
            _write_started(record, owned)
    return None


def admission_reason(message) -> str:
    """imgfix3 (B): the fixed token of a refused admission's reason, never its free text: the broker's kind (the words
    before its first colon), and for an unread host the observation's own code (resource_observation_reason), as in
    "host_pressure_unknown:windows_prepare_timeout". "unknown" when the words hold no kind."""
    from .host_resource_pressure import resource_observation_reason
    reason = str(message or "").partition("admission was rejected: ")[2]
    kind = reason.split(":", 1)[0].strip()
    if re.fullmatch(r"[a-z][a-z_]{0,47}", kind) is None:
        return "unknown"
    observation = resource_observation_reason(reason) if kind == "host_pressure_unknown" else None
    return kind + ":" + observation if observation else kind


def worker_comfy_starts(fabric) -> bool:
    """imgfix2 (A): the setting "A worker's image tool starts ComfyUI when none is running", read at the call. On by
    default; off when set false, and off when the settings can't be read (the tool then answers as before)."""
    return comfy_start_setting(fabric.state_root)


def comfy_start_setting(root) -> bool:
    """imgfix4 (A): the same setting read from a settings root, for the lead's words (component_application_services'
    IMAGE_WORKER_WORDS) as well as the worker's tool. Unreadable: off, as the tool reads it."""
    from .harness_settings import HarnessSettingsStore
    try:
        settings = HarnessSettingsStore(Path(root)).snapshot()["settings"]
    except Exception as noted:
        note_failure("cli_job.comfy_start_setting_unreadable",
                     "The ComfyUI start setting for a worker's image tool could not be read; it was treated as off.",
                     component="cli_job_fabric", error=noted, code="settings_unreadable")
        return False
    return settings.get(COMFY_START_SETTING, True) is not False


def _comfy_started_path(fabric, workflow_id: str) -> Path:
    return Path(fabric.state_root) / "cli-jobs" / COMFY_STARTED / (_token(workflow_id) + ".json")


def _read_started(path: Path) -> dict:
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024:
            note_failure("cli_job.comfy_started_record_unusable",
                         "A workflow's started-ComfyUI record is not a regular file or is too large; it was not read, "
                         "so its end may not know which instances it started.",
                         component="cli_job_fabric", code="started_record_unusable",
                         regular_file=stat.S_ISREG(info.st_mode), correlation={"record": path.stem})
            return {"instances": []}
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as noted:
        if not isinstance(noted, FileNotFoundError):  # No record yet: nothing was started (not a failure).
            note_failure("cli_job.comfy_started_record_unreadable",
                         "A workflow's started-ComfyUI record could not be read; its end may not know which "
                         "instances it started.",
                         component="cli_job_fabric", error=noted, code="started_record_unreadable",
                         correlation={"record": path.stem})
        return {"instances": []}
    rows = value.get("instances") if isinstance(value, dict) else None
    return {**value, "instances": [row for row in rows or () if isinstance(row, dict)
                                   and isinstance(row.get("instance_id"), str)
                                   and row["instance_id"].startswith(JOB_COMFY_PREFIX)]}


def _write_started(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(value), encoding="utf-8")
    os.replace(part, path)


class _Flock:
    """An exclusive flock on <state>/cli-jobs/<name>: blocking for the owners' lock (held for moments), or polled
    with a bound and a stop (the start lock)."""

    def __init__(self, fabric, name):
        self.path = Path(fabric.state_root) / "cli-jobs" / name
        self.descriptor = None

    def take(self, ends=None, stopping=None):
        import fcntl
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        if ends is None:
            fcntl.flock(self.descriptor, fcntl.LOCK_EX)
            return "taken", False
        waited = False
        while True:
            try:
                fcntl.flock(self.descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return "taken", waited
            except BlockingIOError:
                waited = True
                if stopping is not None and stopping.is_set():
                    return "stopped", waited
                if time.monotonic() >= ends:
                    return "time_up", waited
                time.sleep(0.25)

    def release(self):
        import fcntl
        if self.descriptor is None:
            return
        try:
            fcntl.flock(self.descriptor, fcntl.LOCK_UN)
        finally:
            os.close(self.descriptor)
            self.descriptor = None

    def __enter__(self):
        self.take()
        return self

    def __exit__(self, *exc):
        self.release()


def _free_port(listed) -> int | None:
    """A port of the managed pool (comfy_private_supervisor's COMFY_DEFAULT_PORT_MIN..MAX) no listed instance uses
    and nothing on this host holds now."""
    import socket
    from .comfy_private_supervisor import COMFY_DEFAULT_PORT_MAX, COMFY_DEFAULT_PORT_MIN
    used = {item.get("port") for item in listed or () if isinstance(item, dict)}
    for port in range(COMFY_DEFAULT_PORT_MIN, COMFY_DEFAULT_PORT_MAX + 1):
        if port in used:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    return None


def _named_elsewhere(fabric, workflow_id) -> set:
    """The job-comfy- ids another workflow's record names while that workflow has not ended (under the owners'
    lock): an instance still in use there is not stopped by this workflow's end."""
    folder = Path(fabric.state_root) / "cli-jobs" / COMFY_STARTED
    own = _token(workflow_id) + ".json" if isinstance(workflow_id, str) else None
    names = set()
    try:
        entries = [entry for entry in os.scandir(folder) if entry.name.endswith(".json") and entry.name != own]
    except OSError as noted:
        if not isinstance(noted, FileNotFoundError):  # No folder yet: no workflow started an instance.
            note_failure("cli_job.comfy_owners_unreadable",
                         "The started ComfyUI instances' owners could not be read; a workflow's end may stop an "
                         "instance another workflow still uses.",
                         component="cli_job_fabric", error=noted, code="started_folder_unreadable",
                         correlation={"workflow_id": workflow_id})
        return names
    for entry in entries:
        owned = _read_started(Path(entry.path))
        if owned.get("ended") is None:
            names.update(row["instance_id"] for row in owned["instances"])
    return names


def _claim_comfy(fabric, workflow_id, instance_id, principal) -> bool:
    """imgfix2 fix round (3): a job-comfy- instance a job of this workflow uses (found ready, or waited for) is named
    in this workflow's own record too, so another workflow's end leaves it running while this one still uses it.
    False when this workflow's record says it ended (its jobs start or claim nothing more)."""
    if not isinstance(instance_id, str) or not instance_id.startswith(JOB_COMFY_PREFIX):
        return True
    record = _comfy_started_path(fabric, workflow_id)
    with _Flock(fabric, COMFY_OWNERS_LOCK):
        owned = _read_started(record)
        if owned.get("ended") is not None:
            return False
        if all(row["instance_id"] != instance_id for row in owned["instances"]):
            owned.update(workflow_id=workflow_id)
            owned["instances"].append({"instance_id": instance_id, "used_by": principal, "used_at_ns": time.time_ns()})
            _write_started(record, owned)
    return True


def _stop_one(fabric, instance_id) -> str:
    """One stop through AR's registry as host/workflow-end: "stopped" (also when the supervisor no longer knows the
    id: nothing to stop), else "failed". Never raises."""
    try:
        registry = getattr(fabric, "_application_services", None)
        from .application_services import ApplicationPrincipal, ApplicationServiceContext
        definition = registry.definition("comfy.manage") if registry is not None else None
        if definition is None:
            return "failed"
        result = registry.invoke("comfy.manage", ApplicationServiceContext(
            request_id="workflow-end/" + uuid.uuid4().hex,
            principal=ApplicationPrincipal.internal("host/workflow-end", definition.required_scopes),
            deadline_monotonic_ns=time.monotonic_ns() + 60 * 1_000_000_000),
            {"action": "stop", "instance_id": instance_id})
        return "stopped" if result.ok or result.error_code == "comfy.instance_unknown" else "failed"
    except Exception as noted:
        note_failure("cli_job.comfy_stop_failed",
                     "A ComfyUI instance could not be stopped at a workflow's end; it stays in the record to be "
                     "tried again.",
                     component="cli_job_fabric", error=noted, code="comfy_stop_failed",
                     correlation={"instance_id": instance_id})
        return "failed"


def _end_record(fabric, record: Path, workflow_id, stopped_by: str, status=None) -> int:
    """Stop what one workflow's record names (status given: this is its end, and the record is marked ended first).
    Under the owners' lock: the decision. Each id another live workflow still names is left running (row
    kept_in_use) and leaves this record. The stops run outside the lock; a stopped one leaves the record, a failed
    one stays in it, so every later end and every later start retries it (_sweep). Returns how many stopped."""
    with _Flock(fabric, COMFY_OWNERS_LOCK):
        owned = _read_started(record)
        if status is not None and owned.get("ended") is None:
            owned.update(workflow_id=workflow_id, ended=str(status)[:32], ended_at_ns=time.time_ns())
        elif owned.get("ended") is None:
            return 0  # A sweep never stops what a live workflow names.
        elsewhere = _named_elsewhere(fabric, workflow_id)
        keep = [row for row in owned["instances"] if row["instance_id"] in elsewhere]
        owned["instances"] = [row for row in owned["instances"] if row["instance_id"] not in elsewhere]
        _write_started(record, owned)
        due = list(owned["instances"])
    for row in keep:
        _tool_row(COMFY_STOP_ROW, {"outcome": "kept_in_use", "started_by": "worker", "stopped_by": stopped_by})
    outcomes = {row["instance_id"]: _stop_one(fabric, row["instance_id"]) for row in due}
    for row in due:
        _tool_row(COMFY_STOP_ROW, {"outcome": outcomes[row["instance_id"]], "started_by": "worker",
                                   "stopped_by": stopped_by})
    with _Flock(fabric, COMFY_OWNERS_LOCK):
        owned = _read_started(record)
        owned["instances"] = [row for row in owned["instances"] if outcomes.get(row["instance_id"]) != "stopped"]
        _write_started(record, owned)
    return sum(outcome == "stopped" for outcome in outcomes.values())


def _sweep(fabric, skip=None) -> None:
    """imgfix2 fix round (2): every ended workflow's record that still names an instance (its stop failed) is tried
    again; an ended record with nothing left goes once it is a day old (a late job of that workflow still finds it
    ended within the day; no job runs that long past its workflow). Never raises."""
    folder = Path(fabric.state_root) / "cli-jobs" / COMFY_STARTED
    try:
        entries = [Path(entry.path) for entry in os.scandir(folder) if entry.name.endswith(".json")]
    except OSError:
        return
    for record in entries:
        try:
            if skip is not None and record.name == skip:
                continue
            owned = _read_started(record)
            if owned.get("ended") is None:
                continue
            if owned["instances"]:
                _end_record(fabric, record, owned.get("workflow_id"), "retry:" + str(owned["ended"])[:24])
            elif time.time_ns() - int(owned.get("ended_at_ns") or 0) > COMFY_ENDED_KEEP_NS:
                with _Flock(fabric, COMFY_OWNERS_LOCK):
                    again = _read_started(record)
                    if again.get("ended") is not None and not again["instances"]:
                        os.unlink(record)
        except Exception as noted:
            note_failure("cli_job.comfy_sweep_failed",
                         "The retry or cleanup of an ended workflow's ComfyUI record failed; an instance it names may "
                         "still be running.",
                         component="cli_job_fabric", error=noted, code="comfy_sweep_failed",
                         correlation={"record": record.stem})
            continue


def comfy_starter(fabric, capsule_id, workflow_id, authorize, service):
    """imgfix2 (A): the job tool server's (start_comfy(bound, find, stopping), claim_comfy(instance_id)), or None (no
    workflow to own the instance, so nothing could stop it at its end; the tools answer as before). One start at a
    time per installation: a job that finds a start under way waits on the lock, then uses the instance that start
    made (find). The start goes to the job's own authorize hook as a real invocation (Full auto, as the submit),
    names no card (gpufix1's choice takes the card with the most room), and is written into the workflow's record
    before it is asked, so the workflow's end stops it even when the start is cut short. Fix round (1): after the
    start, its own record is read again; when the workflow ended meanwhile, the starter stops what it started."""
    if not isinstance(workflow_id, str) or not workflow_id:
        return None
    principal = "capsule/" + capsule_id
    record = _comfy_started_path(fabric, workflow_id)

    def claim(instance_id):
        try:
            return _claim_comfy(fabric, workflow_id, instance_id, principal)
        except Exception as noted:
            note_failure("cli_job.comfy_claim_failed",
                         "A ComfyUI instance a job uses could not be named in its workflow's record; it was treated "
                         "as claimed.",
                         component="cli_job_fabric", error=noted, code="comfy_claim_failed",
                         correlation={"workflow_id": workflow_id})
            return True

    def start(bound, find, stopping):
        if not worker_comfy_starts(fabric):
            return None, "setting_off"
        ends = time.monotonic() + bound
        lock = _Flock(fabric, COMFY_START_LOCK)
        try:
            taken, waited = lock.take(ends, stopping)
            if taken != "taken":
                return None, taken
            _sweep(fabric)  # Fix round (2): ended workflows' failed stops, again.
            if _read_started(record).get("ended") is not None:
                return None, "stopped"  # The workflow ended: its jobs start nothing more (no Full auto effect used).

            def cut():  # Fix round (4): before each step that waits on something else.
                return "stopped" if stopping.is_set() else "time_up" if time.monotonic() >= ends else None
            if why := cut():
                return None, why
            found = find()  # Another job's start may have finished while this one waited.
            if found is not None:
                if not claim(found):
                    return None, "stopped"
                return found, "waited" if waited else "found"
            if why := cut():
                return None, why
            try:
                listed = service(principal, "comfy.manage", {"action": "instances"},
                                 max(1.0, min(30.0, ends - time.monotonic()))).get("instances")
            except Exception as error:
                note_failure("cli_job.comfy_list_failed",
                             "The running ComfyUI instances could not be listed before a start; no ComfyUI was "
                             "started for the job.",
                             component="cli_job_fabric", error=error, code="comfy_list_failed",
                             correlation={"workflow_id": workflow_id})
                return None, str(getattr(error, "code", None) or "failed")
            port = _free_port(listed)
            if port is None:
                return None, "no_free_port"
            instance_id = JOB_COMFY_PREFIX + uuid.uuid4().hex[:16]
            operation = "job-comfy-start-" + uuid.uuid4().hex
            payload = {"action": "start", "configuration": {"instance_id": instance_id, "port": port},
                       "dry_run": False}
            if authorize("comfy.manage", "start", operation, payload) is not True:
                return None, "needs_full_auto"
            try:
                with _Flock(fabric, COMFY_OWNERS_LOCK):
                    owned = _read_started(record)
                    if owned.get("ended") is not None:
                        return None, "stopped"  # The workflow ended: nothing more is started for it.
                    owned.update(workflow_id=workflow_id)
                    owned["instances"].append({"instance_id": instance_id, "started_by": principal,
                                               "started_at_ns": time.time_ns()})
                    _write_started(record, owned)  # Before the start: its end must find it whatever happens next.
            except OSError as noted:
                note_failure("cli_job.comfy_start_record_unwritable",
                             "The record of a ComfyUI start could not be written; no ComfyUI was started for the job.",
                             component="cli_job_fabric", error=noted, code="started_record_unwritable",
                             correlation={"workflow_id": workflow_id})
                return None, "failed"
            if why := cut():  # Fix round (1): the last look before the start is asked.
                with _Flock(fabric, COMFY_OWNERS_LOCK):
                    owned = _read_started(record)
                    owned["instances"] = [row for row in owned["instances"] if row["instance_id"] != instance_id]
                    _write_started(record, owned)
                return None, why
            began, tries, wait = time.monotonic(), 0, ADMISSION_FIRST_WAIT
            while True:  # imgfix3 (B): a refused admission that waiting can change is asked again, on this bound.
                tries += 1
                try:
                    reply = service(principal, "comfy.manage", payload, max(1.0, ends - time.monotonic()))
                    break
                except Exception as error:
                    code = str(getattr(error, "code", None) or "failed").removeprefix("comfy.")
                    reason = admission_reason(getattr(error, "message", "")) if code == ADMISSION_CODE else None
                    why = None
                    if reason is not None and reason.split(":", 1)[0] in ADMISSION_WAITS:
                        # The start lock is held while it waits: a second job waits for this same start's result.
                        why = cut()
                        if why is None and ends - time.monotonic() < wait + 1.0:
                            why = "time_up"  # No time left for a wait and one more try.
                        if why is None:
                            stopping.wait(wait)
                            why = cut()
                        if why is None:  # Fix round (1): the workflow may have ended during the wait.
                            why = _named_for_retry(fabric, record, workflow_id, instance_id, principal)
                        if why is None:
                            wait = min(wait * 2, ADMISSION_MAX_WAIT)
                            continue
                    _tool_row(COMFY_START_ROW, {"outcome": "failed", "code": code[:64], "reason": reason,
                                                "tries": tries, "ended_by": why, "started_by": "worker",
                                                "seconds": round(time.monotonic() - began, 1),
                                                # Slice 6: why, under the row's own code. Ended by a stop, the
                                                # workflow's end or the time (`why`), the block names that, not the
                                                # admission error.
                                                **(failure_fields(code=code[:64], stopped_by=why, attempts=tries,
                                                                  words="ComfyUI was not started for a job: its "
                                                                        "wait for room ended")
                                                   if why is not None else
                                                   failure_fields(error, code=code[:64], attempts=tries,
                                                                  words="ComfyUI could not be started for a job"))})
                    if why in ("stopped", "workflow_ended"):
                        return None, "stopped"
                    return None, (code + ":" + reason) if reason is not None else code
            seconds = round(time.monotonic() - began, 1)
            # Fix round (1): the workflow may have ended while the start ran (its end found no instance to stop and
            # took the row away). Its row gone for any reason, the instance is named again, so its owner is on record.
            # Ended: nothing owns it but this starter, so it stops it itself. Not ended: the workflow is alive and the
            # start goes on as "started". The starter never marks a record ended.
            with _Flock(fabric, COMFY_OWNERS_LOCK):
                owned = _read_started(record)
                ended = owned.get("ended") is not None
                if all(row["instance_id"] != instance_id for row in owned["instances"]):
                    owned.update(workflow_id=workflow_id)
                    owned["instances"].append({"instance_id": instance_id, "started_by": principal,
                                               "started_at_ns": time.time_ns()})
                    _write_started(record, owned)  # Named again, so a failed stop below is retried (_sweep).
            if ended:
                _tool_row(COMFY_START_ROW, {"outcome": "ready_after_end", "started_by": "worker", "seconds": seconds})
                _end_record(fabric, record, workflow_id, "start_after_end")  # The record is ended already.
                return None, "stopped"
            taken = reply.get("gpu_taken") if isinstance(reply, dict) else None
            taken = taken if isinstance(taken, dict) else {}
            _tool_row(COMFY_START_ROW, {"outcome": "ready", "started_by": "worker",
                                        "gpu_uuid": str(taken.get("uuid") or "")[:64] or None,
                                        "gpu_name": str(taken.get("name") or "")[:64] or None,
                                        "budget_mb": taken.get("budget_mb"), "tries": tries, "seconds": seconds})
            instance = reply.get("instance") if isinstance(reply, dict) else None
            ready = instance.get("instance_id") if isinstance(instance, dict) else None
            return (ready if isinstance(ready, str) and ready else find() or instance_id), "started"
        finally:
            lock.release()
    return start, claim


def stop_workflow_comfy(fabric, workflow_id, status) -> int:
    """imgfix2 (A): at a workflow's end (accepted, blocked or cancelled; orchestration_workflow._finish), the
    workflow's record is marked ended and every ComfyUI instance it names is stopped, unless another workflow that
    has not ended still names it (row kept_in_use; the last one's end stops it). Only job-comfy- ids. Each stop has
    a row naming who started it and that the workflow's end stopped it. A failed stop stays in the ended record and
    is retried at every later workflow end and every later start (_sweep). Never raises."""
    try:
        record = _comfy_started_path(fabric, workflow_id)
        stopped = _end_record(fabric, record, workflow_id, "workflow_end:" + str(status)[:32], status=status)
        _sweep(fabric, skip=record.name)
        return stopped
    except Exception as noted:
        note_failure("cli_job.comfy_workflow_stop_failed",
                     "A workflow's ComfyUI instances could not be stopped at its end; they may still be running.",
                     component="cli_job_fabric", error=noted, code="comfy_workflow_stop_failed",
                     correlation={"workflow_id": workflow_id})
        return 0


def image_worker_routes(cli_routes, comfy, why=None) -> frozenset:
    """Only workers editing the experiment on the mediated path can use its image generator."""
    from .cli_job_runner import job_tools_python
    from .cli_job_sandbox import JobSandbox
    from .gateway_cli_routes import PREFIX
    from .harness_settings import HarnessSettingsStore, cli_toolset
    from .native_cli_provider import ANSWERING_MODEL_TRANSPORTS
    why = why if isinstance(why, dict) else {}
    try:
        if comfy is None or not comfy.installed():
            why.setdefault("all", "comfyui_not_installed")
            return frozenset()
        if cli_routes is None:
            why.setdefault("cli", "unreadable")  # The CLI routes' owner only: other routes keep their own reasons.
            return frozenset()
        settings = dict(HarnessSettingsStore(Path(cli_routes.root)).snapshot()["settings"])
        rows = [row for row in cli_routes.configured_model_routes()]
        transports = {row["id"]: row["transport"] for row in cli_routes.snapshot()["routes"]}
    except Exception as noted:
        note_failure("cli_job.picture_cli_routes_unreadable",
                     "What marks a CLI route for pictures could not be read; no CLI route was marked for pictures.",
                     component="cli_job_fabric", error=noted, code="routes_unreadable")
        why.setdefault("cli", "unreadable")
        return frozenset()
    providers = {transport: name for name, transport in ANSWERING_MODEL_TRANSPORTS.items()}
    marked = set()
    routes = why.setdefault("routes", {})
    for row in rows:
        ref = str(row.get("route_ref", ""))
        route_id = ref[len(PREFIX):] if ref.startswith(PREFIX) else None
        if route_id is None:
            continue
        provider = providers.get(transports.get(route_id))
        mode = cli_toolset(settings, provider, "worker", route_id) if provider else None
        if mode == "ar" or (mode == "both" and (not JobSandbox.available() or not job_tools_python())):
            marked.add(ref)
        else:
            routes[ref] = "private_tree" if mode == "both" else "tools_off"
    return frozenset(marked)


def mediated_image_routes(routes, comfy, why=None) -> frozenset:
    """imgroute1: the route_refs of the mediated (non-CLI) routes that can run a picture step: ComfyUI installed, the
    route takes worker steps, it is a remote endpoint route (privacy remote_allowed), and AR's one tool rule
    (model_route_selection.require_agent_tool_support) lets it take tool calls, so a DeepSeek thinking route
    (text-only in AR) is not offered one; nor is a DeepSeek row that does not carry its reasoning setting (the
    fixed harness rows carry none, and the rule reads that field): no route is marked on a missing field.
    localtools1: a local route (privacy local or local_only) is marked only when its row says agent_tools "yes" (a kept
    tools check of that exact model and start options, or its endpoint's own model list); not known, or "no", leaves it
    out. A mark only says the route can run the step; it sends nothing anywhere. The step's own route choice still
    applies its privacy rule (model_route_selection.select_model_route: a local_only selection refuses a
    remote_allowed route), and a local route keeps its content on this machine. The worker's own catalog has application.workspaces.image_generate at discovery 128 (the default policy,
    2.153.0) and gets it from the step's workspace grant naming the picture. Anything unreadable gives none."""
    from .gateway_cli_routes import PREFIX
    from .model_route_selection import require_agent_tool_support
    why = why if isinstance(why, dict) else {}  # markfix1: as image_worker_routes fills it.
    try:
        if comfy is None or not comfy.installed():
            why.setdefault("all", "comfyui_not_installed")
            return frozenset()
        rows = [dict(row) for row in routes or ()]
    except Exception as noted:
        note_failure("cli_job.picture_mediated_routes_unreadable",
                     "What marks a mediated route for pictures could not be read; no mediated route was marked for "
                     "pictures.",
                     component="cli_job_fabric", error=noted, code="routes_unreadable")
        why.setdefault("mediated", "unreadable")
        return frozenset()
    marked = set()
    reasons = why.setdefault("routes", {})
    for row in rows:
        ref = str(row.get("route_ref", ""))
        if not ref or ref.startswith(PREFIX):
            continue
        if "worker" not in (row.get("supported_roles") or ()):
            reasons[ref] = "no_worker_role"
            continue
        if row.get("privacy") in ("local", "local_only"):
            if row.get("agent_tools") == "yes":  # localtools1: only on a kept "yes"
                marked.add(ref)
            else:
                reasons[ref] = "local_no_tools" if row.get("agent_tools") == "no" else "local_tools_unknown"
            continue
        if row.get("privacy") != "remote_allowed":
            reasons[ref] = "privacy_unknown"
            continue
        if row.get("provider_id") == "deepseek" and "reasoning_effort" not in row:
            reasons[ref] = "reasoning_unknown"
            continue  # Fix round (1): the rule cannot judge it.
        try:
            require_agent_tool_support(row, ("application.workspaces.image_generate",))
        except ValueError:
            reasons[ref] = "no_tool_calls"
            continue
        marked.add(ref)
    return frozenset(marked)


# markfix1: what kept a route from the worker_images mark, in plain words (the facts the two marks read).
PICTURE_REASONS = {
    "comfyui_not_installed": "ComfyUI is not installed",
    "no_tool_bridge": "a CLI job has no python3 for AR's tool bridge",
    "unreadable": "AR could not read the routes or their settings",
    "private_tree": "the worker edits a private copy, while AR's image generator writes to the experiment",
    "tools_off": "its CLI's jobs do not get AR's tools (Settings)",
    "not_own_tools": "its worker steps do not use its CLI's own tools (Settings)",
    "local_tools_unknown": "it is a local route with no kept tools check saying it takes tool calls",
    "local_no_tools": "it is a local route whose tools check says it does not take tool calls",
    "privacy_unknown": "its privacy setting is not one AR knows",
    "no_worker_role": "it does not take worker steps",
    "reasoning_unknown": "its reasoning setting is not recorded, so AR's tool rule cannot judge it",
    "no_tool_calls": "AR's tool rule does not let it take tool calls",
    "not_configured": "it is not a configured route",
    "cli_login_not_published": "it is a CLI login with no published CLI route to judge it by",
}
PICTURE_ROUTE_CODE = "route_cannot_make_pictures"


def names_a_picture(paths) -> bool:
    """markfix1: a grant names a picture when one of its paths ends as a picture does (workspace_materialization)."""
    from .workspace_materialization import IMAGE_SUFFIXES
    return any(isinstance(path, str) and path.lower().endswith(IMAGE_SUFFIXES) for path in paths or ())


def picture_routes(fabric, why=None):
    """markfix1: (marked route_refs, their configured rows) now: the same two marks the routes list shows, read from
    the fabric's own route owners (the resolver's CLI routes and configured rows, the fabric's ComfyUI supervisors).
    Anything unreadable marks none."""
    why = why if isinstance(why, dict) else {}
    resolver = getattr(fabric, "model_route_execution_resolver", None)
    comfy = getattr(fabric, "comfy_supervisors", None)
    try:
        rows = [dict(row) for row in resolver.configured_model_routes()]
    except Exception as noted:
        note_failure("cli_job.picture_routes_unreadable",
                     "The configured routes could not be read; no route was marked for pictures.",
                     component="cli_job_fabric", error=noted, code="routes_unreadable")
        why.setdefault("all", "unreadable")
        return frozenset(), ()
    marked = judged_picture_routes(rows, getattr(resolver, "cli_routes", None), comfy, why)
    return marked, tuple(row for row in rows if row.get("route_ref") in marked)


def judged_picture_routes(rows, cli_routes, comfy, why=None) -> frozenset:
    """markfix1: the one judgement of which routes are marked worker_images, for the routes list (cli.py's wrapper)
    and for A, B, the catalog and recovery (picture_routes): the CLI rule for CLI routes, the mediated rule for the
    others, and a role default that is a CLI login judged by that login's CLI rule (_judge_cli_defaults)."""
    why = why if isinstance(why, dict) else {}
    cli_marked = image_worker_routes(cli_routes, comfy, why)
    marked = set(cli_marked | mediated_image_routes(rows, comfy, why))
    _judge_cli_defaults(rows, cli_marked, marked, why)
    return frozenset(marked)


def _judge_cli_defaults(rows, cli_marked, marked, why):
    """markfix1 (auditor, try 62): a role-default row (model-route:worker / :reviewer) whose participant is a CLI login
    is judged by the CLI rule of THAT login, never by the mediated rule: the login is found as the step runs it
    (_published_cli_route: the first published CLI row of its provider), and the default is marked exactly when that
    login is, with that login's reason. No published row for a CLI provider: not marked."""
    from .gateway_cli_routes import PREFIX, PROVIDERS
    from .model_route_execution import _FIXED_HARNESS_ROUTE_ROLES
    reasons = why.setdefault("routes", {})
    for row in rows:
        ref = row.get("route_ref")
        if ref not in _FIXED_HARNESS_ROUTE_ROLES:
            continue
        provider = row.get("provider_id")
        login = next((item["route_ref"] for item in rows if item.get("provider_id") == provider
                      and str(item.get("route_ref", "")).startswith(PREFIX)), None)
        if login is None and provider not in PROVIDERS.values():
            continue  # A mediated participant: the mediated rule stands.
        marked.discard(ref)
        reasons.pop(ref, None)
        if login is not None and login in cli_marked:
            marked.add(ref)
        else:
            reasons[ref] = ("cli_login_not_published" if login is None
                            else why.get("all") or reasons.get(login) or why.get("cli") or "unreadable")


def picture_route_words(why, route_ref=None, marked=()) -> str:
    """markfix1: plain words of why no route (or `route_ref`) can make pictures, from `why` as the marks filled it."""
    lead = ("A picture needs a worker on a route marked worker_images in application.models.fleet routes. ")
    general = [PICTURE_REASONS.get(why.get(key), "") for key in ("all", "cli", "mediated") if why.get(key)]
    if route_ref is not None:
        reason = (why.get("all") or why.get("routes", {}).get(route_ref)
                  or (why.get("cli") if str(route_ref).startswith(_cli_prefix()) else why.get("mediated"))
                  or "not_configured")
        text = f"{lead}The route {route_ref} can't make pictures: {PICTURE_REASONS.get(reason, reason)}."
        return text + (f" Routes that can: {', '.join(sorted(marked))}." if marked else " No route can now.")
    listed = "; ".join(f"{ref}: {PICTURE_REASONS.get(reason, reason)}"
                       for ref, reason in sorted(why.get("routes", {}).items()))
    return (lead + "No route can make pictures now" + (": " + "; ".join(general) if general else "")
            + (f" ({listed})" if listed and not why.get("all") else "") + ".")


def _cli_prefix():
    from .gateway_cli_routes import PREFIX
    return PREFIX


def picture_step_refusal(fabric, workspace_task, route_ref):
    """markfix1 (B): the refusal for a worker step whose workspace grant names a picture on a route without the
    mark, or None. Fix round (1): `route_ref` is the step's own route reference (its agent's, or the one a recovery
    moved it to; none: the role's fixed ref), matched exactly to the marked rows: two logins may share a provider and
    a model with different tool settings. Read at the step's start, as the routes list reads it."""
    options = (workspace_task or {}).get("options") or {}
    if not names_a_picture(options.get("editable_paths")):
        return None
    why = {}
    marked, _rows = picture_routes(fabric, why)
    if route_ref in marked:
        return None
    return picture_route_words(why, route_ref, marked)


def picture_tools_left_out(fabric, workspace_task, route_ref, excluded) -> frozenset:
    """markfix1 fix round (4): AR's picture tools for a step on a route without the worker_images mark: none are
    offered there (a grant naming a picture is refused at the step's start besides). Empty when there is no task, the
    grant offers no picture tool anyway, or the route is marked."""
    tools = frozenset({"application.workspaces.image_generate", "application.workspaces.image_nodes"})
    if workspace_task is None or "application.workspaces.image_generate" in excluded:
        return frozenset()
    marked, _rows = picture_routes(fabric)
    return frozenset() if route_ref in marked else tools


class _StartWatched:
    """gpufix1 fix round (3): the job's tool server, telling the run row whether it really started."""

    def __init__(self, server, run):
        self._server, self._run = server, run

    def start(self):
        self._run["ar_tools"] = "start_failed"
        self._server.start()
        self._run["ar_tools"] = "given"

    def __getattr__(self, name):
        return getattr(self._server, name)

    def stop(self, *args, **kwargs):
        return self._server.stop(*args, **kwargs)


def _tools_watched(tools, run):
    """The maker the runner gets: the run row's "ar_tools" goes "offered" -> "start_failed" while the server is made
    and started -> "given" once it has started. "offered" left at the end: no server was made ("not_started")."""
    if tools is None:
        return None

    def make(socket_path, copy, deadline):
        run["ar_tools"] = "start_failed"
        return _StartWatched(tools(socket_path, copy, deadline), run)
    return make


def _tools_end(run) -> dict:
    return {"ar_tools": "not_started"} if run.get("ar_tools") == "offered" else {}


def image_canceller(fabric):
    """Fix 2: cancel(capsule_id, operation_id) -> True when AR's cancel of that image was accepted, for the recovery of
    a job an AR restart cut off while its image was being made. As the job's own capsule (the owner of that
    operation), with comfy.workflows' own scopes, no step identity (the step is gone). None without services."""
    registry = getattr(fabric, "_application_services", None)
    if registry is None:
        return None

    def cancel(capsule_id, operation_id):
        from .application_services import ApplicationPrincipal, ApplicationServiceContext
        try:
            definition = registry.definition("comfy.workflows")
            result = registry.invoke("comfy.workflows", ApplicationServiceContext(
                request_id="job-tool/" + uuid.uuid4().hex, principal=ApplicationPrincipal.internal(
                    "capsule/" + capsule_id, definition.required_scopes),
                deadline_monotonic_ns=time.monotonic_ns() + 30 * 1_000_000_000),
                {"action": "cancel", "operation_id": operation_id})
            return bool(result.ok)
        except Exception as noted:
            note_failure("cli_job.image_cancel_failed",
                         "AR's cancel of an image a job or workspace call had asked for failed; the image was not "
                         "confirmed cancelled.",
                         component="cli_job_fabric", error=noted, code="image_cancel_failed",
                         correlation={"operation_id": operation_id})
            return False
    return cancel


def _tool_row(kind, row):
    """One row per image tool call in AR's log: outcome, sizes and seconds only (job_tool_server). Never fails."""
    try:
        from .model_call_watch import record_step
        record_step(kind, "A CLI job used AR's image tools", None, dict(row), str(row.get("outcome") or "unknown"),
                    component="harness.cli-job")
    except Exception:
        pass


def _worker_prompt(prompt, *, editable, deletable, open_task, test, base, last, files, earlier="carried",
                   lost=None, finding=None, images=False, nothing_changed=(), max_writes=None) -> str:
    lines = ["You are working with your own tools in a copy of the project: your current folder, a git repository.",
             ("You may change any file in the project." if open_task else
              "Change only these files (AR copies only these back; other changes are not taken): "
              + ", ".join(sorted(editable)) + "."),
             ("You may delete: " + ", ".join(sorted(deletable)) + "." if deletable and not open_task else
              "Do not delete files.")]
    if max_writes is not None:
        lines.append(f"The shared grant allows at most {max_writes} file writes. Each published file uses one.")
    lines.append("If any changed file is outside your grant or the remaining limit, AR publishes none. "
                 "Edit and test in this copy. AR verifies the captured files in its own test stage.")
    if test:
        lines.append(f"After you finish, the host runs this test on the files AR copies back: {test}. "
                     "You may run it yourself first.")
    if last is not None:
        if earlier == "carried":
            lines.append(f"Earlier work on this change is in the folder already: `git diff {base}` shows all of it.")
        elif earlier == "taken":
            # sw24: a round after a finished one starts from the project as it is now, which holds that work.
            lines.append("The previous session's work was taken into the project, so this folder holds it already; "
                         f"`git diff {base}` shows only what you change now.")
        elif earlier == "clash":
            # merge1b (fixes 1, 2a, 4): taken, except the files that clashed with other work.
            lines.append("The previous session's work was taken into the project, so this folder holds it already, "
                         "except the files AR's finding names: they clashed with other work done in the project "
                         f"meanwhile. `git diff {base}` shows only what you change now.")
            if finding:
                lines.append(finding)
            if "ar-previous.patch" in files:
                lines.append("The previous session's change to each file AR left as the project has it is in "
                             "/tmp/ar-previous.patch (against the project as it was when that session started): "
                             "carry it into those files as they are now.")
        elif earlier == "none":
            # Source318a: the next try is told truthfully what it starts from. sw24b (point 8): the project as it is
            # now, which may hold work AR took from other jobs since.
            lines.append("The previous session had changed no file, so this folder is the project as it is now.")
        elif earlier == "partly":
            # sw24b (the auditor's point 1): a capture cut short whose rest could not be taken.
            lines.append("AR was taking the previous session's work into the project when that was cut short: part "
                         "of it is in this folder already, and the rest could not be taken. " + (
                             "Its whole change is in /tmp/ar-previous.patch (against the project as it was when it "
                             "started): compare it with this folder and redo what is missing."
                             if "ar-previous.patch" in files else
                             "Nothing more of it is kept: check this folder against the assignment."))
        else:
            lines.append("The previous session's changes could not be carried into this folder ("
                         + str(lost or last.get("diff_problem") or "it left no patch")
                         + "). This folder is the project as it is now, with any work AR has taken from other jobs "
                         "since: start your own work from scratch.")
        if "ar-handoff.txt" in files:
            lines.append("The previous session's handoff note is in /tmp/ar-handoff.txt.")
        if (last.get("stopped_by") or not last.get("ok")) and earlier != "clash":  # A clash is no early stop.
            lines.append(f"The previous session stopped early ({_reason_word(last)}); "
                         "its last steps are listed in the note.")
    for name in sorted(files):
        if name.startswith("ar-test-"):
            lines.append(f"The full output of the last test run is in /tmp/{name}.")
    if images:  # Step 4b: only when the job has them.
        lines.append(IMAGE_TOOLS_LINE)
    lines.append(PATCH_IS_AR_LINE)  # imgfix2 (C1)
    if nothing_changed:  # imgfix2 (C3): the kinds of open findings that run was given.
        lines.append(nothing_changed_line(nothing_changed))
    lines += ["When you finish, end your reply with a handoff note: what you did, what you tried and rejected, and "
              "what is left.", "", "The assignment and evidence from AR:", prompt]
    lines.append("For this CLI job, use your native editor or shell to write the granted files directly "
                 "in the current folder. References above to mediated workspace tools such as replace_text "
                 "describe another interface. Their absence does not prevent local edits. "
                 "Check git status --short before handoff and explain any unchanged assignment.")
    return "\n".join(line for line in lines if line is not None)


def granted_effects(fabric, capsule, context, binding, workspace_task, public_request):
    """Filter before discovery takes its snapshot. Exact arguments still go through authorize on every call."""
    from types import SimpleNamespace
    from .orchestrator_levels import configured, governing, level_in, saved_settings
    from .self_build_task_tools import TASK_BUILD_EFFECT_TOOLS
    from .workspace_task_tools import WORKSPACE_EFFECT_TOOLS
    settings = saved_settings(fabric)
    level = level_in(settings, governing(fabric, capsule.capsule_id)) if configured(settings) else None
    if level in ("read_only", "ask"):
        return frozenset()
    allowed = set()
    if binding.role.role_id == "worker.workspace-edit" and workspace_task and workspace_task.get("state") == "active":
        from .workspace_task_tools import excluded_workspace_task_tools
        allowed.update(WORKSPACE_EFFECT_TOOLS - excluded_workspace_task_tools(workspace_task, discovery_version=136))
    if binding.phase == "operation.public-research.worker" and public_request and fabric.task_execution_authority:
        research = fabric.task_execution_authority.preflight_public_research(public_request, require_remaining=False)
        if research["effects_remaining"] and not (level == "ask_risky" and research.get("research_via_switch")):
            allowed.update(("web.search", "web.read_page"))
    from .workflow_creative_effects import CREATIVE_EFFECT_PHASE, CREATIVE_EFFECT_TOOL_IDS, preflight_creative_effect
    if binding.phase == CREATIVE_EFFECT_PHASE and public_request and fabric.task_execution_authority:
        try:
            creative = preflight_creative_effect(fabric, public_request, require_remaining=False)
        except PermissionError:
            creative = None
        if creative is not None and creative["effects_remaining"] > 0:
            allowed.update(CREATIVE_EFFECT_TOOL_IDS)
    if binding.phase.startswith("operation.repository-") and fabric.task_build_authority:
        identity = SimpleNamespace(invocation_id="cli-tool-grant-" + uuid.uuid4().hex,
            operation_id=context.operation_id, workload_id=context.workload.request.workload_id,
            lease_id=context.receipt.lease_id, fencing_token=context.receipt.fencing_token)
        from .mediated_tool_contracts import MediatedToolGrantRefused
        try:
            task = fabric.task_build_authority._task(identity)
        except MediatedToolGrantRefused:
            task = None
        if task is not None:
            options = task[2].payload["options"]
            if binding.role.role_id.startswith("reviewer."):
                if options.get("max_candidates", 0) > 0 or options.get("review_candidate_ids"):
                    allowed.add("application.self_build.review")
            elif binding.phase == "operation.repository-validation.worker":
                if options.get("max_candidates", 0) > 0 or options.get("qualify_candidate_ids"):
                    allowed.update(("application.self_build.qualify", "application.self_build.baseline"))
            else:
                if options.get("max_candidates", 0) > 0:
                    allowed.update(TASK_BUILD_EFFECT_TOOLS - {"application.self_build.baseline",
                        "application.self_build.qualify", "application.self_build.review"})
                if options.get("qualify_candidate_ids"):
                    allowed.update(("application.self_build.qualify", "application.self_build.baseline"))
    return frozenset(allowed)


def step_tool_server(composition, capsule_id, request, cancellation=None, on_stream_event=None, *, persist_policy=True):
    """Make the job's server from the same step composition used for ordinary AR execution."""
    from .chat_native_turn import first_page
    from .chat_tool_server import ChatToolServer
    runner = composition.runner
    try:
        defs, bindings, _, limit = first_page(runner, request, cancellation, persist_policy=persist_policy)
    except (OSError, ValueError) as error:
        raise OwnToolsError("cli_sandbox_unavailable", "AR could not prepare the step's tool catalog") from error
    servers = []
    def make(socket, copy, deadline):
        server = ChatToolServer(socket, capsule_id=capsule_id, request_id=request.request_id,
            executor=composition.executor, routing_binding=runner.routing_binding, workload=runner.workload,
            page=(defs, bindings), catalog=runner.catalog, max_calls=limit,
            cancellation=cancellation, ends_at=deadline, on_stream_event=on_stream_event)
        servers.append(server)
        return server
    make.servers = servers
    return make


_GROK_RESPONSE_BEFORE_LIST_TTL_SECONDS = 1800.0
_TOOL_FALLBACK_CACHE_MAX = 32
_tool_fallback_cache: dict[tuple[str, str], float] = {}
_tool_fallback_cache_lock = threading.Lock()


def clear_tool_fallback_cache():
    with _tool_fallback_cache_lock:
        _tool_fallback_cache.clear()


def _access_tool_fallback(key, cancellation, *, store=False):
    with _tool_fallback_cache_lock:
        now = time.monotonic()
        for entry, deadline in list(_tool_fallback_cache.items()):
            if deadline <= now:
                del _tool_fallback_cache[entry]
        if cancellation is not None and cancellation.is_set():
            return False
        if store:
            if key not in _tool_fallback_cache and len(_tool_fallback_cache) >= _TOOL_FALLBACK_CACHE_MAX:
                del _tool_fallback_cache[min(_tool_fallback_cache, key=_tool_fallback_cache.get)]
            _tool_fallback_cache[key] = now + _GROK_RESPONSE_BEFORE_LIST_TTL_SECONDS
        return key in _tool_fallback_cache


def run_step_with_toolset(cli, composition, capsule_id, request, mode, run, cancellation, on_stream_event, *, private_copy=False):
    """Only retry a missing native boundary before any AR call and while the step is still live."""
    if composition.runner.provider_preflight:
        composition.runner.provider_preflight(1)
    adapter = getattr(cli, "adapter", None)
    provider = getattr(adapter, "provider_name", None)
    key = None
    if (mode == "both" and provider == "grok" and not getattr(cli, "own_tools_only", False)
            and not getattr(adapter, "own_tools_only", False)):
        key = (provider, str(getattr(adapter, "executable", "") or ""))
        if (cancellation is None or not cancellation.is_set()) and _access_tool_fallback(key, cancellation):
            _say(_route_log(cli), "cli_job.tool_fallback",
                 "The sandboxed CLI step used the cached brain-mode fallback after an earlier response_before_list refusal.",
                 provider=provider, fallback="ar", check="response_before_list", cached=True, elapsed_ms=0)
            tool_status(cli, "ar", "Using Agent Rocko's own tools directly after an earlier Grok response_before_list fallback.")
            return None, "ar"
    make = None
    try:
        if mode == "both":
            make = step_tool_server(composition, capsule_id, request, cancellation, on_stream_event,
                                    persist_policy=not private_copy)
        return run(make), mode
    except OwnToolsError as error:
        if (error.code != "cli_sandbox_unavailable" or cancellation is not None and cancellation.is_set()
                or getattr(cli, "own_tools_only", False)
                or any(server.counts["calls"] for server in getattr(make, "servers", ()))):
            raise
        fallback = "ar" if mode == "both" else "none"
        cause = error.__cause__
        details = {"provider": getattr(getattr(cli, "adapter", None), "provider_name", None),
                   "fallback": fallback, "reason": str(error)[:240]}
        for field in ("check", "stage", "elapsed_ms", "returncode"):
            if hasattr(cause, field):
                details[field] = getattr(cause, field)
        _say(_route_log(cli), "cli_job.tool_fallback",
             "The sandboxed CLI step fell back before running any AR tool call.",
             **details)
        tool_status(cli, fallback, str(error))
        if (key is not None and getattr(cause, "check", None) == "response_before_list"
                and (cancellation is None or not cancellation.is_set())):
            _access_tool_fallback(key, cancellation, store=True)
        return None, fallback


def run_read_only_step(fabric, cli, capsule, request, server_factory, cancellation, *, read_workspace=False, public_web=False, reviewer=False):
    """Use the assigned workspace view only when the role can read it."""
    from .chat_native_turn import _drop_if_settled, _look_at_earlier_turns, TURN_PREFIX
    from .cli_job_runner import run_cli_job
    area = _area(cli, "read-only-step", capsule.capsule_id)
    root = area / (TURN_PREFIX + uuid.uuid4().hex[:14])
    holder = _area_lock(area)
    with holder.lock:
        _look_at_earlier_turns(area, cli, root)
        private = root / "view"
        folder, hidden, extra = private, (), ()
        if read_workspace:
            from .chat_native_turn import checked_view
            view = checked_view(fabric, capsule.capsule_id, cli, root, "both" if server_factory else "own")
            if isinstance(view, str):
                raise OwnToolsError("cli_sandbox_unavailable", "The assigned read-only view is unavailable: " + view)
            folder, hidden, extra = view.folder, view.hidden, view.extra
        else:
            private.mkdir(parents=True)
        try:
            prompt = "\n\n".join(f"{message.role}:\n{message.content}" for message in request.messages)
            started = time.time_ns()
            outcome = _run_job(cli, lambda adapter, cancel: run_cli_job(
                adapter, copy=folder, prompt=prompt, job_root=root, settings=_job_settings(cli, public_web=public_web),
                cancellation=cancel, view_only=True, chat_tools=server_factory, hidden_files=hidden,
                extra_read_only=extra), cancellation, owner=capsule.capsule_id, purpose="read-only step")
            if not outcome.ok:
                raise _failed(outcome, "read-only step")
            content = outcome.session_text
            if reviewer:
                extracted = _trailing_review_json(content)
                if extracted is not None:
                    content = extracted
            return _result(cli, request, content, started, outcome, len(outcome.steps))
        finally:
            if folder == private:
                private.rmdir()
            _drop_if_settled(root)


def _handoff_file(last: dict | None) -> dict[str, bytes]:
    if last is None:
        return {}
    note = (last.get("handoff") or "").strip() or "(the previous session gave no handoff note)"
    labels = "\n".join("- " + label for label in last.get("step_labels", [])[-20:])
    text = (f"Previous session: {last.get('provider')}, "
            f"{'finished' if last.get('ok') else 'stopped: ' + _reason_word(last)}.\n\n"
            f"Its handoff note:\n{note}\n\nIts last steps:\n{labels or '- none recorded'}\n")
    return {"ar-handoff.txt": text.encode("utf-8")}


def _job_usage(context) -> ModelUsage | None:
    """The job's token counts for the workflow's usage row, prompt counted the way brain mode counts it."""
    from .cli_job_runner import prompt_tokens
    reported = (context or {}).get("usage") or {}
    if type(reported.get("input_tokens")) is not int or type(reported.get("output_tokens")) is not int:
        return None
    prompt = prompt_tokens(reported)
    return ModelUsage(prompt, reported["output_tokens"], prompt + reported["output_tokens"])


def _result(executor, request, content: str, started_ns: int, outcome, events: int) -> ModelExecutionResult:
    route = executor.route
    completed_ns = max(time.time_ns(), started_ns)
    usage = _job_usage(outcome.context)
    model = (outcome.context or {}).get("model")
    # Source295: the usage row (model.usage.observed) needs the cached part of the prompt. Claude reports cache reads,
    # Codex its cached input; a CLI that reports no cache count gets 0 (stated in the build letter).
    reported = (outcome.context or {}).get("usage") or {}
    cached = next((reported[key] for key in ("cache_read_input_tokens", "cached_input_tokens")
                   if type(reported.get(key)) is int), 0)
    if usage is None or not 0 <= cached <= usage.prompt_tokens:
        cached = None
    return ModelExecutionResult(
        request_id=request.request_id, provider_id=route.provider_id, endpoint_origin=route.endpoint_origin,
        requested_model=route.model, observed_model=model if isinstance(model, str) and model else None,
        privacy=route.privacy, content=content, finish_reason="stop", usage=usage, started_at_ns=started_ns,
        completed_at_ns=completed_ns, latency_ms=(completed_ns - started_ns) / 1e6, time_to_first_token_ms=None,
        stream_event_count=events, response_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        cached_prompt_tokens=cached)


def _fresh(area: Path, kind: str, number: int) -> Path:
    """A folder name no earlier attempt used, even one that crashed before AR saved its record."""
    return area / f"{kind}-{number}-{uuid.uuid4().hex[:8]}"


def _run_job(cli, job, cancellation, *, owner=None, purpose="CLI job", on_wait=None):
    """The job on this route's login, under the route's capacity line and slot, the same as a call. A job that can't
    be contained or prepared is a typed failure, so the route's retry-or-backup rule applies."""
    from .cli_job_sandbox import SandboxUnavailable
    try:
        from .gateway_cli_routes import _CliExecutor
        if isinstance(cli, _CliExecutor) and "run_job" not in getattr(cli, "__dict__", ()):
            return cli.run_job(job, cancellation=cancellation, owner=owner, purpose=purpose, on_wait=on_wait)
        return cli.run_job(job, cancellation=cancellation)
    except SandboxUnavailable as error:
        typed, cause = OwnToolsError("cli_sandbox_unavailable", str(error)[:500]), error
    except OSError as error:
        # The runner reports verified launch and containment failures as SandboxUnavailable.
        # A storage or other job I/O failure keeps its reason even before the CLI starts.
        typed, cause = OwnToolsError("cli_job_failed", "The CLI job could not run: " + str(error)[:400]), error
    typed.job_ran = getattr(cause, "job_ran", False)  # Source318a: had the CLI been started (run_cli_job)?
    raise typed from cause


HOST_FAILED = "cli_job_host_failed"
_HOST_ERRNOS = frozenset(getattr(errno, name) for name in (
    "ENOSPC", "EDQUOT", "EROFS", "EIO", "EMFILE", "ENFILE", "ENOMEM") if hasattr(errno, name))


def _host_fault(error) -> bool:
    """Source327a (item 9): whether a job fault is proven to be this machine's own: the error, or one it was raised
    from, is the system's own with an error number that names the machine (disk full or over quota, a read-only or
    failing filesystem, no file handles or memory left). No route can change that. Anything else is not proven.
    (Review F2) Asked only where the failing thing is shared by every route: the job's copy and the capture."""
    seen = 0
    while error is not None and seen < 8:
        if isinstance(error, OSError) and error.errno in _HOST_ERRNOS:
            return True
        error, seen = error.__cause__ or error.__context__, seen + 1
    return False


def _prepare(step):
    """Making or continuing a copy: a failure is typed the same way."""
    from .cli_job_runner import ProjectChangedSinceFirstJob
    from .cli_job_sandbox import SandboxUnavailable
    from .model_provider import ModelExecutionCancelled
    try:
        return step()
    except ModelExecutionCancelled:
        raise  # Source319a (review 2): a cancelled step is cancelled, not a failed copy that another route retries.
    except SandboxUnavailable as error:
        raise OwnToolsError("cli_sandbox_unavailable", str(error)[:500]) from error
    except ProjectChangedSinceFirstJob as error:
        raise OwnToolsError("cli_job_project_changed", str(error)[:500]) from error
    except (RuntimeError, OSError, ValueError) as error:
        raise OwnToolsError(HOST_FAILED if _host_fault(error) else "cli_job_copy_failed",
                            "AR could not prepare the job's copy: " + str(error)[:400]) from error


def _window_of(outcome) -> dict:
    """Source320a: for the run's row, the window for new ground that applied to the job and its basis, and, for a
    stop the watch worded itself, those words."""
    watch = outcome.watch
    said = watch.get("stop_said")
    unread = watch.get("unread_samples")
    from .cli_job_watch import failure_fields
    return {"window_s": watch.get("window_s"), "window_basis": watch.get("window_basis"),
            **failure_fields(watch.get("failure")),  # failfact1: why a model connection failed, if it did.
            **({"stop_said": said[:200]} if isinstance(said, str) and said else {}),
            # Source327a (item 3): how many of the watch's samples could not read a process of the job.
            **({"readings_incomplete": unread} if type(unread) is int and unread > 0 else {})}


def _stop_word(outcome) -> str | None:
    """The watch's reason for a stop, or (Source317a) why a cancelled job was cancelled."""
    return outcome.stopped_by or getattr(outcome, "cancel_reason", None)


def _failed(outcome, role: str) -> OwnToolsError:
    error = OwnToolsError(outcome.code or "cli_job_failed",
                          f"The {role}'s own-tools job on {outcome.provider} ended without a result"
                          + (f" ({_stop_word(outcome)})" if _stop_word(outcome) else "")
                          + (f": {outcome.message}" if outcome.message else ""))
    if outcome.stopped_by:
        error.watch_reason = outcome.stopped_by
    failure = (getattr(outcome, "watch", None) or {}).get("failure")
    if failure:
        error.failure_facts = failure  # failfact1: for the rows that follow (a backup's).
    facts = exit_facts(getattr(outcome, "returncode", None))
    if facts:
        # Source338a (B7): how the CLI's process ended, for the attempt's failed record (its own key there). Not
        # process_returncode: provider_failure, which recovery reads, stays exactly as it was.
        error.process_exit = facts
    return error


# Source338a (B7): the job's process is the sandbox's (bwrap). It reports a child ended by signal N as 128 + N, and
# is itself ended by signal N as -N (Python's Popen). Only the signals a stop or a kill sends are read as such.
_SIGNALS_READ = {1: "SIGHUP", 2: "SIGINT", 6: "SIGABRT", 9: "SIGKILL", 15: "SIGTERM"}


def exit_facts(returncode) -> dict:
    """Source338a (B7): a job's exit code and, when the code says a signal ended it, that signal and how it was read.
    Typed fields only. {} when there is no exit code."""
    if type(returncode) is not int:
        return {}
    if returncode < 0 and -returncode in _SIGNALS_READ:
        return {"returncode": returncode, "signal": -returncode, "signal_from": "process_signal"}
    if returncode > 128 and returncode - 128 in _SIGNALS_READ:
        return {"returncode": returncode, "signal": returncode - 128, "signal_from": "sandbox_exit_code"}
    return {"returncode": returncode}


_RUN_ROW_FIELDS = ("run", "provider", "role", "tools", "source", "attempt", "ok", "code", "stopped_by", "returncode",
                   "signal", "signal_from", "seconds", "copy_seconds", "patch_files", "patch_bytes", "ignored_files",
                   "patch_refused", "no_job_ran", "private_folder_left", "login", "window_s", "window_basis",
                   "closed_by_recovery",
                   # Source339a (d): seconds before the job (start row) and the copy's parts (end row).
                   "step_to_job_s", "assignment_s", "saved_outputs_s", "candidate_s", "write_candidate_s",
                   "check_candidate_s", "copy_clone_s", "copy_list_s", "copy_carry_s", "copy_commit_s",
                   "copy_ignored_s",
                   # sw24's lay (the auditor's word after proof F): its time and how many project paths it changed.
                   "copy_lay_s", "copy_laid",
                   # copycache1: how the copy's clone was made (cli_job_copy_cache.COPY_CACHE_TOKENS), a fixed token.
                   "copy_cache",
                   # rowfix1: whether the job had AR's tools (gpufix1's "ar_tools"), on the start and the end row.
                   "ar_tools")

# Source339a (d): what the step attempt around a job knows of its own time (orchestrator_fabric sets it for each
# attempt): "started" (time.monotonic() at the attempt's start) and, for a reviewer, "assignment_s" and
# "saved_outputs_s". Read only by _times_before_job. Monotonic clock values only.
STEP_TIMES: contextvars.ContextVar = contextvars.ContextVar("ar_cli_job_step_times", default=None)
# imgstart1: the workflow of the step attempt this thread runs, set only by orchestrator_fabric's step wrapper (the
# same block as STEP_TIMES; never from a model's input). Every mediated tool call of a step runs on the step's own
# thread (no hop from the wrapper to the service handler starts a thread), so the workspace image tool reads it to
# give its ComfyUI start the workflow that owns it, as a CLI job's tools are given theirs.
STEP_WORKFLOW: contextvars.ContextVar = contextvars.ContextVar("ar_step_workflow", default=None)


def _times_before_job(**own) -> dict:
    """The seconds before a run's job, for its start row: the step attempt's start to now, the step's own timed
    parts, and `own` (this step's parts here). Numbers only, rounded; never raises, never reads a file."""
    try:
        times = STEP_TIMES.get()
        found = {key: value for key, value in (times or {}).items()
                 if key in ("assignment_s", "saved_outputs_s") and type(value) in (int, float)}
        if isinstance(times, dict) and type(times.get("started")) in (int, float):
            found["step_to_job_s"] = time.monotonic() - times["started"]
        found.update({key: value for key, value in own.items() if type(value) in (int, float)})
        return {key: round(value, 3) for key, value in found.items() if value >= 0}
    except Exception:
        return {}


def _copy_parts_of(outcome) -> dict:
    """The copy's parts from a job's outcome, for its end row (an older or stand-in outcome has none)."""
    from .cli_job_copy_cache import COPY_CACHE_TOKENS
    parts = getattr(outcome, "copy_parts", None)
    return {"copy_" + key: value
            for key, value in (parts.items() if isinstance(parts, dict) else ())
            if type(value) in (int, float) or (key == "cache" and value in COPY_CACHE_TOKENS)}


def _closed_row(run: dict) -> None:
    """Source339a (a): the end row of a run that recovery closed because its AR process ended under it. Before, such
    a run kept its start row and never got an end row. (A run closed at its own step's start because only its end
    could not be written already has its end row: _end_run writes it before the record.) Written before the record
    and marked closed_by_recovery (F1). Written in an empty context, so it carries this run's own IDs only (its
    workflow, step and request): a step that recovers an earlier run at its own start never lends that run its own
    attempt, lease or operation."""
    contextvars.Context().run(_run_row, "cli_job.run.ended", "An own-tools CLI job that AR's process left without "
                              "an end was closed", run, "failed")


def _run_row(event_type: str, message: str, run: dict, outcome: str, passes_on: dict | None = None) -> dict | None:
    """Source338a (B7): a run's start or end in AR's operation log, tied to its step (workflow, step, request; a
    step attempt's own IDs come from its task_ids block). Typed fields from the run's record only: never its handoff,
    step labels or file names, which are the CLI's own text and stay in the job's records. Not durable: no caller
    waits on a disk sync for it. It can't fail a job. STEP1-G (G-1): the row as written (event type, outcome, details)
    when the log's write returned, so the error the job raises can carry its mark (failure_mark); else None."""
    try:
        from .model_call_watch import record_step
        details = {key: run[key] for key in _RUN_ROW_FIELDS
                   if key in run and (run[key] is None or isinstance(run[key], (bool, int, float))
                                      or (isinstance(run[key], str) and len(run[key]) <= 128))}
        details["job_root"] = Path(str(run.get("job_root") or "")).name[:128]
        if outcome == "failed" and _ended_by_person_or_ar(run):
            outcome = "cancelled"  # STEP1-C (C3): no failure; stopped_by stays on the row as a plain detail.
        if outcome == "failed":
            details.update(_run_failure(run))
            details.update(_passes_on(passes_on, event_type, outcome, details))
        ids = {"request_id": run.get("request_id"), "workflow_id": run.get("workflow"),
               "workload_id": run.get("operation")}
        if record_step(event_type, message, None, details, outcome, component="harness.cli-job", durable=False,
                       correlation={key: value for key, value in ids.items() if isinstance(value, str) and value}):
            return {"event_type": event_type, "outcome": outcome, "details": details}
    except Exception:
        pass
    return None


def _ended_by_person_or_ar(run: dict) -> bool:
    """STEP1-C (C3): the run was ended by the person, a caller's cancel or AR's own shutdown: the one shared rule,
    model_cancellation.ended_by_person_or_ar (STEP1-D, D6), on the run's stopped_by."""
    from .model_cancellation import ended_by_person_or_ar
    return ended_by_person_or_ar(run.get("stopped_by"))


def _run_failure(run: dict) -> dict:
    """Slice 5 (a): a failed run's `failure` block (log_failure.failure_fields): its code; who ended the CLI's process
    (the watch's stop, a cancel's reason, or "not_by_ar" when the process ended without AR) and which limit when AR's
    watch did (cli_job_watch.STOP_LIMITS); its exit code and signal; and, when the model connection failed, the
    connection's kind (cli_job_watch's closed set), HTTP status and attempts. A connection kind of "other" names no
    kind: the CLI's own label then says it, else the code. Typed values only. Never raises."""
    try:
        from .cli_job_watch import STOP_LIMITS
        from .log_failure import FAILURE_KIND_KINDS, code_kind, failure_fields
        stopped_by = run.get("stopped_by") if isinstance(run.get("stopped_by"), str) else None
        returncode = run.get("returncode") if type(run.get("returncode")) is int else None
        signal = run.get("signal") if type(run.get("signal")) is int else None
        if signal is None and returncode is not None:  # Review round (7): -N, or 128+N as the sandbox reports it.
            signal = -returncode if returncode < 0 else returncode - 128 if 128 < returncode <= 192 else None
        if stopped_by is None and returncode is not None:
            # Review round (7): "not_by_ar" only for a process that ended by itself with a plain exit code; one a
            # signal ended with no stop of AR's recorded is "not_recorded" (nobody recorded who sent it).
            stopped_by = "not_recorded" if signal is not None else "not_by_ar"
        label = run.get("retry_label") if isinstance(run.get("retry_label"), str) else None
        kind = FAILURE_KIND_KINDS.get(run.get("failure_kind")) or code_kind(label)
        return failure_fields(kind=kind, code=run.get("code") if isinstance(run.get("code"), str) else None,
                              words="An own-tools CLI job ended", returncode=returncode,
                              signal=signal,
                              stopped_by=stopped_by, limit=STOP_LIMITS.get(stopped_by),
                              http_status=run.get("http_status") if type(run.get("http_status")) is int else None,
                              attempts=run.get("attempts") if type(run.get("attempts")) is int else None)
    except Exception:
        return {}


def _review_refused_row(run: dict, error, attempt: int, changed: int, not_named) -> None:
    """Source344a: a review's judgment refused by run_reviewer's check, in AR's operation log at that point: the
    stop code it leads to, which check refused it (typed; None for an error none of them raised), the count of
    changed files and of those not named (files_not_named only), the attempt, the run and its provider, with the
    job's and the task's IDs as the run's own rows carry them. Never the judgment's text, a file name or a path.
    Not durable, and it can't fail, delay or change the refusal it describes."""
    try:
        from . import log_detail
        from .model_call_watch import record_step
        rule = getattr(error, "rule", None)
        rule = rule if rule in JUDGMENT_RULES else None
        details = {"code": "review_contract_invalid", "rule": rule, "attempt": attempt,
                   "changed_files": changed, "not_named": not_named if rule == "files_not_named" else None,
                   "run": run.get("run") if type(run.get("run")) is int else None}
        job_root = run.get("job_root")
        log_detail._texts(details, {  # Each kept whole by the log's name rule, or withheld and named.
            "provider": (run.get("provider"), log_detail.safe_name),
            "job_root": (Path(job_root).name if isinstance(job_root, str) else job_root, log_detail.safe_name)})
        ids = {"request_id": run.get("request_id"), "workflow_id": run.get("workflow"),
               "workload_id": run.get("operation")}
        record_step("cli_job.review.refused", "A review's judgment was refused by AR's check", None, details,
                    "refused", component="harness.cli-job", durable=False,
                    correlation={key: value for key, value in ids.items() if isinstance(value, str) and value})
    except Exception:
        pass


def _not_started(area: Path, role: str, provider: str, workload_id: str, error) -> None:
    """Source318a: a step that stopped with no run of its own in the record (no copy, no sandbox, a changed project;
    or a review nobody could read) gets a row too, so the lead's result text can name it. `not_started` rows are
    never the run a next try continues from."""
    if getattr(error, "recorded", False):
        return
    held = _area_lock(area)  # wave8: the read, the new row and the write as one, so no row of another is lost.
    try:
        with held.lock:
            state = _read_state(area)
            now = time.time_ns()
            state["runs"].append({"run": _next_run_number(state), "provider": provider, "tools": "own", "role": role,
                                  "ok": False, "code": error.code, "stopped_by": None, "patch": None,
                                  "not_started": True, "no_job_ran": not getattr(error, "ran", False),
                                  "ended": True, "started_at_ns": now, "ended_at_ns": now, "operation": workload_id})
            said = getattr(error, "stop_said", None)
            if isinstance(said, str) and said:  # Source339a (b): e.g. the task's permission, in its own words.
                state["runs"][-1]["stop_said"] = said[:200]
            _write_state(area, state)
    except (ValueError, OSError) as noted:
        note_failure("cli_job.not_started_write_failed",
                     "The not-started row could not be written into the job record; the stopped step is missing from "
                     "the job report.",
                     component="cli_job_fabric", error=noted, code="not_started_unrecorded",
                     correlation={"workload_id": workload_id})
        pass  # The step's own failure is what matters; the record is for the result text.


# Source339a (b): a job's work goes into the project only while the step may still write there. Before the job's
# copy is made, and again just before its changes are taken, the Stop is read and the step's grant is read again the
# way the step read it at its start (orchestrator_fabric: assignment_context). Before, a grant revoked or expired
# after the step began, or a Stop that came after the CLI had exited, still let the capture write. (First drafted by
# the side coder, job5-grantfix; reworked here.)
GRANT_GONE = "cli_job_grant_gone"
_GRANT_WORDS = {
    "revoked": "the task's permission to change the project was revoked",
    "expired": "the task's permission to change the project has expired",
    "refused": "the task's permission was refused when AR read it again",
    "not_assigned": "the task's permission no longer covers this copy of the project",
    "not_active": "the task's permission no longer covers this copy of the project",
}


_UNCONFIRMED_WORDS = "AR could not confirm the task's permission"
# Auditor N1: a re-read that raises is tried this many times, about this far apart, before the grant counts as
# unconfirmed, so one busy moment of the store AR reads it from does not cost a finished job's work. A Stop ends the
# wait at once. An answer (revoked, expired, refused, not this copy's, not active) is never read again.
GRANT_READS = 3
GRANT_READ_GAP_SECONDS = 0.5


def _stop_read(cancellation) -> str | None:
    """Source339a F2: the Stop's cause, or None when it is not set. Raises when the signal can't be read: for a
    write-back that is not "not stopped" (cancellation_cause answers None then, which its other callers keep).
    F5: a signal that gives a fresh answer (is_set_now: read now, or raise) is asked for it, so a Stop written a
    moment ago, or a journal that can't be read, is not missed at the door. A signal made of others is read through
    them, as cancellation_cause reads it."""
    if cancellation is None:
        return None
    inner = getattr(cancellation, "_signals", None)
    if isinstance(inner, tuple):
        for signal in inner:
            cause = _stop_read(signal)
            if cause:
                return cause
        return None
    fresh = getattr(cancellation, "is_set_now", None)
    if not (fresh() if callable(fresh) else cancellation.is_set()):
        return None
    from .model_cancellation import cancellation_cause
    return cancellation_cause(cancellation) or "cancelled"


def _stop_within(cancellation, seconds: float) -> str | None:
    """The Stop's cause if one comes within `seconds` (looked at every 50 ms), else None. Monotonic time only. Only
    ends a wait early, with the signal's ordinary answer (no fresh journal read every 50 ms); a signal that can't be
    read here waits the gap out (the Stop was read before the wait)."""
    from .model_cancellation import cancellation_cause
    ends = time.monotonic() + seconds
    while True:
        cause = cancellation_cause(cancellation)  # The ordinary paced answer: this only ends a wait early.
        left = ends - time.monotonic()
        if cause or left <= 0:
            return cause
        time.sleep(min(0.05, left))


def _write_back_refusal(fabric, *, capsule_id: str, workflow_context,
                        cancellation) -> tuple[str, str, str, int] | None:
    """(code, reason class, plain words, reads) when this step may no longer write into the project; None when it may.
    `reads` is how many times the grant was read (0: a Stop, or nothing to read it with). A re-read that raises for
    any reason other than a refusal is tried again (GRANT_READS); one that still can't confirm the grant refuses: an
    unconfirmed grant is never a pass. Never raises. The grant's contents and a refusal's own message are never
    returned."""
    reads = 0
    try:
        stop_reads = 0
        while True:  # F2: a Stop that can't be read is read again as a grant is, then refuses.
            stop_reads += 1
            try:
                cause = _stop_read(cancellation)
                break
            except Exception as error:
                if stop_reads >= GRANT_READS:
                    return (GRANT_GONE, "stop_unconfirmed_" + type(error).__name__[:64],
                            "AR could not read whether the workflow was stopped", stop_reads)
                time.sleep(GRANT_READ_GAP_SECONDS)
        if cause:
            return "cancelled", cause, "the workflow was stopped", reads
        authority = getattr(fabric, "task_workspace_authority", None)
        original = (workflow_context or {}).get("original_request")
        if authority is None or original is None:
            return GRANT_GONE, "unconfirmed_no_authority", _UNCONFIRMED_WORDS, reads
        from .mediated_tool_contracts import MediatedToolPermissionDenied
        while True:
            reads += 1
            try:
                current = authority.assignment_context(capsule_id, original)
                break
            except MediatedToolPermissionDenied:
                # A Full auto or new-project permission that was revoked or ran out is refused by its own reader.
                return GRANT_GONE, "refused", _GRANT_WORDS["refused"], reads
            except Exception as error:
                if reads >= GRANT_READS:
                    return GRANT_GONE, "unconfirmed_" + type(error).__name__[:64], _UNCONFIRMED_WORDS, reads
                cause = _stop_within(cancellation, GRANT_READ_GAP_SECONDS)
                if cause:
                    return "cancelled", cause, "the workflow was stopped", reads
        state = current.get("state") if isinstance(current, dict) else None
        if state == "active":
            return None
        reason = state if state in ("revoked", "expired") else "not_assigned" if current is None else "not_active"
        return GRANT_GONE, reason, _GRANT_WORDS[reason], reads
    except Exception as error:
        return GRANT_GONE, "unconfirmed_" + type(error).__name__[:64], _UNCONFIRMED_WORDS, reads


_REFUSED_MESSAGES = {  # Auditor N2: what happened, by stage.
    "before_start": "An own-tools job was not started",
    "before_capture": "An own-tools job's work was not taken into the project",
}


def _refused_row(stage: str, refusal: tuple[str, str, str, int], *, workflow_id, workload_id,
                 run_number=None) -> dict | None:
    """One row per refusal in AR's operation log, tied to the step (its workflow, operation, attempt, request and
    lease also come from the step's task_ids blocks). Typed fields only: never the grant's contents or a refusal's own
    message. It can't fail the step. STEP1-G review H9: the row as written (event type, outcome, details) when the
    log's write returned, so the job's end row passes it on; else None."""
    try:
        from .model_call_watch import record_step
        code, reason, _, reads = refusal
        ids = {"workflow_id": workflow_id, "workload_id": workload_id}
        details = {"stage": stage, "code": code, "reason": reason, "reads": reads,
                   **({"run": run_number} if type(run_number) is int else {})}
        if record_step("cli_job.write_back_refused", _REFUSED_MESSAGES[stage], None, details,
                       "refused", component="harness.cli-job", durable=True,
                       correlation={key: value for key, value in ids.items() if isinstance(value, str) and value}):
            return {"event_type": "cli_job.write_back_refused", "outcome": "refused", "details": details}
    except Exception:
        pass
    return None


def _passes_on(inner: dict | None, event_type: str, outcome: str, details: dict) -> dict:
    """STEP1-G review H9: passed_on_fields of `inner`, a row of the same end that was written and counts with the code
    this row would count with (the refusal before capture, then the job's end); else {} and this row counts. Never
    raises."""
    try:
        from .log_failure import failure_of, passed_on_fields
        held = failure_of(inner) if inner is not None else None
        own = failure_of({"event_type": event_type, "outcome": outcome, "details": details})
        if held is not None and own is not None and held.get("code") == own.get("code"):
            return passed_on_fields(held["code"], held["kind"])
    except Exception:
        pass
    return {}


def run_worker(fabric, *, executor, capsule_id: str, spec, request, prompt: str, workspace_task, workflow_context,
               cancellation=None, on_stream_event=None, job_context=None, server_factory=None) -> ModelExecutionResult:
    """Run the editing worker in its private copy, then capture under its workspace grant."""
    cli = cli_route_executor(executor)
    area = _area(cli, workspace_task["options"]["experiment_id"], "workload-" + spec["workload_id"])
    workflow_id = (workflow_context or {}).get("workflow_id")
    nothing_changed = ()
    while True:
        try:
            result = _worker_job(fabric, cli=cli, area=area, capsule_id=capsule_id, spec=spec, request=request,
                                 prompt=prompt, workspace_task=workspace_task, workflow_context=workflow_context,
                                 cancellation=cancellation, on_stream_event=on_stream_event, job_context=job_context,
                                 nothing_changed=nothing_changed, server_factory=server_factory)
        except OwnToolsError as error:
            _not_started(area, "worker", cli.adapter.provider_name, spec["workload_id"], error)
            raise
        # imgfix2 (C3): a fix round whose run changed nothing never goes to the same review on the identical
        # candidate: one more run, told so; a second empty run ends the step (NO_CHANGE, blocked, in plain words).
        # A round that changes something goes on as before; this is no round cap.
        given = _fix_round_empty(area, workflow_id)
        if not given:
            return result
        if nothing_changed:
            _say(_route_log(cli), "cli_job.no_change", "A fix round's worker changed nothing twice; the step ends "
                 "blocked", workflow=workflow_id if isinstance(workflow_id, str) else None,
                 workload=spec.get("workload_id"))
            raise OwnToolsError(NO_CHANGE, "In a fix round the worker's last two runs changed nothing while "
                                + _given_said(given) + " stood open, so the step ended without another review.")
        nothing_changed = tuple(given)


NO_CHANGE = "worker_no_change"  # imgfix2 (C3): provider_failure_receipts, model_failure_steps, the workflow's block.


def _fix_round_empty(area: Path, workflow_id) -> tuple:
    """imgfix2 (C3): the kinds of open findings this step's newest run was given, when it is a finished run of a
    fix round that changed nothing (its patch empty); else (). Fix round (6): a fix round is a run whose row says it
    was given open findings (review, failed test or clash: "given"), nothing else."""
    if not isinstance(workflow_id, str):
        return ()
    try:
        runs = [row for row in _read_state(area)["runs"] if isinstance(row, dict) and row.get("role") == "worker"
                and row.get("workflow") == workflow_id and row.get("ended") is not False]
    except (OSError, ValueError) as noted:
        note_failure("cli_job.fix_round_record_unreadable",
                     "A step's job record could not be read to check whether a fix round changed nothing; the check "
                     "was skipped.",
                     component="cli_job_fabric", error=noted, code="job_record_unreadable",
                     correlation={"workflow_id": workflow_id})
        return ()
    if not runs or runs[-1].get("ok") is not True or runs[-1].get("patch_files") != 0:
        return ()
    given = runs[-1].get("given")
    return tuple(kind for kind in given if kind in _GIVEN_WORDS) if isinstance(given, list) else ()


def _worker_job(fabric, *, cli, area, capsule_id: str, spec, request, prompt: str, workspace_task, workflow_context,
                cancellation=None, on_stream_event=None, job_context=None,
                nothing_changed=False, server_factory=None) -> ModelExecutionResult:
    from .cli_job_runner import PatchRefused, continue_copy, make_job_copy, read_job_copy_record, run_cli_job
    provider = cli.adapter.provider_name
    experiment_id = workspace_task["options"]["experiment_id"]
    # By workload, not agent: a backup on another agent finds the stopped job (auditor 183000 item 9).
    # Source318a: first, any run AR started and never ended (here or in another step's area) is recovered.
    log = _route_log(cli)
    state = _record_at_start(area, log, provider)
    _images_left_at_start(area, state, fabric, log)  # Line 4 (fix 2).
    workflow_id = (workflow_context or {}).get("workflow_id")
    workflow_id = workflow_id if isinstance(workflow_id, str) else None
    # Source339a (b): before the copy is made. A Stop: the step is cancelled, as a cancelled step is when its copy is
    # continued (continue_copy): no copy, no job. A grant gone: no copy, no job, and the step says why.
    refusal = _write_back_refusal(fabric, capsule_id=capsule_id, workflow_context=workflow_context,
                                  cancellation=cancellation)
    if refusal is not None:
        _refused_row("before_start", refusal, workflow_id=workflow_id, workload_id=spec.get("workload_id"))
        if refusal[0] == "cancelled":
            from .model_provider import ModelExecutionCancelled
            raise ModelExecutionCancelled()
        gone = OwnToolsError(refusal[0], "The own-tools job was not started: " + refusal[2] + ".")
        gone.stop_said = refusal[2]  # The job report's words for it: _not_started keeps them on its row.
        raise gone
    project, source = _project_source(fabric.workspace_experiments, experiment_id)
    # The run a next try continues from: the newest that ran and ended (not one still running in another process, and
    # not a step that stopped before any job ran).
    ended = [row for row in state["runs"] if row.get("ended") is not False and not row.get("not_started")]
    last = ended[-1] if ended else None
    # Source328a (item a): only a run of this same workflow. The record is kept per project copy and step name, so a
    # later workflow in the same copy with a step of the same name found the earlier workflow's stopped work there,
    # started from its patch or its kept copy, and was told it was "earlier work on this change". Now each run says
    # which workflow it is of, and a later workflow starts from the project as it is. (A run saved before this
    # build says no workflow and is read as before, when it is the newest.)
    # (Review R8) When the newest run is another workflow's, this workflow's own newest run behind it is the one
    # carried on from (A's job, then B's, then A's retry), with that run's own patch, copy and base; never
    # another workflow's. With none, the step below makes a fresh copy, as a first job does.
    if last is not None and "workflow" in last and last["workflow"] != workflow_id:
        last = next((row for row in reversed(ended) if "workflow" in row and row["workflow"] == workflow_id), None)
        kept = None if last is None else last.get("copy")
        state["copy"] = kept if isinstance(kept, str) and Path(kept).is_dir() else None
        state["base_tree"] = None if last is None else last.get("base_tree")
    number = _next_run_number(state)
    job_root = _fresh(area, "run", number)
    show = _Activity(on_stream_event, "worker", provider)
    show({"state": "preparing the copy"})
    earlier, refused = "carried", None
    # sw24 (the auditor's decisions A to D of 11-18): every copy's base holds the project as AR's copy holds it now
    # (the source, the person's repo when the project came from one, gives its history and the files outside the
    # project). Source327a (review F8): a run that had finished and whose changes AR had already taken into the
    # project (work_in_project) is finished: its patch is never applied again. The next round starts from a fresh
    # copy, which holds that work; the kept copy is never reused (git never runs as AR in a tree a job wrote, and its
    # changes AR did not take stay behind).
    lay = _project_lay(fabric.workspace_experiments, experiment_id)
    # sw24b (the auditor's points 1 to 3): a run counts as taken only when its whole capture is: it finished, or its
    # capture record is there, or a capture cut short is finished now. A cut capture that can't be finished takes
    # the patch route (decision D decides); when git refuses the patch there, the worker is told part of that work
    # is in the folder and is given the whole change.
    cut = last is not None and not last.get("ok") and last.get("work_in_project") is True and not (
        Path(last["records"]) / CAPTURE_RECORD).exists()
    finished = last is not None and (bool(last.get("ok")) or last.get("work_in_project") is True) and not cut
    if cut:
        finished = _finish_capture(fabric, last, experiment_id, capsule_id, workspace_task, log,
                                   workload=spec.get("workload_id"), workflow=workflow_id,
                                   original_request=(workflow_context or {}).get("original_request"))
        if last.get("finish_failed"):
            _write_state_locked(area, state)  # On that run at once, so no later try attempts the finish again.
    partly = cut and not finished
    # merge1b (fixes 1, 4): a run whose capture met a clash had its work taken (all but the clashed files), whether
    # the clash came at its own capture or at the finish of one cut short. The round starts from a fresh copy (the
    # "taken" route, never continue_copy), is told the clash, and gets the job's change to each file left as the
    # project has it (fix 2a).
    clash = last is not None and finished and (last.get("code") == CAPTURE_CLASH or bool(last.get("finish_clashes")))
    if last is not None and not finished and last.get("patch"):
        # Auditor 183000 item 9: a stopped job's work continues from a fresh copy plus its patch, never its tree;
        # sw24 (D): onto the project as it is now when git takes the patch there.
        try:
            copy = _prepare(lambda: continue_copy(project, _fresh(area, "copy", number), patch=Path(last["patch"]),
                                                  provider=provider, job_root=_fresh(area, "prepare", number),
                                                  expected_tree=state.get("base_tree"), cancellation=cancellation,
                                                  lay=lay, cache_root=_cache_root(cli)))
        except PatchRefused as error:
            # Source319a (the auditor's decision 2): git itself refused the kept patch. That is the same for every
            # route, so the step neither stops nor moves on: this try starts from a fresh copy, is told so, and the
            # old patch file stays where it is.
            refused = str(error)
            _say(log, "cli_job.patch_carried", "A stopped job's kept patch was not taken onto the project; this try "
                 "starts from the project as it is now", run=number, patch="refused",
                 base_moved=getattr(error, "base_moved", False) is True)
            copy = _prepare(lambda: make_job_copy(project, _fresh(area, "copy", number), lay=lay,
                                                    cache_root=_cache_root(cli)))
            earlier = "partly" if partly else "lost"
        else:
            _say(log, "cli_job.patch_carried", "A stopped job's kept patch was carried onto the project", run=number,
                 patch="applied", base_moved=read_job_copy_record(copy).get("base_moved") is True)
            if os.lstat(last["patch"]).st_size == 0:
                earlier = "none"
    else:
        # A first job, a stopped job that left no patch (a fresh copy, never a job-written tree: 203000 item 4), or a
        # round after a finished one, whose work the project already holds.
        copy = _prepare(lambda: make_job_copy(project, _fresh(area, "copy", number), lay=lay,
                                                    cache_root=_cache_root(cli)))
        earlier = "clash" if clash else "taken" if finished else "partly" if partly else "lost"
    _save_copy_start(copy, workspace_task)  # merge1: every copy is new (sw24); no job has run in it yet.
    state["base_tree"] = read_job_copy_record(copy).get("tree")
    state["copy"] = str(copy)
    base = read_job_copy_record(copy)["base"]
    options = workspace_task["options"]
    clashed, finding = {"marked": [], "not_written": []}, None
    if earlier == "clash":
        try:
            clashed = step_clashes(fabric, experiment_id, spec.get("workload_id"), workflow_id)
        except (ValueError, OSError) as noted:
            note_failure("cli_job.clash_record_read_failed",
                         "AR's record of which files clashed could not be read; the worker was told it could not be "
                         "read.",
                         component="cli_job_fabric", error=noted, code="clash_record_unreadable",
                         correlation={"workload_id": spec.get("workload_id")})
            clashed = None  # The words say AR's record could not be read (clash_detail).
        if last.get("finish_clashes"):
            # Fix 4: no repair finding comes for a clash met at the finish, so this round's own words carry it.
            finding = clash_detail(spec.get("workload_id"), clashed)
    files = {**_handoff_file(last), **_test_outputs(fabric, workflow_context, spec),
             **(_previous_patch(last) if earlier == "partly" else {}),
             **(_kept_change(last, (clashed or {}).get("not_written")) if earlier == "clash" else {})}
    # Step 4b: None, and the job has no AR tools. gpufix1 (A): the run row says which.
    job_settings = _job_settings(cli)
    tools, ar_tools = server_factory, "offered" if server_factory else "off"
    text = _worker_prompt(prompt, editable=options["editable_paths"],
                          deletable=options["editable_paths"] if workspace_task.get("open") else options.get("deletable_paths") or (),
                          open_task=bool(workspace_task.get("open")) and not options["editable_paths"],
                          max_writes=options.get("max_writes"), test=_test_command_text(workflow_context, spec),
                          base=base, last=last, files=files, earlier=earlier, lost=refused, finding=finding,
                          images=False, nothing_changed=nothing_changed)
    started_ns = time.time_ns()
    # Source318a: the run is in AR's record before its job starts. If AR's process ends under the job, the next start
    # finds this row with no end and recovers it (_recover_interrupted).
    run = {"run": number, "provider": provider, "tools": "own", "ar_tools": ar_tools, "role": "worker",
           "source": source, "copy": str(copy), "job_root": str(job_root), "records": str(job_root / "records"), "base": base,
           "ok": False, "code": None, "stopped_by": None, "patch": None, "operation": spec.get("workload_id"),
           "workflow": workflow_id, "base_tree": state.get("base_tree"),  # Source328a (item a).
           "given": _findings_given(workflow_context, spec.get("workload_id"), finding),  # imgfix2 fix round (6)
           **_call_of(request, cli), **({"patch_refused": True} if refused else {}),
           **_times_before_job()}  # Source339a (d)
    claim = _begin_run(area, state, run)
    watched = _tools_watched(tools, run)  # gpufix1 fix round (3): the end row says whether the server started.
    try:
        outcome = _run_job(cli, lambda adapter, cancel: run_cli_job(
            adapter, copy=copy, prompt=text, job_root=job_root, settings=job_settings, cancellation=cancel,
            on_state=show, tmp_files=files, **({} if watched is None else {"job_tools": watched})), cancellation, owner=capsule_id, purpose="worker", on_wait=show)
    except BaseException as error:
        run.update(_tools_end(run))
        _job_raised(area, state, run, claim, error, log)
        raise
    run.update({**_tools_end(run), "records": outcome.records, "ok": outcome.ok, "code": outcome.code,
                "stopped_by": _stop_word(outcome), **exit_facts(getattr(outcome, "returncode", None)),  # Source338a (B7)
                "handoff": outcome.final_text[-MAX_HANDOFF_CHARS:], "step_labels": [
                    str(row.get("label", ""))[:200] for row in outcome.steps[-20:] if isinstance(row, dict)],
                "seconds": outcome.watch.get("seconds"), "copy_seconds": outcome.copy_seconds,
                **_copy_parts_of(outcome),  # Source339a (d)
                "context": outcome.context, **_window_of(outcome)})
    _kept(run, outcome.diff)
    _image_at_end(run, fabric, log)  # Line 4 (fix 2b).
    if not outcome.ok:
        end_row = _end_run(area, state, run, claim, log)
        show({"state": "stopped", "note": _stop_word(outcome) or outcome.code}, "failed")
        error = _failed(outcome, "worker")
        error.recorded = True
        _counted(error, end_row)
        raise error
    refusal = None
    try:
        # 203000 item 1: a finished job whose changes AR can't read never reports "none taken".
        _diff_readable(outcome)
        # Source339a (b): just before the capture: a Stop that came after the CLI had exited, or a grant gone during
        # the job, and nothing is taken (handled below, outside this capture's own failures).
        refusal = _write_back_refusal(fabric, capsule_id=capsule_id, workflow_context=workflow_context,
                                      cancellation=cancellation)
        if refusal is None:
            try:
                # Source327a (review F9): said before the first file is taken (_work_in_project). A note that cannot
                # be written does not stop the capture.
                (Path(outcome.records) / CAPTURE_STARTED).write_text(
                    json.dumps({"started_at_ns": time.time_ns()}), encoding="utf-8")
            except OSError as error:
                _say(log, "cli_job.capture_note_not_written", "The note that a job's capture began could not be "
                     "written; the capture goes on.", run=str(job_root.name), error=type(error).__name__)
            captured = capture(fabric, experiment_id=experiment_id, principal_id="capsule/" + capsule_id, copy=copy,
                               records=Path(outcome.records), workspace_task=workspace_task,
                               workload=spec.get("workload_id"), workflow=workflow_id,
                               original_request=(workflow_context or {}).get("original_request"))
    except (ValueError, OSError) as error:
        # Source327a (item 9): a capture the machine itself failed has the host's code, and the step stops there.
        failed_code = HOST_FAILED if _host_fault(error) else "cli_job_capture_failed"
        run.update(ok=False, code=failed_code, capture_refusal=str(error))  # What was kept, or why nothing: _kept said it above.
        end_row = _end_run(area, state, run, claim, log)
        show({"state": "stopped", "note": "AR could not take what the job changed"}, "failed")
        # Source318a: when no patch was made, nothing of the job reaches the next try, and the stop says so.
        # merge1: a clash is never this failure (the merge writes or marks it).
        failed = OwnToolsError(failed_code, "The job finished, but AR could not take what it changed into the "
                               "project: "
                               + str(error) + ("" if run.get("patch") else
                                                     ". Nothing of its work is kept; the next try starts from the "
                                                     "project as it is now."))
        failed.recorded = True
        _counted(failed, end_row)
        raise failed from error
    if refusal is not None:
        # Source339a (b): the capture-failed path's shape: the patch _kept made stays, the run is closed, one row.
        # No capture note was written, so a later try reads the work as not in the project.
        code, reason, words, _ = refusal
        # A Stop reads as a Stop in the middle of a job does (its cause, in the stop words); a grant gone in its words.
        run.update(ok=False, code=code, **({"stopped_by": reason} if code == "cancelled" else {"stop_said": words}))
        refused_row = _refused_row("before_capture", refusal, workflow_id=workflow_id,
                                   workload_id=spec.get("workload_id"), run_number=number)
        # Its marker goes even if the end can't be written (_end_run). Review H9: the refusal's row holds the reason.
        end_row = _end_run(area, state, run, claim, log, passes_on=refused_row)
        show({"state": "stopped", "note": "not taken into the project: " + words}, "failed")
        refused = OwnToolsError(code, "The job finished, but its work was not taken into the project: " + words
                                + (". Its changes are kept as a patch." if run.get("patch") else
                                   ". It changed nothing, so nothing of it is kept."))
        refused.recorded = True
        _counted(refused, refused_row or end_row)  # The refusal's row counted it when written; else the end row.
        raise refused
    run["captured"] = captured
    clashed = _merge_row(log, captured, workflow_id=workflow_id, workload_id=spec.get("workload_id"))
    if clashed:
        # merge1: the files that merged are in; the step goes to repair. merge1b (fix 1): its work is in the project,
        # so its next round takes the "taken" route, never the patch (git would refuse it there).
        run.update(ok=False, code=CAPTURE_CLASH, work_in_project=True)
    # Source327a (review F4, F8): the job's work is in the project now. Its result stands whatever happens to AR's
    # own notes of it below. capture.json is written first: it is what tells a later start that this run's work
    # is already in the project (_work_in_project). Before, a write that failed here made a failed step of a job
    # whose work had been taken.
    try:
        (Path(outcome.records) / CAPTURE_RECORD).write_text(json.dumps(captured, indent=1), encoding="utf-8")
    except OSError as error:
        _say(log, "cli_job.capture_record_not_written", "A finished job's list of the files AR took could not be "
             "written; its result stands.", run=str(job_root.name), error=type(error).__name__)
    end_row = None
    try:
        end_row = _end_run(area, state, run, claim, log)
    except (ValueError, OSError) as error:
        # Its marker is gone (_end_run), so the row is closed at this step's next start (END_UNRECORDED).
        _say(log, "cli_job.end_not_recorded", "A finished job's end could not be written into AR's record; its "
             "result stands, and the row is closed at the step's next start.", run=str(job_root.name),
             error=type(error).__name__)
    if clashed:
        show({"state": "stopped", "note": f"{len(captured['included'])} files taken, {clashed} clashed with other "
              "work"}, "failed")
        error = OwnToolsError(CAPTURE_CLASH, f"The job finished; AR took {len(captured['included'])} files into the "
                              f"project, and {clashed} clashed with other work there, so the step goes to its repair "
                              "round with those files named.")
        error.recorded = True
        _counted(error, end_row)  # STEP1-G review H7: the failed end row counted the clash.
        raise error
    show({"state": "finished", "note": f"{len(captured['included'])} files taken"}, "completed")
    content = _worker_content(provider, outcome, captured)
    return _result(cli, request, content, started_ns, outcome, show.count)


def _worker_content(provider, outcome, captured) -> str:
    taken = ", ".join(f"{row['path']} ({row['change']})" for row in captured["included"]) or "none"
    lines = [f"Own-tools job on {provider} (tools: own). Files AR took into the project copy: {taken}."]
    merged = [row["path"] for row in captured["included"] if row.get("how") == "merged"]
    if merged:  # merge1: the step's own result names them; AR's rows only count them.
        lines.append("Of those, AR merged these with other work done in the project since this job's copy was made: "
                     + ", ".join(merged[:50]) + (f" and {len(merged) - 50} more." if len(merged) > 50 else "."))
    if captured["outside"]:
        outside = captured["outside"]
        lines.append(f"{OUTSIDE_SCOPE.capitalize()} ({len(outside)} in all, every one listed in "
                     f"{outcome.records}/capture.json): " + "; ".join(
            f"{row['path']} ({row['change']}): {row['reason']}" for row in outside[:50])
            + (f"; and {len(outside) - 50} more." if len(outside) > 50 else "."))
    lines += ["", "The job's own report and handoff note:", outcome.final_text[-MAX_HANDOFF_CHARS:].strip()
              or "(the job gave no final message)"]
    return "\n".join(lines)


# --- The reviewer ----------------------------------------------------------------------------------------------------

REVIEW_JUDGMENT = (
    "End your reply with exactly one JSON object, without fences, holding only your judgment:\n"
    '{"verdict":"approved","summary":"<what you checked and found>","blocking_findings":[],"suggested_tasks":[]}\n'
    'verdict is "approved" or "rejected". Approve only when there are no blocking findings; otherwise reject and '
    'list each blocker as {"workload_id":"<the worker id>","kind":"repairable","detail":"<the defect>"}. kind is one '
    "of repairable, harness, authorization, scope, stale_evidence. suggested_tasks is optional advice: at most 8 of "
    '{"title":"...","reason":"...","workload_ids":["<the worker id>"]}. AR adds the plan and evidence hashes itself.')


# Source295 (auditor 213500 item 2), Source301 (the auditor's ruling after trial run 3): what blocks, the one rule
# every reviewer gets; an own-tools reviewer also tries the change on edge inputs, since its 28 s approvals ran nothing.
REVIEW_BASIS = (
    "Judge the candidate against the task's stated acceptance in the assignment below. " + REVIEW_BLOCK_RULE + " "
    "Before judging, run the changed program or function on a few edge inputs of your own within its stated purpose, "
    "in /tmp (the project copy is read-only), and say in your summary what you ran and what it showed.")

SINCE_LAST_REVIEW_BYTES = 256 * 1024


def _since_last_review(previous: dict, copy: Path, changes) -> bytes:
    """Source295 (auditor 213500 item 3): the change from the copy the previous review read to this one, over the
    paths either candidate touched. Both copies were made by AR and bound read-only to their review jobs."""
    from .workspace_materialization import _file_patch
    old_copy = Path(previous["copy"])
    paths = sorted(set(previous.get("paths") or ()) | {item["path"] for item in changes})

    def read(folder, path):
        try:
            info = os.lstat(folder / path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{path} is not a plain file in a review copy")
        return (folder / path).read_bytes()
    pieces, total = [], 0
    for path in paths:
        before, after = read(old_copy, path), read(copy, path)
        if before == after:
            continue
        piece = _file_patch(path, before, after, "100644") or f"diff --git a/{path} b/{path}\n(binary change)\n"
        total += len(piece.encode("utf-8"))
        if total > SINCE_LAST_REVIEW_BYTES:
            pieces.append("(the rest of the change is not shown: over 256 KiB)\n")
            break
        pieces.append(piece)
    return "".join(pieces).encode("utf-8")


JUDGMENT_RULES = ("no_judgment", "unexpected_fields", "review_contract", "files_not_named")


class JudgmentRefused(ValueError):
    """Source344a: a review's judgment refused by one of the checks below, with which one as a typed word (one of
    JUDGMENT_RULES) for AR's log. A ValueError with the same text as before, so every caller reads it as before."""

    def __init__(self, rule: str, message: str) -> None:
        super().__init__(message)
        self.rule = rule


def _trailing_review_json(text: str) -> str | None:
    """Return the exact raw trailing JSON judgment object when a multi-turn CLI reviewer
    emitted tool-turn narration (e.g. Grok's accumulated pre-tool text) before its JSON."""
    if not isinstance(text, str) or not text:
        return None
    decoder = json.JSONDecoder()
    position = text.rfind("{")
    while position >= 0:
        try:
            value, end = decoder.raw_decode(text, position)
            if isinstance(value, dict) and "verdict" in value and not text[end:].strip().strip("`").strip():
                return text[position:end]
        except ValueError:
            pass
        position = text.rfind("{", 0, position)
    return None


def _last_json_object(text: str):
    decoder = json.JSONDecoder()
    position = text.rfind("{")
    while position >= 0:
        try:
            value, end = decoder.raw_decode(text, position)
            if isinstance(value, dict) and "verdict" in value and not text[end:].strip().strip("`").strip():
                return value
        except ValueError:
            pass
        position = text.rfind("{", 0, position)
    return None


SUMMARY_LIMIT_BYTES = 16384  # orchestration_review's summary limit.
AR_FILLED = ("plan_sha256", "evidence_sha256", "schema_version")


def fill_review(text: str, *, plan_sha256: str, evidence_sha256, worker_ids, note: str = "") -> str:
    """The CLI's judgment with AR's identities filled in, checked by the same strict parser as every review. A note
    (Source298: what AR observed of an own-tools review) goes after the reviewer's own summary, which is shortened
    when both would pass the summary limit."""
    from .orchestration_review import parse_workflow_review
    judgment = _last_json_object(text)
    if judgment is None:
        raise JudgmentRefused("no_judgment", "no JSON judgment object at the end of the reply")
    # Source299 (auditor, trial run 2-bis): a reviewer that copies the identity fields AR fills itself, as AR's own
    # review format shows them, has them dropped; AR's values are the ones used. Any other extra field is an error.
    extra = set(judgment) - {"verdict", "summary", "blocking_findings", "suggested_tasks", *AR_FILLED}
    if extra:
        raise JudgmentRefused("unexpected_fields", "unexpected fields in the judgment: " + ", ".join(sorted(extra))[:200])
    summary = judgment.get("summary")
    if note and isinstance(summary, str) and summary.strip():
        room = SUMMARY_LIMIT_BYTES - len(note.encode("utf-8")) - 2
        summary = summary.encode("utf-8")[:room].decode("utf-8", "ignore") + "\n\n" + note
    review = {"schema_version": 2, "plan_sha256": plan_sha256, "verdict": judgment.get("verdict"),
              "summary": summary, "evidence_sha256": list(evidence_sha256),
              "blocking_findings": judgment.get("blocking_findings", []),
              "suggested_tasks": judgment.get("suggested_tasks", [])}
    content = json.dumps(review, ensure_ascii=False, separators=(",", ":"))
    evidence, workers = list(evidence_sha256), list(worker_ids)  # A caller's bad argument stays its own error.
    try:
        parse_workflow_review(content, evidence, plan_sha256=plan_sha256, worker_ids=workers)
    except (TypeError, ValueError) as error:  # Source344a: the same text, typed for the log.
        raise JudgmentRefused("review_contract", str(error)) from error
    return content


def _candidate(fabric, experiment_id: str) -> tuple[bytes, list[dict]]:
    """The worker's candidate since its starting checkpoint: the patch (built in memory, nothing written) and the
    current bytes of each changed file. picfix1: a picture the worker made or changed (step 4b's rule: its name and
    its own bytes, within MAX_IMAGE_BYTES) is a change too, marked "image"; the text patch leaves it out."""
    from .workspace_materialization import MAX_PATCH_BYTES, _file_patch, _project_changes
    _, changes, _ = _project_changes(fabric.workspace_experiments, experiment_id, None, images=True)
    pieces, total = [], 0
    for item in changes:
        if item.get("image"):
            continue
        piece = _file_patch(item["path"], item["old"], item["new"], "100755" if item["executable"] else "100644")
        total += len(piece.encode("utf-8"))
        if total > MAX_PATCH_BYTES:
            raise ValueError("The candidate is too large for one patch file")
        pieces.append(piece)
    return "".join(pieces).encode("utf-8"), changes


def candidate_digest(changes) -> str:
    """picfix1: every change of a candidate, pictures included: each path with its new bytes' sha256 (None when the
    candidate deletes it). An own-tools approval holds only while this is unchanged."""
    rows = sorted([item["path"], None if item["new"] is None else hashlib.sha256(item["new"]).hexdigest()]
                  for item in changes)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode("utf-8")).hexdigest()


def _write_candidate(copy: Path, changes) -> None:
    """The candidate's files into a fresh copy AR just made (no job has run in it), never through a link."""
    from .cli_job_runner import safe_copy_target
    for item in changes:
        target = safe_copy_target(copy, item["path"])
        if item["new"] is None:
            if os.path.lexists(target) and not stat.S_ISDIR(os.lstat(target).st_mode):
                target.unlink()
            continue
        if os.path.lexists(target):
            if stat.S_ISDIR(os.lstat(target).st_mode):
                raise ValueError(f"{item['path']}: a folder in the copy is where the candidate has a file")
            target.unlink()
        target.write_bytes(item["new"])
        if item["executable"]:
            target.chmod(0o755)


def _check_candidate_copy(copy: Path, changes) -> None:
    """Source298: the review copy holds exactly the candidate's bytes at every changed path, and no file where the
    candidate deletes one, read through no link. AR's own record that the reviewer read this candidate."""
    for item in changes:
        current, info = Path(copy), None
        for part in Path(item["path"]).parts:
            current = current / part
            try:
                info = os.lstat(current)
            except (FileNotFoundError, NotADirectoryError):
                info = None
                break
            if stat.S_ISLNK(info.st_mode):
                raise ValueError(f"{item['path']}: a link is on the way in the review copy")
        if item["new"] is None:
            if info is not None:
                raise ValueError(f"{item['path']}: the review copy still has a file the candidate deletes")
        elif info is None or not stat.S_ISREG(info.st_mode) or current.read_bytes() != item["new"]:
            raise ValueError(f"{item['path']}: the review copy differs from the candidate")


def _unnamed_paths(judgment: dict, paths) -> list[str]:
    """Source298 check 1: the changed paths a judgment never names (summary, findings or notes)."""
    text = "\n".join([str(judgment.get("summary") or "")]
                     + [str(row.get("detail", "")) for row in judgment.get("blocking_findings") or ()
                        if isinstance(row, dict)]
                     + [f"{row.get('title', '')} {row.get('reason', '')}" for row in judgment.get("suggested_tasks") or ()
                        if isinstance(row, dict)])
    return [path for path in paths if path not in text]


def _observed(outcome, paths) -> dict:
    """Source298 check 2: what AR saw of a review job, as information only (labels are the CLI's own words)."""
    rows = [row for row in (outcome.steps or ()) if isinstance(row, dict)]
    labels = [str(row.get("label", "")) for row in rows]
    return {"steps": len(rows), "tool_calls": sum(1 for row in rows if row.get("kind") != "error"),
            "changed_files_named_in_steps": [path for path in paths if any(path in label for label in labels)]}


def own_review_note(provider: str, seconds, observed: dict, changed: int, patch_sha256: str) -> str:
    """Source298 check 3 and the plain statement: shown with the review's summary wherever the review is shown."""
    took = f"{seconds:.0f} s" if isinstance(seconds, (int, float)) else "time not recorded"
    return (f"AR: own-tools review by {provider} in {took}, {observed['tool_calls']} tool calls; its steps named "
            f"{len(observed['changed_files_named_in_steps'])} of {changed} changed files. File reads not receipted "
            f"by AR; AR checked the review copy against candidate patch {patch_sha256[:16]}.")


def review_edit_dependencies(workload_id, specs_by_id) -> list[str]:
    """Find edits in dependency order, crossing only host-test steps."""
    pending = list(reversed(specs_by_id[workload_id].get("depends_on", ())))
    seen = {workload_id}
    edits = []
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        spec = specs_by_id.get(key, {})
        if "test_command" in spec:
            pending.extend(reversed(spec.get("depends_on", ())))
        elif spec.get("routing_phase") == EDIT_PHASE:
            edits.append(key)
    return edits


def shared_edit_experiment_id(authority, edit_dependencies, specs_by_id, original_request) -> str | None:
    """Return the single workspace experiment_id shared by all edit dependencies, or None.

    When a reviewer depends on one or more editing workers that all target the same project copy,
    an own-tools reviewer can inspect that checked copy and verify its review record against it.
    """
    if authority is None or not edit_dependencies:
        return None
    experiment_ids: set[str] = set()
    for dependency_id in edit_dependencies:
        spec = specs_by_id.get(dependency_id)
        if not isinstance(spec, dict) or "capsule_id" not in spec:
            return None
        task = authority.assignment_context(spec["capsule_id"], original_request)
        if not task:
            return None
        options = task.get("options") if isinstance(task, dict) else None
        experiment_id = options.get("experiment_id") if isinstance(options, dict) else None
        if not isinstance(experiment_id, str) or not experiment_id:
            return None
        experiment_ids.add(experiment_id)
    return next(iter(experiment_ids)) if len(experiment_ids) == 1 else None


def own_review_evidence(fabric, executor, *, worker_experiment_id: str, workload_id: str, content: str) -> None:
    """Source298 (auditor, option a): an own-tools approval's evidence is AR's record of the run that gave exactly
    this judgment: the review copy checked against the candidate, and that candidate's patch still the current one.
    The host test stage stays the evidence for behaviour. Raises ValueError when the record doesn't show it."""
    cli = cli_route_executor(executor)
    if cli is None:
        raise ValueError("an own-tools review has no CLI route record")
    run = _review_run(Path(cli.owner.root), worker_experiment_id, workload_id, content)
    if run is None:
        raise ValueError("own-tools review: AR has no record that this judgment came from a checked review copy")
    _check_review_run(fabric, run, worker_experiment_id)


def _review_run(root: Path, worker_experiment_id: str, workload_id: str, content: str):
    """AR's newest record of a reviewer run that gave exactly this judgment, or None. Reads only; creates nothing."""
    area = root / "cli-jobs" / _token(worker_experiment_id) / _token("workload-" + workload_id)
    if not area.is_dir():
        return None
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return next((row for row in reversed(_read_state(area)["runs"]) if row.get("role") == "reviewer"
                 and row.get("content_sha256") == digest), None)


def _check_review_run(fabric, run: dict, worker_experiment_id: str) -> None:
    if run.get("ok") is not True or run.get("copy_checked") is not True:
        raise ValueError("own-tools review: AR has no record that this judgment came from a checked review copy")
    patch, changes = _candidate(fabric, worker_experiment_id)
    if run.get("patch_sha256") != hashlib.sha256(patch).hexdigest():
        raise ValueError("own-tools review: the candidate changed after the reviewer read it")
    # picfix1: a run that recorded every change (pictures too) holds only while they are unchanged; an older run
    # without it is checked by its patch, as before.
    if "candidate_sha256" in run and run["candidate_sha256"] != candidate_digest(changes):
        raise ValueError("own-tools review: the candidate changed after the reviewer read it")


def recorded_own_review(fabric, *, worker_experiment_id: str, workload_id: str, content: str) -> bool:
    """Source299: the workflow's own check of an approval (orchestration_workflow._assess). True when AR ran this
    judgment as an own-tools review and its record still holds (the same check as the step's, own_review_evidence);
    False when AR holds no such run, so the mediated read-receipt check applies as before. Raises ValueError when the
    run exists but its record doesn't show a checked copy of the current candidate."""
    root = fabric.workspace_experiments.database_path.parents[1]  # The state root, as the CLI routes' owner holds it.
    run = _review_run(Path(root), worker_experiment_id, workload_id, content)
    if run is None:
        return False
    _check_review_run(fabric, run, worker_experiment_id)
    return True


def run_reviewer(fabric, *, executor, capsule_id: str, workload_id: str, request, prompt: str, worker_experiment_id: str,
                 plan_sha256: str, evidence_sha256, worker_ids, test_files: dict[str, bytes], cancellation=None,
                 on_stream_event=None, workflow_id: str | None = None, server_factory=None) -> ModelExecutionResult:
    cli = cli_route_executor(executor)
    area = _area(cli, worker_experiment_id, "workload-" + workload_id)
    try:
        return _reviewer_job(fabric, cli=cli, area=area, capsule_id=capsule_id, workload_id=workload_id,
                             request=request, prompt=prompt, worker_experiment_id=worker_experiment_id,
                             plan_sha256=plan_sha256, evidence_sha256=evidence_sha256, worker_ids=worker_ids,
                             test_files=test_files, cancellation=cancellation, on_stream_event=on_stream_event,
                             workflow_id=workflow_id, server_factory=server_factory)
    except OwnToolsError as error:
        _not_started(area, "reviewer", cli.adapter.provider_name, workload_id, error)
        raise


# revrcpt1: the material below may carry the host's source-review requirement (workflow_workspace_review.guidance),
# which names AR's application.* tools. An own-tools reviewer meets it with its own tools in this copy; AR's evidence
# for it is the record of the checked copy (own_review_evidence). The duty to read each file in full stays.
OWN_SOURCE_REVIEW = (
    "If the material below has a host source-review requirement, meet it here with your own tools: read each changed "
    "file it names in full, in this copy. AR's record of the copy you read is the evidence, so no additional "
    "application.* receipt is needed. A file the change deletes is absent in this copy: check that it is gone and "
    "say so. Do not block for a missing receipt; block only for what you find in the files, and do not claim a read "
    "you did not make.")


def _reviewer_job(fabric, *, cli, area, capsule_id: str, workload_id: str, request, prompt: str,
                  worker_experiment_id: str, plan_sha256: str, evidence_sha256, worker_ids,
                  test_files: dict[str, bytes], cancellation=None, on_stream_event=None,
                  workflow_id: str | None = None, server_factory=None) -> ModelExecutionResult:
    from .cli_job_runner import make_job_copy, run_cli_job
    provider = cli.adapter.provider_name
    log = _route_log(cli)
    state = _record_at_start(area, log, provider)  # Source318a, as for a worker.
    _images_left_at_start(area, state, fabric, log)  # Line 4 (fix 2).
    project, source = _project_source(fabric.workspace_experiments, worker_experiment_id)
    mark = time.monotonic()
    patch, changes = _candidate(fabric, worker_experiment_id)
    candidate_s = time.monotonic() - mark  # Source339a (d)
    # sw24 (E): the base holds AR's copy with the candidate's paths as the checkpoint had them; the candidate is then
    # written over it, so the copy is AR's copy as the host's test step reads it, and `git diff` shows the candidate.
    lay = _project_lay(fabric.workspace_experiments, worker_experiment_id, changes)
    show = _Activity(on_stream_event, "reviewer", provider)
    files = {"ar-candidate.patch": patch, **test_files}
    tests = "".join(f" The full test output is in /tmp/{name}." for name in sorted(test_files))
    previous = next((run for run in reversed(state["runs"]) if run.get("role") == "reviewer" and run.get("ok")
                     and "findings" in run), None)
    started_ns = time.time_ns()
    paths = [item["path"] for item in changes]
    patch_sha256 = hashlib.sha256(patch).hexdigest()
    digest = candidate_digest(changes)  # picfix1
    pictures = [item["path"] for item in changes if item.get("image") and item["new"] is not None]
    problem, outcome = None, None
    for attempt in (1, 2):  # One fresh retry when the judgment does not parse, then the usual backup.
        number = _next_run_number(state)
        show({"state": "preparing the copy"})
        copy = _prepare(lambda: make_job_copy(project, _fresh(area, "review", number), lay=lay,
                                                cache_root=_cache_root(cli)))
        mark = time.monotonic()
        _write_candidate(copy, changes)
        write_candidate_s, mark = time.monotonic() - mark, time.monotonic()
        _prepare(lambda: _check_candidate_copy(copy, changes))  # Source298: AR's record of what the reviewer read.
        check_candidate_s = time.monotonic() - mark  # Source339a (d)
        rounds = ""
        if previous is not None:
            try:
                files["ar-since-last-review.patch"] = _since_last_review(previous, copy, changes)
                change = ("/tmp/ar-since-last-review.patch is the change since that review"
                          + (" (empty: nothing changed)." if not files["ar-since-last-review.patch"] else "."))
            except (OSError, ValueError) as error:
                note_failure("cli_job.since_review_read_failed",
                             "The change since the last review could not be read; the reviewer was told it could not "
                             "be shown.",
                             component="cli_job_fabric", error=error, code="since_review_unreadable")
                files.pop("ar-since-last-review.patch", None)
                change = f"The change since that review could not be shown ({str(error)[:120]}); compare it yourself."
            found = "".join(f"\n- {detail}" for detail in previous["findings"]) or " none."
            rounds = (f"This is a repair round. Your previous review ({previous['verdict']}) found:{found}\n" + change
                      + " In your summary say, for each previous finding, whether it is fixed or not, and name any "
                      "regression the change brought. New blockers must meet the same rule as above.")
        text = "\n".join([
            "You are an independent reviewer with your own tools, read-only, in a copy of the project (your current "
            "folder) that holds the worker's candidate. Do not change files; the copy is read-only.",
            "The candidate patch (exactly what would be taken) is /tmp/ar-candidate.patch; `git status` and `git diff` "
            "show it in the copy as well." if source == "git" else
            "The candidate patch (exactly what would be taken) is /tmp/ar-candidate.patch; the folder holds the "
            "candidate's files.",
            "Do not run the project's tests yourself; the host ran them." + tests,
            "In your summary, name each changed file by its path and say what you found in it: "
            + json.dumps(paths, ensure_ascii=False) + ".",
            # picfix1: a picture is a change the text patch can't show.
            ("These changed files are pictures, in the copy and in git status but not in the text patch: "
             + json.dumps(pictures, ensure_ascii=False) + ". Open each one and judge it against the goal."
             if pictures else ""),
            ("Your previous answer could not be read: " + problem + ". Give the judgment object exactly as below."
             if problem else ""),
            OWN_SOURCE_REVIEW, REVIEW_BASIS, rounds, REVIEW_JUDGMENT, "",
            "The assignment and evidence from AR:",
            prompt])
        job_root = _fresh(area, "run", number)
        # Source318a: in AR's record before the job starts, as a worker's run is. A reviewer's private folder can
        # hold a copied login too; an interrupted review has no changes to keep.
        run = {"run": number, "provider": provider, "tools": "own", "role": "reviewer", "source": source,
               "ar_tools": "offered" if server_factory else "off",
               "copy": str(copy), "job_root": str(job_root), "records": str(job_root / "records"), "base": None,
               "ok": False, "code": None, "stopped_by": None, "operation": workload_id,
               # Source339a (a): which workflow it is of, as a worker's run says; its rows carry it (Run 14: they had
               # none). A reviewer's runs are in their own step's area, so no worker's carry-on choice reads it.
               "workflow": workflow_id if isinstance(workflow_id, str) and workflow_id else None,
               **_call_of(request, cli),
               **_times_before_job(candidate_s=candidate_s, write_candidate_s=write_candidate_s,
                                   check_candidate_s=check_candidate_s)}  # Source339a (d)
        claim = _begin_run(area, state, run)
        try:
            outcome = _run_job(cli, lambda adapter, cancel: run_cli_job(
                adapter, copy=copy, prompt=text, job_root=job_root, settings=_job_settings(cli),
                cancellation=cancel, on_state=show, reviewer=True, tmp_files=files, job_tools=server_factory), cancellation, owner=capsule_id, purpose="review", on_wait=show)
        except BaseException as error:
            _job_raised(area, state, run, claim, error, log)
            raise
        run.update({"records": outcome.records, "ok": outcome.ok, "code": outcome.code,
                    "stopped_by": _stop_word(outcome), "seconds": outcome.watch.get("seconds"),
                    **exit_facts(getattr(outcome, "returncode", None)),  # Source338a (B7)
                    **_window_of(outcome),
                    "copy_seconds": outcome.copy_seconds, **_copy_parts_of(outcome),  # Source339a (d)
                    "context": outcome.context, "attempt": attempt,
                    "patch_sha256": patch_sha256, "candidate_sha256": digest, "copy_checked": True,
                    "observed": _observed(outcome, paths)})
        end_row = _end_run(area, state, run, claim, log)
        if not outcome.ok:
            show({"state": "stopped", "note": outcome.stopped_by or outcome.code}, "failed")
            error = _failed(outcome, "reviewer")
            error.recorded = True
            _counted(error, end_row)
            raise error
        unnamed = None
        try:
            content = fill_review(outcome.final_text, plan_sha256=plan_sha256, evidence_sha256=evidence_sha256,
                                  worker_ids=worker_ids, note=own_review_note(
                                      provider, run["seconds"], run["observed"], len(paths), patch_sha256))
            unnamed = _unnamed_paths(json.loads(content), paths)
            if unnamed:  # Source298 check 1: a judgment that skips a changed file is read as no answer.
                raise JudgmentRefused("files_not_named",
                                      "the judgment does not name these changed files: " + ", ".join(unnamed)[:200])
        except (TypeError, ValueError) as error:
            problem = str(error)[:300]
            run["review_unreadable"] = problem
            _review_refused_row(run, error, attempt, len(paths), len(unnamed) if unnamed else None)
            _write_state_locked(area, state)
            continue
        judged = json.loads(content)
        run.update(verdict=judged["verdict"], paths=paths[:200], content_sha256=hashlib.sha256(
                       content.encode("utf-8")).hexdigest(),
                   findings=[finding["detail"][:300] for finding in judged["blocking_findings"]][:8],
                   notes=len(judged["suggested_tasks"]), round=1 if previous is None else previous.get("round", 1) + 1)
        _write_state_locked(area, state)
        show({"state": "finished"}, "completed")
        return _result(cli, request, content, started_ns, outcome, show.count)
    show({"state": "stopped", "note": "the judgment could not be read twice"}, "failed")
    unread = OwnToolsError("review_contract_invalid", "The own-tools reviewer's judgment could not be read after one "
                           "fresh retry: " + (problem or "unknown"))
    unread.ran = True  # Source318a: its two reviews ran; the record of this stop says so.
    raise unread


# --- Way 2 step 1 (road line 6): a self-build's author as a CLI job with its own tools -------------------------------
# The job works in a copy of AR's INSTALLED source (the assembler's own base, never the E: checkout: a self-build's
# change lives only in the installed source). Afterwards AR turns the copy into whole-file rows against that base.
# Step 2 (run_self_build_author, below) runs the job and seals the rows (production_self_build.prepare_from_job).

SELF_BUILD_JOB_SCOPE = "src/"  # What an author job may change; the rest of the copy is there to read.


class SelfBuildJobRefused(ValueError):
    """An author job whose result AR can't turn into a self-build's rows; the message says why in plain words."""


class AuthorNoChange(SelfBuildJobRefused):
    """sbfix1 (1): the job changed no file of AR's source that a self-build takes."""


def self_build_copy_record(copy: Path) -> Path:
    """AR's record of an author job's copy (its base tree), beside the copy, outside the job."""
    copy = Path(copy).absolute()
    return copy.parent / (copy.name + ".ar-self-build.json")


def _exclude_never_taken(copy: Path) -> None:
    """sbfix1 (2): the copy's own git ignore list (.git/info/exclude) names every folder a self-build never takes
    (self_build_workspace._EXCLUDED_PARTS, the one list the plan and the assembler use), so the job's capture
    (cli_job_runner._DIFF_SCRIPT, `git add -A`) leaves out the caches an author's own Python run makes, and the
    run's patch_files and patch_bytes count what the plan counts. Files of those folders the base already holds stay
    in it (the copy holds none: the assembler skips them)."""
    from .self_build_workspace import _EXCLUDED_PARTS
    info = Path(copy) / ".git" / "info"
    if not info.is_dir() or info.is_symlink():
        info.mkdir(parents=True, exist_ok=True)
    lines = "".join(f"{part}/\n" for part in sorted(_EXCLUDED_PARTS) if part != ".git")
    with open(info / "exclude", "a", encoding="utf-8") as handle:
        handle.write("# Agent Rocko: folders a self-build never takes (self_build_workspace._EXCLUDED_PARTS)\n"
                     + lines)


def make_self_build_copy(assembler, copy: Path, *, staging: Path) -> dict:
    """The author job's copy: every file of AR's installed source as the assembler sees it now (inspect_base), each read
    through its own verified read (read_source_file), then made a job copy with one base commit (make_job_copy).
    `staging` is a new folder this call makes and removes. Returns, and keeps beside the copy, the base's identity."""
    import shutil
    from .cli_job_runner import make_job_copy
    staging = Path(staging).absolute()
    if os.path.lexists(staging):
        raise ValueError("the staging folder already exists")
    base = assembler.inspect_base()
    installed = Path(assembler.repository_root)
    staging.mkdir(parents=True, mode=0o700)
    try:
        # Fix round (Codex 2): every declared folder, an empty one too, or the copy's inventory finds it missing.
        for declared in assembler.policy.source_paths:
            folder = installed.joinpath(*declared.split("/"))
            if folder.is_dir() and not folder.is_symlink():
                staging.joinpath(*declared.split("/")).mkdir(parents=True, exist_ok=True)
        for relative, _size, sha256 in base.files:
            target = staging.joinpath(*relative.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(assembler.read_source_file(relative, expected_sha256=sha256))
            # Fix round (Codex 1): the installed file's executable bit, so the author can run an installed script.
            runs = os.stat(installed.joinpath(*relative.split("/")), follow_symlinks=False).st_mode & 0o111
            target.chmod(0o755 if runs else 0o644)
        made = make_job_copy(staging, copy)
        _exclude_never_taken(made)
    finally:
        shutil.rmtree(staging, ignore_errors=True)  # Made above by this call; never an existing folder.
    record = {"tree_sha256": base.tree_sha256, "manifest_sha256": base.manifest_sha256,
              "file_count": base.file_count}
    self_build_copy_record(made).write_text(json.dumps(record), encoding="utf-8")
    return record


def _outside_words(paths) -> str:
    more = f" and {len(paths) - 1} more" if len(paths) > 1 else ""
    return (f"the job changed {paths[0]}{more}, outside AR's source under {SELF_BUILD_JOB_SCOPE}; a self-build's "
            "author changes only that, so nothing was taken. Run the step again and change only files under "
            f"{SELF_BUILD_JOB_SCOPE}")


COMPILED_SUFFIXES = (".pyc", ".pyo")  # Python's compiled files, outside __pycache__ (which the assembler skips).


def _no_unsourced_files(assembler, copy: Path, base_paths) -> None:
    """Fix round (Codex 3): a file the job left in the declared source that the assembler's own path rule refuses (a
    secret-looking name, for one) or that is compiled is refused by name, in plain words, before the inventory (whose
    own error would not name it). Files the base already has are the base's; caches the assembler skips are skipped."""
    from .self_build_workspace import _EXCLUDED_PARTS, _EXCLUDED_ROOTS, _is_excluded_subtree, _normalized_path
    for declared in assembler.policy.source_paths:
        top = copy.joinpath(*declared.split("/"))
        found = [top] if top.is_file() else []
        if top.is_dir() and not top.is_symlink():
            for folder, folders, files in os.walk(top):
                folders[:] = sorted(name for name in folders if name not in _EXCLUDED_PARTS)
                found.extend(Path(folder) / name for name in sorted(files))
        for path in found:
            relative = path.relative_to(copy).as_posix()
            if (relative in base_paths or relative.split("/")[0] in _EXCLUDED_ROOTS
                    or _is_excluded_subtree(relative)):
                continue
            if relative.lower().endswith(COMPILED_SUFFIXES):
                raise SelfBuildJobRefused(f"the job left {relative}: a compiled file is not source, so nothing was "
                                          "taken. Remove it and run the step again")
            try:
                _normalized_path(relative, relative)
            except ValueError:
                raise SelfBuildJobRefused(f"the job left {relative}: a self-build never takes a file of that name "
                                          "(secrets and keys such as .env, .pem, .key or credentials.json, and "
                                          "packaged files such as artifact-manifest.json), so nothing was taken. "
                                          "Remove it and run the step again") from None


def self_build_job_plan(assembler, copy: Path, records: Path, base_tree_sha256: str) -> tuple:
    """The job's changes as self-build rows (SelfBuildFileChange: add, replace or delete, with the base's sha256 before
    and the job's sha256 after), read from whole files. Refused, in plain words, when AR's installed source moved since
    the copy was made, when the job changed anything outside src/, or when there is nothing to take."""
    from .self_build_workspace import (_EXCLUDED_PARTS, MAX_SELF_BUILD_CHANGES, MAX_SELF_BUILD_FILE_BYTES,
                                       SelfBuildFileChange, SelfBuildWorkspaceError)
    now = assembler.inspect_base()
    if now.tree_sha256 != base_tree_sha256:
        raise SelfBuildJobRefused("AR's installed source changed after this job's copy was made, so the job's changes "
                                  "are not against what is installed now; run the step again on a fresh copy")
    try:
        names = _changed_names(Path(records))
    except ValueError as error:
        raise SelfBuildJobRefused(f"the job's list of changed files can't be read: {error}") from error
    outside = sorted({name for _status, name in names if not name.startswith(SELF_BUILD_JOB_SCOPE)
                      and not _EXCLUDED_PARTS.intersection(name.split("/"))})
    if outside:
        raise SelfBuildJobRefused(_outside_words(outside))
    _no_unsourced_files(assembler, Path(copy), {path for path, _size, _sha256 in now.files})
    try:
        after = assembler._inventory(Path(copy))  # The base's own rules: caches and build folders never count.
    except (SelfBuildWorkspaceError, OSError, ValueError) as error:
        raise SelfBuildJobRefused(f"the job's copy can't be read as AR's source: {error}") from error
    before = {path: sha256 for path, _size, sha256 in now.files}
    found = {path: sha256 for path, _size, sha256 in after.files}
    rows = []
    for path in sorted(before.keys() | found.keys()):
        old, new = before.get(path), found.get(path)
        if old == new:
            continue
        if not path.startswith(SELF_BUILD_JOB_SCOPE):
            outside.append(path)
            continue
        if new is None:
            rows.append(SelfBuildFileChange("delete", path, old, None, 0))
            continue
        data = _read_copy_file(Path(copy), path, MAX_SELF_BUILD_FILE_BYTES)
        if data is None or hashlib.sha256(data).hexdigest() != new:
            raise SelfBuildJobRefused(f"{path} changed while AR read the job's copy; run the step again")
        rows.append(SelfBuildFileChange("add" if old is None else "replace", path, old, new, len(data)))
    if outside:
        raise SelfBuildJobRefused(_outside_words(outside))
    if not rows:
        raise AuthorNoChange(f"the job changed no file of AR's source under {SELF_BUILD_JOB_SCOPE}")
    if len(rows) > MAX_SELF_BUILD_CHANGES:
        raise SelfBuildJobRefused(f"the job changed {len(rows)} files; a self-build takes at most "
                                  f"{MAX_SELF_BUILD_CHANGES}")
    return tuple(rows)


def _nothing_written(assembler, copy: Path, outcome, run: dict, tree: str) -> bool:
    """sbfix1 (1; review 1, 2): an author job wrote nothing only when this run's own capture is good and empty AND the
    plan's own inventory of the copy (whole files under the base's rules, not git's) finds no row. A capture that
    failed, or an older patch standing for a failed one, is the capture's own failure (_seal_author says it). A file a
    git ignore rule hid from the capture but the plan takes is not dropped: the seal takes it as any change. (The
    copy's exclude lines, _exclude_never_taken, name only folders the plan never takes: self_build_workspace's path
    rule drops a path with any part in _EXCLUDED_PARTS, and a "part/" line hides exactly such paths.)"""
    diff = outcome.diff if isinstance(outcome.diff, dict) else {}
    if (diff.get("error") or "skipped" in diff or "patch_bytes" not in diff or run.get("patch_older_than_failure")
            or run.get("diff_problem") or run.get("patch_files") != 0):
        return False
    try:
        self_build_job_plan(assembler, copy, Path(outcome.records), tree)
    except AuthorNoChange:
        return True
    except Exception:
        return False  # Any other refusal is the seal's, said in its own words.
    return False  # The plan found work the capture did not show: the seal takes it.


# --- Way 2 step 2 (road line 6): the author step, from the job to a sealed candidate --------------------------------
# The author's final line names the capability (decision A of the auditor); the host assesses it on the graph as the
# JSON author's assess does. Every self-build action goes to the task's build grant through its own check
# (task_build_authority.authorize, a real invocation as a tool call is), never around it.

SELF_BUILD_EFFECTS_TOOL = "application.self_build.manage.effects"  # task_build_authorization._TOOL
# sbfix1 (1): an author job that changed nothing. Not a stop (model_failure_steps.STOP): the backup order may give the
# step to another login.
AUTHOR_NO_CHANGE = "author_no_change"
AUTHOR_NO_CHANGE_WORDS = ("its job changed no file of AR's source under src/, so there was nothing to seal; another "
                          "login may take the step")
# sbfix1 (3): the task's build grant refused a new candidate because its limit is used up. The ledger's own words
# (task_build_authorization.py, read only here) are matched; the limit is the harness setting below.
CANDIDATE_LIMIT_REACHED = "candidate_limit_reached"
_LIMIT_REFUSAL = "isolated-build candidate limit reached"
CANDIDATE_LIMIT_SETTING = "self_build_candidate_limit"
CANDIDATE_LIMIT_LABEL = "Self-build candidates per request"
CANDIDATE_LIMIT_DEFAULT = 3
CANDIDATE_LIMIT_RANGE = (1, 8)  # task_build_authorization's own bound is 0..8; a Full auto request needs one.


def candidate_limit(state_root) -> int:
    """sbfix1 (3): the candidates a Full auto request may seal (the setting, or 3). Read when a request starts."""
    from .harness_settings import HarnessSettingsStore
    try:
        value = HarnessSettingsStore(state_root).snapshot()["settings"].get(CANDIDATE_LIMIT_SETTING)
    except Exception as noted:
        note_failure("cli_job.candidate_limit_unreadable",
                     "The self-build candidate limit setting could not be read; the default limit was used.",
                     component="cli_job_fabric", error=noted, code="settings_unreadable")
        value = None
    low, high = CANDIDATE_LIMIT_RANGE
    return value if type(value) is int and low <= value <= high else CANDIDATE_LIMIT_DEFAULT


def candidate_limit_words() -> str:
    """sbfix1 (review 3): no number. The request's own count was taken when it started (the setting then, or a count
    given on the workflow panel); the refusal holds no grant to read it from."""
    return ("this request's self-build candidate limit is used up: each sealed candidate takes one, review rounds "
            f"included. The setting \"{CANDIDATE_LIMIT_LABEL}\" sets it for new requests")


AUTHOR_JOB_WORDS = (
    "\n\nYou are the author of one change to Agent Rocko's own source. This folder is a copy of AR as it is "
    "installed. Change only files under src/. A change to Python or UI source under src/agent_rocko/ needs a test "
    "file directly in src/agent_rocko/self_build_tests/, named test_*.py, with a plain test_ function that takes no "
    "arguments: add a new file; change an existing one only when the change needs it. When you finish, AR takes your "
    "files as they are, checks each one and seals the candidate; you never install anything or seal a "
    "second candidate.\n"
    "End your final message with this one line of JSON, and nothing after it: "
    '{"capability_id": "<id>", "requirement_ids": ["<id>", "..."]}. '
    "capability_id is a short id of your own for what your change adds or repairs (for example "
    "\"fix.settings-save-words\"). AR refuses an id its current catalog already marks as implemented (the "
    "\"capabilities\" list of config/product/application-services.json in this folder); then name the change "
    "itself instead. requirement_ids are 1 to 64 short ids of your own for what the change must do. Without that "
    "line AR refuses the build and says which part was wrong.")
_AUTHOR_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def _author_refused(words: str, detail: str | None = None, code: str = "self_build_job_refused"):
    """way2-2 fix 4: `words` are fixed per refusal stage (AR's own words, the action, or an id held to _AUTHOR_ID) and
    are all a model ever reads of a refusal: the step's error, the run's stop_said, the workflow's job report. The
    host's own words, which can name a file the CLI made, go only into `detail`: the run's self_build_refused in the
    job's own record, which no prompt and no operations row reads (only _RUN_ROW_FIELDS leave the record)."""
    error = OwnToolsError(code, "The self-build author's work was not taken: " + words)
    error.detail = None if detail is None else str(detail)[:400]
    return error


def author_line(final_text) -> tuple:
    """(capability_id, requirement_ids) from the last line of the author job's final message only; refused in plain
    words, naming the part that was wrong."""
    shape = '{"capability_id": "<id>", "requirement_ids": ["<id>", ...]}'
    lines = [line.strip() for line in str(final_text or "").splitlines() if line.strip()]
    if not lines:
        raise _author_refused(f"its final message is empty; it must end with the line {shape}")
    try:
        value = json.loads(lines[-1])
    except ValueError:
        raise _author_refused(f"the last line of its final message is not JSON; it must be {shape}") from None
    if not isinstance(value, dict) or set(value) != {"capability_id", "requirement_ids"}:
        raise _author_refused(f"the last line must have exactly capability_id and requirement_ids: {shape}")
    capability, requirements = value["capability_id"], value["requirement_ids"]
    if not isinstance(capability, str) or _AUTHOR_ID.fullmatch(capability) is None:
        raise _author_refused("capability_id must be one capability id as text")
    if (not isinstance(requirements, list) or not 1 <= len(requirements) <= 64 or len(set(map(str, requirements)))
            != len(requirements) or any(not isinstance(item, str) or _AUTHOR_ID.fullmatch(item) is None
                                        for item in requirements)):
        raise _author_refused("requirement_ids must be 1 to 64 different short ids (letters, digits, . _ : -)")
    return capability, list(requirements)


def build_grant(fabric, job_context, capsule_id: str, payload: dict):
    """The task's build grant for one self-build action by this step's capsule: a real invocation of
    application.self_build.manage.effects (mediated_tool_invocation_for_binding, as a model's tool call is built) put
    to task_build_authority.authorize, which checks the grant, its revocation and expiry and reserves a candidate for
    prepare_saved. Its approval, or a refusal in plain words; never a card (a job shows none)."""
    try:
        context, binding = job_context
        operation_id, attempt = context.operation_id, context.attempt
        workload_id = context.workload.request.workload_id
        lease_id, fencing_token = context.receipt.lease_id, context.receipt.fencing_token
    except (TypeError, ValueError, AttributeError):
        raise _author_refused("the step has no context for its build grant") from None
    authority = getattr(fabric, "task_build_authority", None)
    if authority is None or binding is None:
        raise _author_refused("AR has no task build grant reader here")
    from .mediated_application_services import APPLICATION_SERVICE_TOOL_VERSION
    from .mediated_tool_builtin import mediated_tool_invocation_for_binding
    invocation = mediated_tool_invocation_for_binding(
        invocation_id="self-build-job-" + uuid.uuid4().hex, operation_id=operation_id, workload_id=workload_id,
        workload_attempt=attempt, tool_id=SELF_BUILD_EFFECTS_TOOL, tool_version=APPLICATION_SERVICE_TOOL_VERSION,
        arguments={"payload_json": json.dumps(payload, separators=(",", ":"))}, binding=binding, lease_id=lease_id,
        fencing_token=fencing_token, created_at_ns=time.time_ns())
    try:
        approval = authority.authorize(invocation)
    except Exception as error:
        if _LIMIT_REFUSAL in str(error):  # sbfix1 (3): the limit, in words that name its setting.
            raise _author_refused(candidate_limit_words(), detail=str(error), code=CANDIDATE_LIMIT_REACHED) from error
        raise _author_refused(f"the task's build grant refused {payload['action']}", detail=str(error)) from error
    if approval is None or not isinstance(getattr(approval, "task_grant", None), collections.abc.Mapping):
        raise _author_refused(f"no task build grant covers {payload['action']} for this step, so nothing was "
                              "prepared; a self-build needs a request granted to build")
    return approval


def _author_implementation_graph(fabric):
    graph = fabric.implementation_graph
    return graph if graph is not None else getattr(fabric.self_build, "implementation_graph", None)


# CLI62: right after an update restart the self-index monitor may still be finishing its startup refresh; the author
# step waits for it (bounded) instead of refusing at once. Read when the helper runs, so they can be changed.
_AUTHOR_SELF_INDEX_WAIT_SECONDS = 90.0
_AUTHOR_SELF_INDEX_POLL_SECONDS = 0.25


def _author_self_index_catching_up(monitor) -> bool:
    """The monitor is building or has a refresh pending, has not failed and is not stopping."""
    if monitor is None:
        return False
    stopping = getattr(monitor, "stopping", None)
    if stopping is not None and stopping.is_set():
        return False
    if getattr(monitor, "failure", None):
        return False
    return bool(getattr(monitor, "building", False) or getattr(monitor, "pending", False))


def _raise_if_author_cancelled(cancellation) -> None:
    if cancellation is not None and cancellation.is_set():
        from .model_provider import ModelExecutionCancelled
        raise ModelExecutionCancelled()


def _wait_for_author_self_index(fabric, *, cancellation=None, on_stream_event=None, provider: str = "") -> str | None:
    """CLI62: None when the code index is current, else the index problem. When the problem shows while the
    self-index monitor is catching up (building or pending, not failed, not stopping), waits up to
    _AUTHOR_SELF_INDEX_WAIT_SECONDS for it, and stops at once when the refresh ends, fails or the monitor stops.
    The monitor's flags are read before the graph each time, so a refresh that ends between the two reads is seen
    on a graph read made after it ended. Cancellation (checked around each wait and after each graph read) raises
    ModelExecutionCancelled, never a refusal."""
    from .self_build_workspace import self_build_index_problem

    monitor = getattr(fabric, "self_index", None)
    catching_up = _author_self_index_catching_up(monitor)
    reason = self_build_index_problem(_author_implementation_graph(fabric))
    if reason is None or not catching_up:
        return reason
    if on_stream_event is not None:
        _Activity(on_stream_event, "author", provider)({"state": "waiting for the code index"})
    stopping = getattr(monitor, "stopping", None)
    deadline = time.monotonic() + float(_AUTHOR_SELF_INDEX_WAIT_SECONDS)
    while True:
        _raise_if_author_cancelled(cancellation)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return reason
        step = min(float(_AUTHOR_SELF_INDEX_POLL_SECONDS), remaining)
        if stopping is not None and callable(getattr(stopping, "wait", None)):
            stopping.wait(step)
        else:
            time.sleep(step)
        _raise_if_author_cancelled(cancellation)
        catching_up = _author_self_index_catching_up(monitor)
        reason = self_build_index_problem(_author_implementation_graph(fabric))
        _raise_if_author_cancelled(cancellation)
        if reason is None or not catching_up:
            return reason


def run_self_build_author(fabric, *, executor, capsule_id: str, spec, request, prompt: str, job_context,
                          cancellation=None, on_stream_event=None, server_factory=None) -> ModelExecutionResult:
    """way2-2: a self-build's author step as a CLI job. The job writes the change in a copy of AR's installed source;
    then the host, as the step's capsule and under the task's build grant: assesses the gap the job's last line names
    (which requires a current reconciled graph), saves the proposal (propose_job), has prepare_saved's grant
    check reserve the candidate, and seals it (prepare_from_job). The step's answer is the handoff the JSON author
    gives, {"candidate_id": ...}, written by the host.
    Fix round (point 2): the job runs on the same record path as a worker's and a reviewer's job: its row in the
    step's state.json and its marker before it starts (_begin_run), the started and ended rows, its end (_end_run, or
    _job_raised), the later look at a private folder left behind (_record_at_start, and AR's start), and recovery after
    a restart. A step that stops with no run gets its not_started row, as theirs do."""
    from .self_build_workspace import self_build_refresh_guidance

    cli = cli_route_executor(executor)
    area = _area(cli, _self_build_area_key(job_context, capsule_id=capsule_id, spec=spec),
                 "workload-" + str(spec["workload_id"]))
    try:
        reason = _wait_for_author_self_index(fabric, cancellation=cancellation, on_stream_event=on_stream_event,
                                             provider=cli.adapter.provider_name)
        if reason is not None:
            error = _author_refused(self_build_refresh_guidance(reason))
            error.stop_said = str(error)
            raise error
        return _author_job(fabric, cli=cli, area=area, capsule_id=capsule_id, request=request, prompt=prompt,
                           job_context=job_context, cancellation=cancellation, on_stream_event=on_stream_event,
                           server_factory=server_factory)
    except OwnToolsError as error:
        _not_started(area, "author", cli.adapter.provider_name, str(spec["workload_id"]), error)
        raise


def _self_build_area_key(job_context, *, capsule_id: str, spec=None) -> str:
    """wave8: the first key of a self-build author's job area. Before, every self-build shared the one key
    "self-build", so two workflows whose author steps had the same workload id shared one area and its record
    (lost runs, a false "AR could not record how it ended"). Now the area is the operation's own: its tries and
    repairs share it, another workflow's operation has its own. Still cli-jobs/<token>/<token>, the two levels the
    start's recovery, the storage cleanup and the log reader walk. Without an operation id: the capsule, then the
    plan, then a fresh id."""
    context = job_context[0] if isinstance(job_context, (tuple, list)) and job_context else job_context
    scope = getattr(context, "operation_id", None)
    if not isinstance(scope, str) or not scope.strip():
        scope = capsule_id
    if not isinstance(scope, str) or not scope.strip():
        scope = spec.get("plan_id") if isinstance(spec, dict) else None
    if not isinstance(scope, str) or not scope.strip():
        scope = uuid.uuid4().hex
    return f"self-build:{scope.strip()}"


def _remove_author_copy(copy: Path, log=None) -> None:
    """An author run's copy goes when its step has ended (sealed, refused, or the job failed): this run made it for
    itself, and no later try continues from it (each try copies the installed source afresh). Its record beside it
    goes too. Only the copy: the job's root and private folder are never removed here (_end_run and the later look
    do that by their own rule). A run AR's own stop cut off keeps its copy for the recovery to read. Never raises."""
    import shutil
    shutil.rmtree(copy, ignore_errors=True)
    try:
        self_build_copy_record(copy).unlink(missing_ok=True)
    except OSError:
        pass
    if os.path.lexists(copy):
        _say(log, "cli_job.author_copy_left", "An ended self-build author job's copy could not be removed completely.",
             copy=str(Path(copy).name))


def _author_job(fabric, *, cli, area, capsule_id: str, request, prompt: str, job_context, cancellation=None,
                on_stream_event=None, server_factory=None) -> ModelExecutionResult:
    from .cli_job_runner import read_job_copy_record, run_cli_job
    provider = cli.adapter.provider_name
    log = _route_log(cli)
    state = _record_at_start(area, log, provider)  # Recovery and the later look, as for a worker.
    context, _binding = job_context
    workload_id = context.workload.request.workload_id
    assembler = fabric.self_build.assembler
    number = _next_run_number(state)
    show = _Activity(on_stream_event, "author", provider)
    show({"state": "preparing the copy"})
    copy = _fresh(area, "copy", number)
    mark = time.monotonic()
    try:
        record = _prepare(lambda: make_self_build_copy(assembler, copy, staging=_fresh(area, "staging", number)))
    except BaseException:
        _remove_author_copy(copy, log)  # No run is in the record yet: what the copy step left goes.
        raise
    copy_s = time.monotonic() - mark
    job_root = _fresh(area, "run", number)
    started_ns = time.time_ns()
    run = {"run": number, "provider": provider, "tools": "own", "ar_tools": "offered" if server_factory else "off", "role": "author",
           "source": "installed_source", "copy": str(copy), "job_root": str(job_root),
           "records": str(job_root / "records"), "base": read_job_copy_record(copy)["base"], "ok": False,
           "code": None, "stopped_by": None, "patch": None, "operation": workload_id, "workflow": None,
           "base_tree": record["tree_sha256"], **_call_of(request, cli), **_times_before_job(author_copy_s=copy_s)}
    try:
        claim = _begin_run(area, state, run)
    except BaseException:
        _remove_author_copy(copy, log)  # Not in the record (_begin_run takes its row back): no run to recover.
        raise
    ended = False
    try:
        try:
            outcome = _run_job(cli, lambda adapter, cancel: run_cli_job(
                adapter, copy=copy, prompt=prompt + AUTHOR_JOB_WORDS, job_root=job_root, settings=_job_settings(cli),
                cancellation=cancel, on_state=show, job_tools=server_factory), cancellation, owner=capsule_id, purpose="self-build", on_wait=show)
        except BaseException as error:
            _job_raised(area, state, run, claim, error, log)
            # A run AR's own stop cut off keeps its copy for the recovery; every other end lets it go.
            ended = isinstance(error, Exception) or not getattr(error, "job_ran", False)
            raise
        run.update({"records": outcome.records, "ok": outcome.ok, "code": outcome.code,
                    "stopped_by": _stop_word(outcome), **exit_facts(getattr(outcome, "returncode", None)),
                    "handoff": outcome.final_text[-MAX_HANDOFF_CHARS:], "seconds": outcome.watch.get("seconds"),
                    "copy_seconds": outcome.copy_seconds, **_copy_parts_of(outcome), "context": outcome.context,
                    **_window_of(outcome)})
        _kept(run, outcome.diff)
        # sbfix1 (1): a job that ended well but wrote nothing is not done: its end row says so (ok false, code
        # author_no_change), and the step fails with a code the backup order may move on from (_nothing_written).
        no_change = outcome.ok is True and _nothing_written(
            assembler, copy, outcome, run, record["tree_sha256"])
        if no_change:
            error = _author_refused(AUTHOR_NO_CHANGE_WORDS, code=AUTHOR_NO_CHANGE)
            run.update(ok=False, code=AUTHOR_NO_CHANGE, stop_said=str(error)[:300])
        end_row = _end_run(area, state, run, claim, log)
        ended = True
        if no_change:
            show({"state": "stopped", "note": "it changed no file"}, "failed")
            error.recorded = True
            error.ran = True
            _counted(error, end_row)
            raise error
        if not outcome.ok:
            show({"state": "stopped", "note": _stop_word(outcome) or outcome.code}, "failed")
            failed = _failed(outcome, "author")
            failed.recorded = True
            _counted(failed, end_row)
            raise failed
        try:
            candidate_id = _seal_author(fabric, assembler=assembler, copy=copy, outcome=outcome,
                                        tree=record["tree_sha256"], run_id="job-" + job_root.name,
                                        capsule_id=capsule_id, job_context=job_context)
        except OwnToolsError as error:
            # way2-2 fix 3: a refused run is a stopped run (not ok), so the workflow's job report lists it and says
            # the refusal in its own words (jobs_seen, stop_said), where Rocko reads it.
            said = str(error)[:300]  # Fix 4: fixed words only (_author_refused).
            detail = getattr(error, "detail", None)
            run.update(ok=False, code=error.code, stop_said=said,
                       self_build_refused=said + ("" if not detail else " (" + detail + ")"))
            # sbfix1: the refusal's code in AR's operation log (the end row was written before the seal).
            refused_row = _run_row("cli_job.run.refused", "AR did not take a self-build author's work", run, "failed")
            try:
                _write_state_locked(area, state)
            except (ValueError, OSError) as noted:
                note_failure("cli_job.author_refusal_record_unwritable",
                             "The run record could not be written after a self-build refusal; the job report may "
                             "lack the refusal's words.",
                             component="cli_job_fabric", error=noted, code="run_record_unwritable")
                pass  # The refusal itself is what the step says.
            show({"state": "stopped", "note": "the self-build was refused"}, "failed")
            error.recorded = True
            error.ran = True
            _counted(error, refused_row)  # STEP1-G review H8: the refused row counted it.
            raise
        run["candidate_id"] = candidate_id
        try:
            _write_state_locked(area, state)
        except (ValueError, OSError):
            pass  # The candidate is sealed; its own journal is the record that counts.
        show({"state": "finished"}, "completed")
        return _result(cli, request, json.dumps({"candidate_id": candidate_id}), started_ns, outcome, show.count)
    finally:
        if ended:
            _remove_author_copy(copy, log)


def _seal_author(fabric, *, assembler, copy: Path, outcome, tree: str, run_id: str, capsule_id: str,
                 job_context) -> str:
    """After the author's job ended well: its rows, its last line, then assess, propose and prepare_saved, each
    under the task's build grant, and the seal. The candidate id, or a refusal in plain words."""
    from .self_build_workspace import assess_capability_gap
    context, _binding = job_context
    operation_id, workload_id = context.operation_id, context.workload.request.workload_id
    try:
        _diff_readable(outcome)
    except ValueError as error:
        raise _author_refused("AR could not read the job's changes; the reason is in the job's record",
                              detail=str(error), code="cli_job_capture_failed") from error  # sbfix1 (review 2).
    try:
        rows = self_build_job_plan(assembler, copy, Path(outcome.records), tree)
    except AuthorNoChange as error:  # sbfix1 (1): nothing to take is not a refusal of the work's content.
        raise _author_refused(AUTHOR_NO_CHANGE_WORDS, detail=str(error), code=AUTHOR_NO_CHANGE) from error
    except ValueError as error:  # SelfBuildJobRefused is one.
        raise _author_refused("AR's checks refused the changed files; the reason is in the job's record",
                              detail=str(error)) from error
    capability, requirements = author_line(outcome.final_text)
    graph = _author_implementation_graph(fabric)
    assess = {"action": "assess", "assessment_id": run_id, "capability_id": capability,
              "requirement_ids": requirements, "evidence_sha256": []}
    build_grant(fabric, job_context, capsule_id, assess)
    assessed = assess_capability_gap(graph, assessment_id=run_id, requested_capability_id=capability,
                                     requirement_ids=requirements, evidence_sha256=(),
                                     assessed_at_ns=max(time.time_ns(), 1))
    value, sha256 = assessed.as_dict(), assessed.sha256()
    fabric.self_build.record_assessment(value, assessment_sha256=sha256)
    if value.get("observed_status") == "unknown":
        raise _author_refused(value["guidance"])
    if value.get("gap_present") is not True:
        raise _author_refused(f"capability_id {capability} is one AR's graph already marks as implemented; end with a "
                              "short id of your own that names the change itself (what it adds or repairs)")
    build_grant(fabric, job_context, capsule_id, {"action": "propose", "operation_id": operation_id,
                                                  "proposer_capsule_id": capsule_id, "gap_assessment_sha256": sha256,
                                                  "changes": []})
    try:
        proposed = fabric.self_build.propose_job(
            operation_id=operation_id, proposer_capsule_id=capsule_id, gap_assessment_sha256=sha256, job_run=run_id,
            base_tree_sha256=tree, rows=[row.as_dict() for row in rows], copy=copy,
            request_operation_id=operation_id, request_workload_id=workload_id)
    except ValueError as error:
        raise _author_refused("AR's checks refused the proposal of the changed files; the reason is in the job's "
                              "record", detail=str(error)) from error
    reference = proposed["proposal_ref"]
    approval_id = "job-approval-" + reference[:32]
    approval = build_grant(fabric, job_context, capsule_id, {"action": "prepare_saved", "proposal_ref": reference,
                                                             "approval_id": approval_id})
    try:
        prepared = fabric.self_build.prepare_from_job(
            proposed["proposal"], expected_request_sha256=reference, copy=copy,
            approval_id=approval_id, approved_by="task-grant/" + approval.task_grant["event_id"],
            authored_by="capsule/" + capsule_id, task_grant=dict(approval.task_grant))
    except ValueError as error:
        raise _author_refused("AR could not seal the candidate; the reason is in the job's record",
                              detail=str(error)) from error
    return prepared["candidate_id"]
