"""Source334a: after a Codex or Grok call or job is refused for a rate limit, AR asks that CLI once, on its own thread,
for its login's usage and reset times. They are kept in account_facts per window (share used, window minutes, reset
time, when read) and shown in the login's account note. A window used up with a known reset marks the login out until
that reset (reason "limit") in place of the growing wait, so the backup order's wait and the page show the true time.
With no usable answer: today's behaviour, and one log row saying why.

- Codex: `codex app-server`, JSON-RPC over stdio with no "jsonrpc" field. AR writes `initialize`, `initialized` and
  `account/rateLimits/read` and nothing else, ever (METHODS). It reads past anything that is not the answer to its own
  id, answers nothing, keeps nothing of the `initialize` answer, and ends the child once its answer has come.
- Grok: `grok usage --json`. Only the shape of Grok's own billing data is read (creditUsagePercent in percent,
  currentPeriod {type, start, end}); any other shape logs its field names, never values. After "can't show ... here
  yet" it is not asked again within the recheck time.
Both run on AR's own launch path: the CLI's managed release, the login's own home held shared as a call holds it, the
same containment, and a hard time limit that ends the child. Nothing here opens a login file."""
import json
import re
import threading
import time
from contextlib import ExitStack
from datetime import datetime

from .log_failure_note import note_failure

READ_SECONDS = 15.0
METHODS = ("initialize", "initialized", "account/rateLimits/read")  # The only methods ever written to app-server.
PROVIDERS = {"codex": "openai.codex-cli", "grok": "xai.grok-cli"}
_KINDS = {300: "five_hour", 10080: "seven_day"}  # A window's minutes -> the limit's name in account_facts.
_PERIODS = {"USAGE_PERIOD_TYPE_WEEKLY": 10080}
_lock = threading.Lock()
_reading = set()
_not_here = {}  # provider_id -> when Grok last said it can't show usage here yet
_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")  # Fix Y1: the shape of a field name.


class _Stop:
    """The read's own stop: once its answer has come, or at its time limit, the child is ended."""

    def __init__(self):
        self.deadline, self.answered = time.monotonic() + READ_SECONDS, threading.Event()

    def is_set(self):
        return self.answered.is_set() or time.monotonic() >= self.deadline


def _record(outcome, provider_id, details):
    try:
        from .model_call_watch import record_step
        record_step("cli_usage.read", "AR asked the CLI for its login's usage and reset times", provider_id, details,
                    outcome)
    except Exception:
        pass


def after_refusal(adapter):
    """Once per rate-limit refusal of a Codex or Grok call or job; never delays or fails what was refused."""
    try:
        provider = PROVIDERS.get(getattr(adapter, "provider_name", None))
        if provider is None:
            return
        from .account_facts import recheck_seconds
        with _lock:
            skip = ("already_reading" if provider in _reading else "not_here_yet_recently"
                    if time.time() - _not_here.get(provider, float("-inf")) < recheck_seconds() else None)
            if skip is None:
                _reading.add(provider)
        if skip is not None:
            _record("skipped", provider, {"cli": adapter.provider_name, "reason": skip})
            return
        try:
            threading.Thread(target=_read, args=(adapter, provider), name="ar-cli-usage-read", daemon=True).start()
        except Exception as error:  # Fix Y2: no path ends without a row.
            with _lock:
                _reading.discard(provider)
            _record("failed", provider, {"cli": adapter.provider_name, "reason": "failed:" + type(error).__name__})
    except Exception as noted:
        note_failure("cli_usage.read_failed",
                     "The login's usage and reset time could not be read after a rate-limit refusal; the route's wait "
                     "stays the growing one.",
                     component="cli_usage_read", error=noted, code="usage_read_not_started")


def _read(adapter, provider):
    """Fix Y2: the login stays in _reading until its facts are saved, its mark made and its row written, and always
    leaves one row."""
    try:
        try:
            windows, reason, extra = (_codex if adapter.provider_name == "codex" else _grok)(adapter)
        except Exception as error:
            windows, reason, extra = None, _why(error), None
        _publish(adapter, provider, windows, reason, extra or {})
    except Exception as error:
        _record("failed", provider, {"cli": adapter.provider_name, "reason": "failed:" + type(error).__name__})
    finally:
        with _lock:
            _reading.discard(provider)


