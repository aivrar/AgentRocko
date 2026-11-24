"""storage-engine (storage design, part 1): the cleanup engine's inventory, plan and apply, and the keep settings.

Folder tests make their own state root under the test's temp folder; nothing touches a live root. The clone-cache tests
need fcntl (the cache owner's lock) and run on Linux only; folder removal goes through directory handles
(cleanup.FD_REMOVAL), so the tests that remove folders run on Linux only and Windows checks the refusal instead;
symbolic-link tests skip where links cannot be made."""
import json
import os
import time
from pathlib import Path

import pytest

from agent_rocko import storage_cleanup as cleanup
from agent_rocko.artifact_curation import ArtifactCurationBatch, ArtifactCurationCommandItem, ArtifactCurationDesired
from agent_rocko.harness_settings import HarnessSettingsStore, defaults, normalize_settings
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore
from agent_rocko.storage_cleanup import StorageCleanupConflict

DAY = 86_400 * 1_000_000_000
OLD = 40 * DAY
linux_removal = pytest.mark.skipif(not cleanup.FD_REMOVAL, reason="folder removal needs directory-handle calls (Linux)")


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def _root(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    return root


def _mountinfo(tmp_path, *points):
    lines = [f"36 25 0:3{index} / {point} rw,relatime shared:1 - ext4 /dev/sdz rw" for index, point in enumerate(points)]
    path = tmp_path / "mountinfo"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _ended(kind, owner_id):
    return "ended"


def _generated(store, content, *, media_type="image/png", owner="op-1", age=OLD):
    created = time.time_ns() - age
    artifact = store.put_bytes(content, media_type=media_type, producer="test", created_at_ns=created)
    store.add_reference(ProductArtifactReference(f"out:{owner}:{artifact.sha256[:8]}", artifact.artifact_id,
                                                 "operation", owner, "output", created, None))
    return artifact


def _store(root):
    return ProductArtifactStore(root / "artifacts")


def _plan(root, categories, limits=None, **options):
    return cleanup.plan(root, categories, limits, mountinfo=root.parent / "no-mountinfo", **options)


def _apply(root, value, review=None, **options):
    return cleanup.apply(root, value, review or value["review_sha256"], mountinfo=root.parent / "no-mountinfo",
                         **options)


def _pin(store, artifact):
    state = store.get_curation("person", artifact.artifact_id)
    store.apply_curation_batch("person", ArtifactCurationBatch((ArtifactCurationCommandItem(
        artifact_id=artifact.artifact_id, expected_revision=state.revision,
        expected_change_token=state.change_token, desired=ArtifactCurationDesired(pinned=True)),)),
        idempotency_key="pin-" + artifact.sha256[:8])


def _save(root, **values):
    store = HarnessSettingsStore(root)
    revision = store.snapshot()["revision"]
    store.save({**defaults(), **values}, expected_revision=revision, command_id=f"c{revision}", actor_id="test")


# --- Settings -------------------------------------------------------------------------------------------------------

def test_the_keep_settings_default_to_the_owners_values(tmp_path):
    # storage-keep (owner decision 2026-11-24): media 30 days, work 14 days, 20 GB free.
    root = _root(tmp_path)
    settings = cleanup.read_keep_settings(root)
    assert settings == {"readable": True, "keep_media_days": 30, "keep_media_gb": None, "keep_work_days": 14,
                        "keep_update_rollbacks": 2, "min_free_gb": 20, "project_copy_days": 7}


def test_a_value_the_person_saved_survives_the_new_defaults_and_later_saves(tmp_path):
    root = _root(tmp_path)
    _save(root, keep_media_days=0, keep_work_days=5, min_free_gb=50)  # 0: keep generated media for ever
    settings = cleanup.read_keep_settings(root)
    assert (settings["keep_media_days"], settings["keep_work_days"], settings["min_free_gb"]) == (0, 5, 50)
    # A later save of another setting copies the saved settings whole (as the panel and Rocko do): the values stay.
    store = HarnessSettingsStore(root)
    snapshot = store.snapshot()
    store.save({**snapshot["settings"], "log_history_days": 3}, expected_revision=snapshot["revision"],
               command_id="other", actor_id="test")
    settings = cleanup.read_keep_settings(root)
    assert (settings["keep_media_days"], settings["keep_work_days"], settings["min_free_gb"]) == (0, 5, 50)
    _save(root, keep_media_days=90)
    assert cleanup.read_keep_settings(root)["keep_media_days"] == 90


def test_the_keep_settings_are_validated_and_saved_like_the_other_harness_settings(tmp_path):
    good = normalize_settings({**defaults(), "keep_media_days": 30, "keep_media_gb": 50, "keep_work_days": 14,
                               "keep_update_rollbacks": 2, "min_free_gb": 20})
    assert good["keep_media_days"] == 30 and good["keep_media_gb"] == 50
    for field, bad in (("keep_media_days", -1), ("keep_media_days", 3651), ("keep_media_gb", 0),
                       ("keep_work_days", 0), ("keep_update_rollbacks", 9), ("min_free_gb", 0.5),
                       ("keep_work_days", True), ("keep_media_days", "30")):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), field: bad})
    root = _root(tmp_path)
    _save(root, keep_media_days=3, keep_media_gb=7)
    settings = cleanup.read_keep_settings(root)
    assert settings["keep_media_days"] == 3 and settings["keep_media_gb"] == 7


