"""Terminal baseline event delivery and cleanup are restart-safe, without reruns."""
from dataclasses import replace
import multiprocessing
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from agent_rocko import self_build_baseline as baseline
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from agent_rocko.harness_event_store import HarnessCommandConflictError, HarnessExecutionLeaseUnavailable, operation_stream_id
from .test_production_behavioral_gate import authority as authority
from .test_self_build_baseline import candidate as candidate, _clear
from .test_self_build_baseline_recovery import _interrupted_record, _no_dispatch


def _terminal(owner, build, *, directory=False, phase='preparing'):
    result = _interrupted_record(owner, build, phase=phase)
    result.update(state='failed', reason='original comparison failed')
    target = None
    if directory:
        target = owner.journal_root / 'baseline-finalize1234'
        target.mkdir(); (target / 'evidence').write_text('owned comparison')
        metadata = target.stat()
        result['execution'].update(directory=target.name,
            directory_identity={'device': metadata.st_dev, 'inode': metadata.st_ino})
        result['cleanup_pending'] = True
    baseline._complete(owner, owner.candidate(build.candidate_id), result)
    return result, target


def _events(owner, result):
    session = SessionIdentity(**result['execution']['event_session'])
    return owner.event_store.read_stream(operation_stream_id(session, 'baseline-operation'))


@pytest.mark.parametrize('fault', ['before_append', 'after_append', 'ack_write'])
def test_completion_event_retries_exactly_once_in_original_session(candidate, monkeypatch, fault):
    owner, _, build = candidate
    emit, write = owner._emit, owner._write_journal
    def failed_emit(**kwargs):
        if fault == 'after_append':
            emit(**kwargs)
        raise OSError('event delivery interrupted')
    def failed_ack(journal):
        if journal['baseline_result']['execution'].get('completion_event_recorded'):
            raise OSError('event acknowledgement interrupted')
        write(journal)
    if fault == 'ack_write':
        monkeypatch.setattr(owner, '_write_journal', failed_ack)
    else:
        monkeypatch.setattr(owner, '_emit', failed_emit)
    with pytest.raises(OSError, match='interrupted'):
        _terminal(owner, build)
    before = owner.candidate(build.candidate_id)['baseline_result']
    assert before['state'] == 'failed' and not before['execution']['completion_event_recorded']
    monkeypatch.setattr(owner, '_emit', emit)
    monkeypatch.setattr(owner, '_write_journal', write)
    owner.event_session = replace(owner.event_session, instance_id='restarted-service', session_id='new-session')
    _no_dispatch(monkeypatch)
    recovered = owner.baseline(build.candidate_id)
    assert recovered['completed_at_ns'] == before['completed_at_ns']
    assert recovered['reason'] == before['reason'] and recovered['state'] == 'failed'
    assert recovered['execution']['event_session'] == before['execution']['event_session']
    events = _events(owner, recovered)
    assert len(events) == 1 and events[0].event_type == 'self_build.production.baseline_completed'
    assert owner.event_store.read_stream(operation_stream_id(owner.event_session, 'baseline-operation')) == ()
    saved = owner._journal_path(build.candidate_id).read_bytes()
    assert owner.baseline(build.candidate_id) == recovered
    assert owner._journal_path(build.candidate_id).read_bytes() == saved
    assert len(_events(owner, recovered)) == 1


def test_conflicting_event_keeps_pending_result_without_deleting_directory(candidate, monkeypatch):
    owner, _, build = candidate
    result, target = _terminal(owner, build, directory=True)
    journal = owner.candidate(build.candidate_id)
    journal['baseline_result']['execution']['completion_event_recorded'] = False
    journal['baseline_result']['execution']['event_session'] = replace(owner.event_session, session_id='wrong-session').as_dict()
    owner._write_journal(journal)
    before = owner._journal_path(build.candidate_id).read_bytes()
    _no_dispatch(monkeypatch)
    with pytest.raises(HarnessCommandConflictError):
        owner.baseline(build.candidate_id)
    assert owner._journal_path(build.candidate_id).read_bytes() == before
    assert (target / 'evidence').read_text() == 'owned comparison'


@pytest.mark.skipif(sys.platform != 'linux', reason='production baseline sandbox')
def test_real_cleanup_failure_recovers_in_same_service_without_changing_failed_result(candidate, monkeypatch):
    owner, _, build = candidate
    remove = baseline.shutil.rmtree
    def fail_owned(path, *args, **kwargs):
        if Path(path).parent == owner.journal_root:
            raise OSError('fixture cleanup temporarily unavailable')
        return remove(path, *args, **kwargs)
    monkeypatch.setattr(baseline.shutil, 'rmtree', fail_owned)
    failed = owner.baseline(build.candidate_id)
    assert failed['state'] == 'failed' and failed['cleanup_pending']
    assert not failed['regression_reproduced'] and failed['native_result']['status'] == 'completed'
    assert failed['execution']['final_state'] == 'failed'
    target = owner.journal_root / failed['execution']['directory']
    assert target.is_dir()
    monkeypatch.setattr(baseline.shutil, 'rmtree', remove)
    _no_dispatch(monkeypatch)
    recovered = owner.baseline(build.candidate_id)
    assert recovered == {**failed, 'cleanup_pending': False, 'replayed': True}
    assert not target.exists() and len(_events(owner, recovered)) == 1
    assert owner.baseline(build.candidate_id) == recovered
    _clear(owner)


