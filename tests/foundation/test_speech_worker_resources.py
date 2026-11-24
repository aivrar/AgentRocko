"""Resident models, load peaks and cleanup use the real shared broker."""
import ast
import contextlib
import functools
import gc
import logging
import os
import sqlite3
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import global_resource_broker as broker_module
from agent_rocko import speech_worker_resources as speech
from agent_rocko.global_resource_broker import GlobalResourceBroker, GlobalResourceLeaseRejected
from agent_rocko.process_identity import ProcessIdentityObservation
from agent_rocko.resource_contracts import ResourceBudget

GIB = 1024**3
GPU = "GPU-12345678-1234-1234-1234-123456789012"
WORKER = "whisper-" + "a" * 32


@pytest.fixture
def system(tmp_path, monkeypatch):
    def vector(ram, vram, cpu=0):
        from agent_rocko.resource_contracts import ResourceVector
        return ResourceVector(cpu, ram * GIB, 20 if cpu == 12000 else 1, 0, 0, {GPU: vram * GIB})
    budget = ResourceBudget(vector(32, 8, 12000), vector(2, 1, 2000), vector(1, 0, 1000))
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", budget)
    state = SimpleNamespace(pid=10101, birth="born-1", state="running", group_gone=False,
                            gateway=True, parent_pid=9001, parent_birth="gateway-1", parent_state="running")

    class LocalOs:
        name = "posix"
        environ = {}
        def getpid(self): return state.parent_pid if state.gateway else state.pid
        def getppid(self): return state.parent_pid if state.parent_state == "running" else 1
        def getpgid(self, pid): return self.getpid() if pid == 0 else pid
        def getsid(self, pid): return self.getpid() if pid == 0 else pid
        def __getattr__(self, key): return getattr(os, key)

    def observe(pid, *, observed_at_ns, require_live=False):
        if pid == state.parent_pid:
            return ProcessIdentityObservation(pid, state.parent_state, observed_at_ns, "fixture",
                state.parent_birth if state.parent_state == "running" else None)
        return ProcessIdentityObservation(pid, state.state, observed_at_ns, "fixture",
                                          state.birth if state.state == "running" else None)
    local_os = LocalOs()
    monkeypatch.setattr(broker_module, "os", local_os)
    monkeypatch.setattr(speech, "os", local_os)
    monkeypatch.setattr(broker_module, "observe_process_identity", observe)
    monkeypatch.setattr(speech, "observe_process_identity", observe)
    monkeypatch.setattr(broker_module, "_process_group_absent", lambda _: state.group_gone)
    monkeypatch.setattr(speech, "configured_broker", lambda: broker)
    monkeypatch.setattr(speech, "_gpu_key", lambda device: None if device == "cpu" else GPU)
    launch = speech.SpeechWorkerLaunch.prepare(WORKER, "cuda:0")
    local_os.environ.update(launch.environment())
    state.gateway = False
    owner = speech.SpeechWorkerResources.from_environment("whisper")
    try:
        yield SimpleNamespace(broker=broker, budget=budget, state=state, launch=launch, owner=owner,
                              environ=local_os.environ)
    finally:
        owner.stop_heartbeat()


def test_small_whisper_fits_8gb_and_cache_peaks_are_reserved_before_load(system):
    owner, broker = system.owner, system.broker
    first = speech.model_memory_estimate("whisper", 0, whisper_size="base")
    with owner.loading("base", ram=first[0], vram=first[1]):
        assert len(broker.active_leases()) == 2
        assert broker.model_load_phase(owner._models["base"]) is not None
    first_receipt = owner._models["base"]
    with owner.loading("small", ram=4*GIB, vram=2*GIB):
        assert broker.lease_view(first_receipt.lease_id).status == "active"
    # Keeping base + small while loading medium would exceed this GPU. The
    # old cache remains available and no model allocation callback is reached.
    reached = False
    with pytest.raises(speech.SpeechEffectDeferred) as refusal:
        with owner.loading("medium", ram=10*GIB, vram=5*GIB):
            reached = True
    assert refusal.value.as_detail()['native_effect_started'] is False
    assert refusal.value.as_detail()['worker_id'] == WORKER
    assert not reached and owner.failure is None
    assert len(broker.active_leases()) == 3
    owner.released("small")
    assert owner._retired  # reference eviction cannot spend another model's peak
    with pytest.raises(GlobalResourceLeaseRejected, match="Stop this idle worker"):
        with owner.loading("medium", ram=10*GIB, vram=5*GIB):
            pytest.fail("retained memory was silently reused")
    assert broker.lease_view(first_receipt.lease_id).status == "active"


def test_larger_model_cannot_overcommit_host_ram_even_on_cpu(system):
    owner = system.owner
    with owner.loading("a", ram=20*GIB, vram=GIB):
        pass
    with pytest.raises(GlobalResourceLeaseRejected):
        with owner.loading("b", ram=12*GIB, vram=GIB):
            pytest.fail("load began without enough host RAM")


