"""Explicit portable CLI model routes using the existing adapter/process owners."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading

from .bounded_json import read_bounded_json
from .model_cancellation import CombinedCancellationSignal, HostShutdownSignal
from .model_provider import ModelProviderError, ModelRouteBusy
from .native_cli_runtime import NativeCliRuntimeStore, write_document
from .route_call_line import RouteCallLine
from .claude_sdk_runtime import ClaudeSdkRuntimeStore, CodexSdkRuntimeStore

TRANSPORTS = {"codex_cli": "cli.codex", "grok_cli": "cli.grok", "claude_agent_sdk": "cli.claude"}
PROVIDERS = {"codex_cli": "openai.codex-cli", "grok_cli": "xai.grok-cli", "claude_agent_sdk": "anthropic.claude-sdk"}
PREFIX = "model-route:cli/"
MAX_ROUTES = 64
ROUTES_SCHEMA_VERSION = 2  # Source276: {"schema_version": 2, "routes": [...]}; older files are a bare list.
# Source276: what default_routes() wrote into every row before automatic values. A bare-list field still equal to its
# old default reads as automatic (saved_routes).
OLD_FIXED_DEFAULTS = {"context_tokens": 32768, "capacity": 1, "timeout_seconds": 180}
# Source276: a route field saved as null is automatic. What each starts from (auditor 214822):
# - context_tokens: the working size, what a call fills with optional content (message budget, fresh evidence, history,
#   schema reservation, quote memory): 32768, today's request size. A larger one raises subscription usage and latency,
#   so raising it is the person's choice (type a number). The ceiling, what the route accepts for admission and required
#   content, is automatic either way: the window the login reported, lowered by any refusal (context_limits, Source273).
# - capacity: cap1 (the user: concurrency opens at run time, no fixed number). The value below is the floor an automatic
#   capacity never goes under (and what loading clamps a shared login to). Where it starts and how it moves is the
#   owner's, per login, from that login's own calls and jobs, never from the cooling record (whose login marks are per
#   provider): it starts at LIVE_LOGIN_START on a login the CLI uses live, 1 on a copied one (cli_job_sandbox.LOGIN_LIVE);
#   it drops to 1 when a call or job on that login is refused for a rate limit that names no window of time (a quota
#   with a window is not about how many run at once); it rises by one when calls found the login full and a whole round
#   of its slots then ended well. A saved number wins and is never changed.
# - timeout_seconds: 180 until observed call times exist (build B). The route's call watch is the main guard.
AUTOMATIC_START = {"context_tokens": 32768, "capacity": 1, "timeout_seconds": 180}
LIVE_LOGIN_START = 2  # cap1: two at once was proven clean on the Codex and Claude logins (2026-11-18 runs).
MAX_CAPACITY = 64  # What saving allows (normalize_routes).
CAPACITY_SCHEMA_VERSION = 1
# cap1: the reason tokens of the automatic capacity's log row.
RATE_REFUSED, DEMAND_CLEAN_ROUND = "rate_refused", "demand_clean_round"


def effective_model(row):
    """Source229: the model the route's adapter runs. AR runs Sonnet for a Claude configured-default; the Codex and
    Grok defaults are their CLIs' own settings, unknown here, so they stay configured-default."""
    if row["transport"] == "claude_agent_sdk" and row["model"] == "configured-default":
        return "sonnet"
    return row["model"]


def _display_name(row):
    provider = {"codex_cli":"Codex", "grok_cli":"Grok", "claude_agent_sdk":"Claude"}[row["transport"]]
    model = effective_model(row)
    return provider + " \u00b7 " + ("default model" if model == "configured-default" else model)


def account_runtime_installed(root, transport):
    try:
        if transport == "claude_agent_sdk":
            return ClaudeSdkRuntimeStore(root).record() is not None
        if transport == "codex_cli" and CodexSdkRuntimeStore(root).record() is not None:
            return True
        if NativeCliRuntimeStore(root).record(TRANSPORTS[transport]) is not None:
            return True
        component = Path(os.environ.get("AR_COMPONENT_ROOT") or root / "components/runtime")
        executable = component / "components" / TRANSPORTS[transport] / "bin" / ("codex" if transport == "codex_cli" else "grok")
        return executable.is_file() and not executable.is_symlink() and os.access(executable, os.X_OK)
    except (OSError, ValueError, RuntimeError):
        return False



def cli_root(state_root, row):
    """Per-profile CLI root; an explicit AR_HARNESS_<PROFILE>_CLI_ROOT selects another login."""
    override = os.environ.get("AR_HARNESS_" + row["profile"].upper() + "_CLI_ROOT")
    return Path(override or Path(state_root) / "harness/native-cli" / row["profile"]).expanduser()


