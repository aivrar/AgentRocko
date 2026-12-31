"""storage-engine (storage design sections 1-2, part 1): the cleanup engine. A library: nothing here runs by itself.

Three calls, the same for the Storage panel and Rocko's storage.manage (part 2) and the automatic keeper (part 3):
- inventory(): one row per category: size now, what the saved keep settings would free, what is protected and why
  (counts by reason). Read only, metadata only, bounded in time and entries.
- plan(categories, limits): the exact items that would go (artifact IDs or paths, bytes), a summary, and a
  review_sha256 over the plan's basis and its exact item list.
- apply(plan, review_sha256): refuses a plan whose hash, state root or age no longer matches; removes only the items
  listed, each checked again at the moment of deletion (an item that became protected, changed or is held stays and
  says why); goes on past a failed item; returns bytes freed per category; one log row per category; adds what it freed
  to the freed counter (FREED_COUNTER) the guardian's disk-file shrink will read.

Limits: None means the saved keep settings (harness settings, read per call; a missing or broken value deletes
nothing). A dict {"older_than_days": n, "max_total_gb": n} is a person's or Rocko's explicit request.

Categories and their owner rules (who writes the data; how an entry is known finished and unreferenced):
- media.image, media.audio, media.video, media.browser, media.exports: the product artifact store, the store's
  generation_scan set (library media and export bundles). An item may go only through
  ProductArtifactStore.release_finished_generation (owner decision 1): its references are all of kind operation or
  job, past any retain_until_ns, and their owners have ended by the owner_state reader; not curated, not pinned, not a
  lineage parent. Owner state comes from the caller (operation_directory_owner_state over the running app's
  ProductOperationProjectionDirectory, which reads each owner's durable job documents or graph; hosted media through
  hosted_media_owner_state). Ended means the owner can neither run, resume nor be recovered again (see the readers). No
  reader, an owner the reader does not know, or an undecided state: kept. Age is the manifest's created_at_ns (the
  store's own retention order). Only generated media is in these rows: an item a person uploaded or imported
  (product_artifacts.IMPORTED_PRODUCERS) is in media.imported, and any other item with no operation or job reference
  (no record of the work that made it) is in no category; inventory counts those apart (no_generation_record).
- media.imported: a person's uploads and imports with no reference of any kind, not curated, not a lineage parent.
  Keep settings never plan it; only an explicit request naming it with older_than_days does. It goes only through
  ProductArtifactStore.release_imported, with its own confirmation.
- cli-job-cache: cli_job_copy_cache.py owns it ("everything in cli-job-cache can be removed at any time"). Only names
  it makes (<16 hex>.git, .part); age is its used stamp; removal under its per-cache flock, re-checking that the stamp
  did not move (its clear_idle_caches rule). Settings mode uses its own setting, project_copy_days (0: never).
- cli-job-copies (piece 4): the working copies (copy-<run>-<id>, review-<run>-<id>) inside the CLI job areas
  (cli-jobs/<copy>/<step>). The owner is cli_job_fabric; its record is the area's state.json, one row per run, written
  by the job's own start and end. A copy may go only when the row that names it says the job ended (ended True, with
  its ended_at_ns) and no later reader of that copy is left by the owner's own rules: a capture AR's end cut short is
  finished from the kept copy (_finish_capture: not ok, work_in_project, no capture.json, no finish_failed), and the
  newest successful review's copy is read by the next review (_since_last_review). Part 4b: and its row shows the
  job's work is held elsewhere or there was none (_work_held: a review, work collected into the project, or a whole
  saved patch that is still there); anything else stays as work_not_saved. Files a job made that the project ignores
  are in no patch and the owner never keeps them (its end words say so), so they go with the copy. A new job never
  reuses a copy
  (sw24: every job starts from a fresh one), and recovery reads only rows with no end. Patches and records are in the
  run folders (run-<run>-<id>/records), never in a copy, and stay. A copy no row names (a job between making its copy
  and saving its row looks the same, and rows past the record's newest 50 are dropped) stays. Age is the row's
  ended_at_ns. Removal holds the area's own lock (cli_job_fabric._area_lock, the lock a job's start takes to read and
  recover the record) and reads the record again through the area's handle. Settings mode: keep_work_days.
- vme-render-temporaries (F10): what the video render service keeps in the artifact store's temporary folder
  (artifacts/temporary, cli.py's ProductArtifactStore(state_root/"artifacts")): one item per render, its temporary
  output vme-render-<sha>.mp4 and its work folder vme-render-<sha>.work, <sha> the sha256 of the operation id
  (vme_render_runtime._temporary_paths). The owner is the render record with that operation id in the render's own
  record store (jobs/vme-render-operations.sqlite3, cli.py), read whole each pass. An item may go when that record has
  ended (completed, failed, cancelled: nothing reads the files again; the runtime removes them itself unless its own
  cleanup failed) or is indeterminate after a refused Recover (failure output_not_recoverable, back at
  recovery_required: a new Recover refuses again, or says output_not_recoverable when the file is gone). It stays while
  the record is reserved or a Recover is queued or running (render_running), while it is indeterminate and has not been
  refused (can_still_be_recovered: the person may still press Recover), and when the records cannot be read whole or
  name it twice (owner_unreadable). Files no record names (orphans: the record was deleted) go only past the age rule,
  and only when every record names a usable operation id (one that does not may be their owner: owner_unreadable).
  A render saves its record (reserve) before its worker makes any of these files (_execute), and the folder is listed
  before the records are read, so a render that is starting is never an orphan here; apply reads the records again
  for each item, and measures each entry again as the preview did (the test-leftovers rule: a file added, rewritten
  or swapped since stays as changed_since_plan). The record is never changed; the window between that reading and the removal is accepted as for
  media (no owner lock is offered): a Recover started in it finds no file and answers output_not_recoverable. Only
  names of that exact pattern, a regular .mp4 and a real .work folder, are read; a link stays. Age is the record's
  updated_at_ns (when it ended or was refused), for an orphan the newest modification inside. Settings mode:
  keep_work_days. Never automatic (storage_keeper.NEVER_AUTOMATIC) and chosen only (CHOSEN_ONLY).
- test-leftovers: dev-tests, qualification, qa, output, maintenance at the top of the state root, and fence-probe-*
  entries under harness_retention_preview.LEFTOVERS' rule. No shipped code writes or reads them (STORAGE-MAP, checked
  again by name search of src/agent_rocko and tests 2026-11-23), so there is no owner lock; age is the newest
  modification time in the entry (bounded walk; a cut walk is never planned). The plan records what was reviewed
  (entry count, bytes, newest modification time); apply measures again and keeps the entry when any of them changed.
  Settings mode: keep_work_days.
- cli-jobs, self-build, application-updates, own-tools-source: inventory only; INVENTORY_ONLY says why. The cli-jobs
  size includes the copies cli-job-copies can remove.

Folder deletion never follows a symbolic link, never leaves the state root, never enters another mounted volume (the
retention preview's mount table and device check), and removes only the paths an item lists. It walks and removes
through directory handles only (O_NOFOLLOW | O_DIRECTORY opens, scandir and unlink/rmdir relative to the handle, the
device checked on each handle), so a folder swapped for a link during the walk is never followed. Files and links go
the same way: each planned entry's parent is opened from the state root's handle and kept, and the entry is checked
(device and inode) and removed through it. Where the platform has no such calls (Windows) nothing on disk is removed
and the item says removal_unsupported; the app runs in the distro.
Rows carry counts, bytes and reason words; no path or file name.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
from pathlib import Path

from .harness_retention_preview import DATABASE, LEFTOVERS, MOUNTINFO, _mount_points

DAY_NS = 86_400 * 1_000_000_000
GIB = 1024 ** 3
# storage-engine: the keep settings (harness_settings validates with these words and ranges).
KEEP_SETTINGS = {
    "keep_media_days": ("Days generated media is kept (0 keeps it for ever)", 0, 3650),
    "keep_media_gb": ("Most GB of generated media kept", 1, 100_000),
    "keep_work_days": ("Days test leftovers, ended CLI job copies and kept render files are kept", 1, 365),
    "keep_update_rollbacks": ("Older update bundles kept for a rollback", 1, 8),
    "min_free_gb": ("Least free GB on the app disk before the keeper runs at once", 1, 1000),
}
# Owner decision 2026-11-24 (storage-keep): generated media 30 days, work data 14 days, 20 GB free; no size cap. A
# value the person saved wins (read_keep_settings takes the saved value first); 0 media days keeps media for ever.
KEEP_DEFAULTS = {"keep_media_days": 30, "keep_media_gb": None, "keep_work_days": 14, "keep_update_rollbacks": 2,
                 "min_free_gb": 20}
MEDIA = {"media.image": "image", "media.audio": "audio", "media.video": "video", "media.browser": "browser",
         "media.exports": "exports"}
IMPORTED = "media.imported"  # A person's uploads and imports: explicit requests only, never the keep settings.
TITLES = {"media.image": "Generated images", "media.audio": "Generated audio and speech",
          "media.video": "Generated video", "media.browser": "Browser screenshots", "media.exports": "Export bundles",
          IMPORTED: "Your uploads and imports (removed only when you ask)",
          "cli-job-cache": "Project clone caches (rebuilt when needed)",
          "cli-job-copies": "Working copies of ended CLI jobs",
          "vme-render-temporaries": "Kept files of ended video renders",
          "test-leftovers": "Left by tests; no shipped code writes them",
          "cli-jobs": "CLI job copies and records", "self-build": "Self-build candidates and builds",
          "application-updates": "Application update bundles", "own-tools-source": "Own-tools copy of AR's source"}
# What a short title leaves out; shown under the row and the tick, and in the approval card's words.
ABOUT = {"cli-job-copies": ("Only copies whose work is in the project or a saved patch. Their patches and records "
                            "stay; files the project ignores, which no patch holds, go with the copy."),
         "vme-render-temporaries": ("Only unfinished video files of renders that ended or whose Recover was refused; "
                                    "a render that can still be recovered keeps its file. The render's record "
                                    "stays, and Recover then says there is no file to import.")}
INVENTORY_ONLY = {
    "cli-jobs": ("Measured only, apart from the working copies of ended jobs (cli-job-copies, counted in this size "
                 "too). The rest stays: each run's records and patch (records/diff.patch, capture.json), which the "
                 "next round, recovery at every start and the job's log rows read while its row is in the area's "
                 "record; CLI login copies not yet copied back (private_folder_left); the saved patches and files of "
                 "retired project copies that their conversations point to (retired-copy.patch); the running markers, "
                 "clash records and live ComfyUI records; and copies no record names. No record says an area is "
                 "finished: a step can start a job in it again, and a run's row leaves the record only when it is "
                 "past the newest 50, with nothing that says its records are no longer read."),
    "self-build": ("Not cleaned yet. Builds are content-addressed (builds/sha256/<tree>) and shared by every "
                   "candidate with the same tree; candidates are named by the production journal "
                   "(self-build/production), the qualification journal, promotion hand-offs and workflow events. The "
                   "journal has no terminal state (rejected, superseded, abandoned) and promotion is done by the "
                   "Windows guardian, whose pending and installed records cannot be read from here, so nothing says a "
                   "candidate or build is finished and no longer named."),
    "application-updates": ("Not cleaned yet: the guardian's pending and active request files on the Windows side "
                            "name a bundle by request id and cannot be read from here, and two bundles can carry "
                            "the same manifest hash, so a bundle another update still needs cannot be told apart."),
    "own-tools-source": ("Not cleaned here: AR removes the older copies itself at the next copy; the copy in use "
                         "can only be told apart inside the running AR process."),
}
JOB_COPIES = "cli-job-copies"
RENDER_TEMPORARIES = "vme-render-temporaries"
CLEANABLE = (*MEDIA, IMPORTED, "cli-job-cache", JOB_COPIES, RENDER_TEMPORARIES, "test-leftovers")
# The person chooses these: never planned when a request names no categories, never ticked by default on the
# page (the status answer says chosen_only), never cleaned by the keeper (storage_keeper.NEVER_AUTOMATIC).
CHOSEN_ONLY = (IMPORTED, JOB_COPIES, RENDER_TEMPORARIES)
CATEGORIES = (*CLEANABLE, *INVENTORY_ONLY)
FOLDER_OF = {"cli-job-cache": "cli-job-cache", "cli-jobs": "cli-jobs", "self-build": "self-build",
             "application-updates": "application-updates", "own-tools-source": "own-tools-source"}
# maintenance (rework 1): harness_retention_preview.FOLDERS says "no writer in the shipped code"; a name search of
# src/agent_rocko and tests 2026-11-23 found no code that builds <state root>/maintenance (only the repository's own
# artifacts/maintenance folder, implementation_graph.py:97, which is not the state root).
LEFTOVER_FOLDERS = ("dev-tests", "qualification", "qa", "output", "maintenance")
LEFTOVER_PATTERNS = tuple(pattern for pattern, _why in LEFTOVERS)
FREED_COUNTER = "storage-freed-since-shrink.json"  # At the top of the state root (harness_retention_preview.LOOSE).
PLAN_MAX_AGE_NS = 3600 * 1_000_000_000  # A plan older than this is refused: plan again.
MAX_PLAN_ITEMS = 1000
MAX_OWNERS = 100_000  # Owner states remembered in one call.
MEASURE_ENTRIES = 200_000  # Entries one size or age walk looks at; past it the figure is a lower bound.
DEFAULT_DEADLINE_SECONDS = 120.0
_CACHE_NAME = re.compile(r"[0-9a-f]{16}\.(git|part)")
_AREA_TOKEN = re.compile(r"[0-9a-f]{16}")  # cli_job_fabric._token
_JOB_COPY_NAME = re.compile(r"(copy|review)-[0-9]{1,9}-[0-9a-f]{8}")  # cli_job_fabric._fresh: a job's working copy
_JOB_ROOT_NAME = re.compile(r"run-[0-9]{1,9}-[0-9a-f]{8}")
AREA_LOCK_SECONDS = 2.0  # A job area's lock is never waited on for longer than this; the copy then says in_use.
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ENDED = frozenset({"completed", "failed", "cancelled"})
RENDER_FOLDER = ("artifacts", "temporary")  # cli.py: ProductArtifactStore(state_root / "artifacts"); its temporary_root
RENDER_RECORDS = ("jobs", "vme-render-operations.sqlite3")  # cli.py: the render runtime's DurableJobDocumentStore
_RENDER_NAME = re.compile(r"vme-render-([0-9a-f]{64})\.(mp4|work)")  # vme_render_runtime._temporary_paths
_RENDER_REFUSED = "vme.render.output_not_recoverable"
_RENDER_BUSY_PHASES = frozenset({"admitting", "queued", "running", "recovery_queued", "recovering"})
_counter_lock = threading.Lock()
_SQLITE_BUSY_CODES = frozenset({sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED})
_SQLITE_BUSY_WORDS = (
    "database is locked",
    "database table is locked",
    "database schema is locked",
    "sqlite_busy",
    "sqlite_locked",
)
_SQLITE_NON_BUSY_WORDS = (
    "no such table",
    "no such column",
    "syntax error",
    "malformed",
    "not a database",
    "unable to open",
    "readonly database",
    "disk i/o error",
)
_busy_lock = threading.Lock()
_busy_by_root: dict[str, int] = {}
_owner_probe_tls = threading.local()


def _sqlite_operational_busy(error: BaseException) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    if type(code) is int:
        return (code & 0xFF) in _SQLITE_BUSY_CODES
    name = getattr(error, "sqlite_errorname", None)
    if isinstance(name, str) and name:
        if name in ("SQLITE_BUSY", "SQLITE_LOCKED") or name.startswith(("SQLITE_BUSY_", "SQLITE_LOCKED_")):
            return True
        if name.startswith("SQLITE_"):
            return False
    text = str(error).lower()
    return not any(bad in text for bad in _SQLITE_NON_BUSY_WORDS) and any(
        word in text for word in _SQLITE_BUSY_WORDS)


def is_sqlite_busy(error: BaseException | None) -> bool:
    """True when ``error`` (or its cause/context chain) is a transient SQLite lock/busy error
    (SQLITE_BUSY / SQLITE_LOCKED), never a schema, corruption or I/O OperationalError."""
    if error is None or not isinstance(error, BaseException):
        return False
    seen: set[int] = set()
    chain: list[BaseException] = []
    pending: list[BaseException] = [error]
    while pending and len(chain) < 32:
        current = pending.pop(0)
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        chain.append(current)
        for linked in (getattr(current, "__cause__", None), getattr(current, "__context__", None)):
            if isinstance(linked, BaseException):
                pending.append(linked)
        for nested in getattr(current, "exceptions", ()):
            if isinstance(nested, BaseException):
                pending.append(nested)
    sqlite_errors = [node for node in chain if isinstance(node, sqlite3.Error)
                     or type(getattr(node, "sqlite_errorcode", None)) is int
                     or isinstance(getattr(node, "sqlite_errorname", None), str)]
    if sqlite_errors:
        return any(
            (isinstance(node, sqlite3.OperationalError) or not isinstance(node, sqlite3.Error))
            and _sqlite_operational_busy(node)
            for node in sqlite_errors
        )
    for node in chain:
        if isinstance(node, (ValueError, TypeError, LookupError, AttributeError)):
            continue
        service_code = getattr(node, "code", None)
        if isinstance(service_code, str) and service_code.endswith(
                (".status_busy", ".database_busy", ".sqlite_busy")):
            return True
        if type(node).__name__.endswith(("StatusBusyError", "DatabaseBusyError", "SqliteBusyError",
                                         "LockBusyError")):
            return True
        text = str(node).lower()
        if not any(bad in text for bad in _SQLITE_NON_BUSY_WORDS) and any(
                word in text for word in _SQLITE_BUSY_WORDS):
            return True
    return False


def _root_key(state_root) -> str:
    return os.path.abspath(os.fspath(state_root))


def _note_busy(state_root) -> None:
    key = _root_key(state_root)
    with _busy_lock:
        if len(_busy_by_root) >= 1024 and key not in _busy_by_root:
            _busy_by_root.clear()
        _busy_by_root[key] = _busy_by_root.get(key, 0) + 1


def _busy_count(state_root) -> int:
    key = _root_key(state_root)
    with _busy_lock:
        return _busy_by_root.get(key, 0)


def _has_sqlite_error(error: BaseException) -> bool:
    seen: set[int] = set()
    pending: list[BaseException] = [error]
    while pending and len(seen) < 32:
        current = pending.pop(0)
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, sqlite3.Error) or type(getattr(current, "sqlite_errorcode", None)) is int:
            return True
        for linked in (getattr(current, "__cause__", None), getattr(current, "__context__", None)):
            if isinstance(linked, BaseException):
                pending.append(linked)
    return False


def _note_owner_error(error: BaseException) -> None:
    if is_sqlite_busy(error):
        _owner_probe_tls.busy = True
        _owner_probe_tls.unreadable = True
    elif _has_sqlite_error(error):
        _owner_probe_tls.unreadable = True


class StorageCleanupConflict(RuntimeError):
    """The plan no longer matches: plan again."""


class _Stop(Exception):
    pass


# --- Settings -------------------------------------------------------------------------------------------------------

def _setting(saved, field, low, high, default):
    value = saved.get(field, default)
    if value is None and default is None:
        return None
    if type(value) is not int or not low <= value <= high:
        raise ValueError(field)
    return value


def read_keep_settings(state_root) -> dict:
    """The keep settings as saved now. Anything unreadable or out of range: readable False, and plan() then plans
    nothing from settings (a broken setting deletes nothing, never a default that deletes)."""
    try:
        from .harness_settings import HarnessSettingsStore
        saved = HarnessSettingsStore(Path(state_root)).snapshot()["settings"]
        values = {field: _setting(saved, field, KEEP_SETTINGS[field][1], KEEP_SETTINGS[field][2], default)
                  for field, default in KEEP_DEFAULTS.items()}
        # The clearing pass's own reading (start-up override, launch variable and fallback included), so the page,
        # this cleanup and the pass cannot differ.
        from .workspace_copy_retirement import copy_days_at
        values["project_copy_days"] = copy_days_at(state_root)
    except Exception as error:  # noqa: BLE001 - any failure means "delete nothing"
        busy = is_sqlite_busy(error)
        if busy:
            _note_busy(state_root)
        return {"readable": False, "error": type(error).__name__ if not isinstance(error, ValueError)
                else f"invalid:{error}"[:80], **({"busy": True} if busy else {})}
    return {"readable": True, **values}


def _limits(limits):
    if limits is None:
        return None
    if not isinstance(limits, dict) or not set(limits) <= {"older_than_days", "max_total_gb"}:
        raise ValueError("limits must be null (the saved keep settings) or {older_than_days, max_total_gb}")
    days, cap = limits.get("older_than_days"), limits.get("max_total_gb")
    for value, field, high in ((days, "older_than_days", 36_500), (cap, "max_total_gb", 100_000)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not 0 <= value <= high):
            raise ValueError(f"{field} is out of range")
    if days is None and cap is None:
        raise ValueError("Give older_than_days, max_total_gb or both")
    return {"older_than_days": days, "max_total_gb": cap}


def _rules(category, limits, settings):
    """(cutoff age in ns or None, library cap in bytes or None) for one category. None, None: plan nothing."""
    if limits is not None:
        days, cap = limits["older_than_days"], limits["max_total_gb"]
        age = None if days is None else int(days * DAY_NS)
        return age, (None if cap is None or category not in MEDIA else int(cap * GIB))
    if category == IMPORTED or not settings.get("readable"):
        return None, None  # A person's uploads and imports never go by the keep settings.
    if category in MEDIA:
        days, cap = settings["keep_media_days"], settings["keep_media_gb"]
        return (days * DAY_NS if days else None), (None if cap is None else cap * GIB)
    if category == "cli-job-cache":
        days = settings["project_copy_days"]
        return (days * DAY_NS if days else None), None
    if category in ("test-leftovers", JOB_COPIES, RENDER_TEMPORARIES):
        return settings["keep_work_days"] * DAY_NS, None
    return None, None


# --- Owner state ----------------------------------------------------------------------------------------------------

def operation_directory_owner_state(directory):
    """Owner state from the running app's ProductOperationProjectionDirectory: each registered source reads its
    owner's durable record (job documents, the operation graph). completed, failed, cancelled: ended; indeterminate,
    a failure whose truth is indeterminate, unregistered or unreadable: unknown; anything else: active.

    Ended must mean the owner can neither run, resume nor be recovered. Each source's own rule, read 2026-11-23:
    - the operation graph (orchestrator_fabric, DurableGraphProjectionSource): durable_operation_graph
      _OPERATION_TRANSITIONS has no way out of completed, failed or cancelled;
    - job-document sources (vme render, vme audio, vme beats, media audio, tts, omni via
      job_document_operation_projection): reserved and indeterminate project as indeterminate (unknown here) and are
      the states their recover() and the render Recover path act on; recover() returns or refuses a document already
      completed, failed, rejected or cancelled (vme_render_runtime.recover, vme_beat_analysis.recover; media audio
      and vme audio refuse failed and never write cancelled; omni refuses changing a terminal state; tts refuses
      rejected); omni's resource-wait retry is a reserved document, so indeterminate here;
    - finished media and ComfyUI workflows: recover() returns terminal documents unchanged; their one indeterminate
      repair (temporary cleanup) projects as indeterminate, so unknown here.
    Hosted media jobs are not in the directory: hosted_media_owner_state asks the runtime itself."""
    def resolve(kind, owner_id):
        try:
            snapshot = directory.snapshot(owner_id)
        except Exception as error:  # noqa: BLE001 - unreadable means unknown, which keeps the item
            _note_owner_error(error)
            return "unknown"
        if snapshot is None or snapshot.state == "indeterminate":
            return "unknown"
        if getattr(snapshot.failure, "truth_state", "known") != "known":
            return "unknown"
        return "ended" if snapshot.state in _ENDED else "active"
    return resolve


def hosted_media_owner_state(runtime):
    """Owner state of hosted media jobs (references of kind job) by the runtime's own rule,
    HostedMediaRuntime.cleanup_owner_state: a failed or cancelled video job with a remote request can resume, and a job
    whose saved output failed to import can import again; neither is ended."""
    def resolve(kind, owner_id):
        reader = getattr(runtime, "cleanup_owner_state", None)
        if kind != "job" or not callable(reader):
            return "unknown"
        try:
            answer = reader(owner_id)
        except Exception as error:  # noqa: BLE001
            _note_owner_error(error)
            return "unknown"
        return answer if answer in ("ended", "active") else "unknown"
    return resolve


def _saved_job_owner_state(runtime, prefix, schema):
    def resolve(kind, owner_id):
        store = getattr(runtime, "store", None)
        if kind != "operation" or store is None or not isinstance(owner_id, str):
            return "unknown"
        try:
            snapshot = store.load(prefix + owner_id, include_deleted=True)
        except Exception as error:  # noqa: BLE001 - no record, or unreadable: unknown, which keeps the item
            _note_owner_error(error)
            return "unknown"
        if snapshot.document_schema != schema:
            return "unknown"
        if snapshot.deleted:
            return "ended"  # forget: the owner removed its references first; a deleted record never resumes.
        if getattr(runtime, "_active", None) == owner_id:
            return "active"
        return "ended" if snapshot.document.get("state") == "completed" else "active"
    return resolve


def creator_production_owner_state(runtime):
    """Owner state of creator productions (piece 4): their input pins (creator_production._pin_inputs, owner kind
    operation, owner id the production id). Its durable record is the production's job document, production:<id>
    (schema agent-rocko.creator-production). Read 2026-11-23: completed is ended (resume never launches a completed
    production again; it can only wake the delivery of its notice, which reads no media); a deleted record is ended
    (forget, which removes these pins before it deletes the record); the production running in this process and every
    other saved state (pending, running, awaiting_review, speech_paused, paused, cleanup_required) are active, since
    resume or approve can run them again; no record at all: unknown."""
    return _saved_job_owner_state(runtime, "production:", "agent-rocko.creator-production")


def speech_batch_owner_state(runtime):
    """Owner state of timeline speech batches (piece 4): their result pins (vme_speech_runtime._retain, owner kind
    operation, owner id the batch id). Its durable record is the batch's job document, speech-batch:<id> (schema
    agent-rocko.vme-speech-batch). Read 2026-11-23: completed is ended (resume returns its status and never runs it
    again); a deleted record is ended (forget removes these pins before it deletes the record); the batch running in
    this process and every other saved state (pending, running, placing, paused, project_conflict) are active, since
    resume can run them again; no record at all: unknown."""
    return _saved_job_owner_state(runtime, "speech-batch:", "agent-rocko.vme-speech-batch")


def combine_owner_states(*readers):
    """One reader over several: active wins, then unreadable DB (fail closed: unknown), then ended, else unknown."""
    def resolve(kind, owner_id):
        answers = set()
        busy = False
        unreadable = False
        for reader in readers:
            prev_busy = getattr(_owner_probe_tls, "busy", False)
            prev_unreadable = getattr(_owner_probe_tls, "unreadable", False)
            _owner_probe_tls.busy = False
            _owner_probe_tls.unreadable = False
            try:
                answers.add(reader(kind, owner_id))
            except Exception as error:  # noqa: BLE001
                _note_owner_error(error)
                unreadable = True
                answers.add("unknown")
            busy |= getattr(_owner_probe_tls, "busy", False)
            unreadable |= getattr(_owner_probe_tls, "unreadable", False)
            _owner_probe_tls.busy = prev_busy or busy
            _owner_probe_tls.unreadable = prev_unreadable or unreadable
        if "active" in answers:
            return "active"
        if unreadable:
            return "unknown"
        return "ended" if "ended" in answers else "unknown"
    return resolve


def _fresh(owner_state, *, on_busy=None):
    """The reader as given, its answers checked; asked again on every call (apply reads each owner just before the
    store step)."""
    def resolve(kind, owner_id):
        prev_busy = getattr(_owner_probe_tls, "busy", False)
        prev_unreadable = getattr(_owner_probe_tls, "unreadable", False)
        _owner_probe_tls.busy = False
        _owner_probe_tls.unreadable = False
        try:
            answer = "unknown" if owner_state is None else owner_state(kind, owner_id)
        except Exception as error:  # noqa: BLE001
            _note_owner_error(error)
            answer = "unknown"
        saw_busy = getattr(_owner_probe_tls, "busy", False)
        _owner_probe_tls.busy = prev_busy
        _owner_probe_tls.unreadable = prev_unreadable
        if saw_busy and on_busy is not None:
            on_busy()
        return answer if answer in ("ended", "active", "unknown") else "unknown"
    return resolve


def _cached(owner_state, *, on_busy=None):
    """For one inventory or plan pass only (apply never caches: _fresh)."""
    seen: dict = {}
    read = _fresh(owner_state, on_busy=on_busy)

    def resolve(kind, owner_id):
        key = (kind, owner_id)
        if key not in seen:
            answer = read(kind, owner_id)
            if len(seen) >= MAX_OWNERS:
                return answer
            seen[key] = answer
        return seen[key]
    return resolve


def _media_reasons(row, resolve, now_ns):
    """The store's own rule (release_finished_generation), read ahead for planning; the store checks again."""
    from .product_artifacts import GENERATION_KEEP_REASONS
    reasons = set()
    if row.get("imported"):
        reasons.add("imported")
    if row["references"] is None:
        reasons.add("references_over_bound")
    else:
        if not any(kind in ("operation", "job") for kind, _owner, _until in row["references"]):
            reasons.add("no_generation_record")
        for kind, owner_id, until in row["references"]:
            if kind == "curation":
                reasons.add("pinned")
            elif kind in ("operation", "job"):
                if until is not None and until > now_ns:
                    reasons.add("retained")
                else:
                    state = resolve(kind, owner_id)
                    if state != "ended":
                        reasons.add("owner_active" if state == "active" else "owner_unknown")
            elif kind in ("project", "canvas", "component", "system"):
                reasons.add(kind)
            else:
                reasons.add("unknown_reference")
    if row["curated"]:
        reasons.add("curated")
    if row["lineage_parent"]:
        reasons.add("lineage_parent")
    return sorted(reasons, key=lambda name: (GENERATION_KEEP_REASONS.index(name)
                                             if name in GENERATION_KEEP_REASONS else 99, name))