def _publish(adapter, provider, windows, reason, extra):
    details = {"cli": adapter.provider_name}
    if not windows:
        if reason == "not_here_yet":
            with _lock:
                _not_here[provider] = time.time()
        _record("no_facts", provider, {**details, "reason": reason, **extra})
        return
    from .account_facts import note_limit
    from .model_route_cooling import mark_out
    for facts in windows:
        note_limit(provider, facts)
    resets = [facts["resets_at"] for facts in windows if facts["status"] == "rejected" and "resets_at" in facts]
    until = max(resets) if resets and max(resets) > time.time() else None
    if until is not None and not extra.get("credits"):  # Fix Y3: credits that cover it leave today's growing wait.
        mark_out(provider, reset_at=until, reason="limit")  # In place of the growing wait: the true time.
    else:
        until = None
    _record("read", provider, {**details, "out_until": until, "windows": windows, **extra})


def _why(error):
    code = getattr(error, "code", None)
    if isinstance(code, str):
        return {"timeout": "timed_out", "provider_cancelled": "timed_out"}.get(code, code)
    return "busy" if isinstance(error, BlockingIOError) else "failed:" + type(error).__name__


def _run(adapter, arguments, stdin_bytes, stop, *, on_line=None, hold=None):
    """The CLI as AR runs it for a call: its managed release, its login's home held shared, its containment."""
    from .native_cli_provider import _resolve_executable, _run_bounded_process
    from .native_cli_retention import cli_login_use, grok_profile_use
    home = adapter.environment.get("GROK_HOME") if adapter.provider_name == "grok" else None  # As a call leases.
    with ExitStack() as stack:
        if adapter.provider_name == "grok":
            stack.enter_context(grok_profile_use(home))
        stack.enter_context(cli_login_use(home, exclusive=False, cancelled=stop))
        executable = adapter.executable
        environment = adapter.environment
        from .codex_sdk_provider import selected_sdk
        sdk = selected_sdk(adapter)
        if sdk is not None:
            _, binary = stack.enter_context(sdk.execution())
            from .codex_sdk_worker import BASE_CONFIG, subscription_environment
            executable = str(binary)
            environment = subscription_environment(environment)
            arguments = [arg for value in BASE_CONFIG for arg in ("--config", value)] + arguments
        elif adapter.managed_cli_state_root is not None:
            from .native_cli_runtime import NativeCliRuntimeStore
            store = NativeCliRuntimeStore(adapter.managed_cli_state_root)
            executable = _resolve_executable(stack.enter_context(
                store.execution("cli." + adapter.provider_name, executable)))
        return _run_bounded_process(
            [executable, *arguments], stdin_bytes=stdin_bytes, cwd=adapter.workspace_root,
            environment=environment, timeout_seconds=max(0.1, stop.deadline - time.monotonic()),
            cancellation=stop, on_stdout_line=on_line, hold_stdin=hold,
            contain_process_tree=adapter.process_group_recovery_supported)


def _codex(adapter):
    from . import __version__
    from .model_provider import ModelExecutionCancelled
    stop, answer = _Stop(), {}

    def line(raw):
        try:
            document = json.loads(raw)
        except ValueError:
            return
        if isinstance(document, dict) and document.get("id") == 2 and ("result" in document or "error" in document):
            answer["document"] = document
            stop.answered.set()
    messages = ({"id": 1, "method": METHODS[0],
                 "params": {"clientInfo": {"name": "agent_rocko", "title": "Agent Rocko", "version": __version__}}},
                {"method": METHODS[1]}, {"id": 2, "method": METHODS[2]})
    try:
        done = _run(adapter, ["app-server"], b"".join(json.dumps(item).encode() + b"\n" for item in messages), stop,
                    on_line=line, hold=stop.answered)
        exited = f"exit_{done.returncode}"
    except ModelExecutionCancelled:
        exited = "timed_out"  # Ended at its answer (kept below) or at its time limit.
    except Exception as error:
        exited = _why(error)
    finally:
        stop.answered.set()  # A stdin still held open is closed.
    document = answer.get("document")
    if document is None:
        return None, "no_answer:" + exited, None  # For example, no app-server in this Codex version.
    if "error" in document:
        code = document["error"].get("code") if isinstance(document["error"], dict) else None
        return None, f"refused:{code}" if type(code) is int else "refused:other", None  # Fix Y1: never its text.
    windows = _codex_windows(document["result"])
    if not windows:
        return None, "unknown_shape", _names(document["result"])
    credits = document["result"]["rateLimits"].get("credits")  # Fix Y3: only whether credits cover it.
    covered = isinstance(credits, dict) and (credits.get("hasCredits") is True or credits.get("unlimited") is True)
    if covered:  # Fix Z4: a used-up window the credits carry on is not refusing (its note says extra usage goes on).
        windows = [{**facts, "overage_status": "allowed"} if facts["status"] == "rejected" else facts
                   for facts in windows]
    return windows, None, {"credits": True} if covered else None


