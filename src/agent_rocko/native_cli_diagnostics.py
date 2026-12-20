"""Bounded native failure metadata; never retain diagnostic text."""

import hashlib
import json
import re

from .bounded_json import loads_bounded_json


_INSPECT_BYTES = 16 * 1024
_MAX_ATTEMPTS = 32
_MAX_ENTRIES = 8
_MAX_DETAILS_BYTES = 4096
_MAX_CONTAINER_DEPTH = 4
_MAX_PROTOCOL_EVENTS = 12
_EVENT_TYPES = frozenset({
    "thread.started", "turn.started", "turn.completed", "turn.failed", "error",
    "item.started", "item.updated", "item.completed",
})
_FINISH_REASONS = frozenset({
    "stop", "end_turn", "completed", "length", "failed", "error",
    "cancelled", "canceled",
})
_CODES = frozenset({
    "rate_limit_exceeded", "insufficient_quota", "authentication_error",
    "invalid_api_key", "context_length_exceeded", "model_not_found", "model_access_denied", "model_permission_denied",
    "invalid_request_error", "overloaded_error", "internal_server_error",
})
_ERROR_MESSAGE_PATTERNS = (
    ('context_length_exceeded', r'maximum context length|context length exceeded|prompt is too long|input exceeds (?:the )?context'),
    # Grok's weekly limit, 2026-11-02: "API error (status 402 Payment Required): Grok Build usage balance exhausted".
    ('insufficient_quota', r'insufficient quota|(?:credit|usage) balance (?:is )?(?:exhausted|insufficient)'
                           r'|billing hard limit|payment required'),
    ('invalid_api_key', r'invalid api key|authentication failed'),
    ('rate_limit_exceeded', r'rate limit exceeded|too many requests'),
    ('internal_server_error', r'internal server error|server is overloaded|server too busy'),
    ('transport_error', r'\beconnreset\b|\beconnrefused\b|\betimedout\b'),
)
# Slice 5 (a): a transport error's own word, to the job watch's connection kinds (failfact1). Read only when the words
# name exactly one of them; several, or none, say nothing more.
_TRANSPORT_WORDS = {'econnreset': 'connection_reset', 'econnrefused': 'connection_refused',
                    'etimedout': 'connection_timeout'}


def _validate_depth(record: object) -> None:
    """Limit container depth, with root at zero and a bounded iterator stack."""
    if not isinstance(record, (dict, list)):
        return
    stack = [(iter(record.values() if isinstance(record, dict) else record), 0)]
    while stack:
        children, depth = stack[-1]
        try:
            child = next(children)
        except StopIteration:
            stack.pop()
            continue
        if isinstance(child, (dict, list)):
            child_depth = depth + 1
            if child_depth > _MAX_CONTAINER_DEPTH:
                raise ValueError("diagnostic container depth exceeded")
            stack.append((
                iter(child.values() if isinstance(child, dict) else child),
                child_depth,
            ))


