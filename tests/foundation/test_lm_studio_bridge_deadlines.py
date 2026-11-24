"""Cold bridge startup belongs to its caller's deadline and cancellation."""

from contextlib import asynccontextmanager
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.lm_studio import LMStudioManagement
from agent_rocko.lm_studio_lifecycle import _OwnedExecutor
from agent_rocko.lm_studio_transport import LMStudioWindowsBridge
from agent_rocko.model_provider import (
    ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest,
    ModelRoute, OpenAICompatibleModelAdapter,
)


@pytest.fixture
def cold_bridge(monkeypatch):
    from agent_rocko import lm_studio_transport as module

    clock = SimpleNamespace(now=100.0, cancel=None, cleanup_check=lambda: None)
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock.now)
    # CallWatch binds the real time.monotonic as a keyword default when model_call_watch is imported, so the patch
    # above never reaches it. The HTTP path judges the call by that watch against HTTPExecutionControl's deadline
    # (taken from the patched clock): give the watch the same fake clock, or it sees the deadline as long past.
    from agent_rocko import model_call_watch
    monkeypatch.setitem(model_call_watch.CallWatch.__init__.__kwdefaults__, 'clock', lambda: clock.now)
    children = []

    class Pipe:
        closed = False

        def fileno(self):
            return 99

        def close(self):
            self.closed = True

    class Process:
        def __init__(self, *args, **kwargs):
            self.stdin, self.stdout = Pipe(), Pipe()
            self.waited = False
            children.append(self)

        def poll(self):
            return None

        def wait(self, *, timeout):
            assert self.stdin.closed
            clock.cleanup_check()
            self.waited = True

    class Selector:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def register(self, *args):
            pass

        def select(self, timeout):
            clock.now += min(timeout, 0.01)
            if clock.cancel is not None:
                clock.cancel.set()
            return []

    class Probe:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def connect(self, *args):
            pass

        def getsockname(self):
            return ('172.23.240.2', 40000)

    real_read = Path.read_text
    monkeypatch.setattr(Path, 'read_text', lambda path, *args, **kwargs:
        'route' if path.as_posix() == '/proc/net/route' else real_read(path, *args, **kwargs))
    monkeypatch.setattr(module, 'wsl_default_route', lambda text: '172.23.240.1')
    monkeypatch.setattr(module, 'socket', SimpleNamespace(
        socket=lambda *args, **kwargs: Probe(),
        AF_INET=module.socket.AF_INET, SOCK_DGRAM=module.socket.SOCK_DGRAM))
    monkeypatch.setattr(module.subprocess, 'run', lambda *args, **kwargs:
        SimpleNamespace(stdout=b'C:\\portable\\windows_loopback_relay.py\n'))
    monkeypatch.setattr(module.subprocess, 'Popen', Process)
    monkeypatch.setattr(module, 'selectors', SimpleNamespace(
        DefaultSelector=Selector, EVENT_READ=module.selectors.EVENT_READ))
    monkeypatch.setattr(module.os, 'set_blocking', lambda *args: None)
    bridge = object.__new__(LMStudioWindowsBridge)
    bridge.python = Path('python.exe')
    bridge.target_port = 1234
    bridge._lock = threading.RLock()
    bridge._process = bridge._endpoint = None
    bridge._closed = False
    bridge.windows_pid = None
    return bridge, clock, children


def service_with_bridge(bridge):
    opened = []

    @asynccontextmanager
    async def factory(host):
        opened.append(host)
        yield object()

    return LMStudioManagement('http://127.0.0.1:1234', transport=bridge,
                              client_factory=factory), opened


def test_sdk_pre_cancelled_cold_bridge_starts_neither_helper_nor_client(cold_bridge):
    bridge, _clock, children = cold_bridge
    service, opened = service_with_bridge(bridge)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RuntimeError, match='cancelled'):
        service._run(lambda client: None, cancellation=cancel)
    assert not children and not opened


