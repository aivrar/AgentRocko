"""A completion keeps the user's goal and finite execution guidance, not new grants."""
from dataclasses import replace
import hashlib
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_task_execution_authorization import USER
from .test_workflow_completion_delivery import _create
from .test_workflow_task_requirements import create_from_user

GOAL = 'After the independent review, render the saved robot story and save it in my library.'


def completed(tmp_path, monkeypatch, *, mode='full_auto', version=17, prompt=GOAL,
              grant_prompt=None, manual=False):
    import agent_rocko.task_execution_authorization as module
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = TaskExecutionAuthorization(runtime)
    scenario.fabric.task_execution_authority = authority
    if mode != 'missing':
        with monkeypatch.context() as legacy:
            legacy.setattr(module, '_POLICY_VERSION', version)
            authority.grant(USER, capsule_id='rocko', request_id='requirements-user',
                prompt=prompt if grant_prompt is None else grant_prompt,
                options={'mode': mode, 'max_effects': 3 if mode == 'full_auto' else 0})
    if manual:
        _create(scenario, runtime)
    else:
        create_from_user(scenario, runtime, prompt)
    assert scenario.run()['status'] == 'accepted'
    # Source312a: a result turn is held open while review recommendations are undecided. These tests are about the
    # return itself, so the lead's decisions are already on record.
    from agent_rocko.workflow_revisions import suggestion_id
    runtime.delivery.journal.decide_suggestions(scenario.workflow_id, [
        {'suggestion_id': suggestion_id(task), 'title': task['title'], 'disposition': 'leave',
         'rationale': 'Outside this request.'}
        for task in scenario.controller.read(scenario.workflow_id)['suggested_tasks']],
        command_id='decided-before-return')
    runtime._complete(scenario.controller._journal(scenario.workflow_id))
    notice = runtime.completion_notice(scenario.workflow_id)
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    runtime.delivery.journal.reserve_turn(config, notice.request_id)
    _clear(scenario.broker)
    return scenario, runtime, authority, notice


def test_completion_supplies_verified_goal_and_production_recipe_without_reserving_actions(tmp_path, monkeypatch):
    scenario, _, authority, notice = completed(tmp_path, monkeypatch)
    capsule = scenario.fabric._chat_capsule('rocko')
    before = authority._records(capsule, 'requirements-user')
    context = scenario.fabric._chat_request_system_context(capsule, notice.request_id, notice=notice)
    assert GOAL in context, 'Callback lost the original user task and stopped at its report'
    assert 'Host execution mode: full auto, at most 3' in context
    assert 'application.vme.production' in context
    assert 'not necessarily its final product' in context
    assert authority._records(capsule, 'requirements-user') == before
    assert authority._records(capsule, notice.request_id) == ()


@pytest.mark.parametrize('status', ['blocked', 'accepted'])
def test_a_blocked_full_auto_return_says_the_task_is_not_finished_and_logs_it(tmp_path, monkeypatch, status):
    # Source194 (auditor 162055): the opening is replaced only for a blocked return, and the log's framed flag says so.
    scenario, _, _, notice = completed(tmp_path, monkeypatch)
    value = notice.as_dict()
    value['completion']['status'] = status
    shown = SimpleNamespace(request_id=notice.request_id, as_dict=lambda: value)
    logged, emit = [], scenario.fabric._emit
    monkeypatch.setattr(scenario.fabric, '_emit', lambda **event: logged.append(event) or emit(**event))
    capsule = scenario.fabric._chat_capsule('rocko')
    context = scenario.fabric._chat_request_system_context(capsule, notice.request_id, notice=shown)
    framed = [event['details']['framed'] for event in logged
              if event['event_type'] == 'orchestrator.workflow_return.context']
    assert framed == [status == 'blocked']
    assert ("the user's task is not finished" in context) is (status == 'blocked')
    assert ('Current host turn: report the completed workflow' in context) is (status != 'blocked')


@pytest.mark.parametrize('limit', [None, 1])
def test_an_optional_layer_left_out_for_size_logs_its_name_and_sizes(tmp_path, monkeypatch, limit):
    # Source209: each optional layer that does not fit leaves one row; a context that fits leaves none.
    scenario, _, _, notice = completed(tmp_path, monkeypatch)
    value = notice.as_dict()
    value['completion']['status'] = 'blocked'
    shown = SimpleNamespace(request_id=notice.request_id, as_dict=lambda: value)
    if limit is not None:
        monkeypatch.setattr('agent_rocko.harness_routing.MAX_ROUTED_PROMPT_BYTES', limit)  # retfix1: bind()'s bound
    logged, emit = [], scenario.fabric._emit
    monkeypatch.setattr(scenario.fabric, '_emit', lambda **event: logged.append(event) or emit(**event))
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric._chat_request_system_context(capsule, notice.request_id, notice=shown)
    rows = [event['details'] for event in logged if event['event_type'] == 'orchestrator.optional_layer.dropped']
    if limit is None:
        assert rows == []
        return
    layers = [row['layer'] for row in rows]
    assert {'execution_continuation', 'final_response_guidance', 'blocked_opening'} <= set(layers)
    assert len(layers) == len(set(layers))  # One row per layer.
    for row in rows:
        assert row['core_bytes'] > row['core_limit_bytes'] == 1 and row['context_limit_bytes'] == 32 * 1024
        assert row['workflow_id'] == scenario.workflow_id


