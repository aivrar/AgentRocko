"""Manual and mediated-tool entrypoints share this LM Studio action boundary."""

from .application_services import ApplicationServiceError, approved_model_call
from .lm_studio import load_options
from .lm_studio_lifecycle import LMStudioLifecycleBusy


READ_ACTIONS = ("lmstudio.options", "lmstudio.status")
EFFECT_ACTIONS = ("lmstudio.inventory", "lmstudio.fit", "lmstudio.load", "lmstudio.unload", "lmstudio.reconcile", "lmstudio.inspect", "lmstudio.recover", "lmstudio.release_interrupted")


def handle_lm_studio(manager, context, payload, *, unavailable_reason=None):
    action = payload.get("action")
    fields = {
        "lmstudio.options": {"action", "model_type"},
        "lmstudio.status": {"action", "instance_id", "view", "before_rowid"},
        "lmstudio.inventory": {"action"},
        "lmstudio.fit": {"action", "model_key", "config", "resources"},
        "lmstudio.load": {"action", "command_key", "model_key", "model_type", "config",
                          "resources", "ttl_seconds", "confirmed"},
        "lmstudio.unload": {"action", "instance_id", "confirmed"},
        "lmstudio.reconcile": {"action"},
        "lmstudio.inspect": {"action", "instance_id"},
        "lmstudio.recover": {"action", "instance_id", "expected_reference", "confirmed"},
        "lmstudio.release_interrupted": {"action", "instance_id", "expected_command_key", "confirmed_remote_stop", "reason"},
    }
    try:
        if action not in fields or set(payload) - fields[action]:
            raise ValueError("Unsupported LM Studio action or fields")
        if action == "lmstudio.options":
            return {"schema_version": 1, "available": manager is not None,
                    "unavailable_reason": (unavailable_reason or "LM Studio SDK management is not configured") if manager is None else None,
                    **(load_options(payload.get("model_type", "llm")) if manager is None
                       else manager.options(payload.get("model_type", "llm")))}
        if action == "lmstudio.status":
            compact = payload.get("view") == "compact"
            if ("view" in payload and not compact
                    or "before_rowid" in payload and not compact
                    or compact and "instance_id" in payload):
                raise ValueError("Use compact status with an optional history cursor, or full status with an instance ID")
            if "before_rowid" in payload and (type(payload["before_rowid"]) is not int
                    or not 1 <= payload["before_rowid"] < 2**63):
                raise ValueError("before_rowid must be a positive instance-history cursor")
            instance_id = payload.get("instance_id")
            if "instance_id" in payload and (not isinstance(instance_id, str) or not 1 <= len(instance_id) <= 96):
                raise ValueError("An exact instance ID is required")
            rows = (manager.compact_status(before_rowid=payload.get("before_rowid"))
                    if compact and manager is not None else
                    {"view": "compact", "active": [], "history_counts": {"released": 0, "rejected": 0},
                     "history": [], "has_more": False, "next_before_rowid": None} if compact else
                    {"instances": ([] if manager is None else manager.status(instance_id)
                                   if instance_id is not None else manager.status())})
            return {"schema_version": 1, "available": manager is not None, **rows,
                    "maintenance_error": None if manager is None else manager.last_maintenance_error,
                    "external_refresh_error": None if manager is None else getattr(manager, "external_refresh_error", None),
                    "unavailable_reason": (unavailable_reason or "LM Studio SDK management is not configured") if manager is None else None}
        if manager is None:
            raise ApplicationServiceError("models.lmstudio.unavailable", "LM Studio SDK management is not configured", status=503)
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError("models.lmstudio.cancelled", "LM Studio operation cancelled before dispatch", status=409)
        if action == "lmstudio.release_interrupted":
            principal = getattr(context, "principal", None)
            # parity-1: the person's confirmation from the page, or a model asking for it with its effect approval.
            if principal is None or not approved_model_call(context) and (
                    not principal.authenticated or principal.remote
                    or principal.transport != "http"
                    or not principal.principal_id.startswith("first-party-ui:")
                    or getattr(context, "mediated_workload_id", None) is not None):
                raise ApplicationServiceError("models.lmstudio.operator_required",
                    "A local operator must confirm that the remote load stopped.", status=403)
            return {"schema_version": 1, "instance": manager.release_interrupted(
                payload.get("instance_id"), expected_command_key=payload.get("expected_command_key"),
                confirmed_remote_stop=payload.get("confirmed_remote_stop"),
                operator_id=principal.principal_id, reason=payload.get("reason"))}
        if action == "lmstudio.inventory":
            inventory = manager.management.inventory()
            try:
                manager.refresh_external_routes(inventory)
            except ValueError:
                # Route validation can fail after successful model discovery.
                # The lifecycle records that failure for lmstudio.status.
                pass
            return {"schema_version": 1, **inventory}
        if action == "lmstudio.fit":
            return {"schema_version": 1, **manager.fit(model_key=payload.get("model_key"),
                config=payload.get("config"), resources=payload.get("resources"))}
        if action == "lmstudio.reconcile":
            return {"schema_version": 1, "instances": manager.reconcile()}
        if action in {"lmstudio.inspect", "lmstudio.recover", "lmstudio.unload"}:
            instance_id = payload.get("instance_id")
            if not isinstance(instance_id, str) or not 1 <= len(instance_id) <= 96:
                raise ValueError("An exact instance ID is required")
        if action == "lmstudio.inspect":
            return {"schema_version": 1, **manager.recovery_snapshot(instance_id)}
        if payload.get("confirmed") is not True:
            raise ValueError('Model lifecycle changes require confirmation: pass "confirmed": true with the same request')
        if action == "lmstudio.unload":
            instance_id = payload.get("instance_id")
            if not isinstance(instance_id, str) or not 1 <= len(instance_id) <= 96:
                raise ValueError("An exact instance ID is required")
            return {"schema_version": 1, "instance": manager.unload(instance_id)}
        if action == "lmstudio.recover":
            return {"schema_version": 1, "instance": manager.recover(instance_id,
                expected_reference=payload.get("expected_reference"))}
        return {"schema_version": 1, "instance": manager.load(
            command_key=payload.get("command_key"), model_key=payload.get("model_key"),
            model_type=payload.get("model_type", "llm"), config=payload.get("config"),
            resources=payload.get("resources"), ttl_seconds=payload.get("ttl_seconds", 600))}
    except ApplicationServiceError:
        raise
    except (ValueError, TypeError) as exc:
        raise ApplicationServiceError("models.lmstudio.invalid_request", str(exc), status=400) from None
    except LMStudioLifecycleBusy as exc:
        raise ApplicationServiceError("models.lmstudio.busy", str(exc), status=409) from None
    except LookupError as exc:
        raise ApplicationServiceError("models.lmstudio.instance_missing", str(exc), status=404) from None
    except Exception as exc:
        category = type(exc).__name__[:96]
        message = (f"LM Studio connection failed ({category}). Check that its server is running, then try Find models again."
                   if action == "lmstudio.inventory" else
                   f"LM Studio operation did not complete ({category}). Check instance status before retrying.")
        raise ApplicationServiceError("models.lmstudio.operation_failed",
            message, status=503) from exc
