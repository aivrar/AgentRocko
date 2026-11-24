"""Interrupted baseline checkpoints never cause a second native dispatch."""
from dataclasses import replace
import multiprocessing
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from agent_rocko import self_build_baseline as baseline
from agent_rocko.global_resource_broker import GlobalResourceBrokerConflict
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
from agent_rocko.process_identity import ProcessIdentityObservation
from agent_rocko.self_build_task_tools import baseline_result_projection
from .test_production_behavioral_gate import authority as authority
from .test_self_build_baseline import candidate as candidate, _clear


def _interrupted_record(owner, build, *, phase='preparing'):
    journal = owner.candidate(build.candidate_id)
    result = dict(schema_version=1, candidate_id=build.candidate_id, state='running',
        base_tree_sha256=build.base_tree_sha256, candidate_tree_sha256=build.tree.tree_sha256,
        started_at_ns=time.time_ns(), regression_reproduced=False, native_result=None, summary=None,
        source_repository_unchanged=True, qualification_performed=False, review_performed=False,
        promotion_performed=False, execution=dict(schema_version=1, phase=phase,
            owner=dict(pid=os.getpid(), process_start_token='saved-owner')))
    if phase != 'preparing':
        result['execution']['request'] = baseline._request(owner, journal, result).as_dict()
    journal['baseline_result'] = result
    owner._write_journal(journal)
    return result


def _absent(monkeypatch):
    monkeypatch.setattr(baseline, 'observe_process_identity', lambda pid, *, observed_at_ns:
        ProcessIdentityObservation(pid, 'absent', observed_at_ns, 'fixture', reason='gone'))


def _no_dispatch(monkeypatch):
    monkeypatch.setattr(baseline.ResourceGovernedNativeProcessRunner, 'run_admitted',
        lambda *a, **k: pytest.fail('Recovery must not dispatch native execution'))


@pytest.mark.parametrize('owner_state', ['running', 'inaccessible', 'unsupported'])
def test_live_or_unknown_owner_retains_journal(candidate, monkeypatch, owner_state):
    owner, _, build = candidate
    result = _interrupted_record(owner, build)
    original = owner._journal_path(build.candidate_id).read_bytes()
    monkeypatch.setattr(baseline, 'observe_process_identity', lambda pid, *, observed_at_ns:
        ProcessIdentityObservation(pid, owner_state, observed_at_ns, 'fixture',
            'saved-owner' if owner_state == 'running' else None,
            None if owner_state == 'running' else 'unavailable'))
    _no_dispatch(monkeypatch)
    with pytest.raises(RuntimeError, match='owner is still present'):
        owner.baseline(build.candidate_id)
    assert owner._journal_path(build.candidate_id).read_bytes() == original
    assert owner.candidate(build.candidate_id)['baseline_result'] == result


@pytest.mark.parametrize('admit', [False, True])
def test_admission_checkpoint_closes_unknown_without_reexecution(candidate, monkeypatch, admit):
    owner, _, build = candidate
    result = _interrupted_record(owner, build, phase='admitting')
    request = GlobalResourceRequest.from_dict(result['execution']['request'])
    if admit:
        receipt = owner.resource_broker.admit(request, now_ns=time.time_ns()).receipt
        assert receipt is not None
    _absent(monkeypatch); _no_dispatch(monkeypatch)
    recovered = owner.baseline(build.candidate_id)
    assert recovered['state'] == 'failed' and recovered['outcome_unknown']
    assert recovered['recovered'] and recovered['replayed'] and not recovered['regression_reproduced']
    assert owner.baseline(build.candidate_id) == recovered
    _clear(owner)


def test_live_resources_then_unknown_launch_remain_blocked(candidate, monkeypatch):
    owner, _, build = candidate
    result = _interrupted_record(owner, build, phase='executing')
    request = GlobalResourceRequest.from_dict(result['execution']['request'])
    receipt = owner.resource_broker.admit(request, now_ns=time.time_ns()).receipt
    _absent(monkeypatch); _no_dispatch(monkeypatch)
    original = owner._journal_path(build.candidate_id).read_bytes()
    with pytest.raises(RuntimeError, match='resources still need cleanup'):
        owner.baseline(build.candidate_id)
    owner.resource_broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
        now_ns=time.time_ns(), reason='fixture_no_launch')
    with pytest.raises(RuntimeError, match='no recorded process'):
        owner.baseline(build.candidate_id)
    assert owner._journal_path(build.candidate_id).read_bytes() == original


def test_foreign_request_and_saved_fence_never_release(candidate, monkeypatch):
    owner, _, build = candidate
    result = _interrupted_record(owner, build, phase='admitting')
    request = GlobalResourceRequest.from_dict(result['execution']['request'])
    receipt = owner.resource_broker.admit(request, now_ns=time.time_ns()).receipt
    _absent(monkeypatch); _no_dispatch(monkeypatch)
    assert owner.resource_broker.request_lease_view(request).receipt == receipt
    with pytest.raises(GlobalResourceBrokerConflict):
        owner.resource_broker.request_lease_view(replace(request, priority=99))
    journal = owner.candidate(build.candidate_id)
    journal['baseline_result']['execution']['receipt'] = replace(receipt, fencing_token=receipt.fencing_token + 1).as_dict()
    owner._write_journal(journal)
    with pytest.raises(ValueError, match='saved fence'):
        owner.baseline(build.candidate_id)
    assert owner.resource_broker.lease_view(receipt.lease_id).status == 'active'


