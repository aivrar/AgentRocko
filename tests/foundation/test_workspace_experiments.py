from __future__ import annotations

from pathlib import Path

import pytest

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiments import (
    WorkspaceExperimentAuthority,
    WorkspaceExperimentConflict,
    WorkspaceExperimentError,
)
from agent_rocko import workspace_experiments as workspace_module


def _authority(tmp_path: Path, *, clock=lambda: 100) -> WorkspaceExperimentAuthority:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return WorkspaceExperimentAuthority(
        tmp_path / "state" / "workspace-experiments.sqlite3",
        workspace_root=workspace,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        clock_ns=clock,
    )


def test_unchanged_and_duplicate_files_reuse_verified_content_without_rewriting_provenance(tmp_path):
    authority = _authority(tmp_path)
    source = authority.workspace_root / 'one.txt'
    source.write_text('shared bytes', encoding='utf-8')
    (authority.workspace_root / 'two.txt').write_bytes(source.read_bytes())
    prior = authority.artifact_store.put_file(source, media_type='text/plain', producer='another-authority',
        metadata={'workspace_snapshot_owner': 'historical-owner', 'workspace_path': 'old-name'})
    checkpoint = authority.capture_checkpoint(['one.txt', 'two.txt'], created_by='worker')
    prepared = authority.prepare_promotion(checkpoint['snapshot_id'], created_by='worker')
    assert not prepared['comparison']['has_changes']
    assert authority.artifact_store.get(prior.artifact_id) == prior
    for snapshot in (checkpoint, prepared['candidate']):
        assert {f['artifact_id'] for f in snapshot['files']} == {prior.artifact_id}
        for index in range(2):
            reference = authority.artifact_store.get_reference(f"workspace-snapshot:{snapshot['snapshot_sha256']}:{index}")
            assert reference.owner_id == snapshot['snapshot_id'] and reference.artifact_id == prior.artifact_id


def test_snapshot_retry_repairs_references_after_commit_with_original_timestamp(tmp_path, monkeypatch):
    tick = [100]
    authority = _authority(tmp_path, clock=lambda: tick[0])
    (authority.workspace_root / 'one.txt').write_text('retained', encoding='utf-8')
    original = authority.artifact_store.add_reference
    def fail(reference): raise OSError('reference write interrupted')
    monkeypatch.setattr(authority.artifact_store, 'add_reference', fail)
    with pytest.raises(OSError, match='interrupted'):
        authority.capture_checkpoint(['one.txt'], created_by='worker')
    saved = authority.list_snapshots()['snapshots'][0]
    reference_id = f"workspace-snapshot:{saved['snapshot_sha256']}:0"
    assert authority.artifact_store.get_reference(reference_id) is None
    tick[0] = 200
    monkeypatch.setattr(authority.artifact_store, 'add_reference', original)
    retried = authority.capture_checkpoint(['one.txt'], created_by='worker')
    assert retried['snapshot_id'] == saved['snapshot_id'] and not retried['created']
    assert authority.artifact_store.get_reference(reference_id).created_at_ns == 100


def test_reused_content_still_requires_integrity_verification(tmp_path):
    from agent_rocko.product_artifacts import ProductArtifactIntegrityError
    authority = _authority(tmp_path)
    source = authority.workspace_root / 'one.txt'
    source.write_text('retained', encoding='utf-8')
    original = authority.artifact_store.put_file(source, media_type='text/plain', producer='external')
    (authority.artifact_store.root / original.relative_path).write_bytes(b'corrupt!')
    with pytest.raises(ProductArtifactIntegrityError):
        authority.capture_checkpoint(['one.txt'], created_by='worker')
    assert authority.list_snapshots()['snapshots'] == []


