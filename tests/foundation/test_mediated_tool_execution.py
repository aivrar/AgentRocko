from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

import agent_rocko.mediated_tool_builtin as mediated_tool_builtin
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import (
    ImmutableHarnessArtifact,
    ImmutableHarnessArtifactStore,
)
from agent_rocko.harness_event_store import HarnessEventStore, HarnessExecutionLeaseUnavailable
from agent_rocko.harness_routing import (
    HarnessPhaseRoute,
    HarnessRoutingPolicy,
    default_harness_routing_policy,
)
from agent_rocko.mediated_tool_execution import (
    MAX_MEDIATED_TOOL_FILE_BYTES,
    MediatedToolApproval,
    MediatedToolApprovalRequired,
    MediatedToolDefinition,
    MediatedToolExecutionError,
    MediatedToolExecutor,
    MediatedToolIndeterminate,
    MediatedToolPermissionDenied,
    MediatedToolRegistry,
    default_mediated_tool_registry,
    mediated_tool_invocation_for_binding,
)
from agent_rocko.mediated_tool_control import MediatedToolControlAuthority
from agent_rocko.mediated_tool_builtin import MAX_REPOSITORY_READ_CONTENT_BYTES
from agent_rocko.mediated_self_build import MediatedSelfBuildCandidatePreparer
from agent_rocko.mediated_model_tools import (
    MediatedModelToolApprovalPending,
    MediatedModelToolTurnIndeterminate,
    MediatedModelToolTurnLimit,
    MediatedModelToolWorkload,
    mediated_tool_schema_reservation_bytes,
)
from agent_rocko.mediated_harness_composition import (
    compose_mediated_harness_operation,
)
from agent_rocko.model_provider import (
    ModelExecutionResult,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelRoute,
    ModelStreamEvent,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.self_build_workspace import (
    SelfBuildEffectPolicy,
    SelfBuildSbom,
    SelfBuildWorkspaceAssembler,
)
from agent_rocko.self_build_qualification import SelfBuildQualificationSpec


ROOT = Path(__file__).resolve().parents[2]
CORE_SYSTEM_PROMPT = "Immutable Agent Rocko core"
SELF_BUILD_TEST_PHASE = "operation.repository-self-build.worker"
SELF_BUILD_TEST_SKILLS = (
    "repository.command-test",
    "repository.self-build",
    "repository.tool-inspect",
)


def _self_build_contract_test_policy() -> HarnessRoutingPolicy:
    """Build an explicit non-production policy for low-level effect contracts."""

    production = default_harness_routing_policy()
    role = production.role_map["worker.repository-self-build"]
    skills = tuple(
        replace(
            production.skill_map[skill_id],
            allowed_roles=(role.role_id,),
            enabled=True,
        )
        for skill_id in SELF_BUILD_TEST_SKILLS
    )
    return HarnessRoutingPolicy(
        "test.repository-self-build-contracts",
        "1.0.0",
        (role,),
        skills,
        (
            HarnessPhaseRoute(
                SELF_BUILD_TEST_PHASE,
                role.role_id,
                SELF_BUILD_TEST_SKILLS,
            ),
        ),
    )


def _vector(*, cpu: int, ram: int, processes: int) -> ResourceVector:
    return ResourceVector(cpu, ram, processes, 0, 0, {})


def _budget() -> ResourceBudget:
    return ResourceBudget(
        _vector(cpu=2_000, ram=2_000_000, processes=8),
        _vector(cpu=100, ram=100_000, processes=1),
        _vector(cpu=100, ram=100_000, processes=1),
    )


@dataclass(frozen=True)
class _Environment:
    root: Path
    event_store: HarnessEventStore
    artifact_store: ImmutableHarnessArtifactStore
    broker: GlobalResourceBroker
    graph: DurableOperationGraphAuthority
    binding: object
    lease_id: str
    fencing_token: int
    now_ns: int

    def invocation(
        self,
        invocation_id: str,
        *,
        tool_id: str = "repository.file_hash",
        tool_version: str = "1.0.0",
        arguments: dict | None = None,
    ):
        return mediated_tool_invocation_for_binding(
            invocation_id=invocation_id,
            operation_id="operation-tool-1",
            workload_id="tool-workload-1",
            workload_attempt=1,
            tool_id=tool_id,
            tool_version=tool_version,
            arguments={"path": "sample.txt"} if arguments is None else arguments,
            binding=self.binding,
            lease_id=self.lease_id,
            fencing_token=self.fencing_token,
            created_at_ns=self.now_ns,
        )


def _environment(
    tmp_path: Path, *, chat_request_id: str | None = None, reopen: bool = False,
    lease_seconds: int = 60, broker=None, reserved_tokens=0,
) -> _Environment:
    now_ns = time.time_ns()
    session = SessionIdentity(
        1,
        "agent_rocko",
        "build-mediated-tool",
        "instance-mediated-tool",
        "session-mediated-tool",
    )
    event_store = HarnessEventStore(tmp_path / "events.sqlite3")
    artifact_store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    broker = broker or GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="request-tool-workload-1" if chat_request_id is None else f"resource/chat/{chat_request_id}",
        operation_id="operation-tool-1",
        workload_id="tool-workload-1",
        workload_kind="tool",
        owner_instance_id="capsule-tool-worker",
        admission_class=AdmissionClass("batch"),
        requested=replace(_vector(cpu=100, ram=100_000, processes=1),
                          provider_slots_by_provider={"worker.test": 1} if reserved_tokens else {}),
        submitted_at_ns=now_ns,
        lease_duration_ns=lease_seconds * 1_000_000_000,
        priority=100,
        preemptible=True,
        provider_token_budget_by_provider={"worker.test": reserved_tokens} if reserved_tokens else {},
    )
    work_graph = GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id="graph-mediated-tool-1",
        revision=1,
        items=(GlobalScheduledWork(request, (), 1_000_000, ("tool-receipt",)),),
    )
    graph = DurableOperationGraphAuthority(
        event_store,
        artifact_store,
        session=session,
        operation_id="operation-tool-1",
        resource_broker=broker,
    )
    if reopen:
        snapshot = graph.snapshot()
    else:
        snapshot = graph.create(
            work_graph,
            owner_capsule_id="capsule-rocko" if chat_request_id is None else "capsule-tool-worker",
            created_at_ns=now_ns,
            command_id="create-mediated-tool-operation",
        ).snapshot
        snapshot = graph.admit_ready(
            expected_operation_revision=snapshot.revision,
            now_ns=now_ns + 1,
            command_id="admit-mediated-tool-workload",
        ).snapshot
        snapshot = graph.transition_workload(
            "tool-workload-1",
            "running",
            expected_operation_revision=snapshot.revision,
            expected_workload_attempt=1,
            observed_at_ns=now_ns + 2,
            command_id="run-mediated-tool-workload",
        ).snapshot
    workload = snapshot.workloads[0]
    assert workload.lease_id is not None
    assert workload.fencing_token is not None
    binding = default_harness_routing_policy().bind(
        "operation.repository-tool.worker",
        ModelRoute(
            "worker.test",
            "http://127.0.0.1:18001/v1",
            "test-model",
        ),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    workspace = tmp_path / "workspace"
    if not reopen:
        workspace.mkdir()
        (workspace / "sample.txt").write_text("Agent Rocko\n", encoding="utf-8")
    return _Environment(
        workspace,
        event_store,
        artifact_store,
        broker,
        graph,
        binding,
        workload.lease_id,
        workload.fencing_token,
        now_ns + 3,
    )


def _executor(
    environment: _Environment,
    registry: MediatedToolRegistry | None = None,
    *,
    debug_log: OperationDebugLog | None = None,
) -> MediatedToolExecutor:
    return MediatedToolExecutor(
        default_mediated_tool_registry() if registry is None else registry,
        environment.graph,
        environment.broker,
        workspace_root=environment.root,
        debug_log=debug_log,
    )


def _fixture_registry(handler, *, effect: str = "read_only") -> MediatedToolRegistry:
    registry = MediatedToolRegistry()
    registry.register(
        MediatedToolDefinition(
            tool_id="fixture.operation",
            version="1.0.0",
            description="Execute one bounded mediated-tool test fixture.",
            category="fixture",
            effect=effect,
            required_authorities=("repository.read", "tool.invoke"),
            required_skill_ids=("repository.tool-inspect",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "value": {"type": "integer", "minimum": 1, "maximum": 10}
                },
                "required": ["value"],
            },
            approval_required=effect != "read_only",
            max_result_bytes=4096,
        ),
        handler,
    )
    registry.seal()
    return registry


def _schema(name: str) -> dict:
    return json.loads(
        (ROOT / "contracts" / "product" / name).read_text(encoding="utf-8")
    )


def test_secret_looking_files_are_never_read_listed_or_searched_by_model_tools(tmp_path):
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    root = tmp_path / 'workspace'
    root.mkdir()
    for name, text in (('free-ai-keys.env', 'MARKER=1\n'), ('api_tokens.txt', 'MARKER\n'),
                       ('provider_credentials.py', 'MARKER = 1\n'), ('notes.md', 'MARKER\n'),
                       ('contract.schema.json', '{"MARKER": 1}\n'), ('tokenizer.json', '{"MARKER": 1}\n'),
                       ('.env.example', 'MARKER=\n')):
        (root / name).write_text(text, encoding='utf-8')
    context = MediatedToolContext(root, 'op', 'work', 'invoke', 'lease', 1, 1)
    for name in ('free-ai-keys.env', 'api_tokens.txt'):
        with pytest.raises(ValueError, match='looks like a secret'):
            mediated_tool_builtin.repository_read_range(context, {'path': name, 'start_line': 1, 'line_count': 1})
        with pytest.raises(ValueError, match='looks like a secret'):
            mediated_tool_builtin.repository_file_hash(context, {'path': name})
    readable = {'contract.schema.json', 'notes.md', 'provider_credentials.py', 'tokenizer.json'}
    with pytest.raises(ValueError, match="'api_tokens.txt' looks like a secret.*do not retry"):
        mediated_tool_builtin.repository_file_hash(context, {'path': 'api_tokens.txt'})
    assert mediated_tool_builtin.repository_file_hash(context, {'path': '.env.example'})['path'] == '.env.example'
    for name in readable:
        assert mediated_tool_builtin.repository_file_hash(context, {'path': name})['path'] == name
    for hidden in (False, True):
        listed = mediated_tool_builtin.repository_manifest(
            context, {'path': '.', 'max_files': 16, 'max_depth': 2, 'include_hidden': hidden})
        assert listed['observed_file_count'] == (5 if hidden else 4)  # .env.example is a dot file, not a secret.
    found = mediated_tool_builtin.repository_search(context, {'query': 'MARKER', 'max_results': 16})
    assert {row['path'] for row in found['matches']} >= readable
    assert not {row['path'] for row in found['matches']} & {'free-ai-keys.env', 'api_tokens.txt'}


@pytest.mark.parametrize('name,secret', [
    ('free-ai-keys.env', True), ('.env.dev', True), ('server.pem', True), ('api_tokens.txt', True),
    ('db_password', True), ('secrets.yaml', True), ('provider_credentials.py', False),
    ('endpoint-key-intake.js', False), ('remote-ingress-credential.schema.json', False), ('README.md', False),
    # Source139: ordinary data files stay readable; real secrets stay refused.
    ('tokenizer.json', False), ('tokenizer_config.json', False), ('keymap.json', False), ('keyboard.yaml', False),
    ('keywords.txt', False), ('hotkeys.json', False), ('monkey.txt', False), ('token_counts.json', False),
    ('added_tokens.json', False), ('special_tokens_map.json', False), ('.env.example', False), ('.env.sample', False),
    ('.env.template', False), ('.env.dist', False),
    ('credentials.json', True), ('.env.local', True), ('.env', True), ('free-ai-keys.txt', True),
    ('github_token', True), ('private_key', True), ('keys.txt', True), ('access-token.yaml', True),
    # Source134: provider and owner names before a weak word.
    ('anthropic_key.txt', True), ('groq-keys.txt', True), ('cohere_token', True), ('free_keys.txt', True),
    ('my-keys.txt', True), ('deepseek_api_key.txt', True), ('openai_key.txt', True), ('hf_token', True),
    ('mistral.key.txt', True), ('huggingface_token', True), ('model_keys.json', False)])
def test_the_secret_name_rule_keeps_code_readable(name, secret):
    assert mediated_tool_builtin.looks_secret(name) is secret


def test_independent_tool_invocations_in_one_operation_can_overlap(tmp_path):
    environment = _environment(tmp_path)
    rendezvous = threading.Barrier(2)
    def handler(_context, arguments):
        rendezvous.wait(timeout=5)
        return {"value": arguments["value"]}
    executor = _executor(environment, _fixture_registry(handler))
    invocations = [environment.invocation(f"parallel-{i}", tool_id="fixture.operation", arguments={"value": i}) for i in (1, 2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(executor.execute, invocation, environment.binding) for invocation in invocations]
        results = [future.result(timeout=10) for future in futures]
    assert [result.result["value"] for result in results] == [1, 2]


def test_concurrent_duplicate_tool_invocation_still_executes_only_once(tmp_path):
    environment = _environment(tmp_path)
    entered, release = threading.Event(), threading.Event()
    calls = []
    def handler(_context, arguments):
        calls.append(arguments["value"])
        entered.set()
        assert release.wait(timeout=5)
        return {"value": arguments["value"]}
    executor = _executor(environment, _fixture_registry(handler))
    invocation = environment.invocation("duplicate", tool_id="fixture.operation", arguments={"value": 1})
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(executor.execute, invocation, environment.binding)
        assert entered.wait(timeout=5)
        try:
            with pytest.raises(HarnessExecutionLeaseUnavailable):
                executor.execute(invocation, environment.binding)
        finally:
            release.set()
        assert first.result(timeout=5).result == {"value": 1}
    replay = executor.execute(invocation, environment.binding)
    assert replay.receipt.replayed is True
    assert calls == [1]


class _ScriptedProvider:
    def __init__(self, route: ModelRoute, responses):
        self.route = route
        self.responses = list(responses)
        self.requests: list[ModelRequest] = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        del cancellation
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        content, tool_calls = response
        if on_stream_event is not None:
            on_stream_event(ModelStreamEvent(1, "content.delta", delta=content))
        started_at_ns = time.time_ns()
        material = json.dumps(
            {
                "content": content,
                "tool_calls": [item.as_dict() for item in tool_calls],
            },
            sort_keys=True,
        ).encode()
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
            started_at_ns=started_at_ns,
            completed_at_ns=started_at_ns + 1,
            latency_ms=0.001,
            time_to_first_token_ms=0.001,
            stream_event_count=1,
            response_sha256=hashlib.sha256(material).hexdigest(),
            tool_calls=tuple(tool_calls),
        )


