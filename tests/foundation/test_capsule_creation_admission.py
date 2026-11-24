"""Creation admission uses real graph/journal stores; lineage resolution is a fixture."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.workflow_delivery_journal import WorkflowContinuationLimits
from .test_conversation_branches import setup, request

ORIGIN = {'kind': 'manual_workflow', 'command_id': 'admission-test'}


def coordinated(fabric, monkeypatch):
    monkeypatch.setattr('agent_rocko.orchestrator_application_services.resolve_workflow_continuation',
                        lambda *a, **k: {'origin': ORIGIN})
    context = ApplicationServiceContext('create', ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:manage',)),
        operation_id='op', mediated_workload_id='work', mediated_lease_id='lease',
        mediated_fencing_token=1, coordination_action='create')
    return context, fabric.task_workspace_authority.runtime.delivery.journal


def worker(shared=False, child='child'):
    payload = request('fresh', child=child)
    payload.pop('conversation')
    return {**payload, 'capsule_kind': 'worker', 'share_with_creator': shared}


@pytest.mark.parametrize('change', [
    {'extra': True}, {'conversation': {'mode': 'sterile'}}, {'capsule_kind': 'unknown'},
    {'capsule_id': '../invalid'}, {'max_descendant_depth': 31},
])
def test_invalid_create_can_be_corrected_without_spending_slot(tmp_path, monkeypatch, change):
    fabric, _, registry, _ = setup(tmp_path)
    context, journal = coordinated(fabric, monkeypatch)
    before = fabric.agent_graph.snapshot()
    response = registry.invoke('orchestrators.manage', context, {**worker(), **change})
    assert not response.ok
    assert fabric.agent_graph.snapshot() == before
    assert not journal._events('root', journal.root_id(ORIGIN))
    result = registry.invoke('orchestrators.manage', context, worker())
    assert result.ok, result
    assert set(journal.root(journal.root_id(ORIGIN))['capsules']) == {'child'}


@pytest.mark.parametrize('shared', [False, True])
def test_existing_capsule_cannot_spend_a_new_task_slot(tmp_path, monkeypatch, shared):
    fabric, _, registry, user = setup(tmp_path)
    context, journal = coordinated(fabric, monkeypatch)
    payload = worker(shared)
    assert registry.invoke('orchestrators.manage', user, payload).ok
    before = fabric.agent_graph.snapshot()
    for command in (payload['command_id'], 'another-command'):
        response = registry.invoke('orchestrators.manage', context, {**payload, 'command_id': command})
        assert not response.ok
        assert not journal._events('root', journal.root_id(ORIGIN))
        assert fabric.agent_graph.snapshot() == before


@pytest.mark.parametrize('kind', ['plain', 'shared', 'conversation'])
def test_exact_retries_do_not_create_or_renew_and_changed_requests_fail(tmp_path, monkeypatch, kind):
    fabric, _, registry, _ = setup(tmp_path)
    context, journal = coordinated(fabric, monkeypatch)
    payload = request('fresh') if kind == 'conversation' else worker(kind == 'shared')
    first = registry.invoke('orchestrators.manage', context, payload)
    assert first.ok, first
    graph, saved = fabric.agent_graph.snapshot(), journal.root(journal.root_id(ORIGIN))
    assert registry.invoke('orchestrators.manage', context, payload).ok
    for change in ({'objective': 'Different work'}, {'command_id': 'changed-command'},
                   {'isolation_level': 'logical'} if 'isolation_level' not in payload else {'origin': 'manual'}):
        assert not registry.invoke('orchestrators.manage', context, {**payload, **change}).ok
    assert fabric.agent_graph.snapshot() == graph
    assert journal.root(journal.root_id(ORIGIN)) == saved


def test_uncertain_graph_write_keeps_reservation_for_exact_retry(tmp_path, monkeypatch):
    fabric, _, registry, _ = setup(tmp_path)
    context, journal = coordinated(fabric, monkeypatch)
    append = fabric.event_store.append_command

    def interrupted(**kwargs):
        if kwargs['stream_id'] == fabric.agent_graph.stream_id:
            raise RuntimeError('graph write interrupted')
        return append(**kwargs)

    monkeypatch.setattr(fabric.event_store, 'append_command', interrupted)
    payload = request('fresh')
    assert not registry.invoke('orchestrators.manage', context, payload).ok
    saved = journal.root(journal.root_id(ORIGIN))
    assert set(saved['capsules']) == {'branch'}
    monkeypatch.setattr(fabric.event_store, 'append_command', append)
    assert not registry.invoke('orchestrators.manage', context, {**payload, 'objective': 'changed'}).ok
    assert registry.invoke('orchestrators.manage', context, payload).ok
    assert journal.root(journal.root_id(ORIGIN)) == saved


def test_last_slot_and_concurrent_duplicate_cannot_publish_extra_capsules(tmp_path, monkeypatch):
    fabric, _, registry, _ = setup(tmp_path)
    context, journal = coordinated(fabric, monkeypatch)
    journal.limits = WorkflowContinuationLimits(max_capsules=1)

    def create(index):
        return registry.invoke('orchestrators.manage', replace(context, request_id='create-'+str(index)),
                               {**worker(), 'command_id': 'create-'+str(index)})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(create, range(2)))
    assert sum(r.ok for r in responses) == 1, responses
    assert set(journal.root(journal.root_id(ORIGIN))['capsules']) == {'child'}
    graph = fabric.agent_graph.snapshot()
    denied = registry.invoke('orchestrators.manage', context, request('fresh', child='over-limit'))
    assert not denied.ok
    assert fabric.agent_graph.snapshot() == graph
    from .test_conversation_branches import events
    assert not events(fabric, 'over-limit')


def test_invalid_workspace_conversation_does_not_reserve_capsule(tmp_path, monkeypatch):
    from .test_workspace_session_release import _fork_fixture
    fabric, registry, _, payload = _fork_fixture(tmp_path)
    context, journal = coordinated(fabric, monkeypatch)
    invalid = deepcopy(payload)
    invalid['conversation']['experiment_id'] = 'missing-copy'
    response = registry.invoke('orchestrators.manage', context, invalid)
    assert not response.ok
    assert not journal._events('root', journal.root_id(ORIGIN))
    assert registry.invoke('orchestrators.manage', context, payload).ok
