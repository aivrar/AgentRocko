from __future__ import annotations

from pathlib import Path
import hashlib
import json
import re
import sys
import threading
import time

from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
    build_application_service_registry,
)
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import (
    build_orchestrator_application_service_bindings,
)
from agent_rocko.orchestrator_fabric import (
    ChatForegroundCleanupPending,
    ModelRouteExecutionUnavailable,
    OrchestratorFabric,
)
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.context_checkpoint import ContextCheckpointArtifact
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    session_stream_id,
)
from agent_rocko.harness_routing import HarnessRoutingPolicy
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import (
    ModelProviderError,
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelRoute,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.resource_contracts import (
    AdmissionClass,
    ResourceBudget,
    ResourceVector,
)
from agent_rocko.resource_governed_execution import HarnessResourceGovernor


ROOT = Path(__file__).resolve().parents[2]


def _capacity_fabric(tmp_path):
    worker = _Executor("worker.test", "worker-model", "capacity replay marker", 18001)
    state = tmp_path / "state"
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"), worker,
        reviewer=_Executor("reviewer.test", "reviewer-model", "review", 18002),
        artifact_root=state / "harness" / "artifacts",
    )
    fabric = OrchestratorFabric(
        state_root=state, source_root=ROOT, build_id="test", instance_id="test",
        resource_broker=None, harness=HarnessBootstrap(runtime, ROOT),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    return fabric, worker


def _prepare_capacity_message(fabric, request_id, prompt, terminal="acknowledged"):
    capsule = next(c for c in fabric.agent_graph.snapshot().capsules if c.capsule_id == "rocko")
    message_id, token = fabric._prepare_chat_mailbox(capsule=capsule, request_id=request_id, prompt=prompt)
    if terminal:
        assert fabric._transition_chat_mailbox_message(
            capsule_id="rocko", request_id=request_id, state=terminal,
            command_id=f"chat-{'ack' if terminal == 'acknowledged' else 'reject'}-{token}",
        )
    return message_id


def test_chat_capacity_releases_terminal_queue_but_keeps_transcript_and_replay(tmp_path, monkeypatch):
    from agent_rocko import retained_agent_authority

    monkeypatch.setattr(retained_agent_authority, "MAX_AGENT_MAILBOX_MESSAGES", 3)
    fabric, worker = _capacity_fabric(tmp_path)
    fabric.chat(capsule_id="rocko", request_id="original", prompt="Keep this in history")
    transcript = fabric.transcript(capsule_id="rocko", limit=50)
    _prepare_capacity_message(fabric, "failed", "Rejected original", "rejected")
    _prepare_capacity_message(fabric, "filler", "Small filler")
    _prepare_capacity_message(fabric, "after-pressure", "New request")
    messages = fabric.capsule("rocko")["mailbox"]["messages"]
    assert [m["message_id"] for m in messages] == ["chat-after-pressure"]
    assert fabric.transcript(capsule_id="rocko", limit=50) == transcript
    result = fabric.chat(capsule_id="rocko", request_id="original", prompt="Keep this in history")
    assert result["replayed"] and result["result"]["content"] == "capacity replay marker"
    assert len(worker.requests) == 1
    with pytest.raises(RuntimeError, match="conflicts with durable mailbox input"):
        fabric.chat(capsule_id="rocko", request_id="original", prompt="Changed prompt")
    with pytest.raises(RuntimeError, match="terminal failure"):
        fabric.chat(capsule_id="rocko", request_id="failed", prompt="Rejected original")
    assert len(worker.requests) == 1


def test_chat_byte_pressure_reclaims_real_bounded_mailbox(tmp_path):
    fabric, _worker = _capacity_fabric(tmp_path)
    for index in range(8):
        _prepare_capacity_message(fabric, f"large-{index}", "x" * 30000)
    before = fabric.capsule("rocko")["mailbox"]
    assert len(before["messages"]) == 8
    _prepare_capacity_message(fabric, "large-new", "y" * 30000)
    after = fabric.capsule("rocko")["mailbox"]
    assert [m["message_id"] for m in after["messages"]] == ["chat-large-new"]
    assert after["next_sequence"] == 10
    assert any(event.event_type == "agent_graph.mailbox_terminal_released" for event in fabric.event_store.read_stream(fabric.agent_graph.stream_id))


def test_chat_capacity_never_releases_active_prefix(tmp_path, monkeypatch):
    from agent_rocko import retained_agent_authority

    monkeypatch.setattr(retained_agent_authority, "MAX_AGENT_MAILBOX_MESSAGES", 3)
    fabric, _worker = _capacity_fabric(tmp_path)
    _prepare_capacity_message(fabric, "active", "Still running", terminal=None)
    _prepare_capacity_message(fabric, "finished-one", "Finished")
    _prepare_capacity_message(fabric, "finished-two", "Finished")
    before = fabric.capsule("rocko")["mailbox"]
    with pytest.raises(RuntimeError, match="no terminal mailbox prefix"):
        _prepare_capacity_message(fabric, "new", "Do not discard active work")
    assert fabric.capsule("rocko")["mailbox"] == before


class _Executor:
    def __init__(self, provider_id: str, model: str, output: str, port: int) -> None:
        self.route = ModelRoute(provider_id, f"http://127.0.0.1:{port}/v1", model)
        self.output = output
        self.requests = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=self.output,
            finish_reason="stop",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=None,
            stream_event_count=0,
            response_sha256=hashlib.sha256(self.output.encode()).hexdigest(),
        )


class _ModelRouteResolver:
    def __init__(self, executors) -> None:
        self.executors = dict(executors)
        self.failure_codes = {}
        self.resolutions = []

    def configured_model_routes(self):
        return []

    def resolve(self, model_route_ref, *, capsule_id, dispatch_id):
        self.resolutions.append((model_route_ref, capsule_id, dispatch_id))
        failure_code = self.failure_codes.get(model_route_ref)
        if failure_code is not None:
            raise ModelRouteExecutionUnavailable(
                failure_code,
                f"route {model_route_ref} is unavailable for this exact dispatch",
            )
        try:
            return self.executors[model_route_ref]
        except KeyError as exc:
            raise ModelRouteExecutionUnavailable(
                "route_missing",
                f"route {model_route_ref} is not configured",
            ) from exc


class _EvidenceReviewerExecutor(_Executor):
    def __init__(self, *, verdict: str = "approved") -> None:
        super().__init__("reviewer.test", "reviewer-model", "unused", 18002)
        self.verdict = verdict

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        evidence = sorted(
            {
                match
                for message in request.messages
                for match in re.findall(
                    r"dependency [^\s]+ sha256=([0-9a-f]{64})",
                    message.content,
                )
            }
        )
        self.output = json.dumps(
            {
                "verdict": self.verdict,
                "summary": "Dependency artifacts were checked independently.",
                "evidence_sha256": evidence,
                "blocking_findings": [] if self.verdict == "approved" else ["Evidence requires repair."],
            },
            sort_keys=True,
        )
        return super().execute(
            request,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
        )


class _ToolExecutor(_Executor):
    def __init__(self, responses) -> None:
        super().__init__("worker.test", "worker-model", "unused", 18001)
        self.responses = list(responses)

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        del cancellation, on_stream_event
        self.requests.append(request)
        content, tool_calls = self.responses.pop(0)
        material = json.dumps(
            {
                "content": content,
                "tool_calls": [item.as_dict() for item in tool_calls],
            },
            sort_keys=True,
        ).encode("utf-8")
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=content,
            finish_reason="tool_calls" if tool_calls else "stop",
            usage=None,
            started_at_ns=time.time_ns(),
            completed_at_ns=time.time_ns() + 1,
            latency_ms=0.001,
            time_to_first_token_ms=None,
            stream_event_count=0,
            response_sha256=hashlib.sha256(material).hexdigest(),
            tool_calls=tuple(tool_calls),
        )


class _BlockingExecutor(_Executor):
    def __init__(self) -> None:
        super().__init__("worker.test", "worker-model", "unused", 18001)
        self.started = threading.Event()

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        del on_stream_event
        self.requests.append(request)
        self.started.set()
        if cancellation is None:
            raise AssertionError(
                "chat execution did not receive cancellation authority"
            )
        if not self.started.wait(timeout=5):
            raise AssertionError("blocking executor did not start")
        deadline = time.monotonic() + 5
        tick = threading.Event()
        while not cancellation.is_set() and time.monotonic() < deadline:
            tick.wait(0.01)
        if not cancellation.is_set():
            raise AssertionError("chat cancellation was not delivered")
        raise ModelExecutionCancelled()


class _ReleasableExecutor(_Executor):
    def __init__(self) -> None:
        super().__init__("worker.test", "worker-model", "completed", 18001)
        self.started = threading.Event()
        self.release = threading.Event()

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.started.set()
        if not self.release.wait(timeout=5):
            raise AssertionError("releasable executor timed out")
        return super().execute(
            request,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
        )


