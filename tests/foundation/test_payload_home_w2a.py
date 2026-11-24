"""Baby step 8, W2a: one test (or one small set) per finding of the W2 review. Real files in tmp folders, the stand-in
address server of the W2 tests, real child processes for the two-writer log check."""
from __future__ import annotations

import errno
import gzip
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import agent_rocko.payload_home as ph
import agent_rocko.shared_dependency_graph as wheels_module
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.component_application_services import _payload_states
from agent_rocko.component_packs import QualifiedComponentPackManager, QualifiedPackCacheProvider
from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS, defaults
from agent_rocko.native_artifact_acquisition import NativeArtifactAcquisitionError
from agent_rocko.payload_home import STATE_WORDS, PayloadHome, PayloadRefused
from agent_rocko.shared_dependency_graph import SharedPythonGraphError

from .test_model_settings_path_guard import manager, save
from .test_payload_home_w2 import (DATA, SRC, _home, _item, _native, _pack_entry, _payload_env, _put, _sha,
                                   _store_files, server)  # noqa: F401 - server is a fixture
from .test_shared_python_wheel_delivery import wheel_graph  # noqa: F401 - the fixture is used by name.

ROOT = Path(__file__).resolve().parents[2]


# C1 -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("key,value", [("payload_folder", "E:\\AR-payload"),
                                       ("payload_address", "https://files.example.org/ar")])
def test_c1_a_model_cannot_set_the_payload_folder_or_address_under_a_grant_but_the_person_can(tmp_path, key, value):
    m = manager(tmp_path)
    before = m.harness_settings.snapshot()
    with pytest.raises(ApplicationServiceError) as caught:
        save(m, {**defaults(), key: value}, before["revision"], "model-sets", model=True, grant=True)
    assert caught.value.status == 403 and caught.value.code == "models.endpoints.person_approval_required"
    assert PERSON_ONLY_SETTINGS[key] in str(caught.value) and m.harness_settings.snapshot() == before
    person = save(m, {**defaults(), key: value}, before["revision"], "person-sets")
    assert person["saved"]["settings"][key] == value
    kept = save(m, {**defaults(), key: value, "model_timeout_seconds": 240}, person["saved"]["revision"],
                "model-keeps-it", model=True)  # Other changes from a model keep the person's choice.
    with pytest.raises(ApplicationServiceError):
        save(m, {**defaults(), "model_timeout_seconds": 240}, kept["saved"]["revision"], "model-clears", model=True,
             grant=True)


# C2 -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("where", [".downloads", ".locks", "sha256", "root"])
def test_c2_a_store_folder_swapped_for_a_link_is_refused_and_nothing_lands_where_it_points(tmp_path, where):
    item = _item()
    home, _ = _home(tmp_path)
    _put(tmp_path / "payload", item.relative, DATA)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    store = tmp_path / "cache/artifacts"
    if where == "root":
        store.parent.mkdir(parents=True)
        store.symlink_to(elsewhere)
    else:
        store.mkdir(parents=True)
        (store / where).symlink_to(elsewhere)
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item)
    assert refused.value.reason == "link" and list(elsewhere.iterdir()) == []


def test_c2_each_reader_checks_the_file_itself_after_a_fetch(tmp_path, monkeypatch, wheel_graph):
    wrong = _put(tmp_path / "wrong", "native-artifacts/x", bytes(reversed(DATA)))
    monkeypatch.setattr(PayloadHome, "fetch", lambda self, item: wrong)  # A fetch that hands back other bytes.
    home, _ = _home(tmp_path)
    lock, acquirer, request, _, _ = _native(tmp_path / "n", bundled=False, home=home)
    with pytest.raises(NativeArtifactAcquisitionError, match="SHA-256 differs"):
        acquirer.acquire(lock, request, confirmed=True)
    system = wheel_graph
    system.wheel.unlink()
    _payload_env(monkeypatch, tmp_path / "w")
    with pytest.raises(SharedPythonGraphError, match="qualified wheel bytes differ"):
        system.graph.verified_wheel_paths(system.graph.plan(["python.fixture"]))


