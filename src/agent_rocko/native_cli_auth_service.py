"""CLI sign-in secrets belong exclusively to the local first-party UI."""
from .application_services import ApplicationServiceError
from .hugging_face_access import require_local_ui
from .native_cli_auth import COMPONENTS, PROFILES, TRANSPORTS, CliAuthInvalidCode, _guided_profile


def _local_owner(context):
    if getattr(context, "principal", None) is None:
        return None
    try:
        require_local_ui(context)
        if getattr(context, "mediated_workload_id", None) is not None:
            return None
        return context.principal.principal_id
    except ApplicationServiceError:
        return None


def _handle_cli_auth_offer(manager, context, payload):
    if not set(payload).issubset({"action", "transport", "role"}) or "transport" not in payload:
        raise ValueError("Unsupported CLI sign-in action or fields")
    transport = payload["transport"]
    role = payload.get("role", "worker")
    if transport not in TRANSPORTS or role not in PROFILES:
        raise ValueError("Choose a supported CLI and primary or reviewer profile")
    if manager is None:
        return {"schema_version": 1, "offered": False, "installed": False, "already_signed_in": False,
                "transport": transport, "role": role,
                "detail": "Portable CLI sign-in is unavailable in this session."}
    status = manager.status(None)
    if not status.get("available"):
        return {"schema_version": 1, "offered": False, "installed": False, "already_signed_in": False,
                "transport": transport, "role": role,
                "detail": status.get("reason") or "Portable CLI sign-in is unavailable in this session."}
    provider = next((row for row in status.get("providers", ()) if row.get("transport") == transport), None)
    if not provider or not provider.get("installed"):
        return {"schema_version": 1, "offered": False, "installed": False, "already_signed_in": False,
                "transport": transport, "role": role,
                "detail": f"The portable {transport} CLI is not installed yet. Install it first with application.components.update_cli, then call cli.auth.offer again."}
    already = bool((provider.get("completed_profiles") or {}).get(role))
    if not _guided_profile(role):
        return {"schema_version": 1, "offered": False, "installed": True, "already_signed_in": already,
                "transport": transport, "role": role,
                "detail": "This role has a custom executable, account folder or credential override; guided sign-in only manages the default portable profile."}
    fabric = getattr(manager, "chat_fabric", None)
    operation = getattr(context, "operation_id", None)
    principal_id = getattr(getattr(context, "principal", None), "principal_id", "")
    if fabric is None or not operation or not operation.startswith("chat-tools-") or not principal_id.startswith("capsule/"):
        raise ApplicationServiceError(
            "models.cli_auth.chat_turn_required",
            "cli.auth.offer attaches a sign-in card to an active chat turn. Local UI callers can use cli.auth.start directly.",
            status=400,
        )
    offer_id = fabric.record_cli_sign_in_offer(
        context,
        transport=transport,
        role=role,
        component_id=COMPONENTS[transport],
        already_signed_in=already,
    )
    return {
        "schema_version": 1,
        "offered": True,
        "offer_id": offer_id,
        "installed": True,
        "already_signed_in": already,
        "transport": transport,
        "role": role,
        "detail": (
            "Placed a guided sign-in card in this chat. The user can click Sign in on the card; "
            "sign-in links and codes stay between the local app UI and the official CLI and never enter chat."
            if not already else
            "This CLI profile already has a saved sign-in; placed a guided re-sign-in card in this chat so the user can refresh or switch accounts."
        ),
    }


def handle_cli_auth(manager, context, payload):
    action = payload.get("action")
    fields = {"cli.auth.status": {"action"},
              "cli.auth.start": {"action", "transport", "role", "confirmed"},
              "cli.auth.cancel": {"action", "job_id"},
              "cli.auth.complete": {"action", "job_id", "code"}}
    try:
        if action == "cli.auth.offer":
            return _handle_cli_auth_offer(manager, context, payload)
        if action not in fields or set(payload) != fields[action]:
            raise ValueError("Unsupported CLI sign-in action or fields")
        owner = _local_owner(context)
        if action != "cli.auth.status" and owner is None:
            raise ApplicationServiceError("models.cli_auth.local_ui_required",
                "Use the local app's CLI sign-in controls. Codes never belong in chat.", status=403)
        if manager is None:
            if action == "cli.auth.status":
                return {"schema_version": 1, "available": False,
                        "reason": "Portable CLI sign-in is unavailable in this session.", "providers": []}
            raise RuntimeError("Portable CLI sign-in is unavailable")
        if action == "cli.auth.status":
            return manager.status(owner)
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError("models.cli_auth.cancelled", "Sign-in request cancelled before dispatch", status=409)
        if action == "cli.auth.start":
            if payload["confirmed"] is not True:
                raise ValueError("Confirm before starting official CLI sign-in")
            result = manager.start(payload["transport"], payload["role"], owner)
        elif action == "cli.auth.cancel":
            result = manager.cancel(payload["job_id"], owner)
        else:
            result = manager.complete(payload["job_id"], payload["code"], owner)
        return {"schema_version": 1, "job": result}
    except ApplicationServiceError:
        raise
    except CliAuthInvalidCode:
        raise ApplicationServiceError("models.cli_auth.code_invalid",
            "Paste the complete sign-in code without spaces or line breaks.", status=400) from None
    except (TypeError, ValueError) as error:
        raise ApplicationServiceError("models.cli_auth.invalid_request", str(error), status=400) from None
    except LookupError as error:
        if action == "cli.auth.complete":
            raise ApplicationServiceError("models.cli_auth.attempt_unavailable",
                "This sign-in is no longer running. Start again.", status=404) from None
        raise ApplicationServiceError("models.cli_auth.unavailable", str(error), status=404) from None
    except RuntimeError as error:
        raise ApplicationServiceError("models.cli_auth.unavailable", str(error), status=409) from None
