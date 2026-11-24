"""Baby step 8, fix round F17-F24 (auditor 2026-11-16): one test per fix. Real children: the stand-in uv sync and the
shutdown during the rehash (F18), a wrapped launch across an activation (F19), a release download killed mid-way
(F23)."""
from __future__ import annotations

import base64
import functools
import hashlib
import http.server
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import agent_rocko.payload_home as ph
import agent_rocko.python_environment as pe
import agent_rocko.python_environment_use as use
from tests.foundation.test_python_environment_f12_f16 import REAL_UV_EXECUTABLE, Uv
from tests.foundation.test_python_environment_use_w6 import Log, _state, _uv_calls, ar  # noqa: F401 (ar: fixture)


def _codes(log, kind="refused"):
    return [row["details"].get("code") for row in log.rows if row["event_type"].endswith("." + kind)]


# --- F17 -------------------------------------------------------------------------------------------------------------
def test_f17_a_python_group_the_lock_lacks_refuses_and_changes_no_selection_a_system_group_is_passed_over(ar, monkeypatch):
    before = use.Activation().run(_state("python.one", "system.gpu"))  # system.*: passed over, as today.
    assert before["groups"] == ["core", "python.one"]
    calls = _uv_calls(ar)
    monkeypatch.setattr(use, "_graph_python_groups", lambda: frozenset({"media.graph-python"}))
    for group in ("python.three", "media.graph-python"):  # A python.* name, and one of the graph's Python groups.
        log = Log()
        with pytest.raises(use.EnvironmentUnavailable, match=group) as raised:
            use.Activation(operation_log=log).run(_state("python.one", group))
        assert raised.value.code == "groups_unknown" and _codes(log) == ["groups_unknown"]
        assert pe.selected(ar.root)["environment"] == before["environment"] and _uv_calls(ar) == calls
    log = Log()  # The follow sees the difference and the activation refuses it the same way.
    use.Activation(operation_log=log, state=lambda: _state("python.one", "python.three")).follow()
    assert _codes(log) == ["groups_unknown"] and pe.selected(ar.root)["environment"] == before["environment"]


# --- F18 -------------------------------------------------------------------------------------------------------------
def test_f18_a_shutdown_during_the_rehash_ends_within_a_second_or_two_and_the_next_start_recovers(ar):
    reached, words = threading.Event(), []
    follow = None

    def build(*args, progress=None, **kwargs):
        def held(fact):
            progress(fact)
            if fact.get("stage") == "checking":  # The real uv child has synced; the rehash is next.
                reached.set()
                follow._stopping.wait(60)  # The shutdown arrives here.
        try:
            return pe.build(*args, progress=held, **kwargs)
        except pe.EnvironmentError_ as refusal:
            words.append(str(refusal))
            raise
    log = Log()
    follow = use.StartupFollow(lambda: use.Activation(operation_log=log, build=build,
                                                      state=lambda: _state("python.one")))
    follow.start()
    follow.serving()
    assert reached.wait(60)
    started = time.monotonic()
    assert follow.stop() == {"python_environment_follow_stopped": True}
    assert time.monotonic() - started < 2 and not follow._thread.is_alive()
    assert words == ["the environment build was cancelled while checking the environment's files"]
    assert _codes(log) == ["cancelled"] and pe.selected(ar.root) is None
    assert [path.name for path in ar.root.iterdir() if path.name.endswith(".building")]  # Left for the next round.
    log = Log()
    again = use.StartupFollow(lambda: use.Activation(operation_log=log, state=lambda: _state("python.one")))
    again.start()
    again.serving()
    again._thread.join(60)
    again.stop()
    assert pe.selected(ar.root) is not None and _codes(log, "done") == [None]
    assert not [path for path in ar.root.iterdir() if path.name.endswith(".building")]


# --- F19 -------------------------------------------------------------------------------------------------------------
def test_f19_a_launch_that_checked_the_old_selection_still_runs_after_a_new_activation(ar):
    first = ar.root / use.Activation().run(_state("python.one"))["environment"]
    argv = use.launch_argv([sys.executable, str(ar.script)])  # Checked against the first selection.
    assert str(first) in argv
    second = use.Activation().run(_state("python.one", "python.two"))["environment"]
    assert second != first.name and first.is_dir()
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60, env={"PATH": os.environ["PATH"]})
    assert done.returncode == 0, (done.returncode, done.stderr)  # Not 70: its environment is still there.
    use.Activation().run(_state("python.two"))  # The next round removes it.
    assert not first.exists()


