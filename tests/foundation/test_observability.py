"""Tests for the content-free observability and resource read plane."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.observability import (
    CollectorDefinition,
    ObservabilityAuthority,
    ObservabilityConflict,
    ObservabilityError,
    ObservabilityEvent,
    build_observability_application_service_bindings,
    register_product_observability_collectors,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.system_resource_observer import SystemResourceCounters


ROOT = Path(__file__).resolve().parents[2]


def _schema(name: str):
    return json.loads(
        (ROOT / "contracts" / "product" / name).read_text(encoding="utf-8")
    )


def _event(
    event_id: str,
    cursor: str,
    *,
    measures: dict | None = None,
    dimensions: dict | None = None,
    identities: dict | None = None,
    observed_at_ns: int | None = None,
) -> ObservabilityEvent:
    now = max(time.time_ns(), 1) if observed_at_ns is None else observed_at_ns
    return ObservabilityEvent(
        schema_version=1,
        event_id=event_id,
        occurred_at_ns=now,
        observed_at_ns=now,
        domain="metering",
        event_type="model.usage",
        source_id="test-collector",
        source_cursor=cursor,
        identities={"request_id": "request-1", **(identities or {})},
        dimensions={"usage_scope": "model_request", **(dimensions or {})},
        measures=measures or {},
        outcome="completed",
        confidence="verified",
        redaction_policy="agent-rocko.content-free-observability/1",
    )


def _model_observation(*, provider_id: str, privacy: str = "remote_allowed"):
    return {
        "request_id": "request-model-1",
        "session_id": "session-model-1",
        "operation_id": "operation-model-1",
        "phase": "worker",
        "workload_id": "workload-model-1",
        "provider_id": provider_id,
        "requested_model": "model-1",
        "observed_model": "model-1",
        "privacy": privacy,
        "started_at_ns": 100,
        "completed_at_ns": 200,
        "latency_ms": 12.5,
        "time_to_first_token_ms": 2.5,
        "stream_event_count": 3,
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        "process_cpu_ms": 4.0,
        "process_peak_rss_bytes": 1024,
        "request_bytes": 100,
        "response_bytes": 200,
        "finish_reason": "stop",
    }


def test_event_contract_rejects_content_secrets_and_false_unknown_zero():
    with pytest.raises(ValueError, match="content-free"):
        _event("event-1", "cursor-1", dimensions={"prompt": "private"})
    with pytest.raises(ValueError, match="content-free"):
        _event("event-1", "cursor-1", dimensions={"api_key": "private"})
    with pytest.raises(ValueError, match="must not manufacture"):
        _event(
            "event-1",
            "cursor-1",
            measures={
                "cost_microunits": {
                    "value": 0,
                    "unit": "microunits",
                    "status": "unknown",
                    "semantics": "delta",
                }
            },
        )
    with pytest.raises(ValueError, match="content-free"):
        ObservabilityEvent(
            **{**_event("event-1", "cursor-1").as_dict(), "content_included": True}
        )


def test_published_observability_schemas_validate_runtime_values(tmp_path: Path):
    event_schema = _schema("observability-event.schema.json")
    collector_schema = _schema("observability-collector.schema.json")
    Draft202012Validator.check_schema(event_schema)
    Draft202012Validator.check_schema(collector_schema)
    event = _event("event-schema", "cursor-schema")
    Draft202012Validator(event_schema).validate(event.as_dict())

    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    register_product_observability_collectors(
        authority,
        host_resources_available=False,
        global_broker_available=False,
        observed_at_ns=100,
    )
    validator = Draft202012Validator(collector_schema)
    for collector in authority.collectors(now_ns=100):
        validator.validate(collector)


def test_store_is_exactly_once_traceable_and_conflict_refusing(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    event = _event(
        "event-1",
        "cursor-1",
        identities={"operation_id": "operation-1", "session_id": "session-1"},
    )
    first = authority.append(event)
    assert authority.append(event) == first
    assert first["sequence"] == 1

    with pytest.raises(ObservabilityConflict):
        authority.append(_event("event-1", "cursor-2"))
    with pytest.raises(ObservabilityConflict):
        authority.append(_event("event-2", "cursor-1"))

    trace = authority.query(identities={"operation_id": "operation-1"})
    assert [item["event_id"] for item in trace["events"]] == ["event-1"]
    assert trace["generation"].startswith("obs-gen-")


def test_summary_keeps_delta_cumulative_and_cost_states_distinct(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    authority.append(
        _event(
            "event-delta",
            "cursor-delta",
            measures={
                "input_tokens": {
                    "value": 50,
                    "unit": "tokens",
                    "status": "known",
                    "semantics": "delta",
                },
                "cost_microunits": {
                    "value": None,
                    "unit": "microunits",
                    "status": "unknown",
                    "semantics": "delta",
                },
            },
        )
    )
    authority.append(
        _event(
            "event-cumulative",
            "cursor-cumulative",
            dimensions={"usage_scope": "native_cli_cumulative"},
            measures={
                "input_tokens": {
                    "value": 500,
                    "unit": "tokens",
                    "status": "known",
                    "semantics": "cumulative",
                },
                "cost_microunits": {
                    "value": 2500,
                    "unit": "microunits",
                    "status": "estimated",
                    "semantics": "delta",
                },
            },
        )
    )
    snapshot = authority.snapshot(since_ns=1)
    assert snapshot["delta_totals_by_measure_and_status"]["input_tokens"] == {
        "known": 50.0
    }
    assert snapshot["delta_totals_by_measure_and_status"]["cost_microunits"] == {
        "estimated": 2500.0
    }
    assert snapshot["content_included"] is False


def test_model_meter_adapter_preserves_cli_cumulative_and_cost_truth(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    register_product_observability_collectors(
        authority,
        host_resources_available=False,
        global_broker_available=False,
        observed_at_ns=100,
    )
    sink = authority.model_execution_sink()
    sink(_model_observation(provider_id="openai.codex-cli"))
    event = authority.query(identities={"request_id": "request-model-1"})["events"][0]
    assert event["dimensions"]["usage_scope"] == "native_cli_cumulative"
    assert event["measures"]["input_tokens"]["semantics"] == "cumulative"
    assert event["measures"]["provider_cost_microunits"] == {
        "value": None,
        "unit": "microunits",
        "status": "unknown",
        "semantics": "delta",
    }
    assert event["content_included"] is False
    collector = {
        item["collector_id"]: item for item in authority.collectors(now_ns=200)
    }["provider-model-metering"]
    assert collector["state"] == "healthy"
    assert collector["accepted_events"] == 1
    latency = authority.snapshot(since_ns=1)[
        "distribution_quantiles_by_measure_and_status"
    ]["latency_ms"]["known"]
    assert latency == {
        "count": 1,
        "minimum": 12.5,
        "p50": 12.5,
        "p95": 12.5,
        "p99": 12.5,
        "maximum": 12.5,
    }


def test_model_meter_adapter_labels_local_provider_cost_without_false_billing(
    tmp_path: Path,
):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    register_product_observability_collectors(
        authority,
        host_resources_available=False,
        global_broker_available=False,
        observed_at_ns=100,
    )
    authority.model_execution_sink()(
        _model_observation(provider_id="local.engine", privacy="local_only")
    )
    event = authority.query()["events"][0]
    assert event["measures"]["input_tokens"]["semantics"] == "delta"
    assert event["measures"]["provider_cost_microunits"]["status"] == ("local_hardware")
    assert event["measures"]["provider_cost_microunits"]["value"] == 0


def test_capacity_bounds_fail_closed_without_silent_retention(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3", max_events=1)
    authority.append(_event("event-1", "cursor-1"))
    with pytest.raises(ObservabilityError, match="capacity"):
        authority.append(_event("event-2", "cursor-2"))
    assert authority.snapshot(since_ns=1)["storage"]["retention_mode"] == (
        "fail_closed_at_bound"
    )


def test_collector_registry_distinguishes_unknown_partial_and_stale(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    definition = CollectorDefinition(
        "context-receipts",
        "1.0.0",
        ("context", "memory"),
        "poll",
        10,
        100,
        "context.receipts",
    )
    authority.register_collector(definition)
    initial = authority.collectors(now_ns=100)[0]
    assert (initial["state"], initial["freshness"], initial["completeness"]) == (
        "never_collected",
        "unknown",
        "unknown",
    )
    authority.record_collector_run(
        "context-receipts",
        state="degraded",
        freshness="fresh",
        completeness="partial",
        accepted_events=4,
        rejected_events=1,
        coverage_start_ns=1,
        coverage_end_ns=80,
        watermark="cursor-4",
        error_code="source.partial",
        observed_at_ns=80,
    )
    stale = authority.collectors(now_ns=100)[0]
    assert stale["state"] == "degraded"
    assert stale["freshness"] == "stale"
    assert stale["completeness"] == "partial"
    assert stale["accepted_events"] == 4
    assert stale["rejected_events"] == 1


def test_application_audit_adapter_is_content_free_and_queryable(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    authority.register_collector(
        CollectorDefinition(
            "application-audit",
            "1.0.0",
            ("operation",),
            "live",
            60_000_000_000,
            1000,
            "application.audit",
        )
    )
    sink = authority.application_service_audit_sink("application-audit")
    sink(
        {
            "event_type": "capability.invoke.completed",
            "capability_id": "vme.timeline",
            "request_id": "request-1",
            "operation_id": "operation-1",
            "principal_id": "remote-client-1",
            "transport": "http",
            "remote": True,
            "elapsed_ms": 12,
        }
    )
    page = authority.query(identities={"operation_id": "operation-1"})
    assert len(page["events"]) == 1
    event = page["events"][0]
    assert event["dimensions"]["capability_id"] == "vme.timeline"
    assert event["measures"]["elapsed_ms"]["semantics"] == "distribution"
    assert event["content_included"] is False
    health = authority.collectors()[0]
    assert health["state"] == "healthy"
    assert health["completeness"] == "complete"
    assert health["accepted_events"] == 1

    # One HTTP model request performs catalog preflight and inference under the
    # same request ID; client retries can also legitimately reuse that ID. Each
    # observation must survive instead of colliding with the first one.
    for capability in ('models.catalog', 'models.inference', 'models.inference'):
        sink({'event_type': 'capability.invoke.completed', 'capability_id': capability,
              'request_id': 'request-1', 'principal_id': 'remote-client-1',
              'transport': 'http', 'remote': True, 'elapsed_ms': 1})
    assert len(authority.query(identities={'request_id': 'request-1'})['events']) == 4


def test_product_collectors_report_real_adapters_honestly(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    register_product_observability_collectors(
        authority,
        host_resources_available=True,
        global_broker_available=False,
        observed_at_ns=100,
    )
    collectors = {
        item["collector_id"]: item for item in authority.collectors(now_ns=100)
    }
    assert collectors["application-service-audit"]["state"] == "healthy"
    assert collectors["host-resource-counters"]["state"] == "healthy"
    assert collectors["global-resource-broker"]["state"] == "unavailable"
    assert collectors["provider-model-metering"]["state"] == "healthy"
    assert collectors["context-memory-receipts"]["state"] == "healthy"
    assert collectors["training-run-events"]["state"] == "healthy"
    assert collectors["governance-incident-events"]["state"] == "healthy"
    assert collectors["evaluation-regression-events"]["state"] == "healthy"
    assert collectors["context-memory-receipts"]["error_code"] is None


def test_context_and_operation_log_adapters_emit_content_free_domain_truth(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    register_product_observability_collectors(
        authority,
        host_resources_available=False,
        global_broker_available=False,
    )
    context_sink = authority.context_projection_sink()
    context_sink(
        {
            "request_id": "request-context-1",
            "session_id": "session-context-1",
            "operation_id": "operation-context-1",
            "phase": "worker",
            "selected_event_count": 12,
            "source_count": 2,
            "projected_bytes": 4096,
            "omitted_event_count": 3,
            "loss_receipt_sha256": "a" * 64,
            "observed_at_ns": max(time.time_ns(), 1),
        }
    )
    assert len(authority.query(domain="context")["events"]) == 1
    memory = authority.query(domain="memory")["events"]
    assert len(memory) == 1
    assert memory[0]["measures"]["omitted_event_count"]["value"] == 3
    assert memory[0]["content_included"] is False

    operation_log = OperationDebugLog(tmp_path / "logs")
    operation_log.add_record_sink(authority.operation_log_event_sink())
    operation_log.emit(
        level="INFO",
        event_type="learning.run.completed",
        component="learning.runtime",
        message="Learning run completed.",
        correlation={"training_id": "training-1"},
        outcome="completed",
        duration_ms=4.5,
        durable=True,
    )
    operation_log.emit(
        level="INFO",
        event_type="self_build.qualification.completed",
        component="self_build.qualification",
        message="Candidate qualification completed.",
        correlation={"evaluation_id": "evaluation-1", "update_id": "update-1"},
        outcome="completed",
        durable=True,
    )
    operation_log.emit(
        level="ERROR",
        event_type="components.transaction.step.failed",
        component="components.transaction",
        message="Component step failed and retained recovery evidence.",
        correlation={"component_id": "component-1"},
        details={"prompt": "must be redacted"},
        outcome="failed",
        durable=True,
    )
    assert len(authority.query(domain="training")["events"]) == 1
    assert len(authority.query(domain="evaluation")["events"]) == 1
    assert len(authority.query(domain="update")["events"]) == 2
    assert len(authority.query(domain="governance")["events"]) == 1
    incidents = authority.query(domain="incident")["events"]
    assert len(incidents) == 1
    assert incidents[0]["measures"]["redaction_count"]["value"] == 1
    assert incidents[0]["content_included"] is False


class _ResourceProvider:
    def snapshot(self):
        return {
            "schema_version": 1,
            "broker_id": "broker-1",
            "revision": 3,
            "active_count": 1,
            "active_leases": [],
        }

    def events(self, *, after_sequence: int, limit: int):
        rows = [
            {
                "sequence": 1,
                "revision": 1,
                "event_type": "lease.admitted",
                "occurred_at_ns": 1,
            },
            {
                "sequence": 2,
                "revision": 2,
                "event_type": "lease.released",
                "occurred_at_ns": 2,
            },
        ]
        return tuple(item for item in rows if item["sequence"] > after_sequence)[:limit]


class _CounterSource:
    def read(self):
        return SystemResourceCounters(
            monotonic_ns=10,
            wall_time_ns=20,
            logical_cpu_count=8,
            cpu_total_seconds=100,
            cpu_idle_seconds=50,
            ram_total_bytes=1000,
            ram_available_bytes=400,
            process_count=5,
            disk_read_bytes=10,
            disk_write_bytes=20,
            network_receive_bytes=30,
            network_send_bytes=40,
            vram_used_bytes_by_device={},
        )


def test_read_bindings_project_safe_logs_resources_and_streams(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WSL_DISTRO_NAME", "linbox-Agent_Rocko")
    monkeypatch.setenv("AGENT_ROCKO_COPY_DISTRO", "some-other-copy")
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    authority.append(_event("event-1", "cursor-1"))
    operation_log = OperationDebugLog(tmp_path / "logs")
    operation_log.emit(
        level="INFO",
        event_type="test.completed",
        component="test.component",
        message="private prose is not projected",
        correlation={"operation_id": "operation-1"},
        details={"source_path": "C:\\private\\file", "prompt": "secret text"},
        outcome="completed",
    )
    bindings = {
        item.capability_id: item
        for item in build_observability_application_service_bindings(
            authority,
            operation_log=operation_log,
            resource_provider=_ResourceProvider(),
            host_counter_source=_CounterSource(),
        )
    }
    context = ApplicationServiceContext(
        "read-request",
        ApplicationPrincipal.internal(
            "observer", ("observability:read", "resources:read")
        ),
    )

    logs = bindings["observability.read"].handler(
        context, {"action": "logs", "limit": 10}
    )
    assert logs["content_included"] is False
    assert "message" not in logs["records"][0]
    assert "details" not in logs["records"][0]
    assert "C:\\private" not in str(logs)
    resources = bindings["resources.read"].handler(context, {"action": "snapshot"})
    assert resources["host"]["ram_available_bytes"] == 400
    assert resources["broker"]["snapshot"]["revision"] == 3
    capabilities = bindings["resources.read"].handler(
        context, {"action": "capabilities"}
    )
    assert capabilities["actions"] == ["capabilities", "events", "hardware", "host", "snapshot"]
    host = dict(bindings["resources.read"].handler(context, {"action": "host"}))
    # 276f688: with no state_directory the authority's own folder is measured; its free bytes are the real disk's.
    free = host.pop("state_filesystem_free_bytes")
    assert type(free) is int and free >= 0
    assert host == {
        "linux_distro": {"name": "linbox-Agent_Rocko", "state": "live", "source": "WSL_DISTRO_NAME"},
        "state": "available",
        "freshness": "fresh",
        "observed_at_ns": 20,
        "logical_cpu_count": 8,
        "ram_total_bytes": 1000,
        "ram_available_bytes": 400,
        "process_count": 5,
        "disk_read_bytes_cumulative": 10,
        "disk_write_bytes_cumulative": 20,
        "network_receive_bytes_cumulative": 30,
        "network_send_bytes_cumulative": 40,
        "vram_used_bytes_by_device": {},
    }
    with pytest.raises(ApplicationServiceError, match="unsupported fields"):
        bindings["resources.read"].handler(
            context, {"action": "host", "include_broker": True}
        )
    monkeypatch.delenv("WSL_DISTRO_NAME")
    assert bindings["resources.read"].handler(context, {})["host"]["linux_distro"]["source"] == "AGENT_ROCKO_COPY_DISTRO"
    monkeypatch.delenv("AGENT_ROCKO_COPY_DISTRO")
    unavailable = {
        item.capability_id: item
        for item in build_observability_application_service_bindings(authority)
    }["resources.read"].handler(context, {"action": "host"})
    unavailable = dict(unavailable)
    assert type(unavailable.pop("state_filesystem_free_bytes")) is int
    assert unavailable == {"state": "unavailable", "freshness": "unknown",
                           "linux_distro": {"state": "unknown", "source": None, "name": None}}

    emitted = []
    terminal = bindings["observability.read"].stream_handler(
        context,
        {"after_sequence": 0, "limit": 10},
        lambda event: emitted.append(event) is None or True,
    )
    assert terminal["next_sequence"] == 1
    assert emitted[0].event_type == "observability.event"


def test_resources_read_unsupported_action_lists_supported_actions(tmp_path: Path):
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    bindings = {
        item.capability_id: item
        for item in build_observability_application_service_bindings(authority)
    }
    context = ApplicationServiceContext(
        "read-request",
        ApplicationPrincipal.internal("observer", ("resources:read",)),
    )
    with pytest.raises(
        ApplicationServiceError,
        match="Supported actions: capabilities, events, hardware, host, snapshot",
    ):
        bindings["resources.read"].handler(context, {"action": "status"})
