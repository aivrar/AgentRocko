"""One manual/agent boundary for saved routes and explicit startup precedence."""

import json
import os
import threading
import uuid
from pathlib import Path

from .application_services import ApplicationServiceError
from .log_failure_note import note_failure
from .endpoint_configuration import (
    EndpointConfigurationConflict, EndpointConfigurationIntegrityError,
    EndpointConfigurationStore, endpoint_route_limits,
)
from .endpoint_model_pool import EndpointModelPool, EndpointTransportOwner
from .model_provider import ModelProviderError, ModelRoute, review_refusal, validate_bearer_key
from .endpoint_model_discovery import discover_endpoint_models, EndpointModelDiscoveryError
from .hugging_face_access import require_local_ui
from . import guardian_options
from .provider_credentials import ProviderCredentialConflict, ProviderCredentialError, normalize_base_url
from .global_resource_configuration import GlobalResourceConfiguration, validate_phase_limits
from .harness_settings import HarnessSettingsStore, STATUS_ENV, startup_environment, resource_inputs, primary_endpoint, normalize_settings
from .harness_settings import PERSON_ONLY_SETTINGS, person_only_changes
from .harness_settings import allowed_fields  # sw22b
from .harness_settings import DOCUMENT_ID as HARNESS_DOCUMENT_ID, defaults as harness_defaults
from .harness_settings_live import not_applied, restart_fields
from .job_document_store import JobDocumentConflict
from .account_model_pool import label_catalog
from .native_cli_model_catalog_store import NativeCliModelCatalogStore
from .hosted_providers import hosted_providers


READ_ACTIONS = ("endpoints.status", "endpoints.guardian_options")  # +GC
EFFECT_ACTIONS = ("endpoints.save", "endpoints.update", "endpoints.remove",
                  "endpoints.credential_save", "endpoints.credential_remove", "endpoints.harness_save", "endpoints.models", "endpoints.chat_keys", "endpoints.check",
                  "endpoints.guardian_option")  # +GC
_CLI_ROLE_ROUTES = {
    "codex_cli": ("openai.codex-cli", "https://chatgpt.com/codex-cli"),
    "grok_cli": ("xai.grok-cli", "https://x.ai/cli"),
    "claude_agent_sdk": ("anthropic.claude-sdk", "https://claude.ai/agent-sdk"),
    "antigravity_cli": ("google.antigravity-cli", "https://antigravity.google/cli"),
}


def _candidate_role_route(prefix, environment):
    if not any(key.startswith(prefix + "_") for key in environment):
        return None
    transport = str(environment.get(f"{prefix}_TRANSPORT", "openai_compatible")).strip().lower()
    if transport in _CLI_ROLE_ROUTES:
        provider_id, endpoint = _CLI_ROLE_ROUTES[transport]
        default_model = "sonnet" if transport == "claude_agent_sdk" else "configured-default"
        model = str(environment.get(f"{prefix}_MODEL", "")).strip() or default_model
        return ModelRoute(provider_id, endpoint, model, "remote_allowed")
    provider_id = str(environment.get(f"{prefix}_PROVIDER_ID", "")).strip()
    endpoint = str(environment.get(f"{prefix}_ENDPOINT", "")).strip()
    model = str(environment.get(f"{prefix}_MODEL", "")).strip()
    if not (provider_id and endpoint and model):
        return None
    privacy = str(environment.get(f"{prefix}_PRIVACY", "")).strip() or "remote_allowed"
    return ModelRoute(provider_id, endpoint, model, privacy)


