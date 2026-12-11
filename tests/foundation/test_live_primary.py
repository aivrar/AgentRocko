from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_configuration_service import EndpointConfigurationManager, handle_endpoint_configuration
from agent_rocko.harness_bootstrap import model_harness_from_environment
from agent_rocko.harness_settings import HarnessSettingsStore, startup_environment
from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.orchestrator_fabric import OrchestratorFabric

from .test_endpoint_configuration_service import context, route
from .test_model_harness_runtime import FakeExecutor, _session
from .test_orchestrator_fabric import ROOT


def account(model="opus", effort="high"):
    return {"worker": {"transport": "claude_agent_sdk", "model": model, "reasoning_effort": effort,
                       "context_tokens": 131072, "capacity": 1}}


@pytest.fixture
def serving(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_rocko.gateway_cli_routes.account_runtime_installed", lambda *_: True)
    root = tmp_path / "state"
    monkeypatch.setenv("AR_STATE_ROOT", str(root))
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "log"))
    monkeypatch.setenv("AR_HARNESS_REPOSITORY_ROOT", str(ROOT))
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "0")
    for key, value in startup_environment(HarnessSettingsStore(root).snapshot(), {}).items():
        monkeypatch.setenv(key, value)
    m = EndpointConfigurationManager(root, SimpleNamespace(list=lambda: []),
                                    provider_limits={"anthropic.claude-sdk": 8})
    harness = model_harness_from_environment(empty_primary=True)
    resolver = ProductionModelRouteExecutionResolver(harness, None)
    resolver.endpoint_pool = m.load_pool()
    m.bind_live_routes(resolver)
    m.bind_primary(harness, None)
    return m, harness, resolver


def save(m, **changes):
    saved = m.harness_settings.snapshot()
    return handle_endpoint_configuration(m, context(), {"action": "endpoints.harness_save",
        "command_id": f"primary-{saved['revision']}", "expected_revision": saved["revision"],
        "settings": {**saved["settings"], **changes}})


def test_first_account_enables_starters_and_matches_saved_startup(serving, monkeypatch):
    m, harness, resolver = serving
    fabric = OrchestratorFabric(state_root=m.state_root, source_root=ROOT, build_id="test-build",
        instance_id="test-instance", resource_broker=None, harness=harness,
        model_route_execution_resolver=resolver, operation_log=harness.runtime.debug_log,
        primary_chat_ready=m.primary_chat_ready)
    m.chat_fabric = fabric
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    chat = next(binding for binding in build_orchestrator_application_service_bindings(fabric)
                if binding.capability_id == "orchestrators.chat")
    assert not chat.status_provider().accepts_requests and not fabric.first_chat_available()
    receipt = save(m, cli=account(), provider_limits={"anthropic.claude-sdk": 8})
    assert receipt["apply_mode"] == "live" and receipt["restart_fields"] == []
    assert harness.runtime.worker.route.model == "opus"
    assert harness.runtime.worker.reasoning_effort == "high"
    assert chat.status_provider().accepts_requests and m.primary_chat_ready() and fabric.transcript(capsule_id="rocko")["first_chat_available"]
    assert resolver.resolve("model-route:worker", capsule_id="rocko", dispatch_id="test").route.model == "opus"
    for key, value in startup_environment(receipt["saved"], {}).items():
        monkeypatch.setenv(key, value)
    restarted = model_harness_from_environment()
    assert restarted.runtime.worker.route == harness.runtime.worker.route
    assert restarted.runtime.worker.reasoning_effort == harness.runtime.worker.reasoning_effort


@pytest.mark.parametrize("pause", [False, True])
def test_running_turn_and_approval_hold_old_model_until_completion(serving, monkeypatch, pause):
    m, harness, _ = serving
    runtime = harness.runtime
    save(m, cli=account())
    old = runtime.worker
    began, finish = Event(), Event()
    replies = FakeExecutor("test", "model", ["first reply", "next reply", "last reply"], port=18081)
    calls = []

    def respond(adapter, request, **kwargs):
        calls.append((adapter.route.model, adapter.reasoning_effort))
        if len(calls) == 1:
            began.set()
            assert finish.wait(15)
            if pause:
                raise HarnessChatExecutionPaused("approval-card", "Waiting for approval", {})
        replies.route = adapter.route
        return replies.execute(request, **kwargs)
    monkeypatch.setattr(type(old), "execute", respond)
    session = _session()
    with ThreadPoolExecutor(max_workers=1) as pool:
        turn = pool.submit(runtime.chat, session, request_id="first", prompt="Hello")
        try:
            assert began.wait(15)
            assert save(m, cli=account("sonnet", "low"))["primary_apply_mode"] == "when_idle"
            assert runtime.worker is old
        finally:
            finish.set()
        if pause:
            with pytest.raises(HarnessChatExecutionPaused):
                turn.result(timeout=15)
            assert runtime.worker is old
            runtime.chat(session, request_id="first", prompt="Hello")
            assert calls[-1] == ("opus", "high")
        else:
            turn.result(timeout=15)
    assert runtime.worker.route.model == "sonnet" and runtime.worker.reasoning_effort == "low"
    runtime.chat(session, request_id="next", prompt="Again")
    assert calls[-1] == ("sonnet", "low")
    assert save(m, cli=account("sonnet", "high"))["apply_mode"] == "live"
    runtime.chat(session, request_id="effort-only", prompt="Again")
    assert calls[-1] == ("sonnet", "high")


