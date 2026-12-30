"""Explicit portable CLI model routes using the existing adapter/process owners."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

from . import account_model_pool as pool
from .native_cli_model_catalog import MAX_CATALOG_BYTES, validate_catalog_rows
from .native_cli_model_catalog_store import NativeCliModelCatalogStore
from .bounded_json import read_bounded_json
from .model_cancellation import CombinedCancellationSignal, HostShutdownSignal
from .model_provider import ModelProviderError, ModelRouteBusy
from .native_cli_runtime import CLI_NAMES, NativeCliRuntimeStore, write_document
from .route_call_line import RouteCallLine
from .claude_sdk_runtime import ClaudeSdkRuntimeStore, CodexSdkRuntimeStore

TRANSPORTS = {
    "codex_cli": "cli.codex",
    "grok_cli": "cli.grok",
    "claude_agent_sdk": "cli.claude",
    "antigravity_cli": "cli.antigravity",
}
PROVIDERS = {
    "codex_cli": "openai.codex-cli",
    "grok_cli": "xai.grok-cli",
    "claude_agent_sdk": "anthropic.claude-sdk",
    "antigravity_cli": "google.antigravity-cli",
}
PREFIX = "model-route:cli/"
_MASTER_CALL = ContextVar("account_master_chat", default=None)
MASTER_WAIT = "Waiting for the master chat to finish; one slot on this sign-in is reserved for it."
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
# W19.5 (Shard 4 H1): a CLI admission re-reads the pool (catalog stats, the graph's selections, paused requests) at
# most this often; every change made through this owner clears _signature, so it is read again at once.
POOL_REFRESH_SECONDS = 1.0
# W19.5: an unchanged access observation's time is saved at most this often (the time is shown, never expires).
ACCESS_TIME_SAVE_NS = 600 * 10**9
# cap1: the reason tokens of the automatic capacity's log row.
RATE_REFUSED, DEMAND_CLEAN_ROUND = "rate_refused", "demand_clean_round"
_ENDED_CAPSULES = frozenset({"completed", "failed", "cancelled", "archived"})  # agent_graph_contracts' ended states.


def effective_model(row):
    """Source229: the model the route's adapter runs. AR runs Sonnet for a Claude configured-default; the Codex and
    Grok defaults are their CLIs' own settings, unknown here, so they stay configured-default."""
    if row["transport"] == "claude_agent_sdk" and row["model"] == "configured-default":
        return "sonnet"
    return row["model"]


def _display_name(row, metadata=None):
    provider = {
        "codex_cli": "Codex",
        "grok_cli": "Grok",
        "claude_agent_sdk": "Claude",
        "antigravity_cli": "Antigravity",
    }[row["transport"]]
    model = (metadata or {}).get("catalog_name") or effective_model(row)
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
        executable = component / "components" / TRANSPORTS[transport] / "bin" / CLI_NAMES[TRANSPORTS[transport]]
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


def _login_notes(provider_id, model=None, alias=None):
    """Source332a: why a CLI login (or its route's model, review F2) is held and until when, and its limit facts
    (Claude's), in plain words. `model` is the name calls are sent with, which a mark is kept under; `alias` is the
    short name a harness adapter may send instead."""
    try:
        from .account_facts import note
        from .model_route_cooling import held_note
        held = held_note(provider_id, model)
        if held is None and alias not in (None, model):
            held = held_note(provider_id, alias)
        found = {"held_note": held, "account_note": note(provider_id)}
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
                 "claude_agent_sdk": "https://claude.ai/agent-sdk",
                 "antigravity_cli": "https://antigravity.google/cli"}
    model = effective_model(row)
    route = ModelRoute(PROVIDERS[transport], endpoints[transport], model, "remote_allowed", native_cli=True)
    home = login_home(state_root, row)
    report = {}
    if transport == "claude_agent_sdk":
        report = reported_limits(state_root, limits_key(transport, home, model)) or {}
    elif transport == "antigravity_cli":
        home = home / "home" / ".gemini" / "antigravity-cli"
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


def _known_transports_marker(document):
    """Saved known-transports list, or None when the file predates that marker."""
    if not isinstance(document, dict) or "known_transports" not in document:
        return None
    known = document["known_transports"]
    if not isinstance(known, list) or any(not isinstance(item, str) or not item or item != item.strip() for item in known):
        raise ValueError("Saved CLI routes have an unknown shape")
    return known


def saved_routes(document):
    """Source276: (rows, {route id: fields read as automatic}) from either saved shape. Version 2 keeps null as
    automatic. A bare list (before Source276) can't tell a typed number from the default every row was given, so a
    field still equal to its old default reads as automatic: no automatic value starts below that default, and typing
    the number again keeps it fixed (auditor 214822). Nothing is rewritten here; saving writes version 2."""
    if isinstance(document, dict):
        keys = set(document)
        if "known_transports" in keys:
            _known_transports_marker(document)
            keys.remove("known_transports")
        if keys != {"schema_version", "routes"} or document["schema_version"] != ROUTES_SCHEMA_VERSION:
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


def normalize_routes(value, state_root, *, clamp=False, maximum=MAX_ROUTES):
    """Validate saved routes. Rows sharing one login must agree on capacity: refuse that
    when saving, but when loading (clamp) run them all at the lowest so no route is lost."""
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f"CLI routes must be a list of at most {maximum} entries")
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
            for name, transport in (("codex", "codex_cli"), ("grok", "grok_cli"), ("claude", "claude_agent_sdk"),
                                    ("antigravity", "antigravity_cli"))]


def _with_pre_antigravity_default(saved, document):
    """In-memory only: append the built-in antigravity row to saves that predate antigravity_cli."""
    if not isinstance(saved, list) or _known_transports_marker(document) is not None:
        return saved
    if any(isinstance(row, dict) and row.get("transport") == "antigravity_cli" for row in saved):
        return saved
    taken = {row.get("id") for row in saved if isinstance(row, dict)}
    if "antigravity" in taken:
        return saved
    default = next((dict(row) for row in default_routes()
                    if row["id"] == "antigravity" and row["transport"] == "antigravity_cli"), None)
    if default is None:
        return saved
    return [*saved, default]


