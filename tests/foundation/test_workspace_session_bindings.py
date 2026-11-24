import pytest

from agent_rocko.conversation_branches import create_conversation
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority, WorkspaceExperimentConflict
from agent_rocko.workspace_materialization import materialize_checkpoint, experiment_cleanup_review
from agent_rocko.workspace_session_bindings import bind_session, bound_workspace_root, session_binding
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.mediated_tool_builtin import repository_read_range
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_workspace_materialization import captured
from .test_conversation_branches import setup, seed, request, invoke
from .test_mediated_application_services import _specialist_service


def test_binding_survives_reopen_prevents_cleanup_and_conflicting_owners(tmp_path):
    authority, checkpoint = captured(tmp_path)
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='copy', created_by='user')
    kwargs = dict(capsule_id='session', experiment_id='copy', request_sha256='a'*64, created_by='user')
    binding = bind_session(authority, **kwargs)
    assert bind_session(authority, **kwargs) == binding
    reopened = WorkspaceExperimentAuthority(authority.database_path, workspace_root=authority.workspace_root, artifact_store=authority.artifact_store)
    branch = bound_workspace_root(reopened, binding)
    assert (branch/'main.py').read_text() == 'print("historical")\n'
    assert (authority.workspace_root/'main.py').read_text() == 'print("current")\n'
    with pytest.raises(WorkspaceExperimentConflict, match='retained by session'):
        experiment_cleanup_review(reopened, 'copy')
    with pytest.raises(WorkspaceExperimentConflict, match='different workspace owner'):
        bind_session(reopened, **{**kwargs, 'capsule_id':'another'})
    with pytest.raises(WorkspaceExperimentConflict, match='different workspace owner'):
        bind_session(reopened, **{**kwargs, 'request_sha256':'b'*64})


def _fork_fixture(tmp_path):
    fabric, executor, registry, context = setup(tmp_path)
    authority = WorkspaceExperimentAuthority(tmp_path/'workspaces/state.sqlite3', workspace_root=fabric.source_root, artifact_store=ProductArtifactStore(tmp_path/'product-artifacts'))
    fabric.workspace_experiments = authority
    checkpoint = authority.capture_checkpoint(['pyproject.toml'], created_by='user')
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='project-copy', created_by='user')
    seed(fabric, [('chat.user.message', 'Inspect the restored project')])
    payload = request('fork_experiment', source_capsule_id='rocko', experiment_id='project-copy')
    return fabric, registry, context, payload


def test_conversation_binds_historical_copy_and_descendants_inherit_it(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    payload.update(can_create_children=True, max_descendant_depth=1)
    created = invoke(registry, context, payload)
    binding = dict(created['conversation']['workspace'])
    assert binding['experiment_id'] == 'project-copy'
    root = fabric.capsule_workspace_root('branch')
    assert root != fabric.source_root
    (root/'only-in-experiment.txt').write_text('private copy')
    assert not (fabric.source_root/'only-in-experiment.txt').exists()
    assert invoke(registry, context, payload)['replayed']
    fabric.create_capsule(capsule_id='worker', parent_capsule_id='branch', capsule_kind='worker', origin='delegated',
        name='Worker', objective='Inspect copy', isolation_level='logical', project_ids=[], capability_ids=['history.read'],
        can_create_children=False, max_descendant_depth=0, command_id='create-worker')
    assert fabric.capsule_workspace_root('worker') == root
    assert (fabric.capsule_workspace_root('worker')/'only-in-experiment.txt').read_text() == 'private copy'
    tool_context = MediatedToolContext(root, 'operation', 'workload', 'invocation', 'lease', 1, 1)
    observed = repository_read_range(tool_context, {'path':'only-in-experiment.txt','start_line':1,'line_count':1})
    assert 'private copy' in str(observed)
    assert fabric.capsule_workspace_root('rocko') == fabric.source_root
    with pytest.raises(WorkspaceExperimentConflict, match='retained'):
        experiment_cleanup_review(fabric.workspace_experiments, 'project-copy')


def test_interrupted_creation_keeps_exact_workspace_for_retry(tmp_path, monkeypatch):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    create = fabric.event_store.append_command
    def interrupted(**kwargs):
        if kwargs['stream_id'] == fabric.agent_graph.stream_id:
            raise RuntimeError('interrupted publication')
        return create(**kwargs)
    monkeypatch.setattr(fabric.event_store, 'append_command', interrupted)
    assert not registry.invoke('orchestrators.manage', context, payload).ok
    binding = session_binding(fabric.workspace_experiments, 'branch')
    assert binding is not None
    with pytest.raises(WorkspaceExperimentConflict, match='retained'):
        experiment_cleanup_review(fabric.workspace_experiments, 'project-copy')
    monkeypatch.setattr(fabric.event_store, 'append_command', create)
    result = invoke(registry, context, payload)
    assert dict(result['conversation']['workspace']) == binding


def test_missing_bound_copy_never_falls_back_to_live_source(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    root = fabric.capsule_workspace_root('branch')
    root.rename(root.with_name('missing-files'))
    with pytest.raises((FileNotFoundError, WorkspaceExperimentConflict)):
        fabric.capsule_workspace_root('branch')
    assert not registry.invoke('orchestrators.manage', context, payload).ok


def test_plain_conversation_cannot_smuggle_experiment_and_source_permission_is_required(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    bad = {**payload, 'conversation':{**payload['conversation'],'mode':'fresh'}}
    assert not registry.invoke('orchestrators.manage', context, bad).ok
    assert not registry.invoke('orchestrators.manage', context, {**payload, 'max_descendant_depth': 99}).ok
    creation = {key:value for key,value in payload.items() if key not in {'action','conversation','share_with_creator'}}
    with pytest.raises(PermissionError):
        create_conversation(fabric, creation=creation, conversation=payload['conversation'], principal_id='another-user')
    assert session_binding(fabric.workspace_experiments, 'branch') is None


def test_experiment_tool_catalog_does_not_offer_product_source_edits(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    payload['capability_ids'] = ['history.read', 'self_build.manage']
    invoke(registry, context, payload)
    fabric._application_services = _specialist_service('self_build.manage', [])
    capsules = {c.capsule_id:c for c in fabric.agent_graph.snapshot().capsules}
    assert fabric._chat_application_catalog(capsules['branch']).summary()['tool_count'] == 0
    assert fabric._chat_application_catalog(capsules['rocko']).summary()['tool_count'] > 0
