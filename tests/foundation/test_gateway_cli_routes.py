import json
import threading

import pytest

from agent_rocko.gateway_cli_routes import GatewayCliRoutes, default_routes, normalize_routes
from agent_rocko.model_provider import ModelProviderError, ModelRouteBusy
from agent_rocko.provider_failure_receipts import capture_provider_failure
from agent_rocko.native_cli_provider import NativeProcessModelExecutor


def test_all_installed_cli_choices_publish_independently_and_keep_profile_capacity(tmp_path):
    entered, release = threading.Event(), threading.Event()
    observed = []
    class Adapter:
        route = object()
        context_tokens = 32768
        process_group_recovery_supported = True
        def execute(self, request, **kwargs):
            entered.set()
            assert release.wait(3)
            return "answer"
        def execute_with_process_observer(self, request, **kwargs):
            observed.append(kwargs["process_observer"])
            return self.execute(request, **kwargs)
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: Adapter())
    assert len(owner.configured_model_routes()) == 4
    rows = default_routes()
    rows[0] = dict(rows[0], capacity=1)  # cap1: a saved 1, so the shared login's one slot is held (automatic starts at 2).
    rows.append(dict(rows[0], id="codex-second-model", model="different-model"))
    owner.configure(rows)
    one = owner.executor("model-route:cli/codex")
    two = owner.executor("model-route:cli/codex-second-model")
    assert isinstance(one, NativeProcessModelExecutor)
    observer = object()
    thread = threading.Thread(target=lambda: one.execute_with_process_observer(None, process_observer=observer))
    thread.start()
    try:
        assert entered.wait(2)
        with pytest.raises(ModelRouteBusy, match="capacity") as busy:
            two.execute(None)
        assert capture_provider_failure(busy.value)['category'] == 'route'
        with pytest.raises(ModelProviderError):
            owner.configure(rows[:-1])
        assert next(r for r in owner.route_statuses() if r["route_ref"] == "model-route:cli/codex-second-model")["available_capacity"] == 0
        metadata = owner.model_route_display_metadata()
        assert metadata['model-route:cli/codex']['capacity_group'] == metadata['model-route:cli/codex-second-model']['capacity_group']
        assert metadata['model-route:cli/codex']['capacity_group'] != metadata['model-route:cli/grok']['capacity_group']
    finally:
        release.set(); thread.join(3)
    assert observed == [observer]
    assert two.execute(None) == "answer"
    assert all(r["active_invocation_count"] == 0 for r in owner.route_statuses())
    # A selected executor cannot run after its exact configuration changes.
    owner.configure([dict(rows[0], model="replacement")])
    with pytest.raises(ModelProviderError) as caught:
        one.execute(None)
    assert caught.value.code == "model_configuration_changed"
    owner.stop()
    assert owner.configured_model_routes() == []


@pytest.mark.parametrize("installed", [False, True])
def test_public_fleet_status_accepts_real_cli_routes_without_starting_adapters(tmp_path, installed):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from agent_rocko.optional_components import OptionalComponentStateAuthority

    def forbidden(*args):
        raise AssertionError("Fleet status must not create an adapter or start a CLI")
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: installed, adapter_factory=forbidden)
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.cli_routes = owner
    authority = OptionalComponentStateAuthority(tmp_path / "components")
    fleet = next(binding for binding in build_component_application_service_bindings(
        authority, model_route_resolver=resolver) if binding.capability_id == "models.fleet")
    result = fleet.handler(ApplicationServiceContext("cli-status",
        ApplicationPrincipal.internal("test", ("models:read",))), {"action": "status"})
    routes = result["configured_model_routes"]
    assert result["model_route_status_count"] == 4
    assert len(routes) == (4 if installed else 0)
    for row in routes:
        assert row["route_status_kind"] == "portable_cli"
        # cap1: automatic capacity starts at 2 on a live-bound login (Codex, Claude), 1 on a copied one (Grok, Antigravity).
        assert row["active_invocation_count"] == 0 and row["available_capacity"] == (
            1 if row["route_ref"] in {"model-route:cli/grok", "model-route:cli/antigravity"} else 2)
        assert row["health_state"] == "not_observed" and row["worker_generation"] is None
        assert row["queued_invocation_count"] == 0 and row["queueing_enabled"] is True
    assert result["executes_commands"] is False and result["mutates_state"] is False
    context = ApplicationServiceContext("cli-team-reads",
        ApplicationPrincipal.internal("test", ("models:read",)))
    catalog = fleet.handler(context, {"action":"team_catalog"})
    assert catalog["team_spec_count"] > 0
    plan = fleet.handler(context, {"action":"team_plan",
        "team_spec_ref":"general.quality-gated@1.0.0", "team_name":"CLI compatibility", "role_bindings":[]})
    assert plan["status"] == "blocked" and plan["mutates_state"] is False
    assert owner._adapters == {}
    owner.stop()