# --- Filesystem helpers ---------------------------------------------------------------------------------------------

def _used(info) -> int:
    blocks = getattr(info, "st_blocks", None)
    return blocks * 512 if blocks else info.st_size


class _Volume:
    """The state root's device and the mount table, read once per call."""

    def __init__(self, state_root: Path, mountinfo):
        self.root = state_root
        info = os.lstat(state_root)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise StorageCleanupConflict("the state root is not a real folder")
        self.device = info.st_dev
        self.identity = [info.st_dev, info.st_ino]
        self.mounts = _mount_points(mountinfo)

    def other(self, path, info) -> bool:
        return info.st_dev != self.device or bool(self.mounts and os.path.realpath(path) in self.mounts)


def _kind(mode) -> str:
    return "d" if stat.S_ISDIR(mode) else "f" if stat.S_ISREG(mode) else "l" if stat.S_ISLNK(mode) else "o"


def _note_listing(listing, relative, detail):
    listing.update(json.dumps([relative, _kind(detail.st_mode), detail.st_size, detail.st_mtime_ns,
                               detail.st_ino]).encode("utf-8") + b"\n")


def _measure(path: Path, volume: _Volume, deadline, *, entries=MEASURE_ENTRIES):
    """Bytes on disk, newest modification time, whether a database-named entry is inside, and listing_sha256: a digest
    over the bounded listing itself (each entry's relative name, type, size, modification time in ns and inode, the
    entry itself first, each folder's names in sorted order). Metadata only, no link followed, no other volume entered.
    complete False when cut by the entry bound, the deadline or another volume."""
    result = {"bytes": 0, "complete": True, "newest_ns": 0, "database_names": False, "entries": 0,
              "listing_sha256": None}
    try:
        info = os.lstat(path)
    except OSError:
        result["complete"] = False
        return result
    listing = hashlib.sha256()

    _note_listing(listing, "", info)
    result["bytes"], result["newest_ns"] = _used(info), info.st_mtime_ns
    if stat.S_ISDIR(info.st_mode):
        seen, pending = 0, [""]
        try:
            while pending:
                relative = pending.pop()
                names = []
                with os.scandir(os.path.join(str(path), relative) if relative else str(path)) as inside:
                    for item in inside:
                        if seen + len(names) + 1 > entries or deadline():
                            result["complete"] = False
                            return result
                        names.append(item.name)
                names.sort()
                for name in reversed(names):
                    seen += 1
                    if seen > entries or deadline():
                        result["complete"] = False
                        return result
                    result["entries"] = seen
                    if DATABASE.search(name):
                        result["database_names"] = True
                    child = f"{relative}/{name}" if relative else name
                    full = os.path.join(str(path), child)
                    detail = os.lstat(full)  # Also the inode and device on Windows, where DirEntry has neither.
                    _note_listing(listing, child, detail)
                    result["bytes"] += _used(detail)
                    result["newest_ns"] = max(result["newest_ns"], detail.st_mtime_ns)
                    if stat.S_ISDIR(detail.st_mode) and not _junction(full):
                        if volume.other(full, detail):
                            result["complete"] = False
                        else:
                            pending.append(child)
        except OSError:
            result["complete"] = False
    result["listing_sha256"] = listing.hexdigest()
    return result


