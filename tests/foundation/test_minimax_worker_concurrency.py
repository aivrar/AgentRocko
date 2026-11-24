"""Real private HTTP health stays responsive while model work is running."""
import importlib.util
import json
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest


def _worker(monkeypatch):
    root = Path(__file__).resolve().parents[2] / 'engines/omni/server'
    monkeypatch.syspath_prepend(str(root))
    spec = importlib.util.spec_from_file_location('minimax_worker_concurrency', root / 'minimax_music3_worker.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('action', ['load', 'generate'])
def test_health_and_refusals_do_not_wait_for_native_work(monkeypatch, action):
    worker = _worker(monkeypatch)
    entered, release = threading.Event(), threading.Event()
    calls, results = [], []

    class Runtime:
        def state(self):
            return {'model_loaded': action == 'generate'}

        def load(self, **_):
            calls.append('load')
            entered.set()
            assert release.wait(5)
            return {'model_loaded': True}

        def generate(self, _):
            calls.append('generate')
            entered.set()
            assert release.wait(5)
            return {'done': True}

        def unload(self):
            pytest.fail('A concurrent unload must never run')

    server = worker._Server(('127.0.0.1', 0), worker._Handler)
    server.runtime, server.token = Runtime(), 'test-token'
    def request(path, *, token='test-token', timeout=1):
        req = Request(f'http://127.0.0.1:{server.server_port}{path}',
                      data=None if path == '/health' else b'{}',
                      headers={'X-AR-Worker-Token': token})
        with urlopen(req, timeout=timeout) as response:
            return json.load(response)
    listener = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
    def run():
        try:
            results.append(request('/' + action, timeout=6))
        except Exception as error:
            results.append(error)
    pending = threading.Thread(target=run)
    listener.start()
    pending.start()
    try:
        assert entered.wait(2)
        assert request('/health')['status'] == 'ok'
        with pytest.raises(HTTPError) as invalid:
            request('/health', token='wrong')
        assert invalid.value.code == 401
        with pytest.raises(HTTPError) as busy:
            request('/unload')
        assert busy.value.code == 409
        assert json.load(busy.value)['error'] == 'worker_busy'
        assert calls == [action]
    finally:
        release.set()
        pending.join(7)
        server.shutdown()
        listener.join(2)
        server.server_close()
    assert not pending.is_alive() and not listener.is_alive()
    assert len(results) == 1 and isinstance(results[0], dict)


@pytest.mark.parametrize("error_type", [TimeoutError, BrokenPipeError])
def test_completed_effect_is_not_reclassified_when_response_write_fails(monkeypatch, error_type):
    from types import SimpleNamespace
    worker = _worker(monkeypatch)
    calls, statuses = [], []
    handler = object.__new__(worker._Handler)
    handler.server = SimpleNamespace(effect_lock=threading.Lock(), token="test-token",
                                     runtime=SimpleNamespace(generate=lambda _: calls.append("generated") or {"ok": True}))
    handler.headers = {"X-AR-Worker-Token": "test-token"}
    handler.path = "/generate"
    handler._body = lambda: {}
    handler.send_response = statuses.append
    handler.send_header = lambda *_: None
    handler.end_headers = lambda: None
    handler.wfile = SimpleNamespace(write=lambda _: (_ for _ in ()).throw(error_type("client gone")))
    handler._dispatch("POST")
    assert calls == ["generated"] and statuses == [200]
    assert handler.server.effect_lock.acquire(blocking=False)
    handler.server.effect_lock.release()


def test_worker_connection_limit_and_thread_start_failure_release_slots(monkeypatch):
    worker = _worker(monkeypatch)
    server = worker._Server(('127.0.0.1', 0), worker._Handler)
    closed = []
    monkeypatch.setattr(server, 'shutdown_request', lambda request: closed.append(request))
    monkeypatch.setattr(worker.ThreadingHTTPServer, 'process_request',
                        lambda *_: (_ for _ in ()).throw(RuntimeError('thread start failed')))
    try:
        with pytest.raises(RuntimeError, match='thread start failed'):
            server.process_request('first', ('127.0.0.1', 1))
        assert all(server._handler_slots.acquire(blocking=False) for _ in range(4))
        assert not server._handler_slots.acquire(blocking=False)
        server.process_request('excess', ('127.0.0.1', 2))
        assert closed == ['excess']
        for _ in range(4):
            server._handler_slots.release()
    finally:
        server.server_close()
