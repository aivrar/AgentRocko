"""Requested speech placement stays exact, safe and independent of GPU pressure."""
import pytest

from agent_rocko.tts_placement import normalize_part_placement, plan_placement
from agent_rocko.tts_capacity_preflight import review_tts_capacity
from agent_rocko.tts_engine_registry import TTS_ENGINES

PARTS = {'backbone': {'vram_gb': 8, 'cpu_ok': False},
         'codec': {'vram_gb': 2, 'cpu_ok': True},
         'encoder': {'vram_gb': 1, 'cpu_ok': True}}
MAP = {'backbone': 'cuda:1', 'codec': 'cuda:0', 'encoder': 'cuda:0'}


def devices(second_mb=12288):
    return [{'id': 'cuda:1', 'vram_free_mb': 24576, 'compute_capability': 8.6},
            {'id': 'cuda:0', 'vram_free_mb': second_mb, 'compute_capability': 8.6}]


def test_explicit_split_is_honored_even_when_every_part_would_fit_one_card():
    plan = plan_placement(PARTS, None, devices(), reserve_gb=1.5, placement=MAP)
    assert plan['status'] == 'ready' and plan['placement'] == MAP
    assert plan['vram_mb_by_device'] == {'cuda:1': 8192, 'cuda:0': 3584}
    assert plan['primary'] == 'cuda:1'


@pytest.mark.parametrize('placement', [
    {}, {'backbone': 'cuda:1'}, {**MAP, 'extra': 'cpu'},
    {**MAP, 'codec': 'cuda:44;echo'}, {**MAP, 'codec': 1},
    {**MAP, 'backbone': 'cpu'},
])
def test_incomplete_unknown_or_unsupported_parts_fail_before_admission(placement):
    with pytest.raises(ValueError):
        plan_placement(PARTS, None, devices(), reserve_gb=1.5, placement=placement)


def test_explicit_map_aggregates_secondary_parts_context_and_reserve():
    assert plan_placement(PARTS, None, devices(5120), reserve_gb=1.5, placement=MAP)['status'] == 'ready'
    refused = plan_placement(PARTS, None, devices(5119), reserve_gb=1.5, placement=MAP)
    assert refused['status'] == 'blocked' and refused['required_mb'] == 5120
    assert refused['placement'] == {}  # no silent fallback to the empty3090


def test_primary_conflict_fails_and_cpu_codec_is_supported():
    with pytest.raises(ValueError, match='main device'):
        plan_placement(PARTS, 'cuda:0', devices(), reserve_gb=1.5, placement=MAP)
    cpu = {**MAP, 'codec': 'cpu'}
    plan = plan_placement(PARTS, None, devices(), reserve_gb=1.5, placement=cpu)
    assert plan['placement'] == cpu and plan['cpu_parts'] == ['codec']


def test_gpu_required_backbone_still_allows_declared_cpu_codec(monkeypatch):
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': PARTS,
                        'requires_gpu': True, 'min_compute_capability': 8.9})
    cpu = {**MAP, 'codec': 'cpu'}
    assert normalize_part_placement('bark', cpu) == cpu
    with pytest.raises(ValueError):
        normalize_part_placement('bark', dict.fromkeys(PARTS, 'cpu'))
    refused = review_tts_capacity('bark', None, placement=MAP, observe_devices=devices)
    assert refused['status'] == 'blocked' and 'not available or supported' in refused['reason']


def test_supported_whole_cpu_map_never_probes_cuda():
    def no_gpu_probe():
        raise AssertionError('Whole CPU placement should not observe CUDA')
    result = review_tts_capacity('whisper', None, placement={'model': 'cpu'}, observe_devices=no_gpu_probe)
    assert result['status'] == 'ready' and result['placement'] == {'model': 'cpu'}