def test_racing_import_reuses_verified_winner_without_metadata_rewrite(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    source = authority.workspace_root / 'one.txt'
    source.write_text('shared race', encoding='utf-8')
    original = authority.artifact_store.put_file
    def race(path, **kwargs):
        original(path, media_type='text/plain', producer='concurrent-importer')
        return original(path, **kwargs)
    monkeypatch.setattr(authority.artifact_store, 'put_file', race)
    saved = authority.capture_checkpoint(['one.txt'], created_by='worker')
    blob = authority.artifact_store.verify(saved['files'][0]['artifact_id'])
    assert blob.producer == 'concurrent-importer'


def _with_secrets_and_dependencies(workspace: Path) -> None:
    for relative, text in (("src/app.py", "app\n"), ("src/.env", "KEY=1\n"), ("src/deploy_key.pem", "PEM\n"),
                           ("src/node_modules/pkg/index.js", "js\n"), ("src/.venv/lib/x.py", "x\n"),
                           ("src/keymap.json", "{}\n")):
        path = workspace / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_an_agents_capture_leaves_out_secrets_and_dependency_folders(tmp_path: Path):
    # Source177: Full auto copies in without asking, so an agent's copy never takes secrets or dependency trees.
    authority = _authority(tmp_path)
    workspace = authority.workspace_root
    _with_secrets_and_dependencies(workspace)
    agent = authority.capture_checkpoint(["src"], created_by="capsule/rocko")
    assert sorted(item["path"] for item in agent["files"]) == ["src/app.py", "src/keymap.json"]
    assert agent["left_out"]["count"] == 4
    assert agent["left_out"]["paths"] == ["src/.env", "src/.venv", "src/deploy_key.pem", "src/node_modules"]
    assert "left_out" not in authority.get_snapshot(agent["snapshot_id"])  # Not part of the stored identity.
    person = authority.capture_checkpoint(["src"], created_by="first-party-ui:owner")
    assert person["file_count"] == 6 and "left_out" not in person  # The person's own capture is unchanged.
    for selected, reason in ((["src/.env"], "looks like a secret"), (["src/node_modules"], "dependency folder"),
                             (["src/node_modules/pkg/index.js"], "dependency folder")):
        with pytest.raises(ValueError, match=reason):
            authority.capture_checkpoint(selected, created_by="capsule/rocko")
    assert authority.capture_checkpoint(["src/.env"], created_by="first-party-ui:owner")["file_count"] == 1


def test_a_write_back_from_an_agents_copy_never_touches_secrets_or_dependencies(tmp_path: Path):
    # Source177: compare and promotion rescan with the checkpoint's own rule.
    authority = _authority(tmp_path)
    workspace = authority.workspace_root
    _with_secrets_and_dependencies(workspace)
    checkpoint = authority.capture_checkpoint(["src"], created_by="capsule/rocko")
    (workspace / "src" / ".env").write_text("KEY=2\n", encoding="utf-8")
    (workspace / "src" / "github_token").write_text("t\n", encoding="utf-8")
    (workspace / "src" / "node_modules" / "pkg" / "index.js").write_text("changed\n", encoding="utf-8")
    assert authority.compare_checkpoint(checkpoint["snapshot_id"])["has_changes"] is False
    (workspace / "src" / "app.py").write_text("fixed\n", encoding="utf-8")
    prepared = authority.prepare_promotion(checkpoint["snapshot_id"], created_by="first-party-ui:owner")
    comparison = prepared["comparison"]
    assert (comparison["modified"], comparison["added"], comparison["deleted"]) == (["src/app.py"], [], [])
    assert sorted(item["path"] for item in prepared["candidate"]["files"]) == ["src/app.py", "src/keymap.json"]


def _listed_folders(tmp_path: Path, monkeypatch, folders):
    from agent_rocko import workspace_experiment_application_services as services
    from agent_rocko.harness_settings import HarnessSettingsStore, defaults
    mount = tmp_path / "mnt"
    mount.mkdir()
    mount = mount.resolve()
    monkeypatch.setattr(services, "_WINDOWS_MOUNT", mount)
    HarnessSettingsStore(tmp_path).save({**defaults(), "copy_from_folders": folders}, expected_revision=0,
                                        command_id="folders", actor_id="user")
    return services, mount


def test_a_path_that_is_not_in_the_folder_says_so(tmp_path: Path, monkeypatch):
    # Source195 (proof 1): asking for a path that isn't there was reported as damaged workspace state.
    authority = _authority(tmp_path)
    services, mount = _listed_folders(tmp_path, monkeypatch, ["E:\\work\\repo"])
    repo = mount / "e" / "work" / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    folder, source = services.copy_folder_authority(authority, "E:\\work\\repo")
    with pytest.raises(KeyError, match="tests does not exist in this folder") as caught:
        services.capture_from_folder(source, folder, ["src/app.py", "tests"], created_by="capsule/rocko")
    translated = services._translate(caught.value)
    assert translated.code == "workspaces.not_found" and "capture only paths that exist" in translated.message
    assert services.capture_from_folder(source, folder, ["src/app.py"], created_by="capsule/rocko")["file_count"] == 1


def test_a_listed_folder_is_copied_read_only_without_secrets_git_or_dependencies(tmp_path: Path, monkeypatch):
    # Source179: "fix X in E:\\some-repo": copy in from a folder the person listed.
    authority = _authority(tmp_path)
    services, mount = _listed_folders(tmp_path, monkeypatch, ["E:\\work\\repo"])
    repo = mount / "e" / "work" / "repo"
    _with_secrets_and_dependencies(repo)
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("[remote]\n\turl = https://ghp_TOKEN@github.com/x/y\n", encoding="utf-8")
    folder, source = services.copy_folder_authority(authority, "e:\\work\\repo")
    assert folder == "E:\\work\\repo"
    captured = services.capture_from_folder(source, folder, ["."], created_by="capsule/rocko")
    assert sorted(item["path"] for item in captured["files"]) == ["src/app.py", "src/keymap.json"]
    assert ".git" in captured["left_out"]["paths"]
    assert captured["root"] == folder and captured["capture_seconds"] >= 0
    # Too big to copy whole: one refusal that lists the top level with counts, so the next call can name paths.
    for number in range(600):
        (repo / "big" / f"part{number // 100}").mkdir(parents=True, exist_ok=True)
        (repo / "big" / f"part{number // 100}" / f"f{number}.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="too big to copy whole") as caught:
        services.capture_from_folder(source, folder, ["."], created_by="capsule/rocko")
    text = str(caught.value)
    assert "big/ (600 files, 1 MB)" in text and "src/ (2 files, 1 MB)" in text
    assert "node_modules" not in text and ".env" not in text and ".git" not in text
    assert services.capture_from_folder(source, folder, ["src"], created_by="capsule/rocko")["file_count"] == 2
    for paths in (["src/.env"], [".git/config"]):
        with pytest.raises(ValueError):
            source.capture_checkpoint(paths, created_by="capsule/rocko")
    assert (repo / ".git" / "config").read_text(encoding="utf-8").startswith("[remote]")


@pytest.mark.parametrize("case", ["unlisted", "junction", "inside_ar", "missing"])
def test_a_folder_outside_the_list_or_through_a_link_is_refused(tmp_path: Path, monkeypatch, case):
    authority = _authority(tmp_path)
    listed = {"unlisted": "E:\\work\\repo", "junction": "E:\\work\\link", "inside_ar": "E:\\AR\\sub",
              "missing": "E:\\work\\gone"}[case]
    services, mount = _listed_folders(tmp_path, monkeypatch, [listed])
    (mount / "e" / "work" / "repo").mkdir(parents=True)
    secret = mount / "c" / "Users" / "me" / "AppData" / "Roaming"
    secret.mkdir(parents=True)
    (mount / "e" / "work" / "link").symlink_to(secret, target_is_directory=True)
    (mount / "e" / "AR" / "src" / "agent_rocko").mkdir(parents=True)
    (mount / "e" / "AR" / "sub").mkdir()
    asked = "E:\\work\\other" if case == "unlisted" else listed
    expected = {"unlisted": PermissionError, "junction": ValueError, "inside_ar": PermissionError,
                "missing": ValueError}[case]
    with pytest.raises(expected):
        services.copy_folder_authority(authority, asked)


def test_folder_allow_adds_a_checked_folder_once_and_then_capture_works(tmp_path: Path, monkeypatch):
    # Source181: the person's one approval in chat adds the folder; nothing unsafe is ever saved.
    from agent_rocko.harness_settings import MAX_COPY_FOLDERS, HarnessSettingsStore
    authority = _authority(tmp_path)
    services, mount = _listed_folders(tmp_path, monkeypatch, [])
    repo = mount / "e" / "work" / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("x = 1", encoding="utf-8")
    with pytest.raises(PermissionError, match="folder_allow"):
        services.copy_folder_authority(authority, "E:\\work\\repo")
    allowed = services.allow_copy_folder(authority, "e:\\work\\repo", actor_id="capsule/rocko", command_id="c1")
    assert allowed["added"] is True and allowed["copy_from_folders"] == ["E:\\work\\repo"]
    assert allowed["folder"] == "E:\\work\\repo"  # Saved as the boundary check writes it.
    folder, source = services.copy_folder_authority(authority, "E:\\work\\repo")
    assert services.capture_from_folder(source, folder, ["src"], created_by="capsule/rocko")["file_count"] == 1
    again = services.allow_copy_folder(authority, "E:\\WORK\\repo", actor_id="capsule/rocko", command_id="c2")
    assert again["added"] is False and again["copy_from_folders"] == ["E:\\work\\repo"]
    revision = HarnessSettingsStore(tmp_path).snapshot()["revision"]
    secret = mount / "c" / "Users" / "me" / "AppData" / "Roaming"
    secret.mkdir(parents=True)
    (mount / "e" / "work" / "link").symlink_to(secret, target_is_directory=True)
    (mount / "e" / "AR" / "src" / "agent_rocko").mkdir(parents=True)
    for refused, error in (("C:\\Users\\me\\AppData\\Roaming", ValueError), ("E:\\work\\link", ValueError),
                           ("E:\\AR", PermissionError), ("E:\\work\\missing", ValueError)):
        with pytest.raises(error):
            services.allow_copy_folder(authority, refused, actor_id="capsule/rocko", command_id="c3")
    assert HarnessSettingsStore(tmp_path).snapshot()["revision"] == revision  # Nothing saved by a refusal.
    for index in range(MAX_COPY_FOLDERS - 1):
        (mount / "e" / "many" / str(index)).mkdir(parents=True)
        services.allow_copy_folder(authority, f"E:\\many\\{index}", actor_id="capsule/rocko", command_id=f"m{index}")
    (mount / "e" / "one-more").mkdir()
    with pytest.raises(ValueError, match="is full"):
        services.allow_copy_folder(authority, "E:\\one-more", actor_id="capsule/rocko", command_id="full")


def test_folder_allow_waits_for_a_person_when_full_auto_is_off():
    # Auditor 085200 item 1: without an execution authority the router asks the build grant, which covers only
    # self-build tools, so folder_allow still stops for the person's click.
    from types import SimpleNamespace
    from agent_rocko.task_build_authorization import TaskBuildAuthorization
    from agent_rocko.task_workspace_authorization import TaskApprovalRouter
    call = SimpleNamespace(tool_id="application.workspaces.manage",
                           arguments={"payload": {"action": "folder_allow", "folder": "E:\\work\\repo"}})
    assert TaskApprovalRouter(object.__new__(TaskBuildAuthorization), None, None).authorize(call) is None


def test_a_project_patch_applies_with_git_and_patch_to_the_starting_files(tmp_path: Path):
    # Source185: the real tools apply the patch to a copy of the starting files and get the project's files back.
    import shutil
    import subprocess
    from agent_rocko.workspace_materialization import PATCH_FILE, experiment_root, materialize_checkpoint, project_patch
    if not (shutil.which("git") and shutil.which("patch")):
        pytest.skip("git and patch are needed to apply the patch")
    authority = _authority(tmp_path)
    start = authority.workspace_root
    files = {"src/app.py": b"def add(a, b):\n    return a - b\n", "notes.txt": b"old notes\n",
             "dir/my file.txt": b"no newline at end", "crlf.txt": b"one\r\ntwo\r\n",
             "feed.txt": b"page one\x0cstill line one\nline two\n", "data.bin": b"\x00\x01binary",
             "same.txt": b"unchanged\n"}
    for name, data in files.items():
        (start / name).parent.mkdir(parents=True, exist_ok=True)
        (start / name).write_bytes(data)
    checkpoint = authority.capture_checkpoint(sorted(files), created_by="capsule/rocko")
    materialize_checkpoint(authority, checkpoint["snapshot_id"], experiment_id="new-project-patch",
                           created_by="capsule/rocko")
    copy = experiment_root(authority, "new-project-patch")
    (copy / "src/app.py").write_bytes(b"def add(a, b):\n    return a + b\n")
    (copy / "notes.txt").unlink()
    (copy / "dir/my file.txt").write_bytes(b"no newline at end, still\nnow two lines")
    (copy / "crlf.txt").write_bytes(b"one\r\nTWO\r\n")
    (copy / "feed.txt").write_bytes(b"page one\x0cstill line one\nline 2\n")
    (copy / "data.bin").write_bytes(b"\x00\x02binary")
    (copy / "new").mkdir()
    (copy / "new/run.sh").write_bytes(b"#!/bin/sh\necho ok\n")
    (copy / "new/run.sh").chmod(0o755)
    (copy / "__pycache__").mkdir()
    (copy / "__pycache__/app.cpython-314.pyc").write_bytes(b"\x00compiled")
    (copy / ".env").write_text("TOKEN=not-for-the-patch\n")
    result = project_patch(authority, "new-project-patch")
    assert {row["path"]: row["change"] for row in result["files"]} == {
        "src/app.py": "modified", "notes.txt": "deleted", "dir/my file.txt": "modified", "crlf.txt": "modified",
        "feed.txt": "modified", "new/run.sh": "added"}
    assert {row["path"]: row["reason"] for row in result["left_out"]} == {
        "data.bin": "binary or not UTF-8 text", ".env": "looks like a secret"}
    patch = copy.parent / PATCH_FILE
    assert result["patch_path"] is not None and patch.read_bytes()
    assert "TOKEN" not in patch.read_text() and "compiled" not in patch.read_text()
    for tool in (["git", "apply", str(patch)], ["patch", "-p1", "-i", str(patch)]):
        target = tmp_path / ("applied-" + tool[0])
        shutil.copytree(start, target)
        subprocess.run(tool, cwd=target, check=True, capture_output=True, timeout=60)
        for name in ("src/app.py", "dir/my file.txt", "crlf.txt", "feed.txt", "new/run.sh", "same.txt"):
            assert (target / name).read_bytes() == (copy / name).read_bytes(), (tool[0], name)
        assert not (target / "notes.txt").exists() and (target / "data.bin").read_bytes() == files["data.bin"]
    # No changes left: no patch, and an older one is removed so it is never mistaken for this one.
    shutil.rmtree(copy)
    shutil.copytree(start, copy)
    again = project_patch(authority, "new-project-patch")
    assert again["files"] == [] and again["patch_path"] is None and not patch.exists()
    assert again["snapshots"] == [] and again["snapshot_errors"] == []


def test_a_project_patch_saves_the_changed_files_the_person_can_open(tmp_path: Path, monkeypatch):
    # Source210 (F3): up to five changed files as they are now, by content id; deleted files have nothing to open.
    from agent_rocko.product_artifacts import ProductArtifactConflict
    from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint, project_patch
    authority = _authority(tmp_path)
    start = authority.workspace_root
    names = [f"f{index}.txt" for index in range(7)]
    for name in names:
        (start / name).write_bytes(name.encode() + b" old\n")
    checkpoint = authority.capture_checkpoint(names, created_by="capsule/rocko")
    materialize_checkpoint(authority, checkpoint["snapshot_id"], experiment_id="new-project-snap",
                           created_by="capsule/rocko")
    copy = experiment_root(authority, "new-project-snap")
    (copy / "f0.txt").unlink()
    for name in names[1:]:
        (copy / name).write_bytes(name.encode() + b" new\n")
    result = project_patch(authority, "new-project-snap")
    assert [row["path"] for row in result["snapshots"]] == names[1:6] and result["snapshot_errors"] == []
    for row in result["snapshots"]:
        manifest, path = authority.artifact_store.resolve_verified_path(row["artifact_id"])
        assert path.read_bytes() == (copy / row["path"]).read_bytes()
        assert manifest.media_type == "text/plain; charset=utf-8"
    # A resumed turn saves the same bytes again and gets the same links.
    assert project_patch(authority, "new-project-snap")["snapshots"] == result["snapshots"]
    assert project_patch(authority, "new-project-snap", snapshots=0)["snapshots"] == []
    # The same bytes saved under other details still open by their content id.
    (copy / "f1.txt").write_bytes(b"shared bytes\n")
    other = authority.artifact_store.put_bytes(b"shared bytes\n", media_type="text/plain", producer="someone.else")
    assert project_patch(authority, "new-project-snap")["snapshots"][0] == {
        "path": "f1.txt", "artifact_id": other.artifact_id}

    def broken(content, **details):
        raise OSError("disk full")
    monkeypatch.setattr(authority.artifact_store, "put_bytes", broken)
    failed = project_patch(authority, "new-project-snap")
    assert failed["patch_path"] is not None and failed["snapshots"] == []
    assert failed["snapshot_errors"] == [{"path": name, "error": "OSError"} for name in names[1:6]]

    def taken(content, **details):
        raise ProductArtifactConflict("content already exists with different immutable metadata")
    monkeypatch.setattr(authority.artifact_store, "put_bytes", taken)
    (copy / "f2.txt").write_bytes(b"never saved anywhere\n")
    assert project_patch(authority, "new-project-snap")["snapshot_errors"] == [{"path": "f2.txt",
                                                                                "error": "ProductArtifactConflict"}]


def test_a_patch_names_a_project_the_caller_may_read(tmp_path: Path, monkeypatch):
    from agent_rocko import workspace_session_bindings
    from agent_rocko.workspace_experiment_application_services import project_patch_for
    from agent_rocko.workspace_materialization import materialize_checkpoint
    authority = _authority(tmp_path)
    (authority.workspace_root / "a.txt").write_text("a\n")
    checkpoint = authority.capture_checkpoint(["a.txt"], created_by="capsule/rocko")
    materialize_checkpoint(authority, checkpoint["snapshot_id"], experiment_id="new-project-owned",
                           created_by="capsule/rocko")
    checked = []

    class Fabric:
        def require_capsule_permission(self, **kwargs):
            checked.append(kwargs)
            if kwargs["capsule_id"] == "someone-else":
                raise PermissionError("not yours")

    bindings = {"owner": {"experiment_id": "new-project-owned"}, "someone-else": {"experiment_id": "x"}}
    monkeypatch.setattr(workspace_session_bindings, "_capsule_workspace_binding",
                        lambda fabric, capsule_id: bindings.get(capsule_id))
    result = project_patch_for(authority, Fabric(), "owner", actor_id="capsule/rocko")
    assert result["files"] == [] and result["experiment_id"] == "new-project-owned"
    assert checked == [{"principal_id": "capsule/rocko", "capsule_id": "owner", "permission": "read_content"}]
    with pytest.raises(PermissionError):
        project_patch_for(authority, Fabric(), "someone-else", actor_id="capsule/rocko")
    with pytest.raises(ValueError, match="project owner"):
        project_patch_for(authority, Fabric(), "rocko", actor_id="capsule/rocko")


def _git(cwd, *arguments, data=None):
    import subprocess
    # The test's own git (standing in for the person's) never runs the programs _no_code_runs plants for AR's git.
    done = subprocess.run(["git", "-c", "user.name=Person", "-c", "user.email=person@example.invalid",
                           "-c", "init.defaultBranch=main", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                           "-c", "commit.gpgSign=false", "-c", "filter.x.clean=cat", "--no-optional-locks", *arguments],
                          cwd=cwd, input=data, capture_output=True, check=True, timeout=60)
    return done.stdout.decode("utf-8").strip()


def _person_state(repo):
    import hashlib
    files = {path.relative_to(repo).as_posix(): path.read_bytes() for path in sorted(repo.rglob("*"))
             if path.is_file() and ".git" not in path.relative_to(repo).parts}
    return {"head": _git(repo, "rev-parse", "HEAD"), "branch": _git(repo, "symbolic-ref", "-q", "HEAD"),
            "index": hashlib.sha256((repo / ".git" / "index").read_bytes()).hexdigest(),
            "status": _git(repo, "status", "--porcelain", "--untracked-files=all"), "files": files}


def _git_project(tmp_path, monkeypatch, files, *, folder="E:\\work\\repo", settings=(), experiment="new-project-fix-wc",
                 before_capture=None, paths=(".",)):
    """A real git repo in a folder the person listed, copied whole into a project; the copy's folder is returned."""
    import shutil
    from agent_rocko import workspace_materialization as materialization
    from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint
    if not shutil.which("git", path="/usr/bin:/bin"):
        pytest.skip("the distro's git is needed for a write-back")
    monkeypatch.setattr(materialization, "_person_git_settings", lambda folder: settings)
    authority = _authority(tmp_path)
    services, mount = _listed_folders(tmp_path, monkeypatch, [folder])
    repo = mount / "e" / "work" / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q")
    for name, data in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "start")
    if before_capture is not None:
        before_capture(repo)
    resolved, source = services.copy_folder_authority(authority, folder)
    captured = services.capture_from_folder(source, resolved, list(paths), created_by="capsule/rocko")
    materialize_checkpoint(authority, captured["snapshot_id"], experiment_id=experiment, created_by="capsule/rocko")
    return authority, repo, experiment_root(authority, experiment)


def _no_code_runs(repo, marker):
    """Repo settings that would each run a program if AR's git honoured them: hooks, fsmonitor, a clean filter on
    *.dat, and commit signing. The marker file appears if any one of them runs."""
    script = repo.parent / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n", encoding="utf-8")
    script.chmod(0o755)
    for key, value in (("filter.x.clean", str(script)), ("core.fsmonitor", str(script)),
                       ("commit.gpgSign", "true"), ("gpg.program", str(script))):
        _git(repo, "config", key, value)
    for hook in ("reference-transaction", "post-commit", "pre-commit"):
        (repo / ".git" / "hooks" / hook).write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
        (repo / ".git" / "hooks" / hook).chmod(0o755)


def test_a_project_writes_back_as_a_new_branch_and_the_persons_repo_is_otherwise_untouched(tmp_path, monkeypatch):
    # Source192 (the person's design, 2026-10-31): "written back when approved, as a branch on git projects".
    from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
    from agent_rocko.workspace_materialization import project_patch, write_back, write_back_prepare, write_back_undo
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {
        "src/wc.py": b"def count(text):\n    return len(text)\n", "notes.txt": b"old notes\n",
        ".gitignore": b"*.log\n", ".gitattributes": b"*.dat filter=x\n", "x.dat": b"data\n",
        "run.sh": b"#!/bin/sh\necho hi\n"})
    marker = tmp_path / "CODE-RAN"
    _no_code_runs(repo, marker)
    (copy / "src/wc.py").write_bytes(b"def count(text):\n    return len(text.split())\n")
    (copy / "src/new.py").write_bytes(b"print('new')\n")
    (copy / "notes.txt").unlink()
    (copy / "out.log").write_bytes(b"a log the repo ignores\n")
    (copy / "x.dat").write_bytes(b"changed data\n")
    (copy / "run.sh").write_bytes(b"#!/bin/sh\necho hello\n")
    patch = project_patch(authority, "new-project-fix-wc")
    assert patch["git_folder"] == "E:\\work\\repo"
    assert {"path": "out.log", "reason": "ignored by the repo"} in patch["left_out"]
    assert "out.log" not in {row["path"] for row in patch["files"]}
    before = _person_state(repo)
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert plan["branch"] == "rocko/fix-wc" and plan["conflicts"] == [] and plan["head"] == before["head"]
    assert plan["head_ref"] == "refs/heads/main" and plan["folder"] == "E:\\work\\repo"
    assert [(row["path"], row["change"], row["lines_added"], row["lines_removed"]) for row in plan["files"]] == [
        ("notes.txt", "deleted", 0, 1), ("run.sh", "modified", 1, 1), ("src/new.py", "added", 1, 0),
        ("src/wc.py", "modified", 1, 1)]
    assert {"path": "x.dat", "reason": "the repo runs a filter on it"} in plan["left_out"]
    assert {"path": "out.log", "reason": "ignored by the repo"} in plan["left_out"]
    arguments = {key: value for key, value in plan["next"].items() if key != "action"}
    assert plan["next"]["action"] == "write_back" and plan["next"]["capsule_id"] == "owner"
    assert arguments["files"] == ["notes.txt", "run.sh", "src/new.py", "src/wc.py"]
    # Source193 (gap 3): the approval card shows this line, and write_back checks it against the plan again.
    assert arguments["summary"] == plan["summary"] == (
        "4 files as one new commit on the new branch rocko/fix-wc, made from the last commit on main ("
        + before["head"][:12] + ") in E:\\work\\repo: notes.txt (deleted, +0 -1), run.sh (modified, +1 -1), "
        "src/new.py (added, +1 -0), src/wc.py (modified, +1 -1)")
    assert plan["summary"] in plan["say"]
    for wrong in ({"plan_sha256": "0" * 64}, {"branch": "rocko/other"}, {"files": arguments["files"][::-1]},
                  {"files": arguments["files"][:-1]}, {"summary": arguments["summary"] + "."},
                  {"capsule_id": "other-worker"}):
        with pytest.raises(WorkspaceExperimentConflict, match="prepare again"):
            write_back(authority, "new-project-fix-wc", **{**arguments, **wrong})
    assert _git(repo, "for-each-ref", "refs/heads/rocko") == ""
    done = write_back(authority, "new-project-fix-wc", **arguments)
    assert done["branch"] == "rocko/fix-wc" and done["based_on"] == before["head"]
    assert _git(repo, "rev-parse", "rocko/fix-wc") == done["commit"]
    assert _git(repo, "rev-parse", done["commit"] + "^") == before["head"]
    assert _git(repo, "log", "-1", "--format=%an <%ae>", done["commit"]) == "Agent Rocko <rocko@agent-rocko.invalid>"
    assert _git(repo, "show", "rocko/fix-wc:src/wc.py") == "def count(text):\n    return len(text.split())"
    assert _git(repo, "show", "rocko/fix-wc:src/new.py") == "print('new')"
    assert _git(repo, "show", "rocko/fix-wc:x.dat") == "data"  # Left out: the branch keeps the last commit's file.
    assert _git(repo, "ls-tree", "--name-only", "rocko/fix-wc", "--", "notes.txt", "out.log") == ""
    assert _git(repo, "ls-tree", "rocko/fix-wc", "--", "run.sh").startswith("100644 ")
    assert _git(repo, "diff", "--name-only", "main", "rocko/fix-wc").split() == [
        "notes.txt", "run.sh", "src/new.py", "src/wc.py"]
    assert _person_state(repo) == before  # Working files, index, HEAD, current branch: all as they were.
    assert not marker.exists()  # No hook, fsmonitor, filter or signing program ran.
    _git(repo, "fsck", "--no-progress")
    again = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert again["branch"] == "rocko/fix-wc-2" and again["files"] == plan["files"]
    assert again["summary"] == plan["summary"].replace("rocko/fix-wc,", "rocko/fix-wc-2,")
    with pytest.raises(WorkspaceExperimentConflict, match="no longer points"):
        write_back_undo(authority, "new-project-fix-wc", branch="rocko/fix-wc", commit=before["head"])
    with pytest.raises(PermissionError):
        write_back_undo(authority, "new-project-fix-wc", branch="main", commit=before["head"])
    _git(repo, "branch", "rocko/person-made", before["head"])
    with pytest.raises(PermissionError, match="not written by AR"):
        write_back_undo(authority, "new-project-fix-wc", branch="rocko/person-made", commit=before["head"])
    undone = write_back_undo(authority, "new-project-fix-wc", branch="rocko/fix-wc", commit=done["commit"])
    assert undone["removed"] is True and _git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/rocko") == (
        "refs/heads/rocko/person-made")
    assert _person_state(repo) == before and not marker.exists()


