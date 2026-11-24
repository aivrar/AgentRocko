import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
from agent_rocko.browser_recipes import BrowserRecipeStore
from agent_rocko.mediated_application_services import MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES
from .test_browser_control import _context, _runtime


def _source(runtime, entries):
    return runtime.artifact_store.put_bytes(json.dumps({"log": {"entries": entries}}).encode(),
        media_type="application/json", producer="browser.control", metadata={"format": "har"})


def _request(url, method="GET"):
    return {"request": {"url": url, "method": method, "headers": [{"name": "Cookie", "value": "private-cookie"}]}}


def test_recipes_survive_reopen_are_immutable_and_owner_scoped(tmp_path):
    runtime = _runtime(tmp_path)
    binding = build_browser_control_application_service_binding(runtime)
    source = _source(runtime, [_request("https://example.com/search?q=private-value"),
                               _request("https://example.com/logo.png"),
                               _request("https://tracker.test/search?q=ignored")])
    body = {"action": "recipe.derive", "har_artifact_id": source.artifact_id,
            "title": "Search", "origin": "https://example.com"}
    created = binding.handler(_context(), body)
    replay = binding.handler(_context(), body)
    identity = created["artifact"]["artifact_id"]
    assert replay["artifact"]["artifact_id"] == identity
    assert len(created["recipe"]["operations"]) == 1
    assert "private-value" not in json.dumps(created) and "private-cookie" not in json.dumps(created)
    reopened = BrowserRecipeStore(runtime.artifact_store)
    assert reopened.get("alice", identity)["recipe"] == created["recipe"]
    assert reopened.list("alice")["recipes"][0]["artifact_id"] == identity
    assert reopened.list("bob")["recipes"] == []
    with pytest.raises(ApplicationServiceError):
        binding.handler(_context("bob"), {"action": "recipe.get", "artifact_id": identity})
    assert runtime.artifact_store.references(identity), "Saved recipes must survive unreferenced-artifact cleanup"
    assert not runtime.driver_factory.drivers, "Saving or inspecting recipes must not launch a browser"


def test_preview_requires_exact_parameters_and_never_executes_or_admits_credentials(tmp_path):
    runtime = _runtime(tmp_path)
    store = BrowserRecipeStore(runtime.artifact_store)
    source = _source(runtime, [_request("https://example.com/search?q=old"),
                               _request("https://example.com/auth?token=secret"),
                               _request("https://example.com/submit", "POST")])
    created = store.derive("alice", har_artifact_id=source.artifact_id, title="Review", origin="https://example.com")
    identity = created["artifact"]["artifact_id"]
    search, credential, mutation = created["recipe"]["operations"]
    preview = store.preview("alice", artifact_id=identity, operation_id=search["id"], inputs={"q": "a&redirect=https://evil.test"})
    assert preview["url"] == "https://example.com/search?q=a%26redirect%3Dhttps%3A%2F%2Fevil.test"
    assert preview["execution_allowed"] is False and preview["review_required"] is True
    for invalid in ({}, {"q": "ok", "extra": "bad"}, {"q": "x" * 513}):
        with pytest.raises(ValueError):
            store.preview("alice", artifact_id=identity, operation_id=search["id"], inputs=invalid)
    with pytest.raises(ValueError, match="credentials"):
        store.preview("alice", artifact_id=identity, operation_id=credential["id"], inputs={"token": "new"})
    assert store.preview("alice", artifact_id=identity, operation_id=mutation["id"], inputs={})["execution_allowed"] is False
    policy = MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES["browser.control"]
    assert {"recipe.list", "recipe.get", "recipe.preview"} <= policy["read_only"]
    assert "recipe.derive" in policy["external_effect"]


def test_derivation_reports_truncation_and_rejects_non_har_or_bad_origin(tmp_path):
    runtime = _runtime(tmp_path)
    store = BrowserRecipeStore(runtime.artifact_store)
    source = _source(runtime, [_request(f"https://example.com/{index}") for index in range(70)])
    result = store.derive("alice", har_artifact_id=source.artifact_id, title="Bounded", origin="https://example.com")
    assert len(result["recipe"]["operations"]) == 64
    assert result["recipe"]["omitted_operations"] == 6
    for origin in ("file:///tmp", "https://user:pass@example.com", "https://example.com/path", "https://example.com/?token=x"):
        with pytest.raises(ValueError):
            store.derive("alice", har_artifact_id=source.artifact_id, title="Bad", origin=origin)
    binding = build_browser_control_application_service_binding(runtime)
    with pytest.raises(ApplicationServiceError):
        binding.handler(_context(), {"action": "recipe.derive", "har_artifact_id": source.artifact_id,
                                    "title": "Bad", "origin": "https://example.com", "activate": True})
