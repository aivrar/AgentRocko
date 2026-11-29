"""Source224: new agents are spread across the connected CLI logins by one rule, with the person's settings."""
from types import SimpleNamespace as NS

import pytest

from agent_rocko import cli_route_spread as spread
from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment

CODEX, GROK, CLAUDE = 'openai.codex-cli', 'xai.grok-cli', 'anthropic.claude-sdk'
ROUTES = {'model-route:cli/codex': CODEX, 'model-route:cli/grok': GROK, 'model-route:cli/claude': CLAUDE}


def _routes(context=131072):
    return [{'route_ref': ref, 'provider_id': p, 'model': 'm', 'privacy': 'remote_allowed', 'transport': 'portable_cli',
             'supported_roles': ['worker', 'reviewer', 'orchestrator'], 'capacity': 1, 'context_tokens': context}
            for ref, p in ROUTES.items()]


def _statuses(busy=()):
    return [{'route_ref': ref, 'provider_id': p, 'published': True, 'active_health': None, 'queueing_enabled': True,
             'queued_invocation_count': 0, 'available_capacity': 0 if p in busy else 1, 'context_tokens': 131072}
            for ref, p in ROUTES.items()]


def _capsule(capsule_id, kind, at, route=None, parent='owner'):
    return NS(capsule_id=capsule_id, capsule_kind=kind, created_at_ns=at, model_route_ref=route, parent_capsule_id=parent)


RUNTIME = NS(worker=NS(route=NS(provider_id=CODEX)), reviewer=NS(route=NS(provider_id=CODEX)))


@pytest.fixture(autouse=True)
def _nothing_cooling(monkeypatch):
    monkeypatch.setattr(spread, 'cooling_left', lambda provider, model=None: 0)  # Source332a review F2: a route's model too.


def choose(capsules, *, role='worker', busy=(), last=frozenset(), routes=None, runtime=RUNTIME, parent=None):
    return spread.choose(role=role, routes=_routes() if routes is None else routes, statuses=_statuses(busy),
                         capsules=capsules, runtime=runtime, parent_capsule_id=parent, last=last)


def test_the_login_given_out_least_recently_gets_the_new_agent():
    agents = [_capsule('a', 'worker', 30), _capsule('b', 'worker', 10, 'model-route:cli/grok')]
    assert choose(agents) == 'model-route:cli/claude'  # Never given out.
    agents.append(_capsule('c', 'worker', 40, 'model-route:cli/claude'))
    assert choose(agents) == 'model-route:cli/grok'  # Given out longest ago.
    agents.append(_capsule('d', 'reviewer', 50, 'model-route:cli/grok'))
    assert choose(agents) is None  # Now the default's login (codex, 30) is the oldest: inherit it, as before.


def test_the_fixed_default_ref_counts_as_the_defaults_login():
    agents = [_capsule('a', 'worker', 30, 'model-route:worker'), _capsule('b', 'worker', 20, 'model-route:cli/grok'),
              _capsule('c', 'worker', 10, 'model-route:cli/claude')]
    assert choose(agents) == 'model-route:cli/claude'  # Codex was given out at 30 by its fixed name.


def test_a_busy_or_cooling_login_is_passed_over(monkeypatch):
    agents = [_capsule('a', 'worker', 30)]
    assert choose(agents, busy={CLAUDE}) == 'model-route:cli/grok'
    monkeypatch.setattr(spread, 'cooling_left', lambda provider, model=None: 60 if provider == GROK else 0)
    assert choose(agents, busy={CLAUDE}) is None  # Nothing else free: the default.


def test_logins_saved_for_last_come_after_the_rest():
    agents = [_capsule('a', 'worker', 30), _capsule('b', 'worker', 20, 'model-route:cli/grok')]
    assert choose(agents, last={CLAUDE}) == 'model-route:cli/grok'
    assert choose(agents, last={CLAUDE, GROK}) is None  # The default comes before the saved ones.
    assert choose(agents, last={CODEX}) == 'model-route:cli/claude'
    assert choose(agents, last={CODEX}, busy={CLAUDE, GROK}) is None  # Saved for last is still used when needed.


