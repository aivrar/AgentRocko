"""Permission and effect checks for native optional ecosystem packs."""

from __future__ import annotations

from pathlib import Path
import subprocess

from .application_services import ApplicationServiceError, approved_model_call
from .optional_ecosystem_packs import (
    EcosystemPackCancelledError,
    install_optional_ecosystem_pack,
    list_optional_ecosystem_packs,
    remove_optional_ecosystem_pack,
    test_optional_ecosystem_pack,
)

ECOSYSTEM_PACK_READ_ACTIONS = {
    "ecosystem_packs_list": set(),
}
ECOSYSTEM_PACK_MANAGEMENT_FIELDS = {
    "ecosystem_pack_install": {"pack_id", "accept_license"},
    "ecosystem_pack_remove": {"pack_id"},
    "ecosystem_pack_test": {"pack_id"},
}
ECOSYSTEM_PACK_EFFECT_ACTIONS = frozenset({
    "ecosystem_pack_install",
    "ecosystem_pack_remove",
    "ecosystem_pack_test",
})


def _arguments(payload, fields):
    if set(payload) - fields - {"action"}:
        raise ValueError("Unexpected ecosystem pack request fields")
    return {key: payload[key] for key in fields if key in payload}


def _check(context):
    if context.cancelled():
        raise ApplicationServiceError(
            "capability.cancelled", "Ecosystem pack request cancelled", status=409
        )
    if context.deadline_expired():
        raise ApplicationServiceError(
            "capability.deadline_exceeded",
            "Ecosystem pack request deadline expired",
            status=504,
        )


def _pack_id(value) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 128:
        raise ValueError("pack_id must identify one optional ecosystem pack")
    return value


def _state_root(fabric) -> Path:
    root = getattr(fabric, "state_root", None)
    if root is None:
        self_build = getattr(fabric, "self_build", None)
        root = getattr(self_build, "state_root", None)
    if root is None:
        raise ValueError("Ecosystem pack storage root is unavailable")
    return Path(root)


def read_ecosystem_packs(fabric, context, payload):
    action = payload["action"]
    _arguments(payload, ECOSYSTEM_PACK_READ_ACTIONS[action])
    _check(context)
    packs = list_optional_ecosystem_packs(_state_root(fabric))
    return {
        "schema_version": 1,
        "packs": packs,
    }


def manage_ecosystem_packs(fabric, context, payload, *, is_person):
    action = payload["action"]
    args = _arguments(payload, ECOSYSTEM_PACK_MANAGEMENT_FIELDS[action])
    _check(context)
    exact_card = (
        approved_model_call(context)
        and context.local_ui_approved
        and context.task_grant is None
    )
    if action in ECOSYSTEM_PACK_EFFECT_ACTIONS and not (is_person or exact_card):
        raise PermissionError(
            "This ecosystem pack action requires the person or exact approval on a card"
        )
    if context.coordination_action is not None:
        raise PermissionError("Coordination calls cannot manage ecosystem packs")

    pack_id = _pack_id(args.get("pack_id"))
    state_root = _state_root(fabric)
    cancel_fn = lambda: bool(context.cancelled() or context.deadline_expired())
    try:
        if action == "ecosystem_pack_install":
            accept_license = args.get("accept_license", False)
            if type(accept_license) is not bool:
                raise ValueError("accept_license must be boolean")
            pack = install_optional_ecosystem_pack(
                pack_id,
                state_root,
                accept_license=accept_license,
                cancel_check=cancel_fn,
            )
            return {
                "schema_version": 1,
                "action": action,
                "pack": pack,
                "packs": list_optional_ecosystem_packs(state_root),
            }
        if action == "ecosystem_pack_remove":
            removed = remove_optional_ecosystem_pack(
                pack_id,
                state_root,
                cancel_check=cancel_fn,
            )
            return {
                "schema_version": 1,
                "action": action,
                **removed,
                "packs": list_optional_ecosystem_packs(state_root),
            }
        result = test_optional_ecosystem_pack(
            pack_id,
            state_root,
            cancel_check=cancel_fn,
        )
        return {
            "schema_version": 1,
            "action": action,
            **result,
        }
    except EcosystemPackCancelledError:
        _check(context)
        raise ApplicationServiceError(
            "capability.cancelled", "Ecosystem pack request cancelled", status=409
        ) from None
    except (OSError, subprocess.SubprocessError, TimeoutError, RuntimeError) as exc:
        raise ApplicationServiceError(
            "orchestrators.manage.ecosystem_pack_failed",
            str(exc) or "Ecosystem pack operation failed",
            status=502,
        ) from None
