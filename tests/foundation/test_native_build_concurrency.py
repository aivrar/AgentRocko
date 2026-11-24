"""Native build sizing scales with hardware without spending reserve buckets."""
import pytest

from agent_rocko.native_runtime_update import native_build_jobs
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

GIB = 1024**3


def allocation(cpu, ram_gib, slots=256, *, reserve_cpu=0, reserve_ram_gib=0,
               reserve_slots=0):
    total = ResourceVector(cpu, ram_gib * GIB, slots, 0, 0, {})
    reserve = ResourceVector(reserve_cpu, reserve_ram_gib * GIB, reserve_slots, 0, 0, {})
    return ResourceBudget(total, reserve, reserve)


@pytest.mark.parametrize("budget,expected", [
    (allocation(2000, 4, 12), 1),
    (allocation(10800, 40, reserve_cpu=1080, reserve_ram_gib=4, reserve_slots=1), 5),
    (allocation(64000, 128, reserve_cpu=6400, reserve_ram_gib=12, reserve_slots=1), 32),
    (allocation(64000, 128, 28, reserve_slots=1), 5),
    (allocation(64000, 32, reserve_ram_gib=13), 3),
    (allocation(32000, 32, reserve_cpu=14000), 4),
    (allocation(512000, 1024, 4096), 128),
])
def test_scaled_build_fits_batch_cpu_ram_and_process_capacity(budget, expected):
    jobs = native_build_jobs(budget)
    assert jobs == expected
    # Check the actual request against the broker's three batch capacities.
    for field, requested in (
        ('cpu_millicores', jobs * 1000),
        ('ram_bytes', jobs * 1536 * 1024**2 + 512 * 1024**2),
        ('process_slots', jobs * 4 + 4),
    ):
        available = getattr(budget.total, field) - getattr(budget.interactive_reserve, field) - getattr(budget.recovery_reserve, field)
        assert requested <= available
    assert jobs * 1000 <= budget.total.cpu_millicores // 2


def test_tq_keeps_its_larger_per_job_memory_estimate_and_request():
    budget = allocation(64000, 24, reserve_ram_gib=4)
    jobs = native_build_jobs(budget,
        planning_ram_per_job=6 * GIB, requested_ram_per_job=3 * GIB)
    assert jobs == 4
    assert jobs * 3 * GIB + GIB // 2 <= 16 * GIB


def test_impossible_budget_still_requests_one_and_leaves_refusal_to_the_broker():
    assert native_build_jobs(allocation(0, 0, 0)) == 1
