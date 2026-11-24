"""storage-engine part 3: the automatic keeper (storage_keeper).

Each test runs the keeper over the real service and the real cleanup engine on a state root under the test's temp
folder, with a fake clock, a fake sleep and a fake free-space reader; nothing touches a live root and no thread runs
unless the test starts one. On Windows the engine removes nothing on disk (removal_unsupported); media removal goes
through the artifact store and is the same everywhere."""
import json
import os
import time

import pytest

from agent_rocko import storage_cleanup as cleanup
from agent_rocko.harness_settings import HarnessSettingsStore, defaults, normalize_settings
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore
from agent_rocko.storage_application_services import KEEPER_LAST_RUN, LAST_RUN, StorageService
from agent_rocko import storage_keeper
from agent_rocko.storage_keeper import CATEGORIES, STEPS, StorageKeeper

DAY = 86_400 * 1_000_000_000
OLD = 40 * DAY
GIB = 1024 ** 3


class _Engine:
    """The real engine with the mount table pointed at nothing; records every plan's limits."""

    def __init__(self, root):
        self.mountinfo, self.plans, self.on_plan = root.parent / "no-mountinfo", [], None

    def inventory(self, root, **options):
        return cleanup.inventory(root, mountinfo=self.mountinfo, **options)

    def folder_size(self, root, category, **options):
        return cleanup.folder_size(root, category, mountinfo=self.mountinfo, **options)

    def plan(self, root, categories, limits, **options):
        self.plans.append((tuple(categories), limits))
        if self.on_plan is not None:
            self.on_plan()
        return cleanup.plan(root, categories, limits, mountinfo=self.mountinfo, **options)

    def apply(self, root, value, review, **options):
        return cleanup.apply(root, value, review, mountinfo=self.mountinfo, **options)

    read_keep_settings = staticmethod(cleanup.read_keep_settings)
    freed_since_shrink = staticmethod(cleanup.freed_since_shrink)


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds
        return False


def _ended(kind, owner_id):
    return "ended"


def _generated(store, content, *, owner="op-1", age=OLD):
    created = time.time_ns() - age
    artifact = store.put_bytes(content, media_type="image/png", producer="test", created_at_ns=created)
    store.add_reference(ProductArtifactReference(f"out:{owner}:{artifact.sha256[:8]}", artifact.artifact_id,
                                                 "operation", owner, "output", created, None))
    return artifact


def _upload(store, content, *, age=OLD):
    return store.put_bytes(content, media_type="image/png", producer="agent-rocko.vme.upload",
                           created_at_ns=time.time_ns() - age)


def _save(root, **values):
    store = HarnessSettingsStore(root)
    revision = store.snapshot()["revision"]
    store.save({**defaults(), **values}, expected_revision=revision, command_id=f"c{revision}", actor_id="test")


def _setup(tmp_path, *, free=1000 * GIB, working=None, owner_state=_ended):
    root = tmp_path / "state"
    root.mkdir()
    store = ProductArtifactStore(root / "artifacts")
    engine = _Engine(root)
    service = StorageService(root, store, owner_state, engine=engine)
    clock = _Clock()
    disk = {"free": free}
    keeper = StorageKeeper(service, working=working, clock=clock, sleep=clock.sleep, free_bytes=lambda: disk["free"],
                           log=_Log())
    return root, store, engine, service, keeper, clock, disk


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def _record(root, name=LAST_RUN):
    return json.loads((root / name).read_text())


def test_the_first_pass_waits_its_delay_and_for_idle_then_once_a_day(tmp_path):
    busy = iter((True, True, True))
    root, _store, engine, _service, keeper, clock, _disk = _setup(tmp_path, working=lambda: next(busy, False))
    assert keeper.tick() == "not_due" and engine.plans == []
    clock.now = 599.0
    assert keeper.tick() == "not_due"
    clock.now = 600.0
    assert keeper.tick() == "ran"
    assert clock.slept == [5.0, 5.0, 5.0]  # it waited while AR worked, as the copy clearing pass waits
    assert [categories for categories, _ in engine.plans] == list(STEPS)  # all generated media in one step
    assert all(limits is None for _, limits in engine.plans)  # the saved keep settings only
    assert cleanup.IMPORTED not in CATEGORIES
    record = _record(root)
    assert record["requested_by"] == "keeper" and record["state"] == "ended" and record["trigger"] == "schedule"
    assert record["categories_done"] == list(CATEGORIES) and _record(root, KEEPER_LAST_RUN) == record
    assert keeper.next_due == pytest.approx(615.0 + 86_400)
    engine.plans.clear()
    clock.now = 615.0 + 86_399
    assert keeper.tick() == "not_due" and engine.plans == []
    clock.now = 615.0 + 86_400
    assert keeper.tick() == "ran" and len(engine.plans) == len(STEPS)


