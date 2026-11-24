"""Historical waiting evidence must not promise current execution after interruption."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.workflow_delivery_origin import resolve_workflow_continuation
from .test_production_wait_yield import setup
from .test_mediated_tool_execution import _turn_runner
from .test_production_stage_delivery import scenario, USER  # noqa: F401
from .test_workflow_completion_delivery import _execution_context


@pytest.mark.parametrize('changed', ['stop', 'progress', 'revocation'])
def test_interrupted_wait_reconstruction_reports_saved_evidence_without_reexecution(tmp_path, monkeypatch, changed):
    env, registry, provider, runner, request, calls, snapshot = setup(tmp_path)
    def interrupted(*_args, **_kwargs):
        raise RuntimeError('interrupted before waiting outcome')
    monkeypatch.setattr(runner, '_persist_outcome', interrupted)
    with pytest.raises(RuntimeError, match='before waiting outcome'):
        runner.run(request)
    if changed=='stop':
        snapshot['active']=False
        snapshot['state']='paused'
    elif changed=='progress':
        snapshot['stage']='render'
    else:
        snapshot.pop('follow_up')
    restarted, _ = _turn_runner(env, provider, registry)
    result=restarted.run(request)
    assert result.final_result.finish_reason=='production_wait'
    assert 'saved checks' in result.final_result.content
    assert 'current execution and notification status are unconfirmed' in result.final_result.content
    assert 'Background work continues' not in result.final_result.content
    assert 'fresh checks' not in result.final_result.content
    assert len(provider.requests)==len(calls)==2
    # Completed historical outcomes remain exact, including this qualified notice.
    again, _ = _turn_runner(env, provider, registry)
    assert again.run(request).final_result==result.final_result
    assert len(provider.requests)==len(calls)==2


def test_valid_new_task_keeps_status_when_old_root_grant_is_malformed(scenario, monkeypatch):  # noqa: F811
    s=scenario
    monkeypatch.setattr(s.workflow.delivery,'_loop',lambda: s.workflow.delivery._stop.wait())
    s.workflow.delivery.start()
    old=s.producer._save(s.row,state='running',stage='speech')
    s.producer._active='stage-story'
    old_root=s.delivery.journal.root(old.document['stage_delivery']['root_id'])
    old_capsule, old_source=s.delivery._origin(old_root)
    authority=s.fabric.task_execution_authority
    old_correlation=authority._correlation('rocko',old_source.correlation_id)
    read=authority.store.read_correlation
    def malformed(stream,correlation,*args,**kwargs):
        rows=read(stream,correlation,*args,**kwargs)
        if correlation==old_correlation and rows:
            payload=dict(rows[0].payload)
            payload['schema_version']=True
            # Inject malformed retained authority only at the detached read boundary.
            # No actual journal/event hash is changed or represented as valid storage.
            rows=(SimpleNamespace(**{**vars(rows[0]),'payload':payload}),*rows[1:])
        return rows
    execute=s.worker.execute
    observed=[]
    def inspect(request,**kwargs):
        context=replace(_execution_context(s,request),principal=ApplicationPrincipal.internal(
            'capsule/rocko',('media:read',)))
        lineage=resolve_workflow_continuation(s.workflow,context,owner_capsule_id='rocko',command_id=context.request_id)
        assert lineage!={'origin':old_root['origin']} and 'origin' in lineage
        assert s.delivery.wait_evidence(context,old) is None
        with monkeypatch.context() as m:
            m.setattr(authority.store,'read_correlation',malformed)
            result=s.producer.binding(fabric=s.fabric).handler(context,
                dict(action='status',production_id='stage-story',summary=True))
            assert result['production_id']=='stage-story' and 'follow_up' not in result
        assert s.producer._load('stage-story','capsule/rocko')==old
        assert s.delivery.journal.root(old_root['root_id'])==old_root
        observed.append(True)
        return execute(request,**kwargs)
    s.worker.execute=inspect
    s.worker.responses.append(('Saved production status remains available.',()))
    try:
        result=s.registry.invoke('orchestrators.chat',ApplicationServiceContext('new-status-send',USER),
            dict(action='send',capsule_id='rocko',request_id='new-status-task',prompt='How is my saved story?',
                stream=False,execution_policy=dict(mode='full_auto',max_effects=8)))
        assert result.ok and observed==[True], result
    finally:
        s.producer._active=None
        s.workflow.delivery.stop(5)
