"""Exercise installed-source navigation at the graph, service and private model-tool boundaries."""
import json
import os
import threading
import time
from pathlib import Path

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.implementation_graph import ImplementationGraphIndex
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.orchestrator_fabric import OrchestratorFabric

ROOT = Path(__file__).resolve().parents[2]
GRAPH = "src/agent_rocko/implementation_graph.py"


def put(root, path, data):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


@pytest.fixture
def installed(tmp_path):
    root = tmp_path / "installed"
    put(root, GRAPH, (ROOT / GRAPH).read_bytes())
    put(root, "config/product/application-services.json", b"{}")
    for directory in ("contracts", "engines", "packaging", "native/windows_guardian/src", "native/windows_guardian/resources"):
        (root / directory).mkdir(parents=True)
    for path in ("pyproject.toml", "native/windows_guardian/Cargo.toml", "native/windows_guardian/Cargo.lock",
                 "native/windows_guardian/build.rs", "src/agent_rocko/self_build_static_qualification.py",
                 "packaging/linux/requirements/qualified-core-cp314.lock",
                 "packaging/linux/requirements/qualified-foundation-cp314.lock"):
        put(root, path, b"")
    return root


def fabric_service(tmp_path, installed):
    fabric = OrchestratorFabric(state_root=tmp_path / "state", source_root=installed, build_id="base",
        instance_id="test", resource_broker=None, harness=None, operation_log=OperationDebugLog(tmp_path / "logs"))
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    return fabric, registry


def ask(registry, action, **fields):
    context = ApplicationServiceContext("inspect", ApplicationPrincipal.internal("user", ("implementation:read",)))
    reply = registry.invoke("implementation.read", context, dict(action=action, **fields))
    assert reply.ok, reply
    return reply.result


def eventually(check):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.025)
    pytest.fail("source index did not reach the expected state")


def test_startup_builds_and_republishes_without_refresh_requests(tmp_path, installed, monkeypatch):
    fabric, registry = fabric_service(tmp_path, installed)
    original = fabric.implementation_graph._inventory
    entered, proceed = threading.Event(), threading.Event()

    def inventory(*args):
        if fabric.implementation_graph.publication()["generation"] == "0":
            entered.set()
            assert proceed.wait(10)
        return original(*args)

    monkeypatch.setattr(fabric.implementation_graph, "_inventory", inventory)
    fabric.self_index.interval = 0.08
    monitor = fabric.prepare_self_index(registry).start()
    try:
        assert entered.wait(5)
        page = ask(registry, "search", query="refresh timed out")
        assert not page["hits"] and "empty" in page["index_state"] and "building" in page["index_state"]
        proceed.set()
        eventually(lambda: ask(registry, "search", query="refresh timed out")["index_state"].startswith("current"))
        assert ask(registry, "search", query="refresh timed out")["hits"][0]["path"] == GRAPH
        from agent_rocko import implementation_graph
        build_map = implementation_graph.rebuild_map
        publishing = []

        def publish(db):
            build_map(db)
            if db.execute("SELECT 1 FROM implementation_files WHERE path='new.py'").fetchone():
                publishing.append(int(db.execute("SELECT value FROM implementation_meta WHERE key='generation'").fetchone()[0]))
                # The writer has updated files, FTS and map in its uncommitted transaction.
                entered.set()
                assert proceed.wait(10)

        monkeypatch.setattr(implementation_graph, "rebuild_map", publish)
        entered.clear()
        proceed.clear()
        put(installed, "new.py", b"def newly_installed(): pass\n")
        revision = "a" * 64
        put(fabric.state_root, "application-updates/active.json",
            json.dumps(dict(source_revision=revision, base_build_id="base")).encode())
        assert entered.wait(5)
        old = ask(registry, "search", query="refresh timed out")
        assert old["generation"] == publishing[0] - 1 and old["hits"] and "building" in old["index_state"]
        peer = ImplementationGraphIndex(installed, fabric.implementation_graph.database_path)
        assert peer.search("refresh timed out").as_dict()["generation"] == old["generation"]
        proceed.set()
        eventually(lambda: ask(registry, "search", query="newly_installed")["index_state"].startswith(
            f"current for revision {revision}"))
        assert ask(registry, "search", query="newly_installed")["hits"][0]["path"] == "new.py"
    finally:
        proceed.set()
        monitor.stop()


