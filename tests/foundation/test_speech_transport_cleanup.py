"""An ambiguous HTTP failure must retire its exact worker before reuse."""
import ast
import logging
from pathlib import Path
import threading
from types import MethodType, SimpleNamespace
import uuid

import httpx
import pytest

from agent_rocko import process_identity
from agent_rocko.speech_effect_wait import SpeechResourceWaitError
from tests.foundation.test_speech_effect_pressure import _clock, _definitions


@pytest.fixture
def gateway(monkeypatch):
    clock = _clock(monkeypatch)
    monkeypatch.setattr(process_identity, "observe_unreaped_child_exit", lambda _: None)
    ns = _definitions("engines/tts_server/server/worker_registry.py", {"WorkerRegistry"},
        dict(threading=threading, logger=logging.getLogger(__name__)))
    registry = ns["WorkerRegistry"](1111, 1113)
    worker = SimpleNamespace(worker_id="worker-1", model="kokoro", port=1111,
        status="ready", current_job=None, process=SimpleNamespace(pid=123),
        process_start_token="birth-1", device="cpu")
    registry._port_pool.remove(worker.port)
    registry.register(worker)
    state = SimpleNamespace(worker=worker, registry=registry, calls=0, cleanups=0,
        native_active=False, claims_held=True, fail_stop=False, after_send=lambda: None,
        after_stop=lambda: None, error=httpx.ReadError)
    def stop(captured):
        assert captured is worker and captured.status == "dead"
        assert registry.atomic_pick_and_mark_busy("kokoro", "competing-job") is None
        state.cleanups += 1
        if state.fail_stop:
            raise RuntimeError("stop unconfirmed")
        state.native_active = state.claims_held = False
        state.after_stop()
    manager = SimpleNamespace(registry=registry, _force_kill_sync=stop)
    tree = ast.parse(Path("engines/tts_server/server/worker_manager.py").read_bytes())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "WorkerManager")
    node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "cleanup_worker_sync")
    cleanup_ns = dict(logger=logging.getLogger(__name__))
    import __future__
    exec(compile(ast.Module([node], []), "worker-manager-cleanup", "exec",
                 flags=__future__.annotations.compiler_flag), cleanup_ns)
    manager.cleanup_worker_sync = MethodType(cleanup_ns['cleanup_worker_sync'], manager)
    def reserve(model, job_id, params=None, excluded=None):
        current = registry.atomic_pick_and_mark_busy("kokoro", job_id, exclude=excluded)
        if current is None:
            raise RuntimeError("No available worker")
        return current
    def post(*args, **kwargs):
        state.calls += 1
        state.native_active = state.error not in (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
        state.after_send()
        raise state.error("transport test")
    class Client:
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
    Client.post = staticmethod(post)
    monkeypatch.setattr(httpx, 'Client', Client)
    namespace = dict(httpx=httpx, uuid=uuid, time=clock, registry=registry, worker_manager=manager,
        logger=logging.getLogger(__name__), _ts=lambda: "test", MODEL_INFER_TIMEOUT={}, DEFAULT_INFER_TIMEOUT=30,
        require_observed_runtime_content=lambda _: None, _reserve_worker=reserve,
        _ensure_pipeline_worker_ready_sync=lambda *a: None,
        job_manager=SimpleNamespace(is_cancelled=lambda _: False, record_worker_assignment=lambda *a, **k: None,
                                   record_worker_release=lambda *a, **k: None))
    _definitions("engines/tts_server/server/tts_api_server.py", {
        "_finalize_worker", "_infer_via_worker", "_verify_whisper_via_worker", "SpeechVerificationUnavailable"}, namespace)
    def call(mode):
        if mode == "synthesis":
            return namespace['_infer_via_worker']('kokoro', 'hello', {}, 'job', Client())
        return namespace['_verify_whisper_via_worker']('audio.wav', 'hello', 'en', 90, 'base', job_id='job')
    state.call, state.manager = call, manager
    return state


@pytest.mark.parametrize('mode', ['synthesis', 'verification'])
@pytest.mark.parametrize('error', [httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError,
                                 httpx.WriteError, httpx.RemoteProtocolError])
def test_ambiguous_transport_stops_before_capacity_or_port_return(gateway, mode, error):
    gateway.error = error
    with pytest.raises(RuntimeError):
        gateway.call(mode)
    assert gateway.calls == gateway.cleanups == 1
    assert not gateway.native_active and not gateway.claims_held
    assert gateway.registry.get('worker-1') is None
    assert gateway.worker.port in gateway.registry._port_pool


@pytest.mark.parametrize('mode', ['synthesis', 'verification'])
@pytest.mark.parametrize('error', [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
def test_definite_unsent_failure_releases_only_reservation(gateway, mode, error):
    gateway.error = error
    with pytest.raises(RuntimeError):
        gateway.call(mode)
    assert gateway.calls == 1 and gateway.cleanups == 0
    assert gateway.worker.status == 'ready' and not gateway.native_active
    assert gateway.claims_held and gateway.worker.port not in gateway.registry._port_pool


@pytest.mark.parametrize('mode', ['synthesis', 'verification'])
def test_failed_stop_retains_exclusion_claims_and_port(gateway, mode):
    gateway.fail_stop = True
    with pytest.raises(SpeechResourceWaitError, match='cleanup is unconfirmed'):
        gateway.call(mode)
    assert gateway.calls == gateway.cleanups == 1
    assert gateway.native_active and gateway.claims_held and gateway.worker.status == 'dead'
    assert gateway.worker.port not in gateway.registry._port_pool
    assert gateway.registry.atomic_pick_and_mark_busy('kokoro', 'later') is None


@pytest.mark.parametrize('mode', ['synthesis', 'verification'])
@pytest.mark.parametrize('change', ['job', 'object', 'birth'])
def test_old_error_cannot_stop_changed_reservation(gateway, mode, change):
    def changed():
        if change == 'job':
            gateway.registry.mark_busy('worker-1', 'later-job')
        elif change == 'birth':
            gateway.worker.process_start_token = 'different-birth'
        else:
            gateway.registry.register(SimpleNamespace(**{**vars(gateway.worker), 'current_job': 'later-job'}))
    gateway.after_send = changed
    with pytest.raises(SpeechResourceWaitError, match='cleanup is unconfirmed'):
        gateway.call(mode)
    assert gateway.calls == 1 and gateway.cleanups == 0
    assert gateway.registry.get('worker-1').status == 'busy'
    assert gateway.claims_held and gateway.worker.port not in gateway.registry._port_pool


def test_cleanup_cannot_unregister_a_late_replacement(gateway):
    replacement = SimpleNamespace(**{**vars(gateway.worker), 'current_job': 'replacement', 'status': 'busy'})
    gateway.after_stop = lambda: gateway.registry.register(replacement)
    with pytest.raises(RuntimeError):
        gateway.call('synthesis')
    assert gateway.cleanups == 1 and gateway.registry.get('worker-1') is replacement
    assert gateway.worker.port not in gateway.registry._port_pool
