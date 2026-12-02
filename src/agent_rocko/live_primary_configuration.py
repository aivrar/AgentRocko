"""Apply saved primary selections to the serving runtime. The launcher environment stays immutable."""
from dataclasses import dataclass, replace

from .harness_bootstrap import _adapter
from .harness_settings import primary_endpoint, resource_inputs, startup_environment
from .inference_model_contracts import InferenceModelLaunchConfiguration
from .local_primary import LocalPrimaryExecutor
from .model_provider import review_refusal


def selection(settings, routes):
    return (settings["cli"].get("worker"), settings.get("primary_local_setup"), primary_endpoint(settings, routes))


def selected_provider(choice):
    cli, local, endpoint = choice
    if cli:
        return resource_inputs({"AR_HARNESS_WORKER_TRANSPORT": cli["transport"]})["phase_provider_ids"]["worker"]
    if local:
        return "agent-rocko-local"
    return endpoint["provider_id"] if endpoint else None


@dataclass(frozen=True)
class PrimaryState:
    worker: object
    transport: str | None
    route_ref: str | None
    mode: str = "live"
    reason: str | None = None
    pending_provider: str | None = None
    pending_endpoint: str | None = None


def legacy_effort_unchanged(root, start, executor):
    """A legacy receipt has no effort. Inspect the saved worker revisions back to its actual start."""
    from .harness_settings import DOCUMENT_ID, HarnessSettingsStore
    from .native_cli_provider import sent_reasoning
    if not getattr(executor, "harness_profile", None):
        if getattr(executor, "adapter", None) is None:
            return getattr(executor, "effort_sent", getattr(executor, "reasoning_effort", None)) is None
        # A gateway and a hosted endpoint keep their configuration in different stores.
        # An absent gateway file means it still uses its shipped defaults.
        gateway = getattr(executor, "owner", None)
        try:
            if gateway is not None:
                return not gateway.path.exists() or gateway.path.stat().st_mtime_ns <= start.occurred_at_ns
            if root is not None:
                from .settings_store_home import settings_store_path
                path = settings_store_path(root, "endpoints.sqlite3", saved_table="endpoint_commands")
                return path.stat().st_mtime_ns <= start.occurred_at_ns
        except (OSError, RuntimeError, ValueError):
            pass
        return False
    if root is None:
        return False
    try:
        store = HarnessSettingsStore(root).store
        row = store.load(DOCUMENT_ID)
        selected = row.document.get("cli", {}).get("worker", {})
        while True:
            worker = row.document.get("cli", {}).get("worker", {})
            if (not worker or any(worker.get(k) != selected.get(k) for k in ("transport", "model"))
                    or sent_reasoning(worker.get("reasoning_effort")) != executor.effort_sent):
                return False
            if row.updated_at_ns <= start.occurred_at_ns:
                return True
            if row.revision == 1:
                return False
            row = store.load(DOCUMENT_ID, revision=row.revision - 1)
    except (KeyError, ValueError, RuntimeError, OSError):
        return False


def installation_message(worker):
    check = getattr(worker, "software_installed", None)
    if check is not None and not check():
        account = {"claude-sdk": "Claude", "codex": "Codex", "grok": "Grok", "antigravity": "Antigravity"}[worker.provider_name]
        return f"Saved. Install {account} software to use it."
    return None


