"""Generated native API package and remote contract service checks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.api_contracts import (
    MANIFEST_FILENAME,
    OPENAPI_FILENAME,
    build_api_contract_application_service_binding,
    generate_api_manifest,
    generate_openapi_document,
    load_api_examples,
    validate_api_examples,
)
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
    load_application_service_catalog,
)
from agent_rocko.product_state import MAX_PRODUCT_STATE_PAGE_SIZE


ROOT = Path(__file__).resolve().parents[2]
CONTRACT_ROOT = ROOT / "contracts" / "product"


def _canonical(value) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _context(*scopes: str) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "request-api-contracts",
        ApplicationPrincipal.internal("api-contract-test", scopes),
    )


def test_examples_cover_required_surfaces_and_resolve_real_catalog_routes():
    definitions = load_application_service_catalog()
    examples = load_api_examples()
    assert validate_api_examples(examples, definitions=definitions) == examples
    evidence_example = next(item for item in examples["examples"]
                            if item["id"] == "orchestrator-parent-output-evidence")
    assert evidence_example["method"] == "GET"
    assert evidence_example["capability_id"] == "orchestrators.read"
    assert evidence_example["query"]["action"] == "output_evidence"
    assert all("headers" not in item for item in examples["examples"])
    example_ids = {item["id"] for item in examples["examples"]}
    assert {
        "endpoint-settings-status",
        "endpoint-settings-update",
        "endpoint-settings-remove",
        "omni-minimax-load",
        "omni-minimax-cancel",
        "omni-generic-worker-start",
        "omni-generic-schema",
        "omni-generic-generate",
        "comfy-live-node-search",
        "comfy-live-model-search",
        "comfy-workflow-catalog-save",
        "comfy-workflow-catalog-search",
        "inference-team-plan",
        "inference-team-apply",
        "inference-team-status",
        "inference-team-release",
        "inference-fleet-status",
        "model-catalog",
        "model-inference-local-route",
        "model-hub-search",
        "model-hub-repository",
        "model-hub-download-review",
        "model-hub-download-start",
        "inference-route-load-plan",
        "inference-route-load",
        "inference-route-inventory",
        "inference-route-status",
        "inference-route-release",
        "vme-project-render-analyze",
        "vme-beat-analysis-dry-run",
        "tts-vibevoice-artifact-dry-run",
        "artifact-curation-page",
        "artifact-curation-collections",
        "artifact-curation-preview",
        "artifact-curation-apply",
    } <= example_ids
    indexed_examples = {item["id"]: item for item in examples["examples"]}
    assert indexed_examples['orchestrator-authorize-workflow-builds']['payload'] == {
        'action': 'authorize_workflow_builds', 'workflow_id': 'example-reviewed-workflow',
        'isolated_builds': {'max_candidates': 1},
    }
    assert (
        indexed_examples["vme-beat-analysis-dry-run"]["payload"]["settings"][
            "frequency_focus"
        ]
        == "mid"
    )
    vibevoice = indexed_examples["tts-vibevoice-artifact-dry-run"]["payload"]
    assert vibevoice["model"] == "vibevoice"
    assert len(vibevoice["request"]["reference_artifact_ids"]) == 2
    assert vibevoice["consent"] == {"confirmed": True, "basis": "self"}
    comfy_search = indexed_examples["comfy-live-node-search"]["payload"]
    assert comfy_search == {
        "action": "node_search",
        "instance_id": "comfyui.example",
        "query": "sampler",
        "exact": False,
        "include_schema": False,
        "limit": 50,
    }
    comfy_models = indexed_examples["comfy-live-model-search"]["payload"]
    assert comfy_models == {
        "action": "model_search",
        "instance_id": "comfyui.example",
        "folder": "checkpoints",
        "query": "flux",
        "limit": 50,
    }
    assert indexed_examples["comfy-workflow-catalog-search"]["payload"] == {
        "action": "catalog_search",
        "query": "portrait",
        "tags": ["production"],
        "limit": 25,
    }

    schema = json.loads(
        (CONTRACT_ROOT / "api-examples-v1.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(examples)


@pytest.mark.parametrize("action", ["catalog", "setup_status", "status", "workers", "devices", "model_voices"])
def test_speech_discovery_can_find_an_exact_read_request(action):
    binding = build_api_contract_application_service_binding()
    result = binding.handler(_context("api_contracts:read"), {
        "action": "examples", "capability_id": "tts.manage", "example_action": action,
    })
    assert len(result["examples"]) == 1
    example = result["examples"][0]
    assert example["path"] == "/api/v1/tts/actions"
    assert example["method"] == "POST"
    assert example["query"] == {}
    assert example["payload"] == {"action": action, **({"model": "kokoro"} if action == "model_voices" else {})}


def test_openapi_is_deterministic_and_exactly_matches_generated_file():
    definitions = load_application_service_catalog()
    examples = load_api_examples()
    first = generate_openapi_document(definitions, examples)
    second = generate_openapi_document(definitions, examples)
    installed_path = CONTRACT_ROOT / OPENAPI_FILENAME
    installed = json.loads(installed_path.read_text(encoding="utf-8"))

    assert _canonical(first) == _canonical(second) == _canonical(installed)
    assert installed_path.read_bytes() == _canonical(installed) + b"\n"
    assert first["openapi"] == "3.1.0"
    declared_routes = sum(len(item.routes) for item in definitions)
    generated_routes = sum(len(value) for value in first["paths"].values())
    assert generated_routes == declared_routes
    assert (
        first["paths"]["/api/v1/contracts"]["get"]["x-agent-rocko-capability"][
            "capability_id"
        ]
        == "contracts.read"
    )
    assert (
        first["paths"]["/api/v1/artifacts/{artifact_id}/content"]["get"][
            "x-agent-rocko-capability"
        ]["capability_id"]
        == "artifacts.content"
    )
    capability_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/capabilities"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    artifact_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/artifacts/{artifact_id}/content"]["get"][
            "parameters"
        ]
        if item.get("in") == "query"
    }
    curation_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/artifacts/curation"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    artifact_metadata_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/artifacts/{artifact_id}"]["get"][
            "parameters"
        ]
        if item.get("in") == "query"
    }
    observability_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/observability"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    assert curation_parameters["action"]["schema"]["enum"] == [
        "capabilities",
        "curation_page",
        "curation_collections",
        "media_page",
        "image_validate",
        "storage_budget",
    ]
    assert curation_parameters["limit"]["schema"]["maximum"] == 100
    assert curation_parameters["pinned"]["schema"]["type"] == "boolean"
    assert curation_parameters["expected_curation_revision"]["schema"]["minimum"] == 0
    assert artifact_metadata_parameters == {}
    orchestrator_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/orchestrators"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    resource_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/resources"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    canvas_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/canvases"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    settings_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/settings"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    product_state_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/product/state"]["get"]["parameters"]
        if item.get("in") == "query"
    }
    supplemental_state_parameters = {
        item["name"]: item
        for item in first["paths"]["/api/v1/product/state/supplemental"]["get"][
            "parameters"
        ]
        if item.get("in") == "query"
    }
    assert capability_parameters["include_unavailable"]["schema"]["type"] == ("boolean")
    assert artifact_parameters["start"]["schema"]["type"] == "integer"
    assert artifact_parameters["end_exclusive"]["schema"]["type"] == "integer"
    assert observability_parameters["after_sequence"]["schema"]["type"] == ("integer")
    assert observability_parameters["limit"]["schema"]["type"] == "integer"
    assert orchestrator_parameters["action"]["schema"]["enum"] == [
        "capabilities",
        "skill_catalog",
        "skill_candidates",
        "skill_candidate",
        "skill_suite_run",
        "skill_artifact_state",
        "capsule",
        "inbox",
        "operation",
        "operations",
        "workflow",
        "workflows",
        "workflow_directory",
        "output",
        "assignment",
        "output_evidence",
        "workflow_builds",
        "chat_work_activity",
        "overview",
        "routing",
        "model_selection",
        "snapshot",
        "transcript",
        "chat_activity",
        "saved_chat_activity",
        "campaign",
        "conversation",
        "profiles",
        "storage",
        "retention_preview",
        "workflow_draft",
        "workload_context",
        "projects",
        "project_agents",
        "workspace_tasks",
        "execution_grants",
        "failure_cases",
        "examples",
        "pending_approvals",
        "capsule_directory",
        "role_links",
        "ecosystem_packs_list",
    ]
    assert orchestrator_parameters["request_id"]["schema"]["maxLength"] == 128
    assert orchestrator_parameters["workflow_id"]["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 128,
        "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
    }
    assert orchestrator_parameters["before_sequence"]["schema"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 9_223_372_036_854_775_807,
    }
    assert orchestrator_parameters["limit"]["schema"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 16000,
        "description": "For output/assignment: characters, at most 16000. For operations: streams scanned, at most 64. For workflows/workflow_directory: candidate streams scanned, at most 32 (default 16); permission-filtered pages can be empty with a continuation. For transcript/inbox: entries, at most 100.",
    }
    assert resource_parameters["action"]["schema"]["enum"] == [
        "capabilities",
        "events",
        "hardware",
        "host",
        "snapshot",
    ]
    assert resource_parameters["after_sequence"]["schema"] == {
        "type": "integer",
        "minimum": 0,
        "maximum": 9_223_372_036_854_775_807,
    }
    assert resource_parameters["limit"]["schema"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 999,
    }
    assert canvas_parameters["action"]["required"] is True
    assert canvas_parameters["after_revision"]["schema"] == {
        "type": "integer",
        "minimum": 0,
        "maximum": 9_223_372_036_854_775_807,
    }
    assert canvas_parameters["include_deleted"]["schema"]["type"] == "boolean"
    assert canvas_parameters["canvas_id"]["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 96,
        "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$",
    }
    for name in ("owner_capsule_id", "session_id"):
        assert canvas_parameters[name]["schema"] == {
            "type": "string",
            "minLength": 1,
            "maxLength": 256,
            "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$",
        }
    assert settings_parameters["action"]["schema"]["enum"] == ["capabilities"]
    assert settings_parameters["scopes"]["required"] is False
    assert settings_parameters["scopes"]["schema"]["maxItems"] == 6
    assert settings_parameters["after_sequence"]["schema"] == {
        "type": "integer",
        "minimum": 0,
        "maximum": 9_223_372_036_854_775_807,
    }
    assert set(product_state_parameters) == {
        "operations_after",
        "artifacts_after",
        "supplemental_provider",
        "supplemental_after",
        "operations_limit",
        "artifacts_limit",
        "supplemental_limit",
    }
    for name in ("operations_limit", "artifacts_limit", "supplemental_limit"):
        assert product_state_parameters[name]["schema"] == {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_PRODUCT_STATE_PAGE_SIZE,
        }
    assert product_state_parameters["operations_after"]["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 256,
        "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$",
    }
    assert product_state_parameters["artifacts_after"]["schema"] == {
        "type": "string",
        "minLength": 71,
        "maxLength": 71,
        "pattern": r"^sha256:[0-9a-f]{64}$",
    }
    assert product_state_parameters["supplemental_provider"]["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 128,
        "pattern": r"^[a-z][a-z0-9._-]{0,127}$",
    }
    assert product_state_parameters["supplemental_after"]["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 256,
        "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$",
    }
    assert set(supplemental_state_parameters) == {
        "provider_id",
        "after_item_id",
        "limit",
    }
    assert supplemental_state_parameters["provider_id"]["required"] is True
    assert supplemental_state_parameters["limit"]["schema"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": MAX_PRODUCT_STATE_PAGE_SIZE,
    }
    product_state_operation = first["paths"]["/api/v1/product/state"]["get"]
    assert product_state_operation["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/ProductStateServiceEnvelope"}
    assert product_state_operation["responses"]["200"]["content"]["text/event-stream"][
        "x-event-schema"
    ] == {"$ref": "#/components/schemas/ProductStateStreamEvent"}
    assert first["components"]["schemas"]["ProductStateServiceEnvelope"]["properties"][
        "result"
    ] == {"$ref": "product-state-snapshot.schema.json"}
    assert first["components"]["schemas"]["ProductStateStreamEvent"]["properties"][
        "data"
    ] == {"$ref": "product-state-snapshot.schema.json"}
    supplemental_operation = first["paths"]["/api/v1/product/state/supplemental"]["get"]
    assert supplemental_operation["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/ProductStateSupplementalServiceEnvelope"}
    assert first["components"]["schemas"]["ProductStateSupplementalServiceEnvelope"][
        "properties"
    ]["result"] == {"$ref": "product-state-supplemental-snapshot.schema.json"}


def test_product_state_examples_cover_both_continuation_contracts():
    examples = {item["id"]: item for item in load_api_examples()["examples"]}
    collection = examples["product-state-collection-continuation"]
    assert collection["query"] == {
        "operations_after": "operation-example",
        "artifacts_after": "sha256:" + "0" * 64,
        "operations_limit": "25",
        "artifacts_limit": "25",
    }
    supplemental = examples["product-state-provider-continuation"]
    assert supplemental["query"] == {
        "provider_id": "optional-components",
        "after_item_id": "component:optional-component-example",
        "limit": "25",
    }

    paths = generate_openapi_document()["paths"]
    broad_ids = {
        item["id"]
        for item in paths["/api/v1/product/state"]["get"]["x-agent-rocko-examples"]
    }
    narrow_ids = {
        item["id"]
        for item in paths["/api/v1/product/state/supplemental"]["get"][
            "x-agent-rocko-examples"
        ]
    }
    assert "product-state-collection-continuation" in broad_ids
    assert "product-state-provider-continuation" in narrow_ids


def test_operations_ui_read_examples_cover_inbox_and_host_projections():
    examples = {item["id"]: item for item in load_api_examples()["examples"]}
    assert examples["orchestrator-inbox"]["query"] == {
        "action": "inbox",
        "capsule_id": "rocko",
        "limit": "50",
    }
    assert examples["resource-host"]["query"] == {"action": "host"}


def test_orchestrator_openapi_exposes_the_complete_overview_query_contract():
    document = generate_openapi_document(
        load_application_service_catalog(), load_api_examples()
    )
    parameters = {
        item["name"]: item
        for item in document["paths"]["/api/v1/orchestrators"]["get"]["parameters"]
        if "name" in item
    }
    assert "overview" in parameters["action"]["schema"]["enum"]
    assert "output" in parameters["action"]["schema"]["enum"]
    assert parameters["offset"]["schema"]["type"] == "integer"
    assert parameters["limit"]["schema"]["maximum"] == 16000
    assert parameters["workload_id"]["schema"]["maxLength"] == 256
    assert parameters["operation_ids"]["schema"] == {
        "type": "array",
        "maxItems": 64,
        "uniqueItems": True,
        "items": {
            "type": "string",
            "minLength": 1,
            "maxLength": 256,
            "pattern": "^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$",
        },
    }

    paths = generate_openapi_document()["paths"]
    orchestrator_ids = {
        item["id"]
        for item in paths["/api/v1/orchestrators"]["get"]["x-agent-rocko-examples"]
    }
    resource_ids = {
        item["id"]
        for item in paths["/api/v1/resources"]["get"]["x-agent-rocko-examples"]
    }
    assert "orchestrator-inbox" in orchestrator_ids
    assert "resource-host" in resource_ids


def test_manifest_hashes_every_public_schema_and_validates():
    openapi = generate_openapi_document()
    examples = load_api_examples()
    generated = generate_api_manifest(openapi, examples, contract_root=CONTRACT_ROOT)
    stored = json.loads((CONTRACT_ROOT / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert generated == stored
    assert (
        stored["openapi"]["sha256"] == hashlib.sha256(_canonical(openapi)).hexdigest()
    )
    for entry in stored["schemas"]:
        raw = (CONTRACT_ROOT / entry["schema_id"]).read_bytes()
        assert entry["size_bytes"] == len(raw)
        assert entry["sha256"] == hashlib.sha256(raw).hexdigest()
    assert "orchestrator-inbox-page.schema.json" in {
        entry["schema_id"] for entry in stored["schemas"]
    }

    schema = json.loads(
        (CONTRACT_ROOT / "api-contract-manifest.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(stored)


def test_contract_service_returns_exact_documents_and_rejects_path_selection():
    registry = build_application_service_registry(
        (build_api_contract_application_service_binding(),)
    )
    manifest = registry.invoke(
        "contracts.read",
        _context("contracts:read"),
        {"action": "manifest"},
    )
    assert manifest.ok
    assert manifest.result["openapi"]["document_id"] == OPENAPI_FILENAME
    schema = registry.invoke(
        "contracts.read",
        _context("contracts:read"),
        {"action": "schema", "schema_id": "artifact-range.schema.json"},
    )
    assert schema.ok
    assert schema.result["schema"]["title"] == "Agent Rocko bounded artifact range"
    traversal = registry.invoke(
        "contracts.read",
        _context("contracts:read"),
        {"action": "schema", "schema_id": "../product-artifact-manifest.schema.json"},
    )
    assert traversal.status == 404
    examples = registry.invoke("contracts.read", _context("contracts:read"), {
        "action": "examples", "capability_id": "orchestrators.manage"
    })
    assert examples.ok
    assert all(item["capability_id"] == "orchestrators.manage" for item in examples.result["examples"])
    assert {item["payload"]["action"] for item in examples.result["examples"]} == {
        "create", "create_operation", "run_operation", "create_workflow", "run_workflow", "control_workflow",
        "authorize_workflow_builds", "memory_save", "profiles_save", "capture_skill_candidate",
        "model_select", "routing_rebind",
    }


def test_examples_reject_routes_or_stream_modes_not_present_in_source_contract():
    value = load_api_examples()
    value["examples"][0]["path"] = "/api/v1/not-a-contract"
    with pytest.raises(ValueError, match="route differs"):
        validate_api_examples(value)

    value = load_api_examples()
    item = next(
        entry for entry in value["examples"] if entry["id"] == "resource-snapshot"
    )
    item["stream"] = True
    # resources.read genuinely supports streaming, so change to a non-streaming contract.
    item["capability_id"] = "system.health"
    item["path"] = "/api/v1/system/health"
    with pytest.raises(ValueError, match="stream mode"):
        validate_api_examples(value)


def test_canvas_inspection_examples_match_the_published_action_contract():
    examples = load_api_examples()
    document = generate_openapi_document(load_application_service_catalog(), examples)
    operation = document["paths"]["/api/v1/canvases"]["get"]
    action = next(parameter for parameter in operation["parameters"]
                  if parameter.get("in") == "query" and parameter["name"] == "action")
    validator = Draft202012Validator(action["schema"])
    for example in operation["x-agent-rocko-examples"]:
        validator.validate(example["query"]["action"])


def test_video_audio_finish_examples_are_discoverable_and_execute_the_reviewed_plan():
    from types import SimpleNamespace

    from agent_rocko.finished_media_application_services import (
        build_finished_media_application_service_bindings,
    )
    from agent_rocko.finished_media_contracts import (
        FinishedMediaPlan, compile_finished_media_arguments,
    )
    from agent_rocko.finished_media_runtime import FinishedMediaRuntime

    contracts = build_api_contract_application_service_binding()
    requests = []
    for selector in (
        {"example_id": "media-video-audio-finish"},
        {"example_action": "submit"},
        {"example_action": "status"},
    ):
        result = contracts.handler(_context("api_contracts:read"), {
            "action": "examples", "capability_id": "media.finish", **selector,
        })
        assert len(result["examples"]) == 1
        payload = result["examples"][0]["payload"]
        assert len(json.dumps(payload)) <= 4096
        requests.append(payload)

    analyzed, submitted, status = requests
    plan = FinishedMediaPlan.from_dict(analyzed["plan"])
    Draft202012Validator(json.loads(
        (CONTRACT_ROOT / "finished-media-plan.schema.json").read_bytes()
    )).validate(analyzed["plan"])
    assert analyzed["plan"] == submitted["plan"]
    assert status["operation_id"] == submitted["operation_id"]
    argv = compile_finished_media_arguments(
        plan, ffmpeg_executable="ffmpeg", input_path="input.mp4", output_path="output.mp4",
        input_duration_seconds=10, input_has_audio=True, input_has_video=True,
    )
    assert argv[argv.index("-c:v") + 1] == "copy"
    assert "-vf" not in argv and "-ss" not in argv and "-t" not in argv
    assert argv[argv.index("-af") + 1] == "loudnorm=I=-16:TP=-1.5:LRA=11"

    class RecordingRuntime(FinishedMediaRuntime):
        def __init__(self):
            self.calls = []

        def analyze(self, value):
            self.calls.append(("analyze", value.plan_sha256))
            return {"execution_ready": True, "plan": value.as_dict()}

        def submit(self, value, **kwargs):
            self.calls.append(("submit", value.plan_sha256, kwargs))
            return SimpleNamespace(as_dict=lambda: {"operation_id": kwargs["operation_id"]})

        def operation(self, operation_id):
            self.calls.append(("status", operation_id))
            return SimpleNamespace(as_dict=lambda: {"operation_id": operation_id})

    runtime = RecordingRuntime()
    binding = build_finished_media_application_service_bindings(runtime)[0]
    context = _context("media:finish")
    assert binding.handler(context, analyzed)["execution_ready"] is True
    assert binding.handler(context, submitted)["operation"]["operation_id"] == status["operation_id"]
    binding.handler(context, status)
    assert runtime.calls[0][1] == runtime.calls[1][1] == plan.plan_sha256
    assert runtime.calls[1][2]["owner_id"] == context.principal.principal_id
    assert runtime.calls[1][2]["idempotency_key"] == submitted["idempotency_key"]
    assert runtime.calls[2] == ("status", status["operation_id"])


def test_media_page_example_finds_saved_music_before_newer_narration(tmp_path):
    from agent_rocko.product_application_services import build_core_product_application_services
    from agent_rocko.product_artifacts import ProductArtifactStore

    examples = build_api_contract_application_service_binding().handler(_context("api_contracts:read"), {
        "action": "examples", "capability_id": "artifacts.read", "example_action": "media_page",
    })["examples"]
    assert len(examples) == 1
    payload = dict(examples[0]["query"])
    assert payload["query"] and payload["family"] == "audio"
    payload["limit"] = 1
    store = ProductArtifactStore(tmp_path / "artifacts")
    music = store.put_bytes(b"saved soundtrack", media_type="audio/wav", producer="fixture-music")
    for index in range(20):
        store.put_bytes(f"new voice {index}".encode(), media_type="audio/wav", producer="fixture-speech")
    services = build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store)
    filtered = services.invoke("artifacts.read", _context("artifacts:read"), payload)
    assert filtered.ok
    assert [row["artifact_id"] for row in filtered.as_dict()["result"]["artifacts"]] == [music.artifact_id]
    unfiltered = services.invoke("artifacts.read", _context("artifacts:read"), {**payload, "query": ""})
    assert unfiltered.ok
    assert unfiltered.as_dict()["result"]["artifacts"][0]["artifact_id"] != music.artifact_id
