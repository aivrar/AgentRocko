"""Pressure deferrals preserve reservations, replay and cleanup access."""
import sqlite3
import threading

import pytest

from agent_rocko import host_resource_pressure as pressure
from agent_rocko.global_resource_broker import GlobalResourceBroker
from tests.foundation.test_global_resource_broker import _budget, _request, _vector


def sample(busy=.1,ram=4*1024**3):
    return {"cpu_busy_fraction":busy,"ram_headroom_bytes":ram,
            "cpu_limiting_domain":"windows","ram_limiting_domain":"linux",
            "collection_started_monotonic":pressure.time.monotonic()}


def heavy_request(**changes):
    return _request("heavy", resources=_vector(cpu=1000, ram=1024**3,
        vram=changes.pop("vram", {})), **changes)


@pytest.mark.parametrize("busy,ram,gpu,expected", [
    (.9,4*1024**3,{},"cpu"),
    (.1,100,{},"ram"),
    (.1,4*1024**3,{"GPU-a":100},"vram"),
])
def test_live_pressure_refuses_new_batch_work(busy,ram,gpu,expected):
    guard=pressure.HostResourcePressureGuard(
        host_observer=lambda:sample(busy,ram),
        gpu_observer=lambda:gpu)
    request=heavy_request(vram={"GPU-a":1024} if expected=="vram" else {})
    assert guard(request).startswith("host_pressure_"+expected)


def test_unknown_host_is_not_healthy_and_recovery_never_needs_a_probe():
    def missing():
        raise RuntimeError("host missing")
    guard=pressure.HostResourcePressureGuard(host_observer=missing)
    assert guard(heavy_request()).startswith("host_pressure_unknown")
    assert guard(heavy_request(admission_class="recovery")) is None
    assert guard(heavy_request(admission_class="interactive")) is None
    assert guard(_request("small")) is None


@pytest.mark.parametrize("cpu,ram,held", [
    (500, 256 * 1024 ** 2, False),
    (500, 512 * 1024 ** 2, False),
    (500, 512 * 1024 ** 2 + 1, True),
    (1000, 256 * 1024 ** 2, True),
])
def test_small_work_does_not_wait_on_this_machine(cpu, ram, held):
    guard = pressure.HostResourcePressureGuard(host_observer=lambda: sample(.95))
    reason = guard(_request("small", resources=_vector(cpu=cpu, ram=ram)))
    assert reason.startswith("host_pressure_cpu") if held else reason is None


def test_observers_do_not_fan_out_under_concurrent_admission():
    # Wave 5: a concurrent admission waits boundedly for the running collection
    # and then takes its own fresh sample instead of failing fast.
    entered, finish=threading.Event(),threading.Event()
    active, peak, lock=[0], [0], threading.Lock()
    def counted(inner):
        def read():
            with lock:
                active[0]+=1; peak[0]=max(peak[0], active[0])
            try:
                return inner()
            finally:
                with lock:
                    active[0]-=1
        return read
    def first_read():
        entered.set()
        assert finish.wait(2)
        return sample()
    first=pressure.HostResourcePressureGuard(host_observer=counted(first_read))
    second=pressure.HostResourcePressureGuard(host_observer=counted(sample))
    result=[]
    worker=threading.Thread(target=lambda:result.append(first(heavy_request())))
    worker.start()
    try:
        assert entered.wait(2)
        threading.Timer(0.2, finish.set).start()
        assert second(heavy_request()) is None
    finally:
        finish.set()
        worker.join(2)
    assert result==[None] and not worker.is_alive() and peak[0]==1


def test_sampling_wait_is_bounded(monkeypatch):
    monkeypatch.setattr(pressure, "_SAMPLING_WAIT_SECONDS", 0.1)
    guard=pressure.HostResourcePressureGuard(host_observer=lambda:pytest.fail("probe fanned out"))
    assert pressure._SAMPLING_LOCK.acquire(timeout=1)
    try:
        assert guard(heavy_request()).startswith("host_pressure_sampling")
    finally:
        pressure._SAMPLING_LOCK.release()


