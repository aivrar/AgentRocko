"""Durable job and artifact behavior with a controlled native-worker boundary."""
import hashlib
from io import BytesIO
import sys
import threading
from types import SimpleNamespace

from PIL import Image
import pytest

from agent_rocko.hosted_media_runtime import HostedMediaRuntime
from agent_rocko.hosted_media_worker import write_record
from agent_rocko.job_document_store import JobDocumentConflict
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.provider_credentials import ProviderCredentialAuthority
from .test_hosted_media_protocol import request


class Runner:
    def __init__(self, *, block=False):
        self.calls = []
        self.entered = threading.Event()
        self.block = block
        self.bindings = []
        self.broker = SimpleNamespace(process_bindings=lambda **_: tuple(self.bindings))

    def run(self, resource, arguments, *, cwd, cancellation, **kwargs):
        self.calls.append((resource, arguments))
        self.entered.set()
        if self.block:
            assert cancellation.wait(5), 'test failed to cancel its worker'
            return SimpleNamespace(status='cancelled')
        image = BytesIO()
        Image.new('RGB', (2, 2), color='blue').save(image, format='PNG')
        content = image.getvalue()
        path = cwd/'output-0'
        path.write_bytes(content)
        write_record(cwd, 'result.json', {'schema_version':1,'operation_id':resource.operation_id,
            'remote_request_id':None,'outputs':[{'file':'output-0','size_bytes':len(content),
                'media_type':'image/png','sha256':hashlib.sha256(content).hexdigest()}]})
        return SimpleNamespace(status='completed')


def runtime(tmp_path, runner=None):
    vault = ProviderCredentialAuthority(tmp_path/'vault')
    vault.save('xai','test','private-api-key',base_url='https://api.x.ai/v1')
    return HostedMediaRuntime(tmp_path/'hosted', ProductArtifactStore(tmp_path/'artifacts'), vault,
                              process_runner=runner or Runner(), owner_instance_id='runtime-test')


def wait_job(service, ident):
    active = service._active.get(ident)
    if active:
        active[1].join(5)
        assert not active[1].is_alive(), 'test worker failed to finish'
    return service.status(ident)


def test_hosted_image_checks_the_output_importer_before_provider_work(tmp_path, monkeypatch):
    service = runtime(tmp_path)
    monkeypatch.setitem(sys.modules, 'PIL', None)
    try:
        with pytest.raises(ValueError, match="Nothing was sent to the provider"):
            service.submit(request(), idempotency_key='missing-pillow', owner_id='user')
        assert not service.runner.calls and service.list()['jobs'] == []
    finally:
        assert service.close()


def test_generation_idempotency_restart_and_reviewed_removal_preserve_media(tmp_path):
    service = runtime(tmp_path)
    try:
        initial = service.submit(request(), idempotency_key='first', owner_id='user')
        result = wait_job(service, initial['operation_id'])
        assert result['state'] == 'completed', result
        artifact = service.artifacts.verify(result['artifact_ids'][0])
        assert len(service.runner.calls)==1
        assert service.submit(request(),idempotency_key='first',owner_id='user')['artifact_ids']==[artifact.artifact_id]
        with pytest.raises(JobDocumentConflict):
            service.submit(request(prompt='different'),idempotency_key='first',owner_id='user')
        with pytest.raises(JobDocumentConflict):
            service.remove(result['operation_id'],removal_token='incorrect')
        assert service.close()
        service = runtime(tmp_path)
        restored = service.submit(request(),idempotency_key='first',owner_id='user')
        assert restored['state']=='completed' and not service.runner.calls
        removal = service.remove(restored['operation_id'], removal_token=restored['removal_token'])
        assert removal['saved_media_preserved'] and service.list()['jobs']==[]
        assert service.artifacts.verify(artifact.artifact_id)==artifact
    finally:
        assert service.close()