@pytest.mark.parametrize('case', ['legacy', 'guided', 'missing', 'manual'])
def test_existing_guided_and_manual_completion_context_stays_report_only(tmp_path, monkeypatch, case):
    scenario, _, authority, notice = completed(tmp_path, monkeypatch,
        version=16 if case == 'legacy' else 17,
        mode={'guided': 'approval_guided', 'missing': 'missing'}.get(case, 'full_auto'),
        manual=case == 'manual')
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority.workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id) == ''
    context = scenario.fabric._chat_request_system_context(capsule, notice.request_id, notice=notice)
    assert GOAL not in context and 'Host execution mode: full auto' not in context


def test_accepted_context_replays_exactly_after_revoke_and_expiry_without_renewal(tmp_path, monkeypatch):
    scenario, _, authority, notice = completed(tmp_path, monkeypatch)
    capsule = scenario.fabric._chat_capsule('rocko')
    fabric = scenario.fabric
    context = fabric._chat_request_system_context(capsule, notice.request_id, notice=notice)
    from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
    fabric.event_store.append_command(command_id='accepted-test-notice', command={},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=notice.request_id,
        events=(HarnessEventSpec('chat.notification.message', {'content': notice.content,
            'system_context_sha256': hashlib.sha256(context.encode()).hexdigest()}),))
    authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
    grant = authority._records(capsule, 'requirements-user')[0]
    monkeypatch.setattr('agent_rocko.task_execution_authorization.time',
        SimpleNamespace(time_ns=lambda: grant.payload['expires_at_ns'] + 1))
    assert fabric._chat_request_system_context(capsule, notice.request_id) == context
    status = authority.status(USER, capsule_id='rocko')['grants'][0]
    assert status['state'] == 'revoked' and status['effects_used'] == 0


@pytest.mark.parametrize('case', ['request', 'owner', 'prompt'])
def test_wrong_completion_owner_and_changed_root_prompt_never_gain_a_continuation_card(tmp_path, monkeypatch, case):
    scenario, _, authority, notice = completed(tmp_path, monkeypatch,
        grant_prompt='A different request' if case == 'prompt' else None)
    capsule = scenario.fabric._chat_capsule('rocko')
    if case == 'owner':
        capsule = replace(capsule, capsule_id='someone-else')
    with pytest.raises(MediatedToolPermissionDenied):
        authority.workflow_continuation_context(capsule,
            'another-request' if case == 'request' else notice.request_id, scenario.workflow_id)


def test_large_original_task_is_not_truncated_or_replaced_by_worker_instructions(tmp_path, monkeypatch):
    prompt = GOAL + '\n' + 'Long original task. ' * 300
    scenario, _, authority, notice = completed(tmp_path, monkeypatch, prompt=prompt)
    capsule = scenario.fabric._chat_capsule('rocko')
    card = authority.workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id)
    assert 'too large' in card and 'inspect the saved original task' in card
    assert 'original_user_request' not in card and 'Host execution mode: full auto' not in card


def test_continuation_card_never_overflows_the_system_context_limit(tmp_path, monkeypatch):
    scenario, _, authority, notice = completed(tmp_path, monkeypatch)
    capsule = scenario.fabric._chat_capsule('rocko')
    fabric = scenario.fabric
    full = authority.workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id)
    # Leave room for the existing notification, but not a full production card.
    monkeypatch.setattr(fabric, '_capsule_system_context', lambda _c: 'x' * 29000)
    context = fabric._chat_request_system_context(capsule, notice.request_id, notice=notice)
    assert len(context.encode()) <= 32 * 1024
    # retfix1: with the 32 KiB system_context the bound that binds (not a 16K skill cap), the full card is out and
    # the smaller compact card, which carries the original task, may still fit.
    assert full not in context and 'Continuation guidance did not fit' not in context
    assert '"original_execution_policy"' in context and GOAL in context


@pytest.mark.parametrize('version', [17, 18])
def test_completion_uses_original_grant_recipe_version_without_renewing_authority(tmp_path, monkeypatch, version):
    from agent_rocko.task_execution_authorization import _context_text
    scenario, _, authority, notice = completed(tmp_path, monkeypatch, version=version)
    capsule = scenario.fabric._chat_capsule('rocko')
    before = authority._records(capsule, 'requirements-user')
    card = authority.workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id)
    assert card.startswith(_context_text(3, version))
    assert ('comfy-private-start' in card) == (version == 18)
    authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
    revoked = authority._records(capsule, 'requirements-user')
    assert authority.workflow_continuation_context(capsule, notice.request_id, scenario.workflow_id) == card
    assert authority._records(capsule, 'requirements-user') == revoked
    assert len(revoked) == len(before) + 1
    assert authority._records(capsule, notice.request_id) == ()