def test_changed_file_marks_old_answers_and_withholds_old_symbol(tmp_path, installed):
    fabric, registry = fabric_service(tmp_path, installed)
    fabric.refresh_implementation()
    put(installed, GRAPH, b"def replacement(): pass\n")
    assert "behind" in ask(registry, "search", query="absent_marker")["index_state"]
    page = ask(registry, "search", query="refresh timed out")
    assert "behind" in page["index_state"] and "refresh" in page["index_state"]
    source = ask(registry, "source", path=GRAPH, symbol="_read_source")
    assert source["source_status"] == "changed" and "content" not in source
    assert "behind" in ask(registry, "map")["index_state"]


def test_own_scope_finds_ar_error_and_preserves_roles_and_legacy_cursor(tmp_path, installed):
    from agent_rocko.implementation_graph import _canonical_json, _cursor_encode
    from hashlib import sha256
    for path in ("engines/comfy/upstream/error.py", "config/product/donor-source/copy.py",
                 "config/product/harness-library/tq-tool-source/error.py"):
        put(installed, path, b'raise ValueError("refresh timed out")\n')
    graph = ImplementationGraphIndex(installed, tmp_path / "state/index.db")
    graph.refresh()
    hits = graph.search("refresh timed out").as_dict()["hits"]
    assert [h["path"] for h in hits] == [GRAPH] and hits[0]["kind"] == "own"
    for scope, count in (("own", 1), ("vendor", 1), ("donor", 2), ("all", 4)):
        hits = graph.search("refresh timed out", scope=scope).as_dict()["hits"]
        assert len(hits) == count
        files = graph.inventory(scope=scope)["files"]
        assert all(row["kind"] == scope or scope == "all" for row in files)
    material = {"inventory": "", "language": None, "role": None}
    cursor = _cursor_encode(1, sha256(_canonical_json(material)).hexdigest(), 1)
    assert graph.inventory(cursor=cursor)["files"] == graph.inventory(scope="all")["files"][1:]


