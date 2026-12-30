"""Wave 4: browser ownership/SSRF, TTS leases and references, media.finish, private loopback, Hub files."""
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from agent_rocko import browser_control as browser
from agent_rocko import comfy_api, finished_media_runtime, omni_private_worker, omni_runtime_supervisor
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_download import download_once
from agent_rocko.browser_recipes import BrowserRecipeStore
from agent_rocko.finished_media_loudness import normalization_arguments
from agent_rocko.media_inspection import compile_inspection
from agent_rocko.tts_private_api import (
    TtsPrivateApiClient, TtsPrivateApiError, TtsPrivateReferenceArtifact, tts_vibevoice_audio_filename,
)

from .test_browser_control import _context as _browser_context
from .test_browser_control import _runtime as _browser_runtime
from .test_model_hub_xet import PAYLOAD, SHA, URL, fixture_sdk, metadata
from .test_tts_application_services import (
    _Runtime, _context, _resource_registry, _wav_bytes, tts_server,  # noqa: F401
)


# 1. Browser export ownership ----------------------------------------------------------------------------------

HAR = json.dumps({"log": {"entries": [{"request": {"url": "https://example.com/a", "method": "GET"}}]}}).encode()


def _exporting_runtime(tmp_path, monkeypatch, value):
    runtime = _browser_runtime(tmp_path)
    monkeypatch.setattr(runtime, "_submit", lambda *a, **k: value)
    return runtime


def test_har_export_records_its_owner_and_only_that_owner_derives(tmp_path, monkeypatch):
    runtime = _exporting_runtime(tmp_path, monkeypatch, HAR)
    exported = runtime.capture_export(_browser_context("alice"), session_id="s", action="har.export",
                                      timeout_seconds=5)["artifact"]
    assert exported["provenance"]["principal_id"] == "alice"
    assert exported["metadata"]["owner"] == hashlib.sha256(b"alice").hexdigest()
    recipes = BrowserRecipeStore(runtime.artifact_store)
    arguments = {"har_artifact_id": exported["artifact_id"], "title": "T", "origin": "https://example.com"}
    with pytest.raises(ValueError, match="you exported"):
        recipes.derive("bob", **arguments)
    assert recipes.derive("alice", **arguments)["recipe"]["operations"]


def test_older_export_without_an_owner_is_refused(tmp_path):
    runtime = _browser_runtime(tmp_path)
    old = runtime.artifact_store.put_bytes(HAR, media_type="application/json", producer="browser.control",
                                           provenance={"capability_id": "browser.control"},
                                           metadata={"format": "har"})
    with pytest.raises(ValueError, match="export it again"):
        BrowserRecipeStore(runtime.artifact_store).derive(
            "alice", har_artifact_id=old.artifact_id, title="T", origin="https://example.com")


def test_equal_download_by_a_second_owner_succeeds_without_the_first_identity(tmp_path, monkeypatch):
    runtime = _exporting_runtime(tmp_path, monkeypatch, {"content": b"same bytes", "filename": "f.bin"})
    call = {"session_id": "s", "reference": "e1", "max_bytes": 100, "timeout_seconds": 5}
    first = runtime.download(_browser_context("alice"), **call)["artifact"]
    second = runtime.download(_browser_context("bob"), **call)["artifact"]
    assert first["provenance"]["principal_id"] == "alice"
    assert second["artifact_id"] == first["artifact_id"]
    assert "principal_id" not in second["provenance"] and "owner" not in second["metadata"]


def test_codegen_export_records_its_owner(tmp_path, monkeypatch):
    runtime = _exporting_runtime(tmp_path, monkeypatch, {"actions": [{"action": "navigate"}]})
    monkeypatch.setattr(browser, "build_script", lambda *a, **k: "print(1)\n")
    artifact = runtime.codegen_export(_browser_context("alice"), session_id="s",
                                      format=next(iter(browser.CODEGEN_FORMATS)), timeout_seconds=5)["artifact"]
    assert artifact["provenance"]["principal_id"] == "alice"
    assert artifact["metadata"]["owner"] == hashlib.sha256(b"alice").hexdigest()


# 2. SSRF window and IPv6 transition forms ---------------------------------------------------------------------

