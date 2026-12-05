"""Heavy post-boot background scans wait for AR to serve and yield to foreground chat turns."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import self_index_monitor as monitor_module
from agent_rocko.implementation_graph import ImplementationGraphBusy
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.self_index_monitor import SelfIndexMonitor
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _accepted, _requested, _stop
from .test_workflow_message_start import TRIGGER, message


class _Graph:
    def __init__(self):
        self.state_provider = None
        self.watch_publication = None
        self.opened = threading.Event()

    def ensure_open(self):
        self.opened.set()


@pytest.fixture
def index(monkeypatch):
    # on_demand: a pass only opens the index; no refresh work in these tests.
    monkeypatch.setattr(monitor_module, 'live_env', lambda *_args: 'on_demand')
    active = threading.Event()
    fabric = SimpleNamespace(implementation_graph=_Graph(), has_active_chat=active.is_set)
    monitor = SelfIndexMonitor(fabric, post_serve_delay=0.3)
    monitor.interval = 0.05
    yield monitor, fabric.implementation_graph, active
    monitor.stop()


@pytest.mark.parametrize('serve_first', [False, True])
def test_held_index_opens_only_after_serving_and_its_settle(index, serve_first):
    monitor, graph, _ = index
    monitor.hold(fallback_seconds=30)
    if serve_first:
        monitor.serving()
        began = time.monotonic()
        monitor.start()
    else:
        monitor.start()
        assert not graph.opened.wait(0.4)
        began = time.monotonic()
        monitor.serving()
    assert graph.opened.wait(5)
    assert time.monotonic() - began >= 0.25


def test_held_index_wakes_after_explicit_refresh_releases_lock(index, monkeypatch):
    monitor, graph, _ = index
    monitor.post_serve_delay = 30
    monitor.hold(fallback_seconds=30)
    wake = monitor.wake

    # Probe from a different thread because the refresh lock is reentrant.
    lock_available = []

    def probe_lock():
        acquired = monitor.refresh_lock.acquire(blocking=False)
        lock_available.append(acquired)
        if acquired:
            monitor.refresh_lock.release()

    def wake_after_refresh():
        thread = threading.Thread(target=probe_lock)
        thread.start()
        thread.join()
        wake()

    monkeypatch.setattr(monitor, 'wake', wake_after_refresh)
    monitor.start()
    assert not graph.opened.wait(0.2)
    with monitor.refresh():
        assert not graph.opened.is_set()
    assert lock_available == [True]
    assert graph.opened.wait(2)


def test_explicit_refresh_can_join_a_background_index_open(index, monkeypatch):
    monitor, graph, _ = index
    monitor.post_serve_delay = 0
    monitor.hold()
    monitor.serving()
    opening = threading.Event()
    release = threading.Event()
    graph_lock = threading.Lock()
    refresh_started = threading.Event()
    finished = threading.Event()
    errors = []

    def ensure_open():
        if not graph_lock.acquire(blocking=False):
            raise ImplementationGraphBusy('test index is opening')
        try:
            if threading.current_thread() is monitor.worker:
                opening.set()
                release.wait(5)
        finally:
            graph_lock.release()

    def refresh():
        try:
            refresh_started.set()
            with monitor.refresh():
                graph.ensure_open()
        except Exception as error:
            errors.append(error)
        finally:
            finished.set()

    monkeypatch.setattr(graph, 'ensure_open', ensure_open)
    monitor.start()
    thread = threading.Thread(target=refresh)
    try:
        assert opening.wait(5)
        thread.start()
        assert refresh_started.wait(2)
        assert not finished.wait(0.2)
    finally:
        release.set()
        if thread.ident is not None:
            thread.join(5)
    assert finished.is_set() and not errors


def test_held_index_fallback_ends_the_hold_without_serving(index):
    monitor, graph, _ = index
    monitor.post_serve_delay = 0
    monitor.hold(fallback_seconds=0.3)
    monitor.start()
    assert graph.opened.wait(3)


def test_stop_is_instant_while_held_or_yielding(index):
    monitor, graph, active = index
    active.set()
    monitor.hold(fallback_seconds=60)
    monitor.start()
    began = time.monotonic()
    assert monitor.stop() == {'self_index_stopped': True}
    assert time.monotonic() - began < 1
    assert not graph.opened.is_set()


def test_background_pass_yields_to_a_running_chat_turn(index):
    monitor, graph, active = index
    active.set()
    monitor.post_serve_delay = 0
    monitor.hold()
    monitor.serving()
    monitor.start()
    assert not graph.opened.wait(0.4)
    active.clear()
    assert graph.opened.wait(3)


def test_chat_yield_is_bounded(index):
    monitor, graph, active = index
    monitor.chat_yield_seconds = 0.3
    active.set()
    monitor.post_serve_delay = 0
    monitor.hold()
    monitor.serving()
    began = time.monotonic()
    monitor.start()
    assert graph.opened.wait(3)
    assert time.monotonic() - began >= 0.25


def test_unheld_monitor_starts_its_pass_at_once(index):
    monitor, graph, active = index
    active.set()
    monitor.post_serve_delay = 30  # Applies only after a hold.
    monitor.start()
    assert graph.opened.wait(1)


def _pages(monkeypatch, runtime):
    calls = []
    original = runtime._directory_page

    def page(*args, **kwargs):
        calls.append(time.monotonic())
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime, '_directory_page', page)
    return calls


def test_held_dispatcher_scans_history_only_after_serving(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    _requested(scenario, scenario.workflow_id)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    pages = _pages(monkeypatch, runtime)
    runtime.hold(fallback_seconds=30)
    try:
        runtime.start()
        time.sleep(0.4)
        assert not pages and runtime.completion(scenario.workflow_id) is None
        runtime.serving()
        _accepted(runtime, scenario.workflow_id)
        assert pages
        _stop(runtime)
    finally:
        runtime.stop(timeout_seconds=10)


def test_held_dispatcher_launches_new_submissions_and_stops_at_once(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    pages = _pages(monkeypatch, runtime)
    runtime.hold(fallback_seconds=60)
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'fresh-run')
        _accepted(runtime, scenario.workflow_id)
        assert not pages
        began = time.monotonic()
        _stop(runtime)
        assert time.monotonic() - began < 5
    finally:
        runtime.stop(timeout_seconds=10)


def test_first_scan_yields_to_chat_while_new_submissions_still_launch(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    historical = scenario.workflow_id
    _requested(scenario, historical)
    scenario.workflow_id = 'fresh-during-chat'
    scenario.create()
    fresh = scenario.workflow_id
    active = threading.Event()
    active.set()
    monkeypatch.setattr(scenario.controller.fabric, 'has_active_chat', active.is_set, raising=False)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    pages = _pages(monkeypatch, runtime)
    runtime.hold()
    runtime.serving()
    try:
        runtime.start()
        time.sleep(0.4)
        assert not pages and runtime.completion(historical) is None
        runtime.submit(fresh, 'fresh-run')
        _accepted(runtime, fresh)
        assert not pages and runtime.completion(historical) is None
        active.clear()
        _accepted(runtime, historical)
        assert pages
        _stop(runtime)
    finally:
        runtime.stop(timeout_seconds=10)


def test_unheld_dispatcher_scans_during_active_chat(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    _requested(scenario, scenario.workflow_id)
    monkeypatch.setattr(scenario.fabric, 'has_active_chat', lambda: True, raising=False)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    page_started = threading.Event()
    original = runtime._directory_page

    def page(*args, **kwargs):
        page_started.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime, '_directory_page', page)
    try:
        runtime.start()
        assert page_started.wait(2)
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('trigger', ['time', 'message'])
def test_deferred_fresh_work_dispatches_during_chat_yield(tmp_path, monkeypatch, trigger):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    monkeypatch.setattr(scenario.fabric, 'has_active_chat', lambda: True, raising=False)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    runtime.hold()
    runtime.serving()
    pages = _pages(monkeypatch, runtime)
    dispatched = threading.Event()
    original = runtime._eligible
    checked = threading.Event()

    def eligible(workflow_id, **kwargs):
        result = original(workflow_id, **kwargs)
        if not result:
            checked.set()
        return result

    monkeypatch.setattr(runtime, '_eligible', eligible)
    monkeypatch.setattr(runtime, '_worker', lambda *_args: dispatched.set())
    try:
        runtime.start()
        condition = ({'not_before_at_ms': time.time_ns() // 1_000_000 + 2000} if trigger == 'time'
                     else {'wait_for_message': TRIGGER})
        runtime.submit(scenario.workflow_id, 'deferred-run', **condition)
        assert checked.wait(2)
        assert not dispatched.is_set()
        if trigger == 'message':
            message(scenario)
        assert dispatched.wait(4)
        assert not pages
    finally:
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('arrival', ['before_page', 'during_entry'])
def test_dispatcher_launches_fresh_work_before_next_historical_read(tmp_path, monkeypatch, arrival):
    scenario = _Scenario(tmp_path, mode='approved')
    for workflow_id in ('historical-one', 'historical-two', 'fresh'):
        scenario.workflow_id = workflow_id
        scenario.create()
        if workflow_id != 'fresh':
            _requested(scenario, workflow_id)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    runtime.hold()
    runtime.serving()
    reached = threading.Event()
    release = threading.Event()
    verified = threading.Event()
    entry_count = 0
    fresh_active = []
    original_page = runtime._directory_page
    original_item = runtime._directory_item

    def before_scan():
        if not reached.is_set():
            reached.set()
            release.wait(5)
        return False

    def verify_launch():
        fresh_active.append('fresh' in runtime.snapshot()['active_workflows'])
        verified.set()

    def page(*args, **kwargs):
        if not verified.is_set():
            verify_launch()
        return original_page(*args, **kwargs)

    def item(*args, **kwargs):
        nonlocal entry_count
        entry_count += 1
        if entry_count == 1:
            reached.set()
            release.wait(5)
        elif entry_count == 2:
            verify_launch()
        return original_item(*args, **kwargs)

    finished = threading.Event()
    monkeypatch.setattr(runtime, '_worker', lambda *_args: finished.wait(10))
    if arrival == 'before_page':
        monkeypatch.setattr(runtime, '_chat_active', before_scan)
        monkeypatch.setattr(runtime, '_directory_page', page)
    else:
        monkeypatch.setattr(runtime, '_directory_item', item)
    try:
        runtime.start()
        assert reached.wait(5)
        runtime.submit('fresh', 'fresh-run')
        release.set()
        assert verified.wait(5)
        assert fresh_active == [True]
    finally:
        release.set()
        finished.set()
        runtime.stop(timeout_seconds=10)


def test_fresh_submission_keeps_dispatch_path_when_scan_queue_is_full(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)
    reached = threading.Event()
    release = threading.Event()
    dispatched = threading.Event()
    runtime.hold()
    original = runtime._launch_pending

    def launch(*args, **kwargs):
        reached.set()
        release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime, '_launch_pending', launch)
    monkeypatch.setattr(runtime, '_worker', lambda key, _job: dispatched.set() if key == scenario.workflow_id else None)
    original_eligible = runtime._eligible
    monkeypatch.setattr(runtime, '_eligible', lambda key, **kwargs:
                        key == scenario.workflow_id and original_eligible(key, **kwargs))
    try:
        runtime.start()
        assert reached.wait(5)
        for index in range(32):
            runtime._enqueue(f'historical-{index}', directory_head=(1, 'hash'))
        assert runtime.snapshot()['pending_count'] == 32
        runtime.submit(scenario.workflow_id, 'fresh-run')
        release.set()
        assert dispatched.wait(5)
    finally:
        release.set()
        runtime.stop(timeout_seconds=10)
