from __future__ import annotations

import hashlib
import io
import threading
import time

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
)
from agent_rocko.model_hub import (
    ModelHubDownloadManager,
    ModelHubShutdownParticipant,
    model_info,
    search_models,
)
from agent_rocko.model_hub_application_services import (
    build_model_hub_application_service_bindings,
)
from agent_rocko import model_hub, model_hub_download_worker


REVISION = "1" * 40
FILE_SHA = "2" * 64


def _context() -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "request-model-hub",
        ApplicationPrincipal.internal("model-hub-tester", ("models:manage",)),
    )


def _remote_info():
    return {
        "id": "Test/Model-GGUF",
        "sha": REVISION,
        "downloads": 10,
        "likes": 2,
        "gated": False,
        "private": False,
        "pipeline_tag": "text-generation",
        "config": {"model_type": "qwen3_5", "architectures": ["Qwen3_5ForConditionalGeneration"]},
        "gguf": {"architecture": "qwen35"},
        "siblings": [
            {
                "rfilename": "Model-Q4_K_M.gguf",
                "size": 128,
                "lfs": {"size": 128, "sha256": FILE_SHA},
            },
            {"rfilename": "config.json", "size": 12},
        ],
    }


def test_live_hub_projections_preserve_exact_revision_and_lfs_digest(monkeypatch):
    monkeypatch.setattr(
        model_hub,
        "_read_json",
        lambda url: (
            [{"id": "Test/Model-GGUF", "downloads": 10, "likes": 2, "tags": ["gguf"]}]
            if "?" in url and "/Test/" not in url
            else _remote_info()
        ),
    )
    search = search_models("Model", model_type="gguf", limit=5)
    assert search["source"] == "live_huggingface"
    assert search["models"][0]["repository_id"] == "Test/Model-GGUF"

    info = model_info("Test/Model-GGUF")
    assert info["revision"] == REVISION
    assert info["architecture_variant"] == "dense"
    assert info["architecture"] == "Qwen3_5ForConditionalGeneration"
    assert info["gguf_architecture"] == "qwen35"
    assert info["files"][0] == {
        "filename": "Model-Q4_K_M.gguf",
        "size_bytes": 128,
        "sha256": FILE_SHA,
        "kind": "gguf",
    }


def test_hub_architecture_distinguishes_declared_moe_from_unknown(monkeypatch):
    raw = _remote_info()
    raw["config"] = {"model_type": "qwen3_5_moe", "architectures": ["Qwen3_5MoeForConditionalGeneration"]}
    monkeypatch.setattr(model_hub, "_read_json", lambda _url: raw)
    assert model_info("Test/Model-GGUF")["architecture_variant"] == "mixture_of_experts"
    raw["config"] = {"model_type": "other_model", "architectures": ["OtherModel"]}
    assert model_info("Test/Model-GGUF")["architecture_variant"] is None
    raw["config"] = {"model_type": "qwen3_5", "architectures": ["Qwen3_5MoeForConditionalGeneration"]}
    assert model_info("Test/Model-GGUF")["architecture_variant"] is None
    raw["config"] = {"model_type": "qwen3_5", "architectures": ["Broken\nClass"]}
    assert model_info("Test/Model-GGUF")["architecture"] is None


class _Response:
    status = 200
    headers = {"Content-Length": "6"}

    def __init__(self, body: bytes):
        self._stream = io.BytesIO(body)

    def read(self, amount: int) -> bytes:
        return self._stream.read(amount)

    def getcode(self) -> int:
        return self.status

    def close(self) -> None:
        pass


def test_download_worker_streams_to_part_then_atomically_verifies(monkeypatch, tmp_path):
    payload = b"GGUFok"
    monkeypatch.setattr(
        model_hub_download_worker,
        "_open",
        lambda _url, offset, token=None: (_Response(payload[offset:]), "https://huggingface.co/final"),
    )
    destination = tmp_path / "model.gguf"
    size, digest = model_hub_download_worker._download_once(
        "https://huggingface.co/Test/Model/resolve/main/model.gguf",
        destination,
        maximum_bytes=1024,
        expected_size=len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest(),
    )
    assert size == len(payload)
    assert digest == hashlib.sha256(payload).hexdigest()
    assert destination.read_bytes() == payload
    assert not destination.with_name("model.gguf.part").exists()


