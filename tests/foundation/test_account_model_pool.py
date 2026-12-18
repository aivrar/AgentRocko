"""Use the production catalog reader, pool, settings binding, admission and chat journal with local fixtures."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import native_cli_model_catalog_store as catalogs
from agent_rocko.cli_job_fabric import same_provider
from agent_rocko.gateway_cli_routes import GatewayCliRoutes, PREFIX, PROVIDERS, TRANSPORTS, default_routes
from agent_rocko.inference_fleet_status import _model_route_statuses
from agent_rocko.model_provider import ModelProviderError, ModelRoute, ModelRouteBusy
from agent_rocko.model_route_switching import pin_request_executor, read_pin, verify_request_executor
from agent_rocko.native_cli_account_catalog import normalize_claude_models, normalize_grok_models
from agent_rocko.native_cli_model_catalog import _normalize
from agent_rocko.native_cli_runtime import write_document
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.server_application_services import build_server_application_bindings
from .test_model_route_switching import setup


def advertised(transport, names):
    if transport == "grok_cli":
        return normalize_grok_models("Available models:\n" + "\n".join(
            "  - " + name + (" (default)" if i == 0 else "") for i, name in enumerate(names)))
    if transport == "claude_agent_sdk":
        return normalize_claude_models([{"value": name, "displayName": name.capitalize(), "resolvedModel": "claude-" + name,
            "supportedEffortLevels": ["low", "max"] if name == "future" else []} for name in names])
    return _normalize([{"model": name, "displayName": name, "id": name, "hidden": False, "isDefault": i == 0,
        "supportedReasoningEfforts": [{"reasoningEffort": "high"}, {"reasoningEffort": "low"}],
        "defaultReasoningEffort": "low"} for i, name in enumerate(names)])


@pytest.fixture(params=[("claude_agent_sdk", ["opus", "sonnet", "haiku", "fable"]),
                        ("codex_cli", ["codex-next", "codex-small"]), ("grok_cli", ["grok-next", "grok-fast"])])
def account(request, tmp_path, monkeypatch):
    transport, names = request.param
    component = TRANSPORTS[transport]
    folder = tmp_path / "component-updates/runtimes" / component
    # The release identity is the only installed-software stand-in. Read and validate each real catalog document.
    release = {"current": {"sdk_version": "1.2.3", "cli_version": "1.2.3", "cli_bytes": 8, "cli_sha256": "a" * 64}}
    def publish(names):
        write_document(folder / "model-catalog.json", {"schema_version": 1, "source": catalogs.SOURCE,
            "checked_at_ns": 100, "refresh_failed": False, "identity": catalogs._identity(release),
            "models": advertised(transport, names)})
    def adapter(root, row, log):
        route = ModelRoute(PROVIDERS[transport], "https://account.example", row["model"], "remote_allowed", native_cli=True)
        return SimpleNamespace(route=route, execute=lambda fn, **_: fn(), context_tokens=32768)
    def reopen():
        gateway = GatewayCliRoutes(tmp_path, installed=lambda t: t == transport, adapter_factory=adapter)
        reader = gateway.catalog
        for store in (reader.runtime, reader.codex, reader.claude):
            monkeypatch.setattr(store, "record", lambda c=None: release if c == component else None)
        return gateway
    publish(names)
    return SimpleNamespace(transport=transport, names=names, publish=publish, reopen=reopen, gateway=reopen())


def service(owner, payload):
    binding = next(b for b in build_server_application_bindings(None, None, owner, scope_provider=lambda: ())
                   if b.capability_id == "server.cli")
    context = SimpleNamespace(cancelled=lambda: False, deadline_expired=lambda: False, mediated_workload_id="chat")
    return binding.handler(context, payload)


def configure(owner, **updates):
    return service(owner, {"action": "configure", "confirmed": True, **updates})


def test_list_refresh_settings_and_migration(account):
    a = account
    owner = a.gateway
    def models():
        return {r["model"]: r for r in owner.snapshot()["routes"] if r["transport"] == a.transport}
    assert set(models()) == set(a.names)
    assert {r["reasoning_effort"] for r in models().values()} == ({"low"} if a.transport == "codex_cli" else {"default"})
    ref = models()[a.names[0]]["id"]
    assert owner.model_route_display_metadata()[PREFIX + ref]["recommended"]
    if a.transport == "claude_agent_sdk":
        ref_fable = PREFIX + models()["fable"]["id"]
        assert owner.model_route_display_metadata()[ref_fable]["display_name"] == "Claude \u00b7 Fable"
    rest = models()[a.names[1]]["id"]
    configure(owner, route_id=ref, changes={"reasoning_effort": "high", "timeout_seconds": 347})
    configure(owner, route_id=rest, enabled=False)
    a.publish([a.names[0], "future"])
    assert set(models()) == {a.names[0], "future"}
    assert models()[a.names[0]]["timeout_seconds"] == 347 and models()[a.names[0]]["reasoning_effort"] == "high"
    if a.transport == "claude_agent_sdk":
        assert not owner.model_route_display_metadata()[PREFIX + models()["future"]["id"]]["recommended"]
    owner = a.reopen()
    a.publish(a.names)
    assert a.names[1] not in models()
    configure(owner, route_id=rest, enabled=True)
    assert a.names[1] in models()
    configure(owner, account=a.transport, automatic=False)
    assert models() == {}
    assert not a.reopen().snapshot()["accounts"][a.transport]["automatic"]
    configure(owner, account=a.transport, automatic=True)
    assert models()[a.names[0]]["reasoning_effort"] == "high"
    # A person's pre-catalog row owns its existing reference and limits; no generated duplicate.
    saved = next(r for r in default_routes() if r["transport"] == a.transport)
    saved.update(id="my-route", model=a.names[0], context_tokens=12345, reasoning_effort="high")
    write_document(owner.path, {"schema_version": 2, "routes": [saved]})
    owner = a.reopen()
    assert len(models()) == len(a.names) and models()[a.names[0]] == saved
    assert len(owner.configured_model_routes()) == len(a.names)
    page = service(owner, {"action": "status", "after": ""})
    assert page["accounts"][a.transport]["label"] == "Add this account's models automatically"
    assert next(r for r in page["models"] if r["id"] == "my-route")["account_access"] == "not checked yet"


def test_shared_capacity_access_and_independence(account):
    a, owner = account, account.gateway
    routes = owner.configured_model_routes()
    one, two = [owner.executor(r["route_ref"]) for r in routes[:2]]
    assert same_provider(one.route.review_identity, two.route.review_identity)
    group = owner.model_route_display_metadata()
    assert group[one.activity_route_ref]["capacity_group"] == group[two.activity_route_ref]["capacity_group"]
    configure(owner, account=a.transport, capacity=1)
    def occupied():
        rows = _model_route_statuses(owner.route_statuses())
        assert rows[two.activity_route_ref]["available_capacity"] == 0
        with pytest.raises(ModelRouteBusy):
            two.execute(lambda: None)
        return "answer"
    assert one.execute(occupied) == "answer"
    configure(owner, account=a.transport, capacity=2)
    configure(owner, route_id=one.row["id"], model_slots=1)
    def one_model_full():
        assert _model_route_statuses(owner.route_statuses())[one.activity_route_ref]["available_capacity"] == 0
        with pytest.raises(ModelRouteBusy):
            one.execute(lambda: None)
        return two.execute(lambda: "other model")
    assert one.execute(one_model_full) == "other model"
    def fail():
        raise ModelProviderError("model_access_refused", "fixture model refusal", status_code=403)
    with pytest.raises(ModelProviderError):
        one.execute(fail)
    owner = a.reopen()
    assert one.activity_route_ref not in {r["route_ref"] for r in owner.configured_model_routes()}
    assert one.activity_route_ref in {r["route_ref"] for r in owner.configured_model_routes(include_refused=True)}
    with pytest.raises(LookupError, match="refused"):
        owner.executor(one.activity_route_ref)
    assert owner.request_executor(one.activity_route_ref, None, owner="rocko", recheck=True).execute(lambda: "allowed") == "allowed"
    assert owner.model_route_display_metadata()[one.activity_route_ref]["account_access"] == "call succeeded"


def test_retire_after_running_call_and_restore_only_the_paused_request(account, tmp_path):
    a, owner = account, account.gateway
    ref = owner.configured_model_routes()[-1]["route_ref"]
    executor = owner.executor(ref)
    fabric, *_ = setup(tmp_path / "journal")
    capsule = replace(fabric._retained_capsule("rocko"), model_route_ref=ref)
    pin_request_executor(fabric, capsule, "paused", executor)
    def during():
        a.publish([a.names[0]])
        assert ref not in {r["route_ref"] for r in owner.configured_model_routes()}
        retiring = next(r for r in owner.route_statuses() if r["route_ref"] == ref)
        assert retiring["retiring"] and retiring["active_invocation_count"] == 1
        return "done"
    assert executor.execute(during) == "done"
    assert ref not in {r["route_ref"] for r in owner.route_statuses()}
    owner = a.reopen()
    fabric.model_route_execution_resolver.cli_routes = owner
    restored = OrchestratorFabric._capsule_model_executor(fabric, capsule, role="worker",
        dispatch_id="test-resume", request_id="paused")
    verify_request_executor(fabric, capsule, "paused", restored)
    assert read_pin(fabric, capsule, "paused")["cli_route"]["row"] == executor.row
    assert restored.execute(lambda: "resumed") == "resumed"
    with pytest.raises(LookupError):
        owner.request_executor(ref, None, owner="rocko", recheck=True)


def test_catalog_default_commands_and_fixed_harness_share_admission(account, tmp_path, monkeypatch):
    from agent_rocko import harness_bootstrap
    from agent_rocko.cli_job_runner import job_command, JobSettings
    from agent_rocko.gateway_cli_routes import portable_adapter
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from agent_rocko.native_cli_auth import NativeCliAuth

    a, owner = account, account.gateway
    monkeypatch.setattr(harness_bootstrap, "_cli_environment", lambda *args, **kwargs: {"HOME": str(tmp_path)})
    monkeypatch.setattr(harness_bootstrap, "_native_mcp_executable", lambda: None)
    owner.factory = portable_adapter
    routes = owner.configured_model_routes()
    one, two = [owner.executor(r["route_ref"]) for r in routes[:2]]
    adapter = one.adapter
    command = job_command(adapter, copy=tmp_path, settings=JobSettings(), prompt_inside="/fixture/prompt",
                          sdk_cli=None)
    if a.transport == "codex_cli":
        assert 'model_reasoning_effort="low"' in command
    else:
        assert adapter.effort_sent == "cli-default"
        assert "--reasoning-effort" not in command and "--effort" not in command
    adapter.harness_profile = "worker"
    runtime = SimpleNamespace(worker=adapter, reviewer=None)
    owner.bind_harness(runtime)
    resolver = ProductionModelRouteExecutionResolver(SimpleNamespace(runtime=runtime), None)
    resolver.cli_routes = owner
    assert {r["route_ref"] for r in resolver.configured_model_routes()} == {r["route_ref"] for r in routes}
    configure(owner, account=a.transport, capacity=1)
    def observed(request, **kwargs):
        with pytest.raises(ModelRouteBusy):
            two.execute(None)
        assert len(owner.active_calls()) == 1
        return "saved primary answered"
    monkeypatch.setattr(adapter, "_execute", observed)
    master_adapter = adapter.bind_caller("rocko")
    with owner.master_turn(master_adapter, "rocko"):
        assert master_adapter.execute(None) == "saved primary answered"
    assert owner.model_route_display_metadata()[one.activity_route_ref]["account_access"] == "call succeeded"
    auth = NativeCliAuth(SimpleNamespace(state_root=tmp_path))
    auth.on_signed_in = owner.signed_in
    monkeypatch.setattr(auth, "_clear_mailbox", lambda row: None)
    auth._finish({"phase": "running", "role": "worker", "transport": a.transport}, "completed", "signed in")
    assert a.reopen().model_route_display_metadata()[one.activity_route_ref]["account_access"] == "not checked yet"


def test_catalog_tier_and_fallbacks_are_advisory():
    from agent_rocko.account_model_pool import recommended_models
    rows = advertised("grok_cli", ["grok-rapid-fast", "grok-8", "grok-10"])
    assert recommended_models("grok_cli", rows) == set()
    rows[1]["tier"] = "flagship"
    assert recommended_models("grok_cli", rows) == {"grok-8"}
    rows = advertised("claude_agent_sdk", ["opus", "fable", "sonnet", "haiku", "future", "new"])
    rows[-1]["tier"] = "frontier"
    assert recommended_models("claude_agent_sdk", rows) == {"opus", "fable", "new"}
    rows = advertised("codex_cli", ["family-a", "family-b"])
    rows[1]["reasoning_efforts"].append("xhigh")
    assert recommended_models("codex_cli", rows) == {"family-b"}


def test_full_size_catalogs_round_trip_and_page_without_expanding_saved_configuration(tmp_path, monkeypatch):
    from agent_rocko.inference_team_specs import normalize_inference_model_routes

    owner = GatewayCliRoutes(tmp_path, installed=lambda _: True)
    def catalog():
        return {transport: {"status": "available", "models": advertised(transport, [f"family-{i}" for i in range(100)])}
                for transport in TRANSPORTS}
    monkeypatch.setattr(owner.catalog, "snapshot", catalog)
    rows = owner.snapshot()["routes"]
    assert len(rows) == len(normalize_inference_model_routes(owner.configured_model_routes())) == 400
    chosen = rows[0]
    chosen.update(capacity=3, timeout_seconds=200)
    saved = owner.configure(rows)
    assert len(saved["routes"]) == 400 and owner.path.stat().st_size < 4096
    assert all(r["capacity"] == 3 for r in saved["routes"] if r["transport"] == chosen["transport"])
    page = service(owner, {"action": "status"})
    assert len(page["models"]) == 8 and page["next_after"]
    next_page = service(owner, {"action": "status", "after": page["next_after"]})
    assert next_page["models"][0]["id"] > page["next_after"]
    reduced = owner.configure([r for r in saved["routes"] if r["id"] != chosen["id"]], list_version=saved["list_version"])
    assert len(reduced["routes"]) == 399
    configure(owner, route_id=chosen["id"], enabled=True)
    restored = next(r for r in owner.snapshot()["routes"] if r["id"] == chosen["id"])
    assert restored["timeout_seconds"] == 200


def test_stale_form_retained_chat_and_explicit_disable(account):
    a, pool = account, account.gateway
    before = pool.snapshot()
    ref = pool.configured_model_routes()[-1]["route_ref"]
    pool.selection_refs = lambda: {"rocko": ref}
    a.publish([*a.names, "new"])
    with pytest.raises(ValueError, match="model list changed"):
        pool.configure(before["routes"], list_version=before["list_version"])
    assert any(r["model"] == "new" for r in pool.configure(before["routes"])["routes"])
    with pytest.raises(ValueError, match="Choose another chat model first"):
        pool.configure_setting({"route_id": ref.split("/")[-1], "enabled": False})
    a.publish([a.names[0]])
    pool.configure_setting({"account": a.transport, "automatic": False})
    pool = a.reopen()
    pool.selection_refs = lambda: {"rocko": ref}
    assert "no longer listed" in pool.model_route_display_metadata()[ref]["list_note"]
    selected = pool.executor(ref, owner="rocko")
    with pool.master_turn(selected, "rocko"):
        assert selected.execute(lambda: "still selected") == "still selected"
    pool.selection_refs = lambda: {}
    assert not pool.configured_model_routes()


def test_only_explicit_model_denial_marks_access(account):
    pool = account.gateway
    ref = pool.configured_model_routes()[0]["route_ref"]
    for code, status in [("provider_account_unavailable", 401), ("upstream_status", 403),
                         ("provider_rate_limited", 429), ("transport_error", None)]:
        def fails():
            raise ModelProviderError(code, "provider error", status_code=status)
        with pytest.raises(ModelProviderError):
            pool.executor(ref).execute(fails)
        details = pool.model_route_display_metadata()[ref]
        assert details["account_access"] == "not checked yet" and details["last_call"]


def test_reserved_account_slot_and_waiting_job_status(account):
    import threading
    import time
    pool = account.gateway
    first, second = pool.configured_model_routes()[:2]
    master = pool.executor(first["route_ref"], owner="rocko")
    helper = pool.executor(second["route_ref"], owner="agent")
    pool.configure_setting({"account": account.transport, "capacity": 1})
    done, cancel = threading.Event(), threading.Event()
    pool.selection_refs = lambda: {"rocko": first["route_ref"]}
    thread = threading.Thread(target=lambda: helper.execute(done.set, cancellation=cancel))
    thread.start()
    try:
        deadline = time.monotonic() + 3
        def waiting_jobs():
            return next(r for r in pool.route_statuses() if r["route_ref"] == second["route_ref"])["waiting_jobs"]
        while not waiting_jobs() and time.monotonic() < deadline:
            done.wait(.01)
        wait = waiting_jobs()[0]
        assert wait["owner"] == "agent" and "reserved" in wait["reason"]
        with pool.master_turn(master, "rocko"):
            assert master.execute(lambda: "master answers") == "master answers" and not done.is_set()
    except BaseException:
        cancel.set()
        raise
    thread.join(3)
    assert done.is_set() and not thread.is_alive()


@pytest.mark.parametrize("session", ["native", "step_loop"])
def test_chat_activity_spans_model_exchanges(account, session):
    gateway = account.gateway
    ref = gateway.configured_model_routes()[0]["route_ref"]
    cli = gateway.executor(ref, owner="rocko")

    def observe():
        rows = _model_route_statuses(gateway.route_statuses())
        assert sum(row["active_invocation_count"] for row in rows.values()) == 1
        assert rows[ref]["active_calls"] == [{"owner": "rocko", "purpose": "chat reply",
                                              "route_ref": ref, "model": cli.model_key}]

    with gateway.master_turn(cli, "rocko"):
        observe()
        if session == "native":
            def job(adapter, cancel):
                observe()
                return SimpleNamespace(ok=True)
            cli.run_job(job, owner="rocko", purpose="chat reply")
        else:
            cli.execute(observe)
            observe()
            cli.execute(observe)
        observe()
    assert not gateway.active_calls()
    status = next(row for row in account.reopen().route_statuses() if row["route_ref"] == ref)
    assert status["account_access"] == "call succeeded" and status["account_access_at_ns"] > 0


def test_master_model_slot_reserved_until_turn_ends(account):
    pool = account.gateway
    first, other = pool.configured_model_routes()[:2]
    ref = first["route_ref"]
    master = pool.executor(ref, owner="rocko")
    helper = pool.executor(ref, owner="helper")
    sibling = pool.executor(other["route_ref"], owner="helper")
    configure(pool, account=account.transport, capacity=2)
    configure(pool, route_id=master.row["id"], model_slots=1)
    def observe():
        assert _model_route_statuses(pool.route_statuses())[ref]["model_active_count"] == 1
        with pytest.raises(ModelRouteBusy, match="per-model slot"):
            helper.execute(lambda: pytest.fail("helper took the master's slot"))
        assert sibling.execute(lambda: "other model") == "other model"
    with pytest.raises(RuntimeError, match="turn ended"):
        with pool.master_turn(master, "rocko"):
            observe()
            master.execute(observe)
            observe()
            assert not account.reopen().active_calls()
            raise RuntimeError("turn ended")
    assert not pool.active_calls()
    assert helper.execute(lambda: "released") == "released"


@pytest.mark.parametrize("path", ["job", "step"])
def test_success_uses_this_calls_reported_model(account, path):
    pool = account.gateway
    requested, answered = [pool.executor(row["route_ref"]) for row in pool.configured_model_routes()[:2]]
    if path == "job":
        requested.run_job(lambda *_: SimpleNamespace(ok=True, context={"model": answered.model_key}))
    else:
        requested.execute(lambda: SimpleNamespace(observed_model=answered.model_key))
    rows = account.reopen().model_route_display_metadata()
    assert rows[requested.activity_route_ref]["account_access"] == "not checked yet"
    assert rows[answered.activity_route_ref]["account_access"] == "call succeeded"


def test_pinned_selector_records_access_on_catalog_model(account):
    gateway = account.gateway
    ref = gateway.configured_model_routes()[0]["route_ref"]
    cli = gateway.executor(ref)
    pin = {"model_route_ref": ref, "executor": {"model": cli.row["model"]}, "cli_route": cli.pin_record()}
    gateway.request_executor(ref, pin, owner="rocko").execute(lambda: "answered")
    assert account.reopen().model_route_display_metadata()[ref]["account_access"] == "call succeeded"


def test_review_decision_refuses_two_models_of_same_account(tmp_path):
    from .test_orchestration_workflow import _Scenario
    case = _Scenario(tmp_path)
    for adapter, model in [(case.worker, "opus"), (case.reviewer, "sonnet")]:
        adapter.route = replace(adapter.route, provider_id="anthropic.claude-sdk", model=model)
    with pytest.raises(ValueError, match="Both models use the same Claude sign-in"):
        case.create()
    assert not case.worker.requests and not case.reviewer.requests


def test_marking_excludes_specialized_catalog_editions():
    from agent_rocko.account_model_pool import recommended_models
    rows = advertised("codex_cli", ["codex", "codex-spark"])
    rows[1].update(tier="flagship", recommended=True)
    assert recommended_models("codex_cli", rows) == {"codex"}
    rows = advertised("claude_agent_sdk", ["opus", "opus-vision", "claude-ultra"])
    rows[-1].update(purpose="embedding", recommended=True)
    assert recommended_models("claude_agent_sdk", rows) == {"opus"}


def test_approval_resumes_original_catalog_model_after_removal(account, tmp_path, monkeypatch):
    import time
    from agent_rocko import cli_job_runner, harness_bootstrap
    from agent_rocko.cli_job_sandbox import JobSandbox
    from agent_rocko.gateway_cli_routes import portable_adapter
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    from .test_model_route_switching import choose

    a, pool = account, account.gateway
    worker = _ToolExecutor((("", (ModelToolCall("schema", "tool_schema", {"tool_id": "application.fixture.write"}),)),
                            ("", (ModelToolCall("write", "application_fixture_write", {"payload": {"value": 7}}),)),
                            ("Saved.", ())))
    monkeypatch.setattr(harness_bootstrap, "_cli_environment", lambda *args, **kwargs: {"HOME": str(tmp_path)})
    monkeypatch.setattr(harness_bootstrap, "_native_mcp_executable", lambda: None)
    # Exercise the sandbox-present check on every host. A missing bridge keeps approval on AR's mediated loop.
    monkeypatch.setattr(JobSandbox, "available", staticmethod(lambda: True))
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: None)
    dispatched = []
    def adapter(root, row, log):
        cli = portable_adapter(root, row, log)
        monkeypatch.setattr(cli, "_execute", lambda request, **kwargs: worker.execute(request))
        dispatched.append(row["model"])
        return cli
    pool.factory = adapter
    ref = pool.configured_model_routes()[-1]["route_ref"]
    selected = pool.executor(ref).route
    worker.route = selected
    fabric, broker, calls = _mediated_chat_fabric(tmp_path / "chat", worker, provider_slots={PROVIDERS[a.transport]: 2})
    resolver = ProductionModelRouteExecutionResolver(fabric.harness, None)
    resolver.cli_routes = pool
    fabric.model_route_execution_resolver = resolver
    pool.bind_conversations(fabric)
    choose(fabric, ref)
    kwargs = dict(capsule_id="rocko", request_id="account-approval", prompt="Save this value.")
    pause = fabric.chat(**kwargs)
    assert pause["status"] == "waiting_approval"
    pending = pause["pause"]["details"]["tool"]["pending"]
    choose(fabric, None, command="follow-primary")
    a.publish([a.names[0]])
    pool = a.reopen()
    pool.factory = adapter
    resolver.cli_routes = pool
    pool.bind_conversations(fabric)
    assert "no longer listed" in pool.model_route_display_metadata()[ref]["list_note"]
    dispatched.clear()
    fabric.chat_tool_control(capsule_id="rocko", request_id="account-approval", action="approve",
        invocation_id=pending["invocation"]["invocation_id"], expected_invocation_sha256=pending["invocation_sha256"],
        approval_id="approved", approved_by="user", expires_at_ns=time.time_ns()+60_000_000_000)
    from agent_rocko import chat_native_turn
    monkeypatch.setattr(chat_native_turn, "applies", lambda *args: pytest.fail("approval retried native discovery"))
    assert fabric.chat(**kwargs)["status"] == "completed"
    assert dispatched and set(dispatched) == {selected.model}
    assert len(calls) == 1 and len(worker.requests) == 3 and broker.snapshot()["active_count"] == 0
    assert ref not in pool.model_route_display_metadata()


def test_canonical_primary_effort_legacy_row_and_aliases(tmp_path, monkeypatch):
    owner = GatewayCliRoutes(tmp_path, installed=lambda _: True)
    rows = normalize_claude_models([{"value": "opus", "displayName": "Opus", "resolvedModel": "Claude-Opus-5-5"},
        {"value": "CLAUDE-OPUS-5-5", "displayName": "Opus"}, {"value": "claude-sonnet-8", "displayName": "Sonnet"}])
    monkeypatch.setattr(owner.catalog, "snapshot", lambda: {"claude_agent_sdk": {"status": "available", "models": rows}})
    worker = SimpleNamespace(harness_profile="worker", effort_sent="high", route=ModelRoute(
        "anthropic.claude-sdk", "https://account.example", "OPUS", "remote_allowed", native_cli=True))
    owner.bind_primary(worker)
    listed = [r for r in owner.snapshot()["routes"] if r["transport"] == "claude_agent_sdk"]
    assert len(listed) == 2
    sonnet = next(r for r in listed if r["model"] == "claude-sonnet-8")
    assert owner.catalog_alias(PREFIX + "claude") == PREFIX + sonnet["id"]
    ref = owner.harness_catalog_ref(worker)
    assert next(r for r in listed if PREFIX + r["id"] == ref)["reasoning_effort"] == "high"
    with pytest.raises(ValueError, match="Choose another chat model first"):
        owner.configure_setting({"route_id": ref.removeprefix(PREFIX), "enabled": False})


def test_server_read_returns_counted_cli_page(account):
    pool = account.gateway
    account.publish(["model-" + str(i) for i in range(100)])
    manager = SimpleNamespace(snapshot=lambda: {"state": "available"})
    binding = next(b for b in build_server_application_bindings(manager, None, pool, scope_provider=lambda: ())
                   if b.capability_id == "server.read")
    reply = binding.handler(SimpleNamespace(mediated_workload_id="chat"), {})
    page = reply["cli"]
    assert reply["state"] == "available" and page["shown"] == 8 and page["total_models"] >= 100
    assert len(__import__("json").dumps(reply).encode()) < 64 * 1024
    assert service(pool, {"action": "status", "after": page["next_after"]})["models"][0]["id"] > page["next_after"]


def test_inherited_helper_checks_disabled_and_refused_at_dispatch(account):
    owner = account.gateway
    ref = owner.configured_model_routes()[0]["route_ref"]
    selected = owner.executor(ref)
    inherited = SimpleNamespace(route=selected.route, harness_profile="worker", effort_sent="default",
                                context_tokens=32768, timeout_seconds=180)
    inherited.bind_mediated = lambda: SimpleNamespace(route=inherited.route, execute=lambda request, **_: request())
    helper = owner.primary_executor(inherited, owner="worker")
    owner.configure_setting({"route_id": selected.row["id"], "enabled": False})
    assert not owner.harness_available(inherited)
    with pytest.raises(ModelProviderError, match="disabled"):
        helper.execute(lambda: pytest.fail("disabled helper dispatched"))
    owner.configure_setting({"route_id": selected.row["id"], "enabled": True})
    def denied():
        raise ModelProviderError("model_access_refused", "The account may not use this model.")
    with pytest.raises(ModelProviderError):
        selected.execute(denied)
    assert not owner.harness_available(inherited) and owner.harness_available(inherited, recheck=True)
    with pytest.raises(ModelProviderError, match="refused access"):
        helper.execute(lambda: pytest.fail("refused helper dispatched"))


def test_saved_account_default_resolves_to_one_catalog_entry(account):
    pool = account.gateway
    route = ModelRoute(PROVIDERS[account.transport], "https://account.example", "configured-default", "remote_allowed",
                       native_cli=True)
    primary = SimpleNamespace(route=route, effort_sent="high", harness_profile="worker")
    pool.bind_primary(primary)
    ref = pool.harness_catalog_ref(primary)
    assert ref and pool.model_route_display_metadata()[ref]["reasoning_effort"] == "high"
    assert len(pool.configured_model_routes()) == len(account.names)


def test_selected_legacy_alias_keeps_its_model_when_alias_moves(tmp_path, monkeypatch):
    owner = GatewayCliRoutes(tmp_path, installed=lambda _: True)
    def release(canonical):
        models = normalize_claude_models([{"value": "sonnet", "displayName": "Sonnet", "resolvedModel": canonical}])
        monkeypatch.setattr(owner.catalog, "snapshot", lambda: {"claude_agent_sdk": {"status": "available", "models": models}})
        owner._signature = None
    ref = PREFIX + "claude"
    owner.selection_refs = lambda: {"rocko": ref}
    release("claude-sonnet-one")
    original = owner.catalog_alias(ref)
    release("claude-sonnet-two")
    assert owner.catalog_alias(ref) == original
    assert owner.model_route_display_metadata()[original]["list_note"] == "no longer listed by Claude"
    assert {r["resolved_model"] for r in owner.route_statuses() if r["provider_id"] == PROVIDERS["claude_agent_sdk"]} == {
        "claude-sonnet-one", "claude-sonnet-two"}



def test_older_release_base_does_not_make_newer_models_its_editions():
    from agent_rocko.account_model_pool import recommended_models
    # Live-shaped Codex list: an older plain base beside newer named models of other releases.
    rows = advertised("codex_cli", ["gpt-5.5", "gpt-5.6-sol", "gpt-6.2-sol", "gpt-6-luna"])
    for row in rows:
        row["reasoning_efforts"] = ["low", "high", "ultra"]
    rows[0]["reasoning_efforts"] = ["low", "high", "xhigh"]
    assert recommended_models("codex_cli", rows) == set()
    # A named edition of the same release is still an edition of its listed base.
    rows = advertised("codex_cli", ["gpt-5.5", "gpt-5.5-sol"])
    assert recommended_models("codex_cli", rows) == {"gpt-5.5"}


def test_pool_names_each_models_efforts_and_refuses_an_unlisted_one(tmp_path, monkeypatch):
    owner = GatewayCliRoutes(tmp_path, installed=lambda _: True)
    rows = advertised("codex_cli", ["gpt-5.5", "gpt-6-luna"])
    rows[0].update(reasoning_efforts=["xhigh"], default_reasoning_effort="xhigh")
    rows[1].update(reasoning_efforts=["low", "max"], default_reasoning_effort="low")
    monkeypatch.setattr(owner.catalog, "snapshot", lambda: {"codex_cli": {"status": "available", "models": rows}})
    def codex():
        return {r["model"]: r for r in owner.snapshot()["routes"] if r["transport"] == "codex_cli"}
    ids = {model: row["id"] for model, row in codex().items()}
    page = {r["id"]: r for r in service(owner, {"action": "status", "after": ""})["models"]}
    assert page[ids["gpt-5.5"]]["reasoning_efforts"] == ["xhigh"]
    assert page[ids["gpt-6-luna"]]["reasoning_efforts"] == ["low", "max"]
    with pytest.raises(ValueError, match="gpt-5.5 supports reasoning effort xhigh or default, not ultra"):
        owner.configure_setting({"route_id": ids["gpt-5.5"], "changes": {"reasoning_effort": "ultra"}})
    owner.configure_setting({"route_id": ids["gpt-6-luna"], "changes": {"reasoning_effort": "max"}})
    owner.configure_setting({"route_id": ids["gpt-5.5"], "changes": {"reasoning_effort": "default"}})
    assert {m: r["reasoning_effort"] for m, r in codex().items()} == {"gpt-5.5": "default", "gpt-6-luna": "max"}
    form = owner.snapshot()["routes"]
    with pytest.raises(ValueError, match="gpt-6-luna supports reasoning effort low, max"):
        owner.configure([dict(r, reasoning_effort="ultra") if r["model"] == "gpt-6-luna" else r for r in form])
    # An unchanged level, or a model whose catalog lists no named levels, keeps today's behaviour.
    owner.configure(form)
    rows[1].update(reasoning_efforts=["default"], default_reasoning_effort="default")
    owner._signature = None
    owner.configure_setting({"route_id": ids["gpt-6-luna"], "changes": {"reasoning_effort": "ultra"}})
    assert codex()["gpt-6-luna"]["reasoning_effort"] == "ultra"


def test_recommended_models_tolerates_missing_reasoning_efforts():
    from agent_rocko.account_model_pool import recommended_models
    models = [
        {"model": "codex-alpha", "display_name": "Codex Alpha"},
        {"model": "codex-beta", "display_name": "Codex Beta", "reasoning_efforts": ["high"]},
    ]
    assert recommended_models("codex_cli", models) == {"codex-beta"}
