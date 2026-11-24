"""Baby step 8 (W5): the wrapper, in real child processes of this interpreter started -I -S, with a small hand-made
environment (a package, a top-level module with no .pyc yet, a .pth that adds a folder and runs an import line, the
environment's sitecustomize, bin/python, a view with a linked stand-in for AR's package, a claim and a receipt)."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import agent_rocko.group_launch as gl
from agent_rocko.python_environment import LAUNCHER, SITECUSTOMIZE

LAUNCH = Path(gl.__file__).resolve()
VERSION = sys.version.split()[0]


def _receipt(environment: Path, *, python: str = sys.executable) -> dict:
    return {"schema": gl.RECEIPT_SCHEMA, "complete": True, "environment": environment.name, "lock": "0" * 64,
            "groups": ["core"], "python": python, "python_version": VERSION, "identity": gl.identity(environment)}


def _env(tmp_path: Path, *, select: bool = True, python: str = sys.executable) -> Path:
    root = tmp_path / "envs"
    environment = root / "e1"
    lib = environment / "lib"
    (lib / "probe_pkg").mkdir(parents=True)
    (lib / "probe_pkg/__init__.py").write_text("VALUE = 'environment'\n")
    (lib / "probe_top.py").write_text("VALUE = 'a top-level module'\n")
    (lib / "extra").mkdir()
    (lib / "extra/extra_mod.py").write_text("VALUE = 'from the .pth folder'\n")
    (lib / "probe.pth").write_text("extra\nimport os; os.environ['PROBE_PTH_RAN'] = os.environ.get('PROBE_PTH_RAN', '') + 'x'\n")
    (lib / "probe_main.py").write_text("import sys\nif __name__ == '__main__':\n    print(sys.argv)\n    raise SystemExit(7)\n")
    (lib / "sitecustomize.py").write_text(SITECUSTOMIZE)
    ar = tmp_path / "site/fake_ar"
    ar.mkdir(parents=True, exist_ok=True)
    (ar / "__init__.py").write_text("WHERE = __file__\n")
    (environment / "view").mkdir()
    os.symlink(ar, environment / "view/fake_ar")
    (environment / "bin").mkdir()
    (environment / "bin/python").write_text(LAUNCHER.format(python=shlex.quote(sys.executable),
                                                            launcher=shlex.quote(str(LAUNCH)),
                                                            environment=shlex.quote(str(environment))))
    (environment / "bin/python").chmod(0o755)
    (environment / gl.CLAIM).touch()
    (environment / gl.RECEIPT).write_text(json.dumps(_receipt(environment, python=python)))
    if select:
        (root / gl.SELECTED).write_text(json.dumps(
            {"environment": "e1", "receipt_sha256": hashlib.sha256((environment / gl.RECEIPT).read_bytes()).hexdigest()}))
    return environment


def _run(environment: Path, *args: str, timeout: int = 60, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", "-S", str(LAUNCH), str(environment), *args], capture_output=True,
                          text=True, timeout=timeout, **kw)


PROBE = r'''
import json, os, subprocess, sys
mode = sys.argv[1] if len(sys.argv) > 1 else "top"


def claim_held():
    """This process has the environment's claim open and a flock is on it (its own, or one it inherited)."""
    claim = os.path.join(os.environ.get("AR_PYTHON_ENVIRONMENT", "/nowhere"), "claim")
    try:
        inode = os.stat(claim).st_ino
    except OSError:
        return False
    open_here = any(os.path.realpath(f"/proc/self/fd/{fd}") == os.path.realpath(claim)
                    for fd in os.listdir("/proc/self/fd") if os.path.exists(f"/proc/self/fd/{fd}"))
    locked = any(line.split()[1] == "FLOCK" and line.split()[5].endswith(f":{inode}") for line in open("/proc/locks"))
    return open_here and locked


