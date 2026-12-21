"""thinkfit1: a local model's thinking, learned from what its own server reports, never from model names.

The probe (F3). Once per load, after the tools check and on the same thread, one tiny request is sent as it is, then
again with each per-request thinking form in turn, every body with the same small reply limit so the reported
thinking tokens compare. A form is honoured "off" when the server reports thinking at zero or near it and the reply
is still an answer; "lower" when it reports fewer thinking tokens than the request sent as it is. Only the server's
reported reasoning tokens decide. The last form, an empty thinking block put at the start of the reply, is tried only
when no form before it turned thinking off and the load declares its own thinking tags; it counts only if the tools
check repeated with it still gets a proper tool call. An unfinished probe keeps nothing and is asked again next load.

The facts. Each local call that ends teaches its route how fast it writes, how long it takes to start, its longest
pause and, for an answered call, how many tokens it thought and how many it wrote after its thinking. The watch's local
limits come from those facts, with today's fixed numbers only as the start before a route has answered once. A call is
ended at once only at the certain dead end: when its thinking, with nothing written, has left less of its reply than
even the smallest answer this route has written after its thinking; before the route has shown one, no call is ended
for thinking. (A wrong cut costs the call's thinking and the turn's one retry; a late one costs a few seconds.)
The thinking reserve (the most thinking any recent answered call used) only sizes the reply room (F1).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, replace

from .log_failure_note import note_failure

FORMS = ("effort_none", "effort_low", "reasoning_none", "template_off", "prefill_empty")
FORM_WORDS = {
    "effort_none": 'the request field reasoning_effort "none"',
    "effort_low": 'the request field reasoning_effort "low"',
    "reasoning_none": 'the request object reasoning {"effort": "none"}',
    "template_off": "the chat template switch enable_thinking false",
    "prefill_empty": "an empty thinking block put at the start of the reply (the prefill way)",
}
LEVELS = ("off", "low", "model_default")
PROBE_TOKENS = 256  # Every probe body has the same reply limit, so the reported thinking tokens compare.
PROBE_PROMPT = "What is 17 multiplied by 23? Work it out, then answer with the number only."
MIN_BASELINE_TOKENS = 32  # Codex 3: a request sent as it is that thinks less than this can't tell a form's effect.
# probefit1: the token floor above, in characters, at about four characters a token.
MIN_BASELINE_CHARS = 4 * MIN_BASELINE_TOKENS
STANDARD_TAGS = ("<think>", "</think>")  # Only for a probe reply whose server reports thinking tokens, no declared tags.
MAX_SAMPLES = 8  # Recent calls a route's facts keep.
FACTS_WRITE_SECONDS = 60.0  # A route's facts are written to disk at most this often (on a background thread).
FLOOR_SECONDS = 30.0  # A derived time limit is never shorter: a busy GPU or a cache miss can pause a fast model.


START_RATE = 20.0  # Tokens a second assumed for a probe call until the route has shown its own writing rate.
PROBE_MARGIN_SECONDS = 5.0  # Reading the probe's short prompt and the connection.


def probe_seconds(route):
    """One probe call's time limit, sized from what it sends: its reply (PROBE_TOKENS) at this route's learned writing
    rate (START_RATE until it has one), plus a margin; never over 60 seconds."""
    try:
        rate = route_facts(facts_key(route))["rate"]
    except Exception:
        rate = None
    return round(min(60.0, PROBE_TOKENS / (rate or START_RATE) + PROBE_MARGIN_SECONDS), 1)


def near_zero(baseline):
    """Zero or near it: at most a twentieth of what the request sent as it is thought, and never more than 2 then."""
    return max(2, baseline // 20)


def declared_tags(value):
    """A load's own thinking tags from its reasoning parsing setting ({"enabled", "startString", "endString"}), or None.
    Never a tag pair written for one model."""
    if not isinstance(value, dict) or value.get("enabled") is False:
        return None
    start, end = value.get("startString"), value.get("endString")
    if not (isinstance(start, str) and isinstance(end, str) and 1 <= len(start) <= 32 and 1 <= len(end) <= 32):
        return None
    return start, end


def apply_form(payload, form, tags=None):
    """A copy of one chat-completions body with one thinking form applied."""
    body = dict(payload)
    if form == "effort_none":
        body["reasoning_effort"] = "none"
    elif form == "effort_low":
        body["reasoning_effort"] = "low"
    elif form == "reasoning_none":
        body["reasoning"] = {"effort": "none"}
    elif form == "template_off":
        body["chat_template_kwargs"] = {**dict(body.get("chat_template_kwargs") or {}), "enable_thinking": False}
    elif form == "prefill_empty":
        if not (isinstance(tags, tuple) and len(tags) == 2
                and declared_tags({"startString": tags[0], "endString": tags[1]}) is not None):
            raise ValueError("the prefill way needs the load's own declared thinking tags")
        body["messages"] = [*body["messages"], {"role": "assistant", "content": tags[0] + tags[1]}]
    else:
        raise ValueError("unknown thinking form")
    return body


@dataclass(frozen=True)
class ProbeReply:
    # "ok", "refused" (the server refused the body), "time_up", "no_answer", "cut" (Codex 1: the reply ended other than
    # a normal stop or tool call, or carried a refusal; one cut by its length keeps what it showed, any other has none)
    status: str
    reasoning_tokens: int | None = None
    answered: bool = False  # Text or a tool call came back (text after a leading thinking block).
    called_tool: bool = False
    text_tags: tuple | None = None  # Codex 6: the tags of a closed thinking block this reply began its text with.
    # probefit1: the thinking this reply showed apart from its answer, in characters (its reasoning fields, and the
    # inside of a leading thinking block by trusted tags); None when it showed none at all. Decides whether the request
    # sent as it is can be measured in characters.
    thinking_chars: int | None = None
    # Codex 2: the same count with a leading block by the declared tags, else the standard pair, always looked for:
    # what every reply is measured by once the measure is characters (thinking moved into the text still counts).
    seen_chars: int = 0


def _block(content, tags):
    """(text after the block, found, unclosed, characters strictly between the tags) of one leading thinking block by
    these tags. Codex 4: whitespace around the block is not counted; an unclosed block counts all after its start."""
    if not isinstance(content, str):
        return content, False, False, 0
    text, removed, unclosed = strip_thinking(content, tags)
    head = content.lstrip()
    if removed:
        if not head.startswith(tags[0]):
            return text, True, False, head.find(tags[1])
        return text, True, False, head.find(tags[1], len(tags[0])) - len(tags[0])
    if unclosed:
        return text, True, True, len(head) - len(tags[0])
    return text, False, False, 0


def probe_reply(content, tool_calls, tokens, declared=None, field_chars=None):
    """thinkfit1: one probe answer as a ProbeReply. A leading closed thinking block in its text, by the load's declared
    tags (else the standard pair, only when the reply shows its thinking otherwise: a token count or a reasoning
    field), is noted as text_tags: that is how the probe learns the load leaves its thinking inside the reply text.
    Only what follows a leading block (declared tags, else the standard pair) counts as the answer; a leading block
    that never closes leaves no answer. probefit1: field_chars, the characters of the reply's own reasoning fields
    (None when it had none), and the inside of such a block are its thinking_chars and seen_chars."""
    tokens = tokens if type(tokens) is int and tokens >= 0 else None
    field = field_chars if type(field_chars) is int and field_chars >= 0 else None
    look = declared or STANDARD_TAGS
    text, found, unclosed, inner = _block(content, look)
    trusted = declared is not None or tokens is not None or field is not None
    shown = field is not None or (found and trusted)
    return ProbeReply("ok", tokens, answered=not unclosed and bool((text or "").strip() or tool_calls),
                      text_tags=look if found and not unclosed and trusted else None,
                      thinking_chars=(field or 0) + (inner if found and trusted else 0) if shown else None,
                      seen_chars=(field or 0) + (inner if found else 0))


def probe_thinking(send, *, tags=None, tools_send=None):
    """(verdict, seen). send(form) -> ProbeReply, form None meaning the request as it is; tools_send(form) -> bool, the
    tools check repeated with one form. verdict is None when the probe did not finish (nothing is kept), and when the
    request sent as it is thought too little to tell a form's effect (Codex 3: asked again at the next load). A form is
    "off" only when it thinks near zero AND less than the request sent as it is.
    probefit1: the measure is the thinking tokens the server reports; when it reports none but the reply shows its
    thinking apart from the answer, the characters it shows, the same measure for every form (a form whose reply shows
    no thinking then thought none). "unreported" only when the server shows no thinking at all. The verdict's "measure"
    says which decided; baseline_tokens is the baseline in that measure."""
    base = send(None)
    if base.status not in ("ok", "cut"):
        return None, "baseline_" + base.status
    text_tags = list(base.text_tags) if base.text_tags else None
    if base.reasoning_tokens is not None:
        measure, floor = "tokens", MIN_BASELINE_TOKENS

        def size(reply):
            return reply.reasoning_tokens
    elif base.thinking_chars is not None:
        measure, floor = "characters", MIN_BASELINE_CHARS

        def size(reply):
            return reply.seen_chars  # Codex 2: a block in the text counts whether or not a field came too.
    elif base.status == "cut":
        return None, "baseline_cut"
    else:
        return {"state": "unreported", "off_form": None, "low_form": None, "baseline_tokens": None, "seen": {},
                "text_tags": text_tags, "measure": None}, "finished"
    baseline = size(base)
    if base.status == "cut" and baseline < floor:
        # Codex 1: a request as it is that ran out of room is measured only when it showed thinking at the floor or
        # above (it can only under-count, which never makes "off" easier); otherwise it can't tell.
        return None, "baseline_cut"
    if baseline == 0:
        return {"state": "no_thinking", "off_form": None, "low_form": None, "baseline_tokens": 0, "seen": {},
                "text_tags": text_tags, "measure": measure}, "finished"
    if baseline < floor:
        return None, "baseline_too_small"
    seen, off, low = ({"baseline": "cut"} if base.status == "cut" else {}), None, None
    for form in FORMS[:-1]:
        if off is not None and form != "effort_low":
            break  # Off found; "low" is still measured once so the "low" level knows its form.
        reply = send(form)
        if reply.status in ("time_up", "no_answer"):
            return None, "unfinished"
        if reply.status in ("refused", "cut") or size(reply) is None:
            seen[form] = reply.status if reply.status in ("refused", "cut") else "unreported"
            continue  # Codex 1: a cut or refused reply can't tell; the form is not honoured.
        thought = size(reply)
        seen[form] = thought
        if off is None and thought <= near_zero(baseline) and thought < baseline and reply.answered:
            off = form
        elif thought < baseline and reply.answered and (form == "effort_low" or low is None):
            low = form
    if off is None and tags is not None and tools_send is not None:
        reply = send("prefill_empty")
        if reply.status in ("time_up", "no_answer"):
            return None, "unfinished"
        thought = size(reply) if reply.status == "ok" else None
        seen["prefill_empty"] = thought if reply.status == "ok" and thought is not None else (
            reply.status if reply.status != "ok" else "unreported")
        if (reply.status == "ok" and thought is not None and thought <= near_zero(baseline) and thought < baseline
                and reply.answered):
            if tools_send("prefill_empty"):
                off = "prefill_empty"
            else:
                seen["prefill_empty_tools"] = "broke_tool_calls"
    state = "off" if off else "lower" if low else "none_honoured"
    return {"state": state, "off_form": off, "low_form": low, "baseline_tokens": baseline,
            "seen": seen, "text_tags": text_tags, "measure": measure}, "finished"


def needs_probe(verdict):
    """probefit1: a load is probed when it has no kept verdict, and once more when its kept verdict is an "unreported"
    from before the probe looked at the thinking a reply shows (it has no "measure")."""
    return verdict is None or (verdict.get("state") == "unreported" and "measure" not in verdict)


def keep_known(verdict, kept):
    """Codex 3: a re-probe never ends knowing less than the verdict it replaces: text tags the kept one found stay."""
    if verdict is not None and isinstance(kept, dict) and kept.get("text_tags") and not verdict.get("text_tags"):
        return {**verdict, "text_tags": list(kept["text_tags"])}
    return verdict


def valid_verdict(value):
    forms = set(FORMS)
    tags = value.get("text_tags") if isinstance(value, dict) else None
    keys = {"state", "off_form", "low_form", "baseline_tokens", "seen", "text_tags"}
    return (isinstance(value, dict)
            and (set(value) == keys or (set(value) == keys | {"measure"}  # probefit1; a verdict kept before has none
                                        and value["measure"] in (None, "tokens", "characters")))
            and (tags is None or (isinstance(tags, list) and len(tags) == 2
                                  and declared_tags({"startString": tags[0], "endString": tags[1]}) is not None))
            and value["state"] in ("off", "lower", "none_honoured", "no_thinking", "unreported")
            and all(value[key] is None or isinstance(value[key], str) for key in ("off_form", "low_form"))
            and value["off_form"] in forms | {None} and value["low_form"] in forms | {None}
            and (value["baseline_tokens"] is None or type(value["baseline_tokens"]) is int)
            and isinstance(value["seen"], dict) and len(value["seen"]) <= 8
            and all(isinstance(k, str) and (type(v) is int or v in ("refused", "unreported", "broke_tool_calls",
                                                                   "time_up", "no_answer", "cut"))
                    for k, v in value["seen"].items()))


def form_for(verdict, level):
    """The form a level asks for on a route with this verdict, or None (not honoured). "off": only a form that turned
    thinking off (Codex 2: a form that only lowered it is never sent as "off"); "low": the form that lowered it."""
    if not valid_verdict(verdict) or level not in ("off", "low"):
        return None
    if level == "off":
        return verdict["off_form"]
    return verdict["low_form"]


def text_tags_from_verdict(verdict):
    """Codex 6: the tags this load's probe found its thinking left inside the reply text with, or None."""
    return tuple(verdict["text_tags"]) if valid_verdict(verdict) and verdict["text_tags"] else None