def test_host_load_peak_can_differ_from_gpu_cache_envelope():
    assert speech.model_memory_estimate("voxtral", 20) == (25 * GIB, 20 * GIB)
    assert speech.model_memory_estimate("voxtral", 20, precision="fp16") == (25 * GIB, 20 * GIB)
    assert speech.model_memory_estimate("voxtral", 20, precision="fp32") == (50 * GIB, 40 * GIB)
    assert speech.model_memory_estimate("audex", 10) == (20 * GIB, 10 * GIB)


@pytest.mark.parametrize("invalid", [True, 0, -1, float("nan"), float("inf"), "20"])
def test_invalid_registry_host_estimate_is_refused(monkeypatch, invalid):
    monkeypatch.setitem(speech.TTS_ENGINES["voxtral"], "host_ram_gb", invalid)
    with pytest.raises(ValueError, match="host memory estimate"):
        speech.model_memory_estimate("voxtral", 20)


@pytest.mark.parametrize("observation", ["running", "inaccessible", "absent"])
def test_failed_load_keeps_gate_across_reopen_until_owner_and_group_absent(system, observation):
    owner, broker, state = system.owner, system.broker, system.state
    with pytest.raises(RuntimeError, match="partial allocation"):
        with owner.loading("failed", ram=2*GIB, vram=GIB):
            raise RuntimeError("partial allocation")
    receipt = owner._models["failed"]
    assert owner.failure and broker.model_load_phase(receipt)
    owner.released("failed")  # best-effort unload cannot declare failure clean
    reopened = GlobalResourceBroker(broker.database_path, system.budget)
    state.state = observation
    assert speech.recover_stopped_speech_resources(reopened, WORKER)
    assert reopened.model_load_phase(receipt)
    state.state, state.group_gone = "absent", True
    assert speech.recover_stopped_speech_resources(reopened, WORKER) == []
    assert reopened.active_leases() == ()
    assert reopened.model_load_phase(receipt) is None


def test_pre_effect_pressure_refusal_does_not_poison_worker_or_leave_a_gate(system):
    calls = []
    def pressure(request):
        calls.append(request)
        return "host_pressure_ram" if len(calls) == 3 else None
    system.broker.pressure_guard = pressure
    with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_ram"):
        with system.owner.loading("new", ram=2*GIB, vram=GIB):
            pytest.fail("pressure-refused load ran")
    assert system.owner.failure is None and not system.owner._models
    assert len(system.broker.active_leases()) == 1
    with system.owner.loading("new", ram=2*GIB, vram=GIB):
        pass


def test_renewal_covers_cached_models_and_expiry_does_not_free_living_worker(system):
    owner, broker = system.owner, system.broker
    with owner.loading("base", ram=2*GIB, vram=GIB):
        pass
    old_base, old_model = owner.base, owner._models["base"]
    owner.renew()
    assert owner.base.expires_at_ns > old_base.expires_at_ns
    assert owner._models["base"].expires_at_ns > old_model.expires_at_ns
    broker.recover_expired(now_ns=owner._models["base"].expires_at_ns+1)
    assert all(v.status == "cleanup_required" for v in broker.active_leases())
    assert speech.recover_stopped_speech_resources(broker, WORKER)
    system.state.state, system.state.group_gone = "absent", True
    assert speech.recover_stopped_speech_resources(broker, WORKER) == []


def test_heartbeat_recovers_brief_sqlite_busy_without_poisoning_resident_claims(system, monkeypatch):
    owner, broker = system.owner, system.broker
    owner.stop_heartbeat()
    owner._stop = threading.Event()
    with owner.loading("base", ram=2*GIB, vram=GIB):
        pass
    before = (owner.base.expires_at_ns, owner._models["base"].expires_at_ns)
    renew = broker.renew
    calls = []
    busy = sqlite3.OperationalError("database is locked")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    def once(**kwargs):
        calls.append(kwargs["lease_id"])
        if len(calls) == 1:
            raise busy
        return renew(**kwargs)
    monkeypatch.setattr(broker, "renew", once)
    owner._renew_heartbeat()
    assert owner.failure is None and len(calls) == 1
    assert (owner.base.expires_at_ns, owner._models["base"].expires_at_ns) == before
    owner._renew_heartbeat()
    assert owner.failure is None and len(calls) == 3
    assert owner.base.expires_at_ns > before[0]
    assert owner._models["base"].expires_at_ns > before[1]
    owner.before_effect()


