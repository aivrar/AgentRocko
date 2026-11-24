"""Baby step 8 (W2, W2a): the payload home. Real files in tmp folders, a stand-in payload folder and a stand-in address
server on loopback (http.server); real child processes for the cross-process lock. Each reader (native, packs, wheels,
NInfer) is shown unchanged when its file is in today's homes, and when the switch is off (going back). The home is on
unless AR_PAYLOAD_HOME is 0 (W2a M1)."""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import agent_rocko
import agent_rocko.ninfer_release_preparation as ninfer
import agent_rocko.shared_dependency_graph as wheels_module
from agent_rocko.component_packs import ComponentPackError, QualifiedComponentPackManager, QualifiedPackCacheProvider
from agent_rocko.harness_settings import defaults, normalize_settings, payload_address, startup_environment
from agent_rocko.native_artifact_acquisition import NativeArtifactAcquisitionError, QualifiedNativeArtifactAcquirer
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.payload_home import PayloadFile, PayloadHome, PayloadRefused
from agent_rocko.qualified_native_component import validate_qualified_native_component_lock
from agent_rocko.shared_dependency_graph import SharedPythonGraph, SharedPythonGraphError

from .test_native_artifact_acquisition import _BytesDownloader, _broker, _lock, _request, _vector
from .test_shared_python_wheel_delivery import _wheel, wheel_graph  # noqa: F401 - the fixture is used by name.

DATA = bytes(range(256)) * 1024  # 256 KiB
SRC = str(Path(agent_rocko.__file__).resolve().parents[1])


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _item(data: bytes = DATA, relative: str = "native-artifacts/fixture.tar.gz") -> PayloadFile:
    return PayloadFile(relative, _sha(data), len(data))


def _put(root: Path, relative: str, data: bytes) -> Path:
    path = root.joinpath(*relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class _Server:
    """A stand-in payload address on 127.0.0.1: path -> bytes, a ("redirect", where) pair, or ("no-length", bytes)."""

    def __init__(self, files: dict, slow: float = 0.0) -> None:
        self.files, self.requests = files, []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server's name
                outer.requests.append(self.path)
                body = outer.files.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if isinstance(body, tuple) and body[0] == "redirect":
                    self.send_response(302)
                    self.send_header("Location", body[1])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if isinstance(body, tuple) and body[0] == "cut":  # Says the full length, sends half, closes.
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body[1])))
                    self.end_headers()
                    self.wfile.write(body[1][: len(body[1]) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                no_length = isinstance(body, tuple)
                body = body[1] if no_length else body
                self.send_response(200)
                if not no_length:
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                for start in range(0, len(body), 16384):
                    self.wfile.write(body[start:start + 16384])
                    time.sleep(outer.slow)

            def log_message(self, *args) -> None:
                pass

        self.slow = slow
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.httpd.server_address[1]}/payload"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    made = []

    def make(files, slow=0.0):
        made.append(_Server({f"/payload/{key}": value for key, value in files.items()}, slow))
        return made[-1]
    yield make
    for item in made:
        item.close()


def _home(tmp_path: Path, *, address=None, folder=True, **kw) -> tuple[PayloadHome, list]:
    log = OperationDebugLog(tmp_path / "logs")
    rows: list = []
    log.add_record_sink(rows.append)
    home = PayloadHome(tmp_path / "cache" / "artifacts", folder=(tmp_path / "payload") if folder else None,
                       address=address, operation_log=log, **kw)
    return home, rows


def _store_files(tmp_path: Path) -> list[str]:
    root = tmp_path / "cache" / "artifacts"
    return sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()
                  and ".locks" not in path.parts and path.name != "acquisition.lock") if root.exists() else []


# --- the order of sources, and refusals -----------------------------------------------------------------------------

def test_the_store_then_the_folder_then_the_address_and_a_refusal_says_where_to_put_it(tmp_path, server):
    site = server({"native-artifacts/fixture.tar.gz": DATA})
    home, rows = _home(tmp_path, address=site.address)
    item = _item()
    final = tmp_path / "cache/artifacts/sha256" / item.sha256 / "fixture.tar.gz"

    _put(tmp_path / "payload", item.relative, DATA)
    assert home.fetch(item) == final and final.read_bytes() == DATA and site.requests == []
    (tmp_path / "payload" / item.relative).unlink()
    assert home.fetch(item) == final and site.requests == []  # From the store: nothing else asked.
    final.unlink()
    assert home.fetch(item) == final and final.read_bytes() == DATA
    assert site.requests == ["/payload/native-artifacts/fixture.tar.gz"]
    assert [(row["details"]["source"], row["details"]["bytes"]) for row in rows
            if row["event_type"] == "components.payload.fetched"] == [("folder", len(DATA)), ("store", 0),
                                                                       ("address", len(DATA))]
    final.unlink()
    alone, _ = _home(tmp_path / "alone")
    with pytest.raises(PayloadRefused) as refused:
        alone.fetch(item)
    text = str(refused.value)
    assert refused.value.reason == "not_found" and "fixture.tar.gz" in text and "native-artifacts folder" in text
    assert "AR payload folder" in text and "AR payload address" in text and str(tmp_path) not in text


