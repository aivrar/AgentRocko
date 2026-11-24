import pytest

from agent_rocko.runtime_limits import (
    TTS_CPU_POOL_ORIGIN, bounded_native_cpu_environment,
    capture_tts_cpu_pool_origin, restore_tts_cpu_pool_origin,
)


@pytest.mark.parametrize('user,expected', [({}, 3), ({'OMP_NUM_THREADS': '2'}, 2),
                                         ({'OMP_NUM_THREADS': '8'}, 3)])
def test_speech_worker_uses_its_claim_without_inheriting_gateway_defaults(user, expected):
    caller = {**user, 'UNRELATED_SECRET': 'not transferred into origin'}
    raw = capture_tts_cpu_pool_origin(caller)
    assert 'SECRET' not in raw and 'not transferred' not in raw
    gateway = bounded_native_cpu_environment(caller, threads=1)
    gateway[TTS_CPU_POOL_ORIGIN] = raw
    assert gateway['OMP_NUM_THREADS'] == '1'
    worker = bounded_native_cpu_environment(restore_tts_cpu_pool_origin(gateway), threads=3)
    assert worker['OMP_NUM_THREADS'] == worker['MKL_NUM_THREADS'] == str(expected)
    assert gateway['OMP_NUM_THREADS'] == '1'  # No mutation of the gateway.
    assert bounded_native_cpu_environment(restore_tts_cpu_pool_origin(gateway), threads=1)['OMP_NUM_THREADS'] == '1'


@pytest.mark.parametrize('raw', [None, '{', '[]', '{"UNKNOWN":"4"}', '{"OMP_NUM_THREADS":4}',
                               '{"OMP_NUM_THREADS":"999999"}', '{"OMP_NUM_THREADS":"0"}'])
def test_old_or_invalid_origin_keeps_existing_conservative_caps(raw):
    gateway = {'OMP_NUM_THREADS': '1'}
    if raw is not None:
        gateway[TTS_CPU_POOL_ORIGIN] = raw
    worker = restore_tts_cpu_pool_origin(gateway)
    assert worker == gateway
