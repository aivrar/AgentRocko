"""One canonical commit makes explicitly shared child handles usable."""
from dataclasses import replace

import pytest

from agent_rocko.agent_graph_contracts import AgentVisibilityGrant
from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
from agent_rocko.mediated_application_services import _typed_request
from .test_durable_agent_graph import _authority, _capsule
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry, _invoke, _ok, MANAGE


def _prepared(tmp_path):
    graph = _authority(tmp_path)
    graph.create_capsule(_capsule('rocko', parent=None, kind='master_orchestrator', depth=8,
                                 created_at_ns=1), expected_graph_revision=0, command_id='root')
    child = _capsule('shared-child', parent='rocko', kind='worker', depth=0, created_at_ns=2)
    grant = AgentVisibilityGrant(1, 'graph-1', 'initial-user', child.capsule_id,
                                'user', 'user', 'capsule', child.capsule_id,
                                ('discover', 'read_content'), 2, None, None, 0)
    return graph, child, grant


def test_shared_creation_is_atomic_and_reconstructs_with_existing_events(tmp_path):
    graph, child, grant = _prepared(tmp_path)
    before = graph.snapshot()
    # A duplicate grant invalidates the proposed batch before any record writes.
    with pytest.raises(DurableAgentGraphConflict):
        graph.create_shared_capsule(child, (grant, grant), expected_graph_revision=before.revision,
                                    command_id='bad-create')
    assert graph.snapshot() == before
    assert not graph.event_store.read_correlation(graph.stream_id, 'bad-create')
    result = graph.create_shared_capsule(child, (grant,), expected_graph_revision=before.revision,
                                        command_id='shared-create')
    assert [event.event_type for event in result.events] == ['agent_graph.capsule_created', 'agent_graph.visibility_granted']
    assert _authority(tmp_path).snapshot() == result.snapshot
    assert result.snapshot.grants == (grant,)


def test_shared_creation_retry_is_exact_and_does_not_restore_revoked_grants(tmp_path):
    graph, child, grant = _prepared(tmp_path)
    first = graph.create_shared_capsule(child, (grant,), expected_graph_revision=1, command_id='create')
    later = replace(child, created_at_ns=3, updated_at_ns=3)
    duplicate = graph.create_shared_capsule(later, (replace(grant, created_at_ns=3),),
        expected_graph_revision=first.snapshot.revision, command_id='create')
    assert duplicate.events == first.events
    graph.revoke_visibility_grant(grant.grant_id, expected_graph_revision=first.snapshot.revision,
        expected_grant_revision=0, revoked_at_ns=4, command_id='revoke')
    after = graph.snapshot()
    retry = graph.create_shared_capsule(later, (grant,), expected_graph_revision=after.revision, command_id='create')
    assert retry.snapshot == after
    assert retry.snapshot.grants[0].revoked_at_ns == 4
    with pytest.raises(DurableAgentGraphConflict):
        graph.create_shared_capsule(replace(child, objective='Changed scope'), (grant,),
                                    expected_graph_revision=after.revision, command_id='create')
    assert graph.snapshot() == after


def test_api_shared_child_is_readable_by_creator_parent_and_no_strangers(tmp_path):
    scenario = _Scenario(tmp_path, create_capsules=False)
    registry = _registry(scenario)
    payload = {'action': 'create', 'capsule_id': 'usable-child', 'parent_capsule_id': 'rocko',
               'capsule_kind': 'worker', 'origin': 'delegated', 'name': 'Usable child',
               'objective': 'A bounded task', 'capability_ids': [], 'project_ids': [],
               'can_create_children': False, 'max_descendant_depth': 0,
               'share_with_creator': True, 'command_id': 'create-usable'}
    first = _ok(_invoke(registry, MANAGE, payload))
    assert _ok(_invoke(registry, MANAGE, payload)) == first
    for principal in ('user', 'first-party-ui:another-window', 'capsule/rocko'):
        scenario.fabric.require_capsule_permission(principal_id=principal,
            capsule_id='usable-child', permission='read_content')
    for principal in ('unrelated-user', 'capsule/foreign'):
        with pytest.raises(PermissionError):
            scenario.fabric.require_capsule_permission(principal_id=principal,
                capsule_id='usable-child', permission='read_content')
    grants = [row for row in scenario.fabric.agent_graph.snapshot().grants if row.subject_capsule_id == 'usable-child']
    assert len(grants) == 2
    assert all('change_authority' not in row.permissions and 'publish_content' not in row.permissions for row in grants)
    payload.update(capsule_id='private-child', share_with_creator=False, command_id='private')
    _ok(_invoke(registry, MANAGE, payload))
    with pytest.raises(PermissionError):
        scenario.fabric.require_capsule_permission(principal_id='user', capsule_id='private-child', permission='read_content')


def test_only_new_discovery_defaults_to_explicit_shared_creation():
    for version in range(1, 10):
        old = _typed_request('application.orchestrators.create', 'capsule/rocko', discovery_version=version)
        assert 'share_with_creator' not in old['defaults']
        assert 'share_with_creator' not in old['schema']['properties']
    current = _typed_request('application.orchestrators.create', 'capsule/rocko', discovery_version=10)
    assert current['defaults']['share_with_creator'] is True
    assert current['effect'] == 'coordination'