class LivePrimary:
    def __init__(self, manager, harness, fleet):
        self.manager, self.harness, self.fleet = manager, harness, fleet
        self.runtime = harness.runtime
        self.loaded = (selection(manager.running_settings or {"cli": {}}, manager.store.snapshot()["routes"])
                       if self.runtime.worker is not None else (None, None, None))
        env = manager.startup_environment if self.runtime.worker is not None else {}
        self.state = PrimaryState(self.runtime.worker, env.get("AR_HARNESS_WORKER_TRANSPORT"), env.get("AR_HARNESS_PRIMARY_ROUTE_REF"))

    def follow(self):
        m = self.manager
        snapshot = m.harness_settings.snapshot()  # An exact replay must never restore a superseded choice.
        saved = m.store.snapshot()
        choice = selection(snapshot["settings"], saved["routes"])
        gate = self.runtime.primary_changes
        if choice == self.loaded:
            gate.schedule(None)
            self.state = replace(self.state, mode="live", reason=None, pending_provider=None, pending_endpoint=None)
            return
        cli, local, endpoint = choice
        provider = selected_provider(choice)
        self.state = replace(self.state, mode="when_idle", reason=None, pending_provider=provider,
                             pending_endpoint=endpoint["route_ref"] if endpoint else None)

        def apply():
            try:
                if self.runtime.worker is not None and self.runtime.store.has_paused_chat_on(self.runtime.worker.route):
                    return False
                self.state = self._install(choice, snapshot, saved)
                self.loaded = choice
                if m.resource_broker is not None and m.resource_config_path:
                    from .primary_budget_transaction import clear_selection
                    clear_selection(m.resource_config_path)
            except Exception as error:
                reason = str(error) if isinstance(error, PrimaryUnavailable) else (
                    "The primary model could not be configured. Review the saved connection and its provider budget.")
                self.state = replace(self.state, mode="restart_required", reason=reason, pending_provider=None, pending_endpoint=None)
                from .log_failure_note import note_failure
                note_failure("models.primary.apply_failed", reason, component="models.endpoints",
                             error=error, code="primary_apply_failed")
            return True
        if self.runtime.worker is None:
            # Explicit inference can already be running on a fresh installation. It owns no default worker.
            gate.schedule(None)
            apply()
        else:
            gate.schedule(apply)

    def _install(self, choice, snapshot, saved):
        m = self.manager
        launch = dict(m.startup_environment)
        for key in (m.loaded_settings or {}).get("applied_keys", []):
            launch.pop(key, None)
        if (any(key.startswith("AR_HARNESS_WORKER_") for key in launch)
                or any(key in launch for key in ("AR_HARNESS_PRIMARY_LOCAL_SETUP", "AR_HARNESS_PRIMARY_ROUTE_REF"))):
            raise PrimaryUnavailable("The launch settings fix the primary model. Change the launch override and restart Rocko.")
        exported = startup_environment(snapshot, launch, endpoint_routes=saved["routes"])
        env = {**launch, **exported}
        timeout = float(m.startup_environment.get("AR_HARNESS_MODEL_TIMEOUT_SECONDS", "120"))
        cli, local, endpoint = choice
        worker = None
        if cli:
            worker = _adapter("AR_HARNESS_WORKER", state_root=m.state_root, timeout_seconds=timeout,
                              operation_log=self.runtime.debug_log, environ=env)
        elif local:
            worker = LocalPrimaryExecutor(self.fleet, InferenceModelLaunchConfiguration.from_dict(local))
        if worker is not None or endpoint:
            from .model_provider import ModelRoute
            route = worker.route if worker is not None else ModelRoute(
                endpoint["provider_id"], endpoint["endpoint"], endpoint["model"], endpoint["privacy"])
            if self.runtime.reviewer and (reason := review_refusal(
                    route.review_identity, self.runtime.reviewer.route.review_identity)):
                raise PrimaryUnavailable("Choose a primary model independent of the running reviewer. " + reason)
            governor = self.runtime.resource_governor
            if governor is not None and governor.lease_duration_ns < (timeout + 5) * 1_000_000_000:
                raise PrimaryUnavailable("Increase the resource lease to cover the model timeout, then restart Rocko.")
            needs_budget = m.resource_broker is not None or endpoint or route.provider_id in snapshot["settings"]["provider_limits"]
            limits = m.provider_limits
            if needs_budget and not limits.get(route.provider_id):
                limits, overrides = m.settings_preview(snapshot, endpoint_routes=saved["routes"])
                slots = limits.get(route.provider_id)
                if not slots or "provider_limits" in overrides:
                    raise PrimaryUnavailable("The running provider budget excludes this model. Change the provider limit and restart Rocko.")
                limits = {**m.provider_limits, route.provider_id: slots}

            def publish_budget():
                if m.resource_broker is not None:
                    inputs = resource_inputs(env)
                    running = resource_inputs(m.startup_environment)
                    # Only the primary moves. Separate reviewer, concurrency and pool edits still wait for startup.
                    inputs["background_slots"] = running["background_slots"]
                    inputs["phase_provider_ids"]["reviewer"] = running["phase_provider_ids"]["reviewer"]
                    slots = dict(running["pool_provider_slots"])
                    for name, count in inputs["pool_provider_slots"].items():
                        if name in m.provider_limits:
                            slots[name] = m.provider_limits[name]
                        elif name == route.provider_id:
                            slots[name] = count
                    inputs["pool_provider_slots"] = slots
                    m.resource_broker.bind_primary_budget(m.resource_config_path, inputs)
                    m.provider_limits = dict(m.resource_broker.budget.total.provider_slots_by_provider)
                else:
                    m.provider_limits = limits

            if endpoint:
                worker = self._endpoint_executor(endpoint, saved, timeout, limits, publish_budget)
            else:
                publish_budget()
        self.harness.worker_capacity = int(exported.get("AR_HARNESS_WORKER_DECLARED_CAPACITY", 1))
        if pool := getattr(self.runtime, "account_pool", None):
            pool.bind_primary(worker)
        self.runtime.worker = worker
        return PrimaryState(worker, exported.get("AR_HARNESS_WORKER_TRANSPORT"), exported.get("AR_HARNESS_PRIMARY_ROUTE_REF"))

    def _endpoint_executor(self, row, saved, timeout, limits, publish_budget):
        m = self.manager
        if m.override_path:
            raise PrimaryUnavailable("The launch settings supply the endpoint list. Change that override and restart Rocko.")
        ref = row["route_ref"]
        loaded = next((entry for entry in m._loaded_route_inputs if entry["route_ref"] == ref), None)
        if loaded is not None:
            credential = row.get("credential_ref")
            if credential and not any(entry["credential_ref"] == credential
                    and m.loaded_credential_versions.get(credential) == entry["version"] for entry in m.credentials.list()):
                raise PrimaryUnavailable("The API key for this shared connection changed. Restart Rocko to load the saved key.")
            if loaded != row:
                model_fields = {"model", "context_tokens", "max_output_tokens", "reasoning_effort", "timeout_seconds"}
                changed = sorted(key for key in loaded.keys() | row.keys()
                                 if key not in model_fields and loaded.get(key) != row.get(key))
                if changed:
                    labels = {"endpoint": "server address", "credential_ref": "API key", "transport": "connection method",
                              "provider_id": "provider", "privacy": "privacy setting", "usage_policy": "usage policy"}
                    names = ", ".join(labels.get(key, key) for key in changed)
                    raise PrimaryUnavailable(f"Restart Rocko to apply the saved {names}. Other routes share this connection.")
                m.loaded_pool.update_primary_model(row, timeout, before_publish=publish_budget)
                m._loaded_route_inputs = [row if item["route_ref"] == ref else item for item in m._loaded_route_inputs]
            else:
                publish_budget()
        else:
            m.loaded_pool.append_primary(row, m.credentials, limits, timeout, before_publish=publish_budget)
            m._loaded_route_inputs = [*m._loaded_route_inputs, row]
            credential = row.get("credential_ref")
            if credential:
                versions = {entry["credential_ref"]: entry["version"] for entry in m.credentials.list()}
                m.loaded_credential_versions.setdefault(credential, versions[credential])
        if m._loaded_route_inputs == saved["routes"]:
            m.load_error = None
            m.loaded_revision = saved["revision"]
            m.loaded_routes_sha256 = saved["routes_sha256"]
        m._publish_loaded_status()
        executor = m.loaded_pool.executor(ref)
        # The same shared pool permit and cooldown cover both the fixed worker and the named route.
        return executor.with_timeout(timeout)


class PrimaryUnavailable(ValueError):
    pass