@pytest.mark.parametrize('phase', ['preparing', 'admitting'])
def test_cleanup_write_failure_can_be_retried_and_directory_escape_refused(candidate, monkeypatch, tmp_path, phase):
    owner, _, build = candidate
    result = _interrupted_record(owner, build, phase=phase)
    outside = tmp_path / 'outside'; outside.mkdir(); (outside / 'keep').write_text('keep')
    target = owner.journal_root / 'baseline-link1234'; target.symlink_to(outside, target_is_directory=True)
    journal = owner.candidate(build.candidate_id)
    journal['baseline_result']['execution']['directory'] = target.name
    owner._write_journal(journal)
    _absent(monkeypatch); _no_dispatch(monkeypatch)
    with pytest.raises(ValueError, match='escaped'):
        owner.baseline(build.candidate_id)
    assert (outside / 'keep').read_text() == 'keep'
    target.unlink(); target.mkdir(); (target / 'owned').write_text('owned')
    write = owner._write_journal
    def fail_write(value):
        raise OSError('durable journal unavailable')
    monkeypatch.setattr(owner, '_write_journal', fail_write)
    with pytest.raises(OSError, match='unavailable'):
        owner.baseline(build.candidate_id)
    assert (target / 'owned').is_file()
    monkeypatch.setattr(owner, '_write_journal', write)
    remove = baseline.shutil.rmtree
    def fail_cleanup(*args, **kwargs):
        raise OSError('cleanup interrupted')
    monkeypatch.setattr(baseline.shutil, 'rmtree', fail_cleanup)
    with pytest.raises(OSError, match='cleanup interrupted'):
        owner.baseline(build.candidate_id)
    assert owner.candidate(build.candidate_id)['baseline_result']['execution']['phase'] == 'finished'
    monkeypatch.setattr(baseline.shutil, 'rmtree', remove)
    result = owner.baseline(build.candidate_id)
    assert result['state'] == 'failed' and result['recovered']
    assert not target.exists()
    assert 'execution' not in baseline_result_projection(result)


def test_recovery_honors_cancellation_and_original_execution_lock(candidate, monkeypatch):
    owner, _, build = candidate
    _interrupted_record(owner, build)
    original = owner._journal_path(build.candidate_id).read_bytes()
    _absent(monkeypatch); _no_dispatch(monkeypatch)
    stop = threading.Event(); stop.set()
    with pytest.raises(RuntimeError, match='recovery cancelled'):
        owner.baseline(build.candidate_id, cancellation=stop)
    with owner.event_store.acquire_execution_lease('self-build-baseline/' + build.candidate_id):
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            owner.baseline(build.candidate_id)
    assert owner._journal_path(build.candidate_id).read_bytes() == original


def test_unknown_execution_requires_exact_child_exit_and_never_infers_test_result(candidate, monkeypatch):
    owner, _, build = candidate
    result = _interrupted_record(owner, build, phase='executing')
    request = GlobalResourceRequest.from_dict(result['execution']['request'])
    receipt = owner.resource_broker.admit(request, now_ns=time.time_ns()).receipt
    current = baseline.observe_process_identity(os.getpid(), observed_at_ns=time.time_ns())
    process = owner.resource_broker.bind_process(receipt, pid=current.pid,
        process_start_token=current.process_start_token, now_ns=time.time_ns())
    owner.resource_broker.confirm_process_stopped(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=request.owner_instance_id, operation_id=request.operation_id, pid=current.pid,
        process_start_token=current.process_start_token, now_ns=time.time_ns(), reason='fixture_reported_stopped')
    owner.resource_broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
        now_ns=time.time_ns(), reason='fixture_reported_stopped')
    # Saved producer identity is an older incarnation, but its recorded child
    # still matches this live PID. A terminal broker status alone is insufficient.
    _no_dispatch(monkeypatch)
    with pytest.raises(RuntimeError, match='child process is still present'):
        owner.baseline(build.candidate_id)
    _absent(monkeypatch)
    recovered = owner.baseline(build.candidate_id)
    assert recovered['state'] == 'failed' and recovered['outcome_unknown']
    assert recovered['native_result'] is None and recovered['summary'] is None
    assert not recovered['regression_reproduced']
    _clear(owner)


def _exit_at_checkpoint(owner, candidate_id, phase):
    saved = baseline._save
    def checkpoint(owner, candidate_id, result):
        saved(owner, candidate_id, result)
        if result['state'] == 'running' and result['execution']['phase'] == phase:
            os._exit(82)
    baseline._save = checkpoint
    owner.baseline(candidate_id)
    os._exit(83)


@pytest.mark.skipif(sys.platform != 'linux', reason='real process exit and production sandbox')
@pytest.mark.parametrize('phase', ['preparing', 'admitting', 'verifying', 'finished'])
def test_real_process_exit_reopens_each_durable_boundary(candidate, monkeypatch, phase):
    owner, _, build = candidate
    worker = multiprocessing.get_context('fork').Process(target=_exit_at_checkpoint,
        args=(owner, build.candidate_id, phase))
    worker.start(); worker.join(timeout=25)
    if worker.is_alive():
        worker.terminate(); worker.join(timeout=5)
        pytest.fail('Baseline subprocess exceeded its bounded test deadline')
    assert worker.exitcode == 82
    before = owner.candidate(build.candidate_id)['baseline_result']
    assert before['state'] == 'running' and before['execution']['phase'] == phase
    _no_dispatch(monkeypatch)
    result = owner.baseline(build.candidate_id)
    assert result['state'] == ('completed' if phase in {'verifying', 'finished'} else 'failed')
    assert result['replayed'] and result['recovered']
    if phase in {'verifying', 'finished'}:
        assert result['native_result'] == before['native_result']
        assert result['regression_reproduced']
    else:
        assert result['outcome_unknown'] and not result['regression_reproduced']
    assert owner.baseline(build.candidate_id) == result
    _clear(owner)
    assert not list(owner.journal_root.glob('baseline-*'))
