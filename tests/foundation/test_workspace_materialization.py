"""Historical checkpoint bytes, publication recovery and owned path boundaries."""

import json

import pytest

from agent_rocko.workspace_materialization import (
    experiment_root,
    list_experiments,
    materialize_checkpoint,
    read_experiment,
)
from agent_rocko.workspace_experiments import (
    WorkspaceExperimentCancellationError,
    WorkspaceExperimentConflict,
)
from agent_rocko.product_artifacts import ProductArtifactIntegrityError
from .test_workspace_experiments import _authority
from agent_rocko.workspace_materialization import experiment_cleanup_review, remove_experiment


def captured(tmp_path):
    authority = _authority(tmp_path)
    (authority.workspace_root / "main.py").write_text(
        'print("historical")\n', encoding="utf-8"
    )
    (authority.workspace_root / "empty").touch()
    checkpoint = authority.capture_checkpoint(["main.py", "empty"], created_by="user")
    (authority.workspace_root / "main.py").write_text(
        'print("current")\n', encoding="utf-8"
    )
    return authority, checkpoint


@pytest.mark.parametrize('pending', [False, True])
def test_reviewed_removal_preserves_checkpoint_and_source(tmp_path, pending):
    authority, checkpoint = captured(tmp_path)
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='remove', created_by='user')
    folder = experiment_root(authority, 'remove').parent
    if pending:
        folder = folder.rename(folder.with_name(folder.name + '.pending'))
        assert list_experiments(authority)['pending_experiments'][0]['experiment_id'] == 'remove'
    (folder / 'files' / 'new.txt').write_bytes(b'unsaved experiment changes')
    review = experiment_cleanup_review(authority, 'remove', pending=pending)
    assert review['file_count'] == 4 and not review['mutates']
    result = remove_experiment(authority, 'remove', pending=pending, review_sha256=review['review_sha256'])
    assert result['freed_bytes'] == review['reclaimable_bytes'] and not folder.exists()
    assert authority.get_snapshot(checkpoint['snapshot_id']) == {k: v for k, v in checkpoint.items() if k != 'created'}
    for row in checkpoint['files']:
        if row['artifact_id']:
            assert authority.artifact_store.verify(row['artifact_id']).sha256 == row['sha256']
    assert (authority.workspace_root / 'main.py').read_text() == 'print("current")\n'


def test_removal_rejects_stale_review_and_cancellation_without_deletion(tmp_path):
    authority, checkpoint = captured(tmp_path)
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='changed', created_by='user')
    root = experiment_root(authority, 'changed')
    review = experiment_cleanup_review(authority, 'changed')
    (root / 'new').write_bytes(b'new')
    with pytest.raises(WorkspaceExperimentConflict, match='changed'):
        remove_experiment(authority, 'changed', review_sha256=review['review_sha256'])
    with pytest.raises(WorkspaceExperimentCancellationError):
        remove_experiment(authority, 'changed', review_sha256=review['review_sha256'], cancel_check=lambda: True)
    assert (root / 'new').read_bytes() == b'new'
    assert read_experiment(authority, 'changed')['experiment_id'] == 'changed'


def test_interrupted_removal_can_be_reviewed_again(tmp_path, monkeypatch):
    from agent_rocko import workspace_materialization as module
    authority, checkpoint = captured(tmp_path)
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='retry', created_by='user')
    root = experiment_root(authority, 'retry')
    review = experiment_cleanup_review(authority, 'retry')
    original = module.shutil.rmtree
    def fail_halfway(path):
        (path / 'main.py').unlink()
        raise OSError('simulated interrupted removal')
    monkeypatch.setattr(module.shutil, 'rmtree', fail_halfway)
    with pytest.raises(OSError, match='interrupted'):
        remove_experiment(authority, 'retry', review_sha256=review['review_sha256'])
    assert read_experiment(authority, 'retry')['experiment_id'] == 'retry'
    monkeypatch.setattr(module.shutil, 'rmtree', original)
    remaining = experiment_cleanup_review(authority, 'retry')
    assert remaining['reclaimable_bytes'] < review['reclaimable_bytes']
    remove_experiment(authority, 'retry', review_sha256=remaining['review_sha256'])
    assert not root.parent.exists()


