import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_extension_jobs import ComfyExtensionJobs
from agent_rocko.comfy_extension_worker import execute
from agent_rocko.comfy_extensions import ComfyExtensionError
from agent_rocko.job_document_store import JobDocumentConflict
from .test_comfy_extension_acquisition import archive, Response
from agent_rocko.comfy_extension_acquisition import acquire_source


class Runner:
    def __init__(self, block=False):
        self.calls, self.bindings = [], []
        self.entered, self.block = threading.Event(), block
        self.broker = SimpleNamespace(process_bindings=lambda **_: tuple(self.bindings))

    def run(self, resources, arguments, *, cwd, cancellation, **kwargs):
        self.calls.append(resources)
        self.entered.set()
        if self.block:
            assert cancellation.wait(5)
            return SimpleNamespace(status='cancelled')
        def acquire(*args, **kw):
            return acquire_source(*args, **kw, opener=lambda url, **_: (Response(archive()), url))
        execute(cwd, json.loads((cwd/'request.json').read_text()), acquire=acquire)
        return SimpleNamespace(status='completed')


def service(root, runner=None):
    return ComfyExtensionJobs(root/'jobs', process_runner=runner or Runner(), owner_instance_id='test-runtime')


def submit(jobs, key='one'):
    return jobs.submit('https://github.com/example/nodes', ref='a'*40, idempotency_key=key, owner_id='test')


def wait(jobs, identifier):
    active = jobs._active.get(identifier)
    if active:
        active[1].join(5)
        assert not active[1].is_alive()
    return jobs.status(identifier)


def test_receipt_identity_idempotency_restart_and_separate_discard(tmp_path):
    jobs = service(tmp_path)
    try:
        initial = submit(jobs)
        done = wait(jobs, initial['operation_id'])
        assert done['state'] == 'prepared', done
        result = jobs.result(done['operation_id'])
        assert result['commit'] == 'a'*40 and not result['installed']
        assert not (tmp_path/'custom_nodes').exists()
        assert submit(jobs)['operation_id'] == done['operation_id'] and len(jobs.runner.calls) == 1
        with pytest.raises(JobDocumentConflict):
            jobs.submit('https://github.com/example/different', idempotency_key='one', owner_id='test')
        with pytest.raises(JobDocumentConflict):
            jobs.remove(done['operation_id'], removal_token='stale')
        assert jobs.close()
        jobs = service(tmp_path)
        assert submit(jobs)['state'] == 'prepared' and not jobs.runner.calls
        assert jobs.result(done['operation_id']) == result
        receipt = jobs._folder(done['operation_id'])/'result.json'
        value = json.loads(receipt.read_text())
        value['commit'] = 'b'*40
        receipt.write_text(json.dumps(value))
        with pytest.raises(ComfyExtensionError, match='receipt changed'):
            jobs.result(done['operation_id'])
        current = jobs.status(done['operation_id'])
        assert jobs.remove(current['operation_id'], removal_token=current['removal_token'])['installed_extensions_preserved']
        assert jobs.list()['jobs'] == []
    finally:
        assert jobs.close()


def test_custom_update_target_is_durable_and_part_of_retry_identity(tmp_path):
    jobs = service(tmp_path)
    arguments = dict(ref='a'*40, package_name='Custom-name', expected_nodes=['Example'],
                     idempotency_key='update', owner_id='test')
    try:
        initial = jobs.submit('https://github.com/example/nodes', **arguments)
        done = wait(jobs, initial['operation_id'])
        assert done['state'] == 'prepared' and done['request']['package_name'] == 'Custom-name'
        assert jobs.close()
        jobs = service(tmp_path)
        assert jobs.submit('https://github.com/example/nodes', **arguments)['operation_id'] == initial['operation_id']
        assert not jobs.runner.calls
        with pytest.raises(JobDocumentConflict):
            jobs.submit('https://github.com/example/nodes', **{**arguments, 'package_name': 'Different'})
    finally:
        assert jobs.close()