def test_describe_of_real_fabric_is_byte_paged(tmp_path, installed):
    path = "src/agent_rocko/orchestrator_fabric.py"
    put(installed, path, (ROOT / path).read_bytes())
    graph = ImplementationGraphIndex(installed, tmp_path / "state/index.db")
    graph.refresh()
    cursor, names, relations = None, [], []
    while True:
        page = graph.describe(path, **({"cursor": cursor} if cursor else {}))
        assert len(json.dumps(page).encode()) < 65536
        names.extend(s["symbol_id"] for s in page["symbols"])
        relations.extend(page["relations"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(names) == len(set(names)) > 200 and len(relations) > 2500


def test_map_overview_and_prefix_describe_indexed_modules(tmp_path, installed):
    path = "src/agent_rocko/undocumented.py"
    put(installed, path, b"def register_service(): pass\n")
    graph = ImplementationGraphIndex(installed, tmp_path / "state/index.db")
    graph.refresh()
    overview = graph.map()
    assert len(json.dumps(overview).encode()) < 8192 and GRAPH in json.dumps(overview)
    modules = {m["path"]: m for m in graph.map(prefix="src/agent_rocko")["entries"]}
    assert all(not {"related_tests", "test_count", "declared_test_count"}.intersection(entry)
               for entry in [*modules.values(), *overview["entries"]])
    assert modules[path]["purpose"] == "Defines register_service"
    assert modules[GRAPH]["purpose"] == "Bounded incremental implementation and capability graph for Agent Rocko."


def test_private_capsule_reads_exact_symbol_and_obeys_file_boundary(tmp_path, installed):
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_discovery_versions import _context
    func = b"@staticmethod\r\ndef example():\r\n    return 42\r\n"
    put(installed, "code.py", b"# first\r\n" + func + b"# end\r\n")
    fabric, services = fabric_service(tmp_path, installed)
    fabric.refresh_implementation()
    fabric.create_capsule(capsule_id="reader", parent_capsule_id="rocko", capsule_kind="sub_orchestrator",
        origin="delegated", name="Reader", objective="Inspect source", isolation_level="logical", project_ids=(),
        capability_ids=("implementation.read",), can_create_children=False, max_descendant_depth=0, command_id="reader")
    private = fabric.capsule_workspace_root("reader")
    assert not (private / "code.py").exists()
    catalog = application_service_tool_catalog(services, principal_id="capsule/reader",
        allowed_capability_ids=("implementation.read",), discovery_version=134)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=134)
    tool = registry.resolve("application.implementation.read", "1.1.0")
    result = tool.handler(_context(private), {"payload": dict(action="source", path="code.py", symbol="example")})
    assert result["result"]["content"].encode() == func and result["result"]["hash_verified"]
    for path in ("../outside.py", "/outside.py", "C:/outside.py", "secrets/file.json", "artifacts/qa/stale.py"):
        with pytest.raises(ValueError):
            fabric.implementation_graph.source(path, start_line=1)


def test_on_demand_setting_saves_and_leaves_fresh_install_empty(tmp_path, installed, monkeypatch):
    from agent_rocko.harness_settings import defaults, normalize_settings
    from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
    from .test_endpoint_configuration_service import manager, context
    m = manager(tmp_path)
    m.load_pool()
    handle_endpoint_configuration(m, context(), dict(action="endpoints.harness_save", settings={**defaults(),
        "self_index": "on_demand"}, expected_revision=0, command_id="index-setting"))
    assert m.harness_settings.snapshot()["settings"]["self_index"] == "on_demand"
    with pytest.raises(ValueError, match="Self index"):
        normalize_settings({**defaults(), "self_index": "sometimes"})
    monkeypatch.setenv("AR_HARNESS_SELF_INDEX", "on_demand")
    fabric, services = fabric_service(tmp_path, installed)
    checked = threading.Event()
    monkeypatch.setattr(fabric.implementation_graph, "metadata_changed", lambda: checked.set())
    fabric.self_index.interval = 0.02
    worker = fabric.prepare_self_index(services).start()
    try:
        eventually(lambda: ask(services, "search", query="refresh").get("hits") is not None)
        assert not checked.wait(0.1)
        page = ask(services, "search", query="refresh timed out")
        assert not page["hits"] and "empty" in page["index_state"] and "refresh" in page["index_state"]
    finally:
        worker.stop()


def test_real_search_and_inventory_pages_fit_with_long_summaries(tmp_path, installed):
    # Count paging alone used to return over 64 KiB for both of these requests.
    names = []
    for i in range(165):
        path = f"pkg/module_{i:03}.py"
        names.append(path)
        body = '"""' + "inspect_marker " * 36 + '"""\n'
        body += "".join(f"def symbol_with_long_name_{n:03}(): pass\n" for n in range(48))
        put(installed, path, body.encode())
    graph = ImplementationGraphIndex(installed, tmp_path / "state/db")
    graph.refresh()
    for action, args, key in ((graph.inventory, {"prefix": "pkg"}, "files"),
                              (graph.search, {"query": "inspect_marker"}, "hits")):
        seen, cursor = [], None
        while True:
            page = action(**args, limit=200, cursor=cursor)
            if hasattr(page, "as_dict"):
                page = page.as_dict()
            assert len(json.dumps(page, ensure_ascii=False).encode()) <= 65536
            seen.extend(row["path"] for row in page[key])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert sorted(seen) == names


def test_source_pages_a_single_long_line_and_refuses_replaced_link(tmp_path, installed):
    import os
    directory = installed / "pkg"
    text = ("\u03bb" * 45000 + "\r\nnext\r\n").encode("utf-8")
    put(directory, "huge.txt", text)
    graph = ImplementationGraphIndex(installed, tmp_path / "state/db")
    graph.refresh()
    line, column, chunks = 1, 0, []
    while line is not None:
        page = graph.source("pkg/huge.txt", start_line=line, start_column=column)
        assert len(json.dumps(page, ensure_ascii=False).encode()) < 65536
        chunks.append(page["content"])
        line, column = page["next_start_line"], page["next_start_column"]
    assert "".join(chunks).encode() == text
    outside = tmp_path / "outside"
    directory.rename(outside)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(directory))
    else:
        directory.symlink_to(outside, target_is_directory=True)
    from agent_rocko.implementation_graph import ImplementationGraphIntegrityError
    with pytest.raises(ImplementationGraphIntegrityError, match="link|reparse"):
        graph.source("pkg/huge.txt", start_line=1)


