from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.mediated_external_operations import (
    EXTERNAL_OPERATION_ACTIVITY_KIND,
    MediatedExternalOperationCancelled,
    MediatedExternalOperationError,
    ReviewedExternalOperation,
    ReviewedExternalOperationBinding,
    ReviewedExternalOperationCatalog,
)
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]


def _vector(
    *,
    cpu: int = 100,
    ram: int = 1024,
    processes: int = 1,
    network_receive: int = 0,
    network_send: int = 0,
    vram: dict[str, int] | None = None,
) -> ResourceVector:
    return ResourceVector(
        cpu,
        ram,
        processes,
        0,
        0,
        vram or {},
        network_receive,
        network_send,
    )


def _operation(family: str) -> ReviewedExternalOperation:
    resources = {
        "browser": _vector(network_receive=100, network_send=100),
        "computer": _vector(),
        "creator": _vector(cpu=500, ram=4096),
    }
    return ReviewedExternalOperation(
        operation_id=f"{family}.observe",
        family=family,
        version="1.0.0",
        description=f"Perform one exact reviewed {family} observation.",
        argument_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "resource_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64,
                }
            },
            "required": ["resource_id"],
        },
        required_resources=resources[family],
        timeout_seconds=5,
        max_result_bytes=8192,
    )


def _binding(family: str, handler=None) -> ReviewedExternalOperationBinding:
    return ReviewedExternalOperationBinding(
        _operation(family),
        f"backend.{family}.reviewed",
        "1.0.0",
        handler or (lambda _context, arguments: {"seen": arguments["resource_id"]}),
    )


def _admitted(tmp_path: Path, *, resources: ResourceVector | None = None):
    available = _vector(
        cpu=2000,
        ram=16 * 1024,
        processes=8,
        network_receive=1000,
        network_send=1000,
    )
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "broker.sqlite3",
        ResourceBudget(available, zero, zero),
    )
    now_ns = time.time_ns()
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-external-1",
        "operation-external-1",
        "workload-external-1",
        "tool",
        "capsule-external-1",
        AdmissionClass("batch"),
        resources or available,
        now_ns,
        120 * 1_000_000_000,
        100,
        True,
    )
    outcome = broker.admit(request, now_ns=now_ns)
    assert outcome.receipt is not None
    receipt = outcome.receipt
    context = MediatedToolContext(
        tmp_path,
        request.operation_id,
        request.workload_id,
        "invocation-external-1",
        receipt.lease_id,
        receipt.fencing_token,
        now_ns + 1,
    )
    return broker, receipt, context, now_ns


def _validator() -> Draft202012Validator:
    resources = {}
    schemas = {}
    for path in (ROOT / "contracts" / "product").glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        resource = Resource.from_contents(schema, default_specification=DRAFT202012)
        resources[path.name] = resource
        resources[schema["$id"]] = resource
        schemas[path.name] = schema
    return Draft202012Validator(
        schemas["mediated-external-operation.schema.json"],
        registry=Registry().with_resources(resources.items()),
    )


def test_external_catalog_seals_all_operations_into_backend_definitions(tmp_path):
    broker, _receipt, _context, now_ns = _admitted(tmp_path)
    catalog = ReviewedExternalOperationCatalog(
        broker,
        tuple(_binding(family) for family in ("browser", "computer", "creator")),
        clock_ns=lambda: now_ns + 1,
    )
    validator = _validator()
    validator.validate(catalog.as_dict())
    backend_bindings = catalog.backend_bindings()
    registry = default_mediated_tool_registry(
        backend_tool_catalog=MediatedBackendToolCatalog(backend_bindings)
    )

    assert [binding.definition.tool_id for binding in backend_bindings] == [
        "browser.observe",
        "computer.observe",
        "creator.observe",
    ]
    assert all(
        binding.definition.implementation_sha256 == catalog.catalog_sha256
        for binding in backend_bindings
    )
    assert registry.resolve("creator.observe", "1.0.0").definition.category == "creator"