def test_deferred_request_can_retry_and_existing_lease_never_resamples(tmp_path):
    reason=["host_pressure_cpu: wait"]
    calls=[]
    def guard(request):
        calls.append(request.request_id)
        return reason[0]
    broker=GlobalResourceBroker(tmp_path/"broker.sqlite3",_budget(),pressure_guard=guard)
    request=_request("retry")
    assert not broker.admit(request,now_ns=100).admitted
    assert broker.snapshot()["active_count"]==0
    reason[0]=None
    accepted=broker.admit(request,now_ns=100)
    assert accepted.admitted and accepted.receipt
    reason[0]="host_pressure_ram: wait"
    replay=broker.admit(request,now_ns=101)
    assert replay.admitted and replay.receipt==accepted.receipt
    assert calls==["retry","retry"]
    broker.release(lease_id=accepted.receipt.lease_id,fencing_token=accepted.receipt.fencing_token,
        owner_instance_id=request.owner_instance_id,operation_id=request.operation_id,now_ns=102,reason="done")
    assert broker.snapshot()["active_count"]==0


def test_host_probe_runs_without_holding_the_broker_write_lock(tmp_path):
    path=tmp_path/"broker.sqlite3"
    def guard(_):
        with sqlite3.connect(path,timeout=.05) as other:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
        return None
    broker=GlobalResourceBroker(path,_budget(),pressure_guard=guard)
    assert broker.admit(_request("unlocked"),now_ns=100).admitted


def test_windows_host_payload_is_strict():
    good={"ram_total_bytes":8*1024**3,"ram_available_bytes":4*1024**3,"cpu_busy_fraction":.25}
    assert pressure._checked_host(good)==good
    for field,value in (("cpu_busy_fraction",float("nan")),("ram_total_bytes",True),
                        ("ram_available_bytes",9*1024**3)):
        with pytest.raises(ValueError):
            pressure._checked_host({**good,field:value})


def test_wsl_uses_windows_pressure_not_only_guest_free_ram(monkeypatch):
    import io
    from types import SimpleNamespace
    rows=iter([
        SimpleNamespace(cpu_total_seconds=100,cpu_idle_seconds=50),
        SimpleNamespace(cpu_total_seconds=101,cpu_idle_seconds=50.9,
            ram_total_bytes=52*1024**3,ram_available_bytes=40*1024**3),
    ])
    monkeypatch.setattr(pressure,"sys",SimpleNamespace(platform="linux"))
    monkeypatch.setattr(pressure,"Path",lambda _:SimpleNamespace(open=lambda **_:io.StringIO("microsoft-standard-WSL2")))
    result=pressure.observe_host_headroom(counter_source=SimpleNamespace(read=lambda:next(rows)),
        windows_observer=lambda:{"ram_total_bytes":64*1024**3,
            "ram_available_bytes":3*1024**3,"cpu_busy_fraction":.95})
    assert result["windows_host_checked"] and result["ram_headroom_bytes"]==0
    assert result["cpu_busy_fraction"]==.95


def test_probe_that_ages_waiting_for_admission_is_not_treated_as_healthy(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from agent_rocko import global_resource_broker as module
    clock=iter([0.0,3.0])
    monkeypatch.setattr(module,"time",SimpleNamespace(monotonic=lambda:next(clock)))
    broker=GlobalResourceBroker(tmp_path/"broker.sqlite3",_budget(),pressure_guard=lambda _:None)
    outcome=broker.admit(_request("aged"),now_ns=100)
    assert not outcome.admitted and outcome.reason.startswith("host_pressure_stale")
    assert broker.snapshot()["active_count"]==0


@pytest.mark.parametrize("reason", ["host_pressure_unknown: counters unavailable", "host_pressure_cpu: busy"])
def test_slow_refusal_keeps_its_actual_reason(tmp_path, monkeypatch, reason):
    from types import SimpleNamespace
    from agent_rocko import global_resource_broker as module
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: 0.0))
    def refuse(_):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: 4.0))
        return reason
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget(), pressure_guard=refuse)
    outcome = broker.admit(_request("slow-refusal"), now_ns=100)
    assert not outcome.admitted and outcome.reason == reason
    assert broker.snapshot()["active_count"] == 0