def _mediated_chat_fabric(
    tmp_path: Path,
    worker: _ToolExecutor,
    *,
    refresh_source: bool = False,
    provider_slots=None,
):
    state = tmp_path / "state"
    broker = GlobalResourceBroker(
        state / "resources.sqlite3",
        ResourceBudget(
            ResourceVector(2_000, 2_000_000_000, 16, 0, 0, {}, provider_slots_by_provider=provider_slots or {}),
            ResourceVector(500, 500_000_000, 4, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )
    phase_resources = {
        phase: ResourceVector(100, 10_000_000, 1, 0, 0, {})
        for phase in ("chat", "worker", "reviewer")
    }
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"),
        worker,
        reviewer=_EvidenceReviewerExecutor(),
        artifact_root=state / "harness" / "artifacts",
        resource_governor=HarnessResourceGovernor(
            broker,
            owner_instance_id="distro-one",
            phase_resources=phase_resources,
            lease_duration_ns=60_000_000_000,
        ),
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=broker,
        harness=HarnessBootstrap(runtime, ROOT, broker),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    calls = []

    def handler(context, payload):
        calls.append(
            {
                "principal_id": context.principal.principal_id,
                "payload": dict(payload),
            }
        )
        return {"observed": dict(payload)}

    definitions = (
        ApplicationServiceDefinition(
            "system.health",
            "Read exact test system health.",
            required_scopes=("system:read",),
        ),
        ApplicationServiceDefinition(
            "fixture.write",
            "Apply one exact test effect.",
            required_scopes=("fixture:write",),
        ),
    )
    services = ApplicationServiceRegistry()
    for definition in definitions:
        services.declare(definition)
        services.bind(
            definition.capability_id,
            handler,
            lambda capability_id=definition.capability_id: ApplicationCapabilityStatus(
                capability_id,
                "available",
                "ready",
                "verified",
                True,
                observed_at_unix_ns=time.time_ns(),
            ),
        )
    services.freeze()
    fabric.reconcile_capabilities(services, refresh_source=refresh_source)
    return fabric, broker, calls


def test_chat_tool_turn_limit_retains_cause_cleanup_and_no_replay(tmp_path):
    from agent_rocko.mediated_model_tools import MAX_MEDIATED_MODEL_TURNS
    from agent_rocko.model_harness_runtime import HarnessChatToolTurnLimit

    worker = _ToolExecutor(tuple(
        ("", (ModelToolCall(f"health-{index}", "application_system_health",
                            {"payload": {"step": index}}),))
        for index in range(MAX_MEDIATED_MODEL_TURNS)
    ))
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    with pytest.raises(HarnessChatToolTurnLimit, match="Tool step limit reached"):
        fabric.chat(capsule_id="rocko", request_id="limit-test", prompt="Read health.")
    assert len(worker.requests) == MAX_MEDIATED_MODEL_TURNS
    assert len(calls) == MAX_MEDIATED_MODEL_TURNS - 1
    assert broker.snapshot()["active_count"] == 0
    turn = fabric.transcript(capsule_id="rocko")["turns"][0]
    assert turn["status"] == "failed" and turn["assistant"] is None
    assert turn["failure"]["error_code"] == "tool_turn_limit"
    assert turn["failure"]["error_type"] == "HarnessChatToolTurnLimit"
    with pytest.raises(RuntimeError, match="terminal failure"):
        fabric.chat(capsule_id="rocko", request_id="limit-test", prompt="Read health.")
    assert len(worker.requests) == MAX_MEDIATED_MODEL_TURNS
    assert len(calls) == MAX_MEDIATED_MODEL_TURNS - 1


def _fabric(tmp_path: Path, *, build_id: str = "build-one") -> OrchestratorFabric:
    return OrchestratorFabric(
        state_root=tmp_path / "state",
        source_root=ROOT,
        build_id=build_id,
        instance_id=f"instance-{build_id}",
        resource_broker=None,
        harness=None,
        operation_log=OperationDebugLog(tmp_path / "logs" / build_id),
    )


def test_implementation_inventory_and_describe_services_use_the_current_shared_index(tmp_path):
    from agent_rocko.implementation_graph import ImplementationGraphIndex
    fabric = _fabric(tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "app.py").write_text('"""Application entry."""\ndef main(): pass\n', encoding="utf-8")
    fabric.implementation_graph = ImplementationGraphIndex(workspace, tmp_path / "code.sqlite3")
    fabric.implementation_graph.refresh()
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext("browse", ApplicationPrincipal.internal("user", ("implementation:read",)))
    page = registry.invoke("implementation.read", context, {"action": "inventory", "prefix": "", "limit": 1})
    assert page.status == 200, page
    assert page.result["files"][0]["path"] == "app.py"
    detail = registry.invoke("implementation.read", context, {"action": "describe", "path": "app.py"})
    assert detail.status == 200, detail
    assert detail.result["source_status"] == "current"
    assert detail.result["file"]["summary"] == "Application entry."
    invalid = registry.invoke("implementation.read", context, {"action": "inventory", "prefix": "../escape"})
    assert invalid.status == 400


@pytest.mark.parametrize("route_ref", [None, "model-route:worker"])
def test_native_cli_capsule_resolution_binds_mcp_caller_for_default_and_fixed_routes(tmp_path, route_ref):
    import sys
    from types import SimpleNamespace
    from agent_rocko.native_cli_provider import CodexCliModelAdapter

    fabric = _fabric(tmp_path)
    fabric.create_capsule(
        capsule_id="cli-private-child", parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator", origin="user", name="Private child",
        objective="Verify CLI identity", isolation_level="logical", project_ids=(),
        capability_ids=("history.read",), can_create_children=False,
        max_descendant_depth=0, command_id="cli-private-child-create",
        model_route_ref=route_ref,
    )
    adapter = CodexCliModelAdapter(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
        environment={"AR_MCP_CALLER_ID": "user"},
    )
    fabric.harness = SimpleNamespace(runtime=SimpleNamespace(worker=adapter, reviewer=adapter))
    fabric.model_route_execution_resolver = _ModelRouteResolver({"model-route:worker": adapter})
    bound = fabric._capsule_model_executor(
        fabric._chat_capsule("cli-private-child"), role="worker", dispatch_id="cli-dispatch"
    )
    assert bound is not adapter
    assert bound.environment["AR_MCP_CALLER_ID"] == "cli-private-child"
    assert adapter.environment["AR_MCP_CALLER_ID"] == "user"


def test_archive_authority_does_not_inherit_another_users_or_capsules_grant(tmp_path):
    fabric = _fabric(tmp_path)
    fabric.create_capsule(
        capsule_id="archive-child",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="user",
        name="Archive child",
        objective="Check isolated history",
        isolation_level="logical",
        project_ids=(),
        capability_ids=("history.read",),
        can_create_children=False,
        max_descendant_depth=0,
        command_id="archive-child-create",
    )
    assert fabric.history_authority("first-party-ui:test").readable_capsule_ids == (
        "rocko",
    )
    assert fabric.history_authority("unrelated-user").readable_capsule_ids == ()
    assert fabric.history_authority("capsule/archive-child").readable_capsule_ids == (
        "archive-child",
    )
    assert fabric.history_authority("capsule/rocko").readable_capsule_ids == ("rocko",)
    grant = fabric.grant_visibility(
        grant_id="archive-child-share",
        subject_capsule_id="archive-child",
        grantee_kind="capsule",
        grantee_id="rocko",
        scope_kind="capsule",
        scope_id="archive-child",
        permissions=("read_content",),
        command_id="archive-child-share-create",
        expires_at_ns=None,
    )
    assert grant["grantee_id"] == "rocko"
    assert set(fabric.history_authority("capsule/rocko").readable_capsule_ids) == {
        "rocko",
        "archive-child",
    }
    fabric.revoke_visibility(
        grant_id="archive-child-share", command_id="archive-child-share-revoke"
    )
    assert fabric.history_authority("capsule/rocko").readable_capsule_ids == ("rocko",)


def test_verified_context_checkpoint_is_a_normal_idempotent_management_action(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    capsule = next(
        item
        for item in fabric.agent_graph.snapshot().capsules
        if item.capsule_id == "rocko"
    )
    stream_id = session_stream_id(capsule.session)
    fabric.event_store.append_command(
        command_id="seed-checkpoint-context",
        command={"action": "seed_checkpoint_context"},
        stream_id=stream_id,
        stream_kind="session",
        session=capsule.session,
        operation_id=None,
        correlation_id="seed-checkpoint-context",
        events=(
            HarnessEventSpec(
                "context.system",
                {"content": "Bounded system context."},
                occurred_at_ns=10,
            ),
            HarnessEventSpec(
                "chat.user.message",
                {"content": "Remember this decision."},
                occurred_at_ns=11,
            ),
            HarnessEventSpec(
                "chat.assistant.message",
                {"content": "Decision retained."},
                occurred_at_ns=12,
            ),
        ),
    )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "checkpoint-request",
        ApplicationPrincipal.internal("user", ("orchestrators:manage",)),
    )
    payload = {
        "action": "context_checkpoint",
        "capsule_id": "rocko",
        "checkpoint_id": "rocko-checkpoint-1",
        "trigger": "manual",
        "summary": "Continue from the verified decision boundary.",
        "max_projected_bytes": 8_192,
        "observed_at_ns": 20,
        "command_id": "commit-rocko-checkpoint-1",
    }
    first = registry.invoke("orchestrators.manage", context, payload)
    assert first.status == 200
    assert first.result["replayed"] is False
    assert first.result["content_included"] is False
    reference = ContextCheckpointArtifact.from_dict(first.result["checkpoint"])
    restored = fabric.context_checkpoints.restore(reference)
    assert [item.content for item in restored.messages][-2:] == [
        "Remember this decision.",
        "Decision retained.",
    ]

    replay = registry.invoke("orchestrators.manage", context, payload)
    assert replay.status == 200
    assert replay.result["replayed"] is True
    assert replay.result["checkpoint"] == first.result["checkpoint"]

    changed = registry.invoke(
        "orchestrators.manage", context, {**payload, "summary": "Changed input."}
    )
    assert changed.status == 409


def test_routing_policy_rebind_is_an_explicit_managed_capsule_action(tmp_path: Path):
    resolver = _ModelRouteResolver({})
    fabric, _broker, _worker, _reviewer = _route_execution_fabric(tmp_path, resolver)
    fabric.chat(
        capsule_id="rocko",
        request_id="routing-rebind-before",
        prompt="Initialize the persisted master session.",
    )
    previous_policy_sha256 = fabric.harness.runtime.routing_policy.policy_sha256
    policy = fabric.harness.runtime.routing_policy
    fabric.harness.runtime.routing_policy = HarnessRoutingPolicy(
        policy.policy_id,
        "99.0.0",
        policy.roles,
        policy.skills,
        policy.phase_routes,
    )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "routing-rebind-request",
        ApplicationPrincipal.internal("user", ("orchestrators:manage",)),
    )
    from agent_rocko.api_contracts import load_api_examples
    example = next(row for row in load_api_examples()["examples"]
                   if row["id"] == "orchestrator-routing-rebind")
    payload = {
        **example["payload"],
        "capsule_id": "rocko",
        "expected_previous_policy_sha256": previous_policy_sha256,
        "observed_at_ns": max(
            event.occurred_at_ns
            for event in fabric.event_store.read_stream(
                session_stream_id(
                    next(
                        capsule.session
                        for capsule in fabric.agent_graph.snapshot().capsules
                        if capsule.capsule_id == "rocko"
                    )
                )
            )
        )
        + 1,
        "command_id": "routing-rebind-rocko-v99",
    }

    read_context = ApplicationServiceContext(
        "routing-status-request",
        ApplicationPrincipal.internal("user", ("orchestrators:read",)),
    )
    before = registry.invoke(
        "orchestrators.read",
        read_context,
        {"action": "routing", "capsule_id": "rocko"},
    )
    assert before.status == 200
    assert before.result["status"] == "rebind_ready"
    assert before.result["persisted_policy_sha256"] == previous_policy_sha256
    refused = registry.invoke("orchestrators.manage", context,
        {**payload, "expected_previous_policy_sha256": "0" * 64})
    assert refused.status == 409
    unchanged = registry.invoke("orchestrators.read", read_context,
        {"action": "routing", "capsule_id": "rocko"})
    assert unchanged.result["persisted_policy_sha256"] == previous_policy_sha256

    first = registry.invoke("orchestrators.manage", context, payload)
    replay = registry.invoke("orchestrators.manage", context, payload)

    assert first.status == 200
    assert first.result["changed"] is True
    assert first.result["replayed"] is False
    assert replay.status == 200
    assert replay.result["replayed"] is True
    after = registry.invoke(
        "orchestrators.read",
        read_context,
        {"action": "routing", "capsule_id": "rocko"},
    )
    assert after.status == 200
    assert after.result["status"] == "current"
    continued = fabric.chat(
        capsule_id="rocko",
        request_id="routing-rebind-after",
        prompt="Continue under the explicitly rebound policy.",
    )
    assert continued["status"] == "completed"


@pytest.mark.parametrize('kind', ['worker', 'reviewer'])
def test_non_chat_capsule_can_upgrade_policy_without_gaining_chat(tmp_path, kind):
    fabric, _, _, _ = _route_execution_fabric(tmp_path, _ModelRouteResolver({}))
    capsule_id = 'policy-' + kind
    fabric.create_capsule(
        capsule_id=capsule_id, parent_capsule_id='rocko', capsule_kind=kind,
        origin='delegated', name=capsule_id, objective='Review bounded evidence.',
        isolation_level='logical', project_ids=(), capability_ids=(),
        can_create_children=False, max_descendant_depth=0, command_id='create-' + capsule_id,
    )
    capsule = next(item for item in fabric.agent_graph.snapshot().capsules if item.capsule_id == capsule_id)
    runtime = fabric.harness.runtime
    runtime.chat(capsule.session, request_id='seed-policy', prompt='Initialize retained session.')
    policy = runtime.routing_policy
    previous = policy.policy_sha256
    runtime.routing_policy = HarnessRoutingPolicy(
        policy.policy_id, '99.0.0', policy.roles, policy.skills, policy.phase_routes,
    )
    assert fabric.capsule_routing_policy_status(capsule_id=capsule_id)['rebind_allowed']
    result = fabric.rebind_capsule_routing_policy(
        capsule_id=capsule_id, expected_previous_policy_sha256=previous,
        command_id='rebind-' + capsule_id, observed_at_ns=time.time_ns(),
    )
    assert result['changed']
    assert fabric.capsule_routing_policy_status(capsule_id=capsule_id)['status'] == 'current'
    with pytest.raises(ValueError, match='chat is limited'):
        fabric.chat(capsule_id=capsule_id, request_id='forbidden-chat', prompt='Hello')


def _route_execution_fabric(
    tmp_path: Path, resolver: _ModelRouteResolver, *, budget=None, phase_resources=None,
    qualification_resources=None,
):
    state = tmp_path / "state"
    broker = GlobalResourceBroker(
        state / "resources.sqlite3",
        budget or ResourceBudget(
            ResourceVector(2_000, 2_000_000_000, 16, 0, 0, {}),
            ResourceVector(500, 500_000_000, 4, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )
    bootstrap_worker = _Executor(
        "bootstrap.worker",
        "bootstrap-worker-model",
        "bootstrap worker reply",
        18101,
    )
    bootstrap_reviewer = _EvidenceReviewerExecutor()
    phase_resources = phase_resources or {
        phase: ResourceVector(100, 10_000_000, 1, 0, 0, {})
        for phase in ("chat", "worker", "reviewer")
    }
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"),
        bootstrap_worker,
        reviewer=bootstrap_reviewer,
        artifact_root=state / "harness" / "artifacts",
        resource_governor=HarnessResourceGovernor(
            broker,
            owner_instance_id="distro-one",
            phase_resources=phase_resources,
            lease_duration_ns=60_000_000_000,
        ),
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=broker,
        harness=HarnessBootstrap(runtime, ROOT, broker),
        operation_log=OperationDebugLog(tmp_path / "logs"),
        model_route_execution_resolver=resolver,
        qualification_resources=qualification_resources,
    )
    return fabric, broker, bootstrap_worker, bootstrap_reviewer


def _create_route_bound_capsule(
    fabric: OrchestratorFabric,
    *,
    capsule_id: str,
    capsule_kind: str,
    model_route_ref: str,
) -> None:
    fabric.create_capsule(
        capsule_id=capsule_id,
        parent_capsule_id="rocko",
        capsule_kind=capsule_kind,
        origin="delegated",
        name=capsule_id,
        objective=f"Use only exact route {model_route_ref}.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=False,
        max_descendant_depth=0,
        command_id=f"create-{capsule_id}",
        model_route_ref=model_route_ref,
    )


def test_route_bound_chat_uses_exact_resolver_while_unbound_master_uses_bootstrap(
    tmp_path: Path,
):
    resolved_worker = _Executor(
        "resolved.worker",
        "resolved-worker-model",
        "resolved route reply",
        18111,
    )
    resolver = _ModelRouteResolver({"model-route:worker": resolved_worker})
    fabric, _broker, bootstrap_worker, _bootstrap_reviewer = _route_execution_fabric(
        tmp_path, resolver
    )
    _create_route_bound_capsule(
        fabric,
        capsule_id="route-chat",
        capsule_kind="sub_orchestrator",
        model_route_ref="model-route:worker",
    )

    routed = fabric.chat(
        capsule_id="route-chat",
        request_id="route-chat-one",
        prompt="Use the adopted exact route.",
    )
    unbound = fabric.chat(
        capsule_id="rocko",
        request_id="bootstrap-chat-one",
        prompt="Use the explicit bootstrap route.",
    )

    assert routed["result"]["content"] == "resolved route reply"
    assert routed["result"]["provider_id"] == "resolved.worker"
    assert unbound["result"]["provider_id"] == "bootstrap.worker"
    assert len(resolved_worker.requests) == 1
    assert len(bootstrap_worker.requests) == 1
    assert [item[:2] for item in resolver.resolutions] == [
        ("model-route:worker", "route-chat")
    ]
    graph = fabric.snapshot()
    routed_capsule = next(
        item for item in graph["capsules"] if item["capsule_id"] == "route-chat"
    )
    assert routed_capsule["model_route_ref"] == "model-route:worker"
    encoded_graph = json.dumps(graph, sort_keys=True)
    assert "18111" not in encoded_graph
    assert "resolved-worker-model" not in encoded_graph


@pytest.mark.parametrize(
    "failure_code",
    (
        "resolver_unavailable",
        "route_missing",
        "generation_changed",
        "route_unhealthy",
        "capacity_exhausted",
    ),
)
def test_route_bound_chat_fails_closed_without_mailbox_or_bootstrap_fallback(
    tmp_path: Path,
    failure_code: str,
):
    resolved_worker = _Executor(
        "resolved.worker",
        "resolved-worker-model",
        "must not execute",
        18111,
    )
    resolver = _ModelRouteResolver({"model-route:worker": resolved_worker})
    if failure_code != "resolver_unavailable":
        resolver.failure_codes["model-route:worker"] = failure_code
    fabric, _broker, bootstrap_worker, _bootstrap_reviewer = _route_execution_fabric(
        tmp_path, resolver
    )
    if failure_code == "resolver_unavailable":
        fabric.model_route_execution_resolver = None
    _create_route_bound_capsule(
        fabric,
        capsule_id="route-chat",
        capsule_kind="sub_orchestrator",
        model_route_ref="model-route:worker",
    )

    with pytest.raises(ModelRouteExecutionUnavailable) as error:
        fabric.chat(
            capsule_id="route-chat",
            request_id=f"route-chat-{failure_code}",
            prompt="Do not substitute another provider.",
        )

    assert error.value.code == failure_code
    assert resolved_worker.requests == []
    assert bootstrap_worker.requests == []
    assert fabric.capsule("route-chat")["mailbox"]["messages"] == []


@pytest.mark.parametrize("worker_phase", [
    "operation.repository-analysis.worker",
    "operation.pre-mortem.worker", "operation.debate.worker", "operation.synthesis.worker",
])
def test_recursive_route_bound_dispatch_re_resolves_and_never_uses_bootstrap(
    tmp_path: Path, worker_phase: str,
):
    resolved_worker = _Executor(
        "resolved.worker",
        "resolved-worker-model",
        "resolved worker evidence",
        18111,
    )
    resolved_reviewer = _EvidenceReviewerExecutor()
    resolver = _ModelRouteResolver(
        {
            "model-route:worker": resolved_worker,
            "model-route:reviewer": resolved_reviewer,
        }
    )
    fabric, broker, bootstrap_worker, bootstrap_reviewer = _route_execution_fabric(
        tmp_path, resolver
    )
    _create_route_bound_capsule(
        fabric,
        capsule_id="route-worker",
        capsule_kind="worker",
        model_route_ref="model-route:worker",
    )
    _create_route_bound_capsule(
        fabric,
        capsule_id="route-reviewer",
        capsule_kind="reviewer",
        model_route_ref="model-route:reviewer",
    )
    fabric.create_operation(
        operation_id="route-operation",
        owner_capsule_id="rocko",
        workloads=(
            {
                "workload_id": "route-work",
                "capsule_id": "route-worker",
                "role": "worker",
                "routing_phase": worker_phase,
                "prompt": "Produce bounded evidence.",
                "depends_on": [],
                "max_output_tokens": 256,
            },
            {
                "workload_id": "route-review",
                "capsule_id": "route-reviewer",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Review the worker evidence independently.",
                "depends_on": ["route-work"],
                "max_output_tokens": 256,
            },
        ),
        attached_client_ids=(),
        command_id="create-route-operation",
    )

    result = fabric.run_operation(
        operation_id="route-operation",
        run_id="run-route-operation",
        max_workers=2,
    )

    assert result["supervisor_status"] == "completed"
    assert len(resolved_worker.requests) == 1
    assert len(resolved_reviewer.requests) == 1
    assert bootstrap_worker.requests == []
    assert bootstrap_reviewer.requests == []
    assert [item[0] for item in resolver.resolutions].count("model-route:worker") == 2
    assert [item[0] for item in resolver.resolutions].count("model-route:reviewer") == 2
    assert broker.snapshot()["active_count"] == 0


def test_recursive_route_generation_change_after_plan_fails_closed(
    tmp_path: Path,
):
    resolved_worker = _Executor(
        "resolved.worker",
        "resolved-worker-model",
        "must not execute",
        18111,
    )
    resolved_reviewer = _EvidenceReviewerExecutor()
    resolver = _ModelRouteResolver(
        {
            "model-route:worker": resolved_worker,
            "model-route:reviewer": resolved_reviewer,
        }
    )
    fabric, broker, bootstrap_worker, bootstrap_reviewer = _route_execution_fabric(
        tmp_path, resolver
    )
    _create_route_bound_capsule(
        fabric,
        capsule_id="route-worker",
        capsule_kind="worker",
        model_route_ref="model-route:worker",
    )
    _create_route_bound_capsule(
        fabric,
        capsule_id="route-reviewer",
        capsule_kind="reviewer",
        model_route_ref="model-route:reviewer",
    )
    fabric.create_operation(
        operation_id="route-generation-operation",
        owner_capsule_id="rocko",
        workloads=(
            {
                "workload_id": "route-generation-work",
                "capsule_id": "route-worker",
                "role": "worker",
                "routing_phase": "operation.repository-analysis.worker",
                "prompt": "Produce bounded evidence.",
                "depends_on": [],
                "max_output_tokens": 256,
            },
            {
                "workload_id": "route-generation-review",
                "capsule_id": "route-reviewer",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Review the worker evidence independently.",
                "depends_on": ["route-generation-work"],
                "max_output_tokens": 256,
            },
        ),
        attached_client_ids=(),
        command_id="create-route-generation-operation",
    )
    resolver.failure_codes["model-route:worker"] = "generation_changed"

    result = fabric.run_operation(
        operation_id="route-generation-operation",
        run_id="run-route-generation-operation",
        max_workers=2,
    )

    assert result["supervisor_status"] == "failed"
    assert result["failed_workload_ids"] == [
        "route-generation-review",
        "route-generation-work",
    ]
    assert resolved_worker.requests == []
    assert resolved_reviewer.requests == []
    assert bootstrap_worker.requests == []
    assert bootstrap_reviewer.requests == []
    assert broker.snapshot()["active_count"] == 0


def test_startup_reconciliation_defers_source_scan_and_reports_degraded_truth(
    tmp_path: Path,
    monkeypatch,
):
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    before = fabric.implementation_graph.verify()

    def unexpected_refresh():
        raise AssertionError("startup reconciliation must not scan source")

    monkeypatch.setattr(fabric.implementation_graph, "refresh", unexpected_refresh)
    report = fabric.reconcile_capabilities(registry, refresh_source=False)

    assert report["refresh"]["status"] == "degraded"
    assert report["refresh"]["reason"] == (
        "source_refresh_deferred_until_explicit_request"
    )
    assert report["registered_capability_count"] == 0
    assert report["verification"] == before
    refresh_state = fabric.self_model()["durable_state"]["implementation_refresh"]
    assert refresh_state == {
        "status": "degraded",
        "source_refresh_deferred": True,
        "last_verified": before,
        "last_success": None,
        "error_type": None,
    }

    def explicit_reconciliation(observed_registry, *, refresh_source):
        assert observed_registry is registry
        assert refresh_source is True
        return {
            "refresh": {"generation": 7},
            "catalog_capability_count": 47,
            "registered_capability_count": 47,
            "verification": {"generation": 7},
        }

    monkeypatch.setattr(fabric, "reconcile_capabilities", explicit_reconciliation)
    refreshed = registry.invoke(
        "implementation.read",
        ApplicationServiceContext(
            "explicit-awareness-refresh",
            ApplicationPrincipal.internal("operator", ("implementation:read",)),
        ),
        {"action": "refresh"},
    )
    assert refreshed.ok
    assert refreshed.result["generation"] == 7
    assert refreshed.result["capability_reconciliation"] == {
        "catalog_capability_count": 47,
        "registered_capability_count": 47,
        "verification": {"generation": 7},
    }


def test_self_model_reports_exact_live_harness_routing_and_unified_tools(
    tmp_path: Path, monkeypatch,
):
    fabric, _broker, _calls = _mediated_chat_fabric(
        tmp_path,
        _ToolExecutor((("complete", ()),)),
    )
    monkeypatch.setenv("WSL_DISTRO_NAME", "linbox-Agent_Rocko")
    catalog_calls = []
    catalog = fabric._application_services.catalog

    def observed_catalog(**kwargs):
        catalog_calls.append(kwargs)
        return catalog(**kwargs)

    monkeypatch.setattr(fabric._application_services, "catalog", observed_catalog)
    model = fabric.self_model(request_id="self-model-measured")
    assert model["runtime"]["linux_distro"]["name"] == "linbox-Agent_Rocko"
    assert catalog_calls == [{"include_unavailable": True}]
    measurements = [json.loads(line) for line in fabric.operation_log.path.read_text().splitlines()
                    if json.loads(line)["event_type"] == "orchestrator.fabric.self_model"]
    assert len(measurements) == 1
    assert measurements[0]["correlation"]["request_id"] == "self-model-measured"
    assert set(measurements[0]["details"]["stage_ms"]) == {
        "donor_verification", "manifest_graph_and_implementation", "resources",
        "service_catalog", "tool_projection", "donor_summaries", "skill_routes",
        "learning", "containment_and_manifest", "response_assembly",
    }
    assert all(value >= 0 for value in measurements[0]["details"]["stage_ms"].values())
    routing = model["durable_state"]["harness_routing"]
    assert routing["policy_id"] == "agent-rocko.default"
    assert routing["policy_version"] == fabric.harness.runtime.routing_policy.version
    policy = fabric.harness.runtime.routing_policy
    assert routing["role_count"] == len(policy.roles)
    assert routing["skill_count"] == len(policy.skills)
    assert routing["phase_route_count"] == len(policy.phase_routes)
    assert routing["phase_ids"] == [item.phase for item in policy.phase_routes]
    assert routing["worker_route"]["provider_id"] == "worker.test"
    assert routing["reviewer_route"]["provider_id"] == "reviewer.test"
    services = model["durable_state"]["application_services"]
    assert services["catalog_capability_count"] == 2
    assert services["master_mediated_tools"] == {
        "tool_count": 2,
        "service_capability_count": 2,
        "read_only_tool_count": 1,
        "approval_required_tool_count": 1,
        "excluded_recursive_chat_capability_ids": [
            "harness.chat",
            "orchestrators.chat",
        ],
        "capability_ids": ["fixture.write", "system.health"],
    }
    visible = services["master_chat_visible_tools"]
    assert visible["tool_count"] == 9
    assert visible["read_only_tool_count"] == 8
    assert visible["approval_required_tool_count"] == 1
    assert set(visible["tool_ids"]) == {
        "application.fixture.write",
        "application.system.health",
        "repository.file_hash",
        "repository.local_ref_audit",
        "repository.manifest",
        "repository.read_range",
        "repository.search",
        "tool.catalog_page",
        "tool.schema",
    }


def test_self_awareness_reports_and_pages_exact_preserved_donor_harness(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    fabric.reconcile_capabilities(registry, refresh_source=False)
    context = ApplicationServiceContext(
        "donor-awareness",
        ApplicationPrincipal.internal("operator", ("implementation:read",)),
    )

    model = fabric.self_model(verify_donor_sources=True)
    assert model["durable_state"]["donor_source_verification"]["status"] == "verified"
    preservation = model["durable_state"]["donor_harness_preservation"]
    assert preservation["behavior_library"]["entry_count"] == 110
    assert preservation["behavior_library"]["production_routing_enabled"] is False
    full_dispositions = preservation["full_behavior_semantic_dispositions"]
    assert full_dispositions["entry_count"] == 349
    assert full_dispositions["kind_counts"] == {
        "curated_skill": 33,
        "maintained_skill": 18,
        "profile": 59,
        "tool": 239,
    }
    assert full_dispositions["prompt_metadata_count"] == 6
    assert full_dispositions["production_composed_equivalent_count"] == 179
    assert full_dispositions["semantic_decision_count"] == 349
    assert full_dispositions["semantic_decisions_enable_behavior"] is False
    assert full_dispositions["donor_execution_enabled"] is False
    assert full_dispositions["donor_routing_enabled"] is False
    assert preservation["tool_source_library"]["unique_tool_count"] == 239
    assert preservation["tool_source_library"]["production_registry_enabled"] is False
    required = preservation["required_tool_source_library"]
    assert required["target_tool_count"] == 21
    assert required["execution_registration_count"] == 29
    assert required["execution_enabled"] is False
    semantic_dispositions = preservation["required_tool_semantic_dispositions"]
    assert semantic_dispositions["target_tool_count"] == 21
    assert semantic_dispositions["production_composed_equivalent_count"] == 19
    assert semantic_dispositions["production_gap_count"] == 2
    assert semantic_dispositions["disposition_counts"] == {
        "adapt": 10,
        "optional": 3,
        "reject": 1,
        "retire": 1,
        "unify": 6,
    }
    assert preservation["source_preservation_is_not_production_enablement"] is True
    creative = model["durable_state"]["creative_donor_source_preservation"]
    assert creative["archive"]["payload_count"] == 7
    assert creative["archive"]["file_count"] == 185
    assert creative["archive"]["execution_enabled"] is False
    assert creative["archive"]["skill_import_enabled"] is False
    assert creative["archive"]["prompt_activation_enabled"] is False
    assert creative["archive"]["production_routing_enabled"] is False
    dispositions = creative["feature_dispositions"]
    assert dispositions["complete_source_coverage"] is True
    assert dispositions["covered_file_count"] == 185
    assert dispositions["file_status_counts"]["adapted_bound"] == 3
    assert dispositions["file_status_counts"]["adapted_partial"] == 93
    assert dispositions["file_status_counts"]["installer_evidence_only"] == 9
    assert dispositions["file_status_counts"]["preserved_unbound"] == 69
    assert dispositions["file_status_counts"]["superseded_by_unified_ar"] == 11
    assert dispositions["group_count"] == 40
    assert dispositions["unresolved_file_count"] == 171
    assert dispositions["skill_import_enabled"] is False
    assert dispositions["prompt_activation_enabled"] is False
    assert dispositions["production_routing_enabled"] is False
    assert creative["source_preservation_is_not_production_enablement"] is True

    actions = registry.invoke(
        "implementation.read", context, {"action": "capabilities"}
    )
    assert "donor_behavior_library" in actions.result["actions"]
    assert "donor_behavior_dispositions" in actions.result["actions"]
    assert "donor_feature_dispositions" in actions.result["actions"]
    assert "donor_required_tool_dispositions" in actions.result["actions"]
    assert "donor_required_tool_library" in actions.result["actions"]
    assert "donor_source_archive" in actions.result["actions"]
    assert "donor_tool_library" in actions.result["actions"]
    assert "qualified_skills" in actions.result["actions"]

    qualified = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "qualified_skills",
            "query": "repository verification",
            "role_id": "worker.repository-analysis",
            "role_authorities": ["repository.read"],
            "limit": 16,
        },
    )
    assert qualified.status == 200
    assert qualified.result["entries"] == ()
    assert qualified.result["qualification_filter"] == (
        "active_h5_qualified_publications_only"
    )
    assert qualified.result["instructions_included"] is False
    skill_state = model["durable_state"]["qualified_skill_packages"]
    assert skill_state["production_search_enabled"] is True
    assert skill_state["generic_execution_exposed"] is False
    assert skill_state["donor_recipes_executable"] is False

    tools = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_tool_library",
            "source_path": "browser_tools.py",
            "limit": 128,
        },
    )
    assert tools.status == 200
    assert tools.result["total"] == 38
    assert all(item["execution_enabled"] is False for item in tools.result["entries"])

    required_tools = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_required_tool_library",
            "tool_id": "fleet_status",
            "limit": 16,
        },
    )
    assert required_tools.status == 200
    assert required_tools.result["total"] == 3
    assert {
        item["registration_surface"] for item in required_tools.result["entries"]
    } == {"agent_tool_registry", "native_mcp", "orchestrator_request_registry"}

    partial_tools = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_required_tool_dispositions",
            "production_equivalent_state": "partial",
            "limit": 16,
        },
    )
    assert partial_tools.status == 200
    assert partial_tools.result["total"] == 0
    assert partial_tools.result["entries"] == ()

    profiles = registry.invoke(
        "implementation.read",
        context,
        {"action": "donor_behavior_library", "kind": "profile", "limit": 128},
    )
    assert profiles.status == 200
    assert profiles.result["total"] == 59
    assert all(
        item["production_routing_enabled"] is False
        for item in profiles.result["entries"]
    )

    searched_profiles = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_behavior_library",
            "kind": "profile",
            "query": "browser session",
            "tool_requirement_state": "missing",
            "limit": 16,
        },
    )
    assert searched_profiles.status == 200
    assert "profile.browser-agent" in {
        item["entry_id"] for item in searched_profiles.result["entries"]
    }
    assert all(
        item["production_routing_enabled"] is False
        for item in searched_profiles.result["entries"]
    )

    behavior_dispositions = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_behavior_dispositions",
            "kind": "maintained_skill",
            "query": "web research",
            "limit": 16,
        },
    )
    assert behavior_dispositions.status == 200
    assert behavior_dispositions.result["total"] == 1
    disposition = behavior_dispositions.result["entries"][0]
    assert disposition["record_id"] == ("maintained-skill.web-research-and-automation")
    assert disposition["preliminary_disposition"] == "adapt"
    assert disposition["production_equivalent_state"] == "partial"
    assert disposition["semantic_target"]
    assert disposition["authority_paths"]
    assert disposition["exact_gap"]
    assert disposition["source"]["prompt_metadata"]["default_prompt_sha256"]
    assert disposition["donor_execution_enabled"] is False
    assert disposition["donor_routing_enabled"] is False

    source = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_source_archive",
            "payload_id": "omni-backend",
            "extension": ".sh",
            "limit": 16,
        },
    )
    assert source.status == 200
    assert source.result["total"] == 2
    assert all(item["execution_enabled"] is False for item in source.result["entries"])

    disposition_page = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_feature_dispositions",
            "payload_id": "vme-backend",
            "status": "preserved_unbound",
            "limit": 16,
        },
    )
    assert disposition_page.status == 200
    assert disposition_page.result["total"] == 1
    assert disposition_page.result["groups"][0]["source_file_count"] == 31

    partial_page = registry.invoke(
        "implementation.read",
        context,
        {
            "action": "donor_feature_dispositions",
            "payload_id": "vme-backend",
            "status": "adapted_partial",
            "limit": 16,
        },
    )
    assert partial_page.status == 200
    manual = {item["group_id"]: item for item in partial_page.result["groups"]}[
        "vme-manual-bpm-beat-reactor-subset"
    ]
    assert manual["source_paths"] == ("bridge_beats.py",)
    assert manual["production_enabled"] is False


