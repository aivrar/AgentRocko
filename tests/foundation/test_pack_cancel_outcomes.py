"""Cancellation outcome is distinct from signaling; cache contenders never hang."""
import threading
import time
from pathlib import Path

import pytest

from agent_rocko.component_pack_acquisition import ComponentPackAcquisitionBusy, ComponentPackAcquisitionCancelled
from agent_rocko.component_transaction import component_execution_lock
from agent_rocko.component_application_services import _application_error
from tests.foundation.test_component_pack_acquisition import _runtime, _CancellingDownloaderFactory


def acquire(manager, review, operation_id, cancel=None):
    return manager.acquire(review, accepted_license_sha256=review["required_license_acceptances"],
        confirmed=True, operation_id=operation_id, timeout_seconds=30, cancellation_requested=cancel)


@pytest.mark.parametrize("fault", [None, "partial", "resource", "staging"])
def test_cancelled_terminal_facts_do_not_hide_cleanup_failures(tmp_path, monkeypatch, fault):
    manager, acquirer, broker, _, factory, *_ = _runtime(tmp_path)
    event = threading.Event()
    acquirer.downloader_factory = _CancellingDownloaderFactory(factory.content_by_url, event)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    if fault == "partial":
        old = Path.unlink
        def unlink(path, *args, **kwargs):
            if path.name.endswith(".part"):
                raise PermissionError("fixture exact partial cleanup failed")
            return old(path, *args, **kwargs)
        monkeypatch.setattr(Path, "unlink", unlink)
    if fault == "resource":
        def fail(**kwargs):
            raise RuntimeError("fixture resource release failed")
        monkeypatch.setattr(broker, "release", fail)
    if fault == "staging":
        old = acquirer._sweep_stale_partials
        calls = []
        def sweep():
            calls.append(1)
            if len(calls) == 2:
                raise PermissionError("fixture final sweep failed")
            return old()
        monkeypatch.setattr(acquirer, "_sweep_stale_partials", sweep)
    with pytest.raises(ComponentPackAcquisitionCancelled) as caught:
        acquire(manager, review, "cancelled", event.is_set)
    facts = manager.acquisition_progress(review["review_sha256"], "cancelled")
    assert facts == {"state": "cancelled", "operation_id": "cancelled", "review_sha256": review["review_sha256"],
                     "cleanup_complete": fault is None}
    assert _application_error(caught.value).code == ("components.cancelled" if fault is None else "components.cleanup_incomplete")
    assert manager.acquisition_progress(review["review_sha256"], "sibling") == {"state": "inactive"}
    if fault is None:
        assert broker.snapshot()["active_count"] == 0
        assert not list((acquirer.cache_root / ".downloads").glob("*.part"))
        acquirer.downloader_factory = factory
        assert acquire(manager, review, "next-after-clean")["downloaded_blob_count"] == 2


@pytest.mark.parametrize("lock_kind", ["local", "cache"])
def test_acquisition_lock_contention_refuses_without_waiting_or_touching_owner(tmp_path, lock_kind):
    manager, acquirer, broker, _, factory, *_ = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    entered, release = threading.Event(), threading.Event()
    def owner():
        lock = acquirer._lock if lock_kind == "local" else component_execution_lock(acquirer.cache_root)
        with lock:
            entered.set()
            assert release.wait(5)
    thread = threading.Thread(target=owner)
    thread.start()
    try:
        assert entered.wait(1)
        started = time.monotonic()
        with pytest.raises(ComponentPackAcquisitionBusy):
            acquire(manager, review, "contender")
        assert time.monotonic() - started < 1
        assert not factory.download_calls and broker.snapshot()["active_count"] == 0
        assert not release.is_set()
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive()
    assert acquire(manager, review, "next-owner")["downloaded_blob_count"] == 2