@pytest.mark.parametrize("privacy,endpoint", [("local_only", "http://127.0.0.1:1234/v1"),
                                             ("remote_allowed", "https://example.test/v1")])
def test_saved_endpoint_and_managed_local_use_the_serving_owners(serving, privacy, endpoint):
    from dataclasses import replace
    from .test_inference_model_fleet import _configuration
    from agent_rocko.local_primary import LocalPrimaryExecutor
    m, harness, resolver = serving
    save(m, provider_limits={"example": 2})
    row = route(privacy=privacy, endpoint=endpoint, context_tokens=131072)
    handle_endpoint_configuration(m, context(), {"action": "endpoints.update", "route": row,
        "expected_revision": 0, "command_id": "save-route"})
    assert save(m, primary_route_ref=row["route_ref"])["apply_mode"] == "live"
    assert m.primary_chat_ready()
    assert resolver.endpoint_pool.executor(row["route_ref"]) is harness.runtime.worker
    old = harness.runtime.worker
    changed = {**row, "model": "next-model"}
    receipt = handle_endpoint_configuration(m, context(), {"action": "endpoints.update", "route": changed,
        "expected_revision": 1, "command_id": "change-endpoint-model"})
    assert receipt["apply_mode"] == "additive_live" and old.route.model != "next-model"
    assert harness.runtime.worker.route.model == "next-model"
    assert harness.runtime.worker._permits is old._permits
    protected = handle_endpoint_configuration(m, context(), {"action": "endpoints.update",
        "route": {**changed, "capacity": 2}, "expected_revision": 2, "command_id": "resize-shared"})
    assert protected["apply_mode"] == "restart_required" and "saved capacity" in protected["primary_apply_reason"]
    assert harness.runtime.worker._capacity == 1
    setup = replace(_configuration(18561), context_tokens=131072)
    assert save(m, primary_route_ref=None, primary_local_setup=setup.as_dict(),
                provider_limits={"example": 2, "agent-rocko-local": 2})["apply_mode"] == "live"
    assert isinstance(harness.runtime.worker, LocalPrimaryExecutor)
    assert harness.runtime.worker.configuration == setup

def test_explicit_harness_disable_names_the_launch_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("AR_ENABLE_MODEL_HARNESS", "0")
    m = EndpointConfigurationManager(tmp_path, SimpleNamespace(list=lambda: []), provider_limits={})
    m.load_pool()
    receipt = save(m, cli=account())
    assert receipt["primary_apply_mode"] == "restart_required"
    assert "AR_ENABLE_MODEL_HARNESS" in receipt["primary_apply_reason"]
    assert not m.primary_chat_ready() and m.status()["harness"]["primary"]["apply_reason"] == receipt["primary_apply_reason"]


def test_first_loaded_local_primary_unlocks_chat_without_inference(serving):
    from dataclasses import replace
    from .test_inference_model_fleet import _configuration
    from .test_managed_local_primary import Fleet
    m, harness, _ = serving
    setup = replace(_configuration(18561), context_tokens=131072)
    fleet = Fleet(setup)
    fleet.ready()
    m.live_primary.fleet = fleet
    receipt = save(m, primary_local_setup=setup.as_dict(), provider_limits={"agent-rocko-local": 2})
    assert receipt["apply_mode"] == "live" and m.primary_chat_ready()
    assert harness.runtime.worker.configuration == setup and not fleet.calls
    fleet.binding = None
    assert m.status()["harness"]["primary"]["needs_local_load"] and not m.primary_chat_ready()


def test_deferred_hosted_route_and_new_provider_budget_report_no_restart(serving):
    m, harness, _ = serving
    save(m, cli=account())
    row = route(provider_id="hosted", context_tokens=131072)
    save(m, provider_limits={"hosted": 2})
    handle_endpoint_configuration(m, context(), {"action": "endpoints.update", "route": row,
        "expected_revision": 0, "command_id": "add-hosted"})
    with harness.runtime.primary_changes.using():
        result = save(m, cli={}, primary_route_ref=row["route_ref"])
        assert result["apply_mode"] == "when_idle" and result["restart_fields"] == []
        assert not m.status()["restart_required"] and not m.status()["harness"]["restart_required"]
    assert harness.runtime.worker.route.model == row["model"] and m.primary_chat_ready()