def test_a_reviewer_avoids_its_workers_login():
    agents = [_capsule('w', 'worker', 30, 'model-route:cli/claude', parent='p'),
              _capsule('old', 'worker', 40, 'model-route:cli/grok', parent='q'), _capsule('x', 'worker', 50)]
    assert choose(agents, role='reviewer', parent='p') == 'model-route:cli/grok'  # Claude is older, but it's p's worker.
    assert choose(agents, role='reviewer', parent='q') == 'model-route:cli/claude'
    assert choose(agents, role='reviewer', parent='z') == 'model-route:cli/claude'  # No worker there: oldest wins.


def test_small_contexts_and_non_cli_defaults_are_left_alone():
    assert choose([_capsule('a', 'worker', 30)], routes=_routes(context=16384)) is None
    api = NS(worker=NS(route=NS(provider_id='deepseek')), reviewer=None)
    assert choose([_capsule('a', 'worker', 30)], runtime=api) is None  # The person's default isn't a CLI login.
    assert choose([], role='orchestrator') is None


def test_a_login_smaller_than_the_defaults_window_is_still_a_choice_above_the_floor():  # Source276 (was 225)
    agents = [_capsule('a', 'worker', 30)]
    big = NS(worker=NS(route=NS(provider_id=CODEX), context_tokens=1_000_000), reviewer=None)
    assert choose(agents, runtime=big) == 'model-route:cli/grok'  # an automatic default at 1M doesn't stop spreading
    assert choose(agents, runtime=big, routes=_routes(context=16384)) is None  # below the 32768 floor


def _fabric(capsules, *, routes=None):
    resolver = NS(configured_model_routes=lambda: _routes() if routes is None else routes,
                  route_statuses=lambda: _statuses())
    return NS(agent_graph=NS(snapshot=lambda: NS(capsules=capsules)), harness=NS(runtime=RUNTIME),
              model_route_execution_resolver=resolver)


def test_a_new_agent_gets_a_route_and_a_replay_keeps_its_own(monkeypatch):
    monkeypatch.delenv(spread.SPREAD_ENV, raising=False)
    monkeypatch.setenv(spread.SAVE_FOR_LAST_ENV, CLAUDE)
    fabric = _fabric([_capsule('a', 'worker', 30)])
    assert spread.route_for_new_agent(fabric, {'capsule_id': 'n', 'capsule_kind': 'worker'}) == 'model-route:cli/grok'
    kept = _fabric([_capsule('n', 'worker', 30, 'model-route:cli/claude')])
    assert spread.route_for_new_agent(kept, {'capsule_id': 'n', 'capsule_kind': 'worker'}) == 'model-route:cli/claude'
    assert spread.route_for_new_agent(fabric, {'capsule_id': 'n', 'capsule_kind': 'sub_orchestrator'}) is None
    monkeypatch.setenv(spread.SPREAD_ENV, '0')
    assert spread.route_for_new_agent(fabric, {'capsule_id': 'n', 'capsule_kind': 'worker'}) is None


def test_saved_for_last_is_read_live_so_a_saved_change_needs_no_restart(tmp_path, monkeypatch):
    # Trial run 3: the saved list changed after a restart, but new agents still used the start-up list (Source299).
    import json
    from pathlib import Path
    from agent_rocko.harness_settings import STATUS_ENV, HarnessSettingsStore
    monkeypatch.delenv(spread.SPREAD_ENV, raising=False)
    monkeypatch.setenv(spread.SAVE_FOR_LAST_ENV, CLAUDE)  # What AR started with.
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": []}))
    HarnessSettingsStore(tmp_path).save({**defaults(), "cli_save_for_last": [GROK]}, expected_revision=0,
                                        command_id="last", actor_id="user")
    fabric = _fabric([_capsule('a', 'worker', 30)])
    fabric.workspace_experiments = NS(database_path=Path(tmp_path) / "workspaces" / "experiments.sqlite3")
    assert spread.saved_for_last(fabric) == {GROK}
    # Grok saved for last now, so the free login least recently given is Claude, not Grok.
    assert spread.route_for_new_agent(fabric, {'capsule_id': 'n', 'capsule_kind': 'worker'}) == 'model-route:cli/claude'
    # A start-up override of the setting still wins; an unreadable store keeps the start-up value.
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": ["cli_save_for_last"]}))
    assert spread.saved_for_last(fabric) == {CLAUDE}
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": []}))
    fabric.workspace_experiments = NS()  # No store to read.
    assert spread.saved_for_last(fabric) == {CLAUDE}


