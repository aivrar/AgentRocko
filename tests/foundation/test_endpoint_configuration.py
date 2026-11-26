import json
import sqlite3
import threading

import pytest

from agent_rocko.endpoint_configuration import (
    EndpointConfigurationConflict,
    EndpointConfigurationIntegrityError,
    EndpointConfigurationStore,
    normalize_endpoint_configurations,
)


def route(**changes):
    return {"route_ref": "endpoint:small", "provider_id": "openrouter",
            "endpoint": "https://openrouter.ai/api/v1/", "model": "test/model",
            "privacy": "remote_allowed", "context_tokens": 8192,
            "credential_ref": "openrouter:test", **changes}


def save(store, routes=None, revision=0, command="command-1", actor="operator"):
    return store.replace([route()] if routes is None else routes,
                         expected_revision=revision, command_id=command, actor_id=actor)


def test_saved_routes_survive_reopen_and_exact_old_retry_does_not_revert_new_state(tmp_path):
    store = EndpointConfigurationStore(tmp_path)
    assert store.snapshot()["routes"] == []
    first = save(store)
    assert first["revision"] == 1
    assert first["routes"][0]["endpoint"] == "https://openrouter.ai/api/v1"
    restored = EndpointConfigurationStore(tmp_path)
    assert restored.snapshot() == first
    second = save(restored, [], revision=1, command="command-2")
    assert second["revision"] == 2 and second["routes"] == []
    assert save(store) == first
    assert store.snapshot() == second
    first["routes"][0]["model"] = "caller mutation"
    assert save(store)["routes"][0]["model"] == "test/model"


@pytest.mark.parametrize("kwargs", [
    {"routes": [route(model="another")]}, {"actor": "different-operator"},
    {"revision": 1},
])
def test_command_reuse_cannot_change_actor_or_exact_request(tmp_path, kwargs):
    store = EndpointConfigurationStore(tmp_path)
    expected = save(store)
    with pytest.raises(EndpointConfigurationConflict):
        save(store, **kwargs)
    assert store.snapshot() == expected


def test_competing_edits_admit_exactly_one_and_stale_edit_leaves_no_receipt(tmp_path):
    stores = [EndpointConfigurationStore(tmp_path), EndpointConfigurationStore(tmp_path)]
    barrier = threading.Barrier(2)
    outcomes = []

    def edit(index):
        barrier.wait(3)
        try:
            outcomes.append((index, save(stores[index], [route(model=f"model-{index}")], command=f"edit-{index}")))
        except EndpointConfigurationConflict:
            outcomes.append((index, "conflict"))

    workers = [threading.Thread(target=edit, args=(i,)) for i in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(5)
    assert not any(worker.is_alive() for worker in workers)
    assert len(outcomes) == 2
    rejected = [i for i, outcome in outcomes if outcome == "conflict"]
    assert len(rejected) == 1
    assert stores[0].snapshot()["revision"] == 1
    i = rejected[0]
    assert save(stores[i], [route(model=f"model-{i}")], revision=1, command=f"edit-{i}")["revision"] == 2


@pytest.mark.parametrize("sql", [
    "UPDATE endpoint_configuration SET routes_sha256='corrupted'",
    "UPDATE endpoint_configuration SET revision=-1",
    "DELETE FROM endpoint_configuration",
    "PRAGMA user_version=22",
    "DROP TABLE endpoint_commands",
])
def test_corrupt_settings_are_never_silently_reset_on_startup(tmp_path, sql):
    store = EndpointConfigurationStore(tmp_path)
    save(store)
    with sqlite3.connect(store.path) as db:
        db.execute(sql)
    before = store.path.read_bytes()
    with pytest.raises(EndpointConfigurationIntegrityError):
        EndpointConfigurationStore(tmp_path)
    assert store.path.read_bytes() == before


def test_damaged_command_receipt_cannot_replay_or_write(tmp_path):
    store = EndpointConfigurationStore(tmp_path)
    original = save(store)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE endpoint_commands SET response_json=?", (b"{}",))
    with pytest.raises(EndpointConfigurationIntegrityError):
        save(store)
    assert store.snapshot() == original


@pytest.mark.parametrize("changes", [
    {"context_tokens": True}, {"context_tokens": 511}, {"capacity": 0},
    {"timeout_seconds": float("nan")}, {"timeout_seconds": float("inf")},
    {"timeout_seconds": True}, {"timeout_seconds": 0}, {"timeout_seconds": 3601},
    {"api_key": "never-store-raw-secrets"}, {"credential_ref": "other:main"},
    {"endpoint": "https://user:password@example.com/v1"},
])
def test_invalid_route_configuration_never_changes_saved_document(tmp_path, changes):
    store = EndpointConfigurationStore(tmp_path)
    before = store.snapshot()
    with pytest.raises((ValueError, TypeError)):
        save(store, [route(**changes)])
    assert store.snapshot() == before
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT COUNT(*) FROM endpoint_commands").fetchone()[0] == 0


def test_route_normalization_preserves_order_and_only_stores_credential_references():
    configs = [route(), route(route_ref="endpoint:second", model="other")]
    normalized = normalize_endpoint_configurations(configs)
    assert [r["route_ref"] for r in normalized] == ["endpoint:small", "endpoint:second"]
    assert "api_key" not in json.dumps(normalized)
    configs[0]["model"] = "mutated"
    assert normalized[0]["model"] == "test/model"
    with pytest.raises(ValueError, match="unique"):
        normalize_endpoint_configurations([route(), route()])


def test_single_route_updates_and_removal_preserve_others_and_replay_exactly(tmp_path):
    store = EndpointConfigurationStore(tmp_path)
    saved = save(store, [route(), route(route_ref="endpoint:second", model="untouched")])
    updated = store.update(route(context_tokens=4096), expected_revision=1,
                           command_id="update-1", actor_id="operator")
    assert updated["routes"][1] == saved["routes"][1]
    removed = store.remove("endpoint:small", expected_revision=2,
                           command_id="remove-1", actor_id="operator")
    assert removed["routes"] == [saved["routes"][1]]
    assert store.update(route(context_tokens=4096), expected_revision=1,
                        command_id="update-1", actor_id="operator") == updated
    assert store.remove("endpoint:small", expected_revision=2,
                        command_id="remove-1", actor_id="operator") == removed
    assert store.snapshot() == removed
    with pytest.raises(EndpointConfigurationConflict):
        store.update(route(model="overwrite"), expected_revision=2, command_id="stale", actor_id="operator")
    assert store.snapshot() == removed


@pytest.mark.parametrize("bulk", [False, True])
def test_editor_omission_preserves_output_limit_and_null_clears_it(tmp_path, bulk):
    store = EndpointConfigurationStore(tmp_path)
    def edit_route(row, **options):
        return store.replace([row], **options) if bulk else store.update(row, **options)
    save(store, [route(max_output_tokens=2048)])
    edit = dict(expected_revision=1, command_id="older-editor", actor_id="operator")
    kept = edit_route(route(capacity=2), **edit)
    assert kept["routes"][0]["max_output_tokens"] == 2048
    assert edit_route(route(capacity=2), **edit) == kept
    clear = dict(expected_revision=2, command_id="clear", actor_id="operator")
    cleared = edit_route(route(max_output_tokens=None), **clear)
    assert "max_output_tokens" not in cleared["routes"][0]
    assert edit_route(route(max_output_tokens=None), **clear) == cleared
