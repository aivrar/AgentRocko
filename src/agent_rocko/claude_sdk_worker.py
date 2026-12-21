"""Standalone SDK child. The parent owns its entire Linux process group.

No AR imports: the optional SDK can live in a separate portable environment.
"""
# ruff: noqa: E402 -- record entry before loading the rest of the worker.
from __future__ import annotations

import os
import sys
import time


# The two SDK programs run standalone under -I. The host supplies an existing status inode.
_status = None
_dump_armed = False
if __name__ == "__main__" and (path := os.environ.pop("AR_WORKER_STATUS", None)):
    try:
        _status = os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND), "wb", buffering=0)
        origin = os.environ.pop("AR_WORKER_EXEC_NS", str(time.monotonic_ns()))
        _status.write(f"worker origin {origin}\n".encode("ascii"))
        import faulthandler
        if sys.argv[1:2] != ["--warm-version"]:
            faulthandler.dump_traceback_later(12, file=_status)
            _dump_armed = True
    except (OSError, ValueError, RuntimeError):
        pass


def _worker_stage(stage):
    if _status is not None:
        try:
            _status.write(f"worker {stage} @{time.monotonic_ns()}\n".encode("ascii"))
        except (OSError, ValueError):
            pass


_worker_stage("started")

import argparse
import asyncio
from contextlib import aclosing
import hashlib
import json
import re


MAX_INPUT_BYTES = 2 * 1024 * 1024
# Source239: the host's block separator (native_cli_provider.PROMPT_BLOCK_SEPARATOR; a test pins them equal).
PROMPT_BLOCK_SEPARATOR = "\x1e"
MAX_PROGRESS_LINES = 256
HEARTBEAT_SECONDS = 10.0
_progress = {"stage": None, "lines": 0, "at": None}
_clock = time.monotonic


def progress(stage):
    """A content-free line the host's call watch reads while the call runs (Source131). A change prints at once. The
    same stage prints again after HEARTBEAT_SECONDS, so a long thinking block or tool call is not silent (Source147)."""
    now = _clock()
    if _progress["lines"] >= MAX_PROGRESS_LINES or (
            stage == _progress["stage"] and now - _progress["at"] < HEARTBEAT_SECONDS):
        return
    _progress.update(stage=stage, lines=_progress["lines"] + 1, at=now)
    print(json.dumps({"type": "progress", "stage": stage}, separators=(",", ":")), flush=True)


class SdkBoundaryError(ValueError):
    """Only constant protocol diagnostics; never provider response text."""


class SdkOutputBudgetExhausted(SdkBoundaryError):
    """A typed provider stop; no partial answer or internal retry is accepted."""

    def __init__(self, observed_models, response_ids, response_limit):
        super().__init__("SDK exhausted the output token budget")
        self.state = {"stop_reason": "max_tokens", "observed_model_count": len(observed_models),
                      "observed_response_count": len(response_ids), "response_limit": response_limit}


