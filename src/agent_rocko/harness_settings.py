"""Saved, nonsecret startup controls using the existing revisioned document store.

Explicit launch configuration wins. Settings never change an active executor or
broker; the normal idle startup reconciliation retains resource accounting.
"""

import hashlib
import json
import math
import re
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from .job_document_store import DurableJobDocumentStore, JobDocumentIntegrityError
from .model_route_cooling import ROUTE_WAIT_SETTINGS
from .settings_contracts import bounded_identifier
from .settings_store_home import settings_store_path


DOCUMENT_ID = "harness-startup"
DOCUMENT_SCHEMA = "agent-rocko.harness-settings"
# The store's own bound (SQLite's largest INTEGER), as endpoint_configuration's. It was 1024, which stopped every save
# for good once a long-lived installation reached it; the store keeps all revisions and needs no lower ceiling.
MAX_REVISIONS = 2**63 - 1
CLI_FIELDS = {"transport", "model", "reasoning_effort", "context_tokens", "capacity"}
CLI_OPTIONAL_FIELDS = {"service_tier", "max_turns", "timeout_seconds"}
CLI_SUFFIXES = {"transport": "TRANSPORT", "model": "MODEL", "reasoning_effort": "REASONING_EFFORT",
                "context_tokens": "CONTEXT_TOKENS", "capacity": "DECLARED_CAPACITY",
                "service_tier": "SERVICE_TIER", "max_turns": "MAX_TURNS", "timeout_seconds": "TIMEOUT_SECONDS"}
STATUS_ENV = "AR_SAVED_HARNESS_SETTINGS"
# Source218 (the user, 2026-11-05): stops Full auto may run without asking. Each asks by default; the person picks
# them in Settings, and "Full auto never asks" (typed UNLOCK) runs every stop. Exported and read once at start.
FULL_AUTO_STOPS = ("folder_access", "research", "runtime_stops", "workspace_edits", "write_back")  # +Source219
UNLOCK_WORD = "UNLOCK"
FULL_AUTO_SKIP_STOPS_ENV = "AR_HARNESS_FULL_AUTO_SKIP_STOPS"
FULL_AUTO_NEVER_ASKS_ENV = "AR_HARNESS_FULL_AUTO_NEVER_ASKS"
# Source309a (auditor item 1 part A): "Rocko may start follow-up work by itself". On by default; read live per call.
FULL_AUTO_FOLLOW_UPS_ENV = "AR_HARNESS_FULL_AUTO_FOLLOW_UPS"
# Source350 (baby step 8): how many older copies of each engine AR keeps after a newer one is selected. 0 unless
# chosen. Read live by the runtime-update sweep; the exported value is its start-up fallback.
OLD_ENGINE_COPIES_ENV = "AR_OLD_ENGINE_COPIES"
OLD_ENGINE_COPIES_RANGE = (0, 16)  # Source350a F3: here, so this file never imports the component machinery.
# An ordinary Full auto grant cannot change these settings. A save limited to stop switches, "never asks" and
# permission fields uses orchestrator_levels instead. Mixed saves keep the existing card requirement.
_ASK_AGAIN = (" only with your own approval: it was asked under Full auto, so nothing changed; ask again and approve "
              "the card.")
PERSON_ONLY_SETTINGS = {
    "safety_self_install": "Rocko changes Self-builds that change safety checks" + _ASK_AGAIN,
    "full_auto_skip_stops": "Rocko changes which Full auto stops run without asking" + _ASK_AGAIN,
    "full_auto_never_asks": "Rocko changes Full auto never asks" + _ASK_AGAIN,
    "unrestricted_browser": "Rocko changes Unrestricted browser mode" + _ASK_AGAIN,
    "windows_python": "Rocko changes the Windows Python executable" + _ASK_AGAIN,
    "payload_folder": "Rocko changes the AR payload folder" + _ASK_AGAIN,
    "payload_address": "Rocko changes the AR payload address" + _ASK_AGAIN,
}
from .permission_blend_plan import (  # noqa: E402, F401
    PERMISSION_BLENDS,
    apply_permission_blend,
    permission_blend_diff,
)
OPTIONAL_FIELDS = {"lm_studio", "model_timeout_seconds", "model_temperature", "primary_route_ref",
                   "chat_max_output_tokens", "chat_history_budget", "self_index", "chat_earlier_tool_results", "primary_local_setup", "backup_held_providers",
                   "manual_routing_updates", "paid_reviewer_backups", "safety_self_install", "cli_cache_sessions",
                   "full_auto_copy_in", "copy_from_folders", "fast_path", "cli_prewarm",
                   "quote_memory_after_reply", "routing_update_recent_days",
                   "full_auto_skip_stops", "full_auto_never_asks", "spread_cli_work", "cli_save_for_last",
                   "network_wait_seconds", "cli_worker_tools", "cli_worker_tools_routes", "cli_reviewer_tools",
                   "cli_job_internet", "cli_own_hosts", "host_review_files_over", "cli_job_command_minutes",
                   "full_auto_follow_ups", "idea_stance", "cli_self_build_job"}  # +224, +253, +Phase 2, +309a, +311a
