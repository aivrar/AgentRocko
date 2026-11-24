"""The public discovery path must lead to an executable, replay-safe music save."""
from agent_rocko.api_contracts import build_api_contract_application_service_binding
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.contract_spine.json_value import thaw_json_value
from .test_api_contracts import _context as contract_context
from .test_vme_audio_generation import _context as audio_context, _system


def contracts():
    return build_application_service_registry((build_api_contract_application_service_binding(),))


def test_generation_and_status_examples_execute_the_real_owner_scoped_audio_path(tmp_path):
    discovery = contracts()
    def example(action):
        response = discovery.invoke("contracts.read", contract_context("contracts:read"),
            {"action": "examples", "capability_id": "vme.audio", "example_action": action})
        assert response.ok and len(response.result["examples"]) == 1
        return thaw_json_value(response.result["examples"][0]["payload"])
    generate, status = example("generate"), example("operation")
    registry, runtime, artifacts, operations = _system(tmp_path)
    first = registry.invoke("vme.audio", audio_context(), generate)
    assert first.ok, first.error_message
    artifact = artifacts.verify(first.result["artifact"]["artifact_id"])
    assert artifact.media_type == "audio/wav" and artifact.size_bytes > 10000
    assert registry.invoke("vme.audio", audio_context(), generate).result == first.result
    saved = registry.invoke("vme.audio", audio_context(), status)
    assert saved.ok and saved.result["state"] == "completed"
    assert not registry.invoke("vme.audio", audio_context("another-owner"), status).ok
    assert len(artifacts.enumerate_manifests()) == 1


def test_service_named_schema_request_has_actionable_examples_guidance():
    response = contracts().invoke("contracts.read", contract_context("contracts:read"),
        {"action": "schema", "capability_id": "vme.audio"})
    assert not response.ok and response.status == 400
    assert "examples with capability_id" in response.error_message
    assert "exact schema_id" in response.error_message


def test_invented_schema_filename_points_to_manifest_without_echoing_input():
    response = contracts().invoke("contracts.read", contract_context("contracts:read"),
        {"action": "schema", "schema_id": "vme-audio-request.schema.json"})
    assert not response.ok and response.status == 404
    assert "manifest" in response.error_message and "tool.schema" in response.error_message
    assert "vme-audio-request.schema.json" not in response.error_message
