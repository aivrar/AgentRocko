"""When a chat's model fails, the same task carries on with the next connected route, and holds no permission of its own."""
import hashlib
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import chat_model_backup as backup
from agent_rocko import model_route_cooling as cooling
from agent_rocko.chat_model_backup import MAX_BACKUPS, ModelBackupNotice, plain_line
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.model_cancellation import HostShutdownSignal
from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError, OpenAICompatibleModelAdapter
from agent_rocko.model_route_switching import read_pin
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from .test_model_call_watch import WatchLimits, grok


def test_codex_and_every_other_login_can_back_up_unless_the_user_holds_it(monkeypatch):
    monkeypatch.delenv(backup.HELD_ENV, raising=False)
    assert backup.held_providers() == frozenset()  # Codex is no longer held by default.
    monkeypatch.setenv(backup.HELD_ENV, 'openai.codex-cli groq')
    assert backup.held_providers() == {'openai.codex-cli', 'groq'}
from .test_model_provider import RunningServer, _route
from .test_model_route_switching import choose
from .test_orchestrator_fabric import _ModelRouteResolver, _ToolExecutor, _mediated_chat_fabric
from .test_task_execution_authorization import PROMPT, USER
from .test_wrong_tool_correction import server, text_reply

ASK = 'Add a sitemap.'
OUT = 'provider_account_unavailable'


class Failing(_ToolExecutor):
    """Answers from its script, then fails."""

    def __init__(self, provider, model, *, code=OUT, after=(), watch=None):
        super().__init__(list(after))
        self.route = replace(self.route, provider_id=provider, model=model)
        self.code, self.watch = code, watch

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        if self.responses:
            return super().execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
        self.requests.append(request)
        error = ModelProviderError(self.code, 'scripted failure')
        if self.watch:
            error.watch_reason = self.watch
        raise error


def answering(provider, model, *replies):
    value = _ToolExecutor(list(replies) or [('Carried on.', ())])
    value.route = replace(value.route, provider_id=provider, model=model)
    return value


def row(ref, executor, **extra):
    return {'route_ref': ref, 'provider_id': executor.route.provider_id, 'model': executor.route.model,
            'supported_roles': ['orchestrator', 'worker', 'reviewer'], 'context_tokens': 131_072,
            'privacy': 'remote_allowed', **extra}


def status(ref, **extra):
    return {'route_ref': ref, 'published': True, 'available_capacity': 1, 'active_health': True, **extra}


def host(tmp_path, routes, *, statuses=None):
    """Rocko on the first route, with the rest behind it. `routes` is (ref, executor, extra row fields)."""
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, routes[0][1])
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    resolver = _ModelRouteResolver({ref: executor for ref, executor, _ in routes})
    rows = [row(ref, executor, **extra) for ref, executor, extra in routes]
    resolver.configured_model_routes = lambda: rows
    resolver.route_statuses = lambda: statuses if statuses is not None else [status(ref) for ref, _, _ in routes]
    fabric.model_route_execution_resolver = resolver
    choose(fabric, routes[0][0])
    return fabric


@pytest.fixture(autouse=True)
def clean_routes():
    cooling.clear('provider.first')
    yield
    cooling.clear('provider.first')


def failed_chat(fabric, *, code=ModelProviderError, request='chat-one', prompt=ASK):
    with pytest.raises(code):
        fabric.chat(capsule_id='rocko', request_id=request, prompt=prompt)
    finish(fabric)


def finish(fabric):
    for thread in fabric.chat_backups.threads():
        thread.join(20)


def capsule(fabric):
    return fabric._chat_capsule('rocko')


def saved(fabric, kind):
    return [event for event in fabric.event_store.read_stream(session_stream_id(capsule(fabric).session)) if event.event_type == kind]


def notices(fabric):
    return [ModelBackupNotice(event=event) for event in saved(fabric, backup.EVENT)]


def two(tmp_path, first=None, second=None, *, statuses=None):
    first = first or Failing('provider.first', 'grok-4.7')
    second = second or answering('provider.second', 'deepseek-flash')
    return host(tmp_path, [('endpoint:first', first, {'usage_policy': 'free_tier'}),
                           ('endpoint:second', second, {'usage_policy': 'free_tier'})], statuses=statuses), first, second


def test_a_failed_turn_carries_on_with_the_next_route(tmp_path):
    fabric, first, second = two(tmp_path)
    failed_chat(fabric)
    assert len(first.requests) == 1 and len(second.requests) == 1
    assert [item.as_dict()['backup']['next_route_ref'] for item in notices(fabric)] == ['endpoint:second']
    assert saved(fabric, 'chat.assistant.message')[-1].payload['content'].startswith('Carried on.')


