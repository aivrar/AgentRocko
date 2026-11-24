"""Baby step 8 (W4): the environment builder's state machine. uv is a stand-in script (it writes each requirement as a
package with a dist-info RECORD into its cache and hard-links it into --target, prints one line per package, records
its calls, and can be told to fail, to copy instead of linking, or to hang silently); the real uv is proven in proof 1.
AR's own distribution is a stand-in installed tree with a RECORD."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

import agent_rocko.group_launch as gl
import agent_rocko.python_environment as pe

UV = r'''#!{python}
import base64, hashlib, json, os, sys, time
args = sys.argv[1:]
with open(os.environ["STANDIN_UV_CALLS"], "a") as calls:
    calls.write(json.dumps(args) + "\n")
with open(os.environ["STANDIN_UV_CALLS"] + ".env", "w") as seen:
    json.dump({{key: value for key, value in os.environ.items() if key.startswith(("UV_", "PIP_"))}}, seen)
if os.environ.get("STANDIN_UV_FAIL"):
    sys.exit(2)
if os.environ.get("STANDIN_UV_HANG"):
    time.sleep(float(os.environ["STANDIN_UV_HANG"]))
target = args[args.index("--target") + 1]
cache = os.environ["UV_CACHE_DIR"]
copy = bool(os.environ.get("STANDIN_UV_COPY"))


def place(relative, body):
    destination = os.path.join(target, relative)
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if copy:
        with open(destination, "wb") as stream:
            stream.write(body)
        return
    kept = os.path.join(cache, hashlib.sha256(relative.encode() + body).hexdigest())
    if not os.path.exists(kept):
        with open(kept, "wb") as stream:
            stream.write(body)
    os.link(kept, destination)


for line in open(args[-1]):
    head = line.split(" --hash", 1)[0].strip()
    name = (os.path.basename(head).split("-")[0] if head.endswith(".whl") else head.split("==")[0]).replace("-", "_")
    body = b"VALUE = 1\n"
    place(f"{{name}}/__init__.py", body)
    digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b"=").decode()
    place(f"{{name}}-1.0.dist-info/RECORD",
          f"{{name}}/__init__.py,sha256={{digest}},{{len(body)}}\n{{name}}-1.0.dist-info/RECORD,,\n".encode())
    print(f"Installed {{name}}", flush=True)
'''


def _lock(path: Path, extra: str = "", python: str | None = None) -> Path:
    lock = {"schema": 1, "note": extra, "python": python or pe.python_identity(Path(sys.executable)),
            "packages": [{"name": "alpha", "version": "1.0", "hashes": ["a" * 64, "b" * 64]},
                         {"name": "beta", "version": "2.0", "hashes": ["c" * 64]},
                         {"name": "gamma", "version": "3.0", "wheel": "gamma-3.0-py3-none-any.whl", "sha256": "d" * 64}],
            "groups": {"core": ["alpha"], "python.one": ["alpha", "beta"], "python.two": ["alpha", "gamma"]}}
    path.write_text(json.dumps(lock))
    return path


def _ar_site(tmp_path: Path) -> Path:
    site = tmp_path / "site-packages"
    for package in ("agent_rocko", "vme_core", "audiogen"):
        (site / package).mkdir(parents=True)
        (site / package / "__init__.py").write_text("")
    info = site / "agent_rocko-0.1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: agent-rocko\nVersion: 0.1.0\n")
    (info / "RECORD").write_text("agent_rocko/__init__.py,,\nvme_core/__init__.py,,\naudiogen/__init__.py,,\n"
                                 "agent_rocko-0.1.0.dist-info/METADATA,,\n../../../bin/agent-rocko,,\n"
                                 "../../../share/agent_rocko_config/x.json,,\n")
    return site


@pytest.fixture
def world(tmp_path, monkeypatch):
    uv = tmp_path / "uv"
    uv.write_text(UV.format(python=sys.executable))
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR)
    calls = tmp_path / "calls.jsonl"
    monkeypatch.setenv("STANDIN_UV_CALLS", str(calls))
    for name in ("STANDIN_UV_FAIL", "STANDIN_UV_COPY", "STANDIN_UV_HANG"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "envs"
    site = _ar_site(tmp_path)

    def build(groups, lock=None, **kw):
        return pe.build(root, lock or _lock(tmp_path / "lock.json"), groups, uv=uv, python=Path(sys.executable),
                        wheel_dir=tmp_path / "wheels", ar_site_packages=site, cache_dir=tmp_path / "uvcache", **kw)

    def uv_calls():
        return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
    return type("World", (), {"root": root, "build": staticmethod(build), "calls": staticmethod(uv_calls),
                              "tmp": tmp_path, "site": site})


def test_a_build_lands_whole_under_its_selection_name_with_receipt_view_claim_and_sitecustomize(world):
    lines = []
    receipt = world.build(["python.two"], progress=lines.append)
    folder = world.root / receipt["environment"]
    assert receipt["reused"] is False and receipt["groups"] == ["core", "python.two"]
    assert sorted(path.name for path in world.root.iterdir()) == [".build.lock", receipt["environment"]]
    assert gl.check(folder)["identity"] == gl.identity(folder)
    requirements = (folder / "requirements.txt").read_text().splitlines()
    assert requirements == [f"alpha==1.0 --hash=sha256:{'a' * 64} --hash=sha256:{'b' * 64}",
                            f"{world.tmp / 'wheels/gamma-3.0-py3-none-any.whl'} --hash=sha256:{'d' * 64}"]
    command = world.calls()[0]
    assert command[:4] == ["pip", "sync", "--require-hashes", "--no-config"]
    assert command[command.index("--link-mode") + 1] == "hardlink" and "--compile-bytecode" in command
    assert receipt["view"] == ["agent_rocko", "agent_rocko-0.1.0.dist-info", "audiogen", "vme_core"]
    assert all((folder / "view" / name).is_symlink() for name in receipt["view"])
    assert (folder / "view/vme_core").resolve() == world.site / "vme_core"
    assert (folder / "lib/sitecustomize.py").read_text() == pe.SITECUSTOMIZE and (folder / gl.CLAIM).is_file()
    assert any((folder / "lib/__pycache__").glob("sitecustomize.*.pyc"))  # C4: compiled at build.
    assert receipt["distributions"] == 2 and receipt["files"] == 6
    # M2/M3: linked, streamed to uv.log and to the progress callback; C10: the full check ran at build.
    assert receipt["linked_sample"] == {"looked": 4, "linked": 4}
    assert [fact["line"] for fact in lines if "line" in fact] == ["Installed alpha", "Installed gamma"]
    assert [fact["stage"] for fact in lines] == ["syncing", "working", "working", "checking"]  # F5: typed facts.
    assert all(isinstance(fact["seconds"], float) for fact in lines)
    assert (folder / "uv.log").read_text() == "Installed alpha\nInstalled gamma\n"
    assert receipt["full_check_seconds"] >= 0 and receipt["record_digest"] == pe._record_digest(folder / "lib")[0]


def test_the_same_selection_is_reused_and_any_change_is_a_new_folder(world, tmp_path):
    first = world.build(["python.one"])
    again = world.build(["python.one", "core"])
    assert again["reused"] and again["environment"] == first["environment"] and len(world.calls()) == 1
    added = world.build(["python.one", "python.two"])
    other_lock = world.build(["python.one"], lock=_lock(tmp_path / "lock2.json", extra="changed"))
    assert len({first["environment"], added["environment"], other_lock["environment"]}) == 3
    with pytest.raises(pe.EnvironmentError_, match="unknown Python groups: python.three"):
        world.build(["python.three"])


def test_a_failed_sync_leaves_no_environment_and_the_next_build_cleans_up(world, monkeypatch):
    monkeypatch.setenv("STANDIN_UV_FAIL", "1")
    with pytest.raises(pe.EnvironmentError_, match="uv could not sync"):
        world.build(["python.one"])
    assert [path.name for path in world.root.iterdir() if not path.name.startswith(".build")] == [
        pe.selection_name(pe.load_lock(world.tmp / "lock.json")[0], ["core", "python.one"]) + ".building"]
    monkeypatch.delenv("STANDIN_UV_FAIL")
    receipt = world.build(["python.one"])
    assert sorted(path.name for path in world.root.iterdir()) == [".build.lock", receipt["environment"]]


def test_selection_record_and_collection_keep_what_is_selected_or_claimed(world):
    kept, claimed, idle = (world.build(groups) for groups in (["python.one"], ["python.two"], []))
    record = pe.select(world.root, kept["environment"])
    assert pe.selected(world.root) == record and record["receipt_sha256"] == hashlib.sha256(
        (world.root / kept["environment"] / gl.RECEIPT).read_bytes()).hexdigest()
    holder = os.open(world.root / claimed["environment"] / gl.CLAIM, os.O_RDONLY)
    fcntl.flock(holder, fcntl.LOCK_SH)
    (world.root / "stale.building").mkdir()
    try:
        removed = pe.collect(world.root)
    finally:
        os.close(holder)
    assert [row["environment"] for row in removed] == [idle["environment"]]
    # lib 4 (alpha, its RECORD, sitecustomize and its .pyc), receipt, claim, plan, uv.log, bin/python
    assert removed[0]["files"] == 9 and removed[0]["bytes_given_back"] > 0
    assert sorted(path.name for path in world.root.iterdir()) == sorted(
        [".build.lock", pe.SELECTED, kept["environment"], claimed["environment"]])
    assert [row["environment"] for row in pe.collect(world.root)] == [claimed["environment"]]


def test_c2_a_build_with_select_is_built_and_selected_under_one_lock_and_collect_keeps_it(world, monkeypatch):
    seen = []
    real = pe._select_locked

    def selecting(root, name):
        descriptor = os.open(root / pe.BUILD_LOCK, os.O_RDWR)
        try:  # The build lock is held while the selection is written.
            with pytest.raises(BlockingIOError):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(descriptor)
        seen.append(name)
        return real(root, name)
    monkeypatch.setattr(pe, "_select_locked", selecting)
    receipt = world.build(["python.one"], select=True)
    assert seen == [receipt["environment"]] and pe.selected(world.root)["environment"] == receipt["environment"]
    assert pe.collect(world.root) == [] and (world.root / receipt["environment"]).is_dir()


@pytest.mark.parametrize("held", [False, True])
def test_c3_a_damaged_environment_is_rebuilt_when_free_and_refused_in_plain_words_when_in_use(world, held):
    first = world.build(["python.one"], select=True)
    folder = world.root / first["environment"]
    (folder / "lib/stray.py").write_text("")  # The identity no longer matches.
    holder = os.open(folder / gl.CLAIM, os.O_RDONLY)
    if held:
        fcntl.flock(holder, fcntl.LOCK_SH)
    try:
        if held:
            with pytest.raises(pe.EnvironmentError_, match="is damaged .* and in use; it is rebuilt once"):
                world.build(["python.one"], select=True)
            assert (folder / "lib/stray.py").exists()  # Left as it was.
            return
        again = world.build(["python.one"], select=True)
    finally:
        os.close(holder)
    assert again["reused"] is False and again["environment"] == first["environment"]
    assert not (folder / "lib/stray.py").exists() and gl.check(folder)
    assert pe.selected(world.root)["receipt_sha256"] == hashlib.sha256((folder / gl.RECEIPT).read_bytes()).hexdigest()
    assert not [path for path in world.root.iterdir() if path.name.startswith(pe.REMOVING)]


def test_c9_a_removal_cut_off_after_its_rename_is_finished_by_the_next_collect_or_build(world):
    world.build(["python.one"])
    stale = world.root / f"{pe.REMOVING}deadbeef-0011"
    (stale / "lib").mkdir(parents=True)
    (stale / "lib/x.py").write_text("")
    pe.collect(world.root)
    assert not (world.root / f"{pe.REMOVING}deadbeef-0011").exists()
    (world.root / f"{pe.REMOVING}again").mkdir()
    world.build(["python.two"])
    assert not (world.root / f"{pe.REMOVING}again").exists()


def test_c10_the_full_check_finds_a_changed_file_and_a_file_changed_with_its_record_line(world):
    folder = world.root / world.build(["python.one"])["environment"]
    assert pe.full_check(folder) == {"checked": 2, "problems": []}
    beta = folder / "lib/beta/__init__.py"
    beta.unlink()  # A new file: the cache's linked copy stays as it was.
    beta.write_bytes(b"VALUE = 2\n")
    assert pe.full_check(folder) == {"checked": 2, "problems": ["beta/__init__.py"]}
    record = folder / "lib/beta-1.0.dist-info/RECORD"
    digest = base64.urlsafe_b64encode(hashlib.sha256(b"VALUE = 2\n").digest()).rstrip(b"=").decode()
    text = record.read_text().replace(record.read_text().split(",")[1], f"sha256={digest}")
    record.unlink()
    record.write_text(text)
    assert pe.full_check(folder) == {"checked": 2, "problems": ["the set of RECORD files differs from the receipt"]}


def test_m1_a_lock_for_another_python_is_refused_before_any_sync(world, tmp_path):
    with pytest.raises(pe.EnvironmentError_, match=r"the Python set lock is for Python 3\.99\.0 linux-x86_64, but "):
        world.build(["python.one"], lock=_lock(tmp_path / "other.json", python="3.99.0 linux-x86_64"))
    assert world.calls() == []


def test_m2_a_cache_on_another_disk_or_a_copied_sync_is_refused_and_uv_gets_the_cache_it_is_given(world, monkeypatch):
    monkeypatch.setenv("UV_CACHE_DIR", "/somewhere/under/a/home")
    receipt = world.build(["python.one"])
    assert receipt["linked_sample"]["linked"] == receipt["linked_sample"]["looked"] > 0
    assert any(os.scandir(world.tmp / "uvcache")) and not Path("/somewhere/under/a/home").exists()
    monkeypatch.setenv("STANDIN_UV_COPY", "1")
    with pytest.raises(pe.EnvironmentError_, match="uv copied the packages instead of linking them"):
        world.build(["python.two"])
    monkeypatch.setattr(pe, "_same_filesystem", lambda first, second: False)
    with pytest.raises(pe.EnvironmentError_, match="must be on one disk"):
        world.build(["python.two"])


def test_m3_a_silent_uv_is_stopped_by_lack_of_progress_and_a_cancel_stops_it_too(world, monkeypatch):
    monkeypatch.setenv("STANDIN_UV_HANG", "30")
    with pytest.raises(pe.EnvironmentError_, match="uv made no progress"):
        world.build(["python.one"], stall_seconds=1.5)
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    with pytest.raises(pe.EnvironmentError_, match="cancelled"):
        world.build(["python.one"], cancelled=stop.is_set)
    assert not [path for path in world.root.iterdir() if path.name not in (pe.BUILD_LOCK,)
                and not path.name.endswith(".building")]


def test_ar_view_entries_come_from_the_installed_record(world):
    assert pe.ar_view_entries(world.site) == ["agent_rocko", "agent_rocko-0.1.0.dist-info", "audiogen", "vme_core"]
    with pytest.raises(pe.EnvironmentError_, match="not installed"):
        pe.ar_view_entries(world.tmp)


def test_c10_a_file_two_distributions_ship_passes_when_it_is_one_of_their_versions_and_is_reported(world):
    folder = world.root / world.build(["python.one"])["environment"]
    lib = folder / "lib"
    other = lib / "other-1.0.dist-info"
    other.mkdir()
    digest = base64.urlsafe_b64encode(hashlib.sha256(b"VALUE = 9\n").digest()).rstrip(b"=").decode()
    (other / "RECORD").write_text(f"beta/__init__.py,sha256={digest},10\nother-1.0.dist-info/RECORD,,\n")
    expected = pe._record_digest(lib)
    assert pe.full_check(folder, expected) == {"checked": 3, "problems": [], "shared": {"beta/__init__.py": {
        "owners": ["beta-1.0.dist-info", "other-1.0.dist-info"], "present": ["beta-1.0.dist-info"], "agree": False}}}
    beta = lib / "beta/__init__.py"
    beta.unlink()
    beta.write_bytes(b"VALUE = 5\n")  # Neither owner's version.
    assert pe.full_check(folder, expected)["problems"] == ["beta/__init__.py"]


def test_f2_a_wait_for_the_build_lock_says_so_once_and_build_select_and_collect_can_be_cancelled(world):
    world.root.mkdir(parents=True, exist_ok=True)
    holder = os.open(world.root / pe.BUILD_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(holder, fcntl.LOCK_EX)  # Another build holds it.
    facts, stop = [], threading.Event()
    threading.Timer(0.6, stop.set).start()
    letting_go = threading.Timer(5.0, fcntl.flock, (holder, fcntl.LOCK_UN))
    letting_go.start()  # A wait that ignored the cancel would get the lock here, build, and fail the test.
    try:
        with pytest.raises(pe.EnvironmentError_, match="cancelled while waiting for another build"):
            world.build(["python.one"], progress=facts.append, cancelled=stop.is_set)
        with pytest.raises(pe.EnvironmentError_, match="cancelled while waiting"):
            pe.select(world.root, "anything", cancelled=lambda: True)
        with pytest.raises(pe.EnvironmentError_, match="cancelled while waiting"):
            pe.collect(world.root, cancelled=lambda: True)
    finally:
        letting_go.cancel()
        os.close(holder)
    assert facts == [{"stage": "waiting", "fact": "waiting for another build"}] and world.calls() == []
    assert world.build(["python.one"], cancelled=lambda: False)["reused"] is False  # Free again: it goes ahead.


def test_f3_no_inherited_uv_or_pip_setting_reaches_uv(world, monkeypatch):
    for name, value in (("UV_INDEX_URL", "http://elsewhere.invalid/simple"), ("UV_NO_CACHE", "1"),
                        ("PIP_INDEX_URL", "http://elsewhere.invalid/pip"), ("UV_CACHE_DIR", "/a/home/cache")):
        monkeypatch.setenv(name, value)
    world.build(["python.one"])
    seen = json.loads(Path(os.environ["STANDIN_UV_CALLS"] + ".env").read_text())
    assert seen == {"UV_CACHE_DIR": str(world.tmp / "uvcache")}


def test_f4_a_record_left_stale_by_a_kill_is_reselected_and_the_good_folder_is_kept(world):
    first = world.build(["python.one"], select=True)
    folder = world.root / first["environment"]
    inode = folder.stat().st_ino
    record = json.loads((world.root / pe.SELECTED).read_text())
    record["receipt_sha256"] = "0" * 64  # As if killed between the rename and the record of a rebuild.
    (world.root / pe.SELECTED).write_text(json.dumps(record))
    with pytest.raises(gl.Unusable, match="differs from the selection record"):
        gl.check(folder)
    again = world.build(["python.one"])
    assert again["reused"] is True and again["reselected"] is True and folder.stat().st_ino == inode
    assert gl.check(folder) and len(world.calls()) == 1  # Not rebuilt.
    (folder / "lib/stray.py").write_text("")  # The folder itself fails: rebuilt, not reselected.
    record["receipt_sha256"] = "0" * 64
    (world.root / pe.SELECTED).write_text(json.dumps(record))
    rebuilt = world.build(["python.one"])
    assert rebuilt["reused"] is False and "reselected" not in rebuilt and gl.check(folder)


def test_f5_uv_lines_become_typed_facts_with_no_name_path_or_address():
    cases = {
        "Resolved 138 packages in 531ms": {"stage": "resolved", "packages": 138},
        "Prepared 3 packages in 2.10s": {"stage": "prepared", "packages": 3},
        "Installed 138 packages in 1.09s": {"stage": "installed", "packages": 138},
        "Bytecode compiled 18085 files in 24.83s": {"stage": "compiled", "files": 18085},
        "Downloading torch (846.0MiB)": {"stage": "downloading", "bytes": 846 * 1024 * 1024},
        "Downloading tiny (12.5KiB)": {"stage": "downloading", "bytes": 12800},
        " Downloaded torch": {"stage": "downloaded"},
        " + numpy==2.3.1 (from file:///var/tmp/x.whl)": {"stage": "added", "packages": 1},
        "error: Failed to fetch https://pypi.org/simple/numpy/": {"stage": "working"},
    }
    for line, expected in cases.items():
        assert pe.uv_fact(line) == expected, line
    assert pe.typed({"line": "Installed 1 package in 1s", "stage": "installed", "seconds": 1.0}) == {
        "stage": "installed", "seconds": 1.0}