def login_home(state_root, row):
    """The login directory the adapter authenticates with. Directory identity only: it does
    not prove one external account (credentials come from a per-profile environment variable)."""
    if row["transport"] == "claude_agent_sdk":
        # Match the portable SDK's existing shared Claude login.
        if os.environ.get("AR_HARNESS_" + row["profile"].upper() + "_CLI_ROOT"):
            return cli_root(state_root, row) / "home/.claude"
        return Path(state_root) / "harness/native-cli/worker/home/.claude"
    return cli_root(state_root, row)


def _login_notes(provider_id, model=None):
    """Source332a: why a CLI login (or its route's model, review F2) is held and until when, and its limit facts
    (Claude's), in plain words."""
    try:
        from .account_facts import note
        from .model_route_cooling import held_note
        found = {"held_note": held_note(provider_id, model), "account_note": note(provider_id)}
        return {key: value for key, value in found.items() if value}
    except Exception:
        return {}


def login_key(state_root, row):
    """Capacity key: routes with equal keys share one counter, whatever their profile names."""
    return row["transport"], os.path.realpath(login_home(state_root, row))


def cli_budget_preview(state_root, row):
    """Read a configured login's budget without preparing its runtime or workspace."""
    from types import SimpleNamespace
    from .model_provider import ModelRoute
    from .route_limits import limits_key, reported_limits
    transport = row["transport"]
    endpoints = {"codex_cli": "https://chatgpt.com/codex-cli", "grok_cli": "https://x.ai/cli",
                 "claude_agent_sdk": "https://claude.ai/agent-sdk"}
    model = effective_model(row)
    route = ModelRoute(PROVIDERS[transport], endpoints[transport], model, "remote_allowed", native_cli=True)
    home = login_home(state_root, row)
    report = {}
    if transport == "claude_agent_sdk":
        report = reported_limits(state_root, limits_key(transport, home, model)) or {}
    else:
        home = home / "home" / (".codex" if transport == "codex_cli" else ".grok")
    return SimpleNamespace(route=route, context_tokens=row["context_tokens"], limits_scope=os.path.realpath(home),
                           model_context_tokens=report.get("context_window"), model_output_tokens=report.get("max_output_tokens"))


def capacity_group(key):
    """cap1: a login's name in rows, status and the capacity file: the digest the picker's capacity_group already uses,
    so no login folder's path is written anywhere."""
    return "cli-" + hashlib.sha256("\0".join(key).encode()).hexdigest()[:24]


def capacity_start(transport):
    """cap1: where an automatic capacity starts: LIVE_LOGIN_START on a login the CLI uses live, 1 on a copied one,
    decided by cli_job_sandbox.LOGIN_LIVE (unknown: 1)."""
    from .cli_job_sandbox import LOGIN_LIVE
    from .native_cli_provider import ANSWERING_MODEL_TRANSPORTS
    names = {value: name for name, value in ANSWERING_MODEL_TRANSPORTS.items()}
    return LIVE_LOGIN_START if LOGIN_LIVE.get(names.get(transport)) is True else AUTOMATIC_START["capacity"]


def capacity_verdict(error=None, result=None):
    """cap1: what one call's or job's end says about its login's capacity: "refused" (a rate refusal that names no
    window of time), "clean" (a call that returned, a job that ended ok) or None (anything else: it neither counts nor
    resets). The rate refusal is what model_route_cooling counts as one (HTTP 429 or provider_rate_limited, never
    provider_account_unavailable); out marks (401/402/403), repeated failures and its _NOT_THE_LOGIN codes are not."""
    if error is not None:
        code, status = getattr(error, "code", None), getattr(error, "status_code", None)
        rate = code == "provider_rate_limited" or (status == 429 and code != "provider_account_unavailable")
        return "refused" if rate and not _names_window(getattr(error, "refused_limit", None)) else None
    if getattr(result, "ok", None) is False:  # Fix round 1 (4): never clean, whatever its shape (a job's outcome).
        if getattr(result, "code", None) == "provider_rate_limited" and getattr(result, "cancel_reason", None) is None:
            return None if _names_window(getattr(result, "refused_limit", None)) else "refused"
        return None
    return "clean"


def _names_window(limit):
    """cap1: the refused limit's facts name its kind (account_facts keeps only kinds it knows: each a usage window,
    five-hour, weekly, a model's weekly, extra usage, or a CLI's primary/secondary window): a time quota."""
    return isinstance(limit, dict) and isinstance(limit.get("rate_limit_type"), str)


def _without_capacity(rows):
    return [{key: value for key, value in row.items() if key != "capacity"} for row in rows]


def _capacity_in_use(value):
    """Source276: the capacity a saved value runs at."""
    return AUTOMATIC_START["capacity"] if value is None else value