def test_completed_terminal_is_bounded_and_never_claims_restart_or_evicted_cleanup(tmp_path):
    manager, acquirer, *_ = _runtime(tmp_path)
    digest = "a" * 64
    for index in range(130):
        with acquirer._progress_lifecycle(digest, f"job-{index}", 0):
            pass
    assert len(acquirer._terminal_progress) == 128
    assert acquirer.progress_snapshot(digest, "job-0") == {"state": "inactive"}
    assert acquirer.progress_snapshot(digest, "job-129")["cleanup_complete"]
    acquirer._terminal_progress.clear()  # Simulated restart contains no terminal evidence.
    assert acquirer.progress_snapshot(digest, "job-129") == {"state": "inactive"}


@pytest.mark.parametrize("fault", [None, "partial", "resource"])
def test_generic_transfer_error_preserves_cleanup_uncertainty_through_ui(tmp_path, monkeypatch, fault):
    import json
    import shutil
    import subprocess
    from agent_rocko.component_pack_acquisition import ComponentPackAcquisitionError
    manager, acquirer, broker, _, factory, *_ = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    def download(url, sink, **kwargs):
        sink.write(b"partial")
        raise RuntimeError("private transport diagnostic")
    monkeypatch.setattr(factory, "download", download)
    if fault == "partial":
        old = Path.unlink
        def unlink(path, *args, **kwargs):
            if path.name.endswith(".part"):
                raise PermissionError("partial removal failed")
            return old(path, *args, **kwargs)
        monkeypatch.setattr(Path, "unlink", unlink)
    if fault == "resource":
        def release(**kwargs):
            raise RuntimeError("release failed")
        monkeypatch.setattr(broker, "release", release)
    with pytest.raises(ComponentPackAcquisitionError, match="qualified component-pack acquisition failed") as caught:
        acquire(manager, review, "generic-failure")
    assert isinstance(caught.value.__cause__, RuntimeError)
    facts = manager.acquisition_progress(review["review_sha256"], "generic-failure")
    assert facts["state"] == "failed" and facts["cleanup_complete"] is (fault is None)
    if fault:
        assert getattr(caught.value, "cleanup_incomplete", False)
        assert caught.value.__notes__ == caught.value.__cause__.__notes__
    # Drive the real UI controller with the actual backend terminal projection.
    node = shutil.which("node")
    assert node, "Node is needed for the backend-to-UI cleanup boundary check"
    script = """
import assert from 'node:assert/strict';
const {PackAcquisitionController} = await import(process.argv[1]);
const facts = JSON.parse(process.argv[2]); let effects = 0;
const client = {
 acquirePack: async options => {effects++; options.onRequest({requestId:'exact-request',sessionId:'session'}); throw new Error('response lost');},
 packAcquisitionProgress: async () => facts
};
const controller = new PackAcquisitionController(client, {storage:null});
await controller.start({operationId:facts.operation_id,review:{review_sha256:facts.review_sha256}}).catch(()=>{});
await controller.reconcile();
assert.equal(controller.pending !== null, !facts.cleanup_complete);
if (!facts.cleanup_complete) await assert.rejects(controller.start({}), /previous download/);
assert.equal(effects,1);
"""
    module = (Path(__file__).resolve().parents[2] / "src/agent_rocko/ui/pack-acquisition.js").as_uri()
    subprocess.run([node, "--input-type=module", "-e", script, module, json.dumps(facts)], check=True,
                   capture_output=True, text=True, timeout=10)


def test_cache_open_permission_error_is_not_reported_as_contention(tmp_path, monkeypatch):
    import errno
    import agent_rocko.component_transaction as transaction
    manager, acquirer, broker, _, factory, *_ = _runtime(tmp_path)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    old = transaction.os.open
    def denied(path, *args, **kwargs):
        if Path(path).name == "install-execution.lock":
            raise PermissionError(errno.EACCES, "cache lock file is not writable")
        return old(path, *args, **kwargs)
    monkeypatch.setattr(transaction.os, "open", denied)
    with pytest.raises(PermissionError, match="cache lock file"):
        acquire(manager, review, "permission-failure")
    assert not factory.download_calls and broker.snapshot()["active_count"] == 0
    assert not (acquirer.cache_root / ".downloads").exists()