class EndpointConfigurationManager:
    def __init__(self, state_root, credentials, *, provider_limits, override_path="", resource_broker=None):
        self.state_root = state_root
        self.live_primary = None
        self.chat_fabric = None
        self._mutation_lock = threading.RLock()
        self._connection_check_lock = threading.Lock()
        self.resource_broker = resource_broker
        self.check_owner_id = "endpoint-setup-" + uuid.uuid4().hex
        self.transports = EndpointTransportOwner()
        self.store = EndpointConfigurationStore(state_root)
        self.harness_settings = HarnessSettingsStore(state_root)
        self.cli_model_catalogs = NativeCliModelCatalogStore(state_root)
        self.credentials = credentials
        self.provider_limits = dict(provider_limits)
        self.override_path = override_path
        self.loaded_revision = None
        self.loaded_routes_sha256 = None
        self.loaded_credential_versions = None
        self.loaded_pool = None
        self._loaded_status = (None, None, None)
        self._loaded_route_inputs = None
        self._live_route_resolver = None
        self.live_activation_failure = None
        self.load_error = None
        self.startup_environment = dict(os.environ)
        enabled = self.startup_environment.get("AR_ENABLE_MODEL_HARNESS")
        self.primary_disabled_reason = ("The launch setting AR_ENABLE_MODEL_HARNESS disables chat. Enable it and restart Rocko."
                                        if enabled is not None and enabled.strip().lower() not in {"1", "true", "yes", "on"}
                                        else None)
        self.loaded_settings = json.loads(self.startup_environment.get(STATUS_ENV, "null"))
        self.resource_config_path = self.startup_environment.get("AR_GLOBAL_RESOURCE_CONFIG", "")
        # The settings this app started with, when the store still holds the revision it loaded: what a save is
        # compared with to say which saved fields still wait for a restart. None when that is not known.
        self.running_settings = None
        try:
            current = self.harness_settings.snapshot()
            if isinstance(self.loaded_settings, dict) and current["sha256"] == self.loaded_settings.get("sha256"):
                self.running_settings = current["settings"]
        except Exception:  # noqa: BLE001 - unknown: the save answer compares with the revision it replaced
            pass

    def bind_primary(self, harness, fleet):
        from .live_primary_configuration import LivePrimary
        if self.running_settings is None and harness.runtime.worker is None:
            self.running_settings = harness_defaults()
        self.live_primary = LivePrimary(self, harness, fleet)
        # All configuration mutations and the last turn releasing its primary use one publication lock.
        self._mutation_lock = harness.runtime.primary_changes.lock

    def _restart_fields(self, before, settings):
        fields = set(restart_fields(before, settings, self.running_settings)) | set(not_applied())
        primary = self.live_primary
        if primary is not None:
            if primary.state.mode != "restart_required":
                fields -= {"primary_route_ref", "primary_local_setup"}
                if (self.running_settings or before)["cli"].get("reviewer") == settings["cli"].get("reviewer"):
                    fields.discard("cli")
        started = (self.running_settings or before)["provider_limits"]
        pending = primary.state.pending_provider if primary is not None else None
        if all(self.provider_limits.get(provider) == slots or (pending is not None and provider == pending and provider not in self.provider_limits)
               for provider, slots in settings["provider_limits"].items() if started.get(provider) != slots
               ) and started.keys() <= settings["provider_limits"].keys():
            fields.discard("provider_limits")
        return sorted(fields)

    def harness_restart_fields(self, settings):
        """The saved fields that still wait for a restart (harness_settings_live.RESTART_FIELDS), or None when the
        settings the app started with are not known."""
        if self.running_settings is None:
            return None
        # A saved field whose follower failed (harness_settings_live.not_applied) waits for the next start too.
        return self._restart_fields(self.running_settings, settings)

    def account_tool_startup_settings(self, settings):
        from .harness_settings_live import start_override
        key = "AR_NATIVE_CLI_PREWARM"
        at_launch = start_override("cli_prewarm", key, self.startup_environment)
        if "applied_keys" not in (self.loaded_settings or {}) and key in self.startup_environment:
            at_launch = True
        enabled = self.startup_environment.get(key) != "0" if at_launch else settings.get("cli_prewarm", True)
        return {"cli_tool_discovery_seconds": settings.get("cli_tool_discovery_seconds", 20),
                "cli_prewarm": enabled, "cli_prewarm_set_at_launch": at_launch}

    def preview_reply_limit(self, settings):
        from .harness_settings_live import start_override
        key = "AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS"
        if start_override("chat_max_output_tokens", key, self.startup_environment):
            return int(self.startup_environment[key]) if key in self.startup_environment else None
        return settings.get("chat_max_output_tokens")

    def chat_window(self, route, context_tokens, max_output_tokens=None, *, configured=...):
        from types import SimpleNamespace
        from .chat_history_budget import chat_window_status
        if configured is ...:
            configured = self.preview_reply_limit(self.harness_settings.snapshot()["settings"])
        executor = SimpleNamespace(route=route, context_tokens=context_tokens, model_output_tokens=max_output_tokens)
        return chat_window_status(executor, fabric=self.chat_fabric, configured=configured, master=True)

    def endpoint_chat_window(self, row, *, configured=...):
        route = ModelRoute(row["provider_id"], row["endpoint"], row["model"], row["privacy"])
        return self.chat_window(route, row["context_tokens"], row.get("max_output_tokens"), configured=configured)

    def require_chat_window(self, row, *, configured=...):
        message = self.endpoint_chat_window(row, configured=configured)["chat_window_message"]
        if message:
            raise ApplicationServiceError("models.endpoints.chat_window", message, status=400)

    def require_new_chat_model(self, before, settings):
        from .chat_history_budget import chat_window_status
        configured = self.preview_reply_limit(settings)
        cli = settings["cli"].get("worker")
        local = settings.get("primary_local_setup")
        if cli and cli != before["cli"].get("worker"):
            from .gateway_cli_routes import cli_budget_preview
            executor = cli_budget_preview(self.state_root, {**cli, "profile": "worker"})
        elif local and local != before.get("primary_local_setup"):
            from .inference_model_contracts import InferenceModelLaunchConfiguration
            from .local_primary import LocalPrimaryExecutor
            resolver = getattr(self.chat_fabric, "model_route_execution_resolver", None)
            executor = LocalPrimaryExecutor(getattr(resolver, "model_fleet", None),
                                            InferenceModelLaunchConfiguration.from_dict(local))
        else:
            if settings.get("primary_route_ref") != before.get("primary_route_ref"):
                primary = primary_endpoint(settings, self.store.snapshot()["routes"])
                if primary is not None:
                    self.require_chat_window(primary, configured=configured)
            return
        fit = chat_window_status(executor, fabric=self.chat_fabric, configured=configured, master=True)
        message = fit["chat_window_message"]
        if message:
            raise ApplicationServiceError("models.endpoints.chat_window", message, status=400)

        return fit["chat_window_caution"]

    def settings_preview(self, snapshot, *, endpoint_routes=None, credential_metadata=None):
        environment = dict(self.startup_environment)
        for key in (self.loaded_settings or {}).get("applied_keys", []):
            environment.pop(key, None)
        routes = self.store.snapshot()["routes"] if endpoint_routes is None else endpoint_routes
        primary_endpoint(snapshot["settings"], routes)
        changes = startup_environment(snapshot, environment, endpoint_routes=routes)
        environment.update(changes)
        limits = dict(self.provider_limits)
        if self.resource_config_path:
            configuration = GlobalResourceConfiguration.from_file(Path(self.resource_config_path))
            proposed = configuration.with_phase_provider_routes(
                **resource_inputs(environment), upgrade_generated_defaults=False)
            if proposed.provider_quota_limits != configuration.provider_quota_limits:
                raise ValueError("Keep providers with saved quota accounting; quota policy changes need a separate migration")
            limits = dict(proposed.budget.total.provider_slots_by_provider)
        else:
            inputs = resource_inputs(environment)
            validate_phase_limits(**inputs)
            limits.update(inputs["pool_provider_slots"])
        primary = primary_endpoint(snapshot["settings"], routes)
        if primary is not None:
            if credential_metadata is None:
                # Writes retain full construction and credential validation.
                EndpointModelPool([primary], self.credentials, provider_limits=limits)
            else:
                # Status uses already-read metadata, never another secret read
                # or adapter/bridge construction. This is advisory, not admission.
                if limits.get(primary['provider_id'], 0) < 1:
                    raise ValueError('Primary endpoint provider has no H2 admission limit')
                reference = primary.get('credential_ref')
                if reference is not None:
                    entry = next((row for row in credential_metadata
                                  if row['credential_ref'] == reference), None)
                    if (entry is None or entry.get('configured') is not True
                            or entry['provider'] != primary['provider_id']
                            or entry['base_url'] != normalize_base_url(primary['endpoint'])):
                        raise ValueError('Primary endpoint credential is unavailable or mismatched')
        return limits, json.loads(changes[STATUS_ENV])["overridden"]

    def require_independent_reviewer(self, snapshot, *, endpoint_routes=None):
        environment = dict(self.startup_environment)
        for key in (self.loaded_settings or {}).get("applied_keys", []):
            environment.pop(key, None)
        routes = self.store.snapshot()["routes"] if endpoint_routes is None else endpoint_routes
        changes = startup_environment(snapshot, environment, endpoint_routes=routes)
        environment.update(changes)
        worker_route = _candidate_role_route("AR_HARNESS_WORKER", environment)
        reviewer_route = _candidate_role_route("AR_HARNESS_REVIEWER", environment)
        if worker_route is None or reviewer_route is None:
            return
        try:
            reason = review_refusal(worker_route.review_identity, reviewer_route.review_identity)
        except ValueError:
            return
        if reason:
            raise ApplicationServiceError("models.endpoints.reviewer_not_independent", reason, status=400)

    def load_pool(self, *, allow_partial=False):
        """Called once by startup; saving settings never calls this method."""
        versions = {row['credential_ref']:row['version'] for row in self.credentials.list()}
        if self.override_path:
            pool = EndpointModelPool.from_file(self.override_path, self.credentials,
                                               provider_limits=self.provider_limits, transport_owner=self.transports)
            self._loaded_route_inputs = pool._configurations
        else:
            saved = self.store.snapshot()
            primary = self.startup_environment.get("AR_HARNESS_PRIMARY_ROUTE_REF")
            ceilings = ({primary: float(self.startup_environment.get("AR_HARNESS_MODEL_TIMEOUT_SECONDS", "120"))}
                        if primary else {})
            if allow_partial:
                pool = EndpointModelPool([], self.credentials, provider_limits=self.provider_limits, transport_owner=self.transports)
                self._loaded_route_inputs = []
                missing = []
                for row in saved["routes"]:
                    try:
                        pool.append_primary(row, self.credentials, self.provider_limits,
                                            ceilings.get(row["route_ref"], row["timeout_seconds"]))
                    except (ValueError, KeyError, OSError, ProviderCredentialError, ModelProviderError) as error:
                        missing.append(row["route_ref"])
                        note_failure("models.endpoints.route_unavailable", "A saved endpoint could not be loaded.",
                                     component="models.endpoints", code="route_unavailable", error=error)
                    else:
                        self._loaded_route_inputs.append(row)
                if missing:
                    self.load_error = "Review these saved connections: " + ", ".join(missing)
            else:
                pool = EndpointModelPool(saved["routes"], self.credentials, provider_limits=self.provider_limits,
                                         timeout_ceilings=ceilings, transport_owner=self.transports)
                self._loaded_route_inputs = saved["routes"]
            if self._loaded_route_inputs == saved["routes"]:
                self.loaded_revision = saved["revision"]
                self.loaded_routes_sha256 = saved["routes_sha256"]
        self.loaded_credential_versions = versions
        self.loaded_pool = pool
        self._publish_loaded_status()
        return pool

    def _publish_loaded_status(self):
        # Publish one coherent immutable-by-convention read snapshot. Status
        # must not wait behind adapter construction under the mutation lock.
        self._loaded_status = (self.loaded_revision, self.loaded_routes_sha256,
                               dict(self.loaded_credential_versions))

    def bind_live_routes(self, resolver):
        """Enable additive activation only on the exact serving pool owner."""
        with self._mutation_lock:
            if (self.loaded_pool is None or getattr(resolver, "endpoint_pool", None) is not self.loaded_pool
                    or not callable(getattr(resolver, "configured_model_routes", None))
                    or self._live_route_resolver is not None):
                raise ValueError("Live endpoint activation requires the exact serving resolver")
            self._live_route_resolver = resolver

    def _follow_provider_limits(self, context):
        """Hot-add brand-new provider slot budgets into the live H2 broker so new remote HTTPS routes need no restart."""
        if (self.override_path or self.resource_broker is None or not self.resource_config_path
                or not hasattr(self.resource_broker, "add_provider_slots")
                or context.cancelled() or context.deadline_expired()):
            return
        from .harness_settings_live import start_override
        if start_override("provider_limits", "AR_HARNESS_POOL_PROVIDER_SLOTS", self.startup_environment):
            return
        try:
            # An exact retry may return a receipt for a superseded revision.
            desired = self.harness_settings.snapshot()["settings"]["provider_limits"]
            additions = {
                provider: slots for provider, slots in desired.items()
                if provider not in self.provider_limits and type(slots) is int and slots >= 1
            }
            if not additions:
                return
            added = self.resource_broker.add_provider_slots(self.resource_config_path, additions)
        except Exception as error:
            note_failure("models.endpoints.live_provider_limits_failed",
                         "New provider slot limits were saved; live broker registration could not run and they wait for the next start.",
                         component="endpoint_configuration_service", error=error, code="live_provider_limits_failed")
            return
        if added:
            self.provider_limits = dict(self.resource_broker.budget.total.provider_slots_by_provider)
            self._activate_saved_additions(context)

    def _activate_saved_additions(self, context):
        # Caller holds the same mutation lock as credential changes and saves.
        # Legacy embeddings/overrides retain their original restart-only behavior.
        resolver, pool = self._live_route_resolver, self.loaded_pool
        if (self.override_path or resolver is None or pool is None
                or getattr(resolver, "endpoint_pool", None) is not pool
                or self._loaded_route_inputs is None
                or context.cancelled() or context.deadline_expired()):
            return False
        saved = self.store.snapshot()
        loaded = self._loaded_route_inputs
        # Only an append is live. Pending edits/removals/reorders must not be
        # mistaken for additions by comparing with the previous saved revision.
        if saved["routes"][:len(loaded)] != loaded:
            return False
        versions = {row['credential_ref']: row['version'] for row in self.credentials.list()}
        if any(versions.get(ref) != version for ref, version in self.loaded_credential_versions.items()):
            return False
        additions = saved["routes"][len(loaded):]
        if not additions:
            return saved["routes_sha256"] == self.loaded_routes_sha256 and versions == self.loaded_credential_versions
        primary = self.startup_environment.get("AR_HARNESS_PRIMARY_ROUTE_REF")
        if any(row["route_ref"] == primary or row["privacy"] != "remote_allowed"
               or "transport" in row or not row["endpoint"].startswith("https://")
               or self.provider_limits.get(row["provider_id"], 0) < 1 for row in additions):
            return False
        try:
            occupied = {row["route_ref"] for row in resolver.configured_model_routes()}
            if any(row["route_ref"] in occupied for row in additions):
                return False
            def check_active():
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError("models.endpoints.cancelled",
                        "Connection was saved; live activation was cancelled", status=409)
            # Uses running H2 limits, never settings_preview's future budget.
            pool.append_remote_routes(additions, self.credentials, provider_limits=self.provider_limits,
                before_publish=check_active)
        except Exception as error:
            # Save already committed. Keep old runtime usable and report pending
            # activation without exposing credential/error prose or retrying.
            self.live_activation_failure = type(error).__name__[:128]
            if getattr(error, "code", None) != "models.endpoints.cancelled":
                note_failure("models.endpoints.live_activation_failed",
                             "Saved routes could not be activated live; the save stands, the running routes are unchanged and the new ones wait for the next start.",
                             component="endpoint_configuration_service", error=error, code="live_activation_failed")
            return False
        self._loaded_route_inputs = saved["routes"]
        self.loaded_revision = saved["revision"]
        self.loaded_routes_sha256 = saved["routes_sha256"]
        self.loaded_credential_versions = versions
        self.live_activation_failure = None
        self.load_error = None
        self._publish_loaded_status()
        return True

    def _credential_restart_reason(self, credential_ref, target, metadata):
        restart = "Running connections use this key until Rocko restarts."
        if metadata is None:
            return restart
        users = [row for row in self._loaded_route_inputs if row.get("credential_ref") == credential_ref]
        ref = target["route_ref"] if target and target.get("credential_ref") == credential_ref else None
        if (len(users) > 1 or any("transport" in row for row in users) or
                ref and ("transport" in target or any(row["route_ref"] != ref for row in users)
                         or any(row["route_ref"] == ref and "transport" in row for row in self._loaded_route_inputs))):
            return "The API key for this shared connection changed. Restart Rocko to load the saved key."
        if not ref:
            return restart
        if metadata["base_url"] != target["endpoint"].rstrip("/"):
            return "The saved key has a different base URL. Match the connection address before restarting Rocko."
        return None

    def _follow_credential(self, credential_ref):
        """After a key save or removal (caller holds the mutation lock): when the running routes use it.
        Returns (apply_mode, reason)."""
        loaded = self._loaded_route_inputs
        if self.override_path or loaded is None or self.loaded_credential_versions is None:
            return "restart_required", None
        metadata = next((row for row in self.credentials.list() if row["credential_ref"] == credential_ref), None)
        in_use = any(row.get("credential_ref") == credential_ref for row in loaded)
        primary = self.live_primary
        target = None
        if primary is not None:
            ref = self.harness_settings.snapshot()["settings"].get("primary_route_ref")
            target = next((row for row in self.store.snapshot()["routes"] if row["route_ref"] == ref), None)
        if not in_use:
            # No running route holds this key; a route added later reads the saved one.
            if metadata is None:
                self.loaded_credential_versions.pop(credential_ref, None)
            else:
                self.loaded_credential_versions[credential_ref] = metadata["version"]
            self._publish_loaded_status()
            if target is None or target.get("credential_ref") != credential_ref:
                return "live", None
        reason = self._credential_restart_reason(credential_ref, target, metadata)
        if reason:
            return "restart_required", reason
        primary.follow()
        state = primary.state
        if state.mode == "live" and not (state.route_ref == target["route_ref"]
                                        and self.loaded_credential_versions.get(credential_ref) == metadata["version"]):
            return "restart_required", "Running connections use this key until Rocko restarts."
        return state.mode, state.reason

    def setup_authority_snapshot(self):
        """Host-only bounded metadata for additive task approval; never secrets."""
        with self._mutation_lock:
            harness = self.harness_settings.snapshot()
            # Startup environment holds the effective loaded primary, including
            # explicit overrides. A pending saved primary stays protected too.
            protected = sorted({ref for ref in (
                harness["settings"].get("primary_route_ref"),
                self.live_primary.state.route_ref if self.live_primary else self.startup_environment.get("AR_HARNESS_PRIMARY_ROUTE_REF"),
            ) if isinstance(ref, str) and ref})
            return {"credentials": [dict(row) for row in self.credentials.list()],
                    "routes": self.store.snapshot(), "harness": harness,
                    "primary_route_refs": protected}

    def primary_chat_ready(self):
        return self.status()["primary_chat_ready"]

    def status(self):
        if self.live_primary is not None:
            with self._mutation_lock:
                return self._status()
        return self._status()

    def _status(self):
        loaded_revision, loaded_sha256, loaded_versions = self._loaded_status
        saved = self.store.snapshot()
        harness = self.harness_settings.snapshot()
        credentials = [dict(row) for row in self.credentials.list()]
        settings_error = None
        try:
            future_limits, overrides = self.settings_preview(
                harness, endpoint_routes=saved['routes'], credential_metadata=credentials)
        except (TypeError, ValueError):
            future_limits, overrides = dict(self.provider_limits), []
            settings_error = "Saved harness settings conflict with the startup resource configuration. Review limits before restarting."
        credentials_changed = {row['credential_ref']:row['version'] for row in credentials} != loaded_versions
        waiting = self.harness_restart_fields(harness["settings"])
        held = not_applied()  # {field: why it has not applied yet}
        from .chat_history_budget import catalog_chat_route, chat_window_status
        configured = self.preview_reply_limit(harness["settings"])
        draft = chat_window_status(catalog_chat_route(), fabric=self.chat_fabric, configured=configured, master=True)
        result = {"schema_version": 1, "available": True, "saved": saved,
                "draft_minimum_chat_tokens": draft["minimum_chat_tokens"],
                "chat_windows": {row["route_ref"]: self.endpoint_chat_window(row, configured=configured) for row in saved["routes"]},
                "source": "startup_override" if self.override_path else "saved",
                "loaded_revision": loaded_revision,
                "restart_required": bool(self.override_path) or saved["routes_sha256"] != loaded_sha256 or credentials_changed,
                "apply_mode": "additive_live" if self._live_route_resolver is not None and not self.override_path else "restart_required",
                "live_activation_failure": self.live_activation_failure, "load_error": self.load_error,
                "provider_limits": future_limits, "running_provider_limits": dict(self.provider_limits),
                "full_auto_stops": _full_auto_stops_running(),  # Source218: for the Settings banner.
                "cli_model_catalogs": label_catalog(self.cli_model_catalogs.snapshot()),
                "harness": {"saved": harness, "loaded": self.loaded_settings,
                            "account_tool_startup": self.account_tool_startup_settings(harness["settings"]),
                            # sw22b: names only; a field that is not saved is at its default.
                            "unsaved_fields": sorted(allowed_fields() - set(harness["settings"])),
                            "unsaved_fields_note": "Fields a save may add, each at its default until saved: add it "
                                                   "to the whole of harness.saved.settings and save; a refused value "
                                                   "names the allowed values.",
                            "overridden": overrides, "error": settings_error,
                            "primary": {
                                "configured_route_ref": harness["settings"].get("primary_route_ref"),
                                "loaded_route_ref": self.startup_environment.get("AR_HARNESS_PRIMARY_ROUTE_REF"),
                                "configured_cli_transport": harness["settings"]["cli"].get("worker", {}).get("transport"),
                                "loaded_transport": self.startup_environment.get("AR_HARNESS_WORKER_TRANSPORT"),
                                **({"configured_local_route_ref": "local." + harness["settings"]["primary_local_setup"]["instance_id"]}
                                   if harness["settings"].get("primary_local_setup") is not None else {}),
                            },
                            # Live fields apply when saved: only a saved change to a field in restart_fields waits.
                            "restart_required": (harness["sha256"] != (self.loaded_settings or {}).get("sha256")
                                                 and harness["revision"] > 0 and (waiting is None or bool(waiting))),
                            **({} if waiting is None else {"restart_fields": waiting}),
                            **({"not_applied": held} if held else {})},
                "credentials": credentials,
                "running_routes": [] if self.loaded_pool is None else self.loaded_pool.route_statuses(),
                "hosted_providers": hosted_providers(),
                "limits": endpoint_route_limits()}
        primary = result["harness"]["primary"]
        if self.live_primary is not None:
            live = self.live_primary.state
            if live.pending_endpoint and not self.override_path:
                # This one saved route is queued for idle. Other pool edits still need their own restart.
                ref = live.pending_endpoint
                other_saved = [row for row in saved["routes"] if row["route_ref"] != ref]
                other_loaded = [row for row in self._loaded_route_inputs if row["route_ref"] != ref]
                target = next((row for row in saved["routes"] if row["route_ref"] == ref), None)
                key = target.get("credential_ref") if target else None
                metadata = next((row for row in credentials if row["credential_ref"] == key), None)
                current = {row['credential_ref']: row['version'] for row in credentials}
                if (loaded_versions is not None and ref == harness["settings"].get("primary_route_ref")
                        and not self._credential_restart_reason(key, target, metadata)):
                    current.pop(key, None)
                    loaded_versions = {name: version for name, version in loaded_versions.items() if name != key}
                credentials_changed = current != loaded_versions
                result["restart_required"] = credentials_changed or other_saved != other_loaded
                result["apply_mode"] = live.mode
            primary.update(loaded_route_ref=live.route_ref, loaded_transport=live.transport,
                           apply_mode=live.mode, apply_reason=live.reason,
                           applied_revision=live.applied_revision)
            from .local_primary import LocalPrimaryExecutor
            worker = live.worker
            primary["loaded_model"] = worker.route.model if worker is not None else None
            primary["loaded_reasoning_effort"] = getattr(worker, "effort_sent", getattr(worker, "reasoning_effort", None))
            primary["needs_local_load"] = isinstance(worker, LocalPrimaryExecutor) and not worker.primary_status()["published"]
            from .live_primary_configuration import installation_message
            install = installation_message(worker)
            if install:
                primary["installation_message"] = install
            result["primary_chat_ready"] = worker is not None and not install and not primary["needs_local_load"]
            return result
        configured = any(primary.get(key) for key in (
            "configured_cli_transport", "configured_route_ref", "configured_local_route_ref",
        ))
        if configured and self.primary_disabled_reason:
            primary.update(apply_mode="restart_required", apply_reason=self.primary_disabled_reason)
            result["primary_chat_ready"] = False
            return result
        loaded = primary["loaded_transport"] or primary["loaded_route_ref"]
        result["primary_chat_ready"] = bool(
            result["available"] and configured and loaded and not result["restart_required"]
            and not result["harness"]["restart_required"] and not result["load_error"]
            and not result["harness"]["error"]
        )
        return result

    def save(self, routes, *, expected_revision, command_id, actor_id, context, action="replace"):
        def check_active():
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError("models.endpoints.cancelled",
                                              "Endpoint settings save was cancelled before commit", status=409)

        check_active()
        def validate_before_commit(saved_routes):
            check_active()
            previous = {row["route_ref"]: row.get("transport") for row in self.store.snapshot()["routes"]}
            proposed = {row["route_ref"]: row.get("transport") for row in saved_routes}
            for ref in previous.keys() | proposed.keys():
                if previous.get(ref) != proposed.get(ref):
                    try:
                        require_local_ui(context)
                    except ApplicationServiceError:
                        raise ApplicationServiceError("models.endpoints.local_ui_required",
                            "Choose or change the Windows endpoint bridge in the local Connect screen.", status=403) from None
            # Construction makes no network request. Validate only a new save;
            # replay of an exact saved receipt does not depend on today's key.
            # Other saved routes may need repair after a key/budget change.
            # A single-route edit/removal must not force a bulk rewrite first.
            validation_routes = (saved_routes if action == "replace" else
                                 [routes] if action == "update" else [])
            harness = self.harness_settings.snapshot()
            primary = primary_endpoint(harness["settings"], saved_routes)
            if primary and primary not in self.store.snapshot()["routes"]:
                self.require_chat_window(primary)
            limits, overrides = self.settings_preview(harness, endpoint_routes=saved_routes)
            if 'provider_limits' in overrides and any(limits.get(row['provider_id'], 0) < 1 for row in validation_routes):
                raise ValueError('The launch setting AR_HARNESS_POOL_PROVIDER_SLOTS overrides the saved provider budget and excludes this provider. Remove or update that launch override; restarting alone will not enable this connection.')
            EndpointModelPool(validation_routes, self.credentials, provider_limits=limits)
            check_active()

        mutation = {"replace": self.store.replace, "update": self.store.update,
                    "remove": self.store.remove}[action]
        return mutation(routes, expected_revision=expected_revision,
                        command_id=command_id, actor_id=actor_id,
                        before_commit=validate_before_commit)


