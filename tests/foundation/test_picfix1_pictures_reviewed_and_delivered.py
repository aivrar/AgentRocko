"""picfix1: a picture a worker made is a change the reviewer sees, the approval holds, and the person is given.

Try 61: the candidate (cli_job_fabric._candidate) and the delivered patch (project_patch) read the copy's changes
without pictures, so the reviewer's copy held the new hero.png in its base commit (not a change), the approval's
evidence did not cover it, and changes.patch left it out. Both kinds of worker meet this one path.

Real: AR's project-copy store (test_merge_at_capture_merge1's), _project_changes, _candidate, the lay and the copy
(make_job_copy with real git), _check_candidate_copy, the own-review record check, project_patch with its artifact
store, run_reviewer through test_cli_job_phase2's seam, and the words told to the person (owner_turn_record).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab, cli_job_runner, owner_turn_record, workspace_materialization
from agent_rocko import workspace_file_edits as edits
from .test_cli_job_phase2 import _judgment, _reviewer_seam, area  # noqa: F401  (area by name)
from .test_conversation_branches import invoke
from .test_job_tools_4a import PNG
from .test_merge_at_capture_merge1 import EXP, POSIX, USER, _repo, store  # noqa: F401
from .test_workspace_session_release import _fork_fixture

OTHER_PNG = PNG[:-1] + b"\x01"
pytestmark = POSIX


def _picture(fabric, data, path="images/hero.png"):
    now = edits.read_image(fabric.workspace_experiments, fabric, EXP, path, principal_id=USER)
    edits.write_image(fabric.workspace_experiments, fabric, EXP, path, principal_id=USER,
                      expected_sha256=now["sha256"] if now["exists"] else None, data=data)


@pytest.fixture
def bare(tmp_path):
    """AR's real project-copy store with no change yet."""
    fabric, registry, context, payload = _fork_fixture(tmp_path / "bare")
    invoke(registry, context, payload)
    return fabric


def test_the_candidate_holds_the_picture_and_its_text_patch_does_not(store):
    _picture(store, PNG)
    patch, changes = fab._candidate(store, EXP)
    pictures = [item for item in changes if item.get("image")]
    assert [(item["path"], item["new"], item["old"]) for item in pictures] == [("images/hero.png", PNG, None)]
    assert b"hero.png" not in patch and b"a.py" in patch
    before = fab.candidate_digest(changes)
    _picture(store, OTHER_PNG)
    assert fab.candidate_digest(fab._candidate(store, EXP)[1]) != before


def test_the_reviewer_s_copy_shows_a_new_picture_as_a_change(store, tmp_path):
    _picture(store, PNG)
    _, changes = fab._candidate(store, EXP)
    source = _repo(tmp_path / "src", {"README.md": "x\n"})
    copy = cli_job_runner.make_job_copy(source, tmp_path / "review",
                                        lay=fab._project_lay(store.workspace_experiments, EXP, changes))
    in_base = subprocess.run(["git", "-C", str(copy), "ls-files"], capture_output=True, text=True, check=True).stdout
    assert "images/hero.png" not in in_base.split()  # Absent in the base commit: the picture is new.
    fab._write_candidate(copy, changes)
    fab._check_candidate_copy(copy, changes)
    status = subprocess.run(["git", "-C", str(copy), "status", "--porcelain", "-uall"], capture_output=True,
                            text=True, check=True).stdout
    assert "images/hero.png" in status and (copy / "images" / "hero.png").read_bytes() == PNG


def _image_change(data=PNG, path="images/hero.png"):
    return {"path": path, "old": None, "new": data, "image": True, "executable": False, "change": "added"}


@pytest.mark.parametrize("text_change", [True, False])
def test_a_reviewer_is_told_the_pictures_must_name_them_and_its_approval_records_them(area, monkeypatch, text_change):
    from .test_cli_job_phase2 import _review_change
    changes = ([_review_change(b"print('two')\n")] if text_change else []) + [_image_change()]
    patch = b"patch" if text_change else b""
    review, asked = _reviewer_seam(area, monkeypatch, [_judgment("approved").replace(
        "Checked the change to app.py.", "Checked app.py and images/hero.png.")], [(patch, changes)])
    assert json.loads(review())["verdict"] == "approved"  # A change of pictures only is reviewed and approved too.
    prompt = asked[0]["prompt"]
    assert ('These changed files are pictures, in the copy and in git status but not in the text patch: '
            '["images/hero.png"]. Open each one and judge it against the goal.') in prompt
    assert '"images/hero.png"' in prompt.split("name each changed file by its path")[1].split("\n")[0]
    run = [row for row in fab._read_state(next((area / "state" / "cli-jobs").rglob("state.json")).parent)["runs"]
           if row.get("role") == "reviewer"][-1]
    assert run["candidate_sha256"] == fab.candidate_digest(changes)


