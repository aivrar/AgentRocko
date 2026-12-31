"""Bounded read answers of the model tools for a model caller (read-bounds, after L3).

Read answers that grow with the installation (engine presets, routes, team specs, saved setups, on-demand setups,
endpoint settings, the model catalog) outgrew the model's 64 KiB tool result. A model caller now gets a bounded
answer by default: the answer's own fields, with each list that grows replaced by a page of short rows (every row
when they fit), its total and next_offset. It pages with {"offset": n, "list": "<name>"}, reads one whole row with
{"item": "<id>"} and the unbounded answer with {"whole": true}. First-party pages and API callers that send none of
these fields get the full answer exactly as before. The row and page bounds are fleet status's own
(inference_fleet_status._bounded_items and _bounded_row): one mechanism, measured by encoded size.

A row too big for one answer comes back shortened, and the answer says which fields were cut. Where every action that
uses the row takes its id, that is enough. Where an action needs the row's content back and only this read gives it
(a saved load setup's configuration, an on-demand setup's recipe, a saved route), one field of one row is read exactly
with {"item": id, "field": name}: whole when it fits, else in consecutive parts of its JSON text ("offset").
"""

from __future__ import annotations

import json

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .inference_fleet_status import (
    FLEET_STATUS_DETAIL_WORDS,
    _bounded_items,
    _bounded_row,
    _encoded_size,
)
from .model_route_cooling import COOLING_FIELDS


# The whole answer to a model, measured. The mediated envelope adds a few hundred bytes; the model limit is 64 KiB.
READ_ANSWER_BYTES = 48 * 1024
# The answer's own fields (everything but its paged lists), measured; its keep fields are cut last.
READ_HEAD_BYTES = 16 * 1024
# The least room a list's first row gets, so every list shows at least one row.
_LIST_MIN_BYTES = 2 * 1024
BOUND_FIELDS = ("offset", "list", "item", "whole", "field")


def _pick(row: Any, fields: Sequence[str]) -> dict[str, Any]:
    return {key: row[key] for key in fields if isinstance(row, Mapping) and key in row}


@dataclass(frozen=True)
class ReadList:
    name: str  # The list's name in "pages" and in {"list": name}.
    path: tuple[str, ...]  # Where it sits in the answer.
    id_field: str  # What {"item": id} matches.
    short: Callable[[Any, Mapping[str, Any]], Any]  # Its short row, from the row and the whole answer.
    extra: Callable[[Any, Mapping[str, Any]], Mapping[str, Any]] | None = None  # More for {"item"} (a joined map).
    # True when an action needs this row's content back (not only its id): its fields can be read exactly.
    content_read: bool = False


@dataclass(frozen=True)
class ReadBound:
    lists: tuple[ReadList, ...]
    keep: tuple[str, ...]  # Answer fields cut last when the answer's own fields are too big.
    joined: tuple[str, ...] = ()  # Top-level maps keyed by a row's id, shown in its short row instead.
    words: str = ""


def _how(bound: ReadBound) -> str:
    names = ", ".join(item.name for item in bound.lists)
    ids = ", ".join(f"{item.name}: {item.id_field}" for item in bound.lists)
    return ("Bounded answer: each list (" + names + ") shows short rows; total and next_offset say how many. "
            'Next rows: the same request with "offset": <next_offset>' + (', "list": "<name>"' if len(bound.lists) > 1
                                                                        else "")
            + '. One whole row: "item": "<id>" (' + ids + (')' if len(bound.lists) == 1 else
                                                         '; add "list" when two lists share an id)')
            + '. The unbounded answer: "whole": true (it may be too big).'
            + (' One field of one row, exactly: "item": "<id>", "field": "<name>" (lists: '
               + ", ".join(item.name for item in bound.lists if item.content_read) + ")."
               if any(item.content_read for item in bound.lists) else "")
            + (" " + bound.words if bound.words else ""))


def _check_types(request: Mapping[str, Any]) -> None:
    """Every bound field's type first, so a wrong one is a plain invalid request (ValueError), never a TypeError."""
    if "whole" in request and not isinstance(request["whole"], bool):
        raise ValueError("whole is true or false")
    if "offset" in request and (isinstance(request["offset"], bool) or not isinstance(request["offset"], int)
                                or request["offset"] < 0):
        raise ValueError("offset is a non-negative integer")
    for key in ("list", "item", "field"):
        if key in request and (not isinstance(request[key], str) or not request[key]):
            raise ValueError(f"{key} is a non-empty text")


