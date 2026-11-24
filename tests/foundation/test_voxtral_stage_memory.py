import pytest

from agent_rocko.speech_worker_resources import voxtral_stage_memory_utilizations


@pytest.mark.parametrize("capacity_gib", [24, 48, 80])
def test_omni_stages_stay_within_absolute_model_reservation(capacity_gib):
    capacity, admitted = capacity_gib * 1024**3, 20 * 1024**3
    limits = voxtral_stage_memory_utilizations(capacity, admitted)
    assert limits["stage_0_gpu_memory_utilization"] * capacity == pytest.approx(16 * 1024**3)
    assert limits["stage_1_gpu_memory_utilization"] * capacity == pytest.approx(2 * 1024**3)
    assert sum(limits.values()) * capacity < admitted


@pytest.mark.parametrize("capacity,admitted", [(12,20), (20,20), (0,20), (24,0), (True,1)])
def test_impossible_or_invalid_reservations_fail_before_engine_start(capacity, admitted):
    with pytest.raises(ValueError):
        voxtral_stage_memory_utilizations(capacity, admitted)
