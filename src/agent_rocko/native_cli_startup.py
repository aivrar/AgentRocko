"""CLI installs and updates, run only on request, one owned cancellable process at a time."""
from __future__ import annotations

import os
from pathlib import Path
import re
import threading
import time
import uuid

from .bounded_json import read_bounded_json
from .log_failure_note import note_failure
from .group_launch import base_interpreter
from .claude_sdk_runtime import (ClaudeSdkRuntimeStore, CodexSdkRuntimeStore, COMPONENT as CLAUDE_COMPONENT,
                                 CODEX_COMPONENT, CODEX_SOURCE, SOURCE_URL as CLAUDE_SOURCE, stable_sdk_version)
from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from .native_cli_runtime import CLI_NAMES, MAX_DOCUMENT, PHASES, NativeCliRuntimeStore, write_document
from .native_cli_updates import _SOURCES, _version, release_status
from .native_cli_upgrade_worker import account_update_notice
from .resource_contracts import AdmissionClass
from .resource_contracts import ResourceVector
from .resource_governed_native_process import ResourceGovernedNativeProcessRunner

UPDATE_PROCESS_SECONDS = 600
WARM_CHUNK = 4 * 1024 * 1024
# Source190: the page loads first. P186R: reading 843 MB of CLI programs while the page loaded stalled the log writes
# every request makes (5.5 s), and app.js took 14.8 s instead of 4 ms.
PREWARM_PAGE_WAIT_SECONDS = 60.0  # No page by then: read anyway.
PREWARM_AFTER_PAGE_SECONDS = 45.0  # Let cold-boot chat transcript reads settle before paging 800MB+ of CLI binaries.
ACTIVE_PHASES = {"checking", "downloading", "verifying", "activating"}
STARTUP_COMPONENTS = (*CLI_NAMES, CLAUDE_COMPONENT)
ACCOUNT_SOURCES = {CODEX_COMPONENT: ("account_sdk", CODEX_SOURCE),
                   CLAUDE_COMPONENT: ("account_sdk", CLAUDE_SOURCE),
                   "cli.grok": ("account_cli", _SOURCES["cli.grok"][0]),
                   "cli.antigravity": ("account_cli_antigravity", _SOURCES["cli.antigravity"][0])}
_PROVIDER_COMPONENTS = {"xai.grok-cli": "cli.grok", "openai.codex-cli": "cli.codex",
                        "anthropic.claude-sdk": CLAUDE_COMPONENT,
                        "google.antigravity-cli": "cli.antigravity"}


def route_components(capsules, routes):
    """The CLI programs the agents' routes run on, Rocko's first, each once. An agent with no route of its own
    uses its kind's default route."""
    providers = {row.get("route_ref"): row.get("provider_id") for row in routes}
    found = []
    for capsule in sorted(capsules, key=lambda item: item.capsule_id != "rocko"):
        ref = capsule.model_route_ref or "model-route:" + str(capsule.capsule_kind)
        component = _PROVIDER_COMPONENTS.get(providers.get(ref))
        if component is not None and component not in found:
            found.append(component)
    return found


def cli_update_resources(configuration):
    """Reserve the peak of sequential download, extraction and probe work."""
    if not {"component_download", "component_probe"} <= configuration.activity_resources.keys():
        raise RuntimeError("CLI updates require configured download and probe resources")
    profiles = [configuration.activity_resources[name] for name in ("component_download", "component_probe")]
    if "component_release" in configuration.activity_resources:
        profiles.append(configuration.activity_resources["component_release"])
    values = [row.as_dict() for row in profiles]
    merged = {}
    for key in values[0]:
        if isinstance(values[0][key], dict):
            names = set().union(*(row[key] for row in values))
            merged[key] = {name: max(row[key].get(name, 0) for row in values) for name in names}
        else:
            merged[key] = max(row[key] for row in values)
    # The normal broker still admits/rejects this combined peak. Individual
    # profile validation does not imply their combined peak fits the budget.
    return ResourceVector.from_dict(merged)