# A field's JSON text in consecutive parts: the largest part whose encoded answer still fits.
_FIELD_PART_CHARS = READ_ANSWER_BYTES - 2048


def _field_read(item: ReadList, row: Mapping[str, Any], field: str, offset: int, how: str) -> dict[str, Any]:
    if field not in row:
        raise LookupError(f"No field {field[:64]!r} in this row")
    value = row[field]
    result = {"view": "field", "list": item.name, "item": row[item.id_field], "field": field, "how": how}
    if offset == 0 and _encoded_size({**result, "value": value}) <= READ_ANSWER_BYTES:
        return {**result, "value": value}  # Whole, exactly.
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if offset > len(text):
        raise ValueError("offset is past the end of this field")
    chars = _FIELD_PART_CHARS
    while True:
        part = text[offset:offset + chars]
        end = offset + len(part)
        answer = {**result, "value_json_part": part, "offset": offset, "total_chars": len(text),
                  "next_offset": end if end < len(text) else None,
                  "parts": "Join value_json_part of every part in order (offset 0, then each next_offset) and parse "
                           "it as JSON: that is the field's exact value."}
        if _encoded_size(answer) <= READ_ANSWER_BYTES or chars <= 1:
            return answer
        chars = chars * 3 // 4  # Escaped characters encode longer than one byte each.


def _at(value: Any, path: Sequence[str]) -> Any:
    for key in path:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def _without(value: Any, path: Sequence[str], placeholder: Any) -> Any:
    if not path or not isinstance(value, Mapping) or path[0] not in value:
        return value
    if len(path) == 1:
        return {**value, path[0]: placeholder}
    return {**value, path[0]: _without(value[path[0]], path[1:], placeholder)}


