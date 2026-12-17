"""localtools1: whether a route's model takes tool calls, found once and then known.

Kept in its own file beside the learned limits (gateway/route-tools.json, own cap), so it never evicts or rewrites a
learned window or ceiling, and an older AR that does not know this file leaves it alone. The same locked, atomic write
as route_limits (its _writer and _load are shared helpers; route-limits.json and its schema are not touched).

What is kept: "yes" (a tools check got a proper tool call, or an endpoint's model list says so) and "no" (a server
refused the tools field itself, named in its error's param or type, or an endpoint's model list says so). Nothing
else is kept: an answer in plain text, a bad call, no answer in time all stay "unknown", so the model is asked again at
its next start. AR's own start options give a firm "no" too, read again on every look and never kept.

Keys: a local model AR starts is keyed by its launch configuration's semantic_sha256 (model + start options), so a
changed model or option is checked again. A connected endpoint's model is keyed by a hash of provider, the full
normalized endpoint (base path included) and model, so two services on one host keep their own answers and no
address is written in the file. Only AR reads this file (route_tools, from the route listings); no model tool does.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

TOOLS_FILE = ("gateway", "route-tools.json")
MAX_TOOLS_ENTRIES = 256  # Its own cap; the oldest answer goes first, and an evicted one is only asked again.
TOOLS_VERDICTS = ("yes", "no")
TOOLS_REASONS = {
    "probe_called_tool": "a short tools check at its start answered with a proper tool call",
    "probe_refused_tools": "its server refused the tools field of a short tools check at its start",
    "advertised_yes": "its endpoint's model list says it takes tool calls",
    "advertised_no": "its endpoint's model list says it does not take tool calls",
    # Never kept: what AR's own start options say (inference_model_worker.local_tool_gate).
    "started_without_tool_parser": "AR starts it without a tool-call parser, so its server can't return tool calls",
    "started_without_tool_template": ("AR starts it without its chat template's tool calling (--jinja), so its "
                                      "server can't return tool calls"),
}
_KEPT = {"probe_called_tool": "yes", "advertised_yes": "yes", "probe_refused_tools": "no", "advertised_no": "no"}
_ADVERTISED = frozenset({"advertised_yes", "advertised_no"})
_HEX = frozenset("0123456789abcdef")


def _path(state_root):
    return Path(state_root).joinpath(*TOOLS_FILE)


def _sha(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def _valid(entry):
    if isinstance(entry, dict) and entry.get("source") in ("thinking", "facts"):
        return _valid_learned(entry)
    return (isinstance(entry, dict) and set(entry) == {"agent_tools", "reason", "group", "observed_at_ns", "source"}
            and entry["source"] == "tools" and entry["reason"] in _KEPT
            and entry["agent_tools"] == _KEPT[entry["reason"]]
            and isinstance(entry["group"], str) and len(entry["group"]) == 64 and set(entry["group"]) <= _HEX
            and type(entry["observed_at_ns"]) is int and entry["observed_at_ns"] > 0)


def local_tools_key(configuration_sha256):
    """One local model AR starts, with its exact start options."""
    return "local:" + str(configuration_sha256)


def lmstudio_tools_key(snapshot, endpoint):
    """ctxfit1 (d): one LM Studio load on one server (its normalized management endpoint, its model and the load
    options that change what a call meets: context, parallel predictions, shared cache), hashed, so no address is
    written; (key, group), or None for an unreadable snapshot or endpoint."""
    if not isinstance(snapshot, dict) or not isinstance(endpoint, str) or not endpoint:
        return None
    config = snapshot.get("load_config") or {}
    if not isinstance(snapshot.get("modelKey"), str) or type(snapshot.get("context_length")) is not int:
        return None
    group = _sha(["lmstudio", endpoint, snapshot["modelKey"], snapshot["context_length"],
                  config.get("maxParallelPredictions", 1), config.get("useUnifiedKvCache")])
    return "lmstudio:" + group, group


def endpoint_group(provider_id, endpoint):
    """One connected endpoint (provider and full normalized endpoint, base path included), hashed."""
    return _sha(["endpoint", provider_id, endpoint])


def endpoint_tools_key(provider_id, endpoint, model):
    """One model of one connected endpoint, hashed: never an address, account id or key in the file."""
    return "endpoint:" + _sha(["endpoint", provider_id, endpoint, model])


def _valid_learned(entry):
    """thinkfit1: a load's thinking verdict (source "thinking", key "thinking:" + its tools key) or a route's learned call
    facts (source "facts", key from model_thinking.facts_key). An older AR drops these entries and keeps the rest."""
    from .model_thinking import valid_facts, valid_verdict
    kind = entry["source"]
    return (set(entry) == {kind, "group", "observed_at_ns", "source"}
            and (valid_verdict(entry[kind]) if kind == "thinking" else valid_facts(entry[kind]))
            and isinstance(entry["group"], str) and len(entry["group"]) == 64 and set(entry["group"]) <= _HEX
            and type(entry["observed_at_ns"]) is int and entry["observed_at_ns"] > 0)


def _load(state_root):
    from .route_limits import _load as load_entries
    return load_entries(_path(state_root), _valid)


def tools_verdict(state_root, key):
    """The kept {agent_tools, reason, ...} for this key, or None (unknown)."""
    if state_root is None:
        return None
    entry = _load(state_root).get(key)
    return None if entry is None or entry.get("source") != "tools" else dict(entry)


def _write(state_root, change):
    """Run change(entries) -> bool under route_limits' file lock and write the file when it changed."""
    if state_root is None:
        return False
    try:
        import fcntl
    except ImportError:
        return False  # As for limits: nothing is written without a file lock (AR's server runs in its distro).
    from .native_cli_runtime import write_document
    from .route_limits import _CACHE, _CACHE_LOCK, _writer
    path = _path(state_root)
    with _writer(state_root, fcntl):
        entries = dict(_load(state_root))
        if not change(entries):
            return False
        while len(entries) > MAX_TOOLS_ENTRIES:
            del entries[min(entries, key=lambda name: entries[name]["observed_at_ns"])]
        write_document(path, {"schema_version": 1, "entries": entries})
        with _CACHE_LOCK:
            _CACHE.pop(path, None)
    return True