def test_conversation_control_overview_joins_only_explicit_content_free_work(
    tmp_path: Path,
):
    fabric, _broker, _calls = _mediated_chat_fabric(
        tmp_path,
        _ToolExecutor(()),
        refresh_source=False,
    )
    for capsule_id, kind in (
        ("overview-worker", "worker"),
        ("overview-reviewer", "reviewer"),
    ):
        fabric.create_capsule(
            capsule_id=capsule_id,
            parent_capsule_id="rocko",
            capsule_kind=kind,
            origin="delegated",
            name=capsule_id,
            objective=f"Private {kind} instructions must not appear in overview.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=False,
            max_descendant_depth=0,
            command_id=f"create-{capsule_id}",
        )
    fabric.create_operation(
        operation_id="overview-operation",
        owner_capsule_id="rocko",
        workloads=(
            {
                "workload_id": "overview-work",
                "capsule_id": "overview-worker",
                "role": "worker",
                "routing_phase": "operation.repository-analysis.worker",
                "prompt": "Secret worker prompt.",
                "depends_on": [],
                "max_output_tokens": 256,
            },
            {
                "workload_id": "overview-review",
                "capsule_id": "overview-reviewer",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Secret reviewer prompt.",
                "depends_on": ["overview-work"],
                "max_output_tokens": 256,
            },
        ),
        attached_client_ids=(),
        command_id="create-overview-operation",
    )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "overview-request",
        ApplicationPrincipal.internal("user", ("orchestrators:read",)),
    )

    result = registry.invoke(
        "orchestrators.read",
        context,
        {
            "action": "overview",
            "capsule_id": "rocko",
            "operation_ids": ["overview-operation"],
        },
    )

    assert result.status == 200
    assert result.result["content_included"] is False
    assert result.result["capsule"]["capsule_id"] == "rocko"
    assert result.result["selected_operation_count"] == 1
    operation = result.result["selected_operations"][0]
    assert operation["operation_id"] == "overview-operation"
    assert operation["status"] == "active"
    assert operation["available_controls"] == ("cancel", "pause", "steer")
    encoded = json.dumps(thaw_json_value(result.result), sort_keys=True)
    assert "Secret worker prompt" not in encoded
    assert "Secret reviewer prompt" not in encoded
    assert result.result["explicit_operation_identities_required"] is True

    directory = registry.invoke("orchestrators.read", context, {
        "action": "operations", "capsule_id": "rocko", "limit": 1,
    })
    assert directory.ok
    assert directory.result["operations"][0]["operation_id"] == "overview-operation"
    assert directory.result["scanned_count"] == 1
    assert "Secret worker prompt" not in json.dumps(thaw_json_value(directory.result))
    next_page = registry.invoke("orchestrators.read", context, {
        "action": "operations", "capsule_id": "rocko", "limit": 1,
        "cursor": directory.result["next_cursor"],
    })
    assert next_page.ok and next_page.result["operations"] == ()
    assert next_page.result["next_cursor"] is None
    own_child = ApplicationServiceContext(
        "child-operation-directory",
        ApplicationPrincipal.internal("capsule/overview-worker", ("orchestrators:read",)),
    )
    assert registry.invoke("orchestrators.read", own_child, {
        "action": "operations", "capsule_id": "rocko",
    }).status == 403
    child_directory = registry.invoke("orchestrators.read", own_child, {
        "action": "operations", "capsule_id": "overview-worker",
    })
    assert child_directory.ok and child_directory.result["operations"] == ()
    for bad_limit in (True, 0, 65):
        assert registry.invoke("orchestrators.read", context, {
            "action": "operations", "capsule_id": "rocko", "limit": bad_limit,
        }).status == 400

    with pytest.raises(PermissionError, match="not owned"):
        fabric.conversation_control_overview(
            capsule_id="overview-worker",
            operation_ids=("overview-operation",),
        )


def test_operation_allocation_preview_reuses_exact_projection_without_state_change(
    tmp_path: Path,
):
    fabric, broker, _calls = _mediated_chat_fabric(
        tmp_path,
        _ToolExecutor(()),
        refresh_source=False,
    )
    for capsule_id, kind in (
        ("preview-worker", "worker"),
        ("preview-reviewer", "reviewer"),
    ):
        fabric.create_capsule(
            capsule_id=capsule_id,
            parent_capsule_id="rocko",
            capsule_kind=kind,
            origin="delegated",
            name=capsule_id,
            objective=f"Perform bounded {kind} preview duties.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=False,
            max_descendant_depth=0,
            command_id=f"create-{capsule_id}",
        )
    workloads = (
        {
            "workload_id": "preview-work",
            "capsule_id": "preview-worker",
            "role": "worker",
            "routing_phase": "operation.repository-analysis.worker",
            "prompt": "Private preview worker prompt.",
            "depends_on": [],
            "max_output_tokens": 256,
        },
        {
            "workload_id": "preview-review",
            "capsule_id": "preview-reviewer",
            "role": "reviewer",
            "routing_phase": "operation.repository-analysis.reviewer",
            "prompt": "Private preview reviewer prompt.",
            "depends_on": ["preview-work"],
            "max_output_tokens": 256,
        },
    )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "allocation-preview-request",
        ApplicationPrincipal.internal("user", ("orchestrators:read",)),
    )
    before = broker.snapshot()

    capabilities = registry.invoke(
        "orchestrators.plan", context, {"action": "capabilities"}
    )
    assert capabilities.status == 200
    assert capabilities.result["actions"] == (
        "allocation_preview",
        "capabilities",
    )
    result = registry.invoke(
        "orchestrators.plan",
        context,
        {
            "action": "allocation_preview",
            "preview_id": "preview-one",
            "owner_capsule_id": "rocko",
            "workloads": workloads,
            "max_workers": 4,
        },
    )

    assert result.status == 200
    projection = thaw_json_value(result.result)
    assert projection["preview_only"] is True
    assert projection["operation_created"] is False
    assert projection["lease_admitted"] is False
    assert projection["model_execution_performed"] is False
    assert projection["workload_count"] == 2
    assert projection["worker_count"] == projection["reviewer_count"] == 1
    assert projection["dependency_levels"] == [
        ["preview-work"],
        ["preview-review"],
    ]
    assert projection["critical_path_workload_count"] == 2
    assert projection["maximum_ready_width"] == 1
    assert projection["effective_parallel_limit"] == 1
    assert len(projection["decision_sha256"]) == 64
    assert [row["workload_id"] for row in projection["resource_requests"]] == [
        "preview-review",
        "preview-work",
    ]
    routing_by_workload = {
        row["workload_id"]: row["routing"] for row in projection["resource_requests"]
    }
    assert routing_by_workload["preview-work"]["role_id"] == (
        "worker.repository-analysis"
    )
    assert routing_by_workload["preview-work"]["selected_skill_ids"] == [
        "repository.inspect"
    ]
    assert routing_by_workload["preview-work"]["provider_id"] == "worker.test"
    assert routing_by_workload["preview-review"]["provider_id"] == "reviewer.test"
    encoded = json.dumps(projection, sort_keys=True)
    assert "endpoint_origin" not in encoded
    assert "Private preview worker prompt" not in encoded
    assert "Private preview reviewer prompt" not in encoded
    assert "prompt_sha256" in encoded
    after = broker.snapshot()
    assert after["revision"] == before["revision"]
    assert after["active_count"] == before["active_count"] == 0
    assert fabric._operation_authority("preview-preview-one").snapshot() is None

    missing_review = registry.invoke(
        "orchestrators.plan",
        context,
        {
            "action": "allocation_preview",
            "preview_id": "preview-invalid",
            "owner_capsule_id": "rocko",
            "workloads": (
                workloads[0],
                {
                    **workloads[1],
                    "depends_on": [],
                },
            ),
            "max_workers": 4,
        },
    )
    assert missing_review.status == 400
    assert missing_review.error_code == "orchestrators.plan.invalid_request"


