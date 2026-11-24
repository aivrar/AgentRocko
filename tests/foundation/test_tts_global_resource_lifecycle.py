import json
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.legacy_api import (
    AdmissionClass,
    CapabilityRegistration,
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceBroker,
    GlobalResourceRequest,
    GlobalResourceTtsJobHandle,
    ResourceBudget,
    ResourceVector,
    TTS_GLOBAL_RESOURCE_ADMITTED,
    TTS_GLOBAL_RESOURCE_BACKPRESSURE,
    TTS_GLOBAL_RESOURCE_RETAINED,
    TTS_GLOBAL_RESOURCE_START_FAILED,
    TTS_GLOBAL_RESOURCE_TERMINAL,
    TTS_JOB_CANCEL_RESPONSE,
    TTS_JOB_CANCEL_SUCCESS,
    TTS_JOB_START_SUCCESS,
    TTS_JOB_START_TRANSPORT,
    TTS_JOB_WAIT_SUCCESS,
    TTS_JOB_WAIT_TIMEOUT,
    TtsJobLifecycleHandle,
    TtsJobCancellationOutcome,
    TtsJobStartOutcome,
    TtsJobWaitOutcome,
    cancel_global_resource_tts_job,
    start_global_resource_tts_job,
    wait_global_resource_tts_job,
)


def _vector(cpu: int) -> ResourceVector:
    return ResourceVector(cpu, 0, 1, 0, 0, {})


def _broker(tmp_path: Path, *, cpu: int = 100) -> GlobalResourceBroker:
    return GlobalResourceBroker(
        tmp_path / "resource.sqlite3",
        ResourceBudget(
            _vector(cpu),
            ResourceVector(10, 0, 0, 0, 0, {}),
            ResourceVector(10, 0, 0, 0, 0, {}),
        ),
    )


def _request(*, cpu: int = 50, duration_ns: int = 2_000_000_000):
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "resource/tts/job-1",
        "operation/tts/job-1",
        "tts/job-1",
        "tts",
        "instance-1",
        AdmissionClass("batch"),
        _vector(cpu),
        1_000_000_000,
        duration_ns,
        500,
        False,
    )


def _tts_handle() -> TtsJobLifecycleHandle:
    registration = CapabilityRegistration(
        1,
        "tts",
        "build-1",
        "instance-1",
        "cap-1",
        7,
        100,
        {"host": "127.0.0.1", "port": 18443},
    )
    return TtsJobLifecycleHandle(
        "build-1",
        "instance-1",
        "cap-1",
        "model-x",
        "job-1",
        registration,
    )


def _clock(*values: int):
    iterator = iter(values)
    return lambda: next(iterator)


def test_tts_admission_stays_owned_across_async_start_and_roundtrips(tmp_path: Path):
    broker = _broker(tmp_path)
    calls = []

    def starter(**kwargs):
        calls.append(kwargs)
        return TtsJobStartOutcome(TTS_JOB_START_SUCCESS, handle=_tts_handle())

    outcome = start_global_resource_tts_job(
        broker,
        _request(),
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(1_000_000_000, 1_000_000_100),
        starter=starter,
    )

    assert outcome.status == TTS_GLOBAL_RESOURCE_ADMITTED
    assert outcome.handle is not None
    assert broker.snapshot()["active_count"] == 1
    assert len(calls) == 1
    restored = GlobalResourceTtsJobHandle.from_json(outcome.handle.to_json())
    assert restored == outcome.handle

    root = Path(__file__).resolve().parents[2] / "contracts" / "product"
    schema = json.loads((root / "global-resource-tts-job.schema.json").read_text())
    broker_schema = json.loads(
        (root / "global-resource-broker.schema.json").read_text()
    )
    registry = Registry().with_resource(
        "contracts/product/global-resource-broker.schema.json",
        Resource.from_contents(broker_schema, default_specification=DRAFT202012),
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, registry=registry).validate(restored.as_dict())


def test_tts_start_failure_releases_and_backpressure_never_submits(tmp_path: Path):
    broker = _broker(tmp_path)
    failed = start_global_resource_tts_job(
        broker,
        _request(),
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(
            1_000_000_000,
            1_000_000_100,
            1_000_000_200,
            1_000_000_300,
        ),
        starter=lambda **_kwargs: TtsJobStartOutcome(TTS_JOB_START_TRANSPORT),
    )
    assert failed.status == TTS_GLOBAL_RESOURCE_START_FAILED
    assert broker.snapshot()["active_count"] == 0

    blocked_broker = _broker(tmp_path / "blocked", cpu=50)
    called = []
    blocked = start_global_resource_tts_job(
        blocked_broker,
        _request(cpu=50),
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(1_000_000_000, 1_000_000_100),
        starter=lambda **kwargs: called.append(kwargs),
    )
    assert blocked.status == TTS_GLOBAL_RESOURCE_BACKPRESSURE
    assert called == []