def test_native_job_waits_for_headroom_then_runs_only_once(tmp_path):
    import sys
    from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
    from tests.foundation.test_resource_governed_native_process import _broker, _request as native_request
    broker=_broker(tmp_path)
    probes=[]
    def guard(_):
        probes.append(1)
        return "host_pressure_cpu: wait" if len(probes)==1 else None
    broker.pressure_guard=guard
    runner=ResourceGovernedNativeProcessRunner(broker,tmp_path/"logs")
    result=runner.run(native_request("pressure"),[sys.executable,"-c","print('ran once')"],
        cwd=tmp_path,timeout_seconds=5)
    assert result.status=="completed" and len(probes)==2
    assert broker.snapshot()["active_count"]==0
    assert sum(row["event_type"]=="process_bound" for row in broker.events())==1


@pytest.mark.parametrize("reason,probes", [("host_pressure_cpu: wait", 2), ("host_pressure_ram: wait", 1)])
def test_a_native_job_leaves_at_once_only_on_a_refusal_a_smaller_size_helps(tmp_path, reason, probes):
    import sys
    from agent_rocko.resource_governed_native_process import (
        NativeProcessAdmissionRejected, ResourceGovernedNativeProcessRunner)
    from tests.foundation.test_resource_governed_native_process import _broker, _request as native_request
    broker = _broker(tmp_path)
    seen = []

    def guard(_):
        seen.append(1)
        return reason if len(seen) == 1 else None

    broker.pressure_guard = guard
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")

    def start():
        return runner.run(native_request("sizes"), [sys.executable, "-c", "print('ran')"], cwd=tmp_path,
                          timeout_seconds=5, pressure_wait_seconds=3, steps_down=("host_pressure_ram",))

    if probes == 1:
        with pytest.raises(NativeProcessAdmissionRejected, match="host_pressure_ram"):
            start()
    else:
        assert start().status == "completed"
    assert len(seen) == probes


def test_waiting_native_job_can_cancel_before_any_process_or_lease(tmp_path):
    import sys
    from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
    from tests.foundation.test_resource_governed_native_process import _broker, _request as native_request
    broker=_broker(tmp_path)
    cancel=threading.Event()
    def guard(_):
        cancel.set()
        return "host_pressure_ram: wait"
    broker.pressure_guard=guard
    runner=ResourceGovernedNativeProcessRunner(broker,tmp_path/"logs")
    with pytest.raises(RuntimeError,match="cancelled while waiting"):
        runner.run(native_request("cancel-pressure"),[sys.executable,"-c","raise AssertionError('must not run')"],
            cwd=tmp_path,timeout_seconds=5,cancellation=cancel)
    assert broker.snapshot()["active_count"]==0 and not broker.events()


def test_recovery_admission_does_not_probe_or_wait_on_host_pressure(tmp_path):
    broker=GlobalResourceBroker(tmp_path/"broker.sqlite3",_budget(),
        pressure_guard=lambda _:pytest.fail("recovery must not probe"))
    assert broker.admit(_request("cleanup",admission_class="recovery"),now_ns=100).admitted


def test_windows_query_parses_without_running_wmi():
    import base64
    import shutil
    import subprocess
    executable=shutil.which("powershell.exe")
    if executable is None:
        pytest.skip("Windows PowerShell parser is unavailable")
    encoded=base64.b64encode(pressure._WINDOWS_QUERY.encode("utf-8")).decode("ascii")
    script=("$ErrorActionPreference='Stop'; [void][ScriptBlock]::Create("
        "[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"+encoded+"'))); 'parsed'")
    result=subprocess.run([executable,"-NoLogo","-NoProfile","-NonInteractive","-Command",script],
        capture_output=True,timeout=5)
    assert result.returncode==0, result.stderr
    assert b"parsed" in result.stdout


