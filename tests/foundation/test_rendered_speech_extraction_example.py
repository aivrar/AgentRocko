"""The verification example preserves source media and compiles an audio-only plan."""
from agent_rocko.api_contracts import build_api_contract_application_service_binding
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.finished_media_contracts import FinishedMediaPlan, compile_finished_media_arguments


def _example(example_id):
    context = ApplicationServiceContext(
        "speech-example-test", ApplicationPrincipal.internal("example-user", ("api_contracts:read",))
    )
    result = build_api_contract_application_service_binding().handler(
        context, {"action": "examples", "example_id": example_id}
    )
    assert len(result["examples"]) == 1
    return result["examples"][0]


def test_rendered_mix_extraction_example_preserves_timing_and_uses_audio_only_pcm():
    example = _example("media-extract-audio-for-transcription")
    assert example["capability_id"] == "media.finish"
    assert example["payload"]["action"] == "analyze"
    plan = FinishedMediaPlan.from_dict(example["payload"]["plan"])
    arguments = compile_finished_media_arguments(
        plan, ffmpeg_executable="ffmpeg", input_path="original.mp4", output_path="mix.wav",
        input_duration_seconds=15.566667, input_has_audio=True, input_has_video=True,
    )
    assert arguments[arguments.index("-map") + 1] == "0:a:0"
    assert "-vn" in arguments
    assert arguments[arguments.index("-c:a") + 1] == "pcm_s16le"
    assert arguments[arguments.index("-ar") + 1] == "16000"
    assert arguments[arguments.index("-ac") + 1] == "1"
    assert arguments[arguments.index("-threads") + 1] == "1"
    assert not {"-ss", "-t", "-af", "-vf", "-c:v"}.intersection(arguments)
    assert arguments[-1] == "mix.wav"
    assert arguments.count("original.mp4") == 1
    assert "tts-transcribe-audio-artifact" in example["notes"]
    transcription = _example("tts-transcribe-audio-artifact")
    assert transcription["capability_id"] == "tts.transcribe"
    assert transcription["payload"]["task"] == "transcribe"
    assert transcription["payload"]["word_timestamps"] is True


def test_advertised_analysis_path_is_visible_without_approval_and_refuses_submission(tmp_path):
    import json
    import re
    import time

    import pytest

    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from .test_mediated_application_services import _chat_binding, _specialist_service

    example = _example("media-extract-audio-for-transcription")
    advertised = re.search(r"Analyze with (application\.[a-z.]+)", example["notes"])
    assert advertised, "The example must identify its actual read-only analysis path"
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("media.finish", calls), principal_id="capsule/rocko", discovery_version=61
    ))
    schema = registry.schema(advertised.group(1), _chat_binding())
    assert schema["effect"] == "read_only" and schema["approval_required"] is False
    tool = registry.resolve(schema["tool_id"], schema["version"])
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="analysis-only",
        workload_id="verification", invocation_id="analysis-call", lease_id="lease",
        fencing_token=1, started_at_ns=time.time_ns())
    tool.handler(context, {"payload_json": json.dumps(example["payload"])})
    assert calls[0]["payload"] == example["payload"]
    with pytest.raises(Exception, match="action|allowed|unsupported|scope"):
        tool.handler(context, {"payload_json": json.dumps({
            **example["payload"], "action": "submit", "operation_id": "cannot-run",
            "idempotency_key": "cannot-run",
        })})
    assert len(calls) == 1
