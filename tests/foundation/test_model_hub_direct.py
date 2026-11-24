from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import model_hub, model_hub_download_worker as worker
from agent_rocko.model_hub import ModelHubConflict, ModelHubDownloadManager
from agent_rocko.product_artifacts import ProductArtifactStore


def test_direct_review_and_execution_use_managed_artifact_without_url_disclosure(monkeypatch, tmp_path):
    content = b"GGUF-test-model"
    digest = hashlib.sha256(content).hexdigest()
    store = ProductArtifactStore(tmp_path / "artifacts")
    manager = ModelHubDownloadManager(tmp_path / "hub", artifact_store=store)
    monkeypatch.setattr(manager, "_ensure_workers", lambda: None)
    url = "https://models.example:443/model?private_signature=not-for-logs"
    plan = manager.review_url(url, "model.gguf", maximum_bytes=1024, sha256=digest, timeout_seconds=60)
    assert manager.downloads()["active"] == 0
    assert plan["source_origin"] == "https://models.example"
    assert plan["repository_id"] is None
    assert "private_signature" not in json.dumps(plan)
    with pytest.raises(ValueError, match="confirmed"):
        manager.start(plan["plan_sha256"], confirmed=False)
    batch = manager.start(plan["plan_sha256"], confirmed=True)
    again = manager.review_url(url, "model.gguf", maximum_bytes=1024, sha256=digest, timeout_seconds=60)
    with pytest.raises(ModelHubConflict, match="already"):
        manager.start(again["plan_sha256"], confirmed=True)
    received = {}

    class PrivateInput(io.StringIO):
        def close(self):
            received.update(json.loads(self.getvalue()))
            super().close()

    def process(command, **kwargs):
        assert url not in command
        assert command[-1] == "--request-stdin"
        target = Path(command[5])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return SimpleNamespace(stdin=PrivateInput(), stdout=io.StringIO(json.dumps({
            "event": "complete", "bytes_downloaded": len(content), "sha256": digest,
        }) + "\n"), poll=lambda: 0, wait=lambda **_: 0)

    monkeypatch.setattr(model_hub.subprocess, "Popen", process)
    download_id = manager._queue.get_nowait()
    manager._execute(download_id)
    manager._queue.task_done()
    result = manager.downloads()["downloads"][0]
    assert result["status"] == "complete"
    assert result["binding"] == {"kind": "product_artifact", "artifact_id": "sha256:" + digest}
    assert received == {"url": url, "token": None, "timeout_seconds": 60}
    assert "private_signature" not in json.dumps(result)
    assert not manager._downloads[download_id]["destination"].exists()
    assert store.require(result["binding"]["artifact_id"]).size_bytes == len(content)
    assert len(store.references(result["binding"]["artifact_id"])) == 1
    restarted = ModelHubDownloadManager(tmp_path / "hub", artifact_store=store)
    assert restarted.inventory()["models"][0]["binding"] == result["binding"]
    assert not manager._processes
    assert batch["automatic_load"] is False
    manager.shutdown()
    restarted.shutdown()


def test_direct_url_rejects_unbounded_requests_and_never_imports_cancelled_or_invalid_gguf(tmp_path):
    manager = ModelHubDownloadManager(tmp_path / "hub", artifact_store=ProductArtifactStore(tmp_path / "artifacts"))
    for url in ["http://models.example/file", "https://user:secret@models.example/file", "https://models.example:8443/file", "https://models.example/file#fragment", "https://models.example/\nfile"]:
        with pytest.raises(ValueError):
            manager.review_url(url, "model.gguf", maximum_bytes=1024)
    for filename, cap, digest in [("../model.gguf", 1024, None), ("a/model.gguf", 1024, None), ("a.gguf", 0, None), ("a.gguf", 1024, "bad")]:
        with pytest.raises(ValueError):
            manager.review_url("https://models.example/a", filename, maximum_bytes=cap, sha256=digest)
    entry = {"status": "cancelled", "maximum_bytes": 1024, "kind": "gguf"}
    with pytest.raises(InterruptedError):
        manager._import_direct(entry, {"bytes_downloaded": 4})
    target = tmp_path / "html.gguf"
    target.write_bytes(b"HTML")
    entry.update(status="downloading", destination=target)
    with pytest.raises(ValueError, match="GGUF"):
        manager._import_direct(entry, {"bytes_downloaded": 4})
    manager.shutdown()


def test_https_connection_uses_validated_address_and_original_tls_hostname(monkeypatch):
    monkeypatch.setattr(worker.socket, "getaddrinfo", lambda *_args, **_kwargs: [(0, 0, 0, "", ("8.8.8.8", 443))])
    assert worker._public_https_url("https://models.example/file") == ("8.8.8.8",)
    calls = []
    raw = SimpleNamespace(close=lambda: calls.append("closed"))
    monkeypatch.setattr(worker.socket, "create_connection", lambda address, timeout, source: calls.append(address) or raw)
    context = SimpleNamespace(wrap_socket=lambda sock, server_hostname: calls.append(server_hostname) or sock)
    connection = worker._PinnedHttpsConnection("models.example", public_addresses=("8.8.8.8",), timeout=3)
    connection._context = context
    connection.connect()
    assert calls == [("8.8.8.8", 443), "models.example"]
    monkeypatch.setattr(worker.socket, "getaddrinfo", lambda *_args, **_kwargs: [(0, 0, 0, "", ("127.0.0.1", 443))])
    with pytest.raises(worker.DownloadRejected, match="non-public"):
        worker._public_https_url("https://models.example/file")


