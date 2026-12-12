"""An interrupted repair must not hide the earlier completed review."""
from collections import Counter
import json
import threading

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import (
    READ, _context, _invoke, _journal, _ok, _plain, _read, _registry,
)


def test_blocked_repair_links_prior_review_without_reexecution(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='repair')
    scenario.create(max_repair_rounds=1)
    stopped = threading.Event()
    stopped.reason = 'workflow_deadline'
    prepare = scenario.controller._prepare

    def stop_after_repair_prepared(journal, index, selected, context, *, recovery=None):
        prepared = prepare(journal, index, selected, context, recovery=recovery)
        if index == 1:
            stopped.set()
        return prepared

    monkeypatch.setattr(scenario.controller, '_prepare', stop_after_repair_prepared)
    final = scenario.run(cancellation=stopped)
    assert final['status'] == 'blocked' and final['reason'] == 'workflow_deadline'
    assert len(final['rounds']) == 2
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal = scenario.controller._journal(scenario.workflow_id)
    runtime._complete(journal)
    registry = _registry(scenario, runtime)
    before = _journal(scenario)
    counts = scenario.counts()
    response = _ok(_read(registry, scenario))
    current = response['current_round_read']
    # The deadline lands after planning the repair but before its operation starts.
    latest = _invoke(registry, current['capability_id'], _plain(current['request']))
    assert latest.status == 404
    earlier = response['prior_round_reads']
    assert len(earlier) == 1
    prior = _ok(_invoke(registry, earlier[0]['capability_id'], _plain(earlier[0]['request'])))
    review = json.loads(prior['output_pages']['ra']['content'])
    assert review['verdict'] == 'rejected'
    assert review['blocking_findings'][0]['detail'] == 'Worker reported ok=false; repair this assignment.'
    assert 'earlier rounds' in response['prior_round_guidance']
    assert 'not approval of the current files' in response['prior_round_guidance']
    # Links remain ordinary reads. They neither grant access nor restart work.
    denied = _invoke(registry, earlier[0]['capability_id'], _plain(earlier[0]['request']),
        _context(principal='unrelated-user'))
    assert denied.status == 200 and 'output_pages' not in denied.result
    assert _invoke(registry, READ, {'action': 'output',
        'operation_id': prior['operation']['operation_id'], 'workload_id': 'ra'},
        _context(principal='unrelated-user')).status == 403
    assert _read(registry, scenario, _context(principal='unrelated-user')).status == 403
    assert _journal(scenario) == before
    assert scenario.counts() == counts == Counter(wa=1, wb=1, ra=1, rb=1)
    assert scenario.broker.snapshot()['active_count'] == 0


def test_accepted_single_round_has_no_history_guidance(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    runtime = BoundedWorkflowRuntime(scenario.controller)
    runtime._complete(scenario.controller._journal(scenario.workflow_id))
    result = _ok(_read(_registry(scenario, runtime), scenario))
    assert 'prior_round_reads' not in result and 'prior_round_guidance' not in result