def test_public_page_is_unloaded_before_private_policy_is_enabled():
    events = []

    class Page:
        url = "https://example.com/"

        def goto(self, url, **_kwargs):
            events.append(("goto", url))
            self.url = url

    driver = browser._PlaywrightSessionDriver.__new__(browser._PlaywrightSessionDriver)
    driver._page = Page()
    driver._policy = browser.BrowserNavigationPolicy(("http://127.0.0.1:9",))
    driver._connection_proxy = SimpleNamespace(set_policy=lambda policy: events.append(("policy", policy)))
    driver._active_policy = "public"
    driver._last_blocked = None
    driver._page_state = lambda: {}
    driver.navigate("http://127.0.0.1:9/", policy="private_exact", timeout_ms=1000)
    assert events[:3] == [("goto", "about:blank"), ("policy", "private_exact"), ("goto", "http://127.0.0.1:9/")]


@pytest.mark.parametrize("address", [
    "64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b:1::808:808", "::10.0.0.1", "::ffff:10.0.0.1",
])
def test_ipv6_transition_forms_cannot_pass_as_public(address):
    policy = browser.BrowserNavigationPolicy(resolver=lambda host, port: (address,))
    with pytest.raises(browser.BrowserNavigationRejected):
        policy.validate("https://example.com/", policy="public")
    with pytest.raises(browser.BrowserNavigationRejected):
        policy.connection_addresses("example.com", 443, "public")


def test_translated_public_address_still_resolves_and_translated_loopback_control_plane_does_not():
    public = browser.BrowserNavigationPolicy(resolver=lambda host, port: ("64:ff9b::808:808",))
    assert public.validate("https://example.com/", policy="public").resolved_addresses
    private = browser.BrowserNavigationPolicy(
        ("http://preview.test:9",), resolver=lambda host, port: ("64:ff9b::7f00:1",), control_plane_ports=(9,))
    with pytest.raises(browser.BrowserNavigationRejected, match="control plane"):
        private.connection_addresses("preview.test", 9, "private_exact")


# 3. Download CDP sessions -------------------------------------------------------------------------------------

def test_download_detaches_both_sessions_keeps_the_error_and_forgets_cancelled_extras(tmp_path):
    handlers, sent, detached = {}, [], []
    first, extra = "a" * 36, "b" * 36

    class Session:
        def __init__(self, name):
            self.name = name

        def send(self, method, params=None):
            sent.append((method, params))
            return {"targetInfo": {"browserContextId": "c"}}

        def on(self, event, handler):
            handlers[event] = handler

        def remove_listener(self, *_args):
            pass

        def detach(self):
            detached.append(self.name)
            if self.name == "target":
                raise RuntimeError("context already closed")

    def click(_timeout):
        for guid in (first, extra):
            handlers["Browser.downloadWillBegin"]({"guid": guid})
        handlers["Browser.downloadProgress"]({"guid": extra, "state": "canceled"})
        handlers["Browser.downloadProgress"]({"guid": first, "state": "canceled"})

    with pytest.raises(ValueError, match="canceled the download"):
        download_once(SimpleNamespace(new_browser_cdp_session=lambda: Session("control")),
                      SimpleNamespace(new_cdp_session=lambda page: Session("target")),
                      SimpleNamespace(wait_for_timeout=lambda ms: None), click,
                      max_bytes=10, timeout_ms=1000, temp_dir=tmp_path)
    assert detached == ["target", "control"]
    assert [p["guid"] for m, p in sent if m == "Browser.cancelDownload"] == [extra]


# 4. Chatterbox reference audio --------------------------------------------------------------------------------

def _serve_chatterbox_route(server, monkeypatch):
    """The fixture gateway answers one reference route; serve Chatterbox's from the same handler."""
    handler = server.RequestHandlerClass
    original = handler.do_POST

    def do_post(self):
        self.path = self.path.replace("/api/tts/chatterbox/artifacts/", "/api/tts/vibevoice/artifacts/")
        original(self)

    monkeypatch.setattr(handler, "do_POST", do_post)


