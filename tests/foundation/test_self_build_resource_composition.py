"""Nested offline builds reserve host resources without another inference slot."""
from dataclasses import replace

from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from .test_global_resource_broker import _request
from .test_orchestrator_fabric import _ModelRouteResolver, _route_execution_fabric


def constrained_resources():
    worker = ResourceVector(100, 256 * 1024 * 1024, 1, 1000, 1000,
        {'gpu': 100}, 1000, 1000, {'fixture.worker': 1})
    budget = ResourceBudget(
        ResourceVector(2000, 2_000_000_000, 16, 10000, 10000,
            {'gpu': 100}, 10000, 10000, {'fixture.worker': 2, 'fixture.reviewer': 2}),
        ResourceVector(500, 500_000_000, 4, 0, 0, {},
            provider_slots_by_provider={'fixture.worker': 1, 'fixture.reviewer': 1}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    )
    return budget, {phase: worker for phase in ('chat', 'worker', 'reviewer')}


def test_nested_build_uses_host_capacity_while_author_holds_last_batch_model_slot(tmp_path):
    budget, phases = constrained_resources()
    fabric, broker, _, _ = _route_execution_fabric(tmp_path, _ModelRouteResolver({}),
        budget=budget, phase_resources=phases)
    worker = phases['worker']
    author = broker.admit(_request('author', resources=worker), now_ns=100)
    assert author.admitted
    # A second inference really is forbidden; do not solve this by overcommit.
    assert not broker.admit(_request('extra-model', resources=worker), now_ns=101).admitted
    host = fabric.self_build.qualification_resources
    build = broker.admit(_request('nested-build', resources=host, workload_kind='build'), now_ns=102)
    assert build.admitted, build.reason
    assert host == replace(worker, vram_bytes_by_device={}, provider_slots_by_provider={},
        network_receive_bytes_per_second=0, network_send_bytes_per_second=0)
    assert phases['worker'] == worker


def test_explicit_qualification_budget_is_preserved(tmp_path):
    budget, phases = constrained_resources()
    explicit = replace(phases['worker'], cpu_millicores=150)
    fabric, _, _, _ = _route_execution_fabric(tmp_path, _ModelRouteResolver({}),
        budget=budget, phase_resources=phases, qualification_resources=explicit)
    assert fabric.self_build.qualification_resources == explicit