def test_tts_terminal_wait_renews_then_releases_exact_lease(tmp_path: Path):
    broker = _broker(tmp_path)
    started = start_global_resource_tts_job(
        broker,
        _request(duration_ns=1_000_000_000),
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(1_000_000_000, 1_000_000_100),
        starter=lambda **_kwargs: TtsJobStartOutcome(
            TTS_JOB_START_SUCCESS,
            handle=_tts_handle(),
        ),
    )
    assert started.handle is not None

    waited = wait_global_resource_tts_job(
        broker,
        started.handle,
        timeout=1,
        polling_interval=0.1,
        gateway=object(),
        now=11,
        transport=object(),
        now_provider=lambda: 11,
        clock_ns=_clock(1_100_000_000, 1_200_000_000, 1_300_000_000),
        sleeper=lambda _seconds: None,
        monotonic=lambda: 0.0,
        waiter=lambda *_args, **_kwargs: TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS),
        lease_margin_ns=1_000_000_000,
    )

    assert waited.status == TTS_GLOBAL_RESOURCE_TERMINAL
    assert waited.handle.resource_receipt.expires_at_ns == 3_100_000_000
    assert broker.snapshot()["active_count"] == 0
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "activity_bound",
        "renewed",
        "activity_stopped",
        "released",
    ]


def test_tts_timeout_retains_renewed_resource_ownership_for_resume(tmp_path: Path):
    broker = _broker(tmp_path)
    started = start_global_resource_tts_job(
        broker,
        _request(),
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(1_000_000_000, 1_000_000_100),
        starter=lambda **_kwargs: TtsJobStartOutcome(
            TTS_JOB_START_SUCCESS,
            handle=_tts_handle(),
        ),
    )
    assert started.handle is not None

    waited = wait_global_resource_tts_job(
        broker,
        started.handle,
        timeout=0,
        polling_interval=0.1,
        gateway=object(),
        now=11,
        transport=object(),
        now_provider=lambda: 11,
        clock_ns=_clock(1_100_000_000),
        sleeper=lambda _seconds: None,
        monotonic=lambda: 0.0,
        waiter=lambda *_args, **_kwargs: TtsJobWaitOutcome(TTS_JOB_WAIT_TIMEOUT),
        lease_margin_ns=1,
    )

    assert waited.status == TTS_GLOBAL_RESOURCE_RETAINED
    assert broker.snapshot()["active_count"] == 1
    assert broker.events()[-1]["event_type"] == "activity_bound"


def test_expired_tts_lease_keeps_capacity_until_resumed_job_is_terminal(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    request = _request(duration_ns=100)
    request = GlobalResourceRequest(
        request.schema_version,
        request.request_id,
        request.operation_id,
        request.workload_id,
        request.workload_kind,
        request.owner_instance_id,
        request.admission_class,
        request.requested,
        100,
        100,
        request.priority,
        request.preemptible,
    )
    started = start_global_resource_tts_job(
        broker,
        request,
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(100, 110),
        starter=lambda **_kwargs: TtsJobStartOutcome(
            TTS_JOB_START_SUCCESS,
            handle=_tts_handle(),
        ),
    )
    assert started.handle is not None

    waited = wait_global_resource_tts_job(
        broker,
        started.handle,
        timeout=0,
        polling_interval=0.1,
        gateway=object(),
        now=11,
        transport=object(),
        now_provider=lambda: 11,
        clock_ns=_clock(250, 260, 270),
        sleeper=lambda _seconds: None,
        monotonic=lambda: 0.0,
        waiter=lambda *_args, **_kwargs: TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS),
        lease_margin_ns=1,
    )

    assert waited.status == TTS_GLOBAL_RESOURCE_TERMINAL
    assert broker.lease_view(started.handle.resource_receipt.lease_id).status == "expired"
    assert broker.snapshot()["active_count"] == 0
    assert [event["event_type"] for event in broker.events()] == [
        "admitted",
        "activity_bound",
        "cleanup_required",
        "activity_stopped",
        "expired",
    ]


def test_tts_cancellation_releases_only_after_exact_success(tmp_path: Path):
    broker = _broker(tmp_path / "success")
    started = start_global_resource_tts_job(
        broker,
        _request(),
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(1_000_000_000, 1_000_000_100),
        starter=lambda **_kwargs: TtsJobStartOutcome(
            TTS_JOB_START_SUCCESS,
            handle=_tts_handle(),
        ),
    )
    assert started.handle is not None
    cancelled = cancel_global_resource_tts_job(
        broker,
        started.handle,
        gateway=object(),
        now=11,
        transport=object(),
        clock_ns=_clock(1_100_000_000, 1_100_000_100),
        canceller=lambda *_args, **_kwargs: TtsJobCancellationOutcome(
            TTS_JOB_CANCEL_SUCCESS
        ),
    )
    assert cancelled.status == TTS_GLOBAL_RESOURCE_TERMINAL
    assert broker.snapshot()["active_count"] == 0

    retained_broker = _broker(tmp_path / "retained")
    retained_start = start_global_resource_tts_job(
        retained_broker,
        _request(),
        gateway=object(),
        request=object(),
        now=10,
        transport=object(),
        clock_ns=_clock(1_000_000_000, 1_000_000_100),
        starter=lambda **_kwargs: TtsJobStartOutcome(
            TTS_JOB_START_SUCCESS,
            handle=_tts_handle(),
        ),
    )
    assert retained_start.handle is not None
    retained = cancel_global_resource_tts_job(
        retained_broker,
        retained_start.handle,
        gateway=object(),
        now=11,
        transport=object(),
        clock_ns=_clock(1_100_000_000),
        canceller=lambda *_args, **_kwargs: TtsJobCancellationOutcome(
            TTS_JOB_CANCEL_RESPONSE
        ),
    )
    assert retained.status == TTS_GLOBAL_RESOURCE_RETAINED
    assert retained_broker.snapshot()["active_count"] == 1
