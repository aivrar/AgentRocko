"""Accepted results survive a lost summary receipt across fresh Python processes."""
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def _phase(state, phase):
    from agent_rocko.harness_event_store import session_stream_id
    from agent_rocko.model_provider import ModelProviderError
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from tests.foundation.test_orchestration_workflow import _Scenario
    from tests.foundation.test_orchestration_workflow_runtime import _clear
    from tests.foundation.test_workflow_completion_delivery import _completed_without_delivery

    scenario = _Scenario(state, mode='approved', create_capsules=phase == 'produce')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    calls = []
    if phase == 'produce':
        _completed_without_delivery(scenario, runtime)

        def timeout(request, **kwargs):
            calls.append(request.request_id)
            raise ModelProviderError('timeout', 'isolated summary failure')

        scenario.bootstrap_worker.execute = timeout
        update = runtime.delivery.journal.update_delivery

        def lose_receipt(*args, **kwargs):
            if args[2] == 'failed':
                raise OSError('lost delivery receipt after canonical failure')
            return update(*args, **kwargs)

        runtime.delivery.journal.update_delivery = lose_receipt
        try:
            runtime.delivery.deliver_one(scenario.workflow_id)
        except OSError as error:
            assert str(error) == 'lost delivery receipt after canonical failure'
        else:
            raise AssertionError('The fault must occur after the saved result note')
        assert len(calls) == 1
    else:
        def forbidden(*args, **kwargs):
            raise AssertionError('Restart must not rerun author, reviewer or summary')

        for provider in (scenario.worker, scenario.reviewer,
                         scenario.bootstrap_worker, scenario.bootstrap_reviewer):
            provider.execute = forbidden
        result = runtime.delivery.deliver_one(scenario.workflow_id)
        assert result['state'] == 'failed' and result['reason'] == 'provider_timeout'
        assert runtime.delivery.deliver_one(scenario.workflow_id) == result

    workflow = scenario.controller.read(scenario.workflow_id)
    assert workflow['status'] == 'accepted' and workflow['resource_status'] == 'clear'
    capsule = scenario.fabric._chat_capsule('rocko')
    notice = runtime.completion_notice(scenario.workflow_id)
    events = runtime.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
    notes = [e for e in events if e.event_type == 'chat.work.saved'
             and e.payload.get('workflow_result_notice') == notice.request_id]
    assert len(notes) == 1
    assert sum(e.event_type == 'model.execution.started' for e in events) == 1
    assert sum(e.event_type == 'model.execution.failed' for e in events) == 1
    note = json.loads(notes[0].payload['content'])
    assert note['status'] == 'accepted' and note['summary_status'] == 'failed'
    assert note['instruction_authority'] is False
    assert note['output_count'] == len(workflow['outputs']) == 2
    for reference in note['output_references']:
        saved = workflow['outputs'][reference['workload_id']]
        assert reference['operation_id'] == saved['operation_id']
        assert reference['artifact']['sha256'] == saved['artifact']['sha256']
    turn = scenario.fabric.transcript(capsule_id='rocko')['turns'][-1]
    assert turn['status'] == 'failed' and turn['assistant'] is None
    assert turn['saved_work']['content'] == notes[0].payload['content']
    _clear(scenario.broker)
    assert runtime.stop(timeout_seconds=5)['clean']
    report = dict(pid=os.getpid(), outputs=workflow['outputs'], note=notes[0].as_dict(),
                  completion=runtime.completion(scenario.workflow_id),
                  session_event_hashes=[e.event_hash for e in events])
    (state / (phase + '.json')).write_text(json.dumps(report, sort_keys=True), encoding='utf8')


def test_accepted_results_recover_once_with_no_model_after_process_exit(tmp_path):
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT / 'src') + os.pathsep + os.environ.get('PYTHONPATH', '')}
    reports = []
    for phase in ('produce', 'recover', 'reopen'):
        result = subprocess.run(
            [sys.executable, '-B', '-m', 'tests.foundation.test_workflow_delivery_process_restart',
             phase, str(tmp_path)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=45,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        reports.append(json.loads((tmp_path / (phase + '.json')).read_bytes()))
    assert len({row.pop('pid') for row in reports}) == 3
    assert reports[0] == reports[1] == reports[2]


if __name__ == '__main__':
    _phase(Path(sys.argv[2]), sys.argv[1])