def forms_from_verdict(verdict):
    """The request thinking levels a kept verdict honours: {"none": form, "low": form}. SE2: {} when the probe found
    no form honoured (probed, none honoured); None only when there is no valid verdict (unprobed)."""
    if not valid_verdict(verdict):
        return None
    forms = {effort: form_for(verdict, level) for effort, level in (("none", "off"), ("low", "low"))}
    return {effort: form for effort, form in forms.items() if form is not None}


def strip_thinking(content, tags):
    """(content, removed_chars, unclosed). Codex 6: by the given tags only, ONE closed thinking block at the very start
    of a reply's text is removed. A leading block that never closes is not removed (removed_chars 0, unclosed True):
    the caller decides what it is. SE1: a closing tag with no opening tag before it ends a thinking preamble only when
    it is the text's one closing tag and stands alone on its own line; what comes before it is then removed. Any other
    text, a tag mentioned inside a line included, is left exactly as it is."""
    if not isinstance(content, str) or tags is None:
        return content, 0, False
    start, end = tags
    head = content.lstrip()
    if not head.startswith(start):
        close = head.find(end)
        if close < 0 or head.count(end) != 1 or head.find(start, 0, close) >= 0:
            return content, 0, False
        after = close + len(end)
        line_end = head.find("\n", after)
        if (head[head.rfind("\n", 0, close) + 1:close].strip()
                or head[after:len(head) if line_end < 0 else line_end].strip()):
            return content, 0, False
        rest = head[after:].lstrip()
        return rest, len(content) - len(rest), False
    close = head.find(end, len(start))
    if close < 0:
        return content, 0, True
    rest = head[close + len(end):].lstrip()
    return rest, len(content) - len(rest), False