def test_completed_provider_output_survives_import_failure_and_retry_has_no_http_submission(tmp_path, monkeypatch):
    service = runtime(tmp_path)
    original = service.artifacts.put_file
    def disk_full(*args, **kwargs):
        raise OSError('simulated disk full')
    monkeypatch.setattr(service.artifacts,'put_file',disk_full)
    try:
        initial = service.submit(request(),idempotency_key='disk-full',owner_id='user')
        failed = wait_job(service,initial['operation_id'])
        assert failed['state']=='import_failed' and failed['can_import']
        folder = service._folder(failed['operation_id'])/'attempt-1'
        assert (folder/'output-0').is_file()
        monkeypatch.setattr(service.artifacts,'put_file',original)
        service.resume(failed['operation_id'])
        done = wait_job(service,failed['operation_id'])
        assert done['state']=='completed' and len(service.runner.calls)==1
        assert not (folder/'output-0').exists()
    finally:
        assert service.close()


def test_two_workers_are_bounded_and_cancellation_releases_local_capacity(tmp_path):
    runner = Runner(block=True)
    service = runtime(tmp_path,runner)
    try:
        first = service.submit(request(),idempotency_key='one',owner_id='user')
        assert runner.entered.wait(3)
        second = service.submit(request(),idempotency_key='two',owner_id='user')
        with pytest.raises(ValueError,match='already active'):
            service.submit(request(),idempotency_key='three',owner_id='user')
        service.cancel(first['operation_id'])
        assert wait_job(service,first['operation_id'])['state']=='cancelled'
        service.cancel(second['operation_id'])
        assert wait_job(service,second['operation_id'])['state']=='cancelled'
        assert not service._active
    finally:
        assert service.close()


def test_facade_ownership_and_orphan_worker_binding_prevent_competing_cleanup(tmp_path):
    service = runtime(tmp_path)
    try:
        with pytest.raises(RuntimeError,match='already owned'):
            runtime(tmp_path)
        first = service.submit(request(),idempotency_key='one',owner_id='user')
        done = wait_job(service,first['operation_id'])
        service.runner.bindings.append(SimpleNamespace(operation_id=done['operation_id']))
        with pytest.raises(ValueError,match='Stop the owned'):
            service.remove(done['operation_id'],removal_token=done['removal_token'])
        assert service.artifacts.verify(done['artifact_ids'][0])
    finally:
        assert service.close()


def test_restart_recovers_saved_output_before_job_commit_without_resubmitting(tmp_path, monkeypatch):
    service = runtime(tmp_path)
    def interrupted_import(*args, **kwargs):
        raise OSError('interruption after provider saved its output')
    monkeypatch.setattr(service, '_import', interrupted_import)
    first = service.submit(request(), idempotency_key='restart-output', owner_id='user')
    failed = wait_job(service, first['operation_id'])
    service._update(failed['operation_id'], state='importing')
    assert service.close()
    recovered = runtime(tmp_path)
    try:
        current = recovered.status(failed['operation_id'])
        assert current['can_import']
        recovered.resume(current['operation_id'])
        done = wait_job(recovered, current['operation_id'])
        assert done['state'] == 'completed' and not recovered.runner.calls
    finally:
        assert recovered.close()


def test_bad_source_video_is_rejected_before_provider_submission(tmp_path):
    class ProbeRunner(Runner):
        def run(self, resource, arguments, *, cwd, **kwargs):
            self.calls.append(arguments)
            assert arguments[0] == 'ffprobe'
            log = cwd/'probe.json'
            log.write_text('{"format":{"duration":"12"},"streams":[{"codec_type":"video"}]}')
            return SimpleNamespace(status='completed',log_path=log)
    service = runtime(tmp_path,ProbeRunner())
    source = tmp_path/'input.mp4'; source.write_bytes(b'owned video fixture')
    artifact = service.artifacts.put_file(source,media_type='video/mp4',producer='test')
    try:
        first = service.submit(request(kind='video',mode='edit',source_artifact_ids=[artifact.artifact_id]),idempotency_key='bad-video',owner_id='user')
        done = wait_job(service,first['operation_id'])
        assert done['state'] == 'failed' and len(service.runner.calls) == 1
    finally:
        assert service.close()


