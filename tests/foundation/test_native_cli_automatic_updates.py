from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tarfile

import pytest

from agent_rocko import native_cli_upgrade_worker as worker
from agent_rocko.native_cli_compatibility import HELP_ARGUMENTS, REQUIRED_OPTIONS
from agent_rocko.native_cli_runtime import NativeCliRuntimeStore, read_bounded_json, write_document
from agent_rocko.native_cli_startup import NativeCliStartupUpdates


def release(monkeypatch, component, version, *, codex_extra_files=0):
    help_text = "Usage: fixture\nOptions:\n" + "\n".join("    " + option for option in sorted(REQUIRED_OPTIONS[component]))
    version_text = "codex-cli " + version if component == "cli.codex" else f"grok {version} (abcdef123456)"
    argument_case = ('--cwd*) echo \'{"type":"error","message":"Not signed in."}\'; '
                     'echo "Error: Not signed in." >&2; exit 1 ;;\n' if component == "cli.grok" else '')
    script = (f'#!/bin/sh\ncase "$*" in\n--version) echo "{version_text}" ;;\n'
              f'"{" ".join(HELP_ARGUMENTS[component])}") printf "%s\\n" "{help_text}" ;;\n'
              + argument_case + '*) exit 2 ;;\nesac\n').encode()
    if component == "cli.grok":
        archive = gzip.compress(script)
        payload = version.encode()
    else:
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as tar:
            files = {
                "bin/codex": script,
                "bin/codex-code-mode-host": b"#!/bin/sh\necho host\n",
                "codex-package.json": b'{}',
            }
            files.update({f"codex-resources/voice/file-{index:02}.txt": b"owned resource"
                          for index in range(codex_extra_files)})
            for name, contents in files.items():
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(contents), 0o755 if name.startswith("bin/") else 0o644
                tar.addfile(info, io.BytesIO(contents))
        archive = output.getvalue()
        name = "codex-package-x86_64-unknown-linux-musl.tar.gz"
        payload = json.dumps({"draft": False, "prerelease": False, "tag_name": "rust-v" + version,
            "assets": [{"name": name, "browser_download_url": f"https://github.com/openai/codex/releases/download/rust-v{version}/{name}",
                        "size": len(archive), "digest": "sha256:" + hashlib.sha256(archive).hexdigest()}]}).encode()
    calls = []

    def fetch(self, url, **kwargs):
        calls.append(url)
        return payload

    def download(url, destination, size, digest):
        calls.append("download")
        destination.write_bytes(archive)
        actual = hashlib.sha256(archive).hexdigest()
        assert size is None or size == len(archive)
        assert digest is None or digest == actual
        return len(archive), actual

    monkeypatch.setattr(worker.BoundedNativeCliUpdateFetcher, "fetch", fetch)
    monkeypatch.setattr(worker, "download", download)
    return calls


@pytest.mark.parametrize("component", ["cli.codex", "cli.grok"])
def test_each_start_checks_latest_and_only_changed_version_downloads(monkeypatch, tmp_path, component):
    store = NativeCliRuntimeStore(tmp_path)
    calls = release(monkeypatch, component, "1.2.3")
    worker.update(store, component)
    first = store.record(component)
    assert first["current"]["lock"]["target"]["version"] == "1.2.3"
    assert first["previous"] is None
    account = {"cli.codex": "Codex", "cli.grok": "Grok"}[component]
    assert read_bounded_json(store.directory(component) / "status.json")["notice"] == (
        f"{account}'s software is installed (version 1.2.3)."
    )
    assert not (store.directory(component) / "staging").exists()
    worker.update(store, component)
    assert calls.count("download") == 1
    assert len(calls) == 3  # two official checks, one download
    assert store.record(component) == first
    for version in ("1.2.4", "1.2.5"):
        release(monkeypatch, component, version)
        worker.update(store, component)
    record = store.record(component)
    assert record["current"]["lock"]["target"]["version"] == "1.2.5"
    assert record["previous"]["lock"]["target"]["version"] == "1.2.4"
    assert len(list(store.directory(component).glob("release-*"))) == 2


