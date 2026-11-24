"""Baby step 8, fix round F12-F16 on the Python environments.

F12: uv comes one copy, one way: the payload home's store or folder, else the packs' cached copy (read in place), else
the address the pack locks name (fetched with the packs' transport into the payload store); nothing is fetched when a
good copy exists. Each source ends in a real child: the unpacked stand-in uv runs.
F13: once after AR serves, the selection follows the installed components; a shutdown cancels it with a real uv child
running; a failure is told once and launches stay as they were.
F14: environments nothing selects or holds are removed after an activation and once after AR serves; one held by a
real child through the wrapper is left for the next round.
F16: the set lock covers every group the graph assembles into the image (skipped where the lock is not placed: its
presence is the switch)."""
from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

import agent_rocko.group_launch as gl
import agent_rocko.python_environment as pe
import agent_rocko.python_environment_use as use
from tests.foundation.test_python_environment_use_w6 import Log, _state, _uv_calls, ar  # noqa: F401 (ar: fixture)

REAL_UV_EXECUTABLE = use.uv_executable
RELEASE = "https://github.com/astral-sh/uv/releases/download/0.12.10/uv-x86_64-unknown-linux-gnu.tar.gz"


# --- F12 ---------------------------------------------------------------------------------------------------------------
class Uv:
    """A stand-in uv archive with the locked member name, put in place as UV_ARCHIVE."""

    def __init__(self, tmp_path, monkeypatch):
        self.binary = b'#!/bin/sh\necho uv-standin "$@"\n'
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
            member = tarfile.TarInfo(use.UV_MEMBER)
            member.size, member.mode = len(self.binary), 0o755
            bundle.addfile(member, io.BytesIO(self.binary))
        self.archive = buffer.getvalue()
        self.digest = hashlib.sha256(self.archive).hexdigest()
        monkeypatch.setattr(use, "UV_ARCHIVE", (use.UV_ARCHIVE[0], self.digest, len(self.archive)))
        self.environ = {"AR_COMPONENT_ROOT": str(tmp_path / "components"), "AR_CACHE_ROOT": str(tmp_path / "cache"),
                        "PATH": os.environ.get("PATH", "")}
        self.store = tmp_path / "cache/artifacts"
        self.downloads = []
        self.tmp = tmp_path

        test = self

        class Downloader:
            def __init__(self, hosts):
                self.hosts = list(hosts)

            def download(self, url, sink, *, expected_bytes, timeout_seconds):
                test.downloads.append((url, self.hosts))
                sink.write(test.served)

        self.served = self.archive
        monkeypatch.setattr(use, "_release_downloader", Downloader)

    def folder(self, data=None):
        folder = self.tmp / "payload/component-pack-assets"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "uv-x86_64-unknown-linux-gnu.tar.gz").write_bytes(self.archive if data is None else data)
        self.environ["AR_PAYLOAD_FOLDER"] = str(self.tmp / "payload")

    def pack_cache(self):
        path = self.tmp / "cache/component-packs/sha256" / self.digest[:2] / self.digest
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.archive)
        return path

    def store_copy(self):
        return self.store / "sha256" / self.digest / "uv-x86_64-unknown-linux-gnu.tar.gz"

    def runs(self, uv):
        done = subprocess.run([str(uv), "--version"], capture_output=True, text=True, timeout=30)
        return done.returncode == 0 and done.stdout == "uv-standin --version\n"

    def forget_unpacked(self):
        import shutil
        shutil.rmtree(Path(self.environ["AR_COMPONENT_ROOT"]) / use.TOOLS)


def test_f12_the_payload_home_comes_first_and_nothing_is_fetched_when_it_has_a_good_copy(tmp_path, monkeypatch):
    uv = Uv(tmp_path, monkeypatch)
    uv.folder()
    packed = uv.pack_cache()
    binary = REAL_UV_EXECUTABLE(uv.environ)
    assert uv.runs(binary) and uv.downloads == []
    assert uv.store_copy().read_bytes() == uv.archive  # The folder copy was hashed into the store.
    uv.forget_unpacked()
    (tmp_path / "payload/component-pack-assets/uv-x86_64-unknown-linux-gnu.tar.gz").unlink()
    assert uv.runs(REAL_UV_EXECUTABLE(uv.environ)) and uv.downloads == []  # From the store.
    assert packed.read_bytes() == uv.archive


