"""L3 (live 2026-11-23): Rocko's {"action":"status"} on application.models.fleet came back tool.response_too_large,
because the whole fleet status grows with the installation (every engine preset, route, worker and lease). A model now
gets a bounded summary by default and asks for one route, preset or worker, or one page of a list; the Models page asks
for view full. A reply refused for size no longer reads "succeeded" in the executor's log row; its durable receipt,
replay and the model's own result stay as they were."""
from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.inference_fleet_status import (
    FLEET_STATUS_PAGE_BYTES, FLEET_STATUS_SUMMARY_BYTES, FLEET_STATUS_SUMMARY_LIST_LIMIT, fleet_status_view,
)
from agent_rocko.log_failure import failure_of
from agent_rocko.mediated_application_services import _bounded_tool_result
from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_RESULT_BYTES
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority

from .test_component_application_services import _catalog, _context
from .test_mediated_tool_execution import _environment, _executor, _fixture_registry

ROUTES = 32  # The endpoint pool's most. With the 20 catalog presets the whole status is already about 55 KiB here.


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


@pytest.fixture
def fleet(tmp_path):
    from agent_rocko.endpoint_model_pool import EndpointModelPool
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver

    pool = EndpointModelPool([{
        "route_ref": f"endpoint:route-{index:03d}", "provider_id": "openrouter",
        "endpoint": "https://example.test/v1", "model": f"vendor/a-rather-long-model-name-{index:03d}-" + "x" * 80,
        "privacy": "remote_allowed", "context_tokens": 8192, "capacity": 2,
    } for index in range(ROUTES)], SimpleNamespace(get=lambda ref: None), provider_limits={"openrouter": 2})
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.endpoint_pool = pool
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    return {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_route_resolver=resolver)}["models.fleet"]


def _model_context():
    return replace(_context("models:read"), operation_id="model-operation", mediated_workload_id="model-workload",
                   mediated_lease_id="model-lease", mediated_fencing_token=1)


def _envelope(result):
    """The reply as the mediated tool projects it before its size check."""
    return {"request_id": "request-components", "capability_id": "models.fleet", "ok": True, "status": 200,
            "result": result}


def test_the_page_still_gets_the_whole_status_and_it_is_too_big_for_a_model(fleet):
    plain = fleet.handler(_context("models:read"), {"action": "status"})
    full = fleet.handler(_context("models:read"), {"action": "status", "view": "full"})
    assert len(plain["configured_model_routes"]) == len(full["configured_model_routes"]) == ROUTES
    assert plain["projection_id"] == full["projection_id"] and "view" not in full  # Exactly the old answer.
    assert _size(full) > 2 * FLEET_STATUS_SUMMARY_BYTES
    # Live it passed 64 KiB (more routes, LM Studio instances, workers, leases); here a pad stands in for them.
    oversized = _envelope({**full, "pad": "x" * MAX_MEDIATED_TOOL_RESULT_BYTES})
    refused = _bounded_tool_result(oversized, capability_id="models.fleet", action="status")
    assert refused["status"] == 413 and refused["error"]["code"] == "tool.response_too_large"
    assert '"view":"detail"' in refused["error"]["message"] and '"view":"page"' in refused["error"]["message"]


def test_a_models_plain_status_is_the_bounded_summary(fleet):
    summary = fleet.handler(_model_context(), {"action": "status"})
    assert summary["view"] == "summary" and _size(summary) <= FLEET_STATUS_SUMMARY_BYTES
    assert summary["counts"]["configured_model_routes"] == ROUTES
    assert sum(summary["counts"]["model_routes_by_readiness"].values()) == ROUTES
    assert '"view":"detail"' in summary["detail_requests"]
    assert "global_scheduler_waiting" in summary  # Scheduler paging keeps working for a model.
    envelope = _envelope(summary)
    assert _bounded_tool_result(envelope, capability_id="models.fleet", action="status") is envelope
    # An agent's own read (a capsule principal) gets the summary too; a model may still name the whole view.
    whole = fleet.handler(_model_context(), {"action": "status", "view": "full"})
    assert len(whole["configured_model_routes"]) == ROUTES