def test_confirmed_provider_rejection_is_visible_and_never_auto_retried(tmp_path):
    class RejectRunner(Runner):
        def run(self, resource, arguments, *, cwd, **kwargs):
            self.calls.append(arguments)
            write_record(cwd,'progress.json',{'schema_version':1,'operation_id':resource.operation_id,'phase':'submitting','remote_request_id':None})
            write_record(cwd,'failure.json',{'schema_version':1,'error_type':'HostedMediaHTTPError','http_status':401})
            return SimpleNamespace(status='failed')
    service = runtime(tmp_path,RejectRunner())
    try:
        first = service.submit(request(),idempotency_key='rejected',owner_id='user')
        done = wait_job(service,first['operation_id'])
        assert done['state'] == 'failed' and 'HTTP 401' in done['message']
        assert not done['can_resume'] and len(service.runner.calls) == 1
    finally:
        assert service.close()


def test_default_budget_admits_hosted_transfer_without_network(tmp_path):
    import time
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.product_resource_policy import ProductHostCapacity, build_default_product_resource_configuration
    service = runtime(tmp_path)
    budget = build_default_product_resource_configuration(ProductHostCapacity(8000, 16*1024**3, 128)).budget
    broker = GlobalResourceBroker(tmp_path / 'budget.sqlite3', budget)
    resource = service._resource_request({'operation_id':'test-transfer', 'attempt':1,
                                          'request':{'timeout_seconds':30}})
    admitted = broker.admit(resource, now_ns=time.time_ns())
    assert admitted.admitted, admitted.reason
    broker.release(lease_id=admitted.receipt.lease_id, fencing_token=admitted.receipt.fencing_token,
        owner_instance_id=resource.owner_instance_id, operation_id=resource.operation_id,
        now_ns=time.time_ns(), reason='test_complete')
    assert service.runner.calls == [] and service.close()


def test_restart_leaves_one_unreadable_job_as_saved_and_closes_the_others(tmp_path):
    from agent_rocko.hosted_media_runtime import SCHEMA
    from agent_rocko.job_document_store import DurableJobDocumentStore

    (tmp_path/'hosted').mkdir()
    store = DurableJobDocumentStore(tmp_path/'hosted'/'jobs.sqlite3')
    good, broken = 'hosted-' + 'a'*40, 'hosted-' + 'b'*40
    store.create(good, {'state': 'running', 'attempt': 1}, document_schema=SCHEMA, document_schema_version=1,
                 command_id='create-good')
    store.create(broken, {'state': 'running'}, document_schema=SCHEMA, document_schema_version=1,
                 command_id='create-broken')  # No attempt: its restart step raises.
    rows = []
    vault = ProviderCredentialAuthority(tmp_path/'vault')
    service = HostedMediaRuntime(tmp_path/'hosted', ProductArtifactStore(tmp_path/'artifacts'), vault,
                                 process_runner=Runner(), owner_instance_id='runtime-test',
                                 operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)))
    try:
        assert service.store.load(good).document['state'] == 'indeterminate'
        assert service.store.load(broken).document == {'state': 'running'}
        assert [row['details']['failure']['code'] for row in rows] == ['hosted_media.restart_record_skipped']
    finally:
        service.close()


