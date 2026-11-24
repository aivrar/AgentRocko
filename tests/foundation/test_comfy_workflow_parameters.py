"""CPU-only proofs for strict no-effect saved Comfy parameterization."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

import agent_rocko.comfy_workflow_parameters as parameter_module
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
    load_application_service_catalog,
)
from agent_rocko.comfy_application_services import (
    build_comfy_application_service_bindings,
)
from agent_rocko.comfy_api import ComfyWorkflowValidationError
from agent_rocko.comfy_workflow_catalog import ComfyWorkflowCatalog
from agent_rocko.comfy_workflow_parameters import (
    ComfyWorkflowParameterCancelled,
    ComfyWorkflowParameterConflict,
    ComfyWorkflowParameterError,
    materialize_comfy_catalog_workflow,
)
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "contracts" / "product"
WORKFLOW = {
    "1": {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": "old prompt"},
        "_meta": {"title": "Positive prompt"},
    },
    "2": {
        "class_type": "KSampler",
        "inputs": {
            "seed": 7,
            "steps": 20,
            "cfg": 7.5,
            "sampler_name": "euler",
            "scheduler": "normal",
            "model": ["9", 0],
            "positive": ["1", 0],
            "latent_image": ["3", 0],
        },
        "_meta": {"title": "Sampler"},
    },
    "3": {
        "class_type": "EmptyLatentImage",
        "inputs": {"width": 512, "height": 512, "batch_size": 1},
    },
    "9": {
        "class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": "models/base.safetensors"},
    },
}


class _NoInstances:
    @staticmethod
    def instances():
        return ()

    @staticmethod
    def resolve(_instance_id=None):
        raise KeyError("no Comfy instance")


class _CancelAfterGetCatalog(ComfyWorkflowCatalog):
    def __init__(self, *args, cancel_event: threading.Event, **kwargs):
        super().__init__(*args, **kwargs)
        self._cancel_event = cancel_event

    def get(self, workflow_id: str, *, include_workflow: bool = True):
        result = super().get(workflow_id, include_workflow=include_workflow)
        self._cancel_event.set()
        return result


def _catalog(tmp_path, *, name: str = "catalog") -> ComfyWorkflowCatalog:
    return ComfyWorkflowCatalog(
        DurableJobDocumentStore(tmp_path / f"{name}.sqlite3"),
        ProductArtifactStore(tmp_path / "artifacts"),
    )


def _saved_source(
    tmp_path,
    *,
    workflow=WORKFLOW,
    workflow_id: str = "parameter-base",
) -> tuple[ComfyWorkflowCatalog, dict]:
    catalog = _catalog(tmp_path)
    catalog.save(
        workflow_id=workflow_id,
        owner_id="operator-one",
        name="Parameter Base",
        description="Static materialization fixture",
        tags=("parameters",),
        workflow=workflow,
        expected_revision=0,
        idempotency_key=f"save-{workflow_id}-1",
    )
    return catalog, dict(catalog.get(workflow_id, include_workflow=True))


def _materialize(source: dict, bindings, **overrides):
    arguments = {
        "workflow_id": source["workflow_id"],
        "expected_revision": source["revision"],
        "expected_change_token": source["change_token"],
        "bindings": bindings,
    }
    arguments.update(overrides)
    return materialize_comfy_catalog_workflow(source, **arguments)


def _binding(node_id: str, input_name: str, value):
    return {
        "selector": {
            "kind": "node_input",
            "node_id": node_id,
            "input": input_name,
        },
        "value": value,
    }


def _schema_validator() -> Draft202012Validator:
    resources = []
    selected = None
    for path in SCHEMA_ROOT.glob("*.schema.json"):
        value = json.loads(path.read_text(encoding="utf-8"))
        resource = Resource.from_contents(value, default_specification=DRAFT202012)
        resources.append((value["$id"], resource))
        if path.name == "comfy-workflow-materialization.schema.json":
            selected = value
    assert selected is not None
    Draft202012Validator.check_schema(selected)
    return Draft202012Validator(selected, registry=Registry().with_resources(resources))


def test_materialization_is_deterministic_exact_and_does_not_mutate_source_or_catalog(
    tmp_path,
):
    catalog, source = _saved_source(tmp_path)
    original_source = json.loads(json.dumps(source["workflow"]))
    original_history = catalog.store.history(source["workflow_id"])
    original_manifests = catalog.artifact_store.enumerate_manifests(limit=100)
    original_references = catalog.artifact_store.references(
        source["workflow_artifact_id"]
    )
    bindings = [
        {
            "selector": {"kind": "alias", "alias": "seed"},
            "value": 99,
        },
        {
            "selector": {
                "kind": "title_input",
                "title": "Positive prompt",
                "input": "text",
            },
            "value": "new prompt",
        },
        _binding("9", "ckpt_name", "models/new.safetensors"),
        {
            "selector": {"kind": "alias", "alias": "width"},
            "value": 768,
        },
    ]

    first = _materialize(source, bindings)
    second = _materialize(source, tuple(reversed(bindings)))

    assert first == second
    assert first["workflow"]["1"]["inputs"]["text"] == "new prompt"
    assert first["workflow"]["2"]["inputs"]["seed"] == 99
    assert first["workflow"]["3"]["inputs"]["width"] == 768
    assert first["analysis"]["model_references"] == ["models/new.safetensors"]
    assert first["source"] == {
        "workflow_id": source["workflow_id"],
        "owner_id": source["owner_id"],
        "revision": source["revision"],
        "generation": source["generation"],
        "change_token": source["change_token"],
        "workflow_artifact_id": source["workflow_artifact_id"],
        "workflow_sha256": source["analysis"]["workflow_sha256"],
    }
    assert set(first["effects"].values()) == {False}
    assert first["static_valid"] is True
    assert first["live_readiness"] == "unknown"
    assert source["workflow"] == original_source
    assert catalog.get(source["workflow_id"])["workflow"] == original_source
    assert catalog.store.history(source["workflow_id"]) == original_history
    assert catalog.artifact_store.enumerate_manifests(limit=100) == original_manifests
    assert (
        catalog.artifact_store.references(source["workflow_artifact_id"])
        == original_references
    )
    assert catalog.recovery_journal.pending() == ()
    _schema_validator().validate(first)


@pytest.mark.parametrize("field", ["revision", "change_token"])
def test_materialization_rejects_stale_source_identity(tmp_path, field):
    _catalog_owner, source = _saved_source(tmp_path)
    overrides = (
        {"expected_revision": source["revision"] + 1}
        if field == "revision"
        else {"expected_change_token": "0" * 64}
    )

    with pytest.raises(ComfyWorkflowParameterConflict, match="revision or change token"):
        _materialize(source, [_binding("2", "seed", 8)], **overrides)


def test_ambiguous_title_and_fixed_alias_fail_closed(tmp_path):
    ambiguous = json.loads(json.dumps(WORKFLOW))
    ambiguous["4"] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": 8,
            "steps": 10,
            "cfg": 5.0,
            "model": ["9", 0],
        },
        "_meta": {"title": "Sampler"},
    }
    ambiguous["5"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": "negative prompt"},
        "_meta": {"title": "Negative prompt"},
    }
    _catalog_owner, source = _saved_source(tmp_path, workflow=ambiguous)

    with pytest.raises(ComfyWorkflowParameterError, match="alias is ambiguous"):
        _materialize(
            source,
            [{"selector": {"kind": "alias", "alias": "seed"}, "value": 10}],
        )
    with pytest.raises(ComfyWorkflowParameterError, match="title is ambiguous"):
        _materialize(
            source,
            [
                {
                    "selector": {
                        "kind": "title_input",
                        "title": "Sampler",
                        "input": "steps",
                    },
                    "value": 30,
                }
            ],
        )
    with pytest.raises(ComfyWorkflowParameterError, match="alias is ambiguous"):
        _materialize(
            source,
            [{"selector": {"kind": "alias", "alias": "prompt"}, "value": "x"}],
        )
    with pytest.raises(ComfyWorkflowParameterError, match="alias is unsupported"):
        _materialize(
            source,
            [
                {
                    "selector": {"kind": "alias", "alias": "positive_prompt"},
                    "value": "x",
                }
            ],
        )


@pytest.mark.parametrize(
    ("bindings", "message"),
    [
        ([_binding("2", "missing", 1)], "input does not exist"),
        ([_binding("2", "model", 1)], "graph edge"),
        ([_binding("2", "seed", "not-an-integer")], "value kind differs"),
        ([_binding("2", "seed", [1, 2])], "JSON scalar"),
        ([_binding("2", "cfg", float("nan"))], "must be finite"),
        ([_binding("1", "text", "x" * 16384)], "byte limit"),
        (
            [_binding("2", "seed", 8), _binding("2", "seed", 9)],
            "same node input",
        ),
    ],
)
def test_invalid_or_unsafe_parameter_targets_and_values_are_rejected(
    tmp_path, bindings, message
):
    _catalog_owner, source = _saved_source(tmp_path)

    with pytest.raises(ComfyWorkflowParameterError, match=message):
        _materialize(source, bindings)


def test_binding_count_response_size_and_post_validation_remain_bounded(
    tmp_path, monkeypatch
):
    _catalog_owner, source = _saved_source(tmp_path)
    with pytest.raises(ComfyWorkflowParameterError, match="bounded non-empty array"):
        _materialize(source, [_binding("2", "seed", 8)] * 129)

    with pytest.raises(
        ComfyWorkflowValidationError, match="workflow model reference is unsafe"
    ):
        _materialize(source, [_binding("9", "ckpt_name", "../escape.safetensors")])

    monkeypatch.setattr(
        parameter_module,
        "MAX_COMFY_WORKFLOW_MATERIALIZATION_RESPONSE_BYTES",
        256,
    )
    with pytest.raises(ComfyWorkflowParameterError, match="byte limit"):
        _materialize(source, [_binding("2", "seed", 8)])


def test_cancellation_during_resolve_returns_no_graph_and_leaves_source_unchanged(
    tmp_path,
):
    _catalog_owner, source = _saved_source(tmp_path)
    original = json.loads(json.dumps(source["workflow"]))
    checks = 0

    def cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 3

    with pytest.raises(ComfyWorkflowParameterCancelled, match="cancelled"):
        materialize_comfy_catalog_workflow(
            source,
            workflow_id=source["workflow_id"],
            expected_revision=source["revision"],
            expected_change_token=source["change_token"],
            bindings=[_binding("2", "seed", 8), _binding("2", "steps", 21)],
            cancel_check=cancelled,
        )

    assert source["workflow"] == original


def test_authenticated_service_materializes_on_existing_capability_without_runtime_effect(
    tmp_path,
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    catalog = ComfyWorkflowCatalog(
        DurableJobDocumentStore(tmp_path / "catalog.sqlite3"), artifacts
    )
    runtime = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "operations.sqlite3"),
        artifacts,
        _NoInstances(),
    )
    saved = catalog.save(
        workflow_id="service-parameters",
        owner_id="operator-one",
        name="Service Parameters",
        description="No-effect service fixture",
        tags=("service",),
        workflow=WORKFLOW,
        expected_revision=0,
        idempotency_key="save-service-parameters",
    )
    registry = build_application_service_registry(
        build_comfy_application_service_bindings(runtime, catalog=catalog)
    )
    context = ApplicationServiceContext(
        "materialize-service-request",
        ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)),
    )
    before_history = catalog.store.history("service-parameters")
    before_manifests = artifacts.enumerate_manifests(limit=100)

    response = registry.invoke(
        "comfy.workflows",
        context,
        {
            "action": "catalog_materialize",
            "workflow_id": "service-parameters",
            "expected_revision": saved["revision"],
            "expected_change_token": saved["change_token"],
            "bindings": [_binding("2", "seed", 1234)],
        },
    )

    assert response.ok
    assert response.result["workflow"]["2"]["inputs"]["seed"] == 1234
    assert set(response.result["effects"].values()) == {False}
    assert catalog.store.history("service-parameters") == before_history
    assert artifacts.enumerate_manifests(limit=100) == before_manifests
    assert runtime.operation_store.enumerate_current() == ()
    assert runtime.list_instances() == ()

    definitions = {
        item.capability_id: item for item in load_application_service_catalog()
    }
    definition = definitions["comfy.workflows"]
    assert definition.execution_boundaries == ("in_process", "private_worker")
    assert definition.operation_modes == ("immediate", "job", "streaming")
    assert [(route.method, route.path) for route in definition.routes] == [
        ("POST", "/api/v1/comfy/workflows")
    ]
    product = json.loads(
        (ROOT / "config/product/agent-rocko.json").read_text(encoding="utf-8")
    )
    assert product["product"]["ingress"]["port"] == 10190


def test_service_stale_cancelled_deadline_and_extra_fields_fail_closed(tmp_path):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    catalog = ComfyWorkflowCatalog(
        DurableJobDocumentStore(tmp_path / "catalog.sqlite3"), artifacts
    )
    runtime = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "operations.sqlite3"),
        artifacts,
        _NoInstances(),
    )
    saved = catalog.save(
        workflow_id="service-refusal",
        owner_id="operator-one",
        name="Service Refusal",
        description="Strict refusal fixture",
        tags=(),
        workflow=WORKFLOW,
        expected_revision=0,
        idempotency_key="save-service-refusal",
    )
    registry = build_application_service_registry(
        build_comfy_application_service_bindings(runtime, catalog=catalog)
    )
    principal = ApplicationPrincipal.internal("operator-one", ("comfy:invoke",))
    payload = {
        "action": "catalog_materialize",
        "workflow_id": "service-refusal",
        "expected_revision": saved["revision"],
        "expected_change_token": saved["change_token"],
        "bindings": [_binding("2", "seed", 1234)],
    }
    before_history = catalog.store.history("service-refusal")

    stale = registry.invoke(
        "comfy.workflows",
        ApplicationServiceContext("stale-materialize", principal),
        {**payload, "expected_revision": 2},
    )
    assert stale.status == 409
    assert stale.error_code == "comfy.conflict"

    cancelled_event = threading.Event()
    cancelled_event.set()
    cancelled = registry.invoke(
        "comfy.workflows",
        ApplicationServiceContext(
            "cancelled-materialize", principal, cancel_event=cancelled_event
        ),
        payload,
    )
    assert cancelled.status == 409
    assert cancelled.error_code == "capability.cancelled"

    deadline = registry.invoke(
        "comfy.workflows",
        ApplicationServiceContext(
            "expired-materialize",
            principal,
            deadline_monotonic_ns=max(1, time.monotonic_ns() - 1),
        ),
        payload,
    )
    assert deadline.status == 408
    assert deadline.error_code == "capability.deadline_exceeded"

    extra = registry.invoke(
        "comfy.workflows",
        ApplicationServiceContext("extra-materialize", principal),
        {**payload, "instance_id": "must-not-be-accepted"},
    )
    assert extra.status == 400
    assert extra.error_code == "comfy.invalid_request"
    assert catalog.store.history("service-refusal") == before_history
    assert runtime.operation_store.enumerate_current() == ()


def test_service_rechecks_cancellation_and_deadline_after_catalog_read(
    tmp_path, monkeypatch
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    cancel_event = threading.Event()
    catalog = _CancelAfterGetCatalog(
        DurableJobDocumentStore(tmp_path / "cancel-catalog.sqlite3"),
        artifacts,
        cancel_event=cancel_event,
    )
    runtime = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "operations.sqlite3"),
        artifacts,
        _NoInstances(),
    )
    saved = catalog.save(
        workflow_id="post-read-stop",
        owner_id="operator-one",
        name="Post-read Stop",
        description="Cancellation and deadline fixture",
        tags=(),
        workflow=WORKFLOW,
        expected_revision=0,
        idempotency_key="save-post-read-stop",
    )
    registry = build_application_service_registry(
        build_comfy_application_service_bindings(runtime, catalog=catalog)
    )
    principal = ApplicationPrincipal.internal("operator-one", ("comfy:invoke",))
    payload = {
        "action": "catalog_materialize",
        "workflow_id": "post-read-stop",
        "expected_revision": saved["revision"],
        "expected_change_token": saved["change_token"],
        "bindings": [_binding("2", "seed", 1234)],
    }
    history = catalog.store.history("post-read-stop")

    cancelled = registry.invoke(
        "comfy.workflows",
        ApplicationServiceContext(
            "cancel-after-catalog-get", principal, cancel_event=cancel_event
        ),
        payload,
    )
    assert cancelled.status == 409
    assert cancelled.error_code == "comfy.cancelled"
    assert catalog.store.history("post-read-stop") == history

    cancel_event.clear()
    deadline_checks = 0

    def staged_deadline(_context, *, now_ns=None):
        nonlocal deadline_checks
        assert now_ns is None
        deadline_checks += 1
        return deadline_checks >= 3

    monkeypatch.setattr(ApplicationServiceContext, "deadline_expired", staged_deadline)
    deadline = registry.invoke(
        "comfy.workflows",
        ApplicationServiceContext(
            "deadline-after-catalog-get",
            principal,
            deadline_monotonic_ns=time.monotonic_ns() + 10**12,
        ),
        payload,
    )
    assert deadline.status == 408
    assert deadline.error_code == "comfy.deadline_exceeded"
    assert deadline_checks == 3
    assert catalog.store.history("post-read-stop") == history
    assert runtime.operation_store.enumerate_current() == ()


def test_materialization_request_and_result_match_published_schema(tmp_path):
    _catalog_owner, source = _saved_source(tmp_path)
    request = {
        "action": "catalog_materialize",
        "workflow_id": source["workflow_id"],
        "expected_revision": source["revision"],
        "expected_change_token": source["change_token"],
        "bindings": [_binding("2", "seed", 100)],
    }
    result = _materialize(source, request["bindings"])
    validator = _schema_validator()

    validator.validate(request)
    validator.validate(result)