def test_codex_update_keeps_all_files_in_a_current_multi_resource_release(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.codex", "1.2.3", codex_extra_files=41)
    worker.update(store, "cli.codex")
    current = store.record("cli.codex")["current"]
    assert len(current["lock"]["payloads"]) == 44
    assert (store.directory("cli.codex") / current["directory"] /
            "codex-resources/voice/file-40.txt").read_bytes() == b"owned resource"


def test_failed_probe_and_failed_publication_preserve_working_release(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    original = store.record("cli.grok")
    calls = release(monkeypatch, "cli.grok", "1.2.4")
    probe = worker.probe_version
    monkeypatch.setattr(worker, "probe_version", lambda *a: (_ for _ in ()).throw(ValueError("bad version")))
    with pytest.raises(ValueError, match="bad version"):
        worker.update(store, "cli.grok")
    assert store.record("cli.grok") == original
    monkeypatch.setattr(worker, "probe_version", probe)
    from agent_rocko import native_cli_runtime as runtime
    write = runtime.write_document
    monkeypatch.setattr(runtime, "write_document", lambda *a: (_ for _ in ()).throw(OSError("publication failed")))
    with pytest.raises(OSError, match="publication failed"):
        worker.update(store, "cli.grok")
    assert store.record("cli.grok") == original
    # Simulate restart after a prepared tree was renamed but not published.
    monkeypatch.setattr(runtime, "write_document", write)
    worker.update(store, "cli.grok")
    assert store.record("cli.grok")["current"]["lock"]["target"]["version"] == "1.2.4"
    # Grok has no publisher digest, so a failed probe records a rejection and intentionally
    # bypasses the local archive cache on later attempts for that version.
    assert calls.count("download") == 3


def test_update_from_inside_a_live_call_publishes_and_the_call_keeps_its_release(monkeypatch, tmp_path):
    """AR has to be able to update the CLI its own turn is running on."""
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    calls = release(monkeypatch, "cli.grok", "1.2.4")
    with store.execution("cli.grok", "/missing/fallback") as first:
        with store.execution("cli.grok", "/missing/fallback") as second:
            assert first == second
            worker.update(store, "cli.grok")
            assert Path(first).is_file()
            assert store.record("cli.grok")["current"]["lock"]["target"]["version"] == "1.2.4"
            with store.execution("cli.grok", "/missing/fallback") as third:
                assert third != first and Path(third).is_file()
    assert "download" in calls
    assert read_bounded_json(store.directory("cli.grok") / "status.json")["phase"] == "updated"


def test_old_release_stays_until_no_call_can_be_running_it(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    with store.execution("cli.grok", "/missing/fallback") as oldest:
        for version in ("1.2.4", "1.2.5"):
            release(monkeypatch, "cli.grok", version)
            worker.update(store, "cli.grok")
        assert Path(oldest).is_file(), "A live call's release must outlive two updates"
        assert len(list(store.directory("cli.grok").glob("release-*"))) == 3
    # The next check clears it even when nothing newer is published.
    worker.update(store, "cli.grok")
    assert read_bounded_json(store.directory("cli.grok") / "status.json")["phase"] == "current"
    assert not Path(oldest).exists()
    assert len(list(store.directory("cli.grok").glob("release-*"))) == 2


def test_startup_housekeeping_drops_only_what_the_record_no_longer_names(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    with store.execution("cli.grok", "/missing/fallback"):
        for version in ("1.2.4", "1.2.5"):
            release(monkeypatch, "cli.grok", version)
            worker.update(store, "cli.grok")
    named = store.record("cli.grok")
    NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path)).prune_unused()
    assert {path.name for path in store.directory("cli.grok").glob("release-*")} == {
        named["current"]["directory"], named["previous"]["directory"]}
    assert store.record("cli.grok") == named


def test_startup_housekeeping_keeps_a_verified_download_for_the_retry(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    work = store.directory("cli.grok") / "staging"
    work.mkdir()
    (work / "download").write_bytes(b"verified archive")
    (work / "download.json").write_text("{}", encoding="utf-8")
    NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path)).prune_unused()
    assert (work / "download").read_bytes() == b"verified archive"
    assert not list(store.directory("cli.grok").glob("retired-*"))


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def test_startup_reads_each_installed_cli_program_once(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    log = _Log()
    startup = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path, operation_log=log))
    reads = []
    real = os.read
    monkeypatch.setattr("agent_rocko.native_cli_startup.os.read", lambda fd, n: reads.append(n) or real(fd, n))
    startup.startup_housekeeping(lambda: ["cli.grok", "cli.codex"])
    with store.execution("cli.grok", None) as path:
        size = Path(path).stat().st_size
    row, = log.rows  # Codex has no release here, so only Grok is read.
    assert row["event_type"] == "native_cli.prewarmed" and row["outcome"] == "completed"
    assert row["details"]["component_id"] == "cli.grok" and row["details"]["bytes"] == size > 0
    assert reads and set(reads) == {4 * 1024 * 1024}


