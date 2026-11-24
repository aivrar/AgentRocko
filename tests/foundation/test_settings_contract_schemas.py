from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from agent_rocko.settings_authority import SettingsAuthority


CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "product"


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((CONTRACTS / name).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def test_settings_runtime_documents_match_strict_product_schemas(tmp_path) -> None:
    authority = SettingsAuthority(tmp_path)
    command = {
        "action": "apply",
        "scope": {"kind": "app", "scope_id": "agent-rocko"},
        "expected_revision": 0,
        "idempotency_key": "schema-command",
        "dry_run": False,
        "changes": [{"operation": "set", "key": "appearance.theme", "value": "mono"}],
    }
    _validator("settings-command.schema.json").validate(command)
    result = authority.apply(
        command["scope"],
        expected_revision=command["expected_revision"],
        idempotency_key=command["idempotency_key"],
        dry_run=command["dry_run"],
        changes=command["changes"],
        actor_id="owner",
    )
    _validator("settings-mutation-result.schema.json").validate(result)
    _validator("settings-snapshot.schema.json").validate(
        authority.read(["app:agent-rocko"])
    )
    _validator("settings-event-page.schema.json").validate(
        authority.read_events(["app:agent-rocko"])
    )


def test_local_preference_migration_command_schema_is_exact() -> None:
    migration = {
        "action": "migrate_local_preferences",
        "scope": {"kind": "user", "scope_id": "alice"},
        "expected_revision": 0,
        "idempotency_key": "migrate-schema",
        "dry_run": True,
        "local_preferences": {
            "agent-rocko.show-welcome": "shown",
            "agent-rocko.theme": "midnight",
            "agent-rocko.density": "comfortable",
            "agent-rocko.motion": "full",
        },
    }
    _validator("settings-command.schema.json").validate(migration)