def test_cancellation_single_worker_ownership_and_orphan_cleanup_exclusion(tmp_path):
    runner = Runner(block=True)
    jobs = service(tmp_path, runner)
    try:
        with pytest.raises(ComfyExtensionError, match='live owner'):
            service(tmp_path)
        initial = submit(jobs)
        assert runner.entered.wait(3)
        with pytest.raises(ComfyExtensionError, match='already active'):
            submit(jobs, 'two')
        jobs.cancel(initial['operation_id'])
        done = wait(jobs, initial['operation_id'])
        assert done['state'] == 'cancelled' and not done['active']
        runner.bindings.append(SimpleNamespace(operation_id=done['operation_id']))
        with pytest.raises(ComfyExtensionError, match='earlier extension worker'):
            submit(jobs, 'after-restart')
        with pytest.raises(ComfyExtensionError, match='Stop the owned'):
            jobs.remove(done['operation_id'], removal_token=done['removal_token'])
        runner.bindings.clear()
        assert jobs.remove(done['operation_id'], removal_token=done['removal_token'])['removed']
    finally:
        assert jobs.close()


def test_recovery_never_relaunches_interrupted_work_and_capacity_is_reclaimable(tmp_path, monkeypatch):
    monkeypatch.setattr('agent_rocko.comfy_extension_jobs.MAX_JOBS', 1)
    jobs = service(tmp_path)
    try:
        done = wait(jobs, submit(jobs)['operation_id'])
        with pytest.raises(ComfyExtensionError, match='storage is full'):
            submit(jobs, 'two')
        jobs._update(done['operation_id'], state='preparing')
        assert jobs.close()
        jobs = service(tmp_path)
        interrupted = submit(jobs)
        assert interrupted['state'] == 'interrupted' and not jobs.runner.calls
        with pytest.raises(ComfyExtensionError, match='has not completed'):
            jobs.result(interrupted['operation_id'])
        jobs.remove(interrupted['operation_id'], removal_token=interrupted['removal_token'])
        assert wait(jobs, submit(jobs, 'two')['operation_id'])['state'] == 'prepared'
    finally:
        assert jobs.close()


def test_scoped_service_and_shutdown_share_preparation_authority(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_extensions import ComfyExtensionInventory
    from agent_rocko.comfy_private_supervisor import ComfySupervisorShutdownParticipant
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from .test_comfy_extensions import _directory

    directory, lifecycle = _directory(tmp_path, ComfyExtensionInventory(tmp_path/'state', tmp_path/'source'))
    jobs = directory.extension_jobs = service(tmp_path)
    try:
        runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'),
            ProductArtifactStore(tmp_path/'artifacts'), PrivateWorkerComfyInstanceProvider(lifecycle))
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, supervisors=directory))
        context = ApplicationServiceContext('prepare', ApplicationPrincipal.internal('tester', ('comfy:manage',)))
        payload = {'action': 'extension_prepare', 'repository': 'https://github.com/example/nodes',
                   'ref': 'a'*40, 'extras': [], 'package_name': 'Custom-package', 'idempotency_key': 'api-check'}
        denied = ApplicationServiceContext('prepare', ApplicationPrincipal.internal('tester', ()))
        assert not registry.invoke('comfy.manage', denied, payload).ok
        result = registry.invoke('comfy.manage', context, payload)
        assert result.ok, result.as_dict()
        done = wait(jobs, result.result['operation_id'])
        assert done['request']['package_name'] == 'Custom-package'
        inspected = registry.invoke('comfy.manage', context, {'action': 'extension_result', 'operation_id': done['operation_id']})
        assert inspected.ok and inspected.result['installed'] is False
        assert not registry.invoke('comfy.manage', context, {**payload, 'shell_command': 'pip install anything'}).ok
        ComfySupervisorShutdownParticipant(directory).stop()
        assert not jobs.list()['available']
    finally:
        assert jobs.close()