@pytest.mark.parametrize("defect", ["folder-same-size-other-bytes", "address-longer-no-length",
                                    "address-other-bytes", "address-says-other-length", "address-redirect"])
def test_a_wrong_copy_never_lands_under_a_final_name_and_no_part_is_left(tmp_path, server, defect):
    item = _item()
    other = bytes(reversed(DATA))
    files = {}
    if defect == "folder-same-size-other-bytes":
        _put(tmp_path / "payload", item.relative, other)
    elif defect == "address-longer-no-length":
        files[item.relative] = ("no-length", DATA + b"x")
    elif defect == "address-other-bytes":
        files[item.relative] = other
    elif defect == "address-says-other-length":
        files[item.relative] = DATA[:-1]
    else:
        files[item.relative] = ("redirect", "http://127.0.0.1:9/elsewhere")
    site = server(files)
    home, rows = _home(tmp_path, address=site.address)
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item)
    # F21: a wrong folder copy is passed over for the address, which here has nothing: the refusal is the address's.
    assert refused.value.reason == {"folder-same-size-other-bytes": "not_found",
                                    "address-longer-no-length": "too_large", "address-other-bytes": "hash_differs",
                                    "address-says-other-length": "size_differs",
                                    "address-redirect": "redirect"}[defect]
    assert _store_files(tmp_path) == []
    passed_over = ["hash_differs"] if defect == "folder-same-size-other-bytes" else []  # F21: the folder's own row.
    assert [row["details"]["reason"] for row in rows if row["event_type"] == "components.payload.refused"] == [
        *passed_over, refused.value.reason]


def test_a_part_left_by_a_dead_writer_is_removed_and_a_wrong_store_copy_is_replaced(tmp_path):
    item = _item()
    home, _ = _home(tmp_path)
    stale = tmp_path / "cache/artifacts/.downloads" / f"{item.sha256}.deadbeef.part"
    other = tmp_path / "cache/artifacts/.downloads" / f"{'0' * 64}.deadbeef.part"
    for path in (stale, other):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"half")
    final = _put(tmp_path / "cache/artifacts/sha256" / item.sha256, "fixture.tar.gz", bytes(reversed(DATA)))
    _put(tmp_path / "payload", item.relative, DATA)
    assert home.fetch(item) == final and final.read_bytes() == DATA
    assert not stale.exists() and other.exists()  # Only this sha256's parts are this lock's to remove.


@pytest.mark.parametrize("where", ["folder-file", "folder-kind", "store-file", "store-digest"])
def test_no_link_is_followed(tmp_path, where):
    item = _item()
    elsewhere = _put(tmp_path / "elsewhere", item.relative, DATA)
    home, _ = _home(tmp_path)
    if where == "folder-file":
        (tmp_path / "payload/native-artifacts").mkdir(parents=True)
        (tmp_path / "payload" / item.relative).symlink_to(elsewhere)
    elif where == "folder-kind":
        (tmp_path / "payload").mkdir()
        (tmp_path / "payload/native-artifacts").symlink_to(elsewhere.parent)
    elif where == "store-file":
        (tmp_path / "cache/artifacts/sha256" / item.sha256).mkdir(parents=True)
        (tmp_path / "cache/artifacts/sha256" / item.sha256 / item.name).symlink_to(elsewhere)
    else:
        (tmp_path / "cache/artifacts/sha256").mkdir(parents=True)
        (tmp_path / "cache/artifacts/sha256" / item.sha256).symlink_to(elsewhere.parent)
    assert home.locate(item) is None
    with pytest.raises(PayloadRefused) as refused:
        home.fetch(item)
    assert refused.value.reason == "link"
    assert elsewhere.read_bytes() == DATA