# Source332a review: passing over a CLI login near its limit (F11), and the route waits as numbers a person sets (the
# user: "anything that can be a user specified option for dynamic adaption is welcomed").
OPTIONAL_FIELDS |= {"cli_avoid_near_limit", *ROUTE_WAIT_SETTINGS}
OPTIONAL_FIELDS |= {"backup_order"}  # Source333a: one backup order for chats, workflow steps and reviewers.
OPTIONAL_FIELDS |= {"rocko_cli_own_tools"}  # Step 5a: Rocko's chat turn on its CLI's own tools (off by default).
OPTIONAL_FIELDS.add("cli_tool_discovery_seconds")
# imgfix2 (A): a worker's image tool starts ComfyUI when none is running (on by default; false turns it off). An
# ordinary setting: the person and a model's request may change it.
OPTIONAL_FIELDS |= {"worker_image_starts_comfy", "unrestricted_browser"}
# codextools1 (C): Codex jobs get AR's tools (off by default; true turns it on). An ordinary setting.
OPTIONAL_FIELDS |= {"cli_job_tools_codex", "cli_tools"}
# approve1 (B): minutes a chat's approval card waits for an answer before the server declines it (unset: 15; never
# past the turn's own budget). An ordinary setting: the person and a model's request may change it.
OPTIONAL_FIELDS |= {"chat_approval_answer_minutes"}
# sbfix1 (3): the self-build candidates a Full auto request may seal (unset: 3; 1 to 8). An ordinary setting.
OPTIONAL_FIELDS |= {"self_build_candidate_limit"}
# Source340a: how long AR keeps its own logs and their search index, the disk they may take, and the page's timed
# reads' rows. Exported and read once at start (operation_debug_log, cli).
OPTIONAL_FIELDS |= {"log_history_days", "log_disk_cap_mb", "page_poll_rows"}
OPTIONAL_FIELDS |= {"project_copy_days"}  # A1 (2026-11-16): idle days before AR clears a project copy itself.
# Source341a: the log detail level (log_detail): full (the default) adds a row per tool use and per model turn.
OPTIONAL_FIELDS |= {"log_detail"}
# thinkfit1: Local worker thinking (off, low or model_default) on a local model's tool turns, where its load honours the
# level; unset is off. An ordinary setting: the person and a model's request may change it.
OPTIONAL_FIELDS |= {"local_worker_thinking"}
# Baby step 8 (W2): the AR payload folder and the AR payload address, where an install finds a large file AR built (a
# runtime package, a wheel, a pack asset) that is not in the image: the folder first, then the address. Exported at
# start; unset unless chosen (the folder's default is this installation's config\product folder, the address none).
OPTIONAL_FIELDS |= {"payload_folder", "payload_address"}
PAYLOAD_FOLDER_ENV = "AR_PAYLOAD_FOLDER"
PAYLOAD_ADDRESS_ENV = "AR_PAYLOAD_ADDRESS"
PAYLOAD_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
OPTIONAL_FIELDS |= {"old_engine_copies"}  # Source350
# storage-engine (storage design section 1, owner decisions 2026-11-23): how much generated data AR keeps. Never
# exported; storage_cleanup reads them per pass from the saved settings, and an unreadable value deletes nothing.
OPTIONAL_FIELDS |= {"keep_media_days", "keep_media_gb", "keep_work_days", "keep_update_rollbacks", "min_free_gb"}
# storage-engine part 3: the automatic keeper (storage_keeper) runs unless this is false. Read per look; not exported.
OPTIONAL_FIELDS |= {"storage_keeper"}
# perm-levels (the owner, 2026-11-24): each orchestrator's permission level, the level for orchestrators without one,
# and "Ask me before an agent raises a permission level". Read live (orchestrator_levels); never exported.
OPTIONAL_FIELDS |= {"orchestrator_levels", "orchestrator_level_default", "ask_before_raising_level"}
# Source179: folders a person lets Rocko copy from, read-only. Checked here as written, and again, resolved, at capture.
MAX_COPY_FOLDERS = 16
_COPY_FOLDER = re.compile(r"[A-Za-z]:(\\[^\\/:*?\"<>|\x00-\x1f]+)+")
COPY_FOLDER_FORBIDDEN_PARTS = frozenset({
    "appdata", ".ssh", ".codex", ".claude", ".config", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".git",
    "$recycle.bin", "system volume information"})
_COPY_FOLDER_FORBIDDEN_TOPS = frozenset({"windows", "program files", "program files (x86)", "programdata"})


def copy_folder(value):
    """One folder Rocko may copy from, as written: a full Windows path that is not a system, profile or credential
    folder. Returns it with an upper-case drive letter."""
    if not isinstance(value, str) or len(value) > 260 or not _COPY_FOLDER.fullmatch(value):
        raise ValueError("A folder Rocko may copy from must be a full Windows folder path, such as E:\\work\\repo")
    parts = value[3:].split("\\")
    lowered = [part.lower() for part in parts]
    if any(part in {".", ".."} or part != part.strip() or part.endswith(".") for part in parts):
        raise ValueError(f"{value} is not a plain folder path")
    if (lowered[0] in _COPY_FOLDER_FORBIDDEN_TOPS or COPY_FOLDER_FORBIDDEN_PARTS & set(lowered)
            or (lowered[0] == "users" and len(parts) <= 2)):
        raise ValueError(f"{value} is a system, profile, app-data or credential folder; Rocko never copies from it")
    return value[0].upper() + value[1:]


_POSIX_PAYLOAD_FORBIDDEN_TOPS = frozenset({
    "etc", "proc", "sys", "dev", "boot", "root", "bin", "sbin", "lib", "lib64", "usr", "var", "run", "tmp"})
_POSIX_PAYLOAD_USER_TOPS = frozenset({"home", "users"})


def _posix_payload_folder(value, *, allow_tmp=False):
    """Linux portable (phase 1): a safe absolute POSIX folder, such as /opt/app/config/product inside the Linux
    container or /home/alice/ar-payload. Never a system root, a credential/profile folder or a bare home folder.
    Returns it without a closing slash, or None when it is not acceptable."""
    if len(value) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in value) or "\\" in value:
        return None
    text = value.rstrip("/")
    if not text.startswith("/"):
        return None
    parts = text[1:].split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return None
    lowered = [part.lower() for part in parts]
    forbidden_tops = _POSIX_PAYLOAD_FORBIDDEN_TOPS - ({"tmp"} if allow_tmp and len(parts) >= 2 else set())
    if (lowered[0] in forbidden_tops or COPY_FOLDER_FORBIDDEN_PARTS & set(lowered)
            or (lowered[0] in _POSIX_PAYLOAD_USER_TOPS and len(parts) <= 2)):
        return None
    if lowered[0] == "mnt" and len(parts) >= 2 and re.fullmatch(r"[a-z]", lowered[1]):
        try:
            copy_folder(parts[1] + ":\\" + "\\".join(parts[2:]))
        except ValueError:
            return None
    return text


def payload_folder(value):
    """Baby step 8 (W2): the AR payload folder, a full Windows folder path under the rule of a folder Rocko may copy
    from (never a system, profile, app-data or credential folder). Linux portable: or a safe absolute POSIX folder
    under the same rule (never a system root such as /etc, nor a bare home folder)."""
    if isinstance(value, str) and value.startswith("/"):
        folder = _posix_payload_folder(value)
        if folder is not None:
            return folder
        raise ValueError("The AR payload folder must be a full Windows folder path, or an absolute Linux folder path, "
                         "that is not a system, profile, app-data or credential folder, such as E:\\AR-payload or "
                         "/home/you/ar-payload")
    try:
        return copy_folder(value)
    except ValueError:
        raise ValueError("The AR payload folder must be a full Windows folder path that is not a system, profile, "
                         "app-data or credential folder, such as E:\\AR-payload") from None


def payload_address(value):
    """Baby step 8 (W2): the AR payload address: https, or http on this computer only; no name, password, query or
    fragment. Returned without a closing slash."""
    message = ("The AR payload address must be an https address, or http on this computer (127.0.0.1), with no "
               "name, password, ? or # in it")
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ValueError(message)
    text = value.strip()
    try:
        parts = urlsplit(text)
        parts.port
    except ValueError:
        raise ValueError(message) from None
    if (parts.scheme not in {"https", "http"} or not parts.hostname or "@" in parts.netloc or parts.query
            or parts.fragment or "?" in text or "#" in text or any(ord(c) <= 32 or ord(c) == 127 for c in text)
            or (parts.scheme == "http" and parts.hostname not in PAYLOAD_LOOPBACK_HOSTS)):
        raise ValueError(message)
    return text.rstrip("/")


