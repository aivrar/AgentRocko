"""Apply saved primary selections to the serving runtime. The launcher environment stays immutable."""
from dataclasses import dataclass, replace

from .harness_bootstrap import _adapter
from .harness_settings import primary_endpoint, resource_inputs, startup_environment
from .inference_model_contracts import InferenceModelLaunchConfiguration
from .local_primary import LocalPrimaryExecutor
from .log_failure_note import note_failure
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
    applied_revision: int | None = None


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
        revision = getattr(executor, "primary_settings_revision", None)
        row = store.load(DOCUMENT_ID, revision=revision) if revision is not None else store.load(DOCUMENT_ID)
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
        startup_rev = (manager.loaded_settings or {}).get("revision")
        applied_rev = startup_rev if (self.runtime.worker is not None and isinstance(startup_rev, int) and not isinstance(startup_rev, bool)) else None
        self.state = PrimaryState(
            self.runtime.worker,
            env.get("AR_HARNESS_WORKER_TRANSPORT"),
            env.get("AR_HARNESS_PRIMARY_ROUTE_REF"),
            applied_revision=applied_rev,
        )
        if (applied_rev is not None and applied_rev >= 1
                and "AR_HARNESS_WORKER_TRANSPORT" in manager.loaded_settings.get("applied_keys", ())
                and getattr(self.runtime.worker, "harness_profile", None)):
            self.runtime.worker.primary_settings_revision = applied_rev

    def follow(self):
        m = self.manager
        snapshot = m.harness_settings.snapshot()  # An exact replay must never restore a superseded choice.
        saved = m.store.snapshot()
        choice = selection(snapshot["settings"], saved["routes"])
        gate = self.runtime.primary_changes
        if choice == self.loaded and not self._key_replaced(choice):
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
            except Exception as error:
                reason = str(error) if isinstance(error, PrimaryUnavailable) else (
                    "The primary model could not be configured. Review the saved connection and its provider budget.")
                self.state = replace(self.state, mode="restart_required", reason=reason, pending_provider=None, pending_endpoint=None)
                note_failure("models.primary.apply_failed", reason, component="models.endpoints",
                             error=error, code="primary_apply_failed")
                return True
            if m.resource_broker is not None and m.resource_config_path:
                from .primary_budget_transaction import clear_selection
                try:
                    clear_selection(m.resource_config_path)
                except Exception as error:
                    note_failure("models.primary.cleanup_failed",
                                 "The primary model is live. Its budget transaction marker could not be cleared.",
                                 component="models.endpoints", error=error, code="primary_cleanup_failed")
            return True
        if self.runtime.worker is None:
            # Explicit inference can already be running on a fresh installation. It owns no default worker.
            gate.schedule(None)
            apply()
        else:
            gate.schedule(apply)

    def _key_replaced(self, choice):
        """A replaced API key leaves the saved route row unchanged. Compare its version with the one loaded."""
        endpoint = choice[2]
        credential = endpoint.get("credential_ref") if endpoint else None
        loaded = self.manager.loaded_credential_versions
        if not credential or loaded is None:
            return False
        version = next((entry["version"] for entry in self.manager.credentials.list()
                        if entry["credential_ref"] == credential), None)
        return version is not None and loaded.get(credential) != version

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
        snap_rev = snapshot.get("revision") if isinstance(snapshot, dict) else None
        applied_rev = snap_rev if (isinstance(snap_rev, int) and not isinstance(snap_rev, bool)) else None
        if cli and applied_rev is not None and applied_rev >= 1 and getattr(worker, "harness_profile", None):
            worker.primary_settings_revision = applied_rev
        self.runtime.worker = worker
        return PrimaryState(
            worker,
            exported.get("AR_HARNESS_WORKER_TRANSPORT"),
            exported.get("AR_HARNESS_PRIMARY_ROUTE_REF"),
            applied_revision=applied_rev,
        )

    def _endpoint_executor(self, row, saved, timeout, limits, publish_budget):
        m = self.manager
        if m.override_path:
            raise PrimaryUnavailable("The launch settings supply the endpoint list. Change that override and restart Rocko.")
        ref = row["route_ref"]
        loaded = next((entry for entry in m._loaded_route_inputs if entry["route_ref"] == ref), None)
        credential = row.get("credential_ref")
        former = loaded.get("credential_ref") if loaded else None
        versions = {entry["credential_ref"]: entry["version"] for entry in m.credentials.list()}
        key_replaced = bool(credential) and m.loaded_credential_versions.get(credential) != versions.get(credential)
        if key_replaced and (
            "transport" in row or (loaded and "transport" in loaded) or
            any(item.get("credential_ref") == credential for item in m._loaded_route_inputs if item["route_ref"] != ref)
        ):
            raise PrimaryUnavailable("The API key for this shared connection changed. Restart Rocko to load the saved key.")
        if loaded is not None:
            model_fields = {"model", "context_tokens", "max_output_tokens", "reasoning_effort", "timeout_seconds"}
            changed = sorted(key for key in loaded.keys() | row.keys()
                             if key not in model_fields and loaded.get(key) != row.get(key))
            # The server address and API key rebuild this one route's adapter. Other fields shape the shared
            # admission and bridge, so they still wait for a restart.
            restart = [key for key in changed if key not in ("endpoint", "credential_ref")]
            if "transport" in loaded or "transport" in row:
                restart = changed
            if restart:
                labels = {"endpoint": "server address", "credential_ref": "API key", "transport": "connection method",
                          "provider_id": "provider", "privacy": "privacy setting", "usage_policy": "usage policy"}
                names = ", ".join(labels.get(key, key) for key in restart)
                raise PrimaryUnavailable(f"Restart Rocko to apply the saved {names}. Other routes share this connection.")
            if changed or key_replaced:
                m.loaded_pool.replace_primary(row, m.credentials, limits, timeout, before_publish=publish_budget)
                m._loaded_route_inputs = [row if item["route_ref"] == ref else item for item in m._loaded_route_inputs]
            elif loaded != row:
                m.loaded_pool.update_primary_model(row, timeout, before_publish=publish_budget)
                m._loaded_route_inputs = [row if item["route_ref"] == ref else item for item in m._loaded_route_inputs]
            else:
                publish_budget()
        else:
            # Restore a missing route to its saved position if the surviving routes are in order.
            loaded_refs = [item["route_ref"] for item in m._loaded_route_inputs]
            saved_refs = [item["route_ref"] for item in saved["routes"]]
            position = len(loaded_refs)
            if [item for item in saved_refs if item in loaded_refs] == loaded_refs:
                position = sum(item in loaded_refs for item in saved_refs[:saved_refs.index(ref)])
            m.loaded_pool.append_primary(row, m.credentials, limits, timeout,
                                         before_publish=publish_budget, position=position)
            m._loaded_route_inputs = [*m._loaded_route_inputs[:position], row, *m._loaded_route_inputs[position:]]
        if credential:
            m.loaded_credential_versions[credential] = versions[credential]
        if former and former != credential and not any(item.get("credential_ref") == former for item in m._loaded_route_inputs):
            if former in versions:
                m.loaded_credential_versions[former] = versions[former]
            else:
                m.loaded_credential_versions.pop(former, None)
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
