"""Source295 (auditor 213500 Q1): a chat window read sees one SQLite snapshot, so a turn appending meanwhile can't
trip it; a delivery that still raises marks only its own workflow failed and tells its chat."""
import json
import threading

import pytest

from agent_rocko.context_checkpoint import ContextCheckpointIntegrityError
from agent_rocko.conversation_authority import user_message
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStoreError, session_stream_id
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_conversation_branches import seed
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _clear
from .test_workflow_completion_delivery import _create


def _turn_message(store, capsule, stream, name, state):
    store.append_command(command_id=name, command={'prompt': name}, stream_id=stream, stream_kind='session',
                         session=capsule.session, operation_id=None, correlation_id=name,
                         events=(HarnessEventSpec('chat.user.message', {'content': name, 'conversation_state': state}),))


def _from_another_thread(work):
    errors = []

    def run():
        try:
            work()
        except BaseException as error:  # handed back to the test thread
            errors.append(error)
    thread = threading.Thread(target=run)
    thread.start()
    thread.join(timeout=60)
    assert not thread.is_alive() and not errors, errors


def test_a_turn_appending_during_a_chat_window_read_cant_trip_it(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    fabric = scenario.fabric
    runtime = fabric.harness.runtime
    capsule = fabric._chat_capsule('rocko')
    awaiting, error = user_message(runtime._conversation_state(runtime._ensure_session(capsule.session),
                                                               capsule.session))
    assert error is None
    stream = session_stream_id(capsule.session)
    store = runtime.store
    windows = runtime.context_checkpoint_store.history_windows
    original = store.read_stream_events_by_type
    armed, names = [False], []

    def racing(*args, **kwargs):
        # A chat turn on another connection appends while the window's reads are under way.
        if armed[0]:
            armed[0] = False
            names.append(f'turn-{len(names)}')
            _from_another_thread(lambda: _turn_message(store, capsule, stream, names[-1], awaiting.to_dict()))
        return original(*args, **kwargs)
    monkeypatch.setattr(store, 'read_stream_events_by_type', racing)
    # Without one snapshot (the reads as they were before Source295) the same race fails the read.
    armed[0] = True
    with pytest.raises(ContextCheckpointIntegrityError):
        windows._read(stream, max_events=2048, max_bytes=512 * 1024, head_hash=None)
    assert names == ['turn-0']
    head = store.read_stream_page(stream, limit=1).stream_sequence
    armed[0] = True
    window = windows.read(stream)
    assert names == ['turn-0', 'turn-1'] and store.read_stream_page(stream, limit=1).stream_sequence == head + 1
    assert window and all(event.sequence <= head for event in window)  # The snapshot ends where the read began.
    # The delivery's busy check over the same race: a waiting chat is busy, not damaged.
    armed[0] = True
    assert fabric.notification_busy('rocko') == 'conversation_busy'
    assert names[-1] == 'turn-2'


def test_a_write_inside_a_read_snapshot_is_refused_and_the_snapshot_ends_clean(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = scenario.fabric.harness.runtime
    capsule = scenario.fabric._chat_capsule('rocko')
    runtime._ensure_session(capsule.session)
    stream = session_stream_id(capsule.session)
    store = runtime.store
    before = store.read_stream_page(stream, limit=1).stream_sequence
    with store.read_snapshot():
        with store.read_snapshot():  # nested: shares the outer snapshot
            pass
        with pytest.raises(HarnessEventStoreError, match='read snapshot'):
            _turn_message(store, capsule, stream, 'inside', {'status': 'idle'})
        assert store.read_stream_page(stream, limit=1).stream_sequence == before
    _from_another_thread(lambda: None)
    assert store.read_stream_page(stream, limit=1).stream_sequence == before
    seed(scenario.fabric, [('chat.user.message', 'after the snapshot')], key='after')
    assert store.read_stream_page(stream, limit=1).stream_sequence == before + 1


def test_a_delivery_that_raises_marks_only_its_workflow_failed_and_tells_its_chat(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    fabric = scenario.fabric
    request = seed(fabric, [('chat.user.message', 'Fix the plan status page')], key='plan-request')[-1]
    origin = dict(kind='user_message', stream_id=request.stream_id, event_id=request.event_id,
                  event_hash=request.event_hash, capsule_id='rocko')
    _create(scenario, runtime, origin=origin)
    scenario.run()
    runtime._complete(scenario.controller._journal(scenario.workflow_id))
    asked = len(scenario.bootstrap_worker.requests)

    def damaged(capsule_id):
        raise ContextCheckpointIntegrityError('history window exceeds its verified source range')
    monkeypatch.setattr(fabric, 'notification_busy', damaged, raising=False)
    delivery = runtime.delivery
    delivery._deliver(scenario.workflow_id)
    saved = delivery.journal.delivery(scenario.workflow_id)
    assert saved['state'] == 'failed'
    assert saved['reason'] == ('delivery_error:ContextCheckpointIntegrityError: history window exceeds its verified '
                               'source range')
    assert delivery.snapshot()['state'] != 'failed'  # The service itself was not halted.
    assert len(scenario.bootstrap_worker.requests) == asked  # No model turn ran for it.
    notes = [event for event in fabric.event_store.read_stream(request.stream_id)
             if event.event_type == 'chat.runtime.result']
    assert len(notes) == 1 and notes[0].correlation_id == 'plan-request'
    note = json.loads(notes[0].payload['content'])
    assert (note['kind'], note['job_id'], note['state']) == ('workflow.delivery', scenario.workflow_id, 'failed')
    assert note['reason'].startswith('ContextCheckpointIntegrityError: history window exceeds')
    assert note['instruction_authority'] is False
    # The chat's request view carries it, so the person sees it under the request that started the work.
    from agent_rocko.runtime_update_delivery import validate_runtime_notice
    assert validate_runtime_notice(notes[0].payload['content'])['kind'] == 'workflow.delivery'
    # A second completed workflow still delivers through the running service.
    monkeypatch.setattr(fabric, 'notification_busy', lambda capsule_id: None, raising=False)
    _create(scenario, runtime, 'second-workflow')
    outcome = scenario.controller.run(workflow_id='second-workflow', run_id='run-second')
    runtime._complete(scenario.controller._journal('second-workflow'))
    delivery.start()
    try:
        _until(lambda: (delivery.journal.delivery('second-workflow') or {}).get('state') in {
            'delivered', 'blocked', 'failed', 'cancelled', 'indeterminate'}, timeout=30)
        assert delivery.journal.delivery('second-workflow')['state'] == 'delivered', outcome
        assert delivery.journal.delivery(scenario.workflow_id)['state'] == 'failed'
    finally:
        assert delivery.stop()['thread_count'] == 0
        _clear(scenario.broker)


def test_each_round_names_who_actually_ran_each_stage_from_its_saved_evidence(tmp_path, monkeypatch):
    # Auditor 213500 (b): the lead once named configured routes, not the CLIs that ran; the read now carries the truth.
    from agent_rocko import recorded_model_identity
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    scenario.run()
    saved = scenario.fabric.operation(scenario.controller.read(scenario.workflow_id)['rounds'][0]['operation_id'])
    stages = scenario.controller.read(scenario.workflow_id)['rounds'][0]['stages']
    assert stages and {stage['workload_id'] for stage in stages} == set(saved['outputs'])
    for stage in stages:
        truth = recorded_model_identity.recorded_output_model_identity(
            scenario.fabric, saved['outputs'][stage['workload_id']], observed_outputs=saved['outputs'])
        assert truth['status'] == 'recorded'
        assert (stage['provider_id'], stage['model']) == (truth['provider_id'],
                                                          truth['observed_model'] or truth['requested_model'])
    # Saved evidence never changes, so the answer is kept: a later read needs no second replay.
    monkeypatch.setattr(recorded_model_identity, 'recorded_output_model_identity',
                        lambda *a, **k: pytest.fail('read the saved evidence again'))
    assert scenario.controller.read(scenario.workflow_id)['rounds'][0]['stages'] == stages
    _clear(scenario.broker)


def test_a_stage_read_that_raises_shows_unknown_once_and_is_read_again(tmp_path, monkeypatch):
    # Source296 (kick-off 3): a passing error is not an answer; it must not stick as "unknown" until a restart.
    from agent_rocko import recorded_model_identity
    real = recorded_model_identity.recorded_output_model_identity
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _create(scenario, runtime)
    scenario.run()
    with scenario.controller._lock:
        scenario.controller._stage_memo.clear()  # As after a restart: nothing read yet.

    def flaky(*_args, **_kwargs):
        raise OSError('evidence store busy')

    monkeypatch.setattr(recorded_model_identity, 'recorded_output_model_identity', flaky)
    stages = scenario.controller.read(scenario.workflow_id)['rounds'][0]['stages']
    assert stages and all(stage.get('ran_by') == 'unknown' for stage in stages if stage.get('ran_by') != 'host')
    assert any(stage.get('ran_by') == 'unknown' for stage in stages)
    monkeypatch.setattr(recorded_model_identity, 'recorded_output_model_identity', real)
    again = scenario.controller.read(scenario.workflow_id)['rounds'][0]['stages']
    assert all('provider_id' in stage for stage in again if stage.get('ran_by') != 'host')
    _clear(scenario.broker)


@pytest.mark.parametrize('change', [
    {'reason': ''}, {'reason': 'x' * 201}, {'state': 'completed'}, {'instruction_authority': True},
    {'component_ids': ['cli.grok']}, {'extra': 1}, {'job_id': '../escape'},
])
def test_a_workflow_delivery_notice_takes_only_its_own_fields(change):
    from agent_rocko.runtime_update_delivery import validate_runtime_notice
    good = {'schema_version': 1, 'kind': 'workflow.delivery', 'job_id': 'vme-plan-status-2', 'state': 'failed',
            'component_ids': [], 'cleanup_required': False, 'instruction_authority': False,
            'permissions_changed': False, 'reason': 'OSError: disk gone'}
    assert validate_runtime_notice(json.dumps(good))['job_id'] == 'vme-plan-status-2'
    with pytest.raises(ValueError):
        validate_runtime_notice(json.dumps({**good, **change}))
