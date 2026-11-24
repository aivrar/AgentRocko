from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from agent_rocko.workspace_materialization import experiment_cleanup_review, remove_experiment
from agent_rocko.workspace_session_release import release_session_workspace
from .test_workspace_session_bindings import _fork_fixture as _base_fixture
from .test_global_resource_broker import _broker
from .test_conversation_branches import invoke


def _fork_fixture(tmp_path):
    result = _base_fixture(tmp_path)
    result[0].resource_broker = _broker(tmp_path)
    return result


def archive(fabric, ident):
    for status in ('cancelled', 'archived'):
        fabric.transition_capsule(capsule_id=ident, status=status, checkpoint_id=None,
                                  command_id=f'{ident}-{status}')


def release(fabric, **kwargs):
    return release_session_workspace(fabric.workspace_experiments, fabric, 'project-copy',
                                     principal_id='first-party-ui:test', **kwargs)


def test_archived_release_keeps_files_until_reviewed_cleanup_and_cannot_revive(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    root = fabric.capsule_workspace_root('branch')
    archive(fabric, 'branch')
    review = release(fabric)
    assert not review['released'] and review['conversation_count'] == 1
    with pytest.raises(WorkspaceExperimentConflict, match='review changed'):
        release(fabric, review_sha256='0'*64)
    result = release(fabric, review_sha256=review['review_sha256'])
    assert result['released'] and not result['replayed'] and root.is_dir()
    assert release(fabric, review_sha256=review['review_sha256'])['replayed']
    with pytest.raises(WorkspaceExperimentConflict, match='released'):
        fabric.capsule_workspace_root('branch')
    assert not registry.invoke('orchestrators.manage', context, payload).ok
    cleanup = experiment_cleanup_review(fabric.workspace_experiments, 'project-copy')
    remove_experiment(fabric.workspace_experiments, 'project-copy', review_sha256=cleanup['review_sha256'])
    assert not root.exists() and fabric.source_root.is_dir()
    assert release(fabric, review_sha256=review['review_sha256'])['replayed']


def test_live_descendant_and_active_session_executor_prevent_release(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    payload.update(can_create_children=True, max_descendant_depth=1)
    invoke(registry, context, payload)
    with pytest.raises(WorkspaceExperimentConflict, match='Archive'):
        release(fabric)
    fabric.create_capsule(capsule_id='child', parent_capsule_id='branch', capsule_kind='worker',
        origin='delegated', name='Child', objective='Inspect copy', isolation_level='logical',
        project_ids=[], capability_ids=['history.read'], can_create_children=False,
        max_descendant_depth=0, command_id='child-create')
    archive(fabric, 'branch')
    with pytest.raises(WorkspaceExperimentConflict, match='Archive'):
        release(fabric)
    archive(fabric, 'child')
    with fabric.event_store.acquire_execution_lease(session_stream_id(fabric._capsule_session('child'))):
        with pytest.raises(WorkspaceExperimentConflict, match='still active'):
            release(fabric)
    assert release(fabric)['conversation_count'] == 2


def test_active_resource_lease_and_cancellation_keep_ownership(tmp_path, monkeypatch):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    archive(fabric, 'branch')
    original = fabric.resource_broker.active_leases
    lease = SimpleNamespace(receipt=SimpleNamespace(request=SimpleNamespace(owner_instance_id='branch')))
    monkeypatch.setattr(fabric.resource_broker, 'active_leases', lambda: (lease,))
    with pytest.raises(WorkspaceExperimentConflict, match='resource leases'):
        release(fabric)
    monkeypatch.setattr(fabric.resource_broker, 'active_leases', original)
    review = release(fabric)
    from agent_rocko.workspace_experiments import WorkspaceExperimentCancellationError
    with pytest.raises(WorkspaceExperimentCancellationError):
        release(fabric, review_sha256=review['review_sha256'], cancel_check=lambda: True)
    with pytest.raises(WorkspaceExperimentConflict, match='retained'):
        experiment_cleanup_review(fabric.workspace_experiments, 'project-copy')


def test_interrupted_creation_release_serializes_recovery_and_permanently_refuses_retry(tmp_path, monkeypatch):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    original = fabric.event_store.append_command
    def interrupted(**kwargs):
        if kwargs['stream_id'] == fabric.agent_graph.stream_id:
            raise RuntimeError('interrupted publication')
        return original(**kwargs)
    monkeypatch.setattr(fabric.event_store, 'append_command', interrupted)
    assert not registry.invoke('orchestrators.manage', context, payload).ok
    from agent_rocko.workspace_session_bindings import session_binding
    assert session_binding(fabric.workspace_experiments, 'branch') is not None
    with fabric.event_store.acquire_execution_lease(session_stream_id(fabric._capsule_session('branch'))):
        with pytest.raises(WorkspaceExperimentConflict, match='still active'):
            release(fabric)
    with pytest.raises(PermissionError):
        release_session_workspace(fabric.workspace_experiments, fabric, 'project-copy', principal_id='other')
    review = release(fabric)
    assert review['interrupted_creation'] and review['conversation_count'] == 0
    release(fabric, review_sha256=review['review_sha256'])
    monkeypatch.setattr(fabric.event_store, 'append_command', original)
    assert not registry.invoke('orchestrators.manage', context, payload).ok
    assert not any(c.capsule_id == 'branch' for c in fabric.agent_graph.snapshot().capsules)
    assert experiment_cleanup_review(fabric.workspace_experiments, 'project-copy')['file_count'] > 0


def test_release_requires_capsule_visibility_and_matching_composed_authority(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    archive(fabric, 'branch')
    with pytest.raises(PermissionError):
        release_session_workspace(fabric.workspace_experiments, fabric, 'project-copy', principal_id='other')
    with pytest.raises(WorkspaceExperimentConflict, match='composed'):
        release_session_workspace(fabric.workspace_experiments, None, 'project-copy', principal_id='user')


def test_scoped_service_releases_only_exact_review_and_translates_permission_error(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.workspace_experiment_application_services import build_workspace_experiment_application_service_bindings
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    archive(fabric, 'branch')
    services = build_application_service_registry(build_workspace_experiment_application_service_bindings(
        fabric.workspace_experiments, fabric=fabric))
    context = ApplicationServiceContext('release', ApplicationPrincipal.internal('user', ('workspaces:read', 'workspaces:manage')))
    read = {'action':'experiment_release_review', 'experiment_id':'project-copy'}
    result = services.invoke('workspaces.read', context, read)
    assert result.ok, result
    bad = ApplicationServiceContext('denied', ApplicationPrincipal.internal('other', ('workspaces:read', 'workspaces:manage')))
    assert services.invoke('workspaces.read', bad, read).status == 403
    result = services.invoke('workspaces.manage', context, {'action':'experiment_release', 'experiment_id':'project-copy',
        'review_sha256':result.result['review_sha256']})
    assert result.ok and result.result['released'], result