def test_one_route_and_every_page_of_routes(fleet):
    detail = fleet.handler(_model_context(), {"action": "status", "view": "detail",
                                              "route_ref": "endpoint:route-017"})
    assert [item["route_ref"] for item in detail["items"]] == ["endpoint:route-017"]
    seen, offset = [], 0
    while offset is not None:
        page = fleet.handler(_model_context(), {"action": "status", "view": "page", "section": "routes",
                                                "offset": offset})
        assert page["total"] == ROUTES and page["items"] and _size(page) <= FLEET_STATUS_PAGE_BYTES + 1024
        assert _size(_envelope(page)) <= MAX_MEDIATED_TOOL_RESULT_BYTES
        seen += [item["route_ref"] for item in page["items"]]
        offset = page["next_offset"]
    assert seen == sorted(set(seen)) and len(seen) == ROUTES


@pytest.mark.parametrize("payload,status", [
    ({"view": "everything"}, 400),
    ({"route_ref": "endpoint:route-001"}, 400),  # A filter names its view.
    ({"view": "detail"}, 400),
    ({"view": "detail", "route_ref": "endpoint:route-001", "preset_id": "x"}, 400),
    ({"view": "page", "section": "everything"}, 400),
    ({"view": "page", "section": "routes", "offset": -1}, 400),
    ({"view": "summary", "offset": 0}, 400),
    ({"view": "detail", "route_ref": "endpoint:nowhere"}, 404),
])
def test_a_bad_view_is_refused_by_name(fleet, payload, status):
    with pytest.raises(ApplicationServiceError) as caught:
        fleet.handler(_model_context(), {"action": "status", **payload})
    assert caught.value.status == status


def test_the_summary_stays_bounded_on_any_installation():
    def route(index):
        return {"route_ref": f"endpoint:{index:03d}-" + "r" * 240, "provider_id": "p" * 200, "model": "m" * 250,
                "request_readiness_state": "unhealthy", "health_state": "unhealthy", "route_published": True,
                "active_invocation_count": 1, "queued_invocation_count": 3, "capacity": 64}

    def worker(index):
        return {"worker_id": f"w{index:03d}-" + "w" * 240, "generation": 1, "component_id": "c" * 250,
                "state": "failed", "request_readiness_state": "failed", "request_ready": True, "has_failure": True}

    presets = [{"preset_id": f"p{index:03d}-" + "p" * 240, "qualification_state": "catalog_changed",
                "installation_state": "partial"} for index in range(400)]
    full = {"schema_version": 1, "projection_id": "agent-rocko.inference-fleet-status/1", "projection_sha256": "0" * 64,
            "request_readiness_state": "partially_ready",
            "engine_presets": {"preset_count": 400, "qualification_counts": {"catalog_changed": 400},
                               "installation_counts": {"partial": 400}, "presets": presets},
            "configured_model_routes": [route(index) for index in range(128)], "configured_model_route_count": 128,
            "model_route_status_count": 128, "private_workers": [worker(index) for index in range(100)],
            "private_worker_count_in_page": 100, "private_workers_have_more": True,
            "request_ready_private_worker_count": 100,
            "resources": {"authority_available": True, "active_count": 100, "active_leases": [{}] * 100},
            "global_scheduler_waiting": {"authority_available": False}, "known_incomplete_dimensions": []}
    summary = fleet_status_view(full, {}, default_view="summary")
    assert _size(summary) <= FLEET_STATUS_SUMMARY_BYTES
    assert summary["counts"]["engine_presets"] == 400 and summary["counts"]["resource_leases"] == 100
    shown = len(summary["problem_routes"])
    assert 0 < shown <= FLEET_STATUS_SUMMARY_LIST_LIMIT and summary["problem_routes_more"] == 128 - shown
    assert summary["problem_presets_more"] == 400 - len(summary["problem_presets"])


def test_a_reply_refused_for_size_is_labelled_so_and_its_receipt_and_replay_stay(tmp_path):
    refusal = {"ok": False, "status": 413,
               "error": {"code": "tool.response_too_large", "message": "Too big; read the summary."}}
    environment = _environment(tmp_path)
    debug_log = OperationDebugLog(tmp_path / "logs")
    executor = _executor(environment, _fixture_registry(lambda _c, _a: refusal), debug_log=debug_log)
    invocation = environment.invocation("tool-call-refused", tool_id="fixture.operation", arguments={"value": 1})
    first = executor.execute(invocation, environment.binding)
    replay = executor.execute(invocation, environment.binding)
    assert first.receipt.status == "succeeded" and dict(first.result) == refusal  # Unchanged: the model's reply.
    assert replay.receipt.replayed is True and replay.result == first.result
    row = [item for item in debug_log.tail(limit=10) if item["event_type"] == "harness.tool.succeeded"][-1]
    assert row["outcome"] == "result_refused" and row["level"] == "INFO"
    assert row["details"]["result_code"] == "tool.response_too_large" and row["details"]["status"] == "succeeded"
    assert failure_of(row) is None  # The refusal's own row (tool.result_replaced) is the one that says so.

    other = _environment(tmp_path / "plain")
    plain_log = OperationDebugLog(tmp_path / "plain-logs")
    plain = _executor(other, _fixture_registry(lambda _c, _a: {"ok": False, "status": 409}), debug_log=plain_log)
    plain.execute(other.invocation("tool-call-plain", tool_id="fixture.operation", arguments={"value": 1}),
                  other.binding)
    row = [item for item in plain_log.tail(limit=10) if item["event_type"] == "harness.tool.succeeded"][-1]
    assert row["outcome"] == "succeeded"  # Only this one refusal changes its label.