def test_f12_the_packs_cached_copy_is_read_in_place_before_any_fetch(tmp_path, monkeypatch):
    uv = Uv(tmp_path, monkeypatch)
    uv.pack_cache()
    monkeypatch.setattr(use, "_release_url", lambda digest: pytest.fail("no fetch while the packs hold a good copy"))
    assert uv.runs(REAL_UV_EXECUTABLE(uv.environ))
    assert uv.downloads == [] and not uv.store_copy().exists()  # One copy: read in place, not copied.


def test_f12_otherwise_the_pack_locks_address_is_fetched_once_into_the_store(tmp_path, monkeypatch):
    uv = Uv(tmp_path, monkeypatch)
    monkeypatch.setattr(use, "_release_url", lambda digest: RELEASE if digest == uv.digest else None)
    assert uv.runs(REAL_UV_EXECUTABLE(uv.environ))
    assert uv.downloads == [(RELEASE, ["github.com", "release-assets.githubusercontent.com"])]
    assert uv.store_copy().read_bytes() == uv.archive
    assert not [path for path in uv.store.iterdir() if path.name.startswith(".uv-release")]  # Staging removed.
    uv.forget_unpacked()
    assert uv.runs(REAL_UV_EXECUTABLE(uv.environ)) and len(uv.downloads) == 1  # The store copy: no second fetch.


def test_f12b_a_payload_address_that_serves_the_file_comes_before_the_release_address(tmp_path, monkeypatch):
    import functools
    import http.server
    import threading
    uv = Uv(tmp_path, monkeypatch)
    served = tmp_path / "served" / use.UV_ARCHIVE[0]
    served.parent.mkdir(parents=True)
    served.write_bytes(uv.archive)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path / "served"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        uv.environ["AR_PAYLOAD_ADDRESS"] = f"http://127.0.0.1:{server.server_address[1]}"
        monkeypatch.setattr(use, "_release_url", lambda digest: pytest.fail("the release address is never called"))
        assert uv.runs(REAL_UV_EXECUTABLE(uv.environ)) and uv.downloads == []
        assert uv.store_copy().read_bytes() == uv.archive
    finally:
        server.shutdown()
        server.server_close()


def test_f12_a_wrong_copy_is_passed_over_and_a_wrong_download_is_never_stored(tmp_path, monkeypatch):
    uv = Uv(tmp_path, monkeypatch)
    uv.folder(data=b"x" * len(uv.archive))  # Right size, wrong bytes.
    uv.pack_cache()
    assert uv.runs(REAL_UV_EXECUTABLE(uv.environ)) and uv.downloads == []
    other = Uv(tmp_path / "other", monkeypatch)
    other.served = b"y" * len(other.archive)
    monkeypatch.setattr(use, "_release_url", lambda digest: RELEASE)
    with pytest.raises(use.EnvironmentUnavailable, match="is not on this installation and could not be fetched") as info:
        REAL_UV_EXECUTABLE(other.environ)
    assert info.value.code == "uv_absent" and "/" not in str(info.value) and not other.store_copy().exists()


def test_f12_the_release_address_is_the_one_the_pack_locks_name():
    assert use._release_url(use.UV_ARCHIVE[1]) == RELEASE
    assert use._release_url("e" * 64) is None  # No address is invented.


# --- F13 ---------------------------------------------------------------------------------------------------------------
def _follower(log, state, **kwargs):
    return use.StartupFollow(lambda: use.Activation(operation_log=log, state=lambda: state()), **kwargs)


def _events(log):
    return [row["event_type"].rsplit(".", 1)[1] for row in log.rows]


