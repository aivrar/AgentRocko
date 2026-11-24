import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.contract_spine import (
    SESSION_IDENTITY_SCHEMA_VERSION,
    SessionIdentity,
)
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    session_stream_id,
)
from agent_rocko.harness_routing import (
    compose_routed_model_prompt,
    default_harness_routing_policy,
)
from agent_rocko.model_provider import (
    ModelExecutionResult,
    ModelMessage,
    ModelRoute,
)


ROOT = Path(__file__).resolve().parents[2]


def _schema(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_canonical_harness_event_matches_published_product_contract(tmp_path: Path):
    session = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION,
        "agent_rocko",
        "build-1",
        "instance-1",
        "session-1",
    )
    store = HarnessEventStore(tmp_path / "events.sqlite3")
    event = store.append_command(
        command_id="command-1",
        command={"action": "test"},
        stream_id=session_stream_id(session),
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="request-1",
        events=(HarnessEventSpec("chat.user.message", {"content": "hello"}),),
    )[0]
    session_schema = _schema(ROOT / "contracts/spine/session-identity.schema.json")
    registry = Registry().with_resource(
        "https://agent-rocko.local/contracts/spine/session-identity.schema.json",
        Resource.from_contents(session_schema, default_specification=DRAFT202012),
    )
    event_schema = _schema(ROOT / "contracts/product/harness-event.schema.json")

    Draft202012Validator.check_schema(event_schema)
    Draft202012Validator(event_schema, registry=registry).validate(event.as_dict())


def test_normalized_model_result_matches_published_product_contract():
    content = "hello"
    result = ModelExecutionResult(
        request_id="request-1",
        provider_id="local.test",
        endpoint_origin="http://127.0.0.1:18001",
        requested_model="model",
        observed_model="model",
        privacy="local_only",
        content=content,
        finish_reason="stop",
        usage=None,
        started_at_ns=1,
        completed_at_ns=2,
        latency_ms=1,
        time_to_first_token_ms=0.5,
        stream_event_count=1,
        response_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )
    contract = _schema(ROOT / "contracts/product/model-execution.schema.json")

    Draft202012Validator.check_schema(contract)
    Draft202012Validator(contract).validate(result.as_dict())


def test_routing_policy_and_receipt_match_published_product_contracts():
    policy = default_harness_routing_policy()
    binding = policy.bind(
        "operation.repository-analysis.worker",
        ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "model"),
        core_system_prompt="Immutable core",
    )
    receipt = compose_routed_model_prompt(
        binding,
        (ModelMessage("system", "Immutable core"), ModelMessage("user", "inspect")),
    ).receipt()
    policy_contract = _schema(
        ROOT / "contracts/product/harness-routing-policy.schema.json"
    )
    receipt_contract = _schema(
        ROOT / "contracts/product/harness-routing-receipt.schema.json"
    )

    Draft202012Validator.check_schema(policy_contract)
    Draft202012Validator(policy_contract).validate(policy.as_dict())
    Draft202012Validator.check_schema(receipt_contract)
    Draft202012Validator(receipt_contract).validate(receipt)