def _junction(full) -> bool:
    return bool(getattr(os.path, "isjunction", None) and os.path.isjunction(full))


# Size-only walks (Wave 5): folder_size needs bytes, entries and complete only, so it skips _measure's sort, second
# lstat, listing digest and database-name search. A subtree cache may carry the sizes of settled folders from one walk
# to the next. Only these folders (relative to the state root) are cached: content-addressed builds, update bundles
# and CLI job areas (cli-jobs/<experiment>/<capsule>) with no running marker. A folder's own (device, inode, mtime)
# changes only when its direct entries change, not on a write deeper down, so a subtree is stored only when complete
# and untouched for SIZE_CACHE_SETTLED_NS, and reused for at most SIZE_CACHE_MAX_AGE_NS. Tradeoff: a write deep
# inside a settled, ended job area can show the old size until then; the figure is a displayed size, never a plan.
SIZE_CACHE_FOLDERS = (("self-build", "builds", "sha256", "*"), ("application-updates", "*"), ("cli-jobs", "*", "*"))
SIZE_CACHE_SETTLED_NS = 3600 * 1_000_000_000
SIZE_CACHE_MAX_AGE_NS = 7 * DAY_NS
SIZE_CACHE_MAX = 50_000  # Folders one cache remembers.


def _size_cached_folder(parts) -> bool:
    return any(len(pattern) == len(parts) and all(want in ("*", part) for want, part in zip(pattern, parts))
               for pattern in SIZE_CACHE_FOLDERS)


def _running_job_areas(jobs_root) -> set:
    """(experiment, capsule) of every job area with a running marker (cli_job_fabric._begin_run's name)."""
    try:
        names = os.listdir(os.path.join(os.fspath(jobs_root), "running"))
    except OSError:
        return set()
    return {tuple(name.split("-")[:2]) for name in names if name.count("-") >= 2}


class _SizeWalk:
    def __init__(self, volume, deadline, entries, cache, busy, now_ns):
        self.volume, self.deadline, self.limit, self.cache, self.busy = volume, deadline, entries, cache, busy
        self.now_ns = now_ns
        self.seen = self.bytes = self.newest_ns = self.reused = 0
        self.complete, self.stopped = True, False
        self.visited: set = set()

    def folder(self, top: str, parts: tuple) -> None:
        """Count everything inside top (top itself is counted by its parent)."""
        pending = [(top, parts)]
        while pending and not self.stopped:
            here, here_parts = pending.pop()
            try:
                with os.scandir(here) as inside:
                    for item in inside:
                        if self.seen + 1 > self.limit or self.deadline():
                            self.complete, self.stopped = False, True
                            return
                        self.seen += 1
                        detail = item.stat(follow_symlinks=False)
                        self.bytes += _used(detail)
                        self.newest_ns = max(self.newest_ns, detail.st_mtime_ns)
                        if not stat.S_ISDIR(detail.st_mode) or item.is_symlink() or _junction(item.path):
                            continue
                        if not detail.st_dev:  # Windows DirEntry has no device or inode: ask for them.
                            detail = os.lstat(item.path)
                            if not stat.S_ISDIR(detail.st_mode):
                                continue
                        if self.volume.other(item.path, detail):
                            self.complete = False
                            continue
                        child = (*here_parts, item.name)
                        if self.cache is not None and _size_cached_folder(child):
                            self.subtree(item.path, child, detail)
                            if self.stopped:
                                return
                        else:
                            pending.append((item.path, child))
            except OSError:
                self.complete = False

    def subtree(self, full: str, parts: tuple, detail) -> None:
        name = "/".join(parts)
        self.visited.add(name)
        key = [detail.st_dev, detail.st_ino, detail.st_mtime_ns]
        hit = self.cache.get(name)
        busy = parts[0] == "cli-jobs" and tuple(parts[1:]) in self.busy
        if (hit is not None and not busy and detail.st_ino and hit["key"] == key
                and 0 <= self.now_ns - hit["at_ns"] < SIZE_CACHE_MAX_AGE_NS):
            if self.seen + hit["entries"] > self.limit:
                self.complete, self.stopped = False, True
                return
            self.seen += hit["entries"]
            self.bytes += hit["bytes"]
            self.newest_ns = max(self.newest_ns, hit["newest_ns"])
            self.reused += 1
            return
        outer = (self.seen, self.bytes, self.newest_ns, self.complete)
        self.newest_ns, self.complete = 0, True
        self.folder(full, parts)
        inner_newest, inner_complete = self.newest_ns, self.complete and not self.stopped
        self.newest_ns, self.complete = max(outer[2], inner_newest), outer[3] and self.complete
        settled = self.now_ns - max(inner_newest, detail.st_mtime_ns) >= SIZE_CACHE_SETTLED_NS
        if inner_complete and settled and not busy and detail.st_ino and (name in self.cache
                                                                          or len(self.cache) < SIZE_CACHE_MAX):
            self.cache[name] = {"key": key, "bytes": self.bytes - outer[1], "entries": self.seen - outer[0],
                                "newest_ns": inner_newest, "at_ns": self.now_ns}
        else:
            self.cache.pop(name, None)


def _measure_size_only(path: Path, volume: _Volume, deadline, *, entries=MEASURE_ENTRIES, subdir_cache=None,
                       parts=(), busy=frozenset(), now_ns=None) -> dict:
    """{bytes, complete, entries, reused}: _measure's bytes, entries and complete, metadata only, no link or junction
    followed, no other volume entered, cut by the same entry bound and deadline. parts: path's names under the state
    root, which say where subdir_cache (a dict kept by the caller) applies (SIZE_CACHE_FOLDERS)."""
    result = {"bytes": 0, "complete": True, "entries": 0, "reused": 0}
    try:
        info = os.lstat(path)
    except OSError:
        result["complete"] = False
        return result
    result["bytes"] = _used(info)
    if not stat.S_ISDIR(info.st_mode):
        return result
    walk = _SizeWalk(volume, deadline, entries, subdir_cache, busy, time.time_ns() if now_ns is None else now_ns)
    walk.folder(os.fspath(path), tuple(parts))
    if subdir_cache is not None and walk.complete and parts:
        prefix = "/".join(parts) + "/"
        for name in [name for name in subdir_cache if name.startswith(prefix) and name not in walk.visited]:
            del subdir_cache[name]  # Gone since the last walk.
    result.update(bytes=result["bytes"] + walk.bytes, complete=walk.complete, entries=walk.seen, reused=walk.reused)
    return result


# Folder removal through directory handles only (rework 1, finding 5). Each folder is opened relative to its parent's
# handle with O_NOFOLLOW | O_DIRECTORY, listed through its own handle, and its entries removed with dir_fd, so a name
# swapped for a link between the listing and the removal is never followed: the open fails, or unlink removes the link
# itself. The parent of each planned entry is opened the same way from the state root's own handle and kept open, and
# the entry is checked and removed through it (rework 2), so a parent renamed and replaced by a link after its check is
# never followed either. Windows has none of these calls with dir_fd; there nothing on disk is removed at all.
FD_REMOVAL = (hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY") and os.open in os.supports_dir_fd
              and os.unlink in os.supports_dir_fd and os.rmdir in os.supports_dir_fd
              and os.stat in os.supports_dir_fd and os.scandir in os.supports_fd)
MAX_REMOVE_DEPTH = 128  # Folders deeper than this are left (one open handle per level).


def _open_folder(name, parent_fd, device):
    """A handle on the folder ``name`` in ``parent_fd``, or None when it is no longer a real folder on this device."""
    try:
        handle = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                         dir_fd=parent_fd)
    except OSError:
        return None  # A link (ELOOP), no longer a folder (ENOTDIR) or gone.
    if os.fstat(handle).st_dev != device:
        os.close(handle)
        return None
    return handle


