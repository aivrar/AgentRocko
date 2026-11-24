"""Layer 1: Tool Registry — decorator-based tool registration, schema generation, dispatch.
Tools register via @register_tool decorator. The singleton registry generates JSON schemas
for LLM consumption and dispatches tool calls to handlers."""
import inspect
import json
import logging
import os
import re
import threading
import time as _time
import traceback

from agent.agent_errors import (
    CODE_HANDLER,
    CODE_MISSING_ARG,
    CODE_UNKNOWN_TOOL,
    CODE_VALIDATION,
    ToolError,
)

# Wave 11.H18 — dynamic few-shot per tool description. Lazy import inside
# the schema getters to avoid a hard dep at module-load time; the harness
# must keep working if this module is missing or `TQ_H18_ENABLED=0`.
try:
    from agent.agent_dynamic_few_shot import annotate_description as _h18_annotate
except Exception:  # pragma: no cover — defensive on missing dep
    def _h18_annotate(name: str, base_description: str) -> str:
        return base_description

log = logging.getLogger("bridge.agent_tools")

# Phase 8.1: default max characters in a tool result before truncation.
# Callers can override via dispatch(max_result_chars=...). Env:
# TQ_TOOL_MAX_RESULT_CHARS.
MAX_RESULT_CHARS = int(os.environ.get("TQ_TOOL_MAX_RESULT_CHARS", "50000"))

# Any value matching this pattern is a base64-encoded data URL. When a tool
# result contains one of these (e.g. a screenshot as a 500-800 KB data URL),
# the raw base64 text bloats the agent's ctx on the next model call and can
# push it past n_ctx, producing HTTP 400 from llama-server. Scrub them
# before the preview/truncation logic runs so the model sees a placeholder
# instead of thousands of tokens of opaque binary.
_DATA_URL_RE = re.compile(
    r"data:[a-zA-Z0-9.+/-]+;base64,[A-Za-z0-9+/=\r\n]{200,}",
    re.DOTALL,
)


def _query_text(query):
    """Return text from plain or OpenAI-style multimodal message content."""
    if query is None:
        return ""
    if isinstance(query, str):
        return query
    if isinstance(query, list):
        chunks = []
        for part in query:
            if isinstance(part, str):
                chunks.append(part)
                continue
            if not isinstance(part, dict):
                text = str(part).strip()
                if text:
                    chunks.append(text)
                continue
            part_type = str(part.get("type") or "").lower()
            if part_type in ("image_url", "input_image"):
                continue
            value = part.get("text") if "text" in part else part.get("content")
            text = _query_text(value).strip()
            if text:
                chunks.append(text)
        return "\n".join(chunks)
    return str(query)


def _scrub_data_urls(text: str) -> tuple[str, int]:
    """Replace any data:*;base64,<blob> runs with a short placeholder.
    Returns (scrubbed_text, bytes_removed). Safe to call on any string —
    no-op when no data URL is present.

    NOTE: scrubbing is asymmetric — it runs on tool results (outbound to
    model) but NOT on tool arguments (inbound from model). This is
    deliberate: tool args containing data URLs are typically image
    inputs that the tool needs intact, while tool results containing them
    are typically screenshots that would waste context tokens."""
    if "data:" not in text or ";base64," not in text:
        return text, 0
    saved = 0

    def _sub(m: re.Match) -> str:
        nonlocal saved
        saved += len(m.group(0))
        return "<base64 blob scrubbed: {} chars>".format(len(m.group(0)))

    scrubbed = _DATA_URL_RE.sub(_sub, text)
    return scrubbed, saved