def test_the_agents_saved_route_doesnt_move(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    assert capsule(fabric).model_route_ref == 'endpoint:first'


def test_the_new_turn_is_pinned_to_the_next_route(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    notice = notices(fabric)[0]
    assert read_pin(fabric, capsule(fabric), notice.request_id)['model_route_ref'] == 'endpoint:second'


def test_the_new_model_sees_the_request_and_why_it_took_over(tmp_path):
    fabric, _first, second = two(tmp_path)
    failed_chat(fabric)
    text = '\n'.join(message.content for message in second.requests[0].messages)
    assert ASK in text and 'carrying on on a different model' in text
    assert 'grok-4.7 is out of its limit or needs signing in. Carrying on with deepseek-flash.' in text
    assert 'This note grants nothing' in text


def test_the_chat_shows_one_plain_line(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    turn = next(item for item in fabric.transcript(capsule_id='rocko')['turns'] if 'notification' in item)
    assert turn['notification']['line'] == 'grok-4.7 is out of its limit or needs signing in. Carrying on with deepseek-flash.'
    assert turn['notification']['status'] == 'carrying_on'
    assert turn['notification']['model_backup_id'] == notices(fabric)[0].request_id


@pytest.mark.parametrize('code,watch,words', [
    (OUT, None, 'is out of its limit or needs signing in'),
    ('provider_rate_limited', None, 'is rate limited'),
    ('provider_server_error', None, 'had a server error'),
    ('transport_error', None, 'lost its connection'),
    ('timeout', None, 'took too long'),
    ('timeout', 'no_start', 'never started'),
    ('timeout', 'gone_quiet', 'went quiet'),
    ('timeout', 'thinking_too_long', 'thought for too long'),
    ('something_new', None, 'failed'),
])
def test_the_line_says_why_in_plain_words(code, watch, words):
    error = ModelProviderError(code, 'x')
    error.watch_reason = watch
    assert plain_line('grok-4.7', 'deepseek-flash', error) == f'grok-4.7 {words}. Carrying on with deepseek-flash.'


@pytest.mark.parametrize('status,words', [
    (401, 'refused its key'),
    (402, 'is out of credit'),
    (403, 'refused its key'),
    (429, 'is rate limited'),
    (500, 'had a server error'),
    (503, 'had a server error'),
    (418, 'failed'),
    (None, 'failed'),
])
def test_a_hosted_failure_names_its_status(status, words):
    error = ModelProviderError('upstream_status', 'x')
    error.status_code = status
    assert plain_line('openrouter', 'deepseek-flash', error) == f'openrouter {words}. Carrying on with deepseek-flash.'


def test_a_busy_route_keeps_a_backup_in_line_past_two_minutes_of_tries(tmp_path, monkeypatch):
    fabric, _first, _second = two(tmp_path)
    tries = []
    notify = fabric.notify

    def busy_then_free(**kwargs):
        tries.append(1)
        if len(tries) <= 40:
            raise HarnessNotificationDeferred('resource_capacity')
        return notify(**kwargs)

    monkeypatch.setattr(backup, 'BUSY_WAIT_SECONDS', 0)
    monkeypatch.setattr(fabric, 'notify', busy_then_free)
    failed_chat(fabric)
    assert len(tries) == 41
    assert saved(fabric, 'chat.assistant.message')[-1].payload['content'].startswith('Carried on.')


def test_a_backup_that_waits_out_its_seconds_leaves_a_row(tmp_path, monkeypatch):
    fabric, _first, second = two(tmp_path)
    emitted = []
    emit = fabric._emit
    monkeypatch.setattr(fabric, '_emit', lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1])
    monkeypatch.setattr(backup, 'BUSY_WAIT_SECONDS', 0)
    held = []
    start = fabric.chat_backups._start
    monkeypatch.setattr(fabric.chat_backups, '_start', lambda capsule_id, notice: held.append((capsule_id, notice)))
    failed_chat(fabric)
    monkeypatch.setattr(fabric.chat_backups, '_left', lambda *_: {'task_budget_seconds': 0})

    def always_busy(**kwargs):
        raise HarnessNotificationDeferred('resource_capacity')

    monkeypatch.setattr(fabric, 'notify', always_busy)
    monkeypatch.setattr(fabric.chat_backups, '_start', start)
    fabric.chat_backups._start(*held[0])
    finish(fabric)
    assert second.requests == []
    rows = [row for row in emitted if row['event_type'] == 'orchestrator.chat.backup_gave_up']
    assert len(rows) == 1 and rows[0]['details']['reason'] == 'resource_capacity'


def test_a_stop_code_ends_the_turn_as_it_did(tmp_path):
    fabric, _first, second = two(tmp_path, first=Failing('provider.first', 'grok-4.7', code='privacy_violation'))
    failed_chat(fabric)
    assert second.requests == [] and notices(fabric) == []


def test_with_nowhere_to_go_the_failure_stands(tmp_path):
    first = Failing('provider.first', 'grok-4.7')
    fabric = host(tmp_path, [('endpoint:first', first, {})])
    failed_chat(fabric)
    assert notices(fabric) == [] and len(first.requests) == 1


def test_a_replayed_failure_doesnt_back_up_twice(tmp_path):
    fabric, _first, second = two(tmp_path)
    failed_chat(fabric)
    fabric.chat_backups.after_failure(capsule(fabric), 'chat-one', ModelProviderError(OUT, 'again'))
    finish(fabric)
    assert len(notices(fabric)) == 1 and len(second.requests) == 1


def test_a_saved_backup_isnt_started_again(tmp_path, monkeypatch):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    started = []
    monkeypatch.setattr(fabric.chat_backups, '_start', lambda capsule_id, notice: started.append(notice))
    fabric.chat_backups.after_failure(capsule(fabric), 'chat-one', ModelProviderError(OUT, 'again'))
    assert started == []


def test_a_restarted_host_counts_from_saved_events(tmp_path):
    fabric, _first, second = two(tmp_path)
    failed_chat(fabric)
    fabric.chat_backups = backup.ChatModelBackups(fabric)
    fabric.chat_backups.after_failure(capsule(fabric), 'chat-one', ModelProviderError(OUT, 'again'))
    finish(fabric)
    assert len(notices(fabric)) == 1 and len(second.requests) == 1


def dead_run(fabric):
    failed_chat(fabric)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline and fabric.chat_backups.threads():
        finish(fabric)


def test_a_run_of_dead_routes_ends_at_its_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, 'MAX_BACKUPS', 3)
    routes = [(f'endpoint:{index}', Failing(f'provider.{index}', f'model-{index}'), {}) for index in range(5)]
    fabric = host(tmp_path, routes)
    dead_run(fabric)
    assert len(notices(fabric)) == 3
    assert [len(executor.requests) for _, executor, _ in routes] == [1, 1, 1, 1, 0]
    assert [item.as_dict()['backup']['number'] for item in notices(fabric)] == [1, 2, 3]


def test_the_limits_end_a_dead_run_before_the_count_does(tmp_path, monkeypatch):
    routes = [(f'endpoint:{index}', Failing(f'provider.{index}', f'model-{index}'), {}) for index in range(6)]
    fabric = host(tmp_path, routes)
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric)))
    monkeypatch.setattr(authority, 'plain_chat_limits', lambda *_, **__: {
        'max_turns': 5, 'max_total_tool_calls': 64, 'task_budget_seconds': 900})
    dead_run(fabric)
    # Each failed turn spends one of 5, and fewer than 2 left ends the run.
    assert len(notices(fabric)) == 3 < MAX_BACKUPS
    assert sum(len(executor.requests) for _, executor, _ in routes) == 4


def test_three_fast_free_failures_still_reach_the_route_that_works(tmp_path):
    last = answering('provider.last', 'deepseek-flash')
    routes = [(f'endpoint:{index}', Failing(f'provider.{index}', f'model-{index}'), {'usage_policy': 'free_tier'}) for index in range(4)]
    fabric = host(tmp_path, [*routes, ('endpoint:last', last, {'usage_policy': 'free_tier'})])
    dead_run(fabric)
    assert len(last.requests) == 1 and len(notices(fabric)) == 4


def test_stop_ends_it(tmp_path):
    class Stopped(Failing):
        def execute(self, request, *, cancellation=None, on_stream_event=None):
            self.requests.append(request)
            raise ModelExecutionCancelled()

    fabric, _first, second = two(tmp_path, first=Stopped('provider.first', 'grok-4.7'))
    with pytest.raises(ModelExecutionCancelled):
        fabric.chat(capsule_id='rocko', request_id='chat-one', prompt=ASK)
    finish(fabric)
    assert notices(fabric) == [] and second.requests == []


def test_a_newer_message_replaces_it(tmp_path, monkeypatch):
    fabric, _first, second = two(tmp_path)
    held = []
    monkeypatch.setattr(fabric.chat_backups, '_start', lambda capsule_id, notice: held.append((capsule_id, notice)))
    failed_chat(fabric)
    fabric.harness.runtime.store.append_command(command_id='newer', command={}, stream_id=session_stream_id(capsule(fabric).session),
        stream_kind='session', session=capsule(fabric).session, operation_id=None, correlation_id='newer-message',
        events=(HarnessEventSpec('chat.user.message', {'content': 'Actually, stop.'}),))
    capsule_id, notice = held[0]
    with pytest.raises(PermissionError, match='newer message'):
        fabric.notify(capsule_id=capsule_id, notice=notice, validate_notice=fabric.chat_backups.validate_notice)
    assert second.requests == []


def test_a_saved_stop_ends_it_whatever_the_error_says(tmp_path, monkeypatch):
    fabric, first, second = two(tmp_path)
    held = []
    monkeypatch.setattr(fabric.chat_backups, '_start', lambda capsule_id, notice: held.append(notice))
    real = fabric.chat_backups._events
    monkeypatch.setattr(fabric.chat_backups, '_events', lambda capsule_value, request_id: (
        *real(capsule_value, request_id), SimpleNamespace(event_type='chat.turn.cancelled')))
    failed_chat(fabric)
    assert held == [] and len(first.requests) == 1 and second.requests == []


def test_a_newer_message_at_the_failure_means_no_backup(tmp_path, monkeypatch):
    fabric, _first, second = two(tmp_path)
    monkeypatch.setattr(fabric.chat_backups, '_newer_message', lambda *_: True)
    failed_chat(fabric)
    assert notices(fabric) == [] and second.requests == []


def test_an_other_turn_kind_isnt_backed_up(tmp_path, monkeypatch):
    fabric, _first, second = two(tmp_path)
    monkeypatch.setattr(fabric.chat_backups, '_kind', lambda source: 'production.stage')
    failed_chat(fabric)
    assert notices(fabric) == [] and second.requests == []


