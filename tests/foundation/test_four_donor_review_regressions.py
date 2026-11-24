"""Real store/dispatcher regressions from the independent C045-C094 review."""
import copy
import os
import threading

import pytest

from agent_rocko.artifact_budget import budget_status
from agent_rocko.artifact_staging import ImportStaging, staging_apply, staging_preview
from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_artifact_budget import configure
from .test_creator_production import production
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _clear
from .test_workflow_completion_delivery import _completed_without_delivery


@pytest.mark.parametrize('name,producer,media_type', [
    ('.tts-import-result', 'agent-rocko.tts', 'audio/wav'),
    ('.comfy-output-result.part', 'comfy.workflow', 'image/png'),
])
def test_producer_staging_is_not_a_cas_reservation(tmp_path, name, producer, media_type):
    store = ProductArtifactStore(tmp_path / 'cas')
    configure(store, total=100, categories={media_type.split('/')[0]: 50})
    source = store.temporary_root / name
    source.write_bytes(b'producer output')
    result = store.put_file(source, media_type=media_type, producer=producer)
    assert store.verify(result.artifact_id) == result
    assert source.read_bytes() == b'producer output'
    assert budget_status(store)['untracked_entries'] == 0
    assert staging_preview(store)['unreviewed_entries'] == 0


@pytest.mark.parametrize('payload', [b'', b'\0', b'\0{"schema_version":2}'])
@pytest.mark.parametrize('total,with_temporary', [(None, False), (64, True)])
def test_truncated_owner_allows_import_and_explicit_cleanup(tmp_path, payload, total, with_temporary):
    store = ProductArtifactStore(tmp_path / 'cas')
    configure(store, total=total)
    owner = store.temporary_root / '.import-crashed123.owner'
    owner.write_bytes(payload)
    temporary = owner.with_suffix('.tmp')
    if with_temporary:
        temporary.write_bytes(b'orphan')
    result = store.put_bytes(b'saved', media_type='text/plain', producer='test')
    assert owner.read_bytes() == payload  # Inspection must not extend an empty file.
    assert sum(budget_status(store)['reserved_bytes'].values()) == 0
    preview = staging_preview(store)
    assert preview['candidate_count'] == 1 and preview['unreviewed_entries'] == 0
    assert owner.read_bytes() == payload
    cleaned = staging_apply(store, preview['review_sha256'])
    assert cleaned['owners_removed'] == 1
    assert cleaned['freed_bytes'] == (6 if with_temporary else 0)
    assert not owner.exists() and not temporary.exists()
    assert store.verify(result.artifact_id) == result


def test_malformed_live_owner_stays_protected(tmp_path):
    store = ProductArtifactStore(tmp_path / 'cas')
    stage = ImportStaging(store, 12)
    try:
        os.lseek(stage.owner_fd, 1, os.SEEK_SET)
        os.write(stage.owner_fd, b'invalid')
        os.ftruncate(stage.owner_fd, 8)
        with pytest.raises(ValueError):
            store.put_bytes(b'blocked', media_type='text/plain', producer='test')
        preview = staging_preview(store)
        assert preview['active_imports'] == 1 and preview['candidate_count'] == 0
        assert stage.path.exists()
    finally:
        stage.close()


@pytest.mark.parametrize('damage', ['reservation', 'correlation'])
def test_delivery_record_failure_isolated_until_repaired(tmp_path, monkeypatch, damage):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    bad = scenario.workflow_id
    _completed_without_delivery(scenario, runtime)
    scenario.workflow_id = 'healthy-workflow'
    good = scenario.workflow_id
    _completed_without_delivery(scenario, runtime)
    delivery = runtime.delivery
    broken = True
    if damage == 'reservation':
        root = delivery.journal.root

        def damaged_root(root_id):
            value = root(root_id)
            if broken and bad in value['workflows']:
                value = copy.deepcopy(value)
                value['workflows'][bad]['config_sha256'] = '0' * 64
            return value

        monkeypatch.setattr(delivery.journal, 'root', damaged_root)
    else:
        request_id = runtime.completion_notice(bad).request_id
        read = runtime.store.read_correlation

        def damaged_correlation(stream_id, correlation_id, **kwargs):
            if broken and correlation_id == request_id:
                raise HarnessEventStoreIntegrityError('damaged correlation')
            return read(stream_id, correlation_id, **kwargs)

        monkeypatch.setattr(runtime.store, 'read_correlation', damaged_correlation)
    try:
        delivery.start()
        _until(lambda: (delivery.journal.delivery(good) or {}).get('state') == 'delivered')
        _until(lambda: delivery.snapshot()['skipped_record_count'] == 1)
        assert delivery.snapshot()['state'] == 'running'
        assert delivery.snapshot()['skipped_records'][0]['id'] == bad
        assert len(scenario.bootstrap_worker.requests) == 1
        assert delivery.stop()['thread_count'] == 0
        delivery.start()
        assert delivery.snapshot()['state'] == 'running'
        broken = False
        delivery.enqueue(bad)
        _until(lambda: (delivery.journal.delivery(bad) or {}).get('state') == 'delivered')
        _until(lambda: delivery.snapshot()['skipped_record_count'] == 0)
        assert len(scenario.bootstrap_worker.requests) == 2
    finally:
        assert delivery.stop()['thread_count'] == 0
    _clear(scenario.broker)


def test_production_shutdown_still_refuses_a_running_owned_thread(tmp_path):
    runtime, _, _, _, _, _, _ = production(tmp_path)
    release = threading.Event()
    thread = threading.Thread(target=lambda: release.wait(5))
    runtime._thread = thread
    thread.start()
    try:
        with pytest.raises(RuntimeError, match='dispatcher has not stopped'):
            runtime.shutdown(timeout_seconds=0)
    finally:
        release.set()
        thread.join(5)
        runtime.shutdown()
        runtime.speech.shutdown()