def test_listing_survives_an_unreadable_job_and_the_person_can_remove_it(tmp_path):
    from agent_rocko.application_services import (
        ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    )
    from agent_rocko.hosted_media_application_services import build_hosted_media_application_service_binding
    from agent_rocko.hosted_media_runtime import SCHEMA

    rows = []
    service = runtime(tmp_path)
    service.operation_log = SimpleNamespace(emit=lambda **row: rows.append(row))
    try:
        first = service.submit(request(), idempotency_key='readable', owner_id='user')
        done = wait_job(service, first['operation_id'])
        broken = 'hosted-' + 'b' * 40
        service.store.create(broken, {'state': 'running'}, document_schema=SCHEMA, document_schema_version=1,
                             command_id='create-broken')  # The row start skipped: status() raises on it.
        (service.root / broken).mkdir()

        listed = {job['operation_id']: job for job in service.list()['jobs']}
        assert listed[done['operation_id']]['state'] == 'completed'
        entry = listed[broken]
        assert entry['unreadable'] is True and entry['state'] == 'failed' and entry['phase'] == 'unreadable'
        assert entry['owner_id'] is None and entry['artifact_ids'] == [] and len(entry['removal_token']) == 64
        assert 'hosted_media.saved_job_unreadable' in [row['details']['failure']['code'] for row in rows]

        registry = build_application_service_registry((build_hosted_media_application_service_binding(service),))
        person = ApplicationServiceContext('hosted-request', ApplicationPrincipal.internal('user', ('media:hosted', 'media:hosted:manage-all')))
        other = ApplicationServiceContext('hosted-request', ApplicationPrincipal.internal('user', ('media:hosted',)))
        assert broken not in [job['operation_id'] for job in registry.invoke('media.hosted', other, {'action': 'list'}).result['jobs']]
        assert registry.invoke('media.hosted', other, {'action': 'remove', 'operation_id': broken,
                                                       'removal_token': entry['removal_token']}).status == 404
        service.runner.bindings.append(SimpleNamespace(operation_id=broken))
        assert registry.invoke('media.hosted', person, {'action': 'remove', 'operation_id': broken,
                                                        'removal_token': entry['removal_token']}).status == 400
        service.runner.bindings.clear()
        assert registry.invoke('media.hosted', person, {'action': 'remove', 'operation_id': broken,
                                                        'removal_token': '0' * 64}).status == 409
        removed = registry.invoke('media.hosted', person, {'action': 'remove', 'operation_id': broken,
                                                           'removal_token': entry['removal_token']})
        assert removed.ok and removed.result == {'operation_id': broken, 'removed': True, 'saved_media_preserved': True}
        assert not (service.root / broken).exists()
        assert [job['operation_id'] for job in service.list()['jobs']] == [done['operation_id']]
        assert service.artifacts.verify(done['artifact_ids'][0])
    finally:
        assert service.close()


def test_a_broken_progress_file_keeps_the_real_job_and_its_saved_output(tmp_path, monkeypatch):
    service = runtime(tmp_path)
    try:
        def interrupted_import(*args, **kwargs):
            raise OSError('interruption after provider saved its output')
        monkeypatch.setattr(service, '_import', interrupted_import)
        first = service.submit(request(), idempotency_key='broken-progress', owner_id='user')
        failed = wait_job(service, first['operation_id'])
        ident = failed['operation_id']
        service._update(ident, state='import_failed')
        attempt = service._folder(ident) / f"attempt-{failed['attempt']}"
        result = attempt / 'result.json'
        assert result.is_file()
        (attempt / 'progress.json').write_text('{not json', encoding='utf-8')
        with pytest.raises(Exception):
            service.status(ident)

        listed = {job['operation_id']: job for job in service.list()['jobs']}[ident]
        assert listed['state'] == 'import_failed' and listed['can_import'] is True
        assert 'unreadable' not in listed and 'Live progress could not be read' in listed['message']
        unreadable_token = service._unreadable_token(service.store.load(ident))
        with pytest.raises(JobDocumentConflict):
            service.remove(ident, removal_token=unreadable_token)
        assert result.is_file()
        assert service.store.load(ident).document['state'] == 'import_failed'
    finally:
        assert service.close()



def test_a_source_removed_between_the_check_and_the_hold_fails_before_any_provider_call(tmp_path):
    """Storage keeper fix 3: the job's hold on its source is taken only if the source still exists."""
    service = runtime(tmp_path)
    image = BytesIO()
    Image.new('RGB', (2, 2), color='red').save(image, format='PNG')
    source = service.artifacts.put_bytes(image.getvalue(), media_type='image/png', producer='test')
    real = service._pin_inputs

    def removed_first(operation_id, request, created_at_ns):
        service.artifacts.delete(source.artifact_id, confirmation=f'delete:{source.artifact_id}')
        return real(operation_id, request, created_at_ns)
    service._pin_inputs = removed_first
    try:
        first = service.submit(request(kind='image', mode='edit', source_artifact_ids=[source.artifact_id]),
                               idempotency_key='gone-source', owner_id='user')
        done = wait_job(service, first['operation_id'])
        assert done['state'] == 'failed' and 'removed from the library' in done['message']
        assert service.runner.calls == []
    finally:
        assert service.close()


