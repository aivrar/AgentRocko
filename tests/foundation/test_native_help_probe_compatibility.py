"""Only complete informational --help may use the legacy exit-one convention."""
import hashlib
from pathlib import Path
import threading
import time
import pytest
from types import SimpleNamespace
from agent_rocko.native_release_preparation import NativeReleasePreparer
from .test_native_release_preparation import fixture


@pytest.mark.parametrize('complete',[True,False])
def test_legacy_help_exit_one_still_requires_all_launch_controls(tmp_path,complete):
    service,release,_=fixture(tmp_path);original=service.runner.run
    def run(phase,argv,**kwargs):
        result=original(phase,argv,**kwargs)
        if phase=='help-probe':
            result.status='failed';result.returncode=1
            if not complete:
                data=b'usage only, required controls missing'
                Path(result.log_path).write_bytes(data);result.log_sha256=hashlib.sha256(data).hexdigest()
        return result
    service.runner.run=run;review=service.review(release,architecture='x86_64')
    if not complete:
        with pytest.raises(ValueError,match='required launch controls'):
            service.prepare(review,tmp_path/'work',architecture='x86_64',max_build_jobs=1,cancellation=threading.Event())
        assert not(tmp_path/'work/prepared-runtime.tar.gz').exists()
    else:
        result=service.prepare(review,tmp_path/'work',architecture='x86_64',max_build_jobs=1,cancellation=threading.Event())
        assert result['lock']['probe']['arguments']==['--version']
        assert 'help-informational-exit-code:1'in result['lock']['qualification']['evidence']


@pytest.mark.parametrize('phase,argv,status,code,enabled',[
    ('help-probe',['server','--help'],'failed',1,False),
    ('help-probe',['server','--help'],'failed',2,True),
    ('help-probe',['server','--help'],'timed_out',1,True),
    ('help-probe',['server','--help'],'cancelled',1,True),
    ('help-probe',['server','--bad','--help'],'failed',1,True),
    ('version-probe',['server','--version'],'failed',1,True),
    ('build',['server','--help'],'failed',1,True),
])
def test_help_compatibility_does_not_accept_other_failure_results(tmp_path,phase,argv,status,code,enabled):
    service,_,_=fixture(tmp_path);original=service.runner.run
    def run(request,arguments,**kwargs):
        result=original(request,arguments,**kwargs);result.status=status;result.returncode=code;return result
    service.runner.run=run
    with pytest.raises(RuntimeError,match='failed'):
        service._command(argv,tmp_path,phase=phase,deadline=time.monotonic()+5,cancelled=lambda:False,
            cancellation=threading.Event(),accept_help_exit_one=enabled)


@pytest.mark.parametrize('phase,remaining,expected', [
    ('build', 10800, 10800), ('build', 7200, 7200),
    ('build', 20000, 10800), ('configure', 10800, 1800),
    ('version-probe', 10800, 1800), ('help-probe', 10800, 1800),
])
def test_command_budget_honors_the_validated_outer_deadline_and_phase_cap(
        tmp_path, monkeypatch, phase, remaining, expected):
    from agent_rocko import native_release_preparation as module
    monkeypatch.setattr(module.time, 'monotonic', lambda: 100)
    observed = []
    def run(request, argv, **kwargs):
        observed.append((request, kwargs['timeout_seconds']))
        return SimpleNamespace(status='completed', returncode=0)
    service = NativeReleasePreparer(runner=SimpleNamespace(run=run),
        request_factory=lambda name, seconds: (name, seconds))
    service._command(['owned-command'], tmp_path, phase=phase, deadline=100 + remaining,
        cancelled=lambda: False, cancellation=threading.Event())
    assert observed == [((phase, expected), expected)]