def test_with_the_defaults_old_finished_media_goes_and_uploads_stay(tmp_path):
    # storage-keep (owner decision 2026-11-24): the default keeps generated media 30 days, then the keeper cleans what
    # only finished work holds.
    root, store, _engine, service, keeper, clock, _disk = _setup(
        tmp_path, owner_state=lambda kind, owner: "active" if owner == "op-run" else "ended")
    old = _generated(store, b"an old finished image")
    new = _generated(store, b"a new finished image", age=DAY)
    running = _generated(store, b"an old image of running work", owner="op-run")
    upload = _upload(store, b"an old upload")
    clock.now = 600.0
    assert keeper.tick() == "ran"
    assert store.get(old.artifact_id) is None
    assert store.get(new.artifact_id) and store.get(running.artifact_id) and store.get(upload.artifact_id)
    record = _record(root)
    assert record["by_category"]["media.image"]["deleted"] == 1
    assert cleanup.IMPORTED not in record["categories"] and record["freed_bytes"] >= old.size_bytes
    assert service.status()["keeper"]["last_pass"]["requested_by"] == "keeper"


def test_a_saved_forever_keeps_all_media_from_the_keeper(tmp_path):
    root, store, _engine, _service, keeper, clock, _disk = _setup(tmp_path)
    _save(root, keep_media_days=0)
    old = _generated(store, b"an old finished image")
    clock.now = 600.0
    assert keeper.tick() == "ran"
    assert store.get(old.artifact_id)
    assert _record(root)["freed_bytes"] == 0


def test_saved_media_days_remove_only_old_finished_generated_media(tmp_path):
    root, store, _engine, _service, keeper, clock, _disk = _setup(
        tmp_path, owner_state=lambda kind, owner: "active" if owner == "op-run" else "ended")
    _save(root, keep_media_days=30)
    old = _generated(store, b"old finished image")
    new = _generated(store, b"new image", age=DAY)
    running = _generated(store, b"old image of running work", owner="op-run")
    upload = _upload(store, b"an old upload")
    clock.now = 600.0
    assert keeper.tick() == "ran"
    assert store.get(old.artifact_id) is None
    assert store.get(new.artifact_id) and store.get(running.artifact_id) and store.get(upload.artifact_id)
    record = _record(root)
    assert record["by_category"]["media.image"]["deleted"] == 1
    assert record["freed_bytes"] >= old.size_bytes


def test_a_low_disk_runs_an_early_pass_by_the_same_settings_and_says_so(tmp_path):
    root, store, engine, _service, keeper, clock, disk = _setup(tmp_path, free=1000 * GIB)
    old = _generated(store, b"a recent finished image", age=DAY)  # younger than the default 30 media days
    clock.now = 100.0
    disk["free"] = 5 * GIB  # below the default 20 GB
    assert keeper.tick() == "not_due"  # not before the first delay
    clock.now = 600.0
    assert keeper.tick() == "ran"
    clock.now = 900.0
    assert keeper.tick() == "not_due"  # at most once an hour for a low disk
    engine.plans.clear()
    clock.now = 600.0 + 3600.0
    assert keeper.tick() == "ran" and keeper.next_due > clock.now  # long before the day is over
    assert all(limits is None for _, limits in engine.plans)  # never a bigger cleanup than the settings allow
    assert store.get(old.artifact_id)  # kept by the media days, low disk or not
    record = _record(root)
    assert record["trigger"] == "disk_low" and record["disk_low"] is True and record["still_low"] is True
    assert record["disk_low_words"].startswith("disk low, keep settings freed 0 bytes")
    (row,) = [row for row in keeper.log.rows if row["event_type"] == "storage.keeper.pass"][-1:]
    assert row["message"].startswith("disk low, keep settings freed") and row["details"]["disk_low"] is True


