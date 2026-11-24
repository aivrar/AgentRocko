"""Source354 (discovery 123, routing policy 2.148.0): a tts.manage read that changes nothing needs no approval in any
mode. cache_preview, worker_review, worker_logs, gateway_logs, whisper_status and transcription_status join application.tts.manage.observe; the main tool
keeps every action it had; discovery 122 and older stay exact."""
import ast
import inspect

import pytest

from agent_rocko.application_services import (ApplicationCapabilityStatus, ApplicationServiceRegistry,
                                              load_application_service_catalog)
from agent_rocko.mediated_application_services import _read_projections, application_service_tool_catalog
from agent_rocko.mediated_tool_registry import MediatedToolRegistry

NEW_READS = {"cache_preview", "gateway_logs", "transcription_status", "whisper_status", "worker_logs", "worker_review"}
OBSERVE, MAIN = "application.tts.manage.observe", "application.tts.manage"


def _tools(version):
    definition = next(item for item in load_application_service_catalog() if item.capability_id == "tts.manage")
    services = ApplicationServiceRegistry()
    services.declare(definition)
    services.bind("tts.manage", lambda context, payload: dict(payload), lambda: ApplicationCapabilityStatus(
        "tts.manage", "available", "ready", "verified", True, observed_at_unix_ns=1))
    services.freeze()
    registry = MediatedToolRegistry()
    application_service_tool_catalog(services, principal_id="capsule/rocko",
                                     discovery_version=version).register_into(registry)
    registry.seal()
    return {entry.definition.tool_id: entry.definition.as_dict() for entry in registry._entries.values()}


def _listed(tool):
    """The action list the tool's own description gives the model."""
    return set(tool["description"].split("accepts only these exact action values: ")[1].split(".")[0].split(", "))


def test_discovery_123_adds_only_the_six_reads_to_the_observe_copy_and_122_stays_exact():
    from agent_rocko.mediated_application_services import TTS_OBSERVE_READS_DISCOVERY, _TTS_HINT_V122, _TTS_HINT_V123
    assert TTS_OBSERVE_READS_DISCOVERY == 123
    old, new = _tools(122), _tools(123)
    assert set(old) == set(new)
    assert {key for key in old if old[key] != new[key]} == {OBSERVE, MAIN}
    before = next(p for p in _read_projections(122) if p.tool_id == OBSERVE).allowed_actions
    after = next(p for p in _read_projections(123) if p.tool_id == OBSERVE).allowed_actions
    assert not before & NEW_READS and after == before | NEW_READS
    # The observe copy is still read-only and needs no approval; the main tool keeps its effect and approval.
    assert new[OBSERVE]["approval_required"] is False and new[OBSERVE]["version"] != old[OBSERVE]["version"]
    assert new[MAIN]["approval_required"] is True and new[MAIN]["version"] == old[MAIN]["version"]
    assert _listed(new[OBSERVE]) == after and _listed(old[OBSERVE]) == before
    # What Rocko reads: both tts.manage tools point the reads at the observe copy from 123; 122 keeps its words.
    for tool in (OBSERVE, MAIN):
        assert _TTS_HINT_V123 in new[tool]["description"] and _TTS_HINT_V122 not in new[tool]["description"]
        assert _TTS_HINT_V122 in old[tool]["description"] and _TTS_HINT_V123 not in old[tool]["description"]
        assert {k: v for k, v in old[tool].items() if k not in ("description", "version", "implementation_sha256",
                                                                "argument_schema")} == {
            k: v for k, v in new[tool].items() if k not in ("description", "version", "implementation_sha256",
                                                            "argument_schema")}


# Every action the tts.manage handler dispatches is either on the observe copy (it changes nothing) or kept on the
# main tool for a stated reason. A new handler action fails here until it is placed. The code has no per-action
# effect flag for this capability: guarded_effect marks effects at branch level, and some branches share a read and
# an effect (cache_preview/cache_clear; dry_run plans), so this list is the reviewed placement, checked both ways.
KEPT_ON_MAIN = {
    "cache_clear": "deletes reviewed cache files",
    "connect": "starts the Speech gateway", "stop": "ends the Speech gateway (sw23)",
    "load": "loads weights (dry_run plan shares the action)", "unload": "unloads weights",
    "scale": "starts or stops workers",
    "worker_spawn": "starts a worker (dry_run plan shares the action)", "worker_stop": "stops a worker",
    "worker_unload": "unloads a worker", "worker_restart": "restarts a worker",
    "whisper_load": "loads Whisper (dry_run plan shares the action)", "whisper_unload": "unloads Whisper",
    "job_delete": "deletes a job", "job_recover": "re-runs a job", "project_delete": "deletes a project",
    "voice_delete": "deletes a voice", "voice_rename": "renames a voice", "voice_import": "imports a voice",
    "voice_transcribe": "runs transcription", "voice_audio_import": "imports audio",
    "chunk_audio_import": "imports audio", "job_zip_import": "imports a job", "project_zip_import": "imports a project",
}