def test_only_programs_agents_use_are_read_rockos_first(monkeypatch, tmp_path):
    from agent_rocko.native_cli_startup import route_components
    agent = lambda cid, ref, kind="worker": SimpleNamespace(capsule_id=cid, model_route_ref=ref, capsule_kind=kind)
    routes = [{"route_ref": "model-route:cli/grok47-medium", "provider_id": "xai.grok-cli"},
              {"route_ref": "model-route:worker", "provider_id": "anthropic.claude-sdk"},
              {"route_ref": "model-route:cli/codex", "provider_id": "openai.codex-cli"},
              {"route_ref": "endpoint:groq", "provider_id": "groq"}]
    capsules = [agent("w1", None), agent("w2", "endpoint:groq"), agent("rocko", "model-route:cli/grok47-medium", "orchestrator"),
                agent("w3", None)]
    assert route_components(capsules, routes) == ["cli.grok", "cli.claude"]  # Codex: no agent uses it.
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    log = _Log()
    startup = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path, operation_log=log))
    startup.startup_housekeeping(lambda: [])
    assert log.rows == []  # Grok is installed, but no agent uses it.
    startup.startup_housekeeping(lambda: 1 / 0)  # A failed question never fails the start.
    assert log.rows == []


def test_the_program_read_waits_for_the_page_and_never_for_long_without_one(monkeypatch, tmp_path):
    # Source190 (P186R): reading the CLI programs while the page loaded stalled every request's log write.
    import threading
    import time
    from agent_rocko import native_cli_startup
    from agent_rocko.first_party_ui import FIRST_PAGE_SESSION, FirstPartyUiSessionAuthority
    startup = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path, operation_log=_Log()))
    reads = []
    monkeypatch.setattr(startup, "warm_installed", lambda components: reads.append((time.monotonic(), components)))
    monkeypatch.setattr(native_cli_startup, "PREWARM_AFTER_PAGE_SECONDS", 0.2)
    page = threading.Event()
    opened = []
    threading.Timer(0.3, lambda: (opened.append(time.monotonic()), page.set())).start()
    startup.startup_housekeeping(lambda: ["cli.grok"], page)
    (read_at, components), = reads
    assert components == ["cli.grok"] and read_at - opened[0] >= 0.2  # After the page, and after its first reads.
    monkeypatch.setattr(native_cli_startup, "PREWARM_PAGE_WAIT_SECONDS", 0.1)
    started = time.monotonic()
    startup.startup_housekeeping(lambda: ["cli.grok"], threading.Event())  # No page: it reads anyway.
    assert len(reads) == 2 and reads[1][0] - started < 0.2 + 0.1 + 1
    startup.cancel.set()  # A stop during the wait ends it at once.
    monkeypatch.setattr(native_cli_startup, "PREWARM_AFTER_PAGE_SECONDS", 30.0)
    started = time.monotonic()
    startup.startup_housekeeping(lambda: ["cli.grok"], page)
    assert time.monotonic() - started < 5
    # A page's session is what opens the wait.
    FIRST_PAGE_SESSION.clear()  # Another test in this process may have opened a session already.
    FirstPartyUiSessionAuthority(("system:read",), audit_sink=lambda _row: None).issue_or_resume(None)
    assert FIRST_PAGE_SESSION.is_set()