def test_a_branch_takes_the_copys_executable_bit_as_the_plan_does(tmp_path, monkeypatch):
    # Source296 (kick-off 2): an edited file whose executable bit changed in the copy keeps that change on the branch.
    from agent_rocko.workspace_materialization import write_back, write_back_prepare

    def make_tool_executable(repo):
        (repo / "tool.sh").chmod(0o755)
        _git(repo, "commit", "-q", "-am", "tool runs")

    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"tool.sh": b"echo one\n", "run.py": b"one\n"},
                                         before_capture=make_tool_executable)
    assert _git(repo, "ls-tree", "HEAD", "--", "tool.sh").startswith("100755 ")
    (copy / "tool.sh").write_bytes(b"echo two\n")
    (copy / "tool.sh").chmod(0o644)
    (copy / "run.py").write_bytes(b"two\n")
    (copy / "run.py").chmod(0o755)
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert {row["path"]: row["mode"] for row in plan["files"]} == {"run.py": "100755", "tool.sh": "100644"}
    done = write_back(authority, "new-project-fix-wc",
                      **{key: value for key, value in plan["next"].items() if key != "action"})
    assert _git(repo, "ls-tree", done["commit"], "--", "tool.sh").startswith("100644 ")
    assert _git(repo, "ls-tree", done["commit"], "--", "run.py").startswith("100755 ")