def claude_failure_diagnostics(value: object) -> dict:
    """Return the worker's allowlisted reason/state; never raw SDK prose."""
    if (not isinstance(value, dict) or value.get("schema_version") != 1
            or value.get("error") is None or "type" in value):
        return {}
    reasons = {"SDK assistant failed or entered a nested agent", "SDK attempted a native tool outside AR",
               "SDK disclosed native tools outside AR", "SDK returned more than one terminal result",
               "SDK did not complete one successful model turn", "SDK has no successful stop reason",
               "SDK usage is invalid", "SDK returned no response text",
               "SDK returned execution data after terminal result",
               "SDK returned execution without validated initialization",
               "SDK returned invalid initialization metadata",
               "SDK returned invalid assistant response identity",
               "SDK exceeded the assistant response limit", "SDK exhausted the output token budget",
               "SDK returned an ambiguous host tool proposal", "SDK returned an invalid host tool proposal",
               "SDK continued before its host proposal completed"}
    reason = value.get("reason")
    detail = reason if isinstance(reason, str) and reason in reasons else "Claude SDK reported a failed turn"
    facts = {}
    state = value.get("state")
    if isinstance(state, dict):
        facts = {key: state[key] for key in ("terminal_present", "is_error", "has_denials", "has_deferred_tool", "nested_agent")
                 if type(state.get(key)) is bool}
        facts.update({key: state[key] for key in ("num_turns", "observed_model_count",
                                                "observed_response_count", "response_limit")
                      if type(state.get(key)) is int and 0 <= state[key] <= 1000})
        for key in ("api_error_status", "api_error_http_status"):  # Source247: the second is for the record only.
            if type(state.get(key)) is int and 100 <= state[key] <= 599:
                facts[key] = state[key]
        for key, maximum in (("host_tool_blocks", 32), ("formatter_blocks", 32),
                             ("text_bytes", 8 * 1024 * 1024), ("response_ids_seen", 2)):
            if type(state.get(key)) is int and 0 <= state[key] <= maximum:
                facts[key] = state[key]
        labels = {"success", "error_during_execution", "error_max_turns", "error_max_budget_usd",
                  "error_max_structured_output_retries", "completed", "max_turns", "api_error",
                  "aborted_streaming", "aborted_tools", "end_turn", "max_tokens", "tool_use",
                  "prompt_too_long", "blocking_limit",  # Source234: the CLI's terminal reasons for an overflow.
                  "authentication_failed", "billing_error", "rate_limit", "invalid_request", "server_error", "unknown"}
        facts.update({key: state[key] for key in ("subtype", "terminal_reason", "stop_reason", "assistant_error")
                      if isinstance(state.get(key), str) and state[key] in labels})
        if type(state.get("unexpected_tool_count")) is int and 0 <= state["unexpected_tool_count"] <= 1_000_000:
            facts["unexpected_tool_count"] = state["unexpected_tool_count"]
        if type(state.get("unexpected_tool_names_truncated")) is bool:
            facts["unexpected_tool_names_truncated"] = state["unexpected_tool_names_truncated"]
        fingerprints = state.get("unexpected_tool_names_sha256")
        if isinstance(fingerprints, list):
            facts["unexpected_tool_names_sha256"] = [fingerprint for fingerprint in fingerprints[:8]
                if isinstance(fingerprint, str) and len(fingerprint) == 64
                and all(char in "0123456789abcdef" for char in fingerprint)]
    return {"reason": detail, "state": facts}


def _unclassified_error_shape(record: dict) -> dict:
    """Expose fixed protocol field names and lengths, never arbitrary keys/text."""
    if (record.get("type") not in ("error", "turn.failed")
            and not ("type" not in record and isinstance(record.get("error"), (dict, str)))):
        return {}
    public_fields = ("type", "message", "error", "code", "status", "status_code", "request_id")
    error = record.get("error")
    shape = {"fields": [key for key in public_fields if key in record],
             "error_kind": "object" if isinstance(error, dict) else
                 "string" if isinstance(error, str) else "absent" if "error" not in record else "other"}
    if isinstance(error, dict):
        shape["error_fields"] = [key for key in public_fields if key in error]
    message = record.get("message")
    if message is None and isinstance(error, dict):
        message = error.get("message")
    if message is None and isinstance(error, str):
        message = error
    if isinstance(message, str):
        shape["message_chars"] = len(message)
        shape["message_sha256"] = hashlib.sha256(message.encode("utf-8", errors="surrogatepass")).hexdigest()
    return {"unclassified_error_shape": shape}


