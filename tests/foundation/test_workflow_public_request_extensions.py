"""Published request discovery must accept supported recovery and continuation requests."""
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.harness_request_schemas import harness_request_schemas
from .test_harness_request_discovery import _read


@pytest.mark.parametrize('extension', ['recovery', 'revision', 'campaign', 'finish_campaign'])
def test_public_discovery_accepts_current_workflow_extensions_and_rejects_bad_fields(extension):
    examples = _read({'action': 'examples', 'capability_id': 'orchestrators.manage'})['examples']
    payload = deepcopy(next(e['payload'] for e in examples if e['payload'].get('action') == 'create_workflow'))
    if extension == 'recovery':
        value = {'retry_once': True, 'fallback_capsules': {},
                 'minimum_context_tokens': 16384, 'privacy': 'remote_allowed'}
        payload['policy']['failure_recovery'] = value
    elif extension == 'revision':
        value = {'workflow_id': 'prior-workflow', 'revision': 1, 'rationale': 'Correct the saved result',
                 'accepted_suggestions': [], 'source_outputs': [
                     {'workload_id': 'worker', 'artifact_sha256': 'a' * 64,
                      'target_workload_ids': [payload['workloads'][0]['workload_id']]}]}
        payload['revision_source'] = value
    elif extension == 'campaign':
        value = {'campaign_id': 'plan', 'expected_version': 0, 'max_versions': 4}
        payload['campaign'] = value
    else:
        payload = {'action': 'control_workflow', 'workflow_id': 'current-workflow',
                   'control': 'finish_campaign', 'command_id': 'finish-plan',
                   'expected_version': 1, 'decisions': [], 'rationale': 'All required work reviewed'}
        value = payload
    schema = harness_request_schemas()['orchestration-workflow-request.schema.json']
    validator = Draft202012Validator(schema)
    validator.validate(payload)
    # Consumers receive the same current contract, not an older on-disk version.
    assert _read({'action': 'schema', 'schema_id': 'orchestration-workflow-request.schema.json'})['schema'] == schema
    value['invented_field'] = True
    assert not validator.is_valid(payload)


def test_finish_campaign_requires_its_fields_and_other_controls_refuse_them():
    validator = Draft202012Validator(harness_request_schemas()['orchestration-workflow-request.schema.json'])
    payload = {'action': 'control_workflow', 'workflow_id': 'current', 'control': 'finish_campaign',
               'command_id': 'finish', 'expected_version': 1, 'decisions': [], 'rationale': 'Reviewed'}
    for field in ('expected_version', 'decisions', 'rationale'):
        assert not validator.is_valid({key: value for key, value in payload.items() if key != field})
    decision = {'suggestion_id': 'a' * 64, 'disposition': 'reject', 'rationale': 'Outside scope'}
    validator.validate({**payload, 'decisions': [decision]})
    assert not validator.is_valid({**payload, 'decisions': [{**decision, 'workload_id': 'worker'}]})
    assert not validator.is_valid({**payload, 'decisions': [{**decision, 'disposition': 'accept'}]})
    for control in ('pause', 'resume', 'cancel'):
        base = {key: payload[key] for key in ('action', 'workflow_id', 'command_id')}
        base['control'] = control
        validator.validate(base)
        for field in ('expected_version', 'decisions', 'rationale'):
            assert not validator.is_valid({**base, field: payload[field]})


def test_public_workflow_schema_accepts_bounded_phase_budget():
    examples = _read({'action': 'examples', 'capability_id': 'orchestrators.manage'})['examples']
    payload = deepcopy(next(e['payload'] for e in examples if e['payload'].get('action') == 'create_workflow'))
    validator = Draft202012Validator(harness_request_schemas()['orchestration-workflow-request.schema.json'])
    payload['workloads'][0]['task_budget_seconds'] = 600
    validator.validate(payload)
    payload['workloads'][0]['task_budget_seconds'] = 901
    assert not validator.is_valid(payload)


def test_mutating_one_public_schema_does_not_change_later_or_model_tool_schemas():
    from agent_rocko.workflow_campaign_tools import DECISIONS
    original = deepcopy(DECISIONS)
    try:
        first = harness_request_schemas()['orchestration-workflow-request.schema.json']
        workflow = next(v for v in first['oneOf'] if v['properties']['action']['const'] == 'create_workflow')
        decisions = workflow['properties']['campaign']['properties']['decisions']
        decisions['maxItems'] = 1
        assert DECISIONS == original
        second = harness_request_schemas()['orchestration-workflow-request.schema.json']
        assert second != first
    finally:
        DECISIONS.clear()
        DECISIONS.update(original)