def test_with_the_startup_read_off_nothing_is_read_and_pruning_still_runs(monkeypatch, tmp_path):
    # Source202: the person can turn the startup read off; the first call then loads the CLI as before.
    startup = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path, operation_log=_Log()))
    pruned, reads = [], []
    monkeypatch.setattr(startup, "prune_unused", lambda: pruned.append(1))
    monkeypatch.setattr(startup, "warm_installed", lambda components: reads.append(components))
    monkeypatch.setenv("AR_NATIVE_CLI_PREWARM", "0")
    startup.startup_housekeeping(lambda: ["cli.grok"])
    assert pruned == [1] and reads == []
    monkeypatch.delenv("AR_NATIVE_CLI_PREWARM")
    startup.startup_housekeeping(lambda: ["cli.grok"])
    assert pruned == [1, 1] and reads == [["cli.grok"]]


def test_program_read_stops_with_the_app_and_skips_a_busy_release(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    log = _Log()
    startup = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path, operation_log=log))
    with store.lock("cli.grok", writer=True):  # An update owns the release: skip it, don't wait or fail.
        startup.warm_installed()
    assert log.rows == []
    real = os.read

    def read_then_stop(fd, n):  # The app stops during the read: it ends after this chunk.
        startup.cancel.set()
        return real(fd, n)

    monkeypatch.setattr("agent_rocko.native_cli_startup.os.read", read_then_stop)
    startup.warm_installed()
    row, = log.rows
    assert row["outcome"] == "stopped" and row["details"]["component_id"] == "cli.grok"
    startup.warm_installed()  # Stopped before it starts: nothing is read.
    assert len(log.rows) == 1


def test_a_call_waits_briefly_for_a_cleanup_rename_and_never_long(monkeypatch, tmp_path):
    import threading
    import time
    from agent_rocko import native_cli_runtime as runtime
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    held, done = threading.Event(), threading.Event()

    def cleanup(seconds):
        with store.lock("cli.grok", writer=True):  # The rename window.
            held.set()
            time.sleep(seconds)
        done.set()

    threading.Thread(target=cleanup, args=(0.3,)).start()
    assert held.wait(5)
    with store.execution("cli.grok", "/missing/bootstrap") as executable:  # Waits for the rename, then runs.
        assert done.is_set() and executable != "/missing/bootstrap"
    monkeypatch.setattr(runtime, "EXECUTION_WAIT_SECONDS", 0.2)
    held.clear()
    done.clear()
    threading.Thread(target=cleanup, args=(1.0,)).start()
    assert held.wait(5)
    started = time.monotonic()
    with pytest.raises(BlockingIOError):  # A long hold still ends the wait, as before.
        with store.execution("cli.grok", "/missing/bootstrap"):
            pass
    assert time.monotonic() - started < 0.9
    assert done.wait(5)