def _handler_actions():
    from agent_rocko import tts_application_services
    tree = ast.parse(inspect.getsource(tts_application_services))
    manage = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "manage")
    found = set()
    for node in ast.walk(manage):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                and any(isinstance(target, ast.Name) and target.id == "read_actions" for target in node.targets)):
            found |= {key.value for key in node.value.keys if isinstance(key, ast.Constant)}  # Table-dispatched GETs.
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "action":
            for value in node.comparators:
                items = value.elts if isinstance(value, (ast.Set, ast.Tuple, ast.List)) else (value,)
                found |= {item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str)}
    return found


def test_every_tts_manage_action_is_on_the_observe_copy_or_kept_on_the_main_tool_for_a_reason():
    observe = next(p for p in _read_projections(123) if p.tool_id == OBSERVE).allowed_actions
    handled = _handler_actions()
    assert NEW_READS <= handled and NEW_READS <= observe
    assert not observe & set(KEPT_ON_MAIN), "an action cannot be both a plain read and kept for an effect"
    assert handled - observe - set(KEPT_ON_MAIN) == set(), "place each new tts.manage action"
    assert set(KEPT_ON_MAIN) <= handled, "a kept action no longer exists"


@pytest.mark.parametrize("call,expect", [("observe_preview", "completed"), ("main_clear", "waiting_approval")])
def test_full_auto_with_unlock_off_runs_the_observe_preview_without_a_card_and_clear_still_asks(tmp_path, call, expect):
    from agent_rocko.application_services import (ApplicationServiceBinding, ApplicationServiceContext,
                                                  build_application_service_registry)
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.task_execution_authorization import FULL_AUTO_SWITCHES_AT_START
    from .test_orchestration_workflow_runtime import _clear
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    from .test_task_execution_authorization import PROMPT, USER
    assert "never_asks" not in FULL_AUTO_SWITCHES_AT_START  # UNLOCK is off for this run.
    name, payload = (("application_tts_manage_observe", {"action": "cache_preview"}) if call == "observe_preview"
                     else ("application_tts_manage", {"action": "cache_clear", "review_id": "a" * 64,
                                                      "confirmation": "clear-speech-cache:" + "a" * 64,
                                                      "operation_id": "op-354", "idempotency_key": "key-354"}))
    tool_id = OBSERVE if call == "observe_preview" else MAIN
    worker = _ToolExecutor([("", (ModelToolCall("schema-354", "tool_schema", {"tool_id": tool_id}),)),
                            ("", (ModelToolCall("call-354", name, {"payload": payload}),)),
                            ("Reviewed", ()), ("Reviewed", ())])  # The chat takes one host turn after the reply.
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    seen = []
    service = ApplicationServiceBinding("tts.manage", lambda _context, body: seen.append(dict(body)) or {
        "review_id": "a" * 64, "files": 0, "mutates": False},
        lambda: ApplicationCapabilityStatus("tts.manage", "available", "ready", "verified", True))
    services = build_application_service_registry((*build_orchestrator_application_service_bindings(fabric), service))
    fabric.reconcile_capabilities(services, refresh_source=False)
    request = dict(action="send", capsule_id="rocko", request_id="task-354", prompt=PROMPT, stream=False,
                   execution_policy={"mode": "full_auto", "max_effects": 2})
    result = services.invoke("orchestrators.chat", ApplicationServiceContext("send", USER), request)
    assert result.ok and result.result["status"] == expect, result
    rows = fabric.task_execution_authority._records(fabric._chat_capsule("rocko"), "task-354")
    if call == "observe_preview":
        assert seen == [{"action": "cache_preview"}]
        assert len(rows) == 1  # The grant only: no effect was reserved or approved for the read.
    else:
        assert seen == []  # Paused on the card; nothing ran.
        fabric.cancel_chat(capsule_id="rocko", request_id="task-354")
    _clear(broker)