def report():
    out = {"argv": sys.argv, "path": sys.path, "flags": [sys.flags.isolated, sys.flags.no_site, sys.flags.safe_path],
           "executable": sys.executable, "pythonpath": os.environ.get("PYTHONPATH"),
           "pth_ran": os.environ.get("PROBE_PTH_RAN"), "claim": claim_held(),
           "sitecustomize": getattr(sys.modules.get("sitecustomize"), "__file__", None),
           "site_packages_on_path": [p for p in sys.path if p.endswith("site-packages")]}
    for name in ("probe_pkg", "extra_mod", "fake_ar"):
        try:
            out[name] = __import__(name).__file__
        except ImportError:
            out[name] = None
    return out


def child_report(queue):
    queue.put(report())


if __name__ == "__main__":
    out = report()
    if mode == "top":
        me = os.path.abspath(__file__)
        for label, command in (("inherited", ["/proc/self/exe"]), ("dash_P", ["/proc/self/exe", "-P"]),
                               ("dash_I", ["/proc/self/exe", "-I"]), ("executable_with_copied_flags",
                               [sys.executable, *subprocess._args_from_interpreter_flags()])):
            exe = os.path.realpath(command[0])
            child = subprocess.run([exe, *command[1:], me, label], capture_output=True, text=True)
            out[label] = json.loads(child.stdout) if child.returncode == 0 else child.stderr
        import multiprocessing
        for method in ("spawn", "forkserver"):
            context = multiprocessing.get_context(method)
            queue = context.Queue()
            process = context.Process(target=child_report, args=(queue,))
            process.start()
            out[method] = queue.get(timeout=60)
            process.join(60)
    print(json.dumps(out))