# --- F20 -------------------------------------------------------------------------------------------------------------
def test_f20_a_bare_name_is_found_on_path_not_in_the_working_folder(tmp_path, monkeypatch):
    on_path, here = tmp_path / "on-path", tmp_path / "here"
    on_path.mkdir()
    here.mkdir()
    (on_path / "ar-python").symlink_to(sys.executable)
    (on_path / "ar-shell").symlink_to("/bin/sh")
    (here / "ar-python-here").symlink_to(sys.executable)
    monkeypatch.setattr(use, "IMAGE_PYTHON", sys.executable)
    monkeypatch.setenv("PATH", str(on_path))
    monkeypatch.chdir(here)
    assert use.image_interpreter("ar-python") is True
    assert use.image_interpreter("ar-shell") is False
    assert use.image_interpreter("ar-python-here") is False  # In the working folder, not on PATH: not started so.
    assert use.image_interpreter(str(here / "ar-python-here")) is True  # A path is a path.


def test_f20_a_bare_console_script_name_is_found_on_path_not_in_the_working_folder(tmp_path, monkeypatch):
    import sysconfig
    scripts, on_path, here = tmp_path / "scripts", tmp_path / "on-path", tmp_path / "here"
    for folder in (scripts, on_path, here):
        folder.mkdir()
    (scripts / "ar-serve").write_text("#!/bin/sh\n")
    (scripts / "ar-serve").chmod(0o755)
    (on_path / "ar-serve").symlink_to(scripts / "ar-serve")
    (here / "ar-serve-here").symlink_to(scripts / "ar-serve")
    real = sysconfig.get_path
    monkeypatch.setattr(sysconfig, "get_path", lambda name, *a, **k: str(scripts) if name == "scripts" else real(name, *a, **k))
    monkeypatch.setenv("PATH", str(on_path))
    monkeypatch.chdir(here)
    assert use.image_console_script("ar-serve") is True
    assert use.image_console_script("ar-serve-here") is False  # In the working folder, not on PATH: not started so.
    assert use.image_console_script(str(here / "ar-serve-here")) is True  # A path is a path.


# --- F21 -------------------------------------------------------------------------------------------------------------
def test_f21_a_wrong_folder_copy_is_passed_over_and_the_address_is_tried_with_one_row(tmp_path):
    body = b"the locked payload file\n" * 100
    item = ph.PayloadFile("component-pack-assets/thing.bin", hashlib.sha256(body).hexdigest(), len(body))
    folder, served = tmp_path / "folder", tmp_path / "served"
    for root, data in ((folder, b"x" * len(body)), (served, body)):  # The folder's copy: right size, wrong bytes.
        (root / "component-pack-assets").mkdir(parents=True)
        (root / "component-pack-assets/thing.bin").write_bytes(data)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(served))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        log = Log()
        home = ph.PayloadHome(tmp_path / "store", folder=folder, address=f"http://127.0.0.1:{server.server_address[1]}",
                              operation_log=log)
        assert home.fetch(item).read_bytes() == body
        rows = [(row["event_type"].rsplit(".", 1)[1], row["details"].get("reason"), row["details"].get("source"))
                for row in log.rows]
        assert rows == [("refused", "hash_differs", "folder"), ("fetched", None, "address")]
    finally:
        server.shutdown()
        server.server_close()
    alone = ph.PayloadHome(tmp_path / "store2", folder=folder, address=None)  # No address: refused as today.
    with pytest.raises(ph.PayloadRefused) as raised:
        alone.fetch(item)
    assert raised.value.reason == "hash_differs"


# --- F22 -------------------------------------------------------------------------------------------------------------
def _b64(algorithm, data):
    return base64.urlsafe_b64encode(hashlib.new(algorithm, data).digest()).rstrip(b"=").decode()


def test_f22_another_standard_algorithm_is_checked_and_rows_with_no_hash_are_counted(tmp_path):
    lib = tmp_path / "env/lib"
    (lib / "demo/__pycache__").mkdir(parents=True)
    (lib / "demo-1.0.dist-info").mkdir()
    (lib / "demo/a.py").write_bytes(b"A = 1\n")
    (lib / "demo/b.dat").write_bytes(b"data")
    (lib / "demo/__pycache__/a.cpython-314.pyc").write_bytes(b"pyc")
    hashed = _b64("sha512", b"A = 1\n")
    (lib / "demo-1.0.dist-info/RECORD").write_text(f"demo/a.py,sha512={hashed},6\ndemo/b.dat,,\n"
                                                   "demo/__pycache__/a.cpython-314.pyc,,\ndemo-1.0.dist-info/RECORD,,\n")
    expected = pe._record_digest(lib)
    assert pe.full_check(tmp_path / "env", expected) == {"checked": 1, "problems": [], "unhashed": 1}
    (lib / "demo/a.py").write_bytes(b"A = 2\n")
    assert pe.full_check(tmp_path / "env", expected)["problems"] == ["demo/a.py"]


