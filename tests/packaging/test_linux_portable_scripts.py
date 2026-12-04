"""Packaging hygiene tests for the native Linux portable launcher & entrypoint."""
import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_linux_portable_scripts_exist_and_use_lf_line_endings():
    for rel in ("agent-rocko.sh", "packaging/linux/container_entry.sh"):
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