def reported_window(state_root, row):
    """Source276: the context window this route's login reported for the model it runs, or None (shown in Settings
    beside the working size). The key is the one the adapter records under (route_limits.limits_key: transport, login
    directory, model sent). Claude reports; Codex and Grok don't yet."""
    from .route_limits import limits_key, reported_limits
    try:
        entry = reported_limits(state_root, limits_key(row["transport"], login_home(state_root, row), effective_model(row)))
    except (OSError, KeyError, ValueError):
        return None
    return None if entry is None else entry["context_window"]


def resolved(row):
    """Source276: the one place a row's automatic (null) values become the ints that status, admission, selection,
    the executor and the adapter use. A typed value stays as typed. A reported window is never copied in here: it is
    the ceiling (context_limits), not the working size (auditor 223121)."""
    values = dict(row)
    for key, start in AUTOMATIC_START.items():
        if values[key] is None:
            values[key] = start
    return values


def saved_routes(document):
    """Source276: (rows, {route id: fields read as automatic}) from either saved shape. Version 2 keeps null as
    automatic. A bare list (before Source276) can't tell a typed number from the default every row was given, so a
    field still equal to its old default reads as automatic: no automatic value starts below that default, and typing
    the number again keeps it fixed (auditor 214822). Nothing is rewritten here; saving writes version 2."""
    if isinstance(document, dict):
        if set(document) != {"schema_version", "routes"} or document["schema_version"] != ROUTES_SCHEMA_VERSION:
            raise ValueError("Saved CLI routes have an unknown shape")
        return document["routes"], {}
    if not isinstance(document, list):
        raise ValueError("Saved CLI routes have an unknown shape")
    rows, migrated = [], {}
    for row in document:
        if isinstance(row, dict):
            fields = [key for key, old in OLD_FIXED_DEFAULTS.items() if type(row.get(key)) is int and row[key] == old]
            if fields:
                migrated[str(row.get("id"))] = fields
                row = {**row, **{key: None for key in fields}}
        rows.append(row)
    return rows, migrated


def _automatic_note(migrated):
    if not migrated:
        return None
    names = list(migrated)
    shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    return ("These routes were saved with the old fixed numbers (32768 context, capacity 1, 180 s), which now follow "
            f"each route automatically: {shown}. Type a number to keep one fixed; saving stores your choice.")


def normalize_routes(value, state_root, *, clamp=False):
    """Validate saved routes. Rows sharing one login must agree on capacity: refuse that
    when saving, but when loading (clamp) run them all at the lowest so no route is lost."""
    if not isinstance(value, list) or len(value) > MAX_ROUTES:
        raise ValueError("CLI routes must be a list of at most 64 entries")
    result = []
    keys = []
    ids = set()
    capacities = {}
    fields = {"id", "transport", "profile", "model", "context_tokens", "capacity", "timeout_seconds", "reasoning_effort"}
    for row in value:
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("CLI route fields differ from the documented contract")
        if not isinstance(row["id"], str) or re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", row["id"]) is None or row["id"] in ids:
            raise ValueError("CLI route IDs must be unique bounded identifiers")
        if row["transport"] not in TRANSPORTS or row["profile"] not in {"worker", "reviewer"}:
            raise ValueError("Choose a supported CLI and primary/reviewer login profile")
        for key, low, high in (("context_tokens", 512, 2097152), ("capacity", 1, 64), ("timeout_seconds", 1, 3600)):
            if row[key] is not None and (type(row[key]) is not int or not low <= row[key] <= high):
                raise ValueError(f"CLI {key} must be between {low} and {high}, or empty for automatic")
        for key, limit in (("model", 512), ("reasoning_effort", 32)):
            v = row[key]
            if not isinstance(v, str) or v != v.strip() or len(v) > limit or any(ord(c) < 32 or ord(c) == 127 for c in v):
                raise ValueError(f"CLI {key} is invalid")
        if not row["model"]:
            raise ValueError("Choose an exact model ID or configured-default")
        key = login_key(state_root, row)
        if capacities.setdefault(key, row["capacity"]) != row["capacity"]:
            if not clamp:
                raise ValueError("Routes sharing one CLI login must share the same capacity")
            # Source276: the lower capacity in use, stored as that number, so a later automatic value can't raise a
            # login past a number the person typed.
            capacities[key] = min(_capacity_in_use(capacities[key]), _capacity_in_use(row["capacity"]))
        keys.append(key)
        ids.add(row["id"])
        result.append(dict(row))
    if clamp:
        for key, row in zip(keys, result):
            row["capacity"] = capacities[key]
    return result


def default_routes():
    return [{"id": name, "transport": transport, "profile": "worker", "model": "configured-default",
             "context_tokens": None, "capacity": None, "timeout_seconds": None, "reasoning_effort": ""}
            for name, transport in (("codex", "codex_cli"), ("grok", "grok_cli"), ("claude", "claude_agent_sdk"))]