def _folder_names_match(handle, names, deadline):
    remaining = set(names)
    with os.scandir(handle) as inside:
        for item in inside:
            if deadline() or item.name not in remaining:
                return False
            remaining.remove(item.name)
    return not remaining and not deadline()


def _measure_folder_fd(top, top_info, real_path, volume, deadline, *, entries=None):
    """Measure the open job copy in plan order and collect the entries eligible for removal."""
    limit = MEASURE_ENTRIES if entries is None else entries
    result = {"bytes": _used(top_info), "complete": False, "newest_ns": top_info.st_mtime_ns,
              "database_names": False, "entries": 0, "listing_sha256": None}
    listing = hashlib.sha256()
    _note_listing(listing, "", top_info)
    manifest = []
    seen = 0

    def walk(handle, relative, folder_path, folder_manifest, depth):
        nonlocal seen
        if depth > MAX_REMOVE_DEPTH or deadline() or folder_path in volume.mounts:
            return False
        names = []
        with os.scandir(handle) as inside:
            for item in inside:
                if seen + len(names) + 1 > limit or deadline():
                    return False
                names.append(item.name)
        names.sort()
        # Match the path walk: note siblings in reverse order, then visit their folders in forward order.
        for name in reversed(names):
            if deadline():
                return False
            detail = os.stat(name, dir_fd=handle, follow_symlinks=False)
            if detail.st_dev != volume.device:
                return False
            seen += 1
            result["database_names"] |= bool(DATABASE.search(name))
            result["bytes"] += _used(detail)
            result["newest_ns"] = max(result["newest_ns"], detail.st_mtime_ns)
            _note_listing(listing, f"{relative}{name}", detail)
            is_dir = stat.S_ISDIR(detail.st_mode)
            folder_manifest.append((name, is_dir, _identity(detail), [] if is_dir else None))
        for name, is_dir, identity, child_manifest in reversed(folder_manifest):
            if not is_dir:
                continue
            child_path = os.path.join(folder_path, name)
            if depth >= MAX_REMOVE_DEPTH or child_path in volume.mounts or deadline():
                return False
            child = _open_folder(name, handle, volume.device)
            if child is None:
                return False
            try:
                if _identity(os.fstat(child)) != identity or not walk(
                        child, f"{relative}{name}/", child_path, child_manifest, depth + 1):
                    return False
            finally:
                os.close(child)
        return _folder_names_match(handle, names, deadline)

    try:
        result["complete"] = walk(top, "", real_path, manifest, 1)
    except OSError:
        pass
    result["entries"] = seen
    if result["complete"]:
        result["listing_sha256"] = listing.hexdigest()
    return result, manifest


def _remove_validated_folder(handle, manifest, real_path, volume, deadline, depth):
    """Remove only measured entries through the open folder, returning bytes freed and any problem."""
    if depth > MAX_REMOVE_DEPTH:
        return 0, "too_deep"
    if deadline():
        return 0, "stopped_at_deadline"
    changed = "contents_changed_since_plan"
    freed = 0
    try:
        if not _folder_names_match(handle, (entry[0] for entry in manifest), deadline):
            return 0, changed
        for name, is_dir, identity, child_manifest in manifest:
            if deadline():
                return freed, "stopped_at_deadline"
            detail = os.stat(name, dir_fd=handle, follow_symlinks=False)
            if _identity(detail) != identity or stat.S_ISDIR(detail.st_mode) != is_dir:
                return freed, changed
            if is_dir:
                child_path = os.path.join(real_path, name)
                if child_path in volume.mounts:
                    return freed, changed
                child = _open_folder(name, handle, volume.device)
                if child is None:
                    return freed, changed
                try:
                    if _identity(os.fstat(child)) != identity:
                        return freed, changed
                    inner, problem = _remove_validated_folder(
                        child, child_manifest, child_path, volume, deadline, depth + 1)
                    freed += inner
                    if problem:
                        return freed, problem
                finally:
                    os.close(child)
                current = os.stat(name, dir_fd=handle, follow_symlinks=False)
                if _identity(current) != identity or not stat.S_ISDIR(current.st_mode):
                    return freed, changed
                os.rmdir(name, dir_fd=handle)
            else:
                os.unlink(name, dir_fd=handle)
            freed += _used(detail)
    except FileNotFoundError:
        return freed, changed
    except OSError:
        return freed, "not_all_removed"
    return freed, None


def _empty_folder(handle, real_path, volume, deadline, depth):
    """Remove everything inside the open folder ``handle``. Returns (bytes freed, problem or None)."""
    freed, problem = 0, None
    if depth > MAX_REMOVE_DEPTH:
        return 0, "too_deep"
    if deadline():
        return 0, "stopped_at_deadline"
    with os.scandir(handle) as inside:
        names = [item.name for item in inside]
    for name in names:
        try:
            detail = os.stat(name, dir_fd=handle, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(detail.st_mode):
            try:
                os.unlink(name, dir_fd=handle)  # A file or a link as itself, never its target.
                freed += _used(detail)
            except OSError:
                problem = problem or "not_all_removed"
            continue
        child_path = os.path.join(real_path, name)
        if detail.st_dev != volume.device or (volume.mounts and child_path in volume.mounts):
            problem = "other_volume_inside"
            continue
        child = _open_folder(name, handle, volume.device)
        if child is None:
            problem = problem or "changed_during_removal"
            continue
        try:
            if [os.fstat(child).st_dev, os.fstat(child).st_ino] != [detail.st_dev, detail.st_ino]:
                problem = problem or "changed_during_removal"
                continue
            inner, inner_problem = _empty_folder(child, child_path, volume, deadline, depth + 1)
        finally:
            os.close(child)
        freed += inner
        if inner_problem:
            problem = problem or inner_problem
            if inner_problem == "stopped_at_deadline":
                return freed, inner_problem
            continue
        try:
            os.rmdir(name, dir_fd=handle)
            freed += _used(detail)
        except OSError:
            problem = problem or "not_all_removed"
    return freed, problem


_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)


def _open_parent(volume: _Volume, parts):
    """A handle on <state root>/<parts...>: the state root opened with O_NOFOLLOW and checked to be the folder the call
    measured (its identity), then each name opened through the handle before it (_open_folder) and checked against the
    mount table. None when anything differs. The caller keeps it open while it checks and removes entries."""
    handle = os.open(volume.root, _DIR_FLAGS)
    if _identity(os.fstat(handle)) != volume.identity:
        os.close(handle)
        return None
    real = os.path.realpath(volume.root)
    for name in parts:
        real = os.path.join(real, name)
        child = None if volume.mounts and real in volume.mounts else _open_folder(name, handle, volume.device)
        os.close(handle)
        if child is None:
            return None
        handle = child
    return handle


def _remove_at(parent, name, expected, real_path, volume, deadline):
    """Remove the entry ``name`` of the open folder ``parent``: a file or link as itself (unlink with dir_fd, never its
    target), a real folder with what is inside it (_empty_folder). It must still be the planned entry (``expected``:
    its device and inode) when given. Returns (bytes freed, problem or None)."""
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return 0, "missing"
    if expected is not None and _identity(info) != expected:
        return 0, "changed_since_plan"
    if info.st_dev != volume.device:
        return 0, "other_volume"
    if not stat.S_ISDIR(info.st_mode):
        os.unlink(name, dir_fd=parent)
        return _used(info), None
    top = _open_folder(name, parent, volume.device)
    if top is None:
        return 0, "changed_since_plan"
    try:
        if _identity(os.fstat(top)) != _identity(info):
            return 0, "changed_since_plan"
        freed, problem = _empty_folder(top, real_path, volume, deadline, 1)
    finally:
        os.close(top)
    if problem:
        return freed, problem
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError:
        return freed, "not_all_removed"
    return freed + _used(info), None


def _remove_tree(path: Path, volume: _Volume, deadline, expected=None):
    """Remove one listed path under the state root through directory handles only (FD_REMOVAL): its parent is opened
    from the state root's handle and kept, and the entry is checked and removed through it (_remove_at). Another
    volume inside is never entered (the item is then left partly removed). Returns (bytes freed, problem)."""
    if not FD_REMOVAL:
        return 0, "removal_unsupported"
    parts = Path(os.path.relpath(path.parent, volume.root)).parts if path.parent != volume.root else ()
    if any(part in ("..", ".") for part in parts):
        return 0, "not_a_category_path"
    parent = _open_parent(volume, parts)
    if parent is None:
        return 0, "changed_since_plan"
    try:
        return _remove_at(parent, path.name, expected, os.path.join(os.path.realpath(path.parent), path.name),
                          volume, deadline)
    finally:
        os.close(parent)


def _identity(info):
    return [info.st_dev, info.st_ino]


# --- Category readers -----------------------------------------------------------------------------------------------

def _empty_row(category):
    return {"id": category, "title": TITLES[category], "cleanable": category in CLEANABLE,
            "count": 0, "bytes": 0, "size_complete": True, "would_free_count": 0, "would_free_bytes": 0,
            "protected": {}, **({"why_not_cleaned": INVENTORY_ONLY[category]} if category in INVENTORY_ONLY else {}),
            **({"about": ABOUT[category]} if category in ABOUT else {})}


def _protect(row, reason, size):
    entry = row["protected"].setdefault(reason, {"count": 0, "bytes": 0})
    entry["count"] += 1
    entry["bytes"] += size


def _generation(entry) -> bool:
    """Generated media by the store's rule: not a person's import, and some operation or job reference records the
    work that made or used it (more references than the scan bound: the store step decides)."""
    if entry["imported"]:
        return False
    refs = entry["references"]
    return refs is None or any(kind in ("operation", "job") for kind, _owner, _until in refs)


def _generated_bytes(store, deadline):
    """The generated part of the library, which a size cap is measured against; None when the pass was cut."""
    total = 0
    with store.generation_scan() as (_revision, _count, _bytes, scanned):
        for index, entry in enumerate(scanned):
            if index % 64 == 0 and deadline():
                return None
            if _generation(entry):
                total += entry["size_bytes"]
    return total


def _imported_reasons(entry):
    """release_imported's rule, read ahead for planning; the store checks again."""
    from .product_artifacts import IMPORT_MARK_OWNER
    reasons = []
    refs = entry["references"]
    if refs is None or any((kind, owner) != ("system", IMPORT_MARK_OWNER) for kind, owner, _until in refs):
        reasons.append("referenced")  # The import mark itself is not a hold (release_imported removes it).
    if entry["curated"]:
        reasons.append("curated")
    if entry["lineage_parent"]:
        reasons.append("lineage_parent")
    return reasons


def _media(store, categories, limits, settings, resolve, now_ns, deadline, rows, items, max_items, unowned, *,
           on_busy=None):
    """One generation_scan pass: stats into rows; with items a list, the planned media oldest first. Generated media
    goes to its family's row; a person's uploads and imports to media.imported; anything else (no generation record)
    only into ``unowned``."""
    if store is None:
        for category in categories:
            rows[category]["size_complete"] = False
            rows[category]["note"] = "no artifact store given"
        return False, False
    wanted = {MEDIA[category]: category for category in categories if category in MEDIA}
    families = {family: category for category, family in MEDIA.items()}
    truncated = complete = False
    capped = any(_rules(category, limits, settings)[1] is not None for category in wanted.values())
    before_items = 0 if items is None else len(items)
    before_unowned = None if unowned is None else dict(unowned)
    try:
        # Keeper fix 1: a size cap covers the whole generated library, oldest first, whatever the category. An item of a
        # category not asked for here that the cap (or the age) would take first still counts as gone, so the categories
        # asked for lose only what the one library-wide selection would take from them; the split is for reporting.
        running = _generated_bytes(store, deadline) if capped else 0
        if running is None:
            for category in categories:
                rows[category]["size_complete"] = False
            return False, True
        with store.generation_scan() as (_revision, _count, _library_bytes, scanned):
            complete = True
            for index, entry in enumerate(scanned):
                if index % 64 == 0 and deadline():
                    complete = False
                    break
                size = entry["size_bytes"]
                if entry["imported"]:
                    category = IMPORTED if IMPORTED in rows else None
                elif not _generation(entry):
                    if unowned is not None:
                        unowned["count"] += 1
                        unowned["bytes"] += size
                    continue
                else:
                    category = wanted.get(entry["category"])
                    if category is None and capped and entry["category"] in families:
                        other = families[entry["category"]]
                        if not _media_reasons(entry, resolve, now_ns):
                            age, cap = _rules(other, limits, settings)
                            if (age is not None and entry["created_at_ns"] < now_ns - age) or (
                                    cap is not None and running > cap):
                                running -= size
                        continue
                if category is None:
                    continue
                row = rows[category]
                row["count"] += 1
                row["bytes"] += size
                reasons = _imported_reasons(entry) if category == IMPORTED else _media_reasons(entry, resolve, now_ns)
                age, cap = _rules(category, limits, settings)  # No cap for media.imported: only older_than_days.
                if reasons:
                    _protect(row, reasons[0], size)
                    continue
                old = age is not None and entry["created_at_ns"] < now_ns - age
                over = cap is not None and running > cap
                if not (old or over):
                    _protect(row, "kept_by_settings" if limits is None else "not_selected_by_limits", size)
                    continue
                row["would_free_count"] += 1
                row["would_free_bytes"] += size
                if category != IMPORTED:
                    running -= size
                if items is not None:
                    if len(items) >= max_items:
                        truncated = True
                        continue
                    items.append({"category": category, "id": entry["artifact_id"], "bytes": size,
                                  "created_at_ns": entry["created_at_ns"], "why": "older_than" if old else "over_size"})
    except Exception as error:
        if not is_sqlite_busy(error):
            raise
        if on_busy is not None:
            on_busy()
        if items is not None:
            del items[before_items:]
        if unowned is not None and before_unowned is not None:
            unowned.clear()
            unowned.update(before_unowned)
        for category in categories:
            rows[category] = {**_empty_row(category), "size_complete": False,
                              "note": "artifact store busy; deferred"}
        return False, True
    if not complete:
        for category in categories:
            rows[category]["size_complete"] = False
    return complete, truncated