# ---- The learned facts of each local route -------------------------------------------------------------------------

def facts_key(route):
    """One local route: its provider, endpoint and model (an LM Studio model's instance, or AR's served model), hashed."""
    return "facts:" + hashlib.sha256(json.dumps(
        ["facts", getattr(route, "provider_id", None), getattr(route, "endpoint", None), getattr(route, "model", None)],
        separators=(",", ":")).encode("utf-8")).hexdigest()


def _empty_facts():
    return {"rate": None, "thinking": [], "first": [], "gaps": [], "answer": []}


def valid_facts(value):
    return (isinstance(value, dict) and set(value) == {"rate", "thinking", "first", "gaps", "answer"}
            and (value["rate"] is None or (type(value["rate"]) in (int, float) and 0 < value["rate"] < 100_000))
            and all(isinstance(value[k], list) and len(value[k]) <= MAX_SAMPLES
                    for k in ("thinking", "first", "gaps", "answer"))
            and all(type(v) is int and 0 <= v <= 2_097_152 for v in value["thinking"] + value["answer"])
            and all(isinstance(v, list) and len(v) == 2 and type(v[0]) is int and v[0] >= 0
                    and type(v[1]) in (int, float) and 0 <= v[1] <= 86_400 for v in value["first"])
            and all(type(v) in (int, float) and 0 <= v <= 86_400 for v in value["gaps"]))