def test_a_write_back_names_every_conflict_and_writes_nothing(tmp_path, monkeypatch):
    from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
    from agent_rocko.workspace_materialization import write_back, write_back_prepare
    authority, repo, copy = _git_project(
        tmp_path, monkeypatch, {"dirty.txt": b"one\n", "moved.txt": b"one\n", "fine.txt": b"one\n"},
        before_capture=lambda repo: (repo / "dirty.txt").write_bytes(b"uncommitted\n"))
    for name in ("dirty.txt", "moved.txt", "fine.txt"):
        (copy / name).write_bytes(b"two\n")
    (copy / "both.txt").write_bytes(b"made in the copy\n")
    # After the copy: the person commits a change to moved.txt and a file at the copy's new path.
    (repo / "moved.txt").write_bytes(b"theirs\n")
    (repo / "both.txt").write_bytes(b"made by the person\n")
    _git(repo, "add", "moved.txt", "both.txt")
    _git(repo, "commit", "-q", "-m", "theirs")
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert {row["path"]: row["reason"] for row in plan["conflicts"]} == {
        "moved.txt": "changed in the repo since the copy was made (uncommitted edits, or a newer commit)",
        "both.txt": "already in the repo's last commit"}
    # Auditor 203000 item 6: dirty.txt's working bytes are still what the copy started from, so it is no conflict;
    # the plan says the new branch carries the person's own uncommitted edits in it.
    assert [row["path"] for row in plan["files"]] == ["dirty.txt", "fine.txt"] and plan["next"] is None
    assert "also carries your own uncommitted edits in dirty.txt" in plan["summary"]
    assert "conflicts" in plan["say"]
    with pytest.raises(WorkspaceExperimentConflict, match="conflicts"):
        write_back(authority, "new-project-fix-wc", capsule_id="owner", plan_sha256=plan["plan_sha256"],
                   branch=plan["branch"], files=[row["path"] for row in plan["files"]], summary=plan["summary"])
    assert _git(repo, "for-each-ref", "refs/heads/rocko") == ""


