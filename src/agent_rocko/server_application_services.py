"""Shared server discovery and local-operator publication/credential controls."""
from __future__ import annotations

import time
from collections.abc import Mapping

from .application_services import (ApplicationCapabilityStatus, ApplicationServiceBinding, ApplicationServiceError,
                                   _clone_json, approved_model_call)
from .remote_ingress import RemoteIngressLimits, RemoteIngressError
from .model_provider import ModelProviderError


# parity-1 (the owner, 2026-11-24): the network settings and removing Windows forwarding are a model's to ask for
# too, with its effect approval. Allowing the port through Windows and client tokens (a secret shown once) stay here.
MODEL_SERVER_ACTIONS = frozenset({"network.configure", "windows.addresses", "windows.remove"})


def _local_operator(context, action=None):
    if action in MODEL_SERVER_ACTIONS and approved_model_call(context):
        return
    p = context.principal
    if (not p.authenticated or p.remote or p.transport != "http" or not p.principal_id.startswith("first-party-ui:")
            or context.mediated_workload_id is not None):
        raise ApplicationServiceError("server.local_operator_required", "Use the local Server or Clients page for network access and client credentials", status=403)


def build_server_application_bindings(manager, ingress, cli_routes, *, scope_provider):
    def ready(capability):
        return ApplicationCapabilityStatus(capability, "available", "ready", "qualified_with_limits", True,
            reason="Unified server controls are bound; network publication is explicit")

    def cli_result(context, snapshot):
        if getattr(context, "mediated_workload_id", None) and len(snapshot.get("status", [])) > 8:
            return cli_routes.settings_page("", snapshot)
        return snapshot

    def read(context, payload):
        if payload:
            raise ApplicationServiceError("server.invalid_request", "Server status takes no parameters", status=400)
        snapshot = cli_routes.snapshot()
        if getattr(context, "mediated_workload_id", None):
            snapshot = cli_routes.settings_page("", snapshot)
        return {"schema_version": 1, **manager.snapshot(), "cli": snapshot,
                "available_scopes": sorted(scope_provider())}

    def client_source(context, payload):
        if payload:
            raise ApplicationServiceError("server.invalid_request", "Client download takes no parameters", status=400)
        from pathlib import Path
        import hashlib
        content = Path(__file__).with_name("reference_client.py").read_bytes()
        if len(content) > 128 * 1024:
            raise ApplicationServiceError("server.client.unavailable", "The standalone client exceeds its size bound", status=503)
        return {"schema_version": 1, "filename": "agent_rocko_client.py", "content": content.decode("utf-8"),
                "sha256": hashlib.sha256(content).hexdigest(), "dependencies": "Python standard library"}

    def manage(context, payload):
        _local_operator(context, payload.get("action") if isinstance(payload, Mapping) else None)
        payload = _clone_json(payload)
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError("server.cancelled", "Server change was cancelled before dispatch", status=409)
        try:
            action = payload.get("action")
            if payload.get("confirmed") is not True:
                raise ValueError("Confirm before changing network publication")
            if action == "network.configure" and set(payload) == {"action", "config", "confirmed"}:
                return {"schema_version": 1, **manager.configure(payload["config"])}
            if action == "windows.addresses" and set(payload) == {"action", "confirmed"}:
                return {"schema_version": 1, **manager.windows_addresses()}
            if action in {"windows.apply", "windows.remove"} and set(payload) == {"action", "confirmed"}:
                return {"schema_version": 1, **manager.apply_windows_forwarding(remove=action == "windows.remove")}
            raise ValueError("Unsupported server action or fields")
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            raise ApplicationServiceError("server.configuration_failed", str(exc)[:512], status=409) from None

    def clients(context, payload):
        _local_operator(context)
        payload = _clone_json(payload)
        try:
            action = payload.get("action")
            if action == "list" and set(payload) == {"action"}:
                return {"schema_version": 1, "clients": [r.as_dict() for r in ingress.list_credentials()]}
            if context.cancelled() or context.deadline_expired():
                raise ValueError("Client change was cancelled before dispatch")
            if action == "revoke" and set(payload) == {"action", "credential_id", "confirmed"} and payload["confirmed"] is True:
                result = ingress.revoke_credential(payload["credential_id"])
                return {"schema_version": 1, "client": result.as_dict()}
            required = {"action", "credential_id", "scopes", "expires_seconds", "requests_per_minute", "max_concurrent", "confirmed"}
            if action != "issue" or set(payload) != required or payload["confirmed"] is not True:
                raise ValueError("Unsupported client action or fields")
            scopes = payload["scopes"]
            if not isinstance(scopes, list) or not scopes or not all(isinstance(v, str) for v in scopes) or not set(scopes) <= set(scope_provider()):
                raise ValueError("Select scopes from the current public capability catalog")
            seconds = payload["expires_seconds"]
            if type(seconds) is not int or not 0 <= seconds <= 366 * 86400:
                raise ValueError("Expiry must be zero (no expiry) or at most 366 days")
            issued = ingress.issue_credential(payload["credential_id"], "client:" + payload["credential_id"], tuple(sorted(set(scopes))),
                expires_at_ns=time.time_ns() + seconds * 10**9 if seconds else None,
                limits=RemoteIngressLimits(max_requests_per_window=payload["requests_per_minute"], max_concurrent_requests=payload["max_concurrent"]))
            return {"schema_version": 1, **issued.as_dict(), "shown_once": True}
        except RemoteIngressError as exc:
            raise ApplicationServiceError("server." + exc.code, exc.message, status=exc.status) from None
        except KeyError:
            raise ApplicationServiceError("server.clients.not_found", "Client credential was not found", status=404) from None
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError("server.clients.invalid_request", str(exc)[:512], status=400) from None

    def cli(context, payload):
        payload = _clone_json(payload)
        try:
            if payload.get("action") == "status" and set(payload) <= {"action", "after"}:
                result = cli_routes.snapshot()
                if "after" in payload or (getattr(context, "mediated_workload_id", None) and len(result["status"]) > 8):
                    result = cli_routes.settings_page(payload.get("after", ""), result)
                return {"schema_version": 1, **result}
            if payload.get("action") != "configure" or payload.get("confirmed") is not True:
                raise ValueError("Supply confirmed explicit CLI model routes")
            if context.cancelled() or context.deadline_expired():
                raise ValueError("CLI route change was cancelled before dispatch")
            if set(payload) in ({"action", "routes", "confirmed"}, {"action", "routes", "confirmed", "list_version"}):
                return {"schema_version": 1, **cli_result(context, cli_routes.configure(payload["routes"], **(
                    {"list_version": payload["list_version"]} if "list_version" in payload else {"preserve_omitted": True})))}
            setting = {k: v for k, v in payload.items() if k not in {"action", "confirmed"}}
            return {"schema_version": 1, **cli_result(context, cli_routes.configure_setting(setting))}
        except ModelProviderError as exc:
            raise ApplicationServiceError("server.cli.busy", str(exc), status=409) from None
        except (TypeError, ValueError, OSError) as exc:
            raise ApplicationServiceError("server.cli.invalid_request", str(exc)[:512], status=400) from None

    return tuple(ApplicationServiceBinding(capability, handler, lambda c=capability: ready(c)) for capability, handler in
        (("server.read", read), ("server.client", client_source), ("server.manage", manage), ("server.clients", clients), ("server.cli", cli)))
