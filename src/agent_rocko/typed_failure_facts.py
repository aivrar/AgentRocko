"""Typed facts a refusal carries for the host, never read from its wording (Source243, auditor F2).

next_step: the tool and action a refusal names as the way forward, and whether this request's permission covers it
without a person's card ("covered"). stop: a host stop the person must hear about even if the model doesn't say it.
"""
import hashlib
import json
import re

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
MAX_FAILURE_DETAIL_BYTES = 6000  # The receipt's bound (mediated_tool_contracts.MediatedToolExecutionError).


def next_step_fact(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {"tool_id", "action", "covered"}
            or not all(isinstance(value[key], str) and _ID.fullmatch(value[key]) for key in ("tool_id", "action"))
            or type(value["covered"]) is not bool):
        raise ValueError("next_step must name tool_id, action and covered")
    return dict(value)


_JSON_TYPES = frozenset({"array", "boolean", "integer", "null", "number", "object", "other", "string"})


def argument_type_fact(value):
    """Source248: a type refusal's argument, the type its schema names and the type received."""
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {"argument", "expected", "received"}
            or not isinstance(value["argument"], str) or not 0 < len(value["argument"]) <= 128
            or value["expected"] not in _JSON_TYPES or value["received"] not in _JSON_TYPES):
        raise ValueError("argument_type must name argument, expected and received")
    return dict(value)


def stop_fact(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {"kind", "files", "reasons"}
            or not isinstance(value["kind"], str) or not _ID.fullmatch(value["kind"])
            or not isinstance(value["files"], (list, tuple)) or not isinstance(value["reasons"], (list, tuple))
            or not all(isinstance(item, str) for item in (*value["files"], *value["reasons"]))):
        raise ValueError("stop must carry kind, files and reasons")
    return {"kind": value["kind"], "files": [item[:400] for item in value["files"][:16]],
            "reasons": [item[:120] for item in value["reasons"][:8]]}


def with_typed_facts(detail, error):
    """The saved failure detail plus the error's typed facts. Without facts it stays as it was.

    Source246 (auditor S7): the facts are small and fixed-shape, and are never dropped for size. When the detail is not
    a JSON object (a truncated preview) or adding them would pass the bound, they go in a bounded wrapper."""
    facts = {}
    for name, check in (("next_step", next_step_fact), ("stop", stop_fact), ("argument_type", argument_type_fact)):
        try:
            value = check(getattr(error, name, None))
        except ValueError:
            value = None
        if value is not None:
            facts[name] = value
    if not facts:
        return detail
    try:
        value = json.loads(detail)
    except (TypeError, ValueError):
        value = None
    if isinstance(value, dict):
        typed = _dumps({**value, **facts})
        if len(typed.encode("utf-8")) <= MAX_FAILURE_DETAIL_BYTES:
            return typed
    return _wrapped(detail, value if isinstance(value, dict) else {}, facts)


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def _size(value):
    return len(_dumps(value).encode("utf-8"))


def _wrapped(detail, value, facts):
    """The facts, the detail's short scalar fields, its size and hash, and a preview filling the room left."""
    text = detail if isinstance(detail, str) else ""
    data = text.encode("utf-8", "replace")
    kept = {key: item for key, item in value.items() if key not in facts and (
        item is None or type(item) in (bool, int, float) or (isinstance(item, str) and len(item) <= 200))}
    out = {**kept, **facts, "detail_truncated": True, "detail_bytes": len(data),
           "detail_sha256": hashlib.sha256(data).hexdigest(), "detail_preview": ""}
    if _size(out) > MAX_FAILURE_DETAIL_BYTES:  # The scalars don't fit beside the facts; the facts come first.
        out = {key: item for key, item in out.items() if key not in kept}
    stop = out.get("stop")
    for _ in range(64):  # A stop naming many long paths can pass the bound alone: keep fewer of them.
        if stop is None or _size(out) <= MAX_FAILURE_DETAIL_BYTES:
            break
        out["facts_trimmed"] = True
        if len(stop["files"]) > 1:
            stop["files"].pop()
        elif len(stop["reasons"]) > 1:
            stop["reasons"].pop()
        else:
            stop["files"] = [item[:len(item) // 2] for item in stop["files"]]
            stop["reasons"] = [item[:len(item) // 2] for item in stop["reasons"]]
    preview = text[:max(0, MAX_FAILURE_DETAIL_BYTES - _size(out))]
    while preview and _size({**out, "detail_preview": preview}) > MAX_FAILURE_DETAIL_BYTES:
        preview = preview[:len(preview) * 3 // 4]
    out["detail_preview"] = preview
    return _dumps(out)


def call_action(arguments):
    """Source246 (auditor S6): the action a tool call names in its payload, or None when it names none."""
    try:
        payload = arguments["payload"] if "payload" in arguments else json.loads(arguments.get("payload_json", "{}"))
        action = payload.get("action")
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
        return None
    return action if isinstance(action, str) else None


def _fact(detail, name):
    try:
        value = json.loads(detail or "")
    except (TypeError, ValueError):
        return None
    return value.get(name) if isinstance(value, dict) else None


def named_next_step(details, *, taken=frozenset()):
    """The last covered next step these saved failure details name that the same batch didn't take, or None.

    taken holds (tool_id, action) for the batch's successful calls. A call naming no action is (tool_id, None) and
    takes every step on its tool (Source246, auditor S6)."""
    for detail in reversed(list(details)):
        try:
            step = next_step_fact(_fact(detail, "next_step"))
        except ValueError:
            continue
        if (step is not None and step["covered"] and (step["tool_id"], step["action"]) not in taken
                and (step["tool_id"], None) not in taken):
            return step
    return None


def named_stop(detail):
    try:
        return stop_fact(_fact(detail, "stop"))
    except ValueError:
        return None
