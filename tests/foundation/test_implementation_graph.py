from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.implementation_graph import (
    CapabilityImplementationRecord,
    ImplementationGraphIndex,
    ImplementationGraphPolicy,
    ImplementationGraphStaleCursor,
)


ROOT = Path(__file__).resolve().parents[2]


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "docs").mkdir()
    (root / "src/service.py").write_text(
        """import json
from pathlib import Path

class Service:
    def execute(self, payload):
        return json.dumps(payload)

def build_service():
    return Service()
""",
        encoding="utf-8",
    )
    (root / "src/router.py").write_text(
        """from .service import build_service

def route_request(payload):
    return build_service().execute(payload)
""",
        encoding="utf-8",
    )
    (root / "tests/test_service.py").write_text(
        """from src.service import build_service

def test_build_service():
    assert build_service()
""",
        encoding="utf-8",
    )
    (root / "docs/architecture.md").write_text(
        "# Architecture\n\nThe route_request capability uses Service.execute.\n",
        encoding="utf-8",
    )
    (root / ".env").write_text("TOKEN=must-not-index\n", encoding="utf-8")
    return root


def _index(tmp_path: Path):
    root = _workspace(tmp_path)
    return root, ImplementationGraphIndex(
        root,
        tmp_path / "state" / "implementation.sqlite3",
        policy=ImplementationGraphPolicy(max_refresh_seconds=30),
    )


def test_refresh_builds_bounded_file_symbol_relation_and_search_graph(tmp_path: Path):
    _, index = _index(tmp_path)
    result = index.refresh()
    assert result.indexed_files == 4
    assert result.skipped_files == 1
    assert result.symbol_count >= 5
    assert result.relation_count >= 4
    assert index.verify() == {
        "ok": True,
        "generation": 1,
        "files": 4,
        "symbols": result.symbol_count,
        "relations": result.relation_count,
        "capabilities": 0,
        "policy_sha256": result.policy_sha256,
    }
    page = index.search("route_request Service", limit=10)
    assert {item.path for item in page.hits} >= {
        "docs/architecture.md",
        "src/router.py",
    }
    description = index.describe("src/service.py")
    names = {item["qualified_name"] for item in description["symbols"]}
    assert {"Service", "Service.execute", "build_service"} <= names
    targets = {item["target_name"] for item in description["relations"]}
    assert "json.dumps" in targets
    with pytest.raises(ValueError, match="normalized"):
        index.describe("../outside.py")


def test_inventory_describe_links_and_stale_sources_share_one_index(tmp_path):
    root, index = _index(tmp_path)
    (root / "src/player.js").write_text("// Play one media item.\nexport function play() {}\n", encoding="utf-8")
    (root / "tests/player.test.mjs").write_text("import {play} from '../src/player.js';\n", encoding="utf-8")
    index.refresh()
    page = index.inventory(prefix="src", limit=1)
    assert len(page["files"]) == 1 and page["next_cursor"]
    assert page["files"][0]["summary"] == "Play one media item."
    second = index.inventory(prefix="src/", limit=1, cursor=page["next_cursor"])
    assert second["files"][0]["path"] != page["files"][0]["path"]
    with pytest.raises(ImplementationGraphStaleCursor):
        index.inventory(prefix="tests", cursor=page["next_cursor"])
    description = index.describe("src/player.js")
    assert description["source_status"] == "current"
    assert description["analysis_kind"] == "lexical_hints"
    assert description["related_tests"] == ["tests/player.test.mjs"]
    assert [s["qualified_name"] for s in description["symbols"]] == ["play"]
    python = index.describe("src/service.py")
    assert python["related_tests"] == ["tests/test_service.py"]
    assert {row["path"] for row in python["incoming"]} == {"src/router.py", "tests/test_service.py"}
    (root / "src/player.js").write_text("export function stop() {}\n", encoding="utf-8")
    stale = index.describe("src/player.js")
    assert stale["requires_refresh"] and stale["source_status"] == "changed"
    assert not stale["symbols"] and not stale["incoming"]
    index.refresh()
    with pytest.raises(ImplementationGraphStaleCursor):
        index.inventory(prefix="src", cursor=page["next_cursor"])
    assert index.describe("src/player.js")["symbols"][0]["qualified_name"] == "stop"
    (root / "src/player.js").unlink()
    assert index.describe("src/player.js")["source_status"] == "missing"


def test_analysis_upgrade_reindexes_existing_bytes_once(tmp_path, monkeypatch):
    root, index = _index(tmp_path)
    (root / "src/service.py").write_text('"""Service ownership."""\ndef run(): pass\n', encoding="utf-8")
    index.refresh()
    with sqlite3.connect(index.database_path) as connection:
        connection.execute("DELETE FROM implementation_meta WHERE key='analysis_version'")
        connection.execute("ALTER TABLE implementation_files DROP COLUMN summary")
    index = ImplementationGraphIndex(root, index.database_path, policy=index.policy)
    upgraded = index.refresh()
    assert upgraded.changed_files == 4
    assert index.describe("src/service.py")["file"]["summary"] == "Service ownership."
    assert index.refresh().changed_files == 0