@pytest.mark.parametrize("code,remaining_ns,attempts", [
    (sqlite3.SQLITE_BUSY, 1_000_000_000, 1),
    (sqlite3.SQLITE_LOCKED, 20_000_000_000, 1),
    (sqlite3.SQLITE_IOERR, 120_000_000_000, 1),
])
def test_heartbeat_retry_is_bounded_and_never_crosses_expiry_or_masks_io_failure(
        system, monkeypatch, code, remaining_ns, attempts):
    owner = system.owner
    owner.stop_heartbeat()
    owner._stop = threading.Event()
    now = owner.base.expires_at_ns - remaining_ns
    monkeypatch.setattr(speech.time, "time_ns", lambda: now)
    calls = []
    error = sqlite3.OperationalError("injected sqlite failure")
    error.sqlite_errorcode = code
    def fail(**kwargs):
        calls.append(kwargs)
        raise error
    monkeypatch.setattr(system.broker, "renew", fail)
    with pytest.raises(sqlite3.OperationalError) as raised:
        owner._renew_heartbeat()
    assert raised.value is error and len(calls) == attempts


def test_heartbeat_rechecks_gateway_ownership_on_next_busy_tick(system, monkeypatch):
    owner = system.owner
    owner.stop_heartbeat()
    class Ticks:
        def __init__(self): self.count = 0
        def wait(self, _):
            self.count += 1
            return self.count > 2
        def set(self): self.count = 3
    owner._stop = Ticks()
    error = sqlite3.OperationalError("database is locked")
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
    calls = []
    def fail(**kwargs):
        calls.append(kwargs)
        raise error
    checks = []
    def parent_gone():
        checks.append(True)
        if len(checks) > 1:
            raise RuntimeError("gateway ownership lost")
    monkeypatch.setattr(system.broker, "renew", fail)
    monkeypatch.setattr(owner, "_check_parent", parent_gone)
    owner._heartbeat()
    assert len(calls) == 1 and len(checks) == 2 and owner.failure


def test_real_sqlite_exclusive_lock_defers_ticks_then_renews_resident_leases(system):
    owner, broker = system.owner, system.broker
    owner.stop_heartbeat()
    owner._stop = threading.Event()
    broker.busy_timeout_ms = 20
    with owner.loading("base", ram=2*GIB, vram=GIB):
        pass
    before = owner._models["base"].expires_at_ns
    blocker = sqlite3.connect(broker.database_path, isolation_level=None)
    try:
        blocker.execute("BEGIN EXCLUSIVE")
        owner._renew_heartbeat()
        owner._renew_heartbeat()
        assert owner.failure is None and owner._models["base"].expires_at_ns == before
        with pytest.raises(speech.SpeechEffectDeferred) as deferred:
            owner.before_effect()
        assert deferred.value.as_detail()["native_effect_started"] is False
        assert deferred.value.reason == "broker_busy" and owner.failure is None
        blocker.execute("ROLLBACK")
    finally:
        blocker.close()
    owner._renew_heartbeat()
    assert owner._models["base"].expires_at_ns > before
    owner.before_effect()


def test_recycled_original_session_leader_proves_old_group_gone(system):
    with system.owner.loading("base", ram=2*GIB, vram=GIB):
        pass
    system.state.birth = "new-occupant"
    # The group with this recycled leader number belongs to a new session.
    assert not system.state.group_gone
    assert speech.recover_stopped_speech_resources(system.broker, WORKER) == []


def test_missing_or_wrong_launch_ticket_is_refused_before_torch(system):
    system.environ.clear()
    with pytest.raises(RuntimeError, match="parent resource ticket"):
        speech.SpeechWorkerResources.from_environment("whisper")
    system.environ.update(system.launch.environment())
    with pytest.raises(RuntimeError, match="does not match"):
        speech.SpeechWorkerResources.from_environment("kokoro")


def test_living_owners_are_not_reaped_and_exclusions_are_exact(system):
    assert speech.recover_stopped_speech_resources(system.broker, exclude_worker_ids={WORKER}) == []
    assert speech.recover_stopped_speech_resources(system.broker, WORKER) == [system.owner.base.lease_id]
    system.state.state, system.state.group_gone = "absent", True
    system.launch.stopped()
    assert system.broker.active_leases() == ()


def test_no_spawn_releases_ticket_and_allocates_no_process(system):
    other = speech.SpeechWorkerLaunch.prepare("kokoro-" + "b"*32, "cpu")
    other.not_spawned()
    assert system.broker.lease_view(other.receipt.lease_id).status == "released"
    assert len(system.broker.active_leases()) == 1