def test_chatterbox_reference_submission_completes_and_imports_then_releases_pins(
    tmp_path, tts_server, monkeypatch  # noqa: F811
):
    _serve_chatterbox_route(tts_server, monkeypatch)
    registry, artifacts, _ops, leases, broker = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    tts_server.vibe_response_override = {"status": "submitted", "job_id": "job-1", "model": "chatterbox"}
    source = artifacts.put_bytes(_wav_bytes(40), media_type="audio/wav", producer="voice-fixture")
    submitted = registry.invoke("tts.synthesize", _context(), {
        "action": "submit", "model": "chatterbox", "operation_id": "cb-1", "idempotency_key": "cb-1",
        "request": {"mode": "voice_conversion", "reference_artifact_ids": [source.artifact_id], "text": "x"},
        "consent": {"confirmed": True, "basis": "self"}})
    assert submitted.ok, submitted.as_dict()
    assert len(artifacts.references(source.artifact_id)) == 1
    imported = registry.invoke("tts.synthesize", _context(), {"action": "output_import", "operation_id": "cb-1"})
    assert imported.ok, imported.as_dict()
    assert imported.result["reference_pins_released"] == 1
    assert artifacts.references(source.artifact_id) == ()
    assert leases.get("cb-1").status == "released" and broker.activity_bindings(active_only=True) == ()
    cleanup = registry.invoke("tts.synthesize", _context(), {
        "action": "reference_cleanup", "operation_id": "cb-1", "command_id": "cb-clean",
        "idempotency_key": "cb-clean", "confirmation": "release-vibevoice-references:cb-1"})
    assert cleanup.ok and cleanup.result["already_released"], cleanup.as_dict()


def test_reference_submission_response_must_name_the_submitted_model(tts_server, monkeypatch):  # noqa: F811
    _serve_chatterbox_route(tts_server, monkeypatch)
    client = TtsPrivateApiClient.from_runtime(_Runtime(tts_server.server_port), timeout_seconds=5)
    content = _wav_bytes(40)
    artifact = TtsPrivateReferenceArtifact(
        artifact_id="sha256:" + hashlib.sha256(content).hexdigest(), media_type="audio/wav",
        filename=tts_vibevoice_audio_filename("audio/wav", "sha256:" + hashlib.sha256(content).hexdigest()),
        size_bytes=len(content), chunks=iter((content,)))
    with pytest.raises(TtsPrivateApiError, match="did not match"):
        client.submit_vibevoice_reference_artifacts({"text": "x"}, (artifact,), model="chatterbox")


# 5. Speech leases ---------------------------------------------------------------------------------------------

def _stoppable(tmp_path, monkeypatch, runtime, job_status):
    from agent_rocko.application_services import (
        ApplicationServiceRegistry, declare_application_service_catalog, load_application_service_catalog,
    )
    from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from agent_rocko.tts_application_services import build_tts_application_service_bindings

    def request_json(self, method, path, payload=None):
        if path == "/api/workers":
            return {"workers": []}
        if path.startswith("/api/jobs/"):
            return {"status": job_status[0]}
        return {"status": "submitted", "job_id": "job-1", "model": "speecht5"}

    monkeypatch.setattr(TtsPrivateApiClient, "request_json", request_json)
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", ResourceBudget(
        ResourceVector(4_000, 0, 0, 0, 0, {}), ResourceVector(100, 0, 0, 0, 0, {}),
        ResourceVector(100, 0, 0, 0, 0, {})))
    leases = CreativeResourceLeaseAuthority(tmp_path / "leases.sqlite3", broker, owner_instance_id="ar")
    operations = DurableJobDocumentStore(tmp_path / "operations.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_tts_application_service_bindings(
            runtime, ProductArtifactStore(tmp_path / "artifacts"), operations,
            resource_authority=leases, resource_vector=ResourceVector(200, 0, 0, 0, 0, {}),
            runtime_stopper=lambda before: (before(), {"status": "stopped", "was_running": True})[1]):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    return registry, leases, operations


def _submit(registry, name="job"):
    return registry.invoke("tts.synthesize", _context(), {
        "action": "submit", "model": "speecht5", "operation_id": name, "idempotency_key": name,
        "request": {"text": "hello"}})


def _stop(registry, name, **extra):
    return registry.invoke("tts.manage", _context(), {
        "action": "stop", "operation_id": name, "idempotency_key": name, **extra})