_FACTS = {}
_FACTS_LOCK = threading.Lock()
_WRITTEN = {}


def route_facts(key):
    """This route's facts (a copy), read from disk once per process."""
    with _FACTS_LOCK:
        facts = _FACTS.get(key)
    if facts is None:
        facts = _empty_facts()
        try:
            from .model_request_context import _limits_root
            from .route_tools import facts_entry
            kept = facts_entry(_limits_root(), key)
            if kept is not None:
                facts = kept
        except Exception as noted:
            note_failure("model_thinking.route_facts_read_failed",
                         "A local route's saved learned facts could not be read; the route's limits stay at the start values.",
                         component="model_thinking", error=noted, code="route_facts_unreadable")
            pass
        with _FACTS_LOCK:
            facts = _FACTS.setdefault(key, facts)
    return json.loads(json.dumps(facts))


def note_call(key, *, request_bytes, summary, completion_tokens, reasoning_tokens, answered):
    """Learn from one ended local call (its watch summary and reported usage). It can't fail a call."""
    try:
        route_facts(key)  # Ensure any saved on-disk baseline is loaded outside the lock.
        first, seconds, gap = summary.get("first_event_seconds"), summary.get("seconds"), summary.get(
            "longest_gap_seconds")
        with _FACTS_LOCK:
            facts = json.loads(json.dumps(_FACTS.get(key) or _empty_facts()))
            if type(first) in (int, float) and type(request_bytes) is int and request_bytes >= 0:
                rounded_first = round(float(first), 3)
                if 0 <= rounded_first <= 86_400:
                    facts["first"] = (facts["first"] + [[request_bytes, rounded_first]])[-MAX_SAMPLES:]
            if type(gap) in (int, float) and type(first) in (int, float):
                rounded_gap = round(float(gap), 3)
                if 0 <= rounded_gap <= 86_400:
                    facts["gaps"] = (facts["gaps"] + [rounded_gap])[-MAX_SAMPLES:]
            if (type(completion_tokens) is int and completion_tokens > 0 and type(seconds) in (int, float)
                    and type(first) in (int, float) and seconds - first > 0.5):
                rate = completion_tokens / (seconds - first)
                rounded_rate = round(rate if facts["rate"] is None else 0.5 * facts["rate"] + 0.5 * rate, 3)
                if 0 < rounded_rate < 100_000:
                    facts["rate"] = rounded_rate
            if answered and type(reasoning_tokens) is int and 0 <= reasoning_tokens <= 2_097_152:
                facts["thinking"] = (facts["thinking"] + [reasoning_tokens])[-MAX_SAMPLES:]
                if type(completion_tokens) is int and 0 <= completion_tokens - reasoning_tokens <= 2_097_152:
                    # What it wrote after its thinking: the answer size the live cut keeps room for.
                    facts["answer"] = (facts["answer"] + [completion_tokens - reasoning_tokens])[-MAX_SAMPLES:]
            if not valid_facts(facts):
                return
            _FACTS[key] = facts
            due = time.monotonic() - _WRITTEN.get(key, -FACTS_WRITE_SECONDS) >= FACTS_WRITE_SECONDS
            snapshot = None
            if due:
                _WRITTEN[key] = time.monotonic()
                snapshot = json.loads(json.dumps(facts))
        if snapshot is not None:
            threading.Thread(target=_write_facts, args=(key, snapshot), name="route-facts", daemon=True).start()
    except Exception as noted:
        note_failure("model_thinking.route_facts_update_failed",
                     "A local route's learned facts could not be fully updated after a call; that call's lesson may have been dropped.",
                     component="model_thinking", error=noted, code="route_facts_update_failed")
        pass