def test_two_installs_at_once_end_with_one_good_file_and_one_download(tmp_path, server):
    """Six threads here and two real child processes ask for the same file from a slow address at once."""
    item = _item()
    site = server({item.relative: DATA}, slow=0.01)
    home, _ = _home(tmp_path, address=site.address, folder=False)
    child = (f"import sys; sys.path.insert(0, {SRC!r})\n"
             "from pathlib import Path\n"
             "from agent_rocko.payload_home import PayloadHome, PayloadFile\n"
             f"home = PayloadHome(Path({str(tmp_path / 'cache/artifacts')!r}), folder=None, address={site.address!r})\n"
             f"print(home.fetch(PayloadFile({item.relative!r}, {item.sha256!r}, {item.size})))\n")
    processes = [subprocess.Popen([sys.executable, "-I", "-c", child], stdout=subprocess.PIPE, text=True)
                 for _ in range(2)]
    with ThreadPoolExecutor(6) as pool:
        paths = list(pool.map(lambda _: home.fetch(item), range(6)))
    outputs = [process.communicate(timeout=60)[0].strip() for process in processes]
    assert all(process.returncode == 0 for process in processes)
    final = tmp_path / "cache/artifacts/sha256" / item.sha256 / item.name
    assert set(paths) == {final} and set(outputs) == {str(final)} and final.read_bytes() == DATA
    assert site.requests == [f"/payload/{item.relative}"]
    assert list((tmp_path / "cache/artifacts/.downloads").iterdir()) == []


def test_log_rows_carry_source_bytes_seconds_or_a_reason_and_no_path_or_address(tmp_path, server):
    item = _item()
    site = server({item.relative: DATA})
    home, rows = _home(tmp_path, address=site.address)
    _put(tmp_path / "payload", item.relative, DATA)
    home.fetch(item)
    (tmp_path / "cache/artifacts/sha256" / item.sha256 / item.name).unlink()
    (tmp_path / "payload" / item.relative).unlink()
    home.fetch(item)
    with pytest.raises(PayloadRefused):
        home.fetch(_item(b"absent", "python-wheels/absent-1.0-py3-none-any.whl"))
    payload_rows = [row for row in rows if row["event_type"].startswith("components.payload.")]
    assert [row["event_type"] for row in payload_rows] == ["components.payload.fetched"] * 2 + [
        "components.payload.refused"]
    for row in payload_rows[:2]:
        assert set(row["details"]) == {"source", "kind", "file", "sha256", "bytes", "seconds"}
    assert payload_rows[2]["details"] == {"reason": "not_found", "kind": "python-wheels",
                                          "file": "absent-1.0-py3-none-any.whl", "sha256": _sha(b"absent")[:16]}
    text = json.dumps([{key: row.get(key) for key in ("message", "details", "correlation")} for row in payload_rows])
    assert str(tmp_path) not in text and "127.0.0.1" not in text and "http" not in text and "/payload" not in text


# --- the folder, the address and the two settings -------------------------------------------------------------------

def test_the_folder_follows_this_installation_unless_set_and_the_home_is_off_unless_chosen(tmp_path):
    for drive in ("E", "F"):  # Two portable copies: each finds its own.
        install = tmp_path / drive / "AgentRocko"
        environ = {"AR_CACHE_ROOT": str(tmp_path / "cache"),
                   "AGENT_ROCKO_SOURCE_UPDATE_ROOT": str(install / "guardian-state" / "application-source")}
        home = PayloadHome.from_environment(environ=environ)
        assert home.folder == install / "config" / "product" and not home.folder_from_setting
        assert home.store_root == tmp_path / "cache" / "artifacts" and home.address is None
    set_windows = PayloadHome.from_environment(environ={**environ, "AR_PAYLOAD_FOLDER": "e:\\AR-payload\\x"})
    assert set_windows.folder == Path("/mnt/e/AR-payload/x") and set_windows.folder_from_setting
    assert PayloadHome.from_environment(environ={**environ, "AR_PAYLOAD_FOLDER": "/srv/payload"}).folder == Path(
        "/srv/payload")
    log = OperationDebugLog(tmp_path / "logs")
    rows: list = []
    log.add_record_sink(rows.append)
    bad = PayloadHome.from_environment(environ={**environ, "AR_PAYLOAD_FOLDER": "relative\\x",
                                                "AR_PAYLOAD_ADDRESS": "http://example.com/p"}, operation_log=log)
    assert bad.folder == install / "config" / "product" and bad.address is None
    assert [row["details"]["reason"] for row in rows] == ["folder_invalid", "address_invalid"]
    assert "example.com" not in json.dumps(rows)
    assert PayloadHome.from_environment(environ={}).folder is None
    for on in ({}, {"AR_PAYLOAD_HOME": "1"}, {"AR_PAYLOAD_HOME": "yes"}):  # W2a M1: on by default.
        assert PayloadHome.from_environment(environ={**environ, **on}) is not None
    for off in ({"AR_PAYLOAD_HOME": "0"}, {"AR_PAYLOAD_HOME": " 0 "}):
        assert PayloadHome.from_environment(environ={**environ, **off}) is None


