"""Baby step 8, step 5: the operator script that prepares the guardian's replacement plan for a finished build.
Stand-ins for the guardian status, the process check, the free space, the distro measurement and the guardian's apply,
as the qualifier does; every installation here is a temporary folder; no real guardian-state is touched."""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "prepare_runtime_replacement", ROOT / "packaging/windows/prepare_runtime_replacement.py")
script = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = script  # dataclasses look the module up
SPEC.loader.exec_module(script)

ENVELOPE = ("AgentRocko.exe", "AgentRockoRuntime.exe", "app.json", "artifact-manifest.json",
            "linux/rootfs.setup_hash", "linux/rootfs.tar.gz", "webview.dll")
GB = 1000 ** 3
DAY_NS = 24 * 3600 * 1_000_000_000
ACTIVE = "build-" + "a" * 64
PYPROJECT = ('[project]\nname = "agent-rocko"\ndependencies = ["jsonschema==4.26.0"]\n\n'
             '[tool.setuptools.package-data]\nagent_rocko = ["ui/*"]\n')


def _installation(tmp_path: Path, *, rootfs: bytes = b"new small base image", manifest_sha: str | None = None):
    install = tmp_path / "AgentRocko"
    state = install / "guardian-state"
    (state / "wsl-generations" / "generation-1").mkdir(parents=True)
    (state / "wsl-generations" / "generation-1" / "ext4.vhdx").write_bytes(b"x" * 4096)
    (state / "active.guard").write_text(
        "AGENT_ROCKO_GUARDIAN_ACTIVE\t1\n"
        f"build_id\t{ACTIVE}\nactivated_at_ns\t1\nhealth_host\t127.0.0.1\nhealth_port\t10190\n"
        "health_timeout_ms\t300000\nmax_restart_attempts\t3\n", encoding="utf-8")
    for relative in ENVELOPE:  # The running envelope: what the guardian backs up at apply.
        (install / relative).parent.mkdir(parents=True, exist_ok=True)
        (install / relative).write_bytes(b"old " * 100)
    (install / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    build = install / "build" / "portable" / "AgentRocko-0.1.0-20261117-000000"
    for relative in ENVELOPE:
        (build / relative).parent.mkdir(parents=True, exist_ok=True)
        (build / relative).write_bytes(b"envelope " + relative.encode())
    (build / "linux/rootfs.tar.gz").write_bytes(rootfs)
    (build / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    digest = hashlib.sha256(rootfs).hexdigest()
    # Get-FileHash writes the rootfs hash in upper case (build-portable.ps1:503, 539).
    (build / "artifact-manifest.json").write_text(
        json.dumps({"rootfs_sha256": (manifest_sha or digest).upper()}), encoding="utf-8")
    return install, build, f"build-{digest}"


def _tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _status(**overrides):
    value = {"active_build_id": ACTIVE, "pending_replacement": False, "recovery_required": False, "safe_mode": False}
    value.update(overrides)
    return lambda executable: value


def _prepare(install, build, **overrides):
    arguments = dict(sizes=script.Sizes(data_bytes=20 * GB, used_bytes=88 * GB), require_stopped=lambda root: None,
                     guardian_status=_status(), free_bytes=lambda path: 732 * GB, now_ns=lambda: 1_000)
    arguments.update(overrides)
    return script.prepare(install, build, **arguments)


def test_prepare_writes_only_the_plan_and_says_what_the_swap_does(tmp_path):
    install, build, candidate = _installation(tmp_path)
    before = _tree(install / "guardian-state")
    plan = _prepare(install, build)
    after = _tree(install / "guardian-state")
    added = sorted(set(after) - set(before))
    # Only the authority's three request files; nothing existing changed.
    assert [name.rsplit("/", 1)[1] for name in added] == ["recovery-handoff.json", "replacement.guard", "request.json"]
    assert all(name.startswith("requests/") for name in added)
    assert {name: after[name] for name in before} == before
    guard = plan.plan_path.read_text(encoding="utf-8")
    assert f"candidate_build_id\t{candidate}" in guard and f"expected_active_build_id\t{ACTIVE}" in guard
    assert "health_port\t10190" in guard
    text = plan.text()
    assert plan.transaction_id == f"runtime-replacement-{candidate.removeprefix('build-')[:16]}" and not plan.saved
    for words in ("prepared, not applied", "about 20.0 GB", "about 88.0 GB", "Deletes the current app disk file",
                  f"--guardian-rollback {plan.transaction_id}", "free: 732.0 GB",
                  "The runtimes and models disks are not touched"):
        assert words in text
    assert plan.old_disk_bytes == 4096


def test_s2_space_counts_each_write_the_guardian_makes(tmp_path):
    install, build, _ = _installation(tmp_path)
    space = _prepare(install, build).space
    old = sum((install / relative).stat().st_size for relative in script.INSTALLED_PRODUCT_ENVELOPE_PATHS)
    new = sum((build / relative).stat().st_size for relative in script.INSTALLED_PRODUCT_ENVELOPE_PATHS)
    rootfs = (build / "linux/rootfs.tar.gz").stat().st_size  # Not gzip: a plain tar's size bounds its members.
    assert (space.old_envelope, space.new_envelope, space.archive, space.recovery, space.image, space.restored) == (
        old, new, 20 * GB, 88 * GB, rootfs, 20 * GB)
    assert space.needed == int((old + new + 20 * GB + 88 * GB + rootfs + 20 * GB) * 1.10)


def test_s2_a_gzip_image_counts_its_unpacked_members(tmp_path):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as archive:
        for name, size in (("usr/a", 300_000), ("usr/b", 5)):
            info = tarfile.TarInfo(name)
            info.size = size
            archive.addfile(info, io.BytesIO(b"\0" * size))
    path = tmp_path / "rootfs.tar.gz"
    path.write_bytes(gzip.compress(raw.getvalue()))
    assert path.stat().st_size < 10_000
    assert script.unpacked_bytes(path) == 300_000 + 5 + 2 * 512


@pytest.mark.parametrize("data, used", [(0, 5), (5, -1), (5, None), (None, 5)])
def test_s2_given_sizes_must_be_both_and_above_zero(data, used):
    with pytest.raises(script.Refused):
        script.checked_sizes(data, used)
    assert script.checked_sizes(None, None) is None and script.checked_sizes(1, 2) == script.Sizes(1, 2)


def _ran(df=(0, "     Used\n88000000000\n", ""), du=(0, "1\t/var/lib/agent-rocko\n2\t/var/cache/agent-rocko\n"
                                                         "3\t/var/log/agent-rocko\n", "")):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        code, out, err = df if "df" in command else du
        return subprocess.CompletedProcess(command, code, out, err)
    return run, calls


def test_s3_the_measurement_judges_each_command_by_its_own_exit_and_shows_its_words():
    run, calls = _ran()
    assert script.measure("linbox-Agent_Rocko", run=run) == script.Sizes(data_bytes=6, used_bytes=88_000_000_000)
    assert [command[6] for command in calls] == ["df", "du"]  # Separate commands, no shell pipe.
    for broken, words in ((dict(df=(1, "", "df: /: Input/output error")), "Input/output error"),
                          (dict(du=(1, "1\t/var/lib/agent-rocko\n", "du: cannot read directory 'x'")),
                           "cannot read directory")):
        run, _ = _ran(**broken)
        with pytest.raises(script.Refused) as refused:
            script.measure("linbox-Agent_Rocko", run=run)
        assert words in str(refused.value)


def test_s4_a_second_run_finds_the_saved_plan_checks_it_again_and_refuses_a_stale_or_other_one(tmp_path):
    install, build, candidate = _installation(tmp_path)
    first = _prepare(install, build)
    saved = _tree(install / "guardian-state")
    again = _prepare(install, build, now_ns=lambda: 1_000 + DAY_NS - 10)  # Later, within the day.
    assert again.saved and again.plan_path == first.plan_path and "saved earlier; checked again" in again.text()
    assert _tree(install / "guardian-state") == saved  # Nothing written the second time.
    with pytest.raises(script.Refused, match="approval ran out"):
        _prepare(install, build, now_ns=lambda: 1_000 + DAY_NS + 1)
    with pytest.raises(script.Refused, match="Not enough space"):  # Every check is repeated, the space too.
        _prepare(install, build, free_bytes=lambda path: 1 * GB)
    other = "build-" + "c" * 64
    guard = install / "guardian-state" / "active.guard"
    guard.write_text(guard.read_text().replace(ACTIVE, other))
    with pytest.raises(script.Refused, match="other builds"):
        _prepare(install, build, guardian_status=_status(active_build_id=other))
    assert {name: data for name, data in _tree(install / "guardian-state").items() if name != "active.guard"} == {
        name: data for name, data in saved.items() if name != "active.guard"}


def test_s5_apply_repeats_the_stopped_and_space_checks_immediately_before_the_guardian(tmp_path):
    install, build, _ = _installation(tmp_path)
    plan = _prepare(install, build)
    runs = []

    def run(command):
        runs.append(command)
        return 0

    def running(root):
        raise ValueError("Stop the application: a guardian or runtime process is still running")
    with pytest.raises(ValueError, match="Stop the application"):
        script.apply(install, plan, require_stopped=running, free_bytes=lambda path: 732 * GB, run=run)
    with pytest.raises(script.Refused, match="Not enough space any more"):
        script.apply(install, plan, require_stopped=lambda root: None, free_bytes=lambda path: 1 * GB, run=run)
    assert runs == []
    assert script.apply(install, plan, require_stopped=lambda root: None, free_bytes=lambda path: 732 * GB,
                        run=run) == 0
    assert runs == [[str(install / "AgentRocko.exe"), "--guardian-apply", str(plan.plan_path)]]


def test_s6_the_checkout_pyproject_must_be_the_builds_except_package_data(tmp_path):
    install, build, _ = _installation(tmp_path)
    (install / "pyproject.toml").write_text(PYPROJECT.replace('["jsonschema==4.26.0"]', '[]'), encoding="utf-8")
    with pytest.raises(script.Refused) as refused:
        _prepare(install, build)
    assert str(refused.value) == "Place the build's pyproject.toml first, then run this again."
    assert not (install / "guardian-state" / "requests").exists()
    (install / "pyproject.toml").write_text(PYPROJECT.replace('["ui/*"]', '["ui/*", "python_set/*.json"]'),
                                            encoding="utf-8")
    assert _prepare(install, build).plan_path.is_file()  # package-data alone is not a build input (as at start).


def test_s6_the_pyproject_rule_is_the_start_time_updaters(tmp_path):
    install, build, _ = _installation(tmp_path)
    # Tool tables no build reads (stored test commands, pytest) are not build inputs, as at start.
    (install / "pyproject.toml").write_text(
        PYPROJECT + '\n[tool.agent-rocko.verification]\nfocused = "python -m pytest tests/a.py"\n'
        '\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n', encoding="utf-8")
    assert _prepare(install, build).plan_path.is_file()
    spec = importlib.util.spec_from_file_location("updater_rule", ROOT / "packaging/linux/update_application_source.py")
    updater = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(updater)
    for path in (install / "pyproject.toml", build / "pyproject.toml"):
        assert script._build_inputs(path) == updater.pyproject_build_inputs(path)
    # tool.distutils is read by setuptools, so it still refuses.
    (install / "pyproject.toml").write_text(PYPROJECT + '\n[tool.distutils.egg_info]\ntag_build = "x"\n',
                                            encoding="utf-8")
    with pytest.raises(script.Refused, match="Place the build's pyproject.toml first"):
        _prepare(install, build)


@pytest.mark.parametrize("case", ["running", "pending_replacement", "recovery_required", "safe_mode", "fence",
                                  "short_space", "manifest", "same_build", "inside_installation"])
def test_refusals_write_nothing(tmp_path, case):
    install, build, candidate = _installation(tmp_path)
    overrides = {}
    if case == "running":
        def running(root):
            raise script.Refused("Stop the application: a guardian or runtime process is still running")
        overrides["require_stopped"] = running
    elif case in ("pending_replacement", "recovery_required", "safe_mode"):
        overrides["guardian_status"] = _status(**{case: True})
    elif case == "fence":
        (install / "guardian-state" / "wsl-replacement").mkdir()
        (install / "guardian-state" / "wsl-replacement" / "pending.guard").write_text("interrupted")
    elif case == "short_space":
        overrides["free_bytes"] = lambda path: 100 * GB
    elif case == "manifest":
        install, build, candidate = _installation(tmp_path / "other", manifest_sha="b" * 64)
    elif case == "same_build":
        (install / "guardian-state" / "active.guard").write_text(
            (install / "guardian-state" / "active.guard").read_text().replace(ACTIVE, candidate))
        overrides["guardian_status"] = _status(active_build_id=candidate)
    elif case == "inside_installation":
        build = install / "build"
    before = _tree(install / "guardian-state")
    with pytest.raises(script.Refused):
        _prepare(install, build, **overrides)
    assert _tree(install / "guardian-state") == before
    assert not (install / "guardian-state" / "requests").exists()
