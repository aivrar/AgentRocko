"""A terminal setup controller cannot erase unresolved installer ownership."""
from types import SimpleNamespace

import pytest

from agent_rocko.component_setup_jobs import ComponentSetupJobs
from tests.foundation.test_component_setup_jobs import Manager, submit, finish


@pytest.mark.parametrize('pending', ['transaction', 'download', 'assembly', 'unavailable'])
def test_finished_thread_keeps_cleanup_evidence(tmp_path, pending):
    manager=Manager(fail_install=True)
    jobs=ComponentSetupJobs(tmp_path/'jobs', pack_manager=manager)
    try:
        job=submit(jobs,manager)
        status=finish(jobs,job['job_id'])
        assert not status['active']
        if pending=='transaction':
            manager.install_phase='committing'
        elif pending=='download':
            manager.acquirer=SimpleNamespace(broker=SimpleNamespace(active_leases=lambda: [
                SimpleNamespace(receipt=SimpleNamespace(request=SimpleNamespace(operation_id=status['download_operation_id']))) ]))
        elif pending=='assembly':
            manager.install_phase='rolled_back'
            def still_running(*_): raise RuntimeError('owned child remains')
            manager.python_assembler=SimpleNamespace(assert_stopped=still_running)
        else:
            def unavailable(*_): raise OSError('cannot read journal')
            manager.installation_status=unavailable
        assert jobs.status(job['job_id'])['cleanup']['required']
        with pytest.raises(RuntimeError,match='cleanup'):
            jobs.remove(job['job_id'],owner_id='user',revision=status['revision'])
        with pytest.raises(RuntimeError,match='cleanup'):
            jobs.submit(manager.bundle, accepted_license_sha256=manager.bundle['required_license_acceptances'],
                confirmed=True, owner_id='capsule/owner', idempotency_key='next')
        with pytest.raises(RuntimeError,match='cleanup'):
            jobs.stop()
        assert jobs._owner_fd is not None
        with pytest.raises(RuntimeError,match='live owner'):
            ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
        assert len(jobs.list()['jobs'])==1
    finally:
        manager.acquirer=None
        manager.python_assembler=None
        manager.installation_status=lambda *_: {'phase':'rolled_back','transaction_id':'owned-transaction'}
        jobs.stop()
    restored=ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
    restored.stop()


def test_persisted_cancel_survives_interrupted_controller(tmp_path):
    manager=Manager()
    jobs=ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
    job=submit(jobs,manager);finish(jobs,job['job_id'])
    jobs.stop()
    jobs._update(job['job_id'],state='installing',cancel_requested=True)
    restored=ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
    try:
        status=restored.status(job['job_id'])
        assert status['state']=='interrupted' and status['cancel_requested']
        assert len(manager.calls)==2
    finally:
        restored.stop()


def test_delayed_attachment_cannot_extend_deadline_on_clock_rollback(tmp_path, monkeypatch):
    import agent_rocko.component_setup_jobs as module
    threads=[]
    class DelayedThread:
        def __init__(self, *, target, args, **_):
            self.target,self.args=target,args
            threads.append(self)
        def start(self): pass
        def join(self, *_): pass
        def is_alive(self): return False
    clock=[100.0]
    wall=[module.time.time_ns()]
    monkeypatch.setattr(module.threading,'Thread',DelayedThread)
    monkeypatch.setattr(module,'time',SimpleNamespace(monotonic=lambda:clock[0],time_ns=lambda:wall[0]))
    manager=Manager();jobs=ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
    admitted=submit(jobs,manager)
    clock[0]+=3601
    wall[0]-=7200*10**9
    threads[0].target(*threads[0].args)
    assert not manager.calls
    assert jobs.status(admitted['job_id'])['state']=='failed'
    jobs.stop()


@pytest.mark.parametrize('stage', ['queued', 'downloading', 'installing'])
def test_restart_preserves_pre_install_proof_without_replaying(tmp_path, stage):
    manager=Manager()
    jobs=ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
    job=submit(jobs,manager);finish(jobs,job['job_id'])
    # Reconstruct a crash at the durable stage boundary, with no install journal.
    jobs.stop()
    jobs._update(job['job_id'],state=stage)
    manager.install_phase='unknown'
    calls=tuple(manager.calls)
    restored=ComponentSetupJobs(tmp_path/'jobs',pack_manager=manager)
    try:
        status=restored.status(job['job_id'])
        assert status['state']=='interrupted'
        assert tuple(manager.calls)==calls
        assert status['cleanup']['required'] is (stage=='installing')
        if stage=='installing':
            with pytest.raises(RuntimeError,match='cleanup'):
                restored.remove(job['job_id'],owner_id='user',revision=status['revision'])
        else:
            assert restored.remove(job['job_id'],owner_id='user',revision=status['revision'])['installed_packages_preserved']
            manager.changed=False
            next_job=restored.submit(manager.bundle,
                accepted_license_sha256=manager.bundle['required_license_acceptances'],
                confirmed=True,owner_id='capsule/owner',idempotency_key='fresh-after-crash')
            assert finish(restored,next_job['job_id'])['state']=='completed'
    finally:
        manager.install_phase='rolled_back'
        restored.stop()