@pytest.mark.parametrize("value,expected", [
    ("https://files.example.org/ar/", "https://files.example.org/ar"), ("http://127.0.0.1:8080/p", None),
    ("http://localhost/p", None), ("http://[::1]:9/p", None),
    ("http://files.example.org/ar", ValueError), ("https://user:pw@files.example.org/", ValueError),
    ("ftp://files.example.org/", ValueError), ("https://files.example.org/?a=1", ValueError),
    ("https://files.example.org/#x", ValueError), ("", ValueError), ("https:///nohost", ValueError),
    ("https://files.example.org/a b", ValueError), (None, ValueError)])
def test_the_address_is_https_or_loopback_http_without_a_name_or_password(value, expected):
    if expected is ValueError:
        with pytest.raises(ValueError, match="AR payload address"):
            payload_address(value)
    else:
        assert payload_address(value) == (expected or value)


def test_the_two_settings_save_and_export_like_the_others():
    base = normalize_settings(defaults())
    snapshot = {"settings": base, "revision": 1, "sha256": "0" * 64}
    assert not {"AR_PAYLOAD_FOLDER", "AR_PAYLOAD_ADDRESS"} & set(startup_environment(snapshot, {}))
    chosen = normalize_settings({**defaults(), "payload_folder": "e:\\AR-payload",
                                 "payload_address": "https://files.example.org/ar/"})
    assert (chosen["payload_folder"], chosen["payload_address"]) == ("E:\\AR-payload", "https://files.example.org/ar")
    exported = startup_environment({**snapshot, "settings": chosen}, {})
    assert (exported["AR_PAYLOAD_FOLDER"], exported["AR_PAYLOAD_ADDRESS"]) == (
        "E:\\AR-payload", "https://files.example.org/ar")
    kept = startup_environment({**snapshot, "settings": chosen}, {"AR_PAYLOAD_ADDRESS": "https://other.example/"})
    assert "AR_PAYLOAD_ADDRESS" not in kept and "payload_address" in json.loads(
        kept["AR_SAVED_HARNESS_SETTINGS"])["overridden"]
    for bad in ({"payload_folder": "C:\\Windows\\x"}, {"payload_folder": "relative"},
                {"payload_address": "http://files.example.org/"}):
        with pytest.raises(ValueError, match="AR payload"):
            normalize_settings({**defaults(), **bad})


# --- each reader: today's homes first and unchanged; the payload home only when on --------------------------------

def _native(tmp_path, *, bundled: bool, home: PayloadHome | None):
    payload = DATA
    value = _lock(payload).as_dict()
    value["schema_version"] = "1.1.0"
    value["artifact"]["url"] = "ar-bundled://product"
    lock = validate_qualified_native_component_lock(value)
    image = tmp_path / "image" / "native-artifacts"
    if bundled:
        _put(image, lock.artifact_file_name, payload)
    downloader = _BytesDownloader(payload)
    broker = _broker(tmp_path, network_receive=0)
    acquirer = QualifiedNativeArtifactAcquirer(cache_root=tmp_path / "cache", broker=broker, downloader=downloader,
                                               bundled_roots=(image,), payload_home=home)
    request = replace(_request(), requested=replace(_vector(), cpu_millicores=1))
    return lock, acquirer, request, downloader, broker


@pytest.mark.parametrize("on", [False, True])
def test_native_a_package_in_the_image_is_used_as_today(tmp_path, on):
    home, rows = _home(tmp_path) if on else (None, [])
    lock, acquirer, request, downloader, broker = _native(tmp_path, bundled=True, home=home)
    receipt = acquirer.acquire(lock, request, confirmed=True)
    assert receipt.artifact_path == str(tmp_path / "image/native-artifacts" / lock.artifact_file_name)
    assert receipt.cache_hit and downloader.calls == 0 and broker.events() == ()
    assert _store_files(tmp_path) == [] and not [row for row in rows if "payload" in row["event_type"]]


