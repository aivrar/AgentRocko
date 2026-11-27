from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
import sqlite3
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id
from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused, ModelHarnessRuntime
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.settings_application_services import (
    build_settings_application_service_bindings, first_party_scope_authorizer,
)
from agent_rocko.settings_authority import SettingsAuthority

from .test_orchestrator_fabric import ROOT, _Executor, _ModelRouteResolver


def _birth_events(fabric):
    store = fabric.event_store
    return [event for stream in store.enumerate_streams() for event in store.read_stream(stream.stream_id)
            if event.event_type == "installation.birth"]


def _chat_fabric(tmp_path, *, store=None):
    state = tmp_path / "state"
    worker = _Executor("worker.test", "first-model", "Rocko reply", 18001)
    if store is None:
        store = HarnessEventStore(state / "harness" / "events.sqlite3")
    runtime = ModelHarnessRuntime(store, worker,
                                  artifact_root=state / "harness" / "artifacts")
    fabric = OrchestratorFabric(state_root=state, source_root=ROOT, build_id="build-one",
                                instance_id="instance-one", resource_broker=None,
                                harness=HarnessBootstrap(runtime, ROOT), primary_chat_ready=lambda: True,
                                operation_log=OperationDebugLog(tmp_path / "logs"))
    return fabric, worker