def test_download_worker_reports_the_preserved_prefix_before_resume_hashing(monkeypatch, tmp_path):
    payload = b"GGUF-resumed"
    destination = tmp_path / "model.gguf"
    part = destination.with_name("model.gguf.part")
    part.write_bytes(payload[:4])
    events = []

    class ResumeResponse(_Response):
        status = 206
        headers = {"Content-Length": str(len(payload) - 4), "Content-Range": f"bytes 4-{len(payload) - 1}/{len(payload)}"}

    monkeypatch.setattr(
        model_hub_download_worker,
        "_open",
        lambda _url, offset, token=None: (ResumeResponse(payload[offset:]), "https://huggingface.co/final"),
    )
    monkeypatch.setattr(
        model_hub_download_worker,
        "_emit",
        lambda event, **details: events.append({"event": event, **details}),
    )
    model_hub_download_worker._download_once(
        "https://huggingface.co/Test/Model/resolve/main/model.gguf",
        destination,
        maximum_bytes=1024,
        expected_size=len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest(),
    )
    assert events[0] == {
        "event": "progress",
        "bytes_downloaded": 4,
        "expected_size": len(payload),
        "phase": "verifying_resume_prefix",
    }
    assert destination.read_bytes() == payload


def test_download_worker_restarts_unverified_partial_instead_of_mixing_responses(monkeypatch, tmp_path):
    destination = tmp_path / "config.json"
    destination.with_name("config.json.part").write_bytes(b"old-")
    offsets = []

    def open_response(_url, *, offset, token=None):
        offsets.append(offset)
        return _Response(b"new-content"[offset:]), "https://huggingface.co/final"

    monkeypatch.setattr(model_hub_download_worker, "_open", open_response)
    monkeypatch.setattr(model_hub_download_worker, "_emit", lambda *_args, **_details: None)
    size, digest = model_hub_download_worker._download_once(
        "https://huggingface.co/Test/Model/resolve/" + REVISION + "/config.json",
        destination,
        maximum_bytes=1024,
        expected_size=len(b"new-content"),
        expected_sha256=None,
    )
    assert offsets == [0]
    assert size == len(b"new-content")
    assert digest == hashlib.sha256(b"new-content").hexdigest()
    assert destination.read_bytes() == b"new-content"


def test_download_manager_uses_bounded_lazy_workers_and_clean_shutdown(monkeypatch, tmp_path):
    monkeypatch.setattr(model_hub, "model_info", lambda _repo: {
        "repository_id": "Test/Model-GGUF",
        "revision": REVISION,
        "files": [{
            "filename": "Model-Q4_K_M.gguf",
            "size_bytes": 128,
            "sha256": FILE_SHA,
            "kind": "gguf",
        }],
    })
    manager = ModelHubDownloadManager(tmp_path / "hub", worker_count=1, queue_max=2)
    executed = threading.Event()

    def fake_execute(download_id):
        with manager._lock:
            manager._downloads[download_id]["status"] = "cancelled"
            manager._downloads[download_id]["finished_at"] = time.time()
        executed.set()

    monkeypatch.setattr(manager, "_execute", fake_execute)
    plan = manager.review("Test/Model-GGUF", ["Model-Q4_K_M.gguf"])
    assert manager.downloads()["worker_count"] == 1
    started = manager.start(plan["plan_sha256"], confirmed=True)
    assert started["queued"] == 1
    assert executed.wait(2.0)
    receipt = manager.shutdown()
    assert receipt["status"] == "stopped"
    assert receipt["worker_survivors"] == 0

    participant = ModelHubShutdownParticipant(manager)
    assert participant.participant_id == "model-hub-downloads"
    assert participant.stop() == {"status": "stopped", "workers": 0, "processes": 0}


def test_download_manager_drains_a_full_queue_before_shutdown_sentinels(monkeypatch, tmp_path):
    manager = ModelHubDownloadManager(tmp_path / "hub", worker_count=1, queue_max=1)
    executing = threading.Event()

    def wait_for_shutdown(_download_id):
        executing.set()
        while not manager._shutdown:
            time.sleep(0.005)

    monkeypatch.setattr(manager, "_execute", wait_for_shutdown)
    manager._ensure_workers()
    manager._queue.put("active")
    assert executing.wait(2.0)
    manager._queue.put("still-queued")

    receipt = manager.shutdown()
    assert receipt["status"] == "stopped"
    assert receipt["worker_survivors"] == 0
    assert receipt["queued_drained"] == 1