@pytest.mark.parametrize("explicit_send_limit", [None, 0])
def test_preparation_with_real_default_budget_and_explicit_network_limit(tmp_path, explicit_send_limit):
    from dataclasses import replace
    import time
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.product_resource_policy import (
        ProductHostCapacity, build_default_product_resource_configuration,
    )

    budget = build_default_product_resource_configuration(
        ProductHostCapacity(8000, 16 * 1024**3, 128)
    ).budget
    if explicit_send_limit is not None:
        budget = replace(budget, total=replace(budget.total,
            network_send_bytes_per_second=explicit_send_limit))
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3', budget)

    class AdmittedRunner(Runner):
        def __init__(self):
            super().__init__()
            self.broker = broker

        def run(self, resources, *args, **kwargs):
            admitted = broker.admit(resources, now_ns=time.time_ns())
            if not admitted.admitted:
                raise RuntimeError(admitted.reason)
            try:
                return super().run(resources, *args, **kwargs)
            finally:
                broker.release(lease_id=admitted.receipt.lease_id,
                    fencing_token=admitted.receipt.fencing_token,
                    owner_instance_id=resources.owner_instance_id,
                    operation_id=resources.operation_id,
                    now_ns=time.time_ns(), reason='fixture_complete')

    runner = AdmittedRunner()
    jobs = service(tmp_path, runner)
    try:
        done = wait(jobs, submit(jobs)['operation_id'])
        if explicit_send_limit is None:
            assert done['state'] == 'prepared', done
            assert len(runner.calls) == 1
        else:
            assert done['state'] == 'failed'
            assert 'available resource budget' in done['message']
            assert 'waiting helps only when active work' in done['message']
            assert not runner.calls
        assert broker.snapshot()['active_count'] == 0
        assert not broker.process_bindings(active_only=True)
    finally:
        assert jobs.close()


def test_preparation_does_not_expose_unexpected_runner_exception(tmp_path):
    class BrokenRunner(Runner):
        def run(self, *args, **kwargs):
            raise RuntimeError('private-token-that-must-not-be-displayed')

    jobs = service(tmp_path, BrokenRunner())
    try:
        done = wait(jobs, submit(jobs)['operation_id'])
        assert done['state'] == 'failed'
        assert 'RuntimeError' in done['message']
        assert 'private-token' not in done['message']
    finally:
        assert jobs.close()


def test_restart_leaves_one_failing_preparation_as_saved(tmp_path, monkeypatch):
    from agent_rocko.comfy_extension_jobs import SCHEMA
    from agent_rocko.job_document_store import DurableJobDocumentStore

    (tmp_path/'jobs').mkdir()
    store = DurableJobDocumentStore(tmp_path/'jobs'/'jobs.sqlite3')
    good, broken = 'extension-' + 'a'*40, 'extension-' + 'b'*40
    for ident in (good, broken):
        store.create(ident, {'operation_id': ident, 'state': 'preparing'}, document_schema=SCHEMA,
                     document_schema_version=1, command_id='create-' + ident)
    update = ComfyExtensionJobs._update

    def failing_update(self, operation_id, **changes):
        if operation_id == broken:
            raise OSError('simulated store write failure')
        return update(self, operation_id, **changes)

    monkeypatch.setattr(ComfyExtensionJobs, '_update', failing_update)
    rows = []
    jobs = ComfyExtensionJobs(tmp_path/'jobs', process_runner=Runner(), owner_instance_id='test-runtime',
                              operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)))
    try:
        assert jobs.store.load(good).document['state'] == 'interrupted'
        assert jobs.store.load(broken).document['state'] == 'preparing'
        assert [row['details']['failure']['code'] for row in rows] == ['comfy_extension.restart_record_skipped']
    finally:
        assert jobs.close()


