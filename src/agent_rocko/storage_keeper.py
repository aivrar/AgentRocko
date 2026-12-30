"""storage-engine part 3 (storage design section 1, "Who enforces and when"): the automatic keeper.

One pass, modelled on the project copy clearing pass (workspace_copy_retirement.CopyRetirement): a daemon thread
started once AR serves (cli.py), and a shutdown participant. Its first pass is FIRST_DELAY_SECONDS after the start,
then one every INTERVAL_SECONDS. It runs only while AR is idle: before a pass and before each category it waits while
the orchestrator fabric's _work_running() says work is going on, as the copy clearing pass waits.

A pass takes the cleanable categories step by step (never media.imported, a person's uploads and imports; all
generated media in one step, so a size cap is applied once across the library, oldest first) and for each calls
StorageService.keeper_category: the engine's plan with limits None (the saved keep settings) and apply on
that exact plan, in the service's one runner, each bounded by CATEGORY_SECONDS. There is no other deletion path. With
the default settings (owner decision 2026-11-24: keep_media_days 30, no keep_media_gb) generated media older than 30
days whose only holders are finished operations or jobs can go (storage_cleanup's owner readers say what finished
means); anything a live job, a project, a canvas, a pin or an import holds stays. Test leftovers go by keep_work_days
and project clone caches by project_copy_days. keep_update_rollbacks is not used: update bundles are measured only.

Low disk: when the app disk's free space is below min_free_gb, the next look (every LOOK_SECONDS) runs a pass at once
instead of waiting for the day, at most once per LOW_DISK_GAP_SECONDS. It is the same pass by the same keep settings:
a low disk never makes it remove more. Its record and log row say "disk low, keep settings freed N" so the page can
say why space is still low.

The harness setting storage_keeper (default true) turns it off. Settings that cannot be read (the switch or the keep
settings) mean the pass does nothing. Each pass writes the service's last-run record with requested_by "keeper"
(also kept as the keeper's own last record). A stop ends a pass between items, a wait at once, and never blocks a
start: start() only starts the thread.
"""
from __future__ import annotations

import shutil
import threading
import time

from . import storage_cleanup
from .application_services import ApplicationServiceError
from .storage_application_services import StorageBusy, _now_ms, last_run_record, size_words

SWITCH = "storage_keeper"  # Harness setting: true or absent runs the keeper; false turns it off.
FIRST_DELAY_SECONDS = 600.0  # Ten minutes after AR serves.
INTERVAL_SECONDS = 86_400.0  # Then once a day.
LOOK_SECONDS = 300.0  # How often it looks at the clock, the switch and the free space.
CATEGORY_SECONDS = 300.0  # One category's plan, and its apply, each end past this; what is left waits a pass.
LOW_DISK_GAP_SECONDS = 3600.0  # A low disk runs a pass at most this often.
IDLE_LOOK_SECONDS = 5.0  # While AR works, it looks again this often.
BUSY_LOOK_SECONDS = 5.0  # While a page or Rocko run holds the storage runner, it looks again this often.
# Part 4b (review item 3): the keeper's categories are named here, never taken from CLEANABLE, so a new cleanable
# category joins the keeper only by a deliberate change. Every cleanable category is in exactly one of these two lists
# (test_every_cleanable_category_has_a_keeper_decision).
CATEGORIES = (*storage_cleanup.MEDIA, "cli-job-cache", "test-leftovers")
NEVER_AUTOMATIC = (
    storage_cleanup.IMPORTED,  # A person's uploads and imports: only an explicit request.
    storage_cleanup.JOB_COPIES,  # Offered on the page and to Rocko; joins the keeper after a live check by hand.
    storage_cleanup.RENDER_TEMPORARIES,  # A render's kept files: removed only when the person ticks them or asks.
)
# Keeper fix 1: all generated media are one step, so a size cap is applied once across the whole library.
STEPS = (tuple(category for category in CATEGORIES if category in storage_cleanup.MEDIA),
         *((category,) for category in CATEGORIES if category not in storage_cleanup.MEDIA))
STOP_JOIN_SECONDS = 6.0  # Keeper fix 4: stop() waits at most this (a step gives up waiting 5 s after a stop).


def _read_switch_state(state_root):
    """(True | False | None, sqlite_busy): None when the settings cannot be read."""
    try:
        from .harness_settings import HarnessSettingsStore
        value = HarnessSettingsStore(state_root).snapshot()["settings"].get(SWITCH, True)
    except Exception as error:  # noqa: BLE001 - unreadable settings mean "do nothing"
        busy = storage_cleanup.is_sqlite_busy(error)
        if busy:
            storage_cleanup._note_busy(state_root)
        return None, busy
    return (value if type(value) is bool else None), False