def prune_update_logs(directory: Path):
    """Retain three finished diagnostics plus the next run, per CLI.

    These are rotating process diagnostics, not session history or artifacts.
    Called before launching the only updater for this component.
    """
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.is_symlink():
        raise ValueError("CLI diagnostic root must be a real directory")
    from itertools import islice
    entries = list(islice(directory.iterdir(), 33))
    if len(entries) > 32:
        raise ValueError("CLI diagnostic inventory exceeds its bound")
    logs = []
    for path in entries:
        if re.fullmatch(r"system-[0-9a-f]{24}\.log", path.name):
            if path.is_symlink() or not path.is_file():
                raise ValueError("CLI diagnostic must be a regular file")
            logs.append(path)
    for path in sorted(logs, key=lambda p: p.stat().st_mtime_ns, reverse=True)[3:]:
        path.unlink()


def _release_version(component, entry):
    if entry is None:
        return None
    return entry["sdk_version"] if "sdk_version" in entry else entry["lock"]["target"]["version"]


def codex_update_environment(state_root):
    from .gateway_cli_routes import cli_root
    env = {"AR_HARNESS_" + role.upper() + "_CLI_ROOT":
           str(cli_root(state_root, {"profile": role}).resolve()) for role in ("worker", "reviewer")}
    if os.environ.get("AR_COMPONENT_ROOT"):
        env["AR_COMPONENT_ROOT"] = str(Path(os.environ["AR_COMPONENT_ROOT"]).resolve())
    return env


class NativeCliUpdateBusy(RuntimeError):
    """An explicit update already owns this updater."""