def test_source_read_bounds_growth_after_open_check(tmp_path, monkeypatch):
    import agent_rocko.implementation_graph as graph
    target = tmp_path / "growing.py"
    target.write_bytes(b"x = 1\n")
    original = graph.os.open
    changed = False
    def growing(path, flags, *args, **kwargs):
        nonlocal changed
        if not changed and (str(path) == str(target) or str(path) == target.name):
            changed = True
            target.write_bytes(b"x" * 1024)
        return original(path, flags, *args, **kwargs)
    monkeypatch.setattr(graph.os, "open", growing)
    with pytest.raises(graph.ImplementationGraphIntegrityError, match="changed while opening|byte bound"):
        graph._read_source(tmp_path, target.name, 64)


def test_refresh_indexes_legal_redefinitions_with_distinct_stable_symbols(
    tmp_path: Path,
):
    root, index = _index(tmp_path)
    source = root / "src/redefined.py"
    source.write_text(
        """def choose(value):
    return value

def choose(value):
    return value * 2

class Handler:
    def run(self):
        return 1

    def run(self):
        return 2
""",
        encoding="utf-8",
    )

    index.refresh()
    first = index.describe("src/redefined.py")["symbols"]
    first_by_name = {
        name: [item for item in first if item["qualified_name"] == name]
        for name in ("choose", "Handler.run")
    }
    assert [item["line"] for item in first_by_name["choose"]] == [1, 4]
    assert [item["line"] for item in first_by_name["Handler.run"]] == [8, 11]
    for definitions in first_by_name.values():
        assert len({item["symbol_id"] for item in definitions}) == 2

    first_ids = [item["symbol_id"] for item in first]
    index.refresh()
    second_ids = [
        item["symbol_id"]
        for item in index.describe("src/redefined.py")["symbols"]
    ]
    assert second_ids == first_ids


def test_refresh_is_incremental_and_query_cursor_is_generation_bound(tmp_path: Path):
    root, index = _index(tmp_path)
    first = index.refresh()
    page = index.search("build_service", limit=1)
    assert page.next_cursor is not None
    second_page = index.search("build_service", limit=1, cursor=page.next_cursor)
    assert second_page.hits

    second = index.refresh()
    assert second.generation == first.generation + 1
    assert second.changed_files == 0
    with pytest.raises(ImplementationGraphStaleCursor):
        index.search("build_service", limit=1, cursor=page.next_cursor)

    (root / "src/router.py").write_text(
        """from .service import build_service

def route_request(payload):
    service = build_service()
    return service.execute({"wrapped": payload})
""",
        encoding="utf-8",
    )
    third = index.refresh()
    assert third.changed_files == 1
    assert index.search("wrapped payload").hits[0].path == "src/router.py"


def test_capability_record_binds_files_routes_dependencies_tests_and_evidence(
    tmp_path: Path,
):
    _, index = _index(tmp_path)
    index.refresh()
    record = CapabilityImplementationRecord(
        schema_version=1,
        capability_id="capability.route-request",
        display_name="Route Request",
        status="implemented",
        owner_capsule_id="rocko",
        build_id="build-1",
        ingress_routes=("/api/route",),
        tool_ids=("route.request",),
        file_paths=("src/router.py", "src/service.py"),
        dependency_ids=("python.stdlib.json",),
        model_route_ids=(),
        test_ids=("tests/test_service.py::test_build_service",),
        permission_ids=("workspace.read",),
        evidence_sha256=("a" * 64,),
        revision=0,
        updated_at_ns=1_000_000_000,
    )
    assert index.register_capability(record, expected_revision=None) == record
    assert index.capability(record.capability_id) == record
    assert index.describe("src/router.py")["capability_ids"] == [
        "capability.route-request"
    ]
    assert any(
        "capability.route-request" in hit.capability_ids
        for hit in index.search("route_request").hits
    )

    replacement = CapabilityImplementationRecord(
        **{
            **record.as_dict(),
            "status": "partial",
            "revision": 1,
            "updated_at_ns": 2_000_000_000,
            "ingress_routes": tuple(record.ingress_routes),
            "tool_ids": tuple(record.tool_ids),
            "file_paths": tuple(record.file_paths),
            "dependency_ids": tuple(record.dependency_ids),
            "model_route_ids": tuple(record.model_route_ids),
            "test_ids": tuple(record.test_ids),
            "permission_ids": tuple(record.permission_ids),
            "evidence_sha256": tuple(record.evidence_sha256),
        }
    )
    with pytest.raises(ImplementationGraphStaleCursor, match="revision"):
        index.register_capability(replacement, expected_revision=99)
    index.register_capability(replacement, expected_revision=0)
    assert index.capability(record.capability_id).status == "partial"


