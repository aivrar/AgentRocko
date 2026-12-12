"""Source309d (auditor item 1 part D): the hand-over at the round guard. A workflow whose repairs were still making
progress when it reached the storage guard ends "round_guard_handover" and its completion notice tells the lead the
rounds run, the open findings in their exact text, the last test result and the changed files. It is not a failed
review. A workflow that reached the guard without progress keeps the old reason and hands over nothing."""
import json

import pytest

from agent_rocko.orchestration_workflow import (HANDOVER_NOTE, NoProgressFollowUpRefused,
                                                OrchestrationWorkflowController)
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice
from .test_failed_test_goes_to_repair import repairing
from .test_repair_progress import _Scripted, _finished
from .test_task_workspace_authorization import OPTIONS, _clear, setup_task
from .test_workflow_completion_delivery import _create
from .test_workflow_host_test_stage import host_workflow


def _guard_at(monkeypatch, index):
    """The storage guard is round 16; these tests reach it at a lower round. Only the height changes."""
    monkeypatch.setattr('agent_rocko.orchestration_workflow.round_limit',
                        lambda policy, rounds=(): (index if policy['max_repair_rounds'] is None
                                                   else policy['max_repair_rounds']))


def test_a_progressing_workflow_at_the_round_guard_hands_over_to_the_lead(tmp_path, monkeypatch):
    # A real copy, a real editing worker and a real host test stage: each round the worker edits and the test fails
    # with a different result, so every round makes progress until the guard.
    monkeypatch.setenv('AR_HARNESS_FAST_PATH', '0')
    _guard_at(monkeypatch, 2)
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, 'max_writes': 3, 'max_runs': 3})
    create = env.controller.create
    monkeypatch.setattr(env.controller, 'create', lambda **values: create(
        **{**values, 'policy': {**values['policy'], 'max_repair_rounds': None}}))
    host_workflow(env, monkeypatch, author=True)
    repairing(env, monkeypatch)
    env.native.before_result = lambda: setattr(env.native, 'returncode', len(env.native.calls))
    result = env.controller.run(workflow_id='host-tests', run_id='run-host')
    assert (result['status'], result['reason']) == ('blocked', 'round_guard_handover:failed_test:tests'), result
    assert len(result['rounds']) == 3 and len(env.native.calls) == 3
    rounds = env.controller._journal('host-tests').snapshot()['rounds']
    # The findings are the ones the next round would have been given, in their exact text.
    handed = result['handover']
    assert handed == {
        'schema_version': 1, 'rounds_run': 3, 'open_finding_count': 1,
        'open_findings': [{'workload_id': 'edit', 'kind': 'repairable',
                           'detail': 'Host test tests ended failed, return code 3. fixture output'}],
        'last_test': {'result': 'failed', 'stages': ['tests']},
        'changed_file_count': 1, 'changed_files': ['pyproject.toml'], 'note': HANDOVER_NOTE}
    assert rounds[2]['context']['blocking_findings'][0]['detail'].endswith('return code 2. fixture output')
    # The lead's completion notice carries it, and reads the same every time.
    env.runtime._complete(env.controller._journal('host-tests'))
    notice = env.runtime.completion_notice('host-tests')
    content = json.loads(notice.content)
    assert content['handover'] == handed and content['completion']['reason'] == result['reason']
    assert content['completion']['round_count'] == 3 and content['instruction_authority'] is False
    assert env.runtime.completion_notice('host-tests') == notice
    # Saved once: a later save (a resumed run reaching the guard again) reads the first record and neither scans the
    # copy again nor writes.
    config = env.controller._journal('host-tests').snapshot()['config']
    scans = []
    scan = env.controller._changed_files
    monkeypatch.setattr(env.controller, '_changed_files', lambda *values: scans.append(values) or scan(*values))
    env.controller._save_handover(config, 2, [], [], config['original_workloads'])
    assert scans == []
    monkeypatch.setattr(env.controller, '_changed_files', scan)
    # A scan that runs out of its time gives "not known": the copy's own scan stops at the cancel check.
    monkeypatch.setattr('agent_rocko.orchestration_workflow.HANDOVER_SCAN_SECONDS', 0)
    with pytest.raises(Exception, match='cancel'):
        env.controller._changed_files(config, config['original_workloads'])
    saved = []
    monkeypatch.setattr(env.controller, 'handover', lambda workflow_id: None)
    monkeypatch.setattr(env.controller.delivery_journal, '_append', lambda *values: saved.append(values[3]))
    env.controller._save_handover(config, 2, [], [], config['original_workloads'])
    assert (saved[0]['changed_files'], saved[0]['changed_file_count'], saved[0]['rounds_run']) == (None, None, 3)
    monkeypatch.undo()
    monkeypatch.setenv('AR_HARNESS_FAST_PATH', '0')
    # A hand-over read that fails still lets the notice out, with the reason and no detail.
    def unreadable(workflow_id):
        raise RuntimeError('the record is unreadable')
    monkeypatch.setattr(env.controller, 'handover', unreadable)
    bare = json.loads(env.runtime.completion_notice('host-tests').content)
    assert 'handover' not in bare and bare['completion']['reason'] == result['reason']
    monkeypatch.undo()
    # With no worker on a copy there is no list to give, which is not the same as "nothing changed".
    assert env.controller._changed_files(config, []) is None
    assert env.controller._changed_files(config, config['original_workloads']) == ['pyproject.toml']
    assert env.controller.run(workflow_id='host-tests', run_id='run-again')['handover'] == handed
    assert len(env.controller.delivery_journal._events('handover', 'host-tests')) == 1
    _clear(env.broker)


