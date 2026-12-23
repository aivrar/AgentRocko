from __future__ import annotations

import logging
from pathlib import Path

import pytest

from agent_rocko.cli_job_watch import JobStopped, JobWatch


def _make_proc(proc_root: Path, pid: int, exe: Path, argv: list[str], *, nspid: str = "100\t10", cwd: Path | None = None) -> None:
    proc = proc_root / str(pid)
    proc.mkdir(parents=True, exist_ok=True)
    (proc / "exe").symlink_to(exe)
    cmdline = b"\0".join(arg.encode() for arg in argv) + (b"\0" if argv else b"")
    (proc / "cmdline").write_bytes(cmdline)
    (proc / "status").write_text(f"Name:\tproc\nNSpid:\t{nspid}\n", encoding="utf-8")
    if cwd is not None:
        (proc / "cwd").symlink_to(cwd)


def _setup_binaries(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    claude = bundled / "claude"
    claude.write_text("#!/bin/sh\n", encoding="utf-8")

    codex_bin = tmp_path / "codex_bin"
    codex_bin.mkdir()
    codex = codex_bin / "codex"
    codex.write_text("#!/bin/sh\n", encoding="utf-8")

    sys_bin = tmp_path / "usr_bin"
    sys_bin.mkdir()
    bash = sys_bin / "bash"
    bash.write_text("#!/bin/sh\n", encoding="utf-8")

    worker = tmp_path / "claude_sdk_worker.py"
    worker.write_text("# worker\n", encoding="utf-8")
    return claude.resolve(), codex.resolve(), bash.resolve(), worker.resolve()


@pytest.mark.parametrize(
    "argv",
    [
        ["rg", "--no-config", "--files"],
        ["/tmp/tools/rg", "--hidden", "pattern"],
        ["claude", "--ripgrep", "--files"],
    ],
)
def test_claude_multicall_ripgrep_helpers_are_exempt(tmp_path, argv):
    claude, codex, _, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 10, claude, argv)
    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
        provider="claude-sdk",
    )
    assert watch._agent_program(10) is None


@pytest.mark.parametrize(
    "argv",
    [
        ["codex-linux-sandbox", "--sandbox-policy-cwd", "/tmp"],
        ["/usr/local/bin/codex-linux-sandbox", "--", "ls"],
        ["apply_patch", "*** Begin Patch"],
        ["applypatch", "*** Begin Patch"],
        ["codex", "exec-server", "--listen", "stdio://"],
        ["codex", "sandbox", "linux", "--", "ls"],
        ["codex", "--codex-run-as-apply-patch", "*** Begin Patch"],
        ["codex", "--codex-run-as-landlock", "--", "ls"],
    ],
)
def test_codex_multicall_helpers_are_exempt(tmp_path, argv):
    claude, codex, _, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 11, codex, argv)
    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
        provider="codex",
    )
    assert watch._agent_program(11) is None


def test_claude_job_with_ripgrep_multicall_passes_check_agents(tmp_path):
    claude, codex, _, worker = _setup_binaries(tmp_path)
    python = tmp_path / "usr_bin" / "python3"
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 2, python, [str(python), str(worker)], nspid="100\t2", cwd=tmp_path)
    _make_proc(proc_root, 3, claude, ["claude", "-p", "--output-format", "stream-json"], nspid="100\t3")
    _make_proc(proc_root, 4, claude, ["rg", "--no-config", "foo"], nspid="100\t4")
    _make_proc(proc_root, 5, claude, ["claude", "--ripgrep", "--files"], nspid="100\t5")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(worker), "claude_sdk_worker.py"), (str(claude), "claude"), (str(codex), "codex")),
        program_roots=(str(claude.parent),),
        provider="claude-sdk",
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {2: 1, 3: 2, 4: 3, 5: 3}

    watch._check_agents([2, 3, 4, 5])
    assert watch.pending is None
    assert watch.stopped_by is None


def test_codex_job_with_multicall_helpers_passes_check_agents(tmp_path):
    claude, codex, bash, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 2, codex, ["codex", "app-server"], nspid="100\t2")
    _make_proc(proc_root, 3, codex, ["codex", "exec-server"], nspid="100\t3")
    _make_proc(proc_root, 4, codex, ["codex-linux-sandbox", "--", "bash"], nspid="100\t4")
    _make_proc(proc_root, 5, bash, ["bash", "-lc", "pytest"], nspid="100\t5")
    _make_proc(proc_root, 6, codex, ["apply_patch", "*** Begin Patch"], nspid="100\t6")
    _make_proc(proc_root, 7, codex, ["codex", "--codex-run-as-apply-patch"], nspid="100\t7")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
        program_roots=(str(codex.parent),),
        provider="codex",
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {2: 1, 3: 2, 4: 3, 5: 4, 6: 2, 7: 2}

    watch._check_agents([2, 3, 4, 5, 6, 7])
    assert watch.pending is None
    assert watch.stopped_by is None


