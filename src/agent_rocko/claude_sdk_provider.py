"""Optional Claude Agent SDK route, under AR's existing native process owner."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

from .bounded_json import loads_bounded_json
from .log_failure_note import note_failure
from .model_provider import ModelProviderError, ModelRoute, ModelUsage
from .native_cli_diagnostics import claude_failure_diagnostics
from .native_cli_provider import (
    CLI_CACHE_SESSIONS_ENV, DEFAULT_CLI_REASONING, MAX_NATIVE_CLI_STDOUT_BYTES, NativeCliModelAdapter, _ParsedCliResult,
    _grok_tool_response_schema,
)


# Source234: the bundled CLI's terminal reasons for a prompt longer than the model's window (its own check and the API's).
_PROMPT_TOO_LONG = frozenset({"prompt_too_long", "blocking_limit"})
# The worker's only lines before its result (`claude_sdk_worker.progress`, Source131).
_PROGRESS_LINES = frozenset({b'{"type":"progress","stage":"thinking"}', b'{"type":"progress","stage":"writing"}'})


def _result_line(stdout):
    """The worker's last line is its result. Each earlier line must be one of its exact progress lines."""
    *earlier, last = stdout.rstrip(b"\n").split(b"\n")
    if any(line not in _PROGRESS_LINES for line in earlier):
        raise ValueError("invalid SDK progress line")
    return last


def _names(items, limit, size):
    return (isinstance(items, list) and len(items) <= limit
            and all(isinstance(item, str) and len(item) <= size for item in items))


def _result_shape(value):
    """Source269: the worker's bounded description of the SDK result, re-checked; "invalid" when it isn't one."""
    if not isinstance(value, dict) or set(value) != {"fields", "model_usage"} or not _names(value["fields"], 48, 64):
        return "invalid"
    rows = value["model_usage"]
    if not isinstance(rows, list) or len(rows) > 4:
        return "invalid"
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"model", "keys", "numbers"}
                or not isinstance(row["model"], str) or len(row["model"]) > 80 or not _names(row["keys"], 32, 64)
                or not isinstance(row["numbers"], dict) or len(row["numbers"]) > 32
                or any(not isinstance(key, str) or len(key) > 64 or type(number) is not int
                       or not 0 <= number <= 2 ** 53 for key, number in row["numbers"].items())):
            return "invalid"
    return value


