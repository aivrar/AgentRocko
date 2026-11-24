"""Limits piece 4: a generated resource budget can be re-derived for the host AR runs on now; a hand-edited one is
kept. (Helper only: the start-up path does not call it yet; see the piece's report.)"""
import pytest

from agent_rocko import product_resource_policy as policy
from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
from agent_rocko.product_resource_policy import (ProductHostCapacity, build_default_product_resource_configuration,
                                                 follow_host_capacity, generated_capacity)
from agent_rocko.resource_contracts import ResourceVector

GIB = 1024**3
SMALL = ProductHostCapacity(4_000, 8 * GIB, 128)
LARGE = ProductHostCapacity(32_000, 64 * GIB, 256, {"GPU-a": 24 * GIB, "GPU-b": 12 * GIB})
PHASES = {"chat": "openai.codex-cli", "worker": "openai.codex-cli", "reviewer": "xai.grok-cli"}


def saved(capacity):
    """What a first start writes: the generated policy with this host's route slots, through JSON as on disk."""
    configuration = build_default_product_resource_configuration(capacity).with_phase_provider_routes(
        PHASES, background_slots=2, pool_provider_slots={"openrouter": 3}, upgrade_generated_defaults=False)
    return GlobalResourceConfiguration.from_json(configuration.to_json())


def slots(configuration):
    budget = configuration.budget
    return ({key: dict(getattr(budget, key).provider_slots_by_provider)
             for key in ("total", "interactive_reserve", "recovery_reserve")},
            {name: dict(vector.provider_slots_by_provider) for name, vector in configuration.phase_resources.items()})


@pytest.mark.parametrize("first, second", [(SMALL, LARGE), (LARGE, SMALL)])
def test_a_generated_budget_follows_the_host(first, second):
    before = saved(first)
    assert generated_capacity(before) is not None
    after = follow_host_capacity(before, observe_capacity=lambda: second)
    expected = build_default_product_resource_configuration(second)
    physical = lambda vector: {k: v for k, v in vector.as_dict().items() if k != "provider_slots_by_provider"}
    for key in ("total", "interactive_reserve", "recovery_reserve"):
        assert physical(getattr(after.budget, key)) == physical(getattr(expected.budget, key))
    for name in after.phase_resources:
        assert physical(after.phase_resources[name]) == physical(expected.phase_resources[name])
    assert after.budget.total.cpu_millicores == second.cpu_millicores * 9 // 10
    assert after.budget.total.ram_bytes == second.ram_bytes * 3 // 4
    assert set(after.budget.total.vram_bytes_by_device) == set(second.vram_bytes_by_device)
    # Route settings stay; the result is still generated (so the next machine is followed too) and saves cleanly.
    assert slots(after) == slots(before)
    assert after.provider_quota_limits == before.provider_quota_limits
    assert after.lease_duration_seconds == before.lease_duration_seconds
    assert generated_capacity(after) is not None
    assert GlobalResourceConfiguration.from_json(after.to_json()).to_json() == after.to_json()


def test_the_same_host_changes_nothing():
    before = saved(LARGE)
    assert follow_host_capacity(before, observe_capacity=lambda: LARGE) is before


def test_a_hand_edited_budget_is_kept():
    before = saved(SMALL)
    value = before.as_dict()
    value["phase_resources"]["worker"]["cpu_millicores"] = 400  # One number changed by hand.
    edited = GlobalResourceConfiguration.from_dict(value)
    assert generated_capacity(edited) is None
    assert follow_host_capacity(edited, observe_capacity=lambda: LARGE) is edited
    value = before.as_dict()
    value["budget"]["total"]["ram_bytes"] *= 2  # The total raised by hand; its reserves no longer match a host.
    raised = GlobalResourceConfiguration.from_dict(value)
    assert follow_host_capacity(raised, observe_capacity=lambda: LARGE) is raised
    value = before.as_dict()
    value["lease_duration_seconds"] = 3600
    longer = GlobalResourceConfiguration.from_dict(value)
    assert follow_host_capacity(longer, observe_capacity=lambda: LARGE) is longer


def test_an_unreadable_or_too_small_host_keeps_the_saved_budget():
    before = saved(LARGE)
    def fails():
        raise RuntimeError("cgroup memory limit changed during observation")
    assert follow_host_capacity(before, observe_capacity=fails) is before
    tiny = ProductHostCapacity(500, 8 * GIB, 128)
    assert follow_host_capacity(before, observe_capacity=lambda: tiny) is before


def test_a_failed_gpu_query_fails_the_observation_but_no_tool_is_no_gpu(monkeypatch):
    monkeypatch.setattr(policy, "observe_nvidia_devices", lambda: (_ for _ in ()).throw(OSError("busy")))
    with pytest.raises(policy._GpuProbeFailed):
        policy._strict_gpu_observer()
    monkeypatch.setattr(policy, "observe_nvidia_devices", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    with pytest.raises(FileNotFoundError):
        policy._strict_gpu_observer()
    before = saved(LARGE)
    def gpu_busy():
        raise policy._GpuProbeFailed("OSError")
    assert follow_host_capacity(before, observe_capacity=gpu_busy) is before


def test_older_generated_shapes_are_left_to_their_own_upgrades():
    legacy = policy._default_configuration(SMALL, concurrent_chats=1)
    assert generated_capacity(legacy) is None
    assert isinstance(legacy.budget.total, ResourceVector)
