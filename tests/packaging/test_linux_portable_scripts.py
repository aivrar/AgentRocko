"""Packaging hygiene tests for the native Linux portable launcher & entrypoint."""
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_linux_portable_scripts_exist_and_use_lf_line_endings():
    for rel in ("agent-rocko.sh", "packaging/linux/container_entry.sh", "packaging/linux/stop.sh"):
        path = ROOT / rel
        assert path.is_file(), f"missing {rel}"
        raw = path.read_bytes()
        assert raw.startswith(b"#!/usr/bin/env bash\n"), f"{rel} must start with LF bash shebang"
        assert b"\r" not in raw, f"{rel} must use LF-only line endings (no CR bytes)"


def test_build_portable_and_inventory_stage_linux_launcher():
    builder = (ROOT / "packaging/build-portable.ps1").read_text(encoding="utf-8")
    inventory = (ROOT / "packaging/portable_inventory.py").read_text(encoding="utf-8")
    assert "agent-rocko.sh" in builder
    assert "'agent-rocko.sh'" in inventory


def test_podman_run_keeps_options_before_the_rootfs_and_entry_command():
    launcher = (ROOT / "agent-rocko.sh").read_text(encoding="utf-8")
    run = re.search(r'podman run -d \\\n(?P<argv>.*?) 8>&-\)', launcher, re.S)
    assert run is not None
    argv = shlex.split(run["argv"].replace("\\\n", ""))
    boundary = argv.index("$ar_rootfs_dir")
    assert argv[boundary:] == ["$ar_rootfs_dir", "/bin/bash", "/opt/app/packaging/linux/container_entry.sh"]
    options = iter(argv[:boundary])
    for option in options:
        if option in ("${shm_args[@]}", "${ar_gpu_arguments[@]}"):
            continue
        assert option.startswith("-"), f"unexpected positional argument before rootfs: {option}"
        if option in {"--name", "--security-opt", "--network", "--cgroupns", "--stop-signal", "--tmpfs", "-v", "-e"}:
            assert not next(options).startswith("-"), f"missing value for {option}"
    assert "--rootfs" in argv[:boundary]
    assert "--userns=host" in argv[:boundary]
    assert "--user=0:0" in argv[:boundary]


@pytest.mark.skipif(os.name != "posix", reason="Linux launcher with a stubbed Podman")
@pytest.mark.parametrize("failure", ["exists", "stop", "still-running"])
def test_purge_keeps_runtime_and_state_when_podman_cannot_confirm_exit(tmp_path, failure):
    for name in ("linux-state", "linux-runtime"):
        (tmp_path / name).mkdir()
    podman = tmp_path / "podman"
    podman.write_text('''#!/usr/bin/env bash
set -eu
[[ ! -e /proc/$$/fd/8 ]] || exit 90
case "$1 $2" in
  "container exists") [[ "$FAILURE" != exists ]] || exit 125 ;;
  "container inspect")
    case "$4" in
      '{{.Id}}') printf '%064d\\n' 1 ;;
      '{{.State.Running}}') printf 'true\\n' ;;
      *) exit 91 ;;
    esac ;;
  "stop --time") [[ "$3" == 20 && "$4" == "$(printf '%064d' 1)" && "$FAILURE" != stop ]] ;;
  *) exit 92 ;;
esac
''', encoding="utf-8", newline="\n")
    podman.chmod(0o755)
    result = subprocess.run(
        ["bash", str(ROOT / "agent-rocko.sh"), "remove", "--purge-state", "--runtime-dir", str(tmp_path)],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "FAILURE": failure},
        text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 2
    assert {"exists": "could not verify", "stop": "could not stop", "still-running": "is still running"}[failure] in result.stderr
    assert (tmp_path / "linux-state").is_dir()
    assert (tmp_path / "linux-runtime").is_dir()


def _function(text, name):
    found = re.search(rf"^{name}\(\) \{{.*?^\}}", text, re.S | re.M)
    assert found is not None, f"missing {name}"
    return found[0]


def test_stop_verifies_lock_and_supervisor_identity_before_every_signal():
    stop = (ROOT / "packaging/linux/stop.sh").read_text(encoding="utf-8")
    assert "flock -n 9" in _function(stop, "supervisor_lock_held")
    matches = _function(stop, "supervisor_matches")
    assert '"/proc/$1/cmdline"' in matches and "serve" in matches
    assert 'supervisor_script="$AR_INSTALLED_SOURCE/packaging/linux/run_service.py"' in stop
    guarded = re.findall(r'^if \[\[ -n "\$pid" \]\] && supervisor_alive "\$pid"; then\n\s+kill -(TERM|KILL) ', stop, re.M)
    assert guarded == ["TERM", "KILL"]
    assert len(re.findall(r"kill -(?:TERM|KILL)", stop)) == 2
    # The stale-PID decision happens before any signal or runtime shutdown.
    assert stop.index("supervisor_lock_held; then") < stop.index("kill -TERM") < stop.index("kill -KILL")


