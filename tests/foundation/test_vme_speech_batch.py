"""Timeline batching recovery over real project/CAS/TTS authorities."""
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceBinding, ApplicationServiceError
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.tts_application_services import build_tts_application_service_bindings
from agent_rocko.vme_speech_plan import speech_batch_plan
from agent_rocko.vme_speech_runtime import VmeSpeechBatchRuntime
from .test_vme_application_services import _runtime
from .test_tts_application_services import _Runtime, _wav_bytes, tts_server  # noqa: F401


class Speech:
    def __init__(self, artifacts):
        self.artifacts = artifacts
        self.calls = []
        self.jobs = {}
        self.fail = set()
        self.hold = False
        self.entered = threading.Event()
        self.uncertain = False
        self.caption_failure = False
        self.audio = artifacts.put_bytes(_wav_bytes(16000), media_type="audio/wav", producer="agent-rocko.tts")
        self.srt = artifacts.put_bytes(b"1\n00:00:00,000 --> 00:00:00,900\nHello\n", media_type="application/x-subrip",
            producer="agent-rocko.tts", metadata={"artifact_kind": "captions"}, parent_artifact_ids=(self.audio.artifact_id,))
        self.timing = artifacts.put_bytes(b'{"words":[]}', media_type="application/json", producer="agent-rocko.tts",
            metadata={"artifact_kind": "timing"}, parent_artifact_ids=(self.audio.artifact_id,))

    def __call__(self, context, payload):
        action = payload["action"]
        self.calls.append(dict(payload))
        operation = payload.get("operation_id")
        if action == "dry_run":
            return {"valid": True}
        if action == "submit":
            if self.uncertain:
                raise ApplicationServiceError("tts.indeterminate_prior_attempt", "Inspect the uncertain Speech job", status=409)
            self.jobs.setdefault(operation, "failed" if payload["request"]["text"] in self.fail else "completed")
            return {"operation_id": operation}
        if action == "status":
            self.entered.set()
            return {"upstream": {"status": "running" if self.hold else self.jobs[operation]}}
        if action == "cancel":
            self.hold = False
            self.jobs[operation] = "cancelled"
            return {"upstream": {"status": "cancelled"}}
        if action == "generate_srt":
            if self.caption_failure:
                raise ApplicationServiceError("tts.caption_unavailable", "Caption generation unavailable")
            return {"done": True}
        artifact = {"output_import": self.audio, "srt_import": self.srt, "timing_import": self.timing}[action]
        return {"artifact": {"artifact_id": artifact.artifact_id}}


def setup(tmp_path, *, count=2, real_tts_port=None):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    context = replace(context, principal=ApplicationPrincipal.internal("vme-owner", ("tts:invoke", "tts:manage", "vme:projects", "vme:timeline")))
    current = projects.load_current()
    project = current["project"]
    project["timeline"]["clips"] = [{"id": f"text-{i}", "type": "text", "track": 2, "timeline_start": i*3,
        "duration": 2, "text": f"Line {i}"} for i in range(count)]
    projects.save_current(project, expected_change_token=current["change_token"])
    runtime = VmeSpeechBatchRuntime(authority, DurableJobDocumentStore(tmp_path/"batches.sqlite3"))
    speech = Speech(artifacts)
    if real_tts_port is None:
        tts = ApplicationServiceBinding("tts.synthesize", speech, lambda: None)
    else:
        tts = next(row for row in build_tts_application_service_bindings(_Runtime(real_tts_port), artifacts,
            DurableJobDocumentStore(tmp_path/"tts.sqlite3")) if row.capability_id == "tts.synthesize")
    runtime.bind(tts, bindings["vme.timeline"])
    request = {"action": "start", "batch_id": "batch-one", "project": {"kind": "current"},
        "expected_change_token": projects.load_current()["change_token"],
        "options": {"scope": "all", "speech": {"model": "speecht5", "request": {}}}}
    return runtime, speech, projects, context, request


def finish(runtime, context, batch_id="batch-one"):
    runtime._thread.join(10)
    assert not runtime._thread.is_alive()
    return runtime.status(batch_id, context.principal.principal_id)