def _summary(record: object) -> dict:
    sdk = claude_failure_diagnostics(record)
    if sdk:
        return {"sdk_reason": sdk["reason"], "sdk_state": sdk["state"]}
    if not isinstance(record, dict):
        return {}
    # A typed non-error record cannot supply diagnostic fields.
    if "type" in record and record["type"] not in ("error", "turn.failed"):
        return {}
    error = record.get("error")
    result = {}
    # Exact public CLI wording only. This labels what the provider reported;
    # it does not establish an expired credential or authorize a retry.
    message = record.get("message")
    if message is None and isinstance(error, dict):
        message = error.get("message")
    if record.get("type") in ("error", "turn.failed") and message == "workspace routing discovery unauthorized (401)":
        result = {"reason": "workspace_routing_unauthorized", "http_status": 401}
    candidates = (record, error) if record.get("type") in ("error", "turn.failed") or "error" in record else (error,)
    # Slice 5 (a): the CLI gave a code (or its error an error type) that is not an approved one: the value stays
    # private; the row says only that one existed and was withheld.
    unrecognised = isinstance(error, dict) and isinstance(error.get("type"), str)
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        code = candidate.get("code")
        if isinstance(code, str) and code in _CODES:
            result["code"] = code
        elif isinstance(code, str):
            unrecognised = True
        for key in ("status", "status_code"):
            status = candidate.get(key)
            if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
                result["http_status"] = status
                break
    if not result and record.get('type') in ('error','turn.failed') and isinstance(message,str):
        lowered = message[:8192].casefold()
        for code, pattern in _ERROR_MESSAGE_PATTERNS:
            if re.search(pattern, lowered):
                found = {'message_code':code, 'classification_source':'fixed_error_message_pattern'}
                named = {kind for word, kind in _TRANSPORT_WORDS.items() if re.search(r'\b' + word + r'\b', lowered)}
                if code == 'transport_error' and len(named) == 1:
                    found['transport'] = named.pop()  # Slice 5 (a): reset, refused or timed out.
                if unrecognised:
                    found['cli_code_unrecognised'] = True
                return found
    if result:
        if unrecognised:
            result["cli_code_unrecognised"] = True
        return result
    shape = _unclassified_error_shape(record)
    if shape and unrecognised:
        shape["unclassified_error_shape"]["cli_code_unrecognised"] = True
    return shape


def _protocol_event(record: object) -> dict:
    """Copy exact public protocol labels only, never messages or identifiers."""
    if not isinstance(record, dict):
        return {}
    result = {}
    event_type = record.get("type")
    if isinstance(event_type, str) and event_type in _EVENT_TYPES:
        result["type"] = event_type
    for key in ("finish_reason", "stop_reason", "stopReason", "status"):
        value = record.get(key)
        if isinstance(value, str) and value in _FINISH_REASONS:
            result[key] = value
    return result


def _failure_timing(stdout_lines, started_monotonic_ns, completed_monotonic_ns):
    """Bounded local observations, not provider phases or reconnect counts."""
    valid_clock = (type(started_monotonic_ns) is int
                   and type(completed_monotonic_ns) is int
                   and 0 <= started_monotonic_ns <= completed_monotonic_ns)
    result = {
        "scope": "selected_captured_stdout_lines",
        "inspection_limit_bytes": _INSPECT_BYTES,
        "record_limit": _MAX_ATTEMPTS,
        "execution_elapsed_ms": ((completed_monotonic_ns - started_monotonic_ns) / 1_000_000
                                 if valid_clock else None),
        "first_stdout_ms": None,
        "turn_started_to_terminal_ms": None,
        "captured_stdout_lines": len(stdout_lines),
        "inspected_stdout_lines": 0,
        "inspected_stdout_bytes": 0,
        "observed_protocol_counts": {},
        "unrecognized_lines": 0,
        "inspection_truncated": False,
        "timestamps_valid": valid_clock,
    }
    if stdout_lines and valid_clock:
        first = stdout_lines[0][1]
        if type(first) is int and started_monotonic_ns <= first <= completed_monotonic_ns:
            result["first_stdout_ms"] = (first - started_monotonic_ns) / 1_000_000
    # At most32 records and16KiB: keep both ends without scanning an8MiB
    # captured stream. Counts describe selected lines, never hidden traffic.
    half = _MAX_ATTEMPTS // 2
    selected = {}
    for indices in (range(min(half, len(stdout_lines))),
                    range(len(stdout_lines) - 1, max(-1, len(stdout_lines) - half - 1), -1)):
        remaining = _INSPECT_BYTES // 2
        for index in indices:
            if index in selected:
                continue
            raw, stamp = stdout_lines[index]
            if len(raw) > remaining:
                result["inspection_truncated"] = True
                continue
            remaining -= len(raw)
            selected[index] = (raw, stamp)
    result["inspection_truncated"] |= len(selected) != len(stdout_lines)
    starts, terminals = [], []
    previous = started_monotonic_ns
    for index in sorted(selected):
        raw, stamp = selected[index]
        result["inspected_stdout_lines"] += 1
        result["inspected_stdout_bytes"] += len(raw)
        if (not valid_clock or type(stamp) is not int
                or not started_monotonic_ns <= stamp <= completed_monotonic_ns
                or stamp < previous):
            result["timestamps_valid"] = False
        else:
            previous = stamp
        try:
            record = loads_bounded_json(raw, max_bytes=_INSPECT_BYTES)
            _validate_depth(record)
        except (ValueError, UnicodeError, RecursionError):
            result["unrecognized_lines"] += 1
            continue
        label = _protocol_event(record).get("type")
        if label is None:
            result["unrecognized_lines"] += 1
            continue
        counts = result["observed_protocol_counts"]
        counts[label] = counts.get(label, 0) + 1
        if label == "turn.started":
            starts.append(stamp)
        elif label in ("turn.completed", "turn.failed"):
            terminals.append(stamp)
    if (not result["inspection_truncated"] and result["timestamps_valid"]
            and len(starts) == len(terminals) == 1 and terminals[0] >= starts[0]):
        result["turn_started_to_terminal_ms"] = (terminals[0] - starts[0]) / 1_000_000
    return result