def test_a_person_can_stop_the_backup_turn(tmp_path, monkeypatch):
    fabric, _first, second = two(tmp_path)
    held = []
    monkeypatch.setattr(fabric.chat_backups, '_start', lambda capsule_id, notice: held.append(notice))
    failed_chat(fabric)
    signal = HostShutdownSignal()
    signal.set()
    with pytest.raises(ModelExecutionCancelled):
        fabric.notify(capsule_id='rocko', notice=held[0], validate_notice=fabric.chat_backups.validate_notice, cancellation=signal)
    assert second.requests == []


# Nothing a model writes can make one, and each check is a real refusal.


def changed(event, **changes):
    """A saved event can't be edited in place, so a stand-in carries the changed fields."""
    names = ('event_type', 'stream_kind', 'stream_id', 'event_id', 'event_hash', 'correlation_id', 'payload')
    return SimpleNamespace(**{**{name: getattr(event, name) for name in names}, **changes})


def forged_event(fabric, **changes):
    event = saved(fabric, backup.EVENT)[0]
    return changed(event, payload={**event.payload, **changes})


def test_only_the_hosts_own_event_makes_a_notice(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    assert ModelBackupNotice(event=saved(fabric, backup.EVENT)[0]) == notices(fabric)[0]
    for wrong in (changed(saved(fabric, backup.EVENT)[0], event_type='chat.user.message'),
                  forged_event(fabric, number=0), forged_event(fabric, number=MAX_BACKUPS + 1), forged_event(fabric, extra=1)):
        with pytest.raises(ValueError, match='Invalid saved model backup'):
            ModelBackupNotice(event=wrong)


def test_a_notice_that_differs_from_the_saved_request_is_refused(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    forged = ModelBackupNotice(event=forged_event(fabric, next_route_ref='endpoint:elsewhere'))
    with pytest.raises(PermissionError, match='differs from its saved request'):
        fabric.chat_backups.validate_notice(capsule(fabric).session, forged)


def test_a_notice_must_match_the_failed_turn(tmp_path, monkeypatch):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    notice = notices(fabric)[0]
    real = fabric.chat_backups._events
    monkeypatch.setattr(fabric.chat_backups, '_events', lambda capsule_value, request_id: tuple(
        changed(event, payload={**event.payload, 'error_code': 'other'}) if event.event_type == 'model.execution.failed' else event
        for event in real(capsule_value, request_id)))
    with pytest.raises(PermissionError, match='saved failed turn'):
        fabric.chat_backups.validate_notice(capsule(fabric).session, notice)


def test_a_saved_input_that_was_changed_is_refused(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    row_value = saved(fabric, 'chat.notification.message')[0]
    edited = changed(row_value, payload={**row_value.payload, 'content': row_value.payload['content'].replace('deepseek', 'grok')})
    with pytest.raises(ValueError, match='changed'):
        fabric.chat_backups.accepted_notice(edited)


def test_a_notice_from_another_chat_is_refused(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    other = SimpleNamespace(session_id='another')
    with pytest.raises(PermissionError, match='differs from its saved request'):
        fabric.chat_backups.validate_notice(other, notices(fabric)[0])


# Limits: all three, from what the failed turn saved.


def policy_rows(*, seconds=1000, turns=10, calls=20, used_turns=3, used_calls=4, spent=100):
    start = 1_000_000_000
    return [SimpleNamespace(event_type='mediated_model_turn.context_policy', correlation_id='x', occurred_at_ns=start,
                            payload={'run_limits': {'max_turns': turns, 'max_total_tool_calls': calls, 'feedback_version': 8}}),
            SimpleNamespace(event_type='mediated_model_turn.budget_started', correlation_id='x', occurred_at_ns=start,
                            payload={'duration_ns': seconds * 10**9}),
            *[SimpleNamespace(event_type='mediated_model_turn.model_prepared', correlation_id='x', occurred_at_ns=start, payload={})
              for _ in range(used_turns)],
            *[SimpleNamespace(event_type='mediated_tool.prepared', correlation_id=f'tool-{index}', occurred_at_ns=start, payload={})
              for index in range(used_calls)],
            SimpleNamespace(event_type='mediated_model_turn.model_failed', correlation_id='x',
                            occurred_at_ns=start + spent * 10**9, payload={})]


def limits_for(monkeypatch, tmp_path, **options):
    fabric, _first, _second = two(tmp_path)
    monkeypatch.setattr(fabric.chat_backups, '_policy', lambda *_: tuple(policy_rows(**options)))
    return fabric.chat_backups._left(capsule(fabric), 'chat-one')


def test_all_three_limits_are_subtracted(tmp_path, monkeypatch):
    assert limits_for(monkeypatch, tmp_path) == {'max_turns': 7, 'max_total_tool_calls': 16, 'task_budget_seconds': 900}


@pytest.mark.parametrize('options', [{'spent': 900}, {'used_turns': 9}, {'used_calls': 20}])
def test_too_little_left_means_no_backup(tmp_path, monkeypatch, options):
    assert limits_for(monkeypatch, tmp_path, **options) is None


def test_a_tool_call_seen_twice_counts_once(tmp_path, monkeypatch):
    fabric, _first, _second = two(tmp_path)
    rows = policy_rows(used_calls=1)
    rows.insert(-1, SimpleNamespace(event_type='mediated_tool.succeeded', correlation_id='tool-0', occurred_at_ns=1, payload={}))
    monkeypatch.setattr(fabric.chat_backups, '_policy', lambda *_: tuple(rows))
    assert fabric.chat_backups._left(capsule(fabric), 'chat-one')['max_total_tool_calls'] == 19


def test_a_turn_with_no_saved_limits_isnt_backed_up(tmp_path, monkeypatch):
    fabric, _first, second = two(tmp_path)
    monkeypatch.setattr(fabric.chat_backups, '_policy', lambda *_: ())
    failed_chat(fabric)
    assert notices(fabric) == [] and second.requests == []


def test_the_backup_turn_saves_the_smaller_limits(tmp_path):
    fabric, first, _second = two(tmp_path, first=Failing('provider.first', 'grok-4.7',
        after=[('', (ModelToolCall('health-1', 'application_system_health', {'payload': {}}),))]))
    fabric._recent_chat_tool_ids = lambda *_: ['application.system.health']
    fabric.task_execution_authority = TaskExecutionAuthorization(BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric)))
    failed_chat(fabric)
    assert len(first.requests) == 2
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', notices(fabric)[0].request_id)
    graph = fabric._operation_authority(operation)
    events = graph.event_store.read_stream(graph.stream_id)
    limits = next(e for e in events if e.event_type == 'mediated_model_turn.context_policy').payload['run_limits']
    assert limits['max_turns'] == 46 and limits['max_total_tool_calls'] == 127
    seconds = next(e for e in events if e.event_type == 'mediated_model_turn.budget_started').payload['duration_ns'] // 10**9
    assert 1000 < seconds <= 1740


def test_a_resumed_backup_turn_keeps_what_it_was_given(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    request = notices(fabric)[0].request_id
    first_answer = fabric.chat_backups.chat_limits(capsule(fabric), request)
    assert fabric.chat_backups.chat_limits(capsule(fabric), request) == first_answer
    assert set(first_answer) == {'max_turns', 'max_total_tool_calls', 'task_budget_seconds'}


def test_a_person_message_elsewhere_keeps_its_full_limits(tmp_path):
    fabric, _first, _second = two(tmp_path)
    assert fabric.chat_backups.chat_limits(capsule(fabric), 'no-such-request') == {}


# Permission: no new grant and no renewal. Every effect still reads the person's request.


def full_auto(tmp_path, monkeypatch, *, first, second, maximum=2):
    fabric = host(tmp_path, [('endpoint:first', first, {'usage_policy': 'metered'}), ('endpoint:second', second, {'usage_policy': 'metered'})])
    monkeypatch.setattr(fabric, '_recent_chat_tool_ids', lambda *_: ['application.system.health'])
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    authority.grant(USER, capsule_id='rocko', request_id='chat-one', prompt=PROMPT, options={'mode': 'full_auto', 'max_effects': maximum})
    return fabric, authority


def test_a_full_auto_turn_keeps_its_grant_and_gets_no_new_one(tmp_path, monkeypatch):
    fabric, authority = full_auto(tmp_path, monkeypatch, first=Failing('provider.first', 'grok-4.7'), second=answering('provider.second', 'deepseek-flash'))
    failed_chat(fabric, prompt=PROMPT)
    notice = notices(fabric)[0]
    assert authority._records(capsule(fabric), notice.request_id) == ()
    assert len(authority._records(capsule(fabric), 'chat-one')) >= 1


def test_the_backup_turn_is_told_the_original_task_terms(tmp_path, monkeypatch):
    second = answering('provider.second', 'deepseek-flash')
    fabric, authority = full_auto(tmp_path, monkeypatch, first=Failing('provider.first', 'grok-4.7'), second=second)
    failed_chat(fabric, prompt=PROMPT)
    text = '\n'.join(message.content for message in second.requests[0].messages)
    assert authority.context_suffix(capsule(fabric), 'chat-one').strip() in text


def lineage(fabric, notice):
    source = next(e for e in saved(fabric, 'chat.notification.message') if e.correlation_id == notice.request_id)
    return fabric.chat_backups.stands_in_for(capsule(fabric), source)


def test_a_backup_stands_in_for_the_persons_own_message(tmp_path):
    fabric, _first, _second = two(tmp_path)
    failed_chat(fabric)
    assert lineage(fabric, notices(fabric)[0]).event_type == 'chat.user.message'
    assert lineage(fabric, notices(fabric)[0]).correlation_id == 'chat-one'


def test_a_second_backup_still_reaches_the_persons_message(tmp_path):
    routes = [('endpoint:a', Failing('provider.a', 'a'), {}), ('endpoint:b', Failing('provider.b', 'b'), {}),
              ('endpoint:c', answering('provider.c', 'c'), {})]
    fabric = host(tmp_path, routes)
    failed_chat(fabric)
    finish(fabric)
    assert len(notices(fabric)) == 2
    assert lineage(fabric, notices(fabric)[1]).correlation_id == 'chat-one'


class Asking(_ToolExecutor):
    """Asks the real authority what this running turn may do, while the turn holds its live lease."""

    def __init__(self, ask):
        super().__init__([('Carried on.', ())])
        self.route = replace(self.route, provider_id='provider.second', model='deepseek-flash')
        self.ask, self.answers = ask, []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        try:
            self.answers.append(self.ask())
        except Exception as error:
            self.answers.append(error)
        return super().execute(request, cancellation=cancellation, on_stream_event=on_stream_event)


def effect(fabric, authority, name='effect-one'):
    """A real permission check for one comfy submit, from inside the running backup turn."""
    notice = notices(fabric)[-1]
    operation, workload_id, _ = fabric._chat_tool_operation_ids('rocko', notice.request_id)
    snapshot = fabric._operation_authority(operation).snapshot()
    workload = snapshot.workloads[0]
    return authority.authorize(SimpleNamespace(
        tool_id='application.comfy.workflows', arguments={'payload_json': '{"action":"submit"}'}, invocation_id=name,
        invocation_sha256=hashlib.sha256(name.encode()).hexdigest(), operation_id=operation, workload_id=workload_id,
        workload_attempt=workload.attempt, lease_id=workload.lease_id, fencing_token=workload.fencing_token))


def granted_turn(tmp_path, monkeypatch, ask, *, maximum=2):
    second = Asking(lambda: ask(fabric, authority))
    fabric, authority = full_auto(tmp_path, monkeypatch, first=Failing('provider.first', 'grok-4.7'), second=second, maximum=maximum)
    return fabric, authority, second


def test_an_effect_in_the_backup_turn_uses_the_persons_grant(tmp_path, monkeypatch):
    fabric, authority, second = granted_turn(tmp_path, monkeypatch, effect)
    failed_chat(fabric, prompt=PROMPT)
    grant = authority._records(capsule(fabric), 'chat-one')[0]
    assert second.answers[0].task_grant['event_id'] == grant.event_id


def test_a_grant_revoked_before_the_backup_stops_its_effects(tmp_path, monkeypatch):
    fabric, authority, second = granted_turn(tmp_path, monkeypatch, effect)
    held = []
    monkeypatch.setattr(fabric.chat_backups, '_start', lambda capsule_id, notice: held.append(notice))
    failed_chat(fabric, prompt=PROMPT)
    authority.revoke(USER, capsule_id='rocko', request_id='chat-one')
    fabric.notify(capsule_id='rocko', notice=held[0], validate_notice=fabric.chat_backups.validate_notice)
    assert isinstance(second.answers[0], MediatedToolPermissionDenied) and 'revoked' in str(second.answers[0])


def test_an_expired_grant_stops_the_backups_effects(tmp_path, monkeypatch):
    def late(fabric, authority):
        monkeypatch.setattr('agent_rocko.task_execution_authorization.time.time_ns', lambda: 2**62)
        return effect(fabric, authority)

    fabric, _authority, second = granted_turn(tmp_path, monkeypatch, late)
    failed_chat(fabric, prompt=PROMPT)
    monkeypatch.undo()
    assert isinstance(second.answers[0], MediatedToolPermissionDenied) and 'expired' in str(second.answers[0])


def test_the_backup_gets_no_new_effect_allowance(tmp_path, monkeypatch):
    def twice(fabric, authority):
        effect(fabric, authority, 'effect-one')
        return effect(fabric, authority, 'effect-two')

    fabric, _authority, second = granted_turn(tmp_path, monkeypatch, twice, maximum=1)
    failed_chat(fabric, prompt=PROMPT)
    assert isinstance(second.answers[0], MediatedToolPermissionDenied) and 'limit reached' in str(second.answers[0])


def test_a_turn_that_reports_a_workflow_can_be_backed_up(tmp_path):
    from .test_notification_mediated_admission import _Host
    worker = Failing('provider.first', 'grok-4.7')
    second = answering('provider.second', 'deepseek-flash')
    fabric = host(tmp_path, [('endpoint:first', worker, {}), ('endpoint:second', second, {'usage_policy': 'free_tier'})])
    reporter = _Host(fabric, worker)
    with pytest.raises(ModelProviderError):
        fabric.notify(capsule_id='rocko', notice=reporter.notice, validate_notice=reporter.validate)
    finish(fabric)
    assert len(second.requests) == 1
    assert notices(fabric)[0].as_dict()['backup']['failed_request_id'] == reporter.notice.request_id


def test_a_failed_nested_return_isnt_backed_up(tmp_path):
    fabric, _first, _second = two(tmp_path)
    source = SimpleNamespace(event_type='chat.notification.message', payload={'task_continuation_sha256': 'a' * 64, 'content': '{}'})
    assert fabric.chat_backups._kind(source) is None


# Which route comes next.


def picked(tmp_path, routes, *, money=False, tried=('provider.first',), failed_extra=None, statuses=None):
    first = Failing('provider.first', 'grok-4.7')
    fabric = host(tmp_path, [('endpoint:first', first, failed_extra or {}), *[(ref, answering(provider, ref), extra) for ref, provider, extra in routes]],
                  statuses=statuses)
    chosen = fabric.chat_backups.next_route(capsule(fabric), failed_ref='endpoint:first', tried=set(tried), money=money)
    return None if chosen is None else chosen['route_ref']


def test_another_cli_login_comes_first(tmp_path):
    assert picked(tmp_path, [('endpoint:free', 'provider.free', {'usage_policy': 'free_tier'}),
                             ('model-route:cli/claude', 'provider.claude', {})]) == 'model-route:cli/claude'


def test_free_comes_before_unlabelled_before_paid(tmp_path):
    assert picked(tmp_path, [('endpoint:paid', 'provider.paid', {'usage_policy': 'metered'}),
                             ('endpoint:unknown', 'provider.unknown', {}),
                             ('endpoint:free', 'provider.free', {'usage_policy': 'free_tier'})], money=True) == 'endpoint:free'


def test_unlabelled_comes_before_paid(tmp_path):
    assert picked(tmp_path, [('endpoint:paid', 'provider.paid', {'usage_policy': 'metered'}),
                             ('endpoint:unknown', 'provider.unknown', {})], money=True) == 'endpoint:unknown'


def test_a_paid_route_needs_the_money_rule(tmp_path):
    assert picked(tmp_path, [('endpoint:paid', 'provider.paid', {'usage_policy': 'metered'})], money=False) is None


def test_the_money_rule_lets_a_paid_route_in(tmp_path):
    assert picked(tmp_path, [('endpoint:paid', 'provider.paid', {'usage_policy': 'metered'})], money=True) == 'endpoint:paid'


def test_full_auto_meets_the_money_rule_on_a_free_failure(tmp_path, monkeypatch):
    second = answering('provider.second', 'deepseek-flash')
    fabric = host(tmp_path, [('endpoint:first', Failing('provider.first', 'grok-4.7'), {}), ('endpoint:second', second, {'usage_policy': 'metered'})])
    monkeypatch.setattr(fabric, '_recent_chat_tool_ids', lambda *_: [])
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric)))
    authority.grant(USER, capsule_id='rocko', request_id='chat-one', prompt=PROMPT, options={'mode': 'full_auto', 'max_effects': 2})
    failed_chat(fabric, prompt=PROMPT)
    assert len(second.requests) == 1