def test_a_write_back_names_uncommitted_working_folder_edits_made_after_the_copy(tmp_path, monkeypatch):
    # Phase 2 (auditor 183000 item 10): the last commit still matches, but the person's working folder changed since
    # the copy: an edit, a removal, and an untracked file at a path the copy adds. Each is a conflict; nothing written.
    from agent_rocko.workspace_materialization import write_back_prepare
    authority, repo, copy = _git_project(
        tmp_path, monkeypatch, {"edited.txt": b"one\n", "removed.txt": b"one\n", "fine.txt": b"one\n"})
    for name in ("edited.txt", "removed.txt", "fine.txt"):
        (copy / name).write_bytes(b"two\n")
    (copy / "new.txt").write_bytes(b"made in the copy\n")
    (copy / "other.txt").write_bytes(b"also made in the copy\n")
    before_head = _git(repo, "rev-parse", "HEAD")
    (repo / "edited.txt").write_bytes(b"the person's uncommitted edit\n")
    (repo / "removed.txt").unlink()
    (repo / "new.txt").write_bytes(b"the person's untracked file\n")
    (repo / "other.txt").symlink_to("fine.txt")
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert {row["path"]: row["reason"] for row in plan["conflicts"]} == {
        "edited.txt": "changed in the working folder since the copy was made (uncommitted edits)",
        "removed.txt": "removed from the working folder since the copy was made",
        "new.txt": "a file of this name is in the working folder (not committed)",
        "other.txt": "a file of this name is in the working folder (not committed)"}
    assert [row["path"] for row in plan["files"]] == ["fine.txt"] and plan["next"] is None
    assert _git(repo, "rev-parse", "HEAD") == before_head and _git(repo, "for-each-ref", "refs/heads/rocko") == ""
    assert (repo / "edited.txt").read_bytes() == b"the person's uncommitted edit\n"