@pytest.mark.parametrize("stop", ["cancel", "deadline"])
def test_successful_slow_probe_cannot_launch_after_cancel_or_deadline(tmp_path,monkeypatch,stop):
    import sys
    from types import SimpleNamespace
    from agent_rocko import resource_governed_native_process as native
    from tests.foundation.test_resource_governed_native_process import _broker, _request as native_request
    broker=_broker(tmp_path)
    cancellation=threading.Event()
    clock=[0.0]
    monkeypatch.setattr(native,"time",SimpleNamespace(monotonic=lambda:clock[0]))
    def guard(_):
        if stop=="cancel":
            cancellation.set()
        else:
            clock[0]=6.0
        return None
    broker.pressure_guard=guard
    runner=native.ResourceGovernedNativeProcessRunner(broker,tmp_path/"logs")
    with pytest.raises(RuntimeError,match="cancelled|timed out"):
        runner.run(native_request("late"),[sys.executable,"-c","raise AssertionError('must not run')"],
            cwd=tmp_path,timeout_seconds=5,cancellation=cancellation)
    assert broker.snapshot()["active_count"]==0
    assert [row["event_type"] for row in broker.events()]==["admitted","released"]


def test_scheduler_defers_pressure_and_admits_same_work_when_it_clears(tmp_path):
    from agent_rocko.global_work_scheduler import admit_ready_frontier
    from tests.foundation.test_global_work_scheduler import _graph, _work, _budget as scheduler_budget
    state=["host_pressure_cpu: wait for CPU headroom"]
    broker=GlobalResourceBroker(tmp_path/"scheduler.sqlite3",scheduler_budget(),
        pressure_guard=lambda _:state[0])
    graph=_graph(_work("render-a",cpu=50),_work("render-b",cpu=50))
    deferred=admit_ready_frontier(broker,graph,now_ns=100)
    assert not deferred.admitted
    assert dict(deferred.backpressured)=={"render-a":state[0],"render-b":state[0]}
    assert not deferred.failed_dependency_workload_ids
    state[0]=None
    available=admit_ready_frontier(broker,graph,now_ns=101)
    assert len(available.admitted)==1  # Existing budget still limits concurrency.
    assert available.admitted[0].request.workload_id=="render-a"
    assert available.backpressured[0][0]=="render-b"


def test_only_universal_refusals_are_held_and_healthy_checks_stay_fresh(monkeypatch):
    from types import SimpleNamespace
    clock=[0.0]
    calls=[]
    def observe():
        calls.append(1)
        return sample(.95 if len(calls)==1 else .1)
    monkeypatch.setattr(pressure,"time",SimpleNamespace(monotonic=lambda:clock[0]))
    guard=pressure.HostResourcePressureGuard(host_observer=observe)
    assert "domain=windows" in guard(heavy_request())
    for _ in range(5):
        assert "recent refusal" in guard(heavy_request())
    assert len(calls)==1
    clock[0]=3.01
    assert guard(heavy_request()) is None
    assert guard(heavy_request()) is None
    assert len(calls)==3


def test_large_memory_refusal_does_not_hold_a_smaller_job():
    guard=pressure.HostResourcePressureGuard(host_observer=lambda:sample(ram=512*1024**2))
    reason=guard(heavy_request())
    assert "domain=linux" in reason and "required=" in reason
    assert guard(_request("smaller",resources=_vector(cpu=1000,ram=256*1024**2))) is None


def test_gpu_probe_cannot_refresh_the_age_of_old_host_counters(monkeypatch):
    from types import SimpleNamespace
    clock=[0.0]
    def gpu():
        clock[0]=4.0
        return {"GPU-a":4*1024**3}
    monkeypatch.setattr(pressure,"time",SimpleNamespace(monotonic=lambda:clock[0]))
    guard=pressure.HostResourcePressureGuard(host_observer=sample,gpu_observer=gpu)
    assert guard(heavy_request(vram={"GPU-a":1024})).startswith("host_pressure_unknown")


@pytest.mark.parametrize("size,code",[(16385,0),(10,1)])
def test_counter_output_refuses_oversize_or_failed_command_without_unbounded_capture(monkeypatch,size,code):
    from types import SimpleNamespace
    streams=[]
    def run(argv,**kwargs):
        assert "capture_output" not in kwargs
        streams.append(kwargs["stdout"])
        kwargs["stdout"].write(b"x"*size)
        return SimpleNamespace(returncode=code)
    monkeypatch.setattr(pressure.subprocess,"run",run)
    with pytest.raises(RuntimeError,match="output failed"):
        pressure._counter_output(["counter"],timeout=1)
    assert streams[0].closed