def test_a_plain_chat_on_a_free_route_doesnt_spend_money(tmp_path):
    second = answering('provider.second', 'deepseek-flash')
    fabric = host(tmp_path, [('endpoint:first', Failing('provider.first', 'grok-4.7'), {}), ('endpoint:second', second, {'usage_policy': 'metered'})])
    failed_chat(fabric)
    assert second.requests == [] and notices(fabric) == []


def test_a_paid_failure_may_move_to_another_paid_route(tmp_path):
    second = answering('provider.second', 'deepseek-flash')
    fabric = host(tmp_path, [('endpoint:first', Failing('provider.first', 'grok-4.7'), {'usage_policy': 'metered'}),
                             ('endpoint:second', second, {'usage_policy': 'metered'})])
    failed_chat(fabric)
    assert len(second.requests) == 1


def test_a_private_route_stays_private(tmp_path):
    assert picked(tmp_path, [('endpoint:remote', 'provider.remote', {'usage_policy': 'free_tier'})],
                  failed_extra={'privacy': 'local_only'}) is None


def test_a_private_route_can_move_to_another_private_one(tmp_path):
    assert picked(tmp_path, [('endpoint:remote', 'provider.remote', {'usage_policy': 'free_tier'}),
                             ('model-route:local', 'provider.local', {'privacy': 'local_only'})],
                  failed_extra={'privacy': 'local_only'}) == 'model-route:local'