def test_historical_copy_is_disjoint_portable_and_exact_retry_preserves_edited_branch(
    tmp_path,
):
    authority, checkpoint = captured(tmp_path)
    result = materialize_checkpoint(
        authority,
        checkpoint["snapshot_id"],
        experiment_id="branch:one",
        created_by="user",
    )
    root = experiment_root(authority, "branch:one")
    assert (root / "main.py").read_text() == 'print("historical")\n'
    assert (root / "empty").read_bytes() == b""
    assert (authority.workspace_root / "main.py").read_text() == 'print("current")\n'
    assert not result["execution_started"] and not result["source_modified"]
    assert str(tmp_path) not in json.dumps(result)
    (root / "main.py").write_text("independent change")
    retry = materialize_checkpoint(
        authority,
        checkpoint["snapshot_id"],
        experiment_id="branch:one",
        created_by="user",
    )
    assert retry == {**result, "created": False}
    assert (root / "main.py").read_text() == "independent change"
    assert (
        read_experiment(authority, "branch:one")["checkpoint_sha256"]
        == checkpoint["snapshot_sha256"]
    )
    assert len(list_experiments(authority)["experiments"]) == 1


def test_corrupt_artifact_and_cancelled_copy_leave_no_published_branch(tmp_path):
    authority, checkpoint = captured(tmp_path)
    with pytest.raises(WorkspaceExperimentCancellationError):
        materialize_checkpoint(
            authority,
            checkpoint["snapshot_id"],
            experiment_id="cancelled",
            created_by="user",
            cancel_check=lambda: True,
        )
    assert list_experiments(authority)["experiments"] == []
    artifact = authority.artifact_store.require(
        next(r["artifact_id"] for r in checkpoint["files"] if r["size_bytes"])
    )
    (authority.artifact_store.root / artifact.relative_path).write_bytes(b"corrupt")
    with pytest.raises(ProductArtifactIntegrityError):
        materialize_checkpoint(
            authority,
            checkpoint["snapshot_id"],
            experiment_id="corrupt",
            created_by="user",
        )
    assert list_experiments(authority)["experiments"] == []
    assert not list((authority.database_path.parent / "experiments").iterdir())


def test_large_valid_path_selection_receipt_can_be_read_listed_and_retried(tmp_path):
    authority = _authority(tmp_path)
    directory = authority.workspace_root / ("\u4e09" * 30)
    directory.mkdir()
    selected = []
    for index in range(64):
        path = directory / ("\u4e8c" * 60 + f"{index}.txt")
        path.write_bytes(b"original")
        selected.append(path.relative_to(authority.workspace_root).as_posix())
    checkpoint = authority.capture_checkpoint(selected, created_by="user")
    result = materialize_checkpoint(
        authority, checkpoint["snapshot_id"], experiment_id="long-paths", created_by="user"
    )
    assert len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > 16384
    assert read_experiment(authority, "long-paths")["selected_paths"] == sorted(selected)
    assert list_experiments(authority)["experiments"][0]["experiment_id"] == "long-paths"
    assert not materialize_checkpoint(
        authority, checkpoint["snapshot_id"], experiment_id="long-paths", created_by="user"
    )["created"]


def test_interrupted_staging_is_recovered_only_for_the_same_request(tmp_path):
    authority, checkpoint = captured(tmp_path)
    first = materialize_checkpoint(
        authority, checkpoint["snapshot_id"], experiment_id="recover", created_by="user"
    )
    folder = experiment_root(authority, "recover").parent
    pending = folder.with_name(folder.name + ".pending")
    folder.rename(pending)
    (pending / "files/main.py").write_text("partial copy")
    with pytest.raises(WorkspaceExperimentConflict):
        materialize_checkpoint(
            authority,
            checkpoint["snapshot_id"],
            experiment_id="recover",
            created_by="other",
        )
    assert (pending / "files/main.py").read_text() == "partial copy"
    recovered = materialize_checkpoint(
        authority, checkpoint["snapshot_id"], experiment_id="recover", created_by="user"
    )
    assert recovered == first
    assert (
        experiment_root(authority, "recover") / "main.py"
    ).read_text() == 'print("historical")\n'