def test_an_unreadable_route_list_keeps_the_default():
    def broken():
        raise RuntimeError('route owner unavailable')
    fabric = _fabric([])
    fabric.model_route_execution_resolver.route_statuses = broken
    rows = []
    fabric._emit = lambda **row: rows.append(row)
    assert spread.route_for_new_agent(fabric, {'capsule_id': 'n', 'capsule_kind': 'worker'}) is None
    assert [(r['event_type'], r['details']) for r in rows] == [  # Source226: the fallback leaves a trace.
        ('orchestrator.route_spread.fallback', {'role': 'worker', 'error_type': 'RuntimeError'})]


@pytest.mark.parametrize('asked', [None, 'model-route:worker'])  # Source262: the fixed default ref by name too.
def test_the_real_create_action_saves_a_spread_route_and_a_replay_keeps_it(tmp_path, monkeypatch, asked):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_services import _registry
    from .test_orchestration_workflow_runtime import _clear
    monkeypatch.delenv(spread.SPREAD_ENV, raising=False)
    monkeypatch.delenv(spread.SAVE_FOR_LAST_ENV, raising=False)
    scenario = _Scenario(tmp_path, mode='approved')
    registry = _registry(scenario)
    # The fixture's default worker is an API stand-in; here the person's default is a CLI login.
    monkeypatch.setattr(spread, '_default_provider', lambda runtime, role: CODEX)
    scenario.fabric.model_route_execution_resolver = NS(configured_model_routes=_routes, route_statuses=_statuses,
                                                        resolve=lambda *args, **kwargs: None)
    context = ApplicationServiceContext('spread-create', ApplicationPrincipal.internal('user', ('orchestrators:manage',)))
    body = dict(action='create', capsule_id='spread-worker', capsule_kind='worker', parent_capsule_id='rocko',
                name='Spread worker', objective='Read the supplied copy.', capability_ids=['workspaces.read'],
                origin='delegated', isolation_level='logical', project_ids=[], can_create_children=False,
                max_descendant_depth=0, command_id='spread-worker-created')
    if asked is not None:
        body['model_route_ref'] = asked
    created = registry.invoke('orchestrators.manage', context, body)
    assert created.status == 200, created.error_message
    capsule = next(c for c in scenario.fabric.agent_graph.snapshot().capsules if c.capsule_id == 'spread-worker')
    assert capsule.model_route_ref in {'model-route:cli/grok', 'model-route:cli/claude'}  # Not the default's login.
    before = scenario.fabric.agent_graph.snapshot()
    replay = registry.invoke('orchestrators.manage', context, body)
    assert replay.status == 200, replay.error_message
    assert scenario.fabric.agent_graph.snapshot() == before  # The same agent, on the same route.
    _clear(scenario.broker)


def test_a_fixed_ref_for_another_role_or_with_nothing_free_stays_as_asked(tmp_path, monkeypatch):
    """Source262: only the agent's own role default is spread; a cross-role fixed ref is a real choice. With every
    other login busy the agent keeps the fixed ref it asked for (the default login), never an exact route it didn't."""
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_services import _registry
    from .test_orchestration_workflow_runtime import _clear
    monkeypatch.delenv(spread.SPREAD_ENV, raising=False)
    monkeypatch.delenv(spread.SAVE_FOR_LAST_ENV, raising=False)
    scenario = _Scenario(tmp_path, mode='approved')
    registry = _registry(scenario)
    monkeypatch.setattr(spread, '_default_provider', lambda runtime, role: CODEX)
    busy = {'all': False}
    scenario.fabric.model_route_execution_resolver = NS(
        configured_model_routes=_routes, route_statuses=lambda: _statuses((GROK, CLAUDE) if busy['all'] else ()),
        resolve=lambda *args, **kwargs: None)  # The fixed-ref path only checks the resolver is there.
    context = ApplicationServiceContext('spread-create', ApplicationPrincipal.internal('user', ('orchestrators:manage',)))

    def create(capsule_id, asked):
        body = dict(action='create', capsule_id=capsule_id, capsule_kind='worker', parent_capsule_id='rocko',
                    name='Fixed worker', objective='Read the supplied copy.', capability_ids=['workspaces.read'],
                    origin='delegated', isolation_level='logical', project_ids=[], can_create_children=False,
                    max_descendant_depth=0, command_id=capsule_id + '-created', model_route_ref=asked)
        created = registry.invoke('orchestrators.manage', context, body)
        assert created.status == 200, created.error_message
        return next(c for c in scenario.fabric.agent_graph.snapshot().capsules if c.capsule_id == capsule_id)

    if getattr(scenario.fabric.harness.runtime, 'reviewer', None) is not None:
        assert create('cross-role', 'model-route:reviewer').model_route_ref == 'model-route:reviewer'
    busy['all'] = True
    assert create('nothing-free', 'model-route:worker').model_route_ref == 'model-route:worker'
    _clear(scenario.broker)