# Phase 2: tool modes for CLI routes. "ar": AR's mediated tools (the default until the trial); "own": the CLI's own
# tools in a sandboxed job copy (cli_job_runner).
CLI_TOOL_MODES = ("ar", "own")
CLI_JOB_PROVIDERS = ("codex", "grok", "claude-sdk", "antigravity")
MAX_OWN_HOSTS = 32
HOST_REVIEW_FILES_OVER_DEFAULT = 3
HOST_REVIEW_FILES_OVER_ENV = "AR_HARNESS_HOST_REVIEW_FILES_OVER"
_HOST = re.compile(r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")


CLI_TOOLSETS = ("both", "ar", "own", "none")
CLI_AGENTS = ("codex", "claude-sdk", "grok", "antigravity")


def cli_toolset(settings, provider, role, route_id=None):
    """Explicit agent/all choices take precedence over saved role and login choices."""
    choices = settings.get("cli_tools", {})
    chosen = choices.get(provider, choices.get("all"))
    if provider == "antigravity":
        # Antigravity runs only in its own unmodified CLI harness (never brain-mode proxy).
        if chosen in ("own", "both", "none"):
            return chosen
        return "both"
    if chosen is not None:
        return chosen
    if role == "chat" and "rocko_cli_own_tools" in settings:
        return "both" if provider == "claude-sdk" and settings["rocko_cli_own_tools"] else "ar"
    if role == "author":
        worker = settings.get("cli_worker_tools_routes", {}).get(route_id, settings.get("cli_worker_tools"))
        if worker is not None or "cli_self_build_job" in settings:
            return "own" if settings.get("cli_self_build_job") is True and worker == "own" else "ar"
    if role in ("other_worker", "other_reviewer"):
        worker = settings.get("cli_worker_tools_routes", {}).get(route_id, settings.get("cli_worker_tools"))
        saved = worker if role == "other_worker" else settings.get("cli_reviewer_tools")
        return "ar" if saved is not None else "both"
    if role in ("worker", "reviewer"):
        mode = (settings.get("cli_worker_tools_routes", {}).get(route_id) if role != "reviewer" else None)
        if mode is None:
            mode = settings.get("cli_reviewer_tools" if role == "reviewer" else "cli_worker_tools")
        if mode == "ar":
            return "ar"
        if provider == "codex" and role != "reviewer" and settings.get("cli_job_tools_codex") is False:
            return "own"
        if mode == "own":
            if role != "worker" or provider == "grok":
                return "own"
            return "both" if provider == "claude-sdk" or settings.get("cli_job_tools_codex") is True else "own"
    return "both"


def cli_tools_mode(settings, role, route_id=None):
    return "own" if cli_toolset(settings, route_id, role, route_id) in ("both", "own") else "ar"


def cli_own_hosts(settings, provider):
    """The user's own-hosts list for one CLI, or None for the built-in list. A list saved empty stays empty."""
    listed = (settings.get("cli_own_hosts") or {}).get(provider)
    return None if listed is None else frozenset(listed)


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer between {low} and {high}")
    return value


def defaults():
    return {"schema_version": 1, "provider_limits": {}, "cli": {}, "background_slots": None}


def allowed_fields():
    """sw22b: every field a harness settings save may hold: the validator's own two sets."""
    return frozenset(defaults()) | OPTIONAL_FIELDS


# sw22b: a refusal's text reaches a model through ApplicationServiceError, which keeps 1024 characters of it.
UNKNOWN_FIELDS_MESSAGE_CHARS = 1000


def _unknown_fields_message(unknown, value):
    """The unknown fields (at most 5 named), the closest allowed names, then the allowed names not in this request,
    sorted, cut at a whole name to stay within UNKNOWN_FIELDS_MESSAGE_CHARS."""
    import difflib
    allowed = sorted(allowed_fields())
    named = sorted(str(name)[:64] for name in unknown)[:5]
    message = ("Harness settings have unsupported fields: " + ", ".join(named)
               + (f" and {len(unknown) - 5} more" if len(unknown) > 5 else "") + ".")
    close = []
    for name in named:
        close += [match for match in difflib.get_close_matches(name, allowed, n=3, cutoff=0.5) if match not in close]
    if close:
        message += " Closest allowed: " + ", ".join(close) + "."
    rest = [name for name in allowed if name not in value]
    head, tail = " Allowed fields not in this request: ", "... (all of them: endpoints.status harness.unsaved_fields)."
    shown = []
    for name in rest:
        if len(message + head + ", ".join([*shown, name]) + tail) > UNKNOWN_FIELDS_MESSAGE_CHARS:
            return message + head + ", ".join(shown) + tail
        shown.append(name)
    return message + head + (", ".join(shown) or "none") + "."


def normalize_settings(value, *, reading_saved=False):
    if not isinstance(value, Mapping):
        raise ValueError("Harness settings must be an object")
    unknown = set(value) - allowed_fields()
    if unknown:
        raise ValueError(_unknown_fields_message(unknown, value))
    if not set(defaults()) <= set(value):
        raise ValueError("Harness settings must include " + ", ".join(sorted(defaults())) + "; missing: "
                         + ", ".join(sorted(set(defaults()) - set(value))))
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("Harness settings version is unsupported: schema_version must be 1")
    limits = value["provider_limits"]
    if not isinstance(limits, Mapping) or len(limits) > 64:
        raise ValueError("Provider limits must contain at most 64 providers")
    limits = {bounded_identifier(k, "provider"): _integer(v, "Provider limit", 1, 64) for k, v in limits.items()}
    roles = value["cli"]
    if not isinstance(roles, Mapping) or not set(roles) <= {"worker", "reviewer"}:
        raise ValueError("CLI settings support worker and reviewer roles")
    normalized = {}
    for role, row in roles.items():
        if (not isinstance(row, Mapping) or not CLI_FIELDS <= set(row)
                or not set(row) <= CLI_FIELDS | CLI_OPTIONAL_FIELDS):
            raise ValueError("CLI role settings have unsupported fields")
        if row["transport"] not in {"codex_cli", "grok_cli", "claude_agent_sdk", "antigravity_cli"}:
            raise ValueError("CLI must be codex_cli, grok_cli, claude_agent_sdk, or antigravity_cli")
        model = row["model"]
        if not isinstance(model, str) or not model or model != model.strip() or len(model) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in model):
            raise ValueError("Model ID must be nonempty text of at most 512 characters")
        efforts = {"", "low", "medium", "high", "xhigh"}
        if row["transport"] == "codex_cli":
            efforts |= {"none", "minimal", "max", "ultra"}
        elif row["transport"] in {"claude_agent_sdk", "antigravity_cli"}:
            efforts.add("max")
        if not isinstance(row["reasoning_effort"], str) or row["reasoning_effort"] not in efforts:
            raise ValueError("Reasoning level is unsupported for this CLI")
        if "service_tier" in row:
            if row["transport"] != "codex_cli" or row["service_tier"] != "fast":
                raise ValueError("Service tier supports Codex fast only; omit for the default")
        if "max_turns" in row:
            if row["transport"] != "grok_cli":
                raise ValueError("CLI turn limit is supported by Grok only")
            _integer(row["max_turns"], "Grok turn limit", 1, 200)
        if "timeout_seconds" in row:
            _integer(row["timeout_seconds"], "CLI request timeout", 1, 3600)
        _integer(row["context_tokens"], "Context tokens", 512, 2097152)
        _integer(row["capacity"], "CLI capacity", 1, 64)
        normalized[role] = dict(row)
    background = value["background_slots"]
    if background is not None:
        _integer(background, "Background slots", 1, 63)
    if not reading_saved and "worker" in normalized:
        from .global_resource_configuration import validate_phase_limits
        phases = {role: CLI_PROVIDER_IDS[row["transport"]] for role, row in normalized.items()}
        phases["chat"] = phases["worker"]
        validate_phase_limits(phases, background or 1, limits)
    result = {"schema_version": 1, "provider_limits": dict(sorted(limits.items())),
              "cli": normalized, "background_slots": background}
    if "primary_route_ref" in value:
        primary = value["primary_route_ref"]
        if primary is not None and (not isinstance(primary, str)
                or not re.fullmatch(r"endpoint:[A-Za-z0-9][A-Za-z0-9._:/-]{0,190}", primary)):
            raise ValueError("Primary route must be a saved endpoint reference or null")
        if primary is not None and "worker" in normalized:
            raise ValueError("Choose either a primary API endpoint or a coding CLI")
        result["primary_route_ref"] = primary
    if "primary_local_setup" in value:
        configuration = value["primary_local_setup"]
        if configuration is not None:
            from .inference_model_contracts import InferenceModelLaunchConfiguration
            configuration = InferenceModelLaunchConfiguration.from_dict(configuration).as_dict()
            if len(json.dumps(configuration, separators=(",", ":")).encode()) > 65536:
                raise ValueError("Saved primary setup exceeds 64 KiB")
            if result.get("primary_route_ref") is not None or "worker" in normalized:
                raise ValueError("Choose either a local primary setup, a primary API endpoint or a coding CLI")
        result["primary_local_setup"] = configuration
    if "backup_held_providers" in value:
        held = value["backup_held_providers"]
        if not isinstance(held, list) or len(held) > 16:
            raise ValueError("Logins kept out of backups must be a list of at most 16 providers")
        result["backup_held_providers"] = sorted({bounded_identifier(item, "provider") for item in held})
    if "spread_cli_work" in value:  # Source224
        if type(value["spread_cli_work"]) is not bool:
            raise ValueError("Spreading new agents across CLI logins must be true or false")
        result["spread_cli_work"] = value["spread_cli_work"]
    if "cli_save_for_last" in value:  # Source224
        last = value["cli_save_for_last"]
        if not isinstance(last, list) or len(last) > 16:
            raise ValueError("Logins saved for last must be a list of at most 16 providers")
        result["cli_save_for_last"] = sorted({bounded_identifier(item, "provider") for item in last})
    if "manual_routing_updates" in value:
        if type(value["manual_routing_updates"]) is not bool:
            raise ValueError("Manual routing updates must be true or false")
        result["manual_routing_updates"] = value["manual_routing_updates"]
    if "paid_reviewer_backups" in value:
        if type(value["paid_reviewer_backups"]) is not bool:
            raise ValueError("Paid reviewer backups must be true or false")
        result["paid_reviewer_backups"] = value["paid_reviewer_backups"]
    if "cli_tools" in value:
        choices = value["cli_tools"]
        if not isinstance(choices, Mapping) or any(
            key not in (*CLI_AGENTS, "all") or mode not in CLI_TOOLSETS for key, mode in choices.items()
        ):
            raise ValueError("CLI tools must map all or a CLI agent to both, ar, own or none")
        result["cli_tools"] = dict(choices)
    if "rocko_cli_own_tools" in value:
        if type(value["rocko_cli_own_tools"]) is not bool:
            raise ValueError("Rocko uses its CLI's own tools must be true or false")
        result["rocko_cli_own_tools"] = value["rocko_cli_own_tools"]
    if "worker_image_starts_comfy" in value:  # imgfix2 (A)
        if type(value["worker_image_starts_comfy"]) is not bool:
            raise ValueError("A worker's image tool starts ComfyUI when none is running must be true or false")
        result["worker_image_starts_comfy"] = value["worker_image_starts_comfy"]
    if "cli_job_tools_codex" in value:  # codextools1 (C)
        if type(value["cli_job_tools_codex"]) is not bool:
            raise ValueError("Codex jobs get AR's tools must be true or false")
        result["cli_job_tools_codex"] = value["cli_job_tools_codex"]
    if "self_build_candidate_limit" in value:  # sbfix1 (3)
        result["self_build_candidate_limit"] = _integer(value["self_build_candidate_limit"],
            "Self-build candidates per request", 1, 8)
    if "chat_approval_answer_minutes" in value:  # approve1 (B)
        result["chat_approval_answer_minutes"] = _integer(value["chat_approval_answer_minutes"],
            "Minutes an approval card waits for an answer before it is declined", 1, 1440)
    if "safety_self_install" in value:
        if type(value["safety_self_install"]) is not bool:
            raise ValueError("Safety self-install must be true or false")
        result["safety_self_install"] = value["safety_self_install"]
    if "unrestricted_browser" in value:
        if type(value["unrestricted_browser"]) is not bool:
            raise ValueError("Unrestricted browser mode must be true or false")
        result["unrestricted_browser"] = value["unrestricted_browser"]
    if "cli_cache_sessions" in value:
        if type(value["cli_cache_sessions"]) is not bool:
            raise ValueError("CLI cache reuse must be true or false")
        result["cli_cache_sessions"] = value["cli_cache_sessions"]
    if "full_auto_copy_in" in value:
        if type(value["full_auto_copy_in"]) is not bool:
            raise ValueError("Full auto copy-in must be true or false")
        result["full_auto_copy_in"] = value["full_auto_copy_in"]
    if "idea_stance" in value:  # Source311a: only the default; a request's brief and steering lead.
        from .task_brief import STANCES
        if value["idea_stance"] not in STANCES:
            raise ValueError("How open Rocko is to reviewers' ideas must be open, balanced or strict")
        result["idea_stance"] = value["idea_stance"]
    if "full_auto_follow_ups" in value:  # Source309a
        if type(value["full_auto_follow_ups"]) is not bool:
            raise ValueError("Follow-up work by itself must be true or false")
        result["full_auto_follow_ups"] = value["full_auto_follow_ups"]
    if "fast_path" in value:
        if type(value["fast_path"]) is not bool:
            raise ValueError("Fast path must be true or false")
        result["fast_path"] = value["fast_path"]
    if "cli_prewarm" in value:
        if type(value["cli_prewarm"]) is not bool:
            raise ValueError("Reading CLI programs at startup must be true or false")
        result["cli_prewarm"] = value["cli_prewarm"]
    if "cli_tool_discovery_seconds" in value:
        result["cli_tool_discovery_seconds"] = _integer(value["cli_tool_discovery_seconds"],
                                                        "Seconds for an account to discover its tools", 1, 300)
    if "quote_memory_after_reply" in value:
        if type(value["quote_memory_after_reply"]) is not bool:
            raise ValueError("Conversation quote memory timing must be true or false")
        result["quote_memory_after_reply"] = value["quote_memory_after_reply"]
    if "network_wait_seconds" in value:
        # Source253: how long a call waits for the host's network before another route is tried. 0: no wait.
        result["network_wait_seconds"] = _integer(
            value["network_wait_seconds"], "Wait for the network before switching models", 0, 900)
    if "cli_avoid_near_limit" in value:  # Source332a review F11; B1: one of four choices, or an old true/false.
        from .cli_route_spread import NEAR_LIMIT_CHOICES
        if type(value["cli_avoid_near_limit"]) is not bool and value["cli_avoid_near_limit"] not in NEAR_LIMIT_CHOICES:
            raise ValueError("What a CLI login near its limit does must be " + ", ".join(NEAR_LIMIT_CHOICES))
        result["cli_avoid_near_limit"] = value["cli_avoid_near_limit"]
    for field, (_, _, low, high) in ROUTE_WAIT_SETTINGS.items():  # Source332a review: the route waits.
        if field in value:
            result[field] = _integer(value[field], field.replace("_", " ").capitalize(), low, high)
    if "backup_order" in value:  # Source333a: a preset's name or a custom order; a bad one is never saved.
        from .backup_order import parse
        if not isinstance(value["backup_order"], str):  # Second review B7: a null or a list is refused cleanly.
            raise ValueError("The backup order must be a preset name or a list of entries")
        parse(value["backup_order"])
        result["backup_order"] = value["backup_order"].strip()
    if "log_history_days" in value:  # Source340a
        from .operation_debug_log import LOG_HISTORY_DAYS_RANGE
        result["log_history_days"] = _integer(value["log_history_days"], "Days of log history",
                                              *LOG_HISTORY_DAYS_RANGE)
    if "project_copy_days" in value:  # A1: 0 never clears a copy by itself.
        from .workspace_copy_retirement import PROJECT_COPY_DAYS_RANGE
        result["project_copy_days"] = _integer(value["project_copy_days"], "Days before an unused project copy is "
                                               "cleared", *PROJECT_COPY_DAYS_RANGE)
    if "log_disk_cap_mb" in value:  # Source340a
        from .operation_debug_log import LOG_DISK_CAP_MB_RANGE
        result["log_disk_cap_mb"] = _integer(value["log_disk_cap_mb"], "Disk for logs (MB)", *LOG_DISK_CAP_MB_RANGE)
    if "log_detail" in value:  # Source341a
        from .log_detail import LEVELS
        if value["log_detail"] not in LEVELS:
            raise ValueError("Log detail must be normal or full")
        result["log_detail"] = value["log_detail"]
    if "local_worker_thinking" in value:  # thinkfit1
        from .model_thinking import LEVELS
        if value["local_worker_thinking"] not in LEVELS:
            raise ValueError("Local worker thinking must be off, low or model default")
        result["local_worker_thinking"] = value["local_worker_thinking"]
    if "payload_folder" in value:  # Baby step 8 (W2)
        result["payload_folder"] = payload_folder(value["payload_folder"])
    if "payload_address" in value:  # Baby step 8 (W2)
        result["payload_address"] = payload_address(value["payload_address"])
    if "old_engine_copies" in value:  # Source350
        result["old_engine_copies"] = _integer(value["old_engine_copies"], "Older engine copies kept",
                                               *OLD_ENGINE_COPIES_RANGE)
    if "storage_keeper" in value:  # storage-engine part 3
        if type(value["storage_keeper"]) is not bool:
            raise ValueError("Automatic storage cleanup must be true or false")
        result["storage_keeper"] = value["storage_keeper"]
    if {"orchestrator_levels", "orchestrator_level_default", "ask_before_raising_level"} & set(value):  # perm-levels
        from .orchestrator_levels import normalize_fields
        result.update(normalize_fields(value))
    for field in ("keep_media_days", "keep_media_gb", "keep_work_days", "keep_update_rollbacks", "min_free_gb"):
        if field in value:  # storage-engine: the words and ranges are storage_cleanup's.
            from .storage_cleanup import KEEP_SETTINGS
            label, low, high = KEEP_SETTINGS[field]
            result[field] = _integer(value[field], label, low, high)
    if "page_poll_rows" in value:  # Source340a
        if value["page_poll_rows"] not in ("own_log", "sampled", "off"):
            raise ValueError("Rows of the page's timed reads must be own_log, sampled or off")
        result["page_poll_rows"] = value["page_poll_rows"]
    if "routing_update_recent_days" in value:
        # Source216: how recently an agent must have been used for the background pass to move it after an update.
        result["routing_update_recent_days"] = _integer(
            value["routing_update_recent_days"], "Background routing update window", 0, 365)
    if "full_auto_skip_stops" in value:
        stops = value["full_auto_skip_stops"]
        if (not isinstance(stops, list) or any(not isinstance(stop, str) for stop in stops)
                or len(set(stops)) != len(stops) or not set(stops) <= set(FULL_AUTO_STOPS)):
            raise ValueError("Full auto stops to run without asking must be a list of: " + ", ".join(FULL_AUTO_STOPS))
        if stops:
            result["full_auto_skip_stops"] = sorted(stops)
    if "full_auto_never_asks" in value:
        if value["full_auto_never_asks"] != UNLOCK_WORD:
            raise ValueError("To let Full auto run every stop without asking, type UNLOCK")
        result["full_auto_never_asks"] = UNLOCK_WORD
    if "copy_from_folders" in value:
        folders = value["copy_from_folders"]
        if not isinstance(folders, list) or len(folders) > MAX_COPY_FOLDERS:
            raise ValueError(f"Folders Rocko may copy from must be a list of at most {MAX_COPY_FOLDERS}")
        unique = {}
        for item in folders:
            folder = copy_folder(item)
            unique.setdefault(folder.lower(), folder)
        result["copy_from_folders"] = sorted(unique.values(), key=str.lower)
    for key, label in (("cli_worker_tools", "Workers on CLI routes use"),
                       ("cli_reviewer_tools", "Reviewers on CLI routes use")):
        if key in value:
            if value[key] not in CLI_TOOL_MODES:
                raise ValueError(f"{label} must be ar (AR tools) or own (their own tools)")
            result[key] = value[key]
    if "cli_worker_tools_routes" in value:
        routes = value["cli_worker_tools_routes"]
        if not isinstance(routes, Mapping) or len(routes) > 64 or any(mode not in CLI_TOOL_MODES
                                                                      for mode in routes.values()):
            raise ValueError("Per-route worker tools must map at most 64 CLI routes to ar or own")
        result["cli_worker_tools_routes"] = {bounded_identifier(route, "route"): mode
                                             for route, mode in sorted(routes.items())}
    if "cli_job_internet" in value:
        if type(value["cli_job_internet"]) is not bool:
            raise ValueError("Internet for CLI workers must be true or false")
        result["cli_job_internet"] = value["cli_job_internet"]
    if "cli_self_build_job" in value:  # way2-2
        if type(value["cli_self_build_job"]) is not bool:
            raise ValueError("Self-builds written by a CLI job must be true or false")
        result["cli_self_build_job"] = value["cli_self_build_job"]
    if "cli_own_hosts" in value:
        hosts = value["cli_own_hosts"]
        if not isinstance(hosts, Mapping) or not set(hosts) <= set(CLI_JOB_PROVIDERS):
            raise ValueError("CLI own-hosts lists are kept for " + ", ".join(CLI_JOB_PROVIDERS))
        lists = {}
        for provider, listed in sorted(hosts.items()):
            if (not isinstance(listed, list) or len(listed) > MAX_OWN_HOSTS
                    or any(not isinstance(host, str)
                           or not _HOST.fullmatch(host.lower().rstrip(".").removeprefix("*.")) for host in listed)):
                raise ValueError(f"The {provider} own-hosts list must be at most {MAX_OWN_HOSTS} host names, "
                                 "such as api.example.com (or *.example.com for its subdomains)")
            lists[provider] = sorted({host.lower().rstrip(".") for host in listed})
        result["cli_own_hosts"] = lists
    if "cli_job_command_minutes" in value:
        # Source320a: how long an own-tools job's commands may work without one new result (start: 60).
        result["cli_job_command_minutes"] = _integer(
            value["cli_job_command_minutes"], "Minutes a CLI job's commands may work without a new result", 10, 240)
    if "host_review_files_over" in value:
        # Auditor 183000 item 6 (A): the host adds a review when a change edits more than this many files (or has no
        # test command).
        result["host_review_files_over"] = _integer(
            value["host_review_files_over"], "Add a review when a change edits more files than", 0, 64)
    # Preserve the exact normalized shape/hash of older saved documents.
    if "model_temperature" in value:
        temperature = value["model_temperature"]
        if temperature is not None and (type(temperature) not in (int, float)
                or not math.isfinite(temperature) or not 0 <= temperature <= 2):
            raise ValueError("Model temperature must be between 0 and 2")
        result["model_temperature"] = temperature
    if "chat_earlier_tool_results" in value:
        mode = value["chat_earlier_tool_results"]
        if mode not in ("off", "references"):
            raise ValueError("Earlier tool results must be off or references")
        result["chat_earlier_tool_results"] = mode
    if "self_index" in value:
        if value["self_index"] not in ("auto", "on_demand"):
            raise ValueError("Self index must be auto or on_demand")
        result["self_index"] = value["self_index"]
    if "chat_history_budget" in value:
        budget = value["chat_history_budget"]
        if budget not in ("auto", "economy") and (type(budget) is not int or budget < (1 if reading_saved else 2048)):
            raise ValueError("Chat history budget must be auto, economy or a whole number of at least 2,048 tokens")
        result["chat_history_budget"] = budget
    if "chat_max_output_tokens" in value:
        ceiling = value["chat_max_output_tokens"]
        if ceiling is not None:
            _integer(ceiling, "Primary chat reply limit", 1, 32768)
        result["chat_max_output_tokens"] = ceiling
    if "model_timeout_seconds" in value:
        timeout = value["model_timeout_seconds"]
        if timeout is not None:
            _integer(timeout, "Model call timeout", 1, 3600)
        result["model_timeout_seconds"] = timeout
    if "lm_studio" in value:
        connection = value["lm_studio"]
        if connection is not None:
            if not isinstance(connection, Mapping) or set(connection) != {"endpoint", "windows_python"}:
                raise ValueError("LM Studio requires endpoint and windows_python fields")
            endpoint, executable = connection["endpoint"], connection["windows_python"]
            if (not isinstance(endpoint, str) or len(endpoint) > 2048
                    or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in endpoint)):
                raise ValueError("LM Studio server URL is invalid")
            address = urlsplit(endpoint)
            try:
                port = address.port
            except ValueError as exc:
                raise ValueError("Use the LM Studio server origin without credentials, /v1, query or fragment") from exc
            if (address.scheme != "http" or not address.hostname
                    or address.username is not None or address.password is not None
                    or address.path not in {"", "/"} or address.query or address.fragment
                    or port == 0):
                raise ValueError("Use the LM Studio server origin without credentials, /v1, query or fragment")
            if (not isinstance(executable, str) or len(executable) > 4096
                    or executable != executable.strip()
                    or any(ord(c) < 32 or ord(c) == 127 for c in executable)):
                raise ValueError("Windows Python path is invalid")
            if executable:
                path = PurePosixPath(executable)
                if (not path.is_absolute() or path.suffix.lower() != ".exe" or ".." in path.parts
                        or "\\" in executable or address.hostname not in {"127.0.0.1", "localhost"}):
                    raise ValueError("Windows bridge requires a loopback URL and an absolute WSL path to Python.exe")
            connection = {"endpoint": endpoint, "windows_python": executable}
        result["lm_studio"] = connection
    return result


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