@pytest.mark.parametrize("interrupted", [False, True])
def test_first_hosted_primary_adds_only_its_missing_provider_permit(serving, tmp_path, monkeypatch, interrupted):
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
    from .test_harness_bootstrap import _resource_config
    m, harness, resolver = serving
    path = _resource_config(tmp_path)
    config = GlobalResourceConfiguration.from_file(path)
    m.resource_config_path = str(path)
    m.resource_broker = GlobalResourceBroker(tmp_path / "broker.sqlite", config.budget,
        broker_id=config.broker_id, provider_quota_limits=config.provider_quota_limits)
    m.provider_limits = dict(config.budget.total.provider_slots_by_provider)
    # Keep the existing quota policy in the proposed budget.
    save(m, provider_limits={**m.provider_limits, "hosted": 2})
    row = route(provider_id="hosted", context_tokens=131072)
    handle_endpoint_configuration(m, context(), {"action": "endpoints.update", "route": row,
        "expected_revision": 0, "command_id": "add-hosted"})
    if interrupted:
        from .test_global_resource_broker import _request, _vector
        from ..packaging.test_configure_resources import _module
        from agent_rocko.harness_settings import resource_inputs
        assert save(m, cli=account())["primary_apply_mode"] == "live"
        assert m.resource_broker.admit(_request("unrelated", resources=_vector(cpu=1)), now_ns=100).admitted
        with harness.runtime.primary_changes.using():
            receipt = save(m, cli={}, primary_route_ref=row["route_ref"])
            assert receipt["primary_apply_mode"] == "when_idle"
            assert GlobalResourceConfiguration.from_file(path).budget.interactive_reserve.provider_slots_by_provider == {"anthropic.claude-sdk": 1}
            # A process exit drops the in-memory callback. Boot with the launcher's committed settings.
            harness.runtime.primary_changes.schedule(None)
        for key, value in startup_environment(receipt["saved"], {}, endpoint_routes=[row]).items():
            monkeypatch.setenv(key, value)
        import os
        monkeypatch.setattr("agent_rocko.product_resource_policy.observe_host_capacity_strictly",
                            lambda **_: (_ for _ in ()).throw(OSError("offline")))
        _, updated = _module().configure(path, database=m.resource_broker.database_path, **resource_inputs(os.environ))
        assert updated.budget.interactive_reserve.provider_slots_by_provider == {"hosted": 1}
        assert GlobalResourceBroker(m.resource_broker.database_path, updated.budget, broker_id=config.broker_id,
                                   provider_quota_limits=config.provider_quota_limits).snapshot()["active_count"] == 1
        return
    assert save(m, primary_route_ref=row["route_ref"])["primary_apply_mode"] == "live"
    updated = GlobalResourceConfiguration.from_file(path)
    assert updated.budget == m.resource_broker.budget
    assert updated.budget.total.provider_slots_by_provider["hosted"] == 2
    assert updated.budget.interactive_reserve.provider_slots_by_provider == {"hosted": 1}
    reopened = GlobalResourceBroker(m.resource_broker.database_path, updated.budget,
        broker_id=config.broker_id, provider_quota_limits=config.provider_quota_limits)
    assert reopened.budget == updated.budget


def test_running_job_applies_latest_saved_choice_after_review(serving, monkeypatch, tmp_path):
    from .test_model_harness_runtime import _operation_arguments, _repository, _review_output
    m, harness, _ = serving
    runtime = harness.runtime
    save(m, cli=account())
    old = runtime.worker
    began, finish = Event(), Event()
    def review(request):
        began.set()
        assert finish.wait(15)
        return _review_output("verified")(request)
    runtime.reviewer = FakeExecutor("test-reviewer", "reviewer", [review], port=18002)
    answer = FakeExecutor("test", "model", ["report"], port=18005)
    answer.route = old.route
    monkeypatch.setattr(old, "execute", answer.execute)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(runtime.analyze_repository, _session(), start=True, **_operation_arguments(_repository(tmp_path)))
        try:
            assert began.wait(15)
            assert save(m, cli=account("sonnet", "low"))["apply_mode"] == "when_idle"
            assert save(m, cli=account("opus", "medium"))["apply_mode"] == "when_idle"
            assert runtime.worker is old
        finally:
            finish.set()
        assert job.result(timeout=15).status == "completed"
    assert runtime.worker.route.model == "opus" and runtime.worker.reasoning_effort == "medium"

def test_restart_during_deferred_effort_change_ends_the_paused_turn(serving, monkeypatch):
    from agent_rocko.model_provider import ModelProviderError
    from agent_rocko.harness_event_store import session_stream_id
    m, harness, _ = serving
    save(m, cli=account())
    def pause(*args, **kwargs):
        raise HarnessChatExecutionPaused("approval", "Waiting for approval", {})
    monkeypatch.setattr(harness.runtime.worker, "execute", pause)
    session = _session()
    with pytest.raises(HarnessChatExecutionPaused):
        harness.runtime.chat(session, request_id="paused", prompt="Hello")
    receipt = save(m, cli=account("opus", "low"))
    assert receipt["apply_mode"] == "when_idle"
    for key, value in startup_environment(receipt["saved"], {}).items():
        monkeypatch.setenv(key, value)
    restarted = model_harness_from_environment()
    monkeypatch.setattr(restarted.runtime.worker, "execute", lambda *a, **k: pytest.fail("ran on the new effort"))
    with pytest.raises(ModelProviderError, match="model settings changed"):
        restarted.runtime.chat(session, request_id="paused", prompt="Hello")
    events = restarted.runtime.store.read_correlation(session_stream_id(session), "paused")
    assert events[-1].event_type == "chat.turn.failed"


def test_explicit_unrelated_inference_does_not_delay_primary(serving):
    m, harness, _ = serving
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    began, finish = Event(), Event()
    def answer(request):
        began.set()
        assert finish.wait(15)
        return "independent"
    executor = FakeExecutor("another", "other-model", [answer], port=18101)
    request = ModelRequest(request_id="independent", messages=(ModelMessage("user", "Hello"),), max_output_tokens=16)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(harness.runtime.infer, _session(), request, model_executor=executor, model_route_ref="endpoint:other")
        try:
            assert began.wait(15)
            assert save(m, cli=account())["apply_mode"] == "live"
            assert save(m, cli=account("sonnet", "low"))["apply_mode"] == "live"
        finally:
            finish.set()
        assert task.result(timeout=15).result.content == "independent"