def test_listing_survives_an_unreadable_preparation_and_it_can_be_discarded(tmp_path):
    import re
    from agent_rocko.comfy_extension_jobs import SCHEMA
    from agent_rocko.job_document_store import DurableJobDocumentStore

    (tmp_path/'jobs').mkdir()
    store = DurableJobDocumentStore(tmp_path/'jobs'/'jobs.sqlite3')
    good, broken, odd = 'extension-' + 'a'*40, 'extension-' + 'b'*40, 'not-an-extension-id'
    for ident, document in ((good, {'operation_id': good, 'state': 'failed', 'updated_at_ns': 1, 'request': {'repository': 'r'}}),
                            (broken, {'operation_id': 'extension-' + 'c'*40, 'state': 'failed'}),
                            (odd, {'operation_id': odd, 'state': 'failed'})):
        store.create(ident, document, document_schema=SCHEMA, document_schema_version=1, command_id='create-' + ident)
    rows = []
    jobs = ComfyExtensionJobs(tmp_path/'jobs', process_runner=Runner(), owner_instance_id='test-runtime',
                              operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)))
    try:
        listed = {job['operation_id']: job for job in jobs.list()['jobs']}
        assert set(listed) == {good, broken}  # The row under an invalid identity is left out and noted.
        entry = listed[broken]
        # The shape comfy-client.js accepts for a listed preparation.
        assert re.fullmatch(r'extension-[a-f0-9]{40}', entry['operation_id'])
        assert entry['state'] in {'queued', 'preparing', 'prepared', 'failed', 'cancelled', 'interrupted', 'removing'}
        assert entry['active'] is False and re.fullmatch(r'[a-f0-9]{64}', entry['removal_token'])
        assert entry['unreadable'] is True and entry['in_use'] is False
        codes = [row['details']['failure']['code'] for row in rows]
        assert 'comfy_extension.saved_preparation_unreadable' in codes
        assert 'comfy_extension.saved_preparation_not_listed' in codes

        with pytest.raises(JobDocumentConflict):
            jobs.remove(broken, removal_token='0'*64)
        jobs.runner.bindings.append(SimpleNamespace(operation_id=broken))
        with pytest.raises(ComfyExtensionError, match='Stop the owned'):
            jobs.remove(broken, removal_token=entry['removal_token'])
        jobs.runner.bindings.clear()
        assert jobs.remove(broken, removal_token=entry['removal_token']) == {
            'operation_id': broken, 'removed': True, 'installed_extensions_preserved': True}
        assert set(job['operation_id'] for job in jobs.list()['jobs']) == {good}
    finally:
        assert jobs.close()


def test_a_passing_record_read_error_keeps_a_prepared_source(tmp_path, monkeypatch):
    jobs = service(tmp_path)
    try:
        done = wait(jobs, submit(jobs)['operation_id'])
        ident = done['operation_id']
        assert done['state'] == 'prepared'
        real_document = jobs._document

        def locked_reload(operation_id, row=None):
            if row is None:
                raise OSError('database is locked')
            return real_document(operation_id, row)
        monkeypatch.setattr(jobs, '_document', locked_reload)
        # Status and a second read of the record both fail; the row already read still shows the
        # real preparation, so its prepared source is never discarded as an unreadable one.
        listed = {job['operation_id']: job for job in jobs.list()['jobs']}[ident]
        assert 'unreadable' not in listed and listed['state'] == 'prepared'
        with pytest.raises(JobDocumentConflict):
            jobs.remove(ident, removal_token=jobs._unreadable_token(jobs.store.load(ident)))
        monkeypatch.setattr(jobs, '_document', real_document)
        assert jobs.result(ident)['commit'] == 'a'*40
    finally:
        assert jobs.close()


