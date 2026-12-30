"""Frontend-neutral application-service bindings for durable Settings."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    approved_model_call,
)
from .settings_authority import SettingsAuthority
from .settings_contracts import (
    MAX_SETTINGS_PAGE_SIZE,
    MAX_SETTINGS_EVENT_SEQUENCE,
    SETTINGS_READ_ACTIONS,
    SettingScope,
    SettingsCapacityError,
    SettingsConflict,
    SettingsIntegrityError,
    SettingsSecretRejected,
)


SettingsScopeAuthorizer = Callable[
    [ApplicationServiceContext, SettingScope, bool], bool
]

# sw22 (the user's decision 8, 2026-11-16): a model asked to change one of AR's own settings found this service first
# and was refused about 20 times with nothing saying where those settings live. Every refusal for a scope, view or
# action this service does not hold now says it, and so does its tool use text (mediated_application_services).
HARNESS_SETTINGS_ELSEWHERE = (
    "AR's harness settings (execution, routes, limits, project copies, logs: the ones on the Settings page) are not "
    "held here; this service holds only app:agent-rocko and user:<your principal> preferences. Read them with "
    'application.models.fleet {"action":"endpoints.status"}: harness.saved.settings (the saved fields), '
    "harness.unsaved_fields (the other fields a save may add, at their defaults until saved) and "
    'harness.saved.revision. Save with application.models.fleet.effects {"action":"endpoints.harness_save",'
    '"settings":<all of harness.saved.settings with only the asked fields changed or added>,"expected_revision":'
    '<harness.saved.revision>,"command_id":"<new stable ID>"}. A save that is refused names the allowed values, so '
    "read the refusal and save again; a wrong field name is refused with the allowed names. A setting only the "
    "person may change is refused there with its plain reason."
)


# sw27: the actions manage's dispatcher handles, stated beside it, so the check before an approval card refuses any
# other (with HARNESS_SETTINGS_ELSEWHERE) before a person is asked. Before, a harness_save sent here got its card first.
SETTINGS_MANAGE_ACTIONS = frozenset({"apply", "migrate_local_preferences"})


def _elsewhere(error: BaseException) -> BaseException:
    """The same refusal, with where the harness settings live."""
    return type(error)(f"{error}. {HARNESS_SETTINGS_ELSEWHERE}")


def _scope(value: Any) -> SettingScope:
    try:
        return SettingScope.from_value(value)
    except (TypeError, ValueError) as error:
        raise _elsewhere(error) from None


def _fields(payload: Mapping[str, Any], expected: set[str]) -> None:
    if not isinstance(payload, Mapping) or set(payload) != expected:
        raise _elsewhere(ValueError("request fields are invalid"))  # sw22b


def _optional_integer(
    payload: Mapping[str, Any], field: str, default: int, maximum: int
) -> int:
    value = payload.get(field, default)
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ValueError(f"{field} must be an integer") from exc
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= maximum
    ):
        raise ValueError(f"{field} must be between 1 and {maximum}")
    return value


def _optional_nonnegative_integer(
    payload: Mapping[str, Any], field: str, default: int, maximum: int
) -> int:
    value = payload.get(field, default)
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ValueError(f"{field} must be an integer") from exc
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= maximum
    ):
        raise ValueError(f"{field} must be between 0 and {maximum}")
    return value


def _app_scope_allowed(
    context: ApplicationServiceContext, scope: SettingScope, write: bool
) -> bool:
    """The app's settings hold for everyone here, so a remote client may read but never change them."""
    return scope.scope_id == "agent-rocko" and not (write and context.principal.remote)


def _capsule_scope_allowed(
    context: ApplicationServiceContext, scope: SettingScope
) -> bool:
    """A capsule's settings (consensus.*) belong to the local page and that capsule itself; never a remote client."""
    principal = context.principal
    return not principal.remote and (
        principal.principal_id.startswith("first-party-ui:")
        or principal.principal_id == f"capsule/{scope.scope_id}"
    )


