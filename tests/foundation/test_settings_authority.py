from __future__ import annotations

import sqlite3

import pytest

import agent_rocko.settings_authority as settings_authority_module
from agent_rocko.settings_authority import SettingsAuthority
from agent_rocko.settings_contracts import (
    INITIAL_SETTING_DEFINITIONS,
    SettingDefinition,
    SettingsCapacityError,
    SettingsConflict,
    SettingsError,
    SettingsIntegrityError,
    SettingsSecretRejected,
)


def _items(snapshot: dict) -> dict[str, dict]:
    return {item["definition"]["key"]: item for item in snapshot["items"]}


@pytest.mark.parametrize("failed_pragma", ["busy_timeout", "foreign_keys", "trusted_schema", "synchronous"])
def test_connection_setup_failure_closes_database(tmp_path, monkeypatch, failed_pragma):
    authority = SettingsAuthority(tmp_path)
    connect = sqlite3.connect
    opened = []

    class FailedSetup(sqlite3.Connection):
        closed = False

        def execute(self, statement, *args):
            if statement.startswith("PRAGMA " + failed_pragma):
                raise sqlite3.OperationalError("setup interrupted")
            return super().execute(statement, *args)

        def close(self):
            self.closed = True
            super().close()

    def tracked(*args, **kwargs):
        connection = connect(*args, **kwargs, factory=FailedSetup)
        opened.append(connection)
        return connection

    monkeypatch.setattr(settings_authority_module.sqlite3, "connect", tracked)
    with pytest.raises(sqlite3.OperationalError, match="setup interrupted"):
        authority.read(["app:agent-rocko"])
    assert len(opened) == 1 and opened[0].closed


def test_initial_catalog_cas_idempotency_provenance_and_events(tmp_path) -> None:
    authority = SettingsAuthority(tmp_path)
    assert authority.database_path == tmp_path / "settings" / "settings.sqlite3"
    assert {item.key for item in INITIAL_SETTING_DEFINITIONS} == {
        "general.first_chat_starters",
        "general.show_welcome",
        "appearance.theme",
        "appearance.density",
        "appearance.motion",
        "appearance.dashboard_level",
        "appearance.show_sidebar",
        "appearance.show_workspace_header",
        "appearance.show_secondary_tabs",
        "appearance.compact_composer",
        "appearance.canvas_layout",
        "consensus.mode",
        "consensus.width",
        "consensus.pool_scope",
        "consensus.tie_breaker",
        "consensus.rejected_retention",
    }

    result = authority.apply(
        "app:agent-rocko",
        expected_revision=0,
        idempotency_key="theme-command",
        changes=[{"operation": "set", "key": "appearance.theme", "value": "mono"}],
        actor_id="owner",
        observed_at_ns=100,
    )
    assert result["current_revision"] == 1
    assert result["changed_keys"] == ["appearance.theme"]
    assert (
        authority.apply(
            "app:agent-rocko",
            expected_revision=0,
            idempotency_key="theme-command",
            changes=[{"operation": "set", "key": "appearance.theme", "value": "mono"}],
            actor_id="owner",
            observed_at_ns=999,
        )
        == result
    )

    with pytest.raises(SettingsConflict, match="idempotency_key") as conflict:
        authority.apply(
            "app:agent-rocko",
            expected_revision=0,
            idempotency_key="theme-command",
            changes=[{"operation": "set", "key": "appearance.theme", "value": "mono"}],
            actor_id="different-owner",
        )
    assert conflict.value.conflict_kind == "idempotency"
    with pytest.raises(SettingsConflict) as stale:
        authority.apply(
            "app:agent-rocko",
            expected_revision=0,
            idempotency_key="stale-command",
            changes=[
                {
                    "operation": "set",
                    "key": "appearance.density",
                    "value": "compact",
                }
            ],
            actor_id="owner",
        )
    assert stale.value.current_revision == 1

    snapshot = authority.read(["app:agent-rocko", "user:owner"])
    theme = _items(snapshot)["appearance.theme"]
    assert theme["effective_value"] == "mono"
    assert theme["effective_provenance"]["scope"] == {
        "kind": "app",
        "scope_id": "agent-rocko",
    }
    assert theme["effective_provenance"]["actor_id"] == "owner"
    event_page = authority.read_events(["app:agent-rocko"])
    assert event_page["resync_required"] is False
    assert event_page["events"][0]["changed_keys"] == ["appearance.theme"]
    assert event_page["events"][0]["scope_revision"] == 1
    assert event_page["next_after_sequence"] == 1

    reopened = SettingsAuthority(tmp_path)
    assert (
        reopened.apply(
            "app:agent-rocko",
            expected_revision=0,
            idempotency_key="theme-command",
            changes=[{"operation": "set", "key": "appearance.theme", "value": "mono"}],
            actor_id="owner",
        )
        == result
    )


