"""Shared utilities for all bridge modules. No engine-specific code here."""
import subprocess
import threading
import os
import posixpath
import shlex
import sys
import time
import traceback
import logging
import shutil
from logging.handlers import RotatingFileHandler

# -- Debug Logging Setup --
LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)-5s] %(name)-28s %(funcName)-20s | %(message)s"
LOG_DATE = "%H:%M:%S"
logging.basicConfig(level=logging.DEBUG, format=LOG_FORMAT, datefmt=LOG_DATE, stream=sys.stderr)
logging.raiseExceptions = os.environ.get(
    "TQ_LOGGING_RAISE_EXCEPTIONS", "0"
).strip().lower() in {"1", "true", "yes", "on"}
log = logging.getLogger("bridge")
log.setLevel(logging.DEBUG)

# -- Persistent Log File --
# (Phase 14: move log to a Linux-native path when running under WSL.
# The previous path was the repo root on the Windows NTFS mount
# (/mnt/e/linux/template/app/apps/TQ_Server/bridge.log). NTFS rejects
# os.rename() against a file that another handle has open, so Python's
# RotatingFileHandler always failed its doRollover() with
# PermissionError [Errno 13] at the 10MB threshold — the file never
# rotated and stderr filled with logging-error tracebacks on every line
# past the cap. Linux-native paths on WSL's own ext4 have the correct
# inode semantics for rename-while-open; rotation works as designed.
#
# Precedence of log location (first writable path wins):
#   1. $TQ_BRIDGE_LOG_DIR (explicit operator override)
#   2. /var/log/tq-bridge/ (preferred on Linux/WSL when writable)
#   3. /tmp/tq-bridge/ (WSL fallback — survives bridge restart, wiped on VM reset)
#   4. Repo root (historical; used on non-WSL Windows-native bridges
#      where /var/log and /tmp don't exist — rotation may still fail
#      there, but stderr noise is acceptable for that minor deployment.)
_DEFAULT_LOG_SUBDIR = "tq-bridge"
_IS_POSIX = os.name == "posix"


def _windows_runtime_dir(*parts: str) -> str:
    root = (
        os.environ.get("LOCALAPPDATA")
        or os.environ.get("TEMP")
        or os.path.dirname(os.path.abspath(__file__))
    )
    return os.path.join(root, "TQ_Server", "bridge-runtime", *parts)


def _safe_fallback_dir(d: str) -> bool:
    """B-47 (audit 2026-04-26): refuse a pre-existing fallback dir
    that's not owned by the current user OR is a symlink. Operators on
    multi-tenant hosts should never have sensitive bridge logs / memory
    DBs land in a /tmp dir that another user pre-created and could
    racily replace.

    Returns True iff ``d`` is acceptable to use. Non-existent dirs pass
    (we'll create them with the right ownership). On Windows / non-POSIX
    the ownership check is skipped (no equivalent semantic) but the
    symlink-rejection still applies.
    """
    if not os.path.exists(d):
        return True
    # Reject symlinks — symlink-from-shared-tmp is a classic
    # follow-the-link attack.
    try:
        if os.path.islink(d):
            log.warning(
                "FALLBACK DIR refused: %s is a symlink "
                "(B-47 hardening 2026-04-26)", d)
            return False
    except OSError:
        return False
    # POSIX-only: refuse dirs not owned by us.
    try:
        st = os.stat(d)
        if hasattr(os, "geteuid"):
            if st.st_uid != os.geteuid():
                log.warning(
                    "FALLBACK DIR refused: %s is owned by uid=%d "
                    "(we are uid=%d) — B-47 hardening 2026-04-26",
                    d, st.st_uid, os.geteuid())
                return False
    except OSError:
        return False
    return True


def _resolve_log_dir():
    explicit = os.environ.get("TQ_BRIDGE_LOG_DIR")
    candidates = []
    if explicit:
        candidates.append(explicit)
    if _IS_POSIX:
        candidates.extend([
            os.path.join("/var/log", _DEFAULT_LOG_SUBDIR),
            os.path.join("/tmp", _DEFAULT_LOG_SUBDIR),
        ])
    candidates.extend([
        _windows_runtime_dir("logs"),
        os.path.dirname(os.path.abspath(__file__)),  # historical fallback
    ])
    for d in candidates:
        try:
            # B-47: refuse pre-existing dirs owned by another user or
            # symlinked into. Skipped for the explicit-override case so
            # operators with intentional shared mounts can opt in.
            if d != explicit and not _safe_fallback_dir(d):
                continue
            os.makedirs(d, exist_ok=True)
            # Tighten POSIX perms on dirs we just created (0o700 — only
            # us). makedirs(exist_ok=True) doesn't reapply mode if the
            # dir existed already, which is fine because the safety
            # check above guarantees we own it.
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
            probe = os.path.join(d, ".tq-bridge-write-probe")
            with open(probe, "w") as f:
                f.write("ok")
            os.unlink(probe)
            # B-47: warn loudly when running from /tmp — operators
            # should know sensitive material is in shared temp.
            if d.startswith("/tmp/"):
                log.warning(
                    "BRIDGE LOG DIR fell back to %s — sensitive "
                    "bridge logs land in shared temp. Set "
                    "TQ_BRIDGE_LOG_DIR or ensure /var/log/%s is "
                    "writable.", d, _DEFAULT_LOG_SUBDIR)
            return d
        except Exception:
            continue
    return os.path.dirname(os.path.abspath(__file__))


_log_dir = _resolve_log_dir()
_log_file = os.path.join(_log_dir, "bridge.log")
LOG_DIR = _log_dir
BRIDGE_LOG_FILE = _log_file
BRIDGE_BUSY_FILE = os.path.join(_log_dir, "bridge.busy")
_bridge_busy_lock = threading.Lock()
_bridge_busy_active = {}
_bridge_busy_seq = 0


def _snapshot_previous_bridge_log(path: str) -> None:
    """Preserve the last bridge log before this process appends to it."""
    try:
        if not os.path.exists(path) or os.path.getsize(path) <= 0:
            return
        base = os.path.dirname(path)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        stable = os.path.join(base, "bridge.previous.log")
        stamped = os.path.join(base, f"bridge.previous-{stamp}.log")
        shutil.copy2(path, stable)
        shutil.copy2(path, stamped)
        previous = sorted(
            (
                os.path.join(base, name)
                for name in os.listdir(base)
                if name.startswith("bridge.previous-") and name.endswith(".log")
            ),
            key=lambda p: os.path.getmtime(p),
            reverse=True,
        )
        for old in previous[5:]:
            try:
                os.remove(old)
            except OSError:
                pass
    except Exception as exc:
        try:
            sys.stderr.write(f"WARNING: bridge log snapshot skipped: {exc}\n")
        except Exception:
            pass


