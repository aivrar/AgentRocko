"""Real PID-namespace cleanup, ownership gate and workflow restart qualification."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.process_identity import observe_process_identity
from .test_orchestration_workflow_runtime import _clear, _completion_events, _requested, _stop, _until
from .test_workflow_cli_interruption import _LocalCli, _scenario

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux PID namespaces')


def _namespace_pids(identity):
    result = []
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal():
            continue
        try:
            if str((path / 'ns/pid').readlink()) == identity:
                result.append(int(path.name))
        except (FileNotFoundError, PermissionError):
            pass
    return result


class _ContainedCli(_LocalCli):
    def __init__(self, *args, phase='running', **kwargs):
        super().__init__(*args, **kwargs)
        self.phase = phase

    def _command(self, request, prompt_path):
        command = super()._command(request, prompt_path)
        program = command[3]
        program = program.replace("(root / 'cli-ready').write_text(name)", r'''
    (root / 'namespace.json').write_text(json.dumps({'identity':str(Path('/proc/self/ns/pid').readlink())}))
    detached = "import os,signal,sys,time; from pathlib import Path; signal.signal(signal.SIGTERM,signal.SIG_IGN); Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
    subprocess.Popen([sys.executable,'-c',detached,str(root/'detached-ready')], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 5
    while not (root / 'detached-ready').exists() and time.monotonic() < deadline:
        time.sleep(.01)
    assert (root / 'detached-ready').exists()
    (root / 'cli-ready').write_text(name)
    print(json.dumps({'type':'item.started','item':{'type':'command_execution','id':'ready','command':'fixture-ready'}}),flush=True)
''')
        command[3] = program
        return command

    def execute_with_process_observer(self, request, *, process_observer, **kwargs):
        if self.role != self.interrupted_role:
            return native.CodexCliModelAdapter.execute_with_process_observer(
                self, request, process_observer=process_observer, **kwargs)
        if self.phase == 'before_spawn':
            os._exit(82)
        original = process_observer.process_started
        def started(**event):
            (self.root / 'bound-child.json').write_text(json.dumps(event))
            if self.phase == 'before_binding':
                os._exit(82)
            original(**event)
            if self.phase == 'after_binding':
                os._exit(82)
            if self.phase == 'running':
                def crash_when_running():
                    _until(lambda: (self.root / 'detached-ready').exists())
                    os._exit(82)
                threading.Thread(target=crash_when_running, name='fixture-owner-exit', daemon=True).start()
        process_observer.process_started = started
        return native.CodexCliModelAdapter.execute_with_process_observer(
            self, request, process_observer=process_observer, **kwargs)


CHILD = '''
import sys
from pathlib import Path
from tests.foundation.test_native_cli_containment import _ContainedCli, _scenario, _requested
root, role, phase = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
s = _scenario(root, role)
for kind in ('worker','reviewer'):
    s.resolver.executors['model-route:'+kind] = _ContainedCli(s,root,kind,role,phase=phase)
_requested(s,s.workflow_id)
s.run()
raise AssertionError('crash boundary was not reached')
'''


@pytest.mark.parametrize('role,phase', [('worker','before_spawn'), ('worker','before_binding'),
                                     ('reviewer','after_binding'), ('worker','running'), ('reviewer','running')])
def test_owner_crash_cleans_namespace_and_recovers_without_repeat(tmp_path, role, phase):
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, 'PYTHONPATH':os.pathsep.join(dict.fromkeys((str(root/'src'), str(root), *sys.path)))}
    result = subprocess.run([sys.executable,'-B','-c',CHILD,str(tmp_path),role,phase],
                            env=env,cwd=root,capture_output=True,text=True,timeout=30)
    assert result.returncode == 82, result.stdout + result.stderr
    if phase != 'before_spawn':
        bound = json.loads((tmp_path/'bound-child.json').read_text())
        _until(lambda: observe_process_identity(bound['pid'], observed_at_ns=time.time_ns()).state == 'absent')
        from agent_rocko.global_resource_broker import _process_group_absent
        _until(lambda: _process_group_absent(bound['pid']))
    if phase == 'running':
        identity = json.loads((tmp_path/'namespace.json').read_text())['identity']
        assert identity != str(Path('/proc/self/ns/pid').readlink())
        _until(lambda: not _namespace_pids(identity))
        assert (tmp_path/'detached-ready').exists()
    else:
        assert not (tmp_path/'cli-ready').exists(), 'CLI executed before durable launch acknowledgement'
    calls = sorted(p.name for p in tmp_path.glob('*.call'))
    expected = ['wa.call','ra.call'] if role == 'reviewer' and phase == 'running' else ['wa.call'] if role == 'reviewer' or phase == 'running' else []
    assert calls == sorted(expected)
    scenario = _scenario(tmp_path,role,create=False)
    outcome = scenario.run()
    assert outcome['status'] == 'blocked', outcome
    assert outcome['reason'] == 'ar_restarted', outcome  # 319a: a restart's stop says so
    _clear(scenario.broker)
    runtime = BoundedWorkflowRuntime(scenario.controller,max_active=1)
    try:
        runtime.start()
        completion = _until(lambda: runtime.completion(scenario.workflow_id))
        assert completion['status'] == 'blocked'
        _stop(runtime)
        runtime.start()
        runtime.submit(scenario.workflow_id,'repeat-interrupted-run')
        assert runtime.completion(scenario.workflow_id) == completion
        _stop(runtime)
        assert len(_completion_events(runtime,scenario.workflow_id)) == 1
        assert sorted(p.name for p in tmp_path.glob('*.call')) == calls
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)


def test_containment_preserves_stdin_and_retires_detached_child_on_success(tmp_path):
    program = r'''
import json,subprocess,sys,time
from pathlib import Path
root=Path(sys.argv[1])
payload=sys.stdin.buffer.read()
subprocess.Popen([sys.executable,'-c',"import time;time.sleep(30)"],start_new_session=True,
                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
print(json.dumps({'input':payload.hex(),'namespace':str(Path('/proc/self/ns/pid').readlink())}),flush=True)
'''
    payload = b'\x00\x01exact prompt\xff\n'
    result = native._run_bounded_process([sys.executable,'-c',program,str(tmp_path)],
        stdin_bytes=payload,cwd=tmp_path,environment=dict(os.environ),timeout_seconds=5,
        cancellation=None,contain_process_tree=True)
    assert result.returncode == 0, result.stderr
    document = json.loads(result.stdout)
    assert bytes.fromhex(document['input']) == payload
    _until(lambda: not _namespace_pids(document['namespace']))


def test_failed_ownership_binding_cannot_execute_cli(tmp_path):
    stopped = []
    class Observer:
        def process_started(self, **event):
            raise OSError('durable binding unavailable')
        def process_stopped(self, **event):
            # Registration may commit before its callback fails, so the exact child's stop is still reported.
            stopped.append(event)
    with pytest.raises(OSError,match='durable binding'):
        native._run_bounded_process([sys.executable,'-c',"from pathlib import Path; Path('effect').touch()"],
            stdin_bytes=b'',cwd=tmp_path,environment=dict(os.environ),timeout_seconds=5,
            cancellation=None,process_observer=Observer(),contain_process_tree=True)
    assert not (tmp_path/'effect').exists()
    assert [event['reason'] for event in stopped] == ['native_cli_identity_failed']


def test_gate_refuses_eof_and_invalid_acknowledgement(tmp_path):
    gate = Path(native.__file__).with_name('native_cli_launch.py')
    for payload in (b'',b'\x00'):
        result = subprocess.run([sys.executable,'-I','-B',str(gate),sys.executable,'-c',
                                 "from pathlib import Path; Path('effect').touch()"],
                                input=payload,cwd=tmp_path,capture_output=True,timeout=5)
        assert result.returncode == 125
        assert not (tmp_path/'effect').exists()


@pytest.mark.parametrize('cancel', [False,True])
def test_namespace_timeout_and_cancellation_stop_detached_tools(tmp_path,cancel):
    program = r'''
import json,subprocess,sys,time
from pathlib import Path
subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)'],
                 start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
print(json.dumps({'namespace':str(Path('/proc/self/ns/pid').readlink())}),flush=True)
time.sleep(30)
'''
    signal = threading.Event()
    seen = []
    def progress(line):
        seen.append(json.loads(line)['namespace'])
        if cancel:
            signal.set()
    started = time.monotonic()
    with pytest.raises(ModelExecutionCancelled if cancel else native.ModelProviderError) as error:
        native._run_bounded_process([sys.executable,'-c',program],stdin_bytes=b'',cwd=tmp_path,
            environment=dict(os.environ),timeout_seconds=2,cancellation=signal,
            on_stdout_line=progress,contain_process_tree=True)
    if not cancel:
        assert error.value.code == 'timeout'
    assert len(seen) == 1
    _until(lambda:not _namespace_pids(seen[0]))
    assert time.monotonic()-started < 6


def test_missing_containment_never_falls_back_to_uncontained_cli(tmp_path,monkeypatch):
    monkeypatch.setattr(native.os,'access',lambda *args:False)
    def launch(*args,**kwargs):
        raise AssertionError('uncontained fallback')
    monkeypatch.setattr(native.subprocess,'Popen',launch)
    with pytest.raises(native.ModelProviderError,match='containment is unavailable'):
        native._run_bounded_process([sys.executable,'-c','pass'],stdin_bytes=b'',cwd=tmp_path,
            environment=dict(os.environ),timeout_seconds=2,cancellation=None,contain_process_tree=True)


def test_containment_allows_cli_to_create_its_own_read_only_sandbox(tmp_path):
    result = native._run_bounded_process(
        ['/usr/bin/bwrap','--unshare-user','--unshare-pid','--die-with-parent',
         '--ro-bind','/','/','--proc','/proc','--dev-bind','/dev','/dev','--',
         sys.executable,'-c',
         "from pathlib import Path; import errno; "
         "\ntry: Path('forbidden').touch()"
         "\nexcept OSError as error: assert error.errno == errno.EROFS"
         "\nelse: raise AssertionError('nested filesystem restriction lost')"],
        stdin_bytes=b'',cwd=tmp_path,environment=dict(os.environ),timeout_seconds=5,
        cancellation=None,contain_process_tree=True)
    assert result.returncode == 0, result.stderr
    assert not (tmp_path/'forbidden').exists()