def test_f13_after_ar_serves_an_installation_with_components_and_no_selection_gets_one(ar):
    log = Log()
    follow = _follower(log, lambda: _state("python.one"))
    follow.start()
    time.sleep(0.5)
    assert pe.selected(ar.root) is None and _uv_calls(ar) == 0  # Nothing before AR serves.
    follow.serving()
    follow._thread.join(60)
    assert pe.selected(ar.root)["groups"] == ["core", "python.one"]
    assert _events(log)[:2] == ["follow", "start"] and "done" in _events(log)
    assert follow.stop() == {"python_environment_follow_stopped": True}


def test_f13_when_the_selection_matches_the_installed_state_nothing_is_built(ar):
    use.Activation().run(_state("python.one"))
    calls, log = _uv_calls(ar), Log()
    follow = _follower(log, lambda: _state("python.one"))
    follow.start()
    follow.serving()
    follow._thread.join(60)
    assert _uv_calls(ar) == calls and "follow" not in _events(log)
    follow.stop()


def test_f13_other_groups_or_another_lock_differ_and_are_followed(ar):
    first = use.Activation().run(_state("python.one"))["environment"]
    log = Log()
    use.Activation(operation_log=log, state=lambda: _state("python.one", "python.two")).follow()
    assert pe.selected(ar.root)["groups"] == ["core", "python.one", "python.two"]
    record = ar.root / pe.SELECTED
    other = json.loads(record.read_text())
    record.write_text(json.dumps({**other, "lock": "another-lock"}))  # A selection made under another lock.
    log = Log()
    use.Activation(operation_log=log, state=lambda: _state("python.one", "python.two")).follow()
    assert "follow" in _events(log) and json.loads(record.read_text())["lock"] == other["lock"]
    assert first != other["environment"]


def test_f13_a_shutdown_cancels_it_cleanly_and_launches_stay_as_they_were(ar, monkeypatch):
    monkeypatch.setenv("STANDIN_UV_HANG", "60")
    log = Log()
    follow = _follower(log, lambda: _state("python.one"))  # F18: stop() waits for the end, with no timer.
    follow.start()
    follow.serving()
    deadline = time.monotonic() + 30
    while _uv_calls(ar) == 0 and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _uv_calls(ar) == 1  # A real uv child is running.
    started = time.monotonic()
    assert follow.stop() == {"python_environment_follow_stopped": True}
    assert time.monotonic() - started < 20 and not follow._thread.is_alive()
    assert pe.selected(ar.root) is None
    argv = [sys.executable, str(ar.script)]
    assert use.launch_argv(argv) == argv
    refused = [row for row in log.rows if row["event_type"].endswith(".refused")]
    assert len(refused) == 1 and refused[0]["details"]["code"] == "cancelled"
    # A cancelled build's .building folder is removed by the next build or collect, under the build lock.


def test_f13_a_failure_is_told_once_and_launches_stay_as_they_were(ar, monkeypatch):
    monkeypatch.setenv("STANDIN_UV_FAIL", "1")
    log = Log()
    follow = _follower(log, lambda: _state("python.one"))
    follow.start()
    follow.serving()
    follow._thread.join(60)
    refused = [row for row in log.rows if row["event_type"].endswith(".refused")]
    assert len(refused) == 1 and refused[0]["details"]["code"] == "uv_failed"
    argv = [sys.executable, str(ar.script)]
    assert pe.selected(ar.root) is None and use.launch_argv(argv) == argv
    follow.stop()


def test_f13_a_stop_before_ar_serves_runs_nothing(ar):
    log = Log()
    follow = _follower(log, lambda: _state("python.one"))
    follow.start()
    follow.stop()
    assert not follow._thread.is_alive() and log.rows == [] and _uv_calls(ar) == 0


def test_f13_without_the_set_lock_nothing_happens(ar, monkeypatch):
    monkeypatch.setattr(use, "set_lock_path", lambda environ=None: None)
    log = Log()
    use.Activation(operation_log=log, state=lambda: _state("python.one")).follow()
    assert log.rows == [] and not ar.root.exists()