def handle_endpoint_configuration(manager, context, payload):
    # A primary selection and its dependencies live in separate revisioned stores.
    # Serialize this boundary's mutations so a save cannot race dependency removal.
    if manager is None or payload.get("action") in {"endpoints.status", "endpoints.models", "endpoints.check",
                                                    "endpoints.guardian_options", "endpoints.guardian_option"}:
        return _handle_endpoint_configuration(manager, context, payload)
    with manager._mutation_lock:
        return _handle_endpoint_configuration(manager, context, payload)


def _from_chat_operation(manager, context):
    operation = getattr(context, "operation_id", None)
    return (manager.chat_fabric is not None and operation and operation.startswith("chat-tools-")
            and context.principal.principal_id.startswith("capsule/"))


def _handle_endpoint_configuration(manager, context, payload):
    action = payload.get("action")
    fields = {"endpoints.status": {"action"},
              "endpoints.chat_keys": {"action", "prompt"},
              "endpoints.check": {"action", "provider_id", "endpoint", "credential_ref", "privacy", "model_ids"},
              "endpoints.models": {"action", "provider_id", "endpoint", "credential_ref", "privacy"},
              "endpoints.save": {"action", "routes", "expected_revision", "command_id"},
              "endpoints.update": {"action", "route", "expected_revision", "command_id"},
              "endpoints.remove": {"action", "route_ref", "expected_revision", "command_id"},
              "endpoints.credential_save": {"action", "provider", "nickname", "base_url", "secret", "expected_version"},
              "endpoints.credential_remove": {"action", "credential_ref", "expected_version"},
              "endpoints.harness_save": {"action", "settings", "expected_revision", "command_id"},
              "endpoints.guardian_options": {"action"},
              "endpoints.guardian_option": {"action", "option", "value"}}
    try:
        allowed = fields.get(action)
        if action == "endpoints.models" and "transport" in payload:
            allowed = allowed | {"transport"}
        if action == "endpoints.harness_save":
            allowed = allowed | (set(payload) & {"permission_blend", "expected_plan_hash"})
        if allowed is None or set(payload) != allowed:
            raise ValueError("Unsupported endpoint settings action or fields")
        # GC (baby step 7): the Windows guardian's two options. Only the person asks for a change, in the local
        # Connections screen; the guardian confirms it with them, and AR shows only what the guardian confirmed.
        if action == "endpoints.guardian_options":
            return guardian_options.status()
        if action == "endpoints.guardian_option":
            try:
                require_local_ui(context)
            except ApplicationServiceError:
                raise ApplicationServiceError("models.endpoints.local_ui_required",
                    "Only the person changes the Windows start options, in the local Connections screen; a model's "
                    "request can't.", status=403) from None
            return guardian_options.request(payload["option"], payload["value"])
        if manager is None:
            if action == "endpoints.status":
                return {"schema_version": 1, "available": False,
                        "reason": "Saved endpoint settings are unavailable in this session"}
            raise ApplicationServiceError("models.endpoints.unavailable",
                                          "Saved endpoint settings are unavailable", status=503)
        if action == "endpoints.status":
            return manager.status()
        if action == "endpoints.chat_keys":
            from .endpoint_key_intake import import_chat_keys
            return import_chat_keys(manager, context, payload["prompt"])
        if action == "endpoints.check":
            from .endpoint_connection_check import check_connection
            return check_connection(manager, context, **{key:value for key,value in payload.items() if key != "action"})
        if action == "endpoints.models":
            arguments = {key: value for key, value in payload.items() if key not in {"action", "transport"}}
            if "transport" in payload:
                try:
                    require_local_ui(context)
                except ApplicationServiceError:
                    raise ApplicationServiceError("models.endpoints.local_ui_required",
                        "Use the local Connect screen for Windows bridge discovery.", status=403) from None
                route = ModelRoute(payload["provider_id"], payload["endpoint"], "model-discovery", payload["privacy"])
                with manager.transports.one_request(route, payload["transport"]) as transport:
                    return discover_endpoint_models(manager.credentials, context, local_transport=transport, **arguments)
            return discover_endpoint_models(manager.credentials, context, **arguments)
        if action == "endpoints.harness_save":
            from .permission_blend_plan import apply_permission_blend, settings_plan_hash
            raw_settings = payload["settings"]
            if "permission_blend" in payload:
                blend_name = payload["permission_blend"]
                base = manager.harness_settings.snapshot()["settings"]
                blended = apply_permission_blend(base, blend_name)
                if isinstance(raw_settings, dict):
                    blended.update(raw_settings)
                raw_settings = blended
            settings = normalize_settings(raw_settings)
            expected_plan_hash = payload.get("expected_plan_hash")
            caution = None
            def validate_settings():
                nonlocal caution
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError("models.endpoints.cancelled", "Harness settings cancelled before commit", status=409)
                from . import orchestrator_levels as levels
                recheck_raise = None
                approved_card_save = False
                if (
                    getattr(context, "local_ui_approved", False) is True
                    and getattr(context, "task_grant", None) is None
                    and ("expected_plan_hash" in payload or "permission_blend" in payload)
                ):
                    if not isinstance(expected_plan_hash, str) or not expected_plan_hash:
                        raise ApplicationServiceError(
                            "models.endpoints.preview_required",
                            "Review and approve the exact permission blend card with expected_plan_hash first.",
                            status=409,
                        )
                    current = manager.harness_settings.snapshot()
                    if current["revision"] == payload["expected_revision"]:
                        computed = settings_plan_hash(
                            expected_revision=payload["expected_revision"],
                            before=current["settings"],
                            after=settings,
                        )
                        if expected_plan_hash != computed:
                            raise ApplicationServiceError(
                                "models.endpoints.preview_required",
                                "Permission plan hash mismatch; reload settings and approve the updated card.",
                                status=409,
                            )
                        approved_card_save = True
                elif "expected_plan_hash" in payload and not getattr(context, "local_ui_approved", False):
                    raise ApplicationServiceError(
                        "models.endpoints.preview_required",
                        "An approved local UI card is required to apply a permission blend plan.",
                        status=409,
                    )
                # Direct in-process callers may supply only a principal_id.
                if approved_card_save:
                    pass
                elif getattr(context.principal, "transport", "internal") != "internal":
                    current = manager.harness_settings.snapshot()
                    before = current["settings"]
                    if current["revision"] == payload["expected_revision"] and (levels.turns_confirm_off(before, settings)
                            or (before.get(levels.CONFIRM_FIELD) is True and levels.loosens_stops(before, settings))):
                        try:
                            require_local_ui(context)
                        except ApplicationServiceError:
                            raise ApplicationServiceError("models.endpoints.local_ui_required",
                                "Change these permission settings on the local Models page.", status=403) from None
                elif (getattr(context, "mediated_workload_id", None) is not None
                        or context.principal.principal_id.startswith("capsule/")):
                    current = manager.harness_settings.snapshot()
                    if current["revision"] == payload["expected_revision"]:
                        before = current["settings"]
                        if levels.turns_confirm_off(before, settings):
                            raise ApplicationServiceError("models.endpoints.person_approval_required",
                                levels.CONFIRM_OFF_WORDS, status=403)
                        scoped = levels.level_only(before, settings)
                        if context.permission_save_approver == levels.LEVEL_RULE:
                            if not scoped or levels.needs_confirm(before, settings):
                                raise ApplicationServiceError("models.endpoints.person_approval_required",
                                    "This settings change needs your approval on its own card.", status=403)
                            recheck_raise = levels.raises(before, settings)
                        elif context.task_grant is not None:
                            changed = person_only_changes(before, settings)
                            if changed:
                                raise ApplicationServiceError("models.endpoints.person_approval_required",
                                    PERSON_ONLY_SETTINGS[changed[0]], status=403)
                            if levels.needs_confirm(before, settings):
                                raise ApplicationServiceError("models.endpoints.person_approval_required",
                                    levels.NEEDS_CONFIRM_WORDS, status=403)
                        elif "permission_blend" in payload and person_only_changes(before, settings):
                            changed = person_only_changes(before, settings)
                            raise ApplicationServiceError("models.endpoints.person_approval_required",
                                PERSON_ONLY_SETTINGS[changed[0]], status=403)
                        if scoped and context.permission_save_approver is None:
                            raise ApplicationServiceError("models.endpoints.live_message_required",
                                "Changing permission settings needs a live message from the person.", status=403)
                # Validate before committing. Live publication follows a successful save.
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError("models.endpoints.cancelled", "Harness settings cancelled before commit", status=409)
                current = manager.harness_settings.snapshot()
                if current["revision"] == payload["expected_revision"]:
                    caution = manager.require_new_chat_model(current["settings"], settings)
                    candidate = {"revision": payload["expected_revision"] + 1, "settings": settings, "sha256": ""}
                    manager.settings_preview(candidate)
                    manager.require_independent_reviewer(candidate)
                if recheck_raise is not None:
                    from .mediated_tool_contracts import MediatedToolPermissionDenied
                    try:
                        live = context.permission_message_live is not None and context.permission_message_live(recheck_raise)
                    except MediatedToolPermissionDenied as exc:
                        raise ApplicationServiceError("models.endpoints.live_message_required", str(exc), status=403) from exc
                    if not live:
                        raise ApplicationServiceError("models.endpoints.live_message_required",
                            "The originating message can no longer authorize this settings change.", status=403)
                if (manager.resource_broker is not None and manager.live_primary is not None
                        and manager.resource_config_path and current["revision"] == payload["expected_revision"]
                        and any(current["settings"].get(field) != settings.get(field)
                                for field in ("cli", "primary_route_ref", "primary_local_setup"))):
                    from .primary_budget_transaction import stage_selection
                    from .live_primary_configuration import selected_provider, selection
                    provider = selected_provider(selection(settings, manager.store.snapshot()["routes"]))
                    if provider and provider not in manager.resource_broker.budget.interactive_reserve.provider_slots_by_provider:
                        stage_selection(manager.resource_config_path, manager.resource_broker, current["revision"] + 1, provider)
            if context.cancelled() or context.deadline_expired():
                raise ApplicationServiceError("models.endpoints.cancelled", "Harness settings cancelled before commit", status=409)
            receipt = manager.harness_settings.save(settings, expected_revision=payload["expected_revision"],
                command_id=payload["command_id"], actor_id=context.principal.principal_id, before_commit=validate_settings)
            if manager.live_primary is not None:
                manager.live_primary.follow()
            manager._follow_provider_limits(context)
            # The fields this save changed that still wait for a restart; every other field applies now
            # (harness_settings_live). Compared with the revision it replaced, so an exact replay answers the same.
            try:
                replaced = (harness_defaults() if receipt["revision"] == 1 else normalize_settings(
                    manager.harness_settings.store.load(HARNESS_DOCUMENT_ID, revision=receipt["revision"] - 1).document, reading_saved=True))
            except Exception:  # noqa: BLE001 - not known: the answer says only that a restart may be needed, as before
                return {"schema_version": 1, "saved": receipt, "apply_mode": "restart_required"}
            # A field whose follower failed after this save (a log rule file, say) has not applied either: it is
            # named, with the reason, and applies at the next start.
            held = not_applied()
            waiting = manager._restart_fields(replaced, receipt["settings"])
            live = manager.live_primary.state if manager.live_primary else None
            primary_mode = live.mode if live else None
            from .harness_settings_live import RESTART_FIELDS
            reasons = {field: RESTART_FIELDS[field] for field in waiting if field in RESTART_FIELDS}
            if live and "cli" in reasons and live.mode != "restart_required":
                reasons["cli"] = "Rocko sets up the independent reviewer when it starts"
            primary_reason = live.reason if live else manager.primary_disabled_reason
            if primary_reason:
                reasons.update({field: primary_reason for field in waiting if field in ("cli", "primary_local_setup", "primary_route_ref")})
            from .live_primary_configuration import installation_message
            install = installation_message(live.worker) if live and live.mode == "live" else None
            if _from_chat_operation(manager, context):
                def primary_choice(value):
                    return value["cli"].get("worker"), value.get("primary_local_setup"), value.get("primary_route_ref")
                if primary_choice(replaced) != primary_choice(receipt["settings"]):
                    cli, local, ref = primary_choice(receipt["settings"])
                    model = (cli or {}).get("model") or (local or {}).get("served_model_id")
                    if ref:
                        model = next((row["model"] for row in manager.store.snapshot()["routes"] if row["route_ref"] == ref), ref)
                    manager.chat_fabric.record_primary_change(context, receipt["revision"], model,
                                                              reason=install or primary_reason)
            held = {**reasons, **held}
            return {"schema_version": 1, "saved": receipt, "apply_mode": "restart_required" if waiting else primary_mode or "live",
                    **({"primary_apply_mode": primary_mode or "restart_required", "primary_apply_reason": primary_reason}
                       if live or primary_reason else {}),
                    **({"installation_message": install} if install else {}),
                    "restart_fields": waiting, **({"chat_window_caution": caution} if caution else {}),
                    **({"not_applied": held} if held else {})}
        if action in {"endpoints.credential_save", "endpoints.credential_remove"}:
            try:
                require_local_ui(context)
            except ApplicationServiceError:
                raise ApplicationServiceError("models.endpoints.local_ui_required", "Manage API keys in the local Connections screen.", status=403) from None
            def check_active():
                if context.cancelled() or context.deadline_expired():
                    raise ApplicationServiceError("models.endpoints.cancelled", "Key change cancelled before commit", status=409)
            check_active()
            expected = payload["expected_version"]
            if action == "endpoints.credential_save":
                validate_bearer_key(payload["secret"])
                if payload["secret"] != payload["secret"].strip(" "):
                    # Track 6: a new key with a stray space at either end saves, then the provider refuses it (401).
                    # Only new saves are refused; a key saved earlier still loads (validate_bearer_key is unchanged).
                    raise ValueError("API key starts or ends with a space; remove it and save again")
                metadata = manager.credentials.save(payload["provider"], payload["nickname"], payload["secret"],
                    base_url=payload["base_url"], expected_version=expected, before_commit=check_active)
                mode, reason = manager._follow_credential(metadata["credential_ref"])
                return {"schema_version": 1, "credential": dict(metadata), "secret_included": False, "apply_mode": mode,
                        **({"apply_reason": reason} if reason else {})}
            if expected is None:
                raise ValueError("Select a saved key before removing it")
            def check_removable():
                check_active()
                saved_routes = manager.store.snapshot()["routes"]
                primary = primary_endpoint(manager.harness_settings.snapshot()["settings"], saved_routes)
                running_ref = (manager.live_primary.state.route_ref if manager.live_primary else
                               manager.startup_environment.get("AR_HARNESS_PRIMARY_ROUTE_REF"))
                loaded_routes = manager._loaded_route_inputs
                running = next((row for row in (saved_routes if loaded_routes is None else loaded_routes)
                                if row["route_ref"] == running_ref), None)
                launch_key = "AR_HARNESS_WORKER_CREDENTIAL_REF"
                running_credential = running.get("credential_ref") if running else None
                if not running_ref and launch_key not in (manager.loaded_settings or {}).get("applied_keys", []):
                    running_credential = manager.startup_environment.get(launch_key, "").strip()
                if (running_credential == payload["credential_ref"]
                        or primary and primary.get("credential_ref") == payload["credential_ref"]):
                    raise ValueError("Clear the primary endpoint selection before removing its API key")
            manager.credentials.delete(payload["credential_ref"], expected_version=expected, before_commit=check_removable)
            mode, reason = manager._follow_credential(payload["credential_ref"])
            return {"schema_version": 1, "removed": True, "secret_included": False, "apply_mode": mode,
                    **({"apply_reason": reason} if reason else {})}
        kind, field = {"endpoints.save": ("replace", "routes"),
                       "endpoints.update": ("update", "route"),
                       "endpoints.remove": ("remove", "route_ref")}[action]
        selected_ref = None
        if _from_chat_operation(manager, context):
            selected_ref = manager.harness_settings.snapshot()["settings"].get("primary_route_ref")
        if selected_ref:
            before = next((row for row in manager.store.snapshot()["routes"] if row["route_ref"] == selected_ref), None)
        receipt = manager.save(payload[field], expected_revision=payload["expected_revision"],
                               command_id=payload["command_id"], actor_id=context.principal.principal_id,
                               context=context, action=kind)
        live = manager._activate_saved_additions(context)
        if manager.live_primary is not None:
            manager.live_primary.follow()
        mode = "additive_live" if live else "restart_required"
        if manager.live_primary and manager.live_primary.state.route_ref:
            if manager.live_primary.state.mode == "when_idle":
                mode = "when_idle"
            elif manager.live_primary.state.mode == "live" and manager.loaded_routes_sha256 == receipt["routes_sha256"]:
                mode = "additive_live"
        reason = manager.live_primary.state.reason if manager.live_primary else None
        if selected_ref and before:
            selected = next((row for row in receipt["routes"] if row["route_ref"] == selected_ref), None)
            if selected and any(before.get(key) != selected.get(key) for key in ("model", "reasoning_effort")):
                manager.chat_fabric.record_primary_change(context, receipt["revision"], selected["model"], source="endpoints", reason=reason)
        return {"schema_version": 1, "saved": receipt,
                "apply_mode": mode, **({"primary_apply_reason": reason} if reason else {}),
                "source": "startup_override" if manager.override_path else "saved"}
    except ApplicationServiceError:
        raise
    except ModelProviderError as exc:
        raise ApplicationServiceError("models.endpoints." + exc.code,
            "The Windows endpoint bridge could not complete this request; inspect its setup or active work.", status=503) from None
    except EndpointModelDiscoveryError as exc:
        raise ApplicationServiceError("models.endpoints." + exc.code, str(exc), status=exc.status) from None
    except ProviderCredentialConflict as exc:
        raise ApplicationServiceError("models.endpoints.conflict", str(exc), status=409) from None
    except JobDocumentConflict:
        raise ApplicationServiceError("models.endpoints.conflict", "Harness settings changed; refresh and review before saving", status=409) from None
    except EndpointConfigurationConflict as exc:
        raise ApplicationServiceError("models.endpoints.conflict", str(exc), status=409) from None
    except (TypeError, ValueError) as exc:
        raise ApplicationServiceError("models.endpoints.invalid_request", str(exc), status=400) from None
    except EndpointConfigurationIntegrityError as exc:
        raise ApplicationServiceError("models.endpoints.integrity_error",
                                      "Saved endpoint settings failed integrity validation", status=503) from exc
    except Exception as exc:
        raise ApplicationServiceError("models.endpoints.failed",
                                      "Endpoint settings could not be read or saved; inspect status before retrying",
                                      status=503) from exc


def _full_auto_stops_running():
    """Source218: the stops the running app lets Full auto run without asking (read once at its start)."""
    from .task_execution_authorization import full_auto_stops_running
    return full_auto_stops_running()