def test_restart_and_listing_survive_a_preparation_record_that_fails_its_integrity_check(tmp_path, monkeypatch):
    import sqlite3

    from agent_rocko import log_failure_note
    from agent_rocko.comfy_extension_jobs import SCHEMA
    from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentIntegrityError

    monkeypatch.setattr(log_failure_note, '_places', {})
    monkeypatch.setattr(log_failure_note, '_codes', {})
    (tmp_path/'jobs').mkdir()
    store = DurableJobDocumentStore(tmp_path/'jobs'/'jobs.sqlite3')
    first, damaged, last = ('extension-' + letter*40 for letter in 'abc')
    for ident in (first, damaged, last):
        store.create(ident, {'operation_id': ident, 'state': 'preparing', 'updated_at_ns': 1, 'message': 'm',
                             'request': {'repository': 'r'}},
                     document_schema=SCHEMA, document_schema_version=1, command_id='create-' + ident)
    with sqlite3.connect(tmp_path/'jobs'/'jobs.sqlite3') as connection:
        connection.execute('UPDATE job_documents SET current_sha256=? WHERE document_id=?', ('0'*64, damaged))
    connection.close()
    (tmp_path/'jobs'/damaged).mkdir()
    rows = []
    jobs = ComfyExtensionJobs(tmp_path/'jobs', process_runner=Runner(), owner_instance_id='test-runtime',
                              operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)))
    try:
        assert jobs.store.load(first).document['state'] == 'interrupted'
        assert jobs.store.load(last).document['state'] == 'interrupted'
        assert [row['details']['failure']['code'] for row in rows] == ['job_document.saved_record_damaged']
        assert rows[0]['details']['collection'] == SCHEMA

        listed = {job['operation_id']: job for job in jobs.list()['jobs']}
        assert set(listed) == {first, damaged, last}
        entry = listed[damaged]
        assert entry['damaged'] is True and entry['unreadable'] is True and entry['state'] == 'failed'
        assert entry['active'] is False and entry['in_use'] is False and len(entry['removal_token']) == 64
        assert listed[first]['state'] == 'interrupted'

        assert 'Discard it' in entry['message']
        with pytest.raises(JobDocumentIntegrityError):
            jobs.store.load(damaged)

        # Below the limit new work is admitted beside a damaged record.
        assert wait(jobs, submit(jobs, 'beside-damaged')['operation_id'])['state'] == 'prepared'
        # At the limit the damaged record holds its slot, and the refusal says it can be discarded.
        import agent_rocko.comfy_extension_jobs as comfy_module
        with monkeypatch.context() as patch:
            patch.setattr(comfy_module, 'MAX_JOBS', 4)
            with pytest.raises(ComfyExtensionError, match='storage is full.*damaged and can be discarded'):
                submit(jobs, 'at-limit')
            assert len(jobs.list()['jobs']) == 4

        # Removal fails at the folder: nothing is discarded, the entry stays listed for a retry.
        def refuse(*_args, **_kwargs):
            raise OSError('folder is busy')
        with monkeypatch.context() as patch:
            patch.setattr(comfy_module.shutil, 'rmtree', refuse)
            with pytest.raises(OSError):
                jobs.remove(damaged, removal_token=entry['removal_token'])
        assert (tmp_path/'jobs'/damaged).is_dir() and not (tmp_path/'jobs'/'damaged').exists()
        assert {job['operation_id']: job for job in jobs.list()['jobs']}[damaged]['damaged'] is True
        # The folder goes but the discard fails: still listed; the retry below finds the folder gone.
        with monkeypatch.context() as patch:
            patch.setattr(jobs.store, 'discard_damaged', refuse)
            with pytest.raises(OSError):
                jobs.remove(damaged, removal_token=entry['removal_token'])
        assert not (tmp_path/'jobs'/damaged).exists()
        assert {job['operation_id']: job for job in jobs.list()['jobs']}[damaged]['damaged'] is True

        with pytest.raises(JobDocumentConflict):
            jobs.remove(damaged, removal_token='0'*64)
        jobs.runner.bindings.append(SimpleNamespace(operation_id=damaged))
        with pytest.raises(ComfyExtensionError, match='Stop the owned'):
            jobs.remove(damaged, removal_token=entry['removal_token'])
        jobs.runner.bindings.clear()
        assert jobs.remove(damaged, removal_token=entry['removal_token']) == {
            'operation_id': damaged, 'removed': True, 'installed_extensions_preserved': True}
        assert not (tmp_path/'jobs'/damaged).exists()
        assert len(list((tmp_path/'jobs'/'damaged').iterdir())) == 1
        with pytest.raises(KeyError):
            jobs.store.load(damaged)
        assert damaged not in [job['operation_id'] for job in jobs.list()['jobs']]
        assert jobs.store.load(first).document['state'] == 'interrupted'
        with pytest.raises(KeyError):
            jobs.remove(damaged, removal_token=entry['removal_token'])
    finally:
        assert jobs.close()