def _cache(state_root, volume, limits, settings, now_ns, deadline, row, items, max_items):
    root = state_root / "cli-job-cache"
    try:
        info = os.lstat(root)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or volume.other(root, info):
        row["size_complete"] = False
        row["note"] = "not a real folder on the state volume; not read"
        return False
    truncated = False
    age, _cap = _rules("cli-job-cache", limits, settings)
    for name in sorted(os.listdir(root)):
        if not _CACHE_NAME.fullmatch(name):
            continue
        if deadline():
            row["size_complete"] = False
            break
        path = root / name
        entry = os.lstat(path)
        measured = _measure(path, volume, deadline)
        size = measured["bytes"]
        row["count"] += 1
        row["bytes"] += size
        row["size_complete"] &= measured["complete"]
        if stat.S_ISLNK(entry.st_mode) or volume.other(path, entry):
            _protect(row, "not_a_real_folder", size)
            continue
        if age is None:
            _protect(row, "kept_by_settings" if limits is None else "not_selected_by_limits", size)
            continue
        used_ns = 0
        if name.endswith(".git"):
            try:
                used_ns = os.lstat(path / "ar-used").st_mtime_ns  # cli_job_copy_cache.USED_STAMP
            except OSError:
                used_ns = 0
            if age > 0 and now_ns - used_ns < age:
                _protect(row, "recently_used", size)
                continue
        else:
            used_ns = measured["newest_ns"]
            if age > 0 and now_ns - used_ns < age:
                _protect(row, "recently_used", size)
                continue
        row["would_free_count"] += 1
        row["would_free_bytes"] += size
        if items is not None:
            if len(items) >= max_items:
                truncated = True
                continue
            key = name[:16]
            paths = [f"cli-job-cache/{name}"] + ([f"cli-job-cache/{key}.json", f"cli-job-cache/{key}.lock"]
                                                  if name.endswith(".git") else [])
            items.append({"category": "cli-job-cache", "id": f"cli-job-cache/{name}", "paths": paths,
                          "bytes": size, "identity": _identity(entry), "used_ns": used_ns})
    return truncated


def _job_copy_name(path, area: Path, pattern):
    """The folder name a run row's recorded path names when that path is directly inside this area (checked by the
    area's two folder names: the record holds the owner's spelling of the state root), else None."""
    if not isinstance(path, str) or not path:
        return None
    name, parent = os.path.basename(path), os.path.dirname(path)
    if (pattern.fullmatch(name) is None or os.path.basename(parent) != area.name
            or os.path.basename(os.path.dirname(parent)) != area.parent.name):
        return None
    return name


def _capture_recorded(run, area: Path) -> bool:
    from .cli_job_fabric import CAPTURE_RECORD
    records = run.get("records")
    if not isinstance(records, str) or os.path.basename(records) != "records":
        return False
    job_root = _job_copy_name(os.path.dirname(records), area, _JOB_ROOT_NAME)
    if job_root is None:
        return False
    try:
        return stat.S_ISREG(os.lstat(area / job_root / "records" / CAPTURE_RECORD).st_mode)
    except OSError:
        return False


def _patch_held(run, area: Path) -> bool:
    """The run's own saved patch (cli_job_fabric._kept: records/diff.patch, set only when the file was there) is
    recorded, is still a regular file (_patch_there's rule, an error here counting as not there), and nothing on the
    row says it is incomplete: no diff_problem, no patch_older_than_failure, a byte count."""
    patch = run.get("patch")
    if (not isinstance(patch, str) or os.path.basename(patch) != "diff.patch" or type(run.get("patch_bytes")) is not int
            or run.get("patch_bytes") < 0 or "patch_older_than_failure" not in run or run["patch_older_than_failure"]
            or run.get("diff_problem")):
        return False
    records = os.path.dirname(patch)
    job_root = _job_copy_name(os.path.dirname(records), area, _JOB_ROOT_NAME)
    if job_root is None or os.path.basename(records) != "records":
        return False
    try:
        info = os.lstat(area / job_root / "records" / "diff.patch")
    except OSError:
        return False
    # 4b review: still the size _kept recorded (cli_job_fabric.py:682, the lstat size of this same file as saved), so
    # a patch truncated or replaced since does not count as holding the work.
    return stat.S_ISREG(info.st_mode) and info.st_size == run["patch_bytes"]


def _work_held(run, area: Path) -> bool:
    """Part 4b (review item 1): a copy may go only when its row shows the job's work is held elsewhere or there was
    none, from what the owner wrote on the row alone (older rows without these fields stay):
    - a review: cli_job_fabric binds review copies read-only and says "nothing to keep (a review changes no file)";
    - collected: work_in_project True and the capture whole (ok True, or capture.json in its records), with no
      finish_failed and no clash (code capture_clash or finish_clashes: the clashed files' change is only in the
      patch, so such a run goes by the patch rule);
    - a saved patch (_patch_held), which also covers "it had changed no file" (a whole patch of 0 bytes).
    Files the project ignores are in no patch and are never kept by the owner either ("N files it made that the project
    ignores were not kept", cli_job_fabric's end words), so ignored_files alone does not keep the copy."""
    from .cli_job_fabric import CAPTURE_CLASH
    if run.get("role") == "reviewer":
        return True
    if (run.get("work_in_project") is True and (run.get("ok") is True or _capture_recorded(run, area))
            and not run.get("finish_failed") and run.get("code") != CAPTURE_CLASH and not run.get("finish_clashes")):
        return True
    return _patch_held(run, area)


def _job_copy_verdicts(area: Path, state) -> dict:
    """{copy folder name: (reason it stays or None, ended_at_ns)} for every working copy the area's record names, by
    the owner's own rules (see the module note). A copy named by several rows stays when any of them keeps it."""
    runs = [run for run in state.get("runs", ()) if isinstance(run, dict)] if isinstance(state, dict) else []
    review = next((run for run in reversed(runs) if run.get("role") == "reviewer" and run.get("ok")
                   and "findings" in run), None)  # cli_job_fabric: the review the next review reads ("previous").
    read_next = None if review is None else _job_copy_name(review.get("copy"), area, _JOB_COPY_NAME)
    verdicts = {}
    for run in runs:
        name = _job_copy_name(run.get("copy"), area, _JOB_COPY_NAME)
        if name is None:
            continue
        ended_at = run.get("ended_at_ns")
        if run.get("ended") is not True:
            reason = "job_not_ended"
        elif type(ended_at) is not int or ended_at <= 0:
            reason = "no_end_time"
        elif (not run.get("ok") and run.get("work_in_project") is True and not run.get("finish_failed")
              and not _capture_recorded(run, area)):
            reason = "capture_not_finished"  # cli_job_fabric: the next round finishes it from this copy.
        elif name == read_next:
            reason = "read_by_next_review"
        elif not _work_held(run, area):
            reason = "work_not_saved"
        else:
            reason = None
        earlier = verdicts.get(name)
        if earlier is not None:
            reason = earlier[0] or reason or ("named_twice" if earlier[1] != ended_at else None)
        verdicts[name] = (reason, ended_at)
    return verdicts


def _real_folder(path: Path, volume) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not volume.other(path, info)


def _job_copies(state_root, volume, limits, settings, now_ns, deadline, row, items, max_items):
    root = state_root / "cli-jobs"
    if not os.path.lexists(root):
        return False
    if not _real_folder(root, volume):
        row["size_complete"] = False
        row["note"] = "not a real folder on the state volume; not read"
        return False
    from .cli_job_fabric import _read_state
    age, _cap = _rules(JOB_COPIES, limits, settings)
    truncated = False
    for first in sorted(os.listdir(root)):
        if _AREA_TOKEN.fullmatch(first) is None or not _real_folder(root / first, volume):
            continue
        for second in sorted(os.listdir(root / first)):
            area = root / first / second
            if _AREA_TOKEN.fullmatch(second) is None or not _real_folder(area, volume):
                continue
            names = sorted(name for name in os.listdir(area) if _JOB_COPY_NAME.fullmatch(name))
            if not names:
                continue
            try:
                verdicts, unread = _job_copy_verdicts(area, _read_state(area)), None
            except (OSError, ValueError):
                verdicts, unread = {}, "job_record_unreadable"
            for name in names:
                if deadline():
                    row["size_complete"] = False
                    return True
                path = area / name
                entry = os.lstat(path)
                measured = _measure(path, volume, deadline)
                size = measured["bytes"]
                row["count"] += 1
                row["bytes"] += size
                row["size_complete"] &= measured["complete"]
                reason, ended_at = verdicts.get(name, ("not_in_job_record", None))
                if not stat.S_ISDIR(entry.st_mode) or volume.other(path, entry):
                    reason = "not_a_real_folder"
                reason = unread or reason
                if reason is None and not measured["complete"]:
                    reason = "not_fully_measured"
                if reason is None and age is None:
                    reason = "kept_by_settings" if limits is None else "not_selected_by_limits"
                if reason is None and now_ns - ended_at < age:
                    reason = "recently_ended"
                if reason is not None:
                    _protect(row, reason, size)
                    continue
                row["would_free_count"] += 1
                row["would_free_bytes"] += size
                if items is not None:
                    if len(items) >= max_items:
                        truncated = True
                        continue
                    identity = f"cli-jobs/{first}/{second}/{name}"
                    items.append({"category": JOB_COPIES, "id": identity, "paths": [identity], "bytes": size,
                                  "identity": _identity(entry), "ended_at_ns": ended_at,
                                  "reviewed": _reviewed(measured)})
    return truncated


def _render_records(state_root: Path, deadline):
    """({sha256 of the operation id: that render record's facts}, unmatched) for every saved render, read whole through
    the owner's own store. unmatched: some record names no usable operation id, so it may own any file no other record
    names (no file is then an orphan). A record that fails the store's integrity check is unmatched too (its owner
    cannot be told); one whose stored id still names an operation also holds that operation's files as named twice, so
    they stay owner_unreadable. The healthy records around it still read. No store file: ({}, False) (no render ever
    ran here). Raises when the store cannot be opened or a page cannot be read in time."""
    path = state_root.joinpath(*RENDER_RECORDS)
    if not os.path.lexists(path):
        return {}, False
    from .job_document_store import MAX_JOB_DOCUMENT_ENUMERATION_PAGE, DurableJobDocumentStore
    from .vme_render_runtime import VME_RENDER_OPERATION_SCHEMA
    store = DurableJobDocumentStore(path)
    records: dict = {}
    unmatched = False
    cursor = None
    while True:
        if deadline():
            raise _Stop()
        page = store.enumerate_current_checked(after_document_id=cursor, document_schema=VME_RENDER_OPERATION_SCHEMA,
                                               limit=MAX_JOB_DOCUMENT_ENUMERATION_PAGE)
        for row in page:
            snapshot = row.snapshot
            if snapshot is None:
                # Fails its integrity check: it may own any file, so no file is an orphan (fail closed).
                unmatched = True
                document_id = row.document_id
                if isinstance(document_id, str) and document_id.startswith("vme-render:"):
                    op_id = document_id.removeprefix("vme-render:")
                    if op_id:
                        sha = hashlib.sha256(op_id.encode("utf-8")).hexdigest()
                        records[sha] = {"document_id": document_id, "state": None, "phase": None,
                                        "failure_code": None, "updated_at_ns": 0, "named_twice": True}
                        if len(records) > MAX_OWNERS:
                            raise _Stop()
                continue
            document = snapshot.document
            operation_id = document.get("operation_id")
            if not isinstance(operation_id, str) or not operation_id:
                unmatched = True  # Its temporary path cannot be told (the runtime would use str(...) of it).
                continue
            sha = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
            facts = {"document_id": snapshot.document_id, "state": document.get("state"),
                     "phase": document.get("execution_phase"), "failure_code": document.get("failure_code"),
                     "updated_at_ns": snapshot.updated_at_ns,
                     "named_twice": sha in records or snapshot.document_id != "vme-render:" + operation_id}
            records[sha] = facts
            if len(records) > MAX_OWNERS:
                raise _Stop()
        if len(page) < MAX_JOB_DOCUMENT_ENUMERATION_PAGE:
            return records, unmatched
        # The stored sort key: paging never loads the row it continues after (it may be the damaged one).
        next_cursor = getattr(page[-1], "cursor", None) or page[-1].document_id
        if next_cursor == cursor:
            return records, unmatched
        cursor = next_cursor


def _render_verdict(facts):
    """Why a render's kept temporaries stay, or None, by the render record (see the module note)."""
    if facts["named_twice"]:
        return "owner_unreadable"
    state, phase = facts["state"], facts["phase"]
    if state in _ENDED:
        return None
    if state == "indeterminate" and phase in (None, "recovery_required"):
        return None if facts["failure_code"] == _RENDER_REFUSED else "can_still_be_recovered"
    if state == "reserved" or (state == "indeterminate" and phase in _RENDER_BUSY_PHASES):
        return "render_running"
    return "owner_unreadable"


def _render_owner(records, unmatched, sha):
    """(the record's facts or None, why the item stays by its owner or None)."""
    facts = records.get(sha)
    if facts is None:
        return None, ("owner_unreadable" if unmatched else None)  # An unmatched record may be its owner.
    return facts, _render_verdict(facts)


def _render_entry(path: Path, info, volume, measured):
    """Why one of a render's two entries must stay, or None: the survey's rule, checked again at apply."""
    if stat.S_ISLNK(info.st_mode):
        return "symbolic_link"
    if volume.other(path, info):
        return "other_volume"
    if not (stat.S_ISDIR(info.st_mode) if path.name.endswith(".work") else stat.S_ISREG(info.st_mode)):
        return "not_a_render_file"
    if not measured["complete"]:
        return "not_fully_measured"  # Its contents cannot be recorded for apply to compare.
    return None