def test_full_batch_captions_single_undo_and_exact_replay(tmp_path):
    runtime, speech, projects, context, request = setup(tmp_path)
    request["options"]["placement"] = {"captions": True, "replace_source_text": True}
    before = projects.load_current()["project"]
    runtime.start(context, request)
    result = finish(runtime, context)
    assert result["state"] == "completed", result
    clips = projects.load_current()["project"]["timeline"]["clips"]
    assert len(clips) == 4
    assert len([c for c in clips if c["type"] == "audio"]) == 2
    assert [c["timeline_start"] for c in clips if c["type"] == "audio"] == [0, 3]
    assert all(c["source_clip_id"].startswith("text-") for c in clips)
    assert runtime.start(context, request) == result
    assert len(speech.jobs) == 2
    receipt = result["placement_receipt"]
    runtime.timeline.handler(context, {"action": "apply", "project": request["project"],
        "expected_change_token": receipt["change_token"], "command_id": "undo-speech", "idempotency_key": "undo-speech",
        "command": receipt["inverse"]})
    assert projects.load_current()["project"]["timeline"] == before["timeline"]
    assert runtime.forget(context, "batch-one", "forget:batch-one")["media_deleted"] is False
    assert runtime.list_batches("vme-owner")["batches"] == []
    runtime.shutdown()


def test_real_private_speech_submit_status_captions_import_and_timeline(tmp_path, tts_server):  # noqa: F811
    runtime, _speech, projects, context, request = setup(tmp_path, count=1, real_tts_port=tts_server.server_port)
    request["options"]["placement"] = {"captions": True}
    runtime.start(context, request)
    result = finish(runtime, context)
    assert result["state"] == "completed", result
    assert tts_server.submit_count == 1 and tts_server.srt_count == 1
    assert tts_server.output_ack is not None
    assert len(projects.load_current()["project"]["timeline"]["clips"]) >= 3
    runtime.shutdown()


def test_uncertain_submit_never_changes_operation_identity(tmp_path):
    runtime, speech, _projects, context, request = setup(tmp_path)
    speech.uncertain = True
    runtime.start(context, request)
    assert finish(runtime, context)["state"] == "paused"
    runtime.resume(context, {"batch_id": "batch-one", "retry_failed": True})
    result = finish(runtime, context)
    submits = [call for call in speech.calls if call["action"] == "submit"]
    assert len(submits) == 2 and submits[0] == submits[1]
    assert result["items"][0]["attempt"] == 1
    assert result["completed_items"] == 0
    runtime.shutdown()


def test_confirmed_failure_retry_reuses_completed_audio(tmp_path):
    runtime, speech, _projects, context, request = setup(tmp_path)
    speech.fail = {"Line 1"}
    runtime.start(context, request)
    first = finish(runtime, context)
    assert first["completed_items"] == 1 and first["items"][1]["state"] == "failed"
    speech.fail.clear()
    runtime.resume(context, {"batch_id": "batch-one", "retry_failed": True})
    second = finish(runtime, context)
    assert second["state"] == "completed", second
    assert [row["attempt"] for row in second["items"]] == [1, 2]
    assert len(speech.jobs) == 3
    assert len([c for c in speech.calls if c["action"] == "submit" and c["request"]["text"] == "Line 0"]) == 1
    runtime.shutdown()


def test_restart_after_audio_import_reuses_cas_and_conflict_requires_fresh_revision(tmp_path):
    runtime, speech, projects, context, request = setup(tmp_path, count=1)
    request["options"]["placement"] = {"captions": True}
    speech.caption_failure = True
    runtime.start(context, request)
    result = finish(runtime, context)
    assert result["items"][0]["result"]["audio_artifact_id"] == speech.audio.artifact_id
    runtime.shutdown()
    changed = projects.load_current()
    changed["project"]["output"]["filename"] = "changed.mp4"
    projects.save_current(changed["project"], expected_change_token=changed["change_token"])
    restarted = VmeSpeechBatchRuntime(runtime.authority, runtime.store)
    restarted.bind(runtime.tts, runtime.timeline)
    speech.caption_failure = False
    restarted.resume(context, {"batch_id": "batch-one"})
    assert finish(restarted, context)["state"] == "project_conflict"
    with pytest.raises(ApplicationServiceError, match="Project changed"):
        restarted.binding().handler(context, {"action": "resume", "batch_id": "batch-one"})
    restarted.resume(context, {"batch_id": "batch-one", "expected_change_token": projects.load_current()["change_token"]})
    assert finish(restarted, context)["state"] == "completed"
    assert len([c for c in speech.calls if c["action"] == "submit"]) == 1
    assert len([c for c in speech.calls if c["action"] == "output_import"]) == 1
    restarted.shutdown()