def _host_tool_names(schema):
    """Only the parent-generated response schema defines this exchange's tools."""
    if not isinstance(schema, dict):
        return frozenset()
    for branch in schema.get("anyOf", []):
        try:
            properties = branch["properties"]
            if properties["type"] != {"const": "tool_calls"}:
                continue
            names = properties["calls"]["items"]["properties"]["name"]["enum"]
            if (type(names) is list and 1 <= len(names) <= 256
                    and all(isinstance(n, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", n) for n in names)
                    and len(set(names)) == len(names)):
                return frozenset(names)
        except (KeyError, TypeError):
            continue
    return frozenset()


def _host_proposal(blocks, model):
    calls = []
    try:
        if not 1 <= len(blocks) <= 32:
            raise ValueError()
        for block in blocks:
            if (not isinstance(block.id, str)
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}", block.id)
                    or type(block.input) is not dict):
                raise ValueError()
            pending = [(block.input, 0)]
            nodes = 0
            while pending:
                value, depth = pending.pop()
                nodes += 1
                if depth > 32 or nodes > 65536:
                    raise ValueError()
                if isinstance(value, dict):
                    if any(not isinstance(key, str) for key in value):
                        raise ValueError()
                    pending.extend((item, depth + 1) for item in value.values())
                elif isinstance(value, list):
                    pending.extend((item, depth + 1) for item in value)
            calls.append({"call_id": block.id, "name": block.name, "arguments": block.input})
        if len({c["call_id"] for c in calls}) != len(calls):
            raise ValueError()
        content = json.dumps({"type": "tool_calls", "calls": calls},
                             ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(content.encode("utf-8")) > MAX_INPUT_BYTES:
            raise ValueError()
    except (AttributeError, TypeError, ValueError, RecursionError, UnicodeError):
        raise SdkBoundaryError("SDK returned an invalid host tool proposal") from None
    return {"schema_version": 1, "content": content, "model": model,
            "finish_reason": "stop", "usage": None, "error": None}


_USAGE_KEYS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


def _usage_fields(usage):
    """Usage, cache read and cache write from one response's API usage counts (terminal or stream)."""
    counts = [usage.get(key, 0) for key in _USAGE_KEYS]
    if any(type(n) is not int or n < 0 for n in counts):
        raise SdkBoundaryError("SDK usage is invalid")
    prompt_tokens = sum(counts[:3])
    # Source230: the cache-read part of the prompt, as Codex and Grok report it. Source242: the cache-write part.
    return ({"prompt_tokens": prompt_tokens, "completion_tokens": counts[3], "total_tokens": prompt_tokens + counts[3]},
            counts[1], counts[2])


def _typed_facts(source, *, status=True):
    """A terminal result's typed facts, never its text: subtype, terminal_reason and, if asked, the HTTP status."""
    facts = {}
    for key in ("subtype", "terminal_reason"):
        value = getattr(source, key, None)
        if isinstance(value, str) and value.replace("_", "").isalnum() and len(value) <= 64:
            facts[key] = value
    value = getattr(source, "api_error_status", None)
    if status and type(value) is int and 100 <= value <= 599:
        facts["api_error_status"] = value
    return facts


# Source332a (item 5): Claude's own rate-limit facts from its rate-limit events, typed only, never text. The last one
# seen in this process goes out with the result (main), and each one in a job as a "limit" line.
# Review F1: an event is a fact, not a failure. A call or job fails from the assistant error or the terminal result
# that says rate limit; the reset it waits for is the one the REJECTED event named (_LIMIT_REFUSED), never a later
# allowed event's. A base limit rejected while extra usage carries the work on (overage_status allowed) refuses
# nothing (the SDK's RateLimitInfo: status, rate_limit_type, resets_at, utilization, overage_status).
_LIMIT_TYPES = ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet", "overage")
_LIMIT_STATUS = ("allowed", "allowed_warning", "rejected")
_LIMIT_SEEN = {}
_LIMIT_KINDS = {}
_LIMIT_REFUSED = {}


def _limit_facts(info):
    facts = {}
    status = getattr(info, "status", None)
    if status in _LIMIT_STATUS:
        facts["status"] = status
    overage = getattr(info, "overage_status", None)
    if overage in _LIMIT_STATUS:
        facts["overage_status"] = overage
    kind = getattr(info, "rate_limit_type", None)
    if kind in _LIMIT_TYPES:
        facts["rate_limit_type"] = kind
    resets = getattr(info, "resets_at", None)
    if type(resets) in (int, float) and 0 < resets < 1e13:
        facts["resets_at"] = int(resets)
    used = getattr(info, "utilization", None)
    if type(used) in (int, float) and 0 <= used <= 1.5:
        facts["utilization"] = round(float(used), 4)
    return facts if "status" in facts else {}


def _refusing(facts):
    """Review F1: the limit refuses work (rejected, and no extra usage carrying the work on)."""
    return facts.get("status") == "rejected" and facts.get("overage_status") not in ("allowed", "allowed_warning")


def _note_limit_event(message):
    facts = _limit_facts(getattr(message, "rate_limit_info", None))
    if facts:
        _LIMIT_SEEN.clear()
        _LIMIT_SEEN.update(facts)
        _LIMIT_KINDS[facts.get("rate_limit_type", "any")] = dict(facts)
        if _refusing(facts):
            _LIMIT_REFUSED.clear()
            _LIMIT_REFUSED.update(facts)
    return facts


async def _typed_failure_stream(stream, failed):
    """Source234: after an assistant error the CLI still sends its terminal result, which says why (terminal_reason,
    e.g. prompt_too_long). If the stream fails before that result, the assistant error is raised with what it has."""
    try:
        async for message in stream:
            yield message
    except Exception as exc:
        if "error" not in failed:
            raise
        failed["error"].state.update(_typed_facts(exc, status=False))
        raise failed["error"] from exc


# Source240/242: AR's own cache marks. 1h is valid in front of the CLI's own mark whether that is 5m or 1h.
_AR_CACHE_MARK = {"type": "ephemeral", "ttl": "1h"}
# The bundled CLI's terminal reasons for a prompt that is too long (claude_sdk_provider._PROMPT_TOO_LONG).
_LENGTH_REFUSALS = frozenset({"prompt_too_long", "blocking_limit"})


def _block_prompt(blocks, *, marks=True):
    """Source239: the one user message the string path sends, with one text block per part of the host's prompt. The
    CLI marks the last block for caching, so a longer later prompt can read this one back at a block boundary."""
    if not blocks or any(not isinstance(block, str) or not block for block in blocks):
        raise ValueError("SDK prompt blocks must be nonempty text")
    content = [{"type": "text", "text": block} for block in blocks]
    if marks and len(content) >= 3:
        # Source240: the CLI's one mark is on the last block, the newest message, which the next call changes (AR's
        # per-call host status follows the results). Marking the end of everything before it lets the next call read
        # that part back. 1h: valid in front of the CLI's own mark whether that is 5m or 1h.
        content[-2]["cache_control"] = dict(_AR_CACHE_MARK)
        # Source247: one AR mark only. 242's second mark, on the header, came before every Claude block call failing
        # live (api_error), most likely past the API's 4 marks with the CLI's own. Don't add one without reading the
        # CLI's own count first.
    message = {"type": "user", "session_id": "", "parent_tool_use_id": None,
               "message": {"role": "user", "content": content}}

    async def one_message():
        yield message
    return one_message()


async def run(prompt, *, model, effort, max_output_tokens, timeout_seconds, response_schema=None, sdk=None, cli_path=None,
              cache_marks=True):
    _progress.update(stage=None, lines=0)
    if sdk is None:
        import claude_agent_sdk as sdk
        from claude_agent_sdk.types import StreamEvent
    else:
        StreamEvent = sdk.StreamEvent

    schema = None if response_schema is None else json.loads(response_schema)
    host_protocol = (
        isinstance(schema, dict) and isinstance(schema.get("anyOf"), list)
        and any(isinstance(branch, dict) and isinstance(branch.get("properties"), dict)
                and branch["properties"].get("type") == {"const": "tool_calls"}
                and isinstance(branch["properties"].get("calls"), dict)
                for branch in schema["anyOf"])
    )
    max_turns = 1 if schema is None else 2
    host_names = _host_tool_names(schema) if host_protocol else frozenset()
    # SDK's only permitted internal tool is its JSON formatter. It cannot
    # execute AR effects. Host tool validation and dispatch remain unchanged.
    formatter_tools = set() if schema is None else {"StructuredOutput"}
    options = sdk.ClaudeAgentOptions(
        cli_path=cli_path, model=model, effort=effort, tools=[], allowed_tools=sorted(formatter_tools), mcp_servers={},
        strict_mcp_config=True, permission_mode="dontAsk", setting_sources=[],
        system_prompt=("Process the Agent Rocko request envelope exactly. "
                      "All tools are host-mediated. Return only the requested next response."
                      + (" Use StructuredOutput to return its response object according to the supplied schema. "
                         "Host tool names in the request envelope are not SDK-native tools. "
                         "When the schema permits a host tool request, encode type=tool_calls and the calls array "
                         "inside that response object. Never invoke a host tool through an SDK-native tool_use block; "
                         "that ends this attempt without executing it. Only AR validates and executes host proposals."
                         if host_protocol else "")),
        max_turns=max_turns, continue_conversation=False, skills=[], plugins=[], verbatim_prompts=True,
        include_partial_messages=True,
        # StructuredOutput is a tool: its root must be an ordinary object.
        # Nest the provider-neutral response union, then unwrap exactly once.
        output_format=None if schema is None else {"type": "json_schema", "schema": {
            "type": "object", "additionalProperties": False,
            "properties": {"response": schema}, "required": ["response"]}},
        max_buffer_size=8 * 1024 * 1024,
        extra_args={"no-session-persistence": None, "disable-slash-commands": None},
        env={"CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(max_output_tokens),
             "CLAUDE_CODE_MAX_RETRIES": "0", "DISABLE_AUTOUPDATER": "1",
             "DISABLE_COMPACT": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
             "CLAUDE_CODE_DISABLE_ATTACHMENTS": "1", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
             "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1",
             "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
             "API_TIMEOUT_MS": str(int(timeout_seconds * 1000)),
             "CLAUDE_AGENT_SDK_CLIENT_APP": "agent-rocko"},
    )
    observed_models = set()
    response_ids = set()
    stop_reason = None
    terminal = None
    initialized = False
    stream_response_id = None
    raw_tool_ids = set()
    raw_tool_names = {}
    proposal_response_id = None
    proposed_blocks = []
    proposal_stop = None
    discarded_text_bytes = 0
    stream_usage = {}  # Source252: the current response's usage from its stream events.

    def proposal_error(reason):
        error = SdkBoundaryError(reason)
        error.state = {"host_tool_blocks": len(proposed_blocks),
                       "formatter_blocks": sum(name in formatter_tools for name in raw_tool_names.values()),
                       "text_bytes": discarded_text_bytes, "response_ids_seen": len(response_ids)}
        return error

    def completed_proposal():
        if not proposed_blocks or proposal_stop != "tool_use":
            return None
        if any(name in formatter_tools for name in raw_tool_names.values()):
            raise proposal_error("SDK returned an ambiguous host tool proposal")
        if len(observed_models) != 1:
            raise SdkBoundaryError("SDK returned an ambiguous host tool proposal")
        ids = {block.id for block in proposed_blocks}
        if len(ids) != len(proposed_blocks):
            raise SdkBoundaryError("SDK returned an ambiguous host tool proposal")
        if ids != raw_tool_ids:
            return None  # Other blocks from this same response have not arrived.
        if any(raw_tool_names.get(block.id) != block.name for block in proposed_blocks):
            raise SdkBoundaryError("SDK returned an ambiguous host tool proposal")
        result = _host_proposal(proposed_blocks, next(iter(observed_models)))
        result.update(sdk_stop_reason="tool_use", sdk_terminal_received=False,
                      discarded_text_bytes=discarded_text_bytes)
        # Source252: the terminal result never comes, so the proposing response's own stream usage stands for it.
        if "input_tokens" in stream_usage and "output_tokens" in stream_usage:
            usage, cached, written = _usage_fields(stream_usage)
            result.update(usage=usage, cached_prompt_tokens=cached, cache_written_prompt_tokens=written,
                          usage_basis="stream_message")
        return result
    failed = {}  # Source234: an assistant error waits for the terminal result that types it.
    if isinstance(prompt, list):
        prompt = _block_prompt(prompt, marks=cache_marks)
    async with (aclosing(sdk.query(prompt=prompt, options=options)) as raw_stream,
                aclosing(_typed_failure_stream(raw_stream, failed)) as stream):
        async for message in stream:
            if isinstance(message, getattr(sdk, "RateLimitEvent", ())):
                _note_limit_event(message)  # Source332a: kept; it says nothing about this turn's own answer.
                continue
            if "error" in failed:
                if isinstance(message, sdk.ResultMessage):
                    # The status is left out: other assistant errors keep the recovery they had.
                    failed["error"].state.update(_typed_facts(message, status=False))
                    # Source247 (auditor): the HTTP status, for the record only, under its own name, so recovery
                    # keyed on api_error_status is unchanged and the next failure says whether it was a 400.
                    status = getattr(message, "api_error_status", None)
                    if type(status) is int and 100 <= status <= 599:
                        failed["error"].state["api_error_http_status"] = status
                if isinstance(message, (sdk.ResultMessage, sdk.AssistantMessage, StreamEvent)):
                    raise failed["error"]
                continue
            is_init = isinstance(message, sdk.SystemMessage) and message.subtype == "init"
            if terminal is not None and (is_init or isinstance(message, (sdk.AssistantMessage, StreamEvent))):
                raise SdkBoundaryError("SDK returned execution data after terminal result")
            if isinstance(message, StreamEvent):
                if message.parent_tool_use_id is not None:
                    error = SdkBoundaryError("SDK assistant failed or entered a nested agent")
                    error.state = {"nested_agent": True}
                    raise error
                if not initialized:
                    raise SdkBoundaryError("SDK returned execution without validated initialization")
                event = message.event
                if _progress["stage"] is not None:
                    progress(_progress["stage"])  # Source147: still working; printed at most every HEARTBEAT_SECONDS.
                delta = event.get("delta") if isinstance(event, dict) else None
                if isinstance(event, dict) and event.get("type") == "message_start":
                    progress("thinking")  # The response began; no text yet (Source132).
                    identity = (event.get("message") or {}).get("id")
                    if proposed_blocks and identity != proposal_response_id:
                        raise proposal_error("SDK continued before its host proposal completed")
                    if identity != stream_response_id and not proposed_blocks:
                        raw_tool_ids.clear()
                        raw_tool_names.clear()
                        proposal_stop = None
                        discarded_text_bytes = 0
                    if identity != stream_response_id:
                        stream_usage.clear()
                    stream_response_id = identity
                    started = (event.get("message") or {}).get("usage")
                    if isinstance(started, dict):
                        stream_usage.update({key: started[key] for key in _USAGE_KEYS if key in started})
                if (isinstance(event, dict) and event.get("type") == "message_delta"
                        and isinstance(event.get("usage"), dict)):
                    # Source252: output so far, and any input counts the API repeats here.
                    stream_usage.update({key: event["usage"][key] for key in _USAGE_KEYS if key in event["usage"]})
                if isinstance(event, dict) and event.get("type") == "content_block_start":
                    block = event.get("content_block") or {}
                    if block.get("type") in ("thinking", "redacted_thinking", "text", "tool_use"):
                        # A structured answer arrives as a tool block, so it counts as writing (Source132).
                        progress("thinking" if "thinking" in block.get("type") else "writing")
                    if block.get("type") == "tool_result" and proposed_blocks:
                        raise SdkBoundaryError("SDK continued before its host proposal completed")
                    if block.get("type") == "tool_use":
                        identity = block.get("id")
                        if not isinstance(identity, str) or identity in raw_tool_ids or len(raw_tool_ids) >= 32:
                            raise SdkBoundaryError("SDK returned an invalid host tool proposal")
                        raw_tool_ids.add(identity)
                        raw_tool_names[identity] = block.get("name")
                if (isinstance(event, dict) and event.get("type") == "message_delta"
                        and isinstance(delta, dict) and delta.get("stop_reason") == "tool_use"):
                    if proposed_blocks and stream_response_id != proposal_response_id:
                        raise SdkBoundaryError("SDK returned an ambiguous host tool proposal")
                    proposal_stop = "tool_use"
                    proposal = completed_proposal()
                    if proposal is not None:
                        return proposal
                # The SDK can continue a truncated response internally. Close on
                # its explicit stop signal, before accepting that continuation.
                # Thinking-only exhaustion need not yield an AssistantMessage.
                if (isinstance(event, dict) and event.get("type") == "message_delta"
                        and isinstance(delta, dict) and delta.get("stop_reason") == "max_tokens"):
                    raise SdkOutputBudgetExhausted(observed_models, response_ids, max_turns)
            elif isinstance(message, sdk.AssistantMessage):
                if message.error or message.parent_tool_use_id:
                    error = SdkBoundaryError("SDK assistant failed or entered a nested agent")
                    known_errors = {"model_access_denied", "model_permission_denied", "authentication_failed", "billing_error", "rate_limit",
                                    "invalid_request", "server_error", "unknown"}
                    error.state = {"assistant_error": message.error if message.error in known_errors else "unknown",
                                   "nested_agent": bool(message.parent_tool_use_id)}
                    if message.parent_tool_use_id:
                        raise error
                    failed["error"] = error
                    continue
                if not initialized:
                    raise SdkBoundaryError("SDK returned execution without validated initialization")
                proposals = [block for block in message.content
                             if isinstance(block, sdk.ToolUseBlock) and block.name not in formatter_tools]
                unexpected = [block.name for block in proposals if block.name not in host_names]
                if unexpected:
                    error = SdkBoundaryError("SDK attempted a native tool outside AR")
                    # Names are provider text: keep comparable fingerprints, never
                    # arbitrary names, arguments, results or reasoning in logs.
                    error.state = {"unexpected_tool_count": len(unexpected),
                                   "unexpected_tool_names_sha256": [
                                       hashlib.sha256(name.encode("utf-8", errors="surrogatepass")).hexdigest()
                                       for name in unexpected[:8] if isinstance(name, str)],
                                   "unexpected_tool_names_truncated": len(unexpected) > 8}
                    raise error
                # The SDK may split one API response into several content-block
                # messages. Their shared message_id, not result.num_turns, counts
                # the actual model responses permitted by this AR request.
                response_id = getattr(message, "message_id", None)
                if (not isinstance(response_id, str) or not 1 <= len(response_id) <= 256
                        or any(char.isspace() or ord(char) < 32 or ord(char) == 127
                               for char in response_id)):
                    error = SdkBoundaryError("SDK returned invalid assistant response identity")
                    error.state = {"observed_response_count": len(response_ids), "response_limit": max_turns}
                    raise error
                if response_id not in response_ids:
                    if proposed_blocks and response_id != proposal_response_id:
                        raise SdkBoundaryError("SDK continued before its host proposal completed")
                    if len(response_ids) >= max_turns:
                        error = SdkBoundaryError("SDK exceeded the assistant response limit")
                        error.state = {"observed_response_count": len(response_ids) + 1, "response_limit": max_turns}
                        raise error
                    response_ids.add(response_id)
                observed_models.add(message.model)
                stop_reason = message.stop_reason or stop_reason
                if stop_reason == "max_tokens":
                    raise SdkOutputBudgetExhausted(observed_models, response_ids, max_turns)
                for block in message.content:
                    text = getattr(block, "text", None)
                    if isinstance(text, str):
                        discarded_text_bytes += len(text.encode("utf-8"))
                if proposals:
                    if (len(observed_models) != 1
                            or response_id != stream_response_id
                            or any(isinstance(block, sdk.ToolUseBlock) and block.name in formatter_tools
                                   for block in message.content)):
                        raise SdkBoundaryError("SDK returned an ambiguous host tool proposal")
                    proposal_response_id = response_id
                    proposed_blocks.extend(proposals)
                    if len(proposed_blocks) > 32:
                        raise SdkBoundaryError("SDK returned an invalid host tool proposal")
                    # Wait for the complete API response, including parallel
                    # blocks, then close before allowing another SDK turn.
                    proposal = completed_proposal()
                    if proposal is not None:
                        return proposal
            elif proposed_blocks and isinstance(message, getattr(sdk, "UserMessage", ())):
                # The CLI refuses a host tool as its block streams, so this can come before the
                # response's own stop. Nothing ran: the SDK has no tools. A new message_start is
                # what shows a second response, so keep waiting for the stop.
                continue
            elif is_init:
                # The bundled CLI emits both arrays, including on valid init refreshes.
                # Missing or false-y malformed fields cannot attest an empty tool surface.
                data = message.data
                if (not isinstance(data, dict) or not isinstance(data.get("tools"), list)
                        or any(not isinstance(tool, str) for tool in data["tools"])
                        or not isinstance(data.get("mcp_servers"), list)):
                    raise SdkBoundaryError("SDK returned invalid initialization metadata")
                if set(data["tools"]) - formatter_tools or data["mcp_servers"]:
                    raise SdkBoundaryError("SDK disclosed native tools outside AR")
                initialized = True
            elif isinstance(message, sdk.ResultMessage):
                if terminal is not None:
                    raise SdkBoundaryError("SDK returned more than one terminal result")
                if not initialized and not message.is_error:
                    raise SdkBoundaryError("SDK returned execution without validated initialization")
                terminal = message
    if (terminal is None or terminal.is_error or terminal.subtype != "success"
            or terminal.terminal_reason not in (None, "completed")
            or terminal.permission_denials or terminal.deferred_tool_use
            # num_turns is SDK accounting, not the response-ID count above.
            or type(terminal.num_turns) is not int or terminal.num_turns < 1
            or len(observed_models) != 1):
        error = SdkBoundaryError("SDK did not complete one successful model turn")
        error.state = {"terminal_present": terminal is not None, "observed_model_count": len(observed_models),
                       "observed_response_count": len(response_ids), "response_limit": max_turns}
        if terminal is not None:
            error.state.update(is_error=terminal.is_error, num_turns=terminal.num_turns,
                               has_denials=bool(terminal.permission_denials),
                               has_deferred_tool=bool(terminal.deferred_tool_use))
            status = getattr(terminal, "api_error_status", None)
            if type(status) is int and 100 <= status <= 599:
                error.state["api_error_status"] = status
            for key in ("subtype", "terminal_reason", "stop_reason"):
                value = getattr(terminal, key, None)
                error.state[key] = value if value is None or (isinstance(value, str)
                    and value.replace("_", "").isalnum() and len(value) <= 64) else "unknown"
        raise error
    reason = terminal.stop_reason or stop_reason
    if reason == "max_tokens":
        raise SdkOutputBudgetExhausted(observed_models, response_ids, max_turns)
    if reason not in {"end_turn", "stop_sequence"} and not (
            schema is not None and reason == "tool_use" and terminal.structured_output is not None):
        raise SdkBoundaryError("SDK has no successful stop reason")
    usage = terminal.usage
    cached = written = None
    if usage is not None:
        usage, cached, written = _usage_fields(usage)
    content = terminal.result
    if schema is not None:
        output = terminal.structured_output
        if (not isinstance(output, dict) or set(output) != {"response"}
                or not isinstance(output["response"], dict)):
            raise SdkBoundaryError("SDK returned no response text")
        content = json.dumps(output["response"], ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if not isinstance(content, str) or not content:
        raise SdkBoundaryError("SDK returned no response text")
    return {"schema_version": 1, "content": content, "model": observed_models.pop(),
            "finish_reason": "stop",
            "usage": usage, "cached_prompt_tokens": cached, "cache_written_prompt_tokens": written, "error": None,
            "sdk_terminal_received": True, "sdk_stop_reason": reason, "result_shape": _result_shape(terminal)}


_SHAPE_WORDS = ("window", "context", "token")


def _result_shape(terminal):
    """Source269 (step 0): which fields the SDK's terminal result has, to learn whether it reports the model's context
    window. Field names only, plus integers whose key names a window, context or token count; bounded. A diagnostic:
    anything unexpected while reading it gives "invalid", never a failed call."""
    try:
        return _read_shape(terminal)
    except Exception:  # noqa: BLE001 - the shape is optional evidence; the answer already succeeded.
        return "invalid"


def _read_shape(terminal):
    import dataclasses
    names = (getattr(terminal, "__dict__", None) or
             ([item.name for item in dataclasses.fields(terminal)] if dataclasses.is_dataclass(terminal) else ()))
    fields = sorted(name[:64] for name in names if isinstance(name, str))[:48]
    usage = getattr(terminal, "model_usage", None)
    models = []
    for model, row in (list(usage.items())[:4] if isinstance(usage, dict) else ()):
        if isinstance(model, str) and isinstance(row, dict):
            items = [(str(key)[:64], value) for key, value in list(row.items())[:32]]
            models.append({"model": model[:80], "keys": sorted(key for key, _ in items),
                           "numbers": {key: value for key, value in items if type(value) is int
                                       and 0 <= value <= 2 ** 53 and any(w in key.lower() for w in _SHAPE_WORDS)}})
    return {"fields": fields, "model_usage": models}


def _run_once_more_without_marks(prompt, options):
    """Source242: AR's cache marks are optional. A block prompt refused as an invalid request (not for its length)
    may be refused for them (the API allows 4 marks; a CLI update may set more), so the same request runs once more
    without them and says so. Typed facts only, never error text. Any other failure stands as it was."""
    try:
        return asyncio.run(run(prompt, **options))
    except SdkBoundaryError as error:
        state = getattr(error, "state", None) or {}
        if not (isinstance(prompt, list) and len(prompt) >= 3 and state.get("assistant_error") == "invalid_request"
                and state.get("terminal_reason") not in _LENGTH_REFUSALS):
            raise
    try:
        result = asyncio.run(run(prompt, cache_marks=False, **options))
    except SdkBoundaryError as error:
        error.state = {**(getattr(error, "state", None) or {}), "cache_marks_dropped": True}
        raise
    result["cache_marks_dropped"] = True
    return result


# Source291 (Phase 1): job mode. Claude does a whole job in its copy with its own tools, inside AR's job sandbox.
# No host proposals, no subagents, no MCP, no approval prompts (dontAsk: anything not allowed is refused, never
# asked). Claude's own bash sandbox sends its network to AR's proxy port. Each line is content-free for the host's
# job watch: a step's label and hashes of the call and its result, never the result itself.
JOB_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "Bash", "TodoWrite")
JOB_WEB_TOOLS = ("WebFetch", "WebSearch")
JOB_NEVER = ("Task", "Agent")  # Subagents stay off in Phase 2 (auditor 160500 fix 5).
JOB_READ_TOOLS = ("Read", "Glob", "Grep", "Bash")  # A reviewer reads and judges; its copy is read-only as well.
MODEL_LINE_SECONDS = 1.0


# failfact1: the CLI's own error category on an api_retry line (its fixed labels) to the host's closed kinds.
_RETRY_LABELS = {"authentication_failed": "auth", "billing_error": "usage_limit", "rate_limit": "rate_limit"}
# Slice 5 (a): the SDK's whole set of api_retry error labels; one of them goes on the retry line as it is.
_RETRY_ERRORS = frozenset({"authentication_failed", "billing_error", "rate_limit", "invalid_request", "server_error",
                           "unknown", "max_output_tokens"})


def _retry_facts(data):
    """failfact1: a retry's kind and HTTP status, from the api_retry message's fixed fields only (error_status, and
    error as one of the CLI's category labels); never its text. A status says it all: 429 rate_limit, 401/403 auth,
    402 usage_limit, any other http_status. With none: the label's kind, else "other"."""
    data = data if isinstance(data, dict) else {}
    status = data.get("error_status")
    status = status if type(status) is int and 100 <= status <= 599 else None
    if status is not None:
        kind = {429: "rate_limit", 401: "auth", 403: "auth", 402: "usage_limit"}.get(status, "http_status")
    else:
        kind = _RETRY_LABELS.get(data.get("error") if isinstance(data.get("error"), str) else None, "other")
    label = data.get("error")
    return {"kind": kind, "http_status": status,
            **({"error": label} if isinstance(label, str) and label in _RETRY_ERRORS else {})}


def job_line(**fields):
    print(json.dumps({"type": "job", **fields}, ensure_ascii=True, separators=(",", ":"), default=str), flush=True)


# With ensure_ascii, a non-BMP character takes 12 bytes as two JSON escapes. This leaves room for framing
# and the newline under native_cli_provider.MAX_NATIVE_CLI_LINE_BYTES (1 MiB).
_RESULT_CHARS = 60_000


def _say_result(text: str) -> None:
    if len(text) <= _RESULT_CHARS:
        job_line(event="result", text=text)
        return
    parts = (len(text) + _RESULT_CHARS - 1) // _RESULT_CHARS
    for part, start in enumerate(range(0, len(text), _RESULT_CHARS)):
        job_line(event="result", text=text[start:start + _RESULT_CHARS], part=part, parts=parts)


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode("utf-8", "surrogatepass")).hexdigest()[:24]


MAX_OPEN_RESPONSES = 64


def _turn_event(event, responses, parent=None):
    """Source341a: one API response's facts from its raw stream events, kept by the event's parent_tool_use_id
    (fix S3: an interleaved message never closes or takes another's facts); at message_stop (or, if that never came,
    at the same parent's next message_start, or when the stream loop is left), one "turn" line. Usage only as the
    stream gives it (the keys brain mode reads, whole numbers), never text. Never raises."""
    parent = parent if isinstance(parent, str) else None
    try:
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        response = responses.get(parent)
        if kind == "message_start":
            if response is not None:  # The same parent's response whose stop never came: said first, as it stands.
                _say_turn(responses.pop(parent), parent)
            if len(responses) >= MAX_OPEN_RESPONSES:
                return
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            responses[parent] = {"started": _clock(), "model": message.get("model"), "usage": {}}
            _turn_usage(responses[parent], message.get("usage"))
        elif kind == "message_delta" and response is not None:
            _turn_usage(response, event.get("usage"))
            delta = event.get("delta") if isinstance(event.get("delta"), dict) else {}
            if isinstance(delta.get("stop_reason"), str):
                response["stop_reason"] = delta["stop_reason"][:64]
        elif kind == "message_stop" and response is not None:
            _say_turn(responses.pop(parent), parent)
    except Exception:
        responses.pop(parent, None)


def _say_turn(response, parent):
    job_line(event="turn", ms=round((_clock() - response["started"]) * 1000, 3),
             model=response.get("model") if isinstance(response.get("model"), str) else None,
             usage=response["usage"], stop_reason=response.get("stop_reason"),
             **({"nested": True} if parent is not None else {}))


def _say_open_turns(responses):
    for parent in list(responses):
        try:
            _say_turn(responses.pop(parent), parent)
        except Exception:
            pass


class _TurnsSaid:
    """Source341a (fix S3): every response still open is said when the stream loop is left, normally or by an
    exception (the exception goes on as before)."""

    def __init__(self, responses):
        self.responses = responses

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        _say_open_turns(self.responses)
        return False


def _turn_usage(response, usage):
    if isinstance(usage, dict):
        response["usage"].update({key: usage[key] for key in _USAGE_KEYS
                                  if type(usage.get(key)) is int and 0 <= usage[key] <= 2 ** 53})


JOB_TOOLS_BRIDGE = "/run/ar-job/tools-bridge.py"  # Step 4b: AR's tool bridge, bound into the job (cli_job_sandbox).
JOB_AR_TOOLS = ("mcp__ar__image_nodes", "mcp__ar__image_generate")
JOB_AR_TOOL_TIMEOUT_MS = 660_000  # One image's limit (600 s) and a margin.
# Step 5a: Rocko's chat turn on Claude's own tools. Only these three of Claude's own tools (no shell, no writes, no
# web, no subagents), plus every tool of AR's one server ("mcp__ar", the page AR lists for this turn).
CHAT_OWN_TOOLS = ("Read", "Glob", "Grep")
CHAT_AR_SERVER = "mcp__ar"
# One AR tool call: 5b, a card held for the person (chat_tool_server.MAX_HOLD_SECONDS) and a margin. AR's server ends
# every call itself first; this is the CLI's backstop.
CHAT_AR_TOOL_TIMEOUT_MS = 3_900_000


def job_options(sdk, *, model, effort, max_output_tokens, timeout_seconds, proxy_port, internet, cli_path,
                read_only=False, job_tools=None, chat_tools=None, mcp_startup_seconds=30):
    """A fresh job with the role's native allowlist and, when requested, the AR server."""
    import os
    if chat_tools is not None and job_tools is not None:
        raise ValueError("A turn can use only one AR server")
    bridge = chat_tools or job_tools
    if bridge is not None and (not isinstance(bridge, str) or not bridge.startswith("/usr/")):
        raise ValueError("AR tools require the system python3")
    readonly = read_only or chat_tools is not None
    native = CHAT_OWN_TOOLS if readonly else JOB_TOOLS
    allowed = [*native, *(JOB_WEB_TOOLS if internet else ()), *([CHAT_AR_SERVER] if bridge else [])]
    never = [*JOB_NEVER, *(() if internet else JOB_WEB_TOOLS),
             *(name for name in JOB_TOOLS if name not in native)]
    return sdk.ClaudeAgentOptions(
        cli_path=cli_path, model=model, effort=effort, cwd=os.getcwd(),
        tools=[name for name in allowed if name != CHAT_AR_SERVER], allowed_tools=allowed,
        disallowed_tools=never, strict_mcp_config=True,
        mcp_servers={} if bridge is None else {"ar": {"type": "stdio", "command": "/bin/sh" if chat_tools else bridge,
            "args": ["/run/ar-job/bridge-launch", "-I", JOB_TOOLS_BRIDGE] if chat_tools else ["-I", JOB_TOOLS_BRIDGE]}},
        permission_mode="dontAsk", setting_sources=[], continue_conversation=False, skills=[], plugins=[],
        include_partial_messages=True, max_buffer_size=8 * 1024 * 1024,
        sandbox={"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False,
                 "network": {"httpProxyPort": proxy_port}},
        extra_args={"no-session-persistence": None, "disable-slash-commands": None},
        env={"CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(max_output_tokens), "DISABLE_AUTOUPDATER": "1",
             "DISABLE_COMPACT": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
             "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "API_TIMEOUT_MS": str(int(timeout_seconds * 1000)),
             "CLAUDE_AGENT_SDK_CLIENT_APP": "agent-rocko",
             **({"MCP_TIMEOUT": str(mcp_startup_seconds * 1000),
                 "MCP_TOOL_TIMEOUT": str(CHAT_AR_TOOL_TIMEOUT_MS if chat_tools else JOB_AR_TOOL_TIMEOUT_MS)} if bridge else {})})


def _sdk_cache_usable(site):
    """Can this interpreter read the SDK entry point's cache with a matching header? No writes or imports of SDK code."""
    import importlib.util
    source = os.path.join(site, "claude_agent_sdk", "__init__.py")
    cache = importlib.util.cache_from_source(source)
    if not os.path.isfile(cache) or not os.path.isfile(source):
        return False
    with open(cache, "rb") as bytecode:
        header = bytecode.read(16)
        if len(header) != 16 or header[:4] != importlib.util.MAGIC_NUMBER or not bytecode.read(1):
            return False
    flags = int.from_bytes(header[4:8], "little")
    if flags == 0:
        info = os.stat(source)
        return (int(info.st_mtime) & 0xffffffff == int.from_bytes(header[8:12], "little")
                and info.st_size & 0xffffffff == int.from_bytes(header[12:], "little"))
    if flags == 3 and os.path.getsize(source) <= 1024 * 1024:
        with open(source, "rb") as script:
            return importlib.util.source_hash(script.read(1024 * 1024)) == header[8:]
    return flags == 1  # Python trusts an unchecked hash.


def _report_import_environment(cli_path):
    try:
        _status.write(f"worker path_count {len(sys.path)}\n".encode("ascii"))
        if cli_path:
            site = os.path.dirname(os.path.dirname(os.path.dirname(cli_path)))
        else:
            site = next((p for p in sys.path if os.path.isfile(os.path.join(p, "claude_agent_sdk", "__init__.py"))), None)
        readable = bool(site and os.path.isdir(site) and os.access(site, os.R_OK | os.X_OK))
        _status.write(f"worker sdk_site_readable {int(readable)}\n".encode("ascii"))
        usable = readable and _sdk_cache_usable(site)
    except (OSError, ValueError, NotImplementedError):
        usable = False
    try:
        _status.write(f"worker sdk_pycache_usable {int(usable)}\n".encode("ascii"))
    except (OSError, ValueError):
        pass


def _import_claude_agent_sdk():
    import claude_agent_sdk
    from claude_agent_sdk.types import StreamEvent
    return claude_agent_sdk, StreamEvent


async def run_job(prompt, *, model, effort, max_output_tokens, timeout_seconds, proxy_port, internet, cli_path=None,
                  sdk=None, read_only=False, job_tools=None, chat_tools=None, catalog_permits=None, mcp_startup_seconds=30):
    if sdk is None:
        if _status is not None:
            _report_import_environment(cli_path)
        sdk, StreamEvent = _import_claude_agent_sdk()
    else:
        StreamEvent = sdk.StreamEvent
    _worker_stage("sdk_imported")
    options = job_options(sdk, model=model, effort=effort, max_output_tokens=max_output_tokens,
                          timeout_seconds=timeout_seconds, proxy_port=proxy_port, internet=internet,
                          cli_path=cli_path, read_only=read_only, job_tools=job_tools, chat_tools=chat_tools,
                          mcp_startup_seconds=mcp_startup_seconds)
    import os
    if os.environ.get("AR_CATALOG_GUARD") == JOB_TOOLS_BRIDGE and catalog_permits is None:
        import runpy
        catalog_permits = runpy.run_path(JOB_TOOLS_BRIDGE)["catalog_permits"]
    admitted = False
    if catalog_permits is not None:
        async def before_tool(_input, _tool_id, _context):
            if catalog_permits("tool"):
                return {}  # Continue through the existing role-specific permission rules.
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": "The model has not started with AR's tools"}}
        options.hooks = {"PreToolUse": [sdk.HookMatcher(hooks=[before_tool])]}
    tools = {}
    last_model = None
    terminal = None
    rate_limit_event = getattr(sdk, "RateLimitEvent", ())
    # Source341a: one "turn" line per API response, from the stream's own events (message_start carries the
    # response's model and input usage; message_delta its output usage and stop reason; message_stop ends it), the
    # same events brain mode reads its usage from. Counts and typed words only. Open responses are kept by the stream
    # event's parent_tool_use_id (None: the job's own), and every one still open is said when the loop is left.
    responses = {}

    def model_line():
        nonlocal last_model
        now = _clock()
        if last_model is None or now - last_model >= MODEL_LINE_SECONDS:
            last_model = now
            job_line(event="model")

    async def user_message():
        # The SDK writes a string prompt before consuming its bounded event queue. Streaming
        # the same single message lets it drain startup events while writing a large request.
        # It first pulls this iterator after connecting the vendor, then resumes it after write().
        _worker_stage("vendor_started")
        yield {"type": "user", "session_id": "", "parent_tool_use_id": None,
               "message": {"role": "user", "content": prompt}}
        _worker_stage("prompt_sent")

    submitted_ns = time.monotonic_ns()
    first = True
    _worker_stage("sdk_started")
    async with aclosing(sdk.query(prompt=user_message(), options=options)) as stream, _TurnsSaid(responses):
        async for message in stream:
            if first:
                if _dump_armed:
                    faulthandler.cancel_dump_traceback_later()
                _worker_stage("first_event")
                first = False
            if chat_tools and not admitted:
                # Only bounded SDK tags leave the worker. Message bodies may contain model or login data.
                kind = type(message).__name__
                if isinstance(message, sdk.SystemMessage):
                    kind = "system." + str(message.subtype)
                elif isinstance(message, StreamEvent):
                    kind = "stream." + str(message.event.get("type"))
                allowed = {"AssistantMessage", "UserMessage", "ResultMessage", "RateLimitEvent",
                           "system.init", "system.api_retry", "system.status", "system.hook_started",
                           "system.hook_response", "system.hook_progress", "stream.ping", "stream.message_start",
                           "stream.content_block_start", "stream.content_block_delta", "stream.message_delta"}
                if kind not in allowed:
                    kind = type(message).__name__
                fields = {"kind": kind, "at_ns": time.monotonic_ns()}
                if isinstance(message, sdk.SystemMessage):
                    servers = (getattr(message, "data", None) or {}).get("mcp_servers")
                    if isinstance(servers, list):
                        state = next((row.get("status") for row in servers if isinstance(row, dict)
                                      and row.get("name") == "ar"), "missing")
                        fields["mcp"] = state if state in ("pending", "connected", "missing", "failed",
                                                           "disabled", "needs-auth") else "unknown"
                job_line(event="sdk_discovery", **fields)
            if catalog_permits is not None and not admitted:
                if isinstance(message, StreamEvent) and message.event.get("type") == "message_start":
                    began_ns = time.monotonic_ns()
                elif (isinstance(message, StreamEvent) and message.event.get("type") != "ping"
                      or isinstance(message, sdk.AssistantMessage) and not message.error
                      or isinstance(message, sdk.ResultMessage) and not message.is_error):
                    # A buffered result without a start frame cannot date the request. Use its submission.
                    began_ns = submitted_ns
                else:
                    began_ns = None
                if began_ns is not None:
                    admitted = catalog_permits("stream", at_ns=began_ns)
                    if not admitted:
                        job_line(event="response_before_list")
                        break
            if getattr(message, "parent_tool_use_id", None):
                job_line(event="boundary_refused")
                raise SdkBoundaryError("Claude reported a nested agent in a single-agent job")
            if isinstance(message, StreamEvent):
                model_line()
                _turn_event(message.event, responses, getattr(message, "parent_tool_use_id", None))
            elif isinstance(message, sdk.AssistantMessage):
                if message.error:
                    job_line(event="failure", kind=message.error if message.error in (
                        "authentication_failed", "billing_error", "rate_limit", "invalid_request", "server_error",
                        "model_access_denied", "model_permission_denied")
                        else "unknown", **_typed_facts(message), **(_LIMIT_REFUSED if message.error == "rate_limit" else {}))
                    continue
                for block in message.content:
                    if isinstance(block, sdk.ToolUseBlock):
                        if block.name in JOB_NEVER:
                            job_line(event="boundary_refused")
                            raise SdkBoundaryError("Claude reported a subagent tool in a single-agent job")
                        label = f"{block.name} {json.dumps(block.input, ensure_ascii=False, default=str)}"[:200]
                        tools[block.id] = (_digest(block.name, block.input), label, block.name)
                        job_line(event="tool_start", id=block.id, label=label, name=block.name)
                model_line()
            elif isinstance(message, getattr(sdk, "UserMessage", ())):
                content = message.content if isinstance(message.content, list) else []
                for block in content:
                    if isinstance(block, getattr(sdk, "ToolResultBlock", ())):
                        step, label, name = tools.pop(block.tool_use_id, (_digest("unknown"), "", None))
                        job_line(event="tool_done", id=block.tool_use_id, step=step, label=label, name=name,
                                 result=_digest(block.content, block.is_error), is_error=bool(block.is_error))
            elif isinstance(message, rate_limit_event):
                facts = _note_limit_event(message)  # Source332a: the facts go to the host on their own line.
                job_line(event="limit", **facts) if facts else job_line(event="other")  # Review F1: not a failure.
            elif isinstance(message, sdk.ResultMessage):
                terminal = message
            elif isinstance(message, sdk.SystemMessage):
                subtype = str(message.subtype or "")
                if subtype == "init" and (job_tools or chat_tools):
                    servers = (getattr(message, "data", None) or {}).get("mcp_servers")
                    # Init is a snapshot. Discovery can still complete after a pending connection.
                    if isinstance(servers, list):
                        status = next((row.get("status") for row in servers if isinstance(row, dict)
                                       and row.get("name") == "ar"), "missing")
                        if status not in ("pending", "connected"):
                            check = status if status in ("missing", "failed", "disabled", "needs-auth") else "unknown"
                            job_line(event="bridge_refused", check=check)
                            break
                if subtype == "api_retry":
                    job_line(event="retry", **_retry_facts(getattr(message, "data", None)))
                elif "permission" in subtype or "approval" in subtype:
                    job_line(event="approval")
                else:
                    job_line(event="other")
            else:
                job_line(event="other")
    if terminal is None:
        job_line(event="failure", kind="unknown")
        return {"schema_version": 1, "error": "SdkBoundaryError", "reason": "SDK did not complete one successful model turn",
                "state": {"terminal_present": False}}
    facts = _typed_facts(terminal)
    if terminal.terminal_reason in _LENGTH_REFUSALS:
        job_line(event="failure", kind="context_full")
    elif terminal.is_error and getattr(terminal, "api_error_status", None) == 429:
        job_line(event="failure", kind="rate_limit", **_LIMIT_REFUSED)  # Review F1: the result says rate limit.
    elif terminal.is_error or terminal.subtype != "success":
        kind = {401: "authentication_failed", 402: "billing_error", 403: "authentication_failed"}.get(
            facts.get("api_error_status"), "unknown")
        job_line(event="failure", kind=kind, **facts)
    text = terminal.result if isinstance(terminal.result, str) else ""
    _say_result(text)
    usage = terminal.usage if isinstance(terminal.usage, dict) else {}
    return {"schema_version": 1, "job": True, "error": None if not terminal.is_error else "job_failed",
            "state": facts or None, "num_turns": terminal.num_turns, "result_shape": _result_shape(terminal),
            "usage": {str(k)[:64]: v for k, v in list(usage.items())[:16] if type(v) is int and 0 <= v <= 2 ** 53}}


def cli_process_ended(exc):
    """Source329a (fix 3): the exit status a job's Claude CLI process ended with, in the shell's form, when that is
    all `exc` says: the SDK's own ProcessError for a CLI that exited non-zero (a kill, a crash), not its ResultError
    (the CLI reported a failed turn first). None for anything else. The job then ends with that status and no failure
    line, as a Codex or Grok job whose CLI died does, so the host reads it the same way (cli_exit_error)."""
    try:
        import claude_agent_sdk as sdk
    except Exception:
        return None
    process_error = getattr(sdk, "ProcessError", None)
    if not isinstance(process_error, type) or not isinstance(exc, process_error):
        return None
    result_error = getattr(sdk, "ResultError", None)
    if isinstance(result_error, type) and isinstance(exc, result_error):
        return None
    status = getattr(exc, "exit_code", None)
    if type(status) is not int or status == 0:
        return None
    if status < 0:
        return min(128 - status, 255)  # A signal: -9 is the shell's 137.
    return status if status <= 255 else 1


def failure_result(exc):
    """Keep public SDK failure codes, never its raw error/result prose."""
    state = getattr(exc, "state", None) if isinstance(exc, SdkBoundaryError) else None
    if state is None:
        state = _typed_facts(exc)
    return {"schema_version": 1, "error": type(exc).__name__,
            "reason": str(exc) if isinstance(exc, SdkBoundaryError) else None,
            "state": state or None}


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--warm-version":
        _import_claude_agent_sdk()
        _worker_stage("sdk_imported")
        _worker_stage("vendor_started")
        os.execv(sys.argv[2], [sys.argv[2], "--version"])
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--max-output-tokens", type=int, required=True)
    parser.add_argument("--timeout-seconds", type=float, required=True)
    parser.add_argument("--response-schema")
    parser.add_argument("--cli-path")
    parser.add_argument("--prompt-blocks", action="store_true")
    parser.add_argument("--job", action="store_true")  # Source291
    parser.add_argument("--proxy-port", type=int)
    parser.add_argument("--no-internet", action="store_true")
    parser.add_argument("--read-only", action="store_true")  # Phase 2: a reviewer job
    parser.add_argument("--mcp-startup-seconds", type=int, default=30)
    parser.add_argument("--job-tools")  # Step 4b: the python3 that runs AR's tool bridge in a worker job
    parser.add_argument("--chat-tools")  # Step 5a: the same bridge for Rocko's chat turn (read-only own tools)
    args = parser.parse_args()
    is_job = bool(args.job)
    try:
        data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if args.job:
            _worker_stage(f"request_read {len(data)}")
        if len(data) > MAX_INPUT_BYTES or not 1 <= args.max_output_tokens <= 131072:
            raise ValueError("SDK request exceeds its bound")
        options = vars(args)
        if options.pop("job"):
            if options["proxy_port"] is None or options.pop("prompt_blocks") or options.pop("response_schema"):
                raise ValueError("SDK job arguments are invalid")
            options["internet"] = not options.pop("no_internet")
            ended = None
            try:
                result = asyncio.run(run_job(data.decode("utf-8"), **options))
            except Exception as exc:
                ended = cli_process_ended(exc)
                if ended is None:
                    job_line(event="failure", kind="unknown")  # The host's watch must see it, not only the last line.
                result = failure_result(exc)
            print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":"), default=str), flush=True)
            if ended is not None:
                sys.exit(ended)  # Source329a (fix 3): the CLI's process ended; the job ends with its status.
            return
        options.pop("mcp_startup_seconds")
        options.pop("proxy_port")
        options.pop("no_internet")
        if (options.pop("read_only") or options.pop("job_tools") is not None
                or options.pop("chat_tools") is not None):
            raise ValueError("--read-only, --job-tools and --chat-tools are for a job")
        text = data.decode("utf-8")
        prompt = text.split(PROMPT_BLOCK_SEPARATOR) if options.pop("prompt_blocks") else text
        result = _run_once_more_without_marks(prompt, options)
    except Exception as exc:
        if is_job:
            job_line(event="failure", kind="unknown")
        # No prompts, credentials, raw provider errors or transcripts in diagnostics.
        result = failure_result(exc)
    if _LIMIT_SEEN:
        result["rate_limit"] = dict(_LIMIT_SEEN)  # Source332a: Claude's last rate-limit facts for this call.
        result["rate_limits"] = list(_LIMIT_KINDS.values())  # Review F1: each limit kind's last facts, shown.
    if _LIMIT_REFUSED:
        result["rate_limit_refused"] = dict(_LIMIT_REFUSED)  # Review F1: the rejected event's own facts and reset.
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")), flush=True)
    if is_job and result.get("error"):
        sys.exit(1)


if __name__ == "__main__":
    main()
