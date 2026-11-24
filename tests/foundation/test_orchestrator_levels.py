"""perm-levels: a named permission level per orchestrator, kept in the saved harness settings."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko import orchestrator_levels as levels
from agent_rocko.harness_settings import HarnessSettingsStore, defaults, normalize_settings
from agent_rocko.mediated_tool_contracts import MediatedToolGrantRefused, MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization, validate_execution_policy
from agent_rocko.task_workspace_authorization import TaskApprovalRouter
from .test_orchestration_workflow_runtime import _clear
from .test_task_execution_authorization import PROMPT, USER, invocation, task  # noqa: F401 - the fixture
from .test_workflow_task_requirements import create_from_user


def _save(scenario, **fields):
    store = HarnessSettingsStore(scenario.fabric.state_root)
    current = store.snapshot()
    settings = {**current['settings'], **fields}
    store.save(settings, expected_revision=current['revision'], command_id=f"levels-{current['revision']}",
               actor_id='user')
    return store.snapshot()


def _grant(authority, level, sent):
    """The grant the chat send makes for this level from what the page sent (orchestrator_levels.policy_for)."""
    options = sent if level is None else levels.policy_for(level, sent)
    return authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT, options=options)


def _run_worker(scenario, runtime, check):
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            seen.append(check(document))
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
    return seen


def test_saved_fields_are_checked():
    value = normalize_settings({**defaults(), 'orchestrator_levels': {'rocko': 'ask', 'sub-1': 'full_auto'},
                                'orchestrator_level_default': 'read_only', 'ask_before_raising_level': True})
    assert value['orchestrator_levels'] == {'rocko': 'ask', 'sub-1': 'full_auto'}
    for bad in ({'orchestrator_levels': {'rocko': 'never_asks'}}, {'orchestrator_levels': {'bad id': 'ask'}},
                {'orchestrator_levels': ['rocko']}, {'orchestrator_level_default': 'auto'},
                {'ask_before_raising_level': 'yes'}):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), **bad})


def test_bounded_guided_policy_only_where_the_server_makes_it():
    with pytest.raises(ValueError):
        validate_execution_policy({'mode': 'approval_guided', 'max_effects': 4})  # The page's path stays strict.
    assert validate_execution_policy({'mode': 'approval_guided', 'max_effects': 4}, bounded=True)['max_effects'] == 4
    sent = {'mode': 'full_auto', 'max_effects': 8, 'allow_public_research': True}
    assert levels.policy_for('read_only', sent) == {'mode': 'approval_guided', 'max_effects': 8}
    assert levels.policy_for('ask', {'mode': 'approval_guided', 'max_effects': 0}) == {
        'mode': 'approval_guided', 'max_effects': levels.DEFAULT_BOUND}
    assert levels.policy_for('ask_risky', sent) == sent
    assert levels.policy_for('full_auto', sent) == sent


def test_installation_with_no_saved_levels_behaves_as_before(task):
    scenario, runtime, authority = task
    _save(scenario, fast_path=False)  # A store with other settings and no level: nothing is migrated.
    assert levels.level_of(scenario.fabric, 'rocko') is None
    _grant(authority, None, {'mode': 'full_auto', 'max_effects': 2})

    def check(document):
        current = invocation(scenario, document)
        assert levels.caller_level(scenario.fabric, current) == (None, None)
        assert levels.refusal(scenario.fabric, current) is None
        return authority.authorize(current) is not None
    assert _run_worker(scenario, runtime, check) == [True]  # Full auto as before.


@pytest.mark.parametrize('level, expected', [('read_only', 'refused'), ('ask', 'card'), ('ask_risky', 'auto'),
                                             ('full_auto', 'auto')])
def test_each_level_allows_and_refuses_what_it_should(task, monkeypatch, level, expected):
    scenario, runtime, authority = task
    _save(scenario, orchestrator_levels={'rocko': level})
    _grant(authority, level, {'mode': 'full_auto', 'max_effects': 2})  # The page's carrier; the level decides.
    import agent_rocko.task_execution_authorization as module
    switches_read = []
    real = module._running_switches
    monkeypatch.setattr(module, '_running_switches', lambda value: switches_read.append(1) or real(value))

    def check(document):
        current = invocation(scenario, document)
        assert levels.caller_level(scenario.fabric, current) == (level, 'rocko')
        if expected == 'refused':
            assert 'Read only' in levels.refusal(scenario.fabric, current)
            assert 'Read only' in TaskApprovalRouter(None, None, authority).level_refusal(current)
            with pytest.raises(MediatedToolGrantRefused, match='Read only'):  # Refused; the turn goes on.
                authority.authorize(current)
            return 'refused'
        assert levels.refusal(scenario.fabric, current) is None
        return 'card' if authority.authorize(current) is None else 'auto'
    assert _run_worker(scenario, runtime, check) == [expected]
    # Ask only for risky actions never reads the stops the person let Full auto run: every stop asks.
    assert bool(switches_read) == (level == 'full_auto')


@pytest.mark.parametrize('master, sub, expected', [
    ('ask', 'full_auto', 'auto'),        # A sub-orchestrator above its master runs within the message's limit.
    ('read_only', 'ask_risky', 'auto'),
    ('full_auto', 'ask', 'card'),        # Below its master it asks...
    ('full_auto', 'read_only', 'refused'),  # ...or refuses.
])
def test_sub_orchestrator_above_and_below_its_master(task, monkeypatch, master, sub, expected):
    scenario, runtime, authority = task
    _save(scenario, orchestrator_levels={'rocko': master, 'sub-1': sub})
    _grant(authority, master, {'mode': 'full_auto', 'max_effects': 2})
    # The work is the sub-orchestrator's (its workers follow it); the message that began it is the master's.
    monkeypatch.setattr(levels, 'governing', lambda fabric, capsule_id: 'sub-1')

    def check(document):
        current = invocation(scenario, document)
        if expected == 'refused':
            with pytest.raises(MediatedToolGrantRefused, match='sub-1 is on Read only'):
                authority.authorize(current)
            return 'refused'
        approval = authority.authorize(current)
        if approval is not None:
            assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1  # The shared limit.
        return 'card' if approval is None else 'auto'
    assert _run_worker(scenario, runtime, check) == [expected]


def test_a_level_lowered_mid_task_stops_an_automatic_approval(task):
    scenario, runtime, authority = task
    _save(scenario, orchestrator_levels={'rocko': 'full_auto'})
    _grant(authority, 'full_auto', {'mode': 'full_auto', 'max_effects': 4})

    def check(document):
        current = invocation(scenario, document)
        approval = authority.authorize(current)
        assert approval is not None
        _save(scenario, orchestrator_levels={'rocko': 'ask'})  # From the next action, no restart.
        with pytest.raises(MediatedToolGrantRefused, match='Ask before actions'):
            authority.authorize(current, previous=approval)
        assert authority.authorize(invocation(scenario, document, nonce='next')) is None  # The next one asks.
        return True
    assert _run_worker(scenario, runtime, check) == [True]


def test_governing_orchestrator_is_the_nearest_one():
    def capsule(capsule_id, kind, parent):
        return SimpleNamespace(capsule_id=capsule_id, capsule_kind=kind, parent_capsule_id=parent)
    graph = [capsule('rocko', 'master_orchestrator', None), capsule('sub-1', 'sub_orchestrator', 'rocko'),
             capsule('w-1', 'worker', 'sub-1'), capsule('w-2', 'worker', 'rocko'), capsule('lost', 'worker', None)]
    fabric = SimpleNamespace(agent_graph=SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=graph)))
    assert levels.governing(fabric, 'w-1') == 'sub-1'
    assert levels.governing(fabric, 'sub-1') == 'sub-1'
    assert levels.governing(fabric, 'w-2') == 'rocko'
    with pytest.raises(MediatedToolPermissionDenied):  # No orchestrator above it: nothing is assumed.
        levels.governing(fabric, 'lost')
    settings = {'orchestrator_levels': {'rocko': 'ask'}, 'orchestrator_level_default': 'read_only'}
    assert levels.level_in(settings, 'rocko') == 'ask' and levels.level_in(settings, 'sub-1') == 'read_only'


def _level_save(scenario, document, levels_after, **extra):
    current = HarnessSettingsStore(scenario.fabric.state_root).snapshot()
    settings = {**current['settings'], 'orchestrator_levels': levels_after, **extra}
    value = invocation(scenario, document, tool='application.models.fleet.effects')
    value.arguments = {'payload_json': json.dumps({'action': 'endpoints.harness_save', 'settings': settings,
                                                   'expected_revision': current['revision'], 'command_id': 'c-1'})}
    return value


@pytest.mark.parametrize('confirm', [False, True])
def test_level_change_by_tool_with_the_confirm_switch_off_and_on(task, confirm):
    scenario, runtime, authority = task
    _save(scenario, orchestrator_levels={'rocko': 'ask', 'sub-1': 'full_auto'}, ask_before_raising_level=confirm)
    _grant(authority, 'ask', {'mode': 'full_auto', 'max_effects': 2})  # A live message began the work.

    def check(document):
        raise_it = _level_save(scenario, document, {'rocko': 'full_auto', 'sub-1': 'full_auto'})
        lower_it = _level_save(scenario, document, {'rocko': 'ask', 'sub-1': 'read_only'})
        raised, lowered = authority.authorize(raise_it), authority.authorize(lower_it)
        assert lowered is not None and lowered.approved_by == levels.LEVEL_RULE  # Lowering never asks.
        assert lowered.task_grant is None
        if confirm:
            assert raised is None  # The person's card for that exact change.
        else:
            assert raised is not None and raised.approved_by == levels.LEVEL_RULE  # Applies at once.
        # A save that changes anything besides levels is not a level change: Ask before actions asks for it.
        mixed = _level_save(scenario, document, {'rocko': 'ask', 'sub-1': 'read_only'}, fast_path=False)
        assert authority.authorize(mixed) is None
        return True
    assert _run_worker(scenario, runtime, check) == [True]
    before = {'orchestrator_levels': {'rocko': 'ask'}, 'ask_before_raising_level': True}
    assert levels.needs_confirm(before, {**before, 'orchestrator_levels': {'rocko': 'full_auto'}})
    assert levels.needs_confirm(before, {'orchestrator_levels': {'rocko': 'ask'}})  # Turning the switch off.
    assert not levels.needs_confirm(before, {**before, 'orchestrator_levels': {'rocko': 'read_only'}})
    assert levels.raises({}, {'orchestrator_level_default': 'full_auto'})
    assert not levels.raises({}, {'orchestrator_level_default': 'ask'})


def test_read_only_may_lower_but_not_raise(task):
    scenario, runtime, authority = task
    _save(scenario, orchestrator_levels={'rocko': 'read_only', 'sub-1': 'full_auto'})
    _grant(authority, 'read_only', {'mode': 'full_auto', 'max_effects': 2})

    def check(document):
        lower_it = _level_save(scenario, document, {'rocko': 'read_only', 'sub-1': 'ask'})
        assert levels.refusal(scenario.fabric, lower_it) is None
        assert authority.authorize(lower_it).approved_by == levels.LEVEL_RULE
        raise_it = _level_save(scenario, document, {'rocko': 'full_auto', 'sub-1': 'full_auto'})
        assert 'may lower' in levels.refusal(scenario.fabric, raise_it)
        with pytest.raises(MediatedToolGrantRefused, match='may lower'):
            authority.authorize(raise_it)
        return True
    assert _run_worker(scenario, runtime, check) == [True]


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


@pytest.mark.parametrize('who, grant, confirm, card', [
    ('person', None, False, False),
    ('model', None, False, False),   # Applied by the level rule: no card.
    ('model', None, True, True),     # A raise with the switch on: the person's card.
    ('model', {'kind': 'execution'}, False, False),
])
def test_each_level_change_writes_one_log_row(monkeypatch, who, grant, confirm, card):
    log = _Log()
    monkeypatch.setattr('agent_rocko.model_call_watch.app_log', lambda: log)
    principal = 'user' if who == 'person' else 'capsule/rocko'
    context = SimpleNamespace(principal=SimpleNamespace(principal_id=principal), request_id='r-1', operation_id='o-1',
                              mediated_workload_id=None if who == 'person' else 'w-1', task_grant=grant)
    old = {'orchestrator_levels': {'rocko': 'ask'}, **({'ask_before_raising_level': True} if confirm else {})}
    new = {**old, 'orchestrator_levels': {'rocko': 'full_auto', 'sub-1': 'read_only'}}
    words = levels.level_rows(context, {'revision': 3, 'settings': old}, {'revision': 4, 'settings': new})
    assert [row['details'] for row in log.rows] == [
        {'asked_by': 'person' if who == 'person' else 'rocko', 'orchestrator': 'rocko', 'from': 'ask',
         'to': 'full_auto', 'confirm_card_shown': card, 'revision_after': 4},
        {'asked_by': 'person' if who == 'person' else 'rocko', 'orchestrator': 'sub-1', 'from': 'not_set',
         'to': 'read_only', 'confirm_card_shown': card, 'revision_after': 4}]
    assert all(row['event_type'] == levels.EVENT for row in log.rows)
    assert words == ['Rocko: Ask before actions -> Full auto', 'the orchestrator sub-1: not set -> Read only']
    assert levels.level_rows(context, {'revision': 4, 'settings': new}, {'revision': 4, 'settings': new}) == []


def test_executor_refuses_read_only_before_any_card():
    from agent_rocko.mediated_tool_execution import MediatedToolExecutor
    refused = []
    executor = SimpleNamespace(
        task_approval_authority=SimpleNamespace(level_refusal=lambda invocation: 'It is on Read only.'),
        _events=lambda invocation_id: (), _approval_event=lambda events: None, _prepared_event=lambda events: None,
        _refuse_task_permission=lambda invocation, binding, error, cancellation=None: refused.append(str(error)) or 'r')
    current = SimpleNamespace(invocation_id='i-1')
    assert MediatedToolExecutor._read_only_level(executor, current, None, None) == 'r'
    assert refused == ['It is on Read only.']
    executor.task_approval_authority = SimpleNamespace(level_refusal=lambda invocation: None)
    assert MediatedToolExecutor._read_only_level(executor, current, None, None) is None
    executor.task_approval_authority = None  # No task authority: nothing to check.
    assert MediatedToolExecutor._read_only_level(executor, current, None, None) is None


# Review round 1 (the second reviewer): one test per fix.

AT_START = 'agent_rocko.task_execution_authorization.FULL_AUTO_SWITCHES_AT_START'


@pytest.mark.parametrize('made_under, now, expected', [
    ('ask_risky', 'ask_risky', 'card'),   # The research switch does not fill the flag in for this message.
    ('full_auto', 'ask_risky', 'card'),   # A flag the switch filled in earlier does not count either.
    ('full_auto', 'full_auto', 'auto'),   # Full auto: the research switch runs it, as before.
])
def test_ask_only_for_risky_actions_keeps_the_research_stop_asking(task, monkeypatch, made_under, now, expected):
    scenario, runtime, authority = task
    monkeypatch.setattr(AT_START, frozenset({'research'}))
    _save(scenario, orchestrator_levels={'rocko': made_under})
    sent = {'mode': 'full_auto', 'max_effects': 2}  # Research not ticked on this message.
    # As the chat send does: on Ask only for risky actions the research switch is not recorded for the message.
    within = {'switches_within': []} if made_under == 'ask_risky' else {}
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
                    options=levels.policy_for(made_under, sent), **within)
    granted = authority._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user')[0].payload
    assert granted['options'].get('allow_public_research') is (made_under == 'full_auto')
    _save(scenario, orchestrator_levels={'rocko': now})

    def check(document):
        search = invocation(scenario, document, tool='web.search')
        search.arguments = {'query': 'public facts'}
        return 'card' if authority.authorize(search) is None else 'auto'
    assert _run_worker(scenario, runtime, check) == [expected]


@pytest.mark.parametrize('state', ['revoked', 'expired'])
def test_a_level_save_by_the_rule_needs_a_live_message(task, monkeypatch, state):
    scenario, runtime, authority = task
    _save(scenario, orchestrator_levels={'rocko': 'ask', 'sub-1': 'full_auto'})
    _grant(authority, 'ask', {'mode': 'full_auto', 'max_effects': 1})

    def check(document):
        lower_it = _level_save(scenario, document, {'rocko': 'ask', 'sub-1': 'read_only'})
        assert authority.authorize(lower_it).approved_by == levels.LEVEL_RULE  # Live: applies at once.
        assert authority.authorize(lower_it).approved_by == levels.LEVEL_RULE  # The action limit is not counted.
        if state == 'revoked':
            authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
        else:
            import agent_rocko.task_execution_authorization as module
            monkeypatch.setattr(module, 'time', SimpleNamespace(time_ns=lambda: 2**62))
        with pytest.raises(MediatedToolGrantRefused, match='revoked' if state == 'revoked' else 'run out'):
            authority.authorize(lower_it)
        return True
    assert _run_worker(scenario, runtime, check) == [True]


def test_the_callers_level_and_a_level_save_are_decided_on_one_read(task, monkeypatch):
    scenario, runtime, authority = task
    _save(scenario, orchestrator_levels={'rocko': 'full_auto', 'sub-1': 'ask'})
    _grant(authority, 'full_auto', {'mode': 'full_auto', 'max_effects': 2})
    reads, real = [], levels.read_store

    def read_then_person_saves(fabric):
        value = real(fabric)
        reads.append(value['revision'])
        _save(scenario, orchestrator_levels={'rocko': 'read_only', 'sub-1': 'ask'})  # The person, just after.
        return value

    def check(document):
        raise_it = _level_save(scenario, document, {'rocko': 'full_auto', 'sub-1': 'full_auto'})
        expected_revision = json.loads(raise_it.arguments['payload_json'])['expected_revision']
        monkeypatch.setattr(levels, 'read_store', read_then_person_saves)
        try:
            approval = authority.authorize(raise_it)
        finally:
            monkeypatch.setattr(levels, 'read_store', real)
        # One read decided both, at the revision the save names. The person's save moved the store past it, so the
        # settings service refuses this save at its revision check; nothing was decided on the newer settings.
        assert reads == [expected_revision] and approval is not None
        assert HarnessSettingsStore(scenario.fabric.state_root).snapshot()['revision'] == expected_revision + 1
        newer = levels.read_store(scenario.fabric)
        assert levels.level_save(scenario.fabric, raise_it, newer) is None  # Another revision: the ordinary path.
        with pytest.raises(MediatedToolGrantRefused, match='Read only'):  # Asked again now: Read only refuses.
            authority.authorize(raise_it)
        return True
    assert _run_worker(scenario, runtime, check) == [True]


def test_a_send_under_a_level_the_chat_no_longer_has_is_refused(tmp_path):
    from agent_rocko.application_services import ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, _ToolExecutor([('Done', ()), ('Done', ())]))
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(services, refresh_source=False)
    context = ApplicationServiceContext('send', USER)

    def send(request_id, **extra):
        return services.invoke('orchestrators.chat', context, dict(
            action='send', capsule_id='rocko', request_id=request_id, prompt=PROMPT, stream=False,
            execution_policy={'mode': 'full_auto', 'max_effects': 2}, **extra))
    # The page believed the chat was on Full auto; the levels were cleared meanwhile: not taken as a Full auto request.
    refused = send('under-lost-level', permission_level='full_auto')
    assert not refused.ok and 'permission_level_changed' in str(refused.error_code), refused
    assert fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'under-lost-level') == ()
    store = HarnessSettingsStore(fabric.state_root)
    current = store.snapshot()
    store.save({**current['settings'], 'orchestrator_levels': {'rocko': 'ask'}},
               expected_revision=current['revision'], command_id='levels-1', actor_id='user')
    assert not send('under-old-level', permission_level='full_auto').ok  # Another level than the page shows.
    assert send('under-its-level', permission_level='ask').ok  # The level it has: sent, under that level.
    grant = fabric.task_execution_authority._records(fabric._chat_capsule('rocko'), 'under-its-level')[0].payload
    assert grant['options']['mode'] == 'approval_guided'
    _clear(broker)


def test_an_unreadable_store_never_brings_back_a_wider_level(tmp_path, monkeypatch):
    fabric = SimpleNamespace(state_root=tmp_path)
    store = HarnessSettingsStore(tmp_path)
    store.save({**defaults(), 'orchestrator_levels': {'rocko': 'full_auto', 'sub-1': 'read_only'}},
               expected_revision=0, command_id='levels-0', actor_id='user')
    assert levels.read_store(fabric)['settings']['orchestrator_levels']['rocko'] == 'full_auto'  # The last good read.

    def unreadable(self):
        raise OSError('the store is locked')
    monkeypatch.setattr(HarnessSettingsStore, 'snapshot', unreadable)
    fallback = levels.read_store(fabric)
    assert fallback['revision'] is None  # No level save is decided on it.
    assert fallback['settings']['orchestrator_levels'] == {'rocko': 'ask', 'sub-1': 'read_only'}  # Capped at Ask.
    levels.remember_saved({'revision': 2, 'settings': {'orchestrator_levels': {'rocko': 'read_only'}}})
    assert levels.level_in(levels.read_store(fabric)['settings'], 'rocko') == 'read_only'  # This process's save.
