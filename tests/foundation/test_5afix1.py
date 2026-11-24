"""5afix1: Rocko's master chat on its CLI's own tools never binds AR's installed src where it lies (under /mnt/, which
the job sandbox refuses as a copy): it starts in a read-only snapshot of src in AR's state, made once per process, with
config read-only beside it. The view goes through the REAL JobSandbox check before the turn; a view that cannot be made
runs the turn on AR's own loop with one row. The real turn uses 5a's real runner, sandbox and stand-in Claude."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_rocko import chat_native_turn
from agent_rocko.chat_native_turn import FALLBACK_ROW, SOURCE_VIEW
from agent_rocko.cli_job_sandbox import JobSandbox

from .test_chat_own_tools_5a import _composition, _request, _source_fabric, _turn, claude  # noqa: F401
from .test_job_stop_keeps_work import POSIX, project_area  # noqa: F401
from .test_job_vouched_limit import SANDBOX


def _refused_folder() -> Path:
    """A real, small folder of the kind the sandbox refuses as a copy (under /usr/, as installed src is under /mnt/)."""
    for name in ("/usr/local/src", "/usr/src", "/usr/local/games", "/usr/games"):
        path = Path(name)
        if path.is_dir() and not path.is_symlink() and path.resolve() == path:
            return path
    pytest.skip("no small real folder under /usr/ to stand for the installed src")


def _snapshot(claude):
    return claude.root / "state" / SOURCE_VIEW / chat_native_turn._SOURCE_TOKEN


def _tree(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def test_the_installed_shape_is_what_the_real_check_refuses_and_the_view_is_never_it(claude, tmp_path):
    # Installed, src is under /mnt/ (/opt/app links to /mnt/e/AgentRocko); /usr is a real folder of the same kind.
    with pytest.raises(ValueError, match="project folder"):
        JobSandbox(provider="claude-sdk", copy=Path("/usr"), job_root=tmp_path, read_only_copy=True)
    fabric = _source_fabric(claude)
    folder, extra, _words = chat_native_turn._view(fabric, "rocko")
    assert folder == _snapshot(claude) and extra == (claude.root / "source" / "config",)
    assert folder != claude.root / "source" / "src" and _tree(folder) == _tree(claude.root / "source" / "src")
    JobSandbox(provider="claude-sdk", copy=folder, job_root=tmp_path, read_only_copy=True, extra_read_only=extra)


def test_the_snapshot_is_made_once_per_process_leaves_caches_and_secrets_out_and_replaces_an_older_one(claude):
    fabric = _source_fabric(claude)
    src = claude.root / "source" / "src"
    (src / "__pycache__").mkdir()
    (src / "__pycache__" / "app.cpython-314.pyc").write_bytes(b"cache")
    (src / ".env").write_text("TOKEN=not-for-the-model\n")
    (src / "pkg").mkdir()
    (src / "pkg" / "mod.py").write_text("x = 1\n")
    older = claude.root / "state" / SOURCE_VIEW / "0123456789abcdef"
    older.mkdir(parents=True)
    (older / "stale.py").write_text("old\n")
    first = chat_native_turn._source_snapshot(fabric, src)
    assert _tree(first) == {"app.py": b"print('one')\n", "pkg/mod.py": b"x = 1\n"}, "no cache, no secret"
    assert not older.exists(), "another process's snapshot went"
    (src / "app.py").write_text("print('two')\n")
    assert chat_native_turn._source_snapshot(fabric, src) == first and (first / "app.py").read_text() == "print('one')\n", (
        "kept for the process: never copied per turn")


def test_a_src_past_its_bound_is_no_snapshot_and_leaves_nothing(claude, monkeypatch):
    fabric = _source_fabric(claude)
    monkeypatch.setattr(chat_native_turn, "SOURCE_MAX_BYTES", 4)
    assert chat_native_turn._source_snapshot(fabric, claude.root / "source" / "src") is None
    assert list((claude.root / "state" / SOURCE_VIEW).iterdir()) == [], "no partial copy left"
    assert chat_native_turn._view(fabric, "rocko") == "source_copy_failed"


@pytest.mark.parametrize("why", ["view_refused", "source_copy_failed", "no_view", "secret_scan"])
def test_a_view_that_cannot_be_made_runs_the_turn_on_ar_s_own_loop_with_one_row(claude, monkeypatch, tmp_path, why):
    composition, _calls, _provider = _composition(tmp_path / why, answers=[("Today's answer.", ())])
    fabric = _source_fabric(claude)
    if why == "view_refused":
        # The real check refuses a real folder of the installed kind: nothing here stands in for it.
        refused = _refused_folder()
        monkeypatch.setattr(chat_native_turn, "_source_snapshot", lambda fabric_, src: refused)
    if why == "source_copy_failed":
        monkeypatch.setattr(chat_native_turn, "SOURCE_MAX_BYTES", 4)
    if why == "no_view":
        (claude.root / "source" / "config").rename(claude.root / "source" / "config-gone")
    if why == "secret_scan":
        monkeypatch.setattr(chat_native_turn, "MAX_HIDDEN", 0)
        (claude.root / "source" / "config" / ".env").write_text("TOKEN=x\n")
    assert _turn(claude, monkeypatch, composition, fabric) is None and claude.cli.started == [], "no CLI started"
    rows = fabric.operation_log.kind(FALLBACK_ROW)
    assert [(row["details"]["reason"], row["level"]) for row in rows] == [(why, "WARNING")]
    assert composition.runner.run(_request()).final_result.content.startswith("Today's answer."), (
        "the turn completes on AR's own loop")


@POSIX
@SANDBOX
def test_a_real_master_turn_starts_in_the_snapshot_reads_config_and_cannot_write_either(claude, monkeypatch, tmp_path):
    composition, _calls, _provider = _composition(tmp_path)
    fabric = _source_fabric(claude)
    outcome = _turn(claude, monkeypatch, composition, fabric)
    content = outcome.final_result.content.partition("\n\n")[0]
    if content.startswith("CRASH"):
        pytest.fail(outcome.final_result.content)
    facts = json.loads(content)
    snapshot = _snapshot(claude)
    assert facts["cwd"] == str(snapshot) and facts["read"] == "print('one')" and facts["config_named"] == "{}"
    assert facts["write"] == "refused", "Rocko's own tools cannot write the view"
    assert _tree(snapshot) == {"app.py": b"print('one')\n"} and fabric.operation_log.kind(FALLBACK_ROW) == []


# --- Fix round 1 ------------------------------------------------------------------------------------------------------

def test_a_turn_area_that_cannot_be_made_runs_the_turn_on_ar_s_own_loop_with_one_row(claude, monkeypatch, tmp_path):
    composition, _calls, _provider = _composition(tmp_path, answers=[("Today's answer.", ())])
    fabric = _source_fabric(claude)
    (claude.root / "a-file").write_text("not a folder\n")
    monkeypatch.setattr(chat_native_turn, "turn_area", lambda fabric_, capsule_id: claude.root / "a-file" / "area")
    assert _turn(claude, monkeypatch, composition, fabric) is None and claude.cli.started == []
    assert [row["details"]["reason"] for row in fabric.operation_log.kind(FALLBACK_ROW)] == ["turn_setup_failed"]
    assert composition.runner.run(_request()).final_result.content.startswith("Today's answer.")


@pytest.mark.parametrize("ran", [False, True])
def test_a_job_that_fails_before_its_cli_starts_falls_back_and_one_that_started_fails_as_before(
        claude, monkeypatch, tmp_path, ran):
    from agent_rocko import cli_job_runner
    composition, _calls, _provider = _composition(tmp_path, answers=[("Today's answer.", ())])
    fabric = _source_fabric(claude)

    def run_cli_job(*_args, **_kwargs):
        error = ValueError("the job's copy must be a project folder")
        if ran:
            error.job_ran = True  # As run_cli_job marks an error once the CLI was started.
        raise error
    monkeypatch.setattr(cli_job_runner, "run_cli_job", run_cli_job)
    if ran:
        with pytest.raises(ValueError):
            _turn(claude, monkeypatch, composition, fabric)
        assert fabric.operation_log.kind(FALLBACK_ROW) == []
    else:
        assert _turn(claude, monkeypatch, composition, fabric) is None
        assert [row["details"]["reason"] for row in fabric.operation_log.kind(FALLBACK_ROW)] == ["turn_setup_failed"]
        assert composition.runner.run(_request()).final_result.content.startswith("Today's answer.")


def test_a_link_at_the_snapshot_root_is_no_snapshot_and_nothing_is_removed_through_it(claude, tmp_path):
    fabric = _source_fabric(claude)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("keep\n")
    (claude.root / "state" / SOURCE_VIEW).symlink_to(elsewhere)
    assert chat_native_turn._source_snapshot(fabric, claude.root / "source" / "src") is None
    assert sorted(path.name for path in elsewhere.iterdir()) == ["keep.txt"], "nothing removed or made through it"
    assert chat_native_turn._view(fabric, "rocko") == "source_copy_failed"


def test_a_job_folder_that_cannot_be_made_runs_the_turn_on_ar_s_own_loop_with_one_row(claude, monkeypatch, tmp_path):
    composition, _calls, _provider = _composition(tmp_path, answers=[("Today's answer.", ())])
    fabric = _source_fabric(claude)

    def full_disk(*_args, **_kwargs):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(chat_native_turn, "_look_at_earlier_turns", full_disk)
    assert _turn(claude, monkeypatch, composition, fabric) is None and claude.cli.started == []
    assert [row["details"]["reason"] for row in fabric.operation_log.kind(FALLBACK_ROW)] == ["turn_setup_failed"]
    assert composition.runner.run(_request()).final_result.content.startswith("Today's answer.")
