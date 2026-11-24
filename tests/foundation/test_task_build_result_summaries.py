"""Authors can find the outcome in one page without losing review evidence."""
from copy import deepcopy
import json

import pytest

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_application_services import _specialist_service
from .test_task_build_author_tools import context


def qualification_result(accepted=True):
    return {
        'candidate_id': 'candidate-plan-fixture',
        'candidate_qualification': {
            'status': 'qualified' if accepted else 'rejected',
            'delta': {'payload': {'full_saved_plan': 'preserve this' * 1000}},
        },
        'qualification_outcome': {
            'accepted': accepted,
            'check_results': [dict(check_id='check-' + str(i),
                status='passed' if accepted else 'failed', evidence_sha256=str(i) * 64)
                for i in range(3)],
            'native_results': [dict(status='completed', returncode=0 if accepted else 1,
                log_sha256=str(i + 3) * 64, log_bytes=120, log_truncated=False,
                receipt={'full_lease': 'retained privately' * 1000},
                log_path='/private/qualification.log') for i in range(3)],
        },
        'promotion_performed': False, 'replayed': False,
    }


def invoke(tmp_path, tool_id, arguments, result):
    calls = []
    services = _specialist_service('self_build.manage', calls, result=result)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/child-author'))
    tool = registry.resolve(tool_id, '1.0.0')
    observed = tool.handler(context(tmp_path), tool.definition.validate_arguments(arguments))
    assert len(calls) == 1
    assert calls[0]['principal_id'] == 'capsule/child-author'
    assert tool.definition.approval_required
    return observed


@pytest.mark.parametrize('accepted', [True, False])
def test_qualification_exposes_verdict_and_logs_in_one_page_without_mutating_journal(tmp_path, accepted):
    original = qualification_result(accepted)
    before = deepcopy(original)
    observed = invoke(tmp_path, 'application.self_build.qualify',
                      {'candidate_id': original['candidate_id']}, original)
    result = observed['result']
    assert result['accepted'] is accepted
    assert result['candidate_id'] == original['candidate_id']
    assert result['qualification_status'] == original['candidate_qualification']['status']
    assert result['check_results'] == original['qualification_outcome']['check_results']
    for actual, full in zip(result['native_results'], original['qualification_outcome']['native_results']):
        assert actual == {key: full[key] for key in (
            'status', 'returncode', 'log_sha256', 'log_bytes', 'log_truncated')}
    assert result['promotion_performed'] is False
    assert original == before
    text = json.dumps(observed, separators=(',', ':'))
    assert len(text.encode()) < 2048
    assert '/private/' not in text and 'full_saved_plan' not in text
    assert ('independent review' if accepted else 'failed qualification') in result['next_action']


def test_preparation_returns_exact_next_candidate_without_copying_build_plan(tmp_path):
    original = dict(candidate_id='candidate-plan-fixture', plan_sha256='a' * 64,
        build_id='build-fixture', candidate_tree_sha256='b' * 64, change_count=2,
        required_check_ids=['check-0', 'check-1', 'check-2'], replayed=False,
        qualification_execution_performed=False, review_performed=False,
        promotion_performed=False, source_repository_unchanged=True,
        candidate_plan={'retained': 'full exact saved plan' * 1000})
    before = deepcopy(original)
    observed = invoke(tmp_path, 'application.self_build.prepare_saved',
        dict(proposal_ref='c' * 64, approval_id='stable-approval'), original)
    result = observed['result']
    assert result['candidate_id'] == original['candidate_id']
    assert result['required_check_ids'] == original['required_check_ids']
    assert result['plan_sha256'] == original['plan_sha256']
    assert result['next_tool'] == 'application.self_build.qualify'
    assert result['qualification_execution_performed'] is False
    assert result['review_performed'] is False
    assert result['promotion_performed'] is False
    assert len(json.dumps(observed).encode()) < 2048
    assert original == before