def test_native_from_the_payload_folder_into_the_store_and_back_to_today_when_off(tmp_path):
    home, rows = _home(tmp_path)
    lock, acquirer, request, downloader, broker = _native(tmp_path, bundled=False, home=home)
    _put(tmp_path / "payload/native-artifacts", lock.artifact_file_name, DATA)
    receipt = acquirer.acquire(lock, request, confirmed=True)
    final = tmp_path / "cache/artifacts/sha256" / lock.artifact_sha256 / lock.artifact_file_name
    assert receipt.artifact_path == str(final) and final.read_bytes() == DATA and receipt.cache_hit
    assert downloader.calls == 0 and broker.events() == ()
    assert [row["details"]["source"] for row in rows if row["event_type"] == "components.payload.fetched"] == [
        "folder"]
    # Going back: off, the store copy is today's cache and is reused as today; without it, today's refusal.
    _, off, request, _, _ = _native(tmp_path / "off", bundled=False, home=None)
    off.cache_root = acquirer.cache_root
    off.lock_path = acquirer.lock_path
    assert off.acquire(lock, request, confirmed=True).artifact_path == str(final)
    final.unlink()
    with pytest.raises(NativeArtifactAcquisitionError, match="Bundled runtime package is missing"):
        off.acquire(lock, request, confirmed=True)
    (tmp_path / "payload/native-artifacts" / lock.artifact_file_name).unlink()
    with pytest.raises(NativeArtifactAcquisitionError,
                       match="Bundled runtime package is missing; .*native-artifacts folder of the AR payload folder"):
        acquirer.acquire(lock, request, confirmed=True)


def _pack_entry(data=DATA):
    return {"source_uri": "ar-bundled://product/config/product/component-pack-assets/fixture/weights.bin",
            "sha256": _sha(data), "size_bytes": len(data), "relative_path": "weights.bin"}


def test_packs_a_file_in_the_image_is_used_as_today_and_off_is_today(tmp_path, server):
    entry = _pack_entry()
    image = tmp_path / "image"
    bundled = _put(image, "config/product/component-pack-assets/fixture/weights.bin", DATA)
    site = server({})
    home, _ = _home(tmp_path, address=site.address)
    for provider in (QualifiedPackCacheProvider(tmp_path / "cache/component-packs", bundled_roots=(image,)),
                     QualifiedPackCacheProvider(tmp_path / "cache/component-packs", bundled_roots=(image,),
                                                payload_home=home)):
        assert provider.resolve(entry) == bundled.resolve() and provider.payload_state(entry) is None
    assert _store_files(tmp_path) == [] and site.requests == []
    bundled.unlink()
    off = QualifiedPackCacheProvider(tmp_path / "cache/component-packs", bundled_roots=(image,))
    assert off.payload_state(entry) is None
    with pytest.raises(ComponentPackError, match="bundled pack source is unavailable"):
        off.resolve(entry)
    catalog = SimpleNamespace(artifact_provider=off, locks={"pack.fixture": {"files": [entry]}})
    assert QualifiedComponentPackManager.unavailable_bundled_pack_ids.fget(catalog) == ("pack.fixture",)


def test_packs_from_the_folder_or_the_address_the_catalog_copies_nothing_install_fetches(tmp_path, server):
    entry = _pack_entry()
    image = tmp_path / "image"
    image.mkdir()
    site = server({"component-pack-assets/fixture/weights.bin": DATA})
    home, _ = _home(tmp_path, address=site.address)
    provider = QualifiedPackCacheProvider(tmp_path / "cache/component-packs", bundled_roots=(image,),
                                          payload_home=home)
    catalog = SimpleNamespace(artifact_provider=provider, locks={"pack.fixture": {"files": [entry]}})
    assert QualifiedComponentPackManager.unavailable_bundled_pack_ids.fget(catalog) == ()
    assert provider.payload_state(entry) == "address_only" and site.requests == [] and _store_files(tmp_path) == []
    in_folder = _put(tmp_path / "payload", "component-pack-assets/fixture/weights.bin", DATA)
    assert provider.payload_state(entry) == "folder_unhashed" and in_folder.exists() and _store_files(tmp_path) == []
    in_folder.unlink()
    final = provider.resolve(entry)
    assert final == tmp_path / "cache/artifacts/sha256" / entry["sha256"] / "weights.bin" and final.read_bytes() == DATA
    assert site.requests == ["/payload/component-pack-assets/fixture/weights.bin"]
    nowhere = QualifiedPackCacheProvider(tmp_path / "x", bundled_roots=(image,), payload_home=_home(tmp_path / "n")[0])
    with pytest.raises(ComponentPackError, match="bundled pack source is unavailable: .*component-pack-assets folder"):
        nowhere.resolve(_pack_entry(b"absent"))
    assert QualifiedComponentPackManager.unavailable_bundled_pack_ids.fget(
        SimpleNamespace(artifact_provider=nowhere, locks={"p": {"files": [_pack_entry(b"absent")]}})) == ("p",)