# C3 -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("defect", ["hard-linked", "symlink", "flock-fails"])
def test_c3_the_lock_file_is_plain_single_linked_and_a_failing_lock_is_a_refusal(tmp_path, monkeypatch, defect):
    item = _item()
    home, rows = _home(tmp_path)
    _put(tmp_path / "payload", item.relative, DATA)
    locks = tmp_path / "cache/artifacts/.locks"
    locks.mkdir(parents=True)
    lock = locks / f"{item.sha256}.lock"
    if defect == "hard-linked":
        lock.write_bytes(b"")
        os.link(lock, tmp_path / "second-name")
    elif defect == "symlink":
        lock.symlink_to(tmp_path / "target")
    else:
        import fcntl

        def failing(*args):
            raise OSError(errno.ENOLCK, "no locks available")
        monkeypatch.setattr(fcntl, "flock", failing)
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item)
    assert refused.value.reason == {"hard-linked": "lock_unsafe", "symlink": "link", "flock-fails": "lock_failed"}[defect]
    assert _store_files(tmp_path) == [] and not (tmp_path / "target").exists()
    if defect != "flock-fails":  # With flock failing, the log can't take its own lock either.
        assert [row["details"]["reason"] for row in rows if row["event_type"] == "components.payload.refused"] == [
            refused.value.reason]


# C4 -----------------------------------------------------------------------------------------------------------------
def test_c4_a_stalled_address_is_stopped_by_the_progress_window(tmp_path, server):
    item = _item()
    site = server({item.relative: DATA}, slow=0.4)  # 16 KiB per 0.4 s: about 40 KiB/s.
    home, _ = _home(tmp_path, address=site.address, folder=False, progress_window=1.0, progress_floor=64 * 1024)
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item)
    assert refused.value.reason == "stalled" and _store_files(tmp_path) == []
    assert list((tmp_path / "cache/artifacts/.downloads").iterdir()) == []
    assert ph.PROGRESS_WINDOW_SECONDS == 60 and ph.PROGRESS_FLOOR_BYTES == 64 * 1024  # The named defaults.


def test_c4_a_cut_connection_is_a_refusal_and_reading_stops_at_the_exact_size(tmp_path, server, monkeypatch):
    item = _item()
    site = server({item.relative: ("cut", DATA)})
    home, _ = _home(tmp_path, address=site.address, folder=False)
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item)
    assert refused.value.reason in {"read_failed", "size_differs"} and _store_files(tmp_path) == []
    asked = []
    real_read = PayloadHome._read

    def counting(stream, size, item, source):
        got = real_read(stream, size, item, source)
        asked.append((size, len(got)))
        return got
    monkeypatch.setattr(PayloadHome, "_read", staticmethod(counting))
    whole = server({item.relative: ("no-length", DATA + b"tail")})
    home, _ = _home(tmp_path / "b", address=whole.address, folder=False)
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item)
    assert refused.value.reason == "too_large" and asked[-1] == (1, 1)
    assert sum(got for _, got in asked[:-1]) == len(DATA) and all(size <= len(DATA) for size, _ in asked)