def test_stop_refuses_while_a_job_lease_is_live_and_force_releases_it(tmp_path, monkeypatch):
    registry, leases, _ops = _stoppable(tmp_path, monkeypatch, _Runtime(1), ["running"])
    assert _submit(registry).ok
    refused = _stop(registry, "stop-1")
    assert refused.error_code == "tts.jobs_active", refused.as_dict()
    assert leases.get("job").status == "active"
    forced = _stop(registry, "stop-2", force=True, confirmation="stop:force")
    assert forced.ok, forced.as_dict()
    assert leases.get("job").status == "released"
    assert leases.get("job").terminal_reason == "tts_gateway_stopped"


def test_stop_reconciles_a_finished_job_first(tmp_path, monkeypatch):
    status = ["running"]
    registry, leases, _ops = _stoppable(tmp_path, monkeypatch, _Runtime(1), status)
    assert _submit(registry).ok
    status[0] = "completed"
    stopped = _stop(registry, "stop-1")
    assert stopped.ok, stopped.as_dict()
    assert leases.get("job").terminal_reason == "external_completed_confirmed"


def test_submit_that_never_leaves_releases_its_new_lease(tmp_path, monkeypatch):
    class GoesAway(_Runtime):
        leases = None

        def status(self):
            # Ready until the lease is booked, then gone before anything is sent.
            return SimpleNamespace(running=True, ready=self.leases is None or self.leases.get("job") is None)

    runtime = GoesAway(1)
    registry, leases, operations = _stoppable(tmp_path, monkeypatch, runtime, ["running"])
    runtime.leases = leases
    result = _submit(registry)
    assert result.status == 503, result.as_dict()
    assert leases.get("job").status == "released"
    assert operations.load("tts:job").document["state"] == "rejected"


# 6. Transcription stays listed while the gateway is idle ------------------------------------------------------

@pytest.mark.parametrize("starter", [None, lambda context: None])
def test_transcribe_accepts_requests_when_the_gateway_can_be_started(tmp_path, starter):
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from agent_rocko.tts_application_services import build_tts_application_service_bindings

    idle = SimpleNamespace(gateway_running=False, status=lambda: SimpleNamespace(running=False, ready=False))
    bindings = build_tts_application_service_bindings(
        idle, ProductArtifactStore(tmp_path / "artifacts"), DurableJobDocumentStore(tmp_path / "ops.sqlite3"),
        runtime_starter=starter)
    observed = {b.capability_id: b.status_provider().as_dict() for b in bindings}["tts.transcribe"]
    assert observed["accepts_requests"] is (starter is not None)


# 7. media.finish ----------------------------------------------------------------------------------------------

def test_loudness_measurement_does_not_log_every_frame():
    plan = SimpleNamespace(trim={}, mode="measure_loudness", execution={"threads": 1})
    arguments = compile_inspection(plan, "ffmpeg", "in", "out", 900, True, False)
    assert arguments[arguments.index("-af") + 1].endswith("ebur128=peak=true:framelog=quiet")


def test_scientific_notation_true_peak_is_replaced_whole():
    arguments = ["ffmpeg", "-loglevel", "error", "-i", "x", "-threads", "1",
                 "-af", "loudnorm=I=-16:TP=-1e-05:LRA=11", "-f", "wav", "out"]
    adapted = normalization_arguments(arguments, encoder_headroom_db=0.5)
    filters = adapted[adapted.index("-af") + 1]
    assert "TP=-0.500010:" in filters and "e-05" not in filters


@pytest.mark.parametrize("left_seconds", [-1.0, 0.0, 0.05])
def test_too_little_time_for_a_native_pass_is_a_clean_runtime_error(left_seconds):
    owner = next(value for value in vars(finished_media_runtime).values()
                 if isinstance(value, type) and "_normalization_remaining" in vars(value))
    cancellation = SimpleNamespace(is_set=lambda: False,
                                   deadline_monotonic_ns=time.monotonic_ns() + int(left_seconds * 1e9))
    plan = SimpleNamespace(execution={"timeout_seconds": 60})
    with pytest.raises(finished_media_runtime.FinishedMediaRuntimeError, match="deadline"):
        owner._normalization_remaining(plan, cancellation)


# 8. Private loopback calls and asset bindings -----------------------------------------------------------------