def read_switch(state_root):
    """True (on), False (off) or None (the settings cannot be read: the keeper does nothing)."""
    return _read_switch_state(state_root)[0]


def _log(log, level, event, message, details):
    if log is None:
        from . import model_call_watch
        log = model_call_watch._log
    if log is None:
        return
    try:
        log.emit(level=level, event_type=event, component="storage.keeper", message=message, details=details,
                 outcome="succeeded" if level == "INFO" else "failed", durable=True)
    except Exception:  # noqa: BLE001 - a log row never changes the pass
        pass


class StorageKeeper:
    """The keeper pass; see the module note. tick() is one look, for the thread and for tests (with a fake clock)."""

    participant_id = "storage-keeper"

    def __init__(self, service, *, working=None, clock=time.monotonic, sleep=None, free_bytes=None, switch=None,
                 keep_settings=None, log=None, first_delay=FIRST_DELAY_SECONDS, interval=INTERVAL_SECONDS,
                 look=LOOK_SECONDS, category_seconds=CATEGORY_SECONDS, low_disk_gap=LOW_DISK_GAP_SECONDS):
        self.service = service
        self.working = working
        self.clock = clock
        self._stopping = threading.Event()
        self._sleep = sleep or self._stopping.wait
        self._free_bytes = free_bytes or self._disk_free
        self._switch = switch or (lambda: read_switch(service.state_root))
        self._keep_settings = keep_settings or (lambda: storage_cleanup.read_keep_settings(service.state_root))
        self.log = log
        self.interval, self.look, self.category_seconds = interval, look, category_seconds
        self.low_disk_gap = low_disk_gap
        started = clock()
        self.next_due = started + first_delay
        self.low_disk_after = started + first_delay
        self.last_look = None  # What the last look did: off, not_due, unreadable, stopped, yielded, ran.
        self.running = False
        self._work_started = False
        self._db_busy = False
        self._thread = None
        service.keeper = self

    # --- start and stop -----------------------------------------------------------------------------------------------

    def start(self):
        self._thread = threading.Thread(target=self._run, name="ar-storage-keeper", daemon=True)
        self._thread.start()

    def stop(self):
        """Never unbounded (keeper fix 4): waits at most STOP_JOIN_SECONDS; a pass still in an item then ends with
        that item, in a daemon thread, and the answer says so."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(STOP_JOIN_SECONDS)
            if self._thread.is_alive():
                return {"storage_keeper_stopped": False, "still_in_an_item": True}
        return {"storage_keeper_stopped": True}

    def stopping(self):
        return self._stopping.is_set()

    def _run(self):
        while not self._stopping.is_set():
            self._sleep(self.look)
            if self._stopping.is_set():
                return
            try:
                self.tick()
            except Exception as error:  # noqa: BLE001 - the next look tries again
                if storage_cleanup.is_sqlite_busy(error):
                    self.last_look = "yielded"
                    continue
                _log(self.log, "WARNING", "storage.keeper.failed", "The automatic storage keeper stopped a pass with "
                     "an error; the next look tries again.", {"error": type(error).__name__})

    # --- one look -----------------------------------------------------------------------------------------------------

    def _disk_free(self):
        try:
            return shutil.disk_usage(self.service.state_root).free
        except OSError:
            return None

    def _check_switch(self):
        busy_before = storage_cleanup._busy_count(self.service.state_root)
        try:
            value = self._switch()
        except Exception as error:
            if storage_cleanup.is_sqlite_busy(error):
                return None, True
            raise
        busy = value is None and storage_cleanup._busy_count(self.service.state_root) != busy_before
        return value, busy

    def _check_keep_settings(self):
        busy_before = storage_cleanup._busy_count(self.service.state_root)
        try:
            settings = self._keep_settings()
        except Exception as error:
            if storage_cleanup.is_sqlite_busy(error):
                return {"readable": False, "busy": True}
            raise
        if not isinstance(settings, dict):
            return {"readable": False}
        if not settings.get("readable") and (
                settings.get("busy") or storage_cleanup._busy_count(self.service.state_root) != busy_before):
            return {**settings, "busy": True}
        return settings

    def _check_working(self):
        """(is_working, sqlite_busy). Non-busy errors propagate untouched."""
        if not callable(self.working):
            return False, False
        try:
            return bool(self.working()), False
        except Exception as error:
            if storage_cleanup.is_sqlite_busy(error):
                self._db_busy = True
                return True, True
            raise

    def _idle(self):
        """Wait while AR works (a chat, workflow, build or media job). False when a stop or DB lock came first."""
        while not self._stopping.is_set():
            active, busy = self._check_working()
            if busy:
                return False
            if not active:
                break
            self._sleep(IDLE_LOOK_SECONDS)
        return not self._stopping.is_set()

    def _low(self, settings):
        free = self._free_bytes()
        if free is None or not settings.get("readable"):
            return False, free
        return free < settings["min_free_gb"] * storage_cleanup.GIB, free

    def tick(self):
        """One look: off, unreadable, not_due, stopped, yielded or ran."""
        self.last_look = self._tick()
        return self.last_look

    def _tick(self):
        self._db_busy = False
        if self._stopping.is_set():
            return "stopped"
        switch, switch_busy = self._check_switch()
        if switch is False:
            return "off"
        if switch_busy:
            return "stopped" if self._stopping.is_set() else "yielded"
        settings = self._check_keep_settings()
        if settings.get("busy"):
            return "stopped" if self._stopping.is_set() else "yielded"
        if switch is None or not settings.get("readable"):
            now = self.clock()
            if now >= self.next_due:
                self.next_due = now + self.interval
                _log(self.log, "WARNING", "storage.keeper.skipped", "The automatic storage keeper did nothing: the "
                     "settings could not be read.", {"switch_readable": switch is not None,
                                                     "keep_settings_readable": bool(settings.get("readable"))})
            return "unreadable"
        now = self.clock()
        low, _free = self._low(settings) if now >= self.low_disk_after else (False, None)
        if now < self.next_due and not low:
            return "not_due"
        if not self._idle():
            return "stopped" if self._stopping.is_set() else "yielded"
        if not self._pass("disk_low" if low and now < self.next_due else "schedule"):
            if self._stopping.is_set():
                return "stopped"
            if self._db_busy:
                return "yielded"
            now = self.clock()
            if now >= self.next_due:
                self.next_due = now + self.interval
            return "unreadable"
        if self._stopping.is_set():
            return "stopped"
        if self._work_started or self._db_busy:
            return "yielded"  # Work started or a database was locked: the next idle look runs it again.
        now = self.clock()
        self.next_due = now + self.interval
        self.low_disk_after = now + self.low_disk_gap
        return "ran"

    def _should_stop(self):
        """Asked before each item (keeper fix 3): AR stopping, work that started, or a locked status DB."""
        if self._stopping.is_set():
            return True
        active, busy = self._check_working()
        if busy:
            return True
        if active:
            self._work_started = True
            return True
        return False

    def _why_not_go_on(self):
        """Before each step (keeper fix 2): wait for idle, then read the switch and the keep settings again."""
        if not self._idle():
            return "ar_stopping" if self._stopping.is_set() else "database_busy"
        switch, switch_busy = self._check_switch()
        if switch_busy:
            self._db_busy = True
            return "ar_stopping" if self._stopping.is_set() else "database_busy"
        if switch is not True:
            return "turned_off" if switch is False else "settings_unreadable"
        settings = self._check_keep_settings()
        if settings.get("busy"):
            self._db_busy = True
            return "ar_stopping" if self._stopping.is_set() else "database_busy"
        if not settings.get("readable"):
            return "settings_unreadable"
        return None

    # --- one pass -----------------------------------------------------------------------------------------------------

    def _pass(self, trigger):
        settings = self._check_keep_settings()
        if settings.get("busy"):
            self._db_busy = True
            return False
        if not settings.get("readable"):
            return False  # Changed since the look: nothing is done, and nothing is recorded as done.
        low, free_before = self._low(settings)
        record = {"schema_version": 1, "state": "running", "requested_by": "keeper", "plan_id": None,
                  "started_at_ms": _now_ms(), "categories": list(CATEGORIES), "trigger": trigger,
                  "disk_low": low, "free_bytes_before": free_before,
                  "min_free_bytes": settings["min_free_gb"] * storage_cleanup.GIB}
        totals, failure, stopped, unreadable, done, cut = {}, None, False, False, [], None
        self._work_started = False
        self._db_busy = False
        self.running = True
        self.service.keeper_pass_running = True
        try:
            try:
                self.service._write_last_run(record)
            except OSError as error:  # The pass still runs; its account is tried again at the end.
                self.service._note("record", error)
            for step in STEPS:
                view, cut = self._category(step, totals)
                if cut is not None:
                    stopped = cut == "ar_stopping"
                    unreadable = cut == "settings_unreadable"
                    break
                if view is None:
                    stopped = True
                    break
                done.extend(step)
                if view["settings_unreadable"]:
                    if self._db_busy and not self._stopping.is_set():
                        cut = "database_busy"
                    else:
                        unreadable, cut = True, "settings_unreadable"
                    break
                if view["stopped"]:
                    if self._stopping.is_set():
                        stopped = True
                    elif self._work_started:
                        cut = "work_started"
                    elif self._db_busy:
                        cut = "database_busy"
                    else:
                        stopped = True
                    break
                if self._db_busy:
                    cut = "database_busy"
                    break
        except BaseException as error:
            failure = error
            raise
        finally:
            end = last_run_record(record, totals, {"stopped": stopped or self._stopping.is_set()}, failure)
            _still_low, free_after = self._low(settings)
            end.update({"categories_done": done, "free_bytes_after": free_after, "settings_unreadable": unreadable,
                        "still_low": bool(_still_low)})
            if failure is None and cut is not None:  # Its own reason, not the not-done items' "time_limit".
                end.update({"cut_short": True, "cut_reason": cut})
            if low:
                end["disk_low_words"] = (f"disk low, keep settings freed {size_words(end['freed_bytes'])}"
                                         + ("; still below the least free space" if _still_low else ""))
            try:
                self.service._write_last_run(end)
            except OSError as error:
                self.service._note("record", error)
            self.running = False
            self.service.keeper_pass_running = False
            _log(self.log, "INFO" if failure is None else "WARNING", "storage.keeper.pass",
                 end.get("disk_low_words") or f"The automatic storage keeper freed {size_words(end['freed_bytes'])} "
                 "by the keep settings",
                 {"trigger": trigger, "freed_bytes": end["freed_bytes"], "disk_low": low,
                  "still_low": end["still_low"], "cut_short": end["cut_short"], "cut_reason": end["cut_reason"],
                  "categories_done": done})

        return True

    def _category(self, step, totals):
        """Return (view, cut reason), checking the settings before every attempt to take the runner."""
        while True:
            cut = self._why_not_go_on()
            if cut is not None:
                return None, cut
            busy_before = storage_cleanup._busy_count(self.service.state_root)
            try:
                view = self.service.keeper_category(step, totals, self.category_seconds, self._should_stop)
                if storage_cleanup._busy_count(self.service.state_root) != busy_before or any(
                        "database_busy" in row.get("kept", {}) for row in totals.values()):
                    self._db_busy = True
                return view, None
            except StorageBusy:
                self._sleep(BUSY_LOOK_SECONDS)
            except ApplicationServiceError as error:
                if error.code == "storage.stopping":
                    return None, None  # AR is stopping: the service takes no new run.
                if storage_cleanup.is_sqlite_busy(error):
                    if self._stopping.is_set():
                        return None, "ar_stopping"
                    self._db_busy = True
                    return None, "database_busy"
                raise
            except Exception as error:
                if storage_cleanup.is_sqlite_busy(error):
                    if self._stopping.is_set():
                        return None, "ar_stopping"
                    self._db_busy = True
                    return None, "database_busy"
                raise

    # --- what the page shows ------------------------------------------------------------------------------------------

    def view(self):
        switch, _busy = self._check_switch()
        due_in = max(self.next_due - self.clock(), 0.0)
        return {"enabled": switch, "running": self.running, "last_look": self.last_look,
                "next_pass_at_ms": _now_ms() + int(due_in * 1000), "last_pass": self.service.keeper_last_run(),
                "what_it_does": ("Once a day while Agent Rocko is idle, and sooner when free space on the app disk is "
                                 "below the least free space, it cleans by the keep settings: generated media older "
                                 "than the media days whose work has finished, old test leftovers and unused project "
                                 "clone caches. Never your own uploads, and never media a running job, a project, a "
                                 "canvas or a pin still uses. A low disk never makes it remove more.")}


def start_storage_keeper(service, fabric=None):
    """Once AR serves: start the keeper on the storage service. Returns the shutdown participant, or None without a
    service. Never raises: a keeper that cannot start leaves AR's start as it was."""
    if service is None:
        return None
    try:
        keeper = StorageKeeper(service, working=getattr(fabric, "_work_running", None))
        keeper.start()
    except Exception as error:  # noqa: BLE001 - the start goes on without the keeper
        _log(None, "WARNING", "storage.keeper.not_started", "The automatic storage keeper could not start.",
             {"error": type(error).__name__})
        return None
    return keeper


__all__ = ["CATEGORIES", "STEPS", "SWITCH", "StorageKeeper", "read_switch", "start_storage_keeper"]