'''


def _probe(tmp_path: Path, environment: Path, *args: str) -> dict:
    script = tmp_path / "work/probe.py"
    script.parent.mkdir(exist_ok=True)
    script.write_text(PROBE)
    result = _run(environment, *args, str(script), "top", timeout=180)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def _order(path: list, environment: Path) -> list:
    standard = os.path.join(sys.base_prefix, "lib", "python")
    marks = [("stdlib" if p.startswith(standard) and "site-packages" not in p else "view" if p == str(environment / "view")
              else "lib" if p == str(environment / "lib") else None) for p in path]
    seen = []
    for mark in marks:
        if mark and mark not in seen:
            seen.append(mark)
    return seen


def test_script_mode_and_every_child_kind_see_the_environment_hold_a_claim_and_nothing_of_the_image(tmp_path):
    environment = _env(tmp_path)
    seen = _probe(tmp_path, environment)
    lib = str(environment / "lib")
    assert seen["probe_pkg"].startswith(lib) and seen["extra_mod"].startswith(lib + "/extra")
    assert seen["fake_ar"].startswith(str(environment / "view")) and seen["claim"] is True
    assert seen["pth_ran"] == "x" and seen["sitecustomize"] is None  # -S: the wrapper ran the .pth, site did not.
    assert seen["flags"][:2] == [1, 1] and seen["site_packages_on_path"] == []
    assert seen["executable"] == str(environment / "bin/python")
    assert seen["pythonpath"] == f"{environment / 'view'}:{lib}"
    assert _order(seen["path"], environment) == ["stdlib", "view", "lib"]  # M5: the standard library first.
    # C6 and the site-running children: every kind gets the environment, its own claim and the same order.
    for label in ("inherited", "dash_P", "executable_with_copied_flags", "spawn", "forkserver"):
        child = seen[label]
        assert isinstance(child, dict), (label, child)
        assert child["probe_pkg"].startswith(lib) and child["extra_mod"].startswith(lib + "/extra"), label
        assert child["fake_ar"].startswith(str(environment / "view")), label
        assert child["claim"] is True and child["site_packages_on_path"] == [], label
        assert child["executable"] == str(environment / "bin/python"), label
        assert _order(child["path"], environment) == ["stdlib", "view", "lib"], label
    for label in ("inherited", "dash_P"):
        assert seen[label]["sitecustomize"] == str(environment / "lib/sitecustomize.py"), label
    assert seen["executable_with_copied_flags"]["flags"][:2] == [1, 1]  # Back through the wrapper, as -I -S.
    assert str(tmp_path / "work") not in seen["dash_P"]["path"]
    assert seen["dash_I"]["probe_pkg"] is None and seen["dash_I"]["sitecustomize"] is None  # -I by path: no environment.


def test_module_and_c_modes_run_as_main_and_flags_before_them_are_python_flags(tmp_path):
    environment = _env(tmp_path)
    result = _run(environment, "-I", "-S", "-Wignore", "-X", "dev", "-m", "probe_main", "a", "b")
    assert result.returncode == 7
    argv = eval(result.stdout.strip())  # noqa: S307 - our own print of a list
    assert argv[0] == str(environment / "lib/probe_main.py") and argv[1:] == ["a", "b"]
    code = "import sys, probe_top; print(sys.argv, probe_top.VALUE, sys.warnoptions, sys._xoptions.get('dev'))"
    result = _run(environment, "-W", "error", "-c", code, "x")
    assert result.returncode == 0 and result.stdout.split("\n")[0] == "['-c', 'x'] a top-level module ['error'] None"
    assert _run(environment, "-i", "-c", "pass").returncode == 2  # Not a flag this wrapper takes.


def test_script_mode_keeps_argv0_as_given_and_its_folder_unless_P(tmp_path):
    environment = _env(tmp_path)
    (tmp_path / "work").mkdir()
    (tmp_path / "work/show.py").write_text("import sys; print(sys.argv[0]); print(sys.path[0])\n")
    shown = _run(environment, "work/show.py", cwd=tmp_path).stdout.splitlines()
    assert shown == ["work/show.py", os.path.realpath(tmp_path / "work")]
    shown = _run(environment, "-P", "work/show.py", cwd=tmp_path).stdout.splitlines()
    assert shown[0] == "work/show.py" and shown[1] != os.path.realpath(tmp_path / "work")


@pytest.mark.parametrize("change", ["receipt-edited", "receipt-missing", "receipt-unfinished", "record-other-receipt",
                                    "entry-added-to-lib", "folder-replaced", "receipt-names-another"])
def test_the_identity_check_refuses_a_changed_environment_in_plain_words(tmp_path, change):
    environment = _env(tmp_path)
    assert _run(environment, "-m", "probe_main").returncode == 7
    receipt_path = environment / gl.RECEIPT
    receipt = json.loads(receipt_path.read_text())
    if change == "receipt-edited":
        receipt_path.write_text(json.dumps({**receipt, "groups": ["core", "python.other"]}))
    elif change == "receipt-missing":
        receipt_path.unlink()
    elif change == "receipt-unfinished":
        receipt_path.write_text(json.dumps({**receipt, "complete": False}))
    elif change == "record-other-receipt":
        (environment.parent / gl.SELECTED).write_text(json.dumps({"environment": "e1", "receipt_sha256": "0" * 64}))
    elif change == "entry-added-to-lib":
        (environment / "lib/new_module.py").write_text("")
    elif change == "folder-replaced":
        moved = environment.parent / "moved"
        environment.rename(moved)
        shutil.copytree(moved, environment, symlinks=True)
    else:
        receipt_path.write_text(json.dumps({**receipt, "environment": "e2"}))
    result = _run(environment, "-m", "probe_main")
    assert result.returncode == gl.EXIT_UNUSABLE and result.stdout == ""
    assert result.stderr.startswith("This Python environment can't be used: ") and "Rebuild it" in result.stderr


def test_c4_a_normal_run_writing_bytecode_into_lib_does_not_break_the_identity(tmp_path):
    environment = _env(tmp_path)
    assert not (environment / "lib/__pycache__").exists()
    result = _run(environment, "-c", "import probe_top, probe_pkg", env=_plain_env())  # Bytecode is written, as in a real run.
    assert result.returncode == 0, result.stderr
    assert (environment / "lib/__pycache__").is_dir() and any((environment / "lib/__pycache__").iterdir())
    assert _run(environment, "-m", "probe_main").returncode == 7  # Still the same environment.


@pytest.mark.parametrize("after", ["removed", "rebuilt-under-the-same-name"])
def test_c1_a_launcher_that_waited_on_a_removal_refuses_instead_of_running_on_the_removed_folder(tmp_path, after):
    environment = _env(tmp_path)
    holder = os.open(environment / gl.CLAIM, os.O_RDONLY)
    fcntl.flock(holder, fcntl.LOCK_EX)  # A removal holds the claim alone ...
    started = subprocess.Popen([sys.executable, "-I", "-S", str(LAUNCH), str(environment), "-m", "probe_main"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(1.0)
    assert started.poll() is None  # ... the launcher waits on it ...
    environment.rename(environment.parent / ".removing-e1")  # ... the removal renames the folder away and lets go.
    if after != "removed":
        _env(tmp_path)  # A whole, valid environment of the same name; the launcher holds the old one's claim.
    os.close(holder)
    out, err = started.communicate(timeout=30)
    assert started.returncode == gl.EXIT_UNUSABLE and out == ""
    assert ("removed while this program was starting" if after == "removed"
            else "removed or replaced while this program was starting") in err


def test_c5_a_site_running_child_that_cannot_claim_exits_70_with_one_line(tmp_path):
    environment = _env(tmp_path)
    (environment / gl.CLAIM).unlink()
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": f"{environment / 'view'}:{environment / 'lib'}"}
    result = subprocess.run([os.path.realpath(sys.executable), "-c", "print('ran')"], capture_output=True, text=True,
                            env=env)
    assert result.returncode == gl.EXIT_UNUSABLE and result.stdout == ""
    assert result.stderr.strip().splitlines() == ["This Python environment can't be used: it was removed or can't be "
                                                  "claimed. Rebuild it from the component page, or install the "
                                                  "component again."]


def test_c7_another_interpreter_that_inherited_pythonpath_steps_aside_quietly(tmp_path):
    environment = _env(tmp_path, python="/usr/bin/another-python")
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": f"{environment / 'view'}:{environment / 'lib'}"}
    code = ("import sys, json; ok = []\n"
            "try:\n    import probe_pkg; ok.append('probe_pkg')\nexcept ImportError: pass\n"
            "print(json.dumps([ok, [p for p in sys.path if 'envs' in p], sys.executable]))")
    result = subprocess.run([os.path.realpath(sys.executable), "-c", code], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    found, env_paths, executable = json.loads(result.stdout)
    assert found == [] and env_paths == [] and executable == os.path.realpath(sys.executable)
    descriptor = os.open(environment / gl.CLAIM, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Nothing was claimed.
    finally:
        os.close(descriptor)


def test_an_unselected_environment_is_checked_without_the_record(tmp_path):
    environment = _env(tmp_path, select=False)
    assert _run(environment, "-m", "probe_main").returncode == 7


def test_the_claim_is_held_while_the_program_or_any_descendant_runs(tmp_path):
    environment = _env(tmp_path)
    marker = tmp_path / "grandchild-started"
    script = tmp_path / "hold.py"
    # The grandchild is started the usual way (close_fds on, by sys.executable): it re-enters through bin/python and
    # holds its own claim.
    grandchild = f"import time, pathlib; pathlib.Path({str(marker)!r}).write_text('x'); time.sleep(3)"
    script.write_text(f"import subprocess, sys, time\n"
                      # Its own stdout/stderr: on the wrapper's pipes, run() would wait for it to end.
                      f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], stdout=subprocess.DEVNULL, "
                      f"stderr=subprocess.DEVNULL)\n"
                      f"time.sleep(0.5)\n")
    started = time.monotonic()
    result = _run(environment, str(script))
    assert result.returncode == 0, result.stderr
    descriptor = os.open(environment / gl.CLAIM, os.O_RDONLY)
    try:
        while not marker.exists() and time.monotonic() - started < 10:
            time.sleep(0.05)
        time.sleep(0.1)
        with pytest.raises(BlockingIOError):  # The wrapper is gone; its grandchild still holds the claim.
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            pytest.fail("no claim held by the grandchild")
        while time.monotonic() - started < 15:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(0.1)
        else:
            pytest.fail("the claim was never let go")
    finally:
        os.close(descriptor)


def test_usage_is_refused_without_a_program():
    assert subprocess.run([sys.executable, "-I", "-S", str(LAUNCH), "/nowhere"], capture_output=True).returncode == 2


TALKER = r"""
import sys
print("text line")
sys.stdout.buffer.write(b"binary line\n")
sys.stdin.readline()  # Alive until the test has looked.
"""


def _plain_env(**extra) -> dict:
    environ = {key: value for key, value in os.environ.items()
               if key not in ("PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE")}
    return {**environ, **extra}


@pytest.mark.parametrize("how", ["variable", "flag", "neither", "variable-under-I"])
def test_f1_unbuffered_by_the_variable_or_u_reaches_a_pipe_before_the_child_exits_text_and_binary(tmp_path, how):
    import select
    environment = _env(tmp_path)
    script = tmp_path / "talker.py"
    script.write_text(TALKER)
    flags = {"flag": ["-u"], "variable-under-I": ["-I"]}.get(how, [])
    env = _plain_env(**({"PYTHONUNBUFFERED": "1"} if how.startswith("variable") else {}))
    process = subprocess.Popen([sys.executable, "-I", "-S", str(LAUNCH), str(environment), *flags, str(script)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    seen, deadline = b"", time.monotonic() + (20 if how in ("variable", "flag") else 3)
    try:
        while time.monotonic() < deadline and seen.count(b"\n") < 2:
            ready, _, _ = select.select([process.stdout], [], [], 0.2)
            if ready:
                seen += os.read(process.stdout.fileno(), 4096)
        alive = process.poll() is None
    finally:
        rest, _ = process.communicate(b"\n", timeout=30)
    assert alive
    if how in ("variable", "flag"):
        assert seen == b"text line\nbinary line\n" and rest == b""  # Both layers, in order, before the child exits.
    else:
        # As Python: buffered on a pipe (-I ignores the variable); at exit the text layer's held line lands after the
        # binary one, as plain python3.14 does.
        assert seen == b"" and sorted((seen + rest).splitlines()) == [b"binary line", b"text line"]


def test_f1_no_bytecode_is_written_beside_a_script_when_the_variable_is_set_and_a_child_gets_the_same(tmp_path):
    environment = _env(tmp_path)
    folder = tmp_path / "engine"
    folder.mkdir()
    (folder / "helper_a.py").write_text("A = 1\n")
    (folder / "helper_b.py").write_text("B = 1\n")
    (folder / "child.py").write_text("import helper_b\n")
    (folder / "main.py").write_text("import subprocess, sys, helper_a\n"
                                    "raise SystemExit(subprocess.run([sys.executable, sys.argv[1]]).returncode)\n")
    run = lambda env: subprocess.run([sys.executable, "-I", "-S", str(LAUNCH), str(environment),
                                      str(folder / "main.py"), str(folder / "child.py")],
                                     capture_output=True, text=True, timeout=60, env=env)
    done = run(_plain_env(PYTHONDONTWRITEBYTECODE="1"))
    assert done.returncode == 0, done.stderr
    assert not (folder / "__pycache__").exists()
    done = run(_plain_env())  # Teeth: without it, Python writes them.
    assert done.returncode == 0, done.stderr
    assert sorted(path.name.split(".")[0] for path in (folder / "__pycache__").iterdir()) == ["helper_a", "helper_b"]