def _render_temporaries(state_root, volume, limits, settings, now_ns, deadline, row, items, max_items,
                        artifact_store):
    folder = state_root.joinpath(*RENDER_FOLDER)
    store_folder = getattr(artifact_store, "temporary_root", None)
    if store_folder is not None and Path(os.path.abspath(os.fspath(store_folder))) != folder:
        row["size_complete"] = False
        row["note"] = "the media library's temporary folder is not in the state folder; not read"
        return False
    if not os.path.lexists(folder):
        return False
    if not _real_folder(state_root / RENDER_FOLDER[0], volume) or not _real_folder(folder, volume):  # lstat: no link
        row["size_complete"] = False
        row["note"] = "not a real folder on the state volume; not read"
        return False
    groups: dict = {}
    for name in sorted(os.listdir(folder)):  # Listed before the records are read (module note).
        match = _RENDER_NAME.fullmatch(name)
        if match is not None:
            groups.setdefault(match.group(1), []).append(name)
    if not groups:
        return False
    try:
        (records, unmatched), unread = _render_records(state_root, deadline), None
    except Exception as error:  # noqa: BLE001 - records not read whole: every item stays
        if is_sqlite_busy(error):
            _note_busy(state_root)
        records, unmatched, unread = {}, False, "owner_unreadable"
    age, _cap = _rules(RENDER_TEMPORARIES, limits, settings)
    prefix = "/".join(RENDER_FOLDER) + "/"
    truncated = False
    for sha, names in sorted(groups.items()):
        if deadline():
            row["size_complete"] = False
            return True
        size, newest, identities, reviewed, reason, present = 0, 0, [], [], None, []
        for name in names:
            path = folder / name
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                continue
            measured = _measure(path, volume, deadline)
            size += measured["bytes"]
            newest = max(newest, measured["newest_ns"])
            row["size_complete"] &= measured["complete"]
            reason = reason or _render_entry(path, info, volume, measured)
            present.append(name)
            identities.append(_identity(info))
            reviewed.append(_reviewed(measured))
        if not present:
            continue
        row["count"] += 1
        row["bytes"] += size
        facts, owner_reason = _render_owner(records, unmatched, sha)
        reason = reason or unread or owner_reason
        since = newest if facts is None else facts["updated_at_ns"]
        if reason is None and age is None:
            reason = "kept_by_settings" if limits is None else "not_selected_by_limits"
        if reason is None and now_ns - since < age:
            reason = "recently_changed" if facts is None else "recently_ended"
        if reason is not None:
            _protect(row, reason, size)
            continue
        row["would_free_count"] += 1
        row["would_free_bytes"] += size
        if items is not None:
            if len(items) >= max_items:
                truncated = True
                continue
            items.append({"category": RENDER_TEMPORARIES, "id": f"{prefix}vme-render-{sha}",
                          "paths": [prefix + name for name in present], "identities": identities,
                          "reviewed": reviewed, "bytes": size,
                          "record": None if facts is None else facts["document_id"],
                          "record_updated_at_ns": None if facts is None else facts["updated_at_ns"]})
    return truncated


def _leftover_name(name):
    return name in LEFTOVER_FOLDERS or any(fnmatch.fnmatch(name, pattern) for pattern in LEFTOVER_PATTERNS)


def _leftover_check(path: Path, info, volume, measured):
    """Why this leftover must stay, or None. The fence-probe label holds only as harness_retention_preview gives it:
    a file with no database name, or a folder whose whole listing shows no database name."""
    if stat.S_ISLNK(info.st_mode):
        return "symbolic_link"
    if volume.other(path, info):
        return "other_volume"
    if path.name not in LEFTOVER_FOLDERS:
        if stat.S_ISDIR(info.st_mode):
            if not measured["complete"] or measured["database_names"]:
                return "not_a_known_leftover"
        elif not stat.S_ISREG(info.st_mode) or DATABASE.search(path.name):
            return "not_a_known_leftover"
    elif not stat.S_ISDIR(info.st_mode):
        return "not_a_known_leftover"
    return None


def _reviewed(measured):
    """What the plan saw inside a leftover, for apply to compare: entry count, bytes, newest modification time and the
    digest of the listing itself (rework 2: an older file rewritten in place at the same size changes its time and
    so the digest, though not the count, the bytes or always the newest time)."""
    return {"entries": measured["entries"], "bytes": measured["bytes"], "newest_ns": measured["newest_ns"],
            "listing_sha256": measured["listing_sha256"]}


def _leftovers(state_root, volume, limits, settings, now_ns, deadline, row, items, max_items):
    truncated = False
    age, _cap = _rules("test-leftovers", limits, settings)
    for name in sorted(os.listdir(state_root)):
        if not _leftover_name(name):
            continue
        if deadline():
            row["size_complete"] = False
            break
        path = state_root / name
        info = os.lstat(path)
        measured = _measure(path, volume, deadline)
        size = measured["bytes"]
        row["count"] += 1
        row["bytes"] += size
        row["size_complete"] &= measured["complete"]
        reason = _leftover_check(path, info, volume, measured)
        if reason is None and not measured["complete"]:
            reason = "not_fully_measured"  # Its contents cannot be recorded for apply to compare, so never planned.
        if reason is None and age is not None and age > 0 and now_ns - measured["newest_ns"] < age:
            reason = "recently_changed"
        if reason is None and age is None:
            reason = "kept_by_settings" if limits is None else "not_selected_by_limits"
        if reason is not None:
            _protect(row, reason, size)
            continue
        row["would_free_count"] += 1
        row["would_free_bytes"] += size
        if items is not None:
            if len(items) >= max_items:
                truncated = True
                continue
            items.append({"category": "test-leftovers", "id": name, "paths": [name], "bytes": size,
                          "identity": _identity(info), "reviewed": _reviewed(measured)})
    return truncated


def _folder_size(state_root, volume, category, deadline, row):
    path = state_root / FOLDER_OF[category]
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or volume.other(path, info):
        row["size_complete"] = False
        row["note"] = "a link or another volume; not read"
        return
    measured = _measure(path, volume, deadline)
    row["bytes"], row["size_complete"] = measured["bytes"], measured["complete"]


def folder_size(state_root, category, *, deadline_seconds, entries=MEASURE_ENTRIES, mountinfo=MOUNTINFO,
                clock=time.monotonic, subdir_cache=None) -> dict:
    """One measured-only folder's size in its own time and entry bound (storage-engine round 4): {bytes, complete,
    entries, seconds, note?}. complete False: bytes is a lower bound. Read only; metadata only. subdir_cache: a dict
    the caller keeps between calls so settled folders are not walked again (_measure_size_only)."""
    if category not in INVENTORY_ONLY:
        raise ValueError("folder_size measures only the measured-only folders")
    state_root = Path(os.path.abspath(os.fspath(state_root)))
    volume = _Volume(state_root, mountinfo)
    started = clock()

    def deadline():
        return clock() - started > deadline_seconds
    row = _empty_row(category)
    path = state_root / FOLDER_OF[category]
    measured = {"entries": 0}
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        info = None
    if info is not None:
        if stat.S_ISLNK(info.st_mode) or volume.other(path, info):
            row["size_complete"] = False
            row["note"] = "a link or another volume; not read"
        else:
            folder = FOLDER_OF[category]
            busy = _running_job_areas(path) if subdir_cache is not None and folder == "cli-jobs" else frozenset()
            measured = _measure_size_only(path, volume, deadline, entries=entries, subdir_cache=subdir_cache,
                                          parts=(folder,), busy=busy)
            row["bytes"], row["size_complete"] = measured["bytes"], measured["complete"]
    elapsed = clock() - started  # Infinite once a stop makes the clock read as passed.
    return {"bytes": row["bytes"], "complete": row["size_complete"], "entries": measured["entries"],
            "seconds": round(elapsed, 1) if 0 <= elapsed < float("inf") else None, **({"note": row["note"]} if "note" in row else {})}


def _survey(state_root, categories, limits, *, artifact_store, owner_state, settings, now_ns, deadline_seconds,
            mountinfo, clock, items, max_items):
    state_root = Path(os.path.abspath(os.fspath(state_root)))
    volume = _Volume(state_root, mountinfo)
    started = clock()

    def deadline():
        return clock() - started > deadline_seconds

    def on_busy():
        _note_busy(state_root)
    rows = {category: _empty_row(category) for category in categories}
    resolve = _cached(owner_state, on_busy=on_busy)
    truncated = False
    unowned = {"count": 0, "bytes": 0}
    media = [category for category in categories if category in MEDIA or category == IMPORTED]
    if media:
        complete, cut = _media(artifact_store, media, limits, settings, resolve, now_ns, deadline, rows, items,
                               max_items, unowned, on_busy=on_busy)
        truncated |= cut or not complete
    if "cli-job-cache" in rows:
        truncated |= _cache(state_root, volume, limits, settings, now_ns, deadline, rows["cli-job-cache"], items,
                            max_items)
    if JOB_COPIES in rows:
        truncated |= _job_copies(state_root, volume, limits, settings, now_ns, deadline, rows[JOB_COPIES], items,
                                 max_items)
    if RENDER_TEMPORARIES in rows:
        truncated |= _render_temporaries(state_root, volume, limits, settings, now_ns, deadline,
                                         rows[RENDER_TEMPORARIES], items, max_items, artifact_store)
    if "test-leftovers" in rows:
        truncated |= _leftovers(state_root, volume, limits, settings, now_ns, deadline, rows["test-leftovers"],
                                items, max_items)
    for category in categories:
        if category in INVENTORY_ONLY:
            _folder_size(state_root, volume, category, deadline, rows[category])
    if deadline():
        truncated = True
    return state_root, volume, rows, truncated, round(clock() - started, 1), unowned


def _categories(categories):
    if categories is None:
        return tuple(category for category in CATEGORIES if category not in CHOSEN_ONLY)
    if isinstance(categories, str) or not isinstance(categories, (list, tuple)) or not categories:
        raise ValueError("categories must be a non-empty list")
    unknown = [category for category in categories if category not in CATEGORIES]
    if unknown or len(set(categories)) != len(categories):
        raise ValueError("Unknown or repeated storage categories; known: " + ", ".join(CATEGORIES))
    return tuple(categories)


# --- The three calls ------------------------------------------------------------------------------------------------

def inventory(state_root, *, artifact_store=None, owner_state=None, settings=None, now_ns=None,
              deadline_seconds=DEFAULT_DEADLINE_SECONDS, mountinfo=MOUNTINFO, clock=time.monotonic,
              measure_folders=True) -> dict:
    """One row per category: size now, what the saved keep settings would free, what is protected and why. Read only;
    complete False when a bound cut it. measure_folders False (storage-engine round 4, the page's quick check): the
    measured-only folders are not walked here; their rows say measured False and the caller sizes them with
    folder_size(), each in its own small budget."""
    settings = read_keep_settings(state_root) if settings is None else settings
    now_ns = time.time_ns() if now_ns is None else now_ns
    surveyed = CATEGORIES if measure_folders else CLEANABLE
    root, _volume, rows, cut, seconds, unowned = _survey(
        state_root, surveyed, None, artifact_store=artifact_store, owner_state=owner_state, settings=settings,
        now_ns=now_ns, deadline_seconds=deadline_seconds, mountinfo=mountinfo, clock=clock, items=None,
        max_items=0)
    complete = not cut and all(row["size_complete"] for row in rows.values())
    for category in CATEGORIES:
        if category not in rows:
            rows[category] = {**_empty_row(category), "bytes": None, "size_complete": False, "measured": False}
    try:
        import shutil
        free = shutil.disk_usage(root).free
    except OSError:
        free = None
    return {"schema_version": 1, "categories": [rows[category] for category in CATEGORIES],
            "complete": complete, "seconds": seconds,
            "no_generation_record": {**unowned, "why": (
                "Library media no operation or job records making, and not an upload or import: in no category, "
                "never cleaned")},
            "settings": settings, "free_bytes": free, "freed_since_shrink": freed_since_shrink(root),
            "mutates": False}