def test_replaced_builds_are_pruned_only_after_the_new_build_answers():
    launcher = (ROOT / "agent-rocko.sh").read_text(encoding="utf-8")
    prepare = _function(launcher, "ar_prepare_rootfs")
    assert "Removing the replaced Linux image" not in prepare
    assert "ar_replaces_build=1" in prepare
    start = _function(launcher, "ar_start")
    assert start.index("ar_snapshot_state_before_switch") < start.index("podman run -d")
    assert start.index('ar_wait_ready "$cid" "$ar_port"') < start.index("ar_prune_replaced_builds")
    snapshot = _function(launcher, "ar_snapshot_state_before_switch")
    assert "ar_podman unshare tar --numeric-owner -czf \"$temporary\"" in snapshot
    assert snapshot.index("tar --numeric-owner") < snapshot.index('mv -f -- "$temporary" "$target"')
    assert "ar_snapshot_keep" in snapshot and "ar_snapshot_keep=3" in launcher
    assert 'ar_snapshot_root="$ar_state_dir/.pre-switch-snapshots"' in launcher


def _stop_fixture(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "distro-instance-id").write_text("test-instance\n", encoding="utf-8")
    (run / "supervisor.lock").write_bytes(b"")
    bystander = subprocess.Popen(["sleep", "30"])
    (run / "supervisor.pid").write_text(f"{bystander.pid}\n", encoding="utf-8")
    env = {**os.environ, "AR_RUN_ROOT": str(run), "AR_INSTALLED_SOURCE": str(tmp_path / "source"),
           "AR_PYTHON": str(tmp_path / "missing-python")}
    return run, bystander, env


@pytest.mark.skipif(os.name != "posix" or not shutil.which("flock"), reason="Linux stop with flock and /proc")
def test_stop_never_signals_a_recorded_pid_when_no_supervisor_holds_the_lock(tmp_path):
    run, bystander, env = _stop_fixture(tmp_path)
    try:
        result = subprocess.run(["bash", str(ROOT / "packaging/linux/stop.sh")], env=env,
                                text=True, capture_output=True, timeout=30)
        assert "stale PID record" in result.stdout, result.stderr
        assert bystander.poll() is None
        assert not (run / "supervisor.pid").exists()
    finally:
        bystander.kill()
        bystander.wait()


@pytest.mark.skipif(os.name != "posix" or not shutil.which("flock"), reason="Linux stop with flock and /proc")
def test_stop_refuses_a_reused_pid_while_the_supervisor_lock_is_held(tmp_path):
    run, bystander, env = _stop_fixture(tmp_path)
    holder = subprocess.Popen(["flock", str(run / "supervisor.lock"), "sleep", "30"])
    try:
        for _ in range(100):
            probe = subprocess.run(["flock", "-n", str(run / "supervisor.lock"), "true"], check=False)
            if probe.returncode != 0:
                break
            time.sleep(0.05)
        result = subprocess.run(["bash", str(ROOT / "packaging/linux/stop.sh")], env=env,
                                text=True, capture_output=True, timeout=30)
        assert result.returncode == 2
        assert "refusing to signal" in result.stderr
        assert bystander.poll() is None
        assert (run / "supervisor.pid").exists()
    finally:
        for process in (holder, bystander):
            process.kill()
            process.wait()


def _posix_bash():
    # On Windows, never fall back to a PATH "bash" that could enter a WSL distro.
    if os.name == "posix":
        return shutil.which("bash")
    git_bash = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
    return str(git_bash) if git_bash.is_file() else None


def _assignments(text, *names):
    lines = []
    for name in names:
        found = re.search(rf"^{name}=.*$", text, re.M)
        assert found is not None, f"missing {name}"
        lines.append(found[0])
    return "\n".join(lines)


def _run_bash(body, env):
    bash = _posix_bash()
    if bash is None:
        pytest.skip("No POSIX bash available")
    harness = 'set -Eeuo pipefail\nAR_RUN_ROOT="$(cd "$T_RUN" && pwd)"\nT_DIR="$(cd "$T_DIR_NATIVE" && pwd)"\n' + body
    return subprocess.run([bash, "-c", harness], env={**os.environ, **env},
                          text=True, capture_output=True, timeout=30)


def _source_update_root_case(tmp_path):
    run, folder = tmp_path / "run", tmp_path / "application-source"
    run.mkdir()
    folder.mkdir()
    return run, folder, {"T_RUN": str(run), "T_DIR_NATIVE": str(folder)}


def _start_persist_script():
    start = (ROOT / "packaging/linux/start.sh").read_text(encoding="utf-8")
    return (_assignments(start, "source_update_root_file", "source_update_root_temporary") + "\n"
            + _function(start, "persist_source_update_root") + "\n"
            + _function(start, "cleanup_start_failure") + "\n")