def _default_scope_authorizer(
    context: ApplicationServiceContext,
    scope: SettingScope,
    write: bool,
) -> bool:
    if scope.kind == "app":
        return _app_scope_allowed(context, scope, write)
    if scope.kind == "capsule":
        return _capsule_scope_allowed(context, scope)
    if scope.kind == "user":
        return scope.scope_id == context.principal.principal_id
    return False


def first_party_scope_authorizer(
    context: ApplicationServiceContext,
    scope: SettingScope,
    write: bool,
) -> bool:
    """The installed app's rule: the local page is the person (scope user:user). parity-1: a model's own approved
    tool call may also read and write the person's own preferences (theme, density, motion, show welcome) there;
    writing goes through the settings.manage effect tool, so the permission level decides whether a card shows."""
    if scope.kind == "app":
        return _app_scope_allowed(context, scope, write)
    if scope.kind == "capsule":
        return _capsule_scope_allowed(context, scope)
    if scope.kind != "user":
        return False
    principal_id = context.principal.principal_id
    if principal_id.startswith("first-party-ui:"):
        return scope.scope_id == "user"
    return scope.scope_id == principal_id or (scope.scope_id == "user" and approved_model_call(context))


def _translate(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, SettingsCapacityError):
        return ApplicationServiceError(
            "settings.capacity_exceeded", str(error), status=409
        )
    if isinstance(error, SettingsConflict):
        if error.conflict_kind == "idempotency":
            return ApplicationServiceError(
                "settings.idempotency_conflict", str(error), status=409
            )
        message = str(error)
        if error.current_revision is not None:
            message = f"{message}; current_revision={error.current_revision}"
        return ApplicationServiceError(
            "settings.revision_conflict", message, status=409
        )
    if isinstance(error, SettingsSecretRejected):
        return ApplicationServiceError(
            "settings.secret_rejected", str(error), status=400
        )
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError(
            "settings.invalid_request", str(error), status=400
        )
    if isinstance(error, (SettingsIntegrityError, sqlite3.Error, OSError)):
        return ApplicationServiceError(
            "settings.integrity_failed",
            "Durable Settings state could not be safely read or changed",
            status=500,
        )
    return ApplicationServiceError(
        "settings.internal_failure", "Settings processing failed", status=500
    )