@pytest.mark.parametrize('script, reason, shown', [
    # Ten open findings at the guard, each round different and no more than the one before: the first 8, exactly.
    ([[f'a{n}' for n in range(10)], [f'b{n}' for n in range(10)], [f'c {n} "quoted" é' for n in range(10)]],
     'round_guard_handover', 8),
    # The last round repeated the one before: no progress, so the old reason and no hand-over.
    ([['A', 'B'], ['B'], ['B']], 'repair_round_guard', None),
], ids=['progress', 'stalled'])
def test_only_progress_at_the_guard_is_a_hand_over(tmp_path, monkeypatch, script, reason, shown):
    _guard_at(monkeypatch, 2)
    scenario = _Scripted(tmp_path, script + [['never reached']] * 2)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    outcome = scenario.run()
    assert (outcome['status'], outcome['reason'], len(outcome['rounds'])) == ('blocked', reason, 3)
    if shown is None:
        assert 'handover' not in outcome and scenario.controller.handover(scenario.workflow_id) is None
        return
    handed = outcome['handover']
    assert (handed['rounds_run'], handed['open_finding_count'], handed['last_test']) == (3, 10, {'result': 'no_test_stage'})
    assert handed['open_findings'] == [{'workload_id': 'wa', 'kind': 'repairable', 'detail': f'c {n} "quoted" é'}
                                       for n in range(shown)]
    assert (handed['changed_files'], handed['changed_file_count']) == (None, None)  # No workspace copy here.
    # A hand-over too large for the notice loses whole findings from the end, never part of one.
    monkeypatch.setattr('agent_rocko.orchestration_workflow.MAX_HANDOVER_BYTES', 700)
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    saved = []
    monkeypatch.setattr(scenario.controller, 'handover', lambda workflow_id: None)  # As for a workflow with none yet.
    monkeypatch.setattr(scenario.controller.delivery_journal, '_append', lambda *values: saved.append(values[3]))
    findings = [{'workload_id': 'wa', 'kind': 'repairable', 'detail': 'x' * 100 + str(n)} for n in range(10)]
    scenario.controller._save_handover(config, 2, findings, [], config['original_workloads'])
    assert saved[0]['open_finding_count'] == 10 and 0 < len(saved[0]['open_findings']) < 8
    assert all(row == findings[n] for n, row in enumerate(saved[0]['open_findings']))
    assert len(json.dumps(saved[0], ensure_ascii=False).encode()) <= 700


def test_a_hand_over_is_not_a_failed_review_and_belongs_only_to_its_reason(tmp_path):
    def check(snapshots):
        from types import SimpleNamespace
        fake = SimpleNamespace(_finished_in_request=lambda continuation: iter(snapshots),
                               _test_result=lambda snapshot: frozenset(),
                               _sealed_candidates=lambda snapshot: SimpleNamespace(
                                   seals=frozenset(), referenced=frozenset(), unsure=False))
        OrchestrationWorkflowController._refuse_progressless_rereview(fake, {})
    rereview = _finished('blocked', 'review_blocked: still wrong')
    with pytest.raises(NoProgressFollowUpRefused):
        check([_finished('blocked', 'repair_round_guard'), rereview])
    check([_finished('blocked', 'round_guard_handover'), rereview])  # A follow-up after a hand-over may start.
    check([_finished('blocked', 'round_guard_handover:failed_test:tests'), rereview])
    # The host's line under the lead's reply says this ending in plain words, and only this ending.
    from agent_rocko.owner_turn_record import TurnRecord
    ended = {'workflow_id': 'site-build', 'status': 'blocked', 'round_count': 17,
             'reason': 'round_guard_handover:failed_test:tests'}
    assert TurnRecord(completion=ended).line() == (
        'Host record for this turn: workflow `site-build` stopped after 17 rounds while its repairs were still '
        'improving, and was handed back with what is left.')
    assert 'site-build' not in TurnRecord(completion={**ended, 'reason': 'repair_round_guard'}).line()
    # The notice takes a hand-over only for a workflow that ended that way.
    scenario = _Scripted(tmp_path, [['A'], ['A'], ['A']])
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    assert scenario.run()['reason'].startswith('no_progress')
    runtime._complete(scenario.controller._journal(scenario.workflow_id))
    notice = runtime.completion_notice(scenario.workflow_id)
    assert 'handover' not in json.loads(notice.content)
    journal = scenario.controller._journal(scenario.workflow_id)
    event, = runtime.store.read_stream(runtime._completion_stream(journal)[1], limit=1)
    with pytest.raises(ValueError, match='round guard'):
        WorkflowCompletionNotice.from_event(event, owner_capsule_id=journal.snapshot()['config']['owner_capsule_id'],
                                            workflow_id=scenario.workflow_id, handover={'rounds_run': 3})