@pytest.mark.parametrize(
    ("binary_kind", "argv", "expected"),
    [
        ("claude", ["claude", "-p", "hello"], "claude"),
        ("claude", ["claude"], "claude"),
        ("claude", [], "claude"),
        ("claude", ["claude", "-p", "--ripgrep"], "claude"),
        ("codex", ["codex", "exec", "fix bug"], "codex"),
        ("codex", ["codex", "app-server"], "codex"),
        ("codex", ["codex"], "codex"),
        ("codex", ["codex", "--model", "gpt-5", "exec-server"], "codex"),
        ("codex", ["codex", "exec", "--", "--codex-run-as-apply-patch"], "codex"),
        ("codex", ["rg", "exec", "rogue"], "codex"),
    ],
)
def test_genuine_agent_invocations_still_detected(tmp_path, binary_kind, argv, expected):
    claude, codex, _, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    exe = claude if binary_kind == "claude" else codex
    _make_proc(proc_root, 20, exe, argv)
    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
    )
    assert watch._agent_program(20) == expected


def test_second_claude_cli_fails_closed_with_second_agent(tmp_path, caplog):
    claude, codex, bash, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 2, claude, ["claude", "-p", "main"], nspid="100\t2")
    _make_proc(proc_root, 3, bash, ["bash", "-lc", "claude -p rogue"], nspid="100\t3")
    _make_proc(proc_root, 4, claude, ["claude", "-p", "rogue"], nspid="100\t4")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
        program_roots=(str(claude.parent),),
        provider="claude-sdk",
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {2: 1, 3: 2, 4: 3}

    with caplog.at_level(logging.WARNING, logger="agent_rocko.cli_job_watch"):
        watch._check_agents([2, 3, 4])

    assert watch.pending is not None
    with pytest.raises(JobStopped) as exc:
        watch.named_stop()
    assert exc.value.watch_reason == "second_agent"
    assert str(exc.value) == "A second agent process started in the job"
    assert watch.stopped_by == "second_agent"
    assert any("program=claude" in rec.message and "arg0=claude" in rec.message and "arg1=-p" in rec.message
               for rec in caplog.records)


def test_second_codex_cli_inside_sandbox_fails_closed(tmp_path):
    claude, codex, bash, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 2, codex, ["codex", "app-server"], nspid="100\t2")
    _make_proc(proc_root, 3, codex, ["codex-linux-sandbox", "--", "bash"], nspid="100\t3")
    _make_proc(proc_root, 4, bash, ["bash", "-lc", "codex exec rogue"], nspid="100\t4")
    _make_proc(proc_root, 5, codex, ["codex", "exec", "rogue"], nspid="100\t5")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
        program_roots=(str(codex.parent),),
        provider="codex",
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {2: 1, 3: 2, 4: 3, 5: 4}

    watch._check_agents([2, 3, 4, 5])
    with pytest.raises(JobStopped) as exc:
        watch.named_stop()
    assert exc.value.watch_reason == "second_agent"
    assert watch.stopped_by == "second_agent"


def test_cross_provider_cli_fails_closed(tmp_path):
    claude, codex, _, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 2, claude, ["claude", "-p", "main"], nspid="100\t2")
    _make_proc(proc_root, 3, codex, ["codex", "exec", "cross"], nspid="100\t3")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
        program_roots=(str(claude.parent),),
        provider="claude-sdk",
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {2: 1, 3: 2}

    watch._check_agents([2, 3])
    with pytest.raises(JobStopped) as exc:
        watch.named_stop()
    assert exc.value.watch_reason == "second_agent"


@pytest.mark.parametrize("parent_kind", ["bash", "codex_sandbox"])
def test_unknown_parent_chain_fails_closed(tmp_path, parent_kind):
    claude, codex, bash, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    if parent_kind == "bash":
        _make_proc(proc_root, 10, bash, ["bash", "-lc", "claude"], nspid="100\t10")
    else:
        _make_proc(proc_root, 10, codex, ["codex-linux-sandbox", "--", "claude"], nspid="100\t10")
    _make_proc(proc_root, 20, claude, ["claude", "-p", "rogue"], nspid="100\t20")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {10: 1, 20: 10}

    watch._check_agents([10, 20])
    with pytest.raises(JobStopped) as exc:
        watch.named_stop()
    assert exc.value.watch_reason == "second_agent"


