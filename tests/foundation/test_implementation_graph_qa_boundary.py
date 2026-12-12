"""Generated QA and maintenance trees do not consume implementation-index resources."""

import sqlite3
from pathlib import Path

import pytest

from agent_rocko.implementation_graph import (
    ImplementationGraphIndex,
    ImplementationGraphPolicy,
)


def test_qa_is_pruned_before_reads_and_resource_accounting(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    legitimate = (
        "src/service.py",
        "src/artifacts/qa/helper.py",
        "src/artifacts/maintenance/helper.py",
        "src/qa/helper.py",
        "artifacts/examples/example.py",
        "docs/guide.md",
        "qa/helper.py",
        "artifacts/qa-extra/helper.py",
        "artifacts/maintenance-extra/helper.py",
    )
    source = b"# boundarymarker\ndef retained():\n    return 1\n"
    for relative in legitimate:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source)
    generated = root / "artifacts/qa"
    maintenance = root / "artifacts/maintenance"
    for index in range(8):
        target = generated / "copied/dependencies" / f"generated_{index}.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"# generatedmarker\n" * 64)
        target = maintenance / "copied/dependencies" / f"generated_{index}.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"# maintenancemarker\n" * 64)
    index = ImplementationGraphIndex(
        root,
        tmp_path / "state/index.sqlite3",
        policy=ImplementationGraphPolicy(
            max_files=len(legitimate),
            max_file_bytes=2048,
            max_total_bytes=len(source) * len(legitimate),
            max_refresh_seconds=30,
        ),
    )
    from agent_rocko import implementation_graph as graph_module

    original_read_source = graph_module._read_source
    opened = []

    def guarded_read_source(source_root, relative, maximum):
        target = source_root / relative
        assert not target.is_relative_to(generated), "generated QA file was opened"
        assert not target.is_relative_to(maintenance), "generated maintenance file was opened"
        if source_root == root.resolve():
            opened.append(relative)
        return original_read_source(source_root, relative, maximum)

    with monkeypatch.context() as guard:
        guard.setattr(graph_module, "_read_source", guarded_read_source)
        first = index.refresh()
        second = index.refresh()
    assert first.scanned_files == first.indexed_files == len(legitimate)
    assert first.skipped_files == 0
    assert first.indexed_bytes == len(source) * len(legitimate)
    assert second.scanned_files == len(legitimate)
    assert second.indexed_bytes == first.indexed_bytes
    assert second.changed_files == second.removed_files == 0
    assert second.generation == first.generation + 1
    assert sorted(opened) == sorted(list(legitimate) * 2)
    assert {hit.path for hit in index.search("boundarymarker").hits} == set(legitimate)
    assert index.search("generatedmarker").hits == ()
    assert index.search("maintenancemarker").hits == ()
    for relative in legitimate:
        assert index.describe(relative)["file"]["path"] == relative
    assert index.verify()["ok"] is True
    assert len(list(generated.rglob("*.py"))) == 8
    assert len(list(maintenance.rglob("*.py"))) == 8


@pytest.mark.parametrize('qa_relative', [
    "artifacts/qa/copied/legacy.py",
    "artifacts/maintenance/copied/legacy.py",
])
def test_refresh_removes_legacy_generated_index_records_without_deleting_files(tmp_path, qa_relative):
    root = tmp_path / "workspace"
    source = root / "src/legacy.py"
    source.parent.mkdir(parents=True)
    payload = b"def legacyqamarker():\n    return str(1)\n"
    source.write_bytes(payload)
    database = tmp_path / "state/index.sqlite3"
    index = ImplementationGraphIndex(
        root, database,
        policy=ImplementationGraphPolicy(max_refresh_seconds=30),
    )
    first = index.refresh()
    original = index.describe("src/legacy.py")
    assert original["symbols"]
    assert original["relations"]
    qa_file = root / qa_relative
    qa_file.parent.mkdir(parents=True)
    source.rename(qa_file)

    # Seed a pre-exclusion database using real parser-produced rows. Only the
    # stored path changes; refresh itself is exercised without patched methods.
    connection = sqlite3.connect(database)
    try:
        with connection:
            for table in (
                "implementation_files", "implementation_symbols",
                "implementation_relations", "implementation_fts",
            ):
                connection.execute(
                    f"UPDATE {table} SET path=? WHERE path=?",
                    (qa_relative, "src/legacy.py"),
                )
    finally:
        connection.close()
    assert index.describe(qa_relative)["symbols"] == original["symbols"]
    assert {hit.path for hit in index.search("legacyqamarker").hits} == {qa_relative}
    assert index.verify()["ok"] is True

    result = index.refresh()
    assert result.generation == first.generation + 1
    assert result.removed_files == 1
    assert result.changed_files == 0
    assert result.scanned_files == result.indexed_files == result.indexed_bytes == 0
    assert result.symbol_count == result.relation_count == 0
    assert index.search("legacyqamarker").hits == ()
    with pytest.raises(KeyError):
        index.describe(qa_relative)
    verified = index.verify()
    assert verified["ok"] is True
    assert verified["files"] == verified["symbols"] == verified["relations"] == 0
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT COUNT(*) FROM implementation_fts").fetchone()[0] == 0
    finally:
        connection.close()
    assert qa_file.read_bytes() == payload
    again = index.refresh()
    assert again.removed_files == again.changed_files == 0
    assert qa_file.read_bytes() == payload
