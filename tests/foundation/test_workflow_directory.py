"""Global discovery uses durable order, bounded reads, and per-owner visibility."""

from copy import deepcopy

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime

from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import READ, _context, _invoke, _ok, _plain, _registry


def _setup(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    template = scenario.controller._journal(scenario.workflow_id).snapshot()["config"]
    clock = {"value": 2_000_000_000_000_000_000}
    monkeypatch.setattr("agent_rocko.harness_event_store.time.time_ns", lambda: clock["value"])

    def create(workflow_id, stamp, owner="rocko"):
        clock["value"] = stamp
        config = deepcopy(template)
        config.update(workflow_id=workflow_id, owner_capsule_id=owner)
        journal = scenario.controller._journal(workflow_id)
        journal.create(config, command_id="create-" + workflow_id, created_at_ns=stamp)
        return journal

    runtime = BoundedWorkflowRuntime(scenario.controller)
    return scenario, runtime, _registry(scenario, runtime), create


def _page(registry, **kwargs):
    return _plain(_ok(_invoke(registry, READ, {"action": "workflow_directory", **kwargs})))


def test_newest_uses_creation_time_ties_and_advancing_filtered_pages(tmp_path, monkeypatch):
    scenario, runtime, registry, create = _setup(tmp_path, monkeypatch)
    old = create("z-old", 2_010_000_000_000_000_000)
    new = create("a-new", 2_020_000_000_000_000_000)
    ties = [create(name, 2_030_000_000_000_000_000) for name in ("tie-a", "tie-b")]
    create("hidden-newest", 2_040_000_000_000_000_000, "private-owner")
    permissions = []

    def allowed(**request):
        permissions.append(request)
        return request["capsule_id"] == "rocko"

    monkeypatch.setattr(scenario.fabric, "capsule_permission_allowed", allowed)
    first = _page(registry, mode="newest", limit=1)
    assert first["workflows"] == [] and first["has_more"]
    assert first["scanned_count"] == 1 and first["failed_count"] == 0
    cursor, ids, cursors = first["next_cursor"], [], set()
    for _ in range(8):
        page = _page(registry, mode="newest", limit=1, cursor=cursor)
        ids.extend(row["workflow_id"] for row in page["workflows"])
        assert page["scanned_count"] <= 1
        if not page["has_more"]:
            assert page["next_cursor"] is None
            break
        cursor = page["next_cursor"]
        assert cursor not in cursors
        cursors.add(cursor)
    else:
        pytest.fail("Global keyset did not terminate")
    assert ids == [j.workflow_id for j in sorted(ties, key=lambda j: j.stream_id, reverse=True)] + [
        new.workflow_id, old.workflow_id, scenario.workflow_id]
    assert all(check["principal_id"] == "user" for check in permissions)
    # The durable listing does not start dispatch or require a running runtime.
    assert runtime.snapshot()["state"] == "new"
    before = _page(registry, mode="newest", limit=2)
    restarted = _registry(scenario, BoundedWorkflowRuntime(scenario.controller))
    assert _page(restarted, mode="newest", limit=2) == before


def test_summary_only_cannot_open_and_legacy_owner_page_is_unchanged(tmp_path, monkeypatch):
    scenario, _runtime, registry, create = _setup(tmp_path, monkeypatch)
    create("visible-summary", 2_010_000_000_000_000_000)
    monkeypatch.setattr(scenario.fabric, "capsule_permission_allowed", lambda **kw:
                        kw["capsule_id"] == "rocko" and kw["permission"] == "receive_summary")
    page = _page(registry, limit=1)
    assert page["workflows"][0]["workflow_id"] == "visible-summary"
    assert page["workflows"][0]["can_open"] is False
    denied = _invoke(registry, READ, {"action": "workflow", "workflow_id": "visible-summary"})
    assert denied.status == 403
    legacy = _plain(_ok(_invoke(registry, READ, {"action": "workflows", "capsule_id": "rocko", "limit": 1})))
    assert set(legacy) == {"capsule_id", "workflows", "next_cursor", "has_more", "scanned_count", "incomplete", "failed_count"}


def test_active_page_reads_only_live_owned_ids_and_reports_unavailable(tmp_path, monkeypatch):
    scenario, runtime, registry, create = _setup(tmp_path, monkeypatch)
    for index in range(3):
        create(f"live-{index}", 2_010_000_000_000_000_000 + index)
    for index in range(3):
        create(f"unrelated-{index}", 2_020_000_000_000_000_000 + index)
    monkeypatch.setattr(runtime, "owned_workflows", lambda: (True, {
        "live-2": "returning", "live-0": "working", "live-1": "queued"}))
    monkeypatch.setattr(runtime.store, "enumerate_workflow_creations", lambda **kw: pytest.fail("Active listing scanned history"))
    seen = []
    read = runtime.store.read_stream_page

    def observe(stream_id, **kwargs):
        seen.append(stream_id)
        return read(stream_id, **kwargs)

    monkeypatch.setattr(runtime.store, "read_stream_page", observe)
    first = _page(registry, mode="active", limit=2)
    assert [row["workflow_id"] for row in first["workflows"]] == ["live-0", "live-1"]
    def workflow_reads():
        return [stream for stream in seen if stream.startswith("operation/")]
    assert workflow_reads() == [scenario.controller._journal(name).stream_id for name in ("live-0", "live-1")]
    second = _page(registry, mode="active", limit=2, cursor=first["next_cursor"])
    assert [row["activity"] for row in second["workflows"]] == ["returning"]
    assert not second["has_more"] and second["next_cursor"] is None
    monkeypatch.setattr(runtime, "owned_workflows", lambda: (False, {"live-0": "working"}))
    unavailable = _page(registry, mode="active")
    assert unavailable["available"] is False and unavailable["workflows"] == []
    assert workflow_reads() == [scenario.controller._journal(f"live-{index}").stream_id for index in range(3)]


def test_corrupt_creation_does_not_hide_other_page_entries(tmp_path, monkeypatch):
    scenario, _runtime, registry, create = _setup(tmp_path, monkeypatch)
    create("valid", 2_010_000_000_000_000_000)
    damaged = create("damaged", 2_020_000_000_000_000_000)
    ref = damaged.store.read_stream_page(damaged.stream_id, limit=1).events[0].payload["artifact"]
    read = scenario.fabric.artifact_store.read

    def corrupted(artifact):
        if artifact.artifact_id == ref["artifact_id"]:
            return b'{}'
        return read(artifact)

    monkeypatch.setattr(scenario.fabric.artifact_store, "read", corrupted)
    page = _page(registry, limit=2)
    assert [row["workflow_id"] for row in page["workflows"]] == ["valid"]
    assert page["failed_count"] == 1 and page["incomplete"] and page["has_more"]


@pytest.mark.parametrize("case", [
    {"mode": "newest", "cursor": "a1:workflow"},
    {"mode": "active", "cursor": "n1:123:stream"},
    {"mode": "newest", "cursor": "n1:9999999999999999999:stream"},
    {"mode": "invented"}, {"limit": 33}, {"limit": True},
])
def test_directory_rejects_invalid_filter_cursor_and_bound(tmp_path, monkeypatch, case):
    _scenario, _runtime, registry, _create = _setup(tmp_path, monkeypatch)
    response = _invoke(registry, READ, {"action": "workflow_directory", **case}, _context())
    assert response.status == 400