def test_the_claude_default_publishes_the_model_it_runs_and_other_defaults_stay_unknown(tmp_path, monkeypatch):
    import agent_rocko.claude_sdk_provider as claude_sdk_provider  # Source229
    import agent_rocko.harness_bootstrap as harness_bootstrap
    from agent_rocko.gateway_cli_routes import portable_adapter
    built = {}

    class Recorder:
        def __init__(self, *, model, **kwargs):
            built["model"] = model

        def bind_mediated(self):
            return self
    monkeypatch.setattr(claude_sdk_provider, "ClaudeSdkModelAdapter", Recorder)
    monkeypatch.setattr(harness_bootstrap, "_cli_environment", lambda *args, **kwargs: {})
    monkeypatch.setattr(harness_bootstrap, "_native_mcp_executable", lambda: None)
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True)
    models = {r["route_ref"]: r["model"] for r in owner.configured_model_routes()}
    assert models == {"model-route:cli/codex": "configured-default", "model-route:cli/grok": "configured-default",
                      "model-route:cli/claude": "sonnet", "model-route:cli/antigravity": "configured-default"}
    names = {ref: m["display_name"] for ref, m in owner.model_route_display_metadata().items()}
    assert names["model-route:cli/claude"] == "Claude \u00b7 sonnet" and names["model-route:cli/grok"] == "Grok \u00b7 default model"
    portable_adapter(tmp_path, default_routes()[2])
    assert built["model"] == models["model-route:cli/claude"], "the published model is the one the adapter runs"
    assert owner.snapshot()["routes"][2]["model"] == "configured-default", "the saved setting is unchanged"


def test_uninstalled_cli_is_not_advertised_and_configuration_is_portable(tmp_path):
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: t == "grok_cli")
    assert [r["route_ref"] for r in owner.configured_model_routes()] == ["model-route:cli/grok"]
    owner.configure([dict(default_routes()[1], model="exact-model")])
    reopened = GatewayCliRoutes(tmp_path, installed=lambda t: True)
    assert reopened.snapshot()["routes"][0]["model"] == "exact-model"
    assert "executable" not in reopened.snapshot()["routes"][0]
    with pytest.raises(ValueError):
        normalize_routes([dict(default_routes()[0], executable="anything")], tmp_path)
    with pytest.raises(ValueError):
        normalize_routes([default_routes()[0], dict(default_routes()[0], id="other", capacity=2)], tmp_path)


def test_native_cli_review_binding_fails_closed_when_adapter_cannot_enforce_it(tmp_path):
    class Adapter:
        route = object()
    owner = GatewayCliRoutes(tmp_path, installed=lambda _: True, adapter_factory=lambda *args: Adapter())
    with pytest.raises(ModelProviderError) as caught:
        owner.executor('model-route:cli/grok').bind_review_contract('orchestration.v2')
    assert caught.value.code == 'review_contract_unavailable'


class _BlockingAdapter:
    route = object()
    context_tokens = 32768
    process_group_recovery_supported = True

    def __init__(self, entered, release):
        self.entered, self.release = entered, release

    def execute(self, request, **kwargs):
        self.entered.set()
        assert self.release.wait(3)
        return "answer"