def test_the_switch_turns_it_off(tmp_path):
    root, _store, engine, _service, keeper, clock, disk = _setup(tmp_path, free=1)
    _save(root, storage_keeper=False)
    clock.now = 10 * 86_400.0
    assert keeper.tick() == "off" and engine.plans == [] and not (root / LAST_RUN).exists()
    assert keeper.view()["enabled"] is False
    assert normalize_settings({**defaults(), "storage_keeper": True})["storage_keeper"] is True
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "storage_keeper": "off"})


def test_unreadable_settings_do_nothing(tmp_path, monkeypatch):
    root, _store, engine, _service, keeper, clock, _disk = _setup(tmp_path, free=1)

    def broken(self):
        raise OSError("settings store unreadable")
    monkeypatch.setattr(HarnessSettingsStore, "snapshot", broken)
    clock.now = 10 * 86_400.0
    assert keeper.tick() == "unreadable" and engine.plans == [] and not (root / LAST_RUN).exists()
    assert keeper.view()["enabled"] is None


def test_a_stop_mid_pass_ends_it_between_categories_and_records_why(tmp_path):
    root, _store, engine, _service, keeper, clock, _disk = _setup(tmp_path)
    engine.on_plan = keeper._stopping.set  # the stop arrives while the first category is planned
    clock.now = 600.0
    assert keeper.tick() == "stopped"
    assert len(engine.plans) == 1
    record = _record(root)
    assert record["state"] == "ended" and record["cut_short"] is True and record["cut_reason"] == "ar_stopping"
    assert record["categories_done"] == list(STEPS[0])
    assert keeper.stop() == {"storage_keeper_stopped": True}
    assert keeper.tick() == "stopped"


