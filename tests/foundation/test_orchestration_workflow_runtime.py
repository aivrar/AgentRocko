"""Native runtime integration and controlled lease-proof boundary failures."""

import hashlib
import threading
import time
import uuid
from collections import Counter
from types import SimpleNamespace

import pytest

from agent_rocko.distro_containment import DistroShutdownIncomplete
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from agent_rocko.orchestration_workflow_plan import make_context
from agent_rocko.resource_contracts import AdmissionClass, ResourceVector
from agent_rocko.orchestration_workflow_runtime import (
    BoundedWorkflowRuntime,
    WorkflowRuntimeCleanupRequired,
    WorkflowRuntimeShutdownParticipant,
)
from .test_orchestration_workflow import _Scenario


OWNERSHIP_KEYS = (
    'active_count', 'active_process_count', 'active_activity_count',
    'cleanup_required_count',
)
REPAIR_COUNTS = Counter(wa=2, wb=1, ra=2, rb=1)
APPROVED_COUNTS = Counter(wa=1, wb=1, ra=1, rb=1)


def _until(probe, timeout=30):
    deadline = time.monotonic() + timeout
    tick = threading.Event()
    while True:
        result = probe()
        if result:
            return result
        remaining = deadline - time.monotonic()
        assert remaining > 0, 'bounded runtime wait expired'
        tick.wait(min(.05, remaining))


def _clear(broker):
    snapshot = broker.snapshot()
    assert {key: snapshot[key] for key in OWNERSHIP_KEYS} == {
        key: 0 for key in OWNERSHIP_KEYS
    }


def _stop(runtime, clean=True):
    result = runtime.stop(timeout_seconds=10)
    assert result['thread_count'] == 0
    assert result['clean'] is clean
    return result


def _requested(scenario, workflow_id, run_id='durable-run'):
    journal = scenario.controller._journal(workflow_id)
    journal.request_run(
        run_id, command_id='request-' + uuid.uuid4().hex,
        requested_at_ns=time.time_ns(),
    )
    return journal


def _completion_events(runtime, workflow_id):
    journal = runtime.controller._journal(workflow_id)
    operation_id, stream_id = runtime._completion_stream(journal)
    events = runtime.store.read_stream(stream_id)
    assert operation_id == journal.operation_id + '-completion'
    for event in events:
        assert event.operation_id == operation_id
        assert event.correlation_id == journal.operation_id
        assert event.event_type == 'workflow.completion'
    return events


def _accepted(runtime, workflow_id):
    completion = _until(lambda: runtime.completion(workflow_id))
    assert runtime.controller.read(workflow_id)['status'] == 'accepted'
    events = _completion_events(runtime, workflow_id)
    assert len(events) == 1
    assert events[0].payload == completion
    return completion


def _request(scenario, workflow_id, owner=None):
    journal = scenario.controller._journal(workflow_id)
    return GlobalResourceRequest(
        schema_version=1,
        request_id='workflow-coordinator-' + uuid.uuid4().hex,
        operation_id=journal.operation_id,
        workload_id='workflow-coordinator', workload_kind='system',
        owner_instance_id=owner or (
            'workflow-coordinator-'
            + hashlib.sha256(journal.stream_id.encode()).hexdigest()[:32]
        ),
        admission_class=AdmissionClass('batch'),
        requested=ResourceVector(25, 8388608, 0, 0, 0, {}),
        submitted_at_ns=time.time_ns(),
        lease_duration_ns=3 * 60 * 60 * 1_000_000_000,
        priority=100, preemptible=False,
    )


def _release(broker, receipt):
    return broker.release(
        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        now_ns=time.time_ns(), reason='fixture_cleanup',
    )


def _block_worker(monkeypatch, scenario):
    entered, release = threading.Event(), threading.Event()
    original = scenario.worker.reply
    calls = []
    lock = threading.Lock()

    def reply(payload):
        with lock:
            calls.append(payload)
        entered.set()
        assert release.wait(10), 'fixture worker was not released'
        return original(payload)

    monkeypatch.setattr(scenario.worker, 'reply', reply)
    return entered, release, calls