def test_cancel_and_shutdown_stop_owned_dispatcher_without_placing(tmp_path):
    runtime, speech, projects, context, request = setup(tmp_path)
    speech.hold = True
    runtime.start(context, request)
    assert speech.entered.wait(5)
    assert runtime.shutdown()["clean"] is True
    assert any(call["action"] == "cancel" for call in speech.calls)
    assert runtime.status("batch-one", "vme-owner")["state"] == "paused"
    assert len(projects.load_current()["project"]["timeline"]["clips"]) == 2


def test_selection_inheritance_and_owner_separation(tmp_path):
    runtime, speech, projects, context, request = setup(tmp_path)
    project = projects.load_current()["project"]
    project["speech"] = {"model": "speecht5", "request": {"voice": "project"}}
    project["timeline"]["clips"][0]["speech"] = {"request": {"voice": "clip"}}
    plan = speech_batch_plan(project, {"scope": "track", "text_track": 2})
    assert [row["request"]["voice"] for row in plan["items"]] == ["clip", "project"]
    assert all(row["request"]["voice"] == "override" for row in speech_batch_plan(project,
        {"scope": "all", "speech": {"request": {"voice": "override"}}})["items"])
    with pytest.raises(ValueError, match="no longer present"):
        speech_batch_plan(project, {"clip_ids": ["missing"]})
    runtime.start(context, request)
    finish(runtime, context)
    with pytest.raises(ApplicationServiceError, match="not found"):
        runtime.status("batch-one", "other-owner")
    assert runtime.list_batches("other-owner")["batches"] == []
    runtime.shutdown()


def test_failed_initial_load_clears_dispatcher_ownership(tmp_path, monkeypatch):
    runtime, _speech, _projects, context, _request = setup(tmp_path)
    runtime._active = "unreadable"
    monkeypatch.setattr(runtime.store, "load", lambda *a, **kw: (_ for _ in ()).throw(OSError("private path")))
    runtime._work("bad", context, threading.Event())
    assert runtime._active is None
    runtime.shutdown()


def test_compressed_audio_uses_bounded_cancellable_resource_probe(tmp_path, monkeypatch):
    runtime, _speech, _projects, context, _request = setup(tmp_path)
    artifact = runtime.authority.artifacts.put_bytes(b"fLaCfixture", media_type="audio/flac", producer="test")
    log = tmp_path/"probe.json"
    log.write_text('{"streams":[{"duration":"2.5"}],"format":{"duration":"2.5"}}')
    calls = []
    def run(request, argv, **kwargs):
        calls.append((request, argv, kwargs))
        return SimpleNamespace(status="completed", log_path=str(log))
    runtime.process_runner = SimpleNamespace(run=run)
    monkeypatch.setattr("agent_rocko.vme_speech_runtime.shutil.which", lambda value: "ffprobe")
    assert runtime._duration(artifact.artifact_id, context) == 2.5
    assert calls[0][2]["timeout_seconds"] == 15
    assert calls[0][1][3:5] == ("-protocol_whitelist", "file,pipe")
    assert calls[0][2]["cancellation"].is_set() is False
    log.write_text('{"streams":[],"format":{"duration":"nan"}}')
    with pytest.raises(ValueError, match="audio stream"):
        runtime._duration(artifact.artifact_id, context)


def test_lost_placement_reply_replays_command_without_duplicate_audio(tmp_path):
    runtime, speech, projects, context, request = setup(tmp_path)
    original = runtime.timeline
    def lost_reply(context, payload):
        original.handler(context, payload)
        raise ConnectionError("lost reply")
    runtime.timeline = ApplicationServiceBinding("vme.timeline", lost_reply, original.status_provider)
    runtime.start(context, request)
    assert finish(runtime, context)["state"] == "paused"
    runtime.timeline = original
    runtime.resume(context, {"batch_id":"batch-one"})
    result = finish(runtime, context)
    assert result["state"] == "completed", result
    assert len([c for c in projects.load_current()["project"]["timeline"]["clips"] if c["type"] == "audio"]) == 2
    assert len(speech.jobs) == 2
    runtime.shutdown()
