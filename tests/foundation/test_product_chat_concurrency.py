"""Default foreground concurrency remains admitted, finite and upgrade-safe."""
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.product_resource_policy import (ProductHostCapacity,
    build_default_product_resource_configuration, _default_configuration,
    upgrade_generated_chat_concurrency)
from agent_rocko.resource_authority import ResourceAuthorityState, _RESOURCE_SCALAR_FIELDS, _partition_limit, reserve


@pytest.mark.parametrize('cpu,ram', [(1000, 2), (12000, 52)])
def test_two_chats_are_guaranteed_and_more_use_free_room(cpu, ram):
    config = build_default_product_resource_configuration(ProductHostCapacity(cpu, ram*1024**3, 64))
    chat, budget = config.phase_resources['chat'], config.budget

    def fill(state):
        count = 0
        while True:
            decision, after = reserve(state, dict(request_id=f'chat-{count}',
                admission_class={'name':'interactive'}, requested=chat.as_dict()))
            if not decision.admitted:
                return count
            state, count = after, count + 1

    room = min((getattr(budget.total, name) - getattr(budget.recovery_reserve, name)) // getattr(chat, name)
               for name in _RESOURCE_SCALAR_FIELDS if getattr(chat, name))
    assert fill(ResourceAuthorityState(budget)) == room >= 2
    batch = replace(_partition_limit(ResourceAuthorityState(budget), 'batch'), provider_slots_by_provider={})
    decision, full = reserve(ResourceAuthorityState(budget), dict(request_id='batch',
        admission_class={'name':'batch'}, requested=batch.as_dict()))
    assert decision.admitted and fill(full) == 2
    assert config.phase_resources['chat'].cpu_millicores == config.budget.recovery_reserve.cpu_millicores
    assert config.phase_resources['chat'].ram_bytes * 2 <= config.budget.interactive_reserve.ram_bytes


@pytest.mark.parametrize('changed', ['none', 'ram', 'cpu', 'phase', 'host'])
def test_only_exact_old_host_defaults_upgrade(changed):
    capacity = ProductHostCapacity(12000, 52*1024**3, 64)
    config = _default_configuration(capacity, concurrent_chats=1)
    config = replace(config, budget=replace(config.budget,
        total=replace(config.budget.total, provider_slots_by_provider={'deepseek':1})),
        phase_resources={**config.phase_resources,
            'chat':replace(config.phase_resources['chat'], provider_slots_by_provider={'deepseek':1})})
    if changed in ('ram', 'cpu'):
        field = 'ram_bytes' if changed == 'ram' else 'cpu_millicores'
        budget = replace(config.budget, total=replace(config.budget.total,
            **{field:getattr(config.budget.total, field)+1}))
        config = replace(config, budget=budget)
    elif changed == 'phase':
        config = replace(config, phase_resources={**config.phase_resources,
            'chat':replace(config.phase_resources['chat'], ram_bytes=config.phase_resources['chat'].ram_bytes-1)})
    observed = replace(capacity, ram_bytes=capacity.ram_bytes+1024**3) if changed == 'host' else capacity
    upgraded = upgrade_generated_chat_concurrency(config, lambda:observed)
    if changed != 'none':
        assert upgraded is config
        return
    assert upgraded.budget.interactive_reserve.process_slots == 2
    assert upgraded.budget.total == config.budget.total
    assert upgraded.budget.recovery_reserve == config.budget.recovery_reserve
    assert upgraded.phase_resources['worker'] == config.phase_resources['worker']
    assert upgraded.phase_resources['chat'].provider_slots_by_provider == {'deepseek':1}
    assert upgrade_generated_chat_concurrency(upgraded,
        lambda:pytest.fail('already upgraded must not rescan host')) is upgraded



@pytest.mark.parametrize('case', ['generated', 'custom', 'host_changed', 'has_network'])
def test_a_generated_default_without_worker_network_gets_the_current_default(case):
    # Source201: public research needs worker network accounting; an untouched old default gets it, nothing else does.
    from agent_rocko.product_resource_policy import add_generated_network_accounting
    capacity = ProductHostCapacity(12000, 52*1024**3, 64)
    default = build_default_product_resource_configuration(capacity)
    config = replace(default, budget=replace(default.budget, total=replace(default.budget.total,
        network_send_bytes_per_second=0, provider_slots_by_provider={'grok': 1})), phase_resources={**default.phase_resources,
        'worker': replace(default.phase_resources['worker'], network_receive_bytes_per_second=0,
                          network_send_bytes_per_second=0, provider_slots_by_provider={'grok': 1})})
    if case == 'custom':
        config = replace(config, phase_resources={**config.phase_resources, 'worker': replace(
            config.phase_resources['worker'], ram_bytes=config.phase_resources['worker'].ram_bytes - 1)})
    elif case == 'has_network':
        config = default
    observed = replace(capacity, ram_bytes=capacity.ram_bytes + 1024**3) if case == 'host_changed' else capacity
    upgraded = add_generated_network_accounting(config, (lambda: pytest.fail('has network: no rescan'))
                                                if case == 'has_network' else (lambda: observed))
    if case != 'generated':
        assert upgraded is config
        return
    worker, wanted = upgraded.phase_resources['worker'], default.phase_resources['worker']
    assert worker.network_receive_bytes_per_second == wanted.network_receive_bytes_per_second > 0
    assert worker.network_send_bytes_per_second == wanted.network_send_bytes_per_second > 0
    assert worker.provider_slots_by_provider == {'grok': 1}
    assert upgraded.budget.total.network_send_bytes_per_second == default.budget.total.network_send_bytes_per_second > 0
    assert upgraded.budget.interactive_reserve == config.budget.interactive_reserve
    assert {k: v for k, v in upgraded.phase_resources.items() if k != 'worker'} == {
        k: v for k, v in config.phase_resources.items() if k != 'worker'}
    assert add_generated_network_accounting(upgraded, lambda: pytest.fail('already upgraded: no rescan')) is upgraded