def _profile_pair(index, name):
    base = default_routes()[index]
    return [base, dict(base, id=name, profile="reviewer", model="review-model")]


def _hold_first_then_probe_second(owner, first_ref, second_ref, entered, release):
    one, two = owner.executor(first_ref), owner.executor(second_ref)
    thread = threading.Thread(target=lambda: one.execute(None))
    thread.start()
    try:
        assert entered.wait(2)
        with pytest.raises(ModelRouteBusy):
            two.execute(None)
        return {r["route_ref"]: r["available_capacity"] for r in owner.route_statuses()}
    finally:
        release.set()
        thread.join(3)


@pytest.fixture
def no_role_roots(monkeypatch):
    for name in ("AR_HARNESS_WORKER_CLI_ROOT", "AR_HARNESS_REVIEWER_CLI_ROOT"):
        monkeypatch.delenv(name, raising=False)


def test_claude_profiles_share_one_login_by_default_so_they_share_one_counter(tmp_path, no_role_roots):
    entered, release = threading.Event(), threading.Event()
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True,
                             adapter_factory=lambda *args: _BlockingAdapter(entered, release))
    owner.configure([dict(row, capacity=1) for row in _profile_pair(2, "claude-review")])  # cap1: one slot to hold.
    metadata = owner.model_route_display_metadata()
    assert metadata["model-route:cli/claude"]["capacity_group"] == metadata["model-route:cli/claude-review"]["capacity_group"]
    available = _hold_first_then_probe_second(
        owner, "model-route:cli/claude", "model-route:cli/claude-review", entered, release)
    assert available == {"model-route:cli/claude": 0, "model-route:cli/claude-review": 0}
    assert all(r["active_invocation_count"] == 0 for r in owner.route_statuses())


def test_grok_profiles_with_separate_default_logins_stay_independent(tmp_path, no_role_roots):
    entered, release = threading.Event(), threading.Event()
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True,
                             adapter_factory=lambda *args: _BlockingAdapter(entered, release))
    owner.configure(_profile_pair(1, "grok-review"))
    metadata = owner.model_route_display_metadata()
    assert metadata["model-route:cli/grok"]["capacity_group"] != metadata["model-route:cli/grok-review"]["capacity_group"]
    one, two = owner.executor("model-route:cli/grok"), owner.executor("model-route:cli/grok-review")
    thread = threading.Thread(target=lambda: one.execute(None))
    thread.start()
    try:
        assert entered.wait(2)
        statuses = {r["route_ref"]: r["available_capacity"] for r in owner.route_statuses()}
        assert statuses == {"model-route:cli/grok": 0, "model-route:cli/grok-review": 1}
    finally:
        release.set()
        thread.join(3)
    assert two.execute(None) == "answer"


@pytest.mark.parametrize("spelling", ["exact", "dotdot"])
def test_one_role_root_override_aliasing_the_other_profile_shares_its_counter(
        tmp_path, monkeypatch, no_role_roots, spelling):
    worker_root = tmp_path / "harness/native-cli/worker"
    alias = worker_root if spelling == "exact" else tmp_path / "harness/native-cli/reviewer/../worker"
    monkeypatch.setenv("AR_HARNESS_REVIEWER_CLI_ROOT", str(alias))
    entered, release = threading.Event(), threading.Event()
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True,
                             adapter_factory=lambda *args: _BlockingAdapter(entered, release))
    owner.configure(_profile_pair(1, "grok-review"))
    metadata = owner.model_route_display_metadata()
    assert metadata["model-route:cli/grok"]["capacity_group"] == metadata["model-route:cli/grok-review"]["capacity_group"]
    available = _hold_first_then_probe_second(
        owner, "model-route:cli/grok", "model-route:cli/grok-review", entered, release)
    assert available == {"model-route:cli/grok": 0, "model-route:cli/grok-review": 0}