def test_atomic_changes_delete_dry_run_and_exact_local_migration(tmp_path) -> None:
    authority = SettingsAuthority(tmp_path)
    dry = authority.apply(
        "user:alice",
        expected_revision=0,
        idempotency_key="dry",
        changes=[{"operation": "set", "key": "appearance.density", "value": "compact"}],
        actor_id="alice",
        dry_run=True,
    )
    assert dry["current_revision"] == 0
    assert dry["proposed_revision"] == 1
    assert authority.scope_revision("user:alice") == 0
    assert authority.read_events(["user:alice"])["events"] == []

    preferences = {
        "agent-rocko.show-welcome": "hidden",
        "agent-rocko.theme": "contrast",
        "agent-rocko.density": "compact",
        "agent-rocko.motion": "reduced",
    }
    migrated = authority.migrate_local_preferences(
        "user:alice",
        expected_revision=0,
        idempotency_key="migrate",
        local_preferences=preferences,
        actor_id="alice",
    )
    assert migrated["action"] == "migrate_local_preferences"
    assert migrated["current_revision"] == 1
    values = _items(authority.read(["app:agent-rocko", "user:alice"]))
    assert values["general.show_welcome"]["effective_value"] is False
    assert values["appearance.theme"]["effective_value"] == "contrast"

    deleted = authority.apply(
        "user:alice",
        expected_revision=1,
        idempotency_key="delete-theme",
        changes=[{"operation": "delete", "key": "appearance.theme"}],
        actor_id="alice",
    )
    assert deleted["deleted_keys"] == ["appearance.theme"]
    assert (
        _items(authority.read(["user:alice"]))["appearance.theme"]["effective_value"]
        == "midnight"
    )

    with pytest.raises(ValueError, match="not one"):
        authority.apply(
            "user:alice",
            expected_revision=2,
            idempotency_key="atomic-invalid",
            changes=[
                {
                    "operation": "set",
                    "key": "appearance.density",
                    "value": "comfortable",
                },
                {
                    "operation": "set",
                    "key": "appearance.motion",
                    "value": "invalid",
                },
            ],
            actor_id="alice",
        )
    assert authority.scope_revision("user:alice") == 2
    with pytest.raises(ValueError, match="exactly four"):
        authority.migrate_local_preferences(
            "user:alice",
            expected_revision=2,
            idempotency_key="bad-migration",
            local_preferences={"agent-rocko.theme": "mono"},
            actor_id="alice",
        )


def test_search_keyset_definition_drift_and_secret_rejection(tmp_path) -> None:
    authority = SettingsAuthority(tmp_path)
    page = authority.read(["app:agent-rocko"], search="theme", limit=1)
    assert [item["definition"]["key"] for item in page["items"]] == ["appearance.theme"]
    first = authority.read(["app:agent-rocko"], limit=2)
    assert first["has_more"] is True
    second = authority.read(
        ["app:agent-rocko"], after_key=first["next_after_key"], limit=2
    )
    assert {item["definition"]["key"] for item in first["items"]}.isdisjoint(
        item["definition"]["key"] for item in second["items"]
    )
    with pytest.raises(ValueError, match="canonical precedence"):
        authority.read(["user:owner", "app:agent-rocko"])

    old_definition = SettingDefinition(
        key="advanced.test_mode",
        area="advanced",
        section="testing",
        title="Test mode",
        description="A definition used to verify drift behavior.",
        value_type="string",
        default_value="a",
        enum_values=("a", "b"),
        allowed_scopes=("app",),
    )
    drift_root = tmp_path / "drift"
    old = SettingsAuthority(drift_root, definitions=(old_definition,))
    old.apply(
        "app:agent-rocko",
        expected_revision=0,
        idempotency_key="old",
        changes=[{"operation": "set", "key": "advanced.test_mode", "value": "b"}],
        actor_id="owner",
    )
    new_definition = SettingDefinition(
        key="advanced.test_mode",
        area="advanced",
        section="testing",
        title="Test mode",
        description="A changed definition used to verify drift behavior.",
        value_type="string",
        default_value="a",
        enum_values=("a",),
        allowed_scopes=("app",),
    )
    changed = SettingsAuthority(drift_root, definitions=(new_definition,))
    item = changed.read(["app:agent-rocko"])["items"][0]
    assert item["effective_value"] == "a"
    assert item["drift_state"] == "invalid_value"
    assert item["contributions"][1]["valid"] is False

    with pytest.raises(SettingsSecretRejected):
        SettingDefinition(
            key="advanced.secret_reference",
            area="advanced",
            section="secrets",
            title="Secret reference",
            description="Verifies that generic Settings rejects secret material.",
            value_type="string",
            default_value="raw-secret",
            allowed_scopes=("user",),
            sensitivity="secret",
        )


