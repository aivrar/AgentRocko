from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime

from .test_comfy_api import WORKFLOW, _server
from .test_comfy_workflow_runtime import _runtime


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = ROOT / "contracts" / "product"


def _schema(name: str):
    value = json.loads((SCHEMA_ROOT / name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(value)
    return Draft202012Validator(value)


def test_comfy_workflow_and_launch_contracts_validate_runtime_values():
    _schema("comfy-api-workflow.schema.json").validate(WORKFLOW)
    launch = ComfyLaunchConfiguration(
        "fixture", 18388, (), {}, 1024, vram_mode="cpu", preview_method="none"
    )
    _schema("comfy-launch.schema.json").validate(launch.as_dict())


def test_durable_comfy_operation_document_matches_published_contract(tmp_path):
    with _server() as (_state, port):
        runtime, _directory = _runtime(tmp_path, port)
        assert isinstance(runtime, ComfyWorkflowRuntime)
        runtime.submit(
            WORKFLOW,
            operation_id="schema-comfy-op",
            owner_id="operator-one",
            idempotency_key="schema-request",
        )
        document = runtime.operation_store.load("schema-comfy-op").document
        _schema("comfy-workflow-operation.schema.json").validate(dict(document))