def test_symlinked_login_root_resolves_to_the_same_login(tmp_path, monkeypatch, no_role_roots):
    real = tmp_path / "harness/native-cli/worker"
    real.mkdir(parents=True)
    link = tmp_path / "reviewer-link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are unavailable here")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_CLI_ROOT", str(link))
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    owner.configure(_profile_pair(1, "grok-review"))
    metadata = owner.model_route_display_metadata()
    assert metadata["model-route:cli/grok"]["capacity_group"] == metadata["model-route:cli/grok-review"]["capacity_group"]


def test_capacity_must_agree_across_profiles_that_share_a_login(tmp_path, no_role_roots):
    rows = _profile_pair(2, "claude-review")
    rows[1]["capacity"] = 2
    with pytest.raises(ValueError, match="share the same capacity"):
        normalize_routes(rows, tmp_path)
    # Loading keeps every route and runs the shared login at the lowest capacity.
    assert [r["capacity"] for r in normalize_routes(rows, tmp_path, clamp=True)] == [1, 1]
    assert rows[1]["capacity"] == 2  # the caller's rows are not modified
    # Separate Grok logins keep separate capacities.
    grok = _profile_pair(1, "grok-review")
    grok[1]["capacity"] = 2
    assert normalize_routes(grok, tmp_path) == grok
    assert normalize_routes(grok, tmp_path, clamp=True) == grok


def test_saved_routes_with_unequal_shared_login_capacity_still_load_clamped(tmp_path, no_role_roots):
    saved = default_routes() + [dict(default_routes()[2], id="claude-review", model="review-model", profile="reviewer", capacity=2)]
    path = tmp_path / "gateway/cli-routes.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(saved), encoding="utf-8")
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    # No route is lost: the Claude conflict must not take Codex, Grok or Antigravity with it.
    assert [r["id"] for r in owner.snapshot()["routes"]] == ["codex", "grok", "claude", "antigravity", "claude-review"]
    assert [r["capacity"] for r in owner.snapshot()["routes"] if r["id"].startswith("claude")] == [1, 1]
    notice = owner.snapshot()["configuration_error"]
    assert "claude-review" in notice and "claude," not in notice and len(notice) <= 512
    for status in owner.route_statuses():
        assert status["active_invocation_count"] + status["available_capacity"] == status["capacity"]
    assert len(owner.configured_model_routes()) == 5
    # Saving the same conflict is refused and leaves the file as it was; matching capacities clear the notice.
    with pytest.raises(ValueError, match="share the same capacity"):
        owner.configure(saved)
    assert json.loads(path.read_text(encoding="utf-8")) == saved
    fixed = [dict(r, capacity=1) for r in saved]
    assert owner.configure(fixed)["configuration_error"] is None


def test_more_than_five_clamped_routes_keep_the_notice_within_its_contract_limit(tmp_path, no_role_roots):
    base = default_routes()[2]
    saved = [dict(base, id=f"claude-{'x' * 50}-{n}", capacity=1 + n % 2) for n in range(12)]
    path = tmp_path / "gateway/cli-routes.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(saved), encoding="utf-8")
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    notice = owner.snapshot()["configuration_error"]
    assert "and 1 more" in notice and len(notice) <= 512


def test_guided_sign_in_clears_stale_provider_route_cooling_lockout(tmp_path, no_role_roots, monkeypatch):
    from agent_rocko import model_route_cooling

    monkeypatch.setattr(model_route_cooling, "_path", None)
    monkeypatch.setattr(model_route_cooling, "_seen", None)
    monkeypatch.setattr(model_route_cooling, "_rows", {})
    monkeypatch.setattr(model_route_cooling, "_unsaved", [])
    model_route_cooling.use_path(tmp_path / "harness" / "route-state.json")
    model_route_cooling.mark_out("anthropic.claude-sdk", reason="account")
    assert model_route_cooling.left("anthropic.claude-sdk") > 0
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: None)
    owner.signed_in("claude_agent_sdk", "worker")
    assert model_route_cooling.left("anthropic.claude-sdk") == 0