def test_donor_source_verification_is_deferred_until_explicitly_requested(
    tmp_path: Path,
    monkeypatch,
):
    import agent_rocko.orchestrator_fabric as fabric_module

    behavior_class = fabric_module.HarnessBehaviorLibrary
    behavior_disposition_class = fabric_module.HarnessBehaviorDispositionLedger
    required_tool_class = fabric_module.HarnessRequiredToolSourceLibrary
    required_tool_disposition_class = fabric_module.HarnessRequiredToolDispositionLedger
    tool_class = fabric_module.HarnessToolSourceLibrary
    source_class = fabric_module.DonorSourceArchive
    disposition_class = fabric_module.DonorFeatureDispositionLedger
    calls: list[str] = []

    def behavior(root):
        calls.append("behavior")
        return behavior_class(root)

    def tools(root):
        calls.append("tools")
        return tool_class(root)

    def required_tools(root):
        calls.append("required-tools")
        return required_tool_class(root)

    def sources(root):
        calls.append("sources")
        return source_class(root)

    def required_tool_dispositions(root, *, repository_root):
        calls.append("required-tool-dispositions")
        return required_tool_disposition_class(
            root,
            repository_root=repository_root,
        )

    def behavior_dispositions(
        root,
        *,
        tool_library,
        behavior_library,
        required_tool_library,
    ):
        calls.append("behavior-dispositions")
        return behavior_disposition_class(
            root,
            tool_library=tool_library,
            behavior_library=behavior_library,
            required_tool_library=required_tool_library,
        )

    def dispositions(archive):
        calls.append("dispositions")
        return disposition_class(archive)

    monkeypatch.setattr(fabric_module, "HarnessBehaviorLibrary", behavior)
    monkeypatch.setattr(
        fabric_module,
        "HarnessRequiredToolSourceLibrary",
        required_tools,
    )
    monkeypatch.setattr(
        fabric_module,
        "HarnessRequiredToolDispositionLedger",
        required_tool_dispositions,
    )
    monkeypatch.setattr(
        fabric_module,
        "HarnessBehaviorDispositionLedger",
        behavior_dispositions,
    )
    monkeypatch.setattr(fabric_module, "HarnessToolSourceLibrary", tools)
    monkeypatch.setattr(fabric_module, "DonorSourceArchive", sources)
    monkeypatch.setattr(
        fabric_module,
        "DonorFeatureDispositionLedger",
        dispositions,
    )
    fabric = _fabric(tmp_path)
    assert calls == []

    model = fabric.self_model()
    assert calls == []
    assert model["durable_state"]["donor_source_verification"]["status"] == "not_checked"
    assert model["durable_state"]["donor_harness_preservation"]["behavior_library"] is None
    fabric.self_model(verify_donor_sources=True)
    assert calls == [
        "behavior",
        "tools",
        "required-tools",
        "behavior-dispositions",
        "required-tool-dispositions",
        "sources",
        "dispositions",
    ]
    fabric.self_model()
    assert calls == [
        "behavior",
        "tools",
        "required-tools",
        "behavior-dispositions",
        "required-tool-dispositions",
        "sources",
        "dispositions",
    ]


def test_self_model_hides_unpublished_donor_evidence_without_waiting(tmp_path, monkeypatch):
    fabric = _fabric(tmp_path)

    def unexpected_verification():
        pytest.fail("ordinary self-model must not wait for donor verification")

    monkeypatch.setattr(fabric, "_ensure_donor_libraries", unexpected_verification)
    # Simulate another request partway through verification: neither a partial
    # result nor an interim error is published until the loader settles.
    fabric.harness_behavior_library = object()
    fabric.harness_behavior_library_error = "InterimError"
    model = fabric.self_model()
    assert model["durable_state"]["donor_source_verification"]["status"] == "not_checked"
    preservation = model["durable_state"]["donor_harness_preservation"]
    assert preservation["behavior_library"] is None
    assert preservation["behavior_library_error_type"] is None


def test_donor_verification_action_records_failure_without_claiming_success(tmp_path, monkeypatch):
    import agent_rocko.orchestrator_fabric as module
    fabric = _fabric(tmp_path)

    def corrupt_archive(_root):
        raise ValueError("fixture donor integrity failure")

    monkeypatch.setattr(module, "DonorSourceArchive", corrupt_archive)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext(
        "donor-verification-failed", ApplicationPrincipal.internal("operator", ("implementation:read",)),
    )
    result = registry.invoke("implementation.read", context, {"action": "verify_donor_sources"})
    assert result.ok
    state = result.result["durable_state"]
    assert state["donor_source_verification"]["status"] == "failed"
    assert state["creative_donor_source_preservation"]["archive"] is None
    assert state["creative_donor_source_preservation"]["archive_error_type"] == "ValueError"
    assert fabric.self_model()["durable_state"]["donor_source_verification"]["status"] == "failed"


def test_existing_master_bootstrap_reuses_one_verified_graph_snapshot(tmp_path: Path, monkeypatch):
    fabric = _fabric(tmp_path)
    original = fabric.agent_graph.snapshot
    observations = []

    def observed_snapshot():
        snapshot = original()
        observations.append(snapshot)
        return snapshot

    monkeypatch.setattr(fabric.agent_graph, "snapshot", observed_snapshot)
    fabric._ensure_master_capsule()
    assert len(observations) == 1
    assert original() == observations[0]


def test_master_is_durable_across_runtime_build_and_instance_changes(tmp_path: Path):
    first = _fabric(tmp_path)
    snapshot = first.snapshot()
    assert snapshot["revision"] == 2
    assert snapshot["capsules"][0]["capsule_id"] == "rocko"
    assert snapshot["capsules"][0]["capsule_kind"] == "master_orchestrator"
    assert snapshot["grants"][0]["grantee_id"] == "user"

    restarted = _fabric(tmp_path, build_id="build-two")
    assert restarted.snapshot() == snapshot
    assert restarted.self_model()["identity"] == {
        "service_id": "agent_rocko",
        "build_id": "build-two",
        "instance_id": "instance-build-two",
        "graph_id": "agent-rocko",
        "master_capsule_id": "rocko",
    }


def test_restart_reconciliation_terminalizes_unbound_expired_h2_lease(tmp_path: Path):
    state = tmp_path / "state"
    broker = GlobalResourceBroker(
        state / "resources.sqlite3",
        ResourceBudget(
            ResourceVector(1_000, 1_000_000_000, 16, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=broker,
        harness=None,
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    submitted_at_ns = time.time_ns()
    admission = broker.admit(
        GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            "reconcile-expired-request",
            "reconcile-expired-operation",
            "reconcile-expired-workload",
            "model",
            "rocko",
            AdmissionClass("batch"),
            ResourceVector(1, 1, 1, 0, 0, {}),
            submitted_at_ns,
            1,
            1,
            False,
        ),
        now_ns=submitted_at_ns,
    )
    assert admission.admitted is True
    report = fabric.reconcile(reason="test_restart")
    assert report["expired_lease_count_recovered"] == 1
    assert report["active_lease_count"] == 0
    assert report["consistent"] is True


def test_sub_orchestrator_authority_is_narrowed_and_persistent(tmp_path: Path):
    fabric = _fabric(tmp_path)
    created = fabric.create_capsule(
        capsule_id="creative-director",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="user",
        name="Creative Director",
        objective="Coordinate bounded creative work.",
        isolation_level="logical",
        project_ids=("project-one",),
        capability_ids=("omni.generate", "tts.synthesize"),
        can_create_children=True,
        max_descendant_depth=8,
        command_id="create-creative-director",
    )
    assert created["capsule"]["parent_capsule_id"] == "rocko"
    assert created["capsule"]["max_descendant_depth"] == 8
    assert created["mailbox"]["revision"] == 0
    assert fabric.capsule_permission_allowed(
        principal_id="first-party-ui:browser-session",
        capsule_id="rocko",
        permission="read_content",
    )
    assert not fabric.capsule_permission_allowed(
        principal_id="first-party-ui:browser-session",
        capsule_id="creative-director",
        permission="read_content",
    )
    assert not fabric.capsule_permission_allowed(
        principal_id="creative-director",
        capsule_id="creative-director",
        permission="read_content",
    )
    assert fabric.capsule_permission_allowed(
        principal_id="capsule/creative-director",
        capsule_id="creative-director",
        permission="read_content",
    )
    with pytest.raises(PermissionError):
        fabric.require_capsule_permission(
            principal_id="first-party-ui:browser-session",
            capsule_id="creative-director",
            permission="publish_content",
        )
    fabric.grant_visibility(
        grant_id="creative-director-user-chat",
        subject_capsule_id="creative-director",
        grantee_kind="user",
        grantee_id="user",
        scope_kind="capsule",
        scope_id="creative-director",
        permissions=("read_content", "publish_content"),
        expires_at_ns=None,
        command_id="grant-creative-director-user-chat",
    )
    assert fabric.capsule_permission_allowed(
        principal_id="first-party-ui:browser-session",
        capsule_id="creative-director",
        permission="read_content",
    )
    assert fabric.transcript(capsule_id="creative-director")["turns"] == []

    restarted = _fabric(tmp_path, build_id="build-two")
    assert restarted.capsule("creative-director") == created


def test_master_team_goal_and_schedule_dispatch_survive_restart(tmp_path: Path):
    fabric = _fabric(tmp_path)
    fabric.create_capsule(
        capsule_id="operations-director",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="user",
        name="Operations Director",
        objective="Coordinate durable scheduled operations.",
        isolation_level="logical",
        project_ids=("project-one",),
        capability_ids=("orchestrators.manage",),
        can_create_children=False,
        max_descendant_depth=0,
        command_id="create-operations-director",
    )
    team = fabric.create_team(
        team_id="team-operations",
        name="Operations",
        coordinator_capsule_id="rocko",
        member_capsule_ids=("rocko", "operations-director"),
        project_ids=("project-one",),
        command_id="create-team-operations",
    )
    assert team["member_capsule_ids"] == ["operations-director", "rocko"]
    now_ns = time.time_ns()
    goal = fabric.create_goal(
        goal_id="goal-durable-check",
        owner_capsule_id="operations-director",
        parent_goal_id=None,
        objective="Perform the scheduled durable check.",
        acceptance_check_ids=("check-receipt",),
        deadline_at_ns=now_ns + 60_000_000_000,
        command_id="create-goal-durable-check",
    )
    assert goal["state"] == "planned"
    active = fabric.transition_goal(
        goal_id="goal-durable-check",
        state="active",
        command_id="activate-goal-durable-check",
    )
    assert active["state"] == "active"
    schedule = fabric.create_schedule(
        schedule_id="schedule-durable-check",
        owner_capsule_id="operations-director",
        goal_id="goal-durable-check",
        schedule_kind="once",
        interval_ns=None,
        next_due_at_ns=now_ns,
        enabled=True,
        command_id="create-schedule-durable-check",
    )
    assert schedule["enabled"] is True
    dispatched = fabric.dispatch_due_schedules(
        observed_at_ns=now_ns + 1,
        max_dispatches=4,
    )
    assert [item["status"] for item in dispatched["receipts"]] == ["succeeded"]
    snapshot = fabric.snapshot()
    assert snapshot["schedules"][0]["enabled"] is False
    mailbox = fabric.capsule("operations-director")["mailbox"]
    assert mailbox["messages"][0]["payload"]["goal_id"] == "goal-durable-check"
    assert _fabric(tmp_path, build_id="build-two").snapshot() == snapshot


def test_non_master_empty_authority_is_not_an_unbounded_child_wildcard(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    fabric.create_capsule(
        capsule_id="narrow-parent",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="Narrow Parent",
        objective="Narrowed ancestor.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=("orchestrators.manage",),
        can_create_children=True,
        max_descendant_depth=3,
        command_id="create-narrow-parent",
    )
    fabric.create_capsule(
        capsule_id="bounded-director",
        parent_capsule_id="narrow-parent",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="Bounded Director",
        objective="Coordinate without ambient authority.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=True,
        max_descendant_depth=2,
        command_id="create-bounded-director",
    )
    with pytest.raises(PermissionError, match="project authority exceeds"):
        fabric.create_capsule(
            capsule_id="project-escalation",
            parent_capsule_id="bounded-director",
            capsule_kind="worker",
            origin="delegated",
            name="Project Escalation",
            objective="Must be rejected.",
            isolation_level="logical",
            project_ids=("ungranted-project",),
            capability_ids=(),
            can_create_children=False,
            max_descendant_depth=0,
            command_id="create-project-escalation",
        )
    with pytest.raises(PermissionError, match="capability authority exceeds"):
        fabric.create_capsule(
            capsule_id="capability-escalation",
            parent_capsule_id="bounded-director",
            capsule_kind="worker",
            origin="delegated",
            name="Capability Escalation",
            objective="Must be rejected.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=("system.health",),
            can_create_children=False,
            max_descendant_depth=0,
            command_id="create-capability-escalation",
        )


def test_capsule_management_is_bound_to_caller_subtree(tmp_path: Path):
    fabric = _fabric(tmp_path)
    for capsule_id in ("branch-a", "branch-b"):
        fabric.create_capsule(
            capsule_id=capsule_id,
            parent_capsule_id="rocko",
            capsule_kind="sub_orchestrator",
            origin="delegated",
            name=capsule_id,
            objective="Manage only this branch.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=("orchestrators.manage",),
            can_create_children=True,
            max_descendant_depth=2,
            command_id=f"create-{capsule_id}",
        )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "branch-management",
        ApplicationPrincipal.internal("capsule/branch-a", ("orchestrators:manage",)),
    )

    def create_payload(capsule_id: str, parent_capsule_id: str):
        return {
            "action": "create",
            "capsule_id": capsule_id,
            "parent_capsule_id": parent_capsule_id,
            "capsule_kind": "worker",
            "origin": "delegated",
            "name": capsule_id,
            "objective": "Bounded branch work.",
            "isolation_level": "logical",
            "project_ids": [],
            "capability_ids": [],
            "can_create_children": False,
            "max_descendant_depth": 0,
            "command_id": f"create-{capsule_id}",
        }

    denied = registry.invoke(
        "orchestrators.manage",
        context,
        create_payload("cross-branch-worker", "branch-b"),
    )
    assert denied.status == 403
    assert denied.error_code == "orchestrators.manage.permission_denied"
    allowed = registry.invoke(
        "orchestrators.manage",
        context,
        create_payload("branch-a-worker", "branch-a"),
    )
    assert allowed.status == 200
    assert allowed.result["capsule"]["parent_capsule_id"] == "branch-a"


def test_services_expose_graph_awareness_history_and_fail_closed_chat(tmp_path: Path):
    fabric = _fabric(tmp_path)
    # This integration test indexes the entire checkout, including on slower Windows volumes.
    from dataclasses import replace
    fabric.implementation_graph.policy = replace(fabric.implementation_graph.policy, max_refresh_seconds=300)
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    reconciliation = fabric.reconcile_capabilities(registry)
    assert reconciliation["catalog_capability_count"] == 74
    assert reconciliation["verification"]["capabilities"] == 74

    principal = ApplicationPrincipal.internal(
        "user",
        (
            "history:read",
            "implementation:read",
            "orchestrators:chat",
            "orchestrators:manage",
            "orchestrators:read",
            "self-build:manage",
        ),
    )
    context = ApplicationServiceContext("request-one", principal)
    graph = registry.invoke("orchestrators.read", context, {"action": "snapshot"})
    assert graph.status == 200
    assert graph.result["capsules"][0]["capsule_id"] == "rocko"

    self_model = registry.invoke(
        "implementation.read", context, {"action": "self_model"}
    )
    assert self_model.status == 200
    assert self_model.result["runtime"]["model_harness_enabled"] is False
    assert self_model.result["durable_state"]["capsule_count"] == 1
    services = self_model.result["durable_state"]["application_services"]
    assert services["all_capabilities_have_one_domain"] is True
    assert services["unified_domain_count"] == 6
    domains = {item["domain_id"]: item for item in services["domains"]}
    assert any("storage.manage" in domain["capability_ids"] for domain in domains.values())
    assert any("apps.read" in domain["capability_ids"] for domain in domains.values())
    assert sum(item["capability_count"] for item in domains.values()) == 74
    assert domains["agent_harness"]["capability_ids"] == (
        "harness.chat",
        "harness.operations",
        "history.read",
        "implementation.read",
        "models.catalog",
        "models.fleet",
        "models.hub.manage",
        "models.hub.read",
        "models.inference",
        "models.manage",
        "orchestrators.chat",
        "orchestrators.manage",
        "orchestrators.plan",
        "orchestrators.read",
        "self_build.application_update",
        "self_build.manage",
        "skills.routes.manage",
        "skills.routes.read",
    )
    assert domains["speech"]["capability_ids"] == (
        "tts.manage",
        "tts.synthesize",
        "tts.transcribe",
    )
    assert domains["omni_studio"]["capability_ids"] == (
        "omni.generate",
        "omni.manage",
    )
    assert domains["comfyui"]["capability_ids"] == (
        "comfy.bridge",
        "comfy.manage",
        "comfy.workflows",
    )
    assert domains["video_maker_editor"]["capability_ids"] == (
        "vme.audio",
        "vme.beats",
        "vme.media_upload",
        "vme.production",
        "vme.projects",
        "vme.render",
        "vme.speech",
        "vme.timeline",
        "vme.transcription",
    )
    assert self_model.result["durable_state"]["harness_routing"] is None

    chat = registry.invoke(
        "orchestrators.chat",
        context,
        {"capsule_id": "rocko", "request_id": "chat-one", "prompt": "Hello"},
    )
    assert chat.status == 503
    assert chat.error_code == "capability.unavailable"

    assessment = registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "assess",
            "assessment_id": "assessment-one",
            "capability_id": "orchestrators.read",
            "requirement_ids": ["requirement.durable-graph"],
            "evidence_sha256": [],
        },
    )
    assert assessment.status == 200
    assert assessment.result["gap_present"] is False

    management = registry.invoke(
        "orchestrators.manage", context, {"action": "capabilities"}
    )
    assert "create" in management.result["actions"]
    history_capabilities = registry.invoke(
        "history.read", context, {"action": "capabilities"}
    )
    assert history_capabilities.status == 200
    assert "verify" in history_capabilities.result["actions"]
    history_refresh = registry.invoke("history.read", context, {"action": "refresh"})
    assert history_refresh.status == 200
    assert history_refresh.result["verification"]["ok"] is True
    history_status = registry.invoke("history.read", context, {"action": "status"})
    assert history_status.status == 200
    assert history_status.result == {**history_refresh.result["verification"],
                                     "installation_birth": fabric.installation_birth()}
    history_verify = registry.invoke("history.read", context, {"action": "verify"})
    assert history_verify.status == 200
    assert history_verify.result == history_refresh.result["verification"]
    created = registry.invoke(
        "orchestrators.manage",
        context,
        {
            "action": "create",
            "capsule_id": "remote-child",
            "parent_capsule_id": "rocko",
            "capsule_kind": "sub_orchestrator",
            "origin": "user",
            "name": "Remote Child",
            "objective": "Prove the authenticated remote management surface.",
            "isolation_level": "logical",
            "project_ids": [],
            "capability_ids": ["orchestrators.read"],
            "can_create_children": False,
            "max_descendant_depth": 0,
            "command_id": "create-remote-child",
        },
    )
    assert created.status == 200
    message = registry.invoke(
        "orchestrators.manage",
        context,
        {
            "action": "message",
            "message_id": "remote-assignment",
            "sender_capsule_id": "user",
            "recipient_capsule_id": "remote-child",
            "message_type": "assignment",
            "visibility": "private",
            "payload": {"objective": "Return durable evidence."},
            "deadline_at_ns": None,
            "command_id": "enqueue-remote-assignment",
        },
    )
    assert message.status == 200
    child = registry.invoke(
        "orchestrators.read",
        ApplicationServiceContext("request-child", ApplicationPrincipal.internal(
            "capsule/remote-child", ("orchestrators:read",))),
        {"action": "capsule", "capsule_id": "remote-child"},
    )
    assert child.result["mailbox"]["messages"][0]["message_id"] == ("remote-assignment")


