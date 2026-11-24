import hashlib
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

import pytest

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
    GlobalProviderQuotaLimit,
)
from agent_rocko.resource_governed_execution import (
    GlobalResourceAdmissionDenied,
    GlobalResourceLeaseGuard,
    GlobalResourceNativeProcessObserver,
    ResourceGovernedModelExecutor,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelRoute,
    ModelUsage,
)
from agent_rocko.native_cli_provider import NativeCliModelAdapter
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_governed_execution import HarnessResourceGovernor


def _vector(cpu: int) -> ResourceVector:
    return ResourceVector(cpu, 0, 1, 0, 0, {})


def _budget(cpu: int = 100) -> ResourceBudget:
    return ResourceBudget(
        ResourceVector(cpu, 0, 10, 0, 0, {}),
        ResourceVector(10, 0, 1, 0, 0, {}),
        ResourceVector(10, 0, 1, 0, 0, {}),
    )


def _model_request(request_id: str = "request-1") -> ModelRequest:
    return ModelRequest(request_id, (ModelMessage("user", "hello"),))


def _result(
    request_id: str,
    usage: ModelUsage | None = None,
) -> ModelExecutionResult:
    content = "ok"
    return ModelExecutionResult(
        request_id=request_id,
        provider_id="test.provider",
        endpoint_origin="http://127.0.0.1:18001",
        requested_model="test",
        observed_model="test",
        privacy="local_only",
        content=content,
        finish_reason="stop",
        usage=usage,
        started_at_ns=1,
        completed_at_ns=2,
        latency_ms=0.1,
        time_to_first_token_ms=0.1,
        stream_event_count=1,
        response_sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


class _Executor:
    route = ModelRoute("test.provider", "http://127.0.0.1:18001/v1", "test")

    def __init__(
        self,
        *,
        error: BaseException | None = None,
        cancel: Event | None = None,
        usage: ModelUsage | None = None,
    ):
        self.error = error
        self.cancel = cancel
        self.usage = usage
        self.calls = 0

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.calls += 1
        if self.cancel is not None:
            self.cancel.set()
        if self.error is not None:
            raise self.error
        return _result(request.request_id, self.usage)


class _LocalRouteExecutor(_Executor):
    route = ModelRoute(
        "agent-rocko-local",
        "http://127.0.0.1:18500/v1",
        "local-model",
    )


class _FixedProviderExecutor(_Executor):
    route = ModelRoute(
        "xai.grok-cli",
        "https://example.com/grok",
        "grok",
        "remote_allowed",
    )


class _NativeExecutor(NativeCliModelAdapter):
    route = ModelRoute("test.native", "https://example.com/native", "test", "remote_allowed")

    def __init__(self):
        self.calls = 0
        self.executable = sys.executable

    def execute_with_process_observer(
        self,
        request,
        *,
        process_observer,
        cpu_millicores=None,
        operation_id=None,
        cancellation=None,
        on_stream_event=None,
    ):
        del cancellation, on_stream_event
        self.calls += 1
        from agent_rocko.native_cli_provider import _run_bounded_process
        _run_bounded_process(
            [sys.executable, '-c', 'import time; time.sleep(.1)'],
            stdin_bytes=b'', cwd=Path.cwd(), environment=dict(os.environ),
            timeout_seconds=5, cancellation=None, process_observer=process_observer,
        )
        return _result(request.request_id)


def _clock(*values: int):
    iterator = iter(values)
    return lambda: next(iterator)


def test_model_executor_acquires_attributes_and_releases_on_success(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    inner = _Executor()
    receipts = []
    governed = ResourceGovernedModelExecutor(
        inner,
        broker,
        owner_instance_id="instance-1",
        requested=_vector(50),
        clock_ns=_clock(100, 101, 110),
        lease_duration_ns=100,
        on_resource_lease=receipts.append,
    )
    result = governed.execute(_model_request())
    assert result.content == "ok"
    assert inner.calls == 1
    assert len(receipts) == 1
    assert receipts[0].request.operation_id == "request-1"
    assert receipts[0].request.workload_id == "model/request-1"
    assert broker.snapshot()["active_count"] == 0
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "activity_bound",
        "activity_stopped",
        "released",
    ]
    assert broker.lease_view(receipts[0].lease_id).terminal_reason == "completed"


def test_harness_request_never_charges_route_bound_local_work_to_fixed_provider(
    tmp_path: Path,
):
    fixed_provider = "xai.grok-cli"
    phase_vector = ResourceVector(
        50,
        0,
        1,
        0,
        0,
        {},
        provider_slots_by_provider={fixed_provider: 1},
    )
    governor = HarnessResourceGovernor(
        GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget()),
        owner_instance_id="instance-1",
        phase_resources={
            "chat": phase_vector,
            "worker": phase_vector,
            "reviewer": phase_vector,
        },
    )

    fixed = governor.resource_request(
        _FixedProviderExecutor(),
        _model_request("fixed-request"),
        phase="worker",
        operation_id="fixed-operation",
        workload_id="fixed-workload",
    )
    local = governor.resource_request(
        _LocalRouteExecutor(),
        _model_request("local-request"),
        phase="worker",
        operation_id="local-operation",
        workload_id="local-workload",
    )

    assert fixed.requested.provider_slots_by_provider == {fixed_provider: 1}
    assert local.requested.provider_slots_by_provider == {}


