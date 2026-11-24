"""Owner listings fill across unrelated history without an unbounded scan."""

import threading

import pytest

from .test_workflow_directory import _setup
from .test_orchestration_workflow_services import READ, _context, _invoke, _ok, _plain


def _owned(registry, **kwargs):
    return _plain(_ok(_invoke(registry, READ, {
        "action": "workflows", "capsule_id": "rocko", **kwargs})))


def test_real_owner_page_refills_without_dropping_rows_or_rewriting_history(tmp_path, monkeypatch):
    scenario, runtime, registry, create = _setup(tmp_path, monkeypatch)
    journals = [scenario.controller._journal(scenario.workflow_id)]
    journals += [create(f"entry-{i}", 2_010_000_000_000_000_000 + i,
                        "rocko" if i % 3 == 0 else "private-owner") for i in range(11)]
    expected = [j.workflow_id for j in reversed(journals) if j.snapshot()["config"]["owner_capsule_id"] == "rocko"]
    before = {j.stream_id: runtime.store.read_stream(j.stream_id) for j in journals}
    found, cursors, cursor = [], set(), None
    for _ in range(12):
        page = _owned(registry, limit=2, **({"cursor": cursor} if cursor else {}))
        assert page["scanned_count"] <= 8
        found += [r["workflow_id"] for r in page["workflows"]]
        # Except at the finite scan/end boundary, fill the requested owner page.
        if page["has_more"] and page["scanned_count"] < 4:
            assert len(page["workflows"]) == 2
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
        assert cursor not in cursors
        cursors.add(cursor)
    else:
        pytest.fail("Directory never reached its end")
    assert found == expected
    assert {j.stream_id: runtime.store.read_stream(j.stream_id) for j in journals} == before
    assert runtime.snapshot()["state"] == "new"


def test_four_scan_ceiling_and_corruption_counts_survive_empty_owner_pages(tmp_path, monkeypatch):
    _scenario, runtime, registry, _create = _setup(tmp_path, monkeypatch)
    calls = []

    def page(**kw):
        calls.append(kw)
        return {"items": [{"owner_capsule_id": "private", "workflow_id": "hidden"}],
                "failed_count": 1, "incomplete": True,
                "next_cursor": f"stream-{len(calls)}", "has_more": True}

    monkeypatch.setattr(runtime, "newest_page", page)
    result = _owned(registry, limit=2)
    assert len(calls) == 4
    assert result == {"capsule_id": "rocko", "workflows": [], "next_cursor": "stream-4",
                      "has_more": True, "scanned_count": 8, "incomplete": True, "failed_count": 4}


def test_nonadvancing_cursor_fails_instead_of_repeating_the_same_page(tmp_path, monkeypatch):
    _scenario, runtime, registry, _create = _setup(tmp_path, monkeypatch)
    calls = []

    def page(**kw):
        calls.append(kw)
        return {"items": [], "next_cursor": "same-stream", "has_more": True}

    monkeypatch.setattr(runtime, "newest_page", page)
    result = _invoke(registry, READ, {"action": "workflows", "capsule_id": "rocko",
                                     "cursor": "same-stream"})
    assert result.status != 200
    assert len(calls) == 1


@pytest.mark.parametrize("change", ["cancel", "revoke", "deadline"])
def test_owner_page_stops_when_authority_or_deadline_changes(tmp_path, monkeypatch, change):
    scenario, runtime, registry, _create = _setup(tmp_path, monkeypatch)
    cancelled = threading.Event()
    context = _context(cancel=cancelled)
    calls = []
    permission = scenario.fabric.require_capsule_permission
    expired = {"value": False}

    def check_permission(**kw):
        if change == "revoke" and calls:
            raise PermissionError("Visibility revoked")
        return permission(**kw)

    def page(**kw):
        calls.append(kw)
        if change == "cancel":
            cancelled.set()
        expired["value"] = True
        return {"items": [{"owner_capsule_id": "rocko", "workflow_id": "private-now"}],
                "next_cursor": "stream-1", "has_more": False}

    monkeypatch.setattr(scenario.fabric, "require_capsule_permission", check_permission)
    monkeypatch.setattr(runtime, "newest_page", page)
    if change == "deadline":
        monkeypatch.setattr(type(context), "deadline_expired", lambda self: expired["value"])
    result = _invoke(registry, READ, {"action": "workflows", "capsule_id": "rocko"}, context)
    assert result.status != 200
    assert len(calls) == 1
    assert result.result is None