def portable_adapter(state_root, row, operation_log=None):
    """Share official auth only; gateway workspaces have no native AR tools."""
    from .harness_bootstrap import _cli_environment, _native_mcp_executable, _write_grok_project_mcp
    from .codex_sdk_provider import CodexSdkModelAdapter
    from .native_cli_provider import GrokCliModelAdapter, sent_reasoning
    from .claude_sdk_provider import ClaudeSdkModelAdapter

    prefix = "AR_HARNESS_" + row["profile"].upper()
    transport = row["transport"]
    account = cli_root(state_root, row)
    work = state_root / "gateway/cli-work" / row["id"]
    workspace, scratch = work / "workspace", work / "scratch"
    workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
    scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
    environment = _cli_environment(prefix, transport=transport, cli_root=account, scratch_root=scratch)
    values = resolved(row)
    common = dict(workspace_root=workspace, scratch_root=scratch, environment=environment,
                  timeout_seconds=values["timeout_seconds"], operation_log=operation_log)
    model = effective_model(row)
    effort = row["reasoning_effort"] or None
    if transport == "claude_agent_sdk":
        adapter = ClaudeSdkModelAdapter(model=model,
            reasoning_effort=sent_reasoning(effort), executable=sys.executable,  # Source314a: the one default.
            managed_sdk_state_root=state_root, claude_config_dir=login_home(state_root, row), **common)
    else:
        cls = CodexSdkModelAdapter if transport == "codex_cli" else GrokCliModelAdapter
        component = Path(os.environ.get("AR_COMPONENT_ROOT") or state_root / "components/runtime")
        executable = component / "components" / TRANSPORTS[transport] / "bin" / ("codex" if transport == "codex_cli" else "grok")
        mcp = _native_mcp_executable()
        extra = {}
        if transport == "grok_cli" and mcp is not None:
            isolated = work / "mediated-workspace"
            isolated.mkdir(parents=True, exist_ok=True, mode=0o700)
            _write_grok_project_mcp(isolated, mcp, enabled=False)
            extra["mediated_workspace_root"] = isolated
        adapter = cls(model=model, reasoning_effort=effort,
            executable=str(executable),
            managed_cli_state_root=state_root, mcp_executable=mcp, **common, **extra)
    # Source276: the working size; requests are admitted against the ceiling (context_limits), which follows a report.
    adapter.context_tokens = values["context_tokens"]
    adapter.context_budget_source = 'cli_setting'
    return adapter.bind_mediated()


