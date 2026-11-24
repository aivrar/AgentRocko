"""A lead receives its own copy identity without changing replay or access."""
import pytest

from agent_rocko import workspace_session_bindings as bindings
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from .test_conversation_branches import invoke
from .test_workspace_session_release import _fork_fixture, archive, release


def _create(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    payload.update(can_create_children=True, max_descendant_depth=1)
    invoke(registry, context, payload)
    return fabric


def test_real_chat_and_descendant_get_copy_id_without_paths_or_permissions(tmp_path):
    fabric = _create(tmp_path)
    fabric.create_capsule(capsule_id='child', parent_capsule_id='branch',
        capsule_kind='sub_orchestrator', origin='delegated', name='Child',
        objective='Read the copy', isolation_level='logical', project_ids=[],
        capability_ids=['history.read'], can_create_children=False,
        max_descendant_depth=0, command_id='create-child')
    worker = fabric.harness.runtime.worker
    # Source195 (auditor 170443): workspace_session_bindings gives a separate coordinator (a sub_orchestrator) its
    # own file view, so only the branch names the project copy.
    for ident, inherits in (('branch', True), ('child', False)):
        fabric.chat(capsule_id=ident, request_id='inspect-' + ident, prompt='Inspect the project.')
        system = '\n'.join(m.content for m in worker.requests[-1].messages if m.role == 'system')
        assert ('"workspace_copy":{"experiment_id":"project-copy"}' in system) is inherits
        if inherits:
            assert 'does not grant' in system
        assert str(fabric.capsule_workspace_root(ident)) not in system
        assert fabric._retained_capsule(ident).capability_ids == ('history.read',)
    assert len(worker.requests) == 2


@pytest.mark.parametrize('legacy', [False, True])
def test_completed_chat_replay_survives_copy_release_without_new_call(tmp_path, monkeypatch, legacy):
    fabric = _create(tmp_path)
    capsule = fabric._retained_capsule('branch')
    original = fabric._chat_request_system_context
    if legacy:
        monkeypatch.setattr(fabric, '_chat_request_system_context',
            lambda capsule, request_id, **kw: fabric._capsule_system_context(capsule))
    first = fabric.chat(capsule_id='branch', request_id='saved', prompt='Inspect the project.')
    context = fabric._chat_request_system_context(capsule, 'saved')
    monkeypatch.setattr(fabric, '_chat_request_system_context', original)
    if legacy:
        # Source245: a turn bound to the bare base no longer replays as base; the replay is refused loudly.
        from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
        assert fabric._chat_request_system_context(capsule, 'saved') != context
        with pytest.raises(ModelHarnessRuntimeError, match='authority context'):
            fabric.chat(capsule_id='branch', request_id='saved', prompt='Inspect the project.')
        assert len(fabric.harness.runtime.worker.requests) == 1
        return
    assert fabric._chat_request_system_context(capsule, 'saved') == context
    archive(fabric, 'branch')
    reviewed = release(fabric)
    release(fabric, review_sha256=reviewed['review_sha256'])
    assert fabric._chat_request_system_context(capsule, 'saved') == context
    with pytest.raises(WorkspaceExperimentConflict, match='released'):
        bindings.capsule_workspace_context(fabric, 'branch')
    repeated = fabric.chat(capsule_id='branch', request_id='saved', prompt='Inspect the project.')
    assert repeated['replayed'] and repeated['result'] == first['result']
    assert len(fabric.harness.runtime.worker.requests) == 1
    with pytest.raises(RuntimeError):
        fabric.chat(capsule_id='branch', request_id='new', prompt='Inspect the project.')


def test_unbound_chat_stays_byte_identical_and_cannot_inherit_sibling_copy(tmp_path):
    fabric = _create(tmp_path)
    capsule = fabric._retained_capsule('rocko')
    assert fabric._chat_request_system_context(capsule, 'unbound') == fabric._capsule_system_context(capsule)


def test_accepted_reference_survives_missing_files_but_new_admission_refuses(tmp_path):
    fabric = _create(tmp_path)
    capsule = fabric._retained_capsule('branch')
    fabric.chat(capsule_id='branch', request_id='saved', prompt='Inspect the project.')
    before = fabric._chat_request_system_context(capsule, 'saved')
    root = fabric.capsule_workspace_root('branch')
    root.rename(root.with_name('missing-copy'))
    assert '"workspace_copy":{"experiment_id":"project-copy"}' in before
    assert fabric._chat_request_system_context(capsule, 'saved') == before
    assert fabric.chat(capsule_id='branch', request_id='saved', prompt='Inspect the project.')['replayed']
    with pytest.raises((FileNotFoundError, WorkspaceExperimentConflict)):
        fabric.chat(capsule_id='branch', request_id='new', prompt='Inspect the project.')
    assert len(fabric.harness.runtime.worker.requests) == 1
    with pytest.raises((FileNotFoundError, WorkspaceExperimentConflict)):
        fabric.capsule_workspace_root('branch')


def test_changed_reference_cannot_replay_accepted_authority(tmp_path, monkeypatch):
    from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
    fabric = _create(tmp_path)
    fabric.chat(capsule_id='branch', request_id='saved', prompt='Inspect the project.')
    monkeypatch.setattr(bindings, 'capsule_workspace_reference',
                        lambda *a: {'experiment_id': 'different-copy'})
    with pytest.raises(ModelHarnessRuntimeError, match='authority context'):
        fabric.chat(capsule_id='branch', request_id='saved', prompt='Inspect the project.')
    assert len(fabric.harness.runtime.worker.requests) == 1
