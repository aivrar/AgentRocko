import time
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_extension_publication import ComfyExtensionPublication
from agent_rocko.comfy_extension_verification import verify_extension_nodes
from agent_rocko.comfy_extensions import ComfyExtensionError
from .test_comfy_extension_jobs import service, submit, wait


@pytest.fixture
def installed(tmp_path):
    jobs = service(tmp_path)
    done = wait(jobs, submit(jobs)['operation_id'])
    publication = ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
    with jobs.reserve(done['operation_id']) as (result, source):
        review = publication.review(result, source, 'Example', enabled=True)
        applied = publication.apply(result, source, 'Example', enabled=True,
            expected_sha256=review['review_sha256'], confirmed=True)
    now = time.time_ns()+1000
    worker = SimpleNamespace(worker_id='comfyui.check', generation=2, state='ready', ready_observed_at_ns=now+1,
        definition=SimpleNamespace(capability_id='comfy.workflows', host='127.0.0.1', port=28199),
        process=SimpleNamespace(pid=12345, process_start_token='fixture-process', registered_at_ns=now))
    directory = SimpleNamespace(extension_jobs=jobs, extension_publication=publication,
        lifecycle=SimpleNamespace(get=lambda ident: worker if ident == worker.worker_id else None),
        _resource_receipt=lambda value: object())
    try:
        yield directory, worker, done['operation_id'], applied['transaction_id']
    finally:
        assert jobs.close()


def test_exact_nodes_and_origin_reported_with_one_query_and_stable_repeat(installed):
    directory, worker, operation, transaction = installed
    calls = []
    def client(instance, **kwargs):
        calls.append(instance)
        assert kwargs['timeout_seconds'] == 10
        return SimpleNamespace(object_info=lambda: {'Expected': {'python_module': 'custom_nodes.Example'},
            'Wrong': {'python_module': 'custom_nodes.Other'}, 'Unknown': {}})
    result = verify_extension_nodes(directory, operation, transaction, worker.worker_id,
        ['Expected', 'Missing', 'Wrong', 'Unknown'], client_factory=client)
    assert {row['class_type']: row['status'] for row in result['nodes']} == {
        'Expected': 'available', 'Missing': 'missing', 'Wrong': 'different_extension', 'Unknown': 'ownership_unknown'}
    assert len(calls) == 1 and not result['all_nodes_available'] and not result['node_execution_tested']
    for _ in range(2):
        passed = verify_extension_nodes(directory, operation, transaction, worker.worker_id,
            ['Expected'], client_factory=client)
        assert passed['all_nodes_available'] and not passed['loads_weights']
    saved = directory.extension_publication._load(transaction)
    assert saved['verification']['instance_generation'] == worker.generation
    assert saved['published_at_ns'] < worker.process.registered_at_ns


def test_stale_worker_and_changed_installed_source_refused_before_http(installed):
    directory, worker, operation, transaction = installed
    def no_http(*args, **kwargs):
        pytest.fail('invalid source/worker must not reach HTTP')
    previous = worker.process.registered_at_ns
    worker.process.registered_at_ns = 1
    with pytest.raises(ComfyExtensionError, match='Restart'):
        verify_extension_nodes(directory, operation, transaction, worker.worker_id, ['Expected'], client_factory=no_http)
    worker.process.registered_at_ns = previous
    (directory.extension_publication.inventory.root/'Example/__init__.py').write_text('changed')
    with pytest.raises(ComfyExtensionError, match='source file changed'):
        verify_extension_nodes(directory, operation, transaction, worker.worker_id, ['Expected'], client_factory=no_http)
    assert 'verification' not in directory.extension_publication._load(transaction)


@pytest.mark.parametrize('loss', ['generation', 'resource'])
def test_restart_or_resource_loss_during_query_cannot_publish_stale_success(installed, loss):
    directory, worker, operation, transaction = installed
    def client(*args, **kwargs):
        def query():
            if loss == 'generation':
                worker.generation += 1
            else:
                directory._resource_receipt = lambda _: None
            return {'Expected': {'python_module': 'custom_nodes.Example'}}
        return SimpleNamespace(object_info=query)
    with pytest.raises(ComfyExtensionError):
        verify_extension_nodes(directory, operation, transaction, worker.worker_id, ['Expected'], client_factory=client)
    assert 'verification' not in directory.extension_publication._load(transaction)


def test_invalid_requests_disabled_packages_and_replaced_component_are_refused(installed):
    directory, worker, operation, transaction = installed
    for names in ([], ['One']*51, [' One'], ['bad\nname']):
        with pytest.raises(ComfyExtensionError, match='exact node class'):
            verify_extension_nodes(directory, operation, transaction, worker.worker_id, names)
    root = directory.extension_publication.inventory.root
    (root/'Example').rename(root/'Example.disabled')
    with pytest.raises(ComfyExtensionError, match='Enable'):
        verify_extension_nodes(directory, operation, transaction, worker.worker_id, ['Expected'])
    (root/'Example.disabled').rename(root/'Example')
    directory.extension_publication._set_installed('Example', {'component_id': 'new-owner'})
    with pytest.raises(ComfyExtensionError, match='current installed|identity is invalid'):
        verify_extension_nodes(directory, operation, transaction, worker.worker_id, ['Expected'])