def test_unknown_gpu_does_not_hold_work_that_needs_no_gpu():
    def unavailable():
        raise RuntimeError("GPU unavailable")
    guard=pressure.HostResourcePressureGuard(host_observer=sample,gpu_observer=unavailable)
    assert guard(heavy_request(vram={"GPU-a":1024})).startswith("host_pressure_unknown")
    assert guard(heavy_request()) is None


def test_resident_effect_checks_pressure_without_booking_its_existing_model_twice():
    calls=[]
    guard=pressure.HostResourcePressureGuard(host_observer=lambda:sample(ram=512*1024**2),
        gpu_observer=lambda:calls.append(1) or {"GPU-a":16*1024**3})
    request=heavy_request(vram={"GPU-a":8*1024**3})
    assert guard(request).startswith("host_pressure_ram")
    assert guard.for_effect(request) is None
    assert calls == [1], "Resident effect performs no additional GPU observation"
    hot=pressure.HostResourcePressureGuard(host_observer=lambda:sample(.95))
    assert hot.for_effect(_request("small-booking")).startswith("host_pressure_cpu")


@pytest.mark.parametrize("borrowed",[False,True])
def test_pre_admitted_native_effect_can_stop_without_releasing_a_borrowed_owner(tmp_path,borrowed):
    import sys
    from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
    from tests.foundation.test_resource_governed_native_process import _broker, _request as native_request
    broker=_broker(tmp_path)
    request=native_request("pre-effect")
    receipt=broker.admit(request,now_ns=request.submitted_at_ns).receipt
    cancel=threading.Event()
    def guard(_):
        cancel.set()
        return "host_pressure_cpu: wait"
    broker.pressure_guard=guard
    runner=ResourceGovernedNativeProcessRunner(broker,tmp_path/"logs")
    method=runner.run_borrowed if borrowed else runner.run_admitted
    with pytest.raises(RuntimeError,match="cancelled"):
        method(receipt,[sys.executable,"-c","raise AssertionError('must not run')"],
            cwd=tmp_path,timeout_seconds=5,cancellation=cancel,
            **({"execution_id":"effect"} if borrowed else {}))
    assert broker.snapshot()["active_count"]==(1 if borrowed else 0)
    assert not any(row["event_type"]=="process_bound" for row in broker.events())


def test_resident_omni_pressure_refusal_preserves_ready_and_loaded_states(tmp_path, monkeypatch):
    from tests.foundation.test_omni_private_worker import _manager,_configuration
    from agent_rocko.omni_private_worker import OmniPrivateWorkerUnavailable,OmniPrivateWorkerResourceDeferred
    monkeypatch.setattr("agent_rocko.omni_private_worker.RESOURCE_WAIT_SECONDS", 0)
    manager,containment,lifecycle,broker=_manager(tmp_path)
    configuration=_configuration()
    manager.start(configuration)
    reason=["host_pressure_cpu: wait"]
    broker.pressure_guard=lambda _:reason[0]
    try:
        with pytest.raises(OmniPrivateWorkerUnavailable,match="host_pressure_cpu"):
            manager.load(configuration.worker_id)
        assert lifecycle.get(configuration.worker_id).state=="ready"
        reason[0]=None
        manager.load(configuration.worker_id)
        reason[0]="host_pressure_ram: wait"
        with pytest.raises(OmniPrivateWorkerResourceDeferred,match="host_pressure_ram"):
            manager.invoke(configuration.worker_id,invocation_id="held",mode="chat",payload={"text":"hello"})
        assert lifecycle.get(configuration.worker_id).state=="loaded"
        assert manager.status(configuration.worker_id)["active_invocation"] is None
        assert broker.snapshot()["active_count"]==1
        reason[0]=None
        result=manager.invoke(configuration.worker_id,invocation_id="cooled",mode="chat",payload={"text":"hello"})
        assert result["result"]["status"]=="ok"
    finally:
        manager.stop(configuration.worker_id)
    assert not containment.active() and broker.snapshot()["active_count"]==0


