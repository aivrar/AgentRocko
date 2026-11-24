"""Published visual-review paths use exact managed inputs without implicit work."""
import json
import re
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.inference_model_contracts import InferenceModelLaunchConfiguration
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.optional_components import OptionalComponentStateAuthority
from .test_browser_vision import _context, _setup
from .test_component_application_services import _ModelFleetManager, _catalog
from .test_inference_model_fleet import _composition, _configuration, _manager, _port, _ready_record
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_rendered_speech_extraction_example import _example


def test_one_saved_route_exposes_exact_configuration_without_loading(tmp_path, monkeypatch):
    manager = _manager(tmp_path, _composition(tmp_path))
    config = _configuration(_port())
    record = {**_ready_record(config), "state": "stopped", "released_at_ns": 1}
    manager._save_record(record)
    before = manager.database_path.read_bytes()
    def forbidden(*args, **kwargs):
        raise AssertionError("Inspection must not resolve, load or reserve a model")
    monkeypatch.setattr(manager.runtime_resolver, "resolve", forbidden)
    monkeypatch.setattr(manager.model_resolver, "resolve", forbidden)
    monkeypatch.setattr(manager, "load", forbidden)
    original = manager.status(config.instance_id, probe_health=False)
    result = manager.status(config.instance_id, probe_health=False, include_configuration=True)
    assert "configuration" not in original
    assert {key: value for key, value in result.items()
            if key not in ("configuration", "configured_request_context_tokens")} == original
    assert result["configured_request_context_tokens"] == config.request_context_tokens
    assert InferenceModelLaunchConfiguration.from_dict(result["configuration"]).semantic_sha256 == result["configuration_sha256"]
    assert result["configuration"] == config.as_dict()
    result["configuration"]["capacity"] = 999
    assert manager.status(config.instance_id, probe_health=False, include_configuration=True)["configuration"] == config.as_dict()
    assert manager.database_path.read_bytes() == before
    assert not manager.resource_broker.active_leases()


def test_route_configuration_example_is_narrow_and_validated_before_forwarding(tmp_path):
    class Manager(_ModelFleetManager):
        def status(self, instance_id, *, include_configuration=False):
            result = super().status(instance_id)
            if include_configuration:
                result["configuration"] = self.configuration.as_dict()
            return result
    manager = Manager()
    service = {item.capability_id: item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog()), model_fleet_manager=manager,
    )}["models.fleet"]
    example = _example("inference-route-configuration")
    payload = {**example["payload"], "instance_id": manager.configuration.instance_id}
    result = service.handler(_context(), payload)
    assert result["configuration"] == manager.configuration.as_dict()
    assert manager.calls == [("status", manager.configuration.instance_id)]
    for invalid in ("true", 1, None):
        with pytest.raises(ApplicationServiceError, match="include_configuration must be boolean"):
            service.handler(_context(), {**payload, "include_configuration": invalid})
    assert manager.calls == [("status", manager.configuration.instance_id)]


def test_saved_image_example_describes_exact_artifact_without_viewport_or_click(tmp_path):
    example = _example("browser-vision-describe")
    runtime, handle, _locate, capture, clicked, calls, replies, fleet = _setup(tmp_path)
    try:
        # Source215: the example's own path, a frame from this owner's completed media-extract-frame job.
        import shutil
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            pytest.skip("FFmpeg unavailable")
        from .test_finished_media_contracts import _runtime as _media_runtime
        from .test_vision_own_media_frames import own_frame
        media, _artifacts, _broker = _media_runtime(tmp_path / "media", artifacts=runtime.artifact_store)
        handle = build_browser_control_application_service_binding(runtime, model_fleet=fleet, finished_media=media).handler
        source = runtime.artifact_store.require(own_frame(tmp_path, media)[0])
        driver = runtime.driver_factory.drivers[0]
        def forbidden(**kwargs):
            raise AssertionError("A saved-image review must not capture a browser viewport")
        driver.vision_capture = forbidden
        replies.append("The subtitle is readable; audio and other frames were not reviewed.")
        payload = {**example["payload"], "route_ref": "local.vision", "artifact_id": source.artifact_id}
        result = handle(_context(), payload)
        assert result["artifact_id"] == source.artifact_id
        assert calls[0].messages[-1].image_artifact_ids == (source.artifact_id,)
        assert result["content"] == replies[-1] and not clicked
        fleet.list_status = lambda **kwargs: []
        with pytest.raises(ApplicationServiceError, match="verified vision"):
            handle(_context(), payload)
        assert len(calls) == 1
    finally:
        runtime.stop_all()


def test_frame_example_advertises_read_only_analysis_and_cannot_submit_through_it(tmp_path):
    example = _example("media-extract-frame")
    advertised = re.search(r"Analyze with (application\.[a-z.]+)", example["notes"])
    assert advertised, "The actual frame path must identify its read-only tool"
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("media.finish", calls), principal_id="capsule/rocko", discovery_version=61,
    ))
    schema = registry.schema(advertised.group(1), _chat_binding())
    assert schema["effect"] == "read_only" and schema["approval_required"] is False
    tool = registry.resolve(schema["tool_id"], schema["version"])
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="frame-analysis",
        workload_id="visual-review", invocation_id="frame-call", lease_id="lease",
        fencing_token=1, started_at_ns=time.time_ns())
    tool.handler(context, {"payload_json": json.dumps(example["payload"])})
    assert calls[0]["payload"] == example["payload"]
    with pytest.raises(Exception, match="action|allowed|unsupported|scope"):
        tool.handler(context, {"payload_json": json.dumps({**example["payload"], "action": "submit",
            "operation_id": "not-permitted", "idempotency_key": "not-permitted"})})
    assert len(calls) == 1