@pytest.mark.parametrize("module", [omni_private_worker, omni_runtime_supervisor, comfy_api])
def test_private_loopback_opener_ignores_proxies_and_refuses_redirects(module, monkeypatch):
    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302 if self.path == "/go" else 200)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args):
            pass

    for name in ("HTTP_PROXY", "http_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        with module._LOOPBACK_OPENER.open(urllib.request.Request(base + "/ok"), timeout=5) as response:
            assert response.status == 200
        with pytest.raises(urllib.error.HTTPError) as redirected:
            module._LOOPBACK_OPENER.open(urllib.request.Request(base + "/go"), timeout=5)
        assert redirected.value.code == 302
        assert not any(isinstance(h, urllib.request.ProxyHandler) and h.proxies
                       for h in module._LOOPBACK_OPENER.handlers)
    finally:
        server.shutdown()
        server.server_close()


def test_asset_registration_refuses_other_binding_kinds(tmp_path):
    from agent_rocko.model_hub import ModelHubDownloadManager
    from agent_rocko.omni_model_assets import OmniModelAssets

    store = OmniModelAssets(tmp_path / "state", ModelHubDownloadManager(tmp_path / "hub"))
    with pytest.raises(ValueError, match="Hugging Face files only"):
        store.register("ace_step", "model", "example", [{"kind": "model_artifact", "sha256": "0" * 64}],
                       estimated_vram_mb=100)


# 9. Hub downloads ---------------------------------------------------------------------------------------------

def _xet(tmp_path, url=URL, **overrides):
    from agent_rocko.model_hub_download_worker import DownloadRejected, _hash_prefix
    from agent_rocko.model_hub_xet import try_xet_download

    events = []
    result = try_xet_download(url, tmp_path / "model.bin", **{
        "maximum_bytes": 1024, "expected_size": len(PAYLOAD), "expected_sha256": SHA, "token": None,
        "hash_prefix": _hash_prefix, "emit": lambda event, **values: events.append(values),
        "rejected": DownloadRejected, **overrides})
    return result, events


def test_xet_accepts_the_download_query_and_drops_ambient_endpoint_and_proxy(monkeypatch, tmp_path):
    calls = fixture_sdk(monkeypatch, metadata())
    os.environ.update({"HF_ENDPOINT": "https://elsewhere.test", "HTTPS_PROXY": "http://127.0.0.1:1"})
    assert _xet(tmp_path, URL + "?download=true", deadline=time.monotonic() + 5)[0]
    assert not {"HF_ENDPOINT", "HTTPS_PROXY"} & set(os.environ)
    assert calls[0][2]["timeout"] <= 5
    result, events = _xet(tmp_path, URL + "?download=false")
    assert not result and events[0]["reason"] == "reviewed_url_not_exact_commit_resolve"


def test_xet_stops_at_the_deadline_and_leaves_empty_files_to_https(monkeypatch, tmp_path):
    from agent_rocko.model_hub_download_worker import DownloadRejected

    calls = fixture_sdk(monkeypatch, metadata())
    with pytest.raises(DownloadRejected, match="time limit"):
        _xet(tmp_path, deadline=time.monotonic() - 1)
    result, events = _xet(tmp_path, expected_size=0, expected_sha256=hashlib.sha256(b"").hexdigest())
    assert not result and events[0]["reason"] == "empty_file" and calls == []


def test_empty_repository_file_downloads_and_resolves(monkeypatch, tmp_path):
    from agent_rocko import model_hub_download_worker as worker
    from .test_model_hub_download_cache import Response
    from .test_omni_model_assets import downloaded
    from agent_rocko.model_hub import ModelHubDownloadManager

    empty = hashlib.sha256(b"").hexdigest()
    monkeypatch.setattr(worker, "_open", lambda *a, **k: (Response(b""), URL))
    monkeypatch.setattr(worker, "_emit", lambda *a, **k: None)
    path = tmp_path / "empty.txt"
    assert worker._download_once(URL, path, maximum_bytes=10, expected_size=0, expected_sha256=empty) == (0, empty)
    assert path.read_bytes() == b""
    accepted = []
    monkeypatch.setattr(worker, "download", lambda *a, **k: accepted.append(k["expected_size"]))
    assert worker.main(["w", "file", URL, str(path), "10", "0", empty]) == 0 and accepted == [0]

    hub = ModelHubDownloadManager(tmp_path / "hub")
    source, cached = downloaded(hub, "pkg/empty.txt", b"")
    assert hub.resolve_downloaded_file(source) == cached