def test_model_hub_application_services_keep_review_and_effect_separate(monkeypatch, tmp_path):
    manager = ModelHubDownloadManager(tmp_path / "hub", worker_count=1, queue_max=2)
    bindings = {
        binding.capability_id: binding
        for binding in build_model_hub_application_service_bindings(manager)
    }
    monkeypatch.setattr(manager, "review", lambda repo, files, snapshot=False: {
        "repository_id": repo,
        "files": list(files),
        "snapshot": snapshot,
        "plan_sha256": "a" * 64,
    })
    monkeypatch.setattr(manager, "start", lambda digest, confirmed: {
        "reviewed_plan_sha256": digest,
        "confirmed": confirmed,
    })
    reviewed = bindings["models.hub.read"].handler(
        _context(),
        {
            "action": "download_review",
            "repository_id": "Test/Model-GGUF",
            "filenames": ["Model-Q4_K_M.gguf"],
            "snapshot": False,
        },
    )
    assert reviewed["plan_sha256"] == "a" * 64
    started = bindings["models.hub.manage"].handler(
        _context(),
        {
            "action": "download",
            "reviewed_plan_sha256": "a" * 64,
            "confirmed": True,
        },
    )
    assert started == {"reviewed_plan_sha256": "a" * 64, "confirmed": True}
    manager.shutdown()


def test_stale_cleanup_removes_only_old_partial_files(tmp_path):
    manager = ModelHubDownloadManager(tmp_path / "hub", worker_count=1, queue_max=2)
    snapshot = manager.model_root / "models--Test--Model" / "snapshots" / REVISION
    snapshot.mkdir(parents=True)
    old_part = snapshot / "old.gguf.part"
    recent_part = snapshot / "recent.gguf.part"
    complete = snapshot / "complete.gguf"
    old_part.write_bytes(b"old")
    recent_part.write_bytes(b"recent")
    complete.write_bytes(b"complete")
    old = time.time() - 100
    old_part.touch()
    import os
    os.utime(old_part, (old, old))
    result = manager.cleanup_stale_parts(maximum_age_seconds=50)
    assert result["removed"] == 1
    assert not old_part.exists()
    assert recent_part.exists()
    assert complete.exists()
    manager.shutdown()


def test_trending_search_allows_empty_query_and_preserves_wire_sort(monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    calls = []
    def fetch(url):
        calls.append(parse_qs(urlsplit(url).query))
        return []
    monkeypatch.setattr(model_hub,"_read_json",fetch)
    assert search_models("",sort="trendingScore")["sort"] == "trendingScore"
    assert calls == [{"sort":["trendingScore"],"direction":["-1"],"limit":["20"],"filter":["gguf"]}]


def test_model_card_is_revision_bound_bounded_and_read_as_text(monkeypatch):
    from types import SimpleNamespace
    import pytest
    calls = []
    content = b"<script>example</script>" + b"x"*(256*1024)
    def open_request(request,timeout):
        calls.append((request.full_url,request.get_header("Authorization"),timeout))
        return io.BytesIO(content)
    monkeypatch.setattr(model_hub.urllib.request,"build_opener",lambda *_:SimpleNamespace(open=open_request))
    card = model_hub.model_card("Test/Model-GGUF",REVISION,token="hf_testtoken")
    assert card["found"] is True and card["truncated"] is True
    assert len(card["content"]) == 256*1024
    assert card["format"] == "markdown_text"
    assert calls == [(f"https://huggingface.co/Test/Model-GGUF/raw/{REVISION}/README.md","Bearer hf_testtoken",20.0)]
    with pytest.raises(ValueError,match="revision"):
        model_hub.model_card("Test/Model-GGUF","main")


def test_model_card_read_service_keeps_missing_card_distinct_from_failed_access(tmp_path,monkeypatch):
    from types import SimpleNamespace
    import pytest
    failure = [404]
    def open_request(request,timeout):
        raise model_hub.urllib.error.HTTPError(request.full_url,failure[0],"test",{},None)
    monkeypatch.setattr(model_hub.urllib.request,"build_opener",lambda *_:SimpleNamespace(open=open_request))
    manager=ModelHubDownloadManager(tmp_path/"models")
    try:
        binding=build_model_hub_application_service_bindings(manager)[0]
        card=binding.handler(_context(),{"action":"model_card","repository_id":"Test/Model-GGUF","revision":REVISION})
        assert card["found"] is False and card["content"] == ""
        failure[0]=403
        from agent_rocko.application_services import ApplicationServiceError
        with pytest.raises(ApplicationServiceError,match="access"):
            binding.handler(_context(),{"action":"model_card","repository_id":"Test/Model-GGUF","revision":REVISION})
    finally:
        manager.shutdown()