@pytest.mark.parametrize("transport,model", [("claude_agent_sdk", "opus"), ("codex_cli", "codex-selected"),
                                             ("grok_cli", "grok-selected")])
def test_native_dispatch_keeps_primary_command_and_login_live_and_on_start(serving, monkeypatch, transport, model):
    from agent_rocko.chat_native_turn import chat_cli
    from agent_rocko.cli_job_runner import job_command, JobSettings
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes, default_routes
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    m, harness, resolver = serving
    gateway = GatewayCliRoutes(m.state_root, installed=lambda _: True)
    resolver.cli_routes = gateway
    fabric = SimpleNamespace(model_route_execution_resolver=resolver)
    capsule = SimpleNamespace(capsule_id="rocko")
    request = ModelRequest(request_id="native", messages=(ModelMessage("user", "Hi"),), max_output_tokens=16)
    worker = {**account(model)["worker"], "transport": transport}
    receipt = save(m, cli={"worker": worker})
    assert receipt["apply_mode"] == "live"
    for key, value in startup_environment(receipt["saved"], {}).items():
        monkeypatch.setenv(key, value)
    for runtime in (harness.runtime, model_harness_from_environment().runtime):
        for profile in ("worker", "reviewer"):
            rows = [{**row, "profile": profile} for row in default_routes()]
            gateway.configure(rows)
            selected = runtime.worker.bind_caller("rocko")
            cli = chat_cli(fabric, capsule, selected)
            assert cli.key == gateway._login_key({**worker, "profile": "worker"})
            assert cli.row["profile"] == "worker" and cli.adapter.environment == selected.environment
            commands = [selected._command(request, m.state_root / "prompt"),
                        cli.adapter._command(request, m.state_root / "prompt")]
            for tools in (None, "tool-python"):
                cli.run_job(lambda adapter, cancellation: commands.append(job_command(adapter,
                    copy=m.state_root, settings=JobSettings(), prompt_inside="prompt", sdk_cli=None, chat=True, tools=tools)))
            for command in commands:
                assert model in command and any("high" in word for word in command)

        # Exercise the actual tool-mode dispatch, including both fallback branches.
        from agent_rocko import chat_native_turn as native, cli_job_fabric
        fabric.state_root = m.state_root
        composition = SimpleNamespace(runner=SimpleNamespace(provider=selected))
        def capture(adapter, request, **kwargs):
            assert adapter.environment == selected.environment
            return adapter._command(request, m.state_root / "prompt")
        monkeypatch.setattr(type(selected), "execute", capture)
        def command_in_view(_fabric, _capsule, _id, _request, _composition, turn, *_):
            def command(adapter, _cancel):
                assert adapter.environment == selected.environment
                return job_command(adapter, copy=m.state_root, settings=JobSettings(), prompt_inside="prompt",
                                   sdk_cli=None, chat=True, tools="tool-python" if turn.mode == "both" else None)
            return native.OwnToolsTurnOutcome(turn.cli.run_job(command))
        monkeypatch.setattr(native, "_run_in_view", command_in_view)
        monkeypatch.setattr(native, "checked_view", lambda _f, _id, cli, _area, mode: SimpleNamespace(cli=cli, mode=mode))
        for mode, fallback in (("ar", False), ("own", False), ("both", False), ("both", True), ("own", True)):
            save(m, cli_tools={"all": mode})
            monkeypatch.setattr(cli_job_fabric, "unavailable_tools", lambda *_: "sandbox unavailable" if fallback else None)
            outcome = native.own_tools_turn(fabric, capsule, "native", request, composition)
            # AR's mediated loop continues on the very same provider when own_tools_turn returns None.
            command = outcome.final_result if outcome else composition.runner.provider.execute(request)
            assert model in command and any("high" in word for word in command)


def test_missing_account_software_keeps_welcome_locked_until_installed(serving, monkeypatch):
    m, harness, _ = serving
    installed = False
    monkeypatch.setattr("agent_rocko.gateway_cli_routes.account_runtime_installed", lambda *_: installed)
    result = save(m, cli=account())
    assert result["installation_message"] == "Saved. Install Claude software to use it."
    assert not m.primary_chat_ready() and harness.runtime.worker.route.model == "opus"
    installed = True
    assert m.primary_chat_ready() and "installation_message" not in m.status()["harness"]["primary"]


