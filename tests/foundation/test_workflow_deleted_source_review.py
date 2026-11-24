"""Independent review must prove an authorized deletion, not merely skip it."""
from types import SimpleNamespace
import hashlib

import pytest

from agent_rocko import workflow_workspace_review as review


@pytest.mark.parametrize('mode', ['valid', 'missing', 'wrong_copy', 'wrong_path',
    'old_content', 'incomplete', 'unauthorized', 'recreated'])
def test_deleted_source_requires_current_absence_and_scoped_read(monkeypatch, mode):
    path = 'obsolete.py'
    record = dict(experiment_id='owned', path=path, exists=False, sha256=None,
        content='', size_bytes=0, full_content=True)
    records = [record]
    if mode == 'missing':
        records = []
    elif mode == 'wrong_copy':
        record['experiment_id'] = 'another'
    elif mode == 'wrong_path':
        record['path'] = 'elsewhere.py'
    elif mode == 'old_content':
        record.update(exists=True, sha256='a'*64, content='old', size_bytes=3)
    elif mode == 'incomplete':
        record['full_content'] = False
    options = dict(experiment_id='owned', deletable_paths=[path])
    if mode == 'unauthorized':
        options['deletable_paths'] = []
    fabric = SimpleNamespace(workspace_experiments=object(),
        task_workspace_authority=SimpleNamespace(assignment_context=lambda *args:
            dict(state='active', options=options)))
    monkeypatch.setattr(review, 'required_paths', lambda *args: [path])
    monkeypatch.setattr(review, '_reads', lambda *args, **kwargs: records)
    def deleted(*args, **kwargs):
        if mode == 'unauthorized':
            raise ValueError('worker deletion not granted')
    monkeypatch.setattr(review, '_deleted_change', deleted)
    current = dict(exists=False)
    if mode == 'recreated':
        current.update(exists=True, sha256='b'*64, total_lines=1)
    monkeypatch.setattr('agent_rocko.workspace_file_edits.read_file',
        lambda *args, **kwargs: current)
    run = lambda: review.validate_approval(fabric, {}, {'capsule_id':'reviewer','workload_id':'review'},
        operation_id='operation', attempt=1, request_id='request')
    if mode == 'valid':
        run()
    else:
        with pytest.raises(ValueError):
            run()


@pytest.mark.parametrize('mode', ['empty', 'baseline', 'changes', 'no_receipt',
    'replayed', 'wrong_path', 'wrong_copy', 'not_granted', 'missing_removed', 'stale_removed'])
def test_absence_requires_worker_delete_and_removed_revision(monkeypatch, mode):
    digest = hashlib.sha256(b'' if mode == 'empty' else b'removed').hexdigest()
    args = dict(experiment_id='owned', path='obsolete.py', expected_sha256=digest)
    result = dict(experiment_id='owned', path='obsolete.py', deleted=True, sha256=None, replayed=False)
    receipt = dict(attempt=1, operation_id='operation')
    rows = [dict(tool_id='application.workspaces.delete_file', arguments=args, result=result)]
    if mode == 'no_receipt':
        rows = []
    elif mode == 'replayed':
        result['replayed'] = True
    elif mode == 'wrong_path':
        args['path'] = 'another.py'
    elif mode == 'wrong_copy':
        args['experiment_id'] = 'other'
    reviewer = []
    if mode in {'baseline', 'stale_removed'}:
        reviewer = [dict(tool_id='application.workspaces.baseline_file', result=dict(
            experiment_id='owned', path='obsolete.py', exists=True, full_content=True,
            sha256=digest if mode == 'baseline' else 'a'*64))]
    elif mode == 'changes':
        reviewer = [dict(tool_id='application.workspaces.changes', result=dict(
            experiment_id='owned', changes=[dict(path='obsolete.py', after=None, before={'sha256':digest})]))]
    worker = dict(workload_id='edit', capsule_id='worker', depends_on=[])
    spec = dict(workload_id='review', capsule_id='reviewer', depends_on=['edit'])
    config = dict(original_workloads=[worker, spec], policy=dict(file_scopes={'edit':['obsolete.py']}))
    fabric = SimpleNamespace(_operation_outputs=lambda operation:{'edit':receipt},
        task_workspace_authority=SimpleNamespace(assignment_context=lambda *args:dict(
            state='active', options=dict(experiment_id='owned',
                deletable_paths=[] if mode == 'not_granted' else ['obsolete.py']))))
    monkeypatch.setattr('agent_rocko.recorded_model_identity._output_record',
        lambda *args, **kwargs:(None, {'request_id':'worker-request'}, None))
    monkeypatch.setattr(review, '_reads', lambda *args, **kwargs:rows)
    run = lambda:review._deleted_change(fabric, config, spec, 'operation', 'owned', 'obsolete.py', reviewer)
    if mode in {'empty','baseline','changes'}:
        run()
    else:
        with pytest.raises(ValueError, match='deletion receipt or removed revision'):
            run()