def test_old_release_is_deleted_after_the_lock_is_released(monkeypatch, tmp_path):
    from agent_rocko import native_cli_runtime as runtime
    store = NativeCliRuntimeStore(tmp_path)
    for version in ("1.2.3", "1.2.4"):
        release(monkeypatch, "cli.grok", version)
        worker.update(store, "cli.grok")
    real, seen = runtime.shutil.rmtree, []

    def spy(path, *args, **kwargs):
        if Path(path).name.startswith("retired-"):
            with store.lock("cli.grok"):  # A new call could start during the delete.
                seen.append(Path(path).name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(runtime.shutil, "rmtree", spy)
    release(monkeypatch, "cli.grok", "1.2.5")
    worker.update(store, "cli.grok")
    assert len(seen) == 1
    assert not list(store.directory("cli.grok").glob("retired-*"))


def test_cleanup_fault_after_publishing_never_reports_failure(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    monkeypatch.setattr(store, "clean", lambda *a: (_ for _ in ()).throw(ValueError("CLI runtime directory exceeds its entry bound")))
    release(monkeypatch, "cli.grok", "1.2.4")
    worker.update(store, "cli.grok")
    assert store.record("cli.grok")["current"]["lock"]["target"]["version"] == "1.2.4"
    state = read_bounded_json(store.directory("cli.grok") / "status.json")
    assert state["phase"] == "updated"
    assert state["notice"] == (
        "Grok's software is installed (version 1.2.4) and works. "
        "Cleaning up the older copy did not finish; AR will try again at the next update."
    )


def test_failed_update_leaves_only_the_verified_download(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    release(monkeypatch, "cli.grok", "1.2.4")
    monkeypatch.setattr(worker, "probe_version", lambda *a: (_ for _ in ()).throw(ValueError("bad version")))
    with pytest.raises(ValueError, match="bad version"):
        worker.update(store, "cli.grok")
    assert sorted(path.name for path in (store.directory("cli.grok") / "staging").iterdir()) == ["download", "download.json"]


def test_adapter_reselects_current_release_at_each_dispatch(monkeypatch, tmp_path):
    from agent_rocko.native_cli_provider import GrokCliModelAdapter
    from agent_rocko.model_provider import ModelRequest, ModelMessage
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    adapter = GrokCliModelAdapter(executable="/missing/bootstrap", workspace_root=tmp_path,
                                  scratch_root=tmp_path, managed_cli_state_root=tmp_path)
    paths = []
    def execute(bound, *a, **kw):
        with pytest.raises(BlockingIOError):
            with store.lock("cli.grok", writer=True):
                pass
        paths.append(bound.executable)
    monkeypatch.setattr(GrokCliModelAdapter, "_execute_pinned", execute)
    request = ModelRequest("test-update", (ModelMessage("user", "test"),))
    adapter.execute(request)
    release(monkeypatch, "cli.grok", "1.2.4")
    worker.update(store, "cli.grok")
    adapter.execute(request)
    assert paths[0] != paths[1]
    assert adapter.executable == "/missing/bootstrap"


def test_first_install_never_falls_back_to_an_unrelated_path_cli(monkeypatch, tmp_path):
    from agent_rocko.harness_bootstrap import _native_cli_executable
    from agent_rocko.native_cli_provider import GrokCliModelAdapter
    from agent_rocko.model_provider import ModelRequest, ModelMessage
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    executable = unrelated / "grok"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(unrelated))
    monkeypatch.delenv("AR_HARNESS_WORKER_EXECUTABLE", raising=False)
    monkeypatch.setenv("AR_COMPONENT_ROOT", str(tmp_path / "managed"))
    fallback = _native_cli_executable("AR_HARNESS_WORKER", "grok_cli", tmp_path)
    assert Path(fallback) == tmp_path / "managed/components/cli.grok/bin/grok"
    adapter = GrokCliModelAdapter(executable=fallback, workspace_root=tmp_path,
                                  scratch_root=tmp_path, managed_cli_state_root=tmp_path)
    with pytest.raises(ValueError, match="executable is unavailable"):
        adapter.execute(ModelRequest("first-install", (ModelMessage("user", "test"),)))


@pytest.mark.parametrize("mode", ["traversal", "link", "oversize", "duplicate"])
def test_archive_rejects_unsafe_or_unbounded_members(tmp_path, monkeypatch, mode):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("../outside" if mode == "traversal" else "bin/codex")
        info.size, info.mode = 20, 0o755
        if mode == "link":
            info.type, info.linkname, info.size = tarfile.SYMTYPE, "/outside", 0
        tar.addfile(info, io.BytesIO(b"x" * 20))
        if mode == "duplicate":
            tar.addfile(info, io.BytesIO(b"x" * 20))
    if mode == "oversize":
        monkeypatch.setattr(worker, "MAX_RELEASE_BYTES", 10)
    with pytest.raises(ValueError):
        worker.extract("cli.codex", "1.2.3", archive, tmp_path / "tree")
    assert not (tmp_path.parent / "outside").exists()


def test_published_digest_is_required_and_mismatched_download_rejected(tmp_path, monkeypatch):
    payload = json.dumps({"draft": False, "prerelease": False, "tag_name": "rust-v1.2.3", "assets": []}).encode()
    with pytest.raises(ValueError, match="unique Linux package"):
        worker.release_asset("cli.codex", payload)
    class Response(io.BytesIO):
        status = 200
        headers = {"Content-Length": "4"}
    monkeypatch.setattr(worker.urllib.request, "build_opener", lambda *a: SimpleNamespace(open=lambda *a, **kw: Response(b"data")))
    with pytest.raises(ValueError, match="integrity"):
        worker.download("https://github.com/file", tmp_path / "artifact", 4, "0" * 64)


def test_active_record_rejects_null_current_and_symlink_root(tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    write_document(store.directory("cli.grok") / "active.json", {"schema_version": 1, "current": None, "previous": None})
    with pytest.raises(ValueError):
        store.record("cli.grok")
    other = tmp_path / "other"
    other.mkdir()
    (store.root / "cli.codex").symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        store.directory("cli.codex")


def test_update_diagnostics_have_a_finite_retention_bound(tmp_path):
    from agent_rocko.native_cli_startup import prune_update_logs
    for number in range(6):
        (tmp_path / f"system-{number:024x}.log").write_text("diagnostic", encoding="utf-8")
    unrelated = tmp_path / "keep.txt"
    unrelated.write_text("unrelated", encoding="utf-8")
    prune_update_logs(tmp_path)
    assert len(list(tmp_path.glob("system-*.log"))) == 3
    assert unrelated.read_text(encoding="utf-8") == "unrelated"


def test_requested_update_runs_owned_process_and_stop_cancels(monkeypatch, tmp_path):
    from agent_rocko import native_cli_startup as startup
    from agent_rocko.resource_contracts import ResourceVector
    import threading
    calls, entered, finished = [], threading.Event(), threading.Event()
    class Runner:
        def __init__(self, broker, root, **kwargs):
            assert kwargs["containment"] == "exact-containment"
        def run(self, request, argv, **kwargs):
            calls.append((request, argv))
            entered.set()
            assert kwargs["cancellation"].wait(3)
            return SimpleNamespace(status="cancelled", log_path="bounded-log")
    monkeypatch.setattr(startup, "ResourceGovernedNativeProcessRunner", Runner)
    config = SimpleNamespace(owner_instance_id="test-owner", activity_resources={"component_download": ResourceVector(100, 1048576, 0, 0, 0, {}), "component_probe": ResourceVector(250, 2097152, 1, 1048576, 1048576, {})})
    composition = SimpleNamespace(state_root=tmp_path, log_root=tmp_path / "logs", resource_configuration=config,
                                  resource_broker="broker", containment="exact-containment",
                                  operation_log=SimpleNamespace(emit=lambda **kw: None))
    authority = NativeCliStartupUpdates(composition)
    request = threading.Thread(target=lambda: (authority.run_selected(["cli.codex"], threading.Event()), finished.set()))
    request.start()
    assert entered.wait(3)
    assert authority.stop() == {"status": "stopped"}
    assert finished.wait(3)
    request.join(timeout=3)
    assert len(calls) == 1
    assert calls[0][1][1:5] == ["-I", "-B", "-m", "agent_rocko.native_cli_upgrade_worker"]
    assert "--refresh-catalog" in calls[0][1], 'An asked-for update refreshes the model list'
    assert calls[0][0].requested.cpu_millicores == 250
    assert calls[0][0].requested.ram_bytes == 2097152
    assert calls[0][0].requested.process_slots == 1
    assert [row["update_phase"] for row in authority.observe()["components"] if row["component_id"] == "cli.codex"] == ["cancelled"]


def test_startup_never_runs_cli_updates(tmp_path):
    """User decision 2026-10-31: first install and updates run only when asked."""
    import re
    source = (Path(__file__).parents[2] / "src/agent_rocko/cli.py").read_text(encoding="utf-8")
    assert re.search(r"native_cli_updates\.(start|run_selected|_run)\(", source) is None
    authority = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path))
    assert not hasattr(authority, "start")
    view = authority.observe()
    assert view["automatic_check_on_startup"] is False and view["automatic_installation"] is False


def test_unchecked_cli_reads_as_not_checked_and_stopped_update_is_not_live(tmp_path):
    authority = NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path))
    rows = {row["component_id"]: row for row in authority.observe()["components"]}
    assert {row["update_phase"] for row in rows.values()} == {"not_checked"}
    write_document(authority.store.directory("cli.grok") / "status.json",
                   {"phase": "downloading", "latest_version": None, "checked_at_ns": 0, "detail": "Downloading grok."})
    row = next(r for r in authority.observe()["components"] if r["component_id"] == "cli.grok")
    assert row["update_phase"] == "cancelled" and "Runtime updates" in row["detail"]