def test_model_executor_reserves_and_settles_provider_token_and_cost_quota(
    tmp_path: Path,
):
    provider_id = "test.provider"
    provider_vector = ResourceVector(
        50,
        0,
        1,
        0,
        0,
        {},
        provider_slots_by_provider={provider_id: 1},
    )
    budget = ResourceBudget(
        ResourceVector(
            100,
            0,
            10,
            0,
            0,
            {},
            provider_slots_by_provider={provider_id: 2},
        ),
        ResourceVector(0, 0, 0, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    )
    limit = GlobalProviderQuotaLimit(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        provider_id,
        1_000,
        5_000,
        10_000,
    )
    broker = GlobalResourceBroker(
        tmp_path / "resource.sqlite3",
        budget,
        provider_quota_limits={provider_id: limit},
    )
    governed = ResourceGovernedModelExecutor(
        _Executor(usage=ModelUsage(10, 5, 15)),
        broker,
        owner_instance_id="instance-1",
        requested=provider_vector,
        clock_ns=_clock(100, 101, 110),
        lease_duration_ns=100,
        provider_cost_microunits_per_token={provider_id: 2},
    )

    assert governed.execute(_model_request()).content == "ok"
    usage = broker.provider_quota_usage(now_ns=111)[0]
    assert usage.tokens_consumed == 15
    assert usage.cost_microunits_consumed == 30
    assert usage.reservation_count == 1
    assert broker.integrity_check()["provider_quota_event_count"] == 2


def test_native_model_executor_fences_exact_child_before_resource_release(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    inner = _NativeExecutor()
    governed = ResourceGovernedModelExecutor(
        inner,
        broker,
        owner_instance_id="instance-1",
        requested=_vector(50),
        clock_ns=time.time_ns,
        lease_duration_ns=10_000_000_000,
    )

    assert governed.execute(_model_request()).content == "ok"
    assert inner.calls == 1
    expected_events = (
        [
            "admitted",
            "activity_bound",
            "process_bound",
            "process_stopped",
            "activity_stopped",
            "released",
        ]
        if inner.process_group_recovery_supported
        else ["admitted", "process_bound", "process_stopped", "released"]
    )
    assert [event["event_type"] for event in broker.events()] == expected_events
    assert broker.snapshot()["active_process_count"] == 0


def test_native_model_observer_joins_exact_distro_containment(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "resource/native/contained",
        "operation-native-contained",
        "native-contained",
        "model",
        "instance-1",
        AdmissionClass("batch"),
        _vector(10),
        time.time_ns(),
        10_000_000_000,
        100,
        True,
    )
    outcome = broker.admit(request, now_ns=time.time_ns())
    assert outcome.receipt is not None
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-model-test",
    )
    observer = GlobalResourceNativeProcessObserver(
        broker,
        outcome.receipt,
        containment=containment,
    )
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=os.name == "posix",
    )
    try:
        observation = observe_process_identity(
            process.pid, observed_at_ns=time.time_ns()
        )
        assert observation.process_start_token is not None
        observer.process_started(
            pid=process.pid,
            process_start_token=observation.process_start_token,
            started_at_ns=observation.observed_at_ns,
        )
        process.terminate()
        process.wait(timeout=5)
        observer.process_stopped(
            pid=process.pid,
            process_start_token=observation.process_start_token,
            stopped_at_ns=time.time_ns(),
            reason="test_process_stopped",
        )
        broker.release(
            lease_id=outcome.receipt.lease_id,
            fencing_token=outcome.receipt.fencing_token,
            owner_instance_id=request.owner_instance_id,
            operation_id=request.operation_id,
            now_ns=time.time_ns(),
            reason="completed",
        )

        assert containment.active() == ()
        assert broker.snapshot()["active_process_count"] == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_model_executor_releases_on_provider_failure_without_masking_it(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    provider_error = ModelProviderError("upstream", "failed")
    governed = ResourceGovernedModelExecutor(
        _Executor(error=provider_error),
        broker,
        owner_instance_id="instance-1",
        requested=_vector(50),
        clock_ns=_clock(100, 101, 110),
        lease_duration_ns=100,
    )
    with pytest.raises(ModelProviderError, match="failed") as caught:
        governed.execute(_model_request())
    assert caught.value is provider_error
    assert broker.snapshot()["active_count"] == 0
    assert broker.active_leases() == ()
    assert broker.events()[-1]["payload"]["lease"]["terminal_reason"] == (
        "model_execution_failed"
    )


def test_model_result_after_resource_lease_expiry_is_rejected_as_stale(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    governed = ResourceGovernedModelExecutor(
        _Executor(),
        broker,
        owner_instance_id="instance-1",
        requested=_vector(50),
        clock_ns=_clock(100, 101, 201),
        lease_duration_ns=100,
    )

    with pytest.raises(ModelProviderError) as caught:
        governed.execute(_model_request())

    assert caught.value.code == "stale_resource_lease"
    assert broker.snapshot()["active_count"] == 0
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "activity_bound",
        "cleanup_required",
        "activity_stopped",
        "expired",
    ]


def test_model_executor_cancellation_before_admission_does_no_broker_work(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    cancellation = Event()
    cancellation.set()
    inner = _Executor()
    governed = ResourceGovernedModelExecutor(
        inner,
        broker,
        owner_instance_id="instance-1",
        requested=_vector(50),
    )
    with pytest.raises(ModelExecutionCancelled):
        governed.execute(_model_request(), cancellation=cancellation)
    assert inner.calls == 0
    assert broker.events() == ()


def test_model_executor_cancellation_during_call_releases_as_cancelled(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    cancellation = Event()
    inner = _Executor(cancel=cancellation)
    governed = ResourceGovernedModelExecutor(
        inner,
        broker,
        owner_instance_id="instance-1",
        requested=_vector(50),
        clock_ns=_clock(100, 101, 110),
        lease_duration_ns=100,
    )
    with pytest.raises(ModelExecutionCancelled):
        governed.execute(_model_request(), cancellation=cancellation)
    assert broker.snapshot()["active_count"] == 0
    assert broker.events()[-1]["payload"]["lease"]["terminal_reason"] == "cancelled"


def test_model_executor_backpressure_never_calls_provider(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    blocker = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "blocker",
        "operation-blocker",
        "workload-blocker",
        "model",
        "instance-blocker",
        AdmissionClass("batch"),
        _vector(80),
        100,
        1_000,
        1,
        True,
    )
    assert broker.admit(blocker, now_ns=100).admitted
    inner = _Executor()
    governed = ResourceGovernedModelExecutor(
        inner,
        broker,
        owner_instance_id="instance-1",
        requested=_vector(1),
        clock_ns=_clock(100),
        lease_duration_ns=100,
    )
    with pytest.raises(ModelProviderError) as caught:
        governed.execute(_model_request())
    assert caught.value.code == "resource_not_admitted"
    assert inner.calls == 0


def test_non_model_guard_releases_success_and_failure(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    success_request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "resource-build-1",
        "operation-build-1",
        "workload-build-1",
        "build",
        "instance-1",
        AdmissionClass("batch"),
        _vector(20),
        100,
        100,
        10,
        False,
    )
    with GlobalResourceLeaseGuard(
        broker, success_request, clock_ns=_clock(100, 110)
    ) as receipt:
        assert receipt.request.workload_kind == "build"
        assert broker.snapshot()["active_count"] == 1
    assert broker.lease_view(receipt.lease_id).terminal_reason == "completed"

    failure_request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "resource-tts-1",
        "operation-tts-1",
        "workload-tts-1",
        "tts",
        "instance-1",
        AdmissionClass("batch"),
        _vector(20),
        200,
        100,
        10,
        False,
    )
    with pytest.raises(RuntimeError, match="job failed"):
        with GlobalResourceLeaseGuard(
            broker, failure_request, clock_ns=_clock(200, 210)
        ) as failed_receipt:
            raise RuntimeError("job failed")
    assert broker.lease_view(failed_receipt.lease_id).terminal_reason == "workload_failed"


def test_non_model_guard_surfaces_backpressure(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "resource-too-large",
        "operation-too-large",
        "workload-too-large",
        "omni",
        "instance-1",
        AdmissionClass("batch"),
        _vector(81),
        100,
        100,
        10,
        True,
    )
    with pytest.raises(GlobalResourceAdmissionDenied, match="insufficient_resources"):
        with GlobalResourceLeaseGuard(broker, request, clock_ns=_clock(100)):
            pytest.fail("unadmitted work entered its guarded body")


def test_native_partial_registration_releases_child_and_capacity(tmp_path: Path):
    from agent_rocko.distro_containment import DistroContainmentError

    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="stopped-incarnation",
    )
    containment.stop_all(observed_at_ns=time.time_ns())
    governed = ResourceGovernedModelExecutor(
        _NativeExecutor(), broker, owner_instance_id="instance-1",
        requested=_vector(50), clock_ns=time.time_ns,
        lease_duration_ns=10_000_000_000, containment=containment,
    )
    with pytest.raises(DistroContainmentError, match="shutting down"):
        governed.execute(_model_request())

    bindings = broker.process_bindings()
    assert len(bindings) == 1
    binding = bindings[0]
    assert binding.status == "stopped"
    observed = observe_process_identity(binding.pid, observed_at_ns=time.time_ns())
    assert observed.state == "absent" or (
        observed.state == "running"
        and observed.process_start_token != binding.process_start_token
    )
    snapshot = broker.snapshot()
    assert snapshot["active_process_count"] == 0
    assert snapshot["active_activity_count"] == 0
    assert snapshot["active_count"] == 0


@pytest.mark.parametrize("committed", [False, True])
def test_native_registration_failure_preserves_error_and_releases_capacity(
    tmp_path: Path, monkeypatch, committed: bool,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    bind = broker.bind_process
    primary = RuntimeError("registration callback interrupted")

    def fail_binding(*args, **kwargs):
        if committed:
            bind(*args, **kwargs)
        raise primary

    monkeypatch.setattr(broker, "bind_process", fail_binding)
    governed = ResourceGovernedModelExecutor(
        _NativeExecutor(), broker, owner_instance_id="instance-1",
        requested=_vector(50), clock_ns=time.time_ns,
        lease_duration_ns=10_000_000_000,
    )
    with pytest.raises(RuntimeError) as caught:
        governed.execute(_model_request())
    assert caught.value is primary
    snapshot = broker.snapshot()
    assert snapshot["active_process_count"] == 0
    assert snapshot["active_activity_count"] == 0
    assert snapshot["active_count"] == 0
    assert len(broker.process_bindings()) == int(committed)


@pytest.mark.parametrize('fail_at', [3, 4])
def test_governed_cleanup_never_polls_fallible_control_after_observed_outcome(tmp_path, fail_at):
    failure = sqlite3.OperationalError('private control storage')
    failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
    class Signal:
        calls = 0
        def is_set(self):
            self.calls += 1
            if self.calls == fail_at:
                raise failure
            return False
    signal = Signal()
    broker = GlobalResourceBroker(tmp_path/'resource.sqlite3', _budget())
    inner = _Executor()
    governed = ResourceGovernedModelExecutor(inner, broker, owner_instance_id='instance-1',
        requested=_vector(50), clock_ns=lambda: 100, lease_duration_ns=100)
    if fail_at == 3:
        with pytest.raises(sqlite3.OperationalError) as caught:
            governed.execute(_model_request(), cancellation=signal)
        assert caught.value is failure
    else:
        assert governed.execute(_model_request(), cancellation=signal).content == 'ok'
    assert signal.calls == 3 and inner.calls == 1
    assert broker.snapshot()['active_count'] == 0
    assert not broker.activity_bindings(active_only=True)


@pytest.mark.parametrize('point', ['confirm_activity_stopped', 'release'])
@pytest.mark.parametrize('committed', [False, True])
def test_transient_cleanup_repeats_only_exact_idempotent_write(tmp_path, monkeypatch, point, committed):
    broker = GlobalResourceBroker(tmp_path/'resource.sqlite3', _budget())
    inner = _Executor()
    governed = ResourceGovernedModelExecutor(inner, broker, owner_instance_id='instance-1',
        requested=_vector(50), clock_ns=lambda: 100, lease_duration_ns=100)
    original = getattr(broker, point)
    calls = []
    def busy_once(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            if committed:
                original(**kwargs)
            error = sqlite3.OperationalError('private cleanup detail')
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error
        return original(**kwargs)
    monkeypatch.setattr(broker, point, busy_once)
    assert governed.execute(_model_request()).content == 'ok'
    assert len(calls) == 2 and calls[0] == calls[1]
    assert inner.calls == 1 and not broker.active_leases()
    assert not broker.activity_bindings(active_only=True)


@pytest.mark.parametrize('provider_failed', [False, True])
def test_corrupt_cleanup_keeps_primary_and_still_attempts_release(tmp_path, monkeypatch, provider_failed):
    broker = GlobalResourceBroker(tmp_path/'resource.sqlite3', _budget())
    primary = ModelProviderError('fixture-provider', 'original provider cause') if provider_failed else None
    inner = _Executor(error=primary)
    governed = ResourceGovernedModelExecutor(inner, broker, owner_instance_id='instance-1',
        requested=_vector(50), clock_ns=lambda: 100, lease_duration_ns=100)
    failure = sqlite3.OperationalError('private storage diagnostic')
    failure.sqlite_errorcode = sqlite3.SQLITE_NOTADB
    stops, releases = [], []
    release = broker.release
    def broken_stop(**kwargs):
        stops.append(kwargs)
        raise failure
    def attempted_release(**kwargs):
        releases.append(kwargs)
        return release(**kwargs)
    monkeypatch.setattr(broker, 'confirm_activity_stopped', broken_stop)
    monkeypatch.setattr(broker, 'release', attempted_release)
    with pytest.raises(ModelProviderError) as caught:
        governed.execute(_model_request())
    if provider_failed:
        assert caught.value is primary
    else:
        assert caught.value.code == 'resource_release_failed' and caught.value.__cause__ is failure
    assert len(stops) == len(releases) == inner.calls == 1
    assert 'private storage' not in repr(getattr(caught.value, '__notes__', ()))
    assert broker.activity_bindings(active_only=True), 'unconfirmed work must retain capacity'


def test_borrowed_provider_activity_is_dated_at_dispatch_not_plan_time(tmp_path):
    from agent_rocko.resource_governed_execution import _execute_bound_model
    broker = GlobalResourceBroker(tmp_path/'resource.sqlite3', _budget())
    request = GlobalResourceRequest(schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id='delayed-request', operation_id='delayed-operation', workload_id='delayed-work',
        workload_kind='model', owner_instance_id='instance-1', admission_class=AdmissionClass('batch'),
        requested=_vector(50), submitted_at_ns=100, lease_duration_ns=1000, priority=100, preemptible=True)
    receipt = broker.admit(request, now_ns=400).receipt
    assert receipt is not None
    inner = _Executor()
    result = _execute_bound_model(executor=inner, broker=broker, receipt=receipt,
        resource_request=request, model_request=_model_request(), clock_ns=lambda: 500,
        cancellation=None, on_stream_event=None, provider_cost_microunits_per_token={},
        containment=None, release_receipt=False)
    assert result.content == 'ok' and inner.calls == 1
    bindings = tuple(item for item in broker.activity_bindings() if item.lease_id == receipt.lease_id)
    assert len(bindings) == 1 and bindings[0].bound_at_ns == 500
    assert bindings[0].status == 'stopped'
    assert broker.lease_view(receipt.lease_id).status == 'active', 'borrowed owner retains its lease'



def test_real_sqlite_cleanup_lock_recovers_without_repeating_inference(tmp_path, monkeypatch):
    broker = GlobalResourceBroker(tmp_path/'resource.sqlite3', _budget(), busy_timeout_ms=200)
    inner = _Executor()
    governed = ResourceGovernedModelExecutor(inner, broker, owner_instance_id='instance-1',
        requested=_vector(50), clock_ns=lambda: 100, lease_duration_ns=100)
    stop = broker.confirm_activity_stopped
    calls = []
    def lock_first_stop(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            blocker = sqlite3.connect(broker.database_path, isolation_level=None)
            try:
                blocker.execute('BEGIN EXCLUSIVE')
                return stop(**kwargs)
            finally:
                # The real SQLite busy error reaches the cleanup helper only
                # after the independent writer releases its lock.
                blocker.close()
        return stop(**kwargs)
    monkeypatch.setattr(broker, 'confirm_activity_stopped', lock_first_stop)
    assert governed.execute(_model_request()).content == 'ok'
    assert len(calls) == 2 and calls[0] == calls[1]
    assert inner.calls == 1 and not broker.active_leases()
    assert not broker.activity_bindings(active_only=True)



def test_expired_admission_is_refused_before_any_provider_call(tmp_path):
    from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
    broker = GlobalResourceBroker(tmp_path/'resource.sqlite3', _budget())
    inner = _Executor()
    governed = ResourceGovernedModelExecutor(inner, broker, owner_instance_id='instance-1',
        requested=_vector(50), clock_ns=_clock(100, 201, 210), lease_duration_ns=100)
    with pytest.raises(GlobalResourceLeaseRejected):
        governed.execute(_model_request())
    assert inner.calls == 0
    assert not broker.activity_bindings(active_only=True) and not broker.active_leases()