class HarnessSettingsStore:
    def __init__(self, state_root):
        self.store = DurableJobDocumentStore(
            settings_store_path(state_root, "harness-settings.sqlite3", saved_table="job_document_changes"))

    def _snapshot(self, row):
        if row.document_schema != DOCUMENT_SCHEMA or row.document_schema_version != 1 or row.deleted:
            raise JobDocumentIntegrityError("Harness settings document schema is invalid")
        try:
            settings = normalize_settings(row.document, reading_saved=True)
        except (TypeError, ValueError) as exc:
            raise JobDocumentIntegrityError("Saved harness settings are invalid") from exc
        return {"revision": row.revision, "settings": settings, "sha256": _hash(settings)}

    def snapshot(self):
        try:
            return self._snapshot(self.store.load(DOCUMENT_ID, include_deleted=True))
        except KeyError:
            value = defaults()
            return {"revision": 0, "settings": value, "sha256": _hash(value)}

    @contextmanager
    def guard_effect_preparation(self):
        """Order the live permission check and preparation against SQLite settings commits."""
        with self.store._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield  # Closing the connection releases the writer reservation.

    def save(self, settings, *, expected_revision, command_id, actor_id, before_commit=None):
        settings = normalize_settings(settings)
        _integer(expected_revision, "Expected revision", 0, MAX_REVISIONS - 1)
        bounded_identifier(command_id, "command_id")
        bounded_identifier(actor_id, "actor_id")
        # Scope command receipts to the actor without retaining arbitrary strings
        # in document IDs. The durable store checks exact payload identity and
        # runs before_commit once inside BEGIN IMMEDIATE right before COMMIT.
        command = "harness-" + _hash([actor_id, command_id])
        if expected_revision == 0:
            row = self.store.create(DOCUMENT_ID, settings, document_schema=DOCUMENT_SCHEMA,
                document_schema_version=1, command_id=command, before_commit=before_commit)
        else:
            row = self.store.save(DOCUMENT_ID, settings, expected_revision=expected_revision,
                command_id=command, before_commit=before_commit)
        from .harness_settings_live import changed
        changed()  # Live readers take the saved settings again (harness_settings_live); never raises.
        return self._snapshot(row)


