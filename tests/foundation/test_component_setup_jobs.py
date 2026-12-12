"""Background setup preserves exact authority and survives a chat deadline."""
import copy
import threading

import pytest

from agent_rocko.component_setup_jobs import ComponentSetupJobs
from agent_rocko.component_transaction import ComponentPlanRejectedError
from agent_rocko.job_document_store import JobDocumentConflict


class Manager:
    def __init__(self, *, hold=False, fail_install=False):
        self.started, self.release = threading.Event(), threading.Event()
        self.hold, self.fail_install, self.changed = hold, fail_install, False
        self.calls = []
        self.acquirer = None
        self.python_assembler = None
        self.install_phase = "unknown"
        self.bundle = {'execution_ready': True, 'acquisition_ready': True,
            'blockers': [], 'acquisition_blockers': [], 'review_sha256': 'a' * 64,
            'required_license_acceptances': {'license': 'b' * 64},
            'component_plan': {'selected_components': ['inference.fixture'], 'plan_digest': 'sha256:' + 'c' * 64}}

    def installation_status(self, operation_id, plan_digest):
        return {"phase": self.install_phase, "transaction_id": None if self.install_phase == "unknown" else "owned-transaction"}

    def _current_review(self, bundle):
        if self.changed or bundle != self.bundle:
            raise ComponentPlanRejectedError('review is stale')
        return copy.deepcopy(self.bundle)

    def setup_download_timeout_seconds(self):
        return 1795.0

    def acquire(self, bundle, **kwargs):
        self.calls.append(('download', kwargs['operation_id']))
        assert kwargs['accepted_license_sha256'] == self.bundle['required_license_acceptances']
        self.started.set()
        if self.hold:
            while not self.release.wait(.01):
                if kwargs['cancellation_requested']():
                    raise RuntimeError('owned download cancelled and cleaned')
        return {'status': 'verified'}

    def install(self, bundle, **kwargs):
        self.calls.append(('install', kwargs['operation_id']))
        assert not kwargs['cancellation_requested']()
        if self.fail_install:
            raise ComponentPlanRejectedError('state changed before installation')
        self.changed = True
        self.install_phase = "completed"
        return {'status': 'committed', 'verified': True}


def submit(jobs, manager, **overrides):
    return jobs.submit(manager.bundle, accepted_license_sha256=manager.bundle['required_license_acceptances'],
        confirmed=True, idempotency_key='one', owner_id='capsule/owner', **overrides)


def finish(jobs, job_id):
    with jobs._lock:
        active = jobs._active.get(job_id)
    if active:
        active[1].join(3)
        assert not active[1].is_alive()
    return jobs.status(job_id)


def test_background_request_outlives_submitter_and_exact_completion_replays(tmp_path):
    manager = Manager(hold=True)
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    chat_cancel = threading.Event()
    try:
        admitted = submit(jobs, manager, cancelled=chat_cancel.is_set)
        assert manager.started.wait(2)
        chat_cancel.set()  # An expired chat turn does not revoke an admitted job.
        assert jobs.status(admitted['job_id'])['active']
        manager.release.set()
        completed = finish(jobs, admitted['job_id'])
        assert completed['state'] == 'completed' and completed['model_loaded'] is False
        assert len(manager.calls) == 2
        assert submit(jobs, manager)['receipt_sha256'] == completed['receipt_sha256']
        assert len(manager.calls) == 2  # No fresh-state check or second install on replay.
        altered = copy.deepcopy(manager.bundle)
        altered['review_sha256'] = 'd' * 64
        with pytest.raises(JobDocumentConflict):
            jobs.submit(altered, accepted_license_sha256=manager.bundle['required_license_acceptances'],
                confirmed=True, idempotency_key='one', owner_id='capsule/owner')
        row, doc = jobs._document(admitted['job_id'])
        assert doc['installation_receipt']['verified']
    finally:
        manager.release.set()
        jobs.stop()


@pytest.mark.parametrize('kind', ['stale', 'license', 'blocked', 'cancelled', 'unconfirmed'])
def test_refused_setup_creates_no_job_or_effect(tmp_path, kind):
    manager = Manager()
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    options = dict(accepted_license_sha256=manager.bundle['required_license_acceptances'],
        confirmed=True, idempotency_key='bad', owner_id='capsule/owner')
    if kind == 'stale':
        manager.changed = True
    elif kind == 'license':
        options['accepted_license_sha256'] = {}
    elif kind == 'blocked':
        manager.bundle['execution_ready'] = False
    elif kind == 'cancelled':
        options['cancelled'] = lambda: True
    else:
        options['confirmed'] = False
    try:
        with pytest.raises(ComponentPlanRejectedError):
            jobs.submit(manager.bundle, **options)
        assert jobs.list()['jobs'] == [] and manager.calls == []
    finally:
        jobs.stop()


