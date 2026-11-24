"""Workflow cancellation and process-exit recovery through the real CLI runner.

The CLI fixture is a bounded local Python child; no model service is invoked.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from agent_rocko.native_cli_provider import CodexCliModelAdapter
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime, WorkflowRuntimeCleanupRequired
from agent_rocko.process_identity import observe_process_identity
from .test_orchestration_workflow import _Scenario, _payload
from .test_orchestration_workflow_runtime import (
    _clear, _completion_events, _requested, _stop, _until,
)


class _LocalCli(CodexCliModelAdapter):
    def __init__(self, scenario, root, role, interrupted_role, crash=False):
        super().__init__(executable=sys.executable, workspace_root=root,
                         scratch_root=root, timeout_seconds=15)
        original = getattr(scenario, role)
        self.route = original.route
        self.reply = original.reply
        self.root = root
        self.role = role
        self.interrupted_role = interrupted_role
        self.crash = crash

    def _command(self, request, prompt_path):
        document = _payload(request)
        name = document['assignment']['workload_id']
        output = self.reply(document)
        hold = self.role == self.interrupted_role
        # A durable exclusive record makes duplicate CLI dispatch fail visibly.
        program = r'''
import json, os, subprocess, sys, time
from pathlib import Path
root, name, output, hold = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[-1] == '1'  # A reviewer's command adds --output-schema.
with (root / (name + '.call')).open('x') as stream:
    stream.write(str(os.getpid()))
    stream.flush()
    os.fsync(stream.fileno())
if hold:
    if (root / 'spawn-descendant').exists():
        subprocess.Popen([sys.executable, '-c',
            "import sys,time; from pathlib import Path; root=Path(sys.argv[1]); "
            "deadline=time.monotonic()+8; "
            "exec(\"while not (root/'release-descendant').exists() and time.monotonic()<deadline:\\n time.sleep(.02)\")",
            str(root)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (root / 'cli-ready').write_text(name)
    deadline = time.monotonic() + 8
    while not (root / 'release-cli').exists() and time.monotonic() < deadline:
        time.sleep(.02)
print(json.dumps({'type':'item.completed', 'item':{'type':'agent_message', 'text':output}}), flush=True)
print(json.dumps({'type':'turn.completed'}), flush=True)
'''
        return [sys.executable, '-B', '-c', program, str(self.root), name, output, '1' if hold else '0']

    def execute_with_process_observer(self, request, *, process_observer, **kwargs):
        if self.crash and self.role == self.interrupted_role:
            original = process_observer.process_started

            def started(**event):
                original(**event)
                (self.root / 'bound-child.json').write_text(json.dumps(event))
                _until(lambda: (self.root / 'cli-ready').exists())
                os._exit(82)  # No Python finally, H1 unlock, or H2 cleanup.

            process_observer.process_started = started
        # Exercise recovery of older children that were launched without a PID
        # namespace. New namespace launches have separate real-process cases.
        from agent_rocko.native_cli_provider import _run_bounded_process, _codex_result
        from .test_orchestrator_fabric import _Executor
        captured = _run_bounded_process(self._command(request, None), stdin_bytes=b'',
            cwd=self.root, environment=self.environment, timeout_seconds=15,
            cancellation=kwargs.get('cancellation'), process_observer=process_observer)
        output = _codex_result(captured, self.route.model).content
        # The real caller also passes cpu_millicores and operation_id, which the plain double doesn't take.
        return _Executor(self.route.provider_id, self.route.model, output, 18201).execute(
            request, cancellation=kwargs.get('cancellation'), on_stream_event=kwargs.get('on_stream_event'))


def _scenario(root, role, *, create=True, crash=False):
    scenario = _Scenario(root, mode='approved', create_capsules=create)
    scenario.workloads = [s for s in scenario.workloads if s['workload_id'] in {'wa', 'ra'}]
    for kind in ('worker', 'reviewer'):
        scenario.resolver.executors['model-route:' + kind] = _LocalCli(
            scenario, root, kind, role, crash)
    if create:
        scenario.create(max_workers=1)
    return scenario


@pytest.mark.parametrize('role', ['worker', 'reviewer'])
def test_cancel_active_cli_role_releases_resources_and_completes_once(tmp_path, role):
    scenario = _scenario(tmp_path, role)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'cli-cancel-run')
        _until(lambda: (tmp_path / 'cli-ready').exists())
        active = scenario.broker.process_bindings(active_only=True)
        assert len(active) == 1
        runtime.control(scenario.workflow_id, 'cancel', 'cancel-active-cli')
        completion = _until(lambda: runtime.completion(scenario.workflow_id))
        assert completion['status'] == 'cancelled'
        _stop(runtime)
        _clear(scenario.broker)
        assert observe_process_identity(active[0].pid, observed_at_ns=time.time_ns()).state == 'absent'
        before = sorted(p.name for p in tmp_path.glob('*.call'))
        assert before == (['wa.call'] if role == 'worker' else ['ra.call', 'wa.call'])
        runtime.start()
        runtime.submit(scenario.workflow_id, 'cli-cancel-run')
        assert runtime.completion(scenario.workflow_id) == completion
        _stop(runtime)
        assert len(_completion_events(runtime, scenario.workflow_id)) == 1
        assert sorted(p.name for p in tmp_path.glob('*.call')) == before
    finally:
        (tmp_path / 'release-cli').touch()
        runtime.stop(timeout_seconds=10)


CHILD = '''
import sys
from pathlib import Path
from tests.foundation.test_workflow_cli_interruption import _scenario, _requested
root, role = Path(sys.argv[1]), sys.argv[2]
scenario = _scenario(root, role, crash=True)
_requested(scenario, scenario.workflow_id)
scenario.run()
raise AssertionError('CLI interruption was not reached')
'''


@pytest.mark.skipif(sys.platform != 'linux', reason='Installed Linux process ownership')
@pytest.mark.parametrize('role,mode', [('worker', 'resume'), ('reviewer', 'resume'),
                                     ('worker', 'descendant'), ('reviewer', 'blocked'),
                                     ('worker', 'cancel')])
def test_crashed_cli_role_recovers_only_after_child_exit_without_reexecution(tmp_path, monkeypatch, role, mode):
    if mode == 'descendant':
        (tmp_path / 'spawn-descendant').touch()
    root = Path(__file__).resolve().parents[2]
    environment = dict(os.environ)
    environment['PYTHONPATH'] = os.pathsep.join(dict.fromkeys((str(root / 'src'), str(root), *sys.path)))
    completed = subprocess.run([sys.executable, '-B', '-c', CHILD, str(tmp_path), role],
                               cwd=root, env=environment, capture_output=True, text=True, timeout=30)
    assert completed.returncode == 82, completed.stdout + completed.stderr
    bound = json.loads((tmp_path / 'bound-child.json').read_text())
    scenario = _scenario(tmp_path, role, create=False)
    receipt = scenario.broker.active_leases()[0].receipt
    blocked_runtime = None
    try:
        # The exact CLI is still alive: refuse recovery and preserve its fence.
        assert observe_process_identity(bound['pid'], observed_at_ns=time.time_ns()).state == 'running'
        journal = scenario.controller._journal(scenario.workflow_id)
        operation_id = journal.snapshot()['rounds'][0]['operation_id']
        # Exercise recovery through the production supervisor, which owns H1.
        first = scenario.fabric.run_operation(operation_id=operation_id, run_id='live-child-probe',
                                             max_workers=1, _workflow_id=scenario.workflow_id)
        assert first['supervisor_status'] == 'indeterminate'
        assert scenario.broker.lease_view(receipt.lease_id).status == 'active'
        historical = None
        if mode == 'blocked':
            blocked_runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
            blocked_runtime.start()
            blocked_runtime.submit(scenario.workflow_id, 'interrupted-restart')
            _until(lambda: blocked_runtime.snapshot()['state'] == 'cleanup_required')
            _stop(blocked_runtime, clean=False)
            historical = journal.snapshot()
            with pytest.raises(WorkflowRuntimeCleanupRequired):
                blocked_runtime.recover_cleanup(scenario.workflow_id)
            assert scenario.broker.lease_view(receipt.lease_id).status == 'active'
        if mode == 'cancel':
            scenario.control('cancel')
        (tmp_path / 'release-cli').touch()
        _until(lambda: observe_process_identity(bound['pid'], observed_at_ns=time.time_ns()).state == 'absent')
        if mode == 'descendant':
            again = scenario.fabric.run_operation(operation_id=operation_id, run_id='descendant-probe',
                                                 max_workers=1, _workflow_id=scenario.workflow_id)
            assert again['supervisor_status'] == 'indeterminate'
            assert scenario.broker.lease_view(receipt.lease_id).status == 'active'
            # The generic startup reconciliation must also retain this group.
            assert not scenario.broker.recover_missing_local_processes(now_ns=time.time_ns())
            (tmp_path / 'release-descendant').touch()
            from agent_rocko.global_resource_broker import _process_group_absent
            _until(lambda: _process_group_absent(bound['pid']))
        before = sorted(p.name for p in tmp_path.glob('*.call'))
        if blocked_runtime is not None:
            from dataclasses import replace
            from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
            import hashlib
            authority = scenario.fabric._operation_authority(operation_id)
            key = 'recursive-supervisor-' + hashlib.sha256(authority.stream_id.encode()).hexdigest()
            with authority.event_store.acquire_execution_lease(key):
                with pytest.raises(HarnessExecutionLeaseUnavailable):
                    blocked_runtime.recover_cleanup(scenario.workflow_id)
            real_view = scenario.broker.lease_view
            with monkeypatch.context() as patch:
                def wrong_fence(key):
                    view = real_view(key)
                    return replace(view, receipt=replace(view.receipt, fencing_token=view.receipt.fencing_token+1)) if key == receipt.lease_id else view
                patch.setattr(scenario.broker, 'lease_view', wrong_fence)
                with pytest.raises(ValueError, match='receipt mismatch'):
                    blocked_runtime.recover_cleanup(scenario.workflow_id)
            assert real_view(receipt.lease_id).status == 'active'
            assert journal.snapshot() == historical
            assert blocked_runtime.recover_cleanup(scenario.workflow_id)['recovered']
            from .test_workflow_cleanup_recovery import proofs
            proof, = proofs(blocked_runtime, scenario.workflow_id)
            assert proof.payload['resources_released'] is True
            assert proof.payload['recovered_lease_ids'] == [receipt.lease_id]
            assert proof.payload['work_executed'] is False
        result = scenario.run()
        expected = 'cancelled' if mode == 'cancel' else 'blocked'
        result = _until(lambda: (lambda seen: seen if seen['status'] == expected else None)(
            scenario.controller.read(scenario.workflow_id)))
        assert result['status'] == expected, result
        if historical is not None:
            assert journal.snapshot() == historical
        elif mode != 'cancel':
            assert result['reason'] == 'ar_restarted', result  # 319a: a restart's stop says so
        _clear(scenario.broker)
        assert sorted(p.name for p in tmp_path.glob('*.call')) == before
        runtime = blocked_runtime or BoundedWorkflowRuntime(scenario.controller, max_active=1)
        try:
            runtime.start()
            completion = _until(lambda: runtime.completion(scenario.workflow_id))
            assert completion['status'] == expected
            _stop(runtime)
            runtime.start()
            runtime.submit(scenario.workflow_id, 'restart-with-unknown-result')
            assert runtime.completion(scenario.workflow_id) == completion
            _stop(runtime)
            assert len(_completion_events(runtime, scenario.workflow_id)) == 1
            assert sorted(p.name for p in tmp_path.glob('*.call')) == before
            _clear(scenario.broker)
        finally:
            runtime.stop(timeout_seconds=10)
    finally:
        (tmp_path / 'release-cli').touch()
        (tmp_path / 'release-descendant').touch()
        if blocked_runtime is not None:
            blocked_runtime.stop(timeout_seconds=10)