def test_failed_background_scan_parks_until_manual_repair_then_watches(tmp_path, installed, monkeypatch):
    from agent_rocko.implementation_graph import ImplementationGraphPolicy
    fabric, services = fabric_service(tmp_path, installed)
    fabric.refresh_implementation()
    graph = fabric.implementation_graph
    original = graph.policy
    monkeypatch.setattr(graph, "policy", ImplementationGraphPolicy(max_files=1))
    fabric.self_index.interval = 0.04
    monitor = fabric.prepare_self_index(services).start()
    try:
        eventually(lambda: monitor.failure and not monitor.building)
        page = ask(services, "search", query="refresh timed out")
        assert page["hits"] and page["generation"] == 1
        assert "failed" in page["index_state"] and "file count exceeds" in page["index_state"]
        monkeypatch.setattr(graph, "policy", original)
        assert not monitor.stopping.wait(0.15)
        assert graph.publication()["generation"] == "1" and monitor.failure
        assert ask(services, "refresh")["index_state"].startswith("current")
        put(installed, "after.py", b"def after_manual_repair(): pass\n")
        eventually(lambda: ask(services, "search", query="after_manual_repair")["hits"])
    finally:
        monitor.stop()


def test_source_tool_discovery_retains_the_previous_catalog():
    from .test_mediated_application_services import _specialist_service
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry

    services = _specialist_service("implementation.read", [])
    def catalog(version):
        tools = application_service_tool_catalog(services, principal_id="capsule/reader", discovery_version=version)
        return default_mediated_tool_registry(application_tool_catalog=tools, discovery_version=version)

    # Exact fixture catalog measured on ba9e7a8, including both observer projections.
    assert catalog(133).catalog_sha256 == "6f140ef21284b76f7f8457cad2b85494c9b35321f8b18c6369822f0c456d3e5c"
    definition = catalog(134).resolve("application.implementation.read", "1.1.0").definition
    assert "Start with map" in definition.description and "matches all words literally" in definition.description



def test_reconciled_generation_supports_gap_assessment_across_reopen(tmp_path, installed, monkeypatch):
    from .test_self_build_workspace import _assess
    monkeypatch.setenv("AR_HARNESS_SELF_INDEX", "on_demand")
    fabric, registry = fabric_service(tmp_path, installed)
    fabric.reconcile_capabilities(registry)
    for current in (fabric, fabric_service(tmp_path, installed)[0]):
        graph = current.implementation_graph
        graph.publication()  # Open independently, as in a stdio reader.
        assert current.self_build.implementation_graph is graph
        assert current.self_index.state().startswith("current for revision base")
        existing = _assess(graph, "implementation.read")
        missing = _assess(graph, "example.missing")
        assert existing.observed_status == "implemented" and not existing.gap_present
        assert missing.observed_status == "absent" and missing.gap_present
        assert missing.source_revision == "base"


def _cut_power_during_capability_loop(tmp_path, installed, source_committed, cut_power):
    import os
    fabric, registry = fabric_service(tmp_path, installed)
    def interrupt(capability_id):
        source_committed.set()
        if cut_power.wait(30):
            os._exit(19)  # Release OS resources as a stopped process would; bypass Python cleanup.
        raise TimeoutError("parent did not release interrupted writer")
    fabric.implementation_graph.capability = interrupt
    fabric.reconcile_capabilities(registry)