@pytest.mark.parametrize(
    ("argv", "expected_arg0", "expected_arg1", "redacted_text"),
    [
        (["claude", "TOP_SECRET_PROMPT"], "claude", "<positional>", "TOP_SECRET_PROMPT"),
        (["claude", "--api-key=sk-super-secret"], "claude", "--api-key", "sk-super-secret"),
        (["a" * 80 + " bad\nname", "exec"], "a" * 64, "exec", "bad\nname"),
    ],
)
def test_second_agent_warning_log_sanitizes_cmdline(tmp_path, caplog, argv, expected_arg0, expected_arg1, redacted_text):
    claude, codex, bash, _ = _setup_binaries(tmp_path)
    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 2, claude, ["claude", "-p", "main"], nspid="100\t2")
    _make_proc(proc_root, 3, bash, ["bash", "-lc", "rogue"], nspid="100\t3")
    _make_proc(proc_root, 4, claude, argv, nspid="100\t4")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(claude), "claude"), (str(codex), "codex")),
        program_roots=(str(claude.parent),),
        provider="claude-sdk",
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {2: 1, 3: 2, 4: 3}

    with caplog.at_level(logging.WARNING, logger="agent_rocko.cli_job_watch"):
        watch._check_agents([2, 3, 4])

    with pytest.raises(JobStopped) as exc:
        watch.named_stop()
    assert exc.value.watch_reason == "second_agent"
    assert str(exc.value) == "A second agent process started in the job"
    messages = [rec.message for rec in caplog.records]
    assert any(f"arg0={expected_arg0}" in msg and f"arg1={expected_arg1}" in msg for msg in messages)
    assert all(redacted_text not in msg for msg in messages)


def test_antigravity_direct_bare_helper_child_passes_check_agents(tmp_path):
    agy_dir = tmp_path / "agy_bin"
    agy_dir.mkdir()
    agy = agy_dir / "agy"
    agy.write_text("#!/bin/sh\n", encoding="utf-8")
    agy = agy.resolve()

    proc_root = tmp_path / "proc"
    _make_proc(proc_root, 2, agy, ["agy", "--output-format", "stream-json", "-p", "build"], nspid="100\t2")
    _make_proc(proc_root, 3, agy, ["agy"], nspid="100\t3")

    watch = JobWatch(
        proc_root=str(proc_root),
        agent_programs=((str(agy), "antigravity"),),
        program_roots=(str(agy.parent),),
        provider="antigravity",
    )
    watch.root_pid = 1
    watch._ns_level = 1
    watch._parents = {2: 1, 3: 2}

    watch._check_agents([2, 3])
    assert watch.pending is None
    assert watch.stopped_by is None


def test_antigravity_child_with_prompt_or_bash_parent_still_fails_closed(tmp_path):
    agy_dir = tmp_path / "agy_bin"
    agy_dir.mkdir()
    agy = (agy_dir / "agy")
    agy.write_text("#!/bin/sh\n", encoding="utf-8")
    agy = agy.resolve()
    bash = tmp_path / "bash"
    bash.write_text("#!/bin/sh\n", encoding="utf-8")
    bash = bash.resolve()

    # 1) Direct child with extra args (second prompt invocation) must still fail closed.
    proc1 = tmp_path / "proc1"
    _make_proc(proc1, 2, agy, ["agy", "-p", "main"], nspid="100\t2")
    _make_proc(proc1, 3, agy, ["agy", "-p", "rogue"], nspid="100\t3")
    w1 = JobWatch(proc_root=str(proc1), agent_programs=((str(agy), "antigravity"),), program_roots=(str(agy.parent),), provider="antigravity")
    w1.root_pid = 1
    w1._ns_level = 1
    w1._parents = {2: 1, 3: 2}
    w1._check_agents([2, 3])
    with pytest.raises(JobStopped) as exc1:
        w1.named_stop()
    assert exc1.value.watch_reason == "second_agent"
    assert w1.stopped_by == "second_agent"

    # 2) Bare `agy` spawned via bash (untrusted parent) must still fail closed.
    proc2 = tmp_path / "proc2"
    _make_proc(proc2, 2, agy, ["agy", "-p", "main"], nspid="100\t2")
    _make_proc(proc2, 3, bash, ["bash", "-lc", "agy"], nspid="100\t3")
    _make_proc(proc2, 4, agy, ["agy"], nspid="100\t4")
    w2 = JobWatch(proc_root=str(proc2), agent_programs=((str(agy), "antigravity"),), program_roots=(str(agy.parent),), provider="antigravity")
    w2.root_pid = 1
    w2._ns_level = 1
    w2._parents = {2: 1, 3: 2, 4: 3}
    w2._check_agents([2, 3, 4])
    with pytest.raises(JobStopped) as exc2:
        w2.named_stop()
    assert exc2.value.watch_reason == "second_agent"
    assert w2.stopped_by == "second_agent"