def test_capability_hash_tampering_and_missing_files_fail_closed(tmp_path: Path):
    _, index = _index(tmp_path)
    index.refresh()
    record = CapabilityImplementationRecord(
        1,
        "capability.test",
        "Test",
        "implemented",
        "rocko",
        "build-1",
        (),
        (),
        ("src/service.py",),
        (),
        (),
        (),
        (),
        ("b" * 64,),
        0,
        1_000_000_000,
    )
    index.register_capability(record, expected_revision=None)
    connection = sqlite3.connect(index.database_path)
    connection.execute(
        "UPDATE implementation_capabilities SET record_sha256=? WHERE capability_id=?",
        ("0" * 64, record.capability_id),
    )
    connection.commit()
    connection.close()
    with pytest.raises(Exception, match="hash mismatch"):
        index.capability(record.capability_id)

    missing = CapabilityImplementationRecord(
        **{
            **record.as_dict(),
            "capability_id": "capability.missing",
            "file_paths": ("missing.py",),
            "ingress_routes": (),
            "tool_ids": (),
            "dependency_ids": (),
            "model_route_ids": (),
            "test_ids": (),
            "permission_ids": (),
            "evidence_sha256": tuple(record.evidence_sha256),
        }
    )
    with pytest.raises(ValueError, match="unindexed"):
        index.register_capability(missing, expected_revision=None)


def test_fts_operator_input_is_literal_and_never_turns_into_query_syntax(
    tmp_path: Path,
):
    _, index = _index(tmp_path)
    index.refresh()
    assert index.search('route_request") OR *').hits == ()
    with pytest.raises(ValueError, match="searchable terms"):
        index.search("*** ((( --")


def test_implementation_graph_outputs_match_published_contract(tmp_path: Path):
    _, index = _index(tmp_path)
    refresh = index.refresh()
    record = CapabilityImplementationRecord(
        1,
        "capability.route-request",
        "Route Request",
        "implemented",
        "rocko",
        "build-1",
        ("/api/route",),
        ("route.request",),
        ("src/router.py", "src/service.py"),
        ("python.stdlib.json",),
        (),
        ("tests/test_service.py::test_build_service",),
        ("workspace.read",),
        ("a" * 64,),
        0,
        1_000_000_000,
    )
    index.register_capability(record, expected_revision=None)
    page = index.search("route_request", limit=10)
    schema = json.loads(
        (ROOT / "contracts/product/implementation-graph.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    validator.validate(refresh.as_dict())
    validator.validate(record.as_dict())
    validator.validate(page.as_dict())
    validator.validate(index.verify())


def test_refresh_reuses_unchanged_syntax_and_skips_pytest_scratch_trees(tmp_path, monkeypatch):
    import agent_rocko.implementation_graph as graph_module
    root, index = _index(tmp_path)
    scratch = root / "side_auditor" / ".pytest_audit_20260904"
    scratch.mkdir(parents=True)
    (scratch / "copied_donor.py").write_text("def scratch_copy(): pass\n", encoding="utf-8")
    first = index.refresh()
    assert first.indexed_files == 4
    calls = []
    original = graph_module._python_graph

    def parse(path, content):
        calls.append(path)
        return original(path, content)

    monkeypatch.setattr(graph_module, "_python_graph", parse)
    second = index.refresh()
    assert second.changed_files == 0
    assert calls == []
    assert index.describe("src/service.py")["symbols"]
    assert index.search("route_request", limit=10).hits
    target = root / "src/service.py"
    target.write_text(target.read_text(encoding="utf-8") + "\ndef new_function(): return 1\n", encoding="utf-8")
    third = index.refresh()
    assert third.changed_files == 1
    assert calls == ["src/service.py"]
    assert any(symbol["qualified_name"] == "new_function" for symbol in index.describe("src/service.py")["symbols"])


def test_describe_reports_truncated_only_when_a_row_was_omitted(tmp_path: Path):
    _, index = _index(tmp_path)
    index.refresh()
    full = index.describe("src/service.py")
    assert full["truncated"] is False
    exact = max(len(full["symbols"]), len(full["relations"]))
    assert exact >= 2
    page = index.describe("src/service.py", relation_limit=exact)
    assert page["truncated"] is False
    assert page["symbols"] == full["symbols"] and page["relations"] == full["relations"]
    short = index.describe("src/service.py", relation_limit=exact - 1)
    assert short["truncated"] is True
    assert len(short["symbols"]) <= exact - 1 and len(short["relations"]) <= exact - 1