def test_async_duplicate_submit_repair_and_restart(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='repair')
    scenario.create()
    workflow_id = scenario.workflow_id
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    entered, release, calls = _block_worker(monkeypatch, scenario)
    restarted = None
    try:
        runtime.start()
        submitted = runtime.submit(workflow_id, 'run-one')
        assert submitted['runtime']['dispatch_status'] in {'queued', 'active'}
        assert entered.wait(20)
        assert runtime.completion(workflow_id) is None
        journal = scenario.controller._journal(workflow_id)
        coordinators = [
            view for view in scenario.broker.active_leases()
            if view.receipt.request.operation_id == journal.operation_id
            and view.receipt.request.workload_id == 'workflow-coordinator'
        ]
        assert len(coordinators) == 1
        coordinator = coordinators[0].receipt
        assert coordinator.request.requested == ResourceVector(
            25, 8388608, 0, 0, 0, {},
        )
        native = [
            view for view in scenario.broker.active_leases()
            if view.receipt.lease_id != coordinator.lease_id
        ]
        assert native
        assert all(
            view.receipt.request.owner_instance_id
            != coordinator.request.owner_instance_id for view in native
        )
        duplicate = runtime.submit(workflow_id, 'run-one')
        assert duplicate['runtime']['dispatch_status'] in {'queued', 'active'}
        assert runtime.completion(workflow_id) is None
        release.set()
        expected = _accepted(runtime, workflow_id)
        assert scenario.counts() == REPAIR_COUNTS
        assert len(calls) == 3
        assert len(journal.snapshot()['run_requests']) == 1
        assert runtime.completion(workflow_id) == expected
        _stop(runtime)
        _clear(scenario.broker)
        restarted = BoundedWorkflowRuntime(scenario.controller, max_active=2)
        restarted.start()
        restarted.submit(workflow_id, 'run-one')
        assert _accepted(restarted, workflow_id) == expected
        _stop(restarted)
        assert scenario.counts() == REPAIR_COUNTS
        assert len(_completion_events(restarted, workflow_id)) == 1
        _clear(scenario.broker)
    finally:
        release.set()
        runtime.stop(timeout_seconds=10)
        if restarted is not None:
            restarted.stop(timeout_seconds=10)


