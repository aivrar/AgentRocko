"""Baby step 8 (W4/W5 wiring): the installation's environment paths, the launch helper with real child processes through
the wrapper, the group-install activation (typed log rows, cancel, refusal, restart), uv from the payload home, the env
helper at a real git start, and the pack install hook. The environment is built by the real builder with the stand-in
uv of test_python_environment_w4 (the real uv is proven in proof 1 and round 2)."""
from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

import agent_rocko.group_launch as gl
import agent_rocko.python_environment as pe
import agent_rocko.python_environment_use as use
from tests.foundation.test_python_environment_w4 import UV, _ar_site, _lock

REAL_UV_EXECUTABLE = use.uv_executable

PROBE = "import os, sys, alpha\nprint(alpha.__file__)\nprint(os.environ.get('AR_PYTHON_ENVIRONMENT'))\nprint(sys.argv[1:])\n"


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)
        return row


@pytest.fixture
def ar(tmp_path, monkeypatch):
    """An installation: AR_COMPONENT_ROOT, a Python set lock, a stand-in uv and AR's own stand-in distribution."""
    monkeypatch.setenv("AR_COMPONENT_ROOT", str(tmp_path / "components"))
    for name in ("STANDIN_UV_FAIL", "STANDIN_UV_COPY", "STANDIN_UV_HANG", "AR_PYTHON_ENVIRONMENT", use.SERVER_START_ENV,
                 "AR_HARNESS_FULL_AUTO_NEVER_ASKS", "AR_HARNESS_FULL_AUTO_SKIP_STOPS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("STANDIN_UV_CALLS", str(tmp_path / "calls.jsonl"))
    uv = tmp_path / "uv"
    uv.write_text(UV.format(python=sys.executable))
    uv.chmod(0o755)
    lock = _lock(tmp_path / "lock.json")
    fake_lock = json.loads(lock.read_text())
    fake_lock["index_url"] = "https://pypi.org/simple"
    # The synthetic server selection carries its own Pillow import path even on a provisioned base.
    fake_lock["groups"]["core"].append("PIL")
    fake_lock["packages"].append({"name": "PIL", "version": "1.0", "hashes": ["e" * 64]})
    lock.write_text(json.dumps(fake_lock))
    site = _ar_site(tmp_path)
    monkeypatch.setattr(use, "set_lock_path", lambda environ=None: lock)
    monkeypatch.setattr(use, "uv_executable", lambda environ=None, cancelled=None: uv)
    monkeypatch.setattr(use, "wheel_paths", lambda lock, groups: {"gamma": tmp_path / "gamma-3.0-py3-none-any.whl"})
    monkeypatch.setattr(use, "_ar_site_packages", lambda: site)
    monkeypatch.setattr(use, "IMAGE_PYTHON", sys.executable)
    (tmp_path / "components").mkdir()
    script = tmp_path / "probe.py"
    script.write_text(PROBE)
    return type("Ar", (), {"tmp": tmp_path, "lock": lock, "script": script, "root": use.environments_root()})


def _state(*groups):
    return {"components": {"x": {"status": "installed", "shared_dependency_groups": list(groups)},
                           "y": {"status": "absent", "shared_dependency_groups": ["python.two"]}}}


def test_paths_come_from_the_installation_and_the_cache_sits_beside_the_environments(tmp_path):
    environ = {"AR_STATE_ROOT": str(tmp_path / "state")}
    assert use.environments_root(environ) == tmp_path / "state/components/runtime/.python-env"
    assert use.cache_root(environ) == tmp_path / "state/components/runtime/.python-env-cache"
    moved = {"AR_COMPONENT_ROOT": "/mnt/wsl/runtimes/components", **environ}
    assert use.environments_root(moved).parent == use.cache_root(moved).parent == Path("/mnt/wsl/runtimes/components")


def test_with_no_selection_launch_argv_is_todays_argv_and_with_one_a_real_child_runs_in_the_environment(ar):
    argv = [sys.executable, str(ar.script), "--port", "1"]
    assert use.launch_argv(argv) == argv  # P5: nothing selected.
    receipt = use.Activation().run(_state("python.one"))
    folder = ar.root / receipt["environment"]
    wrapped = use.launch_argv(argv)
    assert wrapped == [sys.executable, "-I", "-S", str(Path(gl.__file__).resolve()), str(folder), str(ar.script),
                       "--port", "1"]
    done = subprocess.run(wrapped, capture_output=True, text=True, timeout=60, env={"PATH": os.environ["PATH"]})
    assert done.returncode == 0, done.stderr
    module, environment, args = done.stdout.splitlines()
    assert module == str(folder / "lib/alpha/__init__.py") and environment == str(folder) and args == "['--port', '1']"
    (ar.root / pe.SELECTED).unlink()  # The selection is cleared: today's argv again.
    assert use.launch_argv(argv) == argv


def test_a_console_script_runs_as_its_module_through_the_image_interpreter(ar):
    import sysconfig
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    vllm_script = str(Path(sysconfig.get_path("scripts")) / "vllm")
    assert use.launch_argv([vllm_script, "serve", "m"], module=use.VLLM_MODULE) == [
        sys.executable, "-I", "-S", str(Path(gl.__file__).resolve()), str(folder), "-m", use.VLLM_MODULE, "serve", "m"]


def test_an_unusable_selection_is_repaired_once_then_refused_in_plain_words_not_looped(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")
    calls = []
    with pytest.raises(use.EnvironmentUnavailable, match="can't be used after one repair: its folder changed"):
        use.launch_argv([sys.executable, "x.py"], repair=lambda found, problem: calls.append((found, problem)))
    assert calls == [(folder, "unusable")]
    log = Log()
    use.configure(operation_log=log)
    try:
        argv = use.launch_argv([sys.executable, str(ar.script)], repair=use.default_repair)
    finally:
        use.configure()
    assert not (folder / "lib/stray.py").exists() and gl.check(folder)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert [row["event_type"] for row in log.rows][:2] == ["python.environment.repair", "python.environment.start"]
    assert log.rows[-1]["event_type"] == "python.environment.done"


def test_the_activation_builds_and_selects_installed_groups_with_typed_rows_only(ar):
    log = Log()
    receipt = use.Activation(operation_log=log).run(_state("python.one", "media.not-python"))
    assert receipt["groups"] == ["core", "python.one"] and receipt["reused"] is False
    assert pe.selected(ar.root)["environment"] == receipt["environment"]
    kinds = [row["event_type"].rsplit(".", 1)[1] for row in log.rows]
    assert kinds[0] == "start" and kinds[-1] == "done" and "progress" in kinds
    for row in log.rows:  # Typed facts only: no raw uv line, no path, no address.
        assert "line" not in row["details"]
        assert not [value for value in json.dumps(row["details"]).split('"') if "/" in value or "://" in value]
    assert log.rows[-1]["details"]["changed"] is True
    assert use.Activation(operation_log=log).run(_state("python.one"))["reused"] is True


def test_with_no_set_lock_the_activation_does_nothing(ar, monkeypatch):
    monkeypatch.setattr(use, "set_lock_path", lambda environ=None: None)
    log = Log()
    assert use.Activation(operation_log=log).run(_state("python.one")) is None
    assert log.rows == [] and not ar.root.exists()


def test_an_install_that_needs_no_python_group_builds_nothing_while_nothing_is_selected(ar):
    log = Log()
    assert use.Activation(operation_log=log).run(_state("media.not-python")) is None
    assert log.rows == [] and pe.selected(ar.root) is None


def test_the_activation_takes_the_install_cancel_and_refuses_in_plain_words_while_in_use(ar, monkeypatch):
    log = Log()
    monkeypatch.setenv("STANDIN_UV_HANG", "30")
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    with pytest.raises(pe.EnvironmentError_, match="cancelled"):
        use.Activation(operation_log=log).run(_state("python.one"), cancelled=stop.is_set)
    assert log.rows[-1]["event_type"] == "python.environment.refused"
    monkeypatch.delenv("STANDIN_UV_HANG")
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")
    holder = os.open(folder / gl.CLAIM, os.O_RDONLY)
    fcntl.flock(holder, fcntl.LOCK_SH)
    try:
        with pytest.raises(pe.EnvironmentError_, match="is damaged .* and in use; it is rebuilt once"):
            use.Activation(operation_log=log).run(_state("python.one"))
    finally:
        os.close(holder)
    assert log.rows[-1]["outcome"] == "refused" and "in use" in log.rows[-1]["message"]


@pytest.mark.parametrize("mode", ["full-auto", "asks", "server-not-wrappable"])
def test_after_a_selection_change_full_auto_asks_for_the_restart_otherwise_the_log_says_so(ar, monkeypatch, mode):
    if mode != "server-not-wrappable":
        monkeypatch.setenv(use.SERVER_START_ENV, "1")
    if mode == "full-auto":
        monkeypatch.setenv("AR_HARNESS_FULL_AUTO_SKIP_STOPS", "research runtime_stops")
    asked, log = [], Log()
    folder = ar.root / use.Activation(operation_log=log, restart=lambda: asked.append(1)).run(_state("python.one"))["environment"]
    assert asked == ([1] if mode == "full-auto" else [])
    restart_rows = [row for row in log.rows if row["event_type"] == "python.environment.restart"]
    if mode == "full-auto":
        assert [row["message"] for row in restart_rows] == ["Asked for AR's in-place restart to use the new Python environment"]
    elif mode == "asks":  # Not Full auto: AR's log says a restart is needed (the page notice is held, see the letter).
        assert [row["message"] for row in restart_rows] == [
            "AR needs a restart to use the new Python environment; until then it keeps the packages it started with"]
    else:
        assert restart_rows == []
    assert use.restart_needed() is (mode != "server-not-wrappable")
    monkeypatch.setenv("AR_PYTHON_ENVIRONMENT", str(folder))  # The server now runs in it.
    assert use.restart_needed() is False
    use.Activation(restart=lambda: asked.append(2)).run(_state("python.one"))  # Reused: no change, no restart.
    assert 2 not in asked


def test_uv_is_unpacked_once_from_its_locked_archive_fetched_by_the_payload_home(tmp_path, monkeypatch):
    binary = b"#!/bin/sh\necho uv 0.12.10\n"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        member = tarfile.TarInfo(use.UV_MEMBER)
        member.size, member.mode = len(binary), 0o755
        bundle.addfile(member, io.BytesIO(binary))
    archive = buffer.getvalue()
    folder = tmp_path / "payload/component-pack-assets"
    folder.mkdir(parents=True)
    (folder / "uv-x86_64-unknown-linux-gnu.tar.gz").write_bytes(archive)
    monkeypatch.setattr(use, "UV_ARCHIVE", (use.UV_ARCHIVE[0], hashlib.sha256(archive).hexdigest(), len(archive)))
    environ = {"AR_COMPONENT_ROOT": str(tmp_path / "components"), "AR_CACHE_ROOT": str(tmp_path / "cache"),
               "AR_PAYLOAD_FOLDER": str(tmp_path / "payload")}  # F12: the payload settings are read from environ too.
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    uv = use.uv_executable(environ)
    assert uv.read_bytes() == binary and os.access(uv, os.X_OK)
    assert subprocess.run([str(uv)], capture_output=True, text=True).stdout == "uv 0.12.10\n"
    (folder / "uv-x86_64-unknown-linux-gnu.tar.gz").unlink()
    assert use.uv_executable(environ) == uv  # Unpacked once.
    monkeypatch.setattr(use, "UV_ARCHIVE", (use.UV_ARCHIVE[0], "e" * 64, 5))
    with pytest.raises(use.EnvironmentUnavailable, match="uv, the installer AR uses for Python packages, is not on"):
        use.uv_executable({**environ, "AR_COMPONENT_ROOT": str(tmp_path / "other")})


def test_the_uv_archive_is_the_one_the_isolated_python_packs_lock():
    root =Path(use.__file__).resolve().parents[2] / "config/product/component-packs"
    for name in ("inference.strata", "inference.vllm-isolated", "inference.sglang", "inference.exllamav3",
                 "inference.hyperqwen"):
        files = json.loads((root / f"{name}-linux-x86_64.json").read_text(encoding="utf-8"))["files"]
        row = next(item for item in files if item["relative_path"] == "inputs/uv.tar.gz")
        assert (row["sha256"], row["size_bytes"]) == use.UV_ARCHIVE[1:], name


def test_git_on_the_users_project_never_sees_an_environment_but_keeps_the_rest(tmp_path, monkeypatch):
    from agent_rocko.cli_job_runner import _git
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setenv("PYTHONPATH", "/env/view:/env/lib")
    monkeypatch.setenv("AR_PYTHON_ENVIRONMENT", "/env")
    monkeypatch.setenv("AR_KEPT_FOR_TEST", "yes")
    shown = _git(tmp_path, "-c", "alias.showenv=!env", "showenv").decode()
    names = {line.split("=", 1)[0] for line in shown.splitlines()}
    assert "AR_KEPT_FOR_TEST" in names and not names & {"PYTHONPATH", "AR_PYTHON_ENVIRONMENT"}
    assert use.environment_without_selection({"PYTHONPATH": "a", "AR_PYTHON_ENVIRONMENT": "b", "PATH": "c"}) == {
        "PATH": "c"}
    assert use.environment_without_selection({"PYTHONPATH": "a", "PATH": "c"}) is None  # F6: outside, as today.


def test_a_pack_install_builds_the_environment_with_its_cancel_and_a_refusal_says_the_install_completed(tmp_path):
    from agent_rocko.component_packs import PythonEnvironmentNotBuilt
    from tests.foundation.test_component_packs import _runtime
    manager, authority, *_ = _runtime(tmp_path)
    seen = []

    class Activation:
        def __init__(self, refuse):
            self.refuse = refuse

        def run(self, state, *, cancelled):
            assert callable(state)  # F7: read once the activation holds its turn.
            seen.append((sorted(state()["components"]), cancelled()))
            if self.refuse:
                raise use.EnvironmentUnavailable("uv, the installer AR uses for Python packages, is not on this "
                                                 "installation")
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.python_environments = Activation(refuse=True)
    with pytest.raises(PythonEnvironmentNotBuilt, match=r"Installation install-1 completed; its Python environment "
                                                        r"was not built: uv, the installer"):
        manager.install(review, accepted_license_sha256=review["required_license_acceptances"], confirmed=True,
                        operation_id="install-1")
    assert authority.load()["components"]["cli.codex"]["status"] == "installed"  # Committed all the same.
    assert seen and seen[0][1] is False and "cli.codex" in seen[0][0]


def test_the_setup_job_shows_the_refusal_in_plain_words(tmp_path):
    from agent_rocko.component_packs import PythonEnvironmentNotBuilt
    from agent_rocko.component_setup_jobs import ComponentSetupJobs
    from tests.foundation.test_component_setup_jobs import Manager, finish, submit

    class Refusing(Manager):
        def install(self, bundle, **kwargs):
            super().install(bundle, **kwargs)
            raise PythonEnvironmentNotBuilt("Installation x completed; its Python environment was not built: the "
                                            "Python environment e is damaged (y) and in use; it is rebuilt once the "
                                            "programs using it have stopped")
    manager = Refusing()
    jobs = ComponentSetupJobs(tmp_path / "jobs", pack_manager=manager)
    try:
        done = finish(jobs, submit(jobs, manager)["job_id"])
    finally:
        jobs.stop()
    assert done["state"] == "failed" and done["message"].startswith("Installation x completed; its Python environment")


def test_the_server_start_command_prints_a_usable_selection_and_nothing_when_it_stays_unusable(ar, tmp_path):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    env = {"PATH": os.environ["PATH"], "AR_COMPONENT_ROOT": str(tmp_path / "components"), "AR_PAYLOAD_HOME": "0",
           "AR_CACHE_ROOT": str(tmp_path / "cache"), "PYTHONPATH": os.environ.get("PYTHONPATH", "")}
    command = [sys.executable, "-B", "-m", "agent_rocko.python_environment_use", "server-environment"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, env=env)
    assert (done.returncode, done.stdout, done.stderr) == (0, f"{folder}\n", "")
    (folder / "lib/stray.py").write_text("")  # Unusable, and its repair is refused (no uv on this installation).
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, env=env)
    assert done.returncode == 0 and done.stdout == ""
    assert done.stderr.startswith("AR starts without its selected Python environment: ")
    (ar.root / pe.SELECTED).unlink()
    done = subprocess.run(command, capture_output=True, text=True, timeout=120, env=env)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_a_launch_site_repair_runs_in_the_background_the_launch_is_refused_meanwhile_and_one_repair_runs(ar, monkeypatch):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")
    started, release, real = [], threading.Event(), use.default_repair

    def slow_repair(found, problem):
        started.append(found)
        release.wait(30)
        real(found, problem)
    monkeypatch.setattr(use, "default_repair", slow_repair)
    log = Log()
    use.configure(operation_log=log)
    try:
        for _ in range(2):  # A second launch while the repair runs starts no other.
            with pytest.raises(use.EnvironmentUnavailable, match="is being repaired; start this again once"):
                use.launch_argv([sys.executable, str(ar.script)], repair=use.background_repair)
        release.set()
        use._REPAIRS[str(folder)].join(60)
    finally:
        use.configure()
    assert started == [folder] and gl.check(folder)
    assert use.launch_argv([sys.executable, str(ar.script)], repair=use.background_repair)[4] == str(folder)
    assert log.rows[-1]["event_type"] == "python.environment.done"


def _turn_held(ar):
    """Another activation or repair holds the turn (F7)."""
    holder = os.open(use.component_root() / use.TURN_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(holder, fcntl.LOCK_EX)
    return holder


def _uv_calls(ar) -> int:
    path = ar.tmp / "calls.jsonl"
    return len(path.read_text().splitlines()) if path.exists() else 0


def test_f7_the_activation_reads_the_installed_state_only_once_it_holds_its_turn_so_the_newest_state_wins(ar):
    newest, reads, result, log = {"state": _state("python.one")}, [], {}, Log()

    def observe():
        reads.append(1)
        return newest["state"]
    holder = _turn_held(ar)
    worker = threading.Thread(target=lambda: result.update(receipt=use.Activation(operation_log=log).run(observe)))
    worker.start()
    try:
        time.sleep(0.8)
        assert reads == [] and _uv_calls(ar) == 0  # Waiting for its turn: nothing read, nothing built.
        newest["state"] = _state("python.one", "python.two")  # A later install committed meanwhile.
    finally:
        os.close(holder)
    worker.join(60)
    assert reads == [1] and result["receipt"]["groups"] == ["core", "python.one", "python.two"]
    assert pe.selected(ar.root)["groups"] == ["core", "python.one", "python.two"]
    assert [row["details"] for row in log.rows if row["event_type"] == "python.environment.progress"][0] == {
        "stage": "waiting"}


def test_f7_the_wait_for_the_turn_asks_the_install_cancel_and_reads_nothing(ar):
    log = Log()
    holder = _turn_held(ar)
    try:
        with pytest.raises(pe.EnvironmentError_, match="cancelled while waiting for another Python environment step"):
            use.Activation(operation_log=log).run(lambda: pytest.fail("read before its turn"), cancelled=lambda: True)
    finally:
        os.close(holder)
    assert log.rows[-1]["details"] == {"code": "cancelled"} and log.rows[-1]["outcome"] == "refused"


def test_f7_a_repair_takes_the_same_turn(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")
    holder = _turn_held(ar)
    worker = threading.Thread(target=use.Activation().repair, args=(folder, "unusable"))
    worker.start()
    try:
        time.sleep(0.8)
        assert _uv_calls(ar) == 1 and (folder / "lib/stray.py").exists()  # The repair waits for the turn.
    finally:
        os.close(holder)
    worker.join(60)
    assert _uv_calls(ar) == 2 and gl.check(folder)


def test_f8_after_a_failed_repair_launches_are_refused_with_its_words_and_start_nothing_until_an_install(ar, monkeypatch):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")
    monkeypatch.setenv("STANDIN_UV_FAIL", "1")  # The repair's uv (a real child) fails.
    log = Log()
    use.configure(operation_log=log)
    argv = [sys.executable, str(ar.script)]
    try:
        with pytest.raises(use.EnvironmentUnavailable, match="is being repaired"):
            use.launch_argv(argv, repair=use.background_repair)
        use._REPAIRS[str(folder)].join(60)
        tried = _uv_calls(ar)
        assert tried == 2
        for _ in range(3):
            with pytest.raises(use.EnvironmentUnavailable, match=r"its repair failed \(uv could not sync") as refused:
                use.launch_argv(argv, repair=use.background_repair)
            assert refused.value.code == "repair_failed"
        assert _uv_calls(ar) == tried and not use._REPAIRS[str(folder)].is_alive()  # Nothing started again.
        monkeypatch.delenv("STANDIN_UV_FAIL")
        use.Activation(operation_log=log).run(_state("python.one"))  # An install's activation lifts it.
        wrapped = use.launch_argv(argv, repair=use.background_repair)
    finally:
        use.configure()
        use._FAILED_REPAIRS.clear()
    assert wrapped[4] == str(folder)
    done = subprocess.run(wrapped, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def _refusal_sources():
    import ast
    for module in (pe, use):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in (
                    "EnvironmentError_", "EnvironmentUnavailable", "SelectionUnreadable"):
                code = node.args[1] if len(node.args) > 1 else next(
                    (keyword.value for keyword in node.keywords if keyword.arg == "code"), None)
                yield module.__name__, node.lineno, code


def test_f9_every_refusal_has_a_code_with_a_fixed_sentence_and_no_sentence_holds_a_path_or_address():
    import ast
    found = list(_refusal_sources())
    assert len(found) >= 30
    for module, line, code in found:
        assert code is not None, (module, line)
        if isinstance(code, ast.Name):  # launch_argv picks one of two literal codes into `code`.
            assert code.id == "code", (module, line)
            continue
        assert isinstance(code.value, str) and code.value in use.SENTENCES, (module, line, code.value)
    for literal in ("selection_unreadable", "unusable"):  # The two launch_argv chooses from.
        assert literal in use.SENTENCES
    assert not [words for words in use.SENTENCES.values() if "/" in words or "://" in words]


def _no_path_or_address(text: str) -> bool:
    import re
    return "://" not in text and not re.search(r"(^|[\s(=:'\"])/", text)


@pytest.mark.parametrize("case", ["uv_failed", "python_mismatch", "cancelled", "groups_unknown", "uv_payload_off",
                                  "in_use"])
def test_f9_a_refusal_row_carries_its_code_and_fixed_sentence_and_its_words_name_no_path_or_address(ar, monkeypatch,
                                                                                                  case):
    groups, cancelled = None, None
    if case == "uv_failed":
        monkeypatch.setenv("STANDIN_UV_FAIL", "1")
    elif case == "python_mismatch":
        other = ar.tmp / "other-lock.json"
        other.write_text(json.dumps({**json.loads(ar.lock.read_text()), "python": "3.0.0 elsewhere-x86_64"}))
        monkeypatch.setattr(use, "set_lock_path", lambda environ=None: other)
    elif case == "cancelled":
        monkeypatch.setenv("STANDIN_UV_HANG", "30")
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        cancelled = stop.is_set
    elif case == "groups_unknown":
        groups = ["python.nope"]
    elif case == "uv_payload_off":
        monkeypatch.setattr(use, "uv_executable", REAL_UV_EXECUTABLE)
        monkeypatch.setenv("AR_PAYLOAD_HOME", "0")
    elif case == "in_use":
        folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
        (folder / "lib/stray.py").write_text("")
        holder = os.open(folder / gl.CLAIM, os.O_RDONLY)
        fcntl.flock(holder, fcntl.LOCK_SH)
    log = Log()
    try:
        with pytest.raises((use.EnvironmentUnavailable, pe.EnvironmentError_)) as refused:
            use.Activation(operation_log=log).run(_state("python.one"), cancelled=cancelled, groups=groups)
    finally:
        if case == "in_use":
            os.close(holder)
    assert refused.value.code == case
    row = log.rows[-1]
    assert (row["event_type"], row["message"], row["details"]["code"]) == (
        "python.environment.refused", use.SENTENCES[case], case)
    for logged in log.rows:
        assert not [value for value in json.dumps(logged).split('"') if "/" in value or "://" in value], logged
    assert _no_path_or_address(str(refused.value)), str(refused.value)


@pytest.mark.parametrize("how", ["raises", "missing"])
def test_f10_a_failed_or_missing_restart_request_still_writes_that_a_restart_is_needed(ar, monkeypatch, how):
    monkeypatch.setenv(use.SERVER_START_ENV, "1")
    monkeypatch.setenv("AR_HARNESS_FULL_AUTO_NEVER_ASKS", "1")

    def refusing():
        raise RuntimeError("the restart was refused")
    log = Log()
    use.Activation(operation_log=log, restart=refusing if how == "raises" else None).run(_state("python.one"))
    assert [row["message"] for row in log.rows if row["event_type"] == "python.environment.restart"] == [
        "AR needs a restart to use the new Python environment; until then it keeps the packages it started with"]


def test_f11_the_builder_takes_an_unreadable_record_as_no_selection_and_rewrites_it_when_it_selects(ar):
    first = use.Activation().run(_state("python.one"))
    folder = ar.root / first["environment"]
    inode = folder.stat().st_ino
    (ar.root / pe.SELECTED).write_text("{not json")
    log = Log()
    again = use.Activation(operation_log=log).run(_state("python.one"))
    assert again["environment"] == first["environment"] and folder.stat().st_ino == inode  # Re-selected, not rebuilt.
    assert pe.selected(ar.root)["environment"] == first["environment"] and gl.check(folder)
    assert [row["details"] for row in log.rows if row["details"].get("code") == "selection_unreadable"] == [
        {"code": "selection_unreadable"}]
    assert _uv_calls(ar) == 1


def test_f11_a_launch_takes_an_unreadable_record_as_unusable_and_repairs_it_from_the_installed_groups(ar):
    use.Activation().run(_state("python.one"))
    (ar.root / pe.SELECTED).write_text("[]")
    argv = [sys.executable, str(ar.script)]
    with pytest.raises(use.EnvironmentUnavailable, match="selection names no environment") as refused:
        use.launch_argv(argv)  # No repair given: refused in plain words.
    assert refused.value.code == "selection_unreadable"
    log = Log()
    use.configure(operation_log=log, state=lambda: _state("python.one", "python.two"))
    try:
        wrapped = use.launch_argv(argv, repair=use.default_repair)
    finally:
        use.configure()
    record = pe.selected(ar.root)
    assert record["groups"] == ["core", "python.one", "python.two"] and wrapped[4] == str(ar.root / record["environment"])
    assert [row["details"] for row in log.rows if row["details"].get("code") == "selection_unreadable"] == [
        {"code": "selection_unreadable"}]
    done = subprocess.run(wrapped, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_f11_with_no_installed_state_to_read_the_repair_is_refused_in_plain_words(ar):
    use.Activation().run(_state("python.one"))
    (ar.root / pe.SELECTED).write_text("{")
    use.configure()
    with pytest.raises(use.EnvironmentUnavailable, match="installed components can't be read") as refused:
        use.launch_argv([sys.executable, str(ar.script)], repair=use.default_repair)
    assert refused.value.code == "no_state"


def test_the_set_lock_is_found_beside_the_package_and_only_as_a_real_file(tmp_path, monkeypatch):
    monkeypatch.setattr(use, "_PACKAGE", tmp_path)
    assert use.set_lock_path() is None  # P5: no lock, no switch.
    folder = tmp_path / "python_set"
    folder.mkdir()
    (tmp_path / "elsewhere.json").write_text("{}")
    (folder / "python-set-cp314.lock.json").symlink_to(tmp_path / "elsewhere.json")
    assert use.set_lock_path() is None  # A symlink is not taken.
    (folder / "python-set-cp314.lock.json").unlink()
    (folder / "python-set-cp314.lock.json").write_text("{}")
    assert use.set_lock_path() == folder / "python-set-cp314.lock.json"
    assert use.SET_LOCK == ("python_set", "python-set-cp314.lock.json")


def test_the_lock_lookup_starts_from_the_package_itself():
    assert use._PACKAGE == Path(use.__file__).resolve().parent
