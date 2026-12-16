"""One durable, governed comparison of candidate tests with their original code."""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
import uuid

from .global_resource_contracts import GlobalResourceLeaseReceipt, GlobalResourceRequest
from .contract_spine import SessionIdentity
from .group_launch import base_interpreter
from .process_identity import ProcessIdentityObservation, observe_process_identity
from .resource_contracts import AdmissionClass
from .resource_governed_native_process import ResourceGovernedNativeProcessResult, ResourceGovernedNativeProcessRunner
from .self_build_workspace import SelfBuildCandidatePlan

TEST_DIRECTORY = 'src/agent_rocko/self_build_tests'
MAX_SUMMARY_LOG_BYTES = 128 * 1024
MAX_FAILURE_EXCERPT_BYTES = 4096


def execution_summary(owner, receipt):
    """Read verified host counts and an explicitly bounded failure-log excerpt."""
    root = owner.state_root / 'self-build/native-logs'
    path = Path(receipt['log_path'])
    if (root.is_symlink() or not path.is_absolute() or path.parent != root
            or path.is_symlink() or path.resolve().parent != root.resolve()):
        raise ValueError('execution log escaped its owned directory')
    size = receipt['log_bytes']
    if type(size) is not int or size < 0:
        raise ValueError('invalid execution log size')
    if size > MAX_SUMMARY_LOG_BYTES or receipt['log_truncated']:
        return None
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(descriptor, 'rb') as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != size:
            raise ValueError('execution log type or size differs from receipt')
        raw = stream.read(size + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != receipt['log_sha256']:
        raise ValueError('execution log differs from saved digest')
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    summary = {key: value[key] for key in ('schema_version', 'outcome', 'coverage', 'reason', 'returncode') if key in value}
    completion = value.get('completion')
    if isinstance(completion, dict):
        counts = {}
        for name in ('host', 'candidate', 'baseline'):
            row = completion.get(name)
            if isinstance(row, dict) and set(row) == {
                'tests', 'failures', 'errors', 'skipped', 'unexpected_successes', 'expected_failures'
            } and all(type(v) is int and v >= 0 for v in row.values()):
                counts[name] = row
        summary['completion'] = {**counts, 'outcome': completion.get('outcome')}
    containment = value.get('aggregate_containment')
    if isinstance(containment, dict):
        cleanup = containment.get('cleanup')
        summary['containment_enforced'] = containment.get('enforced') is True
        summary['cleanup_complete'] = isinstance(cleanup, dict) and cleanup.get('complete') is True
    diagnostic_outcome = completion.get('outcome') if isinstance(completion, dict) else None
    if (value.get('outcome') == 'failed'
            or diagnostic_outcome in ('failed', 'invalid', 'regression_reproduced')
    ) and isinstance(value.get('log_tail'), str):
        # Test output remains untrusted diagnostic text, not acceptance evidence.
        tail = value['log_tail'].encode('utf-8', errors='replace')
        summary['failure_log_tail'] = tail[-MAX_FAILURE_EXCERPT_BYTES:].decode('utf-8', errors='ignore')
    return summary


def _comparison_tree(owner, plan, build, target):
    owner.assembler.copy_snapshot(build.immutable_path, target, build.tree)
    tests = []
    for change in plan.changes:
        path = target / change.path
        if change.action == 'add':
            path.unlink()
        else:
            raw = owner.assembler.read_source_file(change.path, expected_sha256=change.before_sha256)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        relative = Path(change.path)
        if (relative.parent.as_posix() == TEST_DIRECTORY and relative.name.startswith('test_')
                and relative.suffix == '.py' and relative.stem.isidentifier()
                and change.action != 'delete'):
            tests.append(change)
    if owner.assembler.inspect_tree(target).tree_sha256 != build.base_tree_sha256:
        raise ValueError('reconstructed original tree differs from the sealed base identity')
    if not 1 <= len(tests) <= 32:
        raise ValueError('baseline requires 1..32 changed direct regression modules')
    identities = []
    test_paths = {change.path for change in tests}
    total = 0
    for change in plan.changes:
        if Path(change.path).parent.as_posix() != TEST_DIRECTORY:
            continue
        path = target / change.path
        if change.action == 'delete':
            path.unlink()
            continue
        raw = owner.assembler.read_candidate_file(build, change.path)
        if change.path in test_paths:
            total += len(raw)
            if len(raw) > 64 * 1024 or total > 512 * 1024:
                raise ValueError('baseline regression files exceed qualification bounds')
            identities.append(dict(path=change.path, sha256=change.after_sha256))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return identities, owner.assembler.inspect_tree(target)


def _save(owner, candidate_id, result):
    # Read again so independent qualification/review fields are not replaced by
    # the older journal snapshot retained during execution.
    journal = owner._read_journal(candidate_id)
    journal['baseline_result'] = result
    journal['updated_at_ns'] = time.time_ns()
    owner._write_journal(journal)


def _comparison_path(owner, name, *, identity=None):
    if not isinstance(name, str) or re.fullmatch(r'baseline-[A-Za-z0-9_-]{8,}', name) is None:
        raise ValueError('baseline comparison directory identity is invalid')
    root = owner.journal_root
    target = root / name
    if root.is_symlink() or target.is_symlink() or target.resolve().parent != root.resolve():
        raise ValueError('baseline comparison directory escaped its owned root')
    if identity is not None and target.exists():
        metadata = target.stat()
        if (not stat.S_ISDIR(metadata.st_mode)
                or identity != {'device': metadata.st_dev, 'inode': metadata.st_ino}):
            raise ValueError('baseline comparison directory was replaced')
    return target


@contextmanager
def _comparison_directory(owner, result):
    # The exact name is already durable before anything is created. Exclusive
    # mkdir also ensures this execution never adopts an existing directory.
    target = _comparison_path(owner, result['execution']['directory'])
    target.mkdir(mode=0o700)
    try:
        metadata = target.stat()
        result['execution']['directory_identity'] = {'device': metadata.st_dev, 'inode': metadata.st_ino}
        _save(owner, result['candidate_id'], result)
        yield target
    finally:
        try:
            _comparison_path(owner, target.name, identity=result['execution'].get('directory_identity'))
            shutil.rmtree(target)
        except (OSError, ValueError) as exc:
            result['cleanup_pending'] = True
            result['regression_reproduced'] = False
            result['execution']['cleanup_failure'] = type(exc).__name__ + ': ' + str(exc)[:1000]
            if result['execution']['phase'] == 'finished':
                result['execution']['final_state'] = 'failed'
            _save(owner, result['candidate_id'], result)
            raise


def _request(owner, journal, result):
    key = 'self-build-baseline-' + hashlib.sha256(journal['candidate_id'].encode()).hexdigest()[:32]
    return GlobalResourceRequest(1, key, journal['operation_id'], key,
        'verification', 'agent-rocko-baseline-comparison', AdmissionClass('batch'),
        owner.qualification_resources, result['started_at_ns'], 150_000_000_000, 100, False,
        exclusive_workspace_ids=(f'self-build-candidate-{journal["candidate_id"]}',))


def _evaluate(owner, result, target):
    native = ResourceGovernedNativeProcessResult.from_dict(result['native_result'])
    if native.receipt != GlobalResourceLeaseReceipt.from_dict(result['execution']['receipt']):
        raise ValueError('baseline result differs from its saved resource receipt')
    summary = execution_summary(owner, result['native_result'])
    result['summary'] = summary
    if owner.assembler.inspect_tree(target).tree_sha256 != result['execution_tree_sha256']:
        raise ValueError('baseline execution changed its read-only comparison tree')
    complete = (native.status == 'completed' and native.returncode == 0 and summary is not None
                and summary.get('outcome') == 'completed'
                and summary.get('containment_enforced') and summary.get('cleanup_complete'))
    result['state'] = 'completed' if complete else 'failed'
    counts = (summary or {}).get('completion', {}).get('baseline', {})
    result['regression_reproduced'] = bool(complete and counts.get('tests', 0) > 0
        and counts.get('failures', 0) > 0
        and all(counts.get(k) == 0 for k in ('errors', 'skipped', 'unexpected_successes', 'expected_failures')))


def _owner_absent(execution):
    saved = execution['owner']
    # Reuse the typed PID/incarnation validation before consulting the OS.
    identity = ProcessIdentityObservation(saved['pid'], 'running', 1, 'saved-baseline-owner',
                                          saved['process_start_token'])
    current = observe_process_identity(identity.pid, observed_at_ns=time.time_ns())
    return (current.state == 'absent' or current.state == 'running'
            and current.process_start_token != identity.process_start_token)


def _same_lease(current, saved):
    # The broker revision advances on process binding, release and expiry;
    # every other coordinate of this unrenewed baseline receipt must match.
    return (current.broker_revision >= saved.broker_revision
            and {key: value for key, value in current.as_dict().items() if key != 'broker_revision'}
            == {key: value for key, value in saved.as_dict().items() if key != 'broker_revision'})


def _verify_execution(owner, journal, result, cancellation, *, terminal=False):
    """Caller owns the exact baseline lock; verify before changing saved state."""
    execution = result.get('execution')
    if (not isinstance(execution, dict) or type(execution.get('schema_version')) is not int
            or execution['schema_version'] != 1):
        raise RuntimeError('baseline execution was already started; legacy ownership evidence requires inspection')
    if cancellation is not None and cancellation.is_set():
        raise RuntimeError('baseline recovery cancelled before verification')
    if not terminal and not _owner_absent(execution):
        raise RuntimeError('baseline execution owner is still present or cannot be verified')
    if terminal and result['state'] not in {'completed', 'failed'}:
        raise ValueError('baseline cleanup requires a terminal result')
    candidate_id = journal['candidate_id']
    plan = SelfBuildCandidatePlan.from_dict(journal['prepared']['candidate_plan'])
    build = owner.assembler.load_candidate(candidate_id)
    if (plan.candidate_id != candidate_id or plan.sha256() != build.plan_sha256
            or result['candidate_id'] != candidate_id
            or result['base_tree_sha256'] != build.base_tree_sha256
            or result['candidate_tree_sha256'] != build.tree.tree_sha256):
        raise ValueError('baseline recovery differs from the sealed candidate')
    phase = execution['phase']
    resource_phase = execution.get('recovered_from_phase', phase)
    if any(value not in {'preparing', 'admitting', 'executing', 'verifying', 'finished'}
           for value in (phase, resource_phase)):
        raise ValueError('baseline recovery phase is invalid')
    target = None
    if execution.get('directory') is not None:
        target = _comparison_path(owner, execution['directory'], identity=execution.get('directory_identity'))
    view = None
    if resource_phase != 'preparing':
        request = GlobalResourceRequest.from_dict(execution['request'])
        # Resource budgets can change after a restart. Validate immutable task
        # identity using the original saved budget, not the new admission budget.
        expected = _request(owner, journal, result)
        if any(request.as_dict()[key] != expected.as_dict()[key]
               for key in expected.as_dict() if key != 'requested'):
            raise ValueError('baseline resource request identity differs from its candidate')
        view = owner.resource_broker.request_lease_view(request)
        if resource_phase != 'admitting' and view is None:
            raise RuntimeError('baseline execution resource evidence is missing')
        if view is not None:
            receipt = view.receipt
            if execution.get('receipt') is not None and not _same_lease(receipt, GlobalResourceLeaseReceipt.from_dict(execution['receipt'])):
                raise ValueError('baseline resource receipt differs from its saved fence')
            processes = owner.resource_broker.process_bindings(lease_id=receipt.lease_id)
            if resource_phase == 'admitting':
                # Execution is impossible before the executing checkpoint. A
                # crash between admission and saving its receipt is recoverable.
                if processes:
                    raise RuntimeError('baseline admission unexpectedly owns a process')
                if cancellation is not None and cancellation.is_set():
                    raise RuntimeError('baseline recovery cancelled before resource release')
                view = owner.resource_broker.release(lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token, owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id, now_ns=time.time_ns(),
                    reason='baseline_execution_stopped_before_dispatch')
            if view.status not in {'released', 'expired', 'revoked'}:
                raise RuntimeError('baseline execution resources still need cleanup')
            if resource_phase == 'executing' and not processes:
                raise RuntimeError('baseline launch outcome has no recorded process; inspection is required')
            for process in processes:
                if (process.fencing_token != receipt.fencing_token
                        or process.owner_instance_id != receipt.request.owner_instance_id
                        or process.operation_id != receipt.request.operation_id
                        or process.workload_id != receipt.request.workload_id
                        or process.status != 'stopped'):
                    raise RuntimeError('baseline process ownership is not clear')
                if not _owner_absent({'owner': {'pid': process.pid, 'process_start_token': process.process_start_token}}):
                    raise RuntimeError('baseline child process is still present or cannot be verified')
    if cancellation is not None and cancellation.is_set():
        raise RuntimeError('baseline recovery cancelled before journal completion')
    if result.get('native_result') is not None:
        native = ResourceGovernedNativeProcessResult.from_dict(result['native_result'])
        if view is None or not _same_lease(view.receipt, native.receipt):
            raise ValueError('saved baseline result resource identity differs')
    return target, phase


def _recover(owner, journal, result, cancellation):
    """Called only while holding the original exact baseline execution lock."""
    target, phase = _verify_execution(owner, journal, result, cancellation)
    execution = result['execution']
    candidate_id = journal['candidate_id']
    if phase == 'verifying':
        if target is None or not target.is_dir():
            raise RuntimeError('baseline comparison tree is missing before result verification')
        _evaluate(owner, result, target)
    elif phase == 'finished':
        result['state'] = execution['final_state']
        if result['state'] not in {'completed', 'failed'}:
            raise ValueError('saved baseline final state is invalid')
        if result['native_result'] is not None:
            execution_summary(owner, result['native_result'])
    else:
        result.update(state='failed', reason='baseline_interrupted_outcome_unknown',
                      regression_reproduced=False, outcome_unknown=True)
    # Persist the verified outcome before removing its comparison directory, so
    # another interruption during cleanup can resume the same finalization.
    execution.setdefault('recovered_from_phase', phase)
    execution.update(phase='finished', final_state=result['state'])
    result.update(state='running', recovered=True)
    _save(owner, candidate_id, result)
    if target is not None and target.exists():
        shutil.rmtree(target)
    if 'cleanup_pending' in result:
        result['cleanup_pending'] = False
    result['state'] = execution['final_state']
    return result


def _ensure_completion_event(owner, journal, result, cancellation=None):
    execution = result.get('execution') or {}
    if execution.get('completion_event_recorded') is not False:
        # Old terminal records do not identify their original event session.
        # Do not guess that attribution or rewrite historical successful reads.
        return
    if cancellation is not None and cancellation.is_set():
        raise RuntimeError('baseline finalization cancelled before completion event')
    if result['state'] not in {'completed', 'failed'} or result['candidate_id'] != journal['candidate_id']:
        raise ValueError('baseline completion event requires the exact terminal result')
    session = SessionIdentity(**execution['event_session'])
    owner._emit(operation_id=journal['operation_id'], candidate_id=journal['candidate_id'],
        command_suffix='baseline', event_type='self_build.production.baseline_completed',
        payload=dict(candidate_id=journal['candidate_id'], state=result['state'],
                     regression_reproduced=result['regression_reproduced']), event_session=session)
    # The existing H1 command ID makes a crash after append but before this
    # acknowledgement replay the same event, even after the service restarts.
    execution['completion_event_recorded'] = True
    _save(owner, journal['candidate_id'], result)


def _retry_terminal_cleanup(owner, journal, result, cancellation):
    execution = result.get('execution') or {}
    if result.get('cleanup_pending') is not True:
        if (result['state'] == 'failed' and 'cleanup_pending' not in result
                and execution.get('directory') is not None
                and _comparison_path(owner, execution['directory']).exists()):
            raise RuntimeError('legacy baseline cleanup ownership requires inspection')
        return
    if not isinstance(execution.get('directory_identity'), dict):
        raise RuntimeError('baseline cleanup directory identity is missing')
    target, _ = _verify_execution(owner, journal, result, cancellation, terminal=True)
    if target is None:
        raise RuntimeError('baseline cleanup directory identity is missing')
    if target.exists():
        shutil.rmtree(target)
    result['cleanup_pending'] = False
    _save(owner, journal['candidate_id'], result)


def _complete(owner, journal, result):
    result['completed_at_ns'] = time.time_ns()
    execution = result['execution']
    execution.setdefault('event_session', owner.event_session.as_dict())
    execution['completion_event_recorded'] = False
    _save(owner, journal['candidate_id'], result)
    _ensure_completion_event(owner, journal, result)


def run_baseline(owner, candidate_id, *, cancellation=None):
    if not owner.available:
        raise RuntimeError('baseline execution requires the global H2 broker')
    # The same exact candidate cannot execute twice, including after reopening.
    with owner.event_store.acquire_execution_lease('self-build-baseline/' + candidate_id):
        journal = owner.candidate(candidate_id)
        previous = journal.get('baseline_result')
        if previous is not None:
            if previous['state'] == 'running':
                previous = _recover(owner, journal, previous, cancellation)
                _complete(owner, journal, previous)
            else:
                _ensure_completion_event(owner, journal, previous, cancellation)
                _retry_terminal_cleanup(owner, journal, previous, cancellation)
            return {**previous, 'replayed': True}
        if cancellation is not None and cancellation.is_set():
            raise RuntimeError('baseline cancelled before execution')
        plan = SelfBuildCandidatePlan.from_dict(journal['prepared']['candidate_plan'])
        build = owner.assembler.load_candidate(candidate_id)
        if plan.candidate_id != candidate_id or plan.sha256() != build.plan_sha256:
            raise ValueError('baseline plan differs from sealed candidate')
        identity = observe_process_identity(os.getpid(), observed_at_ns=time.time_ns())
        if identity.state != 'running':
            raise RuntimeError('baseline owner process identity is unavailable')
        result = dict(schema_version=1, candidate_id=candidate_id, state='running',
                      base_tree_sha256=build.base_tree_sha256, candidate_tree_sha256=build.tree.tree_sha256,
                      started_at_ns=time.time_ns(), regression_reproduced=False,
                      native_result=None, summary=None, source_repository_unchanged=True,
                      qualification_performed=False, review_performed=False, promotion_performed=False,
                      execution=dict(schema_version=1, phase='preparing',
                          event_session=owner.event_session.as_dict(),
                          directory='baseline-' + uuid.uuid4().hex,
                          owner=dict(pid=identity.pid, process_start_token=identity.process_start_token)))
        _save(owner, candidate_id, result)
        try:
            with _comparison_directory(owner, result) as target:
                identities, snapshot = _comparison_tree(owner, plan, build, target)
                result.update(tests=identities, execution_tree_sha256=snapshot.tree_sha256)
                request = _request(owner, journal, result)
                result['execution'].update(phase='admitting', request=request.as_dict())
                _save(owner, candidate_id, result)
                admitted = owner.resource_broker.admit(request, now_ns=time.time_ns())
                if not admitted.admitted or admitted.receipt is None:
                    raise RuntimeError(admitted.reason or 'baseline resource admission rejected')
                checker = Path(__file__).resolve().with_name('self_build_behavioral_qualification.py')
                command = [base_interpreter(), '-I', '-B', str(checker), '--candidate-root', str(target)]
                for item in identities:
                    command.extend(('--baseline-test', Path(item['path']).name))
                result['execution'].update(phase='executing', receipt=admitted.receipt.as_dict())
                try:
                    _save(owner, candidate_id, result)
                except Exception:
                    owner.resource_broker.release(lease_id=admitted.receipt.lease_id,
                        fencing_token=admitted.receipt.fencing_token,
                        owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
                        now_ns=time.time_ns(), reason='baseline_dispatch_checkpoint_failed')
                    raise
                native = ResourceGovernedNativeProcessRunner(owner.resource_broker,
                    owner.state_root / 'self-build/native-logs', containment=owner.containment).run_admitted(
                    admitted.receipt, command, cwd=target, timeout_seconds=120, cancellation=cancellation)
                result['native_result'] = native.as_dict()
                result['execution']['phase'] = 'verifying'
                _save(owner, candidate_id, result)
                _evaluate(owner, result, target)
                result['execution'].update(phase='finished', final_state=result['state'])
                result['state'] = 'running'
                _save(owner, candidate_id, result)
            result['state'] = result['execution']['final_state']
        except Exception as exc:
            result.update(state='failed', regression_reproduced=False,
                          reason=type(exc).__name__ + ': ' + str(exc)[:1000])
        _complete(owner, journal, result)
        return {**result, 'replayed': False}