@pytest.mark.parametrize('mode',['retained','another_owner','replanned'])
def test_reviewer_recovery_uses_only_verified_unreplaced_worker_output(monkeypatch,mode):
    receipt=dict(operation_id='old-operation',workload_id='edit',capsule_id='worker',role='worker',
        attempt=1,artifact={'sha256':'a'*64})
    worker=dict(workload_id='edit',capsule_id='worker',depends_on=[])
    spec=dict(workload_id='review',capsule_id='reviewer',depends_on=['edit'])
    config=dict(owner_capsule_id='owner',original_workloads=[worker,spec],
        policy=dict(file_scopes={'edit':['obsolete.py']}))
    source=dict(operation=dict(owner_capsule_id='other' if mode=='another_owner' else 'owner',
        workloads=[dict(workload_id='edit',state='completed',attempt=1)]),outputs={'edit':receipt})
    fabric=SimpleNamespace(_operation_outputs=lambda operation:{},
        _operation_plan=lambda operation:dict(workloads=[worker,spec] if mode=='replanned' else [spec],
            workflow_context={'prior_outputs':{'edit':receipt}}),
        operation=lambda operation:source,
        task_workspace_authority=SimpleNamespace(assignment_context=lambda *args:dict(state='active',
            options=dict(experiment_id='owned',deletable_paths=['obsolete.py']))))
    monkeypatch.setattr('agent_rocko.recorded_model_identity._output_record',
        lambda *args, **kwargs:(None,{'request_id':'old-request'},None))
    calls=[]
    def reads(*args,**kwargs):
        calls.append(kwargs)
        assert kwargs['operation_id']=='old-operation'
        assert kwargs['tools']=={'application.workspaces.delete_file'}
        return [dict(tool_id='application.workspaces.delete_file',arguments=dict(experiment_id='owned',
            path='obsolete.py',expected_sha256=hashlib.sha256(b'').hexdigest()),result=dict(
                experiment_id='owned',path='obsolete.py',deleted=True,sha256=None,replayed=False))]
    monkeypatch.setattr(review,'_reads',reads)
    cache={}
    run=lambda:review._deleted_change(fabric,config,spec,'new-operation','owned','obsolete.py',[],cache=cache)
    if mode=='retained':
        run();run()
        assert len(calls)==1
    else:
        with pytest.raises(ValueError):run()
        assert calls==[]


def test_evidence_bound_failure_is_a_typed_block(monkeypatch):
    from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
    def refuse(*args,**kwargs):raise HarnessEventStoreIntegrityError('bound')
    fabric=SimpleNamespace(_operation_authority=lambda _:SimpleNamespace(stream_id='stream'),
                           event_store=SimpleNamespace(read_correlation=refuse))
    with pytest.raises(ValueError,match='read bound'):
        review._reads(fabric,operation_id='operation',workload_id='worker',attempt=1,request_id='request')
