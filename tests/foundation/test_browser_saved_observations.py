"""Historical browser evidence cannot become live interaction authority."""
import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
from agent_rocko.browser_snapshots import BrowserSnapshotStore
from agent_rocko.browser_layout import normalize_selectors
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_browser_control import _context, _runtime


def test_snapshot_persists_redacted_history_and_owner_across_store_restart(tmp_path):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    store = BrowserSnapshotStore(artifacts)
    saved = store.save("alice", {"url": "https://example.com/account?token=secret", "title": "Account",
        "nodes": [{"ref": "s1-n1", "kind": "interactive", "role": "textbox", "name": "Username", "value": "private"},
                  {"ref": "s1-n2", "role": "link", "href": "https://example.com/item?q=secret#fragment"}],
        "viewport": {"width": 900, "height": 700}, "truncated": False}, "Before change")
    artifact_id = saved["artifact"]["artifact_id"]
    restarted = BrowserSnapshotStore(ProductArtifactStore(tmp_path / "artifacts"))
    loaded = restarted.load("alice", artifact_id)
    text = json.dumps(loaded)
    assert all(value not in text for value in ("secret", "private", "s1-n1", "fragment"))
    assert loaded["snapshot"]["historical"] and not loaded["snapshot"]["interactive"]
    assert not loaded["live_page_changed"]
    assert restarted.list("alice")["snapshots"][0]["artifact_id"] == artifact_id
    assert restarted.list("bob")["snapshots"] == []
    with pytest.raises(ValueError, match="owner"):
        restarted.load("bob", artifact_id)


def test_saved_snapshot_service_reads_after_session_close_without_opening_browser(tmp_path):
    runtime = _runtime(tmp_path)
    handler = build_browser_control_application_service_binding(runtime).handler
    context = _context()
    session_id = handler(context, {"action": "session.open"})["session_id"]
    try:
        saved = handler(context, {"action": "snapshot.save", "session_id": session_id, "label": "Page"})
        handler(context, {"action": "session.close", "session_id": session_id})
        read = handler(context, {"action": "snapshot.load", "artifact_id": saved["artifact"]["artifact_id"]})
        assert read["live_page_changed"] is False
        assert all("ref" not in node for node in read["snapshot"]["nodes"])
        assert handler(context, {"action": "session.list"})["sessions"] == []
        with pytest.raises(ApplicationServiceError):
            handler(_context("bob"), {"action": "snapshot.load", "artifact_id": saved["artifact"]["artifact_id"]})
    finally:
        runtime.stop_all()


def test_layout_inputs_are_bounded_before_any_page_work(tmp_path):
    runtime = _runtime(tmp_path)
    handler = build_browser_control_application_service_binding(runtime).handler
    assert normalize_selectors([" main ", "main", "header"]) == ["main", "header"]
    for action in ([], {}, None):
        with pytest.raises(ApplicationServiceError, match="must be text"):
            handler(_context(), {"action": action})
    for value in ([], ["x"] * 13, ["x" * 257], [None], "main"):
        with pytest.raises(ApplicationServiceError):
            handler(_context(), {"action": "layout.inspect", "session_id": "missing-session", "selectors": value})
    runtime.stop_all()


def test_layout_selectors_cross_the_immutable_application_boundary(tmp_path, monkeypatch):
    from agent_rocko.application_services import build_application_service_registry

    runtime = _runtime(tmp_path)
    observed = []

    def submit(context, session_id, action, arguments, **options):
        observed.append((session_id, action, arguments))
        return {"results": []}

    monkeypatch.setattr(runtime, "_submit", submit)
    registry = build_application_service_registry(
        (build_browser_control_application_service_binding(runtime),))
    try:
        response = registry.invoke("browser.control", _context(), {
            "action": "layout.inspect", "session_id": "fixture-session",
            "selectors": [" main ", "main", "a"], "max_matches": 4,
        })
        assert response.ok, response.as_dict()
        assert observed == [("fixture-session", "layout", {
            "selectors": ["main", "a"], "max_matches": 4})]
    finally:
        runtime.stop_all()