def test_agent_can_ask_to_install_or_update_a_cli_from_discovery_93():
    from agent_rocko.mediated_application_services import _typed_request
    from agent_rocko.runtime_update_service import MANAGE_ACTIONS
    tool = "application.components.update_cli"
    assert _typed_request(tool, "rocko", discovery_version=92) is None
    request = _typed_request(tool, "rocko", discovery_version=93)
    assert request["action"] == "runtime_cli_update" and request["action"] in MANAGE_ACTIONS
    assert request["effect"] == "external_effect", "A download needs the user's approval"
    assert request["schema"]["properties"]["component_ids"]["items"]["enum"] == ["cli.codex", "cli.grok", "cli.claude", "cli.antigravity"]
    assert set(request["schema"]["required"]) == {"component_ids", "confirmed", "operation_id"}


def test_release_bound_fits_the_real_codex_package():
    # Codex 0.166.0 unpacks to 541,070,742 bytes in 52 members, and failed against the old 512 MiB bound.
    from agent_rocko.native_cli_runtime import MAX_RELEASE_BYTES
    assert MAX_RELEASE_BYTES > 541_070_742 * 2
    assert worker.MAX_MEMBERS > 52 * 2


def test_update_claim_combines_download_probe_and_release_without_mutating_configuration():
    from agent_rocko.native_cli_startup import cli_update_resources
    from agent_rocko.resource_contracts import ResourceVector
    config = SimpleNamespace(activity_resources={
        'component_download': ResourceVector(100,64,0,0,64,{},network_receive_bytes_per_second=64),
        'component_probe': ResourceVector(250,256,1,32,8,{}),
        'component_release': ResourceVector(100,64,0,64,64,{})})
    before = {k:v.as_dict() for k,v in config.activity_resources.items()}
    claim = cli_update_resources(config)
    assert claim == ResourceVector(250,256,1,64,64,{},network_receive_bytes_per_second=64)
    assert {k:v.as_dict() for k,v in config.activity_resources.items()} == before