def _turn_runner(
    environment: _Environment,
    provider: _ScriptedProvider,
    registry: MediatedToolRegistry | None = None,
    *,
    max_turns: int = 8,
):
    composition = compose_mediated_harness_operation(
        provider,
        environment.graph,
        environment.broker,
        environment.binding,
        MediatedModelToolWorkload(
            "operation-tool-1",
            "tool-workload-1",
            1,
            environment.lease_id,
            environment.fencing_token,
        ),
        workspace_root=environment.root,
        registry=default_mediated_tool_registry() if registry is None else registry,
        max_turns=max_turns,
    )
    return composition.runner, composition.executor


def test_catalog_is_stable_filtered_and_exposes_exact_schema(tmp_path: Path):
    environment = _environment(tmp_path)
    registry = default_mediated_tool_registry()
    manifest = registry.manifest(environment.binding)
    analysis_binding = default_harness_routing_policy().bind(
        "operation.repository-analysis.worker",
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )

    assert manifest["catalog_sha256"] == registry.catalog_sha256
    assert [item["tool_id"] for item in manifest["tools"]] == [
        "repository.file_hash",
        "repository.local_ref_audit",
        "repository.manifest",
        "repository.read_range",
        "repository.search",
    ]
    assert registry.manifest(analysis_binding)["tools"] == []
    definition = registry.schema("repository.file_hash", environment.binding)
    assert definition["argument_schema"]["additionalProperties"] is False
    manifest_definition = registry.schema("repository.manifest", environment.binding)
    assert manifest_definition["required_skill_ids"] == ["repository.tool-inspect"]
    assert manifest_definition["argument_schema"]["properties"]["max_files"] == {
        "type": "integer",
        "description": "Maximum regular files to observe.",
        "minimum": 1,
        "maximum": 4096,
    }
    assert manifest_definition["argument_schema"]["properties"]["max_depth"][
        "maximum"
    ] == 12
    assert manifest_definition["argument_schema"]["properties"]["include_hidden"] == {
        "type": "boolean",
        "description": (
            "Include hidden files and directories; dependency and cache trees "
            "remain excluded."
        ),
    }
    local_ref_definition = registry.schema(
        "repository.local_ref_audit", environment.binding
    )
    assert local_ref_definition["required_authorities"] == [
        "repository.read",
        "tool.invoke",
    ]
    assert local_ref_definition["required_skill_ids"] == ["repository.tool-inspect"]
    assert local_ref_definition["argument_schema"]["properties"]["max_files"] == {
        "type": "integer",
        "description": "Maximum regular files to observe.",
        "minimum": 1,
        "maximum": 500,
    }
    search_definition = registry.schema("repository.search", environment.binding)
    assert search_definition["version"] == "1.1.0"
    assert search_definition["argument_schema"]["properties"]["mode"]["enum"] == [
        "literal",
        "safe_regex_v1",
    ]
    with pytest.raises(MediatedToolPermissionDenied):
        registry.schema("repository.file_hash", analysis_binding)
    with pytest.raises(MediatedToolPermissionDenied):
        registry.schema("repository.local_ref_audit", analysis_binding)
    with pytest.raises(MediatedToolPermissionDenied):
        registry.schema("repository.manifest", analysis_binding)
    Draft202012Validator(_schema("mediated-tool-definition.schema.json")).validate(
        definition
    )


def test_model_tool_discovery_is_routing_scoped_and_paged(tmp_path: Path):
    environment = _environment(tmp_path)
    registry = default_mediated_tool_registry(include_model_discovery=True)
    executor = _executor(environment, registry)

    page = executor.execute(
        environment.invocation(
            "tool-call-catalog-page",
            tool_id="tool.catalog_page",
            arguments={"offset": 0, "limit": 2, "query": "repository"},
        ),
        environment.binding,
    ).result
    assert page["match_count"] == 5
    assert len(page["tools"]) == 2
    assert page["next_offset"] == 2
    assert all(item["tool_id"].startswith("repository.") for item in page["tools"])

    schema = executor.execute(
        environment.invocation(
            "tool-call-exact-schema",
            tool_id="tool.schema",
            arguments={"tool_id": "repository.search"},
        ),
        environment.binding,
    ).result
    assert schema["catalog_sha256"] == registry.catalog_sha256
    assert schema["tool"]["tool_id"] == "repository.search"
    assert schema["tool"]["argument_schema"]["additionalProperties"] is False


def _large_visible_registry(count: int = 48) -> MediatedToolRegistry:
    registry = MediatedToolRegistry()
    for index in range(count):
        registry.register(
            MediatedToolDefinition(
                tool_id=f"fixture.tool_{index:03d}",
                version="1.0.0",
                description=f"Inspect bounded fixture capability {index:03d}.",
                category="fixture",
                effect="read_only",
                required_authorities=("repository.read", "tool.invoke"),
                required_skill_ids=("repository.tool-inspect",),
                argument_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {},
                    "required": [],
                },
                approval_required=False,
                max_result_bytes=4096,
            ),
            lambda _context, _arguments, index=index: {"index": index},
        )
    registry.seal()
    return registry


@pytest.mark.parametrize(
    ("context_tokens", "expected_count"),
    ((32_768, 16), (65_536, 20)),
)
def test_model_tool_page_uses_tq_context_ladder_and_preserves_answer_room(
    tmp_path: Path,
    context_tokens: int,
    expected_count: int,
):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    provider.context_tokens = context_tokens
    runner, _executor_value = _turn_runner(
        environment,
        provider,
        _large_visible_registry(),
    )
    request = ModelRequest(
        "request-context-tool-page",
        (ModelMessage("user", "Inspect the relevant bounded capability."),),
        max_output_tokens=4096,
        stream=False,
    )

    definitions, _bindings, visibility = runner._turn_catalog(
        request,
        request.messages,
        set(),
    )

    assert len(definitions) == expected_count
    assert visibility["advertised_tool_count"] == expected_count
    assert visibility["catalog_tool_count"] == 48
    assert visibility["hidden_tool_count"] == 48 - expected_count
    assert visibility["final_answer_reserve_tokens"] == 4096
    assert visibility["schema_bytes"] <= visibility["schema_budget_bytes"]


@pytest.mark.parametrize('discovery_version,lookup', [
    (1, 'repository.search'), (2, 'repository.search'),
    (3, 'repository.search'), (3, 'repository_search'),
])
def test_hidden_tool_schema_is_promoted_before_execution(tmp_path: Path, discovery_version, lookup):
    environment = _environment(tmp_path)
    route = environment.binding.route
    provider = _ScriptedProvider(
        route,
        [
            (
                "",
                (
                    ModelToolCall(
                        "call-schema",
                        "tool_schema",
                        {"tool_id": lookup},
                    ),
                ),
            ),
            (
                "",
                (
                    ModelToolCall(
                        "call-search",
                        "repository_search",
                        {"query": "Agent Rocko", "max_results": 5},
                    ),
                ),
            ),
            ("promotion complete", ()),
        ],
    )
    provider.context_tokens = 4_096
    registry = default_mediated_tool_registry(
        include_model_discovery=True, discovery_version=discovery_version)
    runner, _executor_value = _turn_runner(environment, provider, registry)
    request = ModelRequest(
        "request-schema-promotion",
        (ModelMessage("user", "Use the capability I name after discovery."),),
        max_output_tokens=512,
        stream=False,
    )

    outcome = runner.run(request)

    assert outcome.final_result.content == "promotion complete"
    assert "repository_search" not in {
        item.name for item in provider.requests[0].tools
    }
    assert "repository_search" in {
        item.name for item in provider.requests[1].tools
    }
    assert outcome.tool_call_count == 2
    assert runner.last_tool_visibility["context_tokens"] == 4_096
    assert runner.last_tool_visibility["final_answer_reserve_tokens"] == 512
    replay = runner.run(request)
    assert replay.replayed and replay.final_result.content == outcome.final_result.content
    assert len(provider.requests) == 3


