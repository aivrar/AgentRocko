"""Research preparation checks the actual task grant without spending it."""
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
from agent_rocko.product_resource_policy import ProductHostCapacity, build_default_product_resource_configuration
from .test_public_research_workflow import setup
from . import test_task_execution_authorization as support


def task_origin(scenario):
    capsule=scenario.fabric._chat_capsule('rocko')
    stream=session_stream_id(capsule.session)
    scenario.fabric.event_store.append_command(command_id='requirements-user',command={'prompt':support.PROMPT},
        stream_id=stream,stream_kind='session',session=capsule.session,operation_id=None,
        correlation_id='requirements-user',events=(HarnessEventSpec('chat.user.message',{'content':support.PROMPT}),))
    event=scenario.fabric.event_store.read_correlation(stream,'requirements-user')[-1]
    return dict(kind='user_message',stream_id=stream,event_id=event.event_id,event_hash=event.event_hash,capsule_id='rocko')


@pytest.mark.parametrize('failure',['absent','off','revoked','expired'])
def test_missing_or_dead_permission_rejects_preview_and_create_before_inference(tmp_path,monkeypatch,failure):
    scenario,runtime,transport=setup(tmp_path,monkeypatch)
    authority=scenario.fabric.task_execution_authority
    if failure!='absent':
        authority.grant(support.USER,capsule_id='rocko',request_id='requirements-user',prompt=support.PROMPT,
            options={'mode':'full_auto','max_effects':2,'allow_public_research':failure!='off'})
    origin=task_origin(scenario)
    if failure=='revoked':authority.revoke(support.USER,capsule_id='rocko',request_id='requirements-user')
    if failure=='expired':
        expiry=authority._records(scenario.fabric._chat_capsule('rocko'),'requirements-user')[0].payload['expires_at_ns']
        monkeypatch.setattr('agent_rocko.task_execution_authorization.time',SimpleNamespace(time_ns=lambda:expiry))
    args=dict(owner_capsule_id='rocko',workloads=scenario.workloads,policy={'max_workers':2},_continuation={'origin':origin})
    with pytest.raises(PermissionError,match='Public research'):
        scenario.controller.preview_context(**args)
    with pytest.raises(PermissionError,match='Public research'):
        scenario.controller.create(workflow_id=scenario.workflow_id,command_id='research-preflight',**args)
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert not scenario.worker.requests and not transport.calls
    support._clear(scenario.broker)


def test_preview_without_origin_is_honestly_unresolved_and_granted_preview_spends_nothing(tmp_path,monkeypatch):
    scenario,runtime,transport=setup(tmp_path,monkeypatch)
    authority=scenario.fabric.task_execution_authority
    args=dict(owner_capsule_id='rocko',workloads=scenario.workloads,policy={'max_workers':2})
    preview=scenario.controller.preview_context(**args)
    assert next(row for row in preview['workloads'] if row['workload_id']=='wa')['public_research_permission']['state']=='original_request_required'
    authority.grant(support.USER,capsule_id='rocko',request_id='requirements-user',prompt=support.PROMPT,
        options={'mode':'full_auto','max_effects':2,'allow_public_research':True})
    origin=task_origin(scenario)
    args['_continuation']={'origin':origin}
    preview=scenario.controller.preview_context(**args)
    assert next(row for row in preview['workloads'] if row['workload_id']=='wa')['public_research_permission']['state']=='available_at_preview'
    # Source203: the preview states the network capacity the host checked for the research worker.
    research=next(row for row in preview['workloads'] if row['workload_id']=='wa')['tool_access']['public_research']
    assert research['tools'] and set(research['tools'])<={'web.search','web.read_page'}
    assert min(research['worker_network_bytes_per_second'].values())>0
    assert research['network_capacity']=='checked; reserved when the worker is admitted'
    assert authority.status(support.USER,capsule_id='rocko')['grants'][0]['effects_used']==0
    scenario.controller.create(workflow_id=scenario.workflow_id,command_id='research-preflight',**args)
    original=scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    authority.revoke(support.USER,capsule_id='rocko',request_id='requirements-user')
    # An exact create replay is not a fresh authorization or new work.
    scenario.controller.create(workflow_id=scenario.workflow_id,command_id='research-preflight',**args)
    assert scenario.controller._journal(scenario.workflow_id).snapshot()['config']==original
    assert not scenario.worker.requests and not transport.calls
    support._clear(scenario.broker)


@pytest.mark.parametrize('failure', ['absent', 'off'])
def test_a_research_refusal_says_how_the_person_allows_it(tmp_path, monkeypatch, failure):
    # Source204: a chat reply can't grant research; the refusal names the box and says to send again.
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    authority = scenario.fabric.task_execution_authority
    if failure == 'off':
        authority.grant(support.USER, capsule_id='rocko', request_id='requirements-user', prompt=support.PROMPT,
            options={'mode': 'full_auto', 'max_effects': 2, 'allow_public_research': False})
    args = dict(owner_capsule_id='rocko', workloads=scenario.workloads, policy={'max_workers': 2},
                _continuation={'origin': task_origin(scenario)})
    with pytest.raises(PermissionError) as refused:
        scenario.controller.preview_context(**args)
    assert 'Allow public web research for this message' in str(refused.value)
    assert 'a chat reply alone does not allow it' in str(refused.value)
    support._clear(scenario.broker)


@pytest.mark.parametrize('cpu,ram',[(1000,2*1024**3),(64000,512*1024**3)])
def test_default_worker_has_bounded_research_capacity_on_small_and_large_hosts(cpu,ram):
    config=build_default_product_resource_configuration(ProductHostCapacity(cpu,ram,256))
    worker=config.phase_resources['worker']
    assert 0<worker.network_send_bytes_per_second<=config.budget.total.network_send_bytes_per_second
    assert 0<worker.network_receive_bytes_per_second<=config.budget.total.network_receive_bytes_per_second
    # No unused network reservation is added to review or foreground phases.
    for phase in ('reviewer','chat'):
        assert config.phase_resources[phase].network_send_bytes_per_second==0
        assert config.phase_resources[phase].network_receive_bytes_per_second==0


def test_saved_zero_network_policy_is_not_widened_by_provider_rebinding():
    original=build_default_product_resource_configuration(ProductHostCapacity(2000,4*1024**3,32)).as_dict()
    original['phase_resources']['worker']['network_receive_bytes_per_second']=0
    original['phase_resources']['worker']['network_send_bytes_per_second']=0
    restored=GlobalResourceConfiguration.from_dict(original)
    rebound=restored.with_phase_provider_routes({'chat':'lead','worker':'local','reviewer':'review'})
    assert rebound.phase_resources['worker'].network_receive_bytes_per_second==0
    assert rebound.phase_resources['worker'].network_send_bytes_per_second==0