def test_capacity_refusal_is_fresh_domain_specific_and_does_not_block_smaller_work():
    from dataclasses import replace
    observations = []
    total = [1024**3]
    def observe():
        observations.append(1)
        return {**sample(ram=total[0] - 512*1024**2), "domains": [
            {"domain": "windows", "ram_total_bytes": total[0], "margin_bytes": 512*1024**2}]}
    guard = pressure.HostResourcePressureGuard(host_observer=observe)
    large = heavy_request()
    assert guard(large).startswith("host_capacity_exceeded:")
    assert guard(replace(large, requested=replace(large.requested, ram_bytes=256*1024**2))) is None
    assert guard.for_effect(large, additional_allocation=False) is None
    total[0] = 4*1024**3
    assert guard(large) is None
    assert len(observations) == 4  # Neither a refusal nor healthy sample grants later work.


def test_independent_counters_overlap_without_relaxing_freshness(monkeypatch):
    from types import SimpleNamespace
    gpu_entered, host_entered = threading.Event(), threading.Event()
    clock=[0.0]
    def host():
        host_entered.set()
        if not gpu_entered.wait(1):
            raise RuntimeError("GPU query was incorrectly deferred until after host query")
        clock[0]=2.6
        return {**sample(), "collection_started_monotonic":0.0}
    def gpu():
        gpu_entered.set()
        assert host_entered.wait(1)
        return {"GPU-a":4*1024**3}
    monkeypatch.setattr(pressure,"time",SimpleNamespace(monotonic=lambda:clock[0]))
    guard=pressure.HostResourcePressureGuard(host_observer=host,gpu_observer=gpu)
    assert guard(heavy_request(vram={"GPU-a":1024})) is None
    assert not any(t.name.startswith("ar-gpu-counter") for t in threading.enumerate())


def test_parallel_gpu_failure_releases_observation_and_never_authorizes(monkeypatch):
    def gpu():
        raise RuntimeError("counter failed")
    guard=pressure.HostResourcePressureGuard(host_observer=sample,gpu_observer=gpu)
    assert guard(heavy_request(vram={"GPU-a":1024})).startswith("host_pressure_unknown")
    assert not any(t.name.startswith("ar-gpu-counter") for t in threading.enumerate())
    assert guard(heavy_request()) is None