class GatewayCliRoutes:
    participant_id = "gateway-cli-routes"

    def _recover_interrupted_jobs(self):
        """Source318a: own-tools jobs that an earlier AR process left running are recovered now (their private
        folders removed, their changes kept as a patch), on a background thread. It never slows or fails the start:
        with no job markers there is no thread, and every error is swallowed and logged."""
        def log(event_type, message, details, level="WARNING"):
            if self.operation_log is not None:
                self.operation_log.emit(level=level, event_type=event_type, component="harness.native-cli",
                                        message=message, details=details)

        def work():
            try:
                from .cli_job_fabric import recover_interrupted_jobs
                found = recover_interrupted_jobs(self.root / "cli-jobs", log=log)
                if found:
                    log("cli_job.recovered_at_start", "Interrupted own-tools jobs were recovered at AR's start.",
                        {"runs": found}, level="INFO")
            except Exception as error:
                try:
                    log("cli_job.recovery_failed_at_start", "Recovering interrupted own-tools jobs at AR's start "
                        "failed; they are recovered when their own steps run again.",
                        {"error_type": type(error).__name__})
                except Exception:
                    pass
        try:
            if any(name.endswith(".json") for name in os.listdir(self.root / "cli-jobs" / "running")):
                threading.Thread(target=work, name="ar-cli-job-recovery", daemon=True).start()
        except Exception:
            pass  # No markers folder (no own-tools job has run), or no thread: the start goes on.

    def __init__(self, state_root, *, operation_log=None, adapter_factory=portable_adapter, installed=None, broker=None):
        self.root = Path(state_root)
        self.path = self.root / "gateway/cli-routes.json"
        self.operation_log = operation_log
        self.factory = adapter_factory
        self.installed = installed or self._installed
        self.broker = broker
        self._lock = threading.RLock()
        self._stop = HostShutdownSignal()
        self._active = {}
        self._tool_status = {}
        self.line = RouteCallLine()
        self._adapters = {}
        self.configuration_error = None
        self.automatic_migrated = {}
        # cap1: per login (capacity_group): {"value": the automatic capacity, "clean": ends since the last change,
        # "full": whether a call found the login full since then}. Saved values come back at a start.
        self.capacity_path = self.root / "gateway/cli-capacity.json"
        self._capacity = self._read_capacity()
        self._capacity_write = threading.Lock()
        self._recover_interrupted_jobs()
        try:
            if self.path.exists():
                saved, migrated = saved_routes(read_bounded_json(self.path, max_bytes=128 * 1024))
                self._rows = normalize_routes(saved, self.root, clamp=True)
                self.automatic_migrated = migrated
                limited = [r["id"] for r, s in zip(self._rows, saved)
                           if _capacity_in_use(r["capacity"]) != _capacity_in_use(s["capacity"])]
                if limited:
                    shown = ", ".join(limited[:5]) + (f" and {len(limited) - 5} more" if len(limited) > 5 else "")
                    self.configuration_error = ("Saved routes that share one CLI login had different capacities, "
                        f"so each runs at the lowest: {shown}. Save matching capacities to clear this notice.")
            else:
                self._rows = default_routes()
        except (OSError, ValueError, TypeError):
            self._rows = []
            self.configuration_error = "Saved gateway CLI routes are invalid. Save corrected routes; the existing file has not been overwritten."

    def _read_capacity(self):
        """cap1: the saved automatic capacities, {group: {"value", "clean", "full"}}. Missing, unreadable or of another
        shape: none (each login at its start value), never an error."""
        try:
            document = read_bounded_json(self.capacity_path, max_bytes=64 * 1024)
            if set(document) != {"schema_version", "logins"} or document["schema_version"] != CAPACITY_SCHEMA_VERSION:
                return {}
            return {group: {"value": value, "clean": 0, "full": False} for group, value in document["logins"].items()
                    if isinstance(group, str) and re.fullmatch(r"cli-[0-9a-f]{24}", group)
                    and type(value) is int and 1 <= value <= MAX_CAPACITY}
        except Exception:
            return {}

    def _save_capacity(self):
        """cap1: the whole file, replaced (as the routes file is written). A failed write keeps the value in memory."""
        with self._capacity_write:
            with self._lock:
                document = {"schema_version": CAPACITY_SCHEMA_VERSION,
                            "logins": {group: state["value"] for group, state in self._capacity.items()}}
            try:
                self.capacity_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if not (self.capacity_path.is_symlink() or self.capacity_path.parent.is_symlink()):
                    write_document(self.capacity_path, document)
            except OSError:
                pass

    def _capacity_bound(self, transport):
        """cap1: the most an automatic capacity may reach: what saving allows, and the provider's global slots when
        the resource budget names them (status shows the same number as global_resource_limit)."""
        limit = (self.broker.budget.total.provider_slots_by_provider.get(PROVIDERS[transport])
                 if self.broker is not None else None)
        return min(MAX_CAPACITY, limit) if type(limit) is int and limit > 0 else MAX_CAPACITY

    def _capacity_of(self, row):
        """cap1: the capacity a route runs at now: its saved number, else its login's automatic value (its start
        when none was learned), never above the bound."""
        if row["capacity"] is not None:
            return row["capacity"]
        with self._lock:
            state = self._capacity.get(capacity_group(self._login_key(row)))
            value = capacity_start(row["transport"]) if state is None else state["value"]
        return max(AUTOMATIC_START["capacity"], min(value, self._capacity_bound(row["transport"])))

    def _capacity_full(self, key, row):
        """cap1: a call found this login full (it waits in the line or is answered busy)."""
        if row["capacity"] is not None:
            return
        with self._lock:
            self._capacity_state(key, row)["full"] = True

    def _capacity_state(self, key, row):
        group = capacity_group(key)
        state = self._capacity.get(group)
        if state is None:
            state = self._capacity[group] = {"value": self._capacity_of(row), "clean": 0, "full": False}
        return state

    def _capacity_apply(self, key, row, verdict):
        """cap1: one call or job on this login ended inside its slot; the caller holds the owner's lock and frees the
        slot in the same step, after this (fix round 1 (1): no call is admitted between the end and the change).
        "refused": the automatic value drops to 1. "clean": counted only once the login was found full since the last
        change (fix round 1 (2)); a whole round of its slots (as many clean ends as the value) then raises it by one,
        up to the bound. Anything else: nothing. Returns (old, new, reason) for _capacity_changed, or None."""
        if row["capacity"] is not None or verdict is None:
            return None
        with self._lock:
            state = self._capacity_state(key, row)
            old = state["value"]
            if verdict == "refused":
                new, reason = AUTOMATIC_START["capacity"], RATE_REFUSED
            else:
                if not state["full"]:
                    return None
                state["clean"] += 1
                if not (state["clean"] >= old and old < self._capacity_bound(row["transport"])):
                    return None
                new, reason = old + 1, DEMAND_CLEAN_ROUND
            state.update(value=new, clean=0, full=False)
        return None if new == old else (old, new, reason)

    def _capacity_changed(self, key, row, change):
        """cap1: after the lock: the file, the row, and a wake for a call waiting when the value rose."""
        old, new, reason = change
        self._save_capacity()
        if self.operation_log is not None:
            try:
                self.operation_log.emit(level="INFO", event_type="cli_route.automatic_capacity",
                                        component="harness.native-cli",
                                        message="A CLI login's automatic capacity changed.",
                                        details={"login": capacity_group(key), "provider_id": PROVIDERS[row["transport"]],
                                                 "from": old, "to": new, "reason": reason})
            except Exception:
                pass
        if new > old:
            self.line.released()  # A waiting call can take the new slot now.

    def _installed(self, transport):
        return account_runtime_installed(self.root, transport)

    def snapshot(self):
        with self._lock:
            return {"routes": [dict(row) for row in self._rows], "status": self.route_statuses(),
                    "configuration_error": self.configuration_error,
                    "automatic_note": _automatic_note(self.automatic_migrated),
                    "reported_context": {row["id"]: reported_window(self.root, row) for row in self._rows},
                    "login_authority": "Use the existing local CLI sign-in controls; no credentials are copied."}

    def _login_key(self, row):
        return login_key(self.root, row)

    def configure(self, rows):
        rows = normalize_routes(rows, self.root)
        with self._lock:
            # Only a raise or cut of capacity is safe during a call, and that is when a long line needs it.
            capacity_only = _without_capacity(rows) == _without_capacity(self._rows)
            if self._stop.is_set() or (any(self._active.values()) and not capacity_only):
                raise ModelProviderError("capacity_exhausted", "Wait for active CLI requests before changing routes")
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.path.is_symlink() or self.path.parent.is_symlink():
                raise ValueError("Gateway configuration must not be linked")
            write_document(self.path, {"schema_version": ROUTES_SCHEMA_VERSION, "routes": rows})
            self.automatic_migrated = {}
            changed = {PROVIDERS[row["transport"]] for row in rows
                       if {k: v for k, v in row.items() if k != "capacity"} not in _without_capacity(self._rows)}
            # cap1: a login whose routes changed in any field (or went) starts again from its start value.
            gone = {capacity_group(self._login_key(row)) for row in self._rows + rows
                    if not (row in rows and row in self._rows)}
            # Fix round 1 (3): every one popped first (any() would stop at the first), then asked.
            forgot = [self._capacity.pop(group, None) for group in gone] != [None] * len(gone)
            self._rows = rows
            self.configuration_error = None
            if not capacity_only:
                self._adapters.clear()
        if forgot:
            self._save_capacity()
        from .model_route_cooling import clear
        for provider_id in changed:
            clear(provider_id)
        self.line.released()
        return self.snapshot()

    def note_tool_status(self, route_id, mode, reason=None):
        with self._lock:
            self._tool_status[route_id] = {"mode": mode, "reason": reason}

    def route_statuses(self):
        with self._lock:
            rows = []
            installed = {t: self.installed(t) for t in {r["transport"] for r in self._rows}}
            for saved in self._rows:
                row = dict(resolved(saved), capacity=self._capacity_of(saved))
                active = self._active.get(self._login_key(row), 0)
                # cap1: after a drop, calls already running finish in their slots; the count shows them until then,
                # so every slot is still accounted for (active + available = capacity).
                in_use, row["capacity"] = row["capacity"], max(row["capacity"], active)
                published = not self._stop.is_set() and installed[row["transport"]]
                resource_limit = (self.broker.budget.total.provider_slots_by_provider.get(PROVIDERS[row["transport"]], 0)
                                  if self.broker is not None else None)
                published = published and (resource_limit is None or resource_limit > 0)
                rows.append({"route_ref": PREFIX + row["id"], "provider_id": PROVIDERS[row["transport"]],
                    "model": effective_model(row), "display_name": _display_name(row), "status_kind": "portable_cli",
                    "state": "ready" if published else "unavailable", "published": published,
                    "cli_tools": self._tool_status.get(row["id"]),
                    "active_health": None, "worker_generation": None,
                    "queued_invocation_count": self.line.waiting(self._login_key(row)), "queueing_enabled": True,
                    "capacity": row["capacity"], "active_invocation_count": active,
                    # cap1: the automatic value in use, or None when the person saved a number.
                    "automatic_capacity": in_use if saved["capacity"] is None else None,
                    "available_capacity": max(0, row["capacity"] - active) if published else 0,
                    "context_tokens": row["context_tokens"], "account_access": "checked_on_request",
                    "global_resource_limit": resource_limit,
                    "capacity_state": "not_accepting" if not published else "saturated" if active >= row["capacity"] else "available",
                    # Second review S6: by the model the mark is kept under (a default route's adapter model).
                    **_login_notes(PROVIDERS[row["transport"]], effective_model(row))})
            return rows

    def configured_model_routes(self):
        from .endpoint_model_pool import POOL_ROLES
        return [{"route_ref": r["route_ref"], "provider_id": r["provider_id"], "model": r["model"],
                 "privacy": "remote_allowed", "transport": "portable_cli", "supported_roles": list(POOL_ROLES),
                 "capacity": r["capacity"], "context_tokens": r["context_tokens"]}
                for r in self.route_statuses() if r["published"]]

    def model_route_display_metadata(self):
        """Non-authoritative picker labels, separate from strict route contracts."""
        # Source315a: the level really sent. A route with none set sends the one default (Source314a), and said
        # nothing here, so the lead and the model picker saw a level only on routes that set one.
        from .native_cli_provider import sent_reasoning
        defaults = default_routes()
        with self._lock:
            return {PREFIX + row["id"]: {"reasoning_effort": sent_reasoning(row["reasoning_effort"] or None),
                    "capacity_group": "cli-" + hashlib.sha256(
                        "\0".join(self._login_key(row)).encode()).hexdigest()[:24],
                    "display_name": _display_name(row),
                    "built_in_default": row in defaults,
                    "context_budget_source": "cli_setting"}
                    for row in self._rows}

    def budget_preview(self, route_ref):
        with self._lock:
            row = next((r for r in self._rows if PREFIX + r["id"] == route_ref), None)
            if row is None:
                return None
            return cli_budget_preview(self.root, resolved(row))

    def primary_executor(self, adapter):
        """The harness owns model, effort and login. The gateway owns only the shared login's admission."""
        transport = next(key for key, value in PROVIDERS.items() if value == adapter.route.provider_id)
        row = {"id": "primary-" + transport, "transport": transport, "profile": "worker",
               "capacity": None, "model": adapter.route.model, "reasoning_effort": adapter.effort_sent,
               "context_tokens": adapter.context_tokens, "timeout_seconds": adapter.timeout_seconds}
        with self._lock:
            if self._stop.is_set() or not self.installed(transport):
                return None
            return _CliExecutor(self, row, adapter.bind_mediated(), self._login_key(row), primary=True)

    def executor(self, route_ref):
        with self._lock:
            row = next((r for r in self._rows if PREFIX + r["id"] == route_ref), None)
            if row is None or self._stop.is_set() or not self.installed(row["transport"]):
                raise LookupError("The exact portable CLI route is unavailable")
            adapter = self._adapters.get(row["id"])
            if adapter is None:
                adapter = self.factory(self.root, row, self.operation_log)
                _name_route(adapter, route_ref)
                self._adapters[row["id"]] = adapter
            return _CliExecutor(self, dict(row), adapter, self._login_key(row))

    def stop(self):
        self._stop.set()
        return {"cancellation_requested": True, "active_requests": sum(self._active.values())}