class ClaudeSdkModelAdapter(NativeCliModelAdapter):

    """One bounded SDK exchange; application tools are executed and receipted by AR.

    The SDK and its bundled Linux CLI live in an explicitly selected Python
    environment. No ambient CLI, MCP server, skill, session or API key is adopted.
    """

    host_only_exchange = True

    provider_name = "claude-sdk"
    login_environment_name = "CLAUDE_CONFIG_DIR"  # Source273

    def __init__(self, *, model="sonnet", reasoning_effort=DEFAULT_CLI_REASONING, executable=sys.executable,
                 workspace_root, scratch_root, timeout_seconds=180, environment=None,
                 operation_log=None, managed_sdk_state_root=None, claude_config_dir=None):
        if reasoning_effort not in {"default", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("Invalid Claude SDK reasoning_effort")
        self.reasoning_effort = None if reasoning_effort == "default" else reasoning_effort
        self.effort_sent = self.reasoning_effort or "cli-default"
        self.managed_sdk_state_root = managed_sdk_state_root
        self.sdk_cli_path = None
        super().__init__(
            ModelRoute("anthropic.claude-sdk", "https://claude.ai/agent-sdk", model,
                       "remote_allowed"), executable=executable,
            workspace_root=workspace_root, scratch_root=scratch_root,
            timeout_seconds=timeout_seconds, environment=environment, operation_log=operation_log,
        )
        # This integration is subscription-only. Environment/config changes must
        # not silently switch a user's account to separately billed API access.
        for name in tuple(self.environment):
            if name.startswith(("ANTHROPIC_", "CLAUDE_", "AWS_", "GOOGLE_")):
                self.environment.pop(name)
        home = Path((environment or {}).get("HOME", self.scratch_root / "claude-home")).resolve()
        if managed_sdk_state_root is None or not environment or "HOME" not in environment:
            home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.environment["HOME"] = str(home)
        # An explicit account location shares official CLI authentication only;
        # workspaces, scratch directories and AR conversation state stay separate.
        config = home / ".claude" if claude_config_dir is None else Path(claude_config_dir).expanduser().resolve()
        self.environment["CLAUDE_CONFIG_DIR"] = str(config)

    _prompt_blocks = None  # A value set on this adapter (or on one call's copy); None: the saved setting now.

    @property
    def prompt_blocks(self):
        """Source239: one block per message, so the provider's cache can match the earlier blocks of a longer later
        prompt. Part of "Reuse a CLI's cache between calls" (on by default), read from the saved setting
        (harness_settings_live); off sends the single block as before."""
        if self._prompt_blocks is not None:
            return self._prompt_blocks
        from .harness_settings_live import live_env
        return live_env(CLI_CACHE_SESSIONS_ENV, "cli_cache_sessions") != "0"

    @prompt_blocks.setter
    def prompt_blocks(self, value):
        self._prompt_blocks = value

    def _execute(self, request, *, cancellation, on_stream_event, process_observer,
                 cpu_millicores=None, operation_id=None):
        bound = copy.copy(self)
        bound.prompt_blocks = self.prompt_blocks  # One prompt shape for the whole call, as its command says.
        if getattr(request, "internal_effort", None) == "low":
            # An internal structured call (the conversation-quote memory) thinks briefly: its answer is a small bounded
            # JSON object, and the CLI's output cap counts thinking too. Only this call's copy changes; the call
            # record names the effort really sent.
            bound.reasoning_effort = bound.effort_sent = "low"
        if self.managed_sdk_state_root is None:
            return super(ClaudeSdkModelAdapter, bound)._execute(request, cancellation=cancellation,
                on_stream_event=on_stream_event, process_observer=process_observer,
                cpu_millicores=cpu_millicores, operation_id=operation_id)
        from contextlib import ExitStack
        from .claude_sdk_runtime import ClaudeSdkRuntimeStore
        with ExitStack() as stack:
            try:
                python, cli = stack.enter_context(ClaudeSdkRuntimeStore(self.managed_sdk_state_root).execution())
            except (OSError, ValueError) as error:
                raise ModelProviderError("provider_unavailable",
                    "Claude runtime is unavailable or updating; check Runtime updates.") from error
            bound.executable = str(python)
            bound.sdk_cli_path = str(cli)
            if prepare := getattr(self, "prepare_profile", None):
                prepare()
            return bound._execute_pinned(request, cancellation=cancellation,
                on_stream_event=on_stream_event, process_observer=process_observer,
                cpu_millicores=cpu_millicores, operation_id=operation_id)

    def _command(self, request, prompt_path):
        command = [self.executable, "-I", str(Path(__file__).with_name("claude_sdk_worker.py")),
                "--model", self.route.model,
                *(["--effort", self.reasoning_effort] if self.reasoning_effort else []),
                "--max-output-tokens", str(request.max_output_tokens),
                "--timeout-seconds", str(self.timeout_seconds)]
        if self.sdk_cli_path is not None:
            command.extend(["--cli-path", self.sdk_cli_path])
        if self.prompt_blocks:
            command.append("--prompt-blocks")
        schema = _grok_tool_response_schema(request)
        if schema is not None:
            # The SDK formatter must match the host's discriminated protocol,
            # not emit both branches (for example an answer with calls=[]).
            properties = json.loads(schema)["properties"]
            calls = {**properties["calls"], "minItems": 1}
            schema = json.dumps({"type": "object", "anyOf": [
                {"type": "object", "additionalProperties": False,
                 "properties": {"type": {"const": "assistant"}, "content": properties["content"]},
                 "required": ["type", "content"]},
                {"type": "object", "additionalProperties": False,
                 "properties": {"type": {"const": "tool_calls"}, "calls": calls},
                 "required": ["type", "calls"]},
            ]}, separators=(",", ":"))
        if schema is None and request.require_json_object:
            schema = '{"type":"object"}'
        if schema is not None:
            command.extend(["--response-schema", schema])
        return command

    def _reported_entry(self):
        if self.managed_sdk_state_root is None:
            return None
        from .route_limits import limits_key, reported_limits
        try:
            return reported_limits(self.managed_sdk_state_root, limits_key(
                "claude_agent_sdk", self.environment["CLAUDE_CONFIG_DIR"], self.route.model))
        except (OSError, KeyError, ValueError) as noted:
            note_failure("claude_sdk.reported_limits_read_failed",
                         "The window Claude reported for this model could not be read; no report was used.",
                         component="claude_sdk_provider", error=noted, code="reported_limits_unreadable")
            return None

    @property
    def model_context_tokens(self):
        """Source273: the window this login's Claude reported for the model AR sends: a ceiling, never a budget.
        None before its first report, or without a managed state root."""
        entry = self._reported_entry()
        return None if entry is None else entry["context_window"]

    @property
    def model_output_tokens(self):
        """Source276: the output limit reported with that window, or None (reply sizing)."""
        entry = self._reported_entry()
        return None if entry is None else entry["max_output_tokens"]

    def _record_reported_limits(self, shape, observed_model):
        """Source273: keep the window and output ceiling the SDK reported for the model that answered, for this login
        and the model id AR sent. Only the usage row naming the answering model counts; otherwise nothing is written.
        Optional: it never fails the call.

        Only a changed report replaces this login's refusal-learned window. A success after a refusal used a smaller
        prompt, so clearing the refusal on every unchanged report would oscillate: fail, shrink, succeed, clear, grow,
        fail. A changed report is new information; the same report again is not (auditor 183145)."""
        try:
            if self.managed_sdk_state_root is None or not isinstance(shape, dict):
                return
            row = next((item for item in shape["model_usage"] if item["model"] == observed_model), None)
            if row is None:
                return
            from .route_limits import limits_key, record_report
            if record_report(self.managed_sdk_state_root,
                             limits_key("claude_agent_sdk", self.environment["CLAUDE_CONFIG_DIR"], self.route.model),
                             observed_model=observed_model, context_window=row["numbers"].get("contextWindow"),
                             max_output_tokens=row["numbers"].get("maxOutputTokens")):
                from .model_request_context import forget_learned_window
                forget_learned_window(self.route, self.limits_scope)
        except Exception as noted:  # noqa: BLE001 - evidence only; the answer already succeeded.
            note_failure("claude_sdk.reported_limits_save_failed",
                         "The window Claude reported could not be fully recorded; the windows known before stay in use.",
                         component="claude_sdk_provider", error=noted, code="reported_limits_not_recorded")

    def _record_cache_use(self, cached, written, dropped):
        """Source242: cache reads and writes for one call, so proof notes show the net saving, and any call that had to
        drop AR's cache marks (WARNING). Counts only; an optional record never fails the call."""
        try:
            if self.operation_log is None:
                return
            self.operation_log.emit(
                level="WARNING" if dropped else "INFO", event_type="claude_sdk.cache_use",
                component="harness.native-cli", message="Claude cache reads and writes for one call",
                correlation={"provider_id": self.route.provider_id},
                details={"cached_prompt_tokens": cached if type(cached) is int else None,
                         "cache_written_prompt_tokens": written if type(written) is int else None,
                         "cache_marks_dropped": dropped})
        except Exception:
            pass

    def _parse(self, process):
        try:
            value = loads_bounded_json(_result_line(process.stdout), max_bytes=MAX_NATIVE_CLI_STDOUT_BYTES)
            if not isinstance(value, dict) or value.get("schema_version") != 1:
                raise ValueError("invalid SDK result envelope")
            from .account_facts import clean_limit, note_limit, refusing
            route = getattr(self, "route", None)  # The facts can't fail the parse of a bare adapter.
            # Source332a (item 5): Claude's limit facts, kept and shown: each limit kind's last facts (review F1).
            seen = value.get("rate_limits") if isinstance(value.get("rate_limits"), list) else [value.get("rate_limit")]
            for facts in seen[:8]:
                facts = clean_limit(facts)
                if facts is not None:
                    note_limit(getattr(route, "provider_id", "anthropic.claude-sdk"), facts)
            refused = clean_limit(value.get("rate_limit_refused"))  # Review F1: the rejected event's own facts.
            refused = refused if refusing(refused) else None
            if value.get("error") is not None:
                safe = claude_failure_diagnostics(value)
                detail = safe.get("reason", "Claude SDK reported a failed turn")
                if safe.get("state"):
                    detail += "; " + json.dumps(safe["state"], sort_keys=True)
                exhausted = (value.get("error") == "SdkOutputBudgetExhausted"
                             and safe.get("reason") == "SDK exhausted the output token budget"
                             and safe.get("state", {}).get("stop_reason") == "max_tokens")
                state = safe.get("state", {})
                code, status = "provider_failed", None
                if exhausted:
                    code = "output_budget_exhausted"
                elif state.get("nested_agent") is True or safe.get("reason") in {
                    "SDK attempted a native tool outside AR", "SDK disclosed native tools outside AR",
                    "SDK returned an ambiguous host tool proposal", "SDK returned an invalid host tool proposal",
                    "SDK continued before its host proposal completed",
                }:
                    code = "invalid_tool_protocol"
                elif state.get("terminal_reason") in _PROMPT_TOO_LONG:
                    code = "context_budget_exhausted"  # Source234: the route learns a smaller window from it.
                elif state.get("api_error_status") is not None:
                    code, status = "upstream_status", state["api_error_status"]
                else:
                    code = {
                        "server_error": "provider_server_error",
                        "rate_limit": "provider_rate_limited",
                        "authentication_failed": "provider_account_unavailable",
                        "billing_error": "provider_account_unavailable",
                        "invalid_request": "invalid_request",
                    }.get(state.get("assistant_error"), "provider_failed")
                error = ModelProviderError(code, detail, status_code=status)
                if state.get("assistant_error") in {"model_access_denied", "model_permission_denied"}:
                    error.model_access_refused = True
                if state.get("assistant_error") == "authentication_failed":
                    error.signed_out = True
                if code == "provider_rate_limited" or status == 429:
                    # Source332a (item 4): out until the reset the REJECTED event named (review F1), never a later
                    # allowed event's; else a rate limit's growing wait. A one-model limit holds this model (F2).
                    from .model_route_cooling import note_limit_refusal
                    note_limit_refusal("anthropic.claude-sdk", refused, model=getattr(route, "model", None))
                    error.limit_noted = True  # Second review S3: marked here once; the call's end leaves it.
                    error.refused_limit = refused  # cap1: the refused limit's facts (its kind tells a time quota).
                raise error
            content, model, finish = value["content"], value["model"], value["finish_reason"]
            if (not isinstance(content, str) or not content or not isinstance(model, str)
                    or not model or len(model) > 256 or finish not in {"stop", "length"}):
                raise ValueError("missing complete SDK result")
            self.note_answering_model(model)  # Source315a
            usage = value["usage"]
            usage = None if usage is None else ModelUsage(**usage)
            cached = value.get("cached_prompt_tokens")  # Source230: kept only when it fits the reported prompt.
            cache_usage = ({"input_tokens": usage.prompt_tokens, "cached_input_tokens": cached}
                           if usage is not None and type(cached) is int and 0 <= cached <= usage.prompt_tokens else None)
            self._record_cache_use(cached, value.get("cache_written_prompt_tokens"),
                                   value.get("cache_marks_dropped") is True)
            observation = None
            if "sdk_terminal_received" in value:
                terminal = value["sdk_terminal_received"]
                reason = value.get("sdk_stop_reason")
                discarded = value.get("discarded_text_bytes", 0)
                basis = value.get("usage_basis")  # Source252: a proposal's usage comes from its own stream.
                if (type(terminal) is not bool or reason not in {"tool_use", "end_turn", "stop_sequence"}
                        or type(discarded) is not int or not 0 <= discarded <= MAX_NATIVE_CLI_STDOUT_BYTES
                        or basis not in (None, "stream_message") or (basis is not None and terminal)
                        or (not terminal and (reason != "tool_use"
                                              or (usage is not None and basis != "stream_message")))):
                    raise ValueError("invalid SDK observation")
                observation = {"sdk_terminal_received": terminal, "sdk_stop_reason": reason,
                               "discarded_text_bytes": discarded}
                if basis is not None:
                    observation["usage_basis"] = basis
                if "result_shape" in value:  # Source269 (step 0): a diagnostic; a malformed one never fails the call.
                    observation["result_shape"] = _result_shape(value["result_shape"])
                    self._record_reported_limits(observation["result_shape"], model)  # Source273
        except ModelProviderError:
            raise
        except (KeyError, TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
            raise ModelProviderError("invalid_response", "Claude SDK result is invalid") from exc
        return _ParsedCliResult(content, model, finish, usage, process.completed_monotonic_ns,
                                cache_usage=cache_usage, provider_observation=observation)