def build_settings_application_service_bindings(
    authority: SettingsAuthority,
    *,
    scope_authorizer: SettingsScopeAuthorizer | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind Settings read/manage without assuming a frontend or transport."""

    if not isinstance(authority, SettingsAuthority):
        raise TypeError("authority must be SettingsAuthority")
    authorize = scope_authorizer or _default_scope_authorizer
    if not callable(authorize):
        raise TypeError("scope_authorizer must be callable")

    def require_scope(
        context: ApplicationServiceContext, scope: SettingScope, write: bool
    ) -> None:
        if not authorize(context, scope, write):
            raise ApplicationServiceError(
                "settings.scope_forbidden",
                "The caller does not own the requested Settings scope. " + HARNESS_SETTINGS_ELSEWHERE,
                status=403,
            )

    def read(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            if isinstance(payload, Mapping) and "action" in payload:
                if payload.get("action") == "capabilities":
                    if set(payload) != {"action"}:
                        raise _elsewhere(ValueError("request fields are invalid"))  # sw22b
                    return {"actions": list(SETTINGS_READ_ACTIONS)}
                raise ValueError(
                    "settings read action is unsupported. Use view=effective or view=events with scopes. "
                    f"{HARNESS_SETTINGS_ELSEWHERE} Supported actions: {', '.join(SETTINGS_READ_ACTIONS)}"
                )
            allowed = {
                "view",
                "scopes",
                "area",
                "search",
                "after_key",
                "after_sequence",
                "limit",
            }
            if not isinstance(payload, Mapping) or not set(payload) <= allowed:
                raise _elsewhere(ValueError("request fields are invalid"))  # sw22b
            if "scopes" not in payload:
                raise _elsewhere(ValueError("scopes is required"))
            scopes_value = payload["scopes"]
            if isinstance(scopes_value, str):
                scopes_value = [scopes_value]
            if not isinstance(scopes_value, Sequence) or isinstance(
                scopes_value, (bytes, bytearray)
            ):
                raise TypeError("scopes must be an ordered array")
            scopes = tuple(_scope(value) for value in scopes_value)
            for scope in scopes:
                require_scope(context, scope, False)
            view = payload.get("view", "effective")
            if view == "events":
                if set(payload) - {"view", "scopes", "after_sequence", "limit"}:
                    raise _elsewhere(ValueError("event request fields are invalid"))  # sw22b
                return authority.read_events(
                    scopes,
                    after_sequence=_optional_nonnegative_integer(
                        payload,
                        "after_sequence",
                        0,
                        MAX_SETTINGS_EVENT_SEQUENCE,
                    ),
                    limit=_optional_integer(
                        payload, "limit", 100, MAX_SETTINGS_PAGE_SIZE
                    ),
                )
            if view != "effective":
                raise _elsewhere(ValueError("settings read view is unsupported"))
            if "after_sequence" in payload:
                raise _elsewhere(ValueError("after_sequence applies only to the events view"))  # sw22b
            for field in ("area", "search", "after_key"):
                value = payload.get(field)
                if value is not None and not isinstance(value, str):
                    raise TypeError(f"{field} must be text or null")
            return authority.read(
                scopes,
                area=payload.get("area"),
                search=payload.get("search"),
                after_key=payload.get("after_key"),
                limit=_optional_integer(payload, "limit", 50, MAX_SETTINGS_PAGE_SIZE),
            )
        except ApplicationServiceError:
            raise
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError):
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def manage(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            if not isinstance(payload, Mapping):
                raise _elsewhere(TypeError("request must be an object"))  # sw22b
            action = payload.get("action")
            if not isinstance(action, str) or action not in SETTINGS_MANAGE_ACTIONS:
                raise ApplicationServiceError(
                    "settings.action_unsupported",
                    "settings action is unsupported. " + HARNESS_SETTINGS_ELSEWHERE,
                    status=400,
                )
            if action == "apply":
                _fields(
                    payload,
                    {
                        "action",
                        "scope",
                        "expected_revision",
                        "idempotency_key",
                        "dry_run",
                        "changes",
                    },
                )
                scope = _scope(payload["scope"])
                require_scope(context, scope, True)
                return authority.apply(
                    scope,
                    expected_revision=payload["expected_revision"],
                    idempotency_key=payload["idempotency_key"],
                    changes=payload["changes"],
                    actor_id=context.principal.principal_id,
                    dry_run=payload["dry_run"],
                )
            if action == "migrate_local_preferences":
                _fields(
                    payload,
                    {
                        "action",
                        "scope",
                        "expected_revision",
                        "idempotency_key",
                        "dry_run",
                        "local_preferences",
                    },
                )
                scope = _scope(payload["scope"])
                require_scope(context, scope, True)
                return authority.migrate_local_preferences(
                    scope,
                    expected_revision=payload["expected_revision"],
                    idempotency_key=payload["idempotency_key"],
                    local_preferences=payload["local_preferences"],
                    actor_id=context.principal.principal_id,
                    dry_run=payload["dry_run"],
                )
            raise _elsewhere(ValueError("settings action is unsupported"))
        except ApplicationServiceError:
            raise
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError):
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "verified",
            True,
            reason="Durable revision-checked Settings authority is ready",
        )

    return (
        ApplicationServiceBinding(
            "settings.manage", manage, lambda: status("settings.manage"),
            actions=SETTINGS_MANAGE_ACTIONS, refusal_words=HARNESS_SETTINGS_ELSEWHERE,
        ),
        ApplicationServiceBinding(
            "settings.read", read, lambda: status("settings.read")
        ),
    )


__all__ = [
    "SETTINGS_MANAGE_ACTIONS",
    "first_party_scope_authorizer",
    "SettingsScopeAuthorizer",
    "build_settings_application_service_bindings",
]