@pytest.mark.parametrize(('failure', 'error_type'), [
    ('malformed', RuntimeError), ('unreadable', OSError), ('too_small', RuntimeError),
    ('zero_pids', ValueError), ('allocation_limit', RuntimeError), ('gpu_timeout', subprocess.TimeoutExpired),
])
def test_an_unobservable_host_keeps_the_saved_configuration_for_both_legacy_upgrades(
        failure, error_type, monkeypatch, tmp_path):
    # F1: a malformed or unreadable cgroup limit during legacy migration must not stop startup or reconciliation.
    from agent_rocko import linux_allocation_limits, product_resource_policy as policy

    capacity = ProductHostCapacity(12000, 52*1024**3, 64)
    single = _default_configuration(capacity, concurrent_chats=1)
    default = build_default_product_resource_configuration(capacity)
    no_network = replace(default, budget=replace(default.budget, total=replace(default.budget.total,
        network_send_bytes_per_second=0)), phase_resources={**default.phase_resources,
        'worker': replace(default.phase_resources['worker'], network_receive_bytes_per_second=0,
                          network_send_bytes_per_second=0)})
    monkeypatch.setattr(policy.os, 'sched_getaffinity', lambda _: set(range(12)), raising=False)
    monkeypatch.setattr(policy.os, 'sysconf', lambda name: {
        'SC_PAGE_SIZE': 4096, 'SC_PHYS_PAGES': capacity.ram_bytes // 4096,
    }[name], raising=False)
    (tmp_path / 'pids.max').write_text('0\n' if failure == 'zero_pids' else '64\n', encoding='ascii')
    gpu_observer = list
    if failure == 'malformed':
        (tmp_path / 'cpu.max').write_text('broken\n', encoding='ascii')
    elif failure == 'unreadable':
        (tmp_path / 'memory.max').mkdir()
    elif failure == 'too_small':
        (tmp_path / 'cpu.max').write_text('50000 100000\n', encoding='ascii')
    elif failure == 'allocation_limit':
        monkeypatch.setattr(policy, 'Path', lambda _: tmp_path)
        monkeypatch.setattr(policy, 'sys', SimpleNamespace(platform='linux'))
        (tmp_path / 'self').mkdir()
        (tmp_path / 'self' / 'cgroup').write_text('0::/first\n0::/second\n', encoding='ascii')
        read_allocation = linux_allocation_limits.effective_allocation_limits
        monkeypatch.setattr(linux_allocation_limits, 'effective_allocation_limits', lambda: read_allocation(tmp_path))
    elif failure == 'gpu_timeout':
        def gpu_observer():
            raise subprocess.TimeoutExpired('gpu-inventory', 1)

    observe_host = policy.observe_product_host_capacity

    def observe_saved_host(*, strict_limits=False):
        return observe_host(cgroup_root=tmp_path, gpu_observer=gpu_observer, strict_limits=strict_limits)

    def observe_strictly():
        return observe_saved_host(strict_limits=True)

    notes = []
    monkeypatch.setattr(policy, 'note_failure', lambda event, *args, **kwargs: notes.append((event, kwargs['error'])))
    assert policy.upgrade_generated_chat_concurrency(single, observe_strictly) is single
    assert policy.add_generated_network_accounting(no_network, observe_strictly) is no_network

    monkeypatch.setattr(policy, 'observe_product_host_capacity', observe_saved_host)
    routes = {'chat': 'deepseek', 'worker': 'deepseek', 'reviewer': 'deepseek'}
    for saved in (single, no_network):
        assert saved.with_phase_provider_routes(routes) == saved.with_phase_provider_routes(
            routes, upgrade_generated_defaults=False,
        )
    assert [event for event, _ in notes] == ['resources.legacy_upgrade_unobserved'] * 4
    assert all(isinstance(error, error_type) for _, error in notes)