# C5 -----------------------------------------------------------------------------------------------------------------
def test_c5_the_catalog_says_each_state_in_plain_words_without_network_or_hashing(tmp_path, server, monkeypatch):
    item = _item(relative="component-pack-assets/fixture/weights.bin")
    site = server({item.relative: DATA})
    hashed, real_sha256 = [], hashlib.sha256
    monkeypatch.setattr(ph.hashlib, "sha256", lambda *a: hashed.append(1) or real_sha256(*a))
    home, _ = _home(tmp_path, address=site.address)
    nowhere, _ = _home(tmp_path / "n")
    assert nowhere.state(item) == "missing" and home.state(item) == "address_only"
    _put(tmp_path / "payload", item.relative, bytes(reversed(DATA)))  # Right size, other bytes: not hashed yet.
    assert home.state(item) == "folder_unhashed"
    assert hashed == [] and site.requests == [] and _store_files(tmp_path) == []
    provider = QualifiedPackCacheProvider(tmp_path / "packs", bundled_roots=(tmp_path / "image",), payload_home=home)
    catalog = type("Catalog", (), {"artifact_provider": provider, "locks": {"pack.fixture": {"files": [_pack_entry()]}}})
    states = QualifiedComponentPackManager.payload_pack_states.fget(catalog)
    assert states == {"pack.fixture": "folder_unhashed"}
    native = type("Native", (), {"payload_states": lambda self: {"inference.x": "address_only"}})()
    packs = type("Packs", (), {"payload_pack_states": states})()
    assert _payload_states(native, packs) == {"payload_states": {
        "inference.x": {"state": "address_only", "words": STATE_WORDS["address_only"]},
        "pack.fixture": {"state": "folder_unhashed", "words": STATE_WORDS["folder_unhashed"]}}}
    assert _payload_states(None, None) == {}  # Nothing from the payload home: the capabilities read as before.
    for words in STATE_WORDS.values():
        assert words.endswith(".") and "sha256" not in words
    page = (ROOT / "src/agent_rocko/ui/app.js").read_text(encoding="utf-8")
    client = (ROOT / "src/agent_rocko/ui/components-client.js").read_text(encoding="utf-8")
    assert page.count("payload_states") == 3 and '"payload_states"' in client


# C6 -----------------------------------------------------------------------------------------------------------------
def test_c6_a_hard_linked_store_copy_is_not_used_and_a_published_copy_has_one_link(tmp_path):
    item = _item()
    home, rows = _home(tmp_path)
    final = _put(tmp_path / "cache/artifacts/sha256" / item.sha256, item.name, DATA)
    os.link(final, tmp_path / "outside-name")
    assert home.state(item) == "missing" and home.locate(item) is None
    _put(tmp_path / "payload", item.relative, DATA)
    assert home.fetch(item) == final and final.stat().st_nlink == 1
    assert (tmp_path / "outside-name").read_bytes() == DATA  # The other name is left alone.
    assert [row["details"]["source"] for row in rows if row["event_type"] == "components.payload.fetched"] == ["folder"]
    _put(tmp_path / "payload", "native-artifacts/other.bin", b"other")  # A payload-folder file may have links.
    os.link(tmp_path / "payload/native-artifacts/other.bin", tmp_path / "folder-link")
    assert home.fetch(_item(b"other", "native-artifacts/other.bin")).stat().st_nlink == 1


# C7 -----------------------------------------------------------------------------------------------------------------
def test_c7_the_renamed_from_and_into_folders_and_every_new_folder_are_synced(tmp_path, monkeypatch):
    item = _item()
    home, _ = _home(tmp_path)
    _put(tmp_path / "payload", item.relative, DATA)
    synced = []
    real_fsync = os.fsync

    def recording(descriptor):
        target = os.readlink(f"/proc/self/fd/{descriptor}")
        synced.append(os.path.relpath(target, tmp_path))
        return real_fsync(descriptor)
    monkeypatch.setattr(os, "fsync", recording)
    home.fetch(item)
    store = os.path.join("cache", "artifacts")
    for folder in (".", "cache", store, os.path.join(store, "sha256"), os.path.join(store, "sha256", item.sha256),
                   os.path.join(store, ".downloads")):
        assert folder in synced, (folder, synced)
    assert synced.index(os.path.join(store, ".downloads"), synced.index(os.path.join(store, "sha256", item.sha256))) > 0


def test_nothing_is_made_on_disk_when_no_source_could_have_the_file(tmp_path):
    home, rows = _home(tmp_path, folder=False)
    with pytest.raises(PayloadRefused, match="is not here"):
        home.fetch(_item())
    assert not (tmp_path / "cache").exists() and rows[-1]["details"]["reason"] == "not_found"


# M2 -----------------------------------------------------------------------------------------------------------------
WRITER = r'''
import sys
sys.path.insert(0, {src!r})
from agent_rocko.operation_debug_log import OperationDebugLog
log = OperationDebugLog({root!r}, max_file_bytes=16384, max_record_bytes=4096,
                         retained_archives=64)
for number in range(300):
    log.emit(level="INFO", event_type="test.two_writers", component="test", message="row",
             details={{"writer": sys.argv[1], "number": number, "pad": "x" * 64}}, outcome="passed", durable=True)
log.settle(20)
'''