def _name_route(adapter, route_ref) -> None:
    """The configured route an adapter serves, so its call watch learns per login (model_call_record.route_identity),
    never across two logins of one CLI. Never fails the call."""
    try:
        adapter.route_ref = route_ref
    except Exception:
        pass


class _CliExecutor:
    native_tool_owner = False

    @property
    def host_only_exchange(self):
        return getattr(self.adapter, "host_only_exchange", False) is True

    def __init__(self, owner, row, adapter, key, *, primary=False):
        self.primary = primary
        self.owner, self.row, self.adapter, self.key = owner, row, adapter, key  # key: the owner's login_key
        self.route = adapter.route
        self.context_budget_source = 'cli_setting'

    @property
    def context_tokens(self):
        """Source276: the working size from the one resolver; the reported window is the ceiling (model_context_tokens)."""
        return resolved(self.row)["context_tokens"]

    @property
    def model_output_tokens(self):
        """Source276: the output limit the adapter's login reported, or None (reply sizing)."""
        return getattr(self.adapter, 'model_output_tokens', None)

    @property
    def model_context_tokens(self):
        # Source273: read live, so an executor held across calls sees a later report. A turn freezes what it uses in
        # its own snapshot (context_limits in the counted budget and the mediated runner).
        return getattr(self.adapter, 'model_context_tokens', None)

    @property
    def limits_scope(self):  # Source273: learned windows per login.
        return getattr(self.adapter, 'limits_scope', None)

    def execute(self, request, *, cancellation=None, **kwargs):
        return self._invoke(self.adapter.execute, request, cancellation=cancellation, **kwargs)

    def run_job(self, job, *, cancellation=None):  # (_network_up is below the class.)
        """Phase 2: an own-tools job (job(adapter, cancellation)) on this route's login, under the same line, capacity
        slot and network-outage wait as a call."""
        def ran(_request, *, cancellation=None):
            # Source327a (item 13): the job's end is told to the cooling record, as a call's end is (note_job says
            # which ends count). Timed from here, inside the route's slot: the wait for the slot is not the job.
            import time
            from .model_route_cooling import note_job
            started_at = time.time()
            outcome = job(self.adapter, cancellation)
            route = getattr(self, "route", None)
            note_job(getattr(route, "provider_id", None), outcome, started_at=started_at,
                     network_up=lambda: _network_up(getattr(route, "endpoint_origin", None)),
                     model=getattr(route, "model", None))  # Source332a review F2: a one-model limit holds it.
            return outcome
        return self._invoke(ran, None, cancellation=cancellation)

    def bind_review_contract(self, contract):
        binder = getattr(self.adapter, "bind_review_contract", None)
        if callable(binder):
            return _CliExecutor(self.owner, self.row, binder(contract), self.key)
        if self.row["transport"] in {"codex_cli", "grok_cli"}:
            raise ModelProviderError("review_contract_unavailable", "This CLI route cannot enforce the requested review format")
        return self

    @property
    def reasoning_effort(self):
        return getattr(self.adapter, "reasoning_effort", getattr(self.adapter, "_reasoning_effort", None))

    @property
    def last_answering_model(self):  # Source315a: for labels, before this call has an answer.
        return getattr(self.adapter, "last_answering_model", None)

    @property
    def process_group_recovery_supported(self):
        return self.adapter.process_group_recovery_supported

    def execute_with_process_observer(self, request, **kwargs):
        return self._invoke(self.adapter.execute_with_process_observer, request, **kwargs)

    def _invoke(self, call, request, *, cancellation=None, **kwargs):
        from .backup_order import ended_by, login_wait
        from .host_network_wait import call_through_outage
        # Source333a: the backup order's wait entry chose this login while it is held: the call waits on this line
        # (its budget clock held) until the login is back, Stop, the lease or the wait's end. Second review B4: only
        # the call the wait is for, and only one Stop can end (the line sends a call with no signal at once).
        wait = None if cancellation is None else login_wait(getattr(self.route, "provider_id", None),
                                                            getattr(self.route, "model", None))
        try:
            # Source253: a call that failed before anything arrived while the host's network is down waits for the
            # network and goes again here, after leaving its slot, instead of failing over to another route.
            return call_through_outage(lambda: self.owner.line.attempt(self.key, cancellation=cancellation,
                stop=self.owner._stop, busy=ModelRouteBusy,
                ready=None if wait is None else wait.ready, cooldown_left=None if wait is None else wait.left,
                call_timeout_seconds=resolved(self.row)["timeout_seconds"],
                call=lambda entered: self._enter(entered, call, request, cancellation, kwargs)),
                provider_id=getattr(self.route, "provider_id", None), origin=getattr(self.route, "endpoint_origin", None),
                cancellation=cancellation, stop=self.owner._stop)
        except BaseException as error:
            if wait is not None:
                wait.end(ended_by(error))  # B6: its true reason; a wait that already ended keeps its first.
            raise

    def _enter(self, entered, call, request, cancellation, kwargs):
        key = self.key
        with self.owner._lock:
            if self.owner._stop.is_set():
                raise ModelProviderError("provider_cancelled", "Gateway CLI routes are stopping")
            if self.primary:
                current = next((r for r in self.owner._rows if self.owner._login_key(r) == key), self.row)
            else:
                current = next((r for r in self.owner._rows if r["id"] == self.row["id"]), None)
                if current is None or _without_capacity([current]) != _without_capacity([self.row]):
                    raise ModelProviderError("model_configuration_changed", "CLI route changed after selection")
            # cap1: the owner's capacity in use (a stand-in owner without one: the row's own value, as before).
            automatic = getattr(self.owner, "_capacity_of", None)
            capacity = resolved(current)["capacity"] if automatic is None else automatic(current)
            if self.owner._active.get(key, 0) >= capacity:
                if automatic is not None:
                    self.owner._capacity_full(key, current)
                raise ModelRouteBusy("This CLI login is at capacity")
            self.owner._active[key] = self.owner._active.get(key, 0) + 1
        entered()
        verdict = None
        try:
            result = call(request, cancellation=CombinedCancellationSignal(cancellation, self.owner._stop), **kwargs)
            verdict = capacity_verdict(result=result)
            return result
        except BaseException as error:
            verdict = capacity_verdict(error=error)
            raise
        finally:
            change = None
            with self.owner._lock:
                # Fix round 1 (1): this login's own call's verdict first, then its slot back, in one locked step.
                if automatic is not None:
                    try:
                        change = self.owner._capacity_apply(key, current, verdict)
                    except Exception:
                        change = None  # Never fails the call.
                self.owner._active[key] -= 1
            if change is not None:
                try:
                    self.owner._capacity_changed(key, current, change)
                except Exception:
                    pass
            self.owner.line.released()


def _network_up(origin):
    """Source327a (item 13, review F3): AR's own network check for a route's remote host (host_network_wait: one
    connection opened and closed, a few seconds at most). True: the host's network is up. False: it is down. None:
    it cannot be asked (a route with no remote host to probe, or the check itself failed)."""
    try:
        from .host_network_wait import reachable, remote_host
        host = remote_host(origin)
        return None if host is None else bool(reachable(host))
    except Exception:
        return None