def test_wrong_source_id_cannot_reuse_an_existing_branch(tmp_path):
    authority, checkpoint = captured(tmp_path)
    materialize_checkpoint(
        authority, checkpoint["snapshot_id"], experiment_id="used", created_by="user"
    )
    other = authority.capture_checkpoint(["main.py", "empty"], created_by="user")
    with pytest.raises(WorkspaceExperimentConflict):
        materialize_checkpoint(
            authority, other["snapshot_id"], experiment_id="used", created_by="user"
        )


@pytest.mark.parametrize("receipt_state", ["missing", "truncated"])
def test_crash_during_receipt_write_recovers_only_owned_unpublished_copy(
    tmp_path, receipt_state
):
    authority, checkpoint = captured(tmp_path)
    materialize_checkpoint(
        authority, checkpoint["snapshot_id"], experiment_id="partial", created_by="user"
    )
    folder = experiment_root(authority, "partial").parent
    pending = folder.with_name(folder.name + ".pending")
    folder.rename(pending)
    marker = pending / "receipt.json"
    if receipt_state == "missing":
        marker.unlink()
    else:
        marker.write_bytes(b'{"schema_version":')
    (pending / "files/main.py").write_text("incomplete")
    result = materialize_checkpoint(
        authority, checkpoint["snapshot_id"], experiment_id="partial", created_by="user"
    )
    assert result["created"] and not pending.exists()
    assert (
        experiment_root(authority, "partial") / "main.py"
    ).read_text() == 'print("historical")\n'


def test_service_compare_observes_branch_not_current_source(tmp_path):
    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        build_application_service_registry,
    )
    from agent_rocko.workspace_experiment_application_services import (
        build_workspace_experiment_application_service_bindings,
    )

    authority, checkpoint = captured(tmp_path)
    registry = build_application_service_registry(
        build_workspace_experiment_application_service_bindings(authority)
    )
    context = ApplicationServiceContext(
        request_id="restore",
        principal=ApplicationPrincipal.internal(
            "user", ("workspaces:read", "workspaces:manage")
        ),
    )
    create = registry.invoke(
        "workspaces.manage",
        context,
        {
            "action": "experiment_materialize",
            "checkpoint_id": checkpoint["snapshot_id"],
            "experiment_id": "isolated",
        },
    )
    assert create.ok, create.error_code
    (experiment_root(authority, "isolated") / "main.py").write_text("branch edit")
    compare = registry.invoke(
        "workspaces.read",
        context,
        {"action": "experiment_compare", "experiment_id": "isolated"},
    )
    assert compare.ok, compare.error_code
    assert tuple(compare.result["comparison"]["modified"]) == ("main.py",)
    assert (authority.workspace_root / "main.py").read_text() == 'print("current")\n'
    review = registry.invoke('workspaces.read', context, {
        'action': 'experiment_cleanup_review', 'experiment_id': 'isolated', 'pending': 'false'})
    assert review.ok and review.result['pending'] is False
    payload = {'action': 'experiment_remove', 'experiment_id': 'isolated', 'pending': False,
               'review_sha256': review.result['review_sha256']}
    reader = ApplicationServiceContext(request_id='read-only',
        principal=ApplicationPrincipal.internal('reader', ('workspaces:read',)))
    assert registry.invoke('workspaces.manage', reader, payload).status == 403
    removed = registry.invoke('workspaces.manage', context, payload)
    assert removed.ok and removed.result['removed']
    assert list_experiments(authority)['experiments'] == []
