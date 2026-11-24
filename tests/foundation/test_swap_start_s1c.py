"""Baby step 8, step 5 (the swap's first start). The environment's identity holds across a new device number (a disk
attached into the WSL machine in another order); the server's start never builds (an unusable environment starts the
server unwrapped and the follow repairs it after AR serves, with its stop); S1c: an environment carries the server
under a new Linux image only after it was checked under that image, and a new selection under the same image goes
wrapped at once. Real children: start.sh's own server-start lines in bash, the real server-start command, the
environment's real launcher and wrapper, the real follow thread and the stand-in uv of the W4-W6 tests (the same
installation fixture, carried into the children by one small patch file)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import agent_rocko.group_launch as gl
import agent_rocko.python_environment as pe
import agent_rocko.python_environment_use as use
from tests.foundation.test_python_environment_use_w6 import Log, _state, ar  # noqa: F401 (the installation fixture)

ROOT = Path(__file__).resolve().parents[2]
START = (ROOT / "packaging/linux/start.sh").read_text(encoding="utf-8")
# The fixture's installation in a child: the same lock, stand-in uv, AR-built wheel and AR site as the test's own.
PATCH = """import os, sys
from pathlib import Path
sys.path.insert(0, os.environ["STANDIN_AR_SRC"])
import agent_rocko.python_environment_use as use
_tmp = Path(os.environ["STANDIN_TMP"])
use.set_lock_path = lambda environ=None: None if os.environ.get("STANDIN_NO_LOCK") else _tmp / "lock.json"
use.uv_executable = lambda environ=None, cancelled=None: _tmp / "uv"
use.wheel_paths = lambda lock, groups: {"gamma": _tmp / "gamma-3.0-py3-none-any.whl"}
use._ar_site_packages = lambda: _tmp / "site-packages"
use.IMAGE_PYTHON = os.environ["STANDIN_PYTHON"]
"""
SERVER = """import json, os, sys
exec(open(os.environ["STANDIN_PATCH"], encoding="utf-8").read())
wrapped = os.environ.get("AR_PYTHON_ENVIRONMENT") is not None
calls = Path(os.environ["STANDIN_UV_CALLS"])
print("calls", len(calls.read_text().splitlines()) if calls.exists() else 0)  # uv runs before the server exists.
class FileLog:
    def emit(self, **row):
        with open(os.environ["STANDIN_LOG"], "a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, default=str) + "\\n")
use.configure(operation_log=FileLog())
follow = use.StartupFollow()
follow.start()
follow.serving()  # The point AR serves.
follow._thread.join(120)
print("served", "wrapped" if wrapped else "unwrapped")
"""
IMAGE = """#!/bin/sh
if [ "$3" = "-m" ] && [ "$4" = "agent_rocko.python_environment_use" ]; then
  exec {python} -B {start} "$5"
fi
shift 4
exec {python} "$@"
"""


def _calls(ar) -> int:
    path = ar.tmp / "calls.jsonl"
    return len(path.read_text().splitlines()) if path.exists() else 0


def _start(ar, image: str | None = None, **more: str) -> tuple[subprocess.CompletedProcess, int, str]:
    """start.sh's own server-start lines; returns the run, the uv calls made before the server existed, and how the
    server ran."""
    source = ar.tmp / "installed-source"
    (source / "packaging/linux").mkdir(parents=True, exist_ok=True)
    (source / "packaging/linux/run_service.py").write_text(SERVER, encoding="utf-8")
    patch = ar.tmp / "standin_patch.py"
    patch.write_text(PATCH, encoding="utf-8")
    start = ar.tmp / "standin_start.py"
    start.write_text(PATCH + "raise SystemExit(use.main(sys.argv[1:]))\n", encoding="utf-8")
    python = ar.tmp / "image-python"
    python.write_text(IMAGE.format(python=sys.executable, start=start), encoding="utf-8")
    python.chmod(0o755)
    block = START[START.index("export AR_PYTHON_ENVIRONMENT_START=1"):]
    script = ("set -Eeuo pipefail\nar_bootstrap_stage() { echo \"stage $1\" >&2; }\n"
              f"AR_PYTHON={python}\nAR_INSTALLED_SOURCE={source}\nAR_CHECKPOINT=/c.json\nAR_HOST=127.0.0.1\n"
              "AR_PORT=10190\n" + block)
    env = {"PATH": os.environ["PATH"], "AR_COMPONENT_ROOT": str(ar.tmp / "components"), "AR_PAYLOAD_HOME": "0",
           "AR_CACHE_ROOT": str(ar.tmp / "cache"), "PYTHONPATH": str(ROOT / "src"), "STANDIN_AR_SRC": str(ROOT / "src"),
           "STANDIN_LOG": str(ar.tmp / "log.jsonl"), "STANDIN_TMP": str(ar.tmp), "STANDIN_PATCH": str(patch),
           "STANDIN_PYTHON": sys.executable, "STANDIN_UV_CALLS": str(ar.tmp / "calls.jsonl")}
    if image is not None:
        env["AR_BUILD_ID"] = image  # start.sh exports it before the server's start (start.sh:227).
    env.update(more)
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=240, env=env, check=False)
    lines = done.stdout.split()
    assert done.returncode == 0 and lines[:1] == ["calls"] and lines[2:3] == ["served"], (done.stdout, done.stderr)
    return done, int(lines[1]), lines[3]


def _rows(ar) -> list[dict]:
    path = ar.tmp / "log.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _server_codes(ar) -> list[tuple[str, str | None]]:
    return [(row["details"]["code"], row["details"].get("found")) for row in _rows(ar)
            if row["event_type"] == "python.environment.server"]


def _mark(ar) -> dict | None:
    path = ar.root / use.SERVER_ATTEMPT
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _receipt_identity(folder: Path, change) -> None:
    """Rewrite the receipt's identity as change() says, and the selection record's sha256 of it, as a build would."""
    path = folder / gl.RECEIPT
    receipt = json.loads(path.read_bytes())
    change(receipt["identity"])
    data = pe._canonical(receipt)  # As the builder writes it.
    path.write_bytes(data)
    record_path = folder.parent / gl.SELECTED
    record = json.loads(record_path.read_bytes())
    record["receipt_sha256"] = hashlib.sha256(data).hexdigest()
    record_path.write_bytes(json.dumps(record).encode())


def test_a_new_device_number_still_launches_wrapped_and_a_new_inode_still_fails(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]

    def other_disk_order(identity):  # The swap's case: the runtimes disk attached as another device.
        identity["folder"][0] += 17
        identity["lib"][0] += 17
    _receipt_identity(folder, other_disk_order)
    assert gl.check(folder)["identity"] != gl.identity(folder)  # Recorded device numbers differ from today's.
    argv = use.launch_argv([sys.executable, str(ar.script), "--port", "1"])
    assert argv[4] == str(folder)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60, env={"PATH": os.environ["PATH"]})
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[:2] == [str(folder / "lib/alpha/__init__.py"), str(folder)]

    def other_folder(identity):  # A folder rebuilt or replaced on the same disk: another inode.
        identity["folder"][1] += 1
    _receipt_identity(folder, other_folder)
    with pytest.raises(gl.Unusable, match="its folder changed after it was built"):
        gl.check(folder)


def test_the_start_never_builds_the_follow_repairs_after_serving_and_says_a_restart_is_needed(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")  # Unusable.
    built = _calls(ar)
    done, before_server, ran = _start(ar)
    assert (before_server, ran) == (built, "unwrapped")  # No uv while the guardian waits for health.
    assert "AR starts without its selected Python environment: the selected Python environment can't be used" \
        in done.stderr
    assert _calls(ar) > built and not (folder / "lib/stray.py").exists() and gl.check(folder)  # Repaired after.
    kinds = [row["event_type"] for row in _rows(ar)]
    assert kinds.index("python.environment.repair") < kinds.index("python.environment.restart")
    assert _start(ar)[1:] == (_calls(ar), "wrapped")  # The restart it asked for runs through the environment.


def test_the_follow_s_repair_ends_when_ar_stops(ar, monkeypatch):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")
    built = _calls(ar)
    monkeypatch.setenv("STANDIN_UV_HANG", "30")
    follow = use.StartupFollow(lambda: use.Activation())
    follow.start()
    follow.serving()
    deadline = time.monotonic() + 30
    while _calls(ar) == built:  # The repair's uv runs.
        assert time.monotonic() < deadline
        time.sleep(0.05)
    stopped = []
    stopper = threading.Thread(target=lambda: stopped.append(follow.stop()), daemon=True)
    began = time.monotonic()
    stopper.start()
    stopper.join(15)
    assert stopped == [{"python_environment_follow_stopped": True}] and time.monotonic() - began < 15


def test_s1c_a_new_image_starts_unwrapped_is_checked_under_it_then_the_next_start_is_wrapped(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    done, _, ran = _start(ar, image="build-" + "a" * 64)  # First use: no image recorded yet (today's installation).
    assert ran == "unwrapped" and "the Linux image is new" in done.stderr
    assert _server_codes(ar) == [("server_new_image", None), ("server_image_checked", "in_order")]
    assert _mark(ar) == {"environment": folder.name, "attempt": False, "failures": 1, "retry": True}
    assert _start(ar, image="build-" + "a" * 64)[2] == "wrapped" and _mark(ar) is None
    assert _start(ar, image="build-" + "a" * 64)[2] == "wrapped"  # A restart: the same image.
    done, _, ran = _start(ar, image="build-" + "b" * 64)  # The swap: a new image, the same disk and selection.
    assert ran == "unwrapped" and "the Linux image is new" in done.stderr
    assert _start(ar, image="build-" + "b" * 64)[2] == "wrapped"
    assert _server_codes(ar)[-2:] == [("server_new_image", None), ("server_image_checked", "in_order")]


def test_s1c_a_new_selection_under_the_same_image_goes_wrapped_at_once(ar):
    image = "build-" + "c" * 64
    assert _start(ar, image=image)[2] == "unwrapped"  # Nothing selected: nothing to check under this image.
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]  # A component install.
    assert _start(ar, image=image)[2] == "wrapped"  # Its restart: through the environment at once, as today.
    assert _server_codes(ar) == [] and folder.is_dir()
    use.Activation().run(_state("python.one", "python.two"))  # Another install: a new selection.
    assert _start(ar, image=image)[2] == "wrapped"
    assert _server_codes(ar) == []


def _damage(folder: Path) -> None:
    """Changed bytes under unchanged names (a new file put in place): the identity check passes, the full check does
    not, and uv's cache (linked files) is left as it was."""
    target = folder / "lib/alpha/__init__.py"
    spare = target.with_name("spare.tmp")
    spare.write_bytes(b"VALUE = 2\n")
    os.replace(spare, target)


def _write_mark(ar, folder: Path) -> None:
    """The mark after one wrapped start that did not serve, already counted: S1b's one failure, no retry."""
    (ar.root / use.SERVER_ATTEMPT).write_text(json.dumps(
        {"environment": folder.name, "attempt": False, "failures": 1, "retry": False}), encoding="utf-8")


def test_fix1_a_full_check_that_finds_changed_bytes_rebuilds_before_the_environment_carries_the_server(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    _damage(folder)
    gl.check(folder)  # The cheap check passes: only the full check sees it.
    _write_mark(ar, folder)
    assert _start(ar)[2] == "unwrapped"
    assert (folder / "lib/alpha/__init__.py").read_bytes() == b"VALUE = 1\n"  # Built again, not reused.
    assert pe.full_check(folder)["problems"] == []
    assert _server_codes(ar) == [("server_checked", "repaired")]
    assert _mark(ar) == {"environment": folder.name, "attempt": False, "failures": 1, "retry": True}
    assert _start(ar)[2] == "wrapped"


def test_fix2_the_image_is_noted_only_for_the_selection_that_was_checked(ar, monkeypatch):
    monkeypatch.setenv("AR_BUILD_ID", "build-" + "d" * 64)
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    _write_mark(ar, folder)
    changed = []

    def during_the_check():  # An install selects another environment while the full check reads files.
        if not changed:
            changed.append(use.Activation().run(_state("python.one", "python.two"))["environment"])
        return False

    use.check_server(use.Activation(), cancelled=during_the_check)
    assert changed and changed[0] != folder.name
    assert use._checked_image(None) is None  # Not noted: the next start under this image checks once more.


def test_fix3_a_cancelled_repair_after_the_check_changes_nothing(ar, monkeypatch):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    _damage(folder)
    _write_mark(ar, folder)
    before, built, log = _mark(ar), _calls(ar), Log()
    monkeypatch.setenv("STANDIN_UV_HANG", "30")
    stop = threading.Event()
    check = threading.Thread(target=use.check_server, args=(use.Activation(operation_log=log),),
                             kwargs={"cancelled": stop.is_set}, daemon=True)
    check.start()
    deadline = time.monotonic() + 30
    while _calls(ar) == built:  # The repair's uv runs.
        assert time.monotonic() < deadline
        time.sleep(0.05)
    stop.set()  # AR stops.
    check.join(15)
    assert not check.is_alive()
    assert _mark(ar) == before  # Not counted as a failed repair: AR is not left unwrapped for good.
    assert not [row for row in log.rows if row["event_type"] == "python.environment.server"]


def test_fix4_no_restart_without_a_repair_that_worked(ar):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    (folder / "lib/stray.py").write_text("")
    assert _start(ar, STANDIN_NO_LOCK="1")[2] == "unwrapped"  # The repair returns without building (no set lock).
    rows = _rows(ar)
    assert "python.environment.restart" not in [row["event_type"] for row in rows]
    assert [row["details"]["code"] for row in rows if row["event_type"] == "python.environment.refused"] == [
        "unusable_after_repair"]


def test_fix5_the_small_readers_read_at_most_4096_bytes(ar):
    ar.root.mkdir(parents=True, exist_ok=True)
    for path, read in ((ar.root / use.SERVER_ATTEMPT, lambda: use._server_attempt(None)),
                       (ar.root / use.SERVER_IMAGE, lambda: use._checked_image(None))):
        os.mkfifo(path)  # A writer that never closes: reading the whole file would wait for it.
        release = threading.Event()

        def writer():
            with open(path, "wb") as stream:
                stream.write(b"x" * 8192)
                stream.flush()
                release.wait(30)

        feeding = threading.Thread(target=writer, daemon=True)
        feeding.start()
        got = []
        reading = threading.Thread(target=lambda: got.append(read()), daemon=True)
        reading.start()
        reading.join(10)
        waited = reading.is_alive()
        release.set()
        feeding.join(10)
        reading.join(10)
        assert not waited and got == [None], path.name
        path.unlink()