def test_interrupted_reconciliation_holds_lease_and_reopens_behind(tmp_path, installed, monkeypatch):
    import multiprocessing
    from agent_rocko.implementation_graph import ImplementationGraphBusy
    from .test_self_build_workspace import _assess
    monkeypatch.setenv("AR_HARNESS_SELF_INDEX", "on_demand")
    fabric, registry = fabric_service(tmp_path, installed)
    fabric.reconcile_capabilities(registry)
    context = multiprocessing.get_context("spawn")
    source_committed, cut_power = context.Event(), context.Event()
    writer = context.Process(target=_cut_power_during_capability_loop,
                             args=(tmp_path, installed, source_committed, cut_power))
    writer.start()
    try:
        assert source_committed.wait(20)
        assert fabric.implementation_graph.publication()["generation"] == "2"
        with pytest.raises(ImplementationGraphBusy):
            fabric.implementation_graph.refresh()
    finally:
        cut_power.set()
        writer.join(10)
        if writer.is_alive():
            writer.terminate()
            writer.join()
    assert writer.exitcode == 19
    reopened, services = fabric_service(tmp_path, installed)
    assert ask(services, "status")["index_state"].startswith("behind")
    assert _assess(reopened.implementation_graph, "example.missing").unknown_reason == "index_behind"


@pytest.mark.parametrize("problem", ["damaged", "reader_lock"])
def test_existing_database_cannot_block_fabric_start(tmp_path, installed, problem, monkeypatch):
    import sqlite3
    path = tmp_path / "state/awareness/implementation.sqlite3"
    path.parent.mkdir(parents=True)
    reader = None
    if problem == "damaged":
        path.write_bytes(b"damaged rebuildable index")
    else:
        reader = sqlite3.connect(path)
        reader.execute("CREATE TABLE marker(value)")
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM marker").fetchall()
    events = []
    try:
        fabric, registry = fabric_service(tmp_path, installed)
        assert not list(path.parent.glob("implementation.sqlite3.corrupt-*"))
        assert not fabric.implementation_graph.is_open
        monkeypatch.setattr(fabric, "_emit", lambda **event: events.append(event["event_type"]))
        fabric.self_index.interval = 0.03
        monitor = fabric.prepare_self_index(registry).start()
        try:
            if reader:
                eventually(lambda: monitor.failure)
                assert "locked" in ask(registry, "status")["index_state"]
                assert events.count("awareness.implementation.refresh_failed") == 1
                assert not list(path.parent.glob("implementation.sqlite3.corrupt-*"))
                reader.close()
                reader = None

                def _refreshed():
                    ctx = ApplicationServiceContext(
                        "inspect", ApplicationPrincipal.internal("user", ("implementation:read",))
                    )
                    reply = registry.invoke("implementation.read", ctx, {"action": "refresh"})
                    return reply.ok and reply.result["index_state"].startswith("current")

                eventually(_refreshed)
            else:
                eventually(lambda: monitor.state().startswith("current"))
                saved, = path.parent.glob("implementation.sqlite3.corrupt-*")
                assert saved.read_bytes() == b"damaged rebuildable index"
                assert events.count("awareness.implementation.recovered") == 1
        finally:
            monitor.stop()
    finally:
        if reader is not None:
            reader.close()


@pytest.mark.parametrize("move_revision", [True, False])
def test_scan_retries_without_publishing_mixed_source(tmp_path, installed, monkeypatch, move_revision):
    from agent_rocko import implementation_graph
    fabric, registry = fabric_service(tmp_path, installed)
    file = put(installed, "moving.py", b"FIRST = 1\n")
    graph = fabric.implementation_graph
    if move_revision:
        monkeypatch.setattr(graph, "_new_watch", lambda: None)
    original = implementation_graph.rebuild_map
    attempts = []
    def change_after_scan(connection):
        original(connection)
        attempts.append(connection.execute("SELECT value FROM implementation_meta WHERE key='generation'").fetchone()[0])
        if len(attempts) == 1:
            file.write_bytes(b"OTHER = 2\n")
            if move_revision:
                put(fabric.state_root, "application-updates/active.json",
                    json.dumps(dict(source_revision="a" * 64, base_build_id="base")).encode())
    monkeypatch.setattr(implementation_graph, "rebuild_map", change_after_scan)
    fabric.reconcile_capabilities(registry)
    assert attempts == ["1", "1"]
    assert ask(registry, "source", path="moving.py", start_line=1)["content"] == "OTHER = 2\n"
    assert fabric.self_index.state().startswith("current for revision " + ("a" * 64 if move_revision else "base"))