def test_the_settings_save_and_export():
    saved = normalize_settings({**defaults(), 'spread_cli_work': False, 'cli_save_for_last': [CODEX, CODEX]})
    assert saved['spread_cli_work'] is False and saved['cli_save_for_last'] == [CODEX]
    exported = startup_environment({'revision': 1, 'sha256': 'x', 'settings': saved}, {})
    assert exported[spread.SPREAD_ENV] == '0' and exported[spread.SAVE_FOR_LAST_ENV] == CODEX
    on = startup_environment({'revision': 1, 'sha256': 'x', 'settings': {**defaults(), 'spread_cli_work': True}}, {})
    assert spread.SPREAD_ENV not in on  # On is the default: nothing exported.
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), 'spread_cli_work': 'yes'})


def test_new_work_goes_to_another_free_login_when_claude_is_near_its_limit(monkeypatch):
    # Source332a review F11 (the user's yes): Claude said allowed_warning for a limit whose reset is ahead, so a new
    # worker goes to another free CLI login first, even one given out more recently.
    import time
    from agent_rocko import account_facts
    claude_default = NS(worker=NS(route=NS(provider_id=CLAUDE, model='m')), reviewer=NS(route=NS(provider_id=CLAUDE)))
    agents = [_capsule('a', 'worker', 10, 'model-route:cli/grok'), _capsule('b', 'worker', 20, 'model-route:cli/codex')]
    assert choose(agents, runtime=claude_default) is None  # Nothing known: the default (Claude, never given) keeps it.
    account_facts.note_limit(CLAUDE, {'status': 'allowed_warning', 'rate_limit_type': 'five_hour',
                                      'resets_at': int(time.time()) + 3600, 'utilization': 0.9})
    assert choose(agents, runtime=claude_default) == 'model-route:cli/grok'
    assert choose(agents, runtime=claude_default, busy={GROK, CODEX}) is None  # Nothing else free: Claude still works.
    monkeypatch.setenv(spread.AVOID_NEAR_LIMIT_ENV, '0')
    assert choose(agents, runtime=claude_default) is None  # The setting turns it off.


def test_a_route_whose_model_is_held_is_passed_over(monkeypatch):
    # Source332a review F2: the spread reads a route's model's own mark with its login's.
    held = []
    monkeypatch.setattr(spread, 'cooling_left', lambda provider, model=None: 60 if (provider, model) in held else 0)
    agents = [_capsule('a', 'worker', 10, 'model-route:cli/grok'), _capsule('b', 'worker', 30)]  # b: the default, codex.
    assert choose(agents) == 'model-route:cli/claude'  # Never given out.
    held.append((CLAUDE, 'm'))
    assert choose(agents) == 'model-route:cli/grok'


def test_reviewer_with_unset_default_spreads_to_independent_cli_pool_route():
    claude_only_worker = NS(worker=NS(route=NS(provider_id=CLAUDE, model='m')), reviewer=None)
    claude_codex_routes = [row for row in _routes() if row['provider_id'] in {CLAUDE, CODEX}]
    agents = [_capsule('w', 'worker', 30, parent='p')]  # Inherits worker default (Claude).
    assert choose(agents, role='reviewer', parent='p', routes=claude_codex_routes,
                  runtime=claude_only_worker) == 'model-route:cli/codex'
    # Non-reviewer worker with unset default remains unchanged (None).
    assert choose(agents, role='worker', routes=claude_codex_routes,
                  runtime=NS(worker=None, reviewer=None)) is None
    # If no independent pool route exists, returns None cleanly.
    only_claude_route = [row for row in _routes() if row['provider_id'] == CLAUDE]
    assert choose(agents, role='reviewer', parent='p', routes=only_claude_route,
                  runtime=claude_only_worker) is None