def _grok(adapter):
    stop = _Stop()
    try:
        done = _run(adapter, ["usage", "--json"], b"", stop)
    except Exception as error:
        return None, "timed_out" if stop.is_set() else _why(error), None
    if b"here yet" in (done.stdout + done.stderr).lower():
        return None, "not_here_yet", None
    if done.returncode != 0:
        return None, f"exit_{done.returncode}", None
    try:
        document = json.loads(done.stdout)
    except ValueError:
        return None, "not_json", None
    windows = _grok_windows(document)
    return (windows, None, None) if windows else (None, "unknown_shape", _names(document))


def _facts(used, minutes, resets, name):
    """One window in account_facts' typed form (clean_limit)."""
    return {"status": "rejected" if used is not None and used >= 100 else "allowed",
            "rate_limit_type": _KINDS.get(minutes, name), **({"utilization": used / 100} if used is not None else {}),
            **({"window_minutes": minutes} if minutes else {}), **({"resets_at": resets} if resets else {})}


def _codex_windows(result):
    limits = result.get("rateLimits") if isinstance(result, dict) else None
    if not isinstance(limits, dict):
        return None
    found = []
    for name in ("primary", "secondary"):
        window = limits.get(name)
        if window is None:
            continue
        if not isinstance(window, dict):
            return None
        used, minutes, resets = window.get("usedPercent"), window.get("windowDurationMins"), window.get("resetsAt")
        if (type(used) not in (int, float) or used < 0 or (minutes is not None and type(minutes) is not int)
                or (resets is not None and type(resets) is not int)):
            return None
        found.append(_facts(used, minutes, _when(resets), name))
    return found


def _grok_windows(document):
    period = document.get("currentPeriod", {}) if isinstance(document, dict) else None
    if not isinstance(period, dict):
        return None
    used = document.get("creditUsagePercent")
    used = used if type(used) in (int, float) and used >= 0 else None
    end, start = _when(period.get("end")), _when(period.get("start"))
    if used is None and end is None:
        return None
    minutes = round((end - start) / 60) if end and start and end > start else _PERIODS.get(period.get("type"))
    return [_facts(used, minutes, end, "primary")]


def _when(value):
    """Unix seconds (or milliseconds), or ISO text with its time zone; else None (a time with no zone is not certain)."""
    if type(value) in (int, float):
        value = value / 1000 if value > 1e12 else value
        return int(value) if 1e9 < value < 1e10 else None
    if isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return int(moment.timestamp()) if moment.tzinfo is not None else None
    return None


def _names(document):
    """An answer's field names only, two levels deep; never a value. Fix Y1: a key not shaped like a field name (it
    may be an id, an address or a token) is only counted."""
    if not isinstance(document, dict):
        return {"fields": [type(document).__name__]}
    names = [[key] for key in document] + [[key, inner] for key, value in document.items()
                                           if isinstance(value, dict) for inner in value]
    kept = sorted(".".join(name) for name in names if all(isinstance(part, str) and _FIELD.fullmatch(part)
                                                            for part in name))
    other = len(names) - len(kept[:40])  # Fix Z2: field-shaped names past the first 40 are counted too.
    return {"fields": kept[:40], **({"other_names": other} if other else {})}