def _write_facts(key, facts):
    try:
        from .model_request_context import _limits_root
        from .route_tools import record_facts
        record_facts(_limits_root(), key, facts)
    except Exception as noted:
        note_failure("model_thinking.route_facts_write_failed",
                     "A local route's learned facts could not be saved to disk; they stay in memory until the app restarts.",
                     component="model_thinking", error=noted, code="route_facts_unsaved")
        pass


def thinking_reserve(facts):
    """The most thinking any recent answered call of this route used, or None before one answered with thinking. It
    sizes the reply room (F1) only; the live cut no longer caps what is learned, so it may grow."""
    used = [value for value in facts["thinking"] if value > 0]
    return max(used) if used else None


def answer_need(facts):
    """The smallest answer a recent answered call of this route wrote after its thinking (positive samples only), or
    None before it has shown one: the live cut keeps room for this much, so it ends only a call that can't answer."""
    written = [value for value in facts["answer"] if value > 0]
    return min(written) if written else None


def local_limits(base, facts, *, request_bytes, thinking_on, ready_known, max_output_tokens=None):
    """The watch's limits for one local call, from what this route has shown. Unset facts keep base (today's numbers).
    - Not started: three times the longest first event seen, scaled up by how much bigger this prompt is; only where
      the route is known to be loaded and ready (ready_known), so a model still loading is never cut.
    - Gone quiet: ten times the longest pause seen, and never less than this reply would take to write unseen at the
      route's learned rate (an engine can hold a whole tool call back until its arguments are complete); never longer
      than today's limit. With no rate learned, today's limit.
    Neither time limit is ever under FLOOR_SECONDS.
    - Thinking used the reply: when thinking is on, the thinking this request's reply leaves room for, its reply size
      less the smallest answer this route has written after thinking. Before the route has shown one, no cut."""
    limits = base
    if ready_known and facts["first"] and type(request_bytes) is int:
        predicted = max(seconds * max(1.0, request_bytes / max(1, size)) for size, seconds in facts["first"])
        limits = replace(limits, first_event=round(max(FLOOR_SECONDS, 3 * predicted), 1))
    rate = facts["rate"]
    if len(facts["gaps"]) >= 2 and rate:
        unseen = max_output_tokens / rate if type(max_output_tokens) is int else base.quiet
        limits = replace(limits, quiet=round(min(base.quiet, max(FLOOR_SECONDS, 10 * max(facts["gaps"]), unseen)), 1))
    need = answer_need(facts)
    if thinking_on and need is not None and type(max_output_tokens) is int:
        limits = replace(limits, thinking_tokens=max(0, max_output_tokens - need))
    return limits