def primary_endpoint(settings, endpoint_routes):
    """Resolve one explicit saved primary; never select an arbitrary first route."""
    from .endpoint_configuration import normalize_endpoint_configurations
    reference = settings.get("primary_route_ref")
    if reference is None:
        return None
    for route in normalize_endpoint_configurations(endpoint_routes):
        if route["route_ref"] == reference:
            return route
    raise ValueError("The primary endpoint is missing; clear the primary selection before removing it")


def person_only_values(settings):
    """Compare settings protected from ordinary task grants by meaning. An explicit off equals leaving it out."""
    return {"safety_self_install": settings.get("safety_self_install") is True,
            "full_auto_skip_stops": sorted(settings.get("full_auto_skip_stops") or ()),
            "full_auto_never_asks": settings.get("full_auto_never_asks") == UNLOCK_WORD,
            "unrestricted_browser": settings.get("unrestricted_browser") is True,
            "windows_python": (settings.get("lm_studio") or {}).get("windows_python", ""),
            "payload_folder": settings.get("payload_folder"),  # Baby step 8 (W2a C1)
            "payload_address": settings.get("payload_address")}


def unrestricted_browser_enabled(settings) -> bool:
    """True only when the user explicitly persisted unrestricted_browser=True."""
    return isinstance(settings, Mapping) and settings.get("unrestricted_browser") is True