def record_tools(state_root, key, reason, group):
    """Keep one kept-kind answer (its verdict follows from the reason); True when it changed what is known."""
    if reason not in _KEPT:
        return False
    entry = {"agent_tools": _KEPT[reason], "reason": reason, "group": group,
             "observed_at_ns": max(time.time_ns(), 1), "source": "tools"}
    if not isinstance(key, str) or not key or not _valid(entry):
        return False

    def change(entries):
        old = entries.get(key)
        if old is not None and (old.get("reason"), old["group"]) == (reason, group):
            return False
        entries[key] = entry
        return True
    return _write(state_root, change)


def _record_learned(state_root, key, kind, value, group):
    entry = {kind: value, "group": group, "observed_at_ns": max(time.time_ns(), 1), "source": kind}
    if not isinstance(key, str) or not key or not _valid(entry):
        return False

    def change(entries):
        old = entries.get(key)
        if old is not None and old.get("source") == kind and old[kind] == value and old["group"] == group:
            return False
        entries[key] = entry
        return True
    return _write(state_root, change)


def record_thinking(state_root, key, verdict, group):
    """thinkfit1: keep one load's finished thinking probe beside its tools verdict (key "thinking:" + tools key)."""
    return _record_learned(state_root, "thinking:" + str(key), "thinking", verdict, group)


def thinking_verdict(state_root, key):
    """The kept thinking verdict of a load (by its tools key), or None (not probed yet)."""
    if state_root is None:
        return None
    entry = _load(state_root).get("thinking:" + str(key))
    return None if entry is None or entry.get("source") != "thinking" else dict(entry["thinking"])


def record_facts(state_root, key, facts):
    """thinkfit1: keep a local route's learned call facts (model_thinking.note_call writes them in the background)."""
    return _record_learned(state_root, key, "facts", facts, hashlib.sha256(str(key).encode("utf-8")).hexdigest())


def facts_entry(state_root, key):
    if state_root is None:
        return None
    entry = _load(state_root).get(key)
    return None if entry is None or entry.get("source") != "facts" else json.loads(json.dumps(entry["facts"]))


def keep_endpoint_flags(state_root, provider_id, endpoint, flags, *, complete):
    """A successful model list of one endpoint: {model: True/False/None}. A true or false flag is kept; a model listed
    without one has its kept advertised answer removed (withdrawn); when the list is complete, a model no longer
    listed has its advertised answer removed too. True when something changed."""
    group = endpoint_group(provider_id, endpoint)
    wanted = {endpoint_tools_key(provider_id, endpoint, model): flag for model, flag in flags.items()}

    def change(entries):
        changed = False
        for key, entry in list(entries.items()):
            if entry["group"] != group or entry.get("reason") not in _ADVERTISED:
                continue
            if (key in wanted and type(wanted[key]) is not bool) or (key not in wanted and complete):
                del entries[key]
                changed = True
        now = max(time.time_ns(), 1)
        for key, flag in wanted.items():
            if type(flag) is not bool:
                continue
            reason = "advertised_yes" if flag else "advertised_no"
            old = entries.get(key)
            if old is not None and old.get("reason") == reason and old["observed_at_ns"] == now:
                continue
            entries[key] = {"agent_tools": _KEPT[reason], "reason": reason, "group": group,
                            "observed_at_ns": now, "source": "tools"}
            changed = True
        return changed
    return _write(state_root, change)
