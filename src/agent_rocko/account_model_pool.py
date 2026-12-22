"""Project release-bound CLI catalog metadata and saved pool preferences into executable routes."""
from __future__ import annotations

import hashlib
import re

NAMES = {"claude_agent_sdk": "Claude", "codex_cli": "Codex", "grok_cli": "Grok", "antigravity_cli": "Antigravity"}
LIMITS = ("capacity", "context_tokens", "timeout_seconds", "reasoning_effort")
KNOWN_EFFORTS = {
    "codex_cli": {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"},
    "claude_agent_sdk": {"low", "medium", "high", "xhigh", "max"},
    "grok_cli": {"low", "medium", "high", "xhigh"},
    "antigravity_cli": {"low", "medium", "high", "xhigh", "max"},
}
PREFERENCE_LABEL = "Add this account's models automatically"


def recommended_models(transport, models):
    light = {"mini", "small", "lite", "fast", "flash", "spark", "nano", "haiku", "instant",
             "vision", "image", "audio", "voice", "embedding", "embeddings", "search", "instruct", "specialized"}
    def family(row):
        # Numeric release suffixes do not describe purpose. Extra named editions of a listed base do.
        return tuple(re.findall(r"[a-z]+", row["model"].casefold()))
    def release(row):
        # An edition belongs to the base of its own release; an older base never claims a newer model.
        return tuple(re.findall(r"[0-9]+(?:[.][0-9]+)*", row["model"]))
    families = {(family(row), release(row)) for row in models}
    general, marked = [], set()
    for row in models:
        words = set(re.findall(r"[a-z]+", (row["model"] + " " + row["display_name"]).casefold()))
        tier = row.get("tier", "").casefold()
        purpose = row.get("purpose", "").casefold()
        names = family(row)
        edition = any((names[:i], release(row)) in families for i in range(1, len(names)))
        if (words & light or (edition and not tier and not purpose)
                or (purpose and purpose not in {"general", "general-purpose", "general purpose", "chat"})
                or tier in light or row.get("recommended") is False):
            continue
        if row.get("recommended") or tier in {"flagship", "frontier", "top", "premium", "opus", "fable"}:
            marked.add(row["model"])
        elif not tier:
            general.append(row)
            if transport == "claude_agent_sdk" and words & {"opus", "fable"}:
                marked.add(row["model"])
    if marked or not general:
        return marked
    efforts = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
    def capability(row):
        return max((i for i, level in enumerate(efforts, 1) if level in (row.get("reasoning_efforts") or ())), default=0)
    peak = max(map(capability, general))
    best = [r for r in general if capability(r) == peak]
    # A known lighter sibling gives a family comparison. Equally capable general editions give none.
    if len(best) == 1 and (len(general) > 1 or any(
            r is not best[0] and r["model"].casefold().split("-")[0] == best[0]["model"].casefold().split("-")[0]
            for r in models)):
        return {best[0]["model"]}
    return set()


def label_catalog(catalog):
    """The existing account form renders display_name; keep its model value and release facts intact."""
    for transport, info in catalog.items():
        marked = recommended_models(transport, info["models"])
        if info["models"] and not marked:
            info["detail"] = (info.get("detail", "") + f" No recommendation data from {NAMES[transport]}.").strip()
        info["models"] = [dict(row, display_name="Recommended for master - " + row["display_name"],
                               recommended=True) if row["model"] in marked else {k: v for k, v in row.items() if k != "recommended"}
                          for row in info["models"]]
    return catalog


def generated_id(transport, model):
    digest = hashlib.sha256(model.encode()).hexdigest()[:24]
    return f"{NAMES[transport].lower()}-model-{digest}"


def preferences(value):
    fields = {"automatic", "disabled", "edits", "capacities", "slots"}
    if not isinstance(value, dict) or set(value) - fields:
        raise ValueError("Invalid account pool preferences")
    if any(not isinstance(value.get(key, {}), dict) for key in fields - {"disabled"}):
        raise ValueError("Account model preferences must be objects")
    prefs = {key: dict(value.get(key, {})) for key in fields - {"disabled"}}
    disabled = value.get("disabled", [])
    if not isinstance(disabled, list):
        raise ValueError("Disabled account models must be a list")
    prefs["disabled"] = sorted(set(disabled))
    accounts = set(NAMES) | {t + "/reviewer" for t in NAMES}
    if any(k not in accounts or type(v) is not bool for k, v in prefs["automatic"].items()):
        raise ValueError("Unknown account or invalid automatic setting")
    if any(k not in accounts for k in prefs["capacities"]):
        raise ValueError("Unknown capacity account")
    for limit in [*prefs["capacities"].values(), *prefs["slots"].values()]:
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 64):
            raise ValueError("Capacity must be 1 to 64 or automatic")
    for identity in [*disabled, *prefs["edits"], *prefs["slots"]]:
        if not isinstance(identity, str) or not re.fullmatch(r"[a-z][a-z0-9._-]{0,63}", identity):
            raise ValueError("Invalid account route ID")
    for changes in prefs["edits"].values():
        if not isinstance(changes, dict) or set(changes) - (set(LIMITS) - {"capacity"}):
            raise ValueError("Invalid account model edit")
    return prefs