def test_tampered_value_and_event_fail_closed(tmp_path) -> None:
    authority = SettingsAuthority(tmp_path)
    authority.apply(
        "app:agent-rocko",
        expected_revision=0,
        idempotency_key="write",
        changes=[{"operation": "set", "key": "appearance.theme", "value": "mono"}],
        actor_id="owner",
    )
    with sqlite3.connect(authority.database_path) as connection:
        connection.execute(
            "UPDATE settings_values SET value_json=? WHERE setting_key=?",
            (b'"contrast"', "appearance.theme"),
        )
    with pytest.raises(SettingsIntegrityError, match="hash mismatch"):
        authority.read(["app:agent-rocko"])
    with sqlite3.connect(authority.database_path) as connection:
        connection.execute("UPDATE settings_events SET changes_sha256=?", ("0" * 64,))
    with pytest.raises(SettingsIntegrityError, match="hash mismatch"):
        authority.read_events(["app:agent-rocko"])


def test_bounded_event_retention_requires_explicit_resync(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(settings_authority_module, "MAX_SETTINGS_EVENTS", 2)
    authority = SettingsAuthority(tmp_path)
    for revision, value in enumerate(("mono", "daylight", "contrast")):
        authority.apply(
            "app:agent-rocko",
            expected_revision=revision,
            idempotency_key=f"event-{revision}",
            changes=[{"operation": "set", "key": "appearance.theme", "value": value}],
            actor_id="owner",
        )
    page = authority.read_events(["app:agent-rocko"], after_sequence=0)
    assert page["events"] == []
    assert page["oldest_available_sequence"] == 2
    assert page["newest_available_sequence"] == 3
    assert page["resync_required"] is True
    assert page["next_after_sequence"] == 0


def test_event_bounds_and_retention_are_isolated_to_requested_scopes(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(settings_authority_module, "MAX_SETTINGS_EVENTS", 2)
    authority = SettingsAuthority(tmp_path)
    for scope, key, revision, value in (
        ("user:alice", "alice-one", 0, "mono"),
        ("user:bob", "bob-one", 0, "daylight"),
        ("user:bob", "bob-two", 1, "contrast"),
    ):
        authority.apply(
            scope,
            expected_revision=revision,
            idempotency_key=key,
            changes=[{"operation": "set", "key": "appearance.theme", "value": value}],
            actor_id=scope.removeprefix("user:"),
        )

    bob = authority.read_events(["user:bob"], after_sequence=0)
    assert bob["oldest_available_sequence"] == 2
    assert bob["newest_available_sequence"] == 3
    assert bob["resync_required"] is False
    assert [event["actor_id"] for event in bob["events"]] == ["bob", "bob"]

    alice = authority.read_events(["user:alice"], after_sequence=0)
    assert alice["oldest_available_sequence"] is None
    assert alice["newest_available_sequence"] is None
    assert alice["events"] == []
    assert alice["resync_required"] is True

    untouched = authority.read_events(["user:charlie"], after_sequence=0)
    assert untouched["oldest_available_sequence"] is None
    assert untouched["newest_available_sequence"] is None
    assert untouched["resync_required"] is False


def test_startup_rejects_schema_drift(tmp_path) -> None:
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    database_path = settings_dir / "settings.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE settings_scope_documents (wrong TEXT)")
        connection.execute("PRAGMA user_version=1")
    with pytest.raises(SettingsError, match="unsupported shape"):
        SettingsAuthority(tmp_path)


def test_new_scope_document_admission_is_bounded(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings_authority_module, "MAX_SETTINGS_SCOPE_DOCUMENTS", 1)
    authority = SettingsAuthority(tmp_path)
    authority.apply(
        "user:alice",
        expected_revision=0,
        idempotency_key="alice-setting",
        changes=[{"operation": "set", "key": "appearance.theme", "value": "mono"}],
        actor_id="alice",
    )
    with pytest.raises(SettingsCapacityError, match="capacity"):
        authority.apply(
            "user:bob",
            expected_revision=0,
            idempotency_key="bob-setting",
            changes=[{"operation": "set", "key": "appearance.theme", "value": "mono"}],
            actor_id="bob",
        )
    assert authority.scope_revision("user:bob") == 0
    assert authority.read_events(["user:bob"])["events"] == []
