"""Analyzed editing uses the same verified receipts and timing as rendering."""

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.vme_application_services import VmeApplicationAuthority, build_vme_application_service_bindings
from agent_rocko.vme_beat_markers import analyzed_beat_markers
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, empty_vme_project
from .test_vme_beat_artifacts import _fixture


def make_runtime(tmp_path):
    artifacts, fixture, audio, beat_map, receipt = _fixture(tmp_path, source_count=2)
    project = empty_vme_project()
    project["media_bin"] = fixture["media_bin"]
    project["timeline"].update({k: v for k, v in fixture["timeline"].items() if k != "tracks"})
    image = artifacts.put_bytes(b"P6\n1 1\n255\n\xff\x80\x20", media_type="image/x-portable-pixmap", producer="test")
    project["media_bin"].append({"media_id": "still", "artifact_id": image.artifact_id,
        "sha256": image.sha256, "size_bytes": image.size_bytes, "media_type": image.media_type})
    project["timeline"]["clips"].append({"id": "visual", "type": "image", "media_id": "still",
                                         "track": 0, "timeline_start": 0, "duration": 2})
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    projects.save_current(project, expected_change_token=None)
    authority = VmeApplicationAuthority(projects, artifacts, tmp_path / "authority.sqlite3")
    bindings = {b.capability_id: b for b in build_vme_application_service_bindings(authority)}
    context = ApplicationServiceContext("beat-marker-test", ApplicationPrincipal.internal("test", ("vme:projects", "vme:timeline")))
    return projects, artifacts, authority, bindings, context, beat_map


def read_markers(authority, bindings, context, **extra):
    loaded = authority.load({"kind": "current"})
    return bindings["vme.timeline"].handler(context, {"action": "beat_markers",
        "project": {"kind": "current"}, "source_id": "analyzed-1",
        "expected_change_token": loaded["change_token"], **extra})


def test_marker_read_projects_trim_and_offset_without_mutation(tmp_path):
    projects, artifacts, authority, bindings, context, _ = make_runtime(tmp_path)
    loaded = projects.load_current()
    project = loaded["project"]
    project["timeline"]["clips"][0].update(in_time=0.5, out_time=1.7, timeline_start=10)
    project["timeline"]["beat_sources"][0]["offset"] = 0.1
    # An unrelated incomplete analysis must not prevent reading the selected source.
    project["timeline"]["beat_sources"][1]["beat_map_artifact_id"] = "sha256:" + "f" * 64
    projects.save_current(project, expected_change_token=loaded["change_token"])
    before = projects.load_current()
    result = read_markers(authority, bindings, context)
    assert [event["time"] for event in result["events"]] == [10.3, 10.8]
    assert result["qualified"] and not result["truncated"] and not result["executes"]
    assert projects.load_current() == before
    limited = read_markers(authority, bindings, context, limit=1)
    assert len(limited["events"]) == 1 and limited["total_events"] == 2 and limited["truncated"]


def test_combined_track_markers_merge_coincident_events_and_clip_negative_time(tmp_path):
    artifacts, project, _, beat_map, receipt = _fixture(tmp_path)
    original = project["timeline"]["clips"][0]
    project["timeline"]["clips"].append({**original, "id": "second", "timeline_start": 1})
    source = {"id": "track-beats", "mode": "audio_track", "audio_track": 1, "offset": -0.5,
              "attachments": [{"audio_clip_id": c["id"], "beat_map_artifact_id": beat_map.artifact_id,
                               "processing_receipt_artifact_id": receipt.artifact_id}
                              for c in project["timeline"]["clips"]]}
    project["timeline"]["beat_sources"] = [source]
    result = analyzed_beat_markers(project, artifacts, "track-beats")
    assert [e["time"] for e in result["events"]] == [0.2, 0.7, 1.2, 1.7, 2.2]
    assert result["events"][1] == {"time": 0.7, "kind": "downbeat", "strength": 0.95}


def test_marker_read_rejects_stale_and_corrupt_analysis(tmp_path, monkeypatch):
    _projects, artifacts, authority, bindings, context, beat_map = make_runtime(tmp_path)
    with pytest.raises(ApplicationServiceError) as error:
        read_markers(authority, bindings, context, expected_change_token="stale")
    assert error.value.code == "vme.project_conflict"
    (artifacts.root / beat_map.relative_path).write_bytes(b"corrupt")
    with pytest.raises(ApplicationServiceError) as error:
        read_markers(authority, bindings, context)
    assert error.value.code == "vme.artifact_conflict"
    monkeypatch.setattr(ApplicationServiceContext, "deadline_expired", lambda _self: True)
    with pytest.raises(ApplicationServiceError) as error:
        read_markers(authority, bindings, context)
    assert error.value.code == "vme.deadline_exceeded"


def test_marker_read_rechecks_revision_after_verification(tmp_path, monkeypatch):
    projects, artifacts, authority, bindings, context, _ = make_runtime(tmp_path)
    verify = artifacts.verify
    changed = False

    def racing_verify(artifact_id, **kwargs):
        nonlocal changed
        if not changed:
            changed = True
            current = projects.load_current()
            project = current["project"]
            project["timeline"]["clips"][0]["timeline_start"] = 3
            projects.save_current(project, expected_change_token=current["change_token"])
        return verify(artifact_id, **kwargs)

    monkeypatch.setattr(artifacts, "verify", racing_verify)
    with pytest.raises(ApplicationServiceError) as error:
        read_markers(authority, bindings, context)
    assert error.value.code == "vme.project_conflict"


def test_analyzed_beat_markers_rejects_malformed_timeline_shapes(tmp_path):
    artifacts, project, _, _, _ = _fixture(tmp_path)
    for bad_timeline in (None, "bad", {"beat_sources": None}, {"beat_sources": "bad"},
                         {"beat_sources": ["not-a-mapping", 42]},
                         {"beat_sources": [{"id": "s1", "mode": ["unhashable"]}]}):
        bad_project = {**project, "timeline": bad_timeline}
        with pytest.raises(ValueError, match="audio clip or audio track beat source"):
            analyzed_beat_markers(bad_project, artifacts, "s1")