def model_aliases(transport, models):
    """Map every selector to its catalog spelling; comparisons use case-folded identities."""
    aliases = {}
    for item in models:
        # Older Claude catalogs kept the SDK's resolved ID only in the account form label.
        suffix = re.search(r" \((claude-[a-zA-Z0-9._-]+)\)$", item["display_name"]) if transport == "claude_agent_sdk" else None
        canonical = item.get("resolved_model") or (suffix[1] if suffix else item["model"])
        aliases[item["model"].casefold()] = canonical
        aliases.setdefault(canonical.casefold(), canonical)
    if transport == "claude_agent_sdk":
        for family in ("opus", "sonnet", "haiku", "fable"):
            qualified = {k for k in aliases.values() if re.fullmatch(r"claude-" + family + r"(?:-[0-9]+)*", k.casefold())}
            if len(qualified) == 1:
                aliases.setdefault(family, qualified.pop())
        if "sonnet" in aliases:
            aliases.setdefault("configured-default", aliases["sonnet"])
    else:
        defaults = {aliases[row["model"].casefold()] for row in models if row.get("is_default")}
        if len(defaults) == 1:
            aliases.setdefault("configured-default", defaults.pop())
    return aliases


def project(manual, catalog, prefs, defaults, login_key, profiles=(), primary=None):
    """Saved custom rows own their IDs. Provider aliases share one executable entry per login."""
    rows, metadata, generated, accounts = [], {}, {}, {}
    for base in defaults:
        transport = base["transport"]
        saved = [r for r in manual if r["transport"] == transport]
        groups = {login_key(base): (transport, base)}
        reviewer = dict(base, profile="reviewer")
        if transport + "/reviewer" in prefs["automatic"]:
            groups.setdefault(login_key(reviewer), (transport + "/reviewer", reviewer))
        for r in [*saved, *(r for r in profiles if r["transport"] == transport)]:
            groups.setdefault(login_key(r), (transport + "/reviewer", dict(base, profile=r["profile"])))
        info = catalog.get(transport, {})
        known = info.get("status") in {"available", "stale"}
        models = info.get("models", []) if known else []
        spellings = model_aliases(transport, models)
        aliases = {name: model.casefold() for name, model in spellings.items()}
        labels, efforts = {}, {}
        for item in models:
            key = aliases[item["model"].casefold()]
            label = item["display_name"]
            if transport == "claude_agent_sdk":
                label = re.sub(r" \(claude-[a-zA-Z0-9._-]+\)$", "", label, flags=re.I)
            labels.setdefault(key, label)
            # The levels this release lists for the model, so a pool status names each model's choices.
            efforts.setdefault(key, [e for e in item.get("reasoning_efforts") or () if isinstance(e, str)])
        recommended = {aliases[m.casefold()] for m in recommended_models(transport, models)}
        for login, (account, template) in groups.items():
            automatic = prefs["automatic"].get(account, True)
            accounts[account] = {"automatic": automatic, "label": PREFERENCE_LABEL,
                "shared_sign_in": f"These models share one {NAMES[transport]} sign-in."}
            notes = []
            if info.get("status") != "available" and (models or info.get("catalog_present")):
                notes.append("Model list not refreshed.")
            if models and not recommended:
                notes.append(f"No recommendation data from {NAMES[transport]}.")
            accounts[account]["note"] = " ".join(notes)
            primary_key = None
            if primary and primary["transport"] == transport and login_key(primary) == login:
                name = primary["model"].casefold()
                primary_key = aliases.get(name, name)
            originals = [r for r in saved if login_key(r) == login]
            legacy = next((r for r in originals if r["id"] == base["id"] and
                           r["model"] == "configured-default" and r["profile"] == "worker"), None)
            limit = prefs["capacities"].get(account, next((r["capacity"] for r in originals), None))
            matches = {}
            by_model = {}
            def add(row, model_key, setting_id, *, explicit_saved=False):
                effort_key = (row.get("reasoning_effort") or "").strip().casefold()
                variant_key = (model_key, effort_key)
                if variant_key in matches:
                    metadata[matches[variant_key]["id"]]["aliases"].append(row["id"])
                    return
                if model_key == primary_key and primary.get("reasoning_effort"):
                    primary_effort = primary["reasoning_effort"].strip().casefold()
                    if not explicit_saved or not effort_key or effort_key == primary_effort:
                        row = dict(row, reasoning_effort=primary["reasoning_effort"])
                        variant_key = (model_key, primary_effort)
                        if variant_key in matches:
                            metadata[matches[variant_key]["id"]]["aliases"].append(row["id"])
                            return
                matches[variant_key] = row
                by_model.setdefault(model_key, row)
                rows.append(dict(row, capacity=limit))
                metadata[row["id"]] = {"route_id": row["id"], "account": account, "setting_id": setting_id, "model_key": model_key,
                    "catalog_name": labels.get(model_key), "reasoning_efforts": list(efforts.get(model_key, ())),
                    "shared_sign_in": accounts[account]["shared_sign_in"], "recommended": model_key in recommended,
                    "wire_model": spellings.get(model_key, model_key if row["model"] == "configured-default" else row["model"]), "listed": model_key in aliases.values(), "primary": model_key == primary_key, "aliases": [],
                    "list_note": accounts[account]["note"],
                    "enabled": setting_id not in prefs["disabled"], "model_slots": prefs["slots"].get(setting_id)}
            for row in originals:
                if row is legacy and (known or info.get("catalog_present") or not automatic):
                    continue
                model = "sonnet" if row["model"] == "configured-default" and transport == "claude_agent_sdk" else row["model"]
                add(row, aliases.get(model.casefold(), model.casefold()), row["id"], explicit_saved=True)
            legacy_used = False
            for item in sorted(models, key=lambda r: r["model"] in {"default", "configured-default"}):
                model = item["model"]
                key = aliases[model.casefold()]
                suffix = "-reviewer" if account != transport else ""
                setting_id = generated_id(transport, key) + suffix
                prior_ids = {generated_id(transport, spelling) + suffix for spelling in
                             [model, *(name for name, resolved in aliases.items() if resolved == key)]} - {setting_id}
                for old_id in sorted(prior_ids):
                    for field in ("edits", "slots"):
                        if old_id in prefs[field]:
                            prefs[field].setdefault(setting_id, prefs[field].pop(old_id))
                    if old_id in prefs["disabled"]:
                        prefs["disabled"].remove(old_id)
                        if setting_id not in prefs["disabled"]:
                            prefs["disabled"].append(setting_id)
                is_default = key == aliases.get("sonnet") if transport == "claude_agent_sdk" else item.get("is_default")
                use_legacy = legacy is not None and not legacy_used and (is_default or model == "configured-default")
                if key in by_model:
                    metadata[by_model[key]["id"]]["aliases"].extend([setting_id, *prior_ids])
                    if use_legacy:
                        legacy_used = True
                        metadata[by_model[key]["id"]]["legacy_id"] = legacy["id"]
                    continue
                identity = setting_id
                occupied = {r["id"] for r in manual if r is not legacy}
                while identity in occupied or identity in generated:
                    identity = generated_id(transport, "catalog/" + identity)
                row = dict(template, id=identity, model=model, capacity=limit, reasoning_effort=item["default_reasoning_effort"])
                if use_legacy:
                    legacy_used = True
                    row.update({k: legacy[k] for k in LIMITS if k != "capacity" and legacy[k] not in (None, "")})
                if automatic or key == primary_key:
                    generated[identity] = dict(row)
                    row_setting_id = identity if identity != setting_id else setting_id
                    row.update(prefs["edits"].get(row_setting_id, {}))
                    add(row, key, row_setting_id)
                    metadata[identity]["aliases"].extend(prior_ids)
                    if use_legacy:
                        metadata[identity]["legacy_id"] = legacy["id"]
            if legacy and (known or info.get("catalog_present")) and not legacy_used and any(legacy[k] != base[k] for k in LIMITS):
                add(legacy, "sonnet" if transport == "claude_agent_sdk" else legacy["model"], legacy["id"])
    # Preserve the person's order, including installations without a catalog.
    order = {r["id"]: i for i, r in enumerate(manual)}
    rows.sort(key=lambda r: order.get(r["id"], len(order)))
    return rows, metadata, generated, accounts