@pytest.mark.parametrize('via_shutdown', [False, True])
def test_cancel_and_shutdown_stop_only_owned_job_before_install(tmp_path, via_shutdown):
    manager = Manager(hold=True)
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    admitted = submit(jobs, manager)
    assert manager.started.wait(2)
    with pytest.raises(PermissionError):
        jobs.cancel(admitted['job_id'], owner_id='capsule/other')
    from agent_rocko.component_application_services import _application_error
    from agent_rocko.component_setup_jobs import ComponentSetupBusy
    with pytest.raises(ComponentSetupBusy, match='busy') as refused:
        jobs.submit(manager.bundle, accepted_license_sha256=manager.bundle['required_license_acceptances'],
            confirmed=True, idempotency_key='two', owner_id='capsule/owner')
    assert _application_error(refused.value).code == 'components.busy'
    assert _application_error(refused.value).status == 409
    if via_shutdown:
        assert jobs.stop()['active_setups'] == 0
    else:
        jobs.cancel(admitted['job_id'], owner_id='capsule/owner')
    state = finish(jobs, admitted['job_id'])
    assert state['state'] == 'cancelled' and state['inspection_required']
    assert state['cancel_requested'] is True
    assert not state['cleanup']['required']
    assert [call[0] for call in manager.calls] == ['download']
    jobs.stop()


def test_failed_install_stays_failed_and_record_removal_never_removes_packages(tmp_path):
    manager = Manager(fail_install=True)
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    try:
        admitted = submit(jobs, manager)
        failed = finish(jobs, admitted['job_id'])
        assert failed['state'] == 'failed' and failed['receipt_sha256'] is None
        assert submit(jobs, manager)['state'] == 'failed'
        assert len(manager.calls) == 2
        with pytest.raises(JobDocumentConflict):
            jobs.remove(admitted['job_id'], owner_id='user', revision=failed['revision'] - 1)
        assert jobs.remove(admitted['job_id'], owner_id='user', revision=failed['revision'])['installed_packages_preserved']
        assert jobs.list()['jobs'] == []
    finally:
        jobs.stop()


def test_restart_marks_uncertain_setup_for_inspection_without_replaying(tmp_path):
    manager = Manager()
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    admitted = submit(jobs, manager)
    finish(jobs, admitted['job_id'])
    import os
    jobs._update(admitted['job_id'], state='installing')  # Lost terminal acknowledgement.
    with pytest.raises(RuntimeError, match='exact installer cleanup'):
        jobs.stop()
    os.close(jobs._owner_fd)
    jobs._owner_fd = None
    restored = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    try:
        assert restored.status(admitted['job_id'])['state'] == 'interrupted'
        assert restored.status(admitted['job_id'])['inspection_required']
        assert len(manager.calls) == 2
    finally:
        restored.stop()


def test_thread_start_failure_releases_controller_slot(tmp_path, monkeypatch):
    manager = Manager()
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    def fail_start(_thread):
        raise RuntimeError('thread start failed')
    monkeypatch.setattr(threading.Thread, 'start', fail_start)
    try:
        with pytest.raises(RuntimeError, match='thread start'):
            submit(jobs, manager)
        assert not jobs._active and not manager.calls
        assert jobs.list()['jobs'][0]['state'] == 'failed'
        assert jobs.stop()['active_setups'] == 0
    finally:
        jobs.stop()


def test_old_failed_setup_points_to_later_manual_retry_without_rewriting_history(tmp_path):
    manager = Manager(fail_install=True)
    jobs = ComponentSetupJobs(tmp_path / 'jobs', pack_manager=manager)
    try:
        old = finish(jobs, submit(jobs, manager)['job_id'])
        assert old['state'] == 'failed'
        manager.fail_install = False
        retry = jobs.submit(manager.bundle,
            accepted_license_sha256=manager.bundle['required_license_acceptances'],
            confirmed=True, idempotency_key='manual-retry', owner_id='user')
        completed = finish(jobs, retry['job_id'])
        assert completed['state'] == 'completed'
        # A later unrelated package must not be described as a retry of this one.
        manager.changed = False
        manager.bundle['component_plan']['selected_components'] = ['inference.unrelated']
        other = jobs.submit(manager.bundle,
            accepted_license_sha256=manager.bundle['required_license_acceptances'],
            confirmed=True, idempotency_key='other', owner_id='user')
        finish(jobs, other['job_id'])
        # A late status update does not make the old job the newest request.
        jobs._update(old['job_id'], message='Historical failure inspected')
        row, document = jobs._document(old['job_id'])
        calls_before = list(manager.calls)
        observed = jobs.status(old['job_id'])
        assert observed['state'] == 'failed' and observed['receipt_sha256'] is None
        assert observed['later_setups']['count'] == 1
        assert observed['later_setups']['jobs'] == [{
            'job_id': completed['job_id'], 'state': 'completed',
            'created_at_ns': completed['created_at_ns']}]
        assert 'does not change this job' in observed['later_setups']['note']
        assert jobs.status(completed['job_id'])['later_setups']['jobs'] == []
        assert len(jobs.list()['jobs']) == 3
        after, after_document = jobs._document(old['job_id'])
        assert after.revision == row.revision and after_document == document
        assert manager.calls == calls_before
    finally:
        jobs.stop()