def test_a_passing_record_read_error_keeps_the_real_job_and_its_import_retry(tmp_path, monkeypatch):
    service = runtime(tmp_path)
    try:
        real_import = service._import

        def interrupted_import(*args, **kwargs):
            raise OSError('interruption after provider saved its output')
        monkeypatch.setattr(service, '_import', interrupted_import)
        first = service.submit(request(), idempotency_key='passing-read-error', owner_id='user')
        failed = wait_job(service, first['operation_id'])
        ident = failed['operation_id']
        service._update(ident, state='import_failed')
        attempt = service._folder(ident) / f"attempt-{failed['attempt']}"
        result = attempt / 'result.json'
        (attempt / 'progress.json').write_text('{not json', encoding='utf-8')

        # The job's own record cannot be read again while listing (a locked database, say): the
        # record already read for the listing still shows the real job, never an unreadable one.
        real_document = service._document

        def locked_reload(operation_id, snapshot=None):
            if snapshot is None:
                raise OSError('database is locked')
            return real_document(operation_id, snapshot)
        monkeypatch.setattr(service, '_document', locked_reload)
        listed = {job['operation_id']: job for job in service.list()['jobs']}[ident]
        assert 'unreadable' not in listed and listed['state'] == 'import_failed' and listed['can_import'] is True
        with pytest.raises(JobDocumentConflict):
            service.remove(ident, removal_token=service._unreadable_token(service.store.load(ident)))
        assert result.is_file() and service.store.load(ident).document['state'] == 'import_failed'
        monkeypatch.setattr(service, '_document', real_document)

        # Retrying the import works although live progress still cannot be read.
        monkeypatch.setattr(service, '_import', real_import)
        service.resume(ident)
        active = service._active.get(ident)
        if active:
            active[1].join(5)
        done = service.entry(ident)
        assert done['state'] == 'completed' and len(done['artifact_ids']) == 1
        assert len(service.runner.calls) == 1  # Nothing was sent to the provider again.
    finally:
        assert service.close()