def _bare_full(*, routes=(), presets=(), leases=()):
    return {"schema_version": 1, "projection_sha256": "0" * 64, "configured_model_routes": list(routes),
            "engine_presets": {"presets": list(presets)}, "private_workers": [],
            "resources": {"active_leases": list(leases)}}


def test_review2_one_huge_lease_on_a_page_is_bounded_and_says_what_was_cut():
    huge = {"lease_id": "lease-huge", "operation_id": "op-1", "state": "active",
            "requested": {"cpu_millicores": 100, "vram_bytes_by_device": {f"GPU-{i:05d}": i for i in range(20_000)}}}
    small = {"lease_id": "lease-small", "operation_id": "op-2", "state": "active", "requested": {"cpu_millicores": 1}}
    page = fleet_status_view(_bare_full(leases=[huge, small]), {"view": "page", "section": "leases"},
                             default_view="summary")
    assert _size(huge) > MAX_MEDIATED_TOOL_RESULT_BYTES
    assert _size(page) <= FLEET_STATUS_PAGE_BYTES and _size(_envelope(page)) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    row = page["items"][0]
    assert row["lease_id"] == "lease-huge" and row["state"] == "active" and row["omitted"] == ["requested"]
    assert row["requested"]["count"] == 2 and row["requested"]["omitted_bytes"] > 0
    assert page["items"][1] == small and page["next_offset"] is None  # A row that fits is returned whole.


def test_review2_one_huge_route_or_preset_in_detail_is_bounded_and_a_normal_one_is_untouched():
    route = {"route_ref": "endpoint:big", "provider_id": "p", "model": "m", "request_readiness_state": "unhealthy",
             "local_model_admission": {"notes": ["x" * 500] * 400}, "supported_roles": ["coder"] * 5000}
    preset = {"preset_id": "big", "installation_state": "partial", "qualification_state": "qualified",
              "components": [{"component_id": f"c{i}", "display_name": "y" * 300} for i in range(500)],
              "description": "d" * 50_000}
    normal = {"route_ref": "endpoint:normal", "provider_id": "p", "model": "m", "capacity": 2}
    full = _bare_full(routes=[route, normal], presets=[preset])
    for payload, cut in (({"route_ref": "endpoint:big"}, {"local_model_admission", "supported_roles"}),
                         ({"preset_id": "big"}, {"components", "description"})):
        detail = fleet_status_view(full, {"view": "detail", **payload}, default_view="summary")
        assert _size(detail) <= 32 * 1024 and _size(_envelope(detail)) <= MAX_MEDIATED_TOOL_RESULT_BYTES
        (row,) = detail["items"]
        assert set(row["omitted"]) <= cut and row["omitted"]
        assert all(row[key] == value for key, value in {**route, **preset}.items()
                   if key in row and key not in row["omitted"])
    detail = fleet_status_view(full, {"view": "detail", "route_ref": "endpoint:normal"}, default_view="summary")
    assert detail["items"] == [normal] and detail["items_more"] == 0


def test_review2_a_row_whose_identity_alone_is_too_big_keeps_only_small_fields():
    route = {"route_ref": "endpoint:id", "model": "m" * 100_000, "state": "ready",
             **{f"field_{i}": "v" * 3000 for i in range(200)}}
    detail = fleet_status_view(_bare_full(routes=[route]), {"view": "detail", "route_ref": "endpoint:id"},
                               default_view="summary")
    (row,) = detail["items"]
    assert _size(detail) <= 32 * 1024
    assert row["route_ref"] == "endpoint:id" and row["state"] == "ready" and "model" in row["omitted"]
    assert row["omitted_more"] == 201 - len(row["omitted"])