def test_fallback_checks_metadata_rarely_and_ignores_excluded_writes(tmp_path, installed, monkeypatch):
    fabric, registry = fabric_service(tmp_path, installed)
    graph = fabric.implementation_graph
    class FailedWatch:
        handle = None
        def directory(self, path):
            pass
    monkeypatch.setattr(graph, "_new_watch", FailedWatch)
    monitor = fabric.self_index
    monitor.interval = 0.025
    checked = threading.Event()
    original = graph.metadata_changed
    def check():
        checked.set()
        return original()
    monkeypatch.setattr(graph, "metadata_changed", check)
    monitor = fabric.prepare_self_index(registry).start()
    try:
        eventually(lambda: monitor.state().startswith("current"))
        assert "5 minutes" in monitor.state()
        assert not checked.wait(0.15)
        generation = graph.publication()["generation"]
        put(installed, "unindexed.bin", b"ignored")
        monitor.next_metadata = 0
        assert checked.wait(2)
        assert graph.publication()["generation"] == generation
    finally:
        monitor.stop()


def test_live_watch_excluded_write_does_not_rehash(tmp_path, installed, monkeypatch):
    fabric, registry = fabric_service(tmp_path, installed)
    graph = fabric.implementation_graph
    fabric.reconcile_capabilities(registry)
    generation = int(graph.publication()["generation"])
    put(installed, "ignored.bin", b"irrelevant")
    eventually(lambda: graph.notification_state(generation))
    assert not graph.metadata_changed()
    assert graph.notification_state(generation) is False


def test_source_continuation_pins_bytes_and_range(tmp_path, installed):
    file = put(installed, "pages.py", b"VALUE = 1\n" * 400)
    fabric, registry = fabric_service(tmp_path, installed)
    fabric.reconcile_capabilities(registry)
    first = ask(registry, "source", path="pages.py", start_line=1, end_line=300)
    continuation = first["next_page"]
    assert continuation["indexed_sha256"] == first["indexed_sha256"]
    last = ask(registry, **continuation)
    assert last["content"] == "VALUE = 1\n" * 44 and last["next_page"] is None
    file.write_bytes(b"# inserted\n" + file.read_bytes())
    for refresh in (False, True):
        if refresh:
            fabric.reconcile_capabilities(registry)
        refused = ask(registry, **continuation)
        assert refused["source_status"] == "changed" and refused["restart_required"]
        assert "start again" in refused["guidance"].lower() and "content" not in refused



@pytest.mark.skipif(os.name != "nt", reason="Windows junction and handle check")
def test_junction_swap_verifies_the_open_handle_before_read(tmp_path, installed, monkeypatch):
    import _winapi
    import os
    from agent_rocko.implementation_graph import ImplementationGraphIntegrityError
    target = put(installed, "pkg/file.py", b"SAFE = True\n")
    graph = ImplementationGraphIndex(installed, tmp_path / "state/db")
    graph.refresh()
    outside = tmp_path / "outside"
    put(outside, target.name, b"OUTSIDE = True\n")
    resolve = Path.resolve
    moved = installed / "moved"
    def swap(path, *args, **kwargs):
        result = resolve(path, *args, **kwargs)
        if path == target and not moved.exists():
            target.parent.rename(moved)
            _winapi.CreateJunction(str(outside), str(target.parent))
        return result
    monkeypatch.setattr(Path, "resolve", swap)
    fdopen = os.fdopen
    from contextlib import contextmanager
    @contextmanager
    def guard(*args, **kwargs):
        with fdopen(*args, **kwargs) as stream:
            class OpenFile:
                fileno = stream.fileno
                def read(self, *_):
                    pytest.fail("read outside file before verifying its opened handle")
            yield OpenFile()
    monkeypatch.setattr(os, "fdopen", guard)
    with pytest.raises(ImplementationGraphIntegrityError, match="escaped"):
        graph.source("pkg/file.py", start_line=1)