class _WindowsSafeRotatingFileHandler(RotatingFileHandler):
    """Rotating file handler that backs off when Windows locks rollover.

    The bridge serves concurrent requests and external UI processes may tail
    the log. On Windows, ``os.rename`` during rollover can fail with
    ``PermissionError`` while another handle is open. The standard handler then
    emits a full logging traceback on every subsequent log call once the file is
    above ``maxBytes``. Back off rollover for a short interval and keep appending
    instead; losing one rotation is better than flooding stderr.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._rollover_blocked_until = 0.0
        self._rollover_warned = False

    def shouldRollover(self, record):
        if self._rollover_blocked_until and time.time() < self._rollover_blocked_until:
            return False
        return super().shouldRollover(record)

    def doRollover(self):
        try:
            super().doRollover()
            self._rollover_warned = False
            self._rollover_blocked_until = 0.0
        except PermissionError as exc:
            self._rollover_blocked_until = time.time() + 60.0
            if not self._rollover_warned:
                self._rollover_warned = True
                try:
                    sys.stderr.write(
                        "WARNING: bridge log rollover deferred because the log "
                        f"file is locked: {exc}\n"
                    )
                except Exception:
                    pass
            if self.stream is None:
                self.stream = self._open()


try:
    _snapshot_previous_bridge_log(_log_file)
    with open(_log_file, "a"):
        pass
    _file_handler = _WindowsSafeRotatingFileHandler(
        _log_file, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    _file_handler.setLevel(logging.DEBUG)
    _file_handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(levelname)-5s] %(name)-28s %(funcName)-20s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    logging.getLogger().addHandler(_file_handler)
    log.info("Persistent log file: %s", _log_file)
except Exception as _e:
    print(f"WARNING: Could not create log file: {_e}", file=sys.stderr)


def _normalize_busy_reason(reason: str) -> str:
    reason = str(reason or "busy").replace("\n", " ").replace("\r", " ").strip()
    return reason[:200] or "busy"


def _write_bridge_busy_locked() -> None:
    if not _bridge_busy_active:
        try:
            os.remove(BRIDGE_BUSY_FILE)
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.debug("bridge busy marker clear failed: %s", exc)
        return
    tmp = f"{BRIDGE_BUSY_FILE}.{os.getpid()}.tmp"
    now = int(time.time())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"active={len(_bridge_busy_active)}\n")
            f.write(f"timestamp={now}\n")
            f.write(f"pid={os.getpid()}\n")
            for token, item in _bridge_busy_active.items():
                f.write(f"reason={token}:{item['reason']}\n")
        os.replace(tmp, BRIDGE_BUSY_FILE)
    except OSError as exc:
        log.debug("bridge busy marker write failed: %s", exc)
        try:
            os.remove(tmp)
        except OSError:
            pass


def mark_bridge_busy(reason: str) -> str:
    """Best-effort marker for watchdog grace during long lifecycle work.

    Returns a token. Pass that token to clear_bridge_busy() when possible.
    Older callers that pass only a reason still decrement one active marker
    for compatibility, but token clears are concurrency-safe.
    """
    global _bridge_busy_seq
    with _bridge_busy_lock:
        _bridge_busy_seq += 1
        token = f"{os.getpid()}:{_bridge_busy_seq}"
        _bridge_busy_active[token] = {
            "reason": _normalize_busy_reason(reason),
            "timestamp": time.time(),
        }
        _write_bridge_busy_locked()
        return token


def clear_bridge_busy(reason: str = "") -> None:
    token_or_reason = str(reason or "")
    with _bridge_busy_lock:
        if token_or_reason in _bridge_busy_active:
            _bridge_busy_active.pop(token_or_reason, None)
        elif _bridge_busy_active:
            # Compatibility with older call sites that cleared using a
            # status reason rather than the token returned by mark().
            for token, item in list(_bridge_busy_active.items()):
                if item.get("reason") == token_or_reason:
                    _bridge_busy_active.pop(token, None)
                    break
            else:
                token = next(iter(_bridge_busy_active))
                _bridge_busy_active.pop(token, None)
        _write_bridge_busy_locked()


def refresh_bridge_busy(reason: str = "") -> None:
    """Refresh the busy marker mtime for an active long-running operation."""
    token_or_reason = str(reason or "")
    with _bridge_busy_lock:
        if token_or_reason and token_or_reason in _bridge_busy_active:
            _bridge_busy_active[token_or_reason]["updated"] = time.time()
        elif token_or_reason and _bridge_busy_active:
            for item in _bridge_busy_active.values():
                if item.get("reason") == token_or_reason:
                    item["updated"] = time.time()
                    break
        elif not _bridge_busy_active:
            return
        _write_bridge_busy_locked()


def clear_bridge_busy_after(reason: str, delay_s: float) -> None:
    try:
        delay = max(0.0, float(delay_s))
    except (TypeError, ValueError):
        delay = 0.0
    if delay <= 0:
        clear_bridge_busy(reason)
        return
    timer = threading.Timer(delay, clear_bridge_busy, args=(reason,))
    timer.daemon = True
    timer.start()

# -- Sequence counter --
_req_seq_val = 0
_req_seq_lock = threading.Lock()

def _next_seq():
    global _req_seq_val
    with _req_seq_lock:
        _req_seq_val += 1
        return _req_seq_val

# -- App Constants --
PORT = int(os.environ.get("BRIDGE_PORT", 9090))


# B-53 (audit 2026-04-26): cached kill-switch reads.
#
# Modules across the bridge read TQ_*_ENABLED env vars on every call
# (per-tool-call middleware, per-step guards, etc). That's a syscall +
# dict lookup per hot-path invocation, but more importantly mid-run
# env toggles cause per-call divergence — a session that started with
# a feature on can mid-run see it disabled, leaving tool dispatches
# inconsistent. Per the audit recommendation, env vars should be read
# at process start; tests get a ``reload_env_flags()`` hook.
_ENV_FLAG_CACHE: "dict[str, bool]" = {}
_ENV_FLAG_LOCK = threading.Lock()


def cached_env_flag(name: str, default: str = "1") -> bool:
    """Return ``os.environ.get(name, default) != "0"`` cached at first
    call. Subsequent calls return the same value until
    ``reload_env_flags()`` is invoked (typically from tests).

    Caller idiom::

        from bridge_common import cached_env_flag
        def _enabled() -> bool:
            return cached_env_flag("TQ_FOO_ENABLED", "1")
    """
    with _ENV_FLAG_LOCK:
        if name in _ENV_FLAG_CACHE:
            return _ENV_FLAG_CACHE[name]
        val = os.environ.get(name, default).strip() != "0"
        _ENV_FLAG_CACHE[name] = val
        return val


def reload_env_flags() -> None:
    """Test-only hook: drop the cache so the next ``cached_env_flag()``
    re-reads from os.environ. Production code should not need this."""
    with _ENV_FLAG_LOCK:
        _ENV_FLAG_CACHE.clear()


# B-19 (audit 2026-04-26): per-endpoint SSE caps.
#
# Long-lived SSE handlers share the bounded HTTP worker pool. One client
# with a few open tabs / a reconnect loop can starve all workers and make
# normal API calls appear to hang. ``shared/service_base.py`` had its own
# cap for the service-log stream; the agent gates / UI events / GPU
# streams did not. This shared helper gives every SSE endpoint the same
# concurrency knob keyed by name.
#
# Env: TQ_SSE_GLOBAL_MAX (total across all SSE endpoints, default 32)
#      TQ_SSE_PER_ENDPOINT_MAX (per-endpoint default, default 8)
#      TQ_SSE_<NAME>_MAX (per-endpoint override, name uppercased)
_SSE_GLOBAL_MAX = int(os.environ.get("TQ_SSE_GLOBAL_MAX", "32"))
_SSE_PER_ENDPOINT_MAX_DEFAULT = int(
    os.environ.get("TQ_SSE_PER_ENDPOINT_MAX", "8"))
_sse_global_count = 0
_sse_per_endpoint_count: "dict[str, int]" = {}
_sse_count_lock = threading.Lock()


def _sse_endpoint_max(name: str) -> int:
    override = os.environ.get(f"TQ_SSE_{name.upper().replace('-', '_')}_MAX")
    if override:
        try:
            return max(1, int(override))
        except ValueError:
            pass
    return _SSE_PER_ENDPOINT_MAX_DEFAULT


class SSESlot:
    """Context manager for one SSE connection slot.

    Usage::

        try:
            with SSESlot("agent-gates") as slot:
                if not slot.acquired:
                    # handler already wrote 503; just return.
                    return
                # ... stream loop ...
        finally:
            ...

    The handler is responsible for sending the 503 response when
    ``acquired`` is False — this class is intentionally transport-
    agnostic so it can wrap any caller's HTTP/Quart/etc. handler.
    """
    def __init__(self, name: str):
        self.name = name
        self.acquired = False
        self.reason = ""

    def __enter__(self):
        global _sse_global_count
        per_max = _sse_endpoint_max(self.name)
        with _sse_count_lock:
            if _sse_global_count >= _SSE_GLOBAL_MAX:
                self.reason = (f"global SSE cap reached "
                               f"({_sse_global_count}/{_SSE_GLOBAL_MAX})")
                return self
            current = _sse_per_endpoint_count.get(self.name, 0)
            if current >= per_max:
                self.reason = (f"endpoint {self.name!r} SSE cap reached "
                               f"({current}/{per_max})")
                return self
            _sse_global_count += 1
            _sse_per_endpoint_count[self.name] = current + 1
            self.acquired = True
        return self

    def __exit__(self, exc_type, exc, tb):
        global _sse_global_count
        if not self.acquired:
            return False
        with _sse_count_lock:
            _sse_global_count = max(0, _sse_global_count - 1)
            _sse_per_endpoint_count[self.name] = max(
                0, _sse_per_endpoint_count.get(self.name, 0) - 1)
        return False


def disabled_response(handler, feature: str, env_var: str, *,
                      status_code: int = 503,
                      extra: "dict | None" = None) -> None:
    """B-33 (audit 2026-04-26): standard "feature disabled" response.

    Old pattern: disabled-feature endpoints returned ``{"ok": True,
    "<thing>": []}`` indistinguishable from "feature on but no data".
    Operators couldn't tell whether the feature was off or simply
    empty.

    New pattern: disabled endpoints return HTTP 503 with a JSON body
    that names the feature and the env var to flip:

        {
          "disabled": true,
          "feature": "j23-benchmarks",
          "env": "TQ_J23_ENABLED",
          "error": "feature 'j23-benchmarks' is disabled"
        }

    Callers can pass ``extra`` to merge additional fields (e.g. a list
    of currently-loaded backends so the client still gets useful info
    even when the dispatcher is off).
    """
    body = {
        "disabled": True,
        "feature": feature,
        "env": env_var,
        "error": f"feature {feature!r} is disabled (set {env_var}=1 to enable)",
    }
    if extra:
        body.update(extra)
    try:
        handler._json(body, status_code)
    except Exception:
        # Fall back to a minimal response if the handler shim breaks.
        try:
            import json as _json
            payload = _json.dumps(body).encode()
            handler.send_response(status_code)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(payload)))
            try:
                handler._send_cors()
            except Exception:
                pass
            handler.end_headers()
            handler.wfile.write(payload)
        except Exception:
            pass


def disable_handler_socket_timeout(handler) -> None:
    """Lift the per-handler slowloris socket timeout for streaming responses.

    ``BridgeHandler.timeout`` (TQ_HTTP_SOCKET_TIMEOUT, default 30s) is set on
    the underlying socket via ``StreamRequestHandler.setup``. That bounds
    request-line and header parsing — the right scope for slowloris defense
    — but it also caps every later ``wfile.write`` and the connection
    lifetime in some kernel/NAT paths. Long-lived SSE responses then die
    silently at exactly the timeout, fooling EventSource into a reconnect
    loop. Call this once after parsing finishes to remove the cap for the
    response phase. No-op when ``handler.connection`` is missing (unit-test
    mocks) or settimeout raises.
    """
    conn = getattr(handler, "connection", None)
    if conn is None:
        return
    try:
        conn.settimeout(None)
    except (AttributeError, OSError):
        pass


def sse_send_503(handler, slot: "SSESlot") -> None:
    """Helper to send the standard 503 response when an SSESlot is
    refused. Decoupled so callers can do CORS / custom-body work
    around it if they need to."""
    try:
        handler.send_response(503)
        handler.send_header("Content-Type", "application/json")
        try:
            handler._send_cors()
        except Exception:
            pass
        handler.end_headers()
        body = (b'{"error":"SSE connection cap reached","reason":'
                + ('"' + (slot.reason or "cap reached") + '"').encode()
                + b'}')
        handler.wfile.write(body)
    except Exception:
        # Client may have already disconnected; nothing useful to do.
        pass


def _derive_distro():
    """Derive the WSL distro name from app.json["name"] using the same
    algorithm as src/main.c:make_distro_name() — prepend 'linbox-' to the
    sanitized app name (keep [A-Za-z0-9_-], space→_, drop everything else).

    Falls back to the historical hardcoded name if app.json is missing or
    malformed. Override via TQ_DISTRO env var for edge cases (e.g. the
    operator renamed the WSL distro manually).
    """
    override = os.environ.get("TQ_DISTRO", "").strip()
    if override:
        return override
    try:
        import json as _json
        app_json_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.json")
        with open(app_json_path, "r", encoding="utf-8") as f:
            name = (_json.load(f).get("name") or "").strip()
        safe = []
        for ch in name:
            if ch.isalnum() or ch in "-_":
                safe.append(ch)
            elif ch == " ":
                safe.append("_")
        safe_name = "".join(safe) or "app"
        return f"linbox-{safe_name}"
    except Exception:
        return "linbox-TQ_Server"


DISTRO = _derive_distro()
MODELS_DIR = os.environ.get("TQ_MODELS", "/opt/models")
APP_CACHE_DIR = os.environ.get(
    "TQ_APP_CACHE_DIR",
    "/var/cache/tq-bridge",
)
# Phase 8.1: wsl_exec output cap env-backed. 10 MiB default catches
# model-listing scans without buffering everything into RAM.
MAX_EXEC_OUTPUT = int(os.environ.get(
    "TQ_WSL_EXEC_MAX_OUTPUT", str(10 * 1024 * 1024)))
# (Phase 14.5: move MEMORY_DIR to a Linux-native path when available.
# The previous path was the repo root on the Windows NTFS mount
# (/mnt/e/linux/template/app/apps/TQ_Server/memory/agent_memory.db).
# WSL mounts NTFS via the 9P protocol, which does not honour SQLite's
# WAL + shared-memory + advisory-locking requirements. Observed symptoms:
#   - b-tree page corruption ("2nd reference to page N" on
#     ``PRAGMA integrity_check``)
#   - ``OperationalError: disk I/O error`` on open
# Linux-native ext4 under WSL has the POSIX semantics SQLite needs.
#
# Precedence of memory dir location (first writable path wins):
#   1. $TQ_BRIDGE_MEMORY_DIR (explicit operator override)
#   2. /var/lib/tq-bridge/memory/ (preferred on Linux/WSL when writable)
#   3. /tmp/tq-bridge/memory/ (WSL fallback — survives bridge restart,
#      wiped on VM reset)
#   4. Repo root /memory/ (historical; NTFS mount — last resort, may corrupt)
# NLP_MODELS_DIR stays under MEMORY_DIR so the ONNX tokenizer+NER+NLI
# caches live alongside the agent DB.
_MEMORY_SUBDIR = "memory"


def _resolve_memory_dir():
    explicit = os.environ.get("TQ_BRIDGE_MEMORY_DIR")
    candidates = []
    if explicit:
        candidates.append(explicit)
    if _IS_POSIX:
        candidates.extend([
            os.path.join("/var/lib/tq-bridge", _MEMORY_SUBDIR),
            os.path.join("/tmp/tq-bridge", _MEMORY_SUBDIR),
        ])
    candidates.extend([
        _windows_runtime_dir(_MEMORY_SUBDIR),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory"),
    ])
    for d in candidates:
        try:
            # B-47 (audit 2026-04-26): refuse pre-existing dirs not owned
            # by us / symlinked. The memory DB carries persistent agent
            # state including KB chunks and session messages; a hostile
            # /tmp/tq-bridge dir created by another user could host a
            # symlink to their own dir and capture our writes.
            if d != explicit and not _safe_fallback_dir(d):
                continue
            os.makedirs(d, exist_ok=True)
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
            probe = os.path.join(d, ".tq-memdir-write-probe")
            with open(probe, "w") as f:
                f.write("ok")
            os.unlink(probe)
            if d.startswith("/tmp/"):
                log.warning(
                    "BRIDGE MEMORY DIR fell back to %s — agent memory "
                    "DB lands in shared temp. Set "
                    "TQ_BRIDGE_MEMORY_DIR or ensure /var/lib/tq-bridge "
                    "is writable.", d)
            return d
        except Exception:
            continue
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory")


MEMORY_DIR = _resolve_memory_dir()
NLP_MODELS_DIR = os.path.join(MEMORY_DIR, "models")

# -- /opt/models lives natively inside the distro by default --
# Default (fast): /opt/models is a real ext4 directory inside the WSL distro.
# No Windows 9P bridge, no parent-template assumptions. Model I/O runs at
# native ext4 speed. The models are destroyed by distro removal or
# vhdx corruption — keep a copy elsewhere (LL STUDIO library, HF cache,
# a Windows-side mirror) if you want wipe-survival.
#
# Opt-in bridged mode: set TQ_MODELS_HOST=<Windows_path> and the bridge will
# (re)create /opt/models as a symlink to that host path on startup. This is
# the pre-2026-04-15 behavior. Slow (9P) but wipe-survivable.
_target_models_host = os.environ.get("TQ_MODELS_HOST", "")

def _fix_models_symlink():
    """Bridged mode only — symlink /opt/models to a Windows-side host path.
    Native mode (TQ_MODELS_HOST unset) is a no-op: /opt/models is expected
    to already exist as a native ext4 directory."""
    if not _target_models_host:
        return  # native mode — /opt/models is managed by setup.sh / user
    target = os.path.realpath(_target_models_host)
    if not os.path.isdir(target):
        log.warning("TQ_MODELS_HOST=%s does not exist; leaving %s alone",
                    _target_models_host, MODELS_DIR)
        return
    try:
        current = os.readlink(MODELS_DIR) if os.path.islink(MODELS_DIR) else None
    except OSError:
        current = None
    if current == target:
        return
    try:
        if os.path.islink(MODELS_DIR) or os.path.exists(MODELS_DIR):
            if os.path.islink(MODELS_DIR):
                os.unlink(MODELS_DIR)
            elif os.path.isdir(MODELS_DIR) and not os.listdir(MODELS_DIR):
                os.rmdir(MODELS_DIR)
            else:
                log.warning("%s exists and is not empty; leaving alone", MODELS_DIR)
                return
        os.makedirs(os.path.dirname(MODELS_DIR), exist_ok=True)
        os.symlink(target, MODELS_DIR)
        log.info("Bridged symlink: %s -> %s", MODELS_DIR, target)
    except OSError:
        try:
            subprocess.run(["sudo", "-n", "rm", "-f", MODELS_DIR], capture_output=True, timeout=5)
            subprocess.run(
                ["sudo", "-n", "ln", "-sf", target, MODELS_DIR],
                capture_output=True, timeout=5)
            if os.path.islink(MODELS_DIR):
                log.info("Bridged symlink (sudo): %s -> %s", MODELS_DIR, target)
        except Exception as _e:
            log.warning("Could not create %s symlink: %s", MODELS_DIR, _e)

# Call _fix_models_symlink() from bridge.py's __main__ bootstrap, not at import.
# Importing bridge_common must not mutate /opt/models — otherwise every test or
# subprocess (pytest collector, `python -c 'import bridge_common'`) races with
# any in-flight setup.sh and can unlink the models tree.

# -- WSL Detection --
def _check_wsl():
    try:
        with open('/proc/version') as f:
            return 'microsoft' in f.read().lower()
    except (OSError, IOError):
        return False

IN_WSL = _check_wsl()
CURRENT_WSL_DISTRO = os.environ.get("WSL_DISTRO_NAME", "").strip()
IN_TARGET_WSL = IN_WSL and (not CURRENT_WSL_DISTRO or CURRENT_WSL_DISTRO == DISTRO)


def _wsl_launcher() -> str:
    if sys.platform == "win32":
        return "wsl"
    for candidate in (
        "/mnt/c/Windows/System32/wsl.exe",
        "/mnt/c/Windows/Sysnative/wsl.exe",
        "wsl.exe",
    ):
        if os.path.isabs(candidate):
            if os.path.exists(candidate):
                return candidate
        else:
            return candidate
    return "wsl.exe"

# -- Paths --
_script_dir = os.path.dirname(os.path.abspath(__file__))
UI_FILE = os.path.join(_script_dir, "ui.html")


# -- WSL exec circuit breaker --
#
# When the Windows-hosted bridge sees WSL stop responding, continuing to
# launch metadata/helper commands can create a backlog of wsl.exe clients
# and make recovery worse. Keep this scoped to short helper execs; service
# loads still use the normal lifecycle/stall guards.
_WSL_TIMEOUT_CIRCUIT_LOCK = threading.Lock()
_WSL_TIMEOUT_CIRCUIT = {"count": 0, "open_until": 0.0}
_WSL_CIRCUIT_SKIP_LOG = {"last": 0.0, "count": 0}


def _wsl_timeout_circuit_threshold() -> int:
    try:
        return max(1, int(os.environ.get("TQ_WSL_TIMEOUT_CIRCUIT_THRESHOLD", "1")))
    except ValueError:
        return 1


def _wsl_timeout_circuit_cooldown_s() -> float:
    try:
        return max(0.0, float(os.environ.get("TQ_WSL_TIMEOUT_CIRCUIT_COOLDOWN_S", "120")))
    except ValueError:
        return 120.0


def _wsl_circuit_open_reason() -> str:
    if IN_TARGET_WSL:
        return ""
    with _WSL_TIMEOUT_CIRCUIT_LOCK:
        now = time.monotonic()
        open_until = float(_WSL_TIMEOUT_CIRCUIT.get("open_until") or 0.0)
        if open_until > now:
            return f"wsl timeout circuit open for {int(open_until - now)}s"
        if open_until:
            _WSL_TIMEOUT_CIRCUIT["open_until"] = 0.0
        return ""


def _record_wsl_exec_completion(label: str) -> None:
    if label != "WSL" or IN_TARGET_WSL:
        return
    with _WSL_TIMEOUT_CIRCUIT_LOCK:
        _WSL_TIMEOUT_CIRCUIT["count"] = 0
        _WSL_TIMEOUT_CIRCUIT["open_until"] = 0.0


def reset_wsl_timeout_circuit() -> None:
    """Force the WSL-timeout circuit breaker back to closed.

    The circuit is module-global state (threshold defaults to 1, so a single
    WSL timeout opens it for ~120s). Tests use this to stop a circuit tripped
    by one test's WSL call from leaking into the next test/file — otherwise
    later fleet CUDA-preflights fail with "wsl timeout circuit open" purely
    from cross-test contamination (AR-2 test isolation).
    """
    with _WSL_TIMEOUT_CIRCUIT_LOCK:
        _WSL_TIMEOUT_CIRCUIT["count"] = 0
        _WSL_TIMEOUT_CIRCUIT["open_until"] = 0.0


def _record_wsl_exec_timeout(label: str) -> None:
    if label != "WSL" or IN_TARGET_WSL:
        return
    with _WSL_TIMEOUT_CIRCUIT_LOCK:
        count = int(_WSL_TIMEOUT_CIRCUIT.get("count") or 0) + 1
        _WSL_TIMEOUT_CIRCUIT["count"] = count
        if count >= _wsl_timeout_circuit_threshold():
            cooldown = _wsl_timeout_circuit_cooldown_s()
            _WSL_TIMEOUT_CIRCUIT["open_until"] = time.monotonic() + cooldown
            log.error(
                "WSL timeout circuit opened for %.0fs after %d timeout(s)",
                cooldown,
                count,
            )


def _log_wsl_circuit_skip(kind: str, preview: str) -> None:
    with _WSL_TIMEOUT_CIRCUIT_LOCK:
        now_mono = time.monotonic()
        skipped = int(_WSL_CIRCUIT_SKIP_LOG.get("count") or 0) + 1
        last = float(_WSL_CIRCUIT_SKIP_LOG.get("last") or 0.0)
        if now_mono - last >= 15.0:
            log.warning(
                "WSL CIRCUIT OPEN: skipped %d helper call(s); latest %s=%s",
                skipped,
                kind,
                preview[:200],
            )
            _WSL_CIRCUIT_SKIP_LOG["last"] = now_mono
            _WSL_CIRCUIT_SKIP_LOG["count"] = 0
        else:
            _WSL_CIRCUIT_SKIP_LOG["count"] = skipped


def _drop_timed_out_wsl_client(proc) -> None:
    """Return quickly after a Windows-hosted wsl.exe helper timeout.

    When WSL is wedged, process-tree teardown can take far longer than
    the helper timeout itself. For short metadata helpers the safer
    behavior is to open the circuit, kill the Windows client process,
    and let later calls fail fast until the cooldown expires.
    """
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=0.25)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass


# -- Unified exec implementation --
def _exec_impl(cmd_list, label, cmd_preview, timeout, quiet_nonzero=False):
    """Run a subprocess with timeout, output capping, and logging.
    Shared implementation for both local_exec and wsl_exec.

    quiet_nonzero: when True, demote the non-zero-rc log from WARNING
    to DEBUG. Used by polling/health-check callers where non-zero is
    expected (e.g. curl returning 22 while a service is still coming up,
    fuser returning non-zero when nothing to kill, test commands). The
    WARNING level is reserved for genuinely surprising failures."""
    t0 = time.perf_counter()
    log.debug("%s timeout=%ss cmd=%s", label, timeout, cmd_preview[:200])
    popen_kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
    }
    if sys.platform != "win32" and hasattr(os, "setsid"):
        # _force_kill uses process-group termination on POSIX. Give every
        # short-lived exec its own group so a timed-out metadata/helper
        # subprocess cannot take the bridge down with it.
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd_list, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        _record_wsl_exec_completion(label)
        stdout, stderr = stdout.strip(), stderr.strip()
        if len(stdout) > MAX_EXEC_OUTPUT:
            stdout = stdout[:MAX_EXEC_OUTPUT] + "\n...[truncated]"
        if len(stderr) > MAX_EXEC_OUTPUT:
            stderr = stderr[:MAX_EXEC_OUTPUT] + "\n...[truncated]"
        elapsed = (time.perf_counter() - t0) * 1000
        log.debug("%s DONE [%.0fms] rc=%d stdout=%d bytes stderr=%d bytes",
                  label, elapsed, proc.returncode, len(stdout), len(stderr))
        if proc.returncode != 0:
            level = logging.DEBUG if quiet_nonzero else logging.WARNING
            log.log(level, "%s NON-ZERO rc=%d stderr=%s", label, proc.returncode, stderr[:500])
        elif stderr:
            log.debug("%s STDERR (rc=0): %s", label, stderr[:300])
        return stdout, stderr, proc.returncode
    except subprocess.TimeoutExpired:
        _record_wsl_exec_timeout(label)
        if label == "WSL" and sys.platform == "win32" and not IN_WSL:
            _drop_timed_out_wsl_client(proc)
        else:
            _force_kill(proc)
        elapsed = (time.perf_counter() - t0) * 1000
        log.error("%s TIMEOUT after %.0fms cmd=%s", label, elapsed, cmd_preview[:200])
        return "", "timeout", -1
    except Exception as e:
        if label == "WSL" and sys.platform == "win32" and not IN_WSL:
            _drop_timed_out_wsl_client(proc)
        else:
            _force_kill(proc)
        elapsed = (time.perf_counter() - t0) * 1000
        log.error("%s EXCEPTION after %.0fms: %s\n%s", label, elapsed, e, traceback.format_exc())
        return "", str(e), -1


_PKILL_TIMEOUT = float(os.environ.get("TQ_PKILL_TIMEOUT", "5.0"))


def _force_kill(proc):
    """Kill a subprocess and reap it to prevent zombies.

    Tier 6b (T6b-1): routes through ``terminate_process_tree`` so a
    ``wsl_exec`` child that spawned grandchildren (curl, python,
    multiprocessing workers) doesn't leave them hanging. On POSIX
    this uses ``os.killpg`` against the session group; on Windows
    it falls back to ``proc.kill()`` with an optional ``wsl_marker``
    hook that current call-sites don't pass but future adopters can.

    Post-audit H-1: timeout is ``TQ_PKILL_TIMEOUT``-tunable so the
    shutdown fan-out in ``kill_all_services`` can cap aggregate
    time. Default 5 s matches the previous hardcoded value.
    """
    from shared.process_control import terminate_process_tree
    ok = terminate_process_tree(proc, timeout=_PKILL_TIMEOUT)
    if not ok:
        log.warning("ZOMBIE: pid=%s could not be reaped after kill+wait",
                    getattr(proc, "pid", "?"))


def wsl_exec(cmd, timeout=10, quiet_nonzero=False):
    """Run a command -- directly if in WSL, via wsl.exe if on Windows.

    quiet_nonzero: when True, non-zero exit codes are logged at DEBUG
    instead of WARNING. Polling/health-check callers should set this
    so the log isn't flooded with "curl rc=22" / "test rc=1" noise
    during normal operation.

    WARNING: cmd is passed directly to bash -c. Callers MUST ensure
    the string is safe (no unsanitized user input). Prefer
    ``wsl_exec_args`` below when your arguments are list-shaped —
    it never invokes a shell and removes the quoting burden entirely.
    """
    if not cmd or len(cmd) > 32768:
        return "", "command too long or empty", -1
    if IN_TARGET_WSL:
        return _exec_impl(["bash", "-c", cmd], "EXEC", cmd, timeout, quiet_nonzero)
    blocked = _wsl_circuit_open_reason()
    if blocked:
        _log_wsl_circuit_skip("cmd", cmd)
        return "", blocked, -1
    return _exec_impl(
        [_wsl_launcher(), "-d", DISTRO, "--", "bash", "-c", cmd],
        "WSL", cmd, timeout, quiet_nonzero
    )


def wsl_exec_args(argv, timeout=10, quiet_nonzero=False):
    """List-shaped sibling of ``wsl_exec`` — runs ``argv`` directly without
    a shell. No ``bash -c`` wrapper, so no quoting discipline required.

    Phase 5.4 helper. Callers that compose commands from pieces should
    prefer this over ``wsl_exec`` with manual shlex.quote — one fewer
    place to get it wrong.

    On Windows (bridge process), dispatches via ``wsl -d DISTRO -e
    <argv...>`` which tells WSL to exec the program directly rather than
    through a login shell.
    """
    if not argv or not isinstance(argv, (list, tuple)):
        return "", "argv must be a non-empty list", -1
    if any(not isinstance(a, str) for a in argv):
        return "", "argv elements must be strings", -1
    label = " ".join(argv)[:200]
    if IN_WSL and IN_TARGET_WSL:
        return _exec_impl(list(argv), "EXEC", label, timeout, quiet_nonzero)
    blocked = _wsl_circuit_open_reason()
    if blocked:
        _log_wsl_circuit_skip("argv", label)
        return "", blocked, -1
    return _exec_impl(
        ["wsl" if not IN_WSL else _wsl_launcher(),
         "-d", DISTRO, "-e", *argv],
        "WSL", label, timeout, quiet_nonzero,
    )


_ENGINE_CONNECT_HOST_CACHE = {"host": "", "ts": 0.0}


def engine_connect_host(ttl_s=30.0) -> str:
    """Host the bridge should use to reach local WSL engine ports.

    Windows-hosted bridge processes cannot always reach WSL services through
    localhost forwarding. When outside WSL, prefer the target distro's current
    private IP. Operators can override with TQ_ENGINE_CONNECT_HOST.
    """
    explicit = os.environ.get("TQ_ENGINE_CONNECT_HOST", "").strip()
    if explicit:
        return explicit
    if IN_TARGET_WSL or sys.platform != "win32":
        return "127.0.0.1"
    now = time.monotonic()
    cached = _ENGINE_CONNECT_HOST_CACHE.get("host") or ""
    ts = float(_ENGINE_CONNECT_HOST_CACHE.get("ts") or 0.0)
    if cached and now - ts <= ttl_s:
        return cached
    out, err, rc = wsl_exec("hostname -I", timeout=3, quiet_nonzero=True)
    host = ""
    if rc == 0:
        host = next((part for part in str(out or "").split() if part.strip()), "")
    if not host:
        log.warning(
            "Could not resolve WSL engine connect host for distro %s: %s",
            DISTRO,
            err or "empty hostname -I output",
        )
        return "127.0.0.1"
    _ENGINE_CONNECT_HOST_CACHE["host"] = host
    _ENGINE_CONNECT_HOST_CACHE["ts"] = now
    return host


def engine_base_url(port: int | str, path: str = "") -> str:
    suffix = str(path or "")
    if suffix and not suffix.startswith("/"):
        suffix = "/" + suffix
    return f"http://{engine_connect_host()}:{int(port)}{suffix}"


def wsl_popen(cmd, task_marker=None, **kwargs):
    """Spawn a long-running command via Popen -- directly if in WSL, via wsl.exe if on Windows.

    Returns a subprocess.Popen object. Callers manage the process lifecycle.
    kwargs are passed through to subprocess.Popen (e.g., stdout, stderr, text, bufsize).

    Every service is launched in its OWN session (start_new_session=True) so
    ServiceManager.stop() can use os.killpg() to atomically kill the wrapper
    bash, the engine python, and every multiprocessing child (vLLM's
    EngineCore, llama.cpp worker threads, etc.) with a single SIGKILL.
    Without this, vLLM's V1 engine spawns detached children that survive a
    terminate() of the wrapper and hold CUDA memory indefinitely.

    BH-01/FL-01: on the Windows-hosted deployment ``proc`` is the ``wsl.exe``
    wrapper and there is no POSIX process group to killpg, so a detached
    CUDA-holding grandchild that left the wrapper's session leaks VRAM. When
    ``task_marker`` is supplied we ``export TQ_TASK_ID=<marker>`` into the
    WSL-side environment BEFORE running the command, so the engine and every
    fork carry the marker in ``/proc/<pid>/environ``.
    ``shared.process_control.terminate_process_tree(proc, wsl_marker=marker,
    distro=DISTRO)`` then reaps the whole tree from outside the wrapper.

    WARNING: cmd is passed directly to bash -c. Callers MUST ensure
    the string is safe (no unsanitized user input).
    """
    kwargs.setdefault("start_new_session", True)
    # BH-01/FL-01: prefix an exported marker so descendants inherit it. The
    # marker is validated to a safe token so this can never inject shell.
    if task_marker:
        import re as _re
        if not _re.fullmatch(r"[A-Za-z0-9_]{1,128}", str(task_marker)):
            raise ValueError(f"unsafe task_marker: {task_marker!r}")
        cmd = f"export TQ_TASK_ID={task_marker}; {cmd}"
    if IN_TARGET_WSL:
        full_cmd = ["bash", "-c", cmd]
    else:
        blocked = _wsl_circuit_open_reason()
        if blocked:
            if os.environ.get("TQ_WSL_POPEN_IGNORE_TIMEOUT_CIRCUIT", "1").strip().lower() in {
                "1", "true", "yes", "on",
            }:
                log.warning(
                    "WSL CIRCUIT OPEN but allowing explicit long-running spawn: %s",
                    blocked,
                )
            else:
                _log_wsl_circuit_skip("popen", cmd)
                raise RuntimeError(blocked)
        full_cmd = [_wsl_launcher(), "-d", DISTRO, "--", "bash", "-c", cmd]
    return subprocess.Popen(full_cmd, **kwargs)


# -- App-owned cache containment -----------------------------------------
#
# Keep third-party runtime/download caches under one bridge-owned Linux path
# instead of letting Hugging Face, Torch, Triton, vLLM, and tempfile scatter
# state through ~/.cache and /tmp. The env prefix is injected into model
# subprocesses and hub download helpers; direct operators can still opt out
# with TQ_APP_CACHE_CONTAINMENT=0 or move the root with TQ_APP_CACHE_DIR.

_APP_CACHE_OFF_VALUES = {"0", "false", "no", "off"}


def app_cache_containment_enabled() -> bool:
    return os.environ.get(
        "TQ_APP_CACHE_CONTAINMENT", "1"
    ).strip().lower() not in _APP_CACHE_OFF_VALUES


def app_cache_path(*parts: str) -> str:
    base = os.environ.get("TQ_APP_CACHE_DIR", APP_CACHE_DIR).rstrip("/")
    clean = [str(p).strip("/") for p in parts if str(p)]
    return posixpath.join(base, *clean) if clean else base


def app_cache_dirs() -> list[str]:
    return [
        app_cache_path(),
        app_cache_path("tmp"),
        app_cache_path("xdg"),
        app_cache_path("huggingface"),
        app_cache_path("huggingface", "hub"),
        app_cache_path("transformers"),
        app_cache_path("torch"),
        app_cache_path("vllm"),
        app_cache_path("vllm", "assets"),
        app_cache_path("vllm", "torch_compile_cache"),
        app_cache_path("vllm", "torchinductor"),
        app_cache_path("vllm", "triton"),
    ]


def app_cache_env() -> dict[str, str]:
    if not app_cache_containment_enabled():
        return {}
    hf_home = app_cache_path("huggingface")
    hf_hub = app_cache_path("huggingface", "hub")
    vllm_root = app_cache_path("vllm")
    return {
        "TQ_APP_CACHE_DIR": app_cache_path(),
        "TQ_RUNTIME_TMPDIR": app_cache_path("tmp"),
        "TMPDIR": app_cache_path("tmp"),
        "XDG_CACHE_HOME": app_cache_path("xdg"),
        "HF_HOME": hf_home,
        "HF_HUB_CACHE": hf_hub,
        "HUGGINGFACE_HUB_CACHE": hf_hub,
        "TRANSFORMERS_CACHE": app_cache_path("transformers"),
        "TORCH_HOME": app_cache_path("torch"),
        "VLLM_CACHE_ROOT": vllm_root,
        "VLLM_ASSETS_CACHE": app_cache_path("vllm", "assets"),
        "TORCHINDUCTOR_CACHE_DIR": app_cache_path("vllm", "torchinductor"),
        "TRITON_CACHE_DIR": app_cache_path("vllm", "triton"),
    }


def app_cache_env_shell() -> str:
    env = app_cache_env()
    if not env:
        return ""
    return " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())


def app_cache_export_shell() -> str:
    env = app_cache_env()
    if not env:
        return ""
    mkdirs = " ".join(shlex.quote(d) for d in app_cache_dirs())
    exports = " ".join(f"export {k}={shlex.quote(v)};" for k, v in env.items())
    return f"mkdir -p {mkdirs}; {exports} "


def ensure_app_cache_dirs(timeout: float = 5) -> bool:
    if not app_cache_containment_enabled():
        return True
    dirs = app_cache_dirs()
    if IN_TARGET_WSL:
        try:
            for d in dirs:
                os.makedirs(d, exist_ok=True)
            return True
        except OSError as e:
            log.warning("APP CACHE mkdir failed under %s: %s", app_cache_path(), e)
            return False
    cmd = "mkdir -p " + " ".join(shlex.quote(d) for d in dirs)
    _out, err, rc = wsl_exec(cmd, timeout=timeout, quiet_nonzero=True)
    if rc != 0:
        log.warning("APP CACHE mkdir failed rc=%s: %s", rc, err)
        return False
    return True


# -- GPU detection with caching --
_gpu_cache = {"data": [], "time": 0}
_gpu_lock = threading.Lock()
# Phase 8.1: nvidia-smi cache TTL env-backed. The default matches the UI's
# light GPU poll cadence so cold-load windows do not spawn nvidia-smi on every
# visible refresh; the preflight path still passes fresh=True to bypass.
# Env: TQ_GPU_CACHE_TTL.
_GPU_CACHE_TTL = float(os.environ.get("TQ_GPU_CACHE_TTL", "30.0"))
_GPU_FAILURE_TTL = float(os.environ.get("TQ_GPU_CACHE_FAILURE_TTL", "30.0"))
_GPU_QUERY_TIMEOUT = float(os.environ.get("TQ_GPU_QUERY_TIMEOUT", "5.0"))

def _host_gpu_probes_disabled():
    return os.environ.get("TQ_DISABLE_HOST_GPU_PROBES", "").strip().lower() in {
        "1", "true", "yes", "on",
    }

def _static_gpus_from_env():
    raw = os.environ.get("TQ_STATIC_GPUS_JSON", "").strip()
    if raw:
        try:
            import json as _json
            parsed = _json.loads(raw)
            if isinstance(parsed, list):
                return parsed
        except Exception as exc:  # noqa: BLE001 - diagnostics only
            log.debug("TQ_STATIC_GPUS_JSON parse failed: %s", exc)
    ids = [
        item.strip()
        for item in os.environ.get("TQ_STATIC_GPU_IDS", "").split(",")
        if item.strip()
    ]
    if ids:
        gpus = []
        for item in ids:
            try:
                gid = int(item)
            except ValueError:
                continue
            gpus.append({
                "id": gid,
                "name": f"GPU {gid}",
                "vram_total": 0,
                "vram_used": 0,
                "temp": 0,
            })
        return gpus
    return []

def detect_gpus(fresh=False):
    """Detect NVIDIA GPUs via nvidia-smi. Cached unless fresh=True.

    Callers on the fleet preflight path (where stale VRAM causes false
    "not enough free memory" errors right after a service was killed)
    should pass fresh=True to bypass the cache and query nvidia-smi now.

    The lock is NOT held during the subprocess call to avoid blocking all
    GPU-aware operations for up to 5 seconds when nvidia-smi is slow.
    """
    if _host_gpu_probes_disabled():
        static = _static_gpus_from_env()
        if static:
            with _gpu_lock:
                _gpu_cache["data"] = static
                _gpu_cache["time"] = time.monotonic()
                _gpu_cache["_loading"] = False
            return list(static)
        with _gpu_lock:
            return list(_gpu_cache["data"]) if _gpu_cache["data"] else []
    # Fast path: return cached data under lock
    with _gpu_lock:
        now = time.monotonic()
        if _gpu_cache.get("fail_until", 0) > now:
            return list(_gpu_cache["data"])
        if not fresh and _gpu_cache["data"] and (now - _gpu_cache["time"]) < _GPU_CACHE_TTL:
            return list(_gpu_cache["data"])
        # Mark as loading to prevent thundering herd — other callers will
        # see the stale cache and return it rather than all spawning nvidia-smi.
        if _gpu_cache.get("_loading"):
            return list(_gpu_cache["data"]) if _gpu_cache["data"] else []
        _gpu_cache["_loading"] = True

    # Run subprocess WITHOUT lock held
    t0 = time.perf_counter()
    try:
        proc = subprocess.Popen(
            ["nvidia-smi", "--query-gpu=index,name,memory.total,memory.used,temperature.gpu",
             "--format=csv,noheader,nounits"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=_GPU_QUERY_TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except Exception:
                pass
            elapsed = (time.perf_counter() - t0) * 1000
            log.warning("GPU DETECT [%.0fms] timed out; returning cached data", elapsed)
            with _gpu_lock:
                _gpu_cache["fail_until"] = time.monotonic() + _GPU_FAILURE_TTL
                _gpu_cache["_loading"] = False
                return list(_gpu_cache["data"])

        elapsed = (time.perf_counter() - t0) * 1000
        if proc.returncode != 0:
            log.warning("GPU DETECT [%.0fms] nvidia-smi rc=%s stderr=%s",
                        elapsed, proc.returncode, (stderr or "")[:300])
            with _gpu_lock:
                _gpu_cache["fail_until"] = time.monotonic() + _GPU_FAILURE_TTL
                _gpu_cache["_loading"] = False
                return list(_gpu_cache["data"])
        gpus = []
        for line in stdout.strip().split("\n"):
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 5:
                try:
                    gpus.append({
                        "id": int(parts[0]),
                        "name": parts[1],
                        "vram_total": int(parts[2]),
                        "vram_used": int(parts[3]),
                        "temp": int(parts[4]),
                    })
                except (ValueError, IndexError):
                    continue
        log.debug("GPU DETECT [%.0fms] found %d GPU(s)", elapsed, len(gpus))
        with _gpu_lock:
            _gpu_cache["data"] = gpus
            _gpu_cache["time"] = time.monotonic()
            _gpu_cache["_loading"] = False
        return gpus
    except Exception as e:
        elapsed = (time.perf_counter() - t0) * 1000
        log.error("GPU DETECT [%.0fms] failed: %s", elapsed, e)
        with _gpu_lock:
            _gpu_cache["fail_until"] = time.monotonic() + _GPU_FAILURE_TTL
            _gpu_cache["_loading"] = False
            return list(_gpu_cache["data"]) if _gpu_cache["data"] else []


def download_model_file(url, dest, label="FILE", timeout=300, max_retries=3,
                        sha256=None):
    """Download a file with progress logging, resume support, retry, and atomic rename.
    Used by agent_nlp for downloading NER/NLI models.

    MR-03: an ONNX model is an executable computation graph loaded in-process,
    so an unverified download (third-party host or MITM) is a supply-chain
    risk. When ``sha256`` is provided the completed file is verified against it
    and a mismatch fails closed (the file is deleted and the call raises). The
    Content-Length is always validated against the bytes written so a
    truncated / corrupt-resume download can't load silently. The computed
    SHA-256 is logged on every download so operators can pin a hash.
    """
    import urllib.request as _urllib_req
    log.info("%s downloading %s -> %s", label, url.split("/")[-1], os.path.basename(dest))
    tmp = dest + ".tmp"
    last_err = None
    for attempt in range(1, max_retries + 1):
        try:
            existing_bytes = 0
            if os.path.exists(tmp):
                existing_bytes = os.path.getsize(tmp)
                log.info("%s resuming from %d bytes (attempt %d/%d)", label, existing_bytes, attempt, max_retries)
            headers = {"User-Agent": "TQ-Server/1.0"}
            if existing_bytes > 0:
                headers["Range"] = f"bytes={existing_bytes}-"
            req = _urllib_req.Request(url, headers=headers)
            with _urllib_req.urlopen(req, timeout=timeout) as resp:
                if resp.status == 206 and existing_bytes > 0:
                    total = existing_bytes + int(resp.headers.get("Content-Length", 0))
                    downloaded = existing_bytes
                    mode = "ab"
                else:
                    total = int(resp.headers.get("Content-Length", 0))
                    downloaded = 0
                    mode = "wb"
                last_pct = -1
                with open(tmp, mode) as f:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = int(downloaded * 100 / total)
                            if pct >= last_pct + 10:
                                log.info("%s download %d%% (%dKB / %dKB)",
                                         label, pct, downloaded // 1024, total // 1024)
                                last_pct = pct
            # MR-03: validate size (catches truncation / bad resume) BEFORE
            # promoting the temp file.
            if total > 0:
                actual_bytes = os.path.getsize(tmp)
                if actual_bytes != total:
                    raise IOError(
                        f"{label} size mismatch: got {actual_bytes} bytes, "
                        f"expected {total} (truncated/corrupt download)")
            # MR-03: integrity verification. Always compute the digest (so it
            # can be logged + pinned); fail closed on an explicit mismatch.
            import hashlib as _hashlib
            _h = _hashlib.sha256()
            with open(tmp, "rb") as _vf:
                for _blk in iter(lambda: _vf.read(1024 * 256), b""):
                    _h.update(_blk)
            digest = _h.hexdigest()
            if sha256:
                if digest.lower() != str(sha256).strip().lower():
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    raise IOError(
                        f"{label} SHA-256 mismatch: expected {sha256}, got "
                        f"{digest} — refusing to install (possible MITM / "
                        "upstream compromise)")
                log.info("%s sha256 verified: %s", label, digest)
            else:
                log.warning(
                    "%s downloaded WITHOUT a pinned sha256 (got %s). Pin this "
                    "hash to harden the supply chain.", label, digest)
            os.replace(tmp, dest)
            log.info("%s downloaded: %s (%dKB)", label, os.path.basename(dest), os.path.getsize(dest) // 1024)
            return  # success
        except Exception as e:
            last_err = e
            log.warning("%s download attempt %d/%d failed: %s", label, attempt, max_retries, e)
            # Keep partial .tmp for resume on next attempt
            if attempt < max_retries:
                time.sleep(2 * attempt)  # backoff before retry
    log.error("%s download failed after %d attempts: %s", label, max_retries, last_err)
    raise last_err


def win_to_wsl_path(win_path):
    """Convert a Windows path (e.g. E:\\linux\\...) to a WSL /mnt/ path.
    If already a /mnt/ or Unix path, returns as-is."""
    p = win_path.replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        rest = p[2:].lstrip("/")
        return f"/mnt/{p[0].lower()}/{rest}"
    return p


_tracked_ports = set()  # ports registered by service managers for shutdown cleanup
_tracked_ports_lock = threading.Lock()

def register_service_port(port):
    """Register a port for cleanup during shutdown."""
    with _tracked_ports_lock:
        _tracked_ports.add(int(port))

def unregister_service_port(port):
    """Unregister a port after service stops."""
    with _tracked_ports_lock:
        _tracked_ports.discard(int(port))


def kill_all_services():
    """Kill all known model-serving processes in the distro.

    Two-phase shutdown:
      1. ``targeted_port_kill`` each tracked service port — refuses to
         SIGKILL unknown PIDs, so a user process that happened to grab
         a fleet-owned port is NOT killed. The operator-intervention
         path logs loudly when this refusal fires.
      2. ``project_binary_sweep`` — pattern-based ``pkill`` across every
         known engine install path, port-agnostic. This is the
         shutdown-only sledgehammer that reclaims orphans the fleet
         lost track of (crashed engines, zombies from a prior bridge
         run, children that never registered). False positives on
         adjacent-but-matching processes are accepted here because
         we're tearing down anyway; false negatives (leaked 24 GB
         VRAM past bridge exit) are not.

    Audit P1 (2026-04-20): previously this was a bare
    bare port-kill loop + hardcoded pattern-kill list.
    The port loop killed unknown owners; the two phases were not named.
    The logic moved to ``shared.port_kill`` so the same safe-kill path
    is used by fleet unload, rotor cleanup, AND shutdown; only the
    shutdown path opts into the sweep.

    We intentionally do NOT ``pkill -f multiprocessing.resource_tracker``:
    that pattern matches every multiprocessing-using Python on the box
    and we have no business killing those on our own shutdown.
    """
    from shared.port_kill import targeted_port_kill, project_binary_sweep

    with _tracked_ports_lock:
        ports = list(_tracked_ports)
    for port in ports:
        try:
            targeted_port_kill(port)
        except Exception as e:
            log.debug(
                "kill_all_services: targeted_port_kill port=%d failed: %s",
                port, e,
            )
    try:
        project_binary_sweep()
    except Exception as e:
        log.debug("kill_all_services: project_binary_sweep failed: %s", e)