@pytest.mark.parametrize('slow_sample',[False,True])
def test_cold_preparation_is_separate_but_actual_sample_freshness_stays_three_seconds(monkeypatch,slow_sample):
    from types import SimpleNamespace
    clock=[100.0]
    gpu_entered=threading.Event()
    order=[]
    monkeypatch.setattr(pressure,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    monkeypatch.setattr(pressure,'_REFUSAL_HOLD',None)
    def prepare():
        order.append('prepare')
        clock[0]+=3.5
    def host():
        assert gpu_entered.wait(1)
        start=clock[0]
        if slow_sample:
            clock[0]+=3.01
        return {**sample(),'collection_started_monotonic':start}
    def gpu():
        assert order == ['prepare'] and clock[0] >= 103.5
        gpu_entered.set()
        return {'GPU-a':1024**3}
    guard=pressure.HostResourcePressureGuard(host_observer=host,gpu_observer=gpu,host_preparer=prepare)
    result=guard(heavy_request(vram={'GPU-a':1024}))
    if slow_sample:
        assert 'observation=sample_stale;' in result
    else:
        assert result is None
    assert pressure._MAX_COLLECTION_AGE_SECONDS == 3


def test_broker_cold_preparation_does_not_age_fresh_observation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko import global_resource_broker as module
    clock = [100.0]
    monkeypatch.setattr(pressure, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(pressure, '_REFUSAL_HOLD', None)

    def prepare():
        clock[0] += 3.5

    guard = pressure.HostResourcePressureGuard(host_observer=lambda: sample(),
        gpu_observer=lambda: {'GPU-stable-a': 2000}, host_preparer=prepare)
    broker = GlobalResourceBroker(tmp_path / 'cold.sqlite3', _budget(), pressure_guard=guard)
    request = _request('cold-fresh', resources=_vector(vram={'GPU-stable-a': 1}))
    outcome = broker.admit(request, now_ns=100)
    assert outcome.admitted, outcome.reason
    assert guard.last_observation_started() == 103.5
    broker.release(lease_id=outcome.receipt.lease_id, fencing_token=outcome.receipt.fencing_token,
        owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
        now_ns=101, reason='test complete')
    assert broker.snapshot()['active_count'] == 0


def test_broker_lock_wait_still_expires_actual_observation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko import global_resource_broker as module
    clock = [100.0]
    monkeypatch.setattr(pressure, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(pressure, '_REFUSAL_HOLD', None)
    guard = pressure.HostResourcePressureGuard(host_observer=lambda: sample(),
        gpu_observer=lambda: {'GPU-stable-a': 2000},
        host_preparer=lambda: clock.__setitem__(0, clock[0] + 3.5))
    broker = GlobalResourceBroker(tmp_path / 'lock.sqlite3', _budget(), pressure_guard=guard)
    connect = broker._connect
    waited = [False]

    class DelayedConnection:
        def __init__(self):
            self.connection = connect()

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def execute(self, sql, *args):
            if sql == 'BEGIN IMMEDIATE' and not waited[0]:
                waited[0] = True
                clock[0] += 3.0
            return self.connection.execute(sql, *args)

    monkeypatch.setattr(broker, '_connect', DelayedConnection)
    outcome = broker.admit(_request('aged-lock', resources=_vector(vram={'GPU-stable-a': 1})), now_ns=100)
    assert waited[0]
    assert not outcome.admitted and outcome.reason.startswith('host_pressure_stale:')
    assert broker.snapshot()['active_count'] == 0


def test_other_thread_cannot_clear_admission_observation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko import global_resource_broker as module
    clock = [100.0]
    monkeypatch.setattr(pressure, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(pressure, '_REFUSAL_HOLD', None)
    guard = pressure.HostResourcePressureGuard(host_observer=lambda: sample(),
        gpu_observer=lambda: {'GPU-stable-a': 2000},
        host_preparer=lambda: clock.__setitem__(0, clock[0] + 3.5))
    observed, proceed = threading.Event(), threading.Event()

    def check(request):
        reason = guard(request)
        observed.set()
        assert proceed.wait(2)
        return reason

    check.last_observation_started = lambda: getattr(guard, 'last_observation_started', lambda: None)()
    broker = GlobalResourceBroker(tmp_path / 'thread.sqlite3', _budget(), pressure_guard=check)
    request = _request('thread-fresh', resources=_vector(vram={'GPU-stable-a': 1}))
    result = []
    worker = threading.Thread(target=lambda: result.append(broker.admit(request, now_ns=100)))
    worker.start()
    try:
        assert observed.wait(2)
        assert guard(_request('cleanup', admission_class='recovery')) is None
    finally:
        proceed.set()
        worker.join(2)
    assert not worker.is_alive() and len(result) == 1
    assert result[0].admitted, result[0].reason
    broker.release(lease_id=result[0].receipt.lease_id, fencing_token=result[0].receipt.fencing_token,
        owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
        now_ns=101, reason='test complete')
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('claimed', [True, float('nan'), -1.0, 1000.0])
def test_broker_does_not_trust_invalid_observation_time(tmp_path, monkeypatch, claimed):
    from types import SimpleNamespace
    from agent_rocko import global_resource_broker as module
    clock = [100.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))

    def guard(_):
        clock[0] += 3.5
        return None

    guard.last_observation_started = lambda: claimed
    broker = GlobalResourceBroker(tmp_path / 'invalid-time.sqlite3', _budget(), pressure_guard=guard)
    outcome = broker.admit(_request('invalid-time'), now_ns=100)
    assert not outcome.admitted and outcome.reason.startswith('host_pressure_stale:')
    assert broker.snapshot()['active_count'] == 0
