"""Malformed optional wait evidence cannot crash a turn or claim a notification."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.workflow_wait_yield import pending_production_read, pending_workflow_read
from tests.foundation.test_production_wait_yield import setup as production_setup
from tests.foundation.test_workflow_wait_yield import setup as workflow_setup


def _call(arguments):
    return SimpleNamespace(arguments={'payload_json': json.dumps(arguments)})


def _outcome(result):
    return SimpleNamespace(receipt=SimpleNamespace(status='succeeded'), result={'ok': True, 'result': result})


@pytest.mark.parametrize('arguments', [None, 17, [{'action': 'workflow'}]])
def test_optional_workflow_wait_rejects_nonobject_arguments(arguments):
    assert pending_workflow_read('application.orchestrators.read', _call(arguments), _outcome({})) is None


@pytest.mark.parametrize('result', [None, [], {'follow_up': None}, {'follow_up': []},
                                  {'workflow': None}, {'workflow': 7}])
def test_optional_workflow_wait_rejects_malformed_result_objects(result):
    assert pending_workflow_read('application.orchestrators.read',
        _call({'action': 'workflow', 'workflow_id': 'flow'}), _outcome(result)) is None


@pytest.mark.parametrize('state', [[], {}])
def test_optional_production_wait_rejects_unhashable_state(state):
    result = dict(production_id='story', active=True, state=state,
        follow_up=dict(action='await_notification', production_id='story', root_id='root'),
        automatic_continuation=dict(enrolled=True, stop_requested=False))
    assert pending_production_read('application.vme.production.observe',
        _call({'action': 'status', 'production_id': 'story'}), _outcome(result)) is None


@pytest.mark.parametrize('kind', ['workflow', 'production'])
def test_malformed_wait_body_keeps_normal_model_turn_and_saved_results(tmp_path, kind):
    _, _, provider, runner, request, calls, snapshot = (workflow_setup if kind == 'workflow' else production_setup)(tmp_path)
    if kind == 'workflow':
        snapshot['workflow'] = None
    else:
        snapshot['state'] = []
    result = runner.run(request)
    assert result.final_result.content == (
        'Still working.\n\nHost record for this turn: no workflow was started and no file changed.'
    )
    assert result.final_result.finish_reason not in {'workflow_wait', 'production_wait'}
    # Source337a / Source313a: setup() includes one extra verification pass after read-only lookups (4 provider calls).
    assert len(provider.requests) == 4 and len(calls) == 2
    # Exact malformed tool evidence remains in the run; it was not rewritten.
    assert snapshot.get('workflow') is None if kind == 'workflow' else snapshot['state'] == []
