"""Contract tests for the first AR-owned VME Linux capability slice."""

from __future__ import annotations

import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import agent_rocko.vme_project_store as vme_project_store
from agent_rocko.vme_project_store import (
    AgentRockoVmeProjectStore,
    VME_PROJECT_SCHEMA,
    VME_RENDER_CONTRACT,
    VmeProjectConflictError,
    VmeProjectInventoryPage,
    empty_vme_project,
)


def _project(label: str = "test") -> dict:
    value = empty_vme_project()
    value["label"] = label
    return value


def _artifact_id(character: str) -> str:
    return "sha256:" + character * 64


def _project_with_audio_clip() -> dict:
    project = _project("audio-beats")
    project["media_bin"] = [
        {
            "media_id": "music-media",
            "artifact_id": _artifact_id("a"),
            "sha256": "a" * 64,
            "size_bytes": 128,
            "media_type": "audio/wav",
        }
    ]
    project["timeline"]["clips"] = [
        {
            "id": "music-clip",
            "type": "audio",
            "track": 1,
            "media_id": "music-media",
            "timeline_start": 0.0,
            "in_time": 0.0,
            "duration": 5.0,
        }
    ]
    return project


def _bound_beat_source(**changes) -> dict:
    source = {
        "id": "music-beats",
        "mode": "audio_clip",
        "audio_clip_id": "music-clip",
        "beat_map_artifact_id": _artifact_id("b"),
        "processing_receipt_artifact_id": _artifact_id("c"),
        "offset": 0.25,
    }
    source.update(changes)
    return source


