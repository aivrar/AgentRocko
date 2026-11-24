"""A refused plan says which workload and what to do, so the model fixes it in one turn."""
import pytest

from agent_rocko.orchestration_workflow_plan import _plan
from agent_rocko.workflow_test_stage import merged_stage_refusal
from agent_rocko.workflow_workspace_scopes import validate_assignments


def test_the_refusal_says_how_to_split_the_step():
    message = merged_stage_refusal('impl')
    assert 'impl' in message and 'two workloads' in message and 'depending on that worker' in message


def writers(tmp_scopes, workloads):
    fabric = type('Fabric', (), {'task_workspace_authority': None})()
    return validate_assignments(fabric, {'policy': {'file_scopes': tmp_scopes}, 'original_workloads': workloads,
                                         'original_request': {'request': 1}})


EDITOR = dict(workload_id='impl', capsule_id='worker', role='worker', routing_phase='operation.workspace-edit.worker')


def test_a_budget_on_a_test_step_says_so_and_a_bad_number_still_says_the_range():
    step = dict(EDITOR, prompt='Run the tests', depends_on=[], max_output_tokens=256, task_budget_seconds=240)
    other = dict(EDITOR, workload_id='other', prompt='Edit', depends_on=[], max_output_tokens=256)
    with pytest.raises(ValueError, match='host test step'):
        _plan([dict(step, test_command={'runtime': 'python', 'arguments': ['t.py'], 'timeout_seconds': 30}), other])
    with pytest.raises(ValueError, match='from 1 to 86400'):  # Source307b raised the range from 900.
        _plan([dict(step, task_budget_seconds=86401), other])
    _plan([dict(step, task_budget_seconds=901), other])  # Inside the range now.


def test_scopes_on_a_merged_test_step_name_the_problem():
    with pytest.raises(ValueError, match='must cover every editing worker') as caught:
        writers({'impl': ['a.py']}, [dict(EDITOR, test_command={'runtime': 'python'}, depends_on=[])])
    assert 'Editing workers: []' in str(caught.value) and 'two workloads' in str(caught.value)


def test_scopes_on_the_wrong_name_show_both_lists():
    with pytest.raises(ValueError, match='must cover every editing worker') as caught:
        writers({'other': ['a.py']}, [dict(EDITOR, depends_on=[])])
    assert "Editing workers: ['impl']. Scoped: ['other']." in str(caught.value)
    assert 'two workloads' not in str(caught.value)