def take_bound_fields(payload: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The action's own payload, and the bound fields a caller sent (removed, so the action's checks see none)."""
    request = {key: payload[key] for key in BOUND_FIELDS if key in payload}
    return {key: value for key, value in payload.items() if key not in BOUND_FIELDS}, request


def bounded_read(bound: ReadBound, answer: Mapping[str, Any], request: Mapping[str, Any], *,
                 model_read: bool) -> Mapping[str, Any]:
    """The answer a caller gets. Raises ValueError for a bad bound field and LookupError for an unknown item."""
    if not request and not model_read:
        return answer  # A page or API caller: exactly as before.
    if not isinstance(answer, Mapping):
        return answer
    _check_types(request)
    whole = request.get("whole", False)
    if whole:
        if len(request) > 1:
            raise ValueError("whole takes no offset, list or item")
        return answer
    names = {item.name: item for item in bound.lists}
    if "field" in request and "item" not in request:
        raise ValueError("field goes with item")
    if "item" in request:
        if "whole" in request or ("offset" in request and "field" not in request):
            raise ValueError("item takes no whole, and offset only with field")
        wanted = request["item"]
        if "list" in request and request["list"] not in names:
            raise ValueError("list is one of " + ", ".join(names))
        for item in bound.lists if "list" not in request else (names[request["list"]],):
            rows = _at(answer, item.path)
            for row in rows if isinstance(rows, list) else ():
                if isinstance(row, Mapping) and row.get(item.id_field) == wanted:
                    full = {**row, **(item.extra(row, answer) if item.extra is not None else {})}
                    if "field" in request:
                        if not item.content_read:
                            raise ValueError(f"Rows of {item.name} are used by their {item.id_field}; "
                                             "their fields are not read one by one")
                        return _field_read(item, full, request["field"], request.get("offset", 0), _how(bound))
                    result = {"view": "item", "list": item.name, "items": [], "how": _how(bound)}
                    _bounded_items(result, [full], READ_ANSWER_BYTES)
                    shown = result["items"][0] if result["items"] else None
                    if shown != full:
                        cut = shown.get("omitted", []) if isinstance(shown, Mapping) else []
                        result["shortened"] = {"omitted": cut, "words": (
                            "This row is too big for one answer and is shortened: the fields in omitted were cut. "
                            + ('Read a cut field exactly with "item" and "field" (in parts by "offset").'
                               if item.content_read else
                               f"Its {item.id_field} is enough to use it: the actions that use it take the "
                               f"{item.id_field}, not its content."))}
                    return result
        raise LookupError(f"No row {wanted[:256]!r} in this answer")
    chosen = request.get("list", bound.lists[0].name if len(bound.lists) == 1 else None)
    offset = request.get("offset", 0)
    if "list" in request and "offset" not in request:
        raise ValueError("list goes with offset")
    if "offset" in request and chosen not in names:
        raise ValueError("list is one of " + ", ".join(names))
    lists = bound.lists if "offset" not in request else (names[chosen],)
    head = answer
    for item in bound.lists:
        head = _without(head, item.path, f"(short rows in pages.{item.name})")
    for key in bound.joined:
        if key in head:
            head = {**head, key: "(in each short row)"}
    head = _bounded_row(dict(head), READ_HEAD_BYTES, keep=bound.keep, keep_bytes=READ_HEAD_BYTES // 2)
    result = {**head, "view": "page" if "offset" in request else "bounded", "how": _how(bound), "pages": {}}
    for item in lists:
        rows = _at(answer, item.path)
        rows = rows if isinstance(rows, list) else []
        start = offset if "offset" in request else 0
        page = {"total": len(rows), "offset": start, "next_offset": None, "items": []}
        result["pages"][item.name] = page
        room = max(READ_ANSWER_BYTES - _encoded_size(result) + _encoded_size(page), _LIST_MIN_BYTES)
        # 24 bytes of room for next_offset's digits.
        taken = _bounded_items(page, [item.short(row, answer) for row in rows[start:]], room - 24)
        page["next_offset"] = start + taken if start + taken < len(rows) else None
    # The proof by measurement: drop the last rows of the largest page until the whole answer fits. The head is at
    # most READ_HEAD_BYTES, so the answer always fits with every page empty.
    while _encoded_size(result) > READ_ANSWER_BYTES:
        page = max(result["pages"].values(), key=_encoded_size)
        if not page["items"]:
            break
        page["items"].pop()
        page["next_offset"] = page["offset"] + len(page["items"])
    return result


def _route_short(row, _answer):
    return _pick(row, ("route_ref", "display_name", "provider_id", "model", "privacy", "supported_roles",
                       "context_tokens", "capacity", "usage_policy", "reasoning_effort", "credential_ref"))


def _status_short(row, _answer):
    return _pick(row, ("route_ref", "state", "status_kind", "published", "active_health", "capacity_state",
                       "available_capacity", "active_invocation_count", "shared_login_active_count", "active_calls",
                       "queued_invocation_count", "cooldown_seconds"))


def _preset_short(row, _answer):
    launch = row.get("launch") if isinstance(row, Mapping) else None
    return {**_pick(row, ("preset_id", "preset_ref", "display_name", "supported_roles", "model_binding",
                          "qualification_state", "installation_state", "request_ready")),
            **({"engine": launch.get("engine")} if isinstance(launch, Mapping) else {}),
            **({"qualification_blocker_count": len(row["qualification_blockers"])}
               if isinstance(row.get("qualification_blockers"), list) else {})}


def _team_spec_short(row, _answer):
    roles = row.get("roles") if isinstance(row, Mapping) else None
    return {**_pick(row, ("team_spec_id", "team_spec_ref", "display_name", "qualification_state", "request_ready")),
            **({"roles": [_pick(role, ("role_id", "role_kind", "qualified_engine_candidate_available"))
                          for role in roles]} if isinstance(roles, list) else {})}


def _load_preset_short(row, _answer):
    configuration = row.get("configuration") if isinstance(row, Mapping) else None
    return {**_pick(row, ("name", "configuration_sha256", "updated_at_ns")),
            **({"configuration": _pick(configuration, ("preset_ref", "engine", "served_model_id", "supported_roles",
                                                       "context_tokens", "capacity"))}
               if isinstance(configuration, Mapping) else {})}


def _runtime(row, answer):
    runtime = answer.get("runtime") if isinstance(answer, Mapping) else None
    ref = row.get("route_ref") if isinstance(row, Mapping) else None
    return {"runtime": runtime[ref]} if isinstance(runtime, Mapping) and ref in runtime else {}


def _on_demand_short(row, answer):
    recipe = row.get("recipe") if isinstance(row, Mapping) else None
    runtime = _runtime(row, answer).get("runtime")
    return {**_pick(row, ("route_ref", "name", "enabled", "state")),
            **({"recipe": {**_pick(recipe, ("backend", "idle_seconds", "model_key")),
                           **_pick(recipe.get("configuration"), ("served_model_id",))}}
               if isinstance(recipe, Mapping) else {}),
            **({"runtime": _pick(runtime, ("state", "instance_id", "loaded", "error"))}
               if isinstance(runtime, Mapping) else {"runtime": runtime} if runtime is not None else {})}


def _credential_short(row, _answer):
    return _pick(row, ("credential_ref", "provider", "nickname", "base_url", "version"))


def _catalog_short(row, _answer):
    return _pick(row, ("id", "display_name", "served_model", "provider_id", "route_kind", "context_tokens",
                       "capacity", "supported_roles", "reasoning_effort"))


def _whole_row(row, _answer):
    return row


def _capability_short(row, _answer):
    """capabilities.discover: what a model needs to choose a tool; the whole definition by {"item": id}."""
    status = row.get("status") if isinstance(row, Mapping) else None
    return {**_pick(row, ("capability_id", "summary")),
            **({"status": _pick(status, ("state", "accepts_requests"))} if isinstance(status, Mapping) else {}),
            **_pick(row, ("authorized",))}


def _app_short(row, _answer):
    """apps.read: concise app listing without full JSON tool schemas (use app_id or item for full schemas)."""
    tools = row.get("tools") if isinstance(row, Mapping) else None
    return {
        **_pick(row, ("app_id", "name", "title", "version", "description", "tier", "status",
                      "enabled", "missing_components", "launch_url", "ui_entrypoint", "state_revision")),
        **({"tool_names": [t["name"] for t in tools if isinstance(t, Mapping) and isinstance(t.get("name"), str)]}
           if isinstance(tools, list) else {}),
    }


def _model_selection_route_short(row, _answer):
    """orchestrators.read model_selection: compact route choice row for mediated agents."""
    return _pick(row, (
        "route_ref", "display_name", "provider_id", "model", "privacy", "supported_roles",
        "context_tokens", "capacity", "usage_policy", "reasoning_effort", "capacity_state",
        "available_capacity", "recommended", "account_access", "chat_window_message",
        "chat_window_caution", "built_in_default", "capacity_group", "active_invocation_count",
        "shared_login_active_count", *COOLING_FIELDS,
    ))


_ROUTES = ReadList("routes", ("routes",), "route_ref", _whole_row)  # Already the short list (routes, agent read).
_STATUS_KEEP = ("schema_version", "view", "configuration_error", "revision", "catalog_fingerprint")

# Per action of models.fleet ("models.catalog" has no action: its key is None). Short rows hold what a model needs to
# choose: id, name, what it needs (roles, context, engine), and whether it is ready.
MODEL_READ_BOUNDS: dict[tuple[str, str | None], ReadBound] = {
    ("models.fleet", "presets"): ReadBound(
        (ReadList("presets", ("presets",), "preset_id", _preset_short),),
        keep=_STATUS_KEEP + ("preset_count", "component_state_change_token")),
    ("models.fleet", "routes"): ReadBound((_ROUTES,), keep=_STATUS_KEEP + ("guidance",)),
    ("models.fleet", "routes.planning"): ReadBound(
        (ReadList("configured_routes", ("configured_routes",), "route_ref", _route_short),
         ReadList("route_statuses", ("route_statuses",), "route_ref", _status_short)),
        keep=_STATUS_KEEP + ("guidance", "omitted_unconfigured_status_count")),
    ("models.fleet", "routes.full"): ReadBound(
        (ReadList("configured_routes", ("configured_routes",), "route_ref", _route_short),
         ReadList("routes", ("routes",), "route_ref", _status_short),
         ReadList("lmstudio_routes", ("lmstudio_routes",), "route_ref", _status_short)),
        keep=_STATUS_KEEP),
    ("models.fleet", "team_catalog"): ReadBound(
        (ReadList("team_specs", ("team_specs",), "team_spec_id", _team_spec_short),
         ReadList("configured_model_routes", ("configured_model_routes",), "route_ref", _route_short)),
        keep=_STATUS_KEEP + ("team_spec_count", "configured_model_route_count")),
    ("models.fleet", "team_status"): ReadBound(
        (ReadList("capsules", ("capsules",), "capsule_id",
                  lambda row, _a: _pick(row, ("capsule_id", "role_id", "role_kind", "route_ref", "state", "drift"))),
         ReadList("routes", ("routes",), "route_ref", _whole_row),
         ReadList("capabilities", ("capabilities",), "capability_id", _whole_row)),
        keep=_STATUS_KEEP + ("adoption_id", "state", "request_readiness_state", "plan_sha256", "team_spec_ref")),
    ("models.fleet", "load_presets"): ReadBound(
        # load_plan and load take the whole configuration, which only this read gives back.
        (ReadList("presets", ("presets",), "name", _load_preset_short, content_read=True),),
        keep=_STATUS_KEEP + ("max_presets",)),
    ("models.fleet", "on_demand.list"): ReadBound(
        # on_demand.plan and on_demand.save take a whole recipe; changing a saved setup starts from this read.
        (ReadList("setups", ("setups",), "route_ref", _on_demand_short, extra=_runtime, content_read=True),),
        keep=_STATUS_KEEP, joined=("runtime",)),
    ("models.fleet", "endpoints.status"): ReadBound(
        # endpoints.update and endpoints.save send whole routes back.
        (ReadList("saved_routes", ("saved", "routes"), "route_ref", _route_short, content_read=True),
         ReadList("credentials", ("credentials",), "credential_ref", _credential_short),
         ReadList("running_routes", ("running_routes",), "route_ref", _status_short)),
        # harness.saved.settings is what an endpoints.harness_save sends back whole: cut last.
        keep=_STATUS_KEEP + ("available", "saved", "harness", "restart_required", "provider_limits"),
        words="harness.saved.settings is whole unless named in omitted."),
    ("models.catalog", None): ReadBound(
        (ReadList("models", ("models",), "id", _catalog_short),), keep=("schema_version",)),
    # The application-service catalog grows with every capability (72 entries measured 71.8 KB whole).
    ("capabilities.discover", None): ReadBound(
        (ReadList("capabilities", ("capabilities",), "capability_id", _capability_short),),
        keep=("schema_version", "api_version")),
    # Installed official Rocko Apps grow with every app + full JSON tool schemas (>64 KiB at 12+ apps).
    ("apps.read", None): ReadBound(
        (ReadList("apps", ("apps",), "app_id", _app_short),
         ReadList("bundled_apps", ("bundled_apps",), "app_id", _app_short)),
        keep=("apps_root", "next_cursor"),
        words='Read one app with full tool schemas via {"app_id": "<app_id>"} or {"item": "<app_id>"}.',
    ),
    # orchestrators.read model_selection grows with every configured CLI/local/endpoint route (>64 KiB at 80+ routes).
    ("orchestrators.read", "model_selection"): ReadBound(
        (ReadList("routes", ("routes",), "route_ref", _model_selection_route_short),),
        keep=(
            "schema_version", "capsule_id", "graph_revision", "capsule_revision", "observed_at_ns",
            "selected_route_ref", "default_available", "default_route_ref", "default_model",
            "default_display_model", "default_provider_id", "switch", "applies_to",
            "restart_required", "model_load_started",
        ),
    ),
}


def routes_shape(request: Mapping[str, Any] | None, principal_id: str | None) -> str | None:
    """Which of routes' three answers a request gets, as the handler decides it: None for a selection."""
    request = request if isinstance(request, Mapping) else {}
    if "selection" in request:
        return None
    if request.get("view") == "planning":
        return "routes.planning"
    if "view" not in request and isinstance(principal_id, str) and principal_id.startswith("capsule/"):
        return "routes"  # The agent's short list.
    return "routes.full"