def test_multi_turn_stream_is_contiguous_across_provider_sequence_resets(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(
        environment.binding.route,
        [
            (
                "",
                (
                    ModelToolCall(
                        "call-search",
                        "repository_search",
                        {"query": "Agent Rocko", "max_results": 5},
                    ),
                ),
            ),
            ("stream complete", ()),
        ],
    )
    runner, _executor_value = _turn_runner(environment, provider)
    request = ModelRequest(
        "request-contiguous-multi-turn-stream",
        (ModelMessage("user", "Search, then answer."),),
        max_output_tokens=512,
        stream=True,
    )
    events: list[ModelStreamEvent] = []

    outcome = runner.run(request, on_stream_event=events.append)

    assert outcome.final_result.content == "stream complete"
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    assert [event.delta for event in events if event.event_type == "content.delta"] == ["", "stream complete"]
    model_events = [event.activity for event in events if event.activity and event.activity["kind"] == "model"]
    assert model_events and all("\u00c2\u00b7" not in event["label"] for event in model_events)
    assert any(event["label"] == "Model \u00b7 step 1" for event in model_events)
    tool_events = [event.activity for event in events if event.activity and event.activity["kind"] == "tool"]
    assert [event["status"] for event in tool_events] == ["running", "completed"]
    assert tool_events[0]["activity_id"] == tool_events[1]["activity_id"]
    assert tool_events[0]["label"] == "repository.search"
    assert "receipt" in tool_events[1]["detail"]


def test_reasoning_only_terminal_provider_result_fails_with_clear_code(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    # One bounded retry is part of the saved policy; exhaust it before asserting
    # the terminal error, rather than exhausting the fake provider's script.
    provider = _ScriptedProvider(environment.binding.route, [("", ()), ("", ())])
    runner, _executor_value = _turn_runner(environment, provider)
    request = ModelRequest(
        "request-empty-terminal-result",
        (ModelMessage("user", "Return a visible answer."),),
        max_output_tokens=512,
        stream=True,
    )

    with pytest.raises(ModelProviderError) as captured:
        runner.run(request, on_stream_event=lambda _event: None)

    assert captured.value.code == "empty_response"
    assert len(provider.requests) == 2
    assert str(captured.value) == (
        "provider completed without visible content or a tool call"
    )


def test_native_agent_runtime_owns_tools_and_compaction(tmp_path: Path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    provider.native_tool_owner = True
    provider.context_tokens = None
    runner, _executor_value = _turn_runner(
        environment,
        provider,
        default_mediated_tool_registry(include_model_discovery=True),
    )
    request = ModelRequest(
        "request-native-tool-owner",
        (ModelMessage("user", "Inspect the workspace with native tools."),),
        stream=False,
    )

    definitions, bindings, visibility = runner._turn_catalog(
        request,
        request.messages,
        set(),
    )

    assert definitions == ()
    assert dict(bindings) == {}
    assert visibility["tool_surface_owner"] == "native_harness"
    assert visibility["native_tools_external"] is True
    assert visibility["advertised_tool_count"] == 0
    assert (
        mediated_tool_schema_reservation_bytes(provider, max_output_tokens=1024)
        == 0
    )


@pytest.mark.skipif(sys.platform != "linux", reason="Native CLI process containment requires Linux")
@pytest.mark.parametrize("provider_kind", ["codex", "grok"])
def test_native_cli_application_tool_disclosure_and_exact_approval_resume(
    tmp_path: Path, monkeypatch, provider_kind,
):
    import agent_rocko.native_cli_provider as native

    environment = _environment(tmp_path)
    adapter_type = native.CodexCliModelAdapter if provider_kind == "codex" else native.GrokCliModelAdapter
    provider = adapter_type(
        executable=sys.executable, workspace_root=environment.root,
        scratch_root=environment.root,
    )
    environment = replace(environment, binding=default_harness_routing_policy().bind(
        "operation.repository-tool.worker", provider.route,
        core_system_prompt=CORE_SYSTEM_PROMPT,
    ))
    prompts = []
    effects = []

    def child_result(command, **kwargs):
        raw = kwargs["stdin_bytes"]
        if not raw:
            raw = Path(command[command.index("--prompt-file") + 1]).read_bytes()
        prompt = json.loads(raw)
        if provider_kind == "grok":
            prompt = json.loads(prompt["content"][0]["text"])
        prompts.append(prompt)
        tools = {tool["name"] for tool in prompt.get("tools", [])}
        assert "fixture_operation" in tools, "AR hid the application tool from the native CLI"
        if len(prompts) == 1:
            response = {"type":"tool_calls", "calls":[{
                "call_id":"native-effect-one", "name":"fixture_operation",
                "arguments":{"value":5},
            }]}
            if provider_kind == "grok":
                response["content"] = ""
            content = json.dumps(response)
        else:
            assert any(message["role"] == "tool" for message in prompt["messages"])
            response = {"type":"assistant", "content":"Approved effect completed."}
            if provider_kind == "grok":
                response["calls"] = []
            content = json.dumps(response)
        envelope = (
            {"type":"item.completed", "item":{"type":"agent_message", "text":content}}
            if provider_kind == "codex" else {"content":content, "stopReason":"stop"}
        )
        output = json.dumps(envelope).encode() + b"\n"
        if provider_kind == "codex":
            output += b'{"type":"turn.completed"}\n'
        return native._CapturedProcess(
            returncode=0, stdout=output, stderr=b"",
            stdout_lines=tuple((line, 2_000_000 + index) for index, line in enumerate(output.splitlines())),
            started_at_ns=1, completed_at_ns=2,
            started_monotonic_ns=1_000_000, completed_monotonic_ns=3_000_000,
        )

    monkeypatch.setattr(native, "_run_bounded_process", child_result)

    def apply_effect(_context, arguments):
        effects.append(arguments["value"])
        return {"accepted":arguments["value"]}

    runner, executor = _turn_runner(
        environment, provider, _fixture_registry(apply_effect, effect="workspace_write"),
    )
    request = ModelRequest(
        "native-application-approval", (ModelMessage("user", "Run the approved fixture."),),
        max_output_tokens=512, stream=False,
    )
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        runner.run(request)
    assert effects == [] and len(prompts) == 1
    now = time.time_ns()
    approval = MediatedToolApproval(
        "native-application-approval", pending.value.invocation.invocation_sha256,
        "operator-test", now-1_000_000, now+10_000_000_000,
    )
    executor.approve(pending.value.invocation, environment.binding, approval)
    outcome = runner.run(request)
    assert effects == [5] and len(prompts) == 2
    assert outcome.final_result.content == "Approved effect completed."
    assert outcome.tool_receipts[0].approval_id == approval.approval_id
    replay = runner.run(request)
    assert replay.replayed and effects == [5] and len(prompts) == 2
    assert not list(environment.root.glob("agent-rocko-grok-*.json"))


def test_raw_provider_schema_reservation_tracks_context_not_full_catalog(tmp_path: Path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    provider.context_tokens = 32_768

    reserved = mediated_tool_schema_reservation_bytes(
        provider,
        max_output_tokens=4096,
    )

    assert reserved == int(32_768 * 3 * 0.14)
    assert reserved < 192 * 1024


def test_approved_self_build_tool_seals_candidate_without_editing_source(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    policy = SelfBuildEffectPolicy(
        1,
        "policy-mediated-self-build",
        ("sample.txt",),
        ("artifact.write", "candidate.read", "candidate.write"),
        (),
        False,
        10,
        100_000,
        20_000,
    )
    assembler = SelfBuildWorkspaceAssembler(
        environment.root,
        tmp_path / "self-build-state",
        policy=policy,
    )
    preparer = MediatedSelfBuildCandidatePreparer(
        assembler,
        "capsule-self-build-worker",
        "build-base-mediated",
        "a" * 64,
        SelfBuildSbom(1, "sbom-mediated", "b" * 64, ()),
        ("check-unit",),
    )
    registry = default_mediated_tool_registry(self_build_preparer=preparer)
    binding = _self_build_contract_test_policy().bind(
        SELF_BUILD_TEST_PHASE,
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    environment = replace(environment, binding=binding)
    executor = _executor(environment, registry)
    before = (environment.root / "sample.txt").read_bytes()
    replacement = "Agent Rocko mediated self-build\n"
    arguments = {
        "path": "sample.txt",
        "action": "replace",
        "expected_base_tree_sha256": assembler.inspect_base().tree_sha256,
        "expected_before_sha256": hashlib.sha256(before).hexdigest(),
        "expected_after_sha256": hashlib.sha256(replacement.encode()).hexdigest(),
        "after_content": replacement,
    }
    invocation = environment.invocation(
        "tool-call-self-build-candidate",
        tool_id="repository.prepare_candidate_file",
        arguments=arguments,
    )

    assert [
        item["tool_id"] for item in registry.manifest(binding)["tools"]
    ] == [
        "repository.file_hash",
        "repository.local_ref_audit",
        "repository.manifest",
        "repository.prepare_candidate_file",
        "repository.read_range",
        "repository.search",
        "repository.self_build_status",
    ]
    read_binding = default_harness_routing_policy().bind(
        "operation.repository-tool.worker",
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    assert "repository.prepare_candidate_file" not in {
        item["tool_id"] for item in registry.manifest(read_binding)["tools"]
    }
    status = executor.execute(
        environment.invocation(
            "tool-call-self-build-status",
            tool_id="repository.self_build_status",
            arguments={},
        ),
        binding,
    )
    assert status.result["base_tree_sha256"] == arguments[
        "expected_base_tree_sha256"
    ]
    assert status.result["candidate_only"] is True
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, binding)
    assert (environment.root / "sample.txt").read_bytes() == before
    assert not tuple(assembler.candidate_root.iterdir())

    now_ns = time.time_ns()
    approval = MediatedToolApproval(
        "approval-self-build-candidate",
        invocation.invocation_sha256,
        "operator-test",
        now_ns - 1_000_000,
        now_ns + 10_000_000_000,
    )
    executor.approve(invocation, binding, approval)
    outcome = executor.execute(invocation, binding)
    replay = executor.execute(invocation, binding)

    assert outcome.receipt.status == "succeeded"
    assert outcome.receipt.approval_id == approval.approval_id
    assert replay.receipt.replayed
    assert replay.result == outcome.result
    assert outcome.result["promotion_performed"] is False
    assert outcome.result["source_repository_unchanged"] is True
    assert (environment.root / "sample.txt").read_bytes() == before
    immutable = assembler.build_root / outcome.result["candidate_tree_sha256"]
    assert immutable.is_dir()
    assert (immutable / "sample.txt").read_text(encoding="utf-8") == replacement


@pytest.mark.parametrize("patch_large_file", [False, True])
def test_approved_multi_file_plan_is_registered_only_for_self_build_workers(
    tmp_path: Path, patch_large_file: bool,
):
    environment = _environment(tmp_path)
    candidate_source = environment.root / "candidate"
    candidate_source.mkdir()
    source = ("padding\n" * 800 if patch_large_file else "") + "Agent Rocko\n"
    (candidate_source / "sample.txt").write_text(source, encoding="utf-8", newline="\n")
    policy = SelfBuildEffectPolicy(
        1,
        "policy-mediated-self-build-plan",
        ("candidate",),
        (
            "artifact.write",
            "candidate.process",
            "candidate.read",
            "candidate.write",
        ),
        ("python",),
        False,
        10,
        100_000,
        20_000,
    )
    assembler = SelfBuildWorkspaceAssembler(
        environment.root,
        tmp_path / "self-build-plan-state",
        policy=policy,
    )
    templates = {
        "template-static": SelfBuildQualificationSpec(
            1,
            "check-static",
            "independent-static-evaluator",
            "python",
            ("-c", "pass"),
            None,
            5,
        ),
        "template-unit": SelfBuildQualificationSpec(
            1,
            "check-unit",
            "independent-unit-evaluator",
            "python",
            ("-c", "pass"),
            None,
            5,
        ),
    }
    preparer = MediatedSelfBuildCandidatePreparer(
        assembler,
        "capsule-self-build-worker",
        "build-base-mediated",
        "a" * 64,
        SelfBuildSbom(1, "sbom-mediated-plan", "b" * 64, ()),
        ("check-static", "check-unit"),
        templates,
    )
    registry = default_mediated_tool_registry(self_build_preparer=preparer)
    binding = _self_build_contract_test_policy().bind(
        SELF_BUILD_TEST_PHASE,
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    environment = replace(environment, binding=binding)
    executor = _executor(environment, registry)
    before = (candidate_source / "sample.txt").read_bytes()
    replacement = source.replace("Agent Rocko", "Agent Rocko bounded plan")
    added = "second candidate file\n"
    arguments = {
        "expected_base_tree_sha256": assembler.inspect_base().tree_sha256,
        "changes": [
            {
                "path": "candidate/sample.txt",
                "action": "replace",
                "expected_before_sha256": hashlib.sha256(before).hexdigest(),
                "expected_after_sha256": hashlib.sha256(replacement.encode()).hexdigest(),
                "after_content": replacement,
            },
            {
                "path": "candidate/added.txt",
                "action": "add",
                "expected_after_sha256": hashlib.sha256(added.encode()).hexdigest(),
                "after_content": added,
            },
        ],
        "qualification_checks": [
            {
                "check_id": "check-static",
                "template_id": "template-static",
                "depends_on_check_ids": [],
            },
            {
                "check_id": "check-unit",
                "template_id": "template-unit",
                "depends_on_check_ids": ["check-static"],
            },
        ],
    }
    if patch_large_file:
        assert len(before) > 4096
        arguments["changes"][0] = {
            "path": "candidate/sample.txt", "action": "patch",
            "expected_before_sha256": hashlib.sha256(before).hexdigest(),
            "edits": [{"old": "Agent Rocko", "new": "Agent Rocko bounded plan"}],
        }
    invocation = environment.invocation(
        "tool-call-self-build-plan",
        tool_id="repository.prepare_candidate_plan",
        tool_version="1.1.0",
        arguments=arguments,
    )

    self_build_tools = {
        item["tool_id"] for item in registry.manifest(binding)["tools"]
    }
    assert "repository.prepare_candidate_plan" in self_build_tools
    read_binding = default_harness_routing_policy().bind(
        "operation.repository-tool.worker",
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "test-model"),
        core_system_prompt=CORE_SYSTEM_PROMPT,
    )
    assert "repository.prepare_candidate_plan" not in {
        item["tool_id"] for item in registry.manifest(read_binding)["tools"]
    }
    Draft202012Validator(_schema("mediated-tool-definition.schema.json")).validate(
        registry.schema("repository.prepare_candidate_plan", binding)
    )
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, binding)
    assert not tuple(assembler.candidate_root.iterdir())

    now_ns = time.time_ns()
    approval = MediatedToolApproval(
        "approval-self-build-plan",
        invocation.invocation_sha256,
        "operator-test",
        now_ns - 1_000_000,
        now_ns + 10_000_000_000,
    )
    executor.approve(invocation, binding, approval)
    outcome = executor.execute(invocation, binding)

    assert outcome.receipt.status == "succeeded"
    assert outcome.result["change_count"] == 2
    assert outcome.result["candidate_plan"]["changes"] == outcome.result["changes"]
    assert outcome.result["qualification_execution_performed"] is False
    assert outcome.result["review_performed"] is False
    assert outcome.result["promotion_performed"] is False
    assert (candidate_source / "sample.txt").read_bytes() == before
    assert not (candidate_source / "added.txt").exists()
    immutable = assembler.build_root / outcome.result["candidate_tree_sha256"]
    assert (immutable / "candidate/sample.txt").read_text(
        encoding="utf-8"
    ) == replacement
    assert (immutable / "candidate/added.txt").read_text(encoding="utf-8") == added


def test_an_approval_pause_logs_its_tool_and_action(tmp_path: Path):
    # Source176 (P173L): a call that stops for a person writes one paused event; one a grant approves writes none.
    class Authority:
        def __init__(self, approve):
            self.approve = approve

        def authorize(self, invocation, previous=None):
            if not self.approve:
                return None
            now_ns = time.time_ns()
            return MediatedToolApproval(f"approval-{invocation.invocation_id}", invocation.invocation_sha256,
                                        "grant-test", now_ns - 1_000_000, now_ns + 10_000_000_000)

    def paused_rows(log):
        return [row for row in log.tail(limit=20) if row["event_type"] == "harness.tool.approval.paused"]

    for index, (authority, task_grant) in enumerate(((None, False), (Authority(False), True))):
        environment = _environment(tmp_path / str(index))
        debug_log = OperationDebugLog(tmp_path / str(index) / "logs")
        executor = _executor(environment, _fixture_registry(lambda _c, a: a, effect="workspace_write"),
                             debug_log=debug_log)
        executor.task_approval_authority = authority
        invocation = environment.invocation("tool-call-paused", tool_id="fixture.operation", arguments={"value": 2})
        with pytest.raises(MediatedToolApprovalRequired):
            executor.execute(invocation, environment.binding)
        paused = paused_rows(debug_log)
        assert [row["details"] for row in paused] == [
            {"tool_id": "fixture.operation", "action": None, "task_grant": task_grant}]
        assert paused[0]["correlation"]["operation_id"] == "operation-tool-1"
    environment = _environment(tmp_path / "granted")
    debug_log = OperationDebugLog(tmp_path / "granted" / "logs")
    executor = _executor(environment, _fixture_registry(lambda _c, a: a, effect="workspace_write"), debug_log=debug_log)
    executor.task_approval_authority = Authority(True)
    invocation = environment.invocation("tool-call-granted", tool_id="fixture.operation", arguments={"value": 3})
    assert executor.execute(invocation, environment.binding).receipt.status == "succeeded"
    assert paused_rows(debug_log) == []
    assert "harness.tool.approval.required" in [row["event_type"] for row in debug_log.tail(limit=20)]


@pytest.mark.parametrize("arguments,action", [
    ({"payload_json": json.dumps({"action": "checkpoint_capture", "selected_paths": ["a"]})}, "checkpoint_capture"),
    ({"payload": {"action": "promotion_prepare"}}, "promotion_prepare"),
    ({"payload_json": "{not json"}, None),
    ({"payload_json": json.dumps(["checkpoint_capture"])}, None),
    ({"payload": {"action": 7}}, None),
    ({"payload": {"action": "x" * 200}}, "x" * 80),
    ({"path": "sample.txt"}, None),
    ("not a mapping", None),
])
def test_the_paused_action_is_read_from_either_payload_form(arguments, action):
    from agent_rocko.mediated_tool_execution import _approval_action
    assert _approval_action(arguments) == action


def test_file_hash_succeeds_once_replays_receipt_and_logs_every_boundary(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    debug_log = OperationDebugLog(tmp_path / "logs")
    executor = _executor(environment, debug_log=debug_log)
    invocation = environment.invocation("tool-call-success")

    first = executor.execute(invocation, environment.binding)
    replay = executor.execute(invocation, environment.binding)

    sample_bytes = (environment.root / "sample.txt").read_bytes()
    expected = hashlib.sha256(sample_bytes).hexdigest()
    assert first.result["sha256"] == expected
    assert first.result["size_bytes"] == len(sample_bytes)
    assert first.receipt.status == "succeeded"
    assert first.receipt.replayed is False
    assert replay.receipt.replayed is True
    assert replay.result == first.result
    assert replay.receipt.terminal_event_hash == first.receipt.terminal_event_hash
    event_types = [
        event.event_type
        for event in executor._events(invocation.invocation_id)  # noqa: SLF001
    ]
    assert event_types == ["mediated_tool.prepared", "mediated_tool.succeeded"]
    assert environment.event_store.verify_stream(environment.graph.stream_id)[0] >= 5
    log_rows = debug_log.tail(limit=10)
    log_types = [item["event_type"] for item in log_rows]
    assert log_types[-2:] == ["harness.tool.prepared", "harness.tool.succeeded"]
    # Source141: the log names the file a read-only tool read.
    assert log_rows[-2]["details"]["path"] == "sample.txt"
    assert "offset" not in log_rows[-2]["details"]  # file_hash takes no page.
    Draft202012Validator(_schema("mediated-tool-invocation.schema.json")).validate(
        invocation.as_dict()
    )
    Draft202012Validator(_schema("mediated-tool-receipt.schema.json")).validate(
        first.receipt.as_dict()
    )


def test_read_range_returns_exact_utf8_lines_and_replays(tmp_path: Path):
    environment = _environment(tmp_path)
    nested = environment.root / "nested"
    nested.mkdir()
    document = nested / "document.txt"
    document.write_bytes(b"zero\none\ntwo\nthree\n")
    debug_log = OperationDebugLog(tmp_path / "logs")
    executor = _executor(environment, debug_log=debug_log)
    invocation = environment.invocation(
        "tool-call-read-range",
        tool_id="repository.read_range",
        arguments={"path": "nested/document.txt", "start_line": 2, "line_count": 2},
    )

    first = executor.execute(invocation, environment.binding)
    replay = executor.execute(invocation, environment.binding)

    assert first.result == {
        "schema_version": "1.0.0",
        "path": "nested/document.txt",
        "start_line": 2,
        "end_line": 3,
        "line_count": 2,
        "eof": False,
        "next_start_line": 4,
        "content": "one\ntwo\n",
        "content_sha256": hashlib.sha256(b"one\ntwo\n").hexdigest(),
    }
    assert replay.result == first.result
    assert replay.receipt.replayed is True
    # Source142: the log names the page a read-only tool read.
    prepared = [row["details"] for row in debug_log.tail(limit=10) if row["event_type"] == "harness.tool.prepared"]
    assert [(row["path"], row["start_line"], row["line_count"]) for row in prepared] == [("nested/document.txt", 2, 2)]


def test_read_range_refuses_oversize_content_and_non_utf8(tmp_path: Path):
    environment = _environment(tmp_path)
    (environment.root / "long.txt").write_text(
        "x" * (MAX_REPOSITORY_READ_CONTENT_BYTES + 1),
        encoding="utf-8",
    )
    (environment.root / "binary.txt").write_bytes(b"\xff\xfe")
    executor = _executor(environment)

    for invocation_id, path in (
        ("tool-call-read-too-large", "long.txt"),
        ("tool-call-read-non-utf8", "binary.txt"),
    ):
        with pytest.raises(MediatedToolExecutionError) as error:
            executor.execute(
                environment.invocation(
                    invocation_id,
                    tool_id="repository.read_range",
                    arguments={"path": path, "start_line": 1, "line_count": 1},
                ),
                environment.binding,
            )
        assert error.value.receipt is not None
        assert error.value.receipt.status == "failed"


def test_repository_manifest_is_deterministic_content_free_and_donor_equivalent(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    nested = environment.root / "nested"
    nested.mkdir()
    (environment.root / "index.html").write_bytes(b"h" * 10)
    (environment.root / "app.js").write_bytes(b"j" * 20)
    (nested / "more.js").write_bytes(b"m" * 30)
    executor = _executor(environment)
    arguments = {"path": ".", "max_files": 10, "max_depth": 2}

    first = executor.execute(
        environment.invocation(
            "tool-call-manifest-first",
            tool_id="repository.manifest",
            arguments=arguments,
        ),
        environment.binding,
    )
    second = executor.execute(
        environment.invocation(
            "tool-call-manifest-second",
            tool_id="repository.manifest",
            arguments=arguments,
        ),
        environment.binding,
    )

    assert second.result == first.result
    sample_size = (environment.root / "sample.txt").stat().st_size
    assert first.result == {
        "schema_version": "1.0.0",
        "path": ".",
        "max_files": 10,
        "max_depth": 2,
        "include_hidden": False,
        "observed_file_count": 4,
        "observed_directory_count": 2,
        "extension_counts": {".html": 1, ".js": 2, ".txt": 1},
        "extension_counts_truncated": False,
        "omitted_extension_count": 0,
        "omitted_extension_file_count": 0,
        "sample_files": (
            "app.js",
            "index.html",
            "nested/more.js",
            "sample.txt",
        ),
        "sample_truncated": False,
        "largest": (
            {"path": "nested/more.js", "size_bytes": 30},
            {"path": "app.js", "size_bytes": 20},
            {"path": "sample.txt", "size_bytes": sample_size},
            {"path": "index.html", "size_bytes": 10},
        ),
        "largest_truncated": False,
        "skipped_symlinks": 0,
        "skipped_special": 0,
        "skipped_hidden": 0,
        "skipped_ignored_directories": 0,
        "coverage_complete": True,
        "truncated": False,
    }
    serialized = repr(first.result)
    assert str(environment.root) not in serialized
    assert "Agent Rocko" not in serialized


def test_repository_manifest_reports_exact_file_and_depth_truncation(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    nested = environment.root / "nested"
    deep = nested / "deep"
    deep.mkdir(parents=True)
    (environment.root / "a.txt").write_bytes(b"a")
    (nested / "b.txt").write_bytes(b"b")
    (deep / "c.txt").write_bytes(b"c")
    executor = _executor(environment)

    file_limited = executor.execute(
        environment.invocation(
            "tool-call-manifest-file-limit",
            tool_id="repository.manifest",
            arguments={"path": ".", "max_files": 1, "max_depth": 12},
        ),
        environment.binding,
    ).result
    depth_limited = executor.execute(
        environment.invocation(
            "tool-call-manifest-depth-limit",
            tool_id="repository.manifest",
            arguments={"path": ".", "max_files": 10, "max_depth": 0},
        ),
        environment.binding,
    ).result

    assert file_limited["observed_file_count"] == 1
    assert file_limited["coverage_complete"] is False
    assert file_limited["truncated"] is True
    assert depth_limited["observed_directory_count"] == 1
    assert depth_limited["sample_files"] == ("a.txt", "sample.txt")
    assert depth_limited["coverage_complete"] is False
    assert depth_limited["truncated"] is True
    assert all(not path.startswith("nested/") for path in depth_limited["sample_files"])


def test_repository_manifest_filters_hidden_and_dependency_trees_by_default(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    (environment.root / ".private.txt").write_text("private", encoding="utf-8")
    ignored = environment.root / ".git"
    ignored.mkdir()
    (ignored / "index").write_text("internal", encoding="utf-8")
    executor = _executor(environment)
    arguments = {"path": ".", "max_files": 10, "max_depth": 2}

    filtered = executor.execute(
        environment.invocation(
            "tool-call-manifest-hidden-filtered",
            tool_id="repository.manifest",
            arguments=arguments,
        ),
        environment.binding,
    ).result
    included = executor.execute(
        environment.invocation(
            "tool-call-manifest-hidden-included",
            tool_id="repository.manifest",
            arguments={**arguments, "include_hidden": True},
        ),
        environment.binding,
    ).result

    assert ".private.txt" not in filtered["sample_files"]
    assert filtered["skipped_hidden"] == 1
    assert filtered["skipped_ignored_directories"] == 1
    assert ".private.txt" in included["sample_files"]
    assert included["skipped_hidden"] == 0
    assert included["skipped_ignored_directories"] == 1
    assert all(not path.startswith(".git/") for path in included["sample_files"])


def test_repository_manifest_skips_links_and_specials_and_rejects_unsafe_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    target = environment.root / "target.txt"
    target.write_bytes(b"target")
    special = environment.root / "special.node"
    special.write_bytes(b"not-read")
    reparse_directory = environment.root / "reparse-directory"
    reparse_directory.mkdir()
    hardlink = environment.root / "hardlinked.txt"
    outside_hardlink = tmp_path / "outside-hardlink.txt"
    outside_hardlink.write_bytes(b"outside")
    try:
        os.link(outside_hardlink, hardlink)
        hardlink_created = True
    except OSError:
        hardlink_created = False
    link = environment.root / "linked.txt"
    try:
        link.symlink_to(target)
        symlink_created = True
    except OSError:
        symlink_created = False
    original_lstat = Path.lstat

    class _ReparseStat:
        def __init__(self, observed: os.stat_result):
            self._observed = observed
            self.st_file_attributes = 0x00000400

        def __getattr__(self, name: str):
            return getattr(self._observed, name)

    def classified_lstat(path: Path):
        observed = original_lstat(path)
        if path == reparse_directory:
            return _ReparseStat(observed)
        if path == special:
            fields = list(observed)
            fields[0] = stat.S_IFIFO | stat.S_IRUSR | stat.S_IWUSR
            return os.stat_result(fields)
        return observed

    monkeypatch.setattr(Path, "lstat", classified_lstat)
    executor = _executor(environment)
    result = executor.execute(
        environment.invocation(
            "tool-call-manifest-specials",
            tool_id="repository.manifest",
            arguments={"path": ".", "max_files": 10, "max_depth": 2},
        ),
        environment.binding,
    ).result

    assert result["skipped_symlinks"] == int(symlink_created) + 1
    assert result["skipped_special"] == 1 + int(hardlink_created)
    assert "special.node" not in result["sample_files"]
    assert "linked.txt" not in result["sample_files"]
    assert "hardlinked.txt" not in result["sample_files"]
    assert all(
        not path.startswith("reparse-directory/") for path in result["sample_files"]
    )

    unsafe_roots = [
        ("tool-call-manifest-traversal", "../"),
        ("tool-call-manifest-reparse-root", "reparse-directory"),
    ]
    if symlink_created:
        unsafe_roots.append(("tool-call-manifest-link-root", "linked.txt"))
    for invocation_id, path in unsafe_roots:
        with pytest.raises(MediatedToolExecutionError) as error:
            executor.execute(
                environment.invocation(
                    invocation_id,
                    tool_id="repository.manifest",
                    arguments={"path": path, "max_files": 10, "max_depth": 2},
                ),
                environment.binding,
            )
        assert error.value.receipt is not None
        assert error.value.receipt.status == "failed"


def test_repository_manifest_fails_on_stable_snapshot_identity_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    drifting_file = environment.root / "drift.txt"
    drifting_file.write_bytes(b"before")
    original_verify = mediated_tool_builtin._verify_stable  # noqa: SLF001
    drifted = False

    def drift_before_verify(target: Path, before: os.stat_result, *, kind: str):
        nonlocal drifted
        if kind == "file" and target == drifting_file and not drifted:
            drifted = True
            target.write_bytes(b"changed-size")
        return original_verify(target, before, kind=kind)

    monkeypatch.setattr(
        mediated_tool_builtin,
        "_verify_stable",
        drift_before_verify,
    )
    executor = _executor(environment)

    with pytest.raises(MediatedToolExecutionError) as error:
        executor.execute(
            environment.invocation(
                "tool-call-manifest-drift",
                tool_id="repository.manifest",
                arguments={"path": ".", "max_files": 10, "max_depth": 2},
            ),
            environment.binding,
        )
    assert drifted is True
    assert error.value.receipt is not None
    assert error.value.receipt.status == "failed"


def test_repository_manifest_and_search_enforce_total_entry_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    (environment.root / "a.txt").write_text("needle\n", encoding="utf-8")
    (environment.root / "b.txt").write_text("needle\n", encoding="utf-8")
    monkeypatch.setattr(mediated_tool_builtin, "MAX_REPOSITORY_SEARCH_ENTRIES", 2)
    executor = _executor(environment)

    manifest = executor.execute(
        environment.invocation(
            "tool-call-manifest-entry-limit",
            tool_id="repository.manifest",
            arguments={"path": ".", "max_files": 10, "max_depth": 2},
        ),
        environment.binding,
    ).result

    assert manifest["observed_file_count"] == 0
    assert manifest["coverage_complete"] is False
    assert manifest["truncated"] is True
    with pytest.raises(MediatedToolExecutionError) as error:
        executor.execute(
            environment.invocation(
                "tool-call-search-entry-limit",
                tool_id="repository.search",
                tool_version="1.1.0",
                arguments={"query": "needle", "max_results": 10},
            ),
            environment.binding,
        )
    assert error.value.receipt is not None
    assert error.value.receipt.status == "failed"


def test_repository_manifest_honors_cancellation_and_revalidates_queued_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    nested = environment.root / "nested"
    nested.mkdir()
    (nested / "item.txt").write_text("item\n", encoding="utf-8")
    executor = _executor(environment)

    class _Cancelled:
        @staticmethod
        def is_set() -> bool:
            return True

    from agent_rocko.model_provider import ModelExecutionCancelled

    with pytest.raises(ModelExecutionCancelled):
        executor.execute(
            environment.invocation(
                "tool-call-manifest-cancelled",
                tool_id="repository.manifest",
                arguments={"path": ".", "max_files": 10, "max_depth": 2},
            ),
            environment.binding,
            cancellation=_Cancelled(),
        )
    assert executor.events_for_invocation("tool-call-manifest-cancelled") == ()

    original_workspace_target = mediated_tool_builtin._workspace_target  # noqa: SLF001

    def changed_nested_identity(context, relative, *, expected):
        target, observed = original_workspace_target(
            context,
            relative,
            expected=expected,
        )
        if relative == Path("nested") and expected == "directory":
            fields = list(observed)
            fields[6] += 1
            observed = os.stat_result(fields)
        return target, observed

    monkeypatch.setattr(
        mediated_tool_builtin,
        "_workspace_target",
        changed_nested_identity,
    )
    with pytest.raises(MediatedToolExecutionError) as changed:
        executor.execute(
            environment.invocation(
                "tool-call-manifest-queued-directory-change",
                tool_id="repository.manifest",
                arguments={"path": ".", "max_files": 10, "max_depth": 2},
            ),
            environment.binding,
        )
    assert changed.value.receipt is not None
    assert changed.value.receipt.status == "failed"


def test_repository_manifest_and_search_bound_large_valid_results(tmp_path: Path):
    environment = _environment(tmp_path)
    for index in range(90):
        extension = f"{index:03d}" + ("x" * 145)
        (environment.root / f"f{index:03d}.{extension}").write_bytes(b"x")
    matches = environment.root / "many-matches.txt"
    matches.write_text(
        "".join(f"needle {'😀' * 240}\n" for _index in range(128)),
        encoding="utf-8",
    )
    executor = _executor(environment)

    manifest = executor.execute(
        environment.invocation(
            "tool-call-manifest-result-bound",
            tool_id="repository.manifest",
            arguments={"path": ".", "max_files": 200, "max_depth": 2},
        ),
        environment.binding,
    )
    assert manifest.result["extension_counts_truncated"] is True
    assert manifest.result["omitted_extension_count"] > 0
    assert (
        sum(manifest.result["extension_counts"].values())
        + manifest.result["omitted_extension_file_count"]
        == manifest.result["observed_file_count"]
    )
    assert manifest.receipt.result_artifact is not None
    assert manifest.receipt.result_artifact.size_bytes <= 60 * 1024

    search = executor.execute(
        environment.invocation(
            "tool-call-search-result-bound",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={"query": "needle", "max_results": 128},
        ),
        environment.binding,
    )
    assert 0 < search.result["match_count"] < 128
    assert search.result["truncated"] is True
    assert search.receipt.result_artifact is not None
    assert search.receipt.result_artifact.size_bytes <= 60 * 1024


def test_repository_local_ref_audit_preserves_bounded_donor_semantics(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    site = environment.root / "site"
    site.mkdir()
    (site / "style.css").write_text(
        "/* url(css-comment.png) */\n"
        '.literal::before { content: "url(css-string.png)"; }\n'
        "body { background: url(bg.png); }\n"
        ".gap { background: url/**/(comment-gap.png); }\n"
        ".remote { background: url(https://example.invalid/bg.png); }\n",
        encoding="utf-8",
    )
    (site / "app.js").write_text(
        "// fetch('commented.png');\n"
        "/* import('./commented.mjs'); */\n"
        'const literal = "fetch(\\\'string.png\\\')";\n'
        "prefetch('prefetch.png');\n"
        "fetch('data?cache=1');\n"
        "import './side-effect.js';\n"
        "import ready from './module.mjs#ready';\n"
        "import('./dynamic.js');\n",
        encoding="utf-8",
    )
    (site / "module.mjs").write_text("export const ready = true;\n", encoding="utf-8")
    (site / "side-effect.js").write_text("export {};\n", encoding="utf-8")
    (site / "dynamic.js").write_text("export {};\n", encoding="utf-8")
    (site / "worker.cjs").write_text("fetch('cjs-data');\n", encoding="utf-8")
    (site / "data").write_text("{}\n", encoding="utf-8")
    (site / "cjs-data").write_text("{}\n", encoding="utf-8")
    (site / "a&b.png").write_bytes(b"png")
    (site / "comment-gap.png").write_bytes(b"png")
    (site / "index.html").write_text(
        "<!-- <img src=commented.png> -->"
        '<img data-src="deferred.png">'
        '<link rel="stylesheet" href=style.css>'
        '<script src=app.js></script>'
        '<img src="missing.png">'
        '<img src="https://example.invalid/remote.png">'
        '<a href="#section">section</a>'
        '<img src="data:image/png;base64,AAAA">'
        '<img src="https&colon;//example.invalid/entity.png">'
        '<img src="a&amp;b.png?private=token">',
        encoding="utf-8",
    )

    outcome = _executor(environment).execute(
        environment.invocation(
            "tool-call-local-ref-audit",
            tool_id="repository.local_ref_audit",
            arguments={"path": "site", "max_files": 50},
        ),
        environment.binding,
    )

    assert outcome.result["path"] == "site"
    assert outcome.result["entry"] is None
    assert outcome.result["candidate_file_count"] == 7
    assert outcome.result["scanned_file_count"] == 7
    assert outcome.result["observed_reference_count"] == 16
    assert outcome.result["checked_ref_count"] == 11
    assert outcome.result["skipped_external_ref_count"] == 5
    assert tuple(map(dict, outcome.result["missing"])) == (
        {"from": "index.html", "ref": "missing.png", "reason": "missing"},
        {"from": "style.css", "ref": "bg.png", "reason": "missing"},
    )
    assert outcome.result["missing_count"] == 2
    assert outcome.result["returned_missing_count"] == 2
    assert outcome.result["coverage_scope"] == (
        "declared_supported_reference_syntax_only"
    )
    assert outcome.result["full_language_coverage"] is False
    assert outcome.result["unsupported_reference_syntax_count"] == 0
    assert "javascript.import.from_static_string_without_escapes" in outcome.result[
        "supported_syntax"
    ]
    assert outcome.result["coverage_complete"] is True
    assert outcome.result["truncated"] is False
    assert outcome.receipt.result_artifact is not None
    assert outcome.receipt.result_artifact.size_bytes <= 60 * 1024
    encoded = repr(outcome.result)
    assert str(environment.root) not in encoded
    assert "data:image" not in encoded
    assert "cache=1" not in encoded
    assert "private=token" not in encoded
    assert "commented.png" not in encoded
    assert "deferred.png" not in encoded
    assert "prefetch.png" not in encoded
    assert "string.png" not in encoded
    assert "entity.png" not in encoded


def test_repository_local_ref_audit_entry_containment_and_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    site = environment.root / "site"
    nested = site / "nested"
    nested.mkdir(parents=True)
    (site / "ok.css").write_text("body {}\n", encoding="utf-8")
    (nested / "safe name.css").write_text("body {}\n", encoding="utf-8")
    (nested / "a&b.css").write_text("body {}\n", encoding="utf-8")
    (nested / "index.html").write_text(
        '<link href="../ok.css">'
        '<link href="safe%20name.css?private=token">'
        '<link href="a&amp;b.css#ready">'
        '<link href="%2e%2e/%2e%2e/outside.css">'
        '<link href="&#46;&#46;/&#46;&#46;/entity.css">'
        '<link href="/root.css">'
        '<link href="C:%5coutside.css">'
        '<link href="%5c%5cserver%5cshare.css">'
        '<link href="missing.css">',
        encoding="utf-8",
    )
    executor = _executor(environment)
    checked_targets: list[str] = []
    original_status = mediated_tool_builtin._repository_reference_status

    def observed_status(context, relative):
        checked_targets.append(relative.as_posix())
        return original_status(context, relative)

    monkeypatch.setattr(
        mediated_tool_builtin,
        "_repository_reference_status",
        observed_status,
    )

    outcome = executor.execute(
        environment.invocation(
            "tool-call-local-ref-entry",
            tool_id="repository.local_ref_audit",
            arguments={
                "path": "site",
                "entry": "nested/index.html",
                "max_files": 1,
            },
        ),
        environment.binding,
    )
    assert outcome.result["entry"] == "nested/index.html"
    assert outcome.result["checked_ref_count"] == 9
    assert tuple(map(dict, outcome.result["missing"])) == (
        {
            "from": "nested/index.html",
            "ref": "../../outside.css",
            "reason": "escapes_root",
        },
        {
            "from": "nested/index.html",
            "ref": "../../entity.css",
            "reason": "escapes_root",
        },
        {
            "from": "nested/index.html",
            "ref": "/root.css",
            "reason": "escapes_root",
        },
        {
            "from": "nested/index.html",
            "ref": "C:\\outside.css",
            "reason": "escapes_root",
        },
        {
            "from": "nested/index.html",
            "ref": "\\\\server\\share.css",
            "reason": "escapes_root",
        },
        {
            "from": "nested/index.html",
            "ref": "missing.css",
            "reason": "missing",
        },
    )
    assert checked_targets == [
        "site/ok.css",
        "site/nested/safe name.css",
        "site/nested/a&b.css",
        "site/nested/missing.css",
    ]
    assert "private=token" not in repr(outcome.result)

    with pytest.raises(MediatedToolExecutionError) as traversal:
        executor.execute(
            environment.invocation(
                "tool-call-local-ref-entry-traversal",
                tool_id="repository.local_ref_audit",
                arguments={
                    "path": "site",
                    "entry": "../sample.txt",
                    "max_files": 1,
                },
            ),
            environment.binding,
        )
    assert traversal.value.receipt is not None
    assert traversal.value.receipt.status == "failed"

    class _Cancelled:
        @staticmethod
        def is_set() -> bool:
            return True

    from agent_rocko.model_provider import ModelExecutionCancelled

    with pytest.raises(ModelExecutionCancelled):
        executor.execute(
            environment.invocation(
                "tool-call-local-ref-cancelled",
                tool_id="repository.local_ref_audit",
                arguments={
                    "path": "site",
                    "entry": "nested/index.html",
                    "max_files": 1,
                },
            ),
            environment.binding,
            cancellation=_Cancelled(),
        )
    assert executor.events_for_invocation("tool-call-local-ref-cancelled") == ()


def test_repository_local_ref_audit_rejects_windows_ambiguous_names_before_access(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    site = environment.root / "site"
    site.mkdir()
    (site / "ordinary+safe.asset").write_bytes(b"safe")
    (site / "index.html").write_text(
        '<img src="ordinary+safe.asset">'
        '<img src="%43ON.txt">'
        '<img src="folder/NUL.png">'
        '<img src="name%3Astream">'
        '<img src="PRN">'
        '<img src="COM1.log">'
        '<img src="LPT9.css">'
        '<img src="CONOUT$.json">'
        '<img src="COM%C2%B9.txt">'
        '<img src="AUX.">',
        encoding="utf-8",
    )
    executor = _executor(environment)
    checked_targets: list[str] = []
    original_status = mediated_tool_builtin._repository_reference_status

    def observed_status(context, relative):
        checked_targets.append(relative.as_posix())
        return original_status(context, relative)

    monkeypatch.setattr(
        mediated_tool_builtin,
        "_repository_reference_status",
        observed_status,
    )
    outcome = executor.execute(
        environment.invocation(
            "tool-call-local-ref-windows-ambiguous-references",
            tool_id="repository.local_ref_audit",
            arguments={"path": "site", "max_files": 10},
        ),
        environment.binding,
    )

    assert outcome.result["observed_reference_count"] == 10
    assert outcome.result["checked_ref_count"] == 10
    assert outcome.result["skipped_invalid_ref_count"] == 9
    assert outcome.result["missing_count"] == 0
    assert checked_targets == ["site/ordinary+safe.asset"]
    encoded = repr(outcome.result)
    for invalid_name in ("CON.txt", "name:stream", "CONOUT$.json", "COM¹.txt"):
        assert invalid_name not in encoded

    workspace_accessed = False
    original_workspace_target = mediated_tool_builtin._workspace_target
    original_search_snapshot = mediated_tool_builtin._search_snapshot

    def observed_workspace_target(*args, **kwargs):
        nonlocal workspace_accessed
        workspace_accessed = True
        return original_workspace_target(*args, **kwargs)

    def observed_search_snapshot(*args, **kwargs):
        nonlocal workspace_accessed
        workspace_accessed = True
        return original_search_snapshot(*args, **kwargs)

    monkeypatch.setattr(
        mediated_tool_builtin,
        "_workspace_target",
        observed_workspace_target,
    )
    monkeypatch.setattr(
        mediated_tool_builtin,
        "_search_snapshot",
        observed_search_snapshot,
    )
    invalid_arguments = (
        {"path": "bad<name", "max_files": 1},
        {"path": "name:stream", "max_files": 1},
        {"path": "CONOUT$.log", "max_files": 1},
        {"path": "site", "entry": "COM¹.txt", "max_files": 1},
        {"path": "site", "entry": "nested/NUL.json", "max_files": 1},
        {"path": "site", "entry": "AUX.", "max_files": 1},
    )
    for index, arguments in enumerate(invalid_arguments):
        with pytest.raises(MediatedToolExecutionError) as failed:
            executor.execute(
                environment.invocation(
                    f"tool-call-local-ref-windows-ambiguous-argument-{index}",
                    tool_id="repository.local_ref_audit",
                    arguments=arguments,
                ),
                environment.binding,
            )
        assert failed.value.receipt is not None
        assert failed.value.receipt.status == "failed"
        assert workspace_accessed is False


def test_repository_local_ref_audit_rejects_utf8_oversize_paths_before_access(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    site = environment.root / "site"
    site.mkdir()
    (site / "index.html").write_text("<p>safe</p>", encoding="utf-8")
    executor = _executor(environment)
    workspace_accessed = False
    original_workspace_target = mediated_tool_builtin._workspace_target

    def observed_workspace_target(*args, **kwargs):
        nonlocal workspace_accessed
        workspace_accessed = True
        return original_workspace_target(*args, **kwargs)

    monkeypatch.setattr(
        mediated_tool_builtin,
        "_workspace_target",
        observed_workspace_target,
    )
    oversize = "\U0001f600" * 1025
    for call_id, arguments in (
        (
            "tool-call-local-ref-oversize-root",
            {"path": oversize, "max_files": 1},
        ),
        (
            "tool-call-local-ref-oversize-entry",
            {"path": "site", "entry": oversize, "max_files": 1},
        ),
    ):
        with pytest.raises(MediatedToolExecutionError) as failed:
            executor.execute(
                environment.invocation(
                    call_id,
                    tool_id="repository.local_ref_audit",
                    arguments=arguments,
                ),
                environment.binding,
            )
        assert failed.value.receipt is not None
        assert failed.value.receipt.status == "failed"
        assert workspace_accessed is False


def test_repository_local_ref_audit_fails_closed_on_unscoped_javascript(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    site = environment.root / "site"
    site.mkdir()
    (site / "app.js").write_text(
        'const unrelated = "escaped\\/but-inert.png";\n'
        "obj.import('./member-method.js');\n"
        "/fetch('regex-ghost.png')/;\n",
        encoding="utf-8",
    )
    (site / "concat.js").write_text(
        "fetch('./api/' + id);\n"
        "import('./x/' + name);\n"
        "fetch('.\\/asset.png');\n"
        "fetch('whole.json');\n"
        "import('./whole.js');\n",
        encoding="utf-8",
    )
    (site / "whole.json").write_text("{}\n", encoding="utf-8")
    (site / "whole.js").write_text("export {};\n", encoding="utf-8")
    checked_targets: list[str] = []
    original_status = mediated_tool_builtin._repository_reference_status

    def observed_status(context, relative):
        checked_targets.append(relative.as_posix())
        return original_status(context, relative)

    monkeypatch.setattr(
        mediated_tool_builtin,
        "_repository_reference_status",
        observed_status,
    )
    outcome = _executor(environment).execute(
        environment.invocation(
            "tool-call-local-ref-javascript-fail-closed",
            tool_id="repository.local_ref_audit",
            arguments={"path": "site", "max_files": 10},
        ),
        environment.binding,
    )

    assert outcome.result["observed_reference_count"] == 2
    assert outcome.result["checked_ref_count"] == 2
    assert outcome.result["missing_count"] == 0
    assert outcome.result["unsupported_reference_syntax_count"] == 4
    assert outcome.result["scan_coverage_complete"] is False
    assert outcome.result["coverage_complete"] is False
    assert checked_targets == ["site/whole.json", "site/whole.js"]
    encoded = repr(outcome.result)
    assert "member-method.js" not in encoded
    assert "regex-ghost.png" not in encoded
    assert "./api/" not in encoded
    assert "./x/" not in encoded
    assert "asset.png" not in encoded
    assert "but-inert.png" not in encoded


def test_repository_local_ref_audit_constructively_bounds_complete_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    site = environment.root / "site"
    site.mkdir()
    (site / "index.html").write_text(
        "".join(
            f'<img src="missing-{index:03d}-{("e" * 32)}.png">'
            for index in range(120)
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        mediated_tool_builtin,
        "MAX_REPOSITORY_REF_AUDIT_RESULT_BYTES",
        4096,
    )
    monkeypatch.setattr(
        mediated_tool_builtin,
        "MAX_REPOSITORY_REF_AUDIT_MISSING_BYTES",
        128 * 1024,
    )
    outcome = _executor(environment).execute(
        environment.invocation(
            "tool-call-local-ref-complete-result-bound",
            tool_id="repository.local_ref_audit",
            arguments={"path": "site", "max_files": 10},
        ),
        environment.binding,
    )

    assert outcome.result["missing_count"] == 120
    assert outcome.result["returned_missing_count"] < 120
    assert outcome.result["missing_projection_truncated"] is True
    assert outcome.result["truncated"] is True
    assert outcome.receipt.result_artifact is not None
    assert outcome.receipt.result_artifact.size_bytes <= 4096


def test_repository_local_ref_audit_enforces_file_byte_ref_and_result_caps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    projected = environment.root / "projected"
    projected.mkdir()
    (projected / "index.html").write_text(
        '<img src="one.png"><img src="two.png"><img src="three.png">',
        encoding="utf-8",
    )
    (projected / "oversize.html").write_text("x" * 65, encoding="utf-8")
    references = environment.root / "references"
    references.mkdir()
    (references / "index.html").write_text(
        '<img src="one.png"><img src="two.png"><img src="three.png">',
        encoding="utf-8",
    )
    byte_bound = environment.root / "byte-bound"
    byte_bound.mkdir()
    (byte_bound / "index.html").write_text("<p>twenty bytes here</p>", encoding="utf-8")
    executor = _executor(environment)

    monkeypatch.setattr(mediated_tool_builtin, "MAX_REPOSITORY_REF_AUDIT_FILE_BYTES", 64)
    monkeypatch.setattr(mediated_tool_builtin, "MAX_REPOSITORY_REF_AUDIT_TOTAL_BYTES", 256)
    monkeypatch.setattr(mediated_tool_builtin, "MAX_REPOSITORY_REF_AUDIT_REFERENCES", 10)
    monkeypatch.setattr(mediated_tool_builtin, "MAX_REPOSITORY_REF_AUDIT_MISSING_ROWS", 1)
    projected_result = executor.execute(
        environment.invocation(
            "tool-call-local-ref-projection-cap",
            tool_id="repository.local_ref_audit",
            arguments={"path": "projected", "max_files": 10},
        ),
        environment.binding,
    ).result
    assert projected_result["skipped_oversize_files"] == 1
    assert projected_result["missing_count"] == 3
    assert projected_result["returned_missing_count"] == 1
    assert projected_result["missing_projection_truncated"] is True
    assert projected_result["coverage_complete"] is False
    assert projected_result["truncated"] is True
    assert projected_result["limits"]["max_file_bytes"] == 64
    assert projected_result["limits"]["max_missing_rows"] == 1

    monkeypatch.setattr(mediated_tool_builtin, "MAX_REPOSITORY_REF_AUDIT_REFERENCES", 2)
    reference_result = executor.execute(
        environment.invocation(
            "tool-call-local-ref-reference-cap",
            tool_id="repository.local_ref_audit",
            arguments={"path": "references", "max_files": 10},
        ),
        environment.binding,
    ).result
    assert reference_result["observed_reference_count"] == 2
    assert reference_result["reference_limit_reached"] is True
    assert reference_result["coverage_complete"] is False

    monkeypatch.setattr(mediated_tool_builtin, "MAX_REPOSITORY_REF_AUDIT_TOTAL_BYTES", 10)
    byte_result = executor.execute(
        environment.invocation(
            "tool-call-local-ref-byte-cap",
            tool_id="repository.local_ref_audit",
            arguments={"path": "byte-bound", "max_files": 10},
        ),
        environment.binding,
    ).result
    assert byte_result["scanned_file_count"] == 0
    assert byte_result["byte_limit_reached"] is True
    assert byte_result["coverage_complete"] is False


def test_repository_search_is_literal_bounded_deterministic_and_symlink_safe(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    nested = environment.root / "nested"
    nested.mkdir()
    (environment.root / "a.txt").write_text("First ROCKO match\n", encoding="utf-8")
    (nested / "b.txt").write_text("another Rocko match\n", encoding="utf-8")
    (environment.root / ".hidden.txt").write_text("hidden Rocko\n", encoding="utf-8")
    (environment.root / "binary.bin").write_bytes(b"Rocko\x00binary")
    try:
        (environment.root / "linked.txt").symlink_to(nested / "b.txt")
        symlink_created = True
    except OSError:
        symlink_created = False
    executor = _executor(environment)
    invocation = environment.invocation(
        "tool-call-search",
        tool_id="repository.search",
        tool_version="1.1.0",
        arguments={
            "query": "rocko",
            "case_sensitive": False,
            "max_results": 10,
        },
    )

    outcome = executor.execute(invocation, environment.binding)

    assert [item["path"] for item in outcome.result["matches"]] == [
        "a.txt",
        "nested/b.txt",
        "sample.txt",
    ]
    assert [item["line"] for item in outcome.result["matches"]] == [1, 1, 1]
    assert outcome.result["path"] == "."
    assert outcome.result["match_count"] == 3
    assert outcome.result["truncated"] is False
    assert outcome.result["skipped_binary_or_non_utf8"] == 1
    assert outcome.result["skipped_symlinks"] == int(symlink_created)
    assert outcome.result["skipped_hidden"] == 1
    assert all(len(item["line_sha256"]) == 64 for item in outcome.result["matches"])


def test_repository_search_truncates_and_refuses_path_traversal(tmp_path: Path):
    environment = _environment(tmp_path)
    (environment.root / "a.txt").write_text("Rocko\n", encoding="utf-8")
    executor = _executor(environment)
    outcome = executor.execute(
        environment.invocation(
            "tool-call-search-truncated",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={"query": "Rocko", "max_results": 1},
        ),
        environment.binding,
    )
    assert outcome.result["match_count"] == 1
    assert outcome.result["truncated"] is True

    with pytest.raises(MediatedToolExecutionError) as error:
        executor.execute(
            environment.invocation(
                "tool-call-search-traversal",
                tool_id="repository.search",
                tool_version="1.1.0",
                arguments={"path": "../", "query": "Rocko", "max_results": 1},
            ),
            environment.binding,
        )
    assert error.value.receipt is not None
    assert error.value.receipt.status == "failed"


def test_repository_search_safe_regex_accepts_only_fixed_width_donor_subset(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    nested = environment.root / "nested"
    nested.mkdir()
    (environment.root / "a.txt").write_text("First ROCKO match\n", encoding="utf-8")
    (nested / "b.txt").write_text("another Rocko match\n", encoding="utf-8")
    (environment.root / "symbols.txt").write_text(
        "literal a+b value\n",
        encoding="utf-8",
    )
    executor = _executor(environment)

    anchored = executor.execute(
        environment.invocation(
            "tool-call-search-safe-regex-anchored",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={
                "query": "^First [A-Z][A-Z][A-Z][A-Z][A-Z] match$",
                "mode": "safe_regex_v1",
                "case_sensitive": True,
                "max_results": 10,
            },
        ),
        environment.binding,
    ).result
    dotted = executor.execute(
        environment.invocation(
            "tool-call-search-safe-regex-dot",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={
                "query": "another Rock. match$",
                "mode": "safe_regex_v1",
                "case_sensitive": True,
                "max_results": 10,
            },
        ),
        environment.binding,
    ).result
    folded = executor.execute(
        environment.invocation(
            "tool-call-search-safe-regex-folded",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={
                "query": "^first [a-z][a-z][a-z][a-z][a-z] match$",
                "mode": "safe_regex_v1",
                "case_sensitive": False,
                "max_results": 10,
            },
        ),
        environment.binding,
    ).result
    literal = executor.execute(
        environment.invocation(
            "tool-call-search-literal-metacharacter",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={"query": "a+b", "max_results": 10},
        ),
        environment.binding,
    ).result

    assert anchored["mode"] == "safe_regex_v1"
    assert [item["path"] for item in anchored["matches"]] == ["a.txt"]
    assert [item["path"] for item in dotted["matches"]] == ["nested/b.txt"]
    assert [item["path"] for item in folded["matches"]] == ["a.txt"]
    assert literal["mode"] == "literal"
    assert [item["path"] for item in literal["matches"]] == ["symbols.txt"]


def test_repository_search_case_insensitive_literal_keeps_original_preview_index(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    line = ("ß" * 200) + "Straße NEEDLE" + ("x" * 300)
    (environment.root / "unicode.txt").write_text(line + "\n", encoding="utf-8")
    executor = _executor(environment)
    result = executor.execute(
        environment.invocation(
            "tool-call-search-literal-original-index",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={
                "query": "needle",
                "case_sensitive": False,
                "max_results": 10,
            },
        ),
        environment.binding,
    ).result
    expanded = executor.execute(
        environment.invocation(
            "tool-call-search-literal-expanded-casefold",
            tool_id="repository.search",
            tool_version="1.1.0",
            arguments={
                "query": "strasse",
                "case_sensitive": False,
                "max_results": 10,
            },
        ),
        environment.binding,
    ).result

    assert [item["path"] for item in result["matches"]] == ["unicode.txt"]
    assert "NEEDLE" in result["matches"][0]["preview"]
    assert [item["path"] for item in expanded["matches"]] == ["unicode.txt"]
    assert "Straße" in expanded["matches"][0]["preview"]


def test_repository_search_safe_regex_bounds_line_and_elapsed_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    oversized = environment.root / "oversized"
    oversized.mkdir()
    (oversized / "line.txt").write_text(
        "a" * (mediated_tool_builtin.MAX_REPOSITORY_SEARCH_REGEX_LINE_BYTES + 1),
        encoding="utf-8",
    )
    timed = environment.root / "timed"
    timed.mkdir()
    (timed / "line.txt").write_text("alpha\n", encoding="utf-8")
    executor = _executor(environment)

    with pytest.raises(MediatedToolExecutionError) as oversized_error:
        executor.execute(
            environment.invocation(
                "tool-call-search-safe-regex-line-limit",
                tool_id="repository.search",
                tool_version="1.1.0",
                arguments={
                    "path": "oversized",
                    "query": "^a",
                    "mode": "safe_regex_v1",
                    "max_results": 10,
                },
            ),
            environment.binding,
        )
    assert oversized_error.value.receipt is not None
    assert oversized_error.value.receipt.status == "failed"

    ticks = iter((0.0, 10.0))

    class _Clock:
        @staticmethod
        def monotonic() -> float:
            return next(ticks)

    monkeypatch.setattr(mediated_tool_builtin, "time", _Clock)
    with pytest.raises(MediatedToolExecutionError) as timeout_error:
        executor.execute(
            environment.invocation(
                "tool-call-search-safe-regex-time-limit",
                tool_id="repository.search",
                tool_version="1.1.0",
                arguments={
                    "path": "timed",
                    "query": "^alpha$",
                    "mode": "safe_regex_v1",
                    "max_results": 10,
                },
            ),
            environment.binding,
        )
    assert timeout_error.value.receipt is not None
    assert timeout_error.value.receipt.status == "failed"


def test_repository_search_checks_literal_cancellation_between_lines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    environment = _environment(tmp_path)
    (environment.root / "lines.txt").write_text("first\nsecond\n", encoding="utf-8")

    class _Signal:
        cancelled = False

        def is_set(self) -> bool:
            return self.cancelled

    signal = _Signal()

    def matcher(_query: str, *, mode: str, case_sensitive: bool):
        del mode, case_sensitive

        def cancel_after_first_line(_line: str) -> int:
            signal.cancelled = True
            return -1

        return cancel_after_first_line

    monkeypatch.setattr(mediated_tool_builtin, "_repository_search_matcher", matcher)
    with pytest.raises(MediatedToolExecutionError) as error:
        _executor(environment).execute(
            environment.invocation(
                "tool-call-search-literal-mid-scan-cancel",
                tool_id="repository.search",
                tool_version="1.1.0",
                arguments={"query": "absent", "max_results": 10},
            ),
            environment.binding,
            cancellation=signal,
        )
    assert error.value.receipt is not None
    assert error.value.receipt.status == "failed"


@pytest.mark.parametrize(
    "query",
    [
        "a+",
        "a*",
        "a?",
        "a{1,2}",
        "(alpha)",
        "alpha|beta",
        "(?=alpha)",
        r"\w",
        "[",
        "[]",
        "[a[b]",
        "a^b",
        "a$b",
    ],
)
def test_repository_search_rejects_unsafe_regex_before_workspace_scan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    query: str,
):
    environment = _environment(tmp_path)
    scanned = False

    def unexpected_scan(*_args, **_kwargs):
        nonlocal scanned
        scanned = True
        raise AssertionError("unsafe regex reached repository traversal")

    monkeypatch.setattr(mediated_tool_builtin, "_search_snapshot", unexpected_scan)
    with pytest.raises(MediatedToolExecutionError) as error:
        _executor(environment).execute(
            environment.invocation(
                "tool-call-search-unsafe-regex",
                tool_id="repository.search",
                tool_version="1.1.0",
                arguments={
                    "query": query,
                    "mode": "safe_regex_v1",
                    "max_results": 10,
                },
            ),
            environment.binding,
        )
    assert scanned is False
    assert error.value.receipt is not None
    assert error.value.receipt.status == "failed"


@pytest.mark.parametrize('discovery_version', [1, 5])
def test_repository_search_rejects_unknown_mode_before_prepare(tmp_path: Path, discovery_version):
    environment = _environment(tmp_path)
    executor = _executor(environment, default_mediated_tool_registry(discovery_version=discovery_version))
    invocation_id = "tool-call-search-unsupported-mode"

    with pytest.raises(MediatedToolExecutionError) as rejected:
        executor.execute(
            environment.invocation(
                invocation_id,
                tool_id="repository.search",
                tool_version="1.2.0" if discovery_version == 5 else "1.1.0",
                arguments={
                    "query": "Rocko",
                    "mode": "regex",
                    "max_results": 10,
                },
            ),
            environment.binding,
        )
    assert rejected.value.code == 'invalid_arguments'
    events = executor._events(invocation_id)  # noqa: SLF001
    assert [event.event_type for event in events] == ['mediated_tool.failed']
    assert events[0].payload['prepared_event_hash'] is None


def test_routing_and_argument_mismatches_fail_before_handler(tmp_path: Path):
    environment = _environment(tmp_path)
    executor = _executor(environment)
    invocation = environment.invocation("tool-call-denied")
    wrong_role = replace(invocation, role_id="worker.repository-analysis")

    with pytest.raises(MediatedToolPermissionDenied, match="role differs"):
        executor.execute(wrong_role, environment.binding)
    with pytest.raises(MediatedToolExecutionError) as rejected:
        executor.execute(
            environment.invocation(
                "tool-call-invalid-args",
                arguments={"path": "sample.txt", "surprise": True},
            ),
            environment.binding,
        )
    assert executor._events("tool-call-denied") == ()  # noqa: SLF001
    assert rejected.value.code == "invalid_arguments"
    events = executor._events("tool-call-invalid-args")  # noqa: SLF001
    assert [event.event_type for event in events] == ["mediated_tool.failed"]
    assert events[0].payload["prepared_event_hash"] is None


def test_released_h2_lease_denies_tool_before_prepare(tmp_path: Path):
    environment = _environment(tmp_path)
    invocation = environment.invocation("tool-call-released-lease")
    environment.broker.release(
        lease_id=environment.lease_id,
        fencing_token=environment.fencing_token,
        owner_instance_id="capsule-tool-worker",
        operation_id="operation-tool-1",
        now_ns=time.time_ns(),
        reason="test_release",
    )

    with pytest.raises(MediatedToolPermissionDenied, match="lease is not active"):
        _executor(environment).execute(invocation, environment.binding)


def test_workspace_traversal_oversize_and_symlink_fail_with_terminal_receipts(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    executor = _executor(environment)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    oversized = environment.root / "oversized.bin"
    with oversized.open("wb") as stream:
        stream.truncate(MAX_MEDIATED_TOOL_FILE_BYTES + 1)

    for invocation_id, path in (
        ("tool-call-traversal", "../outside.txt"),
        ("tool-call-oversize", "oversized.bin"),
    ):
        with pytest.raises(MediatedToolExecutionError) as error:
            executor.execute(
                environment.invocation(invocation_id, arguments={"path": path}),
                environment.binding,
            )
        assert error.value.receipt is not None
        assert error.value.receipt.status == "failed"
        assert error.value.receipt.error_code == "handler_failed"

    hardlink = environment.root / "hardlinked.txt"
    try:
        os.link(outside, hardlink)
    except OSError:
        pass
    else:
        with pytest.raises(MediatedToolExecutionError):
            executor.execute(
                environment.invocation(
                    "tool-call-hardlink",
                    arguments={"path": "hardlinked.txt"},
                ),
                environment.binding,
            )

    link = environment.root / "linked.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        return
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(
            environment.invocation(
                "tool-call-symlink",
                arguments={"path": "linked.txt"},
            ),
            environment.binding,
        )


def test_effectful_tool_requires_exact_durable_approval(tmp_path: Path):
    environment = _environment(tmp_path)
    calls: list[int] = []

    def handler(_context, arguments):
        calls.append(arguments["value"])
        return {"accepted": arguments["value"]}

    registry = _fixture_registry(handler, effect="workspace_write")
    executor = _executor(environment, registry)
    invocation = environment.invocation(
        "tool-call-approved",
        tool_id="fixture.operation",
        arguments={"value": 3},
    )

    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, environment.binding)
    assert calls == []
    now_ns = time.time_ns()
    approval = MediatedToolApproval(
        "approval-tool-call-approved",
        invocation.invocation_sha256,
        "operator-test",
        now_ns - 1_000_000,
        now_ns + 10_000_000_000,
    )
    executor.approve(invocation, environment.binding, approval)
    outcome = executor.execute(invocation, environment.binding)

    assert calls == [3]
    assert outcome.receipt.decision == "require_approval"
    assert outcome.receipt.approval_id == approval.approval_id
    assert [
        event.event_type
        for event in executor._events(invocation.invocation_id)  # noqa: SLF001
    ] == [
        "mediated_tool.approval_required",
        "mediated_tool.approved",
        "mediated_tool.prepared",
        "mediated_tool.succeeded",
    ]
    Draft202012Validator(_schema("mediated-tool-approval.schema.json")).validate(
        approval.as_dict()
    )


def test_executor_passes_one_explicit_cancellation_signal_to_handler(tmp_path: Path):
    environment = _environment(tmp_path)

    class _Signal:
        @staticmethod
        def is_set() -> bool:
            return False

    signal = _Signal()
    observed_signals = []

    def handler(context, arguments):
        observed_signals.append(context.cancellation)
        return {
            "value": arguments["value"],
            "same_signal": context.cancellation is signal,
            "cancelled": context.cancellation.is_set(),
        }

    executor = _executor(environment, _fixture_registry(handler))
    outcome = executor.execute(
        environment.invocation(
            "tool-call-cancellation-context",
            tool_id="fixture.operation",
            arguments={"value": 5},
        ),
        environment.binding,
        cancellation=signal,
    )

    assert len(observed_signals) == 1
    assert observed_signals[0] is signal
    assert outcome.result == {
        "value": 5,
        "same_signal": True,
        "cancelled": False,
    }


def test_mismatched_and_expired_approvals_fail_closed(tmp_path: Path):
    environment = _environment(tmp_path)
    registry = _fixture_registry(lambda _context, args: {"value": args["value"]}, effect="external_effect")
    executor = _executor(environment, registry)
    invocation = environment.invocation(
        "tool-call-bad-approval",
        tool_id="fixture.operation",
        arguments={"value": 1},
    )
    now_ns = time.time_ns()
    mismatched = MediatedToolApproval(
        "approval-mismatched",
        "0" * 64,
        "operator-test",
        now_ns - 10,
        now_ns + 1_000_000_000,
    )
    expired = MediatedToolApproval(
        "approval-expired",
        invocation.invocation_sha256,
        "operator-test",
        now_ns - 1_000_000_000,
        now_ns - 1,
    )

    with pytest.raises(MediatedToolPermissionDenied, match="another invocation"):
        executor.approve(invocation, environment.binding, mismatched)
    with pytest.raises(MediatedToolPermissionDenied, match="not currently valid"):
        executor.approve(invocation, environment.binding, expired)


def test_control_authority_lists_pending_and_approves_exact_hash(tmp_path: Path):
    environment = _environment(tmp_path)
    registry = _fixture_registry(
        lambda _context, arguments: {"accepted": arguments["value"]},
        effect="workspace_write",
    )
    executor = _executor(environment, registry)
    control = MediatedToolControlAuthority(executor, environment.binding)
    invocation = environment.invocation(
        "tool-call-headless-approval",
        tool_id="fixture.operation",
        arguments={"value": 6},
    )
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, environment.binding)

    pending = control.pending()
    assert len(pending) == 1
    assert pending[0].invocation == invocation
    assert control.status(invocation.invocation_id)["state"] == "approval_required"
    assert control.catalog()["definitions"][0]["tool_id"] == "fixture.operation"
    with pytest.raises(ValueError, match="expected invocation hash"):
        control.approve(
            invocation.invocation_id,
            expected_invocation_sha256="0" * 64,
            approval_id="approval-headless-wrong",
            approved_by="operator-test",
            expires_at_ns=time.time_ns() + 10_000_000_000,
        )

    approved = control.approve(
        invocation.invocation_id,
        expected_invocation_sha256=invocation.invocation_sha256,
        approval_id="approval-headless-exact",
        approved_by="operator-test",
        expires_at_ns=time.time_ns() + 10_000_000_000,
    )
    assert approved["approval"]["approval_id"] == "approval-headless-exact"
    assert control.pending() == ()
    assert control.status(invocation.invocation_id)["state"] == "approved"
    executor.execute(invocation, environment.binding)
    assert control.status(invocation.invocation_id)["state"] == "succeeded"


def test_handler_exception_is_durable_and_never_reexecuted(tmp_path: Path):
    environment = _environment(tmp_path)
    calls = 0

    def handler(_context, _arguments):
        nonlocal calls
        calls += 1
        raise RuntimeError("fixture failed: api_key=fixture-secret-value")

    executor = _executor(environment, _fixture_registry(handler))
    invocation = environment.invocation(
        "tool-call-handler-failure",
        tool_id="fixture.operation",
        arguments={"value": 2},
    )

    with pytest.raises(MediatedToolExecutionError) as first:
        executor.execute(invocation, environment.binding)
    with pytest.raises(MediatedToolExecutionError) as replay:
        executor.execute(invocation, environment.binding)

    assert calls == 1
    assert first.value.receipt is not None
    assert first.value.receipt.status == "failed"
    assert replay.value.receipt is not None
    assert replay.value.receipt.replayed is True
    assert replay.value.receipt.terminal_event_hash == first.value.receipt.terminal_event_hash
    assert first.value.failure_detail == replay.value.failure_detail
    assert "fixture failed" in replay.value.failure_detail
    assert "fixture-secret-value" not in replay.value.failure_detail


def test_crash_after_prepare_becomes_indeterminate_without_rerun(tmp_path: Path):
    environment = _environment(tmp_path)

    class SimulatedProcessCrash(BaseException):
        pass

    def crashing_handler(_context, _arguments):
        raise SimulatedProcessCrash

    invocation = environment.invocation(
        "tool-call-crash",
        tool_id="fixture.operation",
        arguments={"value": 4},
    )
    with pytest.raises(SimulatedProcessCrash):
        _executor(environment, _fixture_registry(crashing_handler)).execute(
            invocation,
            environment.binding,
        )

    rerun_calls = 0

    def forbidden_rerun(_context, arguments):
        nonlocal rerun_calls
        rerun_calls += 1
        return {"value": arguments["value"]}

    restarted = _executor(environment, _fixture_registry(forbidden_rerun))
    with pytest.raises(MediatedToolIndeterminate):
        restarted.execute(invocation, environment.binding)

    assert rerun_calls == 0
    assert [
        event.event_type
        for event in restarted._events(invocation.invocation_id)  # noqa: SLF001
    ] == ["mediated_tool.prepared", "mediated_tool.indeterminate"]


def test_unknown_approved_file_write_is_not_replayed(tmp_path):
    environment = _environment(tmp_path)
    marker = environment.root / 'approved-effect.txt'
    class CrashAfterWrite(BaseException):
        pass
    def write_then_crash(_context, arguments):
        with marker.open('ab') as stream:
            stream.write(str(arguments['value']).encode())
            stream.flush()
        raise CrashAfterWrite()
    registry = _fixture_registry(write_then_crash, effect='workspace_write')
    executor = _executor(environment, registry)
    invocation = environment.invocation('approved-write-unknown', tool_id='fixture.operation', arguments={'value': 4})
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, environment.binding)
    assert not marker.exists()
    now = time.time_ns()
    executor.approve(invocation, environment.binding, MediatedToolApproval(
        'approve-unknown-write', invocation.invocation_sha256, 'operator-test',
        now-1_000_000, now+10_000_000_000))
    with pytest.raises(CrashAfterWrite):
        executor.execute(invocation, environment.binding)
    assert marker.read_bytes() == b'4'
    restarted = _executor(environment, registry)
    with pytest.raises(MediatedToolIndeterminate):
        restarted.execute(invocation, environment.binding)
    assert marker.read_bytes() == b'4', 'The uncertain approved write must not be dispatched twice'


def test_invocation_id_collision_with_different_exact_call_is_indeterminate(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    executor = _executor(environment)
    original = environment.invocation("tool-call-collision")
    executor.execute(original, environment.binding)
    (environment.root / "other.txt").write_text("other", encoding="utf-8")
    changed = environment.invocation(
        "tool-call-collision",
        arguments={"path": "other.txt"},
    )

    with pytest.raises(MediatedToolIndeterminate, match="invocation_sha256"):
        executor.execute(changed, environment.binding)


def test_provider_tool_turn_executes_through_mediator_and_replays_terminal_outcome(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    call = ModelToolCall(
        "provider-call-hash-1",
        "repository_file_hash",
        {"path": "sample.txt"},
    )
    provider = _ScriptedProvider(
        environment.binding.route,
        [("", (call,)), ("The file hash is verified.", ())],
    )
    runner, _executor_value = _turn_runner(environment, provider)
    request = ModelRequest(
        "model-tool-run-success",
        (ModelMessage("user", "Hash sample.txt."),),
        stream=False,
    )

    outcome = runner.run(request)
    replay = runner.run(request)

    assert outcome.turn_count == 2
    assert outcome.tool_call_count == 1
    assert outcome.final_result.content == "The file hash is verified."
    assert outcome.tool_receipts[0].status == "succeeded"
    assert outcome.replayed is False
    assert replay.replayed is True
    assert replay.transcript_sha256 == outcome.transcript_sha256
    assert len(provider.requests) == 2
    resource_events = [event["event_type"] for event in environment.broker.events()]
    assert resource_events.count("activity_bound") == 2
    assert resource_events.count("activity_stopped") == 2
    assert environment.broker.lease_view(environment.lease_id).status == "active"
    assert [item.name for item in provider.requests[0].tools] == [
        "repository_file_hash",
        "repository_local_ref_audit",
        "repository_manifest",
        "repository_read_range",
        "repository_search",
    ]
    second_messages = [m for m in provider.requests[1].messages if m.role in ("assistant", "tool")]
    assert second_messages[-2].tool_calls == (call,)
    tool_payload = json.loads(second_messages[-1].content)
    assert tool_payload["status"] == "succeeded"
    assert len(tool_payload["result"]["sha256"]) == 64
    schema_registry = Registry()
    for schema_name in (
        "model-execution.schema.json",
        "mediated-tool-receipt.schema.json",
    ):
        schema = _schema(schema_name)
        schema_registry = schema_registry.with_resource(
            schema["$id"],
            Resource.from_contents(schema, default_specification=DRAFT202012),
        )
    outcome_schema = _schema("mediated-model-tool-outcome.schema.json")
    Draft202012Validator.check_schema(outcome_schema)
    Draft202012Validator(
        outcome_schema,
        registry=schema_registry,
    ).validate(outcome.as_dict())


def test_provider_tool_turn_deduplicates_exact_same_turn_semantics(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    first = ModelToolCall(
        "provider-call-search-first",
        "repository_search",
        {
            "query": "Agent Rocko",
            "case_sensitive": True,
            "max_results": 5,
        },
    )
    duplicate = ModelToolCall(
        "provider-call-search-duplicate",
        "repository_search",
        {
            "max_results": 5,
            "case_sensitive": True,
            "query": "Agent Rocko",
        },
    )
    provider = _ScriptedProvider(
        environment.binding.route,
        [("", (first, duplicate)), ("The search result is verified.", ())],
    )
    runner, _executor_value = _turn_runner(environment, provider)
    request = ModelRequest(
        "model-tool-run-same-turn-dedup",
        (ModelMessage("user", "Search the repository once."),),
        stream=False,
    )

    outcome = runner.run(request)
    replay = runner.run(request)

    assert outcome.tool_call_count == 1
    assert len(outcome.tool_receipts) == 1
    assert replay.replayed is True
    assert replay.tool_call_count == 1
    assert len(provider.requests) == 2
    second_messages = [m for m in provider.requests[1].messages if m.role in ("assistant", "tool")]
    assert second_messages[-2].tool_calls == (first,)
    assert second_messages[-1].tool_call_id == first.call_id

    observed = next(
        event
        for event in runner._events(request.request_id)  # noqa: SLF001
        if event.event_type == "mediated_model_turn.model_observed"
        and event.payload["turn"] == 1
    )
    raw_artifact = ImmutableHarnessArtifact(
        **dict(observed.payload["result_artifact"])
    )
    raw_result = json.loads(environment.artifact_store.read(raw_artifact))
    assert [item["call_id"] for item in raw_result["tool_calls"]] == [
        first.call_id,
        duplicate.call_id,
    ]


def test_provider_tool_turn_keeps_distinct_same_turn_arguments_in_order(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    handled: list[int] = []

    def handler(_context, arguments):
        handled.append(arguments["value"])
        return {"accepted": arguments["value"]}

    first = ModelToolCall(
        "provider-call-distinct-first",
        "fixture_operation",
        {"value": 2},
    )
    second = ModelToolCall(
        "provider-call-distinct-second",
        "fixture_operation",
        {"value": 7},
    )
    provider = _ScriptedProvider(
        environment.binding.route,
        [("", (first, second)), ("Both results are verified.", ())],
    )
    runner, _executor_value = _turn_runner(
        environment,
        provider,
        _fixture_registry(handler),
    )

    outcome = runner.run(
        ModelRequest(
            "model-tool-run-distinct-same-turn",
            (ModelMessage("user", "Run both distinct calls."),),
            stream=False,
        )
    )

    assert handled == [2, 7]
    assert outcome.tool_call_count == 2
    assert len(outcome.tool_receipts) == 2
    exchanges = [m for m in provider.requests[1].messages if m.role in ("assistant", "tool")]
    assert len(exchanges) == 3 and exchanges[0].tool_calls == (first, second)
    assert [item.tool_call_id for item in exchanges[1:]] == [
        first.call_id,
        second.call_id,
    ]


def test_provider_tool_turn_rejects_duplicate_raw_call_ids_before_dispatch(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    handled: list[int] = []

    def handler(_context, arguments):
        handled.append(arguments["value"])
        return {"accepted": arguments["value"]}

    duplicate_id = "provider-call-reused-in-turn"
    provider = _ScriptedProvider(
        environment.binding.route,
        [
            (
                "",
                (
                    ModelToolCall(
                        duplicate_id,
                        "fixture_operation",
                        {"value": 2},
                    ),
                    ModelToolCall(
                        duplicate_id,
                        "fixture_operation",
                        {"value": 7},
                    ),
                ),
            )
        ],
    )
    runner, _executor_value = _turn_runner(
        environment,
        provider,
        _fixture_registry(handler),
    )

    with pytest.raises(ValueError, match="tool_call identifiers must be unique"):
        runner.run(
            ModelRequest(
                "model-tool-run-duplicate-raw-id",
                (ModelMessage("user", "Reject malformed provider calls."),),
                stream=False,
            )
        )

    assert handled == []


def test_provider_tool_turn_does_not_deduplicate_across_turns(tmp_path: Path):
    environment = _environment(tmp_path)
    handled: list[int] = []

    def handler(_context, arguments):
        handled.append(arguments["value"])
        return {"accepted": arguments["value"]}

    first = ModelToolCall(
        "provider-call-across-turn-first",
        "fixture_operation",
        {"value": 5},
    )
    second = ModelToolCall(
        "provider-call-across-turn-second",
        "fixture_operation",
        {"value": 5},
    )
    provider = _ScriptedProvider(
        environment.binding.route,
        [("", (first,)), ("", (second,)), ("Both turns are verified.", ())],
    )
    runner, _executor_value = _turn_runner(
        environment,
        provider,
        _fixture_registry(handler),
    )

    outcome = runner.run(
        ModelRequest(
            "model-tool-run-across-turns",
            (ModelMessage("user", "Run the same call on separate turns."),),
            stream=False,
        )
    )

    assert handled == [5, 5]
    assert outcome.turn_count == 3
    assert outcome.tool_call_count == 2
    assert len(outcome.tool_receipts) == 2


def test_effectful_duplicate_resumes_once_after_exact_approval(tmp_path: Path):
    environment = _environment(tmp_path)
    handled: list[int] = []

    def handler(_context, arguments):
        handled.append(arguments["value"])
        return {"accepted": arguments["value"]}

    first = ModelToolCall(
        "provider-call-effect-first",
        "fixture_operation",
        {"value": 5},
    )
    duplicate = ModelToolCall(
        "provider-call-effect-duplicate",
        "fixture_operation",
        {"value": 5},
    )
    provider = _ScriptedProvider(
        environment.binding.route,
        [("", (first, duplicate)), ("The approved effect completed.", ())],
    )
    runner, executor = _turn_runner(
        environment,
        provider,
        _fixture_registry(handler, effect="workspace_write"),
    )
    request = ModelRequest(
        "model-tool-run-effect-dedup",
        (ModelMessage("user", "Run the approved effect once."),),
        stream=False,
    )

    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        runner.run(request)
    assert pending.value.provider_call == first
    assert handled == []
    assert len(provider.requests) == 1

    now_ns = time.time_ns()
    executor.approve(
        pending.value.invocation,
        environment.binding,
        MediatedToolApproval(
            "approval-model-tool-effect-dedup",
            pending.value.invocation.invocation_sha256,
            "operator-test",
            now_ns - 1_000_000,
            now_ns + 10_000_000_000,
        ),
    )
    outcome = runner.run(request)
    replay = runner.run(request)

    assert handled == [5]
    assert len(provider.requests) == 2
    assert outcome.tool_call_count == 1
    assert len(outcome.tool_receipts) == 1
    assert replay.replayed is True


def test_provider_tool_turn_serializes_nested_immutable_search_result(tmp_path: Path):
    environment = _environment(tmp_path)
    call = ModelToolCall(
        "provider-call-search-1",
        "repository_search",
        {"query": "Agent Rocko", "case_sensitive": True, "max_results": 5},
    )
    provider = _ScriptedProvider(
        environment.binding.route,
        [("", (call,)), ("The search receipt is verified.", ())],
    )
    runner, _executor_value = _turn_runner(environment, provider)

    outcome = runner.run(
        ModelRequest(
            "model-tool-run-nested-search",
            (ModelMessage("user", "Search the repository."),),
            stream=False,
        )
    )

    assert outcome.tool_call_count == 1
    tool_payload = json.loads(next(m.content for m in provider.requests[1].messages if m.tool_call_id == call.call_id))
    assert tool_payload["result"]["match_count"] == 1
    assert tool_payload["result"]["matches"][0]["path"] == "sample.txt"


def test_provider_crash_after_prepare_is_not_replayed(tmp_path: Path):
    environment = _environment(tmp_path)

    class SimulatedProviderCrash(BaseException):
        pass

    crashing = _ScriptedProvider(
        environment.binding.route,
        [SimulatedProviderCrash()],
    )
    runner, _executor_value = _turn_runner(environment, crashing)
    request = ModelRequest(
        "model-tool-run-crash",
        (ModelMessage("user", "Hash sample.txt."),),
        stream=False,
    )
    with pytest.raises(SimulatedProviderCrash):
        runner.run(request)

    replacement = _ScriptedProvider(
        environment.binding.route,
        [("This must not run.", ())],
    )
    load_only = []
    replacement.ensure_model_loaded = lambda **kwargs: load_only.append(True)
    restarted, _executor_value = _turn_runner(environment, replacement)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match="prepared"):
        restarted.run(request)
    assert replacement.requests == []
    assert load_only == [True], 'A load-only preparation never authorizes repeating a dispatched request'
    resource_events = [event["event_type"] for event in environment.broker.events()]
    assert resource_events.count("activity_bound") == 1
    assert resource_events.count("activity_stopped") == 1


def test_mediated_provider_does_not_start_after_its_lease_expires(tmp_path: Path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [("Must not run", ())])
    runner, executor = _turn_runner(environment, provider)
    receipt = environment.broker.lease_view(environment.lease_id).receipt
    executor.clock_ns = lambda: receipt.expires_at_ns + 1
    with pytest.raises(ModelProviderError, match="matching active resource lease"):
        runner.run(ModelRequest("expired-provider-run", (ModelMessage("user", "Hello"),)))
    assert provider.requests == []


def test_effectful_provider_tool_turn_resumes_after_exact_approval_without_model_replay(
    tmp_path: Path,
):
    environment = _environment(tmp_path)
    calls: list[int] = []

    def handler(_context, arguments):
        calls.append(arguments["value"])
        return {"accepted": arguments["value"]}

    registry = _fixture_registry(handler, effect="workspace_write")
    provider_call = ModelToolCall(
        "provider-call-effect-1",
        "fixture_operation",
        {"value": 5},
    )
    provider = _ScriptedProvider(
        environment.binding.route,
        [("", (provider_call,)), ("Approved effect completed.", ())],
    )
    runner, executor = _turn_runner(environment, provider, registry)
    request = ModelRequest(
        "model-tool-run-approval",
        (ModelMessage("user", "Run the approved fixture."),),
        stream=False,
    )

    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        runner.run(request)
    assert calls == []
    assert len(provider.requests) == 1
    now_ns = time.time_ns()
    approval = MediatedToolApproval(
        "approval-model-tool-effect",
        pending.value.invocation.invocation_sha256,
        "operator-test",
        now_ns - 1_000_000,
        now_ns + 10_000_000_000,
    )
    executor.approve(
        pending.value.invocation,
        environment.binding,
        approval,
    )
    outcome = runner.run(request)

    assert calls == [5]
    assert len(provider.requests) == 2
    assert outcome.turn_count == 2
    assert outcome.tool_receipts[0].approval_id == approval.approval_id


def test_provider_tool_turn_limit_stops_before_unfollowable_effect(tmp_path: Path):
    environment = _environment(tmp_path)
    call = ModelToolCall(
        "provider-call-limit-1",
        "repository_file_hash",
        {"path": "sample.txt"},
    )
    provider = _ScriptedProvider(environment.binding.route, [("", (call,))])
    runner, executor = _turn_runner(environment, provider, max_turns=1)
    request = ModelRequest(
        "model-tool-run-limit",
        (ModelMessage("user", "Keep asking forever."),),
        stream=False,
    )

    with pytest.raises(MediatedModelToolTurnLimit, match="final allowed turn"):
        runner.run(request)
    invocation_id = hashlib.sha256(
        "\0".join(
            (
                "model-tool-run-limit",
                "1",
                call.call_id,
                "repository.file_hash",
            )
        ).encode()
    ).hexdigest()[:32]
    assert executor._events(f"model-tool-call-{invocation_id}") == ()  # noqa: SLF001


def test_completed_provider_tool_run_rejects_changed_base_request(tmp_path: Path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [("Done.", ())])
    runner, _executor_value = _turn_runner(environment, provider)
    original = ModelRequest(
        "model-tool-run-collision",
        (ModelMessage("user", "Original objective."),),
        stream=False,
    )
    runner.run(original)
    changed = ModelRequest(
        "model-tool-run-collision",
        (ModelMessage("user", "Changed objective."),),
        stream=False,
    )

    with pytest.raises(MediatedModelToolTurnIndeterminate, match="exact run"):
        runner.run(changed)