@pytest.mark.parametrize("family", ("browser", "computer", "creator"))
def test_external_operation_is_h2_attributed_and_residue_free(tmp_path, family):
    broker, receipt, context, now_ns = _admitted(tmp_path)
    catalog = ReviewedExternalOperationCatalog(
        broker,
        (_binding(family),),
        clock_ns=lambda: now_ns + 1,
    )
    backend = catalog.backend_bindings()[0]

    result = backend.handler(context, {"resource_id": "reviewed-1"})

    assert result["external_family"] == family
    assert result["result"] == {"seen": "reviewed-1"}
    assert result["lease_id"] == receipt.lease_id
    assert result["generic_execution_used"] is False
    assert result["activity_kind"] == EXTERNAL_OPERATION_ACTIVITY_KIND[family]
    _validator().validate(result)
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.activity_bindings()[0].status == "stopped"
    assert broker.lease_view(receipt.lease_id).status == "active"


def test_external_operation_rejects_resource_shortfall_and_stale_fence(tmp_path):
    broker, _receipt, context, now_ns = _admitted(
        tmp_path,
        resources=_vector(cpu=100, ram=1024, processes=1),
    )
    called = False

    def handler(_context, _arguments):
        nonlocal called
        called = True
        return {"ok": True}

    catalog = ReviewedExternalOperationCatalog(
        broker,
        (_binding("creator", handler),),
        clock_ns=lambda: now_ns + 1,
    )
    execute = catalog.backend_bindings()[0].handler

    with pytest.raises(MediatedExternalOperationError, match="resource envelope"):
        execute(context, {"resource_id": "reviewed-1"})
    with pytest.raises(MediatedExternalOperationError, match="exact active H2 lease"):
        execute(
            replace(context, fencing_token=context.fencing_token + 1),
            {"resource_id": "reviewed-1"},
        )
    assert called is False
    assert broker.activity_bindings() == ()


def test_external_operation_cancellation_after_handler_closes_activity(tmp_path):
    broker, _receipt, context, now_ns = _admitted(tmp_path)
    cancellation = threading.Event()

    def handler(_context, _arguments):
        cancellation.set()
        return {"late": True}

    catalog = ReviewedExternalOperationCatalog(
        broker,
        (_binding("browser", handler),),
        clock_ns=lambda: now_ns + 1,
    )

    with pytest.raises(MediatedExternalOperationCancelled, match="was cancelled"):
        catalog.backend_bindings()[0].handler(
            replace(context, cancellation=cancellation),
            {"resource_id": "reviewed-1"},
        )
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.activity_bindings()[0].status == "stopped"


def test_external_operation_rejects_late_or_non_json_result_and_closes_activity(
    tmp_path,
):
    broker, _receipt, context, now_ns = _admitted(tmp_path)
    observed = {"now": now_ns + 1}

    def late_handler(_context, _arguments):
        observed["now"] = now_ns + 6 * 1_000_000_000
        return {"late": True}

    late_catalog = ReviewedExternalOperationCatalog(
        broker,
        (_binding("browser", late_handler),),
        clock_ns=lambda: observed["now"],
    )
    with pytest.raises(MediatedExternalOperationError, match="reviewed timeout"):
        late_catalog.backend_bindings()[0].handler(
            context, {"resource_id": "reviewed-1"}
        )
    assert broker.activity_bindings(active_only=True) == ()

    invalid_catalog = ReviewedExternalOperationCatalog(
        broker,
        (_binding("computer", lambda _context, _arguments: {"bad": b"bytes"}),),
        clock_ns=lambda: now_ns + 1,
    )
    with pytest.raises(TypeError, match="JSON serializable"):
        invalid_catalog.backend_bindings()[0].handler(
            replace(context, invocation_id="invocation-external-2"),
            {"resource_id": "reviewed-1"},
        )
    assert broker.activity_bindings(active_only=True) == ()


def test_external_catalog_rejects_unbounded_or_duplicate_operations(tmp_path):
    broker, _receipt, _context, now_ns = _admitted(tmp_path)
    with pytest.raises(ValueError, match="browser, computer, or creator"):
        replace(_operation("browser"), family="publication")
    with pytest.raises(ValueError, match="duplicate"):
        ReviewedExternalOperationCatalog(
            broker,
            (_binding("browser"), _binding("browser")),
            clock_ns=lambda: now_ns + 1,
        )