@pytest.mark.parametrize("given", ["folder", "empty", "missing", "relative"])
def test_start_keeps_only_a_valid_source_update_root_for_stop(tmp_path, given):
    run, _folder, env = _source_update_root_case(tmp_path)
    (run / "source-update-root").write_text("/stale/root\n", encoding="utf-8", newline="\n")
    value = {"folder": '"$T_DIR"', "empty": '""', "missing": '"$T_DIR/missing"', "relative": '"relative/root"'}[given]
    result = _run_bash(_start_persist_script()
                       + f"AGENT_ROCKO_SOURCE_UPDATE_ROOT={value}\npersist_source_update_root\nprintf '%s' \"$T_DIR\"\n", env)
    assert result.returncode == 0, result.stderr
    saved = run / "source-update-root"
    assert [p.name for p in run.iterdir() if p.name.startswith(".")] == []
    if given == "folder":
        assert saved.read_bytes() == result.stdout.encode() + b"\n"
        if os.name == "posix":
            assert saved.stat().st_mode & 0o777 == 0o600
    else:
        assert not saved.exists()
        assert ("Ignoring an invalid" in result.stderr) == (given != "empty")


def test_failed_start_removes_the_kept_source_update_root(tmp_path):
    run, _folder, env = _source_update_root_case(tmp_path)
    result = _run_bash(_start_persist_script() + (
        'instance_temporary="$AR_RUN_ROOT/.i" pid_temporary="$AR_RUN_ROOT/.p"\n'
        'instance_file="$AR_RUN_ROOT/distro-instance-id" pid_file="$AR_RUN_ROOT/supervisor.pid"\n'
        'AR_WORKLOAD_CGROUP="$AR_RUN_ROOT/no-cgroup" AR_CGROUP_V2_ROOT="$AR_RUN_ROOT/no-root"\n'
        'AR_DISTRO_INSTANCE_ID=test-instance\ntrap cleanup_start_failure EXIT\n'
        'AGENT_ROCKO_SOURCE_UPDATE_ROOT="$T_DIR" persist_source_update_root\n'
        'test -s "$source_update_root_file"\n: > "$source_update_root_temporary"\nfalse\n'), env)
    assert result.returncode == 1, result.stderr
    assert list(run.iterdir()) == []


def _stop_load_script(after):
    stop = (ROOT / "packaging/linux/stop.sh").read_text(encoding="utf-8")
    return (_assignments(stop, "source_update_root_file") + "\n" + _function(stop, "load_source_update_root")
            + "\n" + after + "\nload_source_update_root\n"
            + "\"$BASH\" -c 'printf \"%s\" \"${AGENT_ROCKO_SOURCE_UPDATE_ROOT-UNSET}\"'\n")


@pytest.mark.parametrize("case", ["saved", "explicit", "relative", "missing", "absent"])
def test_stop_exports_the_source_update_root_start_kept(tmp_path, case):
    run, _folder, env = _source_update_root_case(tmp_path)
    after = {
        "saved": 'printf "%s\n" "$T_DIR" > "$source_update_root_file"; expected="$T_DIR"',
        "explicit": 'printf "%s\n" "$T_DIR" > "$source_update_root_file"; '
                    'export AGENT_ROCKO_SOURCE_UPDATE_ROOT=/explicit/root; expected=/explicit/root',
        "relative": 'printf "relative/root\n" > "$source_update_root_file"; expected=UNSET',
        "missing": 'printf "%s\n" "$T_DIR/missing" > "$source_update_root_file"; expected=UNSET',
        "absent": 'expected=UNSET',
    }[case]
    result = _run_bash(_stop_load_script(after) + 'printf "|%s" "$expected"\n', env)
    assert result.returncode == 0, result.stderr
    seen, expected = result.stdout.split("|")
    assert seen == expected


@pytest.mark.skipif(os.name != "posix", reason="Symbolic links need POSIX semantics")
@pytest.mark.parametrize("linked", ["file", "folder"])
def test_stop_ignores_a_linked_source_update_root(tmp_path, linked):
    run, folder, env = _source_update_root_case(tmp_path)
    if linked == "file":
        real = tmp_path / "elsewhere"
        real.write_text(f"{folder}\n", encoding="utf-8")
        (run / "source-update-root").symlink_to(real)
    else:
        (tmp_path / "link").symlink_to(folder)
        (run / "source-update-root").write_text(f"{tmp_path / 'link'}\n", encoding="utf-8")
    result = _run_bash(_stop_load_script(""), env)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "UNSET"


def test_stop_loads_the_root_before_shutdown_and_removes_it_only_after_a_clean_stop():
    stop = (ROOT / "packaging/linux/stop.sh").read_text(encoding="utf-8")
    shutdown = _function(stop, "shutdown_runtime")
    assert shutdown.index("load_source_update_root") < shutdown.index("agent_rocko.cli distro shutdown")
    clean = stop[stop.index('if [[ "$shutdown_status" -eq 0'):]
    assert 'rm -f -- "$pid_file" "$instance_file" "$source_update_root_file"' in clean.split("exit 0")[0]
    start = (ROOT / "packaging/linux/start.sh").read_text(encoding="utf-8")
    assert start.index("persist_source_update_root\n") < start.index("initialize_state.py")
    for rel in ("packaging/linux/start.sh", "packaging/linux/stop.sh"):
        assert b"\r" not in (ROOT / rel).read_bytes()