def test_current_project_is_created_in_ar_state_and_uses_strong_cas(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")

    original = store.load_current()
    assert original["project"]["schema"] == VME_PROJECT_SCHEMA
    assert original["project"]["timeline"]["render_contract"] == VME_RENDER_CONTRACT
    assert original["change_token"].startswith("current:sha256:")

    saved = store.save_current(
        _project("current"),
        expected_change_token=original["change_token"],
    )
    assert saved["project"]["label"] == "current"
    assert saved["change_token"] != original["change_token"]

    with pytest.raises(VmeProjectConflictError) as raised:
        store.save_current(
            _project("stale"),
            expected_change_token=original["change_token"],
        )
    assert raised.value.current_change_token == saved["change_token"]
    assert store.load_current()["project"]["label"] == "current"


def test_named_projects_use_revision_cas_atomic_backups_and_recovery(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    first = store.save_named(_project("one"), name="My Film", expected_revision=0)
    second = store.save_named(
        _project("two"), name="My Film", expected_revision=first["revision"]
    )

    assert second["revision"] == 2
    assert second["project"]["name"] == "My Film"
    assert second["media_imported"] is False
    assert "path" not in second

    project_file = store.root / "named" / "My Film" / "project.json"
    project_file.write_text("{broken", encoding="utf-8")
    recovered = store.load_named("My Film")
    assert recovered["revision"] == 1
    assert recovered["project"]["label"] == "one"
    assert recovered["recovery"] == {"recovered": True, "source": "backup_1"}


def test_same_expected_named_revision_commits_exactly_once(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")

    def save(label: str):
        try:
            return store.save_named(
                _project(label), name="Concurrent", expected_revision=0
            )
        except VmeProjectConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(save, ("a", "b")))

    assert sum(result is not None for result in results) == 1
    assert store.load_named("Concurrent")["revision"] == 1


def test_project_listing_has_no_private_paths_and_delete_is_guarded(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    saved = store.save_named(_project(), name="Safe Name", expected_revision=0)

    listing = store.list_projects()
    assert listing["truncated"] is False
    assert [row["name"] for row in listing["projects"]] == ["current", "Safe Name"]
    assert all("path" not in row for row in listing["projects"])

    with pytest.raises(ValueError, match="confirm=true"):
        store.delete_named(
            name="Safe Name", expected_revision=saved["revision"], confirmed=False
        )
    with pytest.raises(VmeProjectConflictError):
        store.delete_named(name="Safe Name", expected_revision=0, confirmed=True)
    assert store.delete_named(
        name="Safe Name", expected_revision=saved["revision"], confirmed=True
    ) == {"name": "Safe Name", "deleted": True, "revision": 1}
    with pytest.raises(FileNotFoundError):
        store.load_named("Safe Name")


def test_inventory_migrates_existing_projects_and_pages_by_opaque_identity(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    for name in ("Private Alpha", "Private Beta", "Private Gamma"):
        store.save_named(_project(name), name=name, expected_revision=0)

    assert not store.inventory_path.exists()
    pages: list[VmeProjectInventoryPage] = []
    after = None
    while True:
        page = store.inventory_page(after_item_id=after, limit=2)
        pages.append(page)
        if not page.has_more:
            break
        after = page.next_item_id

    projects = tuple(item for page in pages for item in page.projects)
    assert len(projects) == 4
    assert len({item.item_id for item in projects}) == 4
    assert all(item.item_id.startswith("vme-project-hmac:") for item in projects)
    assert all("Private" not in repr(item) for item in projects)
    assert {page.revision for page in pages} == {1}
    assert len({page.change_token for page in pages}) == 1
    assert store.inventory_path.is_file()


def test_inventory_restart_reuses_unchanged_metadata_without_project_reads(
    tmp_path, monkeypatch
):
    state_root = tmp_path / "state"
    store = AgentRockoVmeProjectStore(state_root)
    store.save_named(_project("one"), name="Private Film", expected_revision=0)
    original = store.inventory_page(limit=10)

    project_reads: list[str] = []
    real_read = vme_project_store.read_bounded_bytes

    def observed_read(path, *, max_bytes):
        candidate = Path(path)
        if candidate.name == "current_project.json" or candidate.name.startswith(
            "project.json"
        ):
            project_reads.append(candidate.name)
        return real_read(path, max_bytes=max_bytes)

    monkeypatch.setattr(vme_project_store, "read_bounded_bytes", observed_read)
    restarted = AgentRockoVmeProjectStore(state_root)
    restored = restarted.inventory_page(limit=10)

    assert project_reads == []
    assert restored.revision == original.revision
    assert restored.change_token == original.change_token
    assert tuple(item.item_id for item in restored.projects) == tuple(
        item.item_id for item in original.projects
    )


def test_inventory_reconciles_only_changed_or_missing_external_projects(
    tmp_path, monkeypatch
):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    store.save_named(_project("one"), name="First", expected_revision=0)
    store.save_named(_project("two"), name="Second", expected_revision=0)
    before = store.inventory_page(limit=10)
    first_path = store.root / "named" / "First" / "project.json"
    changed = store.load_named("First")["project"]
    changed["label"] = "externally changed"
    changed["revision"] = 2
    first_path.write_text(
        json.dumps(changed, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    shutil.rmtree(store.root / "named" / "Second")

    project_reads: list[str] = []
    real_read = vme_project_store.read_bounded_bytes

    def observed_read(path, *, max_bytes):
        candidate = Path(path)
        if candidate.name == "current_project.json" or candidate.name.startswith(
            "project.json"
        ):
            project_reads.append(str(candidate))
        return real_read(path, max_bytes=max_bytes)

    monkeypatch.setattr(vme_project_store, "read_bounded_bytes", observed_read)
    after = store.inventory_page(limit=10)

    assert len(project_reads) == 1
    assert Path(project_reads[0]) == first_path
    assert after.revision == before.revision + 1
    assert after.change_token != before.change_token
    assert len(after.projects) == 2
    assert any(item.revision == 2 for item in after.projects)


def test_inventory_corruption_rebuild_keeps_install_local_identities(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    store.save_named(_project("one"), name="Private Film", expected_revision=0)
    before = store.inventory_page(limit=10)
    store.inventory_path.write_text("{broken", encoding="utf-8")

    rebuilt = AgentRockoVmeProjectStore(tmp_path / "state").inventory_page(limit=10)

    assert tuple(item.item_id for item in rebuilt.projects) == tuple(
        item.item_id for item in before.projects
    )
    assert rebuilt.change_token == before.change_token
    json.loads(store.inventory_path.read_text(encoding="utf-8"))


def test_inventory_namespace_corruption_fails_closed_without_identity_rotation(
    tmp_path,
):
    state_root = tmp_path / "state"
    store = AgentRockoVmeProjectStore(state_root)
    store.inventory_page(limit=10)
    store.inventory_namespace_path.write_bytes(b"corrupt")

    with pytest.raises(ValueError, match="namespace is corrupt"):
        AgentRockoVmeProjectStore(state_root).inventory_page(limit=10)
    assert store.inventory_namespace_path.read_bytes() == b"corrupt"


def test_inventory_tracks_recovery_without_rechecking_unchanged_backup(tmp_path):
    state_root = tmp_path / "state"
    store = AgentRockoVmeProjectStore(state_root)
    first = store.save_named(_project("one"), name="Recoverable", expected_revision=0)
    store.save_named(
        _project("two"), name="Recoverable", expected_revision=first["revision"]
    )
    before = store.inventory_page(limit=10)
    project_file = store.root / "named" / "Recoverable" / "project.json"
    project_file.write_text("{broken", encoding="utf-8")

    recovered = store.inventory_page(limit=10)
    recovered_item = next(
        item for item in recovered.projects if item.project_kind == "named"
    )
    assert recovered_item.recovered is True
    assert recovered_item.revision == 1
    assert recovered_item.change_token not in {
        item.change_token for item in before.projects
    }

    restarted = AgentRockoVmeProjectStore(state_root)
    assert restarted.inventory_page(limit=10) == recovered


def test_inventory_managed_save_and_delete_are_effect_safely_reconciled(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    original = store.inventory_page(limit=10)
    saved = store.save_named(_project("new"), name="Managed", expected_revision=0)
    added = store.inventory_page(limit=10)

    assert added.revision == original.revision + 1
    assert len(added.projects) == 2
    store.delete_named(
        name="Managed", expected_revision=saved["revision"], confirmed=True
    )
    deleted = store.inventory_page(limit=10)
    assert deleted.revision == added.revision + 1
    assert len(deleted.projects) == 1


def test_inventory_identity_and_tokens_are_install_local_and_private(tmp_path):
    first_store = AgentRockoVmeProjectStore(tmp_path / "one")
    second_store = AgentRockoVmeProjectStore(tmp_path / "two")
    for store in (first_store, second_store):
        store.save_named(
            _project("same payload"), name="PRIVATE PROJECT NAME", expected_revision=0
        )
    first_page = first_store.inventory_page(limit=10)
    second_page = second_store.inventory_page(limit=10)
    first_named = next(
        item for item in first_page.projects if item.project_kind == "named"
    )
    second_named = next(
        item for item in second_page.projects if item.project_kind == "named"
    )
    raw_source_token = first_store.load_named("PRIVATE PROJECT NAME")["change_token"]

    assert first_named.item_id != second_named.item_id
    assert first_named.change_token != second_named.change_token
    assert raw_source_token not in repr(first_page)
    assert "PRIVATE PROJECT NAME" not in repr(first_page)
    assert first_store.inventory_namespace_path.read_bytes().hex() not in repr(
        first_page
    )
    assert (
        AgentRockoVmeProjectStore(tmp_path / "one").inventory_page(limit=10)
        == first_page
    )


def test_inventory_concurrent_pages_are_consistent(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    for index in range(8):
        store.save_named(
            _project(str(index)), name=f"Project {index}", expected_revision=0
        )
    expected = store.inventory_page(limit=100)

    with ThreadPoolExecutor(max_workers=8) as executor:
        pages = tuple(
            executor.map(lambda _: store.inventory_page(limit=100), range(32))
        )

    assert all(page == expected for page in pages)
    json.loads(store.inventory_path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "name",
    ["../escape", "/absolute", "bad/slash", "bad\\slash", ".", ""],
)
def test_project_names_cannot_escape_managed_state(tmp_path, name):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    with pytest.raises(ValueError):
        store.save_named(_project(), name=name, expected_revision=0)


def test_project_envelope_is_bounded_and_strict(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    invalid = _project()
    invalid["timeline"]["clips"] = {}
    with pytest.raises(ValueError, match="timeline.clips"):
        store.save_named(invalid, name="Invalid", expected_revision=0)

    invalid = _project()
    invalid["value"] = float("nan")
    with pytest.raises(ValueError, match="bounded JSON"):
        store.save_named(invalid, name="Invalid", expected_revision=0)

    schema = store.schema()
    assert schema["full_timeline_semantics_qualified"] is True
    assert schema["artifact_identity_required"] is True
    assert schema["filesystem_paths_allowed"] is False
    assert schema["json_schema"]["properties"]["schema"] == {
        "const": VME_PROJECT_SCHEMA
    }
    json.dumps(schema)


def test_project_rejects_private_paths_and_unregistered_media(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project = _project()
    project["timeline"]["clips"].append(
        {
            "id": "clip-1",
            "type": "video",
            "path": "/private/video.mp4",
            "track": 0,
            "timeline_start": 0,
            "duration": 1,
        }
    )
    with pytest.raises(ValueError, match="artifact identity"):
        store.save_named(project, name="No Paths", expected_revision=0)

    project["timeline"]["clips"][0].pop("path")
    project["timeline"]["clips"][0]["media_id"] = "missing"
    with pytest.raises(ValueError, match="not registered"):
        store.save_named(project, name="No Paths", expected_revision=0)


def test_project_persists_strict_clip_and_track_analyzed_beat_attachments(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project = _project_with_audio_clip()
    clip_source = _bound_beat_source()
    track_source = {
        "id": "track-beats",
        "mode": "audio_track",
        "audio_track": 1,
        "beat_map_artifact_id": _artifact_id("d"),
        "processing_receipt_artifact_id": _artifact_id("e"),
    }
    project["timeline"]["beat_sources"] = [clip_source, track_source]

    saved = store.save_named(project, name="Analyzed Beats", expected_revision=0)
    loaded = store.load_named("Analyzed Beats")["project"]

    assert saved["project"]["version"] == 1
    assert loaded["timeline"]["beat_sources"] == [clip_source, track_source]


@pytest.mark.parametrize(
    ("source", "message"),
    (
        (
            {
                "id": "partial",
                "mode": "audio_clip",
                "audio_clip_id": "music-clip",
                "beat_map_artifact_id": _artifact_id("b"),
            },
            "must bind both",
        ),
        (_bound_beat_source(bpm=120), "unsupported fields"),
        (_bound_beat_source(duration=5), "unsupported fields"),
        (_bound_beat_source(time_signature=[4, 4]), "unsupported fields"),
        (_bound_beat_source(analysis={}), "unsupported fields"),
        (_bound_beat_source(expression="unsafe"), "unsupported fields"),
        (_bound_beat_source(mode="manual_bpm"), "audio_clip or audio_track"),
        (_bound_beat_source(beat_map_artifact_id="not-cas"), "SHA-256"),
        (_bound_beat_source(audio_track=1), "unsupported fields"),
    ),
)
def test_bound_analyzed_beat_attachment_fields_are_exact(tmp_path, source, message):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project = _project_with_audio_clip()
    project["timeline"]["beat_sources"] = [source]

    with pytest.raises(ValueError, match=message):
        store.save_named(project, name="Invalid Beats", expected_revision=0)


def test_bound_analyzed_beat_attachments_are_timeline_only_and_unique(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project_level = _project_with_audio_clip()
    project_level["beat_sources"] = [_bound_beat_source()]
    with pytest.raises(ValueError, match="timeline-level"):
        store.save_named(project_level, name="Project Beats", expected_revision=0)

    nested = _project_with_audio_clip()
    nested["timeline"]["tracks"][1]["beat_sources"] = [_bound_beat_source()]
    with pytest.raises(ValueError, match="timeline-level"):
        store.save_named(nested, name="Nested Beats", expected_revision=0)

    duplicate = _project_with_audio_clip()
    duplicate["timeline"]["beat_sources"] = [
        _bound_beat_source(),
        _bound_beat_source(
            beat_map_artifact_id=_artifact_id("d"),
            processing_receipt_artifact_id=_artifact_id("e"),
        ),
    ]
    with pytest.raises(ValueError, match="source ids must be unique"):
        store.save_named(duplicate, name="Duplicate Beats", expected_revision=0)


def test_bound_analyzed_beat_selectors_require_one_concrete_audio_clip(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    missing = _project_with_audio_clip()
    missing["timeline"]["beat_sources"] = [
        _bound_beat_source(audio_clip_id="missing-clip")
    ]
    with pytest.raises(ValueError, match="one concrete audio clip"):
        store.save_named(missing, name="Missing Clip", expected_revision=0)

    ambiguous = _project_with_audio_clip()
    ambiguous["media_bin"].append(
        {
            "media_id": "second-media",
            "artifact_id": _artifact_id("f"),
            "sha256": "f" * 64,
            "size_bytes": 128,
            "media_type": "audio/flac",
        }
    )
    ambiguous["timeline"]["clips"].append(
        {
            "id": "second-clip",
            "type": "audio",
            "track": 1,
            "media_id": "second-media",
            "timeline_start": 5.0,
            "duration": 5.0,
        }
    )
    ambiguous["timeline"]["beat_sources"] = [
        {
            "id": "track-beats",
            "mode": "audio_track",
            "audio_track": 1,
            "beat_map_artifact_id": _artifact_id("b"),
            "processing_receipt_artifact_id": _artifact_id("c"),
        }
    ]
    with pytest.raises(ValueError, match="exactly one concrete audio clip"):
        store.save_named(ambiguous, name="Ambiguous Track", expected_revision=0)


def test_bound_analyzed_beat_source_rejects_unresolved_audio_placeholder(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project = _project_with_audio_clip()
    project["timeline"]["clips"][0]["placeholder"] = {
        "state": "pending",
        "job_id": "audio-generation-1",
    }
    project["timeline"]["beat_sources"] = [_bound_beat_source()]

    with pytest.raises(ValueError, match="one concrete audio clip"):
        store.save_named(project, name="Placeholder Beats", expected_revision=0)


@pytest.mark.parametrize("removed", ("clip", "media"))
def test_bound_analyzed_beat_attachment_prevents_source_removal(tmp_path, removed):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project = _project_with_audio_clip()
    project["timeline"]["beat_sources"] = [_bound_beat_source()]
    store.save_named(project, name="Bound Source", expected_revision=0)
    changed = store.load_named("Bound Source")["project"]
    if removed == "clip":
        changed["timeline"]["clips"] = []
    else:
        changed["media_bin"] = []

    with pytest.raises(ValueError):
        store.save_named(changed, name="Bound Source", expected_revision=1)


def test_legacy_unbound_audio_generated_and_mix_sources_still_persist(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project = _project_with_audio_clip()
    legacy_sources = [
        {
            "id": "legacy-audio",
            "mode": "audio",
            "audio_clip_id": "missing-donor-clip",
            "analysis": {"algorithm": "donor"},
        },
        {"id": "legacy-generated", "mode": "generated", "expression": "x", "attachments": ["unbound-donor-data"]},
        {"id": "legacy-mix", "mode": "mix", "sources": ["legacy-audio"], "attachments": {"unbound": True}},
    ]
    project["timeline"]["beat_sources"] = legacy_sources
    project["timeline"]["clips"][0]["beat_sources"] = [legacy_sources[1]]

    saved = store.save_named(project, name="Legacy Sources", expected_revision=0)

    assert saved["project"]["timeline"]["beat_sources"] == legacy_sources


def test_analyzed_beat_attachment_count_is_bounded(tmp_path):
    store = AgentRockoVmeProjectStore(tmp_path / "state")
    project = _project_with_audio_clip()
    project["timeline"]["beat_sources"] = [
        _bound_beat_source(id=f"source-{index}") for index in range(17)
    ]

    with pytest.raises(ValueError, match="count exceeds"):
        store.save_named(project, name="Too Many Beats", expected_revision=0)