def test_a_judgment_that_skips_the_picture_is_not_taken(area, monkeypatch):
    review, _ = _reviewer_seam(area, monkeypatch, [_judgment("approved").replace(
        "Checked the change to app.py.", "Checked it."), _judgment("approved").replace(
        "Checked the change to app.py.", "Checked images/hero.png.")], [(b"", [_image_change()])])
    assert json.loads(review())["verdict"] == "approved"  # The first, naming nothing, was read as no answer.


def test_a_picture_changed_after_the_review_voids_the_approval_and_an_older_run_keeps_the_patch_check(monkeypatch):
    now = [(b"patch", [_image_change(OTHER_PNG)])]
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: now[0])
    run = {"ok": True, "copy_checked": True, "patch_sha256": hashlib.sha256(b"patch").hexdigest()}
    with pytest.raises(ValueError, match="changed after the reviewer read it"):
        fab._check_review_run(None, {**run, "candidate_sha256": fab.candidate_digest([_image_change()])}, EXP)
    fab._check_review_run(None, {**run, "candidate_sha256": fab.candidate_digest(now[0][1])}, EXP)
    fab._check_review_run(None, run, EXP)  # Before picfix1: no digest, so the patch only, as today.


def test_the_delivered_patch_lists_the_picture_with_a_link_and_says_to_take_it(store):
    _picture(store, PNG)
    made = workspace_materialization.project_patch(store.workspace_experiments, EXP)
    assert made["patch_path"] and [row["path"] for row in made["files"]] == ["README.md", "a.py"]
    assert [(row["path"], row["change"]) for row in made["pictures"]] == [("images/hero.png", "added")]
    artifact = made["pictures"][0]["artifact_id"]
    assert artifact == "sha256:" + hashlib.sha256(PNG).hexdigest() and made["picture_errors"] == []
    assert "images/hero.png" not in [row["path"] for row in made["left_out"]]
    assert "take each with it, from its link" in made["apply"]
    said = owner_turn_record._patch_part(made)
    assert "1 changed picture is not in the patch, take each with it: images/hero.png at " in said


def test_a_change_of_pictures_only_is_delivered(bare):
    _picture(bare, PNG)
    made = workspace_materialization.project_patch(bare.workspace_experiments, EXP)
    assert made["patch_path"] is None and made["files"] == []
    assert [row["path"] for row in made["pictures"]] == ["images/hero.png"] and made["pictures"][0]["artifact_id"]
    assert made["apply"].startswith("No text changes; the change is the files in pictures.")
    record = owner_turn_record.TurnRecord(None, None, made)
    assert record.patch is made
    said = owner_turn_record._patch_part(made)
    assert said.startswith("changed only pictures in this project") and "; the changed picture: images/hero.png at " in said


def test_the_workflow_hands_over_a_change_of_pictures_only(monkeypatch):
    from agent_rocko import orchestrator_fabric, workspace_session_bindings
    made = {"patch_path": None, "files": [], "pictures": [{"path": "images/hero.png", "change": "added"}]}
    monkeypatch.setattr(workspace_materialization, "project_patch", lambda authority, experiment_id: made)
    monkeypatch.setattr(workspace_session_bindings, "_capsule_workspace_binding",
                        lambda fabric, capsule_id: {"experiment_id": "new-project-1"})
    journal = SimpleNamespace(snapshot=lambda: {"config": {"owner_capsule_id": "owner",
                                                           "original_workloads": [{"capsule_id": "w1"}]}})
    fabric = SimpleNamespace(task_execution_authority=SimpleNamespace(runtime=SimpleNamespace(
        controller=SimpleNamespace(_journal=lambda workflow_id: journal))), workspace_experiments=object())
    handed = orchestrator_fabric.OrchestratorFabric._workflow_project_patch(
        fabric, SimpleNamespace(capsule_id="owner"), "wf-1")
    assert handed == {**made, "capsule_id": "w1"}


def test_copy_retirement_still_keeps_the_picture_as_a_left_out_file(store):
    _picture(store, PNG)
    made = workspace_materialization.project_patch(store.workspace_experiments, EXP, snapshots=0, left_out_limit=None,
                                                   pictures=False)
    assert made["pictures"] == [] and {"path": "images/hero.png", "reason": "binary or not UTF-8 text"} in made[
        "left_out"]


