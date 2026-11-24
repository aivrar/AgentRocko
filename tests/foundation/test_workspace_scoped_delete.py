"""Deletion uses the existing exact-CAS service and the original task budget."""
import json
import pytest
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_task_tools import workspace_task_projections
from .test_task_workspace_authorization import setup_task,run,_payload,_clear,_ToolExecutor


@pytest.mark.parametrize('permission',['delete','edit_only','none'])
def test_scoped_delete_crosses_real_task_and_file_boundaries(tmp_path,monkeypatch,permission):
    from .test_task_workspace_authorization import OPTIONS
    env=setup_task(tmp_path,monkeypatch,granted=permission!='none',
        options={**OPTIONS,**({'deletable_paths':['pyproject.toml']} if permission=='delete' else {})})
    (env.root/'preserve.txt').write_text('Unrelated fixture data stays intact.',encoding='utf-8')
    source=(env.fabric.source_root/'pyproject.toml').read_bytes()
    def worker(request,**kwargs):
        step=len(env.worker.requests)
        if step==0:
            reply=('',(ModelToolCall('read-before-delete','application_workspaces_file',
                {'experiment_id':'copy','path':'pyproject.toml'}),))
        elif step==1:
            result=json.loads([m.content for m in request.messages if m.role=='tool'][-1])
            reply=('',(ModelToolCall('delete-exact','application_workspaces_delete_file',
                {'experiment_id':'copy','path':'pyproject.toml',
                 'expected_sha256':result['result']['result']['sha256']}),))
        else:reply=('Deleted the authorized obsolete file.',())
        env.worker.responses.append(reply)
        return _ToolExecutor.execute(env.worker,request,**kwargs)
    def reviewer(request,**kwargs):
        step=len(env.reviewer.requests);doc=_payload(request)
        if step==0:
            reply=('',(ModelToolCall('inspect-changes','application_workspaces_changes',{'experiment_id':'copy'}),))
        elif step==1:
            result=json.loads([m.content for m in request.messages if m.role=='tool'][-1])
            deleted=next(row for row in result['result']['result']['changes'] if row['path']=='pyproject.toml')
            assert deleted['after'] is None
            # delfix1: revfix1's rule, an approval reads each changed file in full; a deleted one reads as absent.
            reply=('',(ModelToolCall('read-deleted','application_workspaces_file',
                {'experiment_id':'copy','path':'pyproject.toml'}),))
        else:
            result=json.loads([m.content for m in request.messages if m.role=='tool'][-1])
            assert result['result']['result']['exists'] is False
            reply=(json.dumps({'schema_version':2,'plan_sha256':doc['plan_sha256'],
                'verdict':'approved','summary':'Verified deletion in owned-copy changes.',
                'evidence_sha256':[d['artifact_sha256'] for d in doc['dependencies']],
                'blocking_findings':[],'suggested_tasks':[]}),())
        env.reviewer.responses.append(reply)
        return _ToolExecutor.execute(env.reviewer,request,**kwargs)
    monkeypatch.setattr(env.worker,'execute',worker);monkeypatch.setattr(env.reviewer,'execute',reviewer)
    if permission=='none':  # delfix1: with no grant the workflow is refused at its creation, as for every ungranted task.
        with pytest.raises(ValueError,match='no active workspace permission'):
            env.prepare()
        assert not env.worker.requests and not env.reviewer.requests
        assert (env.root/'pyproject.toml').read_bytes()==source
    elif permission=='delete':
        result=run(env)
        assert result['status']=='accepted',result
        assert not (env.root/'pyproject.toml').exists()
        assert run(env)['status']=='accepted'
        assert len(env.worker.requests)==3
        assert len(env.auth._records(env.owner,'task'))==2  # original grant plus one write attempt
    else:
        result=run(env)
        assert result['status']=='blocked',result
        assert (env.root/'pyproject.toml').read_bytes()==source
    assert (env.fabric.source_root/'pyproject.toml').read_bytes()==source
    assert (env.root/'preserve.txt').read_text()=='Unrelated fixture data stays intact.'
    assert env.native.calls==[]
    _clear(env.broker)