def test_restart_discovers_only_durable_requests_and_pages_directory(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    requested_id = scenario.workflow_id
    _requested(scenario, requested_id)
    scenario.workflow_id = 'created-only-sibling'
    scenario.create()
    sibling_id = scenario.workflow_id
    sibling = scenario.controller._journal(sibling_id)
    before = sibling.snapshot()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    try:
        cursor = None
        found = []
        for _ in range(5):
            page = runtime.discover_page(after_stream_id=cursor, limit=1)
            assert not page['incomplete']
            assert page['failed_count'] == 0
            found.extend(page['items'])
            if not page['has_more']:
                break
            assert page['next_cursor'] is not None
            assert page['next_cursor'] != cursor
            cursor = page['next_cursor']
        else:
            pytest.fail('directory did not finish within five pages')
        assert len(found) == 2
        assert {item['workflow_id'] for item in found} == {
            requested_id, sibling_id,
        }
        assert {item['workflow_id']: item['has_run_request'] for item in found} == {
            requested_id: True, sibling_id: False,
        }
        runtime.start()
        _accepted(runtime, requested_id)
        assert runtime.completion(sibling_id) is None
        _stop(runtime)
        assert sibling.snapshot() == before
        assert scenario.counts() == APPROVED_COUNTS
        assert not _completion_events(runtime, sibling_id)
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_max_active_serializes_two_explicit_workflows(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    first = scenario.workflow_id
    scenario.workflow_id = 'second-explicit-workflow'
    scenario.create()
    second = scenario.workflow_id
    workflow_by_plan = {
        make_context(workflow_id, 0, scenario.workloads, {}, [], context_version=
            scenario.controller._journal(workflow_id).snapshot()['config']['context_version'])['plan_sha256']: workflow_id
        for workflow_id in (first, second)
    }
    assert len(workflow_by_plan) == 2
    entered, release = threading.Event(), threading.Event()
    original = scenario.worker.reply
    calls = Counter()
    lock = threading.Lock()

    def reply(payload):
        assert payload['round_index'] == 0
        workflow_id = workflow_by_plan[payload['plan_sha256']]
        with lock:
            calls[workflow_id] += 1
        if workflow_id == first:
            entered.set()
            assert release.wait(10)
        return original(payload)

    monkeypatch.setattr(scenario.worker, 'reply', reply)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    try:
        runtime.start()
        runtime.submit(first, 'first-run')
        assert entered.wait(20)
        runtime.submit(second, 'second-run')
        snapshot = runtime.snapshot()
        assert snapshot['active_count'] <= 1
        with runtime._lock:
            assert sum(
                thread.is_alive() for thread in runtime._threads_locked()
            ) <= 2
        assert calls[second] == 0
        assert runtime.completion(second) is None
        coordinators = [
            view for view in scenario.broker.active_leases()
            if view.receipt.request.workload_id == 'workflow-coordinator'
        ]
        assert len(coordinators) == 1
        assert coordinators[0].receipt.request.operation_id == (
            scenario.controller._journal(first).operation_id
        )
        release.set()
        _accepted(runtime, first)
        _accepted(runtime, second)
        _stop(runtime)
        assert calls == Counter({first: 2, second: 2})
        assert scenario.counts() == Counter(wa=2, wb=2, ra=2, rb=2)
        _clear(scenario.broker)
    finally:
        release.set()
        runtime.stop(timeout_seconds=10)


def test_stop_reports_blocked_worker_then_joins_without_repair(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='repair')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    entered, release, calls = _block_worker(monkeypatch, scenario)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'stop-run')
        assert entered.wait(20)
        result = runtime.stop(timeout_seconds=.01)
        assert result['clean'] is False
        assert result['thread_count'] > 0
        # Source158: the stop names the blocked worker thread and where it is, never just a count.
        worker = [row for row in result['live_threads'] if row.startswith('ar-workflow-') and 'dispatcher' not in row]
        assert worker and ' at ' in worker[0] and 'threading.py' not in worker[0], result['live_threads']
        # Source170: and which agent_rocko code was waiting on it.
        assert ' < ' in worker[0] and any(
            mod in worker[0].split(' < ', 1)[1]
            for mod in (
                'orchestration_workflow',
                'recursive_operation_supervisor',
                'orchestrator_fabric',
                'harness_event_store',
                'harness_inline_artifacts',
            )
        ), worker[0]
        assert runtime.completion(scenario.workflow_id) is None
        participant = WorkflowRuntimeShutdownParticipant(
            runtime, timeout_seconds=.01,
        )
        with pytest.raises(DistroShutdownIncomplete) as incomplete:
            participant.stop()
        assert 'live threads: ar-workflow-' in str(incomplete.value) and ' at ' in str(incomplete.value)
        release.set()
        _stop(runtime)
        counts = scenario.counts()
        assert all(counts[key] <= 1 for key in ('wa', 'wb', 'ra', 'rb'))
        assert len(calls) <= 2
        _clear(scenario.broker)
    finally:
        release.set()
        runtime.stop(timeout_seconds=10)


def test_terminal_workflow_gets_missing_completion_without_execution(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    _requested(scenario, scenario.workflow_id)
    scenario.run()
    assert scenario.controller.read(scenario.workflow_id)['status'] == 'accepted'
    before = scenario.counts().copy()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    try:
        assert runtime.completion(scenario.workflow_id) is None
        runtime.start()
        completion = _accepted(runtime, scenario.workflow_id)
        runtime.submit(scenario.workflow_id, 'durable-run')
        assert runtime.completion(scenario.workflow_id) == completion
        _stop(runtime)
        assert scenario.counts() == before == APPROVED_COUNTS
        assert len(_completion_events(runtime, scenario.workflow_id)) == 1
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_recovery_releases_exact_old_coordinator_only(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    old = scenario.broker.admit(
        _request(scenario, scenario.workflow_id), now_ns=time.time_ns(),
    ).receipt
    foreign = scenario.broker.admit(
        _request(scenario, scenario.workflow_id, owner='foreign-coordinator'),
        now_ns=time.time_ns(),
    ).receipt
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'recovery-run')
        _accepted(runtime, scenario.workflow_id)
        released = scenario.broker.lease_view(old.lease_id)
        assert released.status == 'released'
        assert released.receipt.lease_id == old.lease_id
        assert released.receipt.fencing_token == old.fencing_token
        assert released.receipt.request == old.request
        assert released.receipt.broker_revision >= old.broker_revision
        untouched = scenario.broker.lease_view(foreign.lease_id)
        assert untouched.status == 'active'
        assert untouched.receipt.lease_id == foreign.lease_id
        assert untouched.receipt.fencing_token == foreign.fencing_token
        assert untouched.receipt.request == foreign.request
        _stop(runtime)
        assert scenario.counts() == APPROVED_COUNTS
    finally:
        runtime.stop(timeout_seconds=10)
        _release(scenario.broker, old)
        _release(scenario.broker, foreign)
    _clear(scenario.broker)


def test_controlled_projection_of_old_cleanup_required_halts(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    old = scenario.broker.admit(
        _request(scenario, scenario.workflow_id), now_ns=time.time_ns(),
    ).receipt
    active_leases = scenario.broker.active_leases
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)

    def projected(*args, **kwargs):
        return tuple(
            SimpleNamespace(status='cleanup_required', receipt=view.receipt)
            if view.receipt.lease_id == old.lease_id else view
            for view in active_leases(*args, **kwargs)
        )

    try:
        with monkeypatch.context() as patch:
            patch.setattr(scenario.broker, 'active_leases', projected)
            runtime.start()
            runtime.submit(scenario.workflow_id, 'cleanup-run')
            _until(lambda: (runtime.snapshot()['state'] == 'cleanup_required'))
            result = _stop(runtime, clean=False)
            assert result['state'] == 'cleanup_required'
            assert runtime.completion(scenario.workflow_id) is None
            assert not _completion_events(runtime, scenario.workflow_id)
            assert not scenario.counts()
            assert any(
                view.receipt.lease_id == old.lease_id
                and view.status == 'cleanup_required'
                for view in scenario.broker.active_leases()
            )
        assert scenario.broker.lease_view(old.lease_id).status == 'active'
    finally:
        runtime.stop(timeout_seconds=10)
        _release(scenario.broker, old)
    _clear(scenario.broker)


def test_postrelease_cleanup_projection_blocks_completion(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    lease_view = scenario.broker.lease_view
    projected_ids = set()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)

    def projected(lease_id):
        view = lease_view(lease_id)
        if (view.receipt.request.workload_id == 'workflow-coordinator'
                and view.status in {'released', 'expired', 'revoked'}):
            projected_ids.add(lease_id)
            return SimpleNamespace(status='cleanup_required', receipt=view.receipt)
        return view

    try:
        with monkeypatch.context() as patch:
            patch.setattr(scenario.broker, 'lease_view', projected)
            runtime.start()
            runtime.submit(scenario.workflow_id, 'postrelease-run')
            _until(lambda: (runtime.snapshot()['state'] == 'cleanup_required'))
            result = _stop(runtime, clean=False)
            assert result['state'] == 'cleanup_required'
            assert projected_ids
            assert runtime.completion(scenario.workflow_id) is None
            assert not _completion_events(runtime, scenario.workflow_id)
        assert all(lease_view(key).status == 'released' for key in projected_ids)
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('body_error', [False, True])
@pytest.mark.parametrize('mismatch', [
    'status', 'lease_id', 'fencing_token', 'request_id',
    'operation_id', 'workload_id', 'owner_instance_id',
])
def test_admitted_exact_cleanup_proof_and_single_release(
    tmp_path, monkeypatch, body_error, mismatch,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    request = _request(scenario, scenario.workflow_id)
    real_view = scenario.broker.lease_view
    real_release = scenario.broker.release
    captured = []
    releases = []
    inspections = []
    original = ValueError('fixture')

    def release(*args, **kwargs):
        releases.append(kwargs['lease_id'])
        return real_release(*args, **kwargs)

    def projected(lease_id):
        view = real_view(lease_id)
        if not captured or lease_id != captured[0].lease_id:
            return view
        if view.status not in {'released', 'expired', 'revoked'}:
            return view
        inspections.append(lease_id)
        receipt = view.receipt
        fields = {
            key: getattr(receipt.request, key) for key in (
                'request_id', 'operation_id', 'workload_id', 'owner_instance_id',
            )
        }
        if mismatch in fields:
            fields[mismatch] += '-foreign'
        projected_receipt = SimpleNamespace(
            lease_id=receipt.lease_id + '-foreign'
            if mismatch == 'lease_id' else receipt.lease_id,
            fencing_token=receipt.fencing_token + 1
            if mismatch == 'fencing_token' else receipt.fencing_token,
            request=SimpleNamespace(**fields),
        )
        return SimpleNamespace(
            status='cleanup_required' if mismatch == 'status' else view.status,
            receipt=projected_receipt,
        )

    try:
        with monkeypatch.context() as patch:
            patch.setattr(scenario.broker, 'release', release)
            patch.setattr(scenario.broker, 'lease_view', projected)
            expected = ValueError if body_error else WorkflowRuntimeCleanupRequired
            with pytest.raises(expected) as caught:
                with runtime._admitted(request, scenario.workflow_id) as receipt:
                    captured.append(receipt)
                    if body_error:
                        raise original
            if body_error:
                assert caught.value is original
            assert releases == [captured[0].lease_id]
            assert inspections
            assert (runtime.snapshot()['state'] == 'cleanup_required') is True
            assert runtime.completion(scenario.workflow_id) is None
            _stop(runtime, clean=False)
        assert real_view(captured[0].lease_id).status == 'released'
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)
        for receipt in captured:
            if real_view(receipt.lease_id).status == 'active':
                _release(scenario.broker, receipt)


def test_admitted_body_error_with_clean_release_is_not_cleanup_failure(
    tmp_path, monkeypatch,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    real_release = scenario.broker.release
    real_view = scenario.broker.lease_view
    releases, inspections = [], []
    original = ValueError('fixture')

    def release(*args, **kwargs):
        releases.append(kwargs['lease_id'])
        return real_release(*args, **kwargs)

    def inspect(lease_id):
        inspections.append(lease_id)
        return real_view(lease_id)

    try:
        monkeypatch.setattr(scenario.broker, 'release', release)
        monkeypatch.setattr(scenario.broker, 'lease_view', inspect)
        with pytest.raises(ValueError) as caught:
            with runtime._admitted(
                _request(scenario, scenario.workflow_id), scenario.workflow_id,
            ) as receipt:
                raise original
        assert caught.value is original
        assert releases == [receipt.lease_id]
        assert receipt.lease_id in inspections
        assert (runtime.snapshot()['state'] == 'cleanup_required') is False
        _stop(runtime)
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('mismatch', ['status', 'fencing_token', 'owner_instance_id'])
def test_recovery_rejects_nonterminal_or_foreign_release_receipt(
    tmp_path, monkeypatch, mismatch,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    old = scenario.broker.admit(
        _request(scenario, scenario.workflow_id), now_ns=time.time_ns(),
    ).receipt
    real_release = scenario.broker.release
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)

    def projected(*args, **kwargs):
        view = real_release(*args, **kwargs)
        if kwargs['lease_id'] != old.lease_id:
            return view
        request = old.request
        return SimpleNamespace(
            status='cleanup_required' if mismatch == 'status' else view.status,
            receipt=SimpleNamespace(
                lease_id=old.lease_id,
                fencing_token=old.fencing_token + 1
                if mismatch == 'fencing_token' else old.fencing_token,
                request=SimpleNamespace(
                    request_id=request.request_id,
                    operation_id=request.operation_id,
                    workload_id=request.workload_id,
                    owner_instance_id='foreign-owner'
                    if mismatch == 'owner_instance_id' else request.owner_instance_id,
                ),
            ),
        )

    try:
        with monkeypatch.context() as patch:
            patch.setattr(scenario.broker, 'release', projected)
            runtime.start()
            runtime.submit(scenario.workflow_id, 'bad-recovery-proof')
            _until(lambda: (runtime.snapshot()['state'] == 'cleanup_required'))
            _stop(runtime, clean=False)
            assert runtime.completion(scenario.workflow_id) is None
            assert not scenario.counts()
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)
        _release(scenario.broker, old)


def test_discovery_reports_corrupt_artifact_and_advances_without_mutations(
    tmp_path, monkeypatch,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    corrupt_id = scenario.workflow_id
    scenario.workflow_id = 'valid-directory-sibling'
    scenario.create()
    valid_id = scenario.workflow_id
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    journals = [scenario.controller._journal(key) for key in (corrupt_id, valid_id)]
    before = {
        journal.stream_id: tuple(runtime.store.read_stream(journal.stream_id))
        for journal in journals
    }
    created = next(
        event for event in before[journals[0].stream_id]
        if event.event_type == 'workflow.created'
    )
    artifact_fields = created.payload['artifact']
    artifact_store = scenario.fabric.artifact_store
    read = artifact_store.read
    broker_before = scenario.broker.snapshot()
    runtime_before = runtime.snapshot()
    log_calls = []

    def corrupt(reference, *args, **kwargs):
        if all(getattr(reference, key) == value for key, value in artifact_fields.items()):
            raise ValueError('controlled configuration read failure')
        return read(reference, *args, **kwargs)

    def logged(*args, **kwargs):
        log_calls.append((args, kwargs))

    with monkeypatch.context() as patch:
        patch.setattr(artifact_store, 'read', corrupt)
        if runtime.operation_log is not None:
            patch.setattr(runtime.operation_log, 'emit', logged)
        cursor = None
        failures = 0
        found = []
        for _ in range(5):
            page = runtime.discover_page(after_stream_id=cursor, limit=1)
            failures += page['failed_count']
            found.extend(page['items'])
            if page['failed_count']:
                assert page['failed_count'] == 1
                assert page['incomplete'] is True
                assert page['failures'] == ['ValueError']
                assert page['next_cursor'] == journals[0].stream_id
            if not page['has_more']:
                break
            assert page['next_cursor'] is not None
            assert page['next_cursor'] != cursor
            cursor = page['next_cursor']
        else:
            pytest.fail('corrupt directory did not finish within five pages')
        assert failures == 1
        assert [item['workflow_id'] for item in found] == [valid_id]
        assert not log_calls
    assert runtime.snapshot() == runtime_before
    assert scenario.broker.snapshot() == broker_before
    assert not scenario.counts()
    assert {
        journal.stream_id: tuple(runtime.store.read_stream(journal.stream_id))
        for journal in journals
    } == before
    assert runtime.completion(corrupt_id) is None
    assert runtime.completion(valid_id) is None


def test_launch_pending_joins_finished_worker_before_next_scan(tmp_path):
    from agent_rocko.orchestration_workflow_runtime import _Job

    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    exiting = threading.Event()
    release_teardown = threading.Event()

    def slow_teardown_worker():
        job.finished.set()
        exiting.set()
        release_teardown.wait(2.0)

    job = _Job()
    job.thread = threading.Thread(target=slow_teardown_worker, daemon=True)
    with runtime._lock:
        runtime._state = 'running'
        runtime._jobs['exiting-workflow'] = job
    job.thread.start()
    assert exiting.wait(2.0)
    assert job.thread.is_alive()

    timer = threading.Timer(0.05, release_teardown.set)
    timer.start()
    try:
        started = time.monotonic()
        runtime._launch_pending()
        elapsed = time.monotonic() - started
    finally:
        timer.cancel()
        release_teardown.set()
        job.thread.join(timeout=2.0)

    assert not job.thread.is_alive()
    assert 'exiting-workflow' not in runtime._jobs
    assert elapsed < 1.0