def test_the_branch_is_named_after_the_project_not_the_copys_id(tmp_path, monkeypatch):
    # Source193 (P192W): the branch was rocko/2fcf5860..., the copy's hash id. The capsule names the project.
    from agent_rocko.workspace_materialization import write_back, write_back_prepare
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"a.txt": b"one\n"})
    (copy / "a.txt").write_bytes(b"two\n")
    assert write_back_prepare(authority, "new-project-fix-wc", capsule_id="reviewer")["branch"] == "rocko/fix-wc"
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="Greet_Fix-Worker")
    assert plan["branch"] == "rocko/greet-fix" and "new branch rocko/greet-fix," in plan["summary"]
    done = write_back(authority, "new-project-fix-wc", **{key: value for key, value in plan["next"].items()
                                                          if key != "action"})
    assert _git(repo, "show", "rocko/greet-fix:a.txt") == "two" and done["branch"] == "rocko/greet-fix"
    assert write_back_prepare(authority, "new-project-fix-wc", capsule_id="greet-fix-reviewer")["branch"] == (
        "rocko/greet-fix-2")


def test_a_branch_made_after_the_plan_is_never_overwritten(tmp_path, monkeypatch):
    from agent_rocko import workspace_materialization as materialization
    from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"a.txt": b"one\n"})
    (copy / "a.txt").write_bytes(b"two\n")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "branch", "rocko/taken", head)
    # As if the person made the branch between AR's last check and its write: the plan still names it.
    monkeypatch.setattr(materialization, "_branch_name", lambda git, experiment_id: "rocko/taken")
    plan = materialization.write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    with pytest.raises(WorkspaceExperimentConflict, match="update-ref"):
        materialization.write_back(authority, "new-project-fix-wc", **{
            key: value for key, value in plan["next"].items() if key != "action"})
    assert _git(repo, "rev-parse", "rocko/taken") == head


def test_a_write_back_needs_a_commit_and_works_from_a_detached_head(tmp_path, monkeypatch):
    from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
    from agent_rocko.workspace_materialization import write_back, write_back_prepare
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"a.txt": b"one\n"},
                                         before_capture=lambda repo: _git(repo, "checkout", "-q", "--detach"))
    (copy / "a.txt").write_bytes(b"two\n")
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert plan["head_ref"] is None and "a detached HEAD" in plan["say"]
    done = write_back(authority, "new-project-fix-wc", **{key: value for key, value in plan["next"].items()
                                                          if key != "action"})
    assert _git(repo, "show", done["branch"] + ":a.txt") == "two"
    assert _git(repo, "rev-parse", done["branch"] + "^") == plan["head"]
    # A repo with no commit yet has nothing to branch from.
    import shutil
    shutil.rmtree(repo / ".git")
    _git(repo, "init", "-q")
    with pytest.raises(WorkspaceExperimentConflict, match="no commit yet"):
        write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    # Not a git repo at all: the patch is the hand-off.
    shutil.rmtree(repo / ".git")
    with pytest.raises(ValueError, match="patch"):
        write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")


def test_a_write_back_stores_bytes_as_the_persons_git_would(tmp_path, monkeypatch):
    # Windows git with core.autocrlf=true checks out LF blobs as CRLF files; the copy holds those CRLF bytes.
    from agent_rocko.workspace_materialization import write_back, write_back_prepare

    def checkout_with_crlf(repo):
        (repo / "wc.py").write_bytes(b"one\r\ntwo\r\n")
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"wc.py": b"one\ntwo\n"},
                                         settings=(("core.autocrlf", "true"),), before_capture=checkout_with_crlf)
    (copy / "wc.py").write_bytes(b"one\r\nTWO\r\n")
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert plan["conflicts"] == [] and [row["lines_added"] for row in plan["files"]] == [1]
    done = write_back(authority, "new-project-fix-wc", **{key: value for key, value in plan["next"].items()
                                                          if key != "action"})
    blob = _git(repo, "rev-parse", done["branch"] + ":wc.py")
    import subprocess
    assert subprocess.run(["git", "cat-file", "blob", blob], cwd=repo, capture_output=True,
                          check=True).stdout == b"one\nTWO\n"  # Stored LF, as the person's git would store it.
    # Without the person's setting the CRLF bytes look like an uncommitted edit: a conflict, never a wrong branch.
    # Source295: settings that couldn't be read (None) carry nothing, so this stays a conflict.
    from agent_rocko import workspace_materialization as materialization
    monkeypatch.setattr(materialization, "_person_git_settings", lambda folder: None)
    assert [row["path"] for row in write_back_prepare(authority, "new-project-fix-wc",
                                                      capsule_id="owner")["conflicts"]] == ["wc.py"]