def structured_result_preview(
    content: str,
    limit: int,
    *,
    saved_path: str = "",
) -> str | None:
    """Return a bounded, valid-JSON envelope for a large JSON result.

    Appending a plain-text truncation marker to JSON makes the observation
    impossible for strict/smaller models to parse.  Preserve the structured
    contract while still bounding context.  Non-JSON callers receive ``None``
    and retain the legacy text preview behavior.
    """
    try:
        parsed = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, (dict, list)):
        return None
    target = max(512, int(limit))
    preview_size = max(96, min(4000, target // 3))
    tail_size = max(48, min(1000, target // 8))
    while True:
        envelope = {
            "schema": "tq.tool-result-preview/1",
            "ok": bool(parsed.get("ok", True)) if isinstance(parsed, dict) else True,
            "truncated": True,
            "total_chars": len(content),
            "saved_path": str(saved_path or ""),
            "preview": content[:preview_size],
            "tail": content[-tail_size:] if len(content) > preview_size else "",
            "instruction": (
                f'Read the full result with read_file(path="{saved_path}").'
                if saved_path else "Repeat with a narrower query or smaller limit."
            ),
        }
        encoded = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
        if len(encoded) <= target + 256 or (preview_size <= 96 and tail_size <= 48):
            return encoded
        preview_size = max(96, preview_size // 2)
        tail_size = max(48, tail_size // 2)

# ── Retry defaults (Phase 8.1 env-backed) ───────────────────
# TQ_TOOL_MAX_RETRIES       — 0 = disabled, up to N retries after first failure (default 2).
# TQ_TOOL_RETRY_BACKOFF     — seconds, doubles each retry (default 1.0).
# TQ_TOOL_RETRY_BACKOFF_MAX — retry backoff ceiling (default 8.0).
MAX_RETRIES = int(os.environ.get("TQ_TOOL_MAX_RETRIES", "2"))
RETRY_BACKOFF_BASE = float(os.environ.get("TQ_TOOL_RETRY_BACKOFF", "1.0"))
RETRY_BACKOFF_MAX = float(os.environ.get("TQ_TOOL_RETRY_BACKOFF_MAX", "8.0"))

# Phase 2: retryability is an explicit field on ToolError, set at the raise
# site (see tools/web.py HTTP 5xx, tools/model_query.py connection failures).
# Bare Exceptions from plugin proxies wrap to ToolError(retryable=False) —
# plugin authors opt into retry by raising ToolError(retryable=True) themselves.


class ToolEntry:
    """A registered tool with its metadata and handler."""
    __slots__ = ("name", "description", "handler", "parameters", "category",
                 "parallel_safe", "retryable", "_validators")

    def __init__(self, name, description, handler, parameters, category="general",
                 parallel_safe=True, retryable=True):
        self.name = name
        self.description = description
        self.handler = handler
        self.parameters = parameters  # JSON Schema dict for parameters
        self.category = category
        self.parallel_safe = parallel_safe
        self.retryable = retryable  # whether transient failures trigger auto-retry
        # Phase 5.3: Pydantic TypeAdapter per annotated parameter, built once
        # at registration. None means "no type hint on this param — skip
        # validation". Absence of pydantic at import time also leaves this
        # empty and the dispatcher falls back to the pre-Phase-5 coercion-only
        # path.
        self._validators = _build_param_validators(handler)

    def to_openai_schema(self):
        """Generate OpenAI-compatible tool schema for LLM consumption.

        Wave 11.H18 wiring: ``self.description`` is passed through
        ``annotate_description`` so recent successful (args → result)
        examples land in the schema the model actually sees. Idempotent
        (the annotator skips re-annotation via a marker check) and a
        soft no-op when ``TQ_H18_ENABLED=0`` or the trajectory log is
        empty. Filtering paths (``_keyword_score`` /
        ``_semantic_rescore``) deliberately keep using ``self.description``
        directly so tools with many recent examples don't crowd out
        tools with none.
        """
        try:
            description = _h18_annotate(self.name, self.description)
        except Exception:
            description = self.description
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": description,
                "parameters": self.parameters,
            },
        }

    def to_xml_schema(self):
        """Generate a text description for XML-based tool calling.

        Wave 11.H18 wiring: same annotation path as ``to_openai_schema``
        so XML-tool-format profiles (Hermes-2-Pro, smaller llama.cpp models)
        also get few-shot-annotated descriptions. Soft no-op when
        ``TQ_H18_ENABLED=0`` or no examples are available.
        """
        try:
            description = _h18_annotate(self.name, self.description)
        except Exception:
            description = self.description
        params_desc = []
        props = self.parameters.get("properties", {})
        required = set(self.parameters.get("required", []))
        for pname, pinfo in props.items():
            req = " (required)" if pname in required else " (optional)"
            params_desc.append(f"  <{pname}>{pinfo.get('description', pinfo.get('type', 'string'))}</{pname}>{req}")
        params_block = "\n".join(params_desc) if params_desc else "  (no parameters)"
        return f"Tool: {self.name}\nDescription: {description}\nParameters:\n{params_block}"


class ToolRegistry:
    """Singleton registry for all available tools."""

    def __init__(self, max_retries=MAX_RETRIES):
        self._tools = {}  # name -> ToolEntry
        self._lock = threading.Lock()
        self._max_retries = max_retries  # global default, overridable per-dispatch
        self._embedding_cache = {}  # cache tool description embeddings
        # codex_tools_audit (2026-04-29) Medium — registry mutation
        # counter so callers (esp. agent_loop's static system prompt
        # path used by XML/grammar/code formats) can detect that a
        # tool was added/removed mid-run and refresh their tool view
        # instead of operating against a stale snapshot.
        # Bumped on every successful register / deregister /
        # apply_overrides. Read with ``revision()``.
        self._revision = 0

    def revision(self):
        """Monotonic counter that increments on every registry mutation
        (register, deregister, apply_overrides). Used by agent_loop to
        detect mid-run create_tool / delete_tool and rebuild the
        tool-aware system prompt for non-OpenAI tool formats."""
        with self._lock:
            return self._revision

    def register(self, name, description, handler, parameters=None, category="general",
                 parallel_safe=True, retryable=True):
        """Register a tool. Parameters auto-generated from type hints if not provided."""
        if parameters is None:
            parameters = _schema_from_hints(handler)
        entry = ToolEntry(name, description, handler, parameters, category,
                          parallel_safe, retryable)
        with self._lock:
            if name in self._tools:
                log.debug("Re-registering tool: %s", name)
            self._tools[name] = entry
            self._revision += 1
        log.info("Tool registered: %s (category=%s, parallel_safe=%s, retryable=%s)",
                 name, category, parallel_safe, retryable)

    def set_max_retries(self, n):
        """Update the global retry budget (0 = disabled)."""
        with self._lock:
            self._max_retries = max(0, int(n))
        log.info("Tool retry budget set to %d", self._max_retries)

    def deregister(self, name):
        """Remove a tool (for hot-reload)."""
        with self._lock:
            if name in self._tools:
                del self._tools[name]
                self._revision += 1
                log.info("Tool deregistered: %s", name)
                return True
        return False

    def apply_overrides(self, overrides):
        """Wave 9.H17 — patch ToolEntry.description in place for each
        ``(name, text)`` pair in ``overrides`` (a dict). Tools whose
        names are not in the registry are silently skipped. Returns
        the count of tools actually patched. Thread-safe via
        ``self._lock``.

        Used by the bridge startup hook to apply optimized variants
        from the ``prompt_variants`` table, and by the optimizer
        module to temporarily swap a candidate description while
        scoring."""
        if not isinstance(overrides, dict) or not overrides:
            return 0
        n = 0
        with self._lock:
            for name, text in overrides.items():
                entry = self._tools.get(name)
                if entry is None:
                    continue
                if not isinstance(text, str):
                    continue
                entry.description = text
                n += 1
            if n:
                self._revision += 1
        if n:
            log.info("Tool descriptions patched: %d (H17 apply_overrides)", n)
        return n

    def snapshot_descriptions(self, names=None):
        """Wave 9.H17 — return a dict of ``{name: description}`` for the
        named tools (or all tools if ``names`` is None). Useful for
        the optimizer module to capture the registry's current state
        before patching candidate descriptions, so it can always
        restore via ``apply_overrides`` even if a benchmark crashes."""
        with self._lock:
            if names is None:
                return {n: e.description for n, e in self._tools.items()}
            out = {}
            for n in names:
                e = self._tools.get(n)
                if e is not None:
                    out[n] = e.description
            return out

    def get(self, name):
        """Get a tool entry by name."""
        with self._lock:
            return self._tools.get(name)

    def list_tools(self, categories=None):
        """List all tools, optionally filtered by category."""
        with self._lock:
            tools = list(self._tools.values())
        if categories is not None:
            cats = set(categories) if isinstance(categories, (list, tuple)) else {categories}
            tools = [t for t in tools if t.category in cats]
        return [{"name": t.name, "description": t.description, "category": t.category}
                for t in tools]

    def list_names(self, categories=None):
        """Return just the canonical tool names. Used by the parser's fuzzy
        name resolver in agent_model.ModelClient._resolve_tool_name to map
        model-emitted names like 'Browser_Browse' or 'browse' back to the
        canonical 'browser_browse'."""
        with self._lock:
            tools = list(self._tools.values())
        if categories is not None:
            cats = set(categories) if isinstance(categories, (list, tuple)) else {categories}
            tools = [t for t in tools if t.category in cats]
        return [t.name for t in tools]

    def get_schemas(self, categories=None, format="openai"):
        """Generate tool schemas for LLM consumption.
        format: 'openai' for JSON tool schemas, 'xml' for text descriptions."""
        with self._lock:
            tools = list(self._tools.values())
            # Filter inside lock to prevent registry mutations between snapshot and filter
            if categories is not None:
                cats = set(categories) if isinstance(categories, (list, tuple)) else {categories}
                tools = [t for t in tools if t.category in cats]
        if format == "openai":
            return [t.to_openai_schema() for t in tools]
        elif format == "xml":
            return "\n\n".join(t.to_xml_schema() for t in tools)
        return []

    def dispatch(self, name, args, max_retries=None, max_result_chars=None):
        """Execute a tool by name with given arguments. Returns result string.

        Phase 2 legacy wrapper: internal failures raise ``ToolError``; this
        entry point catches and converts to the pre-refactor JSON string
        shape. In-process callers (workflow engine, agent_loop)
        still rely on the string shape; the HTTP boundary uses
        ``dispatch_raising`` directly so it can emit structured envelopes.

        Retries transient failures with exponential backoff when the tool
        is marked retryable and max_retries > 0.
        """
        try:
            return self.dispatch_raising(name, args, max_retries, max_result_chars)
        except ToolError as te:
            return _legacy_error_string(te)

    def dispatch_raising(self, name, args, max_retries=None, max_result_chars=None):
        """Execute a tool by name. Raises ToolError on any failure; returns
        the successful result string on success. Callers that want the
        structured error contract use this entry point directly."""
        # Phase 3.5: snapshot the ToolEntry under the registry lock, then
        # drop the lock before calling the handler. This is intentional —
        # a concurrent register(name, ...) that replaces self._tools[name]
        # only affects *subsequent* dispatches; this in-flight call keeps
        # running with the entry it looked up. That matches the caller's
        # expectation (arguments validated against the entry it looked up)
        # and avoids holding the registry lock across user-handler I/O.
        with self._lock:
            entry = self._tools.get(name)
        if not entry:
            log.error("Tool not found: %s (available: %s)", name, list(self._tools.keys()))
            raise ToolError(CODE_UNKNOWN_TOOL, f"Unknown tool: {name}")

        # Resolve retry budget
        if max_retries is None:
            max_retries = self._max_retries
        if not entry.retryable:
            max_retries = 0

        # Prepare validated args once (reused across retries)
        #
        # VAR_KEYWORD handling: a handler declared as `def f(**kwargs)` (no
        # named params) historically tripped the "Missing required argument:
        # kwargs" branch because inspect.Parameter.empty is the default for
        # VAR_KEYWORD. That's wrong — `**kwargs` means "accept anything",
        # not "require a parameter literally named kwargs". The plugin
        # system (agent_plugins._proxy_handler) declares its proxies as
        # `def _proxy_handler(**kwargs)` so the caller can pass arbitrary
        # plugin-specific args; the dispatcher needs to recognize this
        # shape and forward the full args dict through.
        sig = inspect.signature(entry.handler)
        valid_args = {}
        has_var_keyword = any(
            p.kind == inspect.Parameter.VAR_KEYWORD
            for p in sig.parameters.values()
        )
        for pname, param in sig.parameters.items():
            if param.kind == inspect.Parameter.VAR_KEYWORD:
                continue  # handled below via has_var_keyword pass-through
            if param.kind == inspect.Parameter.VAR_POSITIONAL:
                continue  # *args is exotic for tools, skip
            if pname in args:
                valid_args[pname] = _coerce_arg(args[pname], param)
            elif param.default is inspect.Parameter.empty:
                raise ToolError(
                    CODE_MISSING_ARG,
                    f"Missing required argument: {pname}",
                    details={"param": pname, "tool": name},
                )
        if has_var_keyword:
            for k, v in args.items():
                if k not in valid_args:
                    valid_args[k] = v

        # Phase 5.3: Pydantic arg validation layered on top of _coerce_arg.
        # The adapters are built once at register() time. Pass-through args
        # routed through **kwargs have no adapter and are left alone — that
        # matches the plugin system contract where kwargs shape is handler-
        # internal.
        validators = entry._validators
        if validators:
            for pname, adapter in validators.items():
                if pname not in valid_args:
                    continue  # optional param omitted; default applies
                try:
                    valid_args[pname] = adapter.validate_python(valid_args[pname])
                except _PydanticValidationError as ve:
                    # Hosted and smaller models sometimes JSON-encode a
                    # nested array/object argument even though the outer tool
                    # call is already valid JSON.  Preserve ordinary strings,
                    # but after normal validation fails, allow one safe JSON
                    # decode for values that visibly begin with a container.
                    # TypeAdapter still enforces the declared nested shape, so
                    # an array cannot silently satisfy a dict parameter (or
                    # vice versa).
                    raw_value = valid_args[pname]
                    stripped = raw_value.lstrip() if isinstance(
                        raw_value, str
                    ) else ""
                    if stripped.startswith(("[", "{")):
                        try:
                            valid_args[pname] = adapter.validate_json(raw_value)
                            continue
                        except (ValueError, TypeError, _PydanticValidationError):
                            pass
                    log.info("Tool %s arg validation failed: param=%s value=%r error=%s",
                             name, pname, valid_args[pname], ve)
                    raise _validation_tool_error(name, pname, ve)

        t0_total = _time.perf_counter()

        for attempt in range(1 + max_retries):
            t0 = _time.perf_counter()
            try:
                result = entry.handler(**valid_args)
                elapsed = (_time.perf_counter() - t0) * 1000

                # Ensure string result
                if not isinstance(result, str):
                    result = json.dumps(result, default=str)

                # Scrub any base64 data URLs BEFORE the large-result check.
                # A 1080p screenshot as a data URL is ~700 KB of base64;
                # the raw text bloats the agent's ctx on the next model
                # call. With this scrub, tools that accidentally emit a
                # data URL (either legacy code or tools we don't own) see
                # a tiny placeholder instead of the full blob reinjected.
                result, scrubbed_bytes = _scrub_data_urls(result)
                if scrubbed_bytes:
                    log.info("Tool %s scrubbed %d bytes of base64 data URL from result",
                             name, scrubbed_bytes)

                # Large result handling: save to temp file, give model preview + tail + path
                effective_limit = max_result_chars if max_result_chars is not None else MAX_RESULT_CHARS
                if len(result) > effective_limit:
                    saved_path = self._save_large_result(name, result)
                    total_len = len(result)
                    structured = structured_result_preview(
                        result, min(effective_limit, 12_000), saved_path=saved_path,
                    )
                    if structured is not None:
                        result = structured
                    else:
                        preview = result[:8000]
                        tail = result[-2000:] if total_len > 10000 else ""
                        tail_section = f"\n\n--- TAIL (last 2000 chars) ---\n{tail}" if tail else ""
                        result = (
                            f"{preview}{tail_section}\n\n"
                            f"[LARGE RESULT — {total_len:,} chars total. "
                            f"Full output saved to: {saved_path}]\n"
                            f"Use read_file(path=\"{saved_path}\") to read more."
                        )
                    log.info("Tool %s large result saved: %s (%d chars)", name, saved_path, total_len)

                if attempt > 0:
                    total_elapsed = (_time.perf_counter() - t0_total) * 1000
                    log.info("Tool %s OK after %d retry(s) [%.0fms total] result=%d chars",
                             name, attempt, total_elapsed, len(result))
                else:
                    log.debug("Tool %s OK [%.0fms] result=%d chars", name, elapsed, len(result))
                return result

            except ToolError as te:
                elapsed = (_time.perf_counter() - t0) * 1000

                if attempt < max_retries and te.retryable:
                    backoff = min(RETRY_BACKOFF_BASE * (2 ** attempt), RETRY_BACKOFF_MAX)
                    log.warning("Tool %s TRANSIENT FAIL attempt %d/%d [%.0fms], "
                                "retrying in %.1fs: %s",
                                name, attempt + 1, 1 + max_retries, elapsed, backoff, te)
                    _time.sleep(backoff)
                    continue

                total_elapsed = (_time.perf_counter() - t0_total) * 1000
                if attempt > 0:
                    log.error("Tool %s FAILED after %d attempt(s) [%.0fms total]: %s\n%s",
                              name, attempt + 1, total_elapsed, te, traceback.format_exc())
                else:
                    log.error("Tool %s FAILED [%.0fms]: %s\n%s",
                              name, elapsed, te, traceback.format_exc())
                raise

            except Exception as e:
                # Non-ToolError handler failure (typically a plugin proxy
                # raising an unwrapped exception). Wrap as a non-retryable
                # ToolError and surface through the same path as any other
                # handler failure — plugin authors opt into retry by
                # raising ToolError(retryable=True) from their handler.
                elapsed = (_time.perf_counter() - t0) * 1000
                total_elapsed = (_time.perf_counter() - t0_total) * 1000
                if attempt > 0:
                    log.error("Tool %s FAILED after %d attempt(s) [%.0fms total]: %s\n%s",
                              name, attempt + 1, total_elapsed, e, traceback.format_exc())
                else:
                    log.error("Tool %s FAILED [%.0fms]: %s\n%s",
                              name, elapsed, e, traceback.format_exc())
                raise ToolError(
                    CODE_HANDLER,
                    f"Tool '{name}' failed: {e}",
                    details={"tool": name, "exception_type": type(e).__name__},
                    retryable=False,
                ) from e

    def is_parallel_safe(self, name):
        """Check if a tool is safe for parallel execution."""
        with self._lock:
            entry = self._tools.get(name)
        return entry.parallel_safe if entry else False

    _cleanup_lock = threading.Lock()

    @staticmethod
    def _save_large_result(tool_name, content):
        """Save a large tool result to a temp file. Returns the file path.

        B-48 (audit 2026-04-26): predictable filename
        ``<tool>_<ts>.txt`` in a shared
        ``/tmp/tq_server_results/`` was racy + guessable. Tool output
        can contain secrets; on a multi-tenant host, another user
        could watch the dir and read these files. The new shape:

          1. Per-bridge private subdir under ``/tmp/tq_server_results``
             named with the bridge PID — owned + 0o700.
          2. Files created via ``mkstemp`` so the kernel guarantees
             unique names; no race on ``open()``.
          3. POSIX mode set to 0o600 so other users can't read.
          4. Cleanup remains time-based (1h TTL) but only walks our
             private subdir.
        """
        import tempfile
        import os
        import time as _time
        # Per-bridge private subdir keyed on PID — survives across
        # tools but is unguessable to other users.
        results_root = os.path.join(tempfile.gettempdir(), "tq_server_results")
        results_dir = os.path.join(results_root, f"pid-{os.getpid()}")
        try:
            os.makedirs(results_root, exist_ok=True)
        except OSError:
            pass
        os.makedirs(results_dir, exist_ok=True)
        # Tighten perms on POSIX (no-op on Windows / unsupported mounts).
        try:
            os.chmod(results_dir, 0o700)
        except OSError:
            pass
        # Sanitize tool_name for the filename prefix (mkstemp will add
        # a unique suffix; we just want operator-readable context).
        safe_name = os.path.basename(
            tool_name.replace('/', '_').replace('\\', '_').replace('..', '_'))
        prefix = f"{safe_name}_"
        # mkstemp returns an open fd + the actual path. Owner-rw only.
        fd, filepath = tempfile.mkstemp(
            prefix=prefix, suffix=".txt", dir=results_dir)
        try:
            os.chmod(filepath, 0o600)
        except OSError:
            pass
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception:
            # On write failure, ensure the fd is closed and the empty
            # file is cleaned up.
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.remove(filepath)
            except OSError:
                pass
            raise
        # Cleanup files older than 1 hour — serialized to prevent two threads
        # racing on the same listdir snapshot + delete. We walk only
        # our private subdir.
        if ToolRegistry._cleanup_lock.acquire(blocking=False):
            try:
                cutoff = _time.time() - 3600
                for old_file in os.listdir(results_dir):
                    old_path = os.path.join(results_dir, old_file)
                    try:
                        if os.path.getmtime(old_path) < cutoff:
                            os.remove(old_path)
                    except OSError:
                        pass
            finally:
                ToolRegistry._cleanup_lock.release()
        return filepath

    # ── Smart Tool Filtering ──────────────────────────────────

    _CATEGORY_KEYWORDS = {
        "filesystem": {"file", "read", "write", "directory", "list", "search", "path",
                        "create", "folder", "edit", "grep", "find", "content", "line",
                        "replace", "delete", "rename", "copy", "move", "open", "save"},
        "system": {"gpu", "service", "model", "shell", "command", "run", "execute",
                    "start", "stop", "process", "install", "pip", "apt", "package",
                    "system", "disk", "info", "status", "cpu"},
        "memory": {"memory", "remember", "recall", "save", "store", "block", "shared",
                    "archive", "episode", "knowledge", "learn", "forget", "context"},
        "web": {"web", "url", "fetch", "http", "download", "page", "html", "website",
                "browse", "visit", "github", "api", "request", "link", "internet",
                "online", "site", "scrape"},
        "rag": {"document", "knowledge", "ingest", "index", "pdf", "chunk", "search",
                "semantic", "embed", "retrieve"},
        "toolmaker": {"tool", "create", "skill", "code", "build", "make", "generate",
                      "function", "define", "custom"},
        "workflow": {"workflow", "automate", "sequence", "pipeline", "replay", "step",
                     "chain", "repeat", "schedule", "fan", "merge", "pipe", "compose",
                     "parallel", "batch"},
        "evolution": {"score", "improve", "changelog", "evaluate", "review", "rate",
                      "performance", "quality", "feedback"},
        "model": {"query", "prompt", "llm", "inference", "generate", "ask", "chat",
                  "complete", "token", "compare", "benchmark", "latency", "versus",
                  "quality", "throughput"},
        "plugin": {"plugin", "external", "remote", "register", "endpoint", "http",
                   "api", "service", "integration", "connect"},
        "apps": {"app", "apps", "media", "mesh", "video", "audio", "tts",
                 "voice", "subtitle", "subtitles", "omni", "comfy", "comfyui",
                 "image", "music", "sfx", "render", "workflow"},
    }

    # Default floor list — tools that always get a minimum score so they
    # survive top_k filtering. Plan 2 Phase 5 / finding 25: moved from
    # hardcoded constant to an instance attribute that can be overridden
    # at construction or via the set_essential_tools() helper. Keeps the
    # same defaults to preserve existing behavior.
    _ESSENTIAL_TOOLS = {"shell_exec", "read_file", "write_file", "web_fetch"}

    def set_essential_tools(self, names):
        """Override the filter-floor list for this registry instance.

        **WARNING — audit M1:** the shipped ToolRegistry is a module-level
        singleton. Calling this from a sub-agent leaks the override to the
        main agent and every other caller until reset. For runtime per-agent
        overrides use the `essential_override` kwarg on
        `score_tools_by_relevance()` instead — that path is thread-safe and
        scoped to a single call. This method is retained for test fixtures
        that build a fresh non-singleton registry, where the hazard doesn't
        apply.

        Pass None to reset to the class-level default.
        """
        with self._lock:
            if names is None:
                self.__dict__.pop("_essential_tools_override", None)
                return
            self._essential_tools_override = set(names)

    @property
    def _essential_tools(self):
        """Effective floor list — instance override or class default."""
        override = self.__dict__.get("_essential_tools_override")
        return override if override is not None else self._ESSENTIAL_TOOLS

    def score_tools_by_relevance(self, query, categories=None, top_k=15,
                                  already_used=None, embedding_model=None,
                                  essential_override=None):
        """Score tools by relevance to query. Returns filtered list of OpenAI tool schemas.
        Always includes tools in already_used. Skips filtering if tool count <= top_k.

        Args:
            essential_override: optional iterable of tool names to use as the
                filter floor instead of the registry default. Pass [] to
                disable the floor entirely for this call. Useful for
                profile-specific overrides without mutating the shared
                registry (Plan 2 Phase 5 / finding 25).
        """
        with self._lock:
            tools = list(self._tools.values())
        if categories is not None:
            cats = set(categories) if isinstance(categories, (list, tuple)) else {categories}
            tools = [t for t in tools if t.category in cats]

        if len(tools) <= top_k:
            log.debug("TOOL FILTER skip: %d tools <= top_k=%d", len(tools), top_k)
            return [t.to_openai_schema() for t in tools]

        already_used = already_used or set()
        query = _query_text(query)
        query_lower = query.lower()
        query_words = set(re.findall(r'\w+', query_lower))

        # Cap pinned (already-used) tools at half the budget so they
        # don't permanently crowd out new relevant tools.
        pinned_cap = max(1, top_k // 2)
        pinned_count = 0
        scored = []
        hard_floor = (
            essential_override is not None
            or "_essential_tools_override" in self.__dict__
        )
        floor = set(essential_override) if essential_override is not None else self._essential_tools
        for tool in tools:
            if tool.name in already_used and pinned_count < pinned_cap:
                scored.append((tool, 999.0))
                pinned_count += 1
                continue
            score = self._keyword_score(tool, query_words, query_lower)
            if tool.name.lower() in query_lower:
                # If the user or an orchestrator task names a concrete tool,
                # keep that tool visible. Semantic rescoring can otherwise
                # demote exact tool-name requests below generic shell/system
                # helpers, causing local models to invent CLI/API workarounds.
                score = 999.0
            # Default essential tools get a soft floor. Explicit per-call or
            # instance overrides are treated as hard floors below.
            if tool.name in floor:
                score = max(score, 0.15)
            scored.append((tool, score))

        # Semantic rescore if embedding model available
        if embedding_model and embedding_model.available:
            scored = self._semantic_rescore(scored, query, embedding_model)

        scored.sort(key=lambda x: x[1], reverse=True)
        selected = scored[:top_k]
        if hard_floor and floor and top_k > 0:
            selected_names = {tool.name for tool, _score in selected}
            protected = set(floor)
            protected_candidates = [
                pair for pair in scored
                if pair[0].name in protected and pair[0].name not in selected_names
            ]
            for candidate in protected_candidates:
                if len(selected) < top_k:
                    selected.append(candidate)
                    selected_names.add(candidate[0].name)
                    continue
                replace_idx = None
                for idx in range(len(selected) - 1, -1, -1):
                    name = selected[idx][0].name
                    if name not in protected and name not in already_used:
                        replace_idx = idx
                        break
                if replace_idx is None:
                    break
                selected_names.discard(selected[replace_idx][0].name)
                selected[replace_idx] = candidate
                selected_names.add(candidate[0].name)
            selected.sort(key=lambda x: x[1], reverse=True)
        filtered_out = scored[top_k:]

        log.info("TOOL FILTER selected %d/%d tools for '%s': %s",
                 len(selected), len(tools), query[:60],
                 [t.name for t, _ in selected])
        if filtered_out:
            log.debug("TOOL FILTER excluded: %s",
                      [(t.name, f"{s:.2f}") for t, s in filtered_out])

        return [t.to_openai_schema() for t, _ in selected]

    def _keyword_score(self, tool, query_words, query_lower):
        """Score a tool by keyword overlap with query."""
        tool_text = f"{tool.name} {tool.description}".lower()
        tool_words = set(re.findall(r'\w+', tool_text))

        overlap = query_words & tool_words
        word_score = len(overlap) / max(len(query_words), 1)

        # Substring match on tool name parts
        substr_bonus = 0.0
        for part in tool.name.replace("_", " ").lower().split():
            if part in query_lower:
                substr_bonus += 0.3

        # Category relevance
        cat_words = self._CATEGORY_KEYWORDS.get(tool.category, set())
        category_bonus = 0.2 if (query_words & cat_words) else 0.0

        return word_score + substr_bonus + category_bonus

    # Phase 5.2 blend: semantic is the primary scorer, keyword is a tiebreaker.
    # Per tests/fixtures/phase_5_design.md Option B: cosine dominates (0.85),
    # keyword adds 0.15 to disambiguate near-identical cosine scores and to
    # preserve trivial-query correctness for tools the keyword path nails
    # (e.g., "read config.yaml" → read_file). When embeddings are unavailable
    # (encode returns None, model not ready), fall back to keyword-only —
    # same cold-start behavior as before.
    _SEMANTIC_WEIGHT = 0.85
    _KEYWORD_WEIGHT = 0.15

    def _semantic_rescore(self, scored_tools, query, embedding_model):
        """Re-score tools using embedding similarity. Cosine is primary,
        keyword is the tiebreaker (Phase 5.2 Option B)."""
        query_vec = embedding_model.encode(query)
        if query_vec is None:
            return scored_tools
        # Normalize query vector once
        q_norm = float(sum(x * x for x in query_vec)) ** 0.5
        rescored = []
        for tool, kw_score in scored_tools:
            if kw_score >= 999.0:
                rescored.append((tool, kw_score))
                continue
            cache_key = f"{tool.name}: {tool.description}"
            tool_vec = self._embedding_cache.get(cache_key)
            if tool_vec is None:
                tool_vec = embedding_model.encode(cache_key)
                if tool_vec is not None:
                    self._embedding_cache[cache_key] = tool_vec
            if tool_vec is not None:
                # Cosine similarity with proper normalization
                t_norm = float(sum(x * x for x in tool_vec)) ** 0.5
                if q_norm > 0 and t_norm > 0:
                    cos_sim = float(query_vec @ tool_vec) / (q_norm * t_norm)
                else:
                    cos_sim = 0.0
                blended = (self._SEMANTIC_WEIGHT * max(cos_sim, 0)
                           + self._KEYWORD_WEIGHT * kw_score)
            else:
                blended = kw_score
            rescored.append((tool, blended))
        return rescored

    def prewarm_embeddings(self, embedding_model):
        """Pre-populate the per-tool embedding cache so the first query after
        an agent spins up doesn't pay a lazy-encode penalty per tool.

        Safe to call multiple times — skips tools that are already cached.
        No-op when the embedding model is None or unavailable. Returns the
        number of tools newly encoded (for logging and test assertions).

        Phase 10.5: batched. The previous implementation called
        ``encode()`` once per tool — ~N ONNX runs. Now we collect every
        uncached key and dispatch a single ``encode_batch()`` call that
        fans out through the Rust tokenizer and a single ONNX run per
        batch chunk. Measured ~10× speedup on N=30 tools.
        """
        if embedding_model is None or not getattr(embedding_model, "available", True):
            return 0
        with self._lock:
            entries = list(self._tools.values())

        uncached_keys = []
        uncached_entries = []
        for entry in entries:
            cache_key = f"{entry.name}: {entry.description}"
            if cache_key in self._embedding_cache:
                continue
            uncached_keys.append(cache_key)
            uncached_entries.append(entry)

        if not uncached_keys:
            return 0

        try:
            vecs = embedding_model.encode_batch(uncached_keys)
        except Exception as e:
            log.debug("prewarm_embeddings: encode_batch failed, "
                      "falling back to per-tool encode: %s", e)
            vecs = []
            for key in uncached_keys:
                try:
                    vecs.append(embedding_model.encode(key))
                except Exception as ee:
                    log.debug("prewarm_embeddings: per-tool encode failed "
                              "for key=%r: %s", key[:40], ee)
                    vecs.append(None)

        encoded = 0
        for key, vec in zip(uncached_keys, vecs):
            if vec is not None:
                self._embedding_cache[key] = vec
                encoded += 1
        if encoded:
            log.info("TOOL_EMBED prewarm encoded=%d total_cached=%d",
                     encoded, len(self._embedding_cache))
        return encoded

    def discover(self, directory, module_prefix="tools"):
        """Import all .py files in a directory, triggering @register_tool decorators.
        module_prefix: module prefix for import (default 'tools').

        TT-08: auto-importing arbitrary .py files is a code-execution surface,
        so it is deny-by-default. It has no production caller today; set
        ``TQ_TOOL_DISCOVERY_ENABLED=1`` to opt in (e.g. an operator loading a
        vetted plugin directory)."""
        if os.environ.get("TQ_TOOL_DISCOVERY_ENABLED", "") != "1":
            log.debug("Tool discovery disabled (set TQ_TOOL_DISCOVERY_ENABLED=1 "
                      "to enable importing %s)", directory)
            return
        import importlib
        import pathlib
        tool_dir = pathlib.Path(directory)
        if not tool_dir.is_dir():
            log.warning("Tool directory not found: %s", directory)
            return
        for py_file in sorted(tool_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            module_name = f"{module_prefix}.{py_file.stem}"
            try:
                importlib.import_module(module_name)
                log.debug("Discovered tool module: %s", module_name)
            except Exception as e:
                log.error("Failed to load tool module %s: %s\n%s", module_name, e, traceback.format_exc())


# ── Singleton Instance ─────────────────────────────────────────
registry = ToolRegistry()


# ── Decorator ──────────────────────────────────────────────────

def register_tool(name, description, category="general", parallel_safe=True,
                   retryable=True):
    """Decorator to register a function as a tool.
    Usage:
        @register_tool("greet", "Say hello to someone")
        def greet(name: str) -> str:
            return f"Hello, {name}!"
    """
    def decorator(func):
        registry.register(name, description, func, category=category,
                         parallel_safe=parallel_safe, retryable=retryable)
        func._tool_name = name
        return func
    return decorator


# ── Schema Generation from Type Hints ──────────────────────────

_TYPE_MAP = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def _parse_docstring_params(func):
    """Extract parameter descriptions from Google/numpy-style docstrings.
    Returns {param_name: description_string}."""
    doc = inspect.getdoc(func)
    if not doc:
        return {}
    params = {}
    # Google style: "  param_name: description" or "  param_name (type): description"
    for match in re.finditer(
        r'^\s+(\w+)(?:\s*\([^)]*\))?\s*:\s*(.+)', doc, re.MULTILINE
    ):
        params[match.group(1)] = match.group(2).strip()
    return params


def _type_to_schema(annotation):
    """TT-01: map a type annotation to a JSON-Schema fragment, including
    parametrized generics (List[int] → array+items, Dict[str,float] →
    object+additionalProperties) and Optional[X] (unwrapped to X). Falls
    back to {"type": "string"} for anything unrecognized."""
    import types
    import typing
    if annotation is inspect.Parameter.empty or annotation is None:
        return {"type": "string"}
    if annotation in _TYPE_MAP:
        return {"type": _TYPE_MAP[annotation]}

    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    # Optional[X] / Union[X, None] → unwrap to the single non-None member.
    if origin in (typing.Union, types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1:
            return _type_to_schema(non_none[0])
        if non_none:
            return {"anyOf": [_type_to_schema(item) for item in non_none]}
        return {"type": "string"}
    if origin in (list, set, tuple, frozenset):
        prop = {"type": "array"}
        if args and origin is not tuple:
            prop["items"] = {"type": _TYPE_MAP.get(args[0], "string")}
        return prop
    if origin is dict:
        prop = {"type": "object"}
        if len(args) >= 2:
            prop["additionalProperties"] = {"type": _TYPE_MAP.get(args[1], "string")}
        return prop
    return {"type": "string"}


def _schema_from_hints(func):
    """Auto-generate a JSON Schema parameters object from function type hints.
    Parses docstring for parameter descriptions."""
    sig = inspect.signature(func)
    try:
        import typing
        resolved_hints = typing.get_type_hints(func)
    except (NameError, TypeError, ValueError):
        resolved_hints = {}
    doc_params = _parse_docstring_params(func)
    properties = {}
    required = []

    for pname, param in sig.parameters.items():
        if pname in ("self", "cls"):
            continue

        # Determine type (TT-01: parametrized generics + Optional).
        prop = _type_to_schema(resolved_hints.get(pname, param.annotation))

        # Use docstring description if available, fall back to humanized name
        prop["description"] = doc_params.get(pname, pname.replace("_", " "))

        properties[pname] = prop

        # Required if no default value
        if param.default is inspect.Parameter.empty:
            required.append(pname)

    schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


try:
    from pydantic import TypeAdapter, ValidationError as _PydanticValidationError
    _PYDANTIC_AVAILABLE = True
except Exception:  # pragma: no cover — library missing; dispatcher falls back
    TypeAdapter = None
    _PydanticValidationError = Exception
    _PYDANTIC_AVAILABLE = False


def _build_param_validators(handler):
    """Build a per-parameter Pydantic TypeAdapter dict for a tool handler.

    Phase 5.3: strict arg validation on top of `_coerce_arg`. The coercion
    pass still runs first so LLMs that return `"42"` for an int still get
    the friendly type fix; TypeAdapter then confirms the post-coerced value
    actually satisfies the declared type (catches Literal mismatches,
    dict shape violations, enum values, etc.).

    Returns {} when pydantic isn't importable or the handler has no type
    hints — the dispatcher interprets that as "skip validation" and
    preserves pre-Phase-5 behavior.
    """
    if not _PYDANTIC_AVAILABLE:
        return {}
    validators = {}
    try:
        sig = inspect.signature(handler)
    except (TypeError, ValueError):
        return {}
    try:
        import typing
        resolved_hints = typing.get_type_hints(handler)
    except (NameError, TypeError, ValueError):
        resolved_hints = {}
    for pname, param in sig.parameters.items():
        if pname in ("self", "cls"):
            continue
        if param.kind in (inspect.Parameter.VAR_KEYWORD,
                          inspect.Parameter.VAR_POSITIONAL):
            continue
        annotation = resolved_hints.get(pname, param.annotation)
        if annotation is inspect.Parameter.empty:
            continue
        # A bare postponed-annotation string produces an adapter that fails
        # only later during dispatch. If resolution failed, keep the existing
        # coercion path instead of installing a broken validator.
        if isinstance(annotation, str):
            log.debug(
                "TypeAdapter skipped unresolved annotation for %s.%s: %r",
                getattr(handler, "__name__", "?"), pname, annotation,
            )
            continue
        try:
            validators[pname] = TypeAdapter(annotation)
        except Exception as e:  # pragma: no cover — odd annotation
            log.debug("TypeAdapter build failed for %s.%s (annotation=%r): %s",
                      getattr(handler, "__name__", "?"), pname,
                      annotation, e)
    return validators


def _validation_error_result(tool_name, param_name, exc):
    """Convert a Pydantic ValidationError into a structured tool-result JSON
    the agent can read and react to. Keeps the shape consistent with the
    other error returns from dispatch() so downstream logging doesn't need
    a special case."""
    return json.dumps(_validation_error_payload(tool_name, param_name, exc))


def _validation_error_payload(tool_name, param_name, exc):
    """Build the {error, param, detail} dict used by both the legacy JSON
    string envelope and the new ToolError.details field."""
    try:
        errors = exc.errors() if hasattr(exc, "errors") else [{"msg": str(exc)}]
        detail = "; ".join(
            f"{e.get('loc', ())}: {e.get('msg', '')}" for e in errors
        ) or str(exc)
    except Exception:
        detail = str(exc)
    return {
        "error": f"Invalid argument for tool '{tool_name}': {param_name}",
        "param": param_name,
        "detail": detail,
    }


def _validation_tool_error(tool_name, param_name, exc):
    """Raise-site constructor for a pydantic validation failure. Packs the
    legacy payload shape into ToolError.details so _legacy_error_string can
    reconstruct the wire format Phase 2 callers still expect."""
    payload = _validation_error_payload(tool_name, param_name, exc)
    return ToolError(
        CODE_VALIDATION,
        payload["error"],
        details={"param": payload["param"], "detail": payload["detail"], "tool": tool_name},
    )


def _legacy_error_string(te):
    """Convert a raised ToolError back into the pre-Phase-2 JSON string shape
    that existing in-process callers (agent_loop, merge_results)
    still depend on. Commit 3 bypasses this at the HTTP boundary; commit 9
    deletes the last callers once every consumer uses exceptions directly."""
    if te.code == CODE_VALIDATION:
        payload = {
            "error": te.message,
            "param": te.details.get("param", ""),
            "detail": te.details.get("detail", ""),
        }
        # Deterministic validators may return multiple actionable fields
        # (errors, warnings, node_count, and so on), not just one malformed
        # function argument. Preserve those details for in-process agents.
        for key, value in te.details.items():
            if key not in payload:
                payload[key] = value
        return json.dumps(payload)
    payload = {"error": te.message}
    if te.details:
        payload["code"] = te.code
        payload["details"] = dict(te.details)
        # Canvas artifact discovery intentionally reads only explicit top-level
        # fields. Preserve browser failure evidence there as well as in the
        # typed details object so an empty/challenge page remains inspectable.
        for key in ("canvas_path", "screenshot_path"):
            value = te.details.get(key)
            if isinstance(value, str) and value.strip():
                payload[key] = value.strip()
    if te.retryable:
        payload["retryable"] = True
    return json.dumps(payload)


def _coerce_arg(value, param):
    """Coerce a tool argument to the expected type (fixes common LLM mistakes
    like returning "42" instead of 42, or '["a"]' instead of ["a"])."""
    annotation = param.annotation
    if annotation is inspect.Parameter.empty:
        return value
    try:
        if annotation is int and isinstance(value, str):
            return int(float(value)) if "." in value else int(value)
        if annotation is int and isinstance(value, float):
            return int(value)
        if annotation is float and isinstance(value, str):
            return float(value)
        if annotation is bool and isinstance(value, str):
            return value.lower() in ("true", "1", "yes")
        if annotation is bool and isinstance(value, (int, float)):
            return bool(value)
        if annotation is str and not isinstance(value, str):
            return str(value)
        if annotation is list and isinstance(value, str):
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else [parsed]
        if annotation is dict and isinstance(value, str):
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else value
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        log.debug("Tool arg coercion failed: param=%s annotation=%s value=%r error=%s",
                  param.name, annotation, str(value)[:100], e)
    return value


# ── Wave 11.J20 — Deferred (lazy) tool schema loading ─────────
#
# When a profile has ``lazy_tool_loading: true``, the agent's manifest
# sends only name + 1-line description + a stub parameters schema for
# each tool. The agent calls ``lookup_tool_schema(name)`` to fetch the
# full schema before invoking the tool. ~10x context reduction at the
# cost of one extra round trip per first-use of a tool.
#
# Coexists with smart_tool_filter: smart-filter selects the top_k,
# then the lazy stub transforms each into the lighter form. The
# lookup_tool_schema tool itself is ALWAYS appended to the lazy
# manifest in full form (otherwise the agent has no way to fetch
# anything).


_LAZY_DESC_MAX_CHARS = 80
_LAZY_HINT = " (call lookup_tool_schema for full params)"


def _to_lazy_stub(full_schema):
    """Transform an OpenAI tool schema dict into its lazy form.

    The lazy form keeps the tool name (so the agent can target it)
    and the FIRST line of the description (truncated to
    ``_LAZY_DESC_MAX_CHARS``), plus a hint to call
    ``lookup_tool_schema``. The ``parameters`` block is replaced with
    a minimal stub.

    Returns a new dict; does not mutate the input.
    """
    fn = (full_schema or {}).get("function") or {}
    name = fn.get("name", "")
    raw_desc = fn.get("description", "") or ""
    first_line = raw_desc.split("\n", 1)[0]
    if len(first_line) > _LAZY_DESC_MAX_CHARS:
        short = first_line[:_LAZY_DESC_MAX_CHARS] + "..."
    else:
        short = first_line
    short = (short + _LAZY_HINT)[:200]
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": short,
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": True,
            },
        },
    }


def get_lookup_tool_schema_full():
    """Return the full OpenAI schema for the lookup_tool_schema tool.

    Used by the agent loop's lazy branch to ensure lookup_tool_schema
    is ALWAYS present in the manifest (so the agent can fetch any
    other tool's schema). Returns None if the tool isn't registered
    yet (shouldn't happen post-import, but defensive).
    """
    entry = registry._tools.get("lookup_tool_schema")
    if entry is None:
        return None
    return entry.to_openai_schema()


def _tool_visible_to_current_profile(entry) -> bool:
    """Return False when request or profile policy hides a tool."""
    if entry is None:
        return False
    discovery_tool = entry.name in {
        "lookup_tool_schema", "list_available_tools",
    }
    try:
        from agent.agent_context import (
            get_allowed_tools,
            get_disallowed_tools,
            get_profile,
        )
        request_allowed = get_allowed_tools()
        if (
            not discovery_tool
            and request_allowed is not None
            and entry.name not in set(request_allowed)
        ):
            return False
        if entry.name in set(get_disallowed_tools() or ()):
            return False
        profile_name = get_profile()
    except Exception:
        profile_name = ""
    if not profile_name:
        return True
    try:
        from agent.agent_profile import get_registry as get_profile_registry
        profile = get_profile_registry().get(profile_name)
    except Exception:
        return True

    allowed_tools = getattr(profile, "tools", None)
    if (
        not discovery_tool
        and allowed_tools is not None
        and entry.name not in set(allowed_tools)
    ):
        return False
    if entry.name in set(getattr(profile, "disallowed_tools", None) or []):
        return False
    categories = getattr(profile, "tool_categories", None)
    if categories and not discovery_tool:
        try:
            if entry.category not in set(categories):
                return False
        except TypeError:
            pass

    perms = getattr(profile, "permissions", None)
    if perms is None:
        return True
    allow = list(getattr(perms, "allow", []) or [])
    ask = list(getattr(perms, "ask", []) or [])
    deny = list(getattr(perms, "deny", []) or [])
    if not (allow or ask or deny):
        return True
    try:
        from agent.agent_permissions import Decision, PermissionEvaluator
        evaluator = PermissionEvaluator(
            allow=allow,
            ask=ask,
            deny=deny,
            default_mode=getattr(perms, "default_mode", "default"),
        )
        return evaluator.evaluate(entry.name, {}) != Decision.DENY
    except Exception:
        return True


@register_tool(
    "lookup_tool_schema",
    "Fetch the full OpenAI parameters schema for a tool by name. "
    "Use this once for a specific tool when the manifest only shows a brief description "
    "and you need the parameter list before calling; a successful lookup promotes that "
    "schema into the next request. Returns a JSON "
    "object with {name, description, parameters} on success, or "
    "{error: 'unknown_tool', name: <name>} when the tool isn't "
    "registered.",
    category="meta",
    parallel_safe=True,
)
def lookup_tool_schema(name: str = "") -> str:
    """Wave 11.J20 — fetch a registered tool's full schema by name.

    Returns a JSON string. The result either has the keys ``name``,
    ``description``, ``parameters`` (the full JSON Schema dict) — or
    an ``error`` key for the unknown-tool case.
    """
    if not name or not isinstance(name, str):
        return json.dumps({
            "error": "missing_name",
            "detail": "lookup_tool_schema requires a 'name' string",
        })
    with registry._lock:  # TT-06: read under the registry lock like other accessors
        entry = registry._tools.get(name)
    if entry is None:
        return json.dumps({
            "error": "unknown_tool",
            "name": name,
        })
    if not _tool_visible_to_current_profile(entry):
        return json.dumps({
            "error": "hidden_tool",
            "name": name,
        })
    schema = entry.to_openai_schema().get("function", {})
    return json.dumps({
        "name": entry.name,
        "description": entry.description or "",
        "parameters": schema.get("parameters", {}),
        "category": entry.category,
        "parallel_safe": entry.parallel_safe,
    })


@register_tool(
    "list_available_tools",
    "List registered agent tools by name, category, and one-line description. "
    "Use this at most once per needed category when asked what tools are available or "
    "when preparing a tool manifest. Listing a tool does not advertise or activate "
    "its schema for the current model turn; call lookup_tool_schema once for an "
    "unadvertised tool before trying to use it. Searching source files does not add "
    "callable tools.",
    category="meta",
    parallel_safe=True,
)
def list_available_tools(category: str = "", limit: int = 80) -> str:
    """Return a concise manifest of registered tools."""
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 80
    requested_category = (category or "").strip()
    category_aliases = {
        "file": "filesystem",
        "files": "filesystem",
        "fs": "filesystem",
    }
    resolved_category = category_aliases.get(
        requested_category.lower(),
        requested_category,
    )
    cats = [resolved_category] if resolved_category else None
    with registry._lock:
        entries = list(registry._tools.values())
    if cats:
        cat_set = set(cats)
        entries = [entry for entry in entries if entry.category in cat_set]
    entries = [
        entry for entry in entries
        if _tool_visible_to_current_profile(entry)
    ]
    tools = [
        {
            "name": entry.name,
            "description": entry.description,
            "category": entry.category,
        }
        for entry in entries
    ]
    total = len(tools)
    lines = [
        f"{total} tool(s) available" + (
            f" in category {resolved_category!r}" if resolved_category else ""
        )
    ]
    if requested_category and requested_category != resolved_category:
        lines.append(
            f"category alias {requested_category!r} resolved to {resolved_category!r}"
        )
    if requested_category and total == 0:
        with registry._lock:
            known_entries = list(registry._tools.values())
        known_entries = [
            entry for entry in known_entries
            if _tool_visible_to_current_profile(entry)
        ]
        known = sorted({
            entry.category for entry in known_entries if entry.category
        })
        lines.append("known categories: " + ", ".join(known[:40]))
    for tool in tools[:limit]:
        desc = (tool.get("description") or "").splitlines()[0][:120]
        lines.append(f"- {tool.get('name')} [{tool.get('category')}]: {desc}")
    if total > limit:
        lines.append(f"... {total - limit} more not shown; raise limit to see more.")
    lines.append(
        "Names listed here are not callable unless already advertised. For one "
        "unadvertised tool, call lookup_tool_schema(name) before using it."
    )
    return "\n".join(lines)
