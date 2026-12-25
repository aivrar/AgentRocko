"""Tests for OrchestratorFabric.transcript() single-flight coalescing, head-keyed cache, and first_chat_available short-circuit."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import nullcontext
from types import SimpleNamespace
import threading

from agent_rocko.contract_spine.session import SessionIdentity
from agent_rocko.orchestrator_fabric import OrchestratorFabric


def _fake_event(sequence: int, event_type: str, correlation_id: str, payload: dict):
    return SimpleNamespace(
        sequence=sequence,
        event_type=event_type,
        correlation_id=correlation_id,
        payload=payload,
        occurred_at_ns=1_000_000_000 + sequence,
    )


def _make_stub_fabric(*, status: str = "completed", slow_gate: threading.Event | None = None):
    fabric = OrchestratorFabric.__new__(OrchestratorFabric)
    fabric._transcript_cache_lock = threading.Lock()
    fabric._transcript_cache = OrderedDict()
    fabric._transcript_inflight = {}
    fabric.follow_up_suggestions = None

    state = {
        "seq": 10,
        "hash": "a" * 64,
        "corr_reads": 0,
        "first_chat_calls": 0,
    }
    capsule = SimpleNamespace(
        capsule_id="rocko",
        session=SessionIdentity(
            schema_version=1,
            service_id="agent_rocko",
            build_id="build-test",
            instance_id="instance-test",
            session_id="capsule-rocko",
        ),
        model_route_ref="model-route:cli/antigravity-model-0a3f9f11eef9991b655db403",
    )
    fabric._chat_capsule = lambda cid: capsule
    fabric.chat_setup_message = lambda _cap: None

    def first_chat_available():
        state["first_chat_calls"] += 1
        return False

    fabric.first_chat_available = first_chat_available

    user_ev = _fake_event(9, "chat.user.message", "req-1", {"content": "hello"})
    asst_ev = _fake_event(10, "chat.assistant.message", "req-1", {"content": "hi"})

    def read_stream_head(_sid):
        return (state["seq"], state["hash"])

    def read_stream_events_by_type(_sid, event_type, **kwargs):
        if event_type != "chat.user.message":
            return ()
        if kwargs.get("after_sequence") is not None and kwargs["after_sequence"] >= 9:
            return ()
        if kwargs.get("before_sequence") is not None and kwargs["before_sequence"] <= 9:
            return ()
        return (user_ev,)

    def read_correlations(_sid, ids, **_kwargs):
        state["corr_reads"] += 1
        if slow_gate is not None:
            slow_gate.wait(timeout=2.0)
        return {cid: (user_ev, asst_ev) for cid in ids}

    fabric.event_store = SimpleNamespace(
        read_snapshot=lambda: nullcontext(),
        read_stream_head=read_stream_head,
        read_stream_events_by_type=read_stream_events_by_type,
        read_correlations=read_correlations,
    )

    def project_chat_turn(_cap, _events):
        return {
            "request_id": "req-1",
            "status": status,
            "first_sequence": 9,
            "user": {"sequence": 9, "content": "hello"},
            "assistant": {"sequence": 10, "content": "hi"},
        }

    fabric._project_chat_turn = project_chat_turn
    return fabric, state


def test_transcript_short_circuits_first_chat_available_and_caches_immutable_head():
    fabric, state = _make_stub_fabric(status="completed")

    first = fabric.transcript(capsule_id="rocko", limit=50)
    assert first["first_chat_available"] is False
    assert state["first_chat_calls"] == 0, "user turn already proves first_chat_available is False"
    assert state["corr_reads"] == 1

    # Mutating caller's result must not corrupt the cached copy.
    first["turns"][0]["user"]["content"] = "mutated"

    second = fabric.transcript(capsule_id="rocko", limit=50)
    assert state["corr_reads"] == 1, "unchanged head must serve from cache"
    assert second["turns"][0]["user"]["content"] == "hello"

    # Advancing stream head invalidates the cache immediately.
    state["seq"] = 11
    state["hash"] = "b" * 64
    third = fabric.transcript(capsule_id="rocko", limit=50)
    assert state["corr_reads"] == 2
    assert third["stream_sequence"] == 11


def test_transcript_singleflight_coalesces_concurrent_identical_reads():
    gate = threading.Event()
    fabric, state = _make_stub_fabric(status="completed", slow_gate=gate)
    results: list[dict] = []
    errors: list[BaseException] = []

    def worker():
        try:
            results.append(fabric.transcript(capsule_id="rocko", limit=50))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    # Let all 4 threads enter transcript() while the leader is inside read_correlations.
    threading.Event().wait(0.15)
    gate.set()
    for t in threads:
        t.join(timeout=5.0)

    assert not errors
    assert len(results) == 4
    assert state["corr_reads"] == 1, "4 concurrent identical cold-boot reads must coalesce into 1 disk read"


def test_transcript_does_not_cache_waiting_approval_pages():
    fabric, state = _make_stub_fabric(status="waiting_approval")

    fabric.transcript(capsule_id="rocko", limit=50)
    fabric.transcript(capsule_id="rocko", limit=50)
    assert state["corr_reads"] == 2, "mutable waiting_approval pages must never be cached"


def test_transcript_persistent_disk_tail_cache_survives_cold_restart(tmp_path):
    fabric1, state1 = _make_stub_fabric(status="completed")
    fabric1.state_root = tmp_path

    # Warm the disk cache in process 1.
    page1 = fabric1.transcript(capsule_id="rocko", limit=50)
    assert state1["corr_reads"] == 1
    assert page1["turns"][0]["user"]["content"] == "hello"

    # Simulate a cold restart with an empty in-memory cache pointing at the same state_root.
    fabric2, state2 = _make_stub_fabric(status="completed")
    fabric2.state_root = tmp_path
    page2 = fabric2.transcript(capsule_id="rocko", limit=50)
    assert state2["corr_reads"] == 0, "cold restart with matching head hash must serve from disk tail cache"
    assert page2["turns"][0]["user"]["content"] == "hello"

    # Advancing the stream head invalidates the disk cache immediately.
    state2["seq"] = 11
    state2["hash"] = "b" * 64
    page3 = fabric2.transcript(capsule_id="rocko", limit=50)
    assert state2["corr_reads"] == 1
    assert page3["stream_sequence"] == 11

    # Corrupt cache file falls back cleanly to SQLite without error.
    cache_files = list((tmp_path / "harness" / "transcript-tail-cache").glob("*.json"))
    assert cache_files
    cache_files[0].write_text("{corrupt", encoding="utf-8")
    fabric3, state3 = _make_stub_fabric(status="completed")
    fabric3.state_root = tmp_path
    state3["seq"] = 11
    state3["hash"] = "b" * 64
    page4 = fabric3.transcript(capsule_id="rocko", limit=50)
    assert state3["corr_reads"] == 1
    assert page4["stream_sequence"] == 11