@pytest.mark.parametrize("after_replace", [False, True])
def test_interrupted_primary_budget_recovers_with_an_outstanding_lease(tmp_path, monkeypatch, after_replace):
    from agent_rocko import primary_budget_transaction as transaction
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
    from .test_global_resource_broker import _request, _vector
    from .test_harness_bootstrap import _resource_config
    from ..packaging.test_configure_resources import _module
    path = _resource_config(tmp_path)
    cfg = GlobalResourceConfiguration.from_file(path)
    database = path.with_name("broker.sqlite")
    broker = GlobalResourceBroker(database, cfg.budget, broker_id=cfg.broker_id, provider_quota_limits=cfg.provider_quota_limits)
    assert broker.admit(_request("unrelated", resources=_vector(cpu=1)), now_ns=100).admitted
    phases = {"chat": "hosted", "worker": "hosted", "reviewer": "reviewer"}
    slots = {**cfg.budget.total.provider_slots_by_provider, "hosted": 2}
    inputs = {"phase_provider_ids": phases, "pool_provider_slots": slots}
    write = transaction.write_document
    class CutPower(BaseException):
        pass
    def cut(file, value):
        if file == path and not after_replace:
            raise CutPower()
        write(file, value)
        if file == path:
            raise CutPower()
    with monkeypatch.context() as patch:
        patch.setattr(transaction, "write_document", cut)
        with pytest.raises(CutPower):
            broker.bind_primary_budget(path, inputs)
    # Use the launcher's real comparison before reopening the broker, with unrelated ownership still active.
    monkeypatch.setattr("agent_rocko.product_resource_policy.observe_host_capacity_strictly",
                        lambda **_: (_ for _ in ()).throw(OSError("offline")))
    _, loaded = _module().configure(path, database=database, **inputs)
    reopened = GlobalResourceBroker(database, loaded.budget, broker_id=cfg.broker_id, provider_quota_limits=cfg.provider_quota_limits)
    assert reopened.snapshot()["active_count"] == 1
    assert loaded.budget.interactive_reserve.provider_slots_by_provider == {"hosted": 1}
    assert reopened.admit(_request("batch1", resources=_vector(providers={"hosted": 1})), now_ns=100).admitted
    assert not reopened.admit(_request("batch2", resources=_vector(providers={"hosted": 1})), now_ns=100).admitted
    assert reopened.admit(_request("chat", admission_class="interactive", resources=_vector(providers={"hosted": 1})), now_ns=100).admitted


def test_running_service_turn_swaps_and_replays_through_real_broker(tmp_path, monkeypatch):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
    from .test_harness_bootstrap import _resource_config
    path = _resource_config(tmp_path)
    root = tmp_path / "state"
    for key, val in {"AR_STATE_ROOT": str(root), "AR_LOG_ROOT": str(tmp_path / "logs"),
            "AR_HARNESS_REPOSITORY_ROOT": str(ROOT), "AR_ENABLE_GLOBAL_RESOURCE_BROKER": "1",
            "AR_GLOBAL_RESOURCE_CONFIG": str(path), "AR_GLOBAL_RESOURCE_DATABASE": str(tmp_path / "broker.sqlite")}.items():
        monkeypatch.setenv(key, val)
    monkeypatch.setattr("agent_rocko.gateway_cli_routes.account_runtime_installed", lambda *_: True)
    for key, val in startup_environment(HarnessSettingsStore(root).snapshot(), {}).items():
        monkeypatch.setenv(key, val)
    harness = model_harness_from_environment(empty_primary=True)
    broker = harness.resource_broker
    limits = dict(broker.budget.total.provider_slots_by_provider)
    m = EndpointConfigurationManager(root, SimpleNamespace(list=lambda: []), provider_limits=limits, resource_broker=broker)
    m.load_pool()
    m.bind_primary(harness, None)
    assert save(m, cli=account(), provider_limits={**limits, "anthropic.claude-sdk": 2})["apply_mode"] == "live"
    fabric = OrchestratorFabric(state_root=root, source_root=ROOT, build_id="test-build", instance_id="test-instance",
        resource_broker=broker, harness=harness, operation_log=harness.runtime.debug_log, primary_chat_ready=m.primary_chat_ready)
    m.chat_fabric = fabric
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    ctx = ApplicationServiceContext("service", ApplicationPrincipal.internal("user", ("orchestrators:chat",)))
    started, release = Event(), Event()
    seen = []
    def respond(adapter, request, **kwargs):
        seen.append((adapter.route.model, adapter.effort_sent))
        started.set()
        assert release.wait(15)
        fake = FakeExecutor("test", "model", ["saved answer"], port=18101)
        fake.route = adapter.route
        return fake.execute(request, cancellation=kwargs.get("cancellation"), on_stream_event=kwargs.get("on_stream_event"))
    monkeypatch.setattr(type(harness.runtime.worker), "execute_with_process_observer", respond)
    payload = {"capsule_id": "rocko", "request_id": "first", "prompt": "Hello"}
    with ThreadPoolExecutor(max_workers=1) as pool:
        turn = pool.submit(registry.invoke, "orchestrators.chat", ctx, payload)
        try:
            assert started.wait(12), (turn.result() if turn.done() else "no dispatch")
            assert save(m, cli=account("sonnet", "low"))["apply_mode"] == "when_idle"
        finally:
            release.set()
        first = turn.result(timeout=15)
        assert first.ok, first
    assert harness.runtime.worker.route.model == "sonnet"
    repeated = registry.invoke("orchestrators.chat", ctx, payload)
    assert repeated.ok and repeated.result["result"]["content"] == first.result["result"]["content"]
    assert seen == [("opus", "high")]
    assert registry.invoke("orchestrators.chat", ctx, {**payload, "request_id": "second"}).ok
    assert seen[-1] == ("sonnet", "low")
    monkeypatch.setattr(harness.runtime.worker, "software_installed", lambda: False)
    assert not m.primary_chat_ready()
    assert registry.invoke("orchestrators.chat", ctx, payload).result["result"]["content"] == "saved answer"
    refused = registry.invoke("orchestrators.chat", ctx, {**payload, "request_id": "third"})
    assert refused.error_code == "orchestrators.chat.account_software_missing"
    assert len(seen) == 2