def test_orchestrator_inbox_is_authorized_bounded_and_cursor_paginated(
    tmp_path: Path,
):
    fabric = _fabric(tmp_path)
    for index in range(1, 6):
        fabric.enqueue_message(
            message_id=f"inbox-message-{index}",
            sender_capsule_id="user",
            recipient_capsule_id="rocko",
            message_type="status",
            visibility="summary",
            payload={"index": index},
            deadline_at_ns=None,
            command_id=f"enqueue-inbox-message-{index}",
        )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    before = fabric.capsule("rocko")["mailbox"]

    missing_scope = registry.invoke(
        "orchestrators.read",
        ApplicationServiceContext(
            "inbox-missing-scope",
            ApplicationPrincipal.internal("user", ()),
        ),
        {"action": "inbox", "capsule_id": "rocko"},
    )
    assert missing_scope.status == 403
    denied_content = registry.invoke(
        "orchestrators.read",
        ApplicationServiceContext(
            "inbox-denied-content",
            ApplicationPrincipal.internal("operator-one", ("orchestrators:read",)),
        ),
        {"action": "inbox", "capsule_id": "rocko"},
    )
    assert denied_content.status == 403
    context = ApplicationServiceContext(
        "inbox-authorized",
        ApplicationPrincipal.internal("user", ("orchestrators:read",)),
    )
    latest_response = registry.invoke(
        "orchestrators.read",
        context,
        {"action": "inbox", "capsule_id": "rocko", "limit": 2},
    )
    assert latest_response.ok
    latest = latest_response.as_dict()["result"]
    assert [item["message_id"] for item in latest["messages"]] == [
        "inbox-message-4",
        "inbox-message-5",
    ]
    assert latest["mailbox_revision"] == before["revision"]
    assert latest["next_sequence"] == before["next_sequence"]
    assert latest["page"] == {
        "before_sequence": None,
        "next_before_sequence": latest["messages"][0]["sequence"],
        "has_older": True,
        "requested_limit": 2,
    }
    older_response = registry.invoke(
        "orchestrators.read",
        context,
        {
            "action": "inbox",
            "capsule_id": "rocko",
            "limit": 2,
            "before_sequence": latest["page"]["next_before_sequence"],
        },
    )
    assert older_response.ok
    older = older_response.as_dict()["result"]
    assert [item["message_id"] for item in older["messages"]] == [
        "inbox-message-2",
        "inbox-message-3",
    ]
    oldest = registry.invoke(
        "orchestrators.read",
        context,
        {
            "action": "inbox",
            "capsule_id": "rocko",
            "limit": 2,
            "before_sequence": older["page"]["next_before_sequence"],
        },
    ).as_dict()["result"]
    assert [item["message_id"] for item in oldest["messages"]] == ["inbox-message-1"]
    assert oldest["page"]["has_older"] is False
    assert oldest["page"]["next_before_sequence"] is None
    assert fabric.capsule("rocko")["mailbox"] == before

    unsupported = registry.invoke(
        "orchestrators.read",
        context,
        {"action": "inbox", "capsule_id": "rocko", "after_sequence": 0},
    )
    assert unsupported.status == 400
    assert unsupported.error_code == "orchestrators.invalid_request"
    for invalid_payload in (
        {"action": "inbox", "capsule_id": "rocko", "limit": 0},
        {"action": "inbox", "capsule_id": "rocko", "limit": 101},
        {"action": "inbox", "capsule_id": "rocko", "before_sequence": 0},
    ):
        assert (
            registry.invoke("orchestrators.read", context, invalid_payload).status
            == 400
        )

    schema = json.loads(
        (ROOT / "contracts/product/orchestrator-inbox-page.schema.json").read_text(
            encoding="utf-8"
        )
    )
    message_schema = json.loads(
        (ROOT / "contracts/spine/agent-mailbox-message.schema.json").read_text(
            encoding="utf-8"
        )
    )
    schema_registry = Registry().with_resource(
        "https://agent-rocko.local/contracts/spine/agent-mailbox-message.schema.json",
        Resource.from_contents(message_schema, default_specification=DRAFT202012),
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, registry=schema_registry)
    validator.validate(latest)
    assert not validator.is_valid({**latest, "approval_status": "approved"})
    assert not validator.is_valid(
        {**latest, "page": {**latest["page"], "after_sequence": 0}}
    )


def test_master_chat_receives_capsule_authority_and_replays_after_restart(
    tmp_path: Path,
):
    state = tmp_path / "state"
    store = HarnessEventStore(state / "harness" / "events.sqlite3")
    worker = _Executor("worker.test", "worker-model", "Rocko reply", 18001)
    runtime = ModelHarnessRuntime(
        store,
        worker,
        reviewer=_Executor("reviewer.test", "reviewer-model", "review reply", 18002),
        artifact_root=state / "harness" / "artifacts",
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=None,
        harness=HarnessBootstrap(runtime, ROOT),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    outcome = fabric.chat(
        capsule_id="rocko",
        request_id="master-chat-one",
        prompt="State your current durable role.",
    )
    assert outcome["result"]["content"] == "Rocko reply"
    assert any(
        '"capsule_id":"rocko"' in message.content
        and '"capsule_kind":"master_orchestrator"' in message.content
        for message in worker.requests[0].messages
        if message.role == "system"
    )
    mailbox = fabric.capsule("rocko")["mailbox"]
    assert mailbox["messages"][0]["state"] == "acknowledged"
    transcript = fabric.transcript(capsule_id="rocko", limit=50)
    transcript_schema = json.loads(
        (ROOT / "contracts/product/orchestrator-chat-transcript.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(transcript_schema)
    Draft202012Validator(transcript_schema).validate(transcript)
    assert transcript["schema_version"] == 1
    assert transcript["capsule_id"] == "rocko"
    assert transcript["session_id"] == outcome["session_id"]
    assert transcript["stream_sequence"] >= 1
    assert transcript["stream_head_sha256"] is not None
    assert transcript["has_older"] is False
    assert transcript["has_newer"] is False
    assert transcript["turns"] == [
        {
            "request_id": "master-chat-one",
            "first_sequence": transcript["turns"][0]["first_sequence"],
            "last_sequence": transcript["turns"][0]["last_sequence"],
            "submitted_at_ns": transcript["turns"][0]["submitted_at_ns"],
            "status": "completed",
            "user": {
                "sequence": transcript["turns"][0]["user"]["sequence"],
                "occurred_at_ns": transcript["turns"][0]["user"]["occurred_at_ns"],
                "content": "State your current durable role.",
            },
            "assistant": {
                "sequence": transcript["turns"][0]["assistant"]["sequence"],
                "occurred_at_ns": transcript["turns"][0]["assistant"]["occurred_at_ns"],
                "content": "Rocko reply",
            },
            "result": {
                "observed_model": "worker-model",
                "finish_reason": "stop",
                "usage": None,
                "latency_ms": 1.0,
                "time_to_first_token_ms": None,
                "response_sha256": hashlib.sha256(b"Rocko reply").hexdigest(),
                "provider_id": "worker.test",
                "reasoning_effort": None,
                "reasoning_source": "default",
            },
            "pause": None,
            "failure": None,
        }
    ]

    services = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    denied = services.invoke(
        "orchestrators.read",
        ApplicationServiceContext(
            "transcript-denied",
            ApplicationPrincipal.internal("operator-one", ("orchestrators:read",)),
        ),
        {"action": "transcript", "capsule_id": "rocko", "limit": 50},
    )
    assert denied.status == 403
    allowed = services.invoke(
        "orchestrators.read",
        ApplicationServiceContext(
            "transcript-user",
            ApplicationPrincipal.internal("user", ("orchestrators:read",)),
        ),
        {"action": "transcript", "capsule_id": "rocko", "limit": 50},
    )
    assert allowed.ok
    assert allowed.as_dict()["result"] == transcript

    for request_id, prompt in (
        ("master-chat-two", "Give the second bounded answer."),
        ("master-chat-three", "Give the third bounded answer."),
    ):
        fabric.chat(
            capsule_id="rocko",
            request_id=request_id,
            prompt=prompt,
        )
    tail = fabric.transcript(capsule_id="rocko", limit=2)
    assert [item["request_id"] for item in tail["turns"]] == [
        "master-chat-two",
        "master-chat-three",
    ]
    assert tail["has_older"] is True
    assert tail["older_before_sequence"] == tail["turns"][0]["first_sequence"]
    older = fabric.transcript(
        capsule_id="rocko",
        limit=2,
        before_sequence=tail["older_before_sequence"],
    )
    assert [item["request_id"] for item in older["turns"]] == ["master-chat-one"]
    assert older["has_older"] is False
    assert older["has_newer"] is True
    newer = fabric.transcript(
        capsule_id="rocko",
        limit=2,
        after_sequence=older["turns"][0]["last_sequence"],
    )
    assert [item["request_id"] for item in newer["turns"]] == [
        "master-chat-two",
        "master-chat-three",
    ]
    full_transcript = fabric.transcript(capsule_id="rocko", limit=50)

    replay_worker = _Executor("worker.test", "worker-model", "must not execute", 18001)
    restarted = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-two",
        instance_id="instance-two",
        resource_broker=None,
        harness=HarnessBootstrap(
            ModelHarnessRuntime(
                HarnessEventStore(state / "harness" / "events.sqlite3"),
                replay_worker,
                reviewer=_Executor(
                    "reviewer.test", "reviewer-model", "review reply", 18002
                ),
                artifact_root=state / "harness" / "artifacts",
            ),
            ROOT,
        ),
        operation_log=OperationDebugLog(tmp_path / "restart-logs"),
    )
    replay = restarted.chat(
        capsule_id="rocko",
        request_id="master-chat-one",
        prompt="State your current durable role.",
    )
    assert replay["replayed"] is True
    assert replay_worker.requests == []
    assert restarted.transcript(capsule_id="rocko", limit=50) == full_transcript


def test_active_chat_stop_is_signalled_and_reconciles_to_durable_cancelled_turn(
    tmp_path: Path,
):
    state = tmp_path / "state"
    worker = _BlockingExecutor()
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"),
        worker,
        reviewer=_Executor("reviewer.test", "reviewer-model", "review reply", 18002),
        artifact_root=state / "harness" / "artifacts",
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=None,
        harness=HarnessBootstrap(runtime, ROOT),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    failures: list[BaseException] = []

    def execute_chat() -> None:
        try:
            fabric.chat(
                capsule_id="rocko",
                request_id="chat-stop-one",
                prompt="Stop this exact turn.",
            )
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=execute_chat, daemon=True)
    thread.start()
    assert worker.started.wait(timeout=5)
    requested = fabric.cancel_chat(
        capsule_id="rocko",
        request_id="chat-stop-one",
    )
    assert requested == {
        "capsule_id": "rocko",
        "session_id": fabric.capsule("rocko")["capsule"]["session"]["session_id"],
        "request_id": "chat-stop-one",
        "status": "cancel_requested",
        "accepted": True,
    }
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert len(failures) == 1
    assert isinstance(failures[0], ModelExecutionCancelled)
    transcript = fabric.transcript(capsule_id="rocko")
    assert transcript["turns"][0]["status"] == "cancelled"
    assert transcript["turns"][0]["assistant"] is None
    assert fabric.capsule("rocko")["mailbox"]["messages"][0]["state"] == ("cancelled")
    assert fabric.cancel_chat(
        capsule_id="rocko",
        request_id="chat-stop-one",
    ) == {
        "capsule_id": "rocko",
        "session_id": transcript["session_id"],
        "request_id": "chat-stop-one",
        "status": "cancelled",
        "accepted": False,
    }


def test_explicit_chat_cancellation_streams_stopped_without_transport_abort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fabric, _broker, _calls = _mediated_chat_fabric(
        tmp_path,
        _ToolExecutor(()),
        refresh_source=False,
    )

    def cancelled_chat(**_kwargs):
        raise ModelExecutionCancelled()

    monkeypatch.setattr(fabric, "chat", cancelled_chat)
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "explicit-stop-stream",
        ApplicationPrincipal.internal("user", ("orchestrators:chat",)),
    )
    events = []
    result = registry.stream(
        "orchestrators.chat",
        context,
        {
            "action": "send",
            "capsule_id": "rocko",
            "request_id": "explicit-stop-stream",
            "prompt": "Stop this request",
            "stream": True,
        },
        lambda event: events.append(event) or True,
    )
    assert not result.ok
    assert context.cancel_event is None
    assert events[-1].data["activity"]["status"] == "cancelled"
    assert events[-1].data["activity"]["label"] == "Request stopped"


@pytest.mark.parametrize("status,hint", [(401, "API key"), (402, "credits"), (403, "access"), (429, "limiting requests"), (503, "provider and connection")])
def test_chat_provider_refusal_stream_has_safe_actionable_account_feedback(tmp_path, monkeypatch, status, hint):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()), refresh_source=False)
    def rejected_chat(**_kwargs):
        raise ModelProviderError("upstream_status", "sensitive upstream body must not be shown", status_code=status)
    monkeypatch.setattr(fabric, "chat", rejected_chat)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext("provider-refusal", ApplicationPrincipal.internal("user", ("orchestrators:chat",)))
    events = []
    result = registry.stream("orchestrators.chat", context, {"action": "send", "capsule_id": "rocko", "request_id": "provider-refusal", "prompt": "Hello", "stream": True}, lambda event: events.append(event) or True)
    assert not result.ok
    activity = events[-1].data["activity"]
    assert activity["status"] == "failed"
    assert activity["label"] == ("Provider rate limit" if status == 429 else "Connection rejected")
    assert f"HTTP {status}" in activity["detail"] and hint in activity["detail"]
    assert "sensitive upstream" not in activity["detail"]


