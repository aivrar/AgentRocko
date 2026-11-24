"""Background setup must use the live download lease, including cleanup time."""
import pytest

from agent_rocko.component_pack_acquisition import ComponentPackResourceRequestFactory
from agent_rocko.component_packs import QualifiedComponentPackManager
from agent_rocko.component_setup_jobs import ComponentSetupJobs
from agent_rocko.resource_contracts import ResourceVector
from .test_component_setup_jobs import Manager, finish, submit


@pytest.mark.parametrize('lease_seconds,expected', [(600, 595), (1800, 1795), (3600, 1800)])
def test_background_download_fits_real_resource_lease(tmp_path, lease_seconds, expected):
    class LeasedManager(Manager):
        def setup_download_timeout_seconds(self):
            return QualifiedComponentPackManager.setup_download_timeout_seconds(self)

        def acquire(self, bundle, **kwargs):
            request = self.acquisition_request_factory(
                bundle['review_sha256'], kwargs['operation_id'], 4096, kwargs['timeout_seconds'])
            assert request.lease_duration_ns == lease_seconds * 10**9
            assert kwargs['timeout_seconds'] == expected
            return super().acquire(bundle, **kwargs)

    manager = LeasedManager()
    manager.acquisition_request_factory = ComponentPackResourceRequestFactory(
        owner_instance_id='setup-lease-test', lease_duration_ns=lease_seconds * 10**9,
        requested=ResourceVector(100, 64 * 1024**2, 0, 0, 0, {}, 1024, 0, {}))
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    try:
        result = finish(jobs, submit(jobs, manager)['job_id'])
        assert result['state'] == 'completed', result
        assert len(manager.calls) == 2
    finally:
        jobs.stop()