def test_an_unknown_failed_route_counts_as_private(tmp_path):
    fabric, _first, _second = two(tmp_path)
    chosen = fabric.chat_backups.next_route(capsule(fabric), failed_ref='endpoint:gone', tried=set(), money=True)
    assert chosen is None


def test_local_comes_last(tmp_path):
    assert picked(tmp_path, [('model-route:local', 'provider.local', {'privacy': 'local_only'}),
                             ('endpoint:paid', 'provider.paid', {'usage_policy': 'metered'})], money=True) == 'endpoint:paid'


def test_every_route_on_the_failed_login_is_skipped(tmp_path):
    assert picked(tmp_path, [('endpoint:same', 'provider.first', {'usage_policy': 'free_tier'}),
                             ('endpoint:other', 'provider.other', {'usage_policy': 'free_tier'})]) == 'endpoint:other'


def test_codex_backs_up_unless_the_user_holds_it(tmp_path, monkeypatch):
    codex = [('model-route:cli/codex', 'openai.codex-cli', {})]
    (tmp_path / 'free').mkdir()
    (tmp_path / 'held').mkdir()
    monkeypatch.delenv(backup.HELD_ENV, raising=False)
    assert picked(tmp_path / 'free', codex) == 'model-route:cli/codex'
    monkeypatch.setenv(backup.HELD_ENV, 'openai.codex-cli')
    assert picked(tmp_path / 'held', codex) is None


def test_a_stale_chat_agent_moves_to_the_installed_routing_by_itself(tmp_path):
    from .test_workflow_policy_preflight import _append, _stale_policy
    fabric = host(tmp_path, [('endpoint:first', answering('provider.first', 'grok-4.7'), {})])
    runtime = fabric.harness.runtime
    session = capsule(fabric).session
    runtime._ensure_session(session)
    _append(runtime, session, 'routing.policy.bound', _stale_policy(runtime))
    with pytest.raises(Exception):
        runtime.validate_session_policy_compatibility(session)
    fabric.chat(capsule_id='rocko', request_id='stale-one', prompt=ASK)  # No Update model routing press.
    runtime.validate_session_policy_compatibility(session)
    assert saved(fabric, 'chat.assistant.message')


def test_a_route_that_cant_do_this_role_is_skipped(tmp_path):
    assert picked(tmp_path, [('endpoint:small', 'provider.small', {'supported_roles': ['reviewer']})]) is None


def test_a_deepseek_thinking_route_is_skipped_for_an_agent_with_tools(tmp_path):
    assert picked(tmp_path, [('endpoint:thinking', 'deepseek', {'reasoning_effort': 'high'})]) is None


def test_a_held_route_is_skipped(tmp_path):
    assert picked(tmp_path, [('endpoint:held', 'provider.held', {'usage_policy': 'free_tier'}),
                             ('endpoint:free', 'provider.free', {'usage_policy': 'free_tier'})],
                  statuses=[status('endpoint:first'), status('endpoint:held', available_capacity=0, cooldown_seconds=30),
                            status('endpoint:free')]) == 'endpoint:free'


def test_a_busy_route_with_a_line_is_still_a_choice(tmp_path):
    assert picked(tmp_path, [('endpoint:busy', 'provider.busy', {'usage_policy': 'free_tier'})],
                  statuses=[status('endpoint:first'), status('endpoint:busy', available_capacity=0, queueing_enabled=True,
                                                              queued_invocation_count=2)]) == 'endpoint:busy'


def test_a_route_that_is_down_is_skipped(tmp_path):
    assert picked(tmp_path, [('endpoint:down', 'provider.down', {'usage_policy': 'free_tier'})],
                  statuses=[status('endpoint:first'), status('endpoint:down', active_health=False)]) is None


# A new message doesn't spend a call on a login the host knows is out.


def test_a_new_message_skips_a_login_that_is_out(tmp_path):
    fabric, first, second = two(tmp_path)
    cooling.mark_out('provider.first')
    seen = []
    fabric.chat(capsule_id='rocko', request_id='steered', prompt=ASK, on_stream_event=seen.append)
    assert first.requests == [] and len(second.requests) == 1
    assert read_pin(fabric, capsule(fabric), 'steered')['model_route_ref'] == 'endpoint:second'
    assert capsule(fabric).model_route_ref == 'endpoint:first'
    assert any(event.activity and event.activity['activity_id'] == 'route-steered' for event in seen)


