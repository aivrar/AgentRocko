"""Bounded pre-dispatch recovery; integrity and ambiguous work fail visibly."""

import errno
import sqlite3
import threading
from types import SimpleNamespace

import pytest

import agent_rocko.workflow_completion_delivery as module
from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _clear
from .test_workflow_completion_delivery import _completed_without_delivery, _create


@pytest.fixture
def setup_delivery(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    monkeypatch.setattr(module, '_RETRY_DELAYS', (.01, .01, .01))
    yield scenario, runtime, runtime.delivery
    assert runtime.delivery.stop()['thread_count'] == 0
    _clear(scenario.broker)


@pytest.mark.parametrize('stage', ['scan', 'thread_start'])
def test_transient_dispatch_failure_recovers_and_delivers_exactly_once(setup_delivery, monkeypatch, stage):
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    attempts = []
    if stage == 'scan':
        scan = delivery._scan

        def fail_once():
            attempts.append('scan')
            if len(attempts) == 1:
                raise OSError(errno.EIO, 'private path must not enter public health')
            return scan()

        monkeypatch.setattr(delivery, '_scan', fail_once)
    else:
        start = threading.Thread.start

        def start_once(thread):
            if thread.name == 'ar-parent-delivery':
                attempts.append('thread_start')
                if len(attempts) == 1:
                    raise RuntimeError('thread exhaustion')
            return start(thread)

        monkeypatch.setattr(threading.Thread, 'start', start_once)
    delivery.start()
    _until(lambda: (delivery.journal.delivery(scenario.workflow_id) or {}).get('state') == 'delivered')
    assert attempts == [stage, stage]
    assert len(scenario.bootstrap_worker.requests) == 1
    health = delivery.status(scenario.workflow_id)['service']
    assert health['state'] == 'running'
    assert health['reason'] is None and health['retry_attempt'] == 0


def test_repeated_resource_failure_stops_after_three_retries_with_safe_public_health(setup_delivery, monkeypatch):
    scenario, runtime, delivery = setup_delivery
    _create(scenario, runtime)
    attempts = []

    def fail():
        attempts.append(1)
        raise OSError(errno.EMFILE, 'private secret filename')

    monkeypatch.setattr(delivery, '_scan', fail)
    delivery.start()
    _until(lambda: delivery.snapshot()['state'] == 'failed')
    assert len(attempts) == 4
    assert not delivery.snapshot()['running']
    health = delivery.status(scenario.workflow_id)['service']
    assert health == dict(state='failed', retry_attempt=3, retry_at_ms=0,
                         reason='retry_limit', error_type='OSError', active=False,
                         skipped_record_count=0, skipped_records=[])
    assert not scenario.bootstrap_worker.requests


@pytest.mark.parametrize('damage', ['hash', 'empty', 'missing_root'])
def test_corrupt_scanned_stream_does_not_block_healthy_delivery(setup_delivery, monkeypatch, damage):
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    enumerate_streams = runtime.store.enumerate_streams
    read_stream = runtime.store.read_stream
    monkeypatch.setattr(runtime.store, 'enumerate_streams', lambda **kwargs:
        [SimpleNamespace(stream_id='corrupt',sequence=1,head_hash='0'*64), *enumerate_streams(**kwargs)])

    def corrupt(stream_id, **kwargs):
        if stream_id != 'corrupt':
            return read_stream(stream_id, **kwargs)
        if damage == 'hash':
            raise HarnessEventStoreIntegrityError('broken event hash')
        return [] if damage == 'empty' else [SimpleNamespace(payload={})]

    monkeypatch.setattr(runtime.store, 'read_stream', corrupt)
    delivery.start()
    _until(lambda: (delivery.journal.delivery(scenario.workflow_id) or {}).get('state') == 'delivered')
    assert delivery.snapshot()['state'] == 'running'
    assert delivery.status(scenario.workflow_id)['service']['skipped_record_count'] == 1
    assert delivery.status(scenario.workflow_id)['service']['skipped_records'][0]['id'] == 'corrupt'
    assert delivery.snapshot()['retry_attempt'] == 0
    assert len(scenario.bootstrap_worker.requests) == 1


def test_a_running_model_backup_holds_stop_and_shows_in_the_snapshot(setup_delivery):
    _scenario, _runtime, delivery = setup_delivery
    release, finished = threading.Event(), threading.Event()
    def turn():
        release.wait(10)
        finished.set()
    thread = threading.Thread(target=turn, daemon=True)
    thread.start()
    delivery.chat_backups = SimpleNamespace(threads=lambda: (thread,) if thread.is_alive() else (),
                                            request_stop=lambda: None, prepare_start=lambda: None)
    assert delivery.snapshot()['thread_count'] == 1
    threading.Timer(.2, release.set).start()
    assert delivery.stop(timeout_seconds=5)['thread_count'] == 0 and finished.is_set()


def test_start_refuses_while_a_stopping_backup_still_runs(setup_delivery):
    _scenario, _runtime, delivery = setup_delivery
    release = threading.Event()
    thread = threading.Thread(target=release.wait, args=(10,), daemon=True)
    thread.start()
    delivery.chat_backups = SimpleNamespace(threads=lambda: (thread,) if thread.is_alive() else (),
                                            request_stop=lambda: None, prepare_start=lambda: None)
    delivery.request_stop()
    with pytest.raises(RuntimeError, match='still stopping'):
        delivery.start()
    release.set()
    thread.join(5)


def test_shutdown_interrupts_recovery_backoff(setup_delivery, monkeypatch):
    _, _, delivery = setup_delivery
    monkeypatch.setattr(module, '_RETRY_DELAYS', (60, 60, 60))

    def fail():
        raise OSError(errno.EAGAIN, 'temporary contention')

    monkeypatch.setattr(delivery, '_scan', fail)
    delivery.start()
    _until(lambda: delivery.snapshot()['state'] == 'retrying')
    assert delivery.stop(timeout_seconds=1)['thread_count'] == 0


def _busy():
    error = sqlite3.OperationalError('database is locked')
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
    return error


def test_a_passing_lock_before_the_turn_does_not_stop_delivery(setup_delivery, monkeypatch):
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    deliver = delivery.deliver_one
    calls = []

    def busy_once(workflow_id, **kwargs):
        calls.append(workflow_id)
        if len(calls) == 1:
            raise _busy()
        return deliver(workflow_id, **kwargs)

    monkeypatch.setattr(delivery, 'deliver_one', busy_once)
    delivery.start()
    _until(lambda: (delivery.journal.delivery(scenario.workflow_id) or {}).get('state') == 'delivered', timeout=20)
    assert delivery.snapshot()['state'] != 'failed'
    assert len(scenario.bootstrap_worker.requests) == 1
    assert delivery.stop()['thread_count'] == 0


def _delivered_after_one_wait(scenario, delivery, failed):
    delivery.start()
    _until(lambda: (delivery.journal.delivery(scenario.workflow_id) or {}).get('state') == 'delivered', timeout=20)
    assert failed and delivery.journal.delivery(scenario.workflow_id)['deferrals'] == 1
    assert delivery.snapshot()['state'] != 'failed'
    assert len(scenario.bootstrap_worker.requests) == 1
    assert delivery.stop()['thread_count'] == 0


def test_a_passing_lock_before_the_notice_is_saved_stays_queued(setup_delivery, monkeypatch):
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    notify = delivery.fabric.notify
    failed = []

    def busy_once(**kwargs):
        if not failed:
            failed.append('notify')
            raise _busy()
        return notify(**kwargs)

    monkeypatch.setattr(delivery.fabric, 'notify', busy_once)
    _delivered_after_one_wait(scenario, delivery, failed)


def test_a_passing_lock_after_the_notice_is_saved_stays_queued(setup_delivery, monkeypatch):
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    store = delivery.fabric.harness.runtime.context_checkpoint_store
    read = store.read_chat_window
    failed = []

    def busy_once(*args, **kwargs):
        events = read(*args, **kwargs)
        if not failed and any(event.event_type == 'chat.notification.message' for event in events):
            failed.append('window')
            raise _busy()
        return events

    monkeypatch.setattr(store, 'read_chat_window', busy_once)
    _delivered_after_one_wait(scenario, delivery, failed)


def test_a_passing_lock_on_the_receipt_never_repeats_the_model(setup_delivery, monkeypatch):
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    update = delivery.journal.update_delivery
    failed = []

    def busy_receipt(workflow_id, request_id, state, **kwargs):
        if state == 'delivered' and not failed:
            failed.append(state)
            raise _busy()
        return update(workflow_id, request_id, state, **kwargs)

    monkeypatch.setattr(delivery.journal, 'update_delivery', busy_receipt)
    delivery.start()
    _until(lambda: (delivery.journal.delivery(scenario.workflow_id) or {}).get('state') == 'delivered', timeout=20)
    assert failed and delivery.snapshot()['state'] != 'failed'
    assert len(scenario.bootstrap_worker.requests) == 1
    assert delivery.stop()['thread_count'] == 0


def test_delivery_receipt_failure_is_visible_and_restart_never_repeats_model_work(setup_delivery, monkeypatch):
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    update = delivery.journal.update_delivery

    def fail_receipt(workflow_id, request_id, state, **kwargs):
        if state == 'delivered':
            raise OSError(errno.EIO, 'receipt not saved')
        return update(workflow_id, request_id, state, **kwargs)

    monkeypatch.setattr(delivery.journal, 'update_delivery', fail_receipt)
    delivery.start()
    # Source295: only this workflow is held (its chat turn ran), shown as a skipped record; the service keeps going.
    _until(lambda: delivery.snapshot().get('skipped_record_count') == 1)
    assert delivery.snapshot()['state'] == 'running'
    assert delivery.journal.delivery(scenario.workflow_id)['state'] == 'delivering'
    assert len(scenario.bootstrap_worker.requests) == 1
    assert delivery.stop()['thread_count'] == 0
    monkeypatch.setattr(delivery.journal, 'update_delivery', update)
    delivery.start()
    _until(lambda: (delivery.journal.delivery(scenario.workflow_id) or {}).get('state') == 'delivered')
    assert len(scenario.bootstrap_worker.requests) == 1


@pytest.mark.parametrize('scanner_name,error_type', [('comfy_completion', ValueError), ('runtime_updates', OSError)])
def test_optional_scan_failure_does_not_halt_unrelated_parent_delivery(setup_delivery, monkeypatch, scanner_name, error_type):
    import json
    scenario, runtime, delivery = setup_delivery
    _completed_without_delivery(scenario, runtime)
    def broken():
        raise error_type('private scanner document path must not enter public health')
    scanner = SimpleNamespace(scan_page=broken)
    monkeypatch.setattr(delivery, scanner_name, scanner)
    delivery.start()
    _until(lambda: delivery.snapshot()['state'] == 'failed' or
        (delivery.journal.delivery(scenario.workflow_id) or {}).get('state') == 'delivered')
    assert delivery.snapshot()['state'] == 'running'
    assert len(scenario.bootstrap_worker.requests) == 1
    damage = delivery.snapshot()['skipped_records']
    assert {'kind': 'scanner', 'id': scanner_name, 'error_type': error_type.__name__} in damage
    assert 'private scanner document path' not in json.dumps(delivery.snapshot())
    assert delivery.stop()['thread_count'] == 0
    # A repaired optional reader clears its own diagnostic on a normal scan,
    # without another notification model call or uncertain delivery replay.
    scanner.scan_page = lambda: False
    delivery.start()
    _until(lambda: delivery.snapshot()['skipped_record_count'] == 0)
    assert len(scenario.bootstrap_worker.requests) == 1


def test_a_workflow_created_and_never_run_is_skipped_until_its_journal_grows(setup_delivery, monkeypatch):
    scenario, runtime, delivery = setup_delivery
    _create(scenario, runtime)
    journal = scenario.controller._journal(scenario.workflow_id)
    reads = []
    read_stream = runtime.store.read_stream
    def counted(stream_id, **kwargs):
        if stream_id == journal.stream_id:
            reads.append(stream_id)
        return read_stream(stream_id, **kwargs)
    monkeypatch.setattr(runtime.store, 'read_stream', counted)
    delivery._scan()
    assert scenario.workflow_id in delivery._unrun_hints and not delivery._pending
    first = len(reads)
    delivery._scan()
    assert len(reads) == first and not delivery._pending
    scenario.run()
    runtime._complete(journal)
    delivery._scan()
    assert scenario.workflow_id not in delivery._unrun_hints and scenario.workflow_id in delivery._pending


def test_paging_the_workflow_scan_does_not_rerun_a_quiet_scanner(setup_delivery, monkeypatch):
    _, _, delivery = setup_delivery
    clock = [0.0]
    calls = []
    def quiet():
        calls.append(clock[0])
        return False
    def next_tick(seconds):
        clock[0] += seconds
        if clock[0] >= 5.5:
            delivery._stop.set()
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(delivery, '_scan', lambda: True)
    monkeypatch.setattr(delivery._wake, 'wait', next_tick)
    monkeypatch.setattr(delivery, 'runtime_updates', SimpleNamespace(scan_page=quiet))
    delivery._loop()
    assert calls == [0.0, 5.0]


def test_failed_optional_scan_keeps_five_second_cadence_during_other_backlog(setup_delivery, monkeypatch):
    _, _, delivery = setup_delivery
    clock = [0.0]
    broken_calls, healthy_calls = [], []
    def broken():
        broken_calls.append(clock[0])
        raise ValueError('unreadable optional source')
    def healthy():
        healthy_calls.append(clock[0])
        return True
    def next_tick(seconds):
        clock[0] += seconds
        if clock[0] >= 5.5:
            delivery._stop.set()
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(delivery, '_scan', lambda: False)
    monkeypatch.setattr(delivery._wake, 'wait', next_tick)
    monkeypatch.setattr(delivery, 'comfy_completion', SimpleNamespace(scan_page=healthy))
    monkeypatch.setattr(delivery, 'runtime_updates', SimpleNamespace(scan_page=broken))
    delivery._loop()
    assert broken_calls == [0.0, 5.0]
    assert len(healthy_calls) == 22
    assert delivery.snapshot()['skipped_records'] == [
        dict(kind='scanner', id='runtime_updates', error_type='ValueError')]