def _review(basis, items):
    body = json.dumps({"basis": basis, "items": items}, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def plan(state_root, categories, limits=None, *, artifact_store=None, owner_state=None, settings=None, now_ns=None,
         max_items=MAX_PLAN_ITEMS, deadline_seconds=DEFAULT_DEADLINE_SECONDS, mountinfo=MOUNTINFO,
         clock=time.monotonic) -> dict:
    """The exact items that would go for these categories and limits, and the review hash apply() needs."""
    chosen = _categories(categories)
    limits = _limits(limits)
    if isinstance(max_items, bool) or not isinstance(max_items, int) or not 1 <= max_items <= MAX_PLAN_ITEMS:
        raise ValueError("max_items is out of range")
    if IMPORTED in chosen and (limits is None or limits["older_than_days"] is None):
        raise ValueError("media.imported is planned only on an explicit request with older_than_days")
    settings = (read_keep_settings(state_root) if settings is None else settings) if limits is None else None
    now_ns = time.time_ns() if now_ns is None else now_ns
    cleanable = tuple(category for category in chosen if category in CLEANABLE)
    items: list = []
    root, volume, rows, cut, seconds, _unowned = _survey(
        state_root, cleanable, limits, artifact_store=artifact_store, owner_state=owner_state,
        settings=settings or {}, now_ns=now_ns, deadline_seconds=deadline_seconds, mountinfo=mountinfo, clock=clock,
        items=items, max_items=max_items)
    basis = {"schema_version": 1, "state_root": str(root), "root_identity": volume.identity, "created_at_ns": now_ns,
             "categories": list(cleanable), "limits": limits}
    summary = {category: {"count": 0, "bytes": 0} for category in cleanable}
    for item in items:
        summary[item["category"]]["count"] += 1
        summary[item["category"]]["bytes"] += item["bytes"]
    return {"schema_version": 1, "basis": basis, "items": items, "review_sha256": _review(basis, items),
            "summary": summary, "total_count": len(items), "total_bytes": sum(item["bytes"] for item in items),
            "truncated": cut, "rows": [rows[category] for category in cleanable],
            "settings": settings, "settings_unreadable": limits is None and not (settings or {}).get("readable"),
            "not_cleanable": {category: INVENTORY_ONLY[category] for category in chosen if category in INVENTORY_ONLY},
            "seconds": seconds, "mutates": False}


def _checked_plan(state_root, plan_value, review_sha256, now_ns, volume):
    if not isinstance(review_sha256, str) or _SHA256.fullmatch(review_sha256) is None:
        raise ValueError("An exact storage plan review is required")
    if not isinstance(plan_value, dict) or not isinstance(plan_value.get("basis"), dict) or not isinstance(
            plan_value.get("items"), list):
        raise ValueError("The storage plan is malformed")
    basis, items = plan_value["basis"], plan_value["items"]
    try:
        actual = _review(basis, items)
    except (TypeError, ValueError) as exc:
        raise ValueError("The storage plan is malformed") from exc
    if actual != review_sha256:
        raise StorageCleanupConflict("The storage plan differs from the one reviewed; plan again")
    if basis.get("schema_version") != 1 or basis.get("state_root") != str(state_root) or (
            basis.get("root_identity") != volume.identity):
        raise StorageCleanupConflict("The storage plan belongs to another state root; plan again")
    if IMPORTED in basis.get("categories", ()) and (
            not isinstance(basis.get("limits"), dict) or basis["limits"].get("older_than_days") is None):
        raise ValueError("media.imported is applied only from an explicit request with older_than_days")
    created = basis.get("created_at_ns")
    if type(created) is not int or not 0 <= now_ns - created <= PLAN_MAX_AGE_NS:
        raise StorageCleanupConflict("The storage plan is too old; plan again")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or item.get("category") not in basis.get("categories", ()) or (
                item.get("category") not in CLEANABLE):
            raise ValueError("The storage plan lists an item outside its categories")
        key = (item["category"], item.get("id"))
        if key in seen:
            raise ValueError("The storage plan lists an item twice")
        seen.add(key)
    return basis, items


def _path_inside(state_root: Path, relative, category) -> Path:
    """A planned path, checked against its category's own names: never outside the category's folder."""
    if not isinstance(relative, str):
        raise ValueError("not_a_category_path")
    parts = relative.split("/")
    if category == "cli-job-cache":
        if (len(parts) != 2 or parts[0] != "cli-job-cache"
                or not re.fullmatch(r"[0-9a-f]{16}\.(git|part|json|lock)", parts[1])):
            raise ValueError("not_a_category_path")
    elif category == "test-leftovers":
        if len(parts) != 1 or parts[0] in ("", ".", "..") or not _leftover_name(parts[0]):
            raise ValueError("not_a_category_path")
    elif category == JOB_COPIES:
        if (len(parts) != 4 or parts[0] != "cli-jobs" or _AREA_TOKEN.fullmatch(parts[1]) is None
                or _AREA_TOKEN.fullmatch(parts[2]) is None or _JOB_COPY_NAME.fullmatch(parts[3]) is None):
            raise ValueError("not_a_category_path")
    elif category == RENDER_TEMPORARIES:
        if tuple(parts[:-1]) != RENDER_FOLDER or _RENDER_NAME.fullmatch(parts[-1]) is None:
            raise ValueError("not_a_category_path")
    else:
        raise ValueError("not_a_category_path")
    return state_root.joinpath(*parts)


def _store_outcome(result):
    if result["deleted"]:
        return {"deleted": True, "reason": "deleted", "freed_bytes": result["size_bytes"]}
    outcome = {"deleted": False, "reason": result["reason"], "reasons": result["reasons"]}
    if result["reason"] == "finished_earlier_deletion":
        outcome["freed_bytes"] = result.get("size_bytes", 0)  # The blob an interrupted earlier deletion left.
    return outcome


def _apply_media(store, item, resolve, *, on_busy=None):
    """One generated item. Its references are listed, then each owner is read now (no answer kept from an earlier
    item), then the store step reads every reference again in its own transaction. Owner state and the artifact store
    are separate stores, so an owner could change between its reading here and that transaction. That window is
    accepted: "ended" means the owner can neither run, resume nor be recovered again (the readers' rule), so it cannot
    start using the item in between; and a reference added in between by any other owner is not in owner_states, so
    the store step counts it unknown and keeps the item. No owner offers a lock that would close it."""
    if store is None:
        return {"deleted": False, "reason": "no_artifact_store"}
    from .product_artifacts import MAX_RELEASE_REFERENCES
    identity = item.get("id")
    try:
        references = store.references(identity, limit=MAX_RELEASE_REFERENCES)
        states = {(ref.owner_kind, ref.owner_id): resolve(ref.owner_kind, ref.owner_id)
                  for ref in references if ref.owner_kind in ("operation", "job")}
        result = store.release_finished_generation(identity, owner_states=states,
                                                   confirmation=f"release-finished:{identity}")
    except Exception as error:
        if is_sqlite_busy(error):
            if on_busy is not None:
                on_busy()
            return {"deleted": False, "reason": "database_busy"}
        raise
    return _store_outcome(result)


def _apply_imported(store, item, *, on_busy=None):
    if store is None:
        return {"deleted": False, "reason": "no_artifact_store"}
    identity = item.get("id")
    try:
        result = store.release_imported(identity, confirmation=f"release-imported:{identity}")
    except Exception as error:
        if is_sqlite_busy(error):
            if on_busy is not None:
                on_busy()
            return {"deleted": False, "reason": "database_busy"}
        raise
    return _store_outcome(result)


class _HandleLock:
    """The clone cache owner's lock (cli_job_copy_cache._locked: an exclusive flock on <key>.lock, the same inode as the
    name), taken through the kept parent handle, so the lock name is never resolved through a replaced folder."""

    def __init__(self, parent, name):
        self.parent, self.name, self.descriptor = parent, name, None

    def __enter__(self):
        import fcntl
        try:
            self.descriptor = os.open(self.name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                                      dir_fd=self.parent)
        except OSError:
            return False  # A link in the lock's place: not ours to take.
        try:
            fcntl.flock(self.descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        try:
            same = _identity(os.fstat(self.descriptor)) == _identity(
                os.stat(self.name, dir_fd=self.parent, follow_symlinks=False))
        except FileNotFoundError:
            same = False
        return same  # Removed or replaced under it: busy, as the owner treats it.

    def __exit__(self, *_exc):
        if self.descriptor is not None:
            os.close(self.descriptor)  # Closing releases the flock.


def _apply_cache(state_root, volume, item, deadline):
    paths = item.get("paths")
    if not isinstance(paths, list) or not paths or item.get("id") != paths[0]:
        raise ValueError("not_a_category_path")
    targets = [_path_inside(state_root, path, "cli-job-cache") for path in paths]
    main = targets[0]
    if not _CACHE_NAME.fullmatch(main.name) or (main.name.endswith(".git") and [t.name for t in targets[1:]] != [
            main.name[:16] + ".json", main.name[:16] + ".lock"]) or (main.name.endswith(".part") and len(targets) != 1):
        raise ValueError("not_a_category_path")
    if not FD_REMOVAL:
        return {"deleted": False, "reason": "removal_unsupported"}
    parent = _open_parent(volume, ["cli-job-cache"])
    if parent is None:
        return {"deleted": False, "reason": "changed_since_plan"}
    try:
        try:
            info = os.stat(main.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return {"deleted": False, "reason": "missing"}
        if _identity(info) != item.get("identity") or stat.S_ISLNK(info.st_mode):
            return {"deleted": False, "reason": "changed_since_plan"}
        from .cli_job_copy_cache import USED_STAMP
        key = main.name[:16]
        with _HandleLock(parent, key + ".lock") as held:
            if not held:
                return {"deleted": False, "reason": "in_use"}
            if main.name.endswith(".git"):
                folder = _open_folder(main.name, parent, volume.device)
                if folder is None:
                    return {"deleted": False, "reason": "changed_since_plan"}
                try:
                    used_ns = os.stat(USED_STAMP, dir_fd=folder, follow_symlinks=False).st_mtime_ns
                except OSError:
                    used_ns = 0
                finally:
                    os.close(folder)
                if used_ns != item.get("used_ns"):
                    return {"deleted": False, "reason": "used_since_plan"}
            freed, problem = _remove_at(parent, main.name, item.get("identity"),
                                        os.path.join(os.path.realpath(main.parent), main.name), volume, deadline)
            if not problem:
                for extra in targets[1:]:
                    try:
                        extra_info = os.stat(extra.name, dir_fd=parent, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if not stat.S_ISDIR(extra_info.st_mode):
                        os.unlink(extra.name, dir_fd=parent)  # A file or link as itself; the lock goes while held.
                        freed += _used(extra_info)
    finally:
        os.close(parent)
    if problem:
        return {"deleted": False, "reason": problem, "freed_bytes": freed}
    return {"deleted": True, "reason": "deleted", "freed_bytes": freed}


def _job_state_at(parent):
    """The area's record, by cli_job_fabric._read_state's rules, read through the area's own handle."""
    from .cli_job_fabric import MAX_STATE_BYTES
    try:
        descriptor = os.open("state.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    except FileNotFoundError:
        return {"copy": None, "runs": []}
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_STATE_BYTES:
            raise ValueError("job record is not a small regular file")
        chunks, left = [], MAX_STATE_BYTES + 1
        while left > 0:
            chunk = os.read(descriptor, min(left, 1 << 20))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
    finally:
        os.close(descriptor)
    state = json.loads(b"".join(chunks).decode("utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("runs"), list):
        raise ValueError("job record is malformed")
    return state


def _apply_job_copy(state_root, volume, item, deadline):
    """One ended job's working copy, under the area's own lock, its record read again through the area's handle."""
    paths = item.get("paths")
    if not isinstance(paths, list) or paths != [item.get("id")]:
        raise ValueError("not_a_category_path")
    target = _path_inside(state_root, paths[0], JOB_COPIES)
    if not FD_REMOVAL:
        return {"deleted": False, "reason": "removal_unsupported"}
    from .cli_job_fabric import _area_lock
    area, name = target.parent, target.name
    held = _area_lock(area)  # Kept while the lock is held (_area_lock's rule).
    if not held.lock.acquire(timeout=AREA_LOCK_SECONDS):
        return {"deleted": False, "reason": "in_use"}
    try:
        parent = _open_parent(volume, ["cli-jobs", area.parent.name, area.name])
        if parent is None:
            return {"deleted": False, "reason": "changed_since_plan"}
        try:
            try:
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return {"deleted": False, "reason": "missing"}
            if _identity(info) != item.get("identity") or not stat.S_ISDIR(info.st_mode):
                return {"deleted": False, "reason": "changed_since_plan"}
            try:
                verdict = _job_copy_verdicts(area, _job_state_at(parent)).get(name)
            except (OSError, ValueError):
                return {"deleted": False, "reason": "job_record_unreadable"}
            if verdict is None:
                return {"deleted": False, "reason": "not_in_job_record"}
            if verdict[0] is not None:
                return {"deleted": False, "reason": verdict[0]}
            if verdict[1] != item.get("ended_at_ns"):
                return {"deleted": False, "reason": "changed_since_plan"}
            changed = {"deleted": False, "reason": "contents_changed_since_plan"}
            reviewed = item.get("reviewed")
            if not isinstance(reviewed, dict):
                return changed
            top = _open_folder(name, parent, volume.device)
            if top is None:
                return changed
            try:
                top_info = os.fstat(top)
                if _identity(top_info) != item.get("identity"):
                    return changed
                real_path = os.path.join(os.path.realpath(volume.root), *target.relative_to(volume.root).parts)
                measured, manifest = _measure_folder_fd(top, top_info, real_path, volume, deadline)
                if not measured["complete"] or _reviewed(measured) != reviewed:
                    return changed
                freed, problem = _remove_validated_folder(top, manifest, real_path, volume, deadline, 1)
            finally:
                os.close(top)
            if not problem:
                try:
                    current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                    if _identity(current) != item.get("identity") or not stat.S_ISDIR(current.st_mode):
                        problem = "contents_changed_since_plan"
                    else:
                        os.rmdir(name, dir_fd=parent)
                        freed += _used(top_info)
                except FileNotFoundError:
                    problem = "contents_changed_since_plan"
                except OSError:
                    problem = "not_all_removed"
        finally:
            os.close(parent)
    finally:
        held.lock.release()
    if problem:
        return {"deleted": False, "reason": problem, "freed_bytes": freed}
    return {"deleted": True, "reason": "deleted", "freed_bytes": freed}


def _render_owner_now(state_root, sha, item, deadline):
    """Why the item must stay now, by the render records read again whole, or None."""
    try:
        records, unmatched = _render_records(state_root, deadline)
    except Exception as error:  # noqa: BLE001
        if is_sqlite_busy(error):
            _note_busy(state_root)
        return "owner_unreadable"
    facts, reason = _render_owner(records, unmatched, sha)
    if facts is None:
        return reason or (None if item.get("record") is None else "changed_since_plan")
    if facts["document_id"] != item.get("record"):
        return "changed_since_plan"  # An orphan whose operation id has a record again, or another record.
    return reason or (None if facts["updated_at_ns"] == item.get("record_updated_at_ns") else "changed_since_plan")


def _render_contents_now(targets, item, volume, deadline):
    """Why the item must stay now by what is on disk, or None: each entry still passes the survey's rule and measures
    as the preview measured it (the test-leftovers rule: entry count, bytes, newest modification time and the listing
    digest, which also holds each entry's type and inode), so a file added, rewritten or swapped since stays."""
    reviewed = item.get("reviewed")
    if not isinstance(reviewed, list) or len(reviewed) != len(targets):
        raise ValueError("not_a_category_path")
    for target, planned in zip(targets, reviewed):
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            continue  # Gone since: nothing of it to remove.
        measured = _measure(target, volume, deadline)
        if _render_entry(target, info, volume, measured) is not None or _reviewed(measured) != planned:
            return "changed_since_plan"
    return None


def _apply_render_temporary(state_root, volume, item, deadline):
    """One render's kept temporary output and work folder, its record and contents read again first; the record is
    not changed. The checks before removal only read, so they run (and keep what changed) on every platform."""
    paths, identities, identity = item.get("paths"), item.get("identities"), item.get("id")
    if (not isinstance(paths, list) or not 1 <= len(paths) <= 2 or len(set(map(str, paths))) != len(paths)
            or not isinstance(identities, list) or len(identities) != len(paths) or not isinstance(identity, str)):
        raise ValueError("not_a_category_path")
    targets = [_path_inside(state_root, path, RENDER_TEMPORARIES) for path in paths]
    sha = _RENDER_NAME.fullmatch(targets[0].name).group(1)  # _path_inside checked the name
    if identity != "/".join(RENDER_FOLDER) + "/vme-render-" + sha or any(
            target.name not in (f"vme-render-{sha}.mp4", f"vme-render-{sha}.work") for target in targets):
        raise ValueError("not_a_category_path")
    reason = _render_owner_now(state_root, sha, item, deadline) or _render_contents_now(targets, item, volume,
                                                                                         deadline)
    if reason is not None:
        return {"deleted": False, "reason": reason}
    if not FD_REMOVAL:
        return {"deleted": False, "reason": "removal_unsupported"}
    parent = _open_parent(volume, list(RENDER_FOLDER))
    if parent is None:
        return {"deleted": False, "reason": "changed_since_plan"}
    freed, problem, missing = 0, None, 0
    try:
        for target, expected in zip(targets, identities):  # Both still the planned entries, before either goes.
            try:
                if _identity(os.stat(target.name, dir_fd=parent, follow_symlinks=False)) != expected:
                    return {"deleted": False, "reason": "changed_since_plan"}
            except FileNotFoundError:
                pass
        for target, expected in zip(targets, identities):
            # The planned entry itself (device and inode) through the folder's handle; a link is never followed.
            removed, trouble = _remove_at(parent, target.name, expected,
                                          os.path.join(os.path.realpath(target.parent), target.name), volume,
                                          deadline)
            freed += removed
            if trouble == "missing":
                missing += 1
            elif trouble:
                problem = problem or trouble
    finally:
        os.close(parent)
    if problem:
        return {"deleted": False, "reason": problem, "freed_bytes": freed}
    if missing == len(targets):
        return {"deleted": False, "reason": "missing"}
    return {"deleted": True, "reason": "deleted", "freed_bytes": freed}


def _apply_leftover(state_root, volume, item, deadline):
    paths = item.get("paths")
    if not isinstance(paths, list) or paths != [item.get("id")]:
        raise ValueError("not_a_category_path")
    target = _path_inside(state_root, paths[0], "test-leftovers")
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        return {"deleted": False, "reason": "missing"}
    if _identity(info) != item.get("identity"):
        return {"deleted": False, "reason": "changed_since_plan"}
    measured = _measure(target, volume, deadline)
    reason = _leftover_check(target, info, volume, measured)
    if reason is not None:
        return {"deleted": False, "reason": reason}
    if not measured["complete"] or _reviewed(measured) != item.get("reviewed"):
        # Something was added, removed or written inside since the plan (or it can no longer be measured whole).
        # A change after this measurement and before the removal below is not seen; the walk is short.
        return {"deleted": False, "reason": "contents_changed_since_plan"}
    freed, problem = _remove_tree(target, volume, deadline, expected=item.get("identity"))
    if problem:
        return {"deleted": False, "reason": problem, "freed_bytes": freed}
    return {"deleted": True, "reason": "deleted", "freed_bytes": freed}


def apply(state_root, plan_value, review_sha256, *, artifact_store=None, owner_state=None, log=None, now_ns=None,
          deadline_seconds=None, mountinfo=MOUNTINFO, clock=time.monotonic, stop_check=None, totals=None) -> dict:
    """Remove exactly the reviewed plan's items, each checked again now. See the module note.

    Rework 3: stop_check (a callable) is asked before each item, never during one; once it answers True the rest are
    not done (not_done_stopped) and the answer says stopped. What each item frees is added to the freed counter as
    soon as it is removed, so a run cut short still counts what it did. totals, when given, is the caller's dict that
    receives the per-category totals as they grow (so a caller can record a run that ended in an error)."""
    state_root = Path(os.path.abspath(os.fspath(state_root)))
    volume = _Volume(state_root, mountinfo)
    now_ns = time.time_ns() if now_ns is None else now_ns
    basis, items = _checked_plan(state_root, plan_value, review_sha256, now_ns, volume)
    started = clock()

    def deadline():
        return deadline_seconds is not None and clock() - started > deadline_seconds

    def on_busy():
        _note_busy(state_root)
    resolve = _fresh(owner_state, on_busy=on_busy)  # Read again for every item (finding 3): nothing is cached across items.
    totals = {} if totals is None else totals
    totals.update({category: {"deleted": 0, "freed_bytes": 0, "kept": {}, "failed": {}, "not_done": 0}
                   for category in basis["categories"]})
    results = []
    stopped = False
    counter, counter_problem = None, None
    for item in items:
        category = item["category"]
        total = totals[category]
        if not stopped and stop_check is not None and stop_check():
            stopped = True
        if stopped or deadline():
            total["not_done"] += 1
            results.append({"category": category, "id": item.get("id"), "deleted": False,
                            "reason": "not_done_stopped" if stopped else "not_done_deadline"})
            continue
        try:
            if category in MEDIA:
                outcome = _apply_media(artifact_store, item, resolve, on_busy=on_busy)
            elif category == IMPORTED:
                outcome = _apply_imported(artifact_store, item, on_busy=on_busy)
            elif category == "cli-job-cache":
                outcome = _apply_cache(state_root, volume, item, deadline)
            elif category == JOB_COPIES:
                outcome = _apply_job_copy(state_root, volume, item, deadline)
            elif category == RENDER_TEMPORARIES:
                outcome = _apply_render_temporary(state_root, volume, item, deadline)
            else:
                outcome = _apply_leftover(state_root, volume, item, deadline)
        except Exception as error:  # noqa: BLE001 - one failed item never stops the rest
            word = str(error) if isinstance(error, ValueError) and str(error) == "not_a_category_path" else (
                type(error).__name__)
            total["failed"][word] = total["failed"].get(word, 0) + 1
            results.append({"category": category, "id": item.get("id"), "deleted": False, "reason": "failed",
                            "error": word})
            continue
        freed_now = outcome.get("freed_bytes", 0)
        total["freed_bytes"] += freed_now
        if outcome["deleted"]:
            total["deleted"] += 1
        else:
            total["kept"][outcome["reason"]] = total["kept"].get(outcome["reason"], 0) + 1
        results.append({"category": category, "id": item.get("id"), **outcome})
        if freed_now:  # Counted at once (rework 3): a run cut short still counts what it removed.
            try:
                counter, problem = _add_freed(state_root, {category: freed_now}, now_ns)
                counter_problem = counter_problem or problem
            except Exception as error:  # noqa: BLE001 - the counter never fails apply: the results stand
                counter_problem = f"counter_not_written:{type(error).__name__}"
    freed = sum(total["freed_bytes"] for total in totals.values())
    if counter is None or counter_problem:
        counter = freed_since_shrink(state_root)
    for category, total in totals.items():
        _log_row(log, category, total, review_sha256)
    return {"schema_version": 1, "review_sha256": review_sha256, "results": results, "categories": totals,
            "freed_bytes": freed, "freed_since_shrink": counter, "counter_problem": counter_problem,
            "stopped": stopped, "seconds": round(clock() - started, 1), "mutates": True}


# --- The freed counter and the log ----------------------------------------------------------------------------------

_COUNTER_FIELDS = ("freed_bytes", "since_ns", "updated_at_ns", "by_category")
_COUNTER_MAX = (1 << 63) - 1


def _counter_value(value):
    """The whole counter checked before any of it is used: the value, or None when any part is wrong."""
    def count(number):
        return type(number) is int and 0 <= number <= _COUNTER_MAX

    def stamp(number):
        return number is None or count(number)
    if not isinstance(value, dict) or value.get("schema_version") != 1 or not count(value.get("freed_bytes")):
        return None
    if not stamp(value.get("since_ns")) or not stamp(value.get("updated_at_ns")):
        return None
    if not stamp(value.get("reset_at_ns")) or value.get("reset_reason") not in (None, "unreadable"):
        return None
    categories = value.get("by_category", {})
    if not isinstance(categories, dict) or len(categories) > 64 or not all(
            isinstance(name, str) and len(name) <= 64 and count(freed) for name, freed in categories.items()):
        return None
    return value


def freed_since_shrink(state_root) -> dict:
    """The counter as saved: {freed_bytes, since_ns, updated_at_ns, by_category} (and reset_at_ns when a bad file was
    replaced); zero when absent; readable False when it cannot be read or any part of it is wrong (the guardian then
    decides from the disk sizes alone)."""
    path = Path(state_root) / FREED_COUNTER
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return {"readable": True, "freed_bytes": 0, "since_ns": None, "updated_at_ns": None, "by_category": {}}
    except OSError:
        return {"readable": False}
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
            raise ValueError("not a small regular file")
        value = _counter_value(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, UnicodeError):
        return {"readable": False}
    if value is None:
        return {"readable": False}
    return _counter_view(value)


def _counter_view(value):
    view = {"readable": True, **{key: value.get(key) for key in _COUNTER_FIELDS}}
    view["by_category"] = dict(view["by_category"] or {})
    if value.get("reset_at_ns") is not None:
        view["reset_at_ns"] = value["reset_at_ns"]
    return view


class CounterBusy(OSError):
    """The freed counter's lock could not be had within COUNTER_LOCK_SECONDS; this item's bytes are not counted."""


COUNTER_LOCK_SECONDS = 2.0  # Keeper fix 4: the counter's locks are never waited on for longer than this.


def _flock_bounded(descriptor, seconds):
    try:
        import fcntl
    except ImportError:
        return
    ends = time.monotonic() + seconds
    while True:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= ends:
                raise CounterBusy("the freed counter is locked by another process") from None
            time.sleep(0.05)


def _add_freed(state_root: Path, by_category: dict, now_ns: int):
    """Add to the counter in place under a file lock (fcntl where there is one): read, check the whole file, add,
    write, sync. Returns (counter, problem). A file that is not a valid counter is replaced by a fresh one that says
    it was reset (reset_at_ns) and starts from what this run freed; problem is then "counter_reset". Both locks are
    taken without blocking, retried for at most COUNTER_LOCK_SECONDS, else CounterBusy (apply then reports
    counter_problem "counter_not_written:CounterBusy" and goes on)."""
    path = state_root / FREED_COUNTER
    problem = None
    if not _counter_lock.acquire(timeout=COUNTER_LOCK_SECONDS):
        raise CounterBusy("the freed counter is in use in this process")
    try:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0),
                             0o600)
        try:
            _flock_bounded(descriptor, COUNTER_LOCK_SECONDS)
            raw = os.read(descriptor, 65537)
            try:
                value = _counter_value(json.loads(raw.decode("utf-8"))) if raw else {
                    "schema_version": 1, "freed_bytes": 0, "since_ns": now_ns, "by_category": {}}
            except (ValueError, UnicodeError):
                value = None
            if value is None or len(raw) > 65536:
                problem = "counter_reset"
                value = {"schema_version": 1, "freed_bytes": 0, "since_ns": now_ns, "by_category": {},
                         "reset_at_ns": now_ns, "reset_reason": "unreadable"}
            categories = dict(value.get("by_category") or {})
            for category, freed in by_category.items():
                categories[category] = categories.get(category, 0) + freed
            value["freed_bytes"] += sum(by_category.values())
            value["by_category"], value["updated_at_ns"] = categories, now_ns
            if value.get("since_ns") is None:
                value["since_ns"] = now_ns
            data = json.dumps(value, sort_keys=True).encode("utf-8")
            os.lseek(descriptor, 0, os.SEEK_SET)
            os.write(descriptor, data)
            os.ftruncate(descriptor, len(data))
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        _counter_lock.release()
    return _counter_view(value), problem


def _log_row(log, category, total, review_sha256) -> None:
    if log is None:
        from . import model_call_watch
        log = model_call_watch._log
    if log is None:
        return
    try:
        log.emit(level="INFO", event_type="storage.cleanup.category", component="storage.cleanup",
                 message="Storage cleanup removed the reviewed items of one category",
                 details={"category": category, "deleted": total["deleted"], "freed_bytes": total["freed_bytes"],
                          "kept": dict(total["kept"]), "failed": dict(total["failed"]),
                          "not_done": total["not_done"], "review_sha256": review_sha256},
                 outcome="failed" if total["failed"] else "succeeded", durable=True)
    except Exception:  # noqa: BLE001 - a log row never undoes the cleanup
        pass


__all__ = ["CATEGORIES", "CLEANABLE", "FREED_COUNTER", "IMPORTED", "INVENTORY_ONLY", "KEEP_DEFAULTS",
           "CHOSEN_ONLY", "KEEP_SETTINGS", "RENDER_TEMPORARIES", "StorageCleanupConflict", "apply", "combine_owner_states", "freed_since_shrink",
           "folder_size", "hosted_media_owner_state", "inventory", "operation_directory_owner_state", "plan", "read_keep_settings"]
