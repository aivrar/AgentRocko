from __future__ import annotations

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.settings_application_services import (
    build_settings_application_service_bindings,
)
from agent_rocko.settings_authority import SettingsAuthority


def _context(principal_id: str = "alice") -> ApplicationServiceContext:
    principal = ApplicationPrincipal.internal(
        principal_id, ("settings:manage", "settings:read")
    )
    return ApplicationServiceContext("settings-request", principal)


def test_bindings_manage_read_events_and_enforce_scope_ownership(tmp_path) -> None:
    bindings = {
        binding.capability_id: binding
        for binding in build_settings_application_service_bindings(
            SettingsAuthority(tmp_path)
        )
    }
    assert set(bindings) == {"settings.manage", "settings.read"}
    context = _context()
    result = bindings["settings.manage"].handler(
        context,
        {
            "action": "apply",
            "scope": {"kind": "user", "scope_id": "alice"},
            "expected_revision": 0,
            "idempotency_key": "service-write",
            "dry_run": False,
            "changes": [
                {"operation": "set", "key": "appearance.theme", "value": "mono"}
            ],
        },
    )
    assert result["current_revision"] == 1
    snapshot = bindings["settings.read"].handler(
        context, {"scopes": ["app:agent-rocko", "user:alice"]}
    )
    assert snapshot["scope_revisions"]["user:alice"] == 1
    events = bindings["settings.read"].handler(
        context,
        {"view": "events", "scopes": ["user:alice"], "after_sequence": "0"},
    )
    assert events["events"][0]["actor_id"] == "alice"
    assert bindings["settings.manage"].status_provider().accepts_requests is True

    with pytest.raises(ApplicationServiceError) as forbidden:
        bindings["settings.read"].handler(context, {"scopes": ["user:bob"]})
    assert forbidden.value.code == "settings.scope_forbidden"
    with pytest.raises(ApplicationServiceError) as invalid:
        bindings["settings.manage"].handler(context, {"action": "unknown"})
    assert invalid.value.code == "settings.action_unsupported"  # sw27


def test_custom_scope_authorizer_can_bind_project_authority(tmp_path) -> None:
    authority = SettingsAuthority(tmp_path)
    bindings = {
        binding.capability_id: binding
        for binding in build_settings_application_service_bindings(
            authority,
            scope_authorizer=lambda _context, scope, _write: (
                scope.scope_id == "project-one"
            ),
        )
    }
    snapshot = bindings["settings.read"].handler(
        _context(), {"scopes": ["project:project-one"]}
    )
    assert snapshot["scope_revisions"] == {"project:project-one": 0}


def test_bindings_never_translate_fatal_process_exceptions(tmp_path) -> None:
    def fatal_authorizer(*_args) -> bool:
        raise MemoryError("fatal")

    read = build_settings_application_service_bindings(
        SettingsAuthority(tmp_path), scope_authorizer=fatal_authorizer
    )[1].handler
    with pytest.raises(MemoryError, match="fatal"):
        read(_context(), {"scopes": ["app:agent-rocko"]})


def test_event_cursor_above_sqlite_int64_is_a_safe_bad_request(tmp_path) -> None:
    read = build_settings_application_service_bindings(SettingsAuthority(tmp_path))[
        1
    ].handler
    with pytest.raises(ApplicationServiceError) as rejected:
        read(
            _context(),
            {
                "view": "events",
                "scopes": ["app:agent-rocko"],
                "after_sequence": 2**63,
            },
        )
    assert rejected.value.code == "settings.invalid_request"
    assert rejected.value.status == 400