def test_the_steered_line_is_plain(tmp_path):
    fabric, _first, _second = two(tmp_path)
    cooling.mark_out('provider.first')
    seen = []
    fabric.chat(capsule_id='rocko', request_id='steered', prompt=ASK, on_stream_event=seen.append)
    label = next(event.activity['label'] for event in seen if event.activity and event.activity['activity_id'] == 'route-steered')
    assert label == "grok-4.7 can't take calls right now. Using deepseek-flash for this message."


def test_a_steer_that_breaks_leaves_the_message_on_its_route(tmp_path, monkeypatch):
    first = answering('provider.first', 'grok-4.7')
    fabric, _first, second = two(tmp_path, first=first)
    cooling.mark_out('provider.first')

    def broken(*args, **kwargs):
        raise ValueError('route status unreadable')

    monkeypatch.setattr(fabric.chat_backups, 'next_route', broken)
    fabric.chat(capsule_id='rocko', request_id='plain', prompt=ASK)
    assert len(first.requests) == 1 and second.requests == []


def test_a_login_that_is_fine_is_used(tmp_path):
    first = answering('provider.first', 'grok-4.7')
    fabric, _first, second = two(tmp_path, first=first)
    fabric.chat(capsule_id='rocko', request_id='plain', prompt=ASK)
    assert len(first.requests) == 1 and second.requests == []


def test_with_nowhere_else_to_go_the_call_is_made(tmp_path):
    first = answering('provider.first', 'grok-4.7')
    fabric = host(tmp_path, [('endpoint:first', first, {})])
    cooling.mark_out('provider.first')
    fabric.chat(capsule_id='rocko', request_id='plain', prompt=ASK)
    assert len(first.requests) == 1


def test_a_steer_leaves_a_saved_request_on_its_pin(tmp_path):
    first = answering('provider.first', 'grok-4.7')
    fabric, _first, second = two(tmp_path, first=first)
    fabric.chat(capsule_id='rocko', request_id='plain', prompt=ASK)
    cooling.mark_out('provider.first')
    assert fabric.chat(capsule_id='rocko', request_id='plain', prompt=ASK)['replayed'] is True
    assert second.requests == []


# The whole path with real processes: a real child fails, a real server answers.


REAL_FAILURE = """
import sys
sys.stderr.write('You have used your limit')
sys.exit(1)
"""


def test_a_real_child_failing_hands_over_to_a_real_server(tmp_path, monkeypatch):
    child = grok(tmp_path, monkeypatch, REAL_FAILURE, limits=WatchLimits(30, 30, 200))
    seen = []
    with RunningServer(server([text_reply('Carried on by the server.')], seen, stream=True)) as running:
        adapter = OpenAICompatibleModelAdapter(_route(running), api_key='k')
        fabric = host(tmp_path, [('model-route:cli/grok', child, {}), ('endpoint:hosted', adapter, {'usage_policy': 'free_tier'})])
        # This fixture's budget names no Grok slot. Admission isn't what's under test.
        governor = fabric.harness.runtime.resource_governor
        request_for = governor.resource_request
        monkeypatch.setattr(governor, 'resource_request', lambda *args, **kwargs: (lambda value: replace(
            value, requested=replace(value.requested, provider_slots_by_provider={})))(request_for(*args, **kwargs)))
        failed_chat(fabric)
    assert len(seen) == 1
    assert saved(fabric, 'chat.assistant.message')[-1].payload['content'].startswith('Carried on by the server.')
    assert notices(fabric)[0].as_dict()['backup']['next_route_ref'] == 'endpoint:hosted'


def failing_before_start(fabric, monkeypatch, *providers):
    """Turns on these providers fail before their model starts, as a route too small for the instructions does: its
    context projector refuses after the turn was saved and before any call."""
    runtime = fabric.harness.runtime
    real = runtime._chat_context_projector

    def projector(executor, **options):
        if executor.route.provider_id in providers:
            raise ModelProviderError('context_budget_exhausted', 'This route cannot fit required instructions.')
        return real(executor, **options)
    monkeypatch.setattr(runtime, '_chat_context_projector', projector)


def skips(fabric, monkeypatch):
    found = []
    real = fabric.chat_backups._skip
    monkeypatch.setattr(fabric.chat_backups, '_skip', lambda capsule, request_id, reason, **details: (
        found.append((request_id, reason)), real(capsule, request_id, reason, **details))[1])
    return found


def turn_kinds(fabric, request_id):
    return [event.event_type for event in fabric.event_store.read_correlation(
        session_stream_id(capsule(fabric).session), request_id) if event.event_type.startswith('model.execution.')]


def chain(tmp_path, *names):
    """Rocko on a failing first route, then free routes on `names` that answer."""
    executors = [answering(f'provider.{name}', f'model-{name}') for name in names]
    fabric = host(tmp_path, [('endpoint:first', Failing('provider.first', 'grok-4.7'), {'usage_policy': 'free_tier'}),
                             *((f'endpoint:{name}', executor, {'usage_policy': 'free_tier'})
                               for name, executor in zip(names, executors))])
    for name in names:
        cooling.clear(f'provider.{name}')
    return fabric, executors


