"""Fresh-data validation and the actual app shutdown owner, without Windows processes."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from agent_rocko import host_resource_pressure as pressure
from agent_rocko import windows_resource_counter as bridge
from .test_distro_runtime import _environment
from agent_rocko.distro_runtime import DistroRuntimeComposition


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(pressure, '_WINDOWS_COUNTER', None)
    monkeypatch.setattr(pressure, '_WINDOWS_COUNTER_KEY', None)
    monkeypatch.setattr(pressure, '_WINDOWS_COUNTER_STOPPED', False)
    created = []
    replies = []
    class Counter:
        def __init__(self, arguments, *, ready_line):
            assert ready_line == b'AR_COUNTER_READY_V1'
            self.arguments = arguments
            self.closed = False
            created.append(self)
        def ensure_ready(self):
            self.prepared = True
        def query(self):
            result = replies.pop(0)
            if isinstance(result, Exception):
                raise result
            return json.dumps(result).encode()
        def close(self):
            self.closed = True
    monkeypatch.setattr(bridge, 'WindowsCounterProcess', Counter)
    yield SimpleNamespace(created=created, replies=replies)
    pressure.close_windows_host_counter()


def observation(available=80):
    return dict(ram_total_bytes=100, ram_available_bytes=available, cpu_busy_fraction=.1)


def test_reuse_process_never_reuses_a_healthy_sample(session):
    session.replies.extend([observation(), observation(30)])
    assert pressure._windows_session_host('fixed') == observation()
    assert pressure._windows_session_host('fixed') == observation(30)
    assert len(session.created) == 1 and not session.replies
    assert session.created[0].arguments[-1] == pressure._WINDOWS_SESSION_QUERY


@pytest.mark.parametrize('bad', [observation(True), dict(observation(), cpu_busy_fraction=float('nan')),
    dict(observation(), memory_details={'commit_limit_bytes': True, 'commit_used_bytes': 0})])
def test_bad_sample_discards_the_session_without_returning_earlier_health(session, bad):
    session.replies.extend([observation(), bad])
    assert pressure._windows_session_host('fixed') == observation()
    with pytest.raises(ValueError):
        pressure._windows_session_host('fixed')
    assert session.created[0].closed and pressure._WINDOWS_COUNTER is None
    assert not session.replies


@pytest.mark.parametrize('kind', ['timeout', 'exit', 'output_limit'])
def test_transport_failure_keeps_the_existing_finite_diagnostic(session, kind):
    session.replies.append(bridge.CounterProcessFailure(kind))
    with pytest.raises(pressure._CounterFailure) as error:
        pressure._windows_session_host('fixed')
    assert pressure._observation_failure_code(error.value, 'windows') == 'windows_' + kind
    assert len(session.created) == 1 and not session.replies


def test_real_shutdown_owner_closes_counter_even_when_another_participant_fails(session, monkeypatch, tmp_path):
    _environment(monkeypatch, tmp_path)
    session.replies.append(observation())
    pressure._windows_session_host('fixed')
    class FailedParticipant:
        participant_id = 'deliberately-failed-test-owner'
        def stop(self):
            raise RuntimeError('isolated failure')
    composition = DistroRuntimeComposition.from_environment()
    from agent_rocko.distro_containment import DistroShutdownIncomplete
    with pytest.raises(DistroShutdownIncomplete):
        composition.shutdown((FailedParticipant(),), started_at_ns=100)
    result = composition.coordinator().load_shutdown_receipt(composition.shutdown_id)
    assert not result.clean and session.created[0].closed
    assert pressure._WINDOWS_COUNTER_STOPPED
    with pytest.raises(RuntimeError, match='stopped'):
        pressure._windows_session_host('fixed')
    assert len(session.created) == 1


def test_one_shot_query_and_safety_limits_are_unchanged():
    # Includes the Windows 11 GetPerformanceInfo.SystemCache wrap guard.
    assert hashlib.sha256(pressure._WINDOWS_QUERY.encode()).hexdigest() == 'dc2b4dc8d952913b089b2cb527e3508eecb5e2df931f60d8748ce674c7ae90ed'
    assert pressure._MAX_COLLECTION_AGE_SECONDS == 3
    assert pressure.BATCH_CPU_BUSY_LIMIT == .85