def test_zero_media_days_and_no_cap_plan_nothing_by_settings(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    _save(root, keep_media_days=0)
    _generated(store, b"old image")
    value = _plan(root, list(cleanup.MEDIA), artifact_store=store, owner_state=_ended)
    assert value["items"] == [] and value["settings_unreadable"] is False
    assert value["rows"][0]["protected"] == {"kept_by_settings": {"count": 1, "bytes": 9}}


def test_an_unreadable_setting_plans_nothing(tmp_path, monkeypatch):
    root = _root(tmp_path)
    store = _store(root)
    _generated(store, b"old image")
    (root / "dev-tests").mkdir()

    def broken(self):
        raise OSError("settings store unreadable")
    monkeypatch.setattr(HarnessSettingsStore, "snapshot", broken)
    settings = cleanup.read_keep_settings(root)
    assert settings == {"readable": False, "error": "OSError"}
    value = _plan(root, ["media.image", "test-leftovers"], artifact_store=store, owner_state=_ended)
    assert value["items"] == [] and value["settings_unreadable"] is True


def test_saved_media_days_plan_old_finished_media_only(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    _save(root, keep_media_days=30)
    old = _generated(store, b"old image")
    _generated(store, b"new image", age=DAY)
    running = _generated(store, b"running image", owner="op-run")
    value = _plan(root, ["media.image"], artifact_store=store,
                  owner_state=lambda kind, owner: "active" if owner == "op-run" else "ended")
    assert [item["id"] for item in value["items"]] == [old.artifact_id]
    protected = value["rows"][0]["protected"]
    assert protected["owner_active"]["count"] == 1 and protected["kept_by_settings"]["count"] == 1
    assert running.artifact_id not in [item["id"] for item in value["items"]]


def _hold(store, artifact, kind, owner, *, until=None):
    store.add_reference(ProductArtifactReference(f"{kind}:{owner}:{artifact.sha256[:8]}", artifact.artifact_id, kind,
                                                 owner, "uses", time.time_ns(), until))


def test_by_the_defaults_finished_media_goes_and_every_live_holder_keeps_its_media(tmp_path):
    """storage-keep, owner decision 2: a finished operation's own reference no longer protects its media; a live
    holder still does. No setting is saved: the default 30 days applies."""
    root = _root(tmp_path)
    store = _store(root)
    states = {"op-run": "active", "op-unknown": "unknown"}
    finished = _generated(store, b"finished, old")
    fresh = _generated(store, b"finished, new", age=DAY)
    running = _generated(store, b"running job", owner="op-run")
    unknown = _generated(store, b"undecided job", owner="op-unknown")
    in_project = _generated(store, b"used by a project")
    _hold(store, in_project, "project", "project-1")
    on_canvas = _generated(store, b"on a canvas")
    _hold(store, on_canvas, "canvas", "canvas-1")
    pinned = _generated(store, b"pinned by the person")
    _pin(store, pinned)
    retained = _generated(store, b"retained by its job")
    _hold(store, retained, "operation", "op-1", until=time.time_ns() + DAY)
    two_jobs = _generated(store, b"finished here, running there")
    _hold(store, two_jobs, "operation", "op-run")
    owners = lambda kind, owner: states.get(owner, "ended")  # noqa: E731
    value = _plan(root, list(cleanup.MEDIA), artifact_store=store, owner_state=owners)
    assert [item["id"] for item in value["items"]] == [finished.artifact_id]
    protected = value["rows"][0]["protected"]
    assert protected["kept_by_settings"]["count"] == 1  # fresh: younger than 30 days
    assert protected["owner_active"]["count"] == 2 and protected["owner_unknown"]["count"] == 1
    for reason in ("project", "canvas", "pinned", "retained"):
        assert protected[reason]["count"] == 1, reason
    result = _apply(root, value, artifact_store=store, owner_state=owners)
    assert result["categories"]["media.image"]["deleted"] == 1 and store.get(finished.artifact_id) is None
    for kept in (fresh, running, unknown, in_project, on_canvas, pinned, retained, two_jobs):
        assert store.get(kept.artifact_id) is not None


def test_cleaned_media_of_a_finished_operation_reads_as_media_cleaned(tmp_path):
    """storage-keep: whatever still lists the operation gets a plain "media cleaned" answer, not a broken link."""
    from agent_rocko.product_application_services import build_core_product_application_services
    from .test_product_application_services import _context
    root = _root(tmp_path)
    store = _store(root)
    gone = _generated(store, b"finished, old")
    kept = _generated(store, b"finished, new", age=DAY)
    value = _plan(root, ["media.image"], artifact_store=store, owner_state=_ended)
    _apply(root, value, artifact_store=store, owner_state=_ended)
    assert isinstance(store.cleaned_at_ns(gone.artifact_id), int)
    never = "sha256:" + "0" * 64
    assert store.cleaned_at_ns(kept.artifact_id) is None and store.cleaned_at_ns(never) is None
    assert store.cleaned_at_ns("not-an-id") is None
    registry = build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store)
    for capability in ("artifacts.read", "artifacts.content"):
        answer = registry.invoke(capability, _context("cleaned-" + capability, "artifacts:read"),
                                 {"artifact_id": gone.artifact_id})
        assert (answer.status, answer.error_code) == (410, "artifacts.cleaned"), capability
        assert answer.error_message.startswith("Media cleaned")
        missing = registry.invoke(capability, _context("never-" + capability, "artifacts:read"), {"artifact_id": never})
        assert (missing.status, missing.error_code) == (404, "artifacts.not_found"), capability
    assert registry.invoke("artifacts.read", _context("kept", "artifacts:read"), {"artifact_id": kept.artifact_id}).ok


# --- Media plan and apply -------------------------------------------------------------------------------------------

def test_apply_removes_exactly_the_reviewed_media_and_counts_what_it_freed(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    first, second, third = (_generated(store, content) for content in (b"one", b"two two", b"three"))
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended,
                  max_items=2)
    assert value["truncated"] and [item["id"] for item in value["items"]] == [first.artifact_id, second.artifact_id]
    log = _Log()
    result = _apply(root, value, artifact_store=store, owner_state=_ended, log=log)
    assert result["categories"]["media.image"]["deleted"] == 2
    assert result["freed_bytes"] == first.size_bytes + second.size_bytes
    assert store.get(first.artifact_id) is None and store.get(second.artifact_id) is None
    assert store.get(third.artifact_id)  # eligible, but not in the plan
    assert result["freed_since_shrink"]["freed_bytes"] == result["freed_bytes"]
    saved = json.loads((root / cleanup.FREED_COUNTER).read_text())
    assert saved["freed_bytes"] == result["freed_bytes"] and saved["by_category"] == {"media.image": 10}
    (row,) = log.rows
    assert row["event_type"] == "storage.cleanup.category" and row["details"]["category"] == "media.image"
    assert row["details"]["deleted"] == 2 and row["details"]["freed_bytes"] == 10


def test_a_review_hash_that_does_not_match_refuses_the_whole_plan(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    first = _generated(store, b"one")
    second = _generated(store, b"two")
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    with pytest.raises(StorageCleanupConflict):
        _apply(root, value, "0" * 64, artifact_store=store, owner_state=_ended)
    tampered = {**value, "items": value["items"][:1]}
    with pytest.raises(StorageCleanupConflict):
        _apply(root, tampered, value["review_sha256"], artifact_store=store, owner_state=_ended)
    with pytest.raises(ValueError):
        _apply(root, value, "not a hash", artifact_store=store, owner_state=_ended)
    assert store.get(first.artifact_id) and store.get(second.artifact_id)


def test_an_old_plan_or_a_plan_for_another_root_is_refused(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    _generated(store, b"one")
    stale = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended,
                  now_ns=time.time_ns() - 2 * cleanup.PLAN_MAX_AGE_NS)
    with pytest.raises(StorageCleanupConflict):
        _apply(root, stale, artifact_store=store, owner_state=_ended)
    other = tmp_path / "other"
    other.mkdir()
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    with pytest.raises(StorageCleanupConflict):
        cleanup.apply(other, value, value["review_sha256"], artifact_store=store, owner_state=_ended)


def test_an_item_that_became_protected_after_the_plan_is_kept_and_says_why(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    pinned, restarted, plain = (_generated(store, content, owner=owner) for content, owner in (
        (b"to be pinned", "op-1"), (b"restarted", "op-2"), (b"plain", "op-3")))
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    assert len(value["items"]) == 3
    _pin(store, pinned)
    result = _apply(root, value, artifact_store=store,
                    owner_state=lambda kind, owner: "active" if owner == "op-2" else "ended")
    reasons = {row["id"]: row["reason"] for row in result["results"]}
    assert reasons == {pinned.artifact_id: "pinned", restarted.artifact_id: "owner_active",
                       plain.artifact_id: "deleted"}
    assert store.get(pinned.artifact_id) and store.get(restarted.artifact_id) and not store.get(plain.artifact_id)
    assert result["categories"]["media.image"]["kept"] == {"pinned": 1, "owner_active": 1}


def test_no_owner_reader_keeps_every_referenced_item(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    image = _generated(store, b"one")
    value = _plan(root, ["media.image"], {"older_than_days": 0}, artifact_store=store)
    assert value["items"] == [] and value["rows"][0]["protected"]["owner_unknown"]["count"] == 1
    forged = _plan(root, ["media.image"], {"older_than_days": 0}, artifact_store=store, owner_state=_ended)
    result = _apply(root, forged, artifact_store=store)  # the store checks again: unknown owner keeps it
    assert result["results"][0]["reason"] == "owner_unknown" and store.get(image.artifact_id)


def test_one_failing_item_does_not_stop_the_rest(tmp_path, monkeypatch):
    root = _root(tmp_path)
    store = _store(root)
    first, second, third = (_generated(store, content) for content in (b"one", b"two", b"three"))
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    real = store.release_finished_generation

    def flaky(artifact_id, **options):
        if artifact_id == second.artifact_id:
            raise OSError("disk said no")
        return real(artifact_id, **options)
    monkeypatch.setattr(store, "release_finished_generation", flaky)
    log = _Log()
    result = _apply(root, value, artifact_store=store, owner_state=_ended, log=log)
    assert [row["reason"] for row in result["results"]] == ["deleted", "failed", "deleted"]
    assert result["categories"]["media.image"]["failed"] == {"OSError": 1}
    assert not store.get(first.artifact_id) and store.get(second.artifact_id) and not store.get(third.artifact_id)
    assert log.rows[0]["outcome"] == "failed"


def test_apply_reads_each_owner_again_for_every_item(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    first = _generated(store, b"first", owner="op-1")
    second = _generated(store, b"second", owner="op-1")
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    calls = []

    def restarted_after_the_first_item(kind, owner):
        calls.append(owner)
        return "ended" if len(calls) == 1 else "active"
    result = _apply(root, value, artifact_store=store, owner_state=restarted_after_the_first_item)
    assert [row["reason"] for row in result["results"]] == ["deleted", "owner_active"]
    assert calls == ["op-1", "op-1"] and not store.get(first.artifact_id) and store.get(second.artifact_id)


def _upload(store, content, *, age=OLD, producer="agent-rocko.vme.upload"):
    return store.put_bytes(content, media_type="image/png", producer=producer, created_at_ns=time.time_ns() - age)


def test_uploads_have_their_own_row_and_unrecorded_media_is_in_none(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    _save(root, keep_media_days=1)
    generated = _generated(store, b"generated")
    upload = _upload(store, b"my upload")
    used = _upload(store, b"used upload")
    store.add_reference(ProductArtifactReference("hosted-1-input-0", used.artifact_id, "job", "hosted-1", "input",
                                                 time.time_ns() - OLD, None))
    stray = store.put_bytes(b"stray", media_type="image/png", producer="test", created_at_ns=time.time_ns() - OLD)
    result = cleanup.inventory(root, artifact_store=store, owner_state=_ended, mountinfo=tmp_path / "none")
    rows = {row["id"]: row for row in result["categories"]}
    assert rows["media.image"]["count"] == 1 and rows["media.image"]["would_free_bytes"] == generated.size_bytes
    imported = rows[cleanup.IMPORTED]
    assert imported["count"] == 2 and imported["would_free_count"] == 0  # settings never take uploads
    assert imported["protected"] == {"referenced": {"count": 1, "bytes": used.size_bytes},
                                     "kept_by_settings": {"count": 1, "bytes": upload.size_bytes}}
    assert result["no_generation_record"]["count"] == 1
    assert result["no_generation_record"]["bytes"] == stray.size_bytes
    value = _plan(root, ["media.image"], artifact_store=store, owner_state=_ended)
    assert [item["id"] for item in value["items"]] == [generated.artifact_id]
    for limits in (None, {"max_total_gb": 1}):
        with pytest.raises(ValueError):
            _plan(root, [cleanup.IMPORTED], limits, artifact_store=store, owner_state=_ended)
    assert cleanup.IMPORTED not in cleanup._categories(None)
    # Rework item 3: a request naming no categories (Rocko's "clean up storage") never plans what the person chooses.
    assert not set(cleanup.CHOSEN_ONLY) & set(cleanup._categories(None))
    assert {cleanup.JOB_COPIES, cleanup.RENDER_TEMPORARIES} <= set(cleanup.CHOSEN_ONLY)
    assert "cli-job-cache" in cleanup._categories(None) and "test-leftovers" in cleanup._categories(None)


def test_an_explicit_request_removes_old_unreferenced_uploads_only(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    old, new = _upload(store, b"old upload"), _upload(store, b"new upload", age=DAY // 2)
    used = _upload(store, b"used upload", producer="agent-rocko.vme.ingress")
    store.add_reference(ProductArtifactReference("project-ref", used.artifact_id, "project", "p-1", "media",
                                                 time.time_ns(), None))
    generated = _generated(store, b"generated")
    value = _plan(root, [cleanup.IMPORTED], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    assert [item["id"] for item in value["items"]] == [old.artifact_id]
    forged_items = value["items"] + [{"category": cleanup.IMPORTED, "id": generated.artifact_id, "bytes": 1,
                                      "created_at_ns": 1, "why": "older_than"}]
    forged = {**value, "items": forged_items, "review_sha256": cleanup._review(value["basis"], forged_items)}
    result = _apply(root, forged, artifact_store=store, owner_state=_ended)
    reasons = {row["id"]: row["reason"] for row in result["results"]}
    assert reasons == {old.artifact_id: "deleted", generated.artifact_id: "not_imported"}
    assert not store.get(old.artifact_id) and store.get(new.artifact_id) and store.get(used.artifact_id)
    assert store.get(generated.artifact_id)


@pytest.mark.parametrize("bad", ['{"schema_version":1,"freed_bytes":0,"by_category":{"media.image":"bad"}}',
                                 '{"schema_version":1,"freed_bytes":-5}', "[1, 2]", "not json"])
def test_a_bad_counter_never_fails_apply_and_is_replaced_by_a_reset_one(tmp_path, bad):
    root = _root(tmp_path)
    store = _store(root)
    image = _generated(store, b"one")
    (root / cleanup.FREED_COUNTER).write_text(bad)
    assert cleanup.freed_since_shrink(root) == {"readable": False}
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    result = _apply(root, value, artifact_store=store, owner_state=_ended)
    assert result["results"][0]["reason"] == "deleted" and not store.get(image.artifact_id)
    assert result["counter_problem"] == "counter_reset"
    counter = cleanup.freed_since_shrink(root)
    assert counter["readable"] and counter["freed_bytes"] == image.size_bytes and counter["reset_at_ns"]
    assert counter["by_category"] == {"media.image": image.size_bytes}


def test_an_unwritable_counter_never_fails_apply(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    image = _generated(store, b"one")
    (root / cleanup.FREED_COUNTER).mkdir()  # cannot be opened as a file
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    result = _apply(root, value, artifact_store=store, owner_state=_ended)
    assert result["results"][0]["reason"] == "deleted" and result["freed_bytes"] == image.size_bytes
    assert result["counter_problem"].startswith("counter_not_written:")


def test_a_size_cap_takes_the_oldest_releasable_media_until_the_library_fits(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    items = [_generated(store, bytes([index]) * 1000, age=(10 - index) * DAY) for index in range(5)]
    value = _plan(root, ["media.image"], {"max_total_gb": 2500 / 1024 ** 3}, artifact_store=store,
                  owner_state=_ended)
    assert [item["id"] for item in value["items"]] == [items[0].artifact_id, items[1].artifact_id,
                                                       items[2].artifact_id]
    assert {item["why"] for item in value["items"]} == {"over_size"}


# --- Test leftovers -------------------------------------------------------------------------------------------------

def _leftovers(root):
    (root / "dev-tests" / "deep").mkdir(parents=True)
    (root / "dev-tests" / "deep" / "scratch.txt").write_text("x" * 5000)
    (root / "qa").mkdir()
    (root / "qa" / "out.log").write_text("qa")
    (root / "fence-probe-0123abcd").write_text("")
    (root / "maintenance").mkdir()
    (root / "fence-probe-feed.sqlite3").write_text("")  # database-named: not trusted as a leftover
    (root / "settings").mkdir()
    (root / "settings" / "keep.txt").write_text("never touched")
    (root / "output.txt").write_text("not a leftover name")


@linux_removal
def test_test_leftovers_go_and_nothing_else_does(tmp_path):
    root = _root(tmp_path)
    _leftovers(root)
    value = _plan(root, ["test-leftovers"], {"older_than_days": 0})
    assert sorted(item["id"] for item in value["items"]) == ["dev-tests", "fence-probe-0123abcd", "maintenance", "qa"]
    assert value["rows"][0]["protected"]["not_a_known_leftover"]["count"] == 1
    result = _apply(root, value)
    assert result["categories"]["test-leftovers"]["deleted"] == 4 and result["freed_bytes"] > 5000
    assert sorted(os.listdir(root)) == sorted([cleanup.FREED_COUNTER, "fence-probe-feed.sqlite3", "output.txt",
                                               "settings"])
    assert (root / "settings" / "keep.txt").read_text() == "never touched"


def test_test_leftovers_by_settings_wait_for_keep_work_days(tmp_path):
    root = _root(tmp_path)
    _leftovers(root)
    assert _plan(root, ["test-leftovers"])["items"] == []  # just written: newer than 14 days
    past = time.time() - 30 * 86_400
    for folder, _dirs, files in os.walk(root / "dev-tests"):
        for name in files + [""]:
            os.utime(os.path.join(folder, name) if name else folder, (past, past))
    assert [item["id"] for item in _plan(root, ["test-leftovers"])["items"]] == ["dev-tests"]


@linux_removal
def test_a_leftover_replaced_since_the_plan_is_kept(tmp_path):
    root = _root(tmp_path)
    _leftovers(root)
    value = _plan(root, ["test-leftovers"], {"older_than_days": 0})
    os.rename(root / "qa", root / "qa-old")
    (root / "qa").mkdir()
    (root / "qa" / "new.txt").write_text("new")
    result = _apply(root, value)
    reasons = {row["id"]: row["reason"] for row in result["results"]}
    assert reasons["qa"] == "changed_since_plan" and (root / "qa" / "new.txt").exists()
    assert reasons["dev-tests"] == "deleted"


def test_a_path_outside_the_category_is_never_removed_even_with_a_matching_hash(tmp_path):
    root = _root(tmp_path)
    _leftovers(root)
    value = _plan(root, ["test-leftovers"], {"older_than_days": 0})
    forged_items = [dict(item) for item in value["items"]]
    forged_items[0] = {**forged_items[0], "id": "settings", "paths": ["settings"]}
    forged_items.append({"category": "test-leftovers", "id": "../outside", "paths": ["../outside"], "bytes": 1,
                         "identity": [0, 0]})
    (tmp_path / "outside").mkdir()
    forged = {**value, "items": forged_items}
    forged["review_sha256"] = cleanup._review(forged["basis"], forged_items)
    result = _apply(root, forged)
    errors = [row.get("error") for row in result["results"] if row["reason"] == "failed"]
    assert errors == ["not_a_category_path", "not_a_category_path"]
    assert (root / "settings" / "keep.txt").exists() and (tmp_path / "outside").exists()


@linux_removal
def test_links_are_never_followed(tmp_path):
    root = _root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep me")
    (root / "dev-tests").mkdir()
    try:
        os.symlink(outside, root / "dev-tests" / "link-to-outside", target_is_directory=True)
        os.symlink(outside, root / "qa", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links cannot be made here")
    value = _plan(root, ["test-leftovers"], {"older_than_days": 0})
    assert [item["id"] for item in value["items"]] == ["dev-tests"]
    assert value["rows"][0]["protected"]["symbolic_link"]["count"] == 1
    result = _apply(root, value)
    assert result["categories"]["test-leftovers"]["deleted"] == 1
    assert (outside / "precious.txt").read_text() == "keep me" and os.path.islink(root / "qa")


def _mounted_leftover(tmp_path):
    root = _root(tmp_path)
    (root / "dev-tests" / "mounted").mkdir(parents=True)
    (root / "dev-tests" / "mounted" / "model.bin").write_text("weights")
    (root / "dev-tests" / "plain.txt").write_text("plain")
    return root, _mountinfo(tmp_path, os.path.realpath(root / "dev-tests" / "mounted"))


def test_a_leftover_with_another_volume_inside_is_never_planned(tmp_path):
    root, mountinfo = _mounted_leftover(tmp_path)
    value = cleanup.plan(root, ["test-leftovers"], {"older_than_days": 0}, mountinfo=mountinfo)
    assert value["rows"][0]["size_complete"] is False and value["items"] == []
    assert value["rows"][0]["protected"]["not_fully_measured"]["count"] == 1


@linux_removal
def test_the_removal_never_enters_another_volume(tmp_path):
    root, mountinfo = _mounted_leftover(tmp_path)
    volume = cleanup._Volume(root, mountinfo)
    freed, problem = cleanup._remove_tree(root / "dev-tests", volume, lambda: False)
    assert problem == "other_volume_inside" and freed > 0
    assert (root / "dev-tests" / "mounted" / "model.bin").read_text() == "weights"
    assert not (root / "dev-tests" / "plain.txt").exists()


@linux_removal
def test_a_folder_swapped_for_a_link_during_the_removal_is_not_followed(tmp_path, monkeypatch):
    root = _root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep me")
    (root / "qa" / "sub").mkdir(parents=True)
    (root / "qa" / "sub" / "old.log").write_text("old")
    real = cleanup._open_folder

    def swap_then_open(name, parent_fd, device):
        if name == "sub":  # listed as a folder; replaced by a link before it is opened
            os.rename(root / "qa" / "sub", tmp_path / "sub-moved")
            os.symlink(outside, root / "qa" / "sub", target_is_directory=True)
        return real(name, parent_fd, device)
    monkeypatch.setattr(cleanup, "_open_folder", swap_then_open)
    volume = cleanup._Volume(root, root.parent / "no-mountinfo")
    _freed, problem = cleanup._remove_tree(root / "qa", volume, lambda: False)
    assert problem == "changed_during_removal"
    assert (outside / "precious.txt").read_text() == "keep me" and os.path.islink(root / "qa" / "sub")


@pytest.mark.skipif(cleanup.FD_REMOVAL, reason="Windows: no directory-handle calls")
def test_without_directory_handle_calls_nothing_on_disk_is_removed(tmp_path):
    root = _root(tmp_path)
    _leftovers(root)
    value = _plan(root, ["test-leftovers"], {"older_than_days": 0})
    result = _apply(root, value)
    assert {row["reason"] for row in result["results"]} == {"removal_unsupported"}
    assert (root / "dev-tests" / "deep" / "scratch.txt").exists() and (root / "qa" / "out.log").exists()
    assert (root / "fence-probe-0123abcd").exists()


def test_a_file_rewritten_in_place_at_the_same_size_changes_the_reviewed_listing(tmp_path):
    root = _root(tmp_path)
    (root / "qa").mkdir()
    old = root / "qa" / "old.log"
    old.write_text("A" * 100)
    newer = root / "qa" / "newer.log"
    newer.write_text("newer")
    past = time.time() - 30 * 86_400
    os.utime(old, (past, past))
    value = _plan(root, ["test-leftovers"], {"older_than_days": 0})
    (item,) = value["items"]
    assert len(item["reviewed"]["listing_sha256"]) == 64
    with open(old, "r+") as stream:  # same size and allocation, still older than the newest file
        stream.write("B" * 100)
    os.utime(old, (past + 60, past + 60))
    again = cleanup._measure(root / "qa", cleanup._Volume(root, root.parent / "none"), lambda: False)
    assert again["entries"] == item["reviewed"]["entries"] and again["bytes"] == item["reviewed"]["bytes"]
    assert again["newest_ns"] == item["reviewed"]["newest_ns"]  # what the earlier fingerprint compared
    result = _apply(root, value)
    assert result["results"][0]["reason"] == "contents_changed_since_plan" and old.read_text() == "B" * 100


@linux_removal
def test_a_parent_replaced_by_a_link_after_its_check_is_never_followed(tmp_path, monkeypatch):
    fcntl = pytest.importorskip("fcntl")  # noqa: F841 - the cache owner's lock
    root = _root(tmp_path)
    (root / "cli-job-cache").mkdir()
    (root / "cli-job-cache" / ("e" * 16 + ".part")).write_text("partial clone")
    outside = tmp_path / "outside"
    outside.mkdir()
    value = _plan(root, ["cli-job-cache"], {"older_than_days": 0})
    (item,) = value["items"]
    real = cleanup._open_parent

    def swap_after_open(volume, parts):
        handle = real(volume, parts)  # the verified parent; then the folder is renamed and a link put in its place
        os.rename(root / "cli-job-cache", tmp_path / "cache-moved")
        os.symlink(outside, root / "cli-job-cache", target_is_directory=True)
        return handle
    (outside / ("e" * 16 + ".part")).write_text("a matching file outside the state root")
    monkeypatch.setattr(cleanup, "_open_parent", swap_after_open)
    result = _apply(root, value)
    assert result["results"][0]["reason"] == "deleted"  # removed through the kept handle: the real one
    assert not (tmp_path / "cache-moved" / ("e" * 16 + ".part")).exists()
    assert (outside / ("e" * 16 + ".part")).read_text() == "a matching file outside the state root"


def test_a_leftover_whose_contents_changed_since_the_plan_is_kept(tmp_path):
    root = _root(tmp_path)
    _leftovers(root)
    value = _plan(root, ["test-leftovers"], {"older_than_days": 0})
    reviewed = {item["id"]: item["reviewed"] for item in value["items"]}
    assert reviewed["qa"]["entries"] == 1 and reviewed["dev-tests"]["entries"] == 2
    (root / "qa" / "added-after-the-plan.txt").write_text("not reviewed")  # same folder, new contents
    with open(root / "fence-probe-0123abcd", "w") as probe:
        probe.write("written after the plan")
    result = _apply(root, value)
    reasons = {row["id"]: row["reason"] for row in result["results"]}
    assert reasons["qa"] == reasons["fence-probe-0123abcd"] == "contents_changed_since_plan"
    assert (root / "qa" / "added-after-the-plan.txt").exists() and (root / "fence-probe-0123abcd").exists()


# --- Clone caches (the owner's flock: Linux) ------------------------------------------------------------------------

def _cache(root, key, *, used_days_ago):
    folder = root / "cli-job-cache" / f"{key}.git"
    folder.mkdir(parents=True)
    (folder / "HEAD").write_text("ref: refs/heads/main\n")
    stamp = folder / "ar-used"
    stamp.write_text("")
    past = time.time() - used_days_ago * 86_400
    os.utime(stamp, (past, past))
    (root / "cli-job-cache" / f"{key}.json").write_text("{}")
    return folder


@linux_removal
def test_idle_clone_caches_go_under_their_lock_and_a_busy_or_used_one_stays(tmp_path):
    fcntl = pytest.importorskip("fcntl")
    root = _root(tmp_path)
    idle = _cache(root, "a" * 16, used_days_ago=30)
    busy = _cache(root, "b" * 16, used_days_ago=30)
    used = _cache(root, "c" * 16, used_days_ago=30)
    fresh = _cache(root, "d" * 16, used_days_ago=0)
    (root / "cli-job-cache" / "notes.txt").write_text("not a cache name")
    value = _plan(root, ["cli-job-cache"])  # settings: project_copy_days 7
    assert sorted(item["id"] for item in value["items"]) == [f"cli-job-cache/{k * 16}.git" for k in "abc"]
    assert value["rows"][0]["protected"]["recently_used"]["count"] == 1
    holder = open(root / "cli-job-cache" / ("b" * 16 + ".lock"), "a+")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.utime(used / "ar-used")  # a job used it after the plan
    try:
        result = _apply(root, value)
    finally:
        holder.close()
    reasons = {row["id"]: row["reason"] for row in result["results"]}
    assert reasons == {f"cli-job-cache/{'a' * 16}.git": "deleted", f"cli-job-cache/{'b' * 16}.git": "in_use",
                       f"cli-job-cache/{'c' * 16}.git": "used_since_plan"}
    assert not idle.exists() and not (root / "cli-job-cache" / ("a" * 16 + ".json")).exists()
    assert busy.exists() and used.exists() and fresh.exists()
    assert (root / "cli-job-cache" / "notes.txt").exists()


def test_project_copy_days_zero_keeps_every_cache(tmp_path):
    root = _root(tmp_path)
    _cache(root, "a" * 16, used_days_ago=300)
    (root / "cli-job-cache" / ("e" * 16 + ".part")).mkdir()
    _save(root, project_copy_days=0)
    value = _plan(root, ["cli-job-cache"])
    assert value["items"] == [] and value["rows"][0]["protected"]["kept_by_settings"]["count"] == 2


# --- Inventory and owner readers ------------------------------------------------------------------------------------

def test_the_inventory_lists_every_category_with_sizes_and_reasons(tmp_path):
    root = _root(tmp_path)
    store = _store(root)
    _generated(store, b"finished", age=DAY)  # younger than the default 30 media days
    pinned = _generated(store, b"pinned")
    _pin(store, pinned)
    (root / "self-build" / "candidates").mkdir(parents=True)
    (root / "self-build" / "candidates" / "c.txt").write_text("x" * 100)
    (root / "dev-tests").mkdir()
    result = cleanup.inventory(root, artifact_store=store, owner_state=_ended, mountinfo=tmp_path / "none")
    rows = {row["id"]: row for row in result["categories"]}
    assert list(rows) == list(cleanup.CATEGORIES) and result["mutates"] is False
    image = rows["media.image"]
    assert image["count"] == 2 and image["would_free_count"] == 0  # one too new, one pinned
    assert image["protected"] == {"pinned": {"count": 1, "bytes": 6}, "kept_by_settings": {"count": 1, "bytes": 8}}
    assert rows["self-build"]["cleanable"] is False and rows["self-build"]["bytes"] >= 100
    assert rows["self-build"]["why_not_cleaned"] == cleanup.INVENTORY_ONLY["self-build"]
    assert rows["test-leftovers"]["protected"] == {"recently_changed": {"count": 1, "bytes": rows["test-leftovers"]
                                                                        ["bytes"]}}
    assert result["freed_since_shrink"]["freed_bytes"] == 0 and result["settings"]["readable"]


def test_inventory_only_categories_are_never_planned(tmp_path):
    root = _root(tmp_path)
    (root / "cli-jobs" / "x").mkdir(parents=True)
    value = _plan(root, ["cli-jobs", "application-updates"], {"older_than_days": 0})
    assert value["items"] == [] and set(value["not_cleanable"]) == {"cli-jobs", "application-updates"}
    with pytest.raises(ValueError):
        _plan(root, ["artifacts"], {"older_than_days": 0})
    with pytest.raises(ValueError):
        _plan(root, ["test-leftovers"], {})


def test_the_owner_readers_say_ended_only_for_finished_work():
    class Snapshot:
        def __init__(self, state, truth="known"):
            self.state = state
            self.failure = None if truth is None else type("Failure", (), {"truth_state": truth})()

    class Directory:
        def snapshot(self, owner_id):
            if owner_id == "broken":
                raise ValueError("unreadable")
            if owner_id == "failed-unsure":
                return Snapshot("failed", "indeterminate")
            return None if owner_id == "missing" or owner_id.startswith("hosted-") else Snapshot(owner_id)
    read = cleanup.operation_directory_owner_state(Directory())
    assert [read("operation", state) for state in ("completed", "failed", "cancelled")] == ["ended"] * 3
    assert [read("operation", state) for state in ("active", "queued", "paused", "cancel_requested")] == ["active"] * 4
    assert [read("operation", state) for state in ("indeterminate", "missing", "broken", "failed-unsure")] == [
        "unknown"] * 4

    class Hosted:
        def cleanup_owner_state(self, owner_id):
            if owner_id == "hosted-gone":
                raise KeyError(owner_id)
            return owner_id.split("-")[1]
    hosted = cleanup.hosted_media_owner_state(Hosted())
    assert hosted("job", "hosted-ended") == "ended" and hosted("job", "hosted-active") == "active"
    assert hosted("job", "hosted-gone") == "unknown" and hosted("job", "hosted-whatever") == "unknown"
    assert hosted("operation", "hosted-ended") == "unknown"
    assert cleanup.hosted_media_owner_state(object())("job", "hosted-x") == "unknown"  # no public reader
    both = cleanup.combine_owner_states(read, hosted)
    assert both("job", "hosted-ended") == "ended" and both("operation", "active") == "active"
    assert both("operation", "missing") == "unknown"


def _hosted(state, *, kind="video", remote=None, active=False, unreadable=False):
    """The real HostedMediaRuntime.cleanup_owner_state over one saved document (its own _with_controls rule)."""
    import threading
    from agent_rocko.hosted_media_runtime import HostedMediaRuntime

    class Runtime:
        _lock = threading.RLock()
        _active = {"hosted-1": object()} if active else {}

        def status(self, operation_id):
            if unreadable:
                raise ValueError("Hosted media progress identity differs")
            return HostedMediaRuntime._with_controls({
                "operation_id": operation_id, "state": state, "updated_at_ns": 1, "attempt": 1,
                "request_sha256": "0" * 64, "artifact_ids": [], "remote_request_id": remote,
                "request": {"kind": kind}})
    return HostedMediaRuntime.cleanup_owner_state(Runtime(), "hosted-1")


def test_a_hosted_job_that_can_still_resume_or_import_is_not_ended():
    assert _hosted("failed", remote="req-1") == "active"  # a video with a remote request resumes
    assert _hosted("cancelled", remote="req-1") == "active"
    assert _hosted("import_failed") == "active"  # its saved output can be imported again
    assert _hosted("indeterminate", remote="req-1") == "active"
    assert _hosted("indeterminate") == "unknown"  # nothing to resume, but undecided
    assert _hosted("removing") == "unknown"
    assert _hosted("running") == "active" and _hosted("completed", active=True) == "active"
    assert _hosted("completed", unreadable=True) == "unknown"
    assert _hosted("failed", kind="image", remote="req-1") == "ended"  # images never resume
    assert _hosted("failed") == "ended" and _hosted("cancelled") == "ended" and _hosted("completed") == "ended"


def test_a_stopped_apply_counts_what_it_freed_item_by_item(tmp_path):
    """Rework 3 (finding 3): stop_check is asked between items; the counter holds what was removed before it."""
    root = _root(tmp_path)
    store = _store(root)
    first = _generated(store, b"first image", age=OLD + DAY)
    _generated(store, b"second image", owner="op-2")
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    assert value["total_count"] == 2
    asked, totals = [], {}

    def stop_after_one():
        asked.append(1)
        return len(asked) > 1
    result = _apply(root, value, artifact_store=store, owner_state=_ended, stop_check=stop_after_one, totals=totals)
    assert result["stopped"] is True and len(asked) == 2
    assert [row["reason"] for row in result["results"]] == ["deleted", "not_done_stopped"]
    assert result["results"][0]["id"] == first.artifact_id
    assert totals["media.image"] == {"deleted": 1, "freed_bytes": first.size_bytes, "kept": {}, "failed": {},
                                     "not_done": 1}
    assert cleanup.freed_since_shrink(root)["freed_bytes"] == first.size_bytes




def test_fix4_a_held_counter_lock_is_waited_on_briefly_then_reported(tmp_path, monkeypatch):
    root = _root(tmp_path)
    store = _store(root)
    old = _generated(store, b"old image")
    value = _plan(root, ["media.image"], {"older_than_days": 1}, artifact_store=store, owner_state=_ended)
    monkeypatch.setattr(cleanup, "COUNTER_LOCK_SECONDS", 0.2)
    assert cleanup._counter_lock.acquire()  # held elsewhere and never let go
    try:
        started = time.monotonic()
        result = _apply(root, value, artifact_store=store, owner_state=_ended)
    finally:
        cleanup._counter_lock.release()
    assert time.monotonic() - started < 5
    assert result["categories"]["media.image"]["deleted"] == 1 and store.get(old.artifact_id) is None
    assert result["counter_problem"] == "counter_not_written:CounterBusy"
