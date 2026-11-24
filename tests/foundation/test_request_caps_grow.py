"""Source309c (auditor item 1 part C): a request's follow-up caps grow as its work makes progress. Each accepted
workflow, and each repair round that made progress, adds 4 workflows and 2 automatic turns (to 64 and 32) and moves
the expiry to at least one more lifetime from now, never past 24 hours after the request began. Work that makes no
progress adds nothing."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventStore, HarnessExecutionLeaseUnavailable
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from agent_rocko.orchestration_workflow import _Blocked, _RepairProgress
from agent_rocko.task_execution_authorization import grant_expiry
from agent_rocko.task_new_projects import execution_source
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_delivery_journal import (WorkflowContinuationExhausted, WorkflowContinuationLimits,
                                                   WorkflowDeliveryJournal)
from .test_model_harness_runtime import _session
from .test_orchestration_workflow_runtime import _clear
from .test_repair_progress import _Scripted
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_workflow_completion_delivery import _create
from .test_workflow_delivery_journal import ORIGIN, _enroll

HOUR = 3600 * 10**9
T0 = 10**18


def _journal(tmp_path, now, **limits):
    return WorkflowDeliveryJournal(HarnessEventStore(tmp_path / 'events.sqlite3'), _session(), clock=lambda: now[0],
                                   limits=WorkflowContinuationLimits(**limits))


def _caps(journal, root_id):
    root = journal.root(root_id)
    return root['limits']['max_workflows'], root['limits']['max_automatic_turns'], (root['expires_at_ns'] - T0) / HOUR


def _agents(journal, root_id):
    return journal.root(root_id)['limits']['max_capsules']


def test_progress_extends_the_caps_and_the_expiry_within_their_ceilings(tmp_path):
    now = [T0]
    journal = _journal(tmp_path, now, max_workflows=1)
    root_id = _enroll(journal)['completion_delivery']['root_id']
    assert _caps(journal, root_id) == (1, 8, 6.0)
    with pytest.raises(WorkflowContinuationExhausted, match='workflow_limit'):
        _enroll(journal, 'second', root_id=root_id)
    # Work this root doesn't list extends nothing.
    journal.extend_root(root_id, workflow_id='elsewhere', kind='accepted')
    assert _caps(journal, root_id) == (1, 8, 6.0)
    # An accepted workflow: +4 workflows, +2 turns; the expiry is already a lifetime away.
    assert _agents(journal, root_id) == 32
    journal.extend_root(root_id, workflow_id='work', kind='accepted')
    assert _caps(journal, root_id) == (5, 10, 6.0)
    assert _agents(journal, root_id) == 40  # Two new projects' agents: the cap that would stop a new project.
    _enroll(journal, 'second', root_id=root_id)  # The room is real.
    # The same progress again adds nothing; a round of that workflow is its own progress.
    journal.extend_root(root_id, workflow_id='work', kind='accepted')
    assert _caps(journal, root_id) == (5, 10, 6.0)
    now[0] = T0 + 2 * HOUR
    journal.extend_root(root_id, workflow_id='work', kind='round', round_index=1)
    assert _caps(journal, root_id) == (9, 12, 8.0)
    journal.extend_root(root_id, workflow_id='work', kind='round', round_index=1)
    assert _caps(journal, root_id) == (9, 12, 8.0)
    # The expiry never passes 24 hours after the request began, and a root that ran out isn't revived.
    for hours, round_index in ((7, 2), (12, 3), (17, 4), (22, 5)):
        now[0] = T0 + hours * HOUR
        journal.extend_root(root_id, workflow_id='work', kind='round', round_index=round_index)
    assert _caps(journal, root_id) == (25, 20, 24.0)
    now[0] = T0 + 23 * HOUR
    journal.extend_root(root_id, workflow_id='work', kind='round', round_index=6)
    assert _caps(journal, root_id) == (29, 22, 24.0)
    now[0] = T0 + 25 * HOUR
    journal.extend_root(root_id, workflow_id='work', kind='round', round_index=7)
    assert _caps(journal, root_id) == (29, 22, 24.0)
    with pytest.raises(WorkflowContinuationExhausted, match='lifetime'):
        _enroll(journal, 'late', root_id=root_id)
    # A restart reads the same caps back from the record.
    again = WorkflowDeliveryJournal(journal.store, journal.session, clock=journal.clock, limits=journal.limits)
    assert _caps(again, root_id) == (29, 22, 24.0) and again.root(root_id)['extensions'] == 7
    assert _agents(again, root_id) == 64  # 32, then +8 four times, and no further.


def test_the_caps_stop_at_64_and_32_and_a_small_expiry_move_writes_nothing(tmp_path):
    now = [T0]
    journal = _journal(tmp_path, now, max_workflows=62, max_automatic_turns=31, max_capsules=60)
    root_id = _enroll(journal)['completion_delivery']['root_id']
    journal.extend_root(root_id, workflow_id='work', kind='accepted')
    assert _caps(journal, root_id) == (64, 32, 6.0) and _agents(journal, root_id) == 64
    # At the ceilings only the expiry can move, and a move under an hour isn't worth a record: the root's record is
    # read whole, so it must stay small.
    now[0] = T0 + HOUR // 2
    journal.extend_root(root_id, workflow_id='work', kind='round', round_index=1)
    assert _caps(journal, root_id) == (64, 32, 6.0) and journal.root(root_id)['extensions'] == 1
    now[0] = T0 + HOUR
    journal.extend_root(root_id, workflow_id='work', kind='round', round_index=2)
    assert _caps(journal, root_id) == (64, 32, 7.0) and journal.root(root_id)['extensions'] == 2
    with pytest.raises(ValueError):
        journal.extend_root(root_id, workflow_id='work', kind='round')
    with pytest.raises(ValueError):
        journal.extend_root(root_id, workflow_id='work', kind='accepted', round_index=1)


def test_a_root_at_every_maximum_still_reads_whole(tmp_path):
    """The busiest a request can get: 64 workflows, 32 turns, 64 capsules, and every extension the rule allows, from
    the default caps. Its record must stay within the bound it is read with."""
    now = [T0]
    journal = _journal(tmp_path, now, max_capsules=64)
    configs = [_enroll(journal, 'w0')]
    root_id = configs[0]['completion_delivery']['root_id']
    hour = 0
    while len(configs) < 64:
        workflow_id = configs[-1]['workflow_id']
        if hour < 18:  # One hour on, so the expiry moves a full step as well.
            hour += 1
            now[0] = T0 + hour * HOUR
        journal.extend_root(root_id, workflow_id=workflow_id, kind='accepted')
        root = journal.root(root_id)
        while len(configs) < min(64, root['limits']['max_workflows']):
            configs.append(_enroll(journal, f'w{len(configs)}', root_id=root_id))
    for index, config in enumerate(configs[:32]):
        journal.reserve_turn(config, f'notice-{index}')
    for index in range(64):
        journal.reserve_capsule({'capsule_id': f'agent-{index}', 'config_sha256': 'a' * 64}, root_id=root_id)
    # More progress than any cap or the 24-hour ceiling has room for writes nothing.
    for index in range(40):
        now[0] = min(T0 + 24 * HOUR - 1, now[0] + HOUR // 4)
        journal.extend_root(root_id, workflow_id='w0', kind='round', round_index=index + 1)
    root = journal.root(root_id)
    assert (len(root['workflows']), len(root['turns']), len(root['capsules'])) == (64, 32, 64)
    assert _caps(journal, root_id) == (64, 32, 24.0)
    events = journal._events('root', root_id)
    assert len(events) == 1 + 64 + 32 + 64 + root['extensions'] and root['extensions'] <= 30 and len(events) <= 191
    with pytest.raises(WorkflowContinuationExhausted):
        _enroll(journal, 'one-too-many', root_id=root_id)


@pytest.mark.parametrize('script, status, extensions, caps', [
    # Rounds 1 to 3 each made progress over the one before, then the workflow was accepted: 4 extensions.
    ([['A', 'B'], ['B', 'C'], ['C'], ['D'], []], 'accepted', 4, (32, 16)),
    # One round with progress, then the same finding twice: only that one round counts. A loop that makes no
    # progress adds nothing, and its block adds nothing.
    ([['A', 'B'], ['B'], ['B'], ['B']], 'blocked', 1, (20, 10)),
    ([['A'], ['A'], ['A']], 'blocked', 0, (16, 8)),
], ids=['progress', 'stalls', 'none'])
def test_real_rounds_extend_only_when_they_make_progress(tmp_path, script, status, extensions, caps):
    scenario = _Scripted(tmp_path, script + [['never reached']] * 3)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    outcome = scenario.run()
    assert outcome['status'] == status, outcome['reason']
    root_id = scenario.controller._journal(scenario.workflow_id).snapshot()['config']['completion_delivery']['root_id']
    root = runtime.delivery.journal.root(root_id)
    assert (root.get('extensions', 0), (root['limits']['max_workflows'], root['limits']['max_automatic_turns'])) == (
        extensions, caps)
    # The workflow's own view shows the request's limits as they stand.
    shown = scenario.controller.read(scenario.workflow_id)['request_limits']
    assert shown == {'workflows': 1, 'max_workflows': caps[0], 'automatic_turns': 0, 'max_automatic_turns': caps[1],
                     'agents': 0, 'max_agents': min(64, 32 + 8 * extensions),
                     'expires_at_ms': root['expires_at_ns'] // 10**6, 'extensions': extensions}
    # Running it again (a resume replays the saved rounds) adds nothing.
    scenario.run()
    assert runtime.delivery.journal.root(root_id).get('extensions', 0) == extensions
    _clear(scenario.broker)


@pytest.mark.parametrize('failure', ['busy_then_free', 'always_busy', 'broken'])
def test_growth_never_fails_or_blocks_the_work_it_records(tmp_path, monkeypatch, failure):
    # The root's lock is a try-lock shared with every reservation: a busy moment is tried again, and whatever
    # happens the workflow goes on.
    scenario = _Scripted(tmp_path, [['A', 'B'], ['B'], []])
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    journal, extend, calls = runtime.delivery.journal, runtime.delivery.journal.extend_root, []
    # The patch reaches every thread's sleep, so only the retry's own 0.3 s wait is counted.
    monkeypatch.setattr('agent_rocko.orchestration_workflow.time.sleep',
                        lambda seconds: calls.append('wait') if seconds == 0.3 else None)

    def unreliable(root_id, **progress):
        calls.append(progress['kind'])
        if failure == 'broken':
            raise RuntimeError('the record is unreadable')
        if failure == 'always_busy' or calls.count(progress['kind']) == 1:
            raise HarnessExecutionLeaseUnavailable('harness stream already has an active executor')
        return extend(root_id, **progress)
    monkeypatch.setattr(journal, 'extend_root', unreliable)
    outcome = scenario.run()
    assert (outcome['status'], len(outcome['rounds'])) == ('accepted', 3), outcome['reason']
    extensions = outcome['request_limits']['extensions']
    assert extensions == {'busy_then_free': 2, 'always_busy': 0, 'broken': 0}[failure]
    assert calls.count('round') == {'busy_then_free': 2, 'always_busy': 4, 'broken': 1}[failure]
    if failure == 'always_busy':  # No wait after the last try: 3 waits for each 4 tries.
        assert calls.count('wait') * 4 == (len(calls) - calls.count('wait')) * 3, calls
    # Limits that can't be read are shown as none; the limits' own read raises nothing.
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    monkeypatch.setattr(journal, 'root', lambda root_id: 1 / 0)
    assert scenario.controller._request_limits(config) is None
    _clear(scenario.broker)


@pytest.mark.parametrize('rewalk', ['same_round_again', 'new_process'])
def test_a_rounds_progress_is_offered_to_the_request_once_however_often_it_is_re_walked(tmp_path, monkeypatch, rewalk):
    # Every run walks the saved rounds again from the first. A busy root costs up to 0.9 s per offer, inside the
    # workflow's lease, so only the newest round is offered, and once.
    scenario = _Scripted(tmp_path, [['A', 'B'], ['B', 'C'], ['C'], []])
    scenario.create()
    controller, offers, held = scenario.controller, [], set()
    monkeypatch.setattr(controller, '_extend_root', lambda config, kind, index=None: offers.append((kind, index)))
    prepare = controller._prepare_refresh

    def interrupted(cancellation, journal, index, *rest, **more):
        if index in held:
            return prepare(cancellation, journal, index, *rest, **more)
        held.add(index)
        if rewalk == 'same_round_again':
            return False  # This run ends before the next round is made: the next run checks the same round again.
        prepare(cancellation, journal, index, *rest, **more)
        controller._extension_tried.clear()  # As a restarted process: nothing remembered, older rounds re-walked.
        return False

    monkeypatch.setattr(controller, '_prepare_refresh', interrupted)
    for _ in range(12):
        outcome = scenario.run()
        if outcome['status'] in ('accepted', 'blocked'):
            break
    assert (outcome['status'], len(outcome['rounds'])) == ('accepted', 4), outcome['reason']
    assert offers == [('round', 1), ('round', 2), ('accepted', None)]


def _test_failure(name):
    return {'workload_id': 'test', 'kind': 'test_failed', 'detail': name}


def test_a_failing_test_result_that_comes_back_is_a_loop_not_progress():
    # T1, T2, T1: each change used to count as progress, so the loop fed the request's growth to the last round.
    progress = _RepairProgress()
    for name in ('T1', 'T2'):
        progress.check([], [_test_failure(name)])
    assert progress.progressed is True
    with pytest.raises(_Blocked, match='no_progress:test_returned:test: T1'):
        progress.check([], [_test_failure('T1')])
    # T1, T2, T3: every result is new, so each round is progress. And a fixed test is not "returned" to.
    progress = _RepairProgress()
    for name in ('T1', 'T2', 'T3'):
        progress.check([], [_test_failure(name)])
        assert progress.stalled == 0
    assert progress.progressed is True
    progress.check([{'workload_id': 'wa', 'kind': 'repairable', 'detail': 'A'}], [])
    # T1, then T1 and T2, then T1 again: the third round fixed T2. A reduction of the round just finished is
    # progress, though the set was seen before.
    progress = _RepairProgress()
    for names in (['T1'], ['T1', 'T2'], ['T1']):
        progress.check([], [_test_failure(name) for name in names])
    assert progress.progressed is True and progress.stalled == 0
    # A round re-walked on resume (not the newest) is never stopped by this rule; the newest one is.
    progress = _RepairProgress()
    for name in ('T1', 'T2', 'T1', 'T3'):
        progress.check([], [_test_failure(name)], newest=False)
    with pytest.raises(_Blocked, match='no_progress:test_returned:test: T2'):
        progress.check([], [_test_failure('T2')], newest=True)


def test_a_permissions_time_comes_from_progress_only_and_never_passes_a_day(tmp_path):
    # The permission was given at T0. Its root was made five hours later, as a late first workflow would.
    now = [T0 + 5 * HOUR]
    journal = _journal(tmp_path, now)
    root_id = _enroll(journal)['completion_delivery']['root_id']
    granted = {'granted_at_ns': T0, 'expires_at_ns': T0 + 6 * HOUR}
    assert grant_expiry(granted, None) == T0 + 6 * HOUR
    # No progress: a late root adds nothing, though its own end is hour 11.
    assert journal.root(root_id)['expires_at_ns'] == T0 + 11 * HOUR
    assert grant_expiry(granted, journal.root(root_id)) == T0 + 6 * HOUR
    # Progress that only raised the caps earned no time: one hour is under the expiry's step, the caps grow.
    journal.extend_root(root_id, workflow_id='work', kind='round', round_index=1)
    root = journal.root(root_id)
    assert (root['extensions'], root['limits']['max_workflows'], root['expires_at_ns']) == (1, 20, T0 + 11 * HOUR)
    assert 'time_extended' not in root and grant_expiry(granted, root) == T0 + 6 * HOUR
    # A root that ends before the permission bounds it, as before.
    assert grant_expiry({'granted_at_ns': T0, 'expires_at_ns': T0 + 12 * HOUR}, journal.root(root_id)) == T0 + 11 * HOUR
    # Progress: the permission follows the root.
    now[0] = T0 + 5 * HOUR + HOUR // 2
    journal.extend_root(root_id, workflow_id='work', kind='accepted')
    assert grant_expiry(granted, journal.root(root_id)) == journal.root(root_id)['expires_at_ns'] == T0 + 11 * HOUR + HOUR // 2
    # However much progress, never past 24 hours from the permission, though the root may run to hour 29.
    for index in range(1, 30):
        now[0] = min(T0 + 28 * HOUR, now[0] + HOUR)
        journal.extend_root(root_id, workflow_id='work', kind='round', round_index=index)
    assert journal.root(root_id)['expires_at_ns'] > T0 + 24 * HOUR
    assert grant_expiry(granted, journal.root(root_id)) == T0 + 24 * HOUR


def test_the_full_auto_permission_lasts_as_long_as_its_extended_request(task, monkeypatch):
    scenario, runtime, authority = task
    journal = runtime.delivery.journal
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
                    options={'mode': 'full_auto', 'max_effects': 8, 'allow_public_research': True})
    scenario.fabric.task_execution_authority = authority

    def new_project():
        # After its time check, the new-project check asks the workspace authority, which this scenario has none of.
        # For that one call it gets the answer "no explicit workspace permission for this message".
        scenario.fabric.task_workspace_authority = SimpleNamespace(_request_authority=lambda owner, request: (None,))
        try:
            return execution_source(scenario.fabric, origin)
        finally:
            scenario.fabric.task_workspace_authority = None
    origin = create_from_user(scenario, runtime, PROMPT)
    request = scenario.controller._journal(scenario.workflow_id).snapshot()['config']['original_request']
    root_id = journal.root_id(origin)
    original, seen = scenario.worker.reply, []

    def at(hours, base):
        for module in ('task_execution_authorization', 'task_new_projects'):
            monkeypatch.setattr(f'agent_rocko.{module}.time', SimpleNamespace(time_ns=lambda: base + hours * HOUR))

    def worker(document):
        if document['assignment']['workload_id'] == 'wa' and not seen:
            capsule = scenario.fabric._chat_capsule('rocko')
            granted = authority._records(capsule, 'requirements-user')[0].payload
            base = granted['granted_at_ns']
            assert granted['expires_at_ns'] == base + 6 * HOUR
            first_call = invocation(scenario, document, nonce='hour-0')
            first = authority.authorize(first_call)  # An approval saved in the permission's first hours.
            # The root has no extension yet: the permission's own time stands, at every site that asks.
            assert authority.expiry_of(granted, origin) == granted['expires_at_ns']
            # Two hours in, a round makes progress: the request now runs to hour 8.
            monkeypatch.setattr(journal, 'clock', lambda: base + 2 * HOUR)
            journal.extend_root(root_id, workflow_id=scenario.workflow_id, kind='round', round_index=1)
            assert journal.root(root_id)['expires_at_ns'] >= base + 8 * HOUR
            # Hour 7: past the permission's own six hours, inside the extended request. A step is still authorized.
            at(7, base)
            assert authority.authorize(invocation(scenario, document, nonce='hour-7')) is not None
            # The executor's own time check on a saved approval asks the permission, not the record's first expiry;
            # the record itself is unchanged, so a resumed step's exact compare still holds.
            assert first.expires_at_ns == base + 6 * HOUR
            assert MediatedToolExecutor._approval_in_time(first, base + 7 * HOUR)
            assert authority.authorize(first_call, previous=first) == first
            assert not MediatedToolExecutor._approval_in_time(first, first.granted_at_ns - 1)
            assert not MediatedToolExecutor._approval_in_time(replace(first, task_grant=None), base + 7 * HOUR)
            assert authority.expiry_of(granted, origin) == journal.root(root_id)['expires_at_ns'] >= base + 8 * HOUR
            # The two other sites that ask by the message's origin: research preflight and a new project.
            authority.preflight_public_research(request)
            assert new_project()[0] is authority
            # Past the request's own expiry nothing is, and nothing is past 24 hours however much progress there was.
            monkeypatch.setattr(journal, 'clock', lambda: base + 9 * HOUR)
            at(9, base)
            with pytest.raises(MediatedToolPermissionDenied, match='expired'):
                authority.authorize(invocation(scenario, document, nonce='hour-9'))
            with pytest.raises(PermissionError, match='Public research permission expired'):
                authority.preflight_public_research(request)
            with pytest.raises(Exception, match='Project execution grant expired'):
                new_project()
            # Inside the extended time, a revoked permission authorizes nothing.
            monkeypatch.setattr(journal, 'clock', lambda: base + 7 * HOUR)
            at(7, base)
            authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
            with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                authority.authorize(invocation(scenario, document, nonce='revoked'))
            seen.append(True)
            monkeypatch.undo()
        return original(document)

    def guarded(document):
        try:
            return worker(document)
        except BaseException as error:
            seen.append(repr(error)[:600])
            raise
    scenario.worker.reply = guarded
    scenario.run()
    assert seen == [True]
    _clear(scenario.broker)


def test_a_workflow_made_by_hand_with_no_request_shows_no_limits(tmp_path):
    scenario = _Scripted(tmp_path, [[]])
    scenario.create()
    outcome = scenario.run()
    assert outcome['status'] == 'accepted' and 'request_limits' not in outcome
    assert ORIGIN['kind'] == 'manual_workflow'