def test_birth_is_first_and_survives_restart_settings_reset_and_model_change(tmp_path):
    fabric, _ = _chat_fabric(tmp_path)
    records = _birth_events(fabric)
    assert len(records) == 1, "first startup must write a single birth event"
    original = records[0]
    assert original.sequence == 1
    assert original.occurred_at_ns == int(original.payload["instant_ns"])
    assert original.occurred_at_ns == min(
        event.occurred_at_ns for stream in fabric.event_store.enumerate_streams()
        for event in fabric.event_store.read_stream(stream.stream_id)
    )
    assert original.payload["basis"] == "first_start"
    assert original.payload["utc"].endswith("Z")
    local = datetime.fromtimestamp(original.occurred_at_ns // 1_000_000_000, timezone.utc).astimezone()
    assert original.payload["linux_offset_seconds"] == int(local.utcoffset().total_seconds())
    restarted, _ = _chat_fabric(tmp_path)
    assert _birth_events(restarted) == [original]

    settings = SettingsAuthority(tmp_path / "state")
    for revision, change in enumerate((
        {"operation": "set", "key": "appearance.theme", "value": "daylight"},
        {"operation": "delete", "key": "appearance.theme"},
    )):
        settings.apply("user:user", expected_revision=revision, idempotency_key=f"settings-{revision}",
                       actor_id="user", changes=[change])
    assert _birth_events(restarted) == [original]
    alternate = _Executor("worker.other", "second-model", "New reply", 18002)
    resolver = _ModelRouteResolver({"endpoint:second": alternate})
    resolver.configured_model_routes = lambda: [{
        "route_ref": "endpoint:second", "provider_id": alternate.route.provider_id,
        "model": alternate.route.model, "supported_roles": ["orchestrator"],
    }]
    restarted.model_route_execution_resolver = resolver
    status = restarted.model_selection_status(capsule_id="rocko")
    restarted.select_capsule_model_route(
        capsule_id="rocko", model_route_ref="endpoint:second", command_id="select-second-model",
        expected_graph_revision=status["graph_revision"], expected_capsule_revision=status["capsule_revision"],
        observed_at_ns=int(status["observed_at_ns"]),
    )
    restarted.chat(capsule_id="rocko", request_id="changed-model", prompt="Hello")
    assert alternate.requests
    assert _birth_events(restarted) == [original]


def _writer(store, *, command_id="legacy-fixture", events):
    from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity

    session = SessionIdentity(SESSION_IDENTITY_SCHEMA_VERSION, "agent_rocko", "old", "old", "legacy")
    return store.append_command(
        command_id=command_id, command={}, stream_id=session_stream_id(session),
        stream_kind="session", session=session, operation_id=None, correlation_id=command_id,
        events=events,
    )


@pytest.mark.parametrize("archive_older", [False, True])
def test_birth_backfills_oldest_positive_time(tmp_path, monkeypatch, archive_older):
    from agent_rocko.historical_archive import HistoricalArchiveIndex

    store = HarnessEventStore(tmp_path / "state" / "harness" / "events.sqlite3")
    earliest = 1_600_000_000_123_456_789
    _, invalid, _ = _writer(store, events=(
        HarnessEventSpec("fixture.recorded", {}, occurred_at_ns=earliest + 1),
        HarnessEventSpec("fixture.recorded", {}, occurred_at_ns=earliest + 2),
        HarnessEventSpec("fixture.recorded", {}, occurred_at_ns=earliest),
    ))
    with sqlite3.connect(store.database_path) as db:
        db.execute("UPDATE harness_events SET occurred_at_ns=0 WHERE event_id=?", (invalid.event_id,))
    if archive_older:
        monkeypatch.setattr(HistoricalArchiveIndex, "earliest_event_time_ns", lambda _index: earliest - 1)
    fabric, _ = _chat_fabric(tmp_path, store=store)
    birth = fabric.installation_birth()
    assert birth["basis"] == "earliest_known_record"
    assert birth["instant_ns"] == str(earliest - int(archive_older))
    assert birth["utc"] == ("2020-09-13T12:26:40.123456788Z" if archive_older else "2020-09-13T12:26:40.123456789Z")


def test_birth_holds_write_lock_until_commit_and_other_process_can_read_it(tmp_path, monkeypatch):
    from agent_rocko.installation_birth import record_birth

    store = HarnessEventStore(tmp_path / "state" / "harness" / "events.sqlite3")
    other = HarnessEventStore(store.database_path)
    append = store.append_command
    captured = threading.Event()
    release = threading.Event()

    def check_locked(**kwargs):
        generate = kwargs["events"]

        def check(connection):
            result = generate(connection)
            assert connection.in_transaction
            with sqlite3.connect(other.database_path, timeout=0) as contender:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    contender.execute("BEGIN IMMEDIATE")
            captured.set()
            assert release.wait(5)
            return result

        return append(**dict(kwargs, events=check))

    def append_birth(**kwargs):
        if kwargs["command_id"] == "installation.birth":
            return check_locked(**kwargs)
        return append(**kwargs)

    monkeypatch.setattr(store, "append_command", append_birth)
    with ThreadPoolExecutor(max_workers=2) as workers:
        startup = workers.submit(_chat_fabric, tmp_path, store=store)
        try:
            assert captured.wait(5)
            writer = workers.submit(_writer, other,
                                    events=(HarnessEventSpec("fixture.acp", {}),))
        finally:
            release.set()
        fabric, _ = startup.result(timeout=5)
        assert writer.result(timeout=5)
    birth = fabric.installation_birth()
    assert birth["basis"] == "first_start"
    assert record_birth(other, fabric._installation_session()) == birth


def test_birth_write_failure_is_logged_and_first_use_retries(tmp_path, monkeypatch):
    append = HarnessEventStore.append_command
    emit = OperationDebugLog.emit
    warnings = []

    def fail_birth(store, **kwargs):
        if kwargs["command_id"] == "installation.birth" and not warnings:
            raise OSError("fixture cannot save birth")
        return append(store, **kwargs)

    def observe(log, **kwargs):
        if kwargs["event_type"] == "orchestrator.birth.unavailable":
            warnings.append(kwargs["details"])
        return emit(log, **kwargs)

    monkeypatch.setattr(HarnessEventStore, "append_command", fail_birth)
    monkeypatch.setattr(OperationDebugLog, "emit", observe)
    fabric, _ = _chat_fabric(tmp_path)
    assert fabric.capsule("rocko")["capsule"]["capsule_id"] == "rocko"
    assert not _birth_events(fabric)
    earliest = min(event.occurred_at_ns for stream in fabric.event_store.enumerate_streams()
                   for event in fabric.event_store.read_stream(stream.stream_id))
    birth = fabric.installation_birth()
    assert birth["basis"] == "earliest_known_record"
    assert birth["instant_ns"] == str(earliest)
    assert fabric.installation_birth() == birth
    assert len(_birth_events(fabric)) == 1
    assert warnings == [{"error_type": "OSError"}]


def test_first_conversation_includes_turn_five_and_ends_at_new_chat(tmp_path):
    fabric, worker = _chat_fabric(tmp_path)
    utc = fabric.installation_birth()["utc"]
    cue = "This is your first conversation here."
    fabric.create_capsule(
        capsule_id="child", parent_capsule_id="rocko", capsule_kind="sub_orchestrator",
        origin="delegated", name="Child", objective="Answer from its own context.", isolation_level="logical",
        project_ids=(), capability_ids=("history.read",), can_create_children=False, max_descendant_depth=0,
        command_id="create-child",
    )
    _writer(fabric.event_store, events=(HarnessEventSpec("chat.user.message", {"content": "ACP input"}),))
    fabric.chat(capsule_id="child", request_id="child-chat", prompt="Hello")
    assert all(utc not in message.content and cue not in message.content for message in worker.requests[-1].messages)
    assert fabric.transcript(capsule_id="rocko")["first_chat_available"] is True
    for turn in range(1, 6):
        fabric.chat(capsule_id="rocko", request_id=f"turn-{turn}", prompt="Hi")
    for request in (worker.requests[1], worker.requests[5]):
        assert cue in request.messages[0].content and utc in request.messages[0].content
        assert "Installation age" not in request.messages[0].content
        assert "Installation age" in request.messages[-1].content
    assert fabric.transcript(capsule_id="rocko")["first_chat_available"] is False

    fabric.create_context_checkpoint(capsule_id="rocko", checkpoint_id="new-chat", trigger="manual",
        summary="The user started a new chat.", max_projected_bytes=8192, observed_at_ns=None,
        command_id="new-chat", retain_recent=False)
    fabric.chat(capsule_id="rocko", request_id="second-conversation", prompt="Hi")
    assert cue not in worker.requests[-1].messages[0].content and utc in worker.requests[-1].messages[0].content
    marks = fabric.event_store.read_correlation(session_stream_id(fabric._installation_session()),
                                               "installation.first_conversation")
    assert len(marks) == 1 and marks[0].payload["conversation_id"] == "0"
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    history = services.invoke("history.read", ApplicationServiceContext(
        "birth-status", ApplicationPrincipal.internal("capsule/child", ("history:read",)),
    ), {"action": "status"})
    assert history.ok and history.result["installation_birth"]["utc"] == utc


def test_no_usable_model_hides_starters_and_failed_eligibility_can_recover(tmp_path):
    fabric, _ = _chat_fabric(tmp_path)
    fabric.primary_chat_ready = lambda: False
    assert fabric.transcript(capsule_id="rocko")["first_chat_available"] is False

    def unavailable():
        raise sqlite3.OperationalError("fixture busy")

    fabric.primary_chat_ready = unavailable
    assert "first_chat_available" not in fabric.transcript(capsule_id="rocko")
    fabric.primary_chat_ready = lambda: True
    assert fabric.transcript(capsule_id="rocko")["first_chat_available"] is True
    fabric.harness = None
    assert fabric.transcript(capsule_id="rocko")["first_chat_available"] is False


def test_paused_first_chat_preserves_exact_request_after_restart(tmp_path, monkeypatch):
    from agent_rocko import installation_birth

    fabric, _ = _chat_fabric(tmp_path)
    initial = []

    def pause(_capsule, _id, request, _binding, _provider, **_callbacks):
        initial.append(request)
        raise HarnessChatExecutionPaused("first-pause", "test", {})

    monkeypatch.setattr(fabric, "_mediated_chat_available", lambda _capsule: True)
    monkeypatch.setattr(fabric, "_execute_mediated_chat", pause)
    assert fabric.chat(capsule_id="rocko", request_id="paused-first", prompt="Hello")["status"] == "waiting_approval"
    assert "This is your first conversation here." in initial[0].messages[0].content
    assert initial[0].messages[-1].content == "Host status: Installation age is 0 whole days."
    monkeypatch.setattr(installation_birth, "age_status", lambda _birth: "Changed clock after restart")

    restarted, worker = _chat_fabric(tmp_path)
    assert restarted.chat(capsule_id="rocko", request_id="paused-first", prompt="Hello")["status"] == "completed"
    assert worker.requests == initial


def test_master_route_accepts_a_message_at_its_advertised_minimum(tmp_path):
    from agent_rocko.chat_history_budget import chat_window_status

    fabric, worker = _chat_fabric(tmp_path)
    minimum = chat_window_status(worker, fabric=fabric)["minimum_chat_tokens"]
    assert minimum > chat_window_status(worker)["minimum_chat_tokens"]
    worker.context_tokens = minimum
    assert chat_window_status(worker, fabric=fabric)["chat_window_message"] is None
    assert fabric.chat(capsule_id="rocko", request_id="first-at-minimum", prompt="Hello")["status"] == "completed"
    assert "This is your first conversation here." in worker.requests[-1].messages[0].content


def test_legacy_paused_chat_resumes_its_exact_request_and_fresh_chat_gets_birth(tmp_path):
    fabric, _ = _chat_fabric(tmp_path)
    capsule = fabric._chat_capsule("rocko")
    request_id, prompt = "old-paused", "Keep my original request exactly"
    initial = []

    def pause(request, binding, **kwargs):
        initial.append(request)
        raise HarnessChatExecutionPaused("old-pause", "test", {})

    # The old writer bound only the ordinary capsule context and its digest.
    with pytest.raises(HarnessChatExecutionPaused):
        fabric.harness.runtime.chat(capsule.session, request_id=request_id, prompt=prompt,
                                    system_context=fabric._request_context_base(capsule, request_id),
                                    model_execution=pause)
    fabric, worker = _chat_fabric(tmp_path)
    fabric.chat(capsule_id="rocko", request_id=request_id, prompt=prompt)
    assert worker.requests == initial
    fabric.chat(capsule_id="rocko", request_id="after-legacy", prompt="When were you born?")
    assert any("Installation birth:" in message.content for message in worker.requests[-1].messages)


def test_first_chat_starter_setting_is_validated_and_resettable(tmp_path):
    settings = SettingsAuthority(tmp_path)
    key = "general.first_chat_starters"

    def read():
        result = settings.read(["app:agent-rocko", "user:user"])
        return next((row["effective_value"] for row in result["items"] if row["definition"]["key"] == key), None)

    default = read()
    assert default is not None, "first-chat starters must be a setting"
    assert default == [
        "Happy birthday, Rocko", "What can you do?", "Tell me what's next", "Run a resource check",
    ]
    with pytest.raises(ValueError, match="string_list"):
        settings.apply("user:user", expected_revision=0, idempotency_key="invalid-starter", actor_id="user",
                       changes=[{"operation": "set", "key": key, "value": [{"label": "visible", "prompt": "hidden"}]}])
    changed = ["Show current resources"]
    services = build_application_service_registry(build_settings_application_service_bindings(
        settings, scope_authorizer=first_party_scope_authorizer,
    ))
    result = services.invoke("settings.manage", ApplicationServiceContext(
        "starter-setting", ApplicationPrincipal.internal("capsule/rocko", ("settings:manage",)),
        operation_id="starter-setting-operation", mediated_workload_id="starter-setting-workload",
        mediated_lease_id="starter-setting-lease", mediated_fencing_token=1, mediated_tool_call=True,
    ), {"action": "apply", "scope": "user:user", "expected_revision": 0,
        "idempotency_key": "set-starter", "dry_run": False,
        "changes": [{"operation": "set", "key": key, "value": changed}]})
    assert result.ok, result.as_dict()
    assert read() == changed
    settings.apply("user:user", expected_revision=1, idempotency_key="reset-starter", actor_id="user",
                   changes=[{"operation": "delete", "key": key}])
    assert read() == default