def test_m2_two_processes_writing_one_log_folder_keep_every_row_once(tmp_path):
    root = tmp_path / "logs"
    script = tmp_path / "writer.py"
    script.write_text(WRITER.format(src=SRC, root=str(root)))
    writers = [subprocess.Popen([sys.executable, "-I", str(script), name]) for name in ("server", "installer")]
    assert [writer.wait(timeout=120) for writer in writers] == [0, 0]
    rows = []
    for path in sorted(root.iterdir()):
        if path.name.endswith(".gz"):
            text = gzip.decompress(path.read_bytes()).decode()
        elif path.name.endswith((".jsonl", ".pending")):
            text = path.read_text()
        else:
            continue
        rows += [json.loads(line) for line in text.splitlines() if line]
    seen = [(row["details"]["writer"], row["details"]["number"]) for row in rows
            if row["event_type"] == "test.two_writers"]
    assert sorted(seen) == sorted((name, number) for name in ("server", "installer") for number in range(300))
    assert len(list(root.glob("operations.*.jsonl.gz"))) > 2  # It rotated and compressed while both wrote.
    assert not list(root.glob("*.tmp"))


def test_m2_a_log_file_rotated_away_by_another_process_before_the_lock_does_not_fail_the_emit(tmp_path, monkeypatch):
    """The race the two-writer test hit once in eight runs, made certain: between the pre-lock check seeing
    operations.jsonl and its lstat, another process rotates it away."""
    from agent_rocko.operation_debug_log import OperationDebugLog
    log = OperationDebugLog(tmp_path / "logs")
    log.emit(level="INFO", event_type="test.first", component="test", message="row", outcome="passed")
    real_lstat, raced = Path.lstat, []

    def lstat(self, *args, **kwargs):
        if self == log.path and not raced:
            raced.append(1)
            os.replace(self, self.with_name("operations.rotated-elsewhere.jsonl"))
        return real_lstat(self, *args, **kwargs)
    monkeypatch.setattr(Path, "lstat", lstat)
    log.emit(level="INFO", event_type="test.second", component="test", message="row", outcome="passed")
    assert raced and json.loads(log.path.read_text().splitlines()[-1])["event_type"] == "test.second"


def test_m2_the_wheel_reader_keeps_one_log_per_folder(tmp_path, monkeypatch):
    (tmp_path / "logs").mkdir()
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "logs"))
    assert wheels_module._payload_log() is wheels_module._payload_log() is not None


# M3 -----------------------------------------------------------------------------------------------------------------
def test_m3_the_page_fields_say_what_they_are_for_and_that_only_the_person_sets_them():
    page = (ROOT / "src/agent_rocko/ui/endpoint-settings.js").read_text(encoding="utf-8")
    for label, purpose in (("AR payload folder", "Where AR finds large files it built that are not in the app image"),
                           ("AR payload address", "Where AR may download one of those files")):
        start = page.index(f'"{label}"')
        help_text = page[start:page.index("value =>", start)]
        assert purpose in help_text and ("Rocko changes this only with your own approval on its card, never under "
                                          "Full auto.") in help_text  # setparity1
    # A backslash in page text is written twice in the source, so the page shows config\product.
    assert page.count("config" + chr(92) + chr(92) + "product folder") == 1
    assert page.replace(chr(92) * 2, "").count("config" + chr(92) + "product") == 0