# --- F23 -------------------------------------------------------------------------------------------------------------
CHILD = r'''
import sys, time
import agent_rocko.python_environment_use as use
from agent_rocko.payload_home import PayloadFile, PayloadHome

class Hang:
    def __init__(self, hosts):
        pass

    def download(self, url, sink, *, expected_bytes, timeout_seconds):
        sink.write(b"x" * 10)
        print("downloading", flush=True)
        time.sleep(120)

use._release_downloader = Hang
home = PayloadHome(sys.argv[1], folder=None, address=None)
use._fetch_release(home, PayloadFile(*use.UV_ARCHIVE), "https://github.com/astral-sh/uv/x.tar.gz", None)
'''


def test_f23_a_killed_release_downloads_leftover_is_removed_and_a_living_ones_is_left(tmp_path, monkeypatch):
    uv = Uv(tmp_path, monkeypatch)
    uv.store.mkdir(parents=True)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(path for path in sys.path if path)}
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(uv.store)], stdout=subprocess.PIPE, text=True, env=env)
    living = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        assert child.stdout.readline().strip() == "downloading"
        dead = [path for path in uv.store.iterdir() if path.name.startswith(f".uv-release.{child.pid}.")]
        assert len(dead) == 1
        child.send_signal(signal.SIGKILL)  # Its finally never runs.
        child.wait(30)
        assert dead[0].is_dir()
        kept = uv.store / f".uv-release.{living.pid}.1"
        kept.mkdir()
        uv.pack_cache()
        assert uv.runs(REAL_UV_EXECUTABLE(uv.environ))
        assert not dead[0].exists() and kept.is_dir()
    finally:
        for process in (child, living):
            process.kill()
            process.wait(30)
        child.stdout.close()


# --- F24 -------------------------------------------------------------------------------------------------------------
def test_f24_an_unexpected_error_is_a_refusal_with_its_row_and_the_plain_sentence(ar):
    def build(*args, **kwargs):
        raise OSError(28, "No space left on device", "/somewhere/in/the/store")
    log = Log()
    with pytest.raises(use.EnvironmentUnavailable) as raised:
        use.Activation(operation_log=log, build=build).run(_state("python.one"))
    assert raised.value.code == "failed" and str(raised.value) == "the Python environment step failed (OSError)"
    refused = [row for row in log.rows if row["event_type"].endswith(".refused")]
    assert len(refused) == 1 and refused[0]["details"] == {"code": "failed"}
    assert refused[0]["message"] == use.SENTENCES["failed"] and pe.selected(ar.root) is None


# --- F25 -------------------------------------------------------------------------------------------------------------
def test_f25_the_activation_says_in_one_row_where_uv_came_from_and_how_long_it_took(ar, tmp_path, monkeypatch):
    uv = Uv(tmp_path / "uv-home", monkeypatch)
    words = []

    def real_then_standin(environ=None, cancelled=None):  # The real uv_executable runs; the build gets the stand-in.
        REAL_UV_EXECUTABLE(uv.environ, cancelled)
        words.append(use._UV_FACTS.source)
        return ar.tmp / "uv"
    monkeypatch.setattr(use, "uv_executable", real_then_standin)
    monkeypatch.setattr(use, "_release_url", lambda digest: "https://github.com/astral-sh/uv/x.tar.gz")
    uv.pack_cache()
    log = Log()
    use.Activation(operation_log=log).run(_state("python.one"))
    rows = [row for row in log.rows if row["event_type"] == "python.environment.uv"]
    assert len(rows) == 1 and set(rows[0]["details"]) == {"source", "seconds"}
    assert rows[0]["details"]["source"] == "pack_cache" and rows[0]["details"]["seconds"] >= 0
    use.Activation().run(_state("python.one", "python.two"))  # Already unpacked here.
    uv.forget_unpacked()
    (uv.tmp / "cache/component-packs").rename(uv.tmp / "packs-aside")
    use.Activation().run(_state("python.two"))  # From the release address, into the store.
    uv.forget_unpacked()
    use.Activation().run(_state("python.one"))  # From the store.
    uv.forget_unpacked()
    uv.store_copy().unlink()
    uv.folder()
    use.Activation().run(_state("python.two"))  # From the folder.
    assert words == ["pack_cache", "unpacked", "release", "store", "folder"]
    assert set(words) <= set(use.UV_SOURCES)


# --- F26 -------------------------------------------------------------------------------------------------------------
def test_f26_a_follow_that_finds_everything_in_line_says_so_in_one_row(ar):
    receipt = use.Activation().run(_state("python.one"))
    log = Log()
    use.Activation(operation_log=log, state=lambda: _state("python.one")).follow()
    rows = [(row["event_type"].rsplit(".", 1)[1], row["details"]) for row in log.rows]
    assert rows == [("checked", {"environment": receipt["environment"][:16], "groups": 2})]
    assert "/" not in log.rows[0]["message"]
