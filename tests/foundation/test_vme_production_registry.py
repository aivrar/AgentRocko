"""Exercise the immutable service boundary used by both the UI and model calls."""
import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceRegistry,
    declare_application_service_catalog, load_application_service_catalog,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.api_contracts import load_api_examples
from agent_rocko.vme_application_services import VmeApplicationAuthority, build_vme_application_service_bindings
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.vme_application_services import build_vme_render_application_service_binding
from agent_rocko.vme_render_runtime import VmeProjectRenderRuntime


@pytest.mark.parametrize("action", ["production_preview", "production_create"])
def test_nested_production_uses_the_real_frozen_registry_boundary(tmp_path, action):
    projects = AgentRockoVmeProjectStore(tmp_path / "projects")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    image = artifacts.put_bytes(b"\x89PNG\r\n\x1a\nfixture", media_type="image/png", producer="test")
    audio = artifacts.put_bytes(b"RIFF\x00\x00\x00\x00WAVEfixture", media_type="audio/wav", producer="test")
    authority = VmeApplicationAuthority(projects, artifacts, tmp_path / "vme.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_vme_application_service_bindings(authority):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    context = ApplicationServiceContext("production-boundary", ApplicationPrincipal.internal("owner", ("vme:projects",)))
    payload = {"action": action, "project": {"kind": "named", "name": "Nested production"}, "production": {
        "title": "Nested production", "output": {"width": 640, "height": 360, "fps": 24},
        "shots": [{"id": "scene-one", "artifact_id": image.artifact_id, "duration": 4, "caption": "Welcome"}],
        "audio_tracks": [{"id": "voice", "artifact_id": audio.artifact_id, "duration": 4, "role": "narration", "volume": 0.8}],
    }}
    if action == "production_create":
        payload.update(command_id="create-once", idempotency_key="create-once")
    result = registry.invoke("vme.projects", context, payload)
    assert result.status == 200, result.as_dict()
    if action == "production_preview":
        built = result.as_dict()["result"]["project"]
        assert len(built["timeline"]["clips"]) >= 3
        with pytest.raises(FileNotFoundError):
            projects.load_named("Nested production")
    else:
        replay = registry.invoke("vme.projects", context, payload)
        assert replay.status == 200, replay.as_dict()
        assert replay.as_dict()["result"] == result.as_dict()["result"]
        assert projects.load_named("Nested production")["revision"] == 1
    assert payload["production"]["shots"][0]["caption"] == "Welcome", "caller input is not rewritten"


def test_published_creation_example_builds_the_editable_audio_and_caption_project(tmp_path):
    projects = AgentRockoVmeProjectStore(tmp_path / "projects")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    image = artifacts.put_bytes(b"\x89PNG\r\n\x1a\nfixture", media_type="image/png", producer="test")
    audio = artifacts.put_bytes(b"RIFF\x00\x00\x00\x00WAVEfixture", media_type="audio/wav", producer="test")
    example = next(item for item in load_api_examples()["examples"] if item["id"] == "vme-production-create")
    payload = example["payload"]
    for shot in payload["production"]["shots"]:
        shot["artifact_id"] = image.artifact_id
    for track in payload["production"]["audio_tracks"]:
        track["artifact_id"] = audio.artifact_id
    authority = VmeApplicationAuthority(projects, artifacts, tmp_path / "vme.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_vme_application_service_bindings(authority):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    result = registry.invoke("vme.projects", ApplicationServiceContext("published-production", ApplicationPrincipal.internal("owner", ("vme:projects",))), payload)
    assert result.status == 200, result.as_dict()
    project = projects.load_named("Example Production")["project"]
    clips = project["timeline"]["clips"]
    assert len([clip for clip in clips if clip["type"] == "image"]) == 2
    assert len([clip for clip in clips if clip["type"] == "audio"]) == 2
    assert {clip["text"] for clip in clips if clip["type"] == "text"} >= {"Welcome", "Make yourself at home"}
    assert max(clip["timeline_start"] + clip["duration"] for clip in clips) == 9


def test_published_named_render_example_reaches_submit_with_revision_only(tmp_path, monkeypatch):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    runtime = VmeProjectRenderRuntime(lambda selector: {}, artifacts, DurableJobDocumentStore(tmp_path / "render.sqlite3"),
        process_runner=None, owner_instance_id="render-example")
    calls = []
    def render(selector, **kwargs):
        calls.append((selector, kwargs))
        return {"state": "queued", "operation_id": kwargs["operation_id"]}
    monkeypatch.setattr(runtime, "render", render)
    binding = build_vme_render_application_service_binding(runtime)
    context = ApplicationServiceContext("render-example", ApplicationPrincipal.internal("owner", ("vme:render",)))
    payload = next(item for item in load_api_examples()["examples"] if item["id"] == "vme-project-render-submit")["payload"]
    result = binding.handler(context, payload)
    assert result["operation"]["state"] == "queued"
    assert len(calls) == 1
    assert calls[0][1]["expected_revision"] == 1
    assert calls[0][1]["expected_change_token"] is None