# --- F14 ---------------------------------------------------------------------------------------------------------------
def test_f14_after_an_activation_environments_nothing_selects_or_holds_are_removed_with_one_row(ar):
    first = ar.root / use.Activation().run(_state("python.one"))["environment"]
    second = ar.root / use.Activation().run(_state("python.one", "python.two"))["environment"]
    assert first.is_dir() and second.is_dir()  # F19: the environment an activation replaced waits for the next round.
    log = Log()
    third = ar.root / use.Activation(operation_log=log).run(_state("python.two"))["environment"]
    assert third.is_dir() and second.is_dir() and not first.exists()
    rows = [row for row in log.rows if row["event_type"].endswith(".collect")]
    assert len(rows) == 1 and rows[0]["details"]["removed"] == 1 and rows[0]["details"]["bytes_given_back"] >= 0


def test_f14_an_environment_in_use_is_left_for_the_next_round_which_comes_after_ar_serves(ar):
    first = ar.root / use.Activation().run(_state("python.one"))["environment"]
    child = subprocess.Popen(use.launch_argv([sys.executable, "-c", "import time; time.sleep(60)"]),
                             env={"PATH": os.environ["PATH"]})
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:  # The wrapper takes the claim first.
            probe = os.open(first / gl.CLAIM, os.O_RDONLY)
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                break
            finally:
                os.close(probe)
            time.sleep(0.1)
        log = Log()
        use.Activation(operation_log=log).run(_state("python.one", "python.two"))
        assert first.is_dir() and not [row for row in log.rows if row["event_type"].endswith(".collect")]
    finally:
        child.kill()
        child.wait(30)
    log = Log()
    follow = _follower(log, lambda: _state("python.one", "python.two"))
    follow.start()
    follow.serving()
    follow._thread.join(60)
    rows = [row for row in log.rows if row["event_type"].endswith(".collect")]
    assert not first.exists() and len(rows) == 1 and rows[0]["details"]["removed"] == 1
    follow.stop()


# --- F16 ---------------------------------------------------------------------------------------------------------------
def test_f16_the_set_lock_covers_every_group_the_graph_assembles_into_the_image():
    from agent_rocko.shared_dependency_graph import SharedPythonGraph
    lock_path = use.set_lock_path()
    if lock_path is None:
        pytest.skip("the Python set lock is not on this installation (its presence is the switch)")
    lock = json.loads(lock_path.read_bytes())
    graph = SharedPythonGraph()
    assert set(lock["groups"]) == {pe.CORE_GROUP, *graph.groups}
    packages = {row["name"]: row for row in lock["packages"]}
    for group_id, group in graph.groups.items():
        for row in group.get("wheel_inputs", ()):
            name = row["package"].lower().replace("_", "-").replace(".", "-")
            assert packages[name]["sha256"] == row["sha256"], (group_id, name)


# --- F15 ---------------------------------------------------------------------------------------------------------------
def test_f15_the_image_interpreter_is_judged_resolved(tmp_path, monkeypatch):
    image = tmp_path / "bin/python3.14"
    image.parent.mkdir()
    image.write_text("")
    (tmp_path / "python3").symlink_to(image)
    monkeypatch.setattr(use, "IMAGE_PYTHON", str(image))
    assert use.image_interpreter(str(image)) and use.image_interpreter(str(tmp_path / "python3"))
    assert not use.image_interpreter(str(tmp_path / "runtime/bin/python3.14"))


def test_f15_a_foreign_interpreter_runs_as_given_even_with_a_usable_selection(ar, tmp_path):
    folder = ar.root / use.Activation().run(_state("python.one"))["environment"]
    foreign = [str(tmp_path / "runtime/bin/python3.14"), str(ar.script)]
    assert use.launch_argv(foreign) == foreign
    assert use.launch_argv([sys.executable, str(ar.script)])[:5] == [
        sys.executable, "-I", "-S", str(Path(gl.__file__).resolve()), str(folder)]
    isolated_vllm = [str(tmp_path / "runtime/bin/vllm"), "serve", "m"]
    assert use.launch_argv(isolated_vllm, module=use.VLLM_MODULE) == isolated_vllm


def test_f13_the_follow_up_is_a_shutdown_participant_the_coordinator_accepts():
    from agent_rocko.distro_containment import _ID, _bounded_participant_result
    follow = use.StartupFollow()
    assert _ID.fullmatch(follow.participant_id)
    assert _bounded_participant_result(follow.stop()) == {"python_environment_follow_stopped": True}