def test_chat_stop_is_registered_before_durable_mailbox_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state = tmp_path / "state"
    worker = _Executor("worker.test", "worker-model", "must not execute", 18001)
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=None,
        harness=HarnessBootstrap(
            ModelHarnessRuntime(
                HarnessEventStore(state / "harness" / "events.sqlite3"),
                worker,
                reviewer=_Executor(
                    "reviewer.test", "reviewer-model", "review reply", 18002
                ),
                artifact_root=state / "harness" / "artifacts",
            ),
            ROOT,
        ),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    entered = threading.Event()
    release = threading.Event()
    original_enqueue = fabric.agent_graph.enqueue_message

    def blocked_enqueue(**kwargs):
        entered.set()
        if not release.wait(timeout=5):
            raise AssertionError("mailbox setup did not resume")
        return original_enqueue(**kwargs)

    monkeypatch.setattr(fabric.agent_graph, "enqueue_message", blocked_enqueue)
    failures: list[BaseException] = []

    def execute_chat() -> None:
        try:
            fabric.chat(
                capsule_id="rocko",
                request_id="chat-stop-before-mailbox",
                prompt="Cancel before provider execution.",
            )
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=execute_chat, daemon=True)
    thread.start()
    assert entered.wait(timeout=5)
    requested = fabric.cancel_chat(
        capsule_id="rocko",
        request_id="chat-stop-before-mailbox",
    )
    assert requested["status"] == "cancel_requested"
    assert requested["accepted"] is True
    release.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert len(failures) == 1
    assert isinstance(failures[0], ModelExecutionCancelled)
    assert worker.requests == []
    assert fabric.transcript(capsule_id="rocko")["turns"][0]["status"] == ("cancelled")
    assert fabric.capsule("rocko")["mailbox"]["messages"][0]["state"] == ("cancelled")


def test_cancel_during_memory_recall_is_durable_and_never_calls_provider(tmp_path, monkeypatch):
    worker = _ToolExecutor(())
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)

    def interrupted_recall(**_kwargs):
        raise ModelExecutionCancelled()

    monkeypatch.setattr(fabric.memory, "recall", interrupted_recall)
    with pytest.raises(ModelExecutionCancelled):
        fabric.chat(capsule_id="rocko", request_id="recall-stop", prompt="Keep this cancelled request.")
    turns = fabric.transcript(capsule_id="rocko")["turns"]
    assert len(turns) == 1 and turns[0]["status"] == "cancelled"
    assert fabric.capsule("rocko")["mailbox"]["messages"][0]["state"] == "cancelled"
    with pytest.raises(RuntimeError, match="terminal failure"):
        fabric.chat(capsule_id="rocko", request_id="recall-stop", prompt="Keep this cancelled request.")
    assert fabric.transcript(capsule_id="rocko")["turns"] == turns
    assert worker.requests == [] and broker.snapshot()["active_count"] == 0


def test_long_chat_terminal_mailbox_transition_uses_current_graph_revision(
    tmp_path: Path,
):
    state = tmp_path / "state"
    worker = _ReleasableExecutor()
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=None,
        harness=HarnessBootstrap(
            ModelHarnessRuntime(
                HarnessEventStore(state / "harness" / "events.sqlite3"),
                worker,
                reviewer=_Executor(
                    "reviewer.test", "reviewer-model", "review reply", 18002
                ),
                artifact_root=state / "harness" / "artifacts",
            ),
            ROOT,
        ),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    outcomes: list[dict[str, object]] = []
    failures: list[BaseException] = []

    def execute_chat() -> None:
        try:
            outcomes.append(
                fabric.chat(
                    capsule_id="rocko",
                    request_id="chat-current-mailbox-revision",
                    prompt="Complete after an unrelated graph mutation.",
                )
            )
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=execute_chat, daemon=True)
    thread.start()
    assert worker.started.wait(timeout=5)
    fabric.create_capsule(
        capsule_id="concurrent-director",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="user",
        name="Concurrent Director",
        objective="Mutate the durable graph while chat is executing.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=False,
        max_descendant_depth=0,
        command_id="create-concurrent-director",
    )
    worker.release.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert failures == []
    assert outcomes[0]["status"] == "completed"
    assert fabric.capsule("rocko")["mailbox"]["messages"][0]["state"] == (
        "acknowledged"
    )


def test_master_chat_invokes_unified_read_only_service_without_http(tmp_path: Path):
    worker = _ToolExecutor(
        (
            (
                "Inspecting current health.",
                (
                    ModelToolCall(
                        "call-health",
                        "application_system_health",
                        {"payload": {"detail": "summary"}},
                    ),
                ),
            ),
            ("The unified service reports healthy.", ()),
            ("The unified service reports healthy.", ()),  # Source313a: a look-only turn is told once, so the answer is sent again.
        )
    )
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    outcome = fabric.chat(
        capsule_id="rocko",
        request_id="master-tools-read",
        prompt="Inspect unified system health.",
    )
    assert outcome["status"] == "completed"
    assert outcome["result"]["content"].startswith("The unified service reports healthy.\n\nHost record for this turn:")
    assert calls == [
        {
            "principal_id": "capsule/rocko",
            "payload": {"detail": "summary"},
        }
    ]
    assert len(worker.requests) == 3
    assert any(
        item.name == "application_system_health" for item in worker.requests[0].tools
    )
    assert broker.snapshot()["active_count"] == 0
    assert fabric.capsule("rocko")["mailbox"]["messages"][0]["state"] == (
        "acknowledged"
    )


def test_authenticated_orchestrator_service_pauses_exact_effect_then_resumes(
    tmp_path: Path,
):
    worker = _ToolExecutor(
        (
            (
                "The requested effect needs approval.",
                (
                    ModelToolCall(
                        "call-write",
                        "application_fixture_write",
                        {"payload": {"value": 7}},
                    ),
                ),
            ),
            ("The approved effect completed.", ()),
        )
    )
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    service_registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "remote-chat-control",
        ApplicationPrincipal.internal("user", ("orchestrators:chat",)),
    )
    mismatched_invoke = service_registry.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "send",
            "capsule_id": "rocko",
            "request_id": "master-tools-wrong-invoke-transport",
            "prompt": "This request must not execute.",
            "stream": True,
        },
    )
    assert mismatched_invoke.status == 400
    mismatched_stream = service_registry.stream(
        "orchestrators.chat",
        context,
        {
            "action": "send",
            "capsule_id": "rocko",
            "request_id": "master-tools-wrong-stream-transport",
            "prompt": "This stream must not execute.",
            "stream": False,
        },
        lambda _event: True,
    )
    assert mismatched_stream.status == 400
    assert worker.requests == []
    oversized = service_registry.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "send",
            "capsule_id": "rocko",
            "request_id": "master-tools-oversized",
            "prompt": "x" * (48 * 1024 + 1),
            "stream": False,
        },
    )
    assert oversized.status == 400
    assert worker.requests == []
    waiting_result = service_registry.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "send",
            "capsule_id": "rocko",
            "request_id": "master-tools-write",
            "prompt": "Apply the exact fixture effect.",
            "stream": False,
        },
    )
    assert waiting_result.ok
    waiting = waiting_result.result
    assert waiting["status"] == "waiting_approval"
    pending = waiting["pause"]["details"]["tool"]["pending"]
    assert pending["invocation"]["tool_id"] == "application.fixture.write"
    assert calls == []
    assert broker.snapshot()["active_count"] == 1
    inspected = service_registry.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "pending",
            "capsule_id": "rocko",
            "request_id": "master-tools-write",
        },
    )
    assert (
        inspected.result["pending"][0]["invocation_sha256"]
        == (pending["invocation_sha256"])
    )
    approved = service_registry.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "approve",
            "capsule_id": "rocko",
            "request_id": "master-tools-write",
            "invocation_id": pending["invocation"]["invocation_id"],
            "expected_invocation_sha256": pending["invocation_sha256"],
            "approval_id": "approval-fixture-write",
            "expires_at_ns": time.time_ns() + 30_000_000_000,
        },
    )
    assert approved.result["resume_required"] is True
    completed_result = service_registry.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "send",
            "capsule_id": "rocko",
            "request_id": "master-tools-write",
            "prompt": "Apply the exact fixture effect.",
            "stream": False,
        },
    )
    assert completed_result.ok
    completed = completed_result.result
    assert completed["status"] == "completed"
    assert completed["result"]["content"].startswith("The approved effect completed.\n\nHost record for this turn:")
    assert calls == [{"principal_id": "capsule/rocko", "payload": {"value": 7}}]
    assert broker.snapshot()["active_count"] == 0


def test_authenticated_chat_cancel_rejects_paused_effect_and_releases_h2_lease(
    tmp_path: Path,
):
    worker = _ToolExecutor(
        (
            (
                "The requested effect needs approval.",
                (
                    ModelToolCall(
                        "call-write-cancel",
                        "application_fixture_write",
                        {"payload": {"value": 9}},
                    ),
                ),
            ),
        )
    )
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    services = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "remote-chat-cancel",
        ApplicationPrincipal.internal("user", ("orchestrators:chat",)),
    )
    waiting = services.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "send",
            "capsule_id": "rocko",
            "request_id": "master-tools-cancel",
            "prompt": "Do not apply this effect until approved.",
            "stream": False,
        },
    )
    assert waiting.ok
    assert waiting.result["status"] == "waiting_approval"
    assert broker.snapshot()["active_count"] == 1
    cancelled = services.invoke(
        "orchestrators.chat",
        context,
        {
            "action": "cancel",
            "capsule_id": "rocko",
            "request_id": "master-tools-cancel",
        },
    )
    assert cancelled.ok
    assert cancelled.as_dict()["result"] == {
        "capsule_id": "rocko",
        "session_id": fabric.capsule("rocko")["capsule"]["session"]["session_id"],
        "request_id": "master-tools-cancel",
        "status": "cancelled",
        "accepted": True,
    }
    assert broker.snapshot()["active_count"] == 0
    assert calls == []
    assert fabric.transcript(capsule_id="rocko")["turns"][0]["status"] == ("cancelled")
    assert fabric.capsule("rocko")["mailbox"]["messages"][0]["state"] == ("cancelled")


@pytest.mark.parametrize("content,expected_pages", [("short result", 8), ("\U0001f680" * 2000, 1)])
def test_operation_output_previews_bound_count_and_unicode_bytes(tmp_path, monkeypatch, content, expected_pages):
    fabric = _fabric(tmp_path)
    artifact = fabric.artifact_store.put_bytes(content.encode("utf-8"), media_type="text/plain")
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    monkeypatch.setattr(fabric, "_nested_workflows", None)
    monkeypatch.setattr("agent_rocko.operation_partial_work.partial_work_summary", lambda *_args: None)
    monkeypatch.setattr("agent_rocko.operation_edit_evidence.operation_edit_evidence", lambda *_args: None)
    snapshot = SimpleNamespace(as_dict=lambda: {"owner_capsule_id": "rocko"}, workloads=())
    monkeypatch.setattr(fabric, "_operation_authority", lambda _operation_id: SimpleNamespace(
        snapshot_with_events=lambda: (snapshot, ())))
    monkeypatch.setattr(fabric, "_outputs_from_events", lambda _events: {
        f"task-{number:02}": {"artifact": artifact.as_dict()} for number in range(12)})
    result = registry.invoke("orchestrators.read", ApplicationServiceContext(
        "bounded-result-previews", ApplicationPrincipal.internal("capsule/rocko", ("orchestrators:read",)),
    ), {"action": "operation", "operation_id": "preview-op"})
    assert result.ok
    pages = result.result["output_pages"]
    assert len(pages) == expected_pages
    assert result.result["output_pages_omitted"] == 12 - expected_pages
    assert sum(len(json.dumps(thaw_json_value(page), ensure_ascii=False).encode("utf-8")) for page in pages.values()) <= 16000


@pytest.mark.parametrize("content,initial_offset", [("A", 1), ("A\U0001f680e\u0301\nZ", 0)])
def test_output_continuation_preserves_unicode_and_ends_without_another_read(tmp_path, content, initial_offset):
    fabric = _fabric(tmp_path)
    artifact = fabric.artifact_store.put_text(content)
    outputs = {"actual-task": {"artifact": artifact.as_dict()}}
    request = {"operation_id": "actual-operation", "workload_id": "actual-task", "offset": initial_offset, "limit": 2}
    text = []
    for _ in range(len(content) + 1):
        page = fabric._operation_output_page(**request, outputs=outputs)
        assert page["artifact_store"] == "harness"
        text.append(page["content"])
        if page["complete"]:
            assert page["next_read"] is None
            break
        target = page["next_read"]
        assert target["capability_id"] == "orchestrators.read"
        assert target["request"]["action"] == "output"
        request = {k:v for k,v in target["request"].items() if k != "action"}
        assert request["offset"] == page["next_offset"]
    else:
        pytest.fail("output continuation did not terminate")
    assert "".join(text) == content[initial_offset:]


def test_mediated_chat_preserves_provider_failure_code_and_releases_resources(tmp_path):
    class UnreachableProvider(_ToolExecutor):
        def execute(self, *_args, **_kwargs):
            raise ModelProviderError("name_resolution_failed", "The provider address could not be resolved.")
    fabric, broker, _calls = _mediated_chat_fabric(
        tmp_path, UnreachableProvider(()), refresh_source=False,
    )
    with pytest.raises(ModelProviderError) as failed:
        fabric.chat(capsule_id="rocko", request_id="provider-dns-failure", prompt="Read health.")
    assert failed.value.code == "name_resolution_failed"
    assert fabric.transcript(capsule_id="rocko")["turns"][-1]["failure"]["error_code"] == "name_resolution_failed"
    assert broker.snapshot()["active_count"] == 0


def test_mediated_chat_releases_h2_lease_when_composition_setup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fabric, broker, _calls = _mediated_chat_fabric(
        tmp_path,
        _ToolExecutor((("must not complete", ()),)),
    )

    def fail_composition(*_args, **_kwargs):
        raise RuntimeError("injected composition failure")

    monkeypatch.setattr(
        "agent_rocko.orchestrator_fabric.compose_mediated_harness_operation",
        fail_composition,
    )
    with pytest.raises(RuntimeError, match="mediated chat model/tool execution failed"):
        fabric.chat(
            capsule_id="rocko",
            request_id="chat-composition-cleanup",
            prompt="Prove setup cleanup.",
        )
    assert broker.snapshot()["active_count"] == 0
    assert fabric.transcript(capsule_id="rocko")["turns"][0]["status"] == "failed"
    assert fabric.capsule("rocko")["mailbox"]["messages"][0]["state"] == ("rejected")


def test_mediated_chat_releases_h2_lease_when_terminal_graph_update_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fabric, broker, _calls = _mediated_chat_fabric(
        tmp_path,
        _ToolExecutor((("provider completed", ()),)),
    )
    original_transition = DurableOperationGraphAuthority.transition_workload

    def fail_verification(self, workload_id, state, **kwargs):
        if state == "verifying":
            raise RuntimeError("injected terminal graph failure")
        return original_transition(self, workload_id, state, **kwargs)

    monkeypatch.setattr(
        DurableOperationGraphAuthority,
        "transition_workload",
        fail_verification,
    )
    with pytest.raises(RuntimeError, match="mediated chat terminalization failed"):
        fabric.chat(
            capsule_id="rocko",
            request_id="chat-terminal-cleanup",
            prompt="Prove terminal cleanup.",
        )
    assert broker.snapshot()["active_count"] == 0
    assert fabric.transcript(capsule_id="rocko")["turns"][0]["status"] == "failed"


def test_paused_chat_cancel_stays_pending_when_operation_terminalization_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    worker = _ToolExecutor(
        (
            (
                "This effect needs approval.",
                (
                    ModelToolCall(
                        "call-write-cleanup-failure",
                        "application_fixture_write",
                        {"payload": {"value": 11}},
                    ),
                ),
            ),
        )
    )
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    waiting = fabric.chat(
        capsule_id="rocko",
        request_id="chat-cancel-cleanup-failure",
        prompt="Pause before this exact effect.",
    )
    assert waiting["status"] == "waiting_approval"
    assert broker.snapshot()["active_count"] == 1
    original_transition = DurableOperationGraphAuthority.transition_workload

    def fail_terminalization(self, workload_id, state, **kwargs):
        if state == "failed":
            raise RuntimeError("injected cancellation graph failure")
        return original_transition(self, workload_id, state, **kwargs)

    monkeypatch.setattr(
        DurableOperationGraphAuthority,
        "transition_workload",
        fail_terminalization,
    )
    with pytest.raises(ChatForegroundCleanupPending, match="Resource cleanup could not be verified"):
        fabric.cancel_chat(
            capsule_id="rocko",
            request_id="chat-cancel-cleanup-failure",
        )
    assert broker.snapshot()["active_count"] == 0
    assert calls == []
    assert fabric.transcript(capsule_id="rocko")["turns"][0]["status"] == "waiting_approval"