def worker_functions(owner, monkeypatch):
    """Real worker cache/locks, real broker; only Torch/Whisper allocations fake."""
    tree = ast.parse(Path("engines/tts_server/server/tts_worker.py").read_bytes())
    names = {"_serialized_worker", "_load_whisper_with_resources", "_release_model_resources",
             "_get_whisper_model", "transcribe", "api_whisper_unload"}
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    for node in functions:
        node.decorator_list = [d for d in node.decorator_list if isinstance(d, ast.Name)]
    calls = []
    def loader(path, device):
        calls.append(path)
        return SimpleNamespace(transcribe=lambda *a, **kw: {"text": "good"})
    # Allocation is fake here; the precision helper has separate numerical and
    # ordering coverage. Keep real worker locks and broker claims under test.
    monkeypatch.setattr('agent_rocko.speech_precision.load_local_whisper', loader)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(
        available_models=lambda: ["tiny", "base", "small", "large"], load_model=loader))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(
        is_available=lambda: True, synchronize=lambda: None, empty_cache=lambda: None,
        mem_get_info=lambda: (8*GIB, 8*GIB))))
    ns = dict(_resources=owner, _model_obj={}, _loaded=True, _model_name="whisper", _device="cuda:0",
              _whisper_access_times={}, _load_lock=threading.Lock(), _worker_use_lock=threading.RLock(),
              gc=gc, time=time, functools=functools, contextlib=contextlib,
              logger=logging.getLogger(__name__), model_memory_estimate=speech.model_memory_estimate,
              require_observed_runtime_content=lambda _: None, whisper_model_path=lambda x: x + ".pt",
              get_asr_backend=lambda size: None)
    exec(compile(ast.Module(body=functions, type_ignores=[]), "real-worker-cache", "exec"), ns)
    return ns, calls


def test_real_whisper_cache_preserves_existing_models_on_refusal_then_frees_eviction(system, monkeypatch):
    ns, calls = worker_functions(system.owner, monkeypatch)
    ns["transcribe"]("a.wav", "base")
    ns["transcribe"]("b.wav", "small")
    with pytest.raises(GlobalResourceLeaseRejected):
        ns["transcribe"]("c.wav", "large")
    assert calls == ["base.pt", "small.pt"]
    assert sorted(ns["_model_obj"]) == ["base", "small"]
    ns["transcribe"]("c.wav", "tiny")
    assert sorted(ns["_model_obj"]) == ["small", "tiny"]
    assert sorted(system.owner._models) == ["whisper:small", "whisper:tiny"]
    ns["api_whisper_unload"]("small")
    assert sorted(system.owner._models) == ["whisper:tiny"]


def test_cache_unload_waits_until_inference_releases_model_reference(system, monkeypatch):
    ns, _ = worker_functions(system.owner, monkeypatch)
    model = ns["_get_whisper_model"]("base")
    entered, finish, unloaded = threading.Event(), threading.Event(), threading.Event()
    def transcribe(*args, **kwargs):
        entered.set()
        assert finish.wait(3)
        return {"text": "good"}
    model.transcribe = transcribe
    errors = []
    def call():
        try:
            ns["transcribe"]("a.wav", "base")
        except BaseException as e:
            errors.append(e)
    def unload():
        try:
            ns["api_whisper_unload"]("base")
            unloaded.set()
        except BaseException as e:
            errors.append(e)
    reader, remover = threading.Thread(target=call), threading.Thread(target=unload)
    reader.start()
    assert entered.wait(3)
    remover.start()
    assert not unloaded.wait(.05)
    assert "whisper:base" in system.owner._models
    finish.set()
    reader.join(3)
    remover.join(3)
    assert not reader.is_alive() and not remover.is_alive() and not errors
    assert unloaded.is_set() and not system.owner._models


def test_eviction_retains_residual_until_exact_worker_stop(system):
    owner = system.owner
    with owner.loading("base", ram=2*GIB, vram=GIB):
        pass
    receipt = owner._models["base"]
    owner.released("base")
    assert system.broker.lease_view(receipt.lease_id).status == "active"
    assert receipt.lease_id in owner._retired
    owner.renew()
    assert system.broker.lease_view(receipt.lease_id).status == "active"
    system.state.state, system.state.group_gone = "absent", True
    system.launch.stopped()
    assert system.broker.lease_view(receipt.lease_id).status == "released"


def test_expired_model_claim_blocks_work_even_when_base_is_current(system):
    owner, broker = system.owner, system.broker
    with owner.loading("base", ram=2*GIB, vram=GIB):
        pass
    receipt = owner._models["base"]
    owner.base = broker.renew(
        lease_id=owner.base.lease_id, fencing_token=owner.base.fencing_token,
        owner_instance_id=owner.base.request.owner_instance_id,
        now_ns=time.time_ns(), lease_duration_ns=300_000_000_000)
    broker.recover_expired(now_ns=receipt.expires_at_ns+1)
    assert broker.lease_view(owner.base.lease_id).status == "active"
    with pytest.raises(GlobalResourceLeaseRejected, match="resident memory ownership"):
        owner.before_effect()
    assert broker.lease_view(receipt.lease_id).status == "cleanup_required"


