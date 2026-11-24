"""The fleet line on a real manager and its real status path, shared by every caller of `infer`."""
from dataclasses import replace
from types import SimpleNamespace
import threading
import time

import pytest

from agent_rocko import inference_model_fleet as fleet_module
from agent_rocko.inference_model_fleet import InferenceModelFleetGenerationChanged, InferenceModelFleetSlotBusy
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_route_selection import select_model_route
from .test_inference_model_fleet import (_composition, _configuration, _manager, _model_result, _port,
                                         _ready_record)

WAIT = 10


def _until(condition):
    deadline = time.monotonic() + WAIT
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


class _Route:
    def __init__(self, tmp_path, monkeypatch):
        self.configuration = configuration = replace(_configuration(_port()), capacity=1)
        self.manager = manager = _manager(tmp_path, _composition(tmp_path))
        self.record = record = _ready_record(configuration)
        record["launch_contract_sha256"] = "4" * 64
        process = SimpleNamespace(pid=42_424, process_start_token="linux-proc-startticks-42424")
        self.worker = worker = SimpleNamespace(generation=1, state="loaded", process=process)
        self.entered, self.release = threading.Semaphore(0), threading.Event()
        self.reads = 0
        owner = self

        class Adapter:
            def __init__(self, _route, *, timeout_seconds, context_tokens):
                pass

            def execute(self, request, *, cancellation=None, on_stream_event=None):
                owner.entered.release()
                assert owner.release.wait(WAIT)
                return _model_result(request)

        def get_record(_instance_id):
            self.reads += 1
            return record

        monkeypatch.setattr(manager, "_record_for_route", lambda _route_ref: record)
        monkeypatch.setattr(manager, "_get_record", get_record)
        monkeypatch.setattr(manager.worker_lifecycle, "get", lambda _component_id: self.worker)
        monkeypatch.setattr(manager.containment, "active", lambda *, component_id=None: (
            SimpleNamespace(pid=process.pid, process_start_token=process.process_start_token),))
        manager._supervisors[configuration.instance_id] = SimpleNamespace(
            status=lambda: {"healthy": True, "resource_lease": {"admitted": True}},
            resource_status=lambda: {"admitted": True},
            launch_identity=lambda *, generation: "4" * 64 if generation == 1 else None)
        monkeypatch.setattr(fleet_module, "OpenAICompatibleModelAdapter", Adapter)

    def call(self, name, **options):
        box = {}

        def run():
            try:
                box["result"] = self.manager.infer(self.configuration.route_ref,
                    ModelRequest(name, (ModelMessage("user", "respond"),), stream=False),
                    idempotency_scope=name, **options)
            except BaseException as error:
                box["error"] = error
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, box

    def status(self):
        return self.manager.status(self.configuration.instance_id, probe_health=False)


def test_full_route_waits_status_tells_the_truth_and_selection_keeps_it(tmp_path, monkeypatch):
    route = _Route(tmp_path, monkeypatch)
    first, _ = route.call("one", cancellation=threading.Event())
    assert route.entered.acquire(timeout=WAIT)
    second, box = route.call("two", cancellation=threading.Event())
    _until(lambda: route.status()["queued_invocation_count"] == 1)
    status = route.status()
    assert status["available_capacity"] == 0 and status["queueing_enabled"] is True
    assert status["capacity_state"] == "saturated"
    ref = route.configuration.route_ref
    chosen = select_model_route({"candidate_route_refs": [ref], "role": "worker", "minimum_context_tokens": 1024,
                                 "privacy": "local_only"},
        routes=[dict(route_ref=ref, provider_id="agent-rocko-local", model="local", privacy="local",
                     supported_roles=["worker"], context_tokens=65536)],
        statuses=[{**status, "request_context_tokens": 16384, "active_health": None}])
    assert chosen["selected_route_ref"] == ref and chosen["selected_waits_in_line"] is True
    route.release.set()
    first.join(WAIT), second.join(WAIT)
    assert box["result"].result.request_id == "two" and route.status()["queued_invocation_count"] == 0


def test_a_waiting_call_costs_no_status_reads(tmp_path, monkeypatch):
    route = _Route(tmp_path, monkeypatch)
    first, _ = route.call("one", cancellation=threading.Event())
    assert route.entered.acquire(timeout=WAIT)
    second, _ = route.call("two", cancellation=threading.Event())
    _until(lambda: route.manager.route_line.waiting(route.configuration.instance_id) == 1)
    before = route.reads
    time.sleep(0.8)
    assert route.reads == before
    route.release.set()
    first.join(WAIT), second.join(WAIT)


def test_a_route_that_goes_away_gives_its_waiter_the_real_refusal_at_once(tmp_path, monkeypatch):
    route = _Route(tmp_path, monkeypatch)
    first, _ = route.call("one", cancellation=threading.Event())
    assert route.entered.acquire(timeout=WAIT)
    second, box = route.call("two", cancellation=threading.Event())
    _until(lambda: route.manager.route_line.waiting(route.configuration.instance_id) == 1)
    route.worker = None  # The worker died while the call waited.
    route.manager._route_slots.pop(route.configuration.instance_id)
    route.manager.route_line.released()
    second.join(WAIT)
    assert not second.is_alive() and isinstance(box.get("error"), InferenceModelFleetGenerationChanged), box
    route.release.set()
    first.join(WAIT)


def test_a_removed_route_answers_ready_instead_of_raising(tmp_path, monkeypatch):
    route = _Route(tmp_path, monkeypatch)
    assert route.manager._route_has_slot("never-seen") is True


def test_with_nothing_to_stop_a_wait_the_refusal_stands(tmp_path, monkeypatch):
    route = _Route(tmp_path, monkeypatch)
    first, _ = route.call("one", cancellation=threading.Event())
    assert route.entered.acquire(timeout=WAIT)
    second, box = route.call("two")
    second.join(WAIT)
    assert isinstance(box.get("error"), InferenceModelFleetSlotBusy)
    route.release.set()
    first.join(WAIT)