def person_only_changes(before, after):
    """setparity1: the PERSON_ONLY_SETTINGS keys a save from `before` to `after` changes, in their order."""
    old, new = person_only_values(before), person_only_values(after)
    return [key for key in PERSON_ONLY_SETTINGS if old[key] != new[key]]


def startup_environment(snapshot, environment, *, endpoint_routes=()):
    """Return only allowlisted data for export; never shell code or credentials."""
    settings = normalize_settings(snapshot["settings"], reading_saved=True)
    changes, overridden = {}, []
    if settings.get("primary_route_ref") is not None:
        if any(key.startswith("AR_HARNESS_WORKER_") for key in environment):
            overridden.append("primary_route_ref")
        else:
            if environment.get("AR_ENDPOINT_MODEL_POOL", "").strip():
                raise ValueError("A startup endpoint pool override cannot select a saved primary endpoint")
            primary = primary_endpoint(settings, list(endpoint_routes))
            fields = {"provider_id": "PROVIDER_ID", "endpoint": "ENDPOINT", "model": "MODEL",
                      "privacy": "PRIVACY", "context_tokens": "CONTEXT_TOKENS",
                      "capacity": "DECLARED_CAPACITY", "credential_ref": "CREDENTIAL_REF",
                      "timeout_seconds": "TIMEOUT_SECONDS"}
            changes["AR_HARNESS_WORKER_TRANSPORT"] = "openai_compatible"
            for field, suffix in fields.items():
                if primary[field] is not None:
                    changes["AR_HARNESS_WORKER_" + suffix] = str(primary[field])
            changes["AR_HARNESS_PRIMARY_ROUTE_REF"] = primary["route_ref"]
    local = settings.get("primary_local_setup")
    if local is not None:
        from .local_primary import LOCAL_PRIMARY_ENV
        from .inference_model_contracts import InferenceModelLaunchConfiguration
        if any(key.startswith("AR_HARNESS_WORKER_") for key in environment) or LOCAL_PRIMARY_ENV in environment:
            overridden.append("primary_local_setup")
        else:
            configuration = InferenceModelLaunchConfiguration.from_dict(local)
            changes[LOCAL_PRIMARY_ENV] = json.dumps(configuration.as_dict(), separators=(",", ":"))
            changes.update({"AR_HARNESS_WORKER_TRANSPORT": "openai_compatible",
                "AR_HARNESS_WORKER_PROVIDER_ID": "agent-rocko-local",
                "AR_HARNESS_WORKER_ENDPOINT": f"http://127.0.0.1:{configuration.port}/v1",
                "AR_HARNESS_WORKER_MODEL": configuration.served_model_id,
                "AR_HARNESS_WORKER_PRIVACY": "local_only",
                "AR_HARNESS_WORKER_CONTEXT_TOKENS": str(configuration.request_context_tokens),
                "AR_HARNESS_WORKER_DECLARED_CAPACITY": str(configuration.capacity)})
    for role, row in settings["cli"].items():
        prefix = f"AR_HARNESS_{role.upper()}_"
        # Treat a launch role as a unit: never mix a CLI model with an API route.
        if any(key.startswith(prefix) for key in environment):
            overridden.append(f"cli.{role}")
            continue
        for field, suffix in CLI_SUFFIXES.items():
            if field in row:
                changes[prefix + suffix] = str(row[field])
    for key, field, value in (
        ("AR_HARNESS_POOL_PROVIDER_SLOTS", "provider_limits", " ".join(f"{k}={v}" for k, v in settings["provider_limits"].items())),
        ("AR_HARNESS_BACKGROUND_SLOTS", "background_slots", settings["background_slots"]),
        ("AR_HARNESS_MODEL_TIMEOUT_SECONDS", "model_timeout_seconds", settings.get("model_timeout_seconds")),
        ("AR_HARNESS_MODEL_TEMPERATURE", "model_temperature", settings.get("model_temperature")),
        ("AR_HARNESS_CHAT_EARLIER_TOOL_RESULTS", "chat_earlier_tool_results", settings.get("chat_earlier_tool_results")),
        ("AR_HARNESS_SELF_INDEX", "self_index", settings.get("self_index")),
        ("AR_HARNESS_CHAT_HISTORY_BUDGET", "chat_history_budget", settings.get("chat_history_budget")),
        ("AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS", "chat_max_output_tokens", settings.get("chat_max_output_tokens")),
        ("AR_HARNESS_BACKUP_HELD_PROVIDERS", "backup_held_providers", " ".join(settings.get("backup_held_providers", []))),
        ("AR_HARNESS_MANUAL_ROUTING_UPDATES", "manual_routing_updates", "1" if settings.get("manual_routing_updates") else None),
        # Source224: on by default (the user, 2026-11-05: "mix it up more"); only an explicit off is exported.
        ("AR_HARNESS_SPREAD_CLI_WORK", "spread_cli_work", "0" if settings.get("spread_cli_work") is False else None),
        ("AR_HARNESS_CLI_SAVE_FOR_LAST", "cli_save_for_last", " ".join(settings.get("cli_save_for_last", []))),
        # Source332a review F11: on by default; only an explicit off is exported. B1: a chosen other choice by name.
        ("AR_HARNESS_CLI_AVOID_NEAR_LIMIT", "cli_avoid_near_limit",
         "0" if settings.get("cli_avoid_near_limit") in (False, "ignore") else
         settings["cli_avoid_near_limit"] if settings.get("cli_avoid_near_limit") in ("saved_last", "ar_decides")
         else None),
        # Source332a review: the route waits; only a chosen value is exported.
        *((env, field, settings.get(field)) for field, (env, *_) in ROUTE_WAIT_SETTINGS.items()),
        # Source333a: "as today" unless chosen. A backup reads the saved value live; this is the start-up value.
        ("AR_HARNESS_BACKUP_ORDER", "backup_order", settings.get("backup_order") or None),
        # Source216: 7 days unless saved; 0 is exported too (none in the background).
        # Source253: 180 seconds by default; only a chosen value is exported.
        ("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds", settings.get("network_wait_seconds")),
        ("AR_HARNESS_ROUTING_UPDATE_RECENT_DAYS", "routing_update_recent_days",
         settings.get("routing_update_recent_days")),
        # Source340a: 7 days, 2048 MB and own_log unless chosen; only a chosen value is exported.
        ("AR_LOG_HISTORY_DAYS", "log_history_days", settings.get("log_history_days")),
        ("AR_LOG_DISK_CAP_MB", "log_disk_cap_mb", settings.get("log_disk_cap_mb")),
        ("AR_HARNESS_PROJECT_COPY_DAYS", "project_copy_days", settings.get("project_copy_days")),  # A1: 7 unless chosen.
        ("AR_LOG_PAGE_POLL_ROWS", "page_poll_rows", settings.get("page_poll_rows")),
        ("AR_LOG_DETAIL", "log_detail", settings.get("log_detail")),  # Source341a: full unless chosen.
        # Baby step 8 (W2): only a chosen folder or address is exported.
        (PAYLOAD_FOLDER_ENV, "payload_folder", settings.get("payload_folder")),
        (PAYLOAD_ADDRESS_ENV, "payload_address", settings.get("payload_address")),
        (OLD_ENGINE_COPIES_ENV, "old_engine_copies", settings.get("old_engine_copies")),  # Source350: 0 unless chosen.
        # On by default (the user, 2026-11-02): only an explicit off is exported.
        ("AR_HARNESS_PAID_REVIEWER_BACKUPS", "paid_reviewer_backups",
         "0" if settings.get("paid_reviewer_backups") is False else None),
        # Off by default (the user, 2026-11-03: "Wait for me"): only an explicit on is exported.
        ("AR_HARNESS_SAFETY_SELF_INSTALL", "safety_self_install",
         "1" if settings.get("safety_self_install") is True else None),
        # On by default (the user, 2026-11-04): only an explicit off is exported.
        ("AR_HARNESS_CLI_CACHE_SESSIONS", "cli_cache_sessions",
         "0" if settings.get("cli_cache_sessions") is False else None),
        # On by default (the user, 2026-11-04: "Copy in freely"): only an explicit off is exported.
        ("AR_HARNESS_FULL_AUTO_COPY_IN", "full_auto_copy_in",
         "0" if settings.get("full_auto_copy_in") is False else None),
        # Source309a: on by default; read live, and only an explicit off is exported (the start-up fallback).
        (FULL_AUTO_FOLLOW_UPS_ENV, "full_auto_follow_ups",
         "0" if settings.get("full_auto_follow_ups") is False else None),
        # On by default (auditor 165821, under the user's blessing): only an explicit off is exported.
        ("AR_HARNESS_FAST_PATH", "fast_path", "0" if settings.get("fast_path") is False else None),
        # Phase 2: 3 unless saved; only a chosen value is exported (0 is exported too).
        (HOST_REVIEW_FILES_OVER_ENV, "host_review_files_over", settings.get("host_review_files_over")),
        # Source202: on by default; only an explicit off is exported.
        ("AR_NATIVE_CLI_PREWARM", "cli_prewarm", "0" if settings.get("cli_prewarm") is False else None),
        # Source208: after the reply by default; only an explicit before-the-reply is exported.
        ("AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY", "quote_memory_after_reply",
         "0" if settings.get("quote_memory_after_reply") is False else None),
        # Source218: each stop asks by default; only the stops the person chose are exported.
        (FULL_AUTO_SKIP_STOPS_ENV, "full_auto_skip_stops", " ".join(settings.get("full_auto_skip_stops", []))),
        # Source218: off by default; on only after the person typed UNLOCK in Settings.
        (FULL_AUTO_NEVER_ASKS_ENV, "full_auto_never_asks",
         "1" if settings.get("full_auto_never_asks") == UNLOCK_WORD else None),
    ):
        if value is None or value == "":
            continue
        if key in environment:
            overridden.append(field)
        else:
            changes[key] = str(value)
    connection = settings.get("lm_studio")
    if connection is not None:
        if any(key in environment for key in ("AR_LM_STUDIO_ENDPOINT", "AR_LM_STUDIO_WINDOWS_PYTHON")):
            overridden.append("lm_studio")
        else:
            changes["AR_LM_STUDIO_ENDPOINT"] = connection["endpoint"]
            changes["AR_LM_STUDIO_WINDOWS_PYTHON"] = connection["windows_python"]
    has_primary = bool(settings["cli"]) or settings.get("primary_route_ref") is not None or local is not None
    if has_primary and "AR_ENABLE_MODEL_HARNESS" not in environment:
        changes["AR_ENABLE_MODEL_HARNESS"] = "1"
    effective = {**environment, **changes}
    if has_primary and effective.get("AR_ENABLE_MODEL_HARNESS", "0").lower() in {"1", "true", "yes", "on"}:
        for role in ("worker", "reviewer"):
            prefix = f"AR_HARNESS_{role.upper()}_"
            if role == "reviewer" and not any(key.startswith(prefix) for key in effective):
                continue
            if effective.get(prefix + "TRANSPORT", "openai_compatible").lower() == "openai_compatible" and not effective.get(prefix + "ENDPOINT", "").strip():
                raise ValueError("Choose a primary connection; each explicitly configured API role needs an endpoint")
    changes[STATUS_ENV] = json.dumps({"revision": snapshot["revision"], "sha256": snapshot["sha256"], "overridden": overridden, "applied_keys": sorted(changes)}, separators=(",", ":"))
    return changes


CLI_PROVIDER_IDS = {
    "codex_cli": "openai.codex-cli", "grok_cli": "xai.grok-cli",
    "claude_agent_sdk": "anthropic.claude-sdk", "antigravity_cli": "google.antigravity-cli",
}


def resource_inputs(environment):
    phases = {}
    for role in ("worker", "reviewer"):
        prefix = f"AR_HARNESS_{role.upper()}_"
        transport = environment.get(prefix + "TRANSPORT", "openai_compatible").lower()
        if transport == "openai_compatible":
            provider = environment.get(prefix + "PROVIDER_ID", role)
        elif transport in CLI_PROVIDER_IDS:
            provider = CLI_PROVIDER_IDS[transport]
        else:
            raise ValueError("Unsupported harness transport")
        phases[role] = provider
    phases["chat"] = phases["worker"]
    slots = {}
    for pair in environment.get("AR_HARNESS_POOL_PROVIDER_SLOTS", "").split():
        provider, count = pair.split("=")
        if provider in slots:
            raise ValueError("Provider limit appears more than once")
        slots[provider] = int(count)
    return {"phase_provider_ids": phases, "background_slots": int(environment.get("AR_HARNESS_BACKGROUND_SLOTS", "1")),
            "pool_provider_slots": slots}