def _payload_env(monkeypatch, tmp_path):
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    for key, value in {"AR_PAYLOAD_HOME": "1", "AR_CACHE_ROOT": str(tmp_path / "cache"),
                       "AR_PAYLOAD_FOLDER": str(tmp_path / "payload"), "AR_LOG_ROOT": str(tmp_path / "logs")}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("AR_PAYLOAD_ADDRESS", raising=False)


@pytest.mark.parametrize("on", [False, True])
def test_wheels_a_wheel_in_the_image_is_used_as_today(wheel_graph, monkeypatch, tmp_path, on):
    system = wheel_graph
    if on:
        _payload_env(monkeypatch, tmp_path / "home")
    else:
        monkeypatch.setenv("AR_PAYLOAD_HOME", "0")
    assert system.graph.verified_wheel_paths(system.graph.plan(["python.fixture"])) == {
        "fixture-compat": system.wheel.resolve()}
    assert not (tmp_path / "home/cache").exists()


def test_wheels_from_the_payload_folder_checked_as_today_and_off_is_today(wheel_graph, monkeypatch, tmp_path):
    system = wheel_graph
    moved = tmp_path / "home/payload/python-wheels" / system.wheel.name
    moved.parent.mkdir(parents=True)
    system.wheel.rename(moved)
    monkeypatch.setenv("AR_PAYLOAD_HOME", "0")
    plan = system.graph.plan(["python.fixture"])
    with pytest.raises(SharedPythonGraphError, match="qualified wheel is unavailable"):
        system.graph.verified_wheel_paths(plan)
    _payload_env(monkeypatch, tmp_path / "home")
    paths = system.graph.verified_wheel_paths(plan)
    final = tmp_path / "home/cache/artifacts/sha256" / plan["wheel_inputs"][0]["sha256"] / system.wheel.name
    assert paths == {"fixture-compat": final} and final.read_bytes() == moved.read_bytes()
    final.unlink()
    _wheel(moved, name="other-name")  # Same place, other bytes: refused, and nothing lands in the store.
    with pytest.raises(SharedPythonGraphError, match=re.escape(system.wheel.name)):
        system.graph.verified_wheel_paths(plan)
    assert not final.exists()


@pytest.mark.parametrize("on", [False, True])
def test_ninfer_the_archive_in_the_image_is_used_as_today(monkeypatch, tmp_path, on):
    base = {"artifact": {"file_name": "ninfer-fixture.tar.gz", "bytes": len(DATA), "sha256": _sha(DATA)}}
    image = _put(tmp_path / "image/config/product/native-artifacts", "ninfer-fixture.tar.gz", DATA)
    monkeypatch.setattr(ninfer, "resolve_product_source_root", lambda: tmp_path / "image")
    monkeypatch.delenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", raising=False)
    if on:
        _payload_env(monkeypatch, tmp_path / "home")
    else:
        monkeypatch.setenv("AR_PAYLOAD_HOME", "0")
    assert ninfer.support_archive(base) == image
    assert not (tmp_path / "home/cache").exists()


def test_ninfer_from_the_payload_folder_and_off_is_today(monkeypatch, tmp_path):
    base = {"artifact": {"file_name": "ninfer-fixture.tar.gz", "bytes": len(DATA), "sha256": _sha(DATA)}}
    (tmp_path / "image/config/product/native-artifacts").mkdir(parents=True)
    monkeypatch.setattr(ninfer, "resolve_product_source_root", lambda: tmp_path / "image")
    monkeypatch.delenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", raising=False)
    _put(tmp_path / "home/payload/native-artifacts", "ninfer-fixture.tar.gz", DATA)
    monkeypatch.setenv("AR_PAYLOAD_HOME", "0")
    with pytest.raises(RuntimeError, match="keep the portable config assets with AR"):
        ninfer.support_archive(base)
    _payload_env(monkeypatch, tmp_path / "home")
    final = ninfer.support_archive(base)
    assert final == tmp_path / "home/cache/artifacts/sha256" / _sha(DATA) / "ninfer-fixture.tar.gz"
    assert final.read_bytes() == DATA
