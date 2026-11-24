"""Omitting file scopes cannot conceal a missing original workspace grant."""
from types import SimpleNamespace
import pytest
from agent_rocko.workflow_workspace_scopes import validate_assignments


def config():
    return {'original_request':{'verified':'task-origin'},'policy':{},'original_workloads':[
        {'workload_id':'impl','capsule_id':'outside-project','role':'worker',
         'routing_phase':'operation.workspace-edit.worker','depends_on':[]}]}


@pytest.mark.parametrize('grant',[None,{'state':'revoked'}])
def test_impossible_worker_is_rejected_before_queue_or_inference(grant):
    fabric=SimpleNamespace(task_workspace_authority=SimpleNamespace(assignment_context=lambda *a:grant))
    with pytest.raises(ValueError,match='impl.*no active workspace permission'):
        validate_assignments(fabric,config())


def test_reader_only_job_does_not_require_an_edit_grant():
    c=config();c['original_workloads'][0]['routing_phase']='operation.application-service.worker'
    validate_assignments(SimpleNamespace(task_workspace_authority=None),c)


def test_active_grant_still_needs_explicit_reviewed_paths():
    fabric=SimpleNamespace(task_workspace_authority=SimpleNamespace(assignment_context=lambda *a:
        {'state':'active','options':{'editable_paths':['index.html','app.js']}}))
    with pytest.raises(ValueError,match='require explicit file_scopes') as error:
        validate_assignments(fabric,config())
    assert 'index.html' in str(error.value) and 'app.js' in str(error.value)