def test_cold_bridge_lock_wait_cannot_extend_callers_deadline(cold_bridge):
    bridge, clock, children = cold_bridge
    service, opened = service_with_bridge(bridge)

    class BusyLock:
        def acquire(self, *, timeout):
            clock.now += timeout
            return False

    bridge._lock = BusyLock()
    with pytest.raises(TimeoutError):
        service._run(lambda client: None, timeout=0.03)
    assert clock.now - 100 < 0.04
    assert not children and not opened


def test_elapsed_legacy_endpoint_time_still_counts_against_sdk_deadline(monkeypatch):
    from agent_rocko import lm_studio as module

    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock.now)

    def endpoint():
        clock.now += 0.05
        return 'http://127.0.0.1:1234'

    service, opened = service_with_bridge(SimpleNamespace(endpoint=endpoint))
    with pytest.raises(TimeoutError):
        service._run(lambda client: None, timeout=0.03)
    assert not opened


def test_unconfirmed_bridge_child_cannot_open_default_sdk_client_or_spawn_duplicate(cold_bridge):
    import subprocess

    bridge, clock, children = cold_bridge
    service, opened = service_with_bridge(bridge)

    def cleanup_unconfirmed():
        raise subprocess.TimeoutExpired('exact owned bridge', 25)

    clock.cleanup_check = cleanup_unconfirmed
    with pytest.raises(subprocess.TimeoutExpired):
        service._run(lambda client: None, timeout=0.03)
    assert len(children) == 1 and not children[0].waited
    assert bridge._process is children[0] and bridge._endpoint is None
    with pytest.raises(RuntimeError, match='cleanup required'):
        service._run(lambda client: None, timeout=0.03)
    assert len(children) == 1 and not opened
    assert bridge._process is children[0] and bridge._endpoint is None
    with pytest.raises(subprocess.TimeoutExpired):
        bridge.stop()
    assert not bridge._closed
    assert bridge._process is children[0]


@pytest.mark.parametrize('cancel', [False, True])
def test_sdk_cold_bridge_honors_deadline_and_holds_owned_slot_through_cleanup(cold_bridge, cancel):
    bridge, clock, children = cold_bridge
    service, opened = service_with_bridge(bridge)
    signal = threading.Event()
    if cancel:
        clock.cancel = signal
    from agent_rocko.route_call_line import RouteCallLine
    # _OwnedExecutor._with_instance also stamps the owner's idle clock and wakes the route's call line when it releases
    # the slot (lm_studio_lifecycle.py:1176, :1182); the owner stand-in carries both, as test_route_call_line's does.
    owner = SimpleNamespace(_state=threading.RLock(), _closing=False,
        _stop=threading.Event(), _active={}, _get=lambda key: {'state': 'ready'},
        _last_activity={}, route_line=RouteCallLine())
    clock.cleanup_check = lambda: owner._active['loaded'] == 1 or pytest.fail('slot released before child stop')
    adapter = SimpleNamespace(instance_id='loaded', route=object(), context_tokens=16384,
        measure_prompt_tokens=lambda request, **kwargs: service._run(lambda client: None, **kwargs))
    executor = _OwnedExecutor(owner, adapter)
    with pytest.raises(RuntimeError if cancel else TimeoutError):
        executor.measure_prompt_tokens(object(), timeout=0.03, cancellation=signal)
    assert clock.now - 100 < 0.05
    assert len(children) == 1 and children[0].waited
    assert bridge._process is None and bridge._endpoint is None
    assert not owner._active and not opened


@pytest.mark.parametrize('cancel', [False, True])
def test_http_cold_bridge_uses_original_control_and_stops_owned_child(cold_bridge, cancel):
    bridge, clock, children = cold_bridge
    signal = threading.Event()
    if cancel:
        clock.cancel = signal
    adapter = OpenAICompatibleModelAdapter(
        ModelRoute('lmstudio', 'http://127.0.0.1:1234/v1', 'loaded'),
        local_transport=bridge, timeout_seconds=0.1)
    with pytest.raises(ModelExecutionCancelled if cancel else ModelProviderError) as caught:
        adapter.execute(ModelRequest('cold', (ModelMessage('user', 'hello'),)), cancellation=signal)
    if not cancel:
        assert caught.value.code == 'timeout'
    assert clock.now - 100 < 0.15
    assert len(children) == 1 and children[0].waited
    assert bridge._process is None
