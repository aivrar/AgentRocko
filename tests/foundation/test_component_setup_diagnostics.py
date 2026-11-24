"""Expose bounded setup failure guidance, never raw transport responses."""
import pytest

from agent_rocko.component_pack_acquisition import ComponentPackTransportError
from agent_rocko.component_setup_jobs import ComponentSetupJobs
from .test_component_setup_jobs import Manager, finish, submit


@pytest.mark.parametrize('known', [True, False])
def test_setup_list_explains_transport_failure_without_raw_exception(tmp_path, known):
    class FailingManager(Manager):
        def acquire(self, *args, **kwargs):
            error = ComponentPackTransportError('network') if known else RuntimeError('secret-query-token')
            error.args = ('secret-query-token',)
            raise error

    manager = FailingManager()
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    try:
        result = finish(jobs, submit(jobs, manager)['job_id'])
        assert result['state'] == 'failed'
        assert 'secret-query-token' not in str(result)
        assert ('HTTPS connection failed' in result['message']) is known
        assert jobs.list()['jobs'][0]['message'] == result['message']
        assert manager.calls == []
    finally:
        jobs.stop()


def test_setup_list_skips_unused_cleanup_but_status_and_removal_recheck(tmp_path):
    class UnavailableCleanupManager(Manager):
        cleanup_reads = 0
        unavailable = False

        def installation_status(self, operation_id, plan_digest):
            self.cleanup_reads += 1
            if self.unavailable:
                raise RuntimeError('cleanup storage temporarily unavailable')
            return super().installation_status(operation_id, plan_digest)

    manager = UnavailableCleanupManager()
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    try:
        completed = finish(jobs, submit(jobs, manager)['job_id'])
        expected = jobs.list()
        manager.cleanup_reads = 0
        manager.unavailable = True
        assert jobs.list() == expected
        assert manager.cleanup_reads == 0  # This projection never exposes cleanup.
        status = jobs.status(completed['job_id'])
        assert manager.cleanup_reads == 1 and status['cleanup']['required']
        with pytest.raises(RuntimeError, match='cleanup'):
            jobs.remove(completed['job_id'], owner_id='user', revision=status['revision'])
        assert manager.cleanup_reads == 2
    finally:
        manager.unavailable = False
        jobs.stop()