@pytest.mark.parametrize("changed", [True, False])
def test_legacy_approval_uses_setting_history_even_if_effort_was_changed_back(serving, monkeypatch, changed):
    from dataclasses import replace
    from agent_rocko.model_provider import ModelProviderError
    m, harness, _ = serving
    save(m, cli=account())
    append = harness.runtime._append
    def legacy(**kwargs):
        kwargs["events"] = [replace(event, payload={k: v for k, v in event.payload.items() if k != "reasoning_effort"})
                            if event.event_type == "model.execution.started" else event for event in kwargs["events"]]
        return append(**kwargs)
    monkeypatch.setattr(harness.runtime, "_append", legacy)
    def pause(*a, **k):
        raise HarnessChatExecutionPaused("card", "Waiting for approval", {})
    monkeypatch.setattr(harness.runtime.worker, "execute", pause)
    with pytest.raises(HarnessChatExecutionPaused):
        harness.runtime.chat(_session(), request_id="old", prompt="Hello")
    if changed:
        save(m, cli=account("opus", "low"))
        save(m, cli=account())
    for key, value in startup_environment(m.harness_settings.snapshot(), {}).items():
        monkeypatch.setenv(key, value)
    runtime = model_harness_from_environment().runtime
    replies = FakeExecutor("test", "model", ["approved"], port=18081)
    replies.route = runtime.worker.route
    monkeypatch.setattr(runtime.worker, "execute", replies.execute)
    if changed:
        with pytest.raises(ModelProviderError, match="The model settings changed while this was waiting"):
            runtime.chat(_session(), request_id="old", prompt="Hello")
    else:
        assert runtime.chat(_session(), request_id="old", prompt="Hello").result.content == "approved"


def test_broken_saved_endpoint_and_unrelated_bad_key_allow_account_replacement(serving):
    m, harness, _ = serving
    m.credentials = SimpleNamespace(list=lambda: [], get_for_endpoint=lambda *args, **kwargs: None)
    m.provider_limits["example"] = 2
    bad = route(credential_ref="example:missing", context_tokens=131072)
    m.store.update(bad, expected_revision=0, command_id="bad", actor_id="operator")
    m.harness_settings.save({**m.harness_settings.snapshot()["settings"], "primary_route_ref": bad["route_ref"]},
                            expected_revision=0, command_id="bad-primary", actor_id="operator")
    for key, val in startup_environment(m.harness_settings.snapshot(), {}, endpoint_routes=[bad]).items():
        m.startup_environment[key] = val
    import json
    from agent_rocko.harness_settings import STATUS_ENV
    m.loaded_settings = json.loads(m.startup_environment[STATUS_ENV])
    m.running_settings = m.harness_settings.snapshot()["settings"]
    with pytest.raises(ValueError):
        m.load_pool()
    m.load_pool(allow_partial=True)
    m.bind_primary(harness, None)
    assert not m.primary_chat_ready()
    assert save(m, primary_route_ref=None, cli=account())["apply_mode"] == "live"
    assert m.primary_chat_ready()
    assert save(m, cli=account("sonnet", "low"))["apply_mode"] == "live"


