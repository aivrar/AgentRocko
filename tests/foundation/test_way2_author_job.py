"""Way 2 step 1 (road line 6): a self-build's author as a CLI job with its own tools, the job side only.

A real self-build assembler over a small stand-in of AR's installed source. The copy is made from that installed base
(its tree_sha256 kept beside the copy), the job's whole files become self-build rows against it, and AR refuses in
plain words a moved base, a change outside src/ and an empty result. The routing takes the author step to own tools
only when a caller says it can hand the rows on (none does yet). One real job: AR's runner, the real sandbox, and a
stand-in CLI as a real child that edits the copy."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko.cli_job_runner import JobSettings, read_job_copy_record
from agent_rocko.self_build_workspace import (SELF_BUILD_SCHEMA_VERSION, SelfBuildEffectPolicy,
                                              SelfBuildWorkspaceAssembler)
from .test_job_stop_keeps_work import POSIX
from .test_job_vouched_limit import SANDBOX

BASE = {"pyproject.toml": b"[project]\nname = 'stand-in'\n",
        "src/agent_rocko/words.py": b"WORDS = 'old words'\n",
        "src/agent_rocko/gone.py": b"GONE = 1\n",
        "config/product/a.json": b'{"a": 1}\n'}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def area():
    """Short: a job's proxy socket under its root must fit Linux's 107 bytes."""
    root = Path("/var/tmp/aw2") / uuid.uuid4().hex[:6]
    installed = root / "inst"
    for relative, data in BASE.items():
        (installed / relative).parent.mkdir(parents=True, exist_ok=True)
        (installed / relative).write_bytes(data)
    (installed / "README.md").write_bytes(b"outside the source policy\n")
    policy = SelfBuildEffectPolicy(SELF_BUILD_SCHEMA_VERSION, "policy-way2", ("pyproject.toml", "src", "config"),
                                   ("artifact.write", "candidate.read", "candidate.write"), (), False, 100,
                                   1_000_000, 100_000)
    yield SimpleNamespace(root=root, installed=installed,
                          assembler=SelfBuildWorkspaceAssembler(installed, root / "state", policy=policy))
    shutil.rmtree(root, ignore_errors=True)


def _copy(area):
    record = fab.make_self_build_copy(area.assembler, area.root / "w" / "copy", staging=area.root / "w" / "staging")
    return area.root / "w" / "copy", record


def _names(area, *pairs):
    records = area.root / "w" / "records"
    records.mkdir(parents=True, exist_ok=True)
    (records / "diff.names").write_bytes(b"".join(s.encode() + b"\0" + n.encode() + b"\0" for s, n in pairs))
    return records


# --- the copy -----------------------------------------------------------------------------------------------------

@POSIX
def test_the_copy_is_the_installed_base_with_one_base_commit_and_its_tree_kept_beside_it(area):
    copy, record = _copy(area)
    base = area.assembler.inspect_base()
    assert record == {"tree_sha256": base.tree_sha256, "manifest_sha256": base.manifest_sha256, "file_count": 4}
    assert json.loads(fab.self_build_copy_record(copy).read_text()) == record
    for relative, data in BASE.items():
        assert (copy / relative).read_bytes() == data
    assert not (copy / "README.md").exists(), "only the self-build source, as the assembler sees it"
    assert not (area.root / "w" / "staging").exists(), "the staging folder is gone"
    head = subprocess.run(["git", "-C", str(copy), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert read_job_copy_record(copy)["base"] == head


@POSIX
def test_a_copy_is_never_made_over_an_existing_staging_folder(area):
    (area.root / "w" / "staging").mkdir(parents=True)
    with pytest.raises(ValueError, match="staging folder already exists"):
        _copy(area)
    assert (area.root / "w" / "staging").is_dir(), "not this call's folder: left as it was"


# --- the rows -----------------------------------------------------------------------------------------------------

@POSIX
def test_the_job_s_whole_files_become_add_replace_and_delete_rows_against_the_base(area):
    copy, record = _copy(area)
    (copy / "src/agent_rocko/words.py").write_bytes(b"WORDS = 'new words'\n")
    (copy / "src/agent_rocko/self_build_tests").mkdir()
    (copy / "src/agent_rocko/self_build_tests/test_words.py").write_bytes(b"def test_w():\n    pass\n")
    (copy / "src/agent_rocko/gone.py").unlink()
    (copy / "src/agent_rocko/__pycache__").mkdir()
    (copy / "src/agent_rocko/__pycache__/words.cpython-314.pyc").write_bytes(b"cache")
    records = _names(area, ("M", "src/agent_rocko/words.py"), ("A", "src/agent_rocko/self_build_tests/test_words.py"),
                     ("D", "src/agent_rocko/gone.py"), ("A", "src/agent_rocko/__pycache__/words.cpython-314.pyc"))
    rows = fab.self_build_job_plan(area.assembler, copy, records, record["tree_sha256"])
    assert [row.as_dict() for row in rows] == [
        {"action": "delete", "path": "src/agent_rocko/gone.py", "before_sha256": _sha(BASE["src/agent_rocko/gone.py"]),
         "after_sha256": None, "size_bytes": 0},
        {"action": "add", "path": "src/agent_rocko/self_build_tests/test_words.py", "before_sha256": None,
         "after_sha256": _sha(b"def test_w():\n    pass\n"), "size_bytes": 23},
        {"action": "replace", "path": "src/agent_rocko/words.py",
         "before_sha256": _sha(BASE["src/agent_rocko/words.py"]), "after_sha256": _sha(b"WORDS = 'new words'\n"),
         "size_bytes": 20}]


@POSIX
def test_a_moved_base_is_refused_in_plain_words(area):
    copy, record = _copy(area)
    (copy / "src/agent_rocko/words.py").write_bytes(b"WORDS = 'new words'\n")
    (area.installed / "src/agent_rocko/words.py").write_bytes(b"WORDS = 'installed meanwhile'\n")
    with pytest.raises(fab.SelfBuildJobRefused, match="installed source changed after this job's copy was made"):
        fab.self_build_job_plan(area.assembler, copy, _names(area, ("M", "src/agent_rocko/words.py")),
                                record["tree_sha256"])


@POSIX
def test_a_change_outside_src_named_by_the_job_s_list_is_refused(area):
    copy, record = _copy(area)
    (copy / "src/agent_rocko/words.py").write_bytes(b"WORDS = 'new words'\n")
    (copy / "notes.md").write_bytes(b"a stray file\n")
    records = _names(area, ("M", "src/agent_rocko/words.py"), ("A", "notes.md"))
    with pytest.raises(fab.SelfBuildJobRefused, match="changed notes.md, outside AR's source under src/"):
        fab.self_build_job_plan(area.assembler, copy, records, record["tree_sha256"])


@POSIX
def test_a_change_outside_src_found_in_the_source_is_refused_even_without_a_list(area):
    copy, record = _copy(area)
    (copy / "src/agent_rocko/words.py").write_bytes(b"WORDS = 'new words'\n")
    (copy / "config/product/a.json").write_bytes(b'{"a": 2}\n')
    with pytest.raises(fab.SelfBuildJobRefused, match="changed config/product/a.json, outside"):
        fab.self_build_job_plan(area.assembler, copy, area.root / "w" / "no-records", record["tree_sha256"])


@POSIX
def test_a_job_that_changed_nothing_is_refused(area):
    copy, record = _copy(area)
    with pytest.raises(fab.SelfBuildJobRefused, match="changed no file"):
        fab.self_build_job_plan(area.assembler, copy, _names(area), record["tree_sha256"])


# --- fix round (Codex 1-3) ------------------------------------------------------------------------------------------

@POSIX
def test_an_installed_script_stays_runnable_in_the_copy_and_a_plain_file_does_not(area):
    script = area.installed / "src/agent_rocko/run.sh"
    script.write_bytes(b"#!/bin/sh\necho ran\n")
    script.chmod(0o755)
    copy, _ = _copy(area)
    assert (copy / "src/agent_rocko/run.sh").stat().st_mode & 0o111
    assert not (copy / "src/agent_rocko/words.py").stat().st_mode & 0o111


@POSIX
def test_an_empty_declared_folder_is_in_the_copy_and_the_real_rules_read_it(area):
    from dataclasses import replace
    (area.installed / "engines").mkdir()
    assembler = SelfBuildWorkspaceAssembler(area.installed, area.root / "state2", policy=replace(
        area.assembler.policy, source_paths=("pyproject.toml", "src", "config", "engines")))
    area.assembler = assembler
    copy, record = _copy(area)
    assert (copy / "engines").is_dir()
    (copy / "src/agent_rocko/words.py").write_bytes(b"WORDS = 'new words'\n")
    rows = fab.self_build_job_plan(assembler, copy, _names(area, ("M", "src/agent_rocko/words.py")),
                                   record["tree_sha256"])
    assert [(row.action, row.path) for row in rows] == [("replace", "src/agent_rocko/words.py")]


@POSIX
def test_a_compiled_file_outside_pycache_is_refused_by_name(area):
    copy, record = _copy(area)
    (copy / "src/agent_rocko/words.pyc").write_bytes(b"compiled")
    with pytest.raises(fab.SelfBuildJobRefused, match="left src/agent_rocko/words.pyc: a compiled file is not source"):
        fab.self_build_job_plan(area.assembler, copy, _names(area, ("A", "src/agent_rocko/words.pyc")),
                                record["tree_sha256"])


@POSIX
def test_a_secret_looking_file_is_refused_by_name_even_when_the_job_s_list_misses_it(area):
    copy, record = _copy(area)
    (copy / "src/agent_rocko/words.py").write_bytes(b"WORDS = 'new words'\n")
    (copy / "src/agent_rocko/local.env").write_bytes(b"TOKEN=x\n")
    with pytest.raises(fab.SelfBuildJobRefused, match="left src/agent_rocko/local.env: a self-build never takes"):
        fab.self_build_job_plan(area.assembler, copy, _names(area, ("M", "src/agent_rocko/words.py")),
                                record["tree_sha256"])


# --- the routing ----------------------------------------------------------------------------------------------------

def test_the_author_phase_is_staged_self_build_s():
    from agent_rocko.staged_self_build import AUTHOR_PHASE
    assert fab.SELF_BUILD_AUTHOR_PHASE == AUTHOR_PHASE


def test_the_author_step_goes_own_tools_only_when_its_caller_can_take_the_rows(monkeypatch):
    cli = SimpleNamespace(row={"id": "cli-codex"})
    monkeypatch.setattr(fab, "cli_route_executor", lambda executor: executor)
    monkeypatch.setattr(fab, "_settings", lambda executor: {"cli_worker_tools": "own", "cli_self_build_job": True})
    author = {"routing_phase": fab.SELF_BUILD_AUTHOR_PHASE}
    assert fab.step_tools(cli, role="worker", spec=author) == "ar", "only a caller that seals the candidate"
    assert fab.step_tools(cli, role="worker", spec=author, author_job=True) == "own"
    assert fab.step_tools(cli, role="worker", spec={**author, "test_command": {}}, author_job=True) == "ar"
    edit = {"routing_phase": fab.EDIT_PHASE}
    assert fab.step_tools(cli, role="worker", spec=edit, workspace_task=object()) == "own", "edit steps unchanged"
    assert fab.step_tools(cli, role="worker", spec=edit) == "ar"
    monkeypatch.setattr(fab, "_settings", lambda executor: {})
    assert fab.step_tools(cli, role="worker", spec=author, author_job=True) == "ar", "the user's setting decides"


def test_both_own_tools_callers_ask_for_the_author_job_and_the_setting_decides():
    # way2-2: the orchestrator now seals the job's candidate (run_self_build_author), so both own_tools_step calls
    # pass author_job=True; step_tools still says "ar" unless the person's or Rocko's setting is on.
    import ast
    import inspect
    from agent_rocko import orchestrator_fabric
    tree = ast.parse(inspect.getsource(orchestrator_fabric))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and getattr(node.func, "id", None) == "own_tools_step"]
    assert len(calls) == 2
    assert all(any(keyword.arg == "author_job" and ast.unparse(keyword.value) == "True" for keyword in call.keywords)
               for call in calls)


# --- one real job ---------------------------------------------------------------------------------------------------

AUTHOR_CLI = r'''#!{python} -I
import json, os, sys
prompt = sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="thread.started")
out(type="item.started", item={{"id": "c1", "type": "command_execution", "command": "edit words"}})
open("src/agent_rocko/words.py", "w").write("WORDS = 'new words'\n")
os.makedirs("src/agent_rocko/self_build_tests", exist_ok=True)
open("src/agent_rocko/self_build_tests/test_words.py", "w").write("def test_w():\n    pass\n")
out(type="item.completed", item={{"id": "c1", "type": "command_execution", "command": "edit words",
                                 "aggregated_output": "ok", "exit_code": 0}})
out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "changed: " + prompt.strip()[:40]}})
'''


@POSIX
@SANDBOX
def test_a_real_author_job_in_the_installed_copy_gives_its_rows(area):
    (area.root / "prog" / "bin").mkdir(parents=True)
    fake = area.root / "prog" / "bin" / "fakecli"
    fake.write_text(AUTHOR_CLI.format(python=sys.executable))
    fake.chmod(0o755)
    adapter = SimpleNamespace(provider_name="codex", login_environment_name=None, process_group_recovery_supported=True,
                              reasoning_effort=None, service_tier=None, executable=str(fake), environment={},
                              route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli"))
    # way2-2: the author step runs these parts on the job record path (run_self_build_author); here, the parts.
    from agent_rocko.cli_job_runner import run_cli_job
    copy = area.root / "j" / "copy"
    tree = fab.make_self_build_copy(area.assembler, copy, staging=area.root / "j" / "staging")["tree_sha256"]
    outcome = run_cli_job(adapter, copy=copy, prompt="change the words", job_root=area.root / "j" / "job",
                          settings=JobSettings(), cancellation=None, on_state=lambda state: None)
    fab._diff_readable(outcome)
    rows = fab.self_build_job_plan(area.assembler, copy, Path(outcome.records), tree)
    assert outcome.ok and tree == area.assembler.inspect_base().tree_sha256
    assert [(row.action, row.path) for row in rows] == [
        ("add", "src/agent_rocko/self_build_tests/test_words.py"), ("replace", "src/agent_rocko/words.py")]
    assert (area.installed / "src/agent_rocko/words.py").read_bytes() == BASE["src/agent_rocko/words.py"], \
        "the installed source is only read"