def portable_adapter(state_root, row, operation_log=None):
    """Share official auth only; gateway workspaces have no native AR tools."""
    from .harness_bootstrap import _cli_environment, _native_mcp_executable, _write_grok_project_mcp
    from .codex_sdk_provider import CodexSdkModelAdapter
    from .native_cli_provider import AntigravityCliModelAdapter, GrokCliModelAdapter, sent_reasoning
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
        cls = (CodexSdkModelAdapter if transport == "codex_cli"
               else AntigravityCliModelAdapter if transport == "antigravity_cli"
               else GrokCliModelAdapter)
        component = Path(os.environ.get("AR_COMPONENT_ROOT") or state_root / "components/runtime")
        executable = component / "components" / TRANSPORTS[transport] / "bin" / CLI_NAMES[TRANSPORTS[transport]]
        mcp = None if transport == "antigravity_cli" else _native_mcp_executable()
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
        self._active_calls = {}
        self._model_active = {}
        self._reserved_models = {}
        self._running_master_models = {}
        self._running_rows = {}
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
        self.catalog = NativeCliModelCatalogStore(self.root)
        self._prefs = pool.preferences({})
        self._signature = None
        self._refreshed_at = 0.0  # time.monotonic() of the last _refresh_pool
        self._metadata, self._generated, self._accounts = {}, {}, {}
        self._login_epochs = {}
        self._last_call = {}
        self._access_at = {}
        self._access_saved = {}  # key -> (state, at_ns) as last written to the access file
        self._access_path = self.root / "gateway/cli-model-access.json"
        try:
            if self.path.exists():
                document = read_bounded_json(self.path, max_bytes=128 * 1024)
                if isinstance(document, dict) and document.get("schema_version") == 3:
                    keys = set(document)
                    if "known_transports" in keys:
                        _known_transports_marker(document)
                        keys.remove("known_transports")
                    if keys != {"schema_version", "routes", "pool"}:
                        raise ValueError("Invalid account pool configuration")
                    self._prefs = pool.preferences(document["pool"])
                    for changes in self._prefs["edits"].values():
                        normalize_routes([dict(default_routes()[0], **changes)], self.root)
                    saved, migrated = document["routes"], {}
                else:
                    saved, migrated = saved_routes(document)
                saved = _with_pre_antigravity_default(saved, document)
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
            self._prefs = pool.preferences({})
            self.configuration_error = "Saved gateway CLI routes are invalid. Save corrected routes; the existing file has not been overwritten."

        self._manual = self._rows
        self._invalid = self.configuration_error is not None and not self._rows
        self._all = self._rows
        self._legacy_refs = {}
        self._profiles = []
        self._primary = None
        self.selection_refs = None
        self._selection_path = self.root / "gateway/selected-cli-models.json"
        self._pause_path = self.root / "gateway/paused-cli-models.json"
        self._records_loaded = False
        self.pause_finished = lambda capsule, request: False
        self._last_catalog = {}
        self._model_aliases = {}
        self._master_turns = {}
        self._master_active = {}
        self._master_accounts = set()
        self._waits = {}
        self._released_to_waiter = {}
        self._catalog_paths = [self.root / "component-updates/runtimes" / component / name
                               for component in (*TRANSPORTS.values(), "cli.codex-sdk")
                               for name in ("active.json", "model-catalog.json")]

    def _load_pool_records(self):
        """Load access observations and continuation pins under the pool lock on first use."""
        if self._records_loaded:
            return
        try:
            if self._access_path.is_symlink() or self._access_path.parent.is_symlink():
                raise ValueError("Account access observations must not be linked")
            access = read_bounded_json(self._access_path, max_bytes=128 * 1024)
            self._access = {}
            for key, observation in access.items():
                if not re.fullmatch(r"cli-[0-9a-f]{24}/[0-9a-f]{64}", key):
                    continue
                state = observation.get("state") if isinstance(observation, dict) else observation
                if state in ("call succeeded", "access refused"):
                    self._access[key] = state
                    if isinstance(observation, dict) and type(observation.get("at_ns")) is int:
                        self._access_at[key] = observation["at_ns"]
                    self._access_saved[key] = (state, self._access_at.get(key, 0))
        except (OSError, ValueError, TypeError, AttributeError):
            self._access = {}
            self._access_saved = {}
        try:
            retained = read_bounded_json(self._selection_path, max_bytes=1024 * 1024)
            self._retained = {ref: (normalize_routes([record["row"]], self.root)[0], record["model"])
                              for ref, record in retained.items() if isinstance(record["model"], str)}
        except (OSError, TypeError, KeyError, AttributeError, ValueError):
            self._retained = {}
        try:
            paused = read_bounded_json(self._pause_path, max_bytes=128 * 1024)
            self._paused = {key: item for key, item in paused.items() if isinstance(item, list)
                            and len(item) == 3 and all(isinstance(v, str) for v in item)}
        except (OSError, AttributeError, ValueError):
            self._paused = {}
        self._records_loaded = True

    @contextmanager
    def master_turn(self, provider, capsule_id):
        # Hold the reservation between the master's tool calls as well as during model execution.
        if isinstance(provider, _CliExecutor):
            key = provider.key
        else:
            transport = next((t for t, p in PROVIDERS.items() if p == getattr(getattr(provider, "route", None), "provider_id", None)), None)
            key = self._login_key({"transport": transport, "profile": getattr(provider, "harness_profile", "worker")}) if transport else None
        if key is None:
            yield
            return
        turn = object()
        with self._lock:
            if isinstance(provider, _CliExecutor):
                ref, model = provider.activity_route_ref, provider.model_key
            else:
                self._refresh_pool()
                profile = getattr(provider, "harness_profile", "worker")
                details = self._model_details({"transport": transport, "profile": profile, "model": provider.route.model})
                ref = PREFIX + details["route_id"] if details.get("listed") or details.get("primary") else "model-route:" + profile
                model = details["model_key"]
            self._active_calls[turn] = {"route_ref": ref, "model": model, "owner": capsule_id, "purpose": "chat reply"}
            model_slot = (key, model.casefold())
            self._reserved_models[turn] = model_slot
            self._master_turns[key] = self._master_turns.get(key, 0) + 1
        token = _MASTER_CALL.set((self, key, capsule_id, model_slot))
        try:
            yield
        finally:
            _MASTER_CALL.reset(token)
            with self._lock:
                self._active_calls.pop(turn)
                self._reserved_models.pop(turn)
                self._master_turns[key] -= 1
                if not self._master_turns[key]:
                    del self._master_turns[key]
                    next_job = next((token for token, job in self._waits.items() if job["key"] == key), None)
                    if next_job is not None:
                        self._released_to_waiter[key] = next_job
            self.line.released()

    def is_master_call(self, executor, caller):
        return (_MASTER_CALL.get() or ())[:3] == (self, executor.key, caller or executor.caller)

    def _occupied_model_slots(self, access_key, slot):
        reserved = sum(model == slot for model in self._reserved_models.values())
        return self._model_active.get(access_key, 0) + max(0, reserved - self._running_master_models.get(slot, 0))

    def sync_selections(self):
        with self._lock:
            self._refresh_pool()

    def startup_transports(self):
        """Warm each distinct software release once, with the selected account first."""
        with self._lock:
            self._refresh_pool()
            rows = ([self._primary] if self._primary else []) + self._profiles + self._rows
            return tuple(dict.fromkeys(r["transport"] for r in rows))

    def bind_conversations(self, fabric):
        from .model_route_switching import request_finished
        # An ended capsule sends no new requests (a paused one is kept by _paused), so its saved choice must not keep
        # a model the account no longer lists in everyone's pool.
        self.selection_refs = lambda: {c.capsule_id: c.model_route_ref for c in fabric.agent_graph.snapshot().capsules
                                       if c.model_route_ref and getattr(c, "status", None) not in _ENDED_CAPSULES}
        self.pause_finished = lambda capsule, request: request_finished(fabric, capsule, request)

    def remember_pause(self, capsule, request, executor):
        if not isinstance(executor, _CliExecutor) or not capsule.model_route_ref:
            return
        with self._lock:
            self._load_pool_records()
            token = json.dumps([capsule.capsule_id, request])
            self._paused[token] = [capsule.capsule_id, request, capsule.model_route_ref]
            write_document(self._pause_path, self._paused)
            self._retained[capsule.model_route_ref] = (executor.row, executor.route.model)
            self._signature = None
            self._refresh_pool()
            self._save_retained()

    def _save_retained(self):
        write_document(self._selection_path, {ref: {"row": row, "model": model}
                                              for ref, (row, model) in self._retained.items()}, max_bytes=1024 * 1024)

    def _use_complete_catalog(self, transport, info):
        path = self.root / "gateway" / ("catalog-" + transport + ".json")
        if transport not in self._last_catalog:
            try:
                self._last_catalog[transport] = validate_catalog_rows(read_bounded_json(path, max_bytes=MAX_CATALOG_BYTES))
            except (OSError, ValueError):
                self._last_catalog[transport] = []
        earlier = self._last_catalog[transport]
        if info.get("status") in {"available", "stale"} and info.get("models") and not info.get("partial"):
            if earlier != info["models"]:
                try:
                    write_document(path, info["models"], max_bytes=MAX_CATALOG_BYTES)
                except (OSError, ValueError):
                    pass  # Keep the verified list usable in this process if the cache is unwritable.
                self._last_catalog[transport] = info["models"]
        elif earlier:
            info.update(status="stale", models=earlier)
        elif info.get("partial"):
            info.update(status="unavailable", models=[])

    def _refresh_pool(self):
        # The updater atomically replaces these files. Never start a CLI from a pool read.
        self._load_pool_records()
        stamp = []
        for path in self._catalog_paths:
            try:
                st = path.lstat()
                stamp.append((st.st_ino, st.st_mtime_ns, st.st_size))
            except OSError:
                stamp.append(None)
        selections = (self.selection_refs() if self.selection_refs is not None else
                      {ref: ref for ref in self._retained if ref.startswith(PREFIX)})
        if self._paused:
            pending = {token: (cid, rid, ref) for token, (cid, rid, ref) in self._paused.items()
                       if not self.pause_finished(cid, rid)}
            if len(self._paused) != len(pending):
                self._paused = pending
                write_document(self._pause_path, pending)
            selections.update({token: ref for token, (_, _, ref) in pending.items()})
        stamp.append((tuple(sorted(selections.items())), self._primary))
        if stamp == self._signature:
            self._refreshed_at = time.monotonic()
            return
        catalog = {} if self._invalid else self.catalog.snapshot()
        for path, info in zip(self._catalog_paths, stamp):
            if info is not None and path.name == "model-catalog.json":
                transport = "codex_cli" if path.parent.name == "cli.codex-sdk" else next(
                    key for key, component in TRANSPORTS.items() if component == path.parent.name)
                if transport in catalog:
                    catalog[transport]["catalog_present"] = True
        for transport, info in catalog.items():
            self._use_complete_catalog(transport, info)
        self._model_aliases = {t: pool.model_aliases(t, info.get("models", [])) for t, info in catalog.items()}
        all_rows, metadata, generated, accounts = pool.project(
            self._manual, catalog, self._prefs, default_routes(), self._login_key, self._profiles, self._primary)
        aliases = {PREFIX + alias: PREFIX + identity for identity, meta in metadata.items()
                   for alias in [*meta["aliases"], meta.get("legacy_id")] if alias and alias != identity}
        self._keep_selected_models(all_rows, metadata, generated, accounts, aliases, selections)
        old = {r["id"]: r for r in self._rows}
        self._rows = [r for r in all_rows if metadata[r["id"]]["enabled"]]
        self._adapters = {r["id"]: self._adapters[r["id"]] for r in self._rows
                          if r["id"] in self._adapters and old.get(r["id"]) == r and
                          self._metadata[r["id"]]["model_key"] == metadata[r["id"]]["model_key"]}
        self._all, self._metadata, self._generated, self._accounts = all_rows, metadata, generated, accounts
        self._legacy_refs = aliases
        self._signature = stamp
        self._refreshed_at = time.monotonic()

    def _refresh_pool_if_due(self):
        """W19.5 (Shard 4 H1): the pool read a waiting CLI call's retry needs. It retries on every release and every
        0.25 s, so it re-reads only when nothing was read yet, a change here cleared _signature, or the last read is
        POOL_REFRESH_SECONDS old. A call's first try, and every other entry point (status, selection, executors), still
        reads every time, so a slot just reserved for the master chat is never given to a new call."""
        if self._signature is None or time.monotonic() - self._refreshed_at >= POOL_REFRESH_SECONDS:
            self._refresh_pool()

    def _keep_selected_models(self, all_rows, metadata, generated, accounts, aliases, selections):
        selected = {ref for ref in selections.values() if ref and ref.startswith(PREFIX)}
        retained = {}
        by_id = {r["id"]: r for r in all_rows}
        for ref in selected | ({"model-route:worker"} if self._primary else set()):
            primary = ref == "model-route:worker"
            identity = (next((i for i, m in metadata.items() if m["primary"]), None) if primary
                        else aliases.get(ref, ref).removeprefix(PREFIX))
            previous = self._retained.get(ref)
            changed_alias = (not primary and previous and identity in by_id and
                             previous[1].casefold() != metadata[identity]["model_key"] and ref in aliases)
            if identity in by_id and not changed_alias:
                retained[ref] = (by_id[identity], metadata[identity].get("wire_model", metadata[identity]["model_key"]))
                continue
            if previous is None:
                old_id = self._legacy_refs.get(ref, ref).removeprefix(PREFIX)
                previous = next(((r, self._metadata[old_id].get("wire_model", self._metadata[old_id]["model_key"])) for r in self._all
                                 if r["id"] == old_id and old_id in self._metadata), None)
            if not previous and primary and self._last_catalog.get(self._primary["transport"]):
                # The connection may have been selected before this installation ever had a pool.
                name = self._primary["model"]
                row = next(r for r in default_routes() if r["transport"] == self._primary["transport"])
                row = dict(row, **self._primary, id=pool.generated_id(row["transport"], name.casefold()))
                previous = (row, name)
            if not previous:
                continue
            row, model = previous
            if primary and (self._login_key(row) != self._login_key(self._primary) or
                            self._primary["model"].casefold() not in {row["model"].casefold(), model.casefold()}):
                continue
            identity = row["id"]
            if not primary:
                aliases[ref] = PREFIX + identity
            if identity not in by_id:
                account = row["transport"] + ("/reviewer" if self._login_key(row) !=
                          self._login_key(dict(row, profile="worker")) else "")
                setting = pool.generated_id(row["transport"], model.casefold()) + ("-reviewer" if "/" in account else "")
                meta = {"route_id": identity, "account": account, "setting_id": setting, "model_key": model.casefold(), "wire_model": model,
                        # The reviewer sign-in's account is absent once no saved row or preference uses it.
                        "shared_sign_in": accounts.get(account, {}).get("shared_sign_in") or
                        f"These models share one {pool.NAMES.get(row['transport'], row['transport'])} sign-in.",
                        "recommended": False, "listed": False,
                        "primary": primary, "model_slots": self._prefs["slots"].get(setting),
                        "enabled": setting not in self._prefs["disabled"], "aliases": [],
                        "list_note": f"no longer listed by {pool.NAMES[row['transport']]}"}
                metadata[identity] = meta
                row = dict(row, model=model, capacity=self._prefs["capacities"].get(account, row["capacity"]))
                if primary:
                    row["reasoning_effort"] = self._primary["reasoning_effort"]
                generated[identity] = dict(row)
                row = dict(row, **self._prefs["edits"].get(setting, {}))
                all_rows.append(row)
                by_id[identity] = row
            retained[ref] = (row, model)
        for identity, meta in metadata.items():
            meta["primary"] |= aliases.get(selections.get("rocko"), selections.get("rocko")) == PREFIX + identity
            if meta["primary"]:
                meta["enabled"] = True
                if not self._prefs["automatic"].get(meta["account"], True):
                    meta["list_note"] = f"no longer listed by {pool.NAMES[by_id[identity]['transport']]}"
        master_ref = selections.get("rocko")
        self._master_accounts = {self._login_key(by_id[i]) for i, meta in metadata.items() if meta["primary"] and
                                 (not master_ref or master_ref == "model-route:worker" or
                                  aliases.get(master_ref, master_ref) == PREFIX + i)}
        if self._primary and (not master_ref or master_ref == "model-route:worker"):
            self._master_accounts.add(self._login_key(self._primary))
        elif master_ref and master_ref.startswith(PREFIX) and not self._master_accounts:
            legacy = self._legacy_default_row(master_ref, metadata, aliases)
            if legacy is not None:
                self._master_accounts.add(self._login_key(legacy))
        if retained != self._retained:
            self._retained = retained
            self._save_retained()

    def _access_key(self, row, model_key=None):
        model = model_key or effective_model(row)
        return capacity_group(self._login_key(row)) + "/" + hashlib.sha256(model.casefold().encode()).hexdigest()

    def _model_details(self, row):
        model = effective_model(row)
        model = self._model_aliases.get(row["transport"], {}).get(model.casefold(), model)
        key = self._login_key(row)
        for candidate in self._all:
            details = self._metadata[candidate["id"]]
            if model.casefold() in (effective_model(candidate).casefold(), details["model_key"].casefold()) and self._login_key(candidate) == key:
                return details
        suffix = "-reviewer" if key != self._login_key(dict(row, profile="worker")) else ""
        setting = pool.generated_id(row["transport"], model.casefold()) + suffix
        return {"model_key": model.casefold(), "enabled": setting not in self._prefs["disabled"],
                "model_slots": self._prefs["slots"].get(setting)}

    def _record_access(self, key, outcome):
        if outcome is None:
            return
        with self._lock:
            now = time.time_ns()
            self._access[key] = outcome
            self._access_at[key] = now
            # W19.5 (Shard 4 H1): this runs under the pool lock at every call's end, so the file (temp file, fsync,
            # rename) is rewritten only when what it says changes, or an unchanged observation's saved time is
            # ACCESS_TIME_SAVE_NS old. The time in memory (shown on status) is always the latest.
            saved = self._access_saved.get(key)
            changed = saved is None or saved[0] != outcome or now - saved[1] >= ACCESS_TIME_SAVE_NS
            if len(self._access) > 768:
                current = {self._access_key(r, self._metadata[r["id"]]["model_key"]) for r in self._all}
                self._access = {k: v for k, v in self._access.items() if k in current or k == key}
                self._access_at = {k: v for k, v in self._access_at.items() if k in self._access}
                changed = True
            if not changed:
                return
            try:
                self._access_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if not self._access_path.parent.is_symlink() and not self._access_path.is_symlink():
                    self._save_access()
            except (OSError, ValueError):
                pass  # The call already completed. Keep the observation for this process.

    def _save_access(self):
        write_document(self._access_path, {key: {"state": state, "at_ns": self._access_at[key]}
            if key in self._access_at else state for key, state in self._access.items()})
        self._access_saved = {key: (state, self._access_at.get(key, 0)) for key, state in self._access.items()}

    def signed_in(self, transport, profile):
        """Guided sign-in may replace an account. Start new access observations for that login only."""
        row = {"transport": transport, "profile": profile}
        key = self._login_key(row)
        with self._lock:
            self._load_pool_records()
            self._login_epochs[key] = self._login_epochs.get(key, 0) + 1
            prefix = capacity_group(key) + "/"
            self._access = {k: v for k, v in self._access.items() if not k.startswith(prefix)}
            self._access_at = {k: v for k, v in self._access_at.items() if not k.startswith(prefix)}
            self._last_call = {k: v for k, v in self._last_call.items() if not k.startswith(prefix)}
            if self._access_path.exists():
                self._save_access()
            if not self._invalid and profile == "reviewer" and key != self._login_key(dict(row, profile="worker")):
                prefs = pool.preferences(self._prefs)
                prefs["automatic"].setdefault(transport + "/reviewer", True)
                self._save_pool(self._manual, prefs)
        provider_id = PROVIDERS.get(transport)
        if provider_id:
            from .model_route_cooling import clear
            clear(provider_id)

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
        """Return the saved capacity or the login's bounded automatic capacity.

        Automatic capacity uses the learned value or its starting value, with a floor of two up to the bound
        while the master chat is pinned to the login.
        """
        if row["capacity"] is not None:
            return row["capacity"]
        bound = self._capacity_bound(row["transport"])
        with self._lock:
            key = self._login_key(row)
            value = self._capacity_learned(row)
            master = key in self._master_accounts
        value = max(AUTOMATIC_START["capacity"], min(value, bound))
        # CLI10: a login the master chat is pinned to keeps one slot for it, so an automatic 1 (a copied login's
        # start, or after a refusal) would leave background work waiting forever while the chat is idle. Floor it at
        # 2 (never above the bound) only while pinned; the learned value itself is left as it is, so it applies
        # again once the master moves off this login. A saved number is never floored.
        return max(value, min(2, bound)) if master else value

    def _capacity_learned(self, row):
        """CLI10: the login's learned automatic value (its start when none was learned), with no bound or floor."""
        with self._lock:
            state = self._capacity.get(capacity_group(self._login_key(row)))
            return capacity_start(row["transport"]) if state is None else state["value"]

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
            # CLI10: the learned value within the bound, never the master floor (that is not learned).
            value = max(AUTOMATIC_START["capacity"], min(self._capacity_learned(row), self._capacity_bound(row["transport"])))
            state = self._capacity[group] = {"value": value, "clean": 0, "full": False}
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

    def active_calls(self, route_ref=None):
        with self._lock:
            return [dict(call) for call in self._active_calls.values()
                    if route_ref is None or call["route_ref"] == route_ref]

    def _list_version(self):
        return hashlib.sha256(json.dumps(self._rows, sort_keys=True).encode()).hexdigest()

    def snapshot(self):
        with self._lock:
            self._refresh_pool()
            note = _automatic_note(self.automatic_migrated)
            if self._generated or self._prefs["automatic"]:
                choices = ", ".join(f"{account}: {'on' if info['automatic'] else 'off'}"
                                    for account, info in self._accounts.items())
                note = " ".join(filter(None, (note, f"{pool.PREFERENCE_LABEL} ({choices}). "
                    "Ask Rocko to turn this setting on or off for an account. Remove a listed model to disable it.")))
            return {"list_version": self._list_version(), "accounts": {key: dict(value) for key, value in self._accounts.items()},
                    "settings_requests": [
                        {"action": "configure", "confirmed": True, "account": "<account>", "automatic": False},
                        {"action": "configure", "confirmed": True, "route_id": "<id>", "enabled": True},
                        {"action": "configure", "confirmed": True, "account": "<account>", "capacity": 2},
                        {"action": "configure", "confirmed": True, "route_id": "<id>", "model_slots": 1},
                        {"action": "configure", "confirmed": True, "route_id": "<id>", "changes": {"reasoning_effort": "high"}}],
                    "routes": [dict(row) for row in self._rows], "status": self.route_statuses(),
                    "active_calls": self.active_calls(),
                    "configuration_error": self.configuration_error,
                    "automatic_note": note,
                    "reported_context": {r["id"]: reported_window(self.root, dict(r, model=self._metadata[r["id"]]["model_key"]))
                                         for r in self._rows},
                    "login_authority": "Use the existing local CLI sign-in controls; no credentials are copied."}

    def _login_key(self, row):
        return login_key(self.root, row)

    def settings_page(self, after, full):
        if not isinstance(after, str) or len(after) > 64:
            raise ValueError("after must be a route ID from the previous page")
        with self._lock:
            indexed = {r["id"]: r for r in self._all}
            rows = []
            for r in full["status"]:
                identity = r["route_ref"].removeprefix(PREFIX)
                if identity > after and identity in indexed:
                    rows.append(dict(indexed[identity], **{k: r[k] for k in
                        ("account", "account_access", "account_access_at_ns", "cli_tools", "last_call", "list_note", "recommended", "enabled", "model_slots")},
                        reasoning_efforts=list(self._metadata.get(identity, {}).get("reasoning_efforts") or ())))
            rows.sort(key=lambda r: r["id"])
            return {"accounts": full["accounts"], "settings_requests": full["settings_requests"], "models": rows[:8],
                    "total_models": len(indexed), "shown": len(rows[:8]), "page_tool": "server.cli",
                    "next_after": rows[7]["id"] if len(rows) > 8 else None}

    def configure_setting(self, payload):
        with self._lock:
            self._refresh_pool()
            prefs = pool.preferences(self._prefs)
            if "list_version" in payload:
                if payload["list_version"] != self._list_version():
                    raise ValueError("The model list changed, review and save again.")
                payload = {k: v for k, v in payload.items() if k != "list_version"}
            fields = set(payload)
            account = payload.get("account")
            if fields == {"route_id", "changes"} and payload["route_id"] in self._metadata:
                identity = payload["route_id"]
                changes = payload["changes"]
                if not isinstance(changes, dict) or not changes or set(changes) - {"reasoning_effort", "context_tokens", "timeout_seconds"}:
                    raise ValueError("changes accepts reasoning_effort, context_tokens and timeout_seconds")
                row = next(r for r in self._all if r["id"] == identity)
                if changes.get("reasoning_effort", row["reasoning_effort"]) != row["reasoning_effort"]:
                    self._check_effort(identity, changes["reasoning_effort"])
                updated = normalize_routes([dict(row, **changes)], self.root)[0]
                manual = self._manual
                if identity in self._generated:
                    setting_id = self._metadata[identity]["setting_id"]
                    prefs["edits"][setting_id] = {**prefs["edits"].get(setting_id, {}), **changes}
                else:
                    manual = [updated if r["id"] == identity else r for r in manual]
                self._save_pool(manual, prefs)
                return self.snapshot()
            if fields in ({"account", "automatic"}, {"account", "capacity"}) and account in self._accounts:
                if "automatic" in payload:
                    prefs["automatic"][account] = payload["automatic"]
                else:
                    prefs["capacities"][account] = payload["capacity"]
            elif fields in ({"route_id", "enabled"}, {"route_id", "model_slots"}) and payload["route_id"] in self._metadata:
                identity = self._metadata[payload["route_id"]]["setting_id"]
                if "model_slots" in payload:
                    prefs["slots"][identity] = payload["model_slots"]
                elif type(payload["enabled"]) is bool:
                    if not payload["enabled"] and self._metadata[payload["route_id"]]["primary"]:
                        raise ValueError("Choose another chat model first.")
                    disabled = set(prefs["disabled"])
                    (disabled.discard if payload["enabled"] else disabled.add)(identity)
                    prefs["disabled"] = sorted(disabled)
                else:
                    raise ValueError("enabled must be true or false")
            else:
                raise ValueError("Supply account and automatic or capacity, or route_id and enabled or model_slots")
            self._save_pool(self._manual, prefs)
            self.line.released()
            return self.snapshot()

    def _check_effort(self, identity, effort):
        """Refuse a level the release's catalog does not list for this model. An unknown list keeps any level."""
        meta = self._metadata.get(identity) or {}
        supported = [e for e in meta.get("reasoning_efforts") or () if e != "default"]
        if supported and isinstance(effort, str) and effort not in ("", "default") and effort not in supported:
            model = meta.get("wire_model") or meta.get("model_key") or identity
            raise ValueError(f"{model} supports reasoning effort {', '.join(supported)} or default, not {effort}")

    def _save_pool(self, manual, prefs):
        prefs = pool.preferences(prefs)
        if prefs["capacities"]:
            def account(row):
                separate = self._login_key(row) != self._login_key(dict(row, profile="worker"))
                return row["transport"] + ("/reviewer" if separate else "")
            manual = [dict(r, capacity=prefs["capacities"].get(account(r), r["capacity"])) for r in manual]
        manual = normalize_routes(manual, self.root)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError("Gateway configuration must not be linked")
        document = {"schema_version": ROUTES_SCHEMA_VERSION, "routes": manual,
                    "known_transports": sorted(TRANSPORTS)}
        if any(prefs.values()):
            document.update(schema_version=3, pool=prefs)
        write_document(self.path, document)
        self._invalid = False
        self._manual, self._prefs, self._signature = manual, prefs, None
        self._refresh_pool()

    def _shared_capacity_edits(self, rows):
        """Apply one edited capacity cell in the existing form to all rows for that sign-in."""
        if not isinstance(rows, list):
            return rows
        old = {r["id"]: r for r in self._rows}
        limits, keys = {}, []
        for row in rows:
            before = old.get(row["id"]) if isinstance(row, dict) and isinstance(row.get("id"), str) else None
            key = self._login_key(before) if before else None
            keys.append(key)
            if before and row.get("capacity") != before["capacity"]:
                value = row.get("capacity")
                if value is not None and type(value) is not int:
                    raise ValueError("Shared capacity must be a number or automatic")
                limits.setdefault(key, set()).add(value)
        if any(len(values) != 1 for values in limits.values()):
            raise ValueError("Routes sharing one CLI login must share the same capacity")
        return [dict(row, capacity=next(iter(limits[key]))) if key in limits else row for row, key in zip(rows, keys)]

    def configure(self, rows, *, list_version=None, preserve_omitted=False):
        with self._lock:
            self._refresh_pool()
            if list_version is not None and list_version != self._list_version():
                raise ValueError("The model list changed, review and save again.")
            if self._generated or list_version is not None or preserve_omitted:
                if list_version is None and isinstance(rows, list):
                    supplied = {r.get("id") for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)}
                    rows = [*rows, *(r for r in self._rows if r["id"] not in supplied)]
                rows = self._shared_capacity_edits(rows)
            rows = normalize_routes(rows, self.root, maximum=MAX_ROUTES + len(self._generated))
            # Only a raise or cut of capacity is safe during a call, and that is when a long line needs it.
            capacity_only = _without_capacity(rows) == _without_capacity(self._rows)
            if self._stop.is_set() or (any(self._active.values()) and not capacity_only):
                raise ModelProviderError("capacity_exhausted", "Wait for active CLI requests before changing routes")
            prefs = pool.preferences(self._prefs)
            manual = []
            incoming = {r["id"] for r in rows}
            old_aliases = {ref.removeprefix(PREFIX) for ref in self._legacy_refs}
            if list_version is not None and any(r["id"] not in incoming and self._metadata[r["id"]]["primary"]
                                                for r in self._rows):
                raise ValueError("Choose another chat model first.")
            omitted = {r["id"] for r in self._rows if r["id"] not in incoming and self._metadata[r["id"]]["listed"]}
            hidden = {r["id"] for r in self._all if not self._metadata[r["id"]]["enabled"]}
            current = {r["id"]: r for r in self._all}
            for row in rows:
                identity = row["id"]
                before = current.get(identity)
                if (before and all(row[k] == before[k] for k in ("model", "transport", "profile"))
                        and row["reasoning_effort"] != before["reasoning_effort"]):
                    self._check_effort(identity, row["reasoning_effort"])
                original = self._generated.get(identity)
                meta = self._metadata.get(identity)
                if meta and original and all(row[k] == original[k] for k in ("model", "transport", "profile")):
                    diff = {k: row[k] for k in pool.LIMITS if k != "capacity" and row[k] != original[k]}
                    if diff:
                        prefs["edits"][meta["setting_id"]] = diff
                    else:
                        prefs["edits"].pop(meta["setting_id"], None)
                    if row["capacity"] != original["capacity"]:
                        prefs["capacities"][meta["account"]] = row["capacity"]
                else:
                    manual.append(row)
                    if meta and meta["account"] in prefs["capacities"]:
                        prefs["capacities"][meta["account"]] = row["capacity"]
            replaced = {r["id"] for r in manual}
            # Keep the legacy reference behind its catalog replacement and previously hidden manual rows.
            manual.extend(r for r in self._manual if r["id"] not in replaced and (
                r["id"] in self._generated or r["id"] in old_aliases or r["id"] in hidden or r["id"] in omitted or
                (r["model"] == "configured-default" and r["id"] not in self._metadata)))
            for identity in omitted:
                if self._metadata[identity]["primary"]:
                    raise ValueError("Choose another chat model first.")
                setting_id = self._metadata[identity]["setting_id"]
                if setting_id not in prefs["disabled"]:
                    prefs["disabled"].append(setting_id)
            self.automatic_migrated = {}
            changed = {PROVIDERS[row["transport"]] for row in rows
                       if {k: v for k, v in row.items() if k != "capacity"} not in _without_capacity(self._rows)}
            # cap1: a login whose routes changed in any field (or went) starts again from its start value.
            gone = {capacity_group(self._login_key(row)) for row in self._rows + rows
                    if not (row in rows and row in self._rows)}
            # Fix round 1 (3): every one popped first (any() would stop at the first), then asked.
            self._save_pool(manual, prefs)
            forgot = [self._capacity.pop(group, None) for group in gone] != [None] * len(gone)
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
            self._refresh_pool()
            rows = []
            visible = [(r, self._metadata[r["id"]]) for r in self._all]
            retiring = {r["id"]: (r, dict(meta, enabled=False, retiring=True))
                        for r, meta in self._running_rows.values() if r["id"] not in self._metadata}
            visible.extend(retiring.values())
            installed = {t: self.installed(t) for t in {r["transport"] for r, _ in visible}}
            for saved, meta in visible:
                row = dict(resolved(saved), capacity=self._capacity_of(saved))
                login = self._login_key(row)
                shared_active = self._active.get(login, 0) + max(0, self._master_turns.get(login, 0) - self._master_active.get(login, 0))
                calls = self.active_calls(PREFIX + row["id"])
                # cap1: after a drop, calls already running finish in their slots; the count shows them until then,
                # including the slots held by other routes sharing this login.
                in_use, row["capacity"] = row["capacity"], max(row["capacity"], shared_active)
                access_key = self._access_key(saved, meta["model_key"])
                access = self._access.get(access_key, "not checked yet")
                published = meta["enabled"] and not self._stop.is_set() and installed[row["transport"]]
                resource_limit = (self.broker.budget.total.provider_slots_by_provider.get(PROVIDERS[row["transport"]], 0)
                                  if self.broker is not None else None)
                published = published and (resource_limit is None or resource_limit > 0)
                can_recheck = published and access == "access refused"
                published = published and not can_recheck
                model_active = self._occupied_model_slots(access_key, (login, meta["model_key"].casefold()))
                available = max(0, in_use - shared_active)
                if meta["model_slots"] is not None:
                    available = min(available, max(0, meta["model_slots"] - model_active))
                rows.append({"last_call": self._last_call.get(self._access_key(saved, meta["model_key"])), "list_note": meta.get("list_note", ""), "retiring": meta.get("retiring", False), "can_recheck": can_recheck, "model_active_count": model_active, **{k: meta[k] for k in ("recommended", "shared_sign_in", "enabled", "model_slots")},
                    "account": meta["account"], "capacity_group": capacity_group(self._login_key(row)),
                    "route_ref": PREFIX + row["id"], "provider_id": PROVIDERS[row["transport"]],
                    "model": effective_model(row), "resolved_model": meta["model_key"],
                    "wire_model": meta.get("wire_model", effective_model(row)),
                    "display_name": _display_name(row, meta), "status_kind": "portable_cli",
                    "state": "ready" if published else "unavailable", "published": published,
                    "cli_tools": self._tool_status.get(row["id"]),
                    "active_health": {"call succeeded": True, "access refused": False}.get(access), "worker_generation": None,
                    "account_access_at_ns": self._access_at.get(access_key),
                    "queued_invocation_count": self.line.waiting(self._login_key(row)), "queueing_enabled": True,
                    "capacity": row["capacity"], "active_invocation_count": len(calls),
                    "waiting_jobs": [{k: wait[k] for k in ("owner", "purpose", "reason")}
                                     for wait in self._waits.values() if wait["route_ref"] == PREFIX + row["id"]][:64],
                    "active_calls": calls, "shared_login_active_count": shared_active,
                    # cap1: the automatic value in use, or None when the person saved a number.
                    "automatic_capacity": in_use if saved["capacity"] is None else None,
                    "available_capacity": available if published else 0,
                    "context_tokens": row["context_tokens"], "account_access": access,
                    "global_resource_limit": resource_limit,
                    "capacity_state": "not_accepting" if not published else "saturated" if available == 0 else "available",
                    # Second review S6: by the model the mark is kept under (the wire model; a default route's
                    # adapter model).
                    **_login_notes(PROVIDERS[row["transport"]], meta.get("wire_model", effective_model(row)),
                                   effective_model(row))})
            return rows

    def configured_model_routes(self, *, include_refused=False):
        return self.configured_from_statuses(self.route_statuses(), include_refused=include_refused)

    @staticmethod
    def configured_from_statuses(statuses, *, include_refused=False):
        """configured_model_routes() from rows route_statuses() already built. W19.5 (Shard 4 M4): one status read
        builds the CLI rows once instead of again for the cooling overlay."""
        from .endpoint_model_pool import POOL_ROLES
        return [{"route_ref": r["route_ref"], "provider_id": r["provider_id"], "model": r["model"],
                 "privacy": "remote_allowed", "transport": "portable_cli", "supported_roles": list(POOL_ROLES),
                 "capacity": r["capacity"], "context_tokens": r["context_tokens"]}
                for r in statuses if r["published"] or (include_refused and r["can_recheck"])]

    def model_route_display_metadata(self):
        """Non-authoritative picker labels, separate from strict route contracts."""
        # Source315a: the level really sent. A route with none set sends the one default (Source314a), and said
        # nothing here, so the lead and the model picker saw a level only on routes that set one.
        from .native_cli_provider import sent_reasoning
        defaults = default_routes()
        with self._lock:
            self._refresh_pool()
            return {PREFIX + row["id"]: {**{k: self._metadata[row["id"]][k] for k in ("recommended", "shared_sign_in", "list_note")},
                    # The exact model behind a short name such as "opus". Here, not on the configured rows: those
                    # follow a strict contract (inference_team_specs) that refuses a field it does not know.
                    "resolved_model": self._metadata[row["id"]]["model_key"],
                    "last_call": self._last_call.get(self._access_key(row, self._metadata[row["id"]]["model_key"])),
                    "account_access": self._access.get(self._access_key(row, self._metadata[row["id"]]["model_key"]), "not checked yet"),
                    "reasoning_effort": sent_reasoning(row["reasoning_effort"] or None),
                    "capacity_group": capacity_group(self._login_key(row)),
                    "display_name": _display_name(row, self._metadata[row["id"]]),
                    "built_in_default": row in defaults,
                    "context_budget_source": "cli_setting"}
                    for row in self._rows}

    def catalog_alias(self, ref):
        with self._lock:
            self._refresh_pool()
            return self._legacy_refs.get(ref)

    def budget_preview(self, route_ref):
        with self._lock:
            if self._signature is None:
                self._refresh_pool()
            route_ref = self._legacy_refs.get(route_ref, route_ref)
            row = next((r for r in self._rows if PREFIX + r["id"] == route_ref), None)
            if row is None:
                return None
            return cli_budget_preview(self.root, dict(resolved(row), model=self._metadata[row["id"]]["model_key"]))

    def bind_harness(self, runtime):
        if runtime is None:
            return
        runtime.account_pool = self
        for role in ("worker", "reviewer"):
            self.bind_participant(getattr(runtime, role, None))

    def bind_primary(self, adapter):
        with self._lock:
            self._primary = None
            self._signature = None
            self.bind_participant(adapter)

    def bind_participant(self, adapter):
        profile = getattr(adapter, "harness_profile", None)
        if profile in {"worker", "reviewer"}:
            adapter.account_pool = self
            if profile == "worker":
                transport = next((t for t, p in PROVIDERS.items() if p == adapter.route.provider_id), None)
                if transport:
                    with self._lock:
                        self._primary = {"profile": profile, "transport": transport, "model": adapter.route.model,
                                         "reasoning_effort": (getattr(adapter, "effort_sent", None) or "default").replace("cli-default", "default")}
                        self._signature = None
            if profile == "reviewer":
                transport = next(t for t, p in PROVIDERS.items() if p == adapter.route.provider_id)
                with self._lock:
                    self._profiles = [{"profile": profile, "transport": transport}]
                    self._signature = None

    def harness_available(self, adapter, *, recheck=False):
        """Apply the same row settings when a helper inherits a fixed worker or reviewer."""
        profile = getattr(adapter, "harness_profile", None)
        transport = next((t for t, p in PROVIDERS.items() if p == adapter.route.provider_id), None)
        if profile not in {"worker", "reviewer"} or transport is None:
            return True
        with self._lock:
            self._refresh_pool()
            row = {"model": adapter.route.model, "transport": transport, "profile": profile}
            meta = self._model_details(row)
            refused = self._access.get(self._access_key(row, meta["model_key"])) == "access refused"
            return meta["enabled"] and (recheck or not refused)

    def harness_catalog_ref(self, adapter):
        profile = getattr(adapter, "harness_profile", None)
        if profile not in {"worker", "reviewer"}:
            return None
        transport = next((t for t, p in PROVIDERS.items() if p == adapter.route.provider_id), None)
        if transport is None:
            return None
        with self._lock:
            self._refresh_pool()
            row = {"model": adapter.route.model, "profile": profile, "transport": transport}
            details = self._model_details(row)
            if details.get("listed") or details.get("primary"):
                return PREFIX + details["route_id"]
        return None

    def primary_executor(self, adapter, *, owner=None, running=False):
        """The harness owns model, effort and login. The gateway owns only the shared login's admission."""
        transport = next(key for key, value in PROVIDERS.items() if value == adapter.route.provider_id)
        profile = getattr(adapter, "harness_profile", "worker")
        row = {"id": "primary-" + transport, "transport": transport, "profile": profile,
               "capacity": None, "model": adapter.route.model, "reasoning_effort": adapter.effort_sent,
               "context_tokens": adapter.context_tokens, "timeout_seconds": adapter.timeout_seconds}
        with self._lock:
            self._refresh_pool()
            if not running and (self._stop.is_set() or not self.installed(transport)):
                return None
            bound = adapter.bind_mediated()
            if getattr(bound, "account_pool", None) is self:
                bound.account_pool = None  # This executor owns admission for the entire call or own-tools job.
            return _CliExecutor(self, row, bound, self._login_key(row), primary=True, caller=owner)

    def executor(self, route_ref, *, owner=None, recheck=False):
        with self._lock:
            self._refresh_pool()
            route_ref = self._legacy_refs.get(route_ref, route_ref)
            row = next((r for r in self._rows if PREFIX + r["id"] == route_ref), None)
            if row is None or self._stop.is_set() or not self.installed(row["transport"]):
                raise LookupError("The exact portable CLI route is unavailable")
            key = self._access_key(row, self._metadata[row["id"]]["model_key"])
            if not recheck and self._access.get(key) == "access refused":
                raise LookupError("The account refused access to this model")
            adapter = self._adapters.get(row["id"])
            if adapter is None:
                model = self._metadata[row["id"]].get("wire_model", self._metadata[row["id"]]["model_key"])
                dispatch = dict(row, model=model)
                source = self._generated.get(row["id"], {})
                effort = row["reasoning_effort"]
                if effort == source.get("reasoning_effort") and effort and effort not in pool.KNOWN_EFFORTS[row["transport"]]:
                    dispatch["reasoning_effort"] = "default"
                adapter = self.factory(self.root, dispatch, self.operation_log)
                _name_route(adapter, route_ref)
                self._adapters[row["id"]] = adapter
            executor = _CliExecutor(self, dict(row), adapter, self._login_key(row), caller=owner)
            executor.recheck = recheck
            return executor

    def _legacy_default_row(self, route_ref, metadata, aliases):
        # Older catalogs did not identify the CLI default. Keep an already-selected legacy default
        # executable as itself until the person picks a named model.
        if self._stop.is_set() or route_ref in aliases:
            return None
        return next((r for r in self._manual if PREFIX + r["id"] == route_ref
                     and r["model"] == "configured-default" and r["id"] not in metadata
                     and self._prefs["automatic"].get(r["transport"], True) and self.installed(r["transport"])), None)

    def request_executor(self, route_ref, pin, *, owner, recheck=False):
        """A journaled chat may finish on its original row after discovery or a setting retires it."""
        with self._lock:
            self._refresh_pool()
            if pin is None or pin["model_route_ref"] != route_ref:
                try:
                    return self.executor(route_ref, owner=owner, recheck=recheck)
                except LookupError:
                    legacy = self._legacy_default_row(route_ref, self._metadata, self._legacy_refs)
                    if legacy is None:
                        raise
                    adapter = self.factory(self.root, legacy, self.operation_log)
                    _name_route(adapter, route_ref)
                    executor = _CliExecutor(self, dict(legacy), adapter, self._login_key(legacy), caller=owner)
                    executor.pinned = True
                    return executor
            wanted = pin["executor"]["model"]
            record = pin.get("cli_route")
            if record:
                row = normalize_routes([record["row"]], self.root)[0]
                bound_ref = PREFIX + row["id"]
                # Before the catalog existed, the graph could select a built-in default by its short ID.
                if bound_ref not in {route_ref, self._legacy_refs.get(route_ref)} and not (route_ref == PREFIX + pool.NAMES[row["transport"]].lower()
                        and row["profile"] == "worker"):
                    raise LookupError("The saved CLI route differs from the request")
                if capacity_group(self._login_key(row)) != record["capacity_group"]:
                    raise LookupError("The original request's CLI sign-in has changed")
            else:
                row = next((r for r in self._rows + self._manual if PREFIX + r["id"] == route_ref
                            and wanted in (effective_model(r), self._metadata.get(r["id"], {}).get("model_key"))), None)
            if row is None or self._stop.is_set() or not self.installed(row["transport"]):
                raise LookupError("The original request's CLI route is unavailable")
            # Reconstruct the journaled request only. A resolved SDK alias and its reasoning stay fixed even
            # when the updated catalog maps the same short name to a different model.
            adapter = self.factory(self.root, dict(row, model=wanted), self.operation_log)
            _name_route(adapter, route_ref)
            executor = _CliExecutor(self, dict(row), adapter, self._login_key(row), caller=owner)
            executor.model_key = self._model_details(dict(row, model=wanted))["model_key"]
            executor.pinned = True
            executor.recheck = recheck
            return executor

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

    @property
    def own_tools_only(self):
        return getattr(self.adapter, "own_tools_only", False) is True

    def __init__(self, owner, row, adapter, key, *, primary=False, caller=None):
        self.primary, self.caller = primary, caller
        self.pinned = self.recheck = False
        details = owner._model_details(row) if hasattr(owner, "_model_details") else {}
        self.model_key = details.get("model_key") or getattr(adapter.route, "model", row.get("model"))
        self.activity_route_ref = "model-route:" + row.get("profile", "worker") if primary else PREFIX + row["id"]
        if primary and (details.get("listed") or details.get("primary")):
            self.activity_route_ref = PREFIX + details["route_id"]
        self.owner, self.row, self.adapter, self.key = owner, row, adapter, key  # key: the owner's login_key
        self.route = adapter.route
        self.context_budget_source = 'cli_setting'

    def pin_record(self):
        row = dict(self.row)
        if getattr(self.adapter, "effort_sent", None) == "cli-default":
            row["reasoning_effort"] = "default"
        return {"row": row, "capacity_group": capacity_group(self.key)}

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
        return self._invoke(self.adapter.execute, request, cancellation=cancellation,
                            call_purpose="chat reply" if self.primary else "model request", **kwargs)

    def run_job(self, job, *, cancellation=None, owner=None, purpose="CLI job", on_wait=None):  # (_network_up is below the class.)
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
        return self._invoke(ran, None, cancellation=cancellation, call_owner=owner, call_purpose=purpose, on_wait=on_wait)

    def bind_review_contract(self, contract):
        binder = getattr(self.adapter, "bind_review_contract", None)
        if callable(binder):
            bound = _CliExecutor(self.owner, self.row, binder(contract), self.key, primary=self.primary, caller=self.caller)
            bound.pinned, bound.recheck = self.pinned, self.recheck
            bound.activity_route_ref, bound.model_key = self.activity_route_ref, self.model_key
            return bound
        if self.row["transport"] in {"codex_cli", "grok_cli", "antigravity_cli"}:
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

    def _invoke(self, call, request, *, cancellation=None, call_owner=None, call_purpose="model request", on_wait=None, **kwargs):
        from .backup_order import ended_by, login_wait
        from .host_network_wait import call_through_outage
        # Source333a: the backup order's wait entry chose this login while it is held: the call waits on this line
        # (its budget clock held) until the login is back, Stop, the lease or the wait's end. Second review B4: only
        # the call the wait is for, and only one Stop can end (the line sends a call with no signal at once).
        wait = None if cancellation is None else login_wait(getattr(self.route, "provider_id", None),
                                                            getattr(self.route, "model", None))
        master = hasattr(self.owner, "is_master_call") and self.owner.is_master_call(self, call_owner)
        wait_id = object()
        last_reason = None
        def waiting(reason):
            nonlocal last_reason
            if on_wait and last_reason != str(reason):
                last_reason = str(reason)
                on_wait({"state": "waiting for account capacity", "note": last_reason})
            if hasattr(self.owner, "_waits"):
                with self.owner._lock:
                    self.owner._waits[wait_id] = {"owner": call_owner or self.caller or "gateway",
                                                  "purpose": call_purpose, "reason": str(reason), "key": self.key,
                                                  "route_ref": self.activity_route_ref}
        try:
            # Source253: a call that failed before anything arrived while the host's network is down waits for the
            # network and goes again here, after leaving its slot, instead of failing over to another route.
            return call_through_outage(lambda: self.owner.line.attempt(self.key, cancellation=cancellation,
                stop=self.owner._stop, busy=ModelRouteBusy, master=master, on_wait=waiting,
                ready=None if wait is None else wait.ready, cooldown_left=None if wait is None else wait.left,
                call_timeout_seconds=resolved(self.row)["timeout_seconds"],
                call=lambda entered: self._enter(entered, call, request, cancellation, kwargs, call_owner, call_purpose, wait_id)),
                provider_id=getattr(self.route, "provider_id", None), origin=getattr(self.route, "endpoint_origin", None),
                cancellation=cancellation, stop=self.owner._stop)
        except BaseException as error:
            if wait is not None:
                wait.end(ended_by(error))  # B6: its true reason; a wait that already ended keeps its first.
            raise
        finally:
            if hasattr(self.owner, "_waits"):
                with self.owner._lock:
                    self.owner._waits.pop(wait_id, None)
                    if self.owner._released_to_waiter.get(self.key) is wait_id:
                        self.owner._released_to_waiter.pop(self.key)

    def _enter(self, entered, call, request, cancellation, kwargs, owner=None, purpose="model request", wait_id=None):
        key = self.key
        with self.owner._lock:
            if self.owner._stop.is_set():
                raise ModelProviderError("provider_cancelled", "Gateway CLI routes are stopping")
            refresh = getattr(self.owner, "_refresh_pool", None)
            if refresh:
                # W19.5: a call's first try reads the pool (and so the master chat's reserved slot) fully; only a call
                # already waiting (its wait recorded in _waits) re-reads at most once a second, unless changed.
                waiting = wait_id is not None and wait_id in getattr(self.owner, "_waits", ())
                (getattr(self.owner, "_refresh_pool_if_due", refresh) if waiting else refresh)()
            if self.primary or self.pinned:
                current = next((r for r in getattr(self.owner, "_all", self.owner._rows) if self.owner._login_key(r) == key), self.row)
                if refresh and current is self.row:
                    account = self.row["transport"]
                    if key != self.owner._login_key(dict(self.row, profile="worker")):
                        account += "/reviewer"
                    current = dict(current, capacity=self.owner._prefs["capacities"].get(account, current["capacity"]))
            else:
                current = next((r for r in self.owner._rows if r["id"] == self.row["id"]), None)
                model_changed = refresh and current and self.owner._metadata[current["id"]]["model_key"] != self.model_key
                if current is None or model_changed or _without_capacity([current]) != _without_capacity([self.row]):
                    raise ModelProviderError("model_configuration_changed", "CLI route changed after selection")
            # cap1: the owner's capacity in use (a stand-in owner without one: the row's own value, as before).
            automatic = getattr(self.owner, "_capacity_of", None)
            capacity = resolved(current)["capacity"] if automatic is None else automatic(current)
            details = self.owner._model_details(dict(self.row, model=self.model_key)) if refresh else {}
            epoch = self.owner._login_epochs.get(key, 0) if refresh else None
            access_key = self.owner._access_key(self.row, self.model_key) if refresh else None
            if details.get("enabled") is False:
                raise ModelProviderError("model_disabled", "This account model is disabled.")
            if refresh and not (self.recheck or self.owner.is_master_call(self, owner)) and self.owner._access.get(access_key) == "access refused":
                raise ModelProviderError("model_access_refused", "The account refused access to this model")
            active = self.owner._active.get(key, 0)
            master = refresh and self.owner.is_master_call(self, owner)
            handed_off = (capacity == 1 and wait_id is not None and key not in self.owner._master_turns
                          and self.owner._released_to_waiter.get(key) is wait_id) if refresh else False
            if refresh and not master and not handed_off and (key in self.owner._master_turns or key in self.owner._master_accounts):
                batch = active - self.owner._master_active.get(key, 0)
                if batch >= capacity - 1:
                    raise ModelRouteBusy(MASTER_WAIT if capacity == 1 else
                                         "Waiting for a shared account slot. One slot is reserved for the master chat.")
            if active >= capacity:
                if automatic is not None:
                    self.owner._capacity_full(key, current)
                raise ModelRouteBusy("This CLI login is at capacity")
            slot = (key, self.model_key.casefold()) if refresh else None
            using_reservation = master and _MASTER_CALL.get()[3] == slot
            if details.get("model_slots"):
                occupied = (self.owner._model_active.get(access_key, 0) if using_reservation
                            else self.owner._occupied_model_slots(access_key, slot))
                if occupied >= details["model_slots"]:
                    busy_error = ModelRouteBusy("This model is at its per-model slot limit")
                    busy_error.defer_only_self = True
                    raise busy_error
            if refresh:
                self.owner._waits.pop(wait_id, None)
            if master:
                self.owner._master_active[key] = self.owner._master_active.get(key, 0) + 1
            if using_reservation:
                running = self.owner._running_master_models
                running[slot] = running.get(slot, 0) + 1
            if refresh:
                self.owner._model_active[access_key] = self.owner._model_active.get(access_key, 0) + 1
            token = object()
            if refresh and not self.primary:
                if "account" not in details:
                    transport = self.row["transport"]
                    details = {"account": transport, "model_key": self.model_key, "recommended": False,
                               "shared_sign_in": f"These models share one {pool.NAMES[transport]} sign-in.",
                               "model_slots": None}
                self.owner._running_rows[token] = (self.row, details)
            calls = getattr(self.owner, "_active_calls", None)
            if calls is not None and not master:
                calls[token] = {"route_ref": self.activity_route_ref, "model": self.model_key,
                                "owner": owner or self.caller or "gateway", "purpose": purpose}
            self.owner._active[key] = self.owner._active.get(key, 0) + 1
        verdict = access = failure_note = None
        observed_access_key = access_key
        try:
            entered()
            result = call(request, cancellation=CombinedCancellationSignal(cancellation, self.owner._stop), **kwargs)
            verdict = capacity_verdict(result=result)
            if verdict == "clean":
                access = "call succeeded"
                reported = getattr(result, "observed_model", None)
                if reported is None and isinstance(getattr(result, "context", None), dict):
                    reported = result.context.get("model")
                if refresh and isinstance(reported, str) and reported.strip():
                    observed_access_key = self.owner._access_key(self.row, reported)
            else:
                reason = getattr(result, "stopped_by", None)
                failure_note = {"signed_out": "Signed out. Sign in again.", "rate_limited": "Rate limited.",
                                "connection_gone": "Connection lost.", "never_connected": "Could not connect."}.get(reason)
                if reason == "model_access_refused":
                    access = "access refused"
            return result
        except BaseException as error:
            verdict = capacity_verdict(error=error)
            status = getattr(error, "status_code", None)
            code = getattr(error, "code", None)
            if getattr(error, "signed_out", False) or status == 401:
                failure_note = "Signed out. Sign in again."
            elif status == 429 or code == "provider_rate_limited":
                failure_note = "Rate limited."
            elif code in {"transport_error", "provider_connection_failed"}:
                failure_note = "Could not connect."
            elif status == 403:
                failure_note = "The provider returned HTTP 403."
            if not getattr(error, "signed_out", False) and (getattr(error, "model_access_refused", False) or code == "model_access_refused"):
                access = "access refused"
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
                if refresh:
                    self.owner._running_rows.pop(token, None)
                    if self.owner._login_epochs.get(key, 0) == epoch:
                        if failure_note and access is None:
                            self.owner._last_call[access_key] = failure_note
                        elif access:
                            if self.recheck:
                                self.owner._last_call.pop(access_key, None)
                            self.owner._last_call.pop(observed_access_key, None)
                        self.owner._record_access(observed_access_key, access)
                        if self.recheck and observed_access_key != access_key:
                            self.owner._record_access(access_key, access)
                    self.owner._model_active[access_key] -= 1
                    if not self.owner._model_active[access_key]:
                        del self.owner._model_active[access_key]
                if calls is not None:
                    calls.pop(token, None)
                if master:
                    self.owner._master_active[key] -= 1
                if using_reservation:
                    running[slot] -= 1
                    if not running[slot]:
                        del running[slot]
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
