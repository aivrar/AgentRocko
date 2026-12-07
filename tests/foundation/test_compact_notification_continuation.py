"""New continuation cards retain canonical tasks without repeated policy prose."""
import hashlib
import json

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec,session_stream_id
from agent_rocko.harness_routing import MAX_ROUTED_PROMPT_BYTES
from agent_rocko.task_execution_authorization import _context_text
from .test_task_execution_authorization import USER
from .test_workflow_full_auto_context import completed,GOAL


def accept(scenario,notice,context):
    capsule=scenario.fabric._chat_capsule('rocko')
    scenario.fabric.event_store.append_command(command_id='accepted-compact-test',command={},
        stream_id=session_stream_id(capsule.session),stream_kind='session',session=capsule.session,
        operation_id=None,correlation_id=notice.request_id,
        events=(HarnessEventSpec('chat.notification.message',{'content':notice.content,
            'system_context_sha256':hashlib.sha256(context.encode()).hexdigest()}),
            HarnessEventSpec('turn.context.stored',{'system_context':context,
            'system_context_sha256':hashlib.sha256(context.encode()).hexdigest()})))


def pad_past_the_bound(s,c,n,monkeypatch,over=2500):
    # retfix1: the bound that binds is the runtime's 32 KiB system_context (the core keeps bind()'s own bound), so
    # pad the capsule context until the full card is `over` bytes past it; the compact card is >5000 smaller.
    monkeypatch.setattr(s.fabric,'_capsule_system_context',lambda _c:'x')
    roomy=s.fabric._chat_request_system_context(c,n.request_id,notice=n)
    pad='x'*(1+32*1024-len(roomy.encode())+over)
    monkeypatch.setattr(s.fabric,'_capsule_system_context',lambda _c:pad)
    return roomy


def test_compact_card_retains_exact_task_and_immutable_limits_without_new_effects(tmp_path,monkeypatch):
    prompt=GOAL+'\n'+'p'*2000
    s,_,a,n=completed(tmp_path,monkeypatch,version=52,prompt=prompt)
    c=s.fabric._chat_capsule('rocko');before=a._records(c,'requirements-user')
    full=a.workflow_continuation_context(c,n.request_id,s.workflow_id)
    compact=a.compact_workflow_continuation_context(c,n.request_id,s.workflow_id)
    assert full.startswith(_context_text(3,52)) and len(compact)<len(full)-5000
    facts=next(json.loads(line)['original_execution_policy'] for line in compact.splitlines()
        if line.startswith('{"original_execution_policy"'))
    assert facts=={'mode':'full_auto','policy_version':52,'max_effects':3,
        'allow_public_research':False,'browser_origins':[]}
    assert json.loads(compact.splitlines()[-1])=={'original_user_request':prompt}
    assert full in pad_past_the_bound(s,c,n,monkeypatch)
    context=s.fabric._chat_request_system_context(c,n.request_id,notice=n)
    assert compact in context and full not in context
    assert 'Follow the original user request in the continuation card below' in context
    assert len((s.fabric.harness.runtime.system_prompt+'\n\n'+context).encode())<=MAX_ROUTED_PROMPT_BYTES
    assert len(context.encode())<=32*1024
    assert a._records(c,'requirements-user')==before and a._records(c,n.request_id)==()
    accept(s,n,context)
    a.revoke(USER,capsule_id='rocko',request_id='requirements-user')
    assert s.fabric._chat_request_system_context(c,n.request_id)==context


def test_fd99_accepted_omitted_wording_keeps_its_hash_after_compact_is_available(tmp_path,monkeypatch):
    s,_,a,n=completed(tmp_path,monkeypatch,version=52,prompt=GOAL+'\n'+'p'*2000)
    c=s.fabric._chat_capsule('rocko')
    pad_past_the_bound(s,c,n,monkeypatch)
    with monkeypatch.context() as old:
        old.setattr(a,'compact_workflow_continuation_context',None)
        context=s.fabric._chat_request_system_context(c,n.request_id,notice=n)
    assert 'Continuation guidance did not fit' in context and 'original_user_request' not in context
    accept(s,n,context)
    assert s.fabric._chat_request_system_context(c,n.request_id)==context


def test_fitting_full_card_is_still_preferred_and_its_bytes_are_unchanged(tmp_path,monkeypatch):
    s,_,a,n=completed(tmp_path,monkeypatch,version=17)
    c=s.fabric._chat_capsule('rocko');full=a.workflow_continuation_context(c,n.request_id,s.workflow_id)
    context=s.fabric._chat_request_system_context(c,n.request_id,notice=n)
    assert full in context and full.startswith(_context_text(3,17))
    assert 'original_execution_policy' not in context


def test_over4096_byte_original_stays_an_exact_saved_task_reference(tmp_path,monkeypatch):
    s,_,a,n=completed(tmp_path,monkeypatch,version=52,prompt=GOAL+'\n'+'p'*4100)
    c=s.fabric._chat_capsule('rocko')
    full=a.workflow_continuation_context(c,n.request_id,s.workflow_id)
    assert a.compact_workflow_continuation_context(c,n.request_id,s.workflow_id)==full
    assert 'too large' in full and 'original_user_request' not in full


@pytest.mark.parametrize('core',['about_21k','over_the_core_bound'])
def test_retfix1_a_21k_core_keeps_the_full_card_and_over_the_core_bound_falls_back_to_compact(tmp_path,monkeypatch,core):
    # Real workflows today: a core of 19.7K-21.2K characters lost the full card to a 16K skill-text cap.
    s,_,a,n=completed(tmp_path,monkeypatch,version=52,prompt=GOAL+'\n'+'p'*2000)
    c=s.fabric._chat_capsule('rocko')
    full=a.workflow_continuation_context(c,n.request_id,s.workflow_id)
    compact=a.compact_workflow_continuation_context(c,n.request_id,s.workflow_id)
    prompt=s.fabric.harness.runtime.system_prompt
    monkeypatch.setattr(s.fabric,'_capsule_system_context',lambda _c:'x')
    small=s.fabric._chat_request_system_context(c,n.request_id,notice=n)
    room=21000-len(prompt+'\n\n'+small)
    assert full in small and room>0
    monkeypatch.setattr(s.fabric,'_capsule_system_context',lambda _c:'x'*(1+room))
    if core=='over_the_core_bound':
        monkeypatch.setattr('agent_rocko.harness_routing.MAX_ROUTED_PROMPT_BYTES',20000)
    logged,emit=[],s.fabric._emit
    monkeypatch.setattr(s.fabric,'_emit',lambda **event:logged.append(event) or emit(**event))
    context=s.fabric._chat_request_system_context(c,n.request_id,notice=n)
    cards=[e['details']['card'] for e in logged if e['event_type']=='orchestrator.workflow_return.context']
    dropped=[e['details']['layer'] for e in logged if e['event_type']=='orchestrator.optional_layer.dropped']
    if core=='about_21k':
        assert 16*1024<len(prompt+'\n\n'+context)<=21000
        assert full in context and 'original_execution_policy' not in context
        assert cards==['full'] and dropped==[]
    else:
        assert compact in context and full not in context
        assert len((prompt+'\n\n'+context).encode())<=20000
        assert cards==['compact'] and dropped==['execution_continuation']