def test_paused_chat_cancel_releases_lease_when_composition_rebuild_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    worker = _ToolExecutor(
        (
            (
                "This effect needs approval.",
                (
                    ModelToolCall(
                        "call-write-rebuild-failure",
                        "application_fixture_write",
                        {"payload": {"value": 13}},
                    ),
                ),
            ),
        )
    )
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    waiting = fabric.chat(
        capsule_id="rocko",
        request_id="chat-cancel-rebuild-failure",
        prompt="Pause before rebuilding this effect.",
    )
    assert waiting["status"] == "waiting_approval"
    assert broker.snapshot()["active_count"] == 1

    def fail_composition(*_args, **_kwargs):
        raise RuntimeError("injected rebuild failure")

    monkeypatch.setattr(
        "agent_rocko.orchestrator_fabric.compose_mediated_harness_operation",
        fail_composition,
    )
    cancelled = fabric.cancel_chat(
        capsule_id="rocko",
        request_id="chat-cancel-rebuild-failure",
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["accepted"] is True
    assert broker.snapshot()["active_count"] == 0
    assert calls == []


def test_master_chat_assessment_refreshes_first_when_an_existing_capability_has_no_index(
    tmp_path: Path,
):
    worker = _ToolExecutor(
        (
            (
                "",
                (
                    ModelToolCall(
                        "call-schema-self-build",
                        "tool_schema",
                        {"tool_id": "application.self_build.manage.effects"},
                    ),
                ),
            ),
            (
                "I will assess the requested capability first.",
                (
                    ModelToolCall(
                        "call-self-build-assess",
                        "application_self_build_manage_effects",
                        {
                            "payload": {
                                "action": "assess",
                                "assessment_id": "assessment-chat-unindexed",
                                "capability_id": "system.health",
                                "requirement_ids": ["requirement.fixture"],
                                "evidence_sha256": [],
                            }
                        },
                    ),
                ),
            ),
            ("Refresh the implementation index before deciding whether to propose.", ()),
        )
    )
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    services = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    assert services.definition("system.health")
    fabric.reconcile_capabilities(services, refresh_source=False)

    waiting = fabric.chat(
        capsule_id="rocko",
        request_id="master-self-build-assess",
        prompt="Assess whether system.health must be built.",
    )
    assert waiting["status"] == "waiting_approval"
    pending = waiting["pause"]["details"]["tool"]["pending"]
    assert pending["invocation"]["tool_id"] == "application.self_build.manage.effects"
    fabric.chat_tool_control(
        capsule_id="rocko",
        request_id="master-self-build-assess",
        action="approve",
        invocation_id=pending["invocation"]["invocation_id"],
        expected_invocation_sha256=pending["invocation_sha256"],
        approval_id="approval-self-build-assess",
        approved_by="operator-one",
        expires_at_ns=time.time_ns() + 30_000_000_000,
    )
    completed = fabric.chat(
        capsule_id="rocko",
        request_id="master-self-build-assess",
        prompt="Assess whether system.health must be built.",
    )
    assert completed["status"] == "completed"
    tool_messages = [
        message.content
        for message in worker.requests[-1].messages
        if message.role == "tool"
    ]
    assert len(tool_messages) == 2
    assess_message = tool_messages[-1]
    assert '"observed_status":"unknown"' in assess_message
    assert '"unknown_reason":"index_empty"' in assess_message
    assert '"gap_present":false' in assess_message
    assert '"requested_capability_id":"system.health"' in assess_message
    result = json.loads(assess_message)["result"]["result"]
    assert "refresh" in result["guidance"].lower()
    with pytest.raises(ValueError, match="Refresh the implementation index"):
        fabric.self_build.propose(
            operation_id="unused-operation",
            proposer_capsule_id="rocko",
            gap_assessment_sha256=result["assessment_sha256"],
            changes=[],
        )
    assert len(worker.requests) == 3
    assert broker.snapshot()["active_count"] == 0


def test_recursive_application_worker_uses_read_plane_and_independent_review(
    tmp_path: Path,
):
    worker = _ToolExecutor(
        (
            (
                "Reading the unified health service.",
                (
                    ModelToolCall(
                        "call-worker-health",
                        "application_system_health",
                        {"payload": {"detail": "worker"}},
                    ),
                ),
            ),
            ("Worker evidence from the unified service.", ()),
        )
    )
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    for capsule_id, kind, capabilities in (
        ("service-worker", "worker", ("system.health",)),
        ("service-reviewer", "reviewer", ()),
    ):
        fabric.create_capsule(
            capsule_id=capsule_id,
            parent_capsule_id="rocko",
            capsule_kind=kind,
            origin="delegated",
            name=capsule_id,
            objective=f"Execute {kind} duties.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=capabilities,
            can_create_children=False,
            max_descendant_depth=0,
            command_id=f"create-{capsule_id}",
        )
    fabric.create_operation(
        operation_id="operation-service-read",
        owner_capsule_id="rocko",
        workloads=(
            {
                "workload_id": "service-read",
                "capsule_id": "service-worker",
                "role": "worker",
                "routing_phase": "operation.application-service.worker",
                "prompt": "Read health as bounded evidence.",
                "depends_on": [],
                "max_output_tokens": 256,
            },
            {
                "workload_id": "service-review",
                "capsule_id": "service-reviewer",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Review the service evidence independently.",
                "depends_on": ["service-read"],
                "max_output_tokens": 256,
            },
        ),
        attached_client_ids=(),
        command_id="create-operation-service-read",
    )
    result = fabric.run_operation(
        operation_id="operation-service-read",
        run_id="run-operation-service-read",
        max_workers=2,
    )
    assert result["supervisor_status"] == "completed"
    assert calls == [
        {
            "principal_id": "capsule/service-worker",
            "payload": {"detail": "worker"},
        }
    ]
    first_tools = {item.name for item in worker.requests[0].tools}
    assert "application_system_health" in first_tools
    assert "application_fixture_write" not in first_tools
    review_receipt = result["outputs"]["service-review"]["review"]
    assert review_receipt["verdict"] == "approved"
    assert review_receipt["evidence_sha256"] == [
        result["outputs"]["service-read"]["artifact"]["sha256"]
    ]
    assert broker.snapshot()["active_count"] == 0

    reviewer = fabric.harness.runtime.reviewer
    assert isinstance(reviewer, _EvidenceReviewerExecutor)
    assert reviewer.requests[0].tools == ()
    assert any(
        "Read health as bounded evidence." in message.content
        for message in reviewer.requests[0].messages
    )
    assert any(
        "unavailable packages alone do not fail" in message.content
        for message in reviewer.requests[0].messages
    )

    # The parent can read exact output text from its existing H1 artifact. A
    # child with no grant to the parent's content cannot use this as a bypass.
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    context = ApplicationServiceContext(
        "read-worker-output",
        ApplicationPrincipal.internal("capsule/rocko", ("orchestrators:read",)),
    )
    output_query = {
        "action": "output",
        "operation_id": "operation-service-read",
        "workload_id": "service-read",
        "offset": 0,
        "limit": 7,
    }
    text_pages = []
    while True:
        page = registry.invoke("orchestrators.read", context, output_query)
        assert page.ok
        assert page.result["artifact"] == result["outputs"]["service-read"]["artifact"]
        assert page.result["artifact_store"] == "harness"
        assert page.result["offset_unit"] == "characters"
        text_pages.append(page.result["content"])
        if page.result["complete"]:
            assert page.result["next_offset"] is None
            assert page.result["next_read"] is None
            break
        target = page.result["next_read"]
        assert target["capability_id"] == "orchestrators.read"
        output_query = dict(target["request"])
    assert "".join(text_pages) == "Worker evidence from the unified service."
    denied = registry.invoke(
        "orchestrators.read",
        ApplicationServiceContext(
            "denied-worker-output",
            ApplicationPrincipal.internal(
                "capsule/service-worker", ("orchestrators:read",)
            ),
        ),
        output_query,
    )
    assert denied.status == 403
    for invalid in (
        {"offset": -1},
        {"offset": True},
        {"offset": 10000},
        {"limit": 0},
        {"limit": 16001},
        {"limit": True},
    ):
        assert not registry.invoke(
            "orchestrators.read", context, {**output_query, **invalid}
        ).ok
    missing_output = registry.invoke(
        "orchestrators.read", context, {**output_query, "workload_id": "missing-output"}
    )
    assert not missing_output.ok
    assert "service-read" in missing_output.error_message
    assert "not agent/capsule IDs" in missing_output.error_message
    operation_page = registry.invoke("orchestrators.read", context, {
        "action": "operation", "operation_id": "operation-service-read",
    })
    assert operation_page.ok
    preview = operation_page.result["output_pages"]["service-read"]
    assert preview["complete"] is True
    assert preview["content"] == "Worker evidence from the unified service."
    assert operation_page.result["output_pages_omitted"] == 0
    metadata_only = registry.invoke("orchestrators.read", ApplicationServiceContext(
        "operation-metadata-only",
        ApplicationPrincipal.internal("capsule/service-worker", ("orchestrators:read",)),
    ), {"action": "operation", "operation_id": "operation-service-read"})
    assert metadata_only.ok and "output_pages" not in metadata_only.result
    reviewer.verdict = "rejected"
    worker.responses.extend(
        (
            (
                "Reading the unified health service again.",
                (
                    ModelToolCall(
                        "call-worker-health-rejected",
                        "application_system_health",
                        {"payload": {"detail": "worker-rejected"}},
                    ),
                ),
            ),
            ("Worker evidence requiring rejection.", ()),
        )
    )
    fabric.create_operation(
        operation_id="operation-service-rejected",
        owner_capsule_id="rocko",
        workloads=(
            {
                "workload_id": "service-read-rejected",
                "capsule_id": "service-worker",
                "role": "worker",
                "routing_phase": "operation.application-service.worker",
                "prompt": "Read health as bounded evidence again.",
                "depends_on": [],
                "max_output_tokens": 256,
            },
            {
                "workload_id": "service-review-rejected",
                "capsule_id": "service-reviewer",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Reject the supplied evidence independently.",
                "depends_on": ["service-read-rejected"],
                "max_output_tokens": 256,
            },
        ),
        attached_client_ids=(),
        command_id="create-operation-service-rejected",
    )
    rejected = fabric.run_operation(
        operation_id="operation-service-rejected",
        run_id="run-operation-service-rejected",
        max_workers=2,
    )
    assert rejected["supervisor_status"] == "failed"
    assert rejected["failed_workload_ids"] == ["service-review-rejected"]
    assert (
        rejected["outputs"]["service-review-rejected"]["review"]["verdict"]
        == "rejected"
    )
    assert broker.snapshot()["active_count"] == 0


def test_recursive_operation_uses_one_h2_lease_and_independent_reviewer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state = tmp_path / "state"
    budget = ResourceBudget(
        ResourceVector(1_000, 1_000_000_000, 16, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    )
    broker = GlobalResourceBroker(state / "resources.sqlite3", budget)
    worker = _Executor("worker.test", "worker-model", "worker evidence", 18001)
    reviewer = _EvidenceReviewerExecutor()
    phase_resources = {
        phase: ResourceVector(100, 10_000_000, 1, 0, 0, {})
        for phase in ("chat", "worker", "reviewer")
    }
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=state / "harness" / "artifacts",
        resource_governor=HarnessResourceGovernor(
            broker,
            owner_instance_id="distro-one",
            phase_resources=phase_resources,
            lease_duration_ns=60_000_000_000,
        ),
    )
    identity_path = state / "product" / "operation-identities.sqlite3"
    operation_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(identity_path)
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=broker,
        harness=HarnessBootstrap(runtime, ROOT, broker),
        operation_log=OperationDebugLog(tmp_path / "logs"),
        operation_directory=operation_directory,
    )
    for capsule_id, kind in (("worker-one", "worker"), ("reviewer-one", "reviewer")):
        fabric.create_capsule(
            capsule_id=capsule_id,
            parent_capsule_id="rocko",
            capsule_kind=kind,
            origin="delegated",
            name=capsule_id,
            objective=f"Execute {kind} duties.",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=False,
            max_descendant_depth=0,
            command_id=f"create-{capsule_id}",
        )
    fabric.create_capsule(
        capsule_id="sibling-director",
        parent_capsule_id="rocko",
        capsule_kind="sub_orchestrator",
        origin="delegated",
        name="Sibling Director",
        objective="Coordinate only its own descendant subtree.",
        isolation_level="logical",
        project_ids=(),
        capability_ids=(),
        can_create_children=True,
        max_descendant_depth=2,
        command_id="create-sibling-director",
    )
    with pytest.raises(
        RuntimeError,
        match="has no mediated backend for selected skill: browser.control",
    ):
        fabric.create_operation(
            operation_id="operation-missing-browser-backend",
            owner_capsule_id="rocko",
            workloads=(
                {
                    "workload_id": "browser-work",
                    "capsule_id": "worker-one",
                    "role": "worker",
                    "routing_phase": "operation.browser-control.worker",
                    "prompt": "Use the unavailable browser backend.",
                    "depends_on": [],
                    "max_output_tokens": 256,
                },
                {
                    "workload_id": "browser-review",
                    "capsule_id": "reviewer-one",
                    "role": "reviewer",
                    "routing_phase": "operation.repository-analysis.reviewer",
                    "prompt": "Review browser evidence.",
                    "depends_on": ["browser-work"],
                    "max_output_tokens": 256,
                },
            ),
            attached_client_ids=(),
            command_id="create-operation-missing-browser-backend",
        )
    with pytest.raises(RuntimeError, match="no mediated backend for selected skill"):
        fabric.create_operation(
            operation_id="operation-partial-self-build-backend",
            owner_capsule_id="rocko",
            workloads=(
                {
                    "workload_id": "partial-self-build-work",
                    "capsule_id": "sibling-director",
                    "role": "worker",
                    "routing_phase": "operation.repository-self-build.worker",
                    "prompt": "Do not pretend read tools implement self-build.",
                    "depends_on": [],
                    "max_output_tokens": 256,
                },
                {
                    "workload_id": "partial-self-build-review",
                    "capsule_id": "reviewer-one",
                    "role": "reviewer",
                    "routing_phase": "operation.repository-analysis.reviewer",
                    "prompt": "Review self-build evidence.",
                    "depends_on": ["partial-self-build-work"],
                    "max_output_tokens": 256,
                },
            ),
            attached_client_ids=(),
            command_id="create-operation-partial-self-build-backend",
        )

    class ApprovalManifestRegistry:
        @staticmethod
        def manifest(_binding):
            return {
                "tools": [
                    {
                        "tool_id": "fixture.effect",
                        "approval_required": True,
                    }
                ]
            }

    with monkeypatch.context() as patcher:
        patcher.setattr(
            fabric,
            "_recursive_tool_registry",
            lambda _capsule, **_kwargs: ApprovalManifestRegistry(),
        )
        with pytest.raises(
            RuntimeError, match="durable recursive approval resume is not supported"
        ):
            fabric.create_operation(
                operation_id="operation-effect-without-resume",
                owner_capsule_id="rocko",
                workloads=(
                    {
                        "workload_id": "self-build-work",
                        "capsule_id": "worker-one",
                        "role": "worker",
                        "routing_phase": "operation.browser-control.worker",
                        "prompt": "Attempt an effectful browser phase.",
                        "depends_on": [],
                        "max_output_tokens": 256,
                    },
                    {
                        "workload_id": "self-build-review",
                        "capsule_id": "reviewer-one",
                        "role": "reviewer",
                        "routing_phase": "operation.repository-analysis.reviewer",
                        "prompt": "Review self-build evidence.",
                        "depends_on": ["self-build-work"],
                        "max_output_tokens": 256,
                    },
                ),
                attached_client_ids=(),
                command_id="create-operation-effect-without-resume",
            )
    with pytest.raises(PermissionError, match="outside the owner orchestrator subtree"):
        fabric.create_operation(
            operation_id="operation-cross-subtree",
            owner_capsule_id="sibling-director",
            workloads=(
                {
                    "workload_id": "cross-work",
                    "capsule_id": "worker-one",
                    "role": "worker",
                    "routing_phase": "operation.repository-analysis.worker",
                    "prompt": "Attempt unauthorized sibling work.",
                    "depends_on": [],
                    "max_output_tokens": 256,
                },
                {
                    "workload_id": "cross-review",
                    "capsule_id": "reviewer-one",
                    "role": "reviewer",
                    "routing_phase": "operation.repository-analysis.reviewer",
                    "prompt": "Attempt unauthorized sibling review.",
                    "depends_on": ["cross-work"],
                    "max_output_tokens": 256,
                },
            ),
            attached_client_ids=(),
            command_id="create-operation-cross-subtree",
        )
    created = fabric.create_operation(
        operation_id="operation-one",
        owner_capsule_id="rocko",
        workloads=(
            {
                "workload_id": "work-one",
                "capsule_id": "worker-one",
                "role": "worker",
                "routing_phase": "operation.repository-analysis.worker",
                "prompt": "Produce evidence.",
                "depends_on": [],
                "max_output_tokens": 256,
            },
            {
                "workload_id": "review-one",
                "capsule_id": "reviewer-one",
                "role": "reviewer",
                "routing_phase": "operation.repository-analysis.reviewer",
                "prompt": "Review the supplied evidence.",
                "depends_on": ["work-one"],
                "max_output_tokens": 256,
            },
        ),
        attached_client_ids=("client-one",),
        command_id="create-operation-one",
    )
    assert created["execution_performed"] is False

    result = fabric.run_operation(
        operation_id="operation-one", run_id="run-one", max_workers=2
    )
    assert result["supervisor_status"] == "completed"
    assert result["executed_workload_ids"] == ["review-one", "work-one"]
    assert set(result["outputs"]) == {"review-one", "work-one"}
    assert broker.snapshot()["active_count"] == 0
    event_types = [event["event_type"] for event in broker.events()]
    assert event_types.count("admitted") == 2
    assert event_types.count("released") == 2
    assert event_types.count("activity_bound") == 4
    assert event_types.count("activity_stopped") == 4
    assert len(worker.requests) == len(reviewer.requests) == 1
    assert worker.requests[0].require_json_object is False
    assert reviewer.requests[0].require_json_object is True
    assert any(
        '"capsule_id":"worker-one"' in message.content
        and "Execute worker duties." in message.content
        for message in worker.requests[0].messages
        if message.role == "system"
    )
    assert any(
        '"capsule_id":"reviewer-one"' in message.content
        for message in reviewer.requests[0].messages
        if message.role == "system"
    )
    assert any(
        "worker evidence" in message.content
        for message in reviewer.requests[0].messages
    )
    assert operation_directory.snapshot("operation-one").state == "completed"
    assert fabric.operation_projection_source("operation-one").snapshot().state == (
        "completed"
    )

    restarted_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(identity_path)
    )
    OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-restarted",
        instance_id="instance-restarted",
        resource_broker=broker,
        harness=HarnessBootstrap(runtime, ROOT, broker),
        operation_log=OperationDebugLog(tmp_path / "restart-operation-logs"),
        operation_directory=restarted_directory,
    )
    assert restarted_directory.operation_ids() == ("operation-one",)
    assert restarted_directory.snapshot("operation-one").state == "completed"