def test_the_thread_starts_without_blocking_and_stops_at_once(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    service = StorageService(root, None, None, engine=_Engine(root))
    keeper = StorageKeeper(service, look=3600.0)  # real clock and sleep: the first look is an hour away
    started = time.monotonic()
    keeper.start()
    assert keeper.stop() == {"storage_keeper_stopped": True}
    assert time.monotonic() - started < 5 and not keeper._thread.is_alive()
    assert service.stop() == {"storage_cleanup_stopped": True}


# --- keeper fixes (review of part 3) -----------------------------------------------------------------------------------

def _old_tree(path, age_ns=OLD):
    path.mkdir(parents=True)
    (path / "out.log").write_text("old output")
    stamp = (time.time_ns() - age_ns) / 1e9
    os.utime(path / "out.log", (stamp, stamp))
    os.utime(path, (stamp, stamp))


def test_fix1_the_size_cap_takes_the_oldest_generated_item_whatever_its_category(tmp_path, monkeypatch):
    """1 "GB" is 1000 bytes here: a 1000-byte image and an older 500-byte audio item make 1500, over the cap by 500.
    Oldest first across the library, only the audio item goes; the image stays."""
    monkeypatch.setattr(cleanup, "GIB", 1000)
    root, store, _engine, _service, keeper, clock, _disk = _setup(tmp_path)
    _save(root, keep_media_gb=1)
    image = _generated(store, b"i" * 1000, age=10 * DAY)
    audio = store.put_bytes(b"a" * 500, media_type="audio/wav", producer="test", created_at_ns=time.time_ns() - OLD)
    store.add_reference(ProductArtifactReference("out:op-2:audio", audio.artifact_id, "operation", "op-2", "output",
                                                 time.time_ns() - OLD, None))
    mount = root.parent / "no-mountinfo"
    alone = cleanup.plan(root, ["media.image"], None, artifact_store=store, owner_state=_ended, mountinfo=mount)
    assert alone["items"] == []  # the page's "by my keep settings" with images ticked agrees
    together = cleanup.plan(root, list(cleanup.MEDIA), None, artifact_store=store, owner_state=_ended,
                            mountinfo=mount)
    assert [item["id"] for item in together["items"]] == [audio.artifact_id]
    clock.now = 600.0
    assert keeper.tick() == "ran"
    assert store.get(audio.artifact_id) is None and store.get(image.artifact_id)


def test_fix2_turned_off_or_unreadable_during_the_wait_or_between_steps_stops_the_pass(tmp_path, monkeypatch):
    calls = []

    def working():  # AR is busy at the first look, and the person turns the keeper off meanwhile.
        calls.append(1)
        if len(calls) == 1:
            _save(root, storage_keeper=False)
            return True
        return False
    root, _store, engine, _service, keeper, clock, _disk = _setup(tmp_path, working=working)
    clock.now = 600.0
    keeper.tick()
    assert engine.plans == []
    record = _record(root)
    assert record["cut_short"] is True and record["cut_reason"] == "turned_off"
    # The keep settings become unreadable after the first step: the second is never planned.
    _save(root, storage_keeper=True)
    readable = {"now": True}
    real = cleanup.read_keep_settings
    monkeypatch.setattr(keeper, "_keep_settings", lambda: real(root) if readable["now"] else {"readable": False})
    engine.on_plan = lambda: readable.update(now=False)
    clock.now = keeper.next_due
    keeper.tick()
    assert len(engine.plans) == 1
    record = _record(root)
    assert record["cut_reason"] == "settings_unreadable" and record["categories_done"] == list(STEPS[0])


def test_fix3_work_that_starts_between_items_ends_the_pass_and_it_runs_again_later(tmp_path, monkeypatch):
    busy = {"now": False}
    root, _store, engine, _service, keeper, clock, _disk = _setup(tmp_path, working=lambda: busy["now"])
    _old_tree(root / "qa")
    _old_tree(root / "output")
    real, seen = cleanup._apply_leftover, []

    def work_starts_during_the_first_item(*args, **kwargs):
        seen.append(1)
        busy["now"] = True  # a chat or a media job starts now
        return real(*args, **kwargs)
    monkeypatch.setattr(cleanup, "_apply_leftover", work_starts_during_the_first_item)
    clock.now = 600.0
    assert keeper.tick() == "yielded"
    assert len(seen) == 1  # the second leftover was never started
    record = _record(root)
    assert record["cut_reason"] == "work_started"
    assert record["by_category"]["test-leftovers"]["not_done"] == 1
    assert keeper.next_due == 600.0  # still due: the next idle look runs the pass again
    busy["now"] = False
    monkeypatch.setattr(cleanup, "_apply_leftover", real)
    assert keeper.tick() == "ran"


def test_fix4_a_stop_never_waits_on_a_stuck_step_for_long(tmp_path, monkeypatch):
    import threading
    root, _store, engine, service, keeper, clock, _disk = _setup(tmp_path)
    service.stop_wait_seconds = 0.3
    stuck = threading.Event()
    engine.on_plan = lambda: stuck.wait(30)  # a plan that does not end (as a blocked lock would)
    stop = {"now": False}
    started = time.monotonic()
    worker = threading.Thread(target=lambda: stop.update(view=service.keeper_category(
        STEPS[0], {}, 300, lambda: stop["now"])), daemon=True)
    worker.start()
    time.sleep(0.2)
    stop["now"] = True
    worker.join(5)
    assert not worker.is_alive() and stop["view"]["stopped"] is True and stop["view"]["left_in_an_item"] is True
    assert time.monotonic() - started < 3
    monkeypatch.setattr(storage_keeper, "STOP_JOIN_SECONDS", 0.3)
    keeper._thread = threading.Thread(target=stuck.wait, args=(30,), daemon=True)
    keeper._thread.start()
    started = time.monotonic()
    assert keeper.stop() == {"storage_keeper_stopped": False, "still_in_an_item": True}
    answer = service.stop()
    assert time.monotonic() - started < 2 and answer["storage_cleanup_stopped"] is False
    stuck.set()


def test_every_cleanable_category_has_a_keeper_decision():
    """Part 4b (review item 3): a category added to CLEANABLE must be named in exactly one of the keeper's list or its
    never-automatic list; the keeper never picks one up by itself. cli-job-copies stays out until a live check."""
    from agent_rocko.storage_keeper import NEVER_AUTOMATIC
    for category in cleanup.CLEANABLE:
        assert (category in CATEGORIES) != (category in NEVER_AUTOMATIC), category
    assert set(CATEGORIES) | set(NEVER_AUTOMATIC) == set(cleanup.CLEANABLE)
    assert cleanup.JOB_COPIES in NEVER_AUTOMATIC and cleanup.IMPORTED in NEVER_AUTOMATIC
    assert cleanup.RENDER_TEMPORARIES in NEVER_AUTOMATIC  # F10: a render's kept files only on the person's say
    assert set(NEVER_AUTOMATIC) == set(cleanup.CHOSEN_ONLY)  # the page starts these unticked too
    assert all(category not in NEVER_AUTOMATIC for step in STEPS for category in step)