# --- F16 build: RECORD is CSV ------------------------------------------------------------------------------------------
def test_f16_the_record_check_reads_record_as_csv_so_a_name_with_a_comma_is_checked(tmp_path):
    import base64
    lib = tmp_path / "env/lib"
    (lib / "pkg").mkdir(parents=True)
    (lib / "demo-1.0.dist-info").mkdir()
    body = b'{"E": 1}'
    (lib / "pkg/E=1,N=14336.json").write_bytes(body)
    digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b"=").decode()
    (lib / "demo-1.0.dist-info/RECORD").write_text(f'"pkg/E=1,N=14336.json",sha256={digest},{len(body)}\n'
                                                   "demo-1.0.dist-info/RECORD,,\n")
    expected = pe._record_digest(lib)
    assert pe.full_check(tmp_path / "env", expected=expected)["problems"] == []
    (lib / "pkg/E=1,N=14336.json").write_bytes(b'{"E": 2}')
    assert pe.full_check(tmp_path / "env", expected=expected)["problems"] == ["pkg/E=1,N=14336.json"]


# --- F16 build: RECORD exceptions anchored in the lock (auditor's rule, 2026-11-16) ------------------------------------
from tests.foundation import test_python_environment_w4 as w4  # noqa: E402
from tests.foundation.test_python_environment_w4 import world  # noqa: E402,F401 (fixture)

_RIGHT = 'digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b"=").decode()'
_WRONG = ('digest = base64.urlsafe_b64encode(hashlib.sha256(b"WRONG" if name in os.environ.get("STANDIN_UV_BAD_RECORD",'
          ' "").split(",") else body).digest()).rstrip(b"=").decode()')


def _bad_record_uv(world, monkeypatch):
    """The stand-in uv, but alpha ships a RECORD line naming other bytes than it installs (as pynvvideocodec 2.0.4)."""
    assert w4.UV.count(_RIGHT) == 1
    (world.tmp / "uv").write_text(w4.UV.replace(_RIGHT, _WRONG).format(python=sys.executable))
    monkeypatch.setenv("STANDIN_UV_BAD_RECORD", "alpha")


def _lock_with(world, name, entries=None, version=None):
    path = w4._lock(world.tmp / name)
    lock = json.loads(path.read_text())
    if entries is not None:
        row = next(row for row in lock["packages"] if row["name"] == "alpha")
        row["version"] = version or row["version"]
        row["record_exceptions"] = entries
    path.write_text(json.dumps(lock))
    return path


_ALPHA = "alpha/__init__.py"
_REAL = hashlib.sha256(b"VALUE = 1\n").hexdigest()


def test_f16_a_wheel_with_a_wrong_record_line_builds_with_its_lock_entry_and_the_receipt_keeps_it(world, monkeypatch):
    _bad_record_uv(world, monkeypatch)
    receipt = world.build(["python.one"], lock=_lock_with(world, "lock.json", {_ALPHA: _REAL}))
    assert receipt["record_exceptions"] == {"alpha": {"version": "1.0", "files": {_ALPHA: _REAL}}}
    folder = world.root / receipt["environment"]
    assert pe.full_check(folder)["problems"] == []  # Later checks judge against the receipt.
    installed = folder / "lib" / _ALPHA
    installed.unlink()
    installed.write_bytes(b"VALUE = 2\n")
    assert pe.full_check(folder)["problems"] == [_ALPHA]


def test_f16_the_same_wheel_without_an_entry_is_refused(world, monkeypatch):
    _bad_record_uv(world, monkeypatch)
    with pytest.raises(pe.EnvironmentError_, match="1 files differ") as raised:
        world.build(["python.one"], lock=_lock_with(world, "lock.json"))
    assert raised.value.code == "record_mismatch"