def test_stream_deadline_and_byte_cap_prevent_publication(monkeypatch, tmp_path):
    class Response(io.BytesIO):
        status = 200
        headers = {}
        def getcode(self): return self.status
    monkeypatch.setattr(worker, "_open", lambda *_args, **_kwargs: (Response(b"too large"), "https://models.example/a"))
    for deadline, reason in [(0, "time limit"), (None, "byte cap")]:
        target = tmp_path / (reason.replace(" ", "-") + ".gguf")
        with pytest.raises(worker.DownloadRejected, match=reason):
            worker._download_once("https://models.example/a", target, maximum_bytes=3,
                                  expected_size=None, expected_sha256=None, deadline=deadline)
        assert not target.exists()


def test_private_worker_request_preserves_bounds_and_does_not_require_a_token(monkeypatch, tmp_path):
    received = []
    request = {"url": "https://models.example/file?signature=private", "token": None, "timeout_seconds": 37}
    monkeypatch.setattr(worker.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(request).encode())))
    monkeypatch.setattr(worker.os, "nice", lambda *_: None, raising=False)
    monkeypatch.setattr(worker.os, "sched_getaffinity", lambda *_: [], raising=False)
    monkeypatch.setattr(worker, "download", lambda url, path, **options: received.append((url, options)))
    assert worker.main(["worker", "file", "-", str(tmp_path / "file"), "100", "-", "-", "--request-stdin"]) == 0
    assert received == [(request["url"], {"maximum_bytes": 100, "expected_size": None, "expected_sha256": None, "token": None, "timeout_seconds": 37})]


def test_pinned_connection_keeps_resolver_order_and_falls_back_between_addresses(monkeypatch):
    # Audit3 X1: huggingface.co resolves to IPv6 addresses that sort before its
    # IPv4 ones. Without an IPv6 route the first address is unreachable.
    records = [(0, 0, 0, "", ("52.1.2.3", 443)), (0, 0, 0, "", ("2600:9000::1", 443, 0, 0)),
               (0, 0, 0, "", ("52.1.2.3", 443))]
    monkeypatch.setattr(worker.socket, "getaddrinfo", lambda *_args, **_kwargs: records)
    assert worker._public_https_url("https://models.example/file") == ("52.1.2.3", "2600:9000::1")
    calls = []
    raw = SimpleNamespace(close=lambda: calls.append("closed"))

    def connect(address, timeout, source):
        calls.append(address)
        if address[0].startswith("2600:"):
            raise OSError(101, "Network is unreachable")
        return raw

    monkeypatch.setattr(worker.socket, "create_connection", connect)
    context = SimpleNamespace(wrap_socket=lambda sock, server_hostname: calls.append(server_hostname) or sock)
    connection = worker._PinnedHttpsConnection(
        "models.example", public_addresses=("2600:9000::1", "52.1.2.3"), timeout=3)
    connection._context = context
    connection.connect()
    assert calls == [("2600:9000::1", 443), ("52.1.2.3", 443), "models.example"]
    calls.clear()
    monkeypatch.setattr(worker.socket, "create_connection",
                        lambda address, timeout, source: (_ for _ in ()).throw(OSError(113, "No route")))
    with pytest.raises(OSError, match="No route"):
        worker._PinnedHttpsConnection("models.example", public_addresses=("8.8.8.8", "8.8.4.4"),
                                      timeout=3).connect()


@pytest.mark.parametrize("failure", ["not_gguf", "store_failed"])
def test_failed_direct_import_removes_the_complete_staging_file(monkeypatch, tmp_path, failure):
    # Audit3 X4: transfer.bin is not a .part file and has no receipt, so a failed
    # import used to leave the whole downloaded file behind with no owner.
    content = b"<html>not a model</html>" if failure == "not_gguf" else b"GGUF-test-model"
    digest = hashlib.sha256(content).hexdigest()
    store = ProductArtifactStore(tmp_path / "artifacts")
    manager = ModelHubDownloadManager(tmp_path / "hub", artifact_store=store)
    monkeypatch.setattr(manager, "_ensure_workers", lambda: None)
    if failure == "store_failed":
        monkeypatch.setattr(store, "put_file", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left")))
    plan = manager.review_url("https://models.example/model.gguf", "model.gguf", maximum_bytes=1024,
                              sha256=digest, timeout_seconds=60)
    manager.start(plan["plan_sha256"], confirmed=True)

    def process(command, **kwargs):
        target = Path(command[5])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(json.dumps({
            "event": "complete", "bytes_downloaded": len(content), "sha256": digest,
        }) + "\n"), poll=lambda: 0, wait=lambda **_: 0)

    monkeypatch.setattr(model_hub.subprocess, "Popen", process)
    download_id = manager._queue.get_nowait()
    with pytest.raises((ValueError, OSError)):
        manager._execute(download_id)
    manager._queue.task_done()
    staging = manager._downloads[download_id]["destination"]
    assert not staging.exists()
    assert not list((tmp_path / "hub").rglob("transfer.bin*"))
    manager.shutdown()