def exit_diagnostics(
    stdout: bytes, stderr: bytes, returncode: int, *, stdout_lines=None,
    started_monotonic_ns=None, completed_monotonic_ns=None,
) -> dict:
    """Return captured-byte receipts and allowlisted provider-reported labels.

    Labels are not verified causes or retry advice. Inspection is limited to
    16 KiB per stream (head and tail for long captures) and 32 parse attempts total, split equally when both
    streams have data so noisy output cannot exclude the other stream. No arbitrary
    string, including an error message, is copied into the result.
    Optional timing separately inspects at most32 timestamped stdout lines and
    16KiB; both projections share the final4096-byte diagnostic ceiling.
    """
    selected = stderr or stdout
    details = {
        "returncode": returncode,
        "selected_stream": "stderr" if stderr else "stdout",
        "selected_captured_bytes": len(selected),
        "selected_sha256": hashlib.sha256(selected).hexdigest(),
        "inspection_limit_bytes_per_stream": _INSPECT_BYTES,
        "parse_attempt_limit": _MAX_ATTEMPTS,
        "entry_limit": _MAX_ENTRIES,
        "container_depth_limit": _MAX_CONTAINER_DEPTH,
        "provider_reported_only": True,
        "streams": {},
        "summaries": [],
        "summary_truncated": False,
        "extraction_failed": False,
        "protocol_event_limit": _MAX_PROTOCOL_EVENTS,
        "protocol_events": [],
        "protocol_events_truncated": False,
    }
    # Many CLIs print a plain-text error to stderr rather than a JSON error
    # envelope. Keep only a fixed, advisory category; never retain the text,
    # and never derive retry or authorization decisions from this observation.
    # JSON-like data still goes exclusively through the strict parser below.
    if stderr and not stderr.lstrip().startswith((b'{', b'[')):
        if len(stderr) > _INSPECT_BYTES:
            # The cuts can split a UTF-8 character. Replace invalid bytes so
            # they cannot join unrelated text; inspect the tail first.
            half = _INSPECT_BYTES // 2
            windows = (stderr[-half:].decode('utf-8', errors='replace'),
                       stderr[:half].decode('utf-8', errors='replace'))
        else:
            try:
                windows = (stderr.decode('utf-8', errors='strict'),)
            except UnicodeError:
                windows = ()
        for window in windows:
            for code, pattern in _ERROR_MESSAGE_PATTERNS:
                if re.search(pattern, window.casefold()):
                    details['stderr_text_category'] = code
                    details['stderr_category_scope'] = 'fixed_pattern_not_verified'
                    break
            if 'stderr_text_category' in details:
                break
    attempts = 0
    stream_attempt_limit = _MAX_ATTEMPTS // 2 if stdout and stderr else _MAX_ATTEMPTS

    def inspect(candidate: bytes, stream: str, metadata: dict) -> bool:
        nonlocal attempts
        if attempts >= _MAX_ATTEMPTS or metadata["parse_attempts"] >= stream_attempt_limit:
            metadata["record_limit_reached"] = True
            return False
        attempts += 1
        metadata["parse_attempts"] += 1
        try:
            record = loads_bounded_json(candidate, max_bytes=_INSPECT_BYTES)
            _validate_depth(record)
        except UnicodeError:
            metadata["decode_failures"] += 1
            metadata["unrecognized"] = True
            return False
        except (ValueError, RecursionError):
            metadata["parse_failures"] += 1
            metadata["unrecognized"] = True
            return False
        event = _protocol_event(record)
        if event:
            if len(details["protocol_events"]) < _MAX_PROTOCOL_EVENTS:
                details["protocol_events"].append({"stream": stream, **event})
            else:
                # Preserve initial protocol context and the latest terminal labels.
                details["protocol_events"].pop(_MAX_PROTOCOL_EVENTS // 3)
                details["protocol_events"].append({"stream": stream, **event})
                details["protocol_events_truncated"] = True
        summary = _summary(record)
        if "unclassified_error_shape" in summary:
            metadata["unrecognized"] = True
        if not summary:
            metadata["unrecognized"] = True
        elif len(details["summaries"]) < _MAX_ENTRIES:
            details["summaries"].append({"stream": stream, **summary})
        else:
            details["summaries"].pop(_MAX_ENTRIES // 2)
            details["summaries"].append({"stream": stream, **summary})
            details["summary_truncated"] = True
        return True

    for stream, raw in (("stderr", stderr), ("stdout", stdout)):
        metadata = {
            "captured_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "inspection_window_bytes": min(len(raw), _INSPECT_BYTES),
            "inspection_truncated": len(raw) > _INSPECT_BYTES,
            "incomplete_tail_omitted": False,
            "record_limit_reached": False,
            "parse_attempts": 0,
            "parse_attempt_limit": stream_attempt_limit,
            "parse_failures": 0,
            "decode_failures": 0,
            "unrecognized": False,
        }
        details["streams"][stream] = metadata
        if not raw:
            continue
        try:
            # Preserve both start and end within the existing byte budget. CLI
            # failures often follow a long sequence of ordinary progress records.
            if len(raw) <= _INSPECT_BYTES:
                if inspect(raw, stream, metadata):
                    continue
                if b"\n" not in raw:
                    continue
                lines = raw.split(b"\n")
            else:
                half = _INSPECT_BYTES // 2
                head, tail = raw[:half], raw[-half:]
                head_lines, tail_lines = head.split(b"\n"), tail.split(b"\n")
                metadata["incomplete_tail_omitted"] = bool(head_lines.pop())
                if raw[-half - 1 : -half] != b"\n":
                    # The tail starts mid-record; never parse that fragment.
                    tail_lines.pop(0)
                lines = head_lines + tail_lines
                metadata["unrecognized"] = True
            lines = [line for line in lines if line.strip()]
            remaining = min(_MAX_ATTEMPTS - attempts,
                            stream_attempt_limit - metadata["parse_attempts"])
            if len(lines) > remaining:
                metadata["record_limit_reached"] = True
                metadata["unrecognized"] = True
                head_count = (remaining + 1) // 2
                tail_count = remaining // 2
                lines = lines[:head_count] + (lines[-tail_count:] if tail_count else [])
            for line in lines:
                inspect(line, stream, metadata)
        except Exception:
            # Hash/count evidence remains useful if optional extraction fails.
            details["extraction_failed"] = True
            metadata["unrecognized"] = True
    if stdout_lines is not None:
        details["timing"] = _failure_timing(stdout_lines, started_monotonic_ns, completed_monotonic_ns)
    if len(json.dumps(details, ensure_ascii=True, separators=(",", ":")).encode("utf-8")) > _MAX_DETAILS_BYTES:
        details["protocol_events"] = []
        details["protocol_events_truncated"] = True
    if len(json.dumps(details, ensure_ascii=True, separators=(",", ":")).encode("utf-8")) > _MAX_DETAILS_BYTES:
        details["summaries"] = []
        details["summary_truncated"] = True
    return details