class NativeCliStartupUpdates:
    participant_id = "native-cli-updates"

    def __init__(self, composition, component_state=None):
        self.composition = composition
        self.component_state = component_state
        self.store = NativeCliRuntimeStore(composition.state_root)
        self.cancel = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._manual_active = False
        self._manual_cancel = None
        self._manual_done = threading.Event()
        self._manual_done.set()

    def prune_unused(self):
        """Startup housekeeping: no network and no update. Drops release folders the records no longer name."""
        for component in STARTUP_COMPONENTS:
            try:
                store = self._store(component)
                if isinstance(store, ClaudeSdkRuntimeStore):
                    with store.lock(update=True, writer=True):
                        store.prune()
                else:
                    store.prune_unused(component)
            except (OSError, ValueError, RuntimeError):
                pass  # The next requested update tries again.

    def warm_configured_grok(self, fabric):
        from .gateway_cli_routes import account_runtime_installed
        if os.environ.get("AR_NATIVE_CLI_PREWARM") == "0" or not account_runtime_installed(self.composition.state_root, "grok_cli"):
            return None
        configured = any(os.environ.get(f"AR_HARNESS_{role}_TRANSPORT", "").strip().lower() == "grok_cli"
                         for role in ("WORKER", "REVIEWER"))
        if not configured and fabric and fabric.model_route_execution_resolver:
            try:
                configured = any(route.get("provider_id") == "xai.grok-cli"
                                 for route in fabric.model_route_execution_resolver.configured_model_routes())
            except Exception:
                return None  # An unavailable route graph must never prevent startup.
        if configured:
            task = threading.Thread(target=self.warm_installed, args=(("cli.grok",),), name="ar-grok-prewarm", daemon=True)
            task.start()
            return task
        return None

    def startup_housekeeping(self, in_use=None, page_session=None):
        """Startup, in the background: drop unused release folders, then read the CLI programs agents use.
        A program no agent uses is not read: it would compete with the start for the same disk."""
        self.prune_unused()
        if os.environ.get("AR_NATIVE_CLI_PREWARM") == "0":
            return  # Source202: turned off in Settings; each CLI loads on its first call.
        try:
            components = list(in_use()) if in_use is not None else []
        except Exception:
            components = []  # Never fail a start over a read that only saves time.
        if page_session is not None and page_session.wait(PREWARM_PAGE_WAIT_SECONDS):
            self.cancel.wait(PREWARM_AFTER_PAGE_SECONDS)  # A stop ends the wait; warm_installed then reads nothing.
        self.warm_installed(components)

    def warm_installed(self, components=STARTUP_COMPONENTS):
        """After a restart the page cache is empty and a CLI faults its program in from disk page by page: about
        20 s before Grok's first socket on a USB disk. One sequential read first takes 9 s once, off the call path,
        and the first call then starts like a warm one. It never fails a start and holds no lock while reading."""
        for component in components:
            if self.cancel.is_set():
                return
            if component not in STARTUP_COMPONENTS:
                continue
            started = time.monotonic()
            try:
                if component == CLAUDE_COMPONENT:
                    with ClaudeSdkRuntimeStore(self.composition.state_root).execution() as (_, path):
                        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                else:
                    component_root = Path(os.environ.get("AR_COMPONENT_ROOT") or self.composition.state_root / "components/runtime")
                    fallback = component_root / "components" / component / "bin" / CLI_NAMES[component]
                    with self.store.execution(component, str(fallback) if fallback.is_file() else None) as path:
                        if path is None:
                            continue  # Not installed as a release: nothing to read.
                        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            except (OSError, ValueError, RuntimeError):
                continue  # Busy with an update, or unavailable: the first call loads it as before.
            size, finished = 0, False
            try:
                while not self.cancel.is_set():
                    chunk = os.read(descriptor, WARM_CHUNK)
                    if not chunk:
                        finished = True
                        break
                    size += len(chunk)
            except OSError:
                pass
            finally:
                os.close(descriptor)
            log = getattr(self.composition, "operation_log", None)
            if log is not None:
                try:
                    log.emit(level="INFO", event_type="native_cli.prewarmed", component="native-cli-updates",
                             message="A CLI program was read into memory", correlation={},
                             details={"component_id": component, "bytes": size,
                                      "seconds": round(time.monotonic() - started, 3)},
                             outcome="completed" if finished else "stopped", durable=False)
                except Exception:
                    pass

    def _store(self, component):
        if component == CODEX_COMPONENT:
            return CodexSdkRuntimeStore(self.composition.state_root)
        return ClaudeSdkRuntimeStore(self.composition.state_root) if component == CLAUDE_COMPONENT else self.store

    def _status(self, component):
        path = self._store(component).directory(component, create=False) / "status.json"
        if not path.exists():
            return {"phase": "not_checked", "latest_version": None, "checked_at_ns": 0,
                    "detail": "Not checked yet. Install or update it from Runtime updates, or ask Rocko."}
        if path.is_symlink():
            raise ValueError("CLI status must not be a symlink")
        value = read_bounded_json(path, max_bytes=MAX_DOCUMENT)
        fields = {"phase", "latest_version", "checked_at_ns", "detail"}
        if (not isinstance(value, dict) or set(value) - {"notice"} != fields
                or value["phase"] not in PHASES or type(value["checked_at_ns"]) is not int
                or value["checked_at_ns"] < 0 or not isinstance(value["detail"], str)
                or len(value["detail"]) > 1024 or not isinstance(value.get("notice", ""), str)
                or len(value.get("notice", "")) > 256):
            raise ValueError("invalid CLI update status")
        if value["latest_version"] is not None:
            if component in {"cli.grok", "cli.antigravity"}:
                _version(value["latest_version"], "latest CLI version")
            else:
                stable_sdk_version(value["latest_version"])
        return value

    def _mark(self, component, phase, detail, notice=None):
        try:
            value = self._status(component)
        except (OSError, ValueError):
            value = {"latest_version": None, "checked_at_ns": 0}
        value.pop("notice", None)
        write_document(self._store(component).directory(component) / "status.json", {
            **value, "phase": phase, "detail": detail,
            **({"notice": notice} if notice is not None else {}),
        })

    def observe(self, *, include_notices=False):
        rows = []
        installed_states = {} if self.component_state is None else self.component_state.observe()["components"]
        for component in STARTUP_COMPONENTS:
            installed = None
            legacy = False
            try:
                runtime = self._store(component)
                record = runtime.record(component)
                legacy = component == CODEX_COMPONENT and record is None
                if legacy:
                    record = self.store.record(component)
                if record is not None:
                    installed = _release_version(component, record["current"])
                elif component != CLAUDE_COMPONENT:
                    root = Path(os.environ.get("AR_COMPONENT_ROOT", str(self.composition.state_root / "components/runtime")))
                    if (root / "components" / component / "bin" / CLI_NAMES[component]).is_file():
                        installed = installed_states.get(component, {}).get("installed_version")
                state = self._status(component)
                if state["phase"] in ACTIVE_PHASES and not self._manual_active:
                    # Nothing runs at startup any more, so a stopped update would otherwise read as live forever.
                    state = {**state, "phase": "cancelled", "detail": "Update did not finish. Retry from Runtime updates.",
                             "notice": account_update_notice(component, "stopped")}
            except (OSError, ValueError, RuntimeError) as noted:
                note_failure("native_cli_startup.update_state_read_failed",
                             "A CLI's installed release or update state could not be verified; "
                             "the page shows it as failed.",
                             component="native_cli_startup", error=noted, code="cli_state_unverified",
                             correlation={"component_id": component})
                state = {"phase": "failed", "latest_version": None, "checked_at_ns": 0,
                         "detail": "CLI update state could not be verified."}
            latest = state["latest_version"]
            rows.append({
                "component_id": component, "catalog_version": None,
                "latest_version": latest, "status": release_status(installed, latest, legacy=legacy),
                "source": "live" if state["phase"] in {"current", "updated"} else "cache" if latest else "unavailable",
                "source_url": ACCOUNT_SOURCES[component][1], "checked_at_ns": state["checked_at_ns"],
                "installed_version": installed, "update_phase": state["phase"], "detail": state["detail"],
                **({"notice": state["notice"]} if include_notices and "notice" in state else {}),
            })
        return {"schema_version": 2, "automatic_check_on_startup": False,
                "automatic_installation": False, "checked_at_ns": max(1, *(r["checked_at_ns"] for r in rows)),
                "components": rows}

    def releases(self):
        """Installed and previous version of each CLI, read locally."""
        rows = []
        for component in STARTUP_COMPONENTS:
            fallback = None
            try:
                store = self._store(component)
                record = store.record(component)
                if record and component == CODEX_COMPONENT:
                    fallback = store.cli_rollback(record)
                if record is None and component == CODEX_COMPONENT:
                    record = self.store.record(component)
                    if record:
                        record = {**record, "previous": None}
            except (OSError, ValueError):
                record = None
            rows.append({"component_id": component,
                         "installed_version": _release_version(component, record and record["current"]),
                         "previous_version": fallback or _release_version(component, record and record["previous"])})
        return rows

    def _selection(self, component):
        record = self._store(component).record(component)
        return record["current"]["directory"] if record else None

    def run_selected(self, components, cancellation, *, switch_back=False):
        """Reuse owned update processes for one admitted mid-session request."""
        if (not components or len(components) > len(STARTUP_COMPONENTS)
                or len(set(components)) != len(components)
                or any(value not in STARTUP_COMPONENTS for value in components)):
            raise ValueError("Choose exact supported CLI component IDs")
        with self._lifecycle_lock:
            if self.cancel.is_set() or self._manual_active:
                raise NativeCliUpdateBusy("A CLI update is still active; retry after it finishes")
            self._manual_active = True
            self._manual_cancel = cancellation
            self._manual_done.clear()
        try:
            before = {component: self._selection(component) for component in components}
            for component in components:
                self._mark(component, "checking", "Checking the previous CLI release before switching back." if switch_back
                           else "Checking the requested stable CLI release in the background.")
            self._run(tuple(components), cancellation, force_catalog_refresh=True, switch_back=switch_back)
            rows = [row for row in self.observe(include_notices=True)["components"] if row["component_id"] in components]
            for row in rows:
                component = row["component_id"]
                if self._selection(component) != before[component] and (row["update_phase"] != "updated" or cancellation.is_set()):
                    version = row["installed_version"] or "retained CLI"
                    detail = (row["detail"] if row["update_phase"] == "updated" else
                              f"{component} {version} is selected." if switch_back else
                              f"{component} {version} was installed and selected.")
                    detail += " Stop arrived after selection." if cancellation.is_set() else " A final update step failed."
                    notice = row.get("notice") if row["update_phase"] == "updated" else None
                    if not notice:
                        notice = account_update_notice(component, "switched" if switch_back else "installed", row["installed_version"])
                        if not cancellation.is_set():
                            notice += " The last step did not finish."
                    row.update(update_phase="updated", detail=detail, notice=notice)
                    try:
                        self._mark(component, "updated", detail, notice)
                    except OSError:
                        pass
            return {"components": rows}
        finally:
            with self._lifecycle_lock:
                self._manual_active = False
                self._manual_cancel = None
                self._manual_done.set()

    def _run(self, components=STARTUP_COMPONENTS, cancellation=None, *, force_catalog_refresh=False, switch_back=False):
        cancel = self.cancel if cancellation is None else cancellation
        composition = self.composition
        failure = "switch_failed" if switch_back else "update_failed"
        for component in components:
            if cancel.is_set():
                break
            try:
                config = composition.resource_configuration
                if config is None or composition.resource_broker is None:
                    raise RuntimeError("automatic CLI updates require the global resource broker")
                operation = "cli-update-" + uuid.uuid4().hex
                request = GlobalResourceRequest(
                    GLOBAL_RESOURCE_SCHEMA_VERSION, operation, operation, component,
                    "system", config.owner_instance_id, AdmissionClass("batch"),
                    cli_update_resources(config), time.time_ns(),
                    (UPDATE_PROCESS_SECONDS + 15) * 1_000_000_000, 250, True,
                )
                log_root = composition.log_root / "components/automatic-cli" / component
                prune_update_logs(log_root)
                runner = ResourceGovernedNativeProcessRunner(
                    composition.resource_broker, log_root,
                    max_log_bytes=65536, containment=composition.containment,
                )
                result = runner.run(request, [base_interpreter(), "-I", "-B", "-m",
                    "agent_rocko.native_cli_upgrade_worker", "--state-root", str(composition.state_root), "--component", component,
                    *(["--refresh-catalog"] if force_catalog_refresh else []),
                    *(["--switch-back"] if switch_back else [])],
                    cwd=composition.state_root, timeout_seconds=UPDATE_PROCESS_SECONDS,
                    environment_overrides=codex_update_environment(composition.state_root) if component == CODEX_COMPONENT else None,
                    cancellation=cancel)
                if result.status != "completed" and (result.status != "failed" or self._status(component)["phase"] != "failed"):
                    self._mark(component, "cancelled" if result.status == "cancelled" else "failed",
                               f"Update {result.status}. Retry from Runtime updates.",
                               account_update_notice(component, "stopped" if result.status == "cancelled" else failure))
                composition.operation_log.emit(
                    level="INFO" if result.status == "completed" else "WARNING",
                    event_type="components.native_cli.update", component="native-cli-updates",
                    message="CLI update finished.",
                    correlation={"operation_id": operation},
                    details={"component_id": component, "status": result.status, "log_path": result.log_path},
                    outcome="succeeded" if result.status == "completed" else "degraded", durable=True,
                )
            except Exception as error:
                if not cancel.is_set():  # A person's Stop or AR's shutdown ending the wait is not a failure.
                    note_failure("native_cli_startup.update_run_failed",
                                 "A CLI's update run raised an error; the update is reported as failed.",
                                 component="native_cli_startup", error=error, code="update_could_not_run",
                                 correlation={"component_id": component})
                    try:
                        self._mark(component, "failed", f"Update could not run ({type(error).__name__}). Retry from Runtime updates.",
                                   account_update_notice(component, failure))
                    except (OSError, ValueError):
                        pass  # observe() reports an invalid/unavailable state explicitly.
        for component in components:
            try:
                if self._status(component)["phase"] in ACTIVE_PHASES:
                    self._mark(component, "cancelled" if cancel.is_set() else "failed", "Update did not finish. Retry from Runtime updates.",
                               account_update_notice(component, "stopped" if cancel.is_set() else failure))
            except (OSError, ValueError):
                pass

    def stop(self):
        with self._lifecycle_lock:
            self.cancel.set()
            if self._manual_cancel is not None:
                self._manual_cancel.set()
        if not self._manual_done.wait(15):
            raise RuntimeError("manual CLI updater did not finish cleanup")
        return {"status": "stopped"}