def test_restart_and_listing_survive_a_job_record_that_fails_its_integrity_check(tmp_path, monkeypatch):
    import sqlite3

    from agent_rocko import log_failure_note
    from agent_rocko.application_services import (
        ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    )
    from agent_rocko.hosted_media_application_services import build_hosted_media_application_service_binding
    from agent_rocko.hosted_media_runtime import SCHEMA
    from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentIntegrityError

    monkeypatch.setattr(log_failure_note, '_places', {})
    monkeypatch.setattr(log_failure_note, '_codes', {})
    (tmp_path/'hosted').mkdir()
    store = DurableJobDocumentStore(tmp_path/'hosted'/'jobs.sqlite3')
    first, damaged, last = ('hosted-' + letter*40 for letter in 'abc')
    for ident in (first, damaged, last):
        store.create(ident, {'state': 'running', 'attempt': 1}, document_schema=SCHEMA, document_schema_version=1,
                     command_id='create-' + ident)
    with sqlite3.connect(tmp_path/'hosted'/'jobs.sqlite3') as connection:
        connection.execute('UPDATE job_documents SET current_sha256=? WHERE document_id=?', ('0'*64, damaged))
    connection.close()
    (tmp_path/'hosted'/damaged).mkdir()
    rows = []
    vault = ProviderCredentialAuthority(tmp_path/'vault')
    vault.save('xai', 'test', 'private-api-key', base_url='https://api.x.ai/v1')
    service = HostedMediaRuntime(tmp_path/'hosted', ProductArtifactStore(tmp_path/'artifacts'), vault,
                                 process_runner=Runner(), owner_instance_id='runtime-test',
                                 operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)))
    try:
        assert service.store.load(first).document['state'] == 'indeterminate'
        assert service.store.load(last).document['state'] == 'indeterminate'
        assert [row['details']['failure']['code'] for row in rows] == ['job_document.saved_record_damaged']
        assert rows[0]['details']['collection'] == SCHEMA

        listed = {job['operation_id']: job for job in service.list()['jobs']}
        assert set(listed) == {first, damaged, last}
        entry = listed[damaged]
        with pytest.raises(JobDocumentIntegrityError):
            service.store.load(damaged)
        assert entry['damaged'] is True and entry['unreadable'] is True and entry['state'] == 'failed'
        assert entry['owner_id'] is None and entry['artifact_ids'] == [] and len(entry['removal_token']) == 64

        assert 'Remove it' in entry['message']

        # Below the limit new work is admitted beside a damaged record.
        submitted = service.submit(request(), idempotency_key='beside-damaged', owner_id='user')
        assert wait_job(service, submitted['operation_id'])['state'] == 'completed'
        # At the limit the damaged record holds its slot, and the refusal says it can be removed.
        import agent_rocko.hosted_media_runtime as hosted_module
        with monkeypatch.context() as patch:
            patch.setattr(hosted_module, 'MAX_JOBS', 4)
            with pytest.raises(ValueError, match='history is full.*damaged and can be removed'):
                service.submit(request(), idempotency_key='at-limit', owner_id='user')
            assert len(service.list()['jobs']) == 4

        # Removal fails at the folder: nothing is discarded, the entry stays listed for a retry.
        def refuse(*_args, **_kwargs):
            raise OSError('folder is busy')
        with monkeypatch.context() as patch:
            patch.setattr(hosted_module.shutil, 'rmtree', refuse)
            with pytest.raises(OSError):
                service.remove(damaged, removal_token=entry['removal_token'])
        assert (service.root/damaged).is_dir() and not (service.root/'damaged').exists()
        assert {job['operation_id']: job for job in service.list()['jobs']}[damaged]['damaged'] is True
        # The folder goes but the discard fails: still listed; the retry below finds the folder gone.
        with monkeypatch.context() as patch:
            patch.setattr(service.store, 'discard_damaged', refuse)
            with pytest.raises(OSError):
                service.remove(damaged, removal_token=entry['removal_token'])
        assert not (service.root/damaged).exists()
        assert {job['operation_id']: job for job in service.list()['jobs']}[damaged]['damaged'] is True

        registry = build_application_service_registry((build_hosted_media_application_service_binding(service),))
        person = ApplicationServiceContext('hosted-request', ApplicationPrincipal.internal('user', ('media:hosted', 'media:hosted:manage-all')))
        other = ApplicationServiceContext('hosted-request', ApplicationPrincipal.internal('user', ('media:hosted',)))
        assert damaged not in [job['operation_id'] for job in registry.invoke('media.hosted', other, {'action': 'list'}).result['jobs']]
        assert registry.invoke('media.hosted', other, {'action': 'remove', 'operation_id': damaged,
                                                       'removal_token': entry['removal_token']}).status == 404
        assert registry.invoke('media.hosted', person, {'action': 'remove', 'operation_id': damaged,
                                                        'removal_token': '0' * 64}).status == 409
        removed = registry.invoke('media.hosted', person, {'action': 'remove', 'operation_id': damaged,
                                                           'removal_token': entry['removal_token']})
        assert removed.ok and removed.result == {'operation_id': damaged, 'removed': True, 'saved_media_preserved': True}
        assert not (service.root/damaged).exists()
        assert [path.name for path in (service.root/'damaged').iterdir()] == [
            f"{SCHEMA}-{hashlib.sha256(damaged.encode()).hexdigest()[:32]}.json"]
        with pytest.raises(KeyError):
            service.store.load(damaged)
        assert damaged not in [job['operation_id'] for job in service.list()['jobs']]
        assert service.store.load(first).document['state'] == 'indeterminate'
        assert registry.invoke('media.hosted', person, {'action': 'remove', 'operation_id': damaged,
                                                        'removal_token': entry['removal_token']}).status == 404
    finally:
        service.close()
