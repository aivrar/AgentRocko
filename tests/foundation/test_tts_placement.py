"""Speech part placement adapts to each machine's free memory."""

import pytest

from agent_rocko.tts_placement import engine_parts, plan_placement, worker_cpu_millicores

PARTS = {
    "backbone": {"vram_gb": 8.0, "cpu_ok": False},
    "codec": {"vram_gb": 2.0, "cpu_ok": True},
    "encoder": {"vram_gb": 1.0, "cpu_ok": True},
}


def gpus(*free_gib):
    return [{"id": f"cuda:{index}", "vram_free_mb": int(value * 1024)} for index, value in enumerate(free_gib)]


def test_whole_engine_stays_on_one_gpu_when_it_fits():
    plan = plan_placement(PARTS, "cuda:0", gpus(24, 12), reserve_gb=1.5)
    assert plan["status"] == "ready"
    assert set(plan["placement"].values()) == {"cuda:0"}


def test_unrequested_device_picks_the_gpu_with_most_room():
    plan = plan_placement(PARTS, None, gpus(4, 20), reserve_gb=1.5)
    assert plan["primary"] == "cuda:1"


def test_parts_split_to_the_second_gpu_before_the_cpu():
    plan = plan_placement(PARTS, "cuda:0", gpus(10, 12), reserve_gb=1.5)
    assert plan["status"] == "ready"
    assert plan["placement"]["backbone"] == "cuda:0"
    assert plan["placement"]["codec"] == "cuda:1"
    assert plan["cpu_parts"] == []


def test_cpu_ok_parts_fall_back_to_cpu_on_a_single_small_gpu():
    plan = plan_placement(PARTS, "cuda:0", gpus(10), reserve_gb=1.5)
    assert plan["status"] == "ready"
    assert plan["placement"] == {"backbone": "cuda:0", "codec": "cpu", "encoder": "cpu"}


def test_refuses_when_the_primary_part_cannot_fit_anywhere():
    plan = plan_placement(PARTS, None, gpus(6, 6), reserve_gb=1.5)
    assert plan["status"] == "blocked"
    assert "Refusing to load" in plan["reason"]


def test_cpu_fallback_only_when_engine_allows_it_and_no_device_was_requested():
    assert plan_placement(PARTS, None, gpus(2), reserve_gb=1.5, cpu_fallback=True)["primary"] == "cpu"
    assert plan_placement(PARTS, "cuda:0", gpus(2), reserve_gb=1.5, cpu_fallback=True)["status"] == "blocked"


def test_single_part_engines_keep_the_original_gate_arithmetic():
    parts = engine_parts("bark", "fp16")
    # 6 GiB estimate + 1.5 GiB reserve, as the original worker admission computed.
    free = int((6 + 1.5) * 1024)
    assert plan_placement(parts, "cuda:0", gpus(free / 1024), reserve_gb=1.5)["status"] == "ready"
    assert plan_placement(parts, "cuda:0", gpus((free - 1) / 1024), reserve_gb=1.5)["status"] == "blocked"


def test_cpu_request_never_needs_gpu_memory():
    plan = plan_placement(PARTS, "cpu", [], reserve_gb=1.5)
    assert plan["primary"] == "cpu" and plan["vram_mb_by_device"] == {}


@pytest.mark.parametrize(("placement", "cpus", "expected"), [
    ({"model": "cuda:0"}, 64, 1000),
    ({"model": "cpu"}, 12, 3000),
    ({"backbone": "cuda:0", "codec": "cpu"}, 64, 8000),
    ({"model": "cpu"}, 2, 1000),
])
def test_cpu_budget_adapts_to_cpu_resident_parts(placement, cpus, expected):
    assert worker_cpu_millicores(placement, cpu_count=cpus) == expected


def test_feasibility_separates_machine_fit_from_current_headroom(monkeypatch):
    from agent_rocko import tts_engine_registry, tts_placement

    entry = {**tts_engine_registry.TTS_ENGINES["bark"], "min_compute_capability": 8.9, "requires_gpu": True}
    monkeypatch.setitem(tts_placement.TTS_ENGINES, "bark_fp8", entry)
    ampere = [{"id": "cuda:0", "vram_total_mb": 24576, "vram_free_mb": 2048, "compute_capability": 8.6}]
    ada = [{"id": "cuda:0", "vram_total_mb": 24576, "vram_free_mb": 2048, "compute_capability": 8.9}]
    assert tts_placement.engine_feasibility("bark_fp8", ampere)["fits"] is False
    fit = tts_placement.engine_feasibility("bark_fp8", ada)
    assert fit["fits"] is True and fit["fits_now"] is False
    assert tts_placement.engine_feasibility("bark_fp8", [])["reasons"] == ["needs a CUDA GPU"]
