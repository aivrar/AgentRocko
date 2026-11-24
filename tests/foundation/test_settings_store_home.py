"""The small settings stores live in settings/; a one-time, read-only carry-over takes them from models/."""
import contextlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from agent_rocko import settings_store_home as home
from agent_rocko.job_document_store import DurableJobDocumentStore

NAME = "harness-settings.sqlite3"
TABLE = "job_document_changes"
CRASH = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("PRAGMA cache_size=1")
db.execute("BEGIN IMMEDIATE")
for _ in range(200):
    db.execute("INSERT INTO spill VALUES (?)", (os.urandom(4000),))
os._exit(0)
"""


@pytest.fixture(autouse=True)
def notices(monkeypatch):
    monkeypatch.setattr(home, "_checked", set())
    seen = []
    monkeypatch.setattr(home, "note_failure", lambda event, *args, **kwargs: seen.append(event))
    return seen


def save(path, value, command):
    """What any build does: open the store at `path` and save one document."""
    store = DurableJobDocumentStore(path)
    try:
        current = store.load("doc")
    except KeyError:
        return store.create("doc", {"value": value}, document_schema="test.doc",
                            document_schema_version=1, command_id=command)
    return store.save("doc", {"value": value}, expected_revision=current.revision, command_id=command)


def value(path):
    return DurableJobDocumentStore(path).load("doc").document["value"]


def carry(root):
    home._checked.clear()  # A new process.
    return home.settings_store_path(root, NAME, saved_table=TABLE)


def listing(folder):
    return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


def side_copies(root):
    return [name for name in listing(root / "settings") if ".superseded-" in name]


def crash_mid_save(path):
    """An older build dies mid-transaction after its cache spilled: a real hot journal is left beside `path`."""
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS spill (x)")
    db.close()
    script = path.parent / "crash.py"
    script.write_text(CRASH)
    subprocess.run([sys.executable, str(script), str(path)], check=True)
    script.unlink()
    assert Path(str(path) + "-journal").stat().st_size > 0


def test_fresh_state_root_is_a_plain_path_and_later_calls_cost_nothing(tmp_path, monkeypatch):
    path = carry(tmp_path)
    assert path == tmp_path / "settings" / NAME
    assert not (tmp_path / "settings").exists() and not (tmp_path / "models").exists()
    monkeypatch.setattr(home, "_carry_over", lambda *args: pytest.fail("checked twice in one process"))
    assert home.settings_store_path(tmp_path, NAME, saved_table=TABLE) == path


def test_carry_over_copies_once_and_never_changes_the_old_file(tmp_path, notices):
    old = tmp_path / "models" / NAME
    save(old, "a", "c1")
    before = old.read_bytes()
    path = carry(tmp_path)
    assert value(path) == "a" and old.read_bytes() == before and listing(old.parent) == [NAME]
    marker = json.loads(path.with_name(NAME + ".carry-over.json").read_text())
    assert (marker["outcome"], marker["digest_version"], marker["models_disk"]) == ("copy", 1, None)
    files = listing(path.parent)
    DurableJobDocumentStore(old)  # An older build only opening its store changes no saved rows.
    assert carry(tmp_path) == path and listing(path.parent) == files and value(path) == "a"
    assert notices == []


def test_an_empty_store_made_while_the_disk_was_away_does_not_block_it(tmp_path):
    DurableJobDocumentStore(carry(tmp_path))  # models/ held nothing: an empty new store, no marker.
    save(tmp_path / "models" / NAME, "a", "c1")  # The old store is there again.
    assert value(carry(tmp_path)) == "a"


def test_the_install_is_in_place_under_an_open_connection(tmp_path):
    old, new = tmp_path / "models" / NAME, tmp_path / "settings" / NAME
    save(old, "a", "c1")
    carry(tmp_path)
    save(new, "new-build", "c2")
    save(old, "older-build", "c3")
    holder = sqlite3.connect(new)  # Another process has the live store open across the carry-over.
    try:
        assert holder.execute("SELECT count(*) FROM job_document_changes").fetchone() == (2,)
        assert value(carry(tmp_path)) == "older-build"
        assert holder.execute("SELECT count(*) FROM job_document_changes").fetchone() == (2,)
        assert json.loads(holder.execute("SELECT current_json FROM job_documents").fetchone()[0]) == {
            "value": "older-build"}
    finally:
        holder.close()


def test_each_crash_point_finishes_on_the_next_start(tmp_path, notices):
    old, new = tmp_path / "models" / NAME, tmp_path / "settings" / NAME
    marker = new.with_name(NAME + ".carry-over.json")
    save(old, "a", "c1")
    new.parent.mkdir()
    # Crash while copying or keeping a side copy: torn private files are left.
    for name in (".carry-over-tmp", ".carry-over-tmp-journal", ".carry-over-side-tmp"):
        new.with_name(NAME + name).write_bytes(b"torn")
    assert value(carry(tmp_path)) == "a"
    assert listing(new.parent) == sorted([NAME, marker.name, NAME + ".carry-over.lock"])
    # Crash after the install, before its marker: the copy is recorded and torn private files are removed.
    marker.unlink()
    new.with_name(NAME + ".carry-over-tmp").write_bytes(b"torn")
    assert value(carry(tmp_path)) == "a" and marker.exists() and side_copies(tmp_path) == []
    assert listing(new.parent) == sorted([NAME, marker.name, NAME + ".carry-over.lock"])
    # Crash after the side copy, before the install: the next start keeps a second side copy (never loses one).
    save(new, "new-build", "c2")
    save(old, "older-build", "c3")
    assert value(carry(tmp_path)) == "older-build"
    save(new, "newer-build", "c4")
    save(old, "oldest-build", "c5")
    side = new.with_name(NAME + ".superseded-crashed")
    side.write_bytes(new.read_bytes())
    # Crash during the install: SQLite's own journal on the live store rolls it back on the next open.
    crash_mid_save(new)
    assert value(carry(tmp_path)) == "oldest-build"
    assert len(side_copies(tmp_path)) == 3 and value(side) == "newer-build"
    assert not Path(str(new) + "-journal").exists()


def test_rollback_then_update_takes_the_old_file_again_and_keeps_a_side_copy(tmp_path, notices):
    old = tmp_path / "models" / NAME
    save(old, "a", "c1")
    path = carry(tmp_path)
    save(path, "new-build", "c2")
    save(old, "older-build", "c3")  # Rolled back: the older build saves to the old file.
    before = old.read_bytes()
    assert value(carry(tmp_path)) == "older-build" and old.read_bytes() == before
    [side] = side_copies(tmp_path)
    assert value(path.with_name(side)) == "new-build"
    assert notices == ["settings_store_home.taken_again"]
    assert value(carry(tmp_path)) == "older-build" and side_copies(tmp_path) == [side] and len(notices) == 1


def test_both_saved_without_a_marker_keeps_the_new_store_and_says_so(tmp_path, notices, capsys):
    old = tmp_path / "models" / NAME
    save(old, "old", "c1")
    path = tmp_path / "settings" / NAME
    save(path, "new", "c2")
    before = old.read_bytes()
    assert value(carry(tmp_path)) == "new" and old.read_bytes() == before
    assert notices == ["settings_store_home.kept_newer"] and "newer ones were kept" in capsys.readouterr().err
    assert json.loads(path.with_name(NAME + ".carry-over.json").read_text())["outcome"] == "keep"
    assert value(carry(tmp_path)) == "new" and len(notices) == 1 and side_copies(tmp_path) == []


def test_an_old_store_with_a_hot_journal_is_recovered_privately_and_converges(tmp_path, notices):
    old = tmp_path / "models" / NAME
    save(old, "a", "c1")
    crash_mid_save(old)
    journal = Path(str(old) + "-journal")
    before = (old.read_bytes(), journal.read_bytes())
    path = carry(tmp_path)
    assert value(path) == "a" and (old.read_bytes(), journal.read_bytes()) == before
    files = listing(path.parent)
    assert not any("recover" in name for name in files)
    for _ in range(2):  # The journal stays hot: every start recovers the same pair to the same digest.
        assert value(carry(tmp_path)) == "a" and listing(path.parent) == files
    assert (old.read_bytes(), journal.read_bytes()) == before and notices == []


def test_an_unreadable_old_store_fails_loudly_and_changes_nothing(tmp_path, notices):
    old = tmp_path / "models" / NAME
    old.parent.mkdir()
    old.write_bytes(b"not a database" * 100)
    for _ in range(2):  # Not remembered as settled: every construction refuses.
        with pytest.raises(home.SettingsCarryOverError, match="while reading the old store.*old file was not changed"):
            carry(tmp_path)
    assert old.read_bytes() == b"not a database" * 100
    assert not (tmp_path / "settings" / NAME).exists()
    assert notices == ["settings_store_home.carry_over_failed"] * 2


def model_storage(root, volume_id):
    (root / "model-storage.json").write_text(json.dumps({
        "schema": 1, "volume_id": volume_id, "filesystem_uuid": "00000000-0000-0000-0000-000000000001",
        "roots": ["models", "content"]}))


def test_the_underlay_of_an_unmounted_models_disk_is_never_read(tmp_path, monkeypatch):
    model_storage(tmp_path, "a" * 32)
    save(tmp_path / "models" / NAME, "underlay", "c1")
    monkeypatch.setattr(home, "_mounted", lambda path: False)
    assert carry(tmp_path) == tmp_path / "settings" / NAME and listing(tmp_path / "settings") == []
    monkeypatch.setattr(home, "_mounted", lambda path: True)  # Not remembered as settled: decided once mounted.
    assert value(home.settings_store_path(tmp_path, NAME, saved_table=TABLE)) == "underlay"


def test_another_disk_never_replaces_these_settings(tmp_path, monkeypatch, notices):
    old, path = tmp_path / "models" / NAME, tmp_path / "settings" / NAME
    monkeypatch.setattr(home, "_mounted", lambda path: True)
    model_storage(tmp_path, "a" * 32)
    save(old, "disk-a", "c1")
    carry(tmp_path)
    assert json.loads(path.with_name(NAME + ".carry-over.json").read_text())["models_disk"] == {
        "volume_id": "a" * 32, "filesystem_uuid": "00000000-0000-0000-0000-000000000001"}
    save(path, "new-build", "c2")
    model_storage(tmp_path, "b" * 32)
    save(old, "disk-b", "c3")
    assert value(carry(tmp_path)) == "new-build" and side_copies(tmp_path) == [] and notices == []


def test_the_digest_is_versioned_and_ignores_row_order(tmp_path, notices):
    digests = []
    for name, order in (("one", (1, 2, 3)), ("two", (3, 1, 2))):
        with contextlib.closing(sqlite3.connect(tmp_path / name, isolation_level=None)) as db:
            db.execute("CREATE TABLE saved (a, b)")
            rows = {1: (1, "x"), 2: (2.5, b"\x00\xff"), 3: (None, "1")}
            for key in order:
                db.execute("INSERT INTO saved VALUES (?,?)", rows[key])
            digests.append(home._saved(db, "saved"))
    assert digests[0] == digests[1] and digests[0][0] is True
    # A marker this version cannot read never leads to a replacement.
    old, path = tmp_path / "models" / NAME, tmp_path / "settings" / NAME
    save(old, "a", "c1")
    carry(tmp_path)
    save(path, "new-build", "c2")
    save(old, "older-build", "c3")
    marker = path.with_name(NAME + ".carry-over.json")
    marker.write_text(json.dumps({"digest_version": 2, "source_sha256": "0" * 64}))
    assert value(carry(tmp_path)) == "new-build" and notices == []
    marker.write_text("{torn")
    assert value(carry(tmp_path)) == "new-build" and side_copies(tmp_path) == []
    assert notices == ["settings_store_home.marker_unreadable"]


def test_a_carry_over_finished_by_another_process_is_seen_under_the_lock(tmp_path, monkeypatch):
    save(tmp_path / "models" / NAME, "a", "c1")
    copies, real_snapshot, real_lock = [], home._snapshot, home._locked
    monkeypatch.setattr(home, "_snapshot", lambda *args: copies.append(1) or real_snapshot(*args))

    @contextlib.contextmanager
    def raced(path):
        monkeypatch.setattr(home, "_locked", real_lock)
        home._carry_over(tmp_path, NAME, TABLE)  # The other process wins the lock and finishes first.
        with real_lock(path):
            yield

    monkeypatch.setattr(home, "_locked", raced)
    assert value(carry(tmp_path)) == "a"
    assert copies == [1] and side_copies(tmp_path) == []


def _harness():
    from agent_rocko import harness_settings
    from agent_rocko.harness_settings import HarnessSettingsStore, defaults

    def write(root, number):
        store = HarnessSettingsStore(root)
        store.save({**defaults(), "background_slots": number}, expected_revision=store.snapshot()["revision"],
                   command_id=f"c{number}", actor_id="operator")
    return harness_settings, "harness-settings.sqlite3", write, \
        lambda root: HarnessSettingsStore(root).snapshot()["settings"]["background_slots"]


def _endpoints():
    from agent_rocko import endpoint_configuration
    from agent_rocko.endpoint_configuration import EndpointConfigurationStore
    from .test_endpoint_configuration import route

    def write(root, number):
        store = EndpointConfigurationStore(root)
        store.replace([route(context_tokens=1024 * number)], expected_revision=store.snapshot()["revision"],
                      command_id=f"c{number}", actor_id="operator")
    return endpoint_configuration, "endpoints.sqlite3", write, \
        lambda root: EndpointConfigurationStore(root).snapshot()["routes"][0]["context_tokens"] // 1024


def _on_demand():
    from agent_rocko import on_demand_models
    from agent_rocko.on_demand_models import OnDemandModels

    def write(root, number):
        store = OnDemandModels(root).store
        document = {"schema_version": 1, "setups": [], "starts_models": False, "number": number}
        try:
            current = store.load("on-demand-models")
        except KeyError:
            store.create("on-demand-models", document, document_schema="on-demand-models",
                         document_schema_version=1, command_id=f"c{number}")
        else:
            store.save("on-demand-models", document, expected_revision=current.revision, command_id=f"c{number}")
    return on_demand_models, "on-demand.sqlite3", write, lambda root: OnDemandModels(root).snapshot()["number"]


@pytest.mark.parametrize("store", [_harness, _endpoints, _on_demand])
def test_each_store_carries_over_and_survives_rollback_then_update(tmp_path, monkeypatch, store):
    module, name, write, read = store()

    @contextlib.contextmanager
    def older_build():  # The code before the move: the same store at models/<name>.
        with monkeypatch.context() as patch:
            patch.setattr(module, "settings_store_path", lambda root, name, **_: Path(root) / "models" / name)
            yield

    with older_build():
        write(tmp_path, 2)
    old = tmp_path / "models" / name
    before = old.read_bytes()
    home._checked.clear()
    assert read(tmp_path) == 2 and old.read_bytes() == before
    write(tmp_path, 3)
    with older_build():  # Rolled back.
        write(tmp_path, 4)
    home._checked.clear()  # Updated again.
    assert read(tmp_path) == 4
    sides = side_copies(tmp_path)
    assert len(sides) == 1 and sides[0].startswith(name + ".superseded-")
    home._checked.clear()
    assert read(tmp_path) == 4 and side_copies(tmp_path) == sides
    assert listing(tmp_path / "models") == [name]


def test_a_matching_marker_does_not_hide_a_lost_store(tmp_path, monkeypatch):
    old, path = tmp_path / "models" / NAME, tmp_path / "settings" / NAME
    save(old, "a", "c1")
    carry(tmp_path)
    path.unlink()  # A restore brought the marker back but not the store.
    assert value(carry(tmp_path)) == "a"
    # On another disk the same loss is left alone: that disk's store is never taken.
    monkeypatch.setattr(home, "_mounted", lambda path: True)
    model_storage(tmp_path, "b" * 32)
    path.unlink()
    assert carry(tmp_path) == path and not path.exists()


def test_a_copy_blocked_by_a_lock_fails_loudly_instead_of_hanging(tmp_path, monkeypatch):
    old, new = tmp_path / "models" / NAME, tmp_path / "settings" / NAME
    save(old, "a", "c1")
    carry(tmp_path)
    save(new, "new-build", "c2")
    save(old, "older-build", "c3")
    monkeypatch.setattr(home, "BACKUP_SECONDS", 0.2)
    writer = sqlite3.connect(new, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")  # Another connection is mid-save on the live store.
    try:
        with pytest.raises(home.SettingsCarryOverError, match="while installing the copy"):
            carry(tmp_path)
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert value(new) == "new-build"


def test_a_busy_old_store_is_not_taken_for_a_hot_journal(tmp_path):
    old = tmp_path / "models" / NAME
    save(old, "a", "c1")
    with sqlite3.connect(old) as db:
        db.execute("CREATE TABLE spill (x)")
    db.close()
    writer = sqlite3.connect(old, isolation_level=None)  # A live older build mid-save: its journal is not hot.
    writer.execute("PRAGMA cache_size=1")
    writer.execute("BEGIN IMMEDIATE")
    try:
        for _ in range(200):
            writer.execute("INSERT INTO spill VALUES (?)", (b"x" * 4000,))
        assert Path(str(old) + "-journal").exists()
        with pytest.raises(home.SettingsCarryOverError, match="SQLITE_BUSY|locked"):
            carry(tmp_path)
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert listing(tmp_path / "settings") == []