def test_f16_an_entry_whose_hash_or_version_is_not_the_installed_one_is_refused(world, monkeypatch):
    _bad_record_uv(world, monkeypatch)
    other = hashlib.sha256(b"VALUE = 2\n").hexdigest()
    for name, lock in (("bytes.json", _lock_with(world, "bytes.json", {_ALPHA: other})),
                       ("version.json", _lock_with(world, "version.json", {_ALPHA: _REAL}, version="1.1"))):
        with pytest.raises(pe.EnvironmentError_, match="1 files differ"):
            world.build(["python.one"], lock=lock)


# --- F16 build: the compile tool writes the entries --------------------------------------------------------------------
import importlib.util  # noqa: E402
import zipfile  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "ar_set_lock_f16", Path(__file__).resolve().parents[2] / "packaging/linux/compile_python_set_lock.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


def _wheel(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    return buffer.getvalue()


def _installed(tmp_path, body):
    import base64
    lib = tmp_path / "lib"
    (lib / "demo").mkdir(parents=True)
    (lib / "demo-1.0.dist-info").mkdir()
    (lib / "demo/core.so").write_bytes(body)
    wrong = base64.urlsafe_b64encode(hashlib.sha256(b"what RECORD says").digest()).rstrip(b"=").decode()
    (lib / "demo-1.0.dist-info/RECORD").write_text(f"demo/core.so,sha256={wrong},16\ndemo-1.0.dist-info/RECORD,,\n")
    (lib / "demo-1.0.dist-info/WHEEL").write_text("Wheel-Version: 1.0\nTag: cp314-cp314-manylinux_2_28_x86_64\n")
    return lib


def test_f16_the_tool_writes_an_entry_only_when_the_installed_bytes_are_the_pinned_wheels(tmp_path):
    wheel = _wheel({"demo/core.so": b"real bytes"})
    asked = []

    def fetch(row, tags):
        asked.append(sorted(tags))
        return wheel
    lock = {"packages": [{"name": "demo", "version": "1.0", "hashes": [hashlib.sha256(wheel).hexdigest()]}]}
    facts = tool.record_exceptions(lock, _installed(tmp_path / "a", b"real bytes"), tmp_path, fetch)
    assert facts == [{"file": "demo/core.so", "distribution": "demo-1.0.dist-info", "entry": True}]
    assert lock["packages"][0]["record_exceptions"] == {"demo/core.so": hashlib.sha256(b"real bytes").hexdigest()}
    assert asked == [["cp314-cp314-manylinux_2_28_x86_64"]]
    lock = {"packages": [{"name": "demo", "version": "1.0", "hashes": [hashlib.sha256(wheel).hexdigest()]}]}
    facts = tool.record_exceptions(lock, _installed(tmp_path / "b", b"changed in place"), tmp_path, fetch)
    assert facts == [{"file": "demo/core.so", "entry": False, "why": "the installed bytes differ from the pinned wheel's"}]
    assert "record_exceptions" not in lock["packages"][0]
    lock = {"packages": [{"name": "demo", "version": "1.0", "hashes": ["0" * 64]}]}  # A wheel the lock does not pin.
    facts = tool.record_exceptions(lock, _installed(tmp_path / "c", b"real bytes"), tmp_path, fetch)
    assert facts[0]["entry"] is False and facts[0]["why"] == "the fetched wheel is not one the lock pins"


def test_f16_the_index_fetch_takes_the_pinned_file_for_the_installed_tags():
    pinned = {"cp310-cp310-manylinux_2_28_aarch64": "a" * 64, "cp314-cp314-manylinux_2_28_x86_64": "b" * 64}
    files = [{"filename": f"demo-1.0-{tag}.whl", "url": f"https://files.example/{tag}", "hashes": {"sha256": digest}}
             for tag, digest in pinned.items()]
    opened = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout):
        url = getattr(request, "full_url", request)
        opened.append(url)
        return Response(json.dumps({"files": files}).encode() if url.endswith("/demo/") else url.encode())
    fetch = tool.index_fetcher("https://index.example/simple", opener=opener)
    row = {"name": "demo", "hashes": list(pinned.values())}
    assert fetch(row, {"cp314-cp314-manylinux_2_28_x86_64"}) == b"https://files.example/cp314-cp314-manylinux_2_28_x86_64"
    assert fetch(row, {"cp313-cp313-win_amd64"}) is None