def test_a_retired_copy_still_keeps_its_new_picture_as_a_saved_file(tmp_path):
    """Through copy retirement itself (test_copy_retirement_a1's real path): a real PNG the patch can't hold is still
    saved beside it, as before picfix1."""
    from agent_rocko import workspace_copy_retirement as retire
    from .test_copy_retirement_a1 import _area, _later, _project
    fabric, _, _, _ = _project(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    (root / 'images').mkdir()
    (root / 'images' / 'hero.png').write_bytes(PNG)
    assert retire.retire_idle_copies(fabric, now_ns=_later())['retired'] == 1
    assert (_area(fabric) / retire.FILES_NAME / 'images' / 'hero.png').read_bytes() == PNG


# Fix round (Codex) ---------------------------------------------------------------------------------------------------
def _seeded(tmp_path, files):
    """AR's real project-copy store whose checkpoint holds `files` (test_workspace_session_bindings' fixture, with more
    paths), forked as the conversation's copy."""
    from . import test_workspace_session_bindings as bindings
    from .test_workspace_session_release import _broker
    fabric, executor, registry, context = bindings.setup(tmp_path)
    for name, data in files.items():
        (fabric.source_root / name).parent.mkdir(parents=True, exist_ok=True)
        (fabric.source_root / name).write_bytes(data)
    authority = bindings.WorkspaceExperimentAuthority(
        tmp_path / "workspaces/state.sqlite3", workspace_root=fabric.source_root,
        artifact_store=bindings.ProductArtifactStore(tmp_path / "product-artifacts"))
    fabric.workspace_experiments = authority
    checkpoint = authority.capture_checkpoint(["pyproject.toml", *files], created_by="user")
    bindings.materialize_checkpoint(authority, checkpoint["snapshot_id"], experiment_id=EXP, created_by="user")
    bindings.seed(fabric, [("chat.user.message", "Inspect the restored project")])
    fabric.resource_broker = _broker(tmp_path)
    invoke(registry, context, bindings.request("fork_experiment", source_capsule_id="rocko", experiment_id=EXP))
    return fabric


def test_a_deleted_text_file_named_like_a_picture_stays_in_the_text_patch_byte_for_byte(tmp_path):
    fabric = _seeded(tmp_path, {"notes.png": b"not a picture, just text\n", "old.png": PNG})
    root = fabric.capsule_workspace_root("branch")
    (root / "notes.png").unlink()  # A text file under a picture's name, deleted.
    (root / "old.png").unlink()  # A real picture, deleted.
    (root / "pyproject.toml").write_text("[project]\nname = 'changed'\n", encoding="utf-8")
    authority = fabric.workspace_experiments
    _, text_only, _ = workspace_materialization._project_changes(authority, EXP, None)
    _, with_pictures, _ = workspace_materialization._project_changes(authority, EXP, None, images=True)
    assert [item["path"] for item in with_pictures if item.get("image")] == ["old.png"]
    assert [item for item in with_pictures if not item.get("image")] == text_only  # notes.png's deletion is text.
    before = "".join(workspace_materialization._file_patch(item["path"], item["old"], item["new"],
                     "100755" if item["executable"] else "100644") for item in text_only).encode("utf-8")
    made = workspace_materialization.project_patch(authority, EXP)
    written = (workspace_materialization._root(authority) / workspace_materialization._token(EXP)
               / workspace_materialization.PATCH_FILE)  # patch_path is the Windows name of this file.
    assert made["patch_path"] and written.read_bytes() == before  # The text patch is exactly as before picfix1.
    assert fab._candidate(fabric, EXP)[0] == before
    assert [(row["path"], row["change"]) for row in made["pictures"]] == [("old.png", "deleted")]


def test_a_picture_that_could_not_be_saved_is_said_plainly_with_where_it_still_is(store, monkeypatch):
    _picture(store, PNG)
    real = workspace_materialization._snapshot_files

    def failing(authority, experiment_id, changes, limit, cancel_check):
        if any(item.get("image") for item in changes):
            return [], [{"path": item["path"], "error": "OSError"} for item in changes]
        return real(authority, experiment_id, changes, limit, cancel_check)
    monkeypatch.setattr(workspace_materialization, "_snapshot_files", failing)
    made = workspace_materialization.project_patch(store.workspace_experiments, EXP)
    assert made["pictures"] == [{"path": "images/hero.png", "change": "added"}]
    assert made["picture_errors"] == [{"path": "images/hero.png", "error": "OSError"}]
    assert "could not be saved; it is still in AR's copy at its path" in made["apply"]
    said = owner_turn_record._patch_part(made)
    assert "images/hero.png could not be saved with a link; it is still in AR's copy at that path" in said
    assert " at sha256:" not in said and "images/hero.png at " not in said


def test_every_picture_is_named_with_its_link(bare):
    for number in range(7):
        _picture(bare, PNG[:-1] + bytes([number]), path=f"images/p{number}.png")
    made = workspace_materialization.project_patch(bare.workspace_experiments, EXP)
    said = owner_turn_record._patch_part(made)
    assert len(made["pictures"]) == 7
    for row in made["pictures"]:
        assert f"{row['path']} at " in said and row["artifact_id"].removeprefix("sha256:") in said