# W2b ----------------------------------------------------------------------------------------------------------------
def _lock_is_free(tmp_path: Path, item) -> bool:
    import fcntl
    descriptor = os.open(tmp_path / "cache/artifacts/.locks" / f"{item.sha256}.lock", os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(descriptor)


def test_w2b_a_cancel_mid_copy_leaves_no_part_no_store_file_frees_the_lock_and_the_next_fetch_works(tmp_path, server):
    import threading
    import time
    item = _item()
    site = server({item.relative: DATA}, slow=0.2)  # 256 KiB in 16 KiB pieces, 0.2 s apart: about 3 s in all.
    home, _ = _home(tmp_path, address=site.address, folder=False)
    downloads = tmp_path / "cache/artifacts/.downloads"
    stop, seen = threading.Event(), []

    def press_cancel_mid_copy():
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            parts = list(downloads.glob("*.part")) if downloads.is_dir() else []
            if parts and parts[0].stat().st_size >= 32 * 1024:
                seen.append(parts[0].stat().st_size)
                stop.set()
                return
            time.sleep(0.02)
    presser = threading.Thread(target=press_cancel_mid_copy)
    presser.start()
    started = time.monotonic()
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item, stop.is_set)
    presser.join()
    assert refused.value.reason == "cancelled" and seen and seen[0] < len(DATA)
    assert time.monotonic() - started < 3.0  # It stopped at the next chunk, not at the end of the copy.
    assert list(downloads.iterdir()) == [] and _store_files(tmp_path) == []
    assert _lock_is_free(tmp_path, item)
    assert home.fetch(item).read_bytes() == DATA  # The next fetch works.


def test_w2b_a_cancel_while_waiting_on_another_install_s_lock_stops_the_wait(tmp_path, server):
    import fcntl
    import threading
    import time
    item = _item()
    home, _ = _home(tmp_path, address=server({item.relative: DATA}).address, folder=False)
    locks = tmp_path / "cache/artifacts/.locks"
    locks.mkdir(parents=True, mode=0o700)
    holder = os.open(locks / f"{item.sha256}.lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(holder, fcntl.LOCK_EX)  # Another install is copying this file.
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    try:
        with pytest.raises(PayloadRefused) as refused:
            home.fetch(item, stop.is_set)
    finally:
        os.close(holder)
    assert refused.value.reason == "cancelled" and time.monotonic() - started < 3.0
    assert _store_files(tmp_path) == [] and not list((tmp_path / "cache/artifacts/.downloads").glob("*"))
    assert _lock_is_free(tmp_path, item) and home.fetch(item).read_bytes() == DATA


def test_w2b_ninfer_and_the_python_pack_driver_hand_their_cancel_to_the_fetch(tmp_path, monkeypatch, server):
    import agent_rocko.ninfer_release_preparation as ninfer
    given = []
    real_fetch = PayloadHome.fetch

    def recording(self, item, cancelled=None):
        given.append(cancelled)
        return real_fetch(self, item, cancelled)
    monkeypatch.setattr(PayloadHome, "fetch", recording)
    base = {"artifact": {"file_name": "ninfer-fixture.tar.gz", "bytes": len(DATA), "sha256": _sha(DATA)}}
    (tmp_path / "image/config/product/native-artifacts").mkdir(parents=True)
    monkeypatch.setattr(ninfer, "resolve_product_source_root", lambda: tmp_path / "image")
    monkeypatch.delenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", raising=False)
    _put(tmp_path / "home/payload/native-artifacts", "ninfer-fixture.tar.gz", DATA)
    _payload_env(monkeypatch, tmp_path / "home")

    def stop():
        return False
    assert ninfer.support_archive(base, stop).read_bytes() == DATA and given == [stop]
    from agent_rocko.component_packs import QualifiedPackCacheProvider
    entry = _pack_entry()
    (tmp_path / "pimage").mkdir()
    home, _ = _home(tmp_path / "p", address=server({"component-pack-assets/fixture/weights.bin": DATA}).address)
    provider = QualifiedPackCacheProvider(tmp_path / "p/cache/component-packs", bundled_roots=(tmp_path / "pimage",),
                                          payload_home=home)
    assert provider.resolve(entry, cancelled=stop).read_bytes() == DATA and given == [stop, stop]


def test_w2b_the_mapping_provider_takes_the_cancel_too(tmp_path):
    from agent_rocko.component_packs import MappingPackArtifactProvider
    path = _put(tmp_path, "blob.bin", DATA)
    assert MappingPackArtifactProvider({_sha(DATA): path}).resolve({"sha256": _sha(DATA)}, cancelled=lambda: False) == path
