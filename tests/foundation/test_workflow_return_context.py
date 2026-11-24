"""Source244: the return context is composed from typed parts, equals the old bytes when it fits, and a started turn
replays its stored bytes."""
import hashlib
from types import SimpleNamespace

import pytest

from agent_rocko.workflow_return_context import RULE_NO_CARD, compose
from .legacy_return_context_oracle import legacy
from .test_workflow_full_auto_context import completed


def _both(scenario, notice, value):
    fabric = scenario.fabric
    capsule = fabric._chat_capsule('rocko')
    shown = SimpleNamespace(request_id=notice.request_id, as_dict=lambda: value)
    new = fabric._chat_request_system_context(capsule, notice.request_id, notice=shown)
    base = fabric._request_context_base(capsule, notice.request_id)
    old = legacy(fabric, capsule, notice.request_id, base, value, value['completion']['workflow_id'])
    return new, old


@pytest.mark.parametrize('status', ['blocked', 'accepted'])
@pytest.mark.parametrize('rounds', [1, 3])
@pytest.mark.parametrize('mode', ['full_auto', 'approval_guided'])
def test_a_context_that_fits_is_byte_identical_to_the_old_one(tmp_path, monkeypatch, status, rounds, mode):
    scenario, _, _, notice = completed(tmp_path, monkeypatch, mode=mode)
    value = notice.as_dict()
    value['completion'].update(status=status, round_count=rounds)
    new, old = _both(scenario, notice, value)
    assert new == old
    assert ("the user's task is not finished" in new) is (status == 'blocked' and mode == 'full_auto')
    assert ('Its bounded rounds list' in new) is (rounds > 1)


@pytest.mark.parametrize('compact', ['fits', 'too_big', 'none'])
def test_a_card_too_big_falls_back_to_the_compact_card_then_to_the_omitted_rule(tmp_path, monkeypatch, compact):
    scenario, _, authority, notice = completed(tmp_path, monkeypatch)
    monkeypatch.setattr(authority, 'workflow_continuation_context', lambda *a: '\nCARD ' + 'x' * 40000)
    small = {'fits': '\nThe full Full-auto policy from the original request still governs; compact.',
             'too_big': '\nCOMPACT ' + 'y' * 40000, 'none': ''}[compact]
    monkeypatch.setattr(authority, 'compact_workflow_continuation_context', lambda *a: small)
    logged, emit = [], scenario.fabric._emit
    monkeypatch.setattr(scenario.fabric, '_emit', lambda **event: logged.append(event) or emit(**event))
    value = notice.as_dict()
    value['completion']['status'] = 'blocked'
    new, old = _both(scenario, notice, value)
    assert new == old and 'CARD x' not in new
    assert ('still governs; compact.' in new) is (compact == 'fits')
    assert (RULE_NO_CARD in new) is (compact != 'fits')
    card = [e['details']['card'] for e in logged if e['event_type'] == 'orchestrator.workflow_return.context']
    assert card == ['compact' if compact == 'fits' else 'omitted']
    layers = [e['details']['layer'] for e in logged if e['event_type'] == 'orchestrator.optional_layer.dropped']
    assert layers == ['execution_continuation'] + (['compact_continuation'] if compact == 'too_big' else [])


def test_layers_are_kept_in_priority_order_and_the_dropped_ones_named():
    sizes = []

    def fits(candidate):
        sizes.append(len(candidate))
        return 'SYNTH' not in candidate and 'Final response:' not in candidate
    context, facts = compose('BASE', request_id='r', workflow_id='w', status='blocked', round_count=1,
                             card='\nCARD', compact_card=None, workspace_card='\nWORKSPACE', fits=fits)
    assert facts == {'framed': True, 'card': 'full', 'dropped': [('final_response_guidance', facts['dropped'][0][1])]}
    assert context.index('\nCARD') < context.index('\nWORKSPACE') and 'ended blocked' in context
    plain, facts = compose('BASE', request_id='r', workflow_id='w', status='blocked', round_count=1,
                           card='', compact_card=None, workspace_card='', fits=lambda candidate: True)
    assert facts['card'] == 'none' and facts['framed'] is False and 'ended blocked' not in plain


def test_a_started_turn_replays_its_stored_bytes(tmp_path, monkeypatch):
    scenario, _, authority, notice = completed(tmp_path, monkeypatch)
    fabric = scenario.fabric
    capsule = fabric._chat_capsule('rocko')
    bound = fabric._chat_request_system_context(capsule, notice.request_id, notice=notice) + '\nNO REBUILD MAKES THIS'
    digest = hashlib.sha256(bound.encode()).hexdigest()
    from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
    fabric.event_store.append_command(command_id='stored-test-notice', command={},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=notice.request_id,
        events=(HarnessEventSpec('chat.notification.message', {'content': notice.content,
                                                               'system_context_sha256': digest}),
                HarnessEventSpec('model.execution.started', {'system_context_sha256': digest}),
                HarnessEventSpec('turn.context.stored', {'system_context': bound,
                                                             'system_context_sha256': digest})))
    monkeypatch.setattr(authority, 'workflow_continuation_context', lambda *a: '\nA CHANGED CARD')
    assert fabric._chat_request_system_context(capsule, notice.request_id) == bound
