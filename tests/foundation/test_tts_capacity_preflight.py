"""Read-only speech capacity review must agree with donor load admission."""

import ast
from pathlib import Path
import subprocess

import pytest

from agent_rocko.tts_capacity_preflight import (
    TTS_MODEL_VRAM_ESTIMATE_GB,
    review_tts_capacity,
)


def test_capacity_estimates_match_donor_worker_admission() -> None:
    donor = Path(__file__).parents[2] / "config/product/donor-source/tts-backend/config.py"
    source = ast.parse(donor.read_text(encoding="utf-8"))
    estimates = next(
        ast.literal_eval(node.value)
        for node in source.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "MODEL_VRAM_ESTIMATE_GB"
                for target in node.targets)
    )
    # The donor is a frozen reference: engines it knew keep its estimates, and
    # every engine AR plans (including later additions) has an estimate.
    assert {model: TTS_MODEL_VRAM_ESTIMATE_GB[model] for model in estimates} == estimates
    from agent_rocko.tts_engine_registry import ENGINE_IDS

    assert set(TTS_MODEL_VRAM_ESTIMATE_GB) == set(ENGINE_IDS)


def test_gpu_review_reports_live_headroom_without_starting_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TTS_SERVER_GPU_RESERVE_GB", "1.5")
    def devices():
        return [{"id": "cuda:0", "vram_free_mb": 10 * 1024}]
    blocked = review_tts_capacity("whisper", "cuda:0", observe_devices=lambda: [
        {"id": "cuda:0", "vram_free_mb": 1024}])
    assert (blocked["status"], blocked["free_mb"], blocked["estimate_mb"],
            blocked["required_mb"]) == ("blocked", 1024, 1024, 2560)
    assert "checked again at load" in blocked["reason"]
    ready = review_tts_capacity("speecht5", None, observe_devices=devices)
    assert (ready["status"], ready["device"], ready["required_mb"]) == (
        "ready", "cuda:0", 2560,
    )
    assert review_tts_capacity("whisper", "cuda:1", observe_devices=devices)["status"] == "blocked"


def test_cpu_and_unknown_gpu_review_do_not_claim_unobserved_capacity() -> None:
    def must_not_probe():
        raise AssertionError("CPU review must not inspect a GPU")

    cpu = review_tts_capacity("whisper", "cpu", observe_devices=must_not_probe)
    assert (cpu["status"], cpu["device"], cpu["free_mb"]) == ("ready", "cpu", None)
    assert review_tts_capacity("whisper", None, observe_devices=lambda: [])["device"] == "cpu"

    def timeout():
        raise subprocess.TimeoutExpired("nvidia-smi", 15)

    unknown = review_tts_capacity("whisper", "cuda:0", observe_devices=timeout)
    assert unknown["status"] == "unknown"
    assert unknown["free_mb"] is None