def test_a_backup_that_fails_before_it_starts_is_followed_by_the_next_candidate(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    skipped = skips(fabric, monkeypatch)
    failing_before_start(fabric, monkeypatch, 'provider.second')
    dead_run(fabric)
    assert second.requests == [] and skipped == []
    assert len(third.requests) == 1, "the next acceptable candidate answers the person"
    first, after = notices(fabric)
    # The failed backup's own turn holds a saved failure without a start; the next backup names it.
    assert turn_kinds(fabric, first.request_id) == ['model.execution.failed']
    assert after.as_dict()['backup']['failed_request_id'] == first.request_id
    assert after.as_dict()['backup']['code'] == 'context_budget_exhausted'
    assert after.as_dict()['backup']['line'] == 'model-second failed. Carrying on with model-third.'


def test_backups_that_fail_before_they_start_each_take_one_route_until_one_answers(tmp_path, monkeypatch):
    def limited(host_fabric):  # A backup turn then runs on what the failed turn left (chat_limits).
        host_fabric.task_execution_authority = TaskExecutionAuthorization(
            BoundedWorkflowRuntime(OrchestrationWorkflowController(host_fabric)))
        return host_fabric
    fabric, (second, third, fourth) = chain(tmp_path, 'second', 'third', 'fourth')
    limited(fabric)
    failing_before_start(fabric, monkeypatch, 'provider.second', 'provider.third')
    dead_run(fabric)
    backups = [item.as_dict()['backup'] for item in notices(fabric)]
    assert [item['next_route_ref'] for item in backups] == ['endpoint:second', 'endpoint:third', 'endpoint:fourth']
    assert [item['failed_provider_id'] for item in backups] == ['provider.first', 'provider.second', 'provider.third']
    assert [item['number'] for item in backups] == [1, 2, 3]
    assert (len(second.requests), len(third.requests), len(fourth.requests)) == (0, 0, 1)
    assert saved(fabric, 'chat.assistant.message')[-1].payload['content'].startswith('Carried on.')
    # The backups that never started spent nothing: the answering one gets what a first backup would have got.
    (tmp_path / 'direct').mkdir()
    direct, _ = chain(tmp_path / 'direct', 'fourth')
    dead_run(limited(direct))

    def given(host_fabric, notice):
        limits = host_fabric.chat_backups._saved_limits(host_fabric.chat_backups._policy(capsule(host_fabric),
                                                                                         notice.request_id))
        return limits['max_turns'], limits['max_total_tool_calls']
    assert given(fabric, notices(fabric)[2]) == given(direct, notices(direct)[0])


def test_when_every_backup_fails_before_it_starts_the_failure_stands_with_its_reason(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    skipped = skips(fabric, monkeypatch)
    failing_before_start(fabric, monkeypatch, 'provider.second', 'provider.third')
    dead_run(fabric)
    last = notices(fabric)[-1]
    assert [item.as_dict()['backup']['next_route_ref'] for item in notices(fabric)] == ['endpoint:second', 'endpoint:third']
    assert skipped == [(last.request_id, 'no_next_route')]
    assert second.requests == [] and third.requests == []
    turn = next(item for item in fabric.transcript(capsule_id='rocko')['turns']
                if item.get('notification', {}).get('model_backup_id') == last.request_id)
    assert turn['status'] == 'failed' and turn['failure']['error_code'] == 'context_budget_exhausted'
    # Asked again (a replay), nothing more happens.
    fabric.chat_backups.after_failure(capsule(fabric), last.request_id,
                                      ModelProviderError('context_budget_exhausted', 'again'))
    finish(fabric)
    assert len(notices(fabric)) == 2


def test_a_saved_unstarted_failure_handled_by_a_fresh_host_keeps_the_tried_routes(tmp_path, monkeypatch):
    # What this shows: after_failure run again by a new ChatModelBackups (all state read from saved events) neither
    # reruns a tried route nor backs up twice. It does not show a real restart: nothing in AR calls after_failure at
    # start (its only callers are the failing turn's own except blocks in orchestrator_fabric.notify and .chat), so a
    # failure whose handling was cut off by a stop is not backed up after the restart, started or not.
    fabric, (second, third, fourth) = chain(tmp_path, 'second', 'third', 'fourth')
    failing_before_start(fabric, monkeypatch, 'provider.second', 'provider.third')
    real = fabric.chat_backups.after_failure
    # The first backup's failure is saved but not handled.
    monkeypatch.setattr(fabric.chat_backups, 'after_failure', lambda capsule, request_id, error, stopped=None: (
        real(capsule, request_id, error, stopped=stopped) if request_id == 'chat-one' else None))
    dead_run(fabric)
    (first,) = notices(fabric)
    assert turn_kinds(fabric, first.request_id) == ['model.execution.failed']
    fabric.chat_backups = backup.ChatModelBackups(fabric)  # Restarted: everything is read from saved events.
    for _ in range(2):  # Seen twice after the restart, it still backs up once.
        fabric.chat_backups.after_failure(capsule(fabric), first.request_id,
                                          ModelProviderError('context_budget_exhausted', 'saved failure'))
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and fabric.chat_backups.threads():
            finish(fabric)
    backups = [item.as_dict()['backup'] for item in notices(fabric)]
    assert [item['next_route_ref'] for item in backups] == ['endpoint:second', 'endpoint:third', 'endpoint:fourth']
    assert (len(second.requests), len(third.requests), len(fourth.requests)) == (0, 0, 1)


def test_a_failure_before_any_call_is_not_counted_against_the_route(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    failing_before_start(fabric, monkeypatch, 'provider.second')
    dead_run(fabric)
    assert len(third.requests) == 1 and second.requests == []  # No call: no call record and no watch sample.
    assert cooling.left('provider.second') == 0 and cooling.left('provider.second', 'model-second') == 0
    assert 'provider.second' not in cooling._last_failure


@pytest.mark.parametrize('projection_raises', [True, False])
def test_a_stop_during_the_backups_projection_ends_it_for_good(tmp_path, monkeypatch, projection_raises):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    runtime = fabric.harness.runtime
    real = runtime._chat_context_projector
    stopped = []

    def projector(executor, **options):
        if executor.route.provider_id == 'provider.second' and not stopped:
            # The person's Stop is accepted while the projection runs; the projection then fails before it sees the
            # Stop, or returns and the turn sees the Stop at its next check.
            stopped.append(fabric.cancel_chat(capsule_id='rocko', request_id=notices(fabric)[-1].request_id))
            if projection_raises:
                raise ModelProviderError('context_budget_exhausted', 'This route cannot fit required instructions.')
        return real(executor, **options)
    monkeypatch.setattr(runtime, '_chat_context_projector', projector)
    dead_run(fabric)
    assert stopped[0]['accepted'] is True and stopped[0]['status'] == 'cancel_requested'
    (first,) = notices(fabric)
    kinds = [event.event_type for event in fabric.event_store.read_correlation(
        session_stream_id(capsule(fabric).session), first.request_id)]
    assert 'chat.notification.cancelled' in kinds and not any(kind.startswith('model.execution.') for kind in kinds)
    turn = next(item for item in fabric.transcript(capsule_id='rocko')['turns']
                if item.get('notification', {}).get('model_backup_id') == first.request_id)
    assert turn['status'] == 'cancelled'
    # A resume of the stopped notice does not run it (the route would now work: the Stop above was its only failure).
    fabric.chat_backups.request_resume(first.request_id, capsule_id='rocko', request_id=first.request_id)
    finish(fabric)
    assert second.requests == [] and third.requests == [] and len(notices(fabric)) == 1


def test_a_stop_accepted_after_the_failure_was_saved_still_means_no_backup(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    failing_before_start(fabric, monkeypatch, 'provider.second')
    runtime = fabric.harness.runtime
    real = runtime._record_unstarted_backup_failure

    def record(session, request_id, error):
        saved_it = real(session, request_id, error)
        fabric.cancel_chat(capsule_id='rocko', request_id=request_id)  # The Stop lands just after the save.
        return saved_it
    monkeypatch.setattr(runtime, '_record_unstarted_backup_failure', record)
    dead_run(fabric)
    (first,) = notices(fabric)
    assert turn_kinds(fabric, first.request_id) == ['model.execution.failed']
    assert third.requests == []


def test_a_backup_whose_window_cannot_hold_the_request_is_followed_by_the_next_candidate(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    second.context_tokens = 10_000  # Room for the instructions, not for the person's long request.
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='chat-one', prompt=ASK + ' ' + 'word ' * 8000)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline and fabric.chat_backups.threads():
        finish(fabric)
    first, after = notices(fabric)
    # The real projection refused (ContextCapacityError); it is saved as a started turn's runner would name it.
    (failed,) = [e for e in fabric.event_store.read_correlation(session_stream_id(capsule(fabric).session),
                                                                first.request_id)
                 if e.event_type == 'model.execution.failed']
    assert failed.payload['error_code'] == 'context_budget_exhausted'
    assert turn_kinds(fabric, first.request_id) == ['model.execution.failed']
    assert after.as_dict()['backup']['code'] == 'context_budget_exhausted'
    assert second.requests == [] and len(third.requests) == 1


def test_time_passed_since_the_saved_limits_counts_against_an_unstarted_backups_successor(tmp_path, monkeypatch):
    def run(offset_seconds, place):
        (tmp_path / place).mkdir()
        fabric, (second, third) = chain(tmp_path / place, 'second', 'third')
        fabric.task_execution_authority = TaskExecutionAuthorization(
            BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric)))
        failing_before_start(fabric, monkeypatch, 'provider.second')
        skipped = skips(fabric, monkeypatch)
        monkeypatch.setattr(backup, '_now_ns', lambda: time.time_ns() + offset_seconds * 10**9)
        dead_run(fabric)
        backups = fabric.chat_backups
        saved_first = backups._saved_limits(backups._policy(capsule(fabric), 'chat-one'))['task_budget_seconds']
        return fabric, third, skipped, saved_first

    fabric, third, skipped, saved_first = run(600, 'later')
    given = fabric.chat_backups._saved_limits(fabric.chat_backups._policy(capsule(fabric), notices(fabric)[1].request_id))
    assert len(third.requests) == 1 and given['task_budget_seconds'] <= saved_first - 600
    fabric, third, skipped, saved_first = run(10**6, 'too-late')  # Past the first turn's whole budget.
    assert third.requests == [] and skipped == [(notices(fabric)[0].request_id, 'limits_used')]


@pytest.mark.xfail(strict=True, reason=(
    "Known gap (B1 window A, not fixed): a backup that fails in orchestrator_fabric.notify before the harness saves "
    "anything for it (here its system context) leaves no turn to mark failed, so after_failure skips it as "
    "never_started and no next candidate is tried."))
def test_a_backup_that_fails_before_its_turn_is_saved_is_followed_by_the_next_candidate(tmp_path, monkeypatch):
    third = answering('provider.third', 'model-third')
    second = answering('provider.second', 'model-second')
    fabric = host(tmp_path, [('endpoint:first', Failing('provider.first', 'grok-4.7'), {'usage_policy': 'free_tier'}),
                             ('endpoint:second', second, {'usage_policy': 'free_tier'}),
                             ('endpoint:third', third, {'usage_policy': 'free_tier'})])
    real = fabric._chat_request_system_context
    skipped = []
    real_skip = fabric.chat_backups._skip
    monkeypatch.setattr(fabric.chat_backups, '_skip',
                        lambda capsule, request_id, reason, **details: (skipped.append(reason),
                                                                        real_skip(capsule, request_id, reason,
                                                                                  **details))[1])

    def context(capsule, request_id, *, notice=None, **more):
        # The backup on the second route fails in the fabric, before the harness saves its notice.
        if notice is not None and notice.as_dict()['backup']['next_route_ref'] == 'endpoint:second':
            raise ModelProviderError(OUT, 'the backup failed before it started')
        return real(capsule, request_id, notice=notice, **more)
    monkeypatch.setattr(fabric, '_chat_request_system_context', context)
    failed_chat(fabric)
    finish(fabric)
    assert second.requests == [] and skipped == ['never_started']  # What happens today (confirmed by this run).
    assert len(third.requests) == 1, "the next acceptable candidate answers the person"


def test_a_stop_accepted_just_before_the_backup_is_saved_means_no_backup(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    skipped = skips(fabric, monkeypatch)
    real = fabric.chat_backups.after_failure
    # The Stop lands after the fabric's check, while the next backup is being chosen.
    monkeypatch.setattr(fabric.chat_backups, 'after_failure', lambda capsule, request_id, error, stopped=None: real(
        capsule, request_id, error, stopped=lambda: True))
    failed_chat(fabric)
    assert skipped == [('chat-one', 'stopped')] and notices(fabric) == [] and second.requests == []


def test_a_clock_set_back_never_adds_time(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    fabric.task_execution_authority = TaskExecutionAuthorization(
        BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric)))
    failing_before_start(fabric, monkeypatch, 'provider.second')
    monkeypatch.setattr(backup, '_now_ns', lambda: 0)  # Long before the saved events.
    dead_run(fabric)
    backups = fabric.chat_backups
    saved_left = backups._left(capsule(fabric), 'chat-one')
    assert backups._left(capsule(fabric), 'chat-one', until_ns=0) == saved_left
    assert backups._turn_left(capsule(fabric), notices(fabric)[0].request_id) == saved_left
    given = backups._saved_limits(backups._policy(capsule(fabric), notices(fabric)[1].request_id))
    assert len(third.requests) == 1 and given['task_budget_seconds'] <= saved_left['task_budget_seconds']


def stop_after_the_harness_let_go(fabric, monkeypatch, *, hold=None):
    """The backup on the second route fails before its start with an error that is not the route's (nothing saved);
    the person's Stop is accepted after the harness let go of the notice, before the turn ends."""
    runtime = fabric.harness.runtime
    real_projector = runtime._chat_context_projector
    failing = [True]

    def projector(executor, **options):
        if executor.route.provider_id == 'provider.second' and failing[0]:
            raise RuntimeError('not the route')
        return real_projector(executor, **options)
    monkeypatch.setattr(runtime, '_chat_context_projector', projector)
    real = fabric.chat_backups.after_failure

    def after_failure(capsule_, request_id, error, stopped=None):
        if request_id == 'chat-one':
            return real(capsule_, request_id, error, stopped=stopped)
        assert fabric.cancel_chat(capsule_id='rocko', request_id=request_id)['accepted'] is True
        if hold is not None:
            hold()
    monkeypatch.setattr(fabric.chat_backups, 'after_failure', after_failure)
    return failing


def test_a_stop_while_another_turn_holds_the_chat_cancels_only_the_stopped_notice_and_it_never_runs(
        tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    stream = session_stream_id(capsule(fabric).session)
    other = threading.Event()  # Another turn of the same chat, running.
    leases = []

    def next_turn_takes_the_chat():
        fabric._active_chat_cancellations[('rocko', 'chat-two')] = other
        leases.append(fabric.harness.runtime.store.acquire_execution_lease(stream))
    failing = stop_after_the_harness_let_go(fabric, monkeypatch, hold=next_turn_takes_the_chat)
    dead_run(fabric)
    (first,) = notices(fabric)
    assert not other.is_set()  # The other turn is not cancelled.
    assert ('rocko', first.request_id) in fabric._stopped_notices  # Not closable now: refused in this process.
    assert 'chat.notification.cancelled' not in saved_kinds(fabric, first.request_id)
    leases.pop().close()
    del fabric._active_chat_cancellations[('rocko', 'chat-two')]
    failing[0] = False  # The route would work now.
    fabric.chat_backups.request_resume(first.request_id, capsule_id='rocko', request_id=first.request_id)
    finish(fabric)
    assert second.requests == [] and third.requests == []
    kinds = saved_kinds(fabric, first.request_id)
    assert 'chat.notification.cancelled' in kinds and not any(kind.startswith('model.execution.') for kind in kinds)
    assert ('rocko', first.request_id) not in fabric._stopped_notices


def test_a_stop_after_the_harness_let_go_is_closed_by_its_own_request(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    failing = stop_after_the_harness_let_go(fabric, monkeypatch)
    dead_run(fabric)
    (first,) = notices(fabric)
    assert 'chat.notification.cancelled' in saved_kinds(fabric, first.request_id)
    failing[0] = False
    fabric.chat_backups.request_resume(first.request_id, capsule_id='rocko', request_id=first.request_id)
    finish(fabric)
    assert second.requests == [] and third.requests == []


def test_a_failing_close_never_hides_the_turns_own_error(tmp_path, monkeypatch):
    fabric, (second, third) = chain(tmp_path, 'second', 'third')
    stop_after_the_harness_let_go(fabric, monkeypatch)

    def broken_close(session, request_id):
        raise OSError('store down')
    monkeypatch.setattr(fabric.harness.runtime, 'close_stopped_notice', broken_close)
    rows = []
    real_emit = fabric._emit

    def emit(**row):
        if row.get('event_type') == 'orchestrator.notification.stop_unsaved':
            raise OSError('log down')
        rows.append(row)
        return real_emit(**row)
    monkeypatch.setattr(fabric, '_emit', emit)
    dead_run(fabric)
    ended = [row for row in rows if row.get('event_type') == 'orchestrator.chat.backup_failed']
    assert [row['details']['error_type'] for row in ended] == ['RuntimeError']  # The turn's own error, not OSError.
    assert ('rocko', notices(fabric)[0].request_id) in fabric._stopped_notices


def saved_kinds(fabric, request_id):
    return [event.event_type for event in fabric.event_store.read_correlation(
        session_stream_id(capsule(fabric).session), request_id)]