def test_a_write_back_refuses_paths_through_a_submodule_or_a_link(tmp_path, monkeypatch):
    from agent_rocko.workspace_materialization import write_back_prepare

    def submodule_and_link(repo):
        head = _git(repo, "rev-parse", "HEAD")
        _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
        (repo / "target").mkdir()
        (repo / "link").symlink_to("target")
        _git(repo, "add", "link")
        _git(repo, "commit", "-q", "-m", "submodule and link")
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"a.txt": b"one\n"},
                                         before_capture=submodule_and_link, paths=("a.txt",))  # A copy skips links.
    for name in ("sub/x.py", "link/y.py"):
        (copy / name).parent.mkdir(exist_ok=True)
        (copy / name).write_bytes(b"x = 1\n")
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert {row["path"]: row["reason"] for row in plan["conflicts"]} == {
        "sub/x.py": "inside a submodule or a link in the repo", "link/y.py": "inside a submodule or a link in the repo"}
    assert plan["next"] is None


def test_a_listed_folder_inside_a_repo_writes_back_under_its_own_folder(tmp_path, monkeypatch):
    from agent_rocko.workspace_materialization import write_back, write_back_prepare
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"pkg/a.py": b"a = 1\n", "top.txt": b"top\n"},
                                         folder="E:\\work\\repo\\pkg")
    assert sorted(path.name for path in copy.iterdir()) == ["a.py"]
    (copy / "a.py").write_bytes(b"a = 2\n")
    (copy / "b.py").write_bytes(b"b = 1\n")
    plan = write_back_prepare(authority, "new-project-fix-wc", capsule_id="owner")
    assert plan["prefix"] == "pkg/" and [row["path"] for row in plan["files"]] == ["a.py", "b.py"]
    done = write_back(authority, "new-project-fix-wc", **{key: value for key, value in plan["next"].items()
                                                          if key != "action"})
    assert _git(repo, "diff", "--name-only", "HEAD", done["branch"]).split() == ["pkg/a.py", "pkg/b.py"]
    assert _git(repo, "show", done["branch"] + ":pkg/a.py") == "a = 2"


def test_the_write_back_actions_go_through_the_service_with_the_projects_capsule(tmp_path, monkeypatch):
    import json
    from agent_rocko import workspace_session_bindings
    from agent_rocko.mediated_application_services import _workspace_manage_validator
    from agent_rocko.workspace_experiment_application_services import (
        WRITE_BACK_ACTIONS, build_workspace_experiment_application_service_bindings)
    assert WRITE_BACK_ACTIONS == {"write_back_prepare", "write_back", "write_back_undo"}
    for action in sorted(WRITE_BACK_ACTIONS):
        request = {"payload_json": json.dumps({"action": action, "capsule_id": "owner"})}
        assert _workspace_manage_validator(102)(request) is None
        with pytest.raises(ValueError, match="unsupported"):
            _workspace_manage_validator(101)(request)
    authority, repo, copy = _git_project(tmp_path, monkeypatch, {"a.txt": b"one\n"})
    (copy / "a.txt").write_bytes(b"two\n")
    checked = []

    class Fabric:
        def require_capsule_permission(self, **kwargs):
            checked.append(kwargs["capsule_id"])

        def capsule_workspace_root(self, capsule_id):
            return authority.workspace_root

    monkeypatch.setattr(workspace_session_bindings, "_capsule_workspace_binding",
                        lambda fabric, capsule_id: {"experiment_id": "new-project-fix-wc"} if capsule_id == "owner"
                        else None)
    manage = build_workspace_experiment_application_service_bindings(authority, fabric=Fabric())[1].handler

    class Context:
        class principal:
            principal_id = "capsule/rocko"
        request_id = "request-1"

        @staticmethod
        def cancelled():
            return False
    plan = manage(Context, {"action": "write_back_prepare", "capsule_id": "owner"})
    done = manage(Context, plan["next"])
    assert checked == ["owner", "owner"] and _git(repo, "rev-parse", done["branch"]) == done["commit"]
    assert manage(Context, {**done["undo"], "capsule_id": "owner"})["removed"] is True
    from agent_rocko.application_services import ApplicationServiceError
    with pytest.raises(ApplicationServiceError):
        manage(Context, {"action": "write_back_prepare", "capsule_id": "owner", "extra": 1})


def test_only_a_new_catalog_accepts_folder_allow():
    import json
    from agent_rocko.mediated_application_services import _workspace_manage_validator
    request = {"payload_json": json.dumps({"action": "folder_allow", "folder": "E:\\work\\repo"})}
    assert _workspace_manage_validator(100)(request) is None
    with pytest.raises(ValueError, match="unsupported"):
        _workspace_manage_validator(99)(request)
    capture = {"payload_json": json.dumps({"action": "checkpoint_capture", "selected_paths": ["a"]})}
    assert _workspace_manage_validator(99)(capture) is None and _workspace_manage_validator(100)(capture) is None
    with pytest.raises(ValueError, match="unsupported"):
        _workspace_manage_validator(100)({"payload_json": json.dumps({"action": "folder_remove"})})
    patch = {"payload_json": json.dumps({"action": "patch", "capsule_id": "owner"})}  # Source185.
    assert _workspace_manage_validator(101)(patch) is None and _workspace_manage_validator(101)(request) is None
    with pytest.raises(ValueError, match="unsupported"):
        _workspace_manage_validator(100)(patch)


def test_checkpoint_compare_candidate_and_independent_review_are_exact(tmp_path: Path):
    authority = _authority(tmp_path)
    workspace = authority.workspace_root
    (workspace / "src").mkdir()
    (workspace / "src" / "one.py").write_text("one\n", encoding="utf-8")
    (workspace / "empty.txt").write_bytes(b"")

    checkpoint = authority.capture_checkpoint(
        ["src", "empty.txt"], created_by="capsule/worker"
    )
    replay = authority.capture_checkpoint(
        ["empty.txt", "src"], created_by="capsule/worker"
    )
    assert replay["snapshot_id"] == checkpoint["snapshot_id"]
    assert replay["created"] is False
    assert checkpoint["file_count"] == 2
    assert checkpoint["content_restorable"] is True
    assert next(item for item in checkpoint["files"] if item["path"] == "empty.txt")[
        "artifact_id"
    ] is None

    (workspace / "src" / "one.py").write_text("changed\n", encoding="utf-8")
    (workspace / "src" / "two.py").write_text("two\n", encoding="utf-8")
    live = authority.compare_checkpoint(checkpoint["snapshot_id"])
    assert live["modified"] == ["src/one.py"]
    assert live["added"] == ["src/two.py"]
    assert live["mutates_state"] is False

    prepared = authority.prepare_promotion(
        checkpoint["snapshot_id"], created_by="capsule/worker"
    )
    candidate = prepared["candidate"]
    comparison = prepared["comparison"]
    assert candidate["base_checkpoint_id"] == checkpoint["snapshot_id"]
    assert comparison["observed_snapshot_id"] == candidate["snapshot_id"]
    assert prepared["promotion_performed"] is False

    with pytest.raises(ValueError, match="independent"):
        authority.review_promotion(
            candidate["snapshot_id"],
            expected_candidate_sha256=candidate["snapshot_sha256"],
            expected_comparison_sha256=comparison["comparison_sha256"],
            review_id="review-one",
            reviewer_id="capsule/worker",
            decision="approved",
            reason="looks good",
        )

    review = authority.review_promotion(
        candidate["snapshot_id"],
        expected_candidate_sha256=candidate["snapshot_sha256"],
        expected_comparison_sha256=comparison["comparison_sha256"],
        review_id="review-one",
        reviewer_id="capsule/reviewer",
        decision="approved",
        reason="bounded diff reviewed",
    )
    assert review["decision"] == "approved"
    assert review["promotion_performed"] is False
    assert review["created"] is True
    assert authority.get_review("review-one")["review_sha256"] == review["review_sha256"]
    assert authority.integrity_check() == {
        "schema_version": 1,
        "status": "ok",
        "snapshot_count": 2,
        "review_count": 1,
    }