def test_recursive_plan_requires_direct_review_coverage_for_every_worker():
    with pytest.raises(ValueError, match="every worker must have direct"):
        OrchestratorFabric._normalize_workload_specs(
            (
                {
                    "workload_id": "worker-a",
                    "capsule_id": "worker-a",
                    "role": "worker",
                    "routing_phase": "operation.repository-analysis.worker",
                    "prompt": "Produce A.",
                    "depends_on": [],
                    "max_output_tokens": 64,
                },
                {
                    "workload_id": "worker-b",
                    "capsule_id": "worker-b",
                    "role": "worker",
                    "routing_phase": "operation.repository-analysis.worker",
                    "prompt": "Produce B.",
                    "depends_on": [],
                    "max_output_tokens": 64,
                },
                {
                    "workload_id": "review-a",
                    "capsule_id": "review-a",
                    "role": "reviewer",
                    "routing_phase": "operation.repository-analysis.reviewer",
                    "prompt": "Review only A.",
                    "depends_on": ["worker-a"],
                    "max_output_tokens": 64,
                },
            )
        )


def test_reviewer_verdict_requires_exact_dependency_hashes():
    evidence_sha256 = hashlib.sha256(b"worker evidence").hexdigest()
    approved = OrchestratorFabric._strict_reviewer_verdict(
        json.dumps(
            {
                "verdict": "approved",
                "summary": "Verified.",
                "evidence_sha256": [evidence_sha256],
                "blocking_findings": [],
            }
        ),
        (evidence_sha256,),
    )
    assert approved["verdict"] == "approved"
    with pytest.raises(ValueError, match="citations do not match"):
        OrchestratorFabric._strict_reviewer_verdict(
            json.dumps(
                {
                    "verdict": "approved",
                    "summary": "Claimed without evidence.",
                    "evidence_sha256": [],
                    "blocking_findings": [],
                }
            ),
            (evidence_sha256,),
        )
    with pytest.raises(ValueError, match="finite JSON object"):
        OrchestratorFabric._strict_reviewer_verdict(
            '{"verdict":"approved","verdict":"rejected",'
            '"summary":"Ambiguous.","evidence_sha256":[]}',
            (),
        )


@pytest.mark.parametrize("change_kind", ["add", "patch"])
@pytest.mark.skipif(sys.platform != "linux", reason="production behavioral qualification requires Linux bubblewrap")
def test_production_self_build_is_approved_qualified_and_reviewed_without_promotion(
    tmp_path: Path, change_kind: str, monkeypatch,
):
    state = tmp_path / "state"
    broker = GlobalResourceBroker(
        state / "resources.sqlite3",
        ResourceBudget(
            ResourceVector(1_000, 1_000_000_000, 16, 100_000_000, 100_000_000, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
            ResourceVector(0, 0, 0, 0, 0, {}),
        ),
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=broker,
        harness=None,
        operation_log=OperationDebugLog(tmp_path / "logs"),
        qualification_resources=ResourceVector(
            100, 256 * 1024 * 1024, 1, 10_000_000, 10_000_000, {}
        ),
    )
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )
    from dataclasses import replace as _replace
    fabric.implementation_graph.policy = _replace(
        fabric.implementation_graph.policy, max_refresh_seconds=600
    )
    fabric.reconcile_capabilities(registry)
    context = ApplicationServiceContext(
        "request-self-build",
        ApplicationPrincipal.internal("operator-one", ("self-build:manage",)),
    )
    content = '"""Sealed candidate fixture."""\nVALUE = 1\n'
    source_path = ROOT / "src/agent_rocko/native_cli_provider.py"
    source_before = source_path.read_bytes()
    change = {
        "path": "src/agent_rocko/self_build_fixture.py",
        "action": "add",
        "expected_after_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "after_content": content,
    }
    if change_kind == "patch":
        assert len(source_before) > 4096
        change = {
            "path": "src/agent_rocko/native_cli_provider.py", "action": "patch",
            "expected_before_sha256": hashlib.sha256(source_before).hexdigest(),
            "edits": [{"old":"class NativeCliModelAdapter:",
                       "new":"class NativeCliModelAdapter:  # Isolated candidate fixture"}],
        }
    regression_content = (
        "import unittest\n"
        "class CandidateRegression(unittest.TestCase):\n"
        "    def test_candidate_contract(self):\n"
        + ("        from agent_rocko.self_build_fixture import VALUE\n"
           "        self.assertEqual(VALUE, 1)\n" if change_kind == "add" else
           "        from agent_rocko.native_cli_provider import NativeCliModelAdapter\n"
           "        self.assertTrue(callable(NativeCliModelAdapter))\n")
    )
    regression = {
        "path": "src/agent_rocko/self_build_tests/test_candidate_fixture.py",
        "action": "add", "after_content": regression_content,
        "expected_after_sha256": hashlib.sha256(regression_content.encode()).hexdigest(),
    }
    assessment = registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "assess",
            "assessment_id": "assessment-self-build",
            "capability_id": "fixture.capability",
            "requirement_ids": ["requirement.fixture"],
            "evidence_sha256": [],
        },
    )
    assert assessment.result["gap_present"] is True
    proposed = registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "propose",
            "operation_id": "operation-self-build",
            "proposer_capsule_id": "rocko",
            "gap_assessment_sha256": assessment.result["assessment_sha256"],
            "changes": [change, regression],
        },
    )
    assert proposed.status == 200
    assert proposed.result["approval_required"] is True
    assert proposed.result["qualification_execution_performed"] is False
    proposed_at_ns = proposed.result["proposal"]["proposed_at_ns"]
    assert isinstance(proposed_at_ns, str)
    assert proposed_at_ns.isascii() and proposed_at_ns.isdecimal()
    transported_proposal = json.loads(
        json.dumps(proposed.as_dict()["result"]["proposal"], allow_nan=False)
    )
    assert transported_proposal["arguments"]["changes"] == [change, regression]

    prepared = registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "prepare",
            "proposal": transported_proposal,
            "expected_request_sha256": proposed.result["request_sha256"],
            "approval_id": "approval-self-build",
        },
    )
    assert prepared.status == 200, prepared
    candidate_id = prepared.result["candidate_id"]
    assert prepared.result["source_repository_unchanged"] is True
    assert source_path.read_bytes() == source_before
    if change_kind == "patch":
        sealed = fabric.self_build.assembler.load_candidate(candidate_id)
        expected_bytes = source_before.replace(
            b"class NativeCliModelAdapter:",
            b"class NativeCliModelAdapter:  # Isolated candidate fixture", 1,
        )
        assert (Path(sealed.immutable_path) / change["path"]).read_bytes() == expected_bytes
    assert not (ROOT / "src/agent_rocko/self_build_fixture.py").exists()

    qualified = registry.invoke(
        "self_build.manage",
        context,
        {"action": "qualify", "candidate_id": candidate_id},
    )
    assert qualified.status == 200
    outcome = qualified.result["qualification_outcome"]
    if outcome["accepted"] is not True:
        diagnostics = {
            "check_results": outcome.get("check_results"),
            "native_failures": [
                {
                    "returncode": row.get("returncode"),
                    "status": row.get("status"),
                    "log_tail": (
                        Path(row["log_path"]).read_text(encoding="utf-8", errors="replace")[-3000:]
                        if row.get("log_path") and Path(row["log_path"]).is_file()
                        else ""
                    ),
                }
                for row in (outcome.get("native_results") or ())
                if row.get("returncode") != 0 or row.get("status") != "completed"
            ],
        }
        raise AssertionError(f"qualification not accepted: {json.dumps(diagnostics, indent=2, default=str)}")
    assert outcome["accepted"] is True
    assert {item["check_id"] for item in qualified.result["qualification_outcome"]["check_results"]} == {
        "check-product-contract", "check-python-static", "check-harness-behavior",
    }
    assert qualified.result["candidate_qualification"]["delta"]["proposer_id"] == (
        "capsule/rocko"
    )
    evaluation = qualified.result["candidate_qualification"]["evaluations"][0]

    reviewed = registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "review",
            "candidate_id": candidate_id,
            "review_id": "review-self-build",
            "verdict": "approved",
            "evidence_ids": evaluation["evidence_ids"],
        },
    )
    assert reviewed.status == 200
    assert reviewed.result["candidate_qualification"]["status"] == "qualified"
    readiness = registry.invoke(
        "self_build.manage",
        context,
        {"action": "promotion_readiness", "candidate_id": candidate_id},
    )
    assert readiness.result["source_candidate_qualified"] is True
    assert readiness.result["ready_for_installed_promotion"] is False
    assert readiness.result["native_guardian_required"] is True
    assert readiness.result["retained_data_admission"]["compatible"] is True
    assert readiness.result["ready_for_portable_envelope_build"] is True
    # Qualification and review alone cannot bypass retained-data admission.
    with monkeypatch.context() as patch:
        patch.setattr(fabric.self_build, "retained_data_admission", lambda _id: {"compatible": False})
        blocked = registry.invoke("self_build.manage", context, {
            "action": "promotion_handoff", "candidate_id": candidate_id,
            "checkpoint_id": "checkpoint-self-build"})
        assert not blocked.ok
        assert fabric.self_build.candidate(candidate_id)["promotion_handoff"] is None
    handoff = registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "promotion_handoff",
            "candidate_id": candidate_id,
            "checkpoint_id": "checkpoint-self-build",
        },
    )
    assert handoff.status == 200
    assert handoff.result["handoff"]["operation_id"] == "operation-self-build"
    assert handoff.result["handoff"]["checkpoint_id"] == "checkpoint-self-build"
    assert handoff.result["handoff"]["review_verdict"] == "approved"
    assert handoff.result["handoff"]["retained_data_admission"] == readiness.result["retained_data_admission"]
    assert handoff.result["handoff"]["next_authority"] == (
        "host_portable_builder_then_native_guardian"
    )
    assert handoff.result["portable_envelope_built"] is False
    assert handoff.result["promotion_performed"] is False
    readiness = registry.invoke(
        "self_build.manage",
        context,
        {"action": "promotion_readiness", "candidate_id": candidate_id},
    )
    assert readiness.result["promotion_handoff_created"] is True
    assert broker.snapshot()["active_count"] == 0

    restarted = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-two",
        instance_id="instance-two",
        resource_broker=broker,
        harness=None,
        operation_log=OperationDebugLog(tmp_path / "restart-logs"),
        qualification_resources=ResourceVector(
            100, 256 * 1024 * 1024, 1, 10_000_000, 10_000_000, {}
        ),
    )
    restarted_registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(restarted)
    )
    prepared_replay = restarted_registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "prepare",
            "proposal": proposed.as_dict()["result"]["proposal"],
            "expected_request_sha256": proposed.result["request_sha256"],
            "approval_id": "approval-self-build",
        },
    )
    assert prepared_replay.ok, prepared_replay.as_dict()
    assert prepared_replay.result["candidate_id"] == candidate_id
    assert prepared_replay.result["replayed"] is True
    qualified_replay = restarted_registry.invoke(
        "self_build.manage",
        context,
        {"action": "qualify", "candidate_id": candidate_id},
    )
    assert qualified_replay.result["replayed"] is True
    reviewed_replay = restarted_registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "review",
            "candidate_id": candidate_id,
            "review_id": "review-self-build",
            "verdict": "approved",
            "evidence_ids": evaluation["evidence_ids"],
        },
    )
    assert reviewed_replay.result["review_status"] == "duplicate"
    handoff_replay = restarted_registry.invoke(
        "self_build.manage",
        context,
        {
            "action": "promotion_handoff",
            "candidate_id": candidate_id,
            "checkpoint_id": "checkpoint-self-build",
        },
    )
    assert handoff_replay.result["handoff_sha256"] == handoff.result["handoff_sha256"]
    assert handoff_replay.result["replayed"] is True
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("delivery", ["before_run", "during_worker", "during_reviewer", "at_completion", "oversized"])
def test_recursive_steering_reaches_dispatched_roles_and_records_exact_delivery(
    tmp_path, monkeypatch, delivery,
):
    worker = _Executor("worker.test", "worker-model", "worker evidence", 18001)
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    for capsule_id, kind in (("steer-worker", "worker"), ("steer-reviewer", "reviewer")):
        fabric.create_capsule(
            capsule_id=capsule_id, parent_capsule_id="rocko", capsule_kind=kind,
            origin="delegated", name=capsule_id, objective=f"Execute {kind} duties.",
            isolation_level="logical", project_ids=(), capability_ids=(),
            can_create_children=False, max_descendant_depth=0,
            command_id=f"create-{capsule_id}",
        )
    fabric.create_operation(
        operation_id="operation-steering", owner_capsule_id="rocko",
        workloads=tuple(
            {
                "workload_id": role, "capsule_id": f"steer-{role}", "role": role,
                "routing_phase": f"operation.repository-analysis.{role}",
                "prompt": "Inspect the original assignment independently.",
                "depends_on": [] if role == "worker" else ["worker"],
                "max_output_tokens": 256,
            }
            for role in ("worker", "reviewer")
        ),
        attached_client_ids=(), command_id="create-operation-steering",
    )
    instructions = (
        ["x" * (16 * 1024) for _ in range(17)] if delivery == "oversized" else
        ["Inspect the cancellation path first.", "Correction: inspect the restart path first."]
    )

    def steer():
        for index, instruction in enumerate(instructions):
            fabric.control_operation(
                operation_id="operation-steering", action="steer",
                steering_id=f"direction-{index}", instruction=instruction,
                command_id=f"steer-{index}",
            )

    if delivery in {"during_worker", "during_reviewer"}:
        executor = worker if delivery == "during_worker" else fabric.harness.runtime.reviewer
        execute = executor.execute

        def execute_then_steer(request, **kwargs):
            result = execute(request, **kwargs)
            steer()
            return result

        monkeypatch.setattr(executor, "execute", execute_then_steer)
    elif delivery == "at_completion":
        # Exercise the race after completion validation but before the durable
        # commit, using the real graph revision check instead of timing sleeps.
        change_status = DurableOperationGraphAuthority.change_status
        injected = False

        def steer_before_commit(authority, status, **kwargs):
            nonlocal injected
            if status == "completed" and not injected:
                injected = True
                steer()
            return change_status(authority, status, **kwargs)

        monkeypatch.setattr(DurableOperationGraphAuthority, "change_status", steer_before_commit)
    else:
        steer()
    result = fabric.run_operation(
        operation_id="operation-steering", run_id="run-steering", max_workers=2,
    )
    reviewer = fabric.harness.runtime.reviewer
    assert broker.snapshot()["active_count"] == 0
    if delivery == "oversized":
        assert result["supervisor_status"] != "completed"
        assert worker.requests == reviewer.requests == []
        return
    if delivery in {"during_reviewer", "at_completion"}:
        assert result["supervisor_status"] == "blocked"
        assert result["blocked_reason"] == "steering_requires_review"
        assert result["operation"]["status"] != "completed"
        assert result["outputs"]["reviewer"]["steering"] == []
        # Durable receipts, not this process's memory, guard a resumed run.
        resumed = fabric.run_operation(
            operation_id="operation-steering", run_id="resume-steering", max_workers=2,
        )
        assert resumed["blocked_reason"] == "steering_requires_review"
        assert len(worker.requests) == len(reviewer.requests) == 1
        assert broker.snapshot()["active_count"] == 0
        return
    assert result["supervisor_status"] == "completed"
    expected = [
        {"steering_id": f"direction-{i}",
         "instruction_sha256": hashlib.sha256(instruction.encode("utf-8")).hexdigest()}
        for i, instruction in enumerate(instructions)
    ]
    for role, executor in (("worker", worker), ("reviewer", reviewer)):
        delivered = role == "reviewer" or delivery == "before_run"
        prompt = "\n".join(message.content for message in executor.requests[0].messages)
        if delivered:
            assert instructions[0] in prompt and instructions[1] in prompt
            assert prompt.index(instructions[0]) < prompt.index(instructions[1])
        else:
            assert all(instruction not in prompt for instruction in instructions)
        assert result["outputs"][role]["steering"] == (expected if delivered else [])
        assert executor.requests[0].tools == ()
    # The delivery receipt survives projection from durable events; it is not a
    # claim that an instruction arriving during a call changed that active call.
    assert fabric.operation("operation-steering")["outputs"] == result["outputs"]


class _UnnamedModelExecutor(_Executor):
    """A provider whose stream names no answering model (Codex's SDK)."""

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        from dataclasses import replace
        return replace(super().execute(request), observed_model=None)


def test_saved_reply_keeps_the_requested_model_when_the_provider_names_none(tmp_path: Path):
    state = tmp_path / "state"
    store = HarnessEventStore(state / "harness" / "events.sqlite3")
    runtime = ModelHarnessRuntime(
        store,
        _UnnamedModelExecutor("worker.test", "gpt-6.2-sol", "Codex reply", 18011),
        reviewer=_Executor("reviewer.test", "reviewer-model", "review reply", 18012),
        artifact_root=state / "harness" / "artifacts",
    )
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="build-one",
        instance_id="instance-one",
        resource_broker=None,
        harness=HarnessBootstrap(runtime, ROOT),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    fabric.chat(capsule_id="rocko", request_id="unnamed-model", prompt="Hello")
    transcript = fabric.transcript(capsule_id="rocko", limit=50)
    result = transcript["turns"][0]["result"]
    assert result["observed_model"] is None, "the observed field is never filled with a guess"
    assert result["requested_model"] == "gpt-6.2-sol"
    schema = json.loads(
        (ROOT / "contracts/product/orchestrator-chat-transcript.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(transcript)