@pytest.mark.parametrize('fault', ['partial_delete', 'ack_write'])
def test_terminal_cleanup_can_retry_partial_deletion_or_lost_ack(candidate, monkeypatch, fault):
    owner, _, build = candidate
    before, target = _terminal(owner, build, directory=True)
    (target / 'second').write_text('also owned')
    remove, write = baseline.shutil.rmtree, owner._write_journal
    if fault == 'partial_delete':
        def interrupted(path, *args, **kwargs):
            assert Path(path) == target
            (target / 'evidence').unlink()
            raise OSError('partial cleanup interrupted')
        monkeypatch.setattr(baseline.shutil, 'rmtree', interrupted)
    else:
        def interrupted(journal):
            if journal['baseline_result']['cleanup_pending'] is False:
                raise OSError('cleanup acknowledgement interrupted')
            write(journal)
        monkeypatch.setattr(owner, '_write_journal', interrupted)
    _no_dispatch(monkeypatch)
    with pytest.raises(OSError, match='interrupted'):
        owner.baseline(build.candidate_id)
    assert owner.candidate(build.candidate_id)['baseline_result'] == before
    monkeypatch.setattr(baseline.shutil, 'rmtree', remove)
    monkeypatch.setattr(owner, '_write_journal', write)
    recovered = owner.baseline(build.candidate_id)
    assert recovered == {**before, 'cleanup_pending': False, 'replayed': True}
    assert not target.exists()


@pytest.mark.parametrize('replacement', ['directory', 'symlink'])
def test_cleanup_refuses_a_replaced_directory(candidate, monkeypatch, replacement):
    owner, _, build = candidate
    _, target = _terminal(owner, build, directory=True)
    retained = owner.journal_root / 'retained-original'
    assert target.resolve().parent == retained.resolve().parent == owner.journal_root.resolve()
    target.rename(retained)
    if replacement == 'directory':
        target.mkdir(); (target / 'unrelated').write_text('keep')
    else:
        target.symlink_to(retained, target_is_directory=True)
    before = owner._journal_path(build.candidate_id).read_bytes()
    _no_dispatch(monkeypatch)
    with pytest.raises(ValueError, match='replaced|escaped'):
        owner.baseline(build.candidate_id)
    assert owner._journal_path(build.candidate_id).read_bytes() == before
    assert (retained / 'evidence').is_file()
    if replacement == 'directory':
        assert (target / 'unrelated').read_text() == 'keep'


def test_terminal_cleanup_keeps_live_resources_and_missing_process_evidence_blocked(candidate, monkeypatch):
    owner, _, build = candidate
    before, target = _terminal(owner, build, directory=True, phase='executing')
    request = GlobalResourceRequest.from_dict(before['execution']['request'])
    receipt = owner.resource_broker.admit(request, now_ns=time.time_ns()).receipt
    _no_dispatch(monkeypatch)
    with pytest.raises(RuntimeError, match='resources still need cleanup'):
        owner.baseline(build.candidate_id)
    owner.resource_broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
        now_ns=time.time_ns(), reason='fixture_no_launch')
    with pytest.raises(RuntimeError, match='no recorded process'):
        owner.baseline(build.candidate_id)
    assert owner.candidate(build.candidate_id)['baseline_result'] == before and target.is_dir()


def test_terminal_recovery_honors_cancellation_lock_and_missing_directory_identity(candidate, monkeypatch):
    owner, _, build = candidate
    _, target = _terminal(owner, build, directory=True)
    saved = owner._journal_path(build.candidate_id).read_bytes()
    _no_dispatch(monkeypatch)
    stop = threading.Event(); stop.set()
    with pytest.raises(RuntimeError, match='cancelled'):
        owner.baseline(build.candidate_id, cancellation=stop)
    with owner.event_store.acquire_execution_lease('self-build-baseline/' + build.candidate_id):
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            owner.baseline(build.candidate_id)
    assert owner._journal_path(build.candidate_id).read_bytes() == saved
    journal = owner.candidate(build.candidate_id)
    del journal['baseline_result']['execution']['directory_identity']
    owner._write_journal(journal)
    with pytest.raises(RuntimeError, match='directory identity is missing'):
        owner.baseline(build.candidate_id)
    assert target.is_dir()


def _exit_at_event(owner, candidate_id, after_append):
    owner.event_session = replace(owner.event_session, instance_id='original-producer')
    emit = owner._emit
    def interrupted(**kwargs):
        if after_append:
            emit(**kwargs)
        os._exit(82)
    owner._emit = interrupted
    owner.baseline(candidate_id)
    os._exit(83)


@pytest.mark.skipif(sys.platform != 'linux', reason='real process exit and production sandbox')
@pytest.mark.parametrize('after_append', [False, True])
def test_real_process_exit_recovers_completion_event_once(candidate, monkeypatch, after_append):
    owner, _, build = candidate
    worker = multiprocessing.get_context('fork').Process(target=_exit_at_event,
        args=(owner, build.candidate_id, after_append))
    worker.start(); worker.join(timeout=25)
    if worker.is_alive():
        worker.terminate(); worker.join(timeout=5)
        pytest.fail('Baseline subprocess exceeded its bounded test deadline')
    assert worker.exitcode == 82
    before = owner.candidate(build.candidate_id)['baseline_result']
    assert before['state'] == 'completed' and not before['execution']['completion_event_recorded']
    assert len(_events(owner, before)) == int(after_append)
    _no_dispatch(monkeypatch)
    recovered = owner.baseline(build.candidate_id)
    assert recovered['native_result'] == before['native_result']
    assert recovered['completed_at_ns'] == before['completed_at_ns']
    assert recovered['summary'] == before['summary'] and recovered['regression_reproduced']
    assert len(_events(owner, recovered)) == 1
    assert owner.baseline(build.candidate_id) == recovered
    _clear(owner)