def too_large_guidance(capability_id: str | None, action: str | None, request: Mapping[str, Any] | None = None,
                       principal_id: str | None = None) -> str | None:
    """Source of the 413 words in _bounded_tool_result: the request that answers within the limit, per action."""
    if capability_id == "models.fleet" and action is None:
        action = "presets"  # The action models.fleet runs when none is named.
    if capability_id == "models.fleet" and action == "lmstudio.status":
        return ('Use payload {"action":"lmstudio.status","view":"compact"} for active instances '
                'and paged history. Continue with next_before_rowid as before_rowid. '
                'For full detail, use lmstudio.status with an exact instance_id.')
    if capability_id == "models.fleet" and action == "status":
        return ('Read {"action":"status"} (the summary), or ask for detail: ' + FLEET_STATUS_DETAIL_WORDS
                + ' For LM Studio instances use payload {"action":"lmstudio.status","view":"compact"}.')
    if capability_id == "models.fleet" and action == "routes":
        shape = routes_shape(request, principal_id)
        bound = None if shape is None else MODEL_READ_BOUNDS[("models.fleet", shape)]
    else:
        bound = MODEL_READ_BOUNDS.get((capability_id, action))
    if bound is None:
        return None
    return "Read it again without whole for the bounded answer. " + _how(bound)


__all__ = ["BOUND_FIELDS", "MODEL_READ_BOUNDS", "READ_ANSWER_BYTES", "READ_HEAD_BYTES", "ReadBound", "ReadList",
           "bounded_read", "routes_shape", "take_bound_fields", "too_large_guidance"]