def test_review_and_snapshot_idempotency_conflicts_fail_closed(tmp_path: Path):
    authority = _authority(tmp_path)
    (authority.workspace_root / "file.txt").write_text("base", encoding="utf-8")
    checkpoint = authority.capture_checkpoint(["file.txt"], created_by="author")
    (authority.workspace_root / "file.txt").write_text("next", encoding="utf-8")
    prepared = authority.prepare_promotion(checkpoint["snapshot_id"], created_by="author")
    candidate = prepared["candidate"]
    comparison = prepared["comparison"]

    first = authority.review_promotion(
        candidate["snapshot_id"],
        expected_candidate_sha256=candidate["snapshot_sha256"],
        expected_comparison_sha256=comparison["comparison_sha256"],
        review_id="review-idempotent",
        reviewer_id="reviewer",
        decision="rejected",
        reason="needs work",
    )
    second = authority.review_promotion(
        candidate["snapshot_id"],
        expected_candidate_sha256=candidate["snapshot_sha256"],
        expected_comparison_sha256=comparison["comparison_sha256"],
        review_id="review-idempotent",
        reviewer_id="reviewer",
        decision="rejected",
        reason="needs work",
    )
    assert first["created"] is True
    assert second["created"] is False

    with pytest.raises(WorkspaceExperimentConflict, match="another immutable decision"):
        authority.review_promotion(
            candidate["snapshot_id"],
            expected_candidate_sha256=candidate["snapshot_sha256"],
            expected_comparison_sha256=comparison["comparison_sha256"],
            review_id="review-other",
            reviewer_id="reviewer-two",
            decision="approved",
            reason="changed mind",
        )


def test_bounds_and_link_rejection_do_not_mutate_workspace(tmp_path: Path):
    authority = _authority(tmp_path)
    path = authority.workspace_root / "file.txt"
    path.write_text("same", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="unsafe"):
        authority.capture_checkpoint(["../file.txt"], created_by="author")
    assert path.read_bytes() == before

    link = authority.workspace_root / "link.txt"
    try:
        link.symlink_to(path)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ValueError, match="links or reparse"):
        authority.capture_checkpoint(["link.txt"], created_by="author")


def test_changed_during_double_scan_is_rejected(tmp_path: Path, monkeypatch):
    authority = _authority(tmp_path)
    path = authority.workspace_root / "file.txt"
    path.write_text("first", encoding="utf-8")
    original = authority._scan
    calls = 0

    def changing(*args, **kwargs):
        nonlocal calls
        calls += 1
        result = original(*args, **kwargs)
        if calls == 1:
            path.write_text("second", encoding="utf-8")
        return result

    monkeypatch.setattr(authority, "_scan", changing)
    with pytest.raises(WorkspaceExperimentConflict, match="between identity"):
        authority.capture_checkpoint(["file.txt"], created_by="author")


@pytest.mark.parametrize("bound", ["DIRECTORIES", "ENTRIES"])
def test_discovery_bounds_empty_directories_before_import(tmp_path: Path, monkeypatch, bound):
    authority = _authority(tmp_path)
    tree = authority.workspace_root / "tree"
    tree.mkdir()
    for index in range(4):
        (tree / f"empty{index}").mkdir()
    (tree / "note.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(workspace_module, f"MAX_WORKSPACE_SCAN_{bound}", 2)
    with pytest.raises(ValueError, match="scan bound"):
        authority.capture_checkpoint(["tree"], created_by="author")
    assert authority.integrity_check()["snapshot_count"] == 0
    assert (tree / "note.txt").read_text(encoding="utf-8") == "keep"


def test_cancel_during_discovery_stops_before_hashing(tmp_path: Path, monkeypatch):
    authority = _authority(tmp_path)
    tree = authority.workspace_root / "tree"
    tree.mkdir()
    (tree / "note.txt").write_text("keep", encoding="utf-8")
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        return calls == 3

    def unexpected_hash(*args, **kwargs):
        pytest.fail("cancelled discovery must not start reading file content")

    monkeypatch.setattr(workspace_module, "_hash_file", unexpected_hash)
    with pytest.raises(WorkspaceExperimentError, match="cancelled"):
        authority.capture_checkpoint(["tree"], created_by="author", cancel_check=cancel)
    assert authority.integrity_check()["snapshot_count"] == 0


def test_growing_file_read_is_bounded_by_inspected_size(tmp_path: Path):
    path = tmp_path / "growing.txt"
    path.write_bytes(b"a")
    before = path.stat()
    calls = 0

    def grow():
        nonlocal calls
        calls += 1
        assert calls <= 2, "hashing must not follow an indefinitely growing file"
        with path.open("ab") as stream:
            stream.write(b"b")
        return False

    with pytest.raises(WorkspaceExperimentConflict, match="grew"):
        workspace_module._hash_file(path, before=before, cancel_check=grow)
    assert calls == 1


def test_overlapping_selections_share_discovery_budget(tmp_path: Path, monkeypatch):
    authority = _authority(tmp_path)
    tree = authority.workspace_root / "tree"
    (tree / "nested").mkdir(parents=True)
    (tree / "nested" / "note.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(workspace_module, "MAX_WORKSPACE_SCAN_DIRECTORIES", 2)
    result = authority.capture_checkpoint(["tree", "tree/nested"], created_by="author")
    assert result["file_count"] == 1


def test_explicit_file_cannot_exceed_bound_after_directory_scan(tmp_path: Path, monkeypatch):
    authority = _authority(tmp_path)
    (authority.workspace_root / "tree").mkdir()
    (authority.workspace_root / "tree" / "a.txt").write_text("a", encoding="utf-8")
    (authority.workspace_root / "z.txt").write_text("z", encoding="utf-8")
    monkeypatch.setattr(workspace_module, "MAX_WORKSPACE_SNAPSHOT_FILES", 1)
    with pytest.raises(ValueError, match="file bound"):
        authority.capture_checkpoint(["tree", "z.txt"], created_by="author")
    assert authority.integrity_check()["snapshot_count"] == 0