def setting_level():
    """The person's "Local worker thinking" setting: "off" (also when unset or unreadable), "low" or "model_default"."""
    try:
        from .harness_settings import HarnessSettingsStore
        from .model_request_context import _limits_root
        root = _limits_root()
        if root is None:
            return "off"
        value = HarnessSettingsStore(root).snapshot()["settings"].get("local_worker_thinking")
        return value if value in LEVELS else "off"
    except Exception as noted:
        note_failure("model_thinking.setting_read_failed",
                     "The Local worker thinking setting could not be read; thinking was left off.",
                     component="model_thinking", error=noted, code="setting_unreadable")
        return "off"


def honours(executor, effort):
    """Whether this executor's route takes a request's reasoning_effort: AR's own local HTTP routes as before, or a
    route whose load's probe found a form for it."""
    route = getattr(executor, "route", None)
    if getattr(route, "provider_id", None) == "agent-rocko-local" and getattr(route, "privacy", None) == "local_only":
        return True
    forms = getattr(executor, "thinking_forms", None)
    if (forms is None and getattr(route, 'provider_id', None) == 'lmstudio' and getattr(route, 'privacy', None) == 'local_only'
            and effort in ('none', 'low')):
        return True
    return isinstance(forms, dict) and forms.get(effort) in FORMS


def sendable_effort(executor, effort):
    if effort == 'none' and not honours(executor, 'none') and honours(executor, 'low'):
        return 'low'
    return effort


def tight_slot_effort(route, slot_tokens):
    """NEW-3: the reasoning level a local LM Studio route takes inside a tight context slot, or None when the slot is
    not tight or the route is not a local LM Studio route."""
    if (getattr(route, 'provider_id', None) == 'lmstudio' and getattr(route, 'privacy', None) == 'local_only'
            and type(slot_tokens) is int and slot_tokens <= 8192):
        return {'off': 'none', 'low': 'low', 'model_default': None}[setting_level()]
    return None