def test_status_returns_configuration_and_loaded_route_from_one_save(serving, monkeypatch):
    m, _, _ = serving
    save(m, cli=account())
    snapshot = m.harness_settings.snapshot
    read, release, saving = Event(), Event(), Event()
    def pinned():
        result = snapshot()
        if not read.is_set():
            read.set()
            assert release.wait(8)
        return result
    monkeypatch.setattr(m.harness_settings, "snapshot", pinned)
    def switch():
        saving.set()
        return save(m, cli=account("sonnet", "low"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        status = pool.submit(m.status)
        assert read.wait(5)
        writer = pool.submit(switch)
        try:
            assert saving.wait(5) and not writer.done()
        finally:
            release.set()
        old = status.result()["harness"]
        assert old["saved"]["settings"]["cli"]["worker"]["model"] == "opus"
        assert old["primary"]["loaded_model"] == "opus" and not old["restart_required"]
        writer.result()
    assert m.status()["harness"]["primary"]["loaded_model"] == "sonnet"


def test_changed_primary_ends_real_approval_and_releases_its_job(tmp_path):
    from dataclasses import replace
    from agent_rocko.model_provider import ModelProviderError
    from .test_paused_chat_deadline_settlement import paused
    fabric, broker, worker, calls, _, _ = paused(tmp_path)
    worker.route = replace(worker.route, model="changed-at-startup")
    with pytest.raises(ModelProviderError, match="The model settings changed while this was waiting"):
        fabric.chat_tool_control(capsule_id="rocko", request_id="paused-deadline", action="pending")
    assert fabric.transcript(capsule_id="rocko")["turns"][-1]["status"] == "failed"
    assert broker.snapshot()["active_count"] == 0 and not calls


def test_chat_primary_switch_writes_one_notice_in_both_journals(serving, tmp_path):
    from agent_rocko.harness_event_store import session_stream_id
    from .test_paused_chat_deadline_settlement import paused
    fabric, _, _, _, _, _ = paused(tmp_path / "mediated")
    m, _, _ = serving
    m.chat_fabric = fabric
    operation, workload, _ = fabric._chat_tool_operation_ids("rocko", "paused-deadline")
    ctx = context()
    ctx.principal.principal_id = "capsule/rocko"
    ctx.operation_id, ctx.mediated_workload_id = operation, workload
    ctx.permission_save_approver = ctx.task_grant = None
    snapshot = m.harness_settings.snapshot()
    payload = {"action": "endpoints.harness_save", "command_id": "model-from-chat",
               "expected_revision": snapshot["revision"], "settings": {**snapshot["settings"], "cli": account()}}
    handle_endpoint_configuration(m, ctx, payload)
    handle_endpoint_configuration(m, ctx, payload)
    line = "Rocko changed the chat model to opus; it applies from the next message."
    capsule = fabric._chat_capsule("rocko")
    for stream in (session_stream_id(capsule.session), fabric._operation_authority(operation).stream_id):
        events = fabric.event_store.read_stream_events_by_type(stream, "chat.primary.changed")
        assert [item.payload["content"] for item in events] == [line]
    assert fabric.transcript(capsule_id="rocko")["turns"][-1]["primary_changes"] == [line]


def test_new_remote_provider_limits_hot_activate_without_restart(tmp_path, monkeypatch):
    from agent_rocko.provider_credentials import ProviderCredentialAuthority
    from .test_harness_bootstrap import _resource_config

    path = _resource_config(tmp_path)
    root = tmp_path / "state"
    for key, val in {
        "AR_STATE_ROOT": str(root),
        "AR_LOG_ROOT": str(tmp_path / "logs"),
        "AR_HARNESS_REPOSITORY_ROOT": str(ROOT),
        "AR_ENABLE_GLOBAL_RESOURCE_BROKER": "1",
        "AR_GLOBAL_RESOURCE_CONFIG": str(path),
        "AR_GLOBAL_RESOURCE_DATABASE": str(tmp_path / "broker.sqlite"),
    }.items():
        monkeypatch.setenv(key, val)
    for key, val in startup_environment(HarnessSettingsStore(root).snapshot(), {}).items():
        monkeypatch.setenv(key, val)

    harness = model_harness_from_environment(empty_primary=True)
    broker = harness.resource_broker
    creds = ProviderCredentialAuthority(root / "credentials")
    creds.save("temp-maya.example", "chat", "secret-token-12345678", base_url="https://temp-maya.example/v1", expected_version=None)
    limits = dict(broker.budget.total.provider_slots_by_provider)
    m = EndpointConfigurationManager(root, creds, provider_limits=limits, resource_broker=broker)
    pool = m.load_pool()
    resolver = SimpleNamespace(endpoint_pool=pool, configured_model_routes=pool.configured_model_routes)
    m.bind_live_routes(resolver)

    # Save brand-new provider_limits=8 -> must hot-register into live broker with apply_mode="live" and ZERO restart!
    receipt = save(m, provider_limits={**limits, "temp-maya.example": 8})
    assert receipt["apply_mode"] == "live"
    assert receipt["restart_fields"] == []
    assert broker.budget.total.provider_slots_by_provider["temp-maya.example"] == 8
    assert m.provider_limits["temp-maya.example"] == 8

    # Now add a remote HTTPS route under that brand-new provider -> must activate live immediately!
    route = {
        "route_ref": "endpoint:temp-glm-1",
        "provider_id": "temp-maya.example",
        "endpoint": "https://temp-maya.example/v1",
        "model": "glm-5.3-flash",
        "privacy": "remote_allowed",
        "context_tokens": 262144,
        "capacity": 1,
        "credential_ref": "temp-maya.example:chat",
        "usage_policy": "free_tier",
        "reasoning_effort": "none",
    }
    added = handle_endpoint_configuration(
        m,
        context(),
        {"action": "endpoints.update", "route": route, "expected_revision": 0, "command_id": "hot-add-new-provider-route"},
    )
    assert added["apply_mode"] == "additive_live"
    assert any(r["route_ref"] == "endpoint:temp-glm-1" and r["state"] == "ready" for r in m.status()["running_routes"])
    assert not m.status()["harness"]["restart_required"]


@pytest.mark.parametrize(
    "case,changes,expected_error",
    [
        (
            "same-codex-signin",
            {
                "cli": {
                    "worker": {"transport": "codex_cli", "model": "gpt-6.2-sol", "reasoning_effort": "high", "context_tokens": 200000, "capacity": 1},
                    "reviewer": {"transport": "codex_cli", "model": "gpt-6.2-sol", "reasoning_effort": "high", "context_tokens": 200000, "capacity": 2},
                }
            },
            "Both models use the same Codex sign-in",
        ),
        (
            "same-claude-signin",
            {
                "cli": {
                    "worker": {"transport": "claude_agent_sdk", "model": "opus", "reasoning_effort": "high", "context_tokens": 131072, "capacity": 1},
                    "reviewer": {"transport": "claude_agent_sdk", "model": "sonnet", "reasoning_effort": "high", "context_tokens": 131072, "capacity": 1},
                }
            },
            "Both models use the same Claude sign-in",
        ),
        (
            "endpoint-env-reviewer-collision",
            {
                "cli": {},
                "primary_route_ref": "endpoint:shared-hosted",
            },
            "same model and login",
        ),
        (
            "independent-pair",
            {
                "cli": {
                    "worker": {"transport": "codex_cli", "model": "gpt-6.2-sol", "reasoning_effort": "high", "context_tokens": 200000, "capacity": 1},
                    "reviewer": {"transport": "grok_cli", "model": "grok-4.6", "reasoning_effort": "high", "context_tokens": 200000, "capacity": 2},
                }
            },
            None,
        ),
        (
            "worker-only",
            {
                "cli": {
                    "worker": {"transport": "codex_cli", "model": "gpt-6.2-sol", "reasoning_effort": "high", "context_tokens": 200000, "capacity": 1},
                }
            },
            None,
        ),
        (
            "empty-cli",
            {
                "cli": {},
            },
            None,
        ),
    ],
)
def test_harness_save_rejects_non_independent_worker_and_reviewer(serving, monkeypatch, case, changes, expected_error):
    from agent_rocko.application_services import ApplicationServiceError
    import agent_rocko.primary_budget_transaction as budget_tx

    m, _harness, _resolver = serving
    if case == "endpoint-env-reviewer-collision":
        save(m, provider_limits={**m.provider_limits, "hosted": 4})
        colliding = route(
            route_ref="endpoint:shared-hosted",
            provider_id="hosted",
            endpoint="https://example.test/v1",
            model="shared-model",
            privacy="remote_allowed",
            context_tokens=131072,
        )
        handle_endpoint_configuration(
            m,
            context(),
            {"action": "endpoints.update", "route": colliding, "expected_revision": 0, "command_id": "add-colliding"},
        )
        m.startup_environment = {
            **m.startup_environment,
            "AR_HARNESS_REVIEWER_TRANSPORT": "openai_compatible",
            "AR_HARNESS_REVIEWER_PROVIDER_ID": "hosted",
            "AR_HARNESS_REVIEWER_ENDPOINT": "https://example.test/v1",
            "AR_HARNESS_REVIEWER_MODEL": "shared-model",
            "AR_HARNESS_REVIEWER_PRIVACY": "remote_allowed",
        }

    before_rev = m.harness_settings.snapshot()["revision"]
    staged = []
    followed = []
    monkeypatch.setattr(budget_tx, "stage_selection", lambda *a, **kw: staged.append((a, kw)))
    orig_follow = m.live_primary.follow
    monkeypatch.setattr(m.live_primary, "follow", lambda: (followed.append(True), orig_follow())[1])

    if expected_error is not None:
        with pytest.raises(ApplicationServiceError) as exc_info:
            save(m, **changes)
        assert exc_info.value.status == 400
        assert exc_info.value.code == "models.endpoints.reviewer_not_independent"
        assert expected_error in exc_info.value.message
        assert m.harness_settings.snapshot()["revision"] == before_rev
        assert not staged and not followed
    else:
        receipt = save(m, **changes)
        assert receipt["saved"]["revision"] == before_rev + 1
        assert followed


def test_has_paused_chat_on_with_branch_stores_does_not_recurse(tmp_path):
    """Wave 19 regression: _all_stores() includes self; has_paused_chat_on must not recurse on self."""
    from agent_rocko.harness_event_store import HarnessEventStore
    from agent_rocko.model_provider import ModelRoute

    core = HarnessEventStore(tmp_path / "events.sqlite3")
    branch = HarnessEventStore(tmp_path / "branch.sqlite3")
    core._all_stores = lambda: (core, branch)  # type: ignore[method-assign]
    route = ModelRoute("openai.codex-cli", "http://127.0.0.1:18001/v1", "gpt-6.2-sol")
    assert core.has_paused_chat_on(route) is False


def test_live_primary_tracks_applied_revision_separately_from_loaded_revision(serving, monkeypatch):
    """Grok+Sol reviewed fix: harness.primary.applied_revision tracks live hot-swaps while loaded.revision stays startup-pinned."""
    m, harness, _ = serving
    monkeypatch.setattr("agent_rocko.gateway_cli_routes.account_runtime_installed", lambda *_: True)

    initial_status = m.status()
    startup_loaded_rev = (initial_status["harness"]["loaded"] or {}).get("revision")
    assert initial_status["harness"]["primary"]["applied_revision"] == (
        startup_loaded_rev if harness.runtime.worker is not None else None
    )

    first = save(m, cli=account(model="opus", effort="high"))
    first_status = m.status()
    assert first_status["harness"]["primary"]["apply_mode"] == "live"
    assert first_status["harness"]["primary"]["applied_revision"] == first["saved"]["revision"]
    assert (first_status["harness"]["loaded"] or {}).get("revision") == startup_loaded_rev

    # While a turn holds the primary, saving queues when_idle and preserves the prior applied_revision.
    with harness.runtime.primary_changes.using():
        saved = save(m, cli=account(model="sonnet", effort="medium"))
        pending_status = m.status()
        assert pending_status["harness"]["primary"]["apply_mode"] == "when_idle"
        assert pending_status["harness"]["primary"]["applied_revision"] == first["saved"]["revision"]

    # Once idle, live hot-swap applies: primary.applied_revision advances while loaded.revision stays startup-pinned.
    live_status = m.status()
    assert live_status["harness"]["primary"]["apply_mode"] == "live"
    assert live_status["harness"]["primary"]["loaded_model"] == "sonnet"
    assert live_status["harness"]["primary"]["applied_revision"] == saved["saved"]["revision"]
    assert (live_status["harness"]["loaded"] or {}).get("revision") == startup_loaded_rev

    # A failed hot-swap preserves the last successfully applied_revision.
    monkeypatch.setattr(m.live_primary, "_install", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    save(m, cli=account(model="haiku", effort="low"))
    failed_status = m.status()
    assert failed_status["harness"]["primary"]["apply_mode"] == "restart_required"
    assert failed_status["harness"]["primary"]["applied_revision"] == saved["saved"]["revision"]
