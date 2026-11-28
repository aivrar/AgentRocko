"""CLI sign-in secrets belong exclusively to the local first-party UI."""
from .application_services import ApplicationServiceError
from .hugging_face_access import require_local_ui
from .native_cli_auth import CliAuthInvalidCode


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


def handle_cli_auth(manager, context, payload):
    action = payload.get("action")
    fields = {"cli.auth.status": {"action"},
              "cli.auth.start": {"action", "transport", "role", "confirmed"},
              "cli.auth.cancel": {"action", "job_id"},
              "cli.auth.complete": {"action", "job_id", "code"}}
    try:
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
