"""Bounded, durable, secret-safe operation logging for Agent Rocko."""

from __future__ import annotations

import contextvars
import errno
import gzip
import hashlib
import heapq
import json
import logging
import math
import os
import re
import stat
import sys
import threading
import time
import traceback
import uuid
import zlib
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

try:  # Step 1 (Records) slice 2: one standard for a failure, stamped on the row. A log without it still writes.
    from .log_failure import failure_of as _failure_of
except Exception:  # pragma: no cover - only a broken install lacks it
    _failure_of = None


OPERATION_DEBUG_EVENT_SCHEMA_VERSION = "1.0.0"
DEFAULT_MAX_LOG_FILE_BYTES = 32 * 1024 * 1024
DEFAULT_MAX_LOG_RECORD_BYTES = 64 * 1024
DEFAULT_RETAINED_LOG_ARCHIVES = 8
DEFAULT_MAX_LOG_STRING_CHARS = 4096
DEFAULT_MAX_LOG_COLLECTION_ITEMS = 128
DEFAULT_MAX_LOG_DEPTH = 8
MAX_LOG_QUERY_RECORDS = 1000

# Source338a (baby step 6, B10): the one declared list of ID kinds that each name one task's own work, in any row's
# correlation, in an `ids.linked` row, or in the event store. Rows that carry two of them tie those IDs to one task;
# build 2's search follows those ties (and `ids.linked` rows) to answer "everything about task X". The qualifiers
# name a step only together with its operation_id ("edit" is a step of every workflow). Kinds shared by many tasks
# (session_id, capsule_id, provider_id, model, principal_id, capability_id, graph_id, instance_id) are never followed.
TASK_ID_KINDS = ("workflow_id", "operation_id", "request_id", "run_id", "lease_id", "invocation_id", "job_id",
                 "approval_id", "native_call_id")
TASK_ID_QUALIFIERS = ("workload_id", "attempt")
WRITE_FAILURE_REPORT_SECONDS = 60.0
# Source340a (baby step 6, build 2): how long AR keeps its logs, and how much disk they and their search index may
# take, as the person sets them in Settings (exported at start; a change applies on restart). The rule belongs to the
# folder, not to a log object: a folder whose rule file (RETENTION_RULE_NAME, written by AR's start for the main and
# read logs) says age_and_cap keeps rotated files by age and its cap; every other folder keeps the count rule of
# retained_archives (8 by default), exactly as before. Every object and process writing a folder reads its rule file at
# expiry time, so all apply the same rule. A rule file that is there but cannot be read deletes nothing that time.
# The cap is shared: the main log folder half, the read log a tenth, the search index the rest (log_index.py).
LOG_HISTORY_DAYS_ENV = "AR_LOG_HISTORY_DAYS"
LOG_DISK_CAP_MB_ENV = "AR_LOG_DISK_CAP_MB"
DEFAULT_LOG_HISTORY_DAYS = 7
DEFAULT_LOG_DISK_CAP_MB = 2048
LOG_HISTORY_DAYS_RANGE = (1, 365)
LOG_DISK_CAP_MB_RANGE = (256, 1024 * 1024)
LOG_CAP_SHARES = {"main": 0.5, "reads": 0.1, "index": 0.4}
EXPIRY_CHECK_SECONDS = 3600.0  # A quiet folder is checked for old files at least this often (on a write).
# scan1 (S2): a read with a stop check waits for the log's locks in steps this long, asking the stop check between
# them, so it never waits past its request's time for a writer; it is at most this late after the check says stop.
READ_LOCK_WAIT_STEP_SECONDS = 0.02
# scan2 (N2): a read takes at most this many bytes of one plain file per piece under the log's locks (and decompresses a
# .gz in pieces of it, no lock held). Its floor is max_record_bytes, the largest row (the piece is never smaller: a
# log made with a larger row bound reads pieces of that bound). Its ceiling is what one piece costs: a writer waits for
# at most one piece's read (1 MiB is ~13 ms at the 80 MB/s of a cold USB disk, under 1 ms from the page cache), and a
# read holds about two pieces in memory (the piece and its unfinished last line). At 64 KiB (scan1: the row bound) a
# 31 MB file took ~490 rounds of locks, reopen and identity check; at 1 MiB, 31.
READ_PIECE_BYTES = 1024 * 1024
RETENTION_RULE_NAME = "retention-rule.json"  # Matches neither the archive patterns nor the index's names.
RETENTION_RULE_UNREADABLE = "unreadable"
_TASK_IDS: contextvars.ContextVar[dict | None] = contextvars.ContextVar("operation_log_task_ids", default=None)


def _task_id_value(value) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= 512) or (type(value) is int and value >= 0)


@contextmanager
def task_ids(**ids):
    """Source338a (B1): rows written on this thread inside the block carry these task IDs in their correlation where
    the row names none of its own (a row's own value always wins). Only the declared kinds are taken; others and
    empty values are ignored. Nested blocks add to the outer one. Threads started inside do not inherit it."""
    current = dict(_TASK_IDS.get() or {})
    current.update({key: value for key, value in ids.items()
                    if (key in TASK_ID_KINDS or key in TASK_ID_QUALIFIERS) and _task_id_value(value)})
    token = _TASK_IDS.set(current)
    try:
        yield dict(current)
    finally:
        _TASK_IDS.reset(token)


def current_task_ids() -> dict:
    """The task IDs of the enclosing task_ids block on this thread ({} outside one)."""
    return dict(_TASK_IDS.get() or {})


def _with_task_ids(correlation: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    scoped = _TASK_IDS.get()
    if not scoped:
        return correlation
    merged = dict(correlation or {})
    for key, value in scoped.items():
        if merged.get(key) is None:
            merged[key] = value
    return merged


def link_ids(log, *, link: str, component: str, ids: Mapping[str, Any], parent: Mapping[str, Any] | None = None,
             child: Mapping[str, Any] | None = None) -> None:
    """Source338a (B10): one `ids.linked` row tying IDs of one task together where AR makes a new ID from another (a
    round's operation from its workflow, a step's call from its round). `ids` go in the correlation (the declared
    kinds only); `parent` and `child` say which was made from which when both are the same kind. It can't fail its
    caller, and no caller waits on a disk sync for it."""
    if log is None:
        return
    try:
        correlation = {key: value for key, value in ids.items()
                       if (key in TASK_ID_KINDS or key in TASK_ID_QUALIFIERS) and _task_id_value(value)}
        log.emit(level="INFO", event_type="ids.linked", component=component,
                 message="IDs of one task were tied together", correlation=correlation,
                 details={"link": link, **({"parent": dict(parent)} if parent else {}),
                          **({"child": dict(child)} if child else {})},
                 outcome="linked", durable=False)
    except Exception:
        pass


_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
_IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_SENSITIVE_KEY_PART = re.compile(
    r"(?:^|[_.-])(?:authorization|proxy_authorization|cookie|set_cookie|"
    r"password|passwd|secret|token|api_key|apikey|credential|private_key|"
    r"client_secret|access_key|session_key)(?:$|[_.-])",
    re.IGNORECASE,
)
_PROTECTED_CONTENT_KEYS = frozenset(
    {
        "audio",
        "completion",
        "content",
        "image",
        "input_text",
        "lyrics",
        "message_content",
        "messages",
        "output_text",
        "prompt",
        "reference_audio",
        "text",
        "video",
    }
)
_INLINE_CREDENTIAL = re.compile(
    r"(?i)(\b(?:bearer|basic)\s+)[^\s,;]+|"
    r"((?:--)?(?:api[-_]?key|token|password|secret)=)[^\s,;]+"
)
_CLI_SECRET_FLAG = re.compile(
    r"^--?(?:api[-_]?key|token|password|secret|authorization)$",
    re.IGNORECASE,
)


def is_sensitive_log_key(key: str) -> bool:
    """Recognize credential fields across snake_case, kebab-case and camelCase."""
    normalized = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", key.strip())
    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", normalized)
    return bool(_SENSITIVE_KEY_PART.search(normalized.lower().replace("-", "_")))


class OperationDebugLogError(RuntimeError):
    """Base error for the AR structured operation log."""


class OperationDebugLogReadError(OperationDebugLogError):
    """Raised when an existing operation log cannot be read safely."""


def _positive_int(value: int, name: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} exceeds its supported maximum")
    return value


def _identifier(value: str, name: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{name} must be a lowercase dotted identifier")
    return value


def _json_pointer(path: tuple[str, ...]) -> str:
    if not path:
        return "/"
    return "/" + "/".join(part.replace("~", "~0").replace("/", "~1") for part in path)


def _replace_inline_credentials(value: str) -> tuple[str, bool]:
    replaced = False

    def replacement(match: re.Match[str]) -> str:
        nonlocal replaced
        replaced = True
        prefix = match.group(1) or match.group(2) or ""
        return prefix + "[REDACTED]"

    return _INLINE_CREDENTIAL.sub(replacement, value), replaced


def _fsync_directory(directory: Path) -> None:
    if sys.platform == "win32":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _readable(value: Any, convert: Callable[[Any], str]) -> str | None:
    """STEP1-G (G-4): str() or repr() of a foreign object, which may raise or return no text: then None."""
    try:
        text = convert(value)
        if isinstance(text, str):
            return text
    except Exception:
        pass
    return None


def _text(value: Any, convert: Callable[[Any], str]) -> str:
    """STEP1-G (G-4): the text of a foreign object, else a fixed placeholder with the object's class name, so the
    log's value conversion never raises."""
    text = _readable(value, convert)
    if text is not None:
        return text
    try:
        return f"[UNREADABLE {type(value).__name__}]"
    except Exception:
        return "[UNREADABLE]"


class _Sanitizer:
    def __init__(
        self,
        *,
        max_string_chars: int,
        max_collection_items: int,
        max_depth: int,
    ) -> None:
        self.max_string_chars = max_string_chars
        self.max_collection_items = max_collection_items
        self.max_depth = max_depth
        self.redactions: list[str] = []
        self.truncated = False

    def _record_redaction(self, path: tuple[str, ...]) -> None:
        pointer = _json_pointer(path)
        if pointer not in self.redactions and len(self.redactions) < 128:
            self.redactions.append(pointer)

    def _string(self, value: str, path: tuple[str, ...]) -> str:
        value, replaced = _replace_inline_credentials(value)
        if replaced:
            self._record_redaction(path)
        if len(value) > self.max_string_chars:
            omitted = len(value) - self.max_string_chars
            value = value[: self.max_string_chars] + f"...[TRUNCATED {omitted} CHARS]"
            self.truncated = True
        return value

    @staticmethod
    def _protected_key(key: str) -> bool:
        normalized = key.strip().lower().replace("-", "_")
        return is_sensitive_log_key(key) or normalized in _PROTECTED_CONTENT_KEYS

    def value(self, value: Any, path: tuple[str, ...] = (), depth: int = 0) -> Any:
        if depth > self.max_depth:
            self.truncated = True
            return "[TRUNCATED: MAX DEPTH]"
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float):
            if math.isfinite(value):
                return value
            shown = _readable(value, repr)  # STEP1-G review H5: unreadable is that alone.
            return f"[NONFINITE {shown}]" if shown is not None else _text(value, repr)
        if isinstance(value, str):
            return self._string(value, path)
        if isinstance(value, (bytes, bytearray, memoryview)):
            encoded = bytes(value)
            return {
                "type": "bytes",
                "length": len(encoded),
                "sha256": hashlib.sha256(encoded).hexdigest(),
            }
        if isinstance(value, Path):
            return self._string(_text(value, str), path)
        if isinstance(value, BaseException):
            result = {
                "type": type(value).__name__,
                "message": self._string(_text(value, str), path + ("message",)),
            }
            from .model_provider import ModelProviderCleanupError, ModelProviderError

            if isinstance(value, ModelProviderCleanupError):
                result["cleanup_failure_code"] = self.value(
                    value.code, path + ("cleanup_failure_code",), depth + 1,
                )
                result["primary_failure"] = self.value(
                    value.primary_error, path + ("primary_failure",), depth + 1,
                )
                if isinstance(value.primary_error, ModelProviderError):
                    result["primary_failure_code"] = self.value(
                        value.primary_error.code, path + ("primary_failure_code",), depth + 1,
                    )
            return result
        if isinstance(value, Mapping):
            result: dict[str, Any] = {}
            items = list(value.items())
            if len(items) > self.max_collection_items:
                items = items[: self.max_collection_items]
                self.truncated = True
            for raw_key, item in items:
                key = self._string(_text(raw_key, str), path + ("<key>",))
                item_path = path + (key,)
                if self._protected_key(key):
                    result[key] = "[REDACTED]"
                    self._record_redaction(item_path)
                else:
                    result[key] = self.value(item, item_path, depth + 1)
            if len(value) > len(items):
                result["_truncated_items"] = len(value) - len(items)
            return result
        if isinstance(value, Sequence):
            items = list(value)
            original_length = len(items)
            if original_length > self.max_collection_items:
                items = items[: self.max_collection_items]
                self.truncated = True
            result: list[Any] = []
            redact_next = False
            for index, item in enumerate(items):
                item_path = path + (str(index),)
                if redact_next:
                    result.append("[REDACTED]")
                    self._record_redaction(item_path)
                    redact_next = False
                    continue
                sanitized = self.value(item, item_path, depth + 1)
                result.append(sanitized)
                if isinstance(item, str) and _CLI_SECRET_FLAG.fullmatch(item):
                    redact_next = True
            if original_length > len(items):
                result.append({"_truncated_items": original_length - len(items)})
            return result
        return self._string(_text(value, repr), path)


def activity_text(value: str) -> str:
    """Bound and redact plain diagnostic text without a JSON preview round trip."""
    if not isinstance(value, str):
        raise TypeError("activity text must be a string")
    return _Sanitizer(max_string_chars=1024, max_collection_items=16, max_depth=4).value(value)


def bounded_tool_arguments(arguments: Mapping) -> str:
    """One line of historical call metadata, scrubbed before truncation."""
    fields = dict(arguments)
    if isinstance(fields.get("payload_json"), str):
        try:
            fields["payload_json"] = json.loads(fields["payload_json"])
        except (ValueError, RecursionError):
            fields["payload_json"] = "[unparsed]"
    from urllib.parse import urlsplit
    credential = re.compile(r"(?<![A-Za-z0-9_])(?:ey[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
                            r"|(?i:sk-)[A-Za-z0-9_+/-]+)")
    tokens = re.compile(r"[A-Za-z0-9_+/=-]{24,}")
    urls = re.compile(r"(?:\b[A-Za-z][A-Za-z0-9+.-]*:)?//[^\s]+")
    readable_name = re.compile(r"[a-z]+[0-9]{0,4}(?:[_-](?:[a-z]+[0-9]{0,4}|[0-9]{1,8}))+")

    def mask_token(match, path):
        token = match[0]
        parts = token.strip("/").split("/")
        # A slash can belong to a base64 token. Preserve it only between readable components.
        def readable(part):
            if part.lower().startswith("sk-") or re.fullmatch(r"[a-fA-F0-9]{24,}", part):
                return False
            return (readable_name.fullmatch(part) or
                    ((path or len(parts) > 1) and re.fullmatch(r"[a-z]+", part)) or
                    (len(parts) > 1 and len(part) < 24 and re.fullmatch(r"[a-z][a-z0-9]*", part)))
        return token if all(map(readable, parts)) else f"[{len(token)} chars]"

    def clean_url(match):
        url = urlsplit(match[0])
        if url.scheme not in ("http", "https") or not url.hostname:
            raise ValueError
        host = "[" + url.hostname + "]" if ":" in url.hostname else url.hostname
        return url.scheme + "://" + host + (":" + str(url.port) if url.port is not None else "") + url.path

    def preview(value, key=""):
        if isinstance(value, dict):
            return {tokens.sub(lambda m: mask_token(m, False), k) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k)
                    else "[key]": preview(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [preview(v, key) for v in value]
        if not isinstance(value, str) or value == "[REDACTED]":
            return value
        unknown = f"[str, {len(value)} chars]"
        if value and not value.isprintable():
            return unknown
        try:
            text = urls.sub(clean_url, value)
        except ValueError:
            return unknown
        path = key in ("path", "folder", "directory", "filename") or "\\" in text
        text = credential.sub(lambda m: f"[{len(m[0])} chars]", text)
        text = tokens.sub(lambda m: mask_token(m, path), text)
        if not all(c.isalnum() or c in " _-/\\:;.,'\"!?()[]*&\u2013\u2014\u2018\u2019\u201c\u201d" for c in text):
            return unknown
        return text if len(text) <= 64 else text[:61] + "..."

    safe = _Sanitizer(max_string_chars=8192, max_collection_items=8, max_depth=4).value(fields)
    data = json.dumps(preview(safe), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return data.decode() if len(data) <= 240 else data[:237].decode("utf-8", "ignore") + "..."


def activity_detail(value: Any) -> str:
    """A small diagnostic preview using the same redaction rules as AR logs."""
    sanitized = _Sanitizer(
        max_string_chars=1024, max_collection_items=16, max_depth=4
    ).value(value)
    text = json.dumps(sanitized, ensure_ascii=False, indent=2)
    encoded = text.encode("utf-8")
    if len(encoded) > 6000:
        return encoded[:5900].decode("utf-8", errors="ignore") + "\n… Preview truncated"
    return text


def _setting(environ, name: str, default: int, bounds: tuple[int, int], field: str) -> int:
    if environ is None:  # The saved setting now (harness_settings_live; a start-up override still wins).
        from .harness_settings_live import live_env
        text = live_env(name, field)
    else:
        text = environ.get(name)
    try:
        value = int(str("" if text is None else text).strip(), 10)
    except ValueError:
        return default
    return value if bounds[0] <= value <= bounds[1] else default


def log_history_days(environ: Mapping[str, str] | None = None) -> int:
    """Source340a: the days of history AR keeps (Settings; 7 when unset or out of range)."""
    return _setting(environ, LOG_HISTORY_DAYS_ENV, DEFAULT_LOG_HISTORY_DAYS, LOG_HISTORY_DAYS_RANGE, "log_history_days")


def log_disk_cap_bytes(share: str, environ: Mapping[str, str] | None = None) -> int:
    """Source340a: one store's part of the logs' disk cap (Settings; 2048 MiB in all when unset)."""
    total = _setting(environ, LOG_DISK_CAP_MB_ENV, DEFAULT_LOG_DISK_CAP_MB, LOG_DISK_CAP_MB_RANGE, "log_disk_cap_mb")
    return int(total * 1024 * 1024 * LOG_CAP_SHARES[share])


def archive_stamp_ns(path: Path) -> int | None:
    """When a rotated file was renamed (its name says so): every row in it is older. None for any other name."""
    parts = path.name.split(".")
    if len(parts) < 4 or parts[0] != "operations":
        return None
    try:
        stamp = datetime.strptime(parts[1], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(stamp.timestamp()) * 1_000_000_000 + stamp.microsecond * 1000


def write_retention_rule(folder: str | Path, history_days: int, cap_bytes: int) -> Path:
    """Source340a: give a log folder the age-and-cap rule (AR's start does this for the main and read logs). Written
    atomically: a reader sees the old rule, the new one, or none, never half of one."""
    folder = Path(os.path.abspath(os.fspath(folder)))
    if type(history_days) is not int or not LOG_HISTORY_DAYS_RANGE[0] <= history_days <= LOG_HISTORY_DAYS_RANGE[1]:
        raise ValueError("history_days is out of range")
    if type(cap_bytes) is not int or cap_bytes < 1:
        raise ValueError("cap_bytes must be a positive integer")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / RETENTION_RULE_NAME
    temporary = folder / f"{RETENTION_RULE_NAME}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        temporary.write_text(json.dumps({"rule": "age_and_cap", "history_days": history_days,
                                         "cap_bytes": cap_bytes}, sort_keys=True), encoding="utf-8")
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    return target


def read_retention_rule(folder: str | Path) -> tuple[int, int] | str | None:
    """Source340a: a folder's rule. None: no rule file (the count rule). RETENTION_RULE_UNREADABLE: a file that can't
    be read or makes no sense (nothing is deleted). Otherwise (history_days, cap_bytes)."""
    path = Path(folder) / RETENTION_RULE_NAME
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return RETENTION_RULE_UNREADABLE
    try:
        rule = json.loads(raw[:4096].decode("utf-8"))
        days, cap = rule["history_days"], rule["cap_bytes"]
        if (rule.get("rule") != "age_and_cap" or type(days) is not int or type(cap) is not int
                or not LOG_HISTORY_DAYS_RANGE[0] <= days <= LOG_HISTORY_DAYS_RANGE[1] or cap < 1):
            return RETENTION_RULE_UNREADABLE
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
        return RETENTION_RULE_UNREADABLE
    return days, cap


class OperationDebugLog:
    """Append, rotate, and query bounded AR operation-event JSONL."""

    def __init__(
        self,
        log_root: str | Path,
        *,
        max_file_bytes: int = DEFAULT_MAX_LOG_FILE_BYTES,
        max_record_bytes: int = DEFAULT_MAX_LOG_RECORD_BYTES,
        retained_archives: int = DEFAULT_RETAINED_LOG_ARCHIVES,
        max_string_chars: int = DEFAULT_MAX_LOG_STRING_CHARS,
        max_collection_items: int = DEFAULT_MAX_LOG_COLLECTION_ITEMS,
        max_depth: int = DEFAULT_MAX_LOG_DEPTH,
    ) -> None:
        self.log_root = Path(os.path.abspath(os.fspath(log_root)))
        self.path = self.log_root / "operations.jsonl"
        self.lock_path = self.log_root / "operations.lock"
        self.max_file_bytes = _positive_int(max_file_bytes, "max_file_bytes")
        self.max_record_bytes = _positive_int(max_record_bytes, "max_record_bytes")
        if self.max_record_bytes > self.max_file_bytes:
            raise ValueError("max_record_bytes cannot exceed max_file_bytes")
        self.read_piece_bytes = max(self.max_record_bytes, READ_PIECE_BYTES)  # scan2 (N2): one read's piece.
        self.retained_archives = _positive_int(
            retained_archives, "retained_archives", maximum=64
        )
        # Source340a: the folder's rule file, read at expiry time on the compress thread (never under the locks).
        self.rule_path = self.log_root / RETENTION_RULE_NAME
        self._expiry_checked_at: float | None = None  # None: the first write asks for a check.
        self._expire_wanted = False
        self.max_string_chars = _positive_int(max_string_chars, "max_string_chars")
        self.max_collection_items = _positive_int(
            max_collection_items, "max_collection_items"
        )
        self.max_depth = _positive_int(max_depth, "max_depth", maximum=64)
        self._lock = threading.RLock()
        self._record_sinks: list[Callable[[Mapping[str, Any]], None]] = []
        # Durable rows reach the disk on this thread, so no caller or other logger waits for a sync.
        self._sync_wanted = threading.Event()
        self._sync_thread: threading.Thread | None = None
        self._sync_requests = 0
        self._synced = 0
        # Rotation renames under the locks; compression runs on this thread, off every caller.
        self._compress_thread: threading.Thread | None = None
        self._compress_again = False
        self._recovered = False
        # Source338a (B5): rows that could not be written, by event type and error type, since the last report. The
        # next row written at least a minute after the last report carries them in one `operation_log.write_failures`
        # row. Counted in memory only; counting never raises.
        self._write_failures: dict[str, int] = {}
        self._write_failures_reported_at = 0.0

    def add_record_sink(self, sink: Callable[[Mapping[str, Any]], None]) -> None:
        """Attach a best-effort consumer of already-sanitized durable records."""

        if not callable(sink):
            raise TypeError("record sink must be callable")
        with self._lock:
            if sink not in self._record_sinks:
                self._record_sinks.append(sink)

    def _prepare_root(self) -> None:
        self.log_root.mkdir(parents=True, exist_ok=True)
        mode = self.log_root.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise OperationDebugLogError("log_root must be a real directory")
        try:
            path_mode = self.path.lstat().st_mode
        except FileNotFoundError:
            return  # Not made yet, or rotated away by another process since; the append under the lock makes it.
        if stat.S_ISLNK(path_mode) or not stat.S_ISREG(path_mode):
            raise OperationDebugLogError("operation log must be a regular file")

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        if self.lock_path.exists() or self.lock_path.is_symlink():
            lock_mode = self.lock_path.lstat().st_mode
            if stat.S_ISLNK(lock_mode) or not stat.S_ISREG(lock_mode):
                raise OperationDebugLogError("operation lock must be a regular file")
        descriptor = os.open(
            self.lock_path, os.O_CREAT | os.O_RDWR, 0o640
        )
        try:
            if sys.platform == "win32":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if sys.platform == "win32":
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    @contextmanager
    def _read_locks(self, stop_check: Callable[[], bool] | None) -> Iterator[bool]:
        """scan1 (S2, P4): both locks for one piece of a read. With no stop check, waited for as a writer waits. With
        one: _lock is waited for READ_LOCK_WAIT_STEP_SECONDS at a time, then the process lock is TRIED once, with no
        wait; when another process holds it, _lock is let go before the next step, so this process's writers are never
        held behind the reader's polling. The order is always _lock, then the process lock, as in emit(), and the
        process lock is never waited for while _lock is held: no deadlock against emit(). The stop check is asked
        between steps; when it says stop: False, nothing held."""
        if stop_check is None:
            with self._lock, self._process_lock():
                yield True
            return
        if self.lock_path.exists() or self.lock_path.is_symlink():
            lock_mode = self.lock_path.lstat().st_mode
            if stat.S_ISLNK(lock_mode) or not stat.S_ISREG(lock_mode):
                raise OperationDebugLogError("operation lock must be a regular file")
        descriptor = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o640)
        try:
            while True:
                if self._lock.acquire(timeout=READ_LOCK_WAIT_STEP_SECONDS):
                    try:
                        got = self._try_process_lock(descriptor)
                    except BaseException:
                        self._lock.release()
                        raise
                    if got:
                        break
                    self._lock.release()  # Another process holds it: this process's writers go on meanwhile.
                    if stop_check():
                        yield False
                        return
                    time.sleep(READ_LOCK_WAIT_STEP_SECONDS)
                elif stop_check():
                    yield False
                    return
            try:
                yield True
            finally:
                try:
                    if sys.platform == "win32":
                        import msvcrt

                        os.lseek(descriptor, 0, os.SEEK_SET)
                        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(descriptor, fcntl.LOCK_UN)
                finally:
                    self._lock.release()
        finally:
            os.close(descriptor)

    @staticmethod
    def _try_process_lock(descriptor: int) -> bool:
        """scan1 (S2): one try at the process lock with no wait. False only for the lock-busy errors (flock's
        EWOULDBLOCK/EAGAIN; msvcrt LK_NBLCK's EACCES/EDEADLOCK on Windows); any other error is raised at once."""
        try:
            if sys.platform == "win32":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            busy = (errno.EACCES, errno.EDEADLOCK) if sys.platform == "win32" else (errno.EWOULDBLOCK, errno.EAGAIN)
            if error.errno not in busy:
                raise
            return False
        return True

    def _sanitizer(self) -> _Sanitizer:
        return _Sanitizer(
            max_string_chars=self.max_string_chars,
            max_collection_items=self.max_collection_items,
            max_depth=self.max_depth,
        )

    def _encode_record(self, record: dict[str, Any]) -> bytes:
        encoded = json.dumps(
            record,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) <= self.max_record_bytes:
            return encoded + b"\n"
        if "failure" in record:
            # Step 1 slice 2 (review 3): a row that fits without its failure stamp keeps every detail and ID; the
            # stamp goes first, before any older shrinking step.
            plain = json.dumps({key: value for key, value in record.items() if key != "failure"}, ensure_ascii=False,
                               allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            if len(plain) <= self.max_record_bytes:
                record.pop("failure")
                return plain + b"\n"
        original_hash = hashlib.sha256(encoded).hexdigest()
        original_bytes = len(encoded)
        cut = sorted(record["details"])[:32] if isinstance(record["details"], dict) else []
        record["details"] = {
            "record_truncated": True,
            "original_bytes": original_bytes,
            "sanitized_sha256": original_hash,
        }
        record["truncated"] = True
        # Source338a (B9): the details go first; the correlation (the row's IDs, short values) stays when the row
        # then fits, so an ID search still finds an oversize row, with the cut keys named (L4: each at most 64
        # characters). Then the old minimum record (the IDs replaced by their key names). Last (L4), the same with no
        # key names: never larger than the old minimum, so a row the old code could write is still written.
        stages = (
            ({**record["details"], "detail_keys": [str(key)[:64] for key in cut]}, record["correlation"]),
            (record["details"], {"record_truncated": True, "keys": sorted(record["correlation"])[:32]}),
        )
        for details, correlation in stages:
            encoded = json.dumps({**record, "details": details, "correlation": correlation}, ensure_ascii=False,
                                 allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            if len(encoded) <= self.max_record_bytes:
                return encoded + b"\n"
        record["correlation"] = {
            "record_truncated": True,
            "keys": [],
        }
        encoded = json.dumps(
            record,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > self.max_record_bytes and "failure" in record:
            record.pop("failure")  # Step 1 slice 2: the failure stamp never makes a writable row unwritable.
            encoded = json.dumps(record, ensure_ascii=False, allow_nan=False, sort_keys=True,
                                 separators=(",", ":")).encode("utf-8")
        if len(encoded) > self.max_record_bytes:
            raise OperationDebugLogError("minimum operation record exceeds max_record_bytes")
        return encoded + b"\n"

    def emit(
        self,
        *,
        level: str,
        event_type: str,
        component: str,
        message: str,
        correlation: Mapping[str, Any] | None = None,
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        duration_ms: float | None = None,
        durable: bool = False,
    ) -> dict[str, Any]:
        """Write one row. Source338a: inside a task_ids block the row also carries that task's IDs (B1). A row that
        can't be written raises to its caller as before, and is counted (B5): the next row written at least a minute
        after the last report carries the counts in one `operation_log.write_failures` row. Counting never raises."""
        try:
            record = self._emit_one(level=level, event_type=event_type, component=component, message=message,
                                    correlation=_with_task_ids(correlation) if correlation is None
                                    or isinstance(correlation, Mapping) else correlation,
                                    details=details, outcome=outcome, duration_ms=duration_ms, durable=durable)
        except BaseException as error:
            self._count_write_failure(event_type, error)
            raise
        if self._write_failures:
            self._report_write_failures()
        return record

    def _stamp_failure(self, record: dict[str, Any]) -> None:
        """Step 1 slice 2: a row log_failure.failure_of() recognises gets its failure as the top-level `failure` block
        {kind, code, words, facts}, read from the row's own sanitised fields. It never fails or changes a write: any
        error here leaves the row as it was and is counted (reported in the next operation_log.write_failures row)."""
        if _failure_of is None or "failure" in record:
            return
        try:
            failure = _failure_of(record)
            if failure is not None:
                record["failure"] = failure
        except Exception as error:
            record.pop("failure", None)
            self._count_write_failure("operation_log.failure_stamp", error)

    def count_failure(self, where: str, error: BaseException) -> None:
        """Slice 5 (a): a failure a writer swallows so its caller is not failed is counted here, as a write failure
        "<where>:<error class>", and reported in the next operation_log.write_failures row. Never raises."""
        self._count_write_failure(where, error)

    def _count_write_failure(self, event_type, error: BaseException) -> None:
        try:
            name = event_type if isinstance(event_type, str) and _IDENTIFIER.fullmatch(event_type) else "unnamed"
            key = f"{name}:{type(error).__name__}"[:200]
            with self._lock:
                if key in self._write_failures or len(self._write_failures) < 64:
                    self._write_failures[key] = self._write_failures.get(key, 0) + 1
                else:
                    self._write_failures["other"] = self._write_failures.get("other", 0) + 1
        except Exception:
            pass

    def _report_write_failures(self) -> None:
        counts = None
        try:
            now = time.monotonic()
            with self._lock:
                if not self._write_failures or now - self._write_failures_reported_at < WRITE_FAILURE_REPORT_SECONDS:
                    return
                counts, self._write_failures = self._write_failures, {}
                self._write_failures_reported_at = now
            self._emit_one(level="WARNING", event_type="operation_log.write_failures", component="operation-log",
                           message="Rows that could not be written to this log since its last report",
                           details={"failures": counts, "total": sum(counts.values())},
                           outcome="failed", durable=False)
        except Exception:
            try:  # The report itself could not be written: its counts wait for the next one.
                with self._lock:
                    for key, count in (counts or {}).items():
                        self._write_failures[key] = self._write_failures.get(key, 0) + count
            except Exception:
                pass

    def _emit_one(
        self,
        *,
        level: str,
        event_type: str,
        component: str,
        message: str,
        correlation: Mapping[str, Any] | None = None,
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        duration_ms: float | None = None,
        durable: bool = False,
    ) -> dict[str, Any]:
        level = str(level).upper()
        if level not in _LEVELS:
            raise ValueError(f"unsupported log level: {level}")
        event_type = _identifier(event_type, "event_type")
        component = _identifier(component, "component")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must be non-empty text")
        if correlation is not None and not isinstance(correlation, Mapping):
            raise TypeError("correlation must be a mapping")
        if details is not None and not isinstance(details, Mapping):
            raise TypeError("details must be a mapping")
        if outcome is not None:
            outcome = _identifier(outcome, "outcome")
        if duration_ms is not None and (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, (int, float))
            or not math.isfinite(duration_ms)
            or duration_ms < 0
        ):
            raise ValueError("duration_ms must be a finite non-negative number")

        sanitizer = self._sanitizer()
        sanitized_message = sanitizer.value(message, ("message",))
        sanitized_correlation = sanitizer.value(dict(correlation or {}), ("correlation",))
        sanitized_details = sanitizer.value(dict(details or {}), ("details",))
        occurred_at_ns = time.time_ns()
        occurred_at = datetime.fromtimestamp(
            occurred_at_ns / 1_000_000_000, tz=timezone.utc
        ).isoformat().replace("+00:00", "Z")
        record: dict[str, Any] = {
            "schema_version": OPERATION_DEBUG_EVENT_SCHEMA_VERSION,
            "event_id": f"log-{uuid.uuid4().hex}",
            "occurred_at": occurred_at,
            "occurred_at_ns": occurred_at_ns,
            "level": level,
            "event_type": event_type,
            "component": component,
            "message": sanitized_message,
            "correlation": sanitized_correlation,
            "details": sanitized_details,
            "outcome": outcome,
            "duration_ms": float(duration_ms) if duration_ms is not None else None,
            "process": {
                "pid": os.getpid(),
                "thread_id": threading.get_ident(),
                "thread_name": threading.current_thread().name,
            },
            "redactions": sorted(sanitizer.redactions),
            "truncated": sanitizer.truncated,
        }
        self._stamp_failure(record)
        encoded = self._encode_record(record)
        with self._lock:
            self._prepare_root()
            with self._process_lock():
                self._prepare_root()
                self._recover_once()
                self._rotate_if_needed(len(encoded))
                if (self._expiry_checked_at is None
                        or time.monotonic() - self._expiry_checked_at >= EXPIRY_CHECK_SECONDS):
                    self._expiry_checked_at = time.monotonic()
                    self._expire_wanted = True
                    self._compress_soon()
                descriptor = os.open(
                    self.path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o640
                )
                try:
                    written = os.write(descriptor, encoded)
                    if written != len(encoded):
                        raise OperationDebugLogError("partial operation-log write")
                    if durable or level in {"ERROR", "CRITICAL"}:
                        # The line is in the page cache, so a process kill loses nothing and order is kept. Only the
                        # disk sync moves off: on the USB disk it took 1.4 s and held every logging thread here.
                        self._request_sync()
                finally:
                    os.close(descriptor)
            sinks = tuple(self._record_sinks)
        # The log remains the primary durable evidence. A secondary collector
        # cannot make the operation fail after that evidence has committed.
        for sink in sinks:
            try:
                sink(record)
            except Exception:
                continue
        return record

    def exception(
        self,
        *,
        event_type: str,
        component: str,
        message: str,
        error: BaseException,
        correlation: Mapping[str, Any] | None = None,
        details: Mapping[str, Any] | None = None,
        duration_ms: float | None = None,
    ) -> dict[str, Any]:
        error_details = dict(details or {})
        error_details["exception"] = {
            "type": type(error).__name__,
            "message": _text(error, str),  # STEP1-G (G-4): a str() that raises gives the placeholder.
            "stack_trace": "".join(
                traceback.format_exception(type(error), error, error.__traceback__)
            ),
        }
        return self.emit(
            level="ERROR",
            event_type=event_type,
            component=component,
            message=message,
            correlation=correlation,
            details=error_details,
            outcome="failed",
            duration_ms=duration_ms,
            durable=True,
        )

    @contextmanager
    def operation(
        self,
        *,
        event_type: str,
        component: str,
        message: str,
        correlation: Mapping[str, Any] | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> Iterator[None]:
        event_type = _identifier(event_type, "event_type")
        started = time.monotonic_ns()
        self.emit(
            level="INFO",
            event_type=f"{event_type}.started",
            component=component,
            message=f"{message} started",
            correlation=correlation,
            details=details,
            outcome="started",
            durable=True,
        )
        try:
            yield
        except BaseException as error:
            duration_ms = (time.monotonic_ns() - started) / 1_000_000
            self.exception(
                event_type=f"{event_type}.failed",
                component=component,
                message=f"{message} failed",
                error=error,
                correlation=correlation,
                details=details,
                duration_ms=duration_ms,
            )
            raise
        duration_ms = (time.monotonic_ns() - started) / 1_000_000
        self.emit(
            level="INFO",
            event_type=f"{event_type}.completed",
            component=component,
            message=f"{message} completed",
            correlation=correlation,
            details=details,
            outcome="succeeded",
            duration_ms=duration_ms,
            durable=True,
        )

    def _request_sync(self) -> None:
        # Called with self._lock held.
        self._sync_requests += 1
        self._sync_wanted.set()
        if self._sync_thread is None or not self._sync_thread.is_alive():
            self._sync_thread = threading.Thread(target=self._sync_loop, name="ar-operation-log-sync", daemon=True)
            self._sync_thread.start()

    def _sync_loop(self) -> None:
        flags = os.O_RDWR if sys.platform == "win32" else os.O_RDONLY
        current = threading.current_thread()
        try:
            while True:
                if not self._sync_wanted.wait(60):
                    with self._lock:
                        if not self._sync_wanted.is_set():
                            return
                    continue
                with self._lock:
                    self._sync_wanted.clear()
                    covered = self._sync_requests
                # A renamed log not yet compressed may hold rows a caller asked to be durable.
                try:
                    pending_paths = tuple(self.log_root.glob("operations.*.jsonl.pending"))
                except OSError:
                    pending_paths = ()
                for path in (self.path, *pending_paths):
                    try:
                        descriptor = os.open(path, flags)
                    except OSError:
                        continue
                    try:
                        os.fsync(descriptor)
                    except OSError:
                        pass
                    finally:
                        os.close(descriptor)
                self._synced = covered
        finally:
            with self._lock:
                if self._sync_thread is current:
                    self._sync_thread = None

    def settle(self, timeout: float = 10.0) -> bool:
        """Wait until background compression and every requested sync are done. Logging itself never waits."""
        deadline = time.monotonic() + timeout
        with self._lock:
            wanted = self._sync_requests
            thread = self._compress_thread
        if thread is not None:
            thread.join(max(0.0, deadline - time.monotonic()))
        while self._synced < wanted and time.monotonic() < deadline:
            time.sleep(0.01)
        return self._synced >= wanted and (thread is None or not thread.is_alive())

    @staticmethod
    def _archive_key(path: Path) -> list[str]:
        return path.name.split(".")[1:3]

    def _archives(self) -> list[Path]:
        gz = list(self.log_root.glob("operations.*.jsonl.gz"))
        gz_bases = {path.name[:-3] for path in gz}
        pending = [
            path for path in self.log_root.glob("operations.*.jsonl.pending")
            if path.name[:-8] not in gz_bases
        ]
        return sorted([*gz, *pending], key=self._archive_key)

    def _recover_once(self) -> None:
        # Called with both locks held, on this instance's first write.
        if self._recovered:
            return
        self._recovered = True
        cutoff = time.time() - 3600
        for pattern in ("operations.*.jsonl.gz.tmp", "operations.*.jsonl.gz.*.tmp"):
            for leftover in self.log_root.glob(pattern):
                try:
                    if leftover.stat().st_mtime < cutoff:
                        leftover.unlink()
                except FileNotFoundError:
                    pass
        if any(self.log_root.glob("operations.*.jsonl.pending")):
            self._compress_soon()

    def _rotate_if_needed(self, incoming_bytes: int) -> None:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return
        if self.path.stat().st_size + incoming_bytes <= self.max_file_bytes:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        pending = self.log_root / f"operations.{stamp}.{uuid.uuid4().hex[:8]}.jsonl.pending"
        # Only a rename under the locks. Compressing here once held every logging thread for 2.7 s.
        os.replace(self.path, pending)
        if not self.rule_path.exists():
            for expired in self._archives()[: -self.retained_archives]:
                try:
                    expired.unlink()
                except FileNotFoundError:
                    pass
        else:
            self._expire_wanted = True  # Source340a: the age-and-cap rule runs off the writer.
        self._compress_soon()

    def _compress_soon(self) -> None:
        # Called with self._lock held.
        if self._compress_thread is None or not self._compress_thread.is_alive():
            self._compress_thread = threading.Thread(target=self._compress_pending, name="ar-operation-log-compress",
                                                     daemon=True)
            self._compress_thread.start()
        else:
            self._compress_again = True

    def _compress_pending(self) -> None:
        """Compress every renamed log, oldest first. A start finishes or redoes one a stopped process left half done."""
        current = threading.current_thread()
        try:
            while True:
                try:
                    pending = sorted(self.log_root.glob("operations.*.jsonl.pending"), key=self._archive_key)
                except OSError as error:
                    self.count_failure("operation_log.compress", error)
                    pending = []
                for source in pending:
                    try:
                        self._compress_one(source)
                    except Exception as error:
                        self.count_failure("operation_log.compress", error)
                        continue  # Left in place: tail still reads it, and the next rotation or start tries again.
                if self._expire_wanted:
                    with self._lock:
                        self._expire_wanted = False
                    try:
                        self._expire_by_rule()
                    except Exception:
                        pass  # Expiry is best effort: the next rotation or hourly check tries again.
                with self._lock:
                    if not self._compress_again:
                        return
                    self._compress_again = False
        finally:
            with self._lock:
                if self._compress_thread is current:
                    self._compress_thread = None

    def _expire_by_rule(self) -> None:
        """Source340a: on the compress thread, no lock held; a log write never waits on it. The folder's rule file
        decides: none, nothing here (the count rule ran at rotation); unreadable, nothing is deleted this time;
        age_and_cap, a rotated file whose rows are all older than the history days goes, then the oldest go while the
        folder is over its cap. The newest rotated file always stays. A .pending file a compressor may still be reading
        is never removed unless it is older than the history days. One report row says what went."""
        rule = read_retention_rule(self.log_root)
        if rule is None:
            return
        if rule == RETENTION_RULE_UNREADABLE:
            removed: dict[str, Any] = {"rule_unreadable": 1}
        else:
            history_days, cap_bytes = rule
            removed = {"by_age": 0, "by_cap": 0, "bytes": 0, "pending_kept": 0}
            archives = self._archives()
            sizes = []
            for path in archives:
                try:
                    sizes.append(path.stat().st_size)
                except OSError:
                    sizes.append(0)
            try:
                total = sum(sizes) + self.path.stat().st_size
            except OSError:
                total = sum(sizes)
            cutoff = time.time_ns() - history_days * 86400 * 1_000_000_000
            for path, size in list(zip(archives, sizes))[:-1]:
                stamp = archive_stamp_ns(path)
                old = stamp is not None and stamp < cutoff
                if path.name.endswith(".pending") and not old:
                    removed["pending_kept"] += total > cap_bytes
                    continue
                reason = "by_age" if old else "by_cap" if total > cap_bytes else None
                if reason is None:
                    break
                try:
                    path.unlink()
                except FileNotFoundError:
                    total -= size  # Another writer removed it first: its bytes are gone all the same (not counted).
                    continue
                total -= size
                removed[reason] += 1
                removed["bytes"] += size
            if not removed["by_age"] and not removed["by_cap"]:
                return
            removed.update(history_days=history_days, cap_mb=cap_bytes // (1024 * 1024))
        try:
            self._emit_one(level="INFO" if "rule_unreadable" not in removed else "WARNING",
                           event_type="operation_log.archives_expired", component="operation-log",
                           message=("Old rotated log files were removed by the history days or the disk cap"
                                    if "rule_unreadable" not in removed else
                                    "The log folder's retention rule could not be read; no file was removed"),
                           details=removed,
                           outcome="removed" if "rule_unreadable" not in removed else "skipped")
        except Exception:
            pass  # The files are gone (or kept) either way.

    def _compress_one(self, source: Path) -> None:
        target = source.with_name(source.name[: -len(".pending")] + ".gz")
        if not target.exists():
            temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.tmp")
            try:
                with source.open("rb") as reader, temporary.open("wb") as raw:
                    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
                        while chunk := reader.read(1024 * 1024):
                            compressed.write(chunk)
                    raw.flush()
                    os.fsync(raw.fileno())
                with self._lock, self._process_lock():
                    # Retention may have expired the source meanwhile; then no archive appears.
                    if source.exists() and not target.exists():
                        os.replace(temporary, target)
            except FileNotFoundError:
                pass  # Another process finished or expired this one first.
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
        with self._lock, self._process_lock():
            if target.exists():
                try:
                    source.unlink()
                except FileNotFoundError:
                    pass
        _fsync_directory(self.log_root)

    def _moved_to(self, path: Path, identity: tuple[int, int] | None,
                  stop_check: Callable[[], bool] | None) -> Path | str | None:
        """scan1 (S1): where a file being read went. Run with no lock held (a writer never waits on this search),
        the stop check asked before each file it looks at: "late" when it said stop. A .pending is only ever replaced
        by its own .gz, and that rule comes first (P2: a newer .pending that reused its identity never wins). The live
        file is only ever renamed to a .pending (rotation keeps the file, so its identity), which then becomes a .gz.
        What is found is checked before a piece is read from it: a plain file by its identity and its first bytes
        under the locks (_read_piece), a .gz by its first bytes (_gz_skip). None: none of these is there."""
        if path.name.endswith(".pending"):
            archive = path.with_name(path.name[: -len(".pending")] + ".gz")
            return archive if archive.exists() else None
        if path != self.path:
            return None
        late = lambda: stop_check is not None and stop_check()  # noqa: E731
        if identity is not None:
            for pending in self.log_root.glob("operations.*.jsonl.pending"):
                if late():
                    return "late"
                try:
                    status = pending.stat()
                except FileNotFoundError:
                    continue
                if (status.st_dev, status.st_ino) == identity:
                    return pending
        if late():
            return "late"
        archives = [archive for archive in self._archives() if archive.name.endswith(".gz")]
        return archives[-1] if archives else None

    @staticmethod
    def _gz_skip(pieces: _GzPieces, offset: int, head: bytes | None, stop_check: Callable[[], bool] | None) -> str:
        """scan1 (S1, P5): a .gz a file was followed to, read on to `offset` (the bytes already read from the file),
        its first bytes compared with the file's own (`head`) when they are known; bytes past `offset` are kept for
        the next read. "ok"; "gone" (expired since it was found); "cut" (not this file's bytes, or shorter than
        `offset`); "late" (scan2 G1: the stop check said stop: asked before each piece)."""
        head = head or b""
        seen, kept, skipped = b"", [], 0
        while skipped < max(offset, len(head)):
            if stop_check is not None and stop_check():
                return "late"
            data = pieces.read()
            if data is None:
                return "gone"
            if not data:
                return "cut"  # Shorter than what was already read from the file.
            seen += data[: max(0, len(head) - len(seen))]
            if skipped + len(data) > offset:
                kept.append(data[max(0, offset - skipped):])
            skipped += len(data)
        if seen != head:
            return "cut"
        pieces.back = b"".join(kept)
        return "ok"

    def _read_piece(self, path: Path, identity: tuple[int, int] | None, offset: int, end: int | None,
                    stop_check: Callable[[], bool] | None, head: bytes | None = None,
                    work: dict[str, Any] | None = None) -> tuple:
        """scan1 (S1): one piece of a log file that is not compressed, read under both locks (held for this piece
        only), from `offset`. The file is opened again for each piece and checked by its identity and, as an identity
        can be reused once the file is closed (P2), by its first bytes (`head`: its first line, or what of it was
        read): so it is never read on from another file. It is never held open between pieces, so a rotation, a
        compression or an expiry never meets it. Its end is fixed once (the live file's at the listing, an archive's at
        its first piece; whole lines: appends are made under the same locks): rows written after it are newer than the
        read. Returns ("piece", data, identity, end); ("moved",): no file of that identity at `path`, looked for by
        the caller with no lock held (_moved_to); ("reused",): its identity with another file's bytes; ("short",): it
        ends before its fixed end; ("late",): the stop check said stop while waiting for the locks. scan2 (N1):
        `work["held_at"]` is set when the wait for the locks ends (held or given up), for the read's counters."""
        with self._read_locks(stop_check) as held:
            if work is not None:
                work["held_at"] = time.perf_counter()
            if not held:
                return ("late",)
            try:
                source = path.open("rb")
            except FileNotFoundError:
                return ("moved",)
            with source:
                status = os.fstat(source.fileno())
                if identity is not None and (status.st_dev, status.st_ino) != identity:
                    return ("moved",)
                if head and source.read(len(head)) != head:
                    return ("reused",)
                if end is None:
                    end = status.st_size
                    if end > self.max_file_bytes:
                        raise OperationDebugLogReadError("operation log exceeds max_file_bytes")
                source.seek(offset)
                want = max(0, min(self.read_piece_bytes, end - offset))
                data = source.read(want)
                if len(data) < want:
                    return ("short",)
                return ("piece", data, (status.st_dev, status.st_ino), end)

    def _file_lines(self, path: Path, identity: tuple[int, int] | None, stop_check: Callable[[], bool] | None,
                    state: dict[str, bool], end: int | None = None, head: bytes | None = None,
                    listed: frozenset[Path] = frozenset(), work: dict[str, Any] | None = None) -> Iterator[bytes]:
        """scan1 (S1, S4): one log file's lines, as readline gave them from a whole-file snapshot, read a piece at a
        time: read_piece_bytes (scan2 N2: READ_PIECE_BYTES, never under max_record_bytes), so a writer waits for at
        most one such read. scan2 (N1): `work` counts the pieces, their bytes, the wait for the locks and the reads. Only
        whole lines are given (a piece's unfinished last line waits for the next piece); the file's last line is given
        as readline gives it, newline or not. A plain file: the stop check is asked before each further piece. A .gz
        (never written again once it exists) is read with no lock and no handle held between pieces (_GzPieces); its
        end is known only by reading, so the stop check is asked after each further piece is read (at most one piece
        of decompression after the stop, no lock held), and a .gz read whole is never cut (P5). `end`, `head`: the
        live file's size and first line, taken at the listing. `listed`: the files of this scan's listing; a file is
        never followed into one of them (P3). state["stopped"]: the read was cut: the time ran out, or the file's bytes
        up to its fixed end cannot all be read (moved and not found, shorter than its end, an identity reused, rotated
        more than once); state["gone"]: an archive was gone before anything was read from it (expired between files).
        scan2 (N1): state["why"] says the cut's reason: "time" (the stop check), "lock" (the wait for the locks ran out)
        or "moved" (the file's bytes up to its fixed end cannot all be read)."""
        piece, offset, carry, skippable = self.read_piece_bytes, 0, b"", path != self.path
        if work is None:
            work = {"pieces": 0, "bytes_read": 0, "lock_wait": 0.0, "read": 0.0, "held_at": 0.0}
        gz = _GzPieces(path, piece, work) if path.name.endswith(".gz") else None
        if end is not None and end > self.max_file_bytes:
            raise OperationDebugLogReadError("operation log exceeds max_file_bytes")
        first = True
        while end is None or offset < end:
            if gz is None:
                if not first and stop_check is not None and stop_check():
                    state["stopped"], state["why"] = True, "time"
                    return
                asked = work["held_at"] = time.perf_counter()
                got = self._read_piece(path, identity, offset, end, stop_check, head, work)
                work["lock_wait"] += work["held_at"] - asked
                work["read"] += time.perf_counter() - work["held_at"]
                if got[0] == "moved":  # Looked for with no lock held, then checked before a piece is read from it.
                    asked = time.perf_counter()
                    found = self._moved_to(path, identity, stop_check)
                    if isinstance(found, Path) and found not in listed:
                        if not found.name.endswith(".gz"):
                            work["read"] += time.perf_counter() - asked
                            path = found  # A .pending: its identity and first bytes are checked at the next piece.
                            continue
                        gz = _GzPieces(found, piece, work)
                        outcome = self._gz_skip(gz, offset, head, stop_check)
                        if outcome == "ok":
                            work["read"] += time.perf_counter() - asked
                            path = found
                            continue
                        found = None if outcome == "gone" else outcome  # "cut" or "late"
                    work["read"] += time.perf_counter() - asked
                    if found is None and offset == 0 and skippable:
                        state["gone"] = True  # An archive expired before its first piece: as before, not a cut.
                    else:  # Its bytes up to its end cannot all be read; G1: the time, if the stop check said stop.
                        state["stopped"], state["why"] = True, "time" if found == "late" else "moved"
                    return
                if got[0] != "piece":  # "late", "short" or "reused"
                    state["stopped"], state["why"] = True, "lock" if got[0] == "late" else "moved"
                    return
                _, data, identity, end = got
                if head is None:  # Its first piece: its first line (or what of it is here) is how it is known.
                    cut = data.find(b"\n")
                    head = data[:cut + 1] if cut >= 0 else data
            else:
                asked = time.perf_counter()
                data = gz.read()
                work["read"] += time.perf_counter() - asked
                if data is None:  # Expired: before its first piece, as before; later, a cut.
                    state["gone" if offset == 0 and skippable else "stopped"] = True
                    state["why"] = "moved"
                    return
                if not data and end is not None:
                    state["stopped"], state["why"] = True, "moved"  # A followed .gz shorter than the file's fixed end.
                    return
                if end is not None:
                    data = data[: end - offset]
                if data and not first and stop_check is not None and stop_check():
                    state["stopped"], state["why"] = True, "time"
                    return
            first = False
            if not data:
                break
            if gz is None:  # G2: a .gz's pieces are counted as they are decompressed (_GzPieces).
                work["pieces"] += 1
                work["bytes_read"] += len(data)
            offset += len(data)
            carry += data
            start = 0
            while (cut := carry.find(b"\n", start)) >= 0:
                yield carry[start:cut + 1]
                start = cut + 1
            carry = carry[start:]
            if len(carry) > self.max_record_bytes + 1:
                yield carry  # Longer than a row may be: the reader refuses it, as readline's bound did.
                return
        if carry:
            yield carry

    def tail(
        self,
        *,
        limit: int = 100,
        event_type: str | None = None,
        correlation: Mapping[str, Any] | None = None,
        on_invalid_json: Callable[[], None] | None = None,
        include_archives: bool = True,
        cancel_check: Callable[[], None] | None = None,
        match: Callable[[dict[str, Any]], bool] | None = None,
        since_ns: int | None = None,
        coverage: dict[str, Any] | None = None,
        stop_check: Callable[[], bool] | None = None,
        newest_by_time: bool = False,
        file_done: Callable[[], None] | None = None,
        time_left: Callable[[], float] | None = None,
    ) -> tuple[dict[str, Any], ...]:
        """The newest `limit` matching rows, oldest first. Source340a: `match` filters rows further (it may also
        only count them and keep none); a rotated file renamed before `since_ns` holds only older rows and is not
        read; `stop_check` returning True stops the read (the request's time is nearly out): the rows of the files
        read whole are returned and the file being read is left out; `coverage`, when given, is filled with what was
        read: files read whole, the oldest and newest row in them, the files skipped by time, and whether matching
        rows were left out by the limit (cut_by_limit) or by the time (cut_by_time).
        Source346a: within one file the rows kept are the last ones written; with `newest_by_time` they are the
        newest by occurred_at_ns instead (equal times: the last written), oldest first. emit stamps a row's time before
        it takes the lock, so rows can be written out of time order; a reader that pages by time (logs.read) asks
        for this, or a row written before older-stamped rows could fall out of every page.
        Step 1 slice 3: `file_done`, when given, is called once for each file read whole and accepted (never for the
        file a `stop_check` cut), so a caller that counts per file keeps only the counts of files read whole.
        scan3: the stop check is asked before the cancel check, so a read whose time ran out is cut, with the files it
        read whole, rather than raised by a cancel check that also watches the deadline (a real Stop still raises at
        the first check where the time is not out). `time_left`, with a stop check: the seconds left until the stop
        check would say stop (the caller's clock); the read also stops when that is less than the largest drop of it
        between two of this read's own checks: its slowest step so far (a piece, the wait for the locks, the decoding
        between two checks), so the next step cannot outlast what is left."""
        limit = _positive_int(limit, "limit", maximum=MAX_LOG_QUERY_RECORDS)
        if match is not None and not callable(match):
            raise TypeError("match must be callable")
        if stop_check is not None and not callable(stop_check):
            raise TypeError("stop_check must be callable")
        if time_left is not None and not callable(time_left):
            raise TypeError("time_left must be callable")
        if stop_check is not None and time_left is not None:
            asked_stop, pace = stop_check, {"left": None, "slowest": 0.0}

            def stop_check() -> bool:  # scan3 (ii): the caller's stop, or the time left under the slowest step.
                if asked_stop():
                    return True
                left = time_left()
                if pace["left"] is not None:
                    pace["slowest"] = max(pace["slowest"], pace["left"] - left)
                pace["left"] = left
                return left < pace["slowest"]
        if file_done is not None and not callable(file_done):
            raise TypeError("file_done must be callable")
        if not isinstance(newest_by_time, bool):
            raise TypeError("newest_by_time must be a boolean")
        if since_ns is not None and (type(since_ns) is not int or since_ns < 0):
            raise ValueError("since_ns must be a non-negative integer")
        seen = {"files_read": 0, "files_skipped_by_time": 0, "oldest_ns": None, "newest_ns": None,
                "cut_by_limit": False, "cut_by_time": False}
        # scan2 (N1): this read's own work, integers: pieces read, their bytes (a .gz's decompressed), and the ms spent
        # waiting for the log's locks (the listing's and each piece's), reading under them (and a .gz's pieces) and
        # decoding rows. Filled into `seen` (counted()) wherever coverage is. And what the read meant to do and why it
        # stopped short: files_listed, the files it meant to read (after the since skip); files_skipped_older, those the
        # since skip left out (= files_skipped_by_time, kept for its readers; G4: a listed file gone before its read
        # leaves files_listed, so a complete read has files_read == files_listed); cut_reason, one word beside
        # cut_by_time (which keeps its meaning): "none", or the first cut's reason: "time" (the stop check said stop,
        # also while a moved file was looked for or followed), "moved" (a file's bytes up to its fixed end could not
        # all be read: moved and not followed, shorter, an identity reused, a .gz gone or short), "lock" (the wait for
        # the log's locks ran out). Names agreed with cut1's logs.read row.
        seen.update(files_listed=0, files_skipped_older=0, cut_reason="none", pieces=0, bytes_read=0, lock_wait_ms=0,
                    read_ms=0, decode_ms=0)
        work = {"pieces": 0, "bytes_read": 0, "lock_wait": 0.0, "read": 0.0, "decode": 0.0, "held_at": 0.0}

        def counted() -> dict[str, Any]:
            seen.update(pieces=work["pieces"], bytes_read=work["bytes_read"],
                        lock_wait_ms=round(work["lock_wait"] * 1000), read_ms=round(work["read"] * 1000),
                        decode_ms=round(work["decode"] * 1000))
            return seen
        if coverage is not None:
            coverage.update(seen)  # Also when there is no log yet: nothing read, nothing cut.
        if not isinstance(include_archives, bool):
            raise TypeError("include_archives must be a boolean")
        if cancel_check is not None and not callable(cancel_check):
            raise TypeError("cancel_check must be callable")
        if on_invalid_json is not None and not callable(on_invalid_json):
            raise TypeError("on_invalid_json must be a callable")
        if event_type is not None:
            _identifier(event_type, "event_type")
        if correlation is not None and not isinstance(correlation, Mapping):
            raise TypeError("correlation must be a mapping")
        expected = dict(correlation or {})
        records: list[dict[str, Any]] = []
        if not self.log_root.exists():
            return ()
        live = None  # The live file's identity, size and first line, taken under the listing's locks.
        asked = time.perf_counter()
        with self._read_locks(stop_check) as held:  # scan1 (S2): a wait bounded by the request's time.
            work["lock_wait"] += time.perf_counter() - asked
            if held:  # scan1 (6): under the locks, only the directory read and the live file's look.
                self._prepare_root()
                found = [*self.log_root.glob("operations.*.jsonl.gz"),
                         *self.log_root.glob("operations.*.jsonl.pending")] if include_archives else []
                try:
                    with self.path.open("rb") as source:
                        status = os.fstat(source.fileno())
                        live = ((status.st_dev, status.st_ino), status.st_size,
                                source.readline(self.max_record_bytes + 2))
                except FileNotFoundError:
                    pass
        if not held:  # The time ran out waiting for a writer: nothing read, and said.
            seen["cut_by_time"], seen["cut_reason"] = True, "lock"
            if coverage is not None:
                coverage.update(counted())
            return ()
        # The sort with no lock held; each file's stop check comes before it is read. A .pending listed with its .gz
        # is one file caught mid-compression (the .gz published, the .pending not yet removed): only the .gz is read.
        compressed = {path.name[: -len(".gz")] for path in found if path.name.endswith(".gz")}
        found = [path for path in found
                 if not (path.name.endswith(".pending") and path.name[: -len(".pending")] in compressed)]
        paths = [self.path] if live is not None else []
        paths.extend(sorted(found, key=self._archive_key, reverse=True))
        if since_ns is not None:
            kept = [path for path in paths if path == self.path or (archive_stamp_ns(path) or since_ns) >= since_ns]
            seen["files_skipped_by_time"] = seen["files_skipped_older"] = len(paths) - len(kept)
            paths = kept
        seen["files_listed"] = len(paths)
        for index, path in enumerate(paths):
            if stop_check is not None and stop_check():  # scan3 (i): the stop before the cancel check.
                seen["cut_by_time"], seen["cut_reason"] = True, "time"
                break
            if cancel_check is not None:
                cancel_check()
            remaining = limit - len(records)
            file_records: deque[dict[str, Any]] = deque(maxlen=remaining)
            newest: list[tuple[int, int, dict[str, Any]]] = []  # newest_by_time: (time, line, row), oldest on top.
            file_matches = 0
            file_oldest = file_newest = None
            stopped = False
            # scan1 (S1): read a piece at a time, each piece under the locks (a writer waits for one piece, never a
            # whole file); a file renamed or compressed since the listing or mid-read is followed, or cut. JSON
            # decoding and gzip expansion never block new log appends. Archives may expire between files; a
            # diagnostic query then returns the surviving history rather than stopping writers.
            state = {"stopped": False, "gone": False, "why": "time"}
            listed = frozenset(paths)
            lines = (self._file_lines(path, live[0], stop_check, state, live[1], live[2], listed, work)
                     if path == self.path else self._file_lines(path, None, stop_check, state, listed=listed, work=work))
            try:
                with closing(lines):
                    observed_bytes = 0
                    line_number = 0
                    for line in lines:
                        line_number += 1
                        if stop_check is not None and line_number % 128 == 0 and stop_check():
                            stopped = True  # scan3 (i): the stop before the cancel check.
                            break
                        if cancel_check is not None and line_number % 128 == 0:
                            cancel_check()
                        if len(line) > self.max_record_bytes + 1:
                            raise OperationDebugLogReadError(
                                "operation log record exceeds max_record_bytes"
                            )
                        observed_bytes += len(line)
                        if observed_bytes > self.max_file_bytes:
                            raise OperationDebugLogReadError(
                                "operation log exceeds max_file_bytes"
                            )
                        if not line.strip():
                            continue
                        try:
                            decoding = time.perf_counter()
                            record = json.loads(line.decode("utf-8"))
                            work["decode"] += time.perf_counter() - decoding
                        except (UnicodeDecodeError, json.JSONDecodeError) as error:
                            work["decode"] += time.perf_counter() - decoding  # G3: a failed decode is decode time.
                            if on_invalid_json is not None:
                                on_invalid_json()
                                continue
                            raise OperationDebugLogReadError(
                                "invalid operation log record: "
                                f"{path.name}:{line_number}"
                            ) from error
                        if not isinstance(record, dict):
                            raise OperationDebugLogReadError(
                                "operation log record is not an object"
                            )
                        occurred = record.get("occurred_at_ns")
                        if type(occurred) is int:
                            file_oldest = occurred if file_oldest is None else min(file_oldest, occurred)
                            file_newest = occurred if file_newest is None else max(file_newest, occurred)
                        if (
                            event_type is not None
                            and record.get("event_type") != event_type
                        ):
                            continue
                        actual_correlation = record.get("correlation")
                        if not isinstance(actual_correlation, dict):
                            raise OperationDebugLogReadError(
                                "operation log correlation is invalid"
                            )
                        if any(
                            actual_correlation.get(key) != value
                            for key, value in expected.items()
                        ):
                            continue
                        if match is not None and not match(record):
                            continue
                        file_matches += 1
                        if not newest_by_time:
                            file_records.append(record)
                            continue
                        entry = (occurred if type(occurred) is int else 0, line_number, record)  # Lines differ.
                        if len(newest) < remaining:
                            heapq.heappush(newest, entry)
                        elif entry > newest[0]:
                            heapq.heapreplace(newest, entry)
            except OperationDebugLogReadError:
                raise
            except (OSError, EOFError) as error:
                raise OperationDebugLogReadError(
                    f"cannot read operation log: {path}"
                ) from error
            if state["gone"]:  # An archive gone before its first piece (expired between files): not a cut;
                seen["files_listed"] -= 1  # scan2 (G4): and not a file this read could read.
                continue
            why = "time" if stopped else state["why"]
            stopped = stopped or state["stopped"]  # scan1: the time ran out between pieces or for the locks.
            if stopped:  # A file read in part covers no clear span: it is left out, and the cut said.
                seen["cut_by_time"], seen["cut_reason"] = True, why
                break
            seen["files_read"] += 1
            if file_done is not None:
                file_done()
            if newest_by_time:
                file_records = deque(entry[2] for entry in sorted(newest))
            for value in (file_oldest, file_newest):
                if value is not None:
                    seen["oldest_ns"] = value if seen["oldest_ns"] is None else min(seen["oldest_ns"], value)
                    seen["newest_ns"] = value if seen["newest_ns"] is None else max(seen["newest_ns"], value)
            records = [*file_records, *records]
            if file_matches > remaining:
                seen["cut_by_limit"] = True
            if len(records) == limit:
                if index + 1 < len(paths):
                    seen["cut_by_limit"] = True  # Older files were not read: they may hold more.
                break
        if coverage is not None:
            coverage.update(counted())
        return tuple(records)


class _GzPieces:
    """scan1 (P1): a .gz's bytes, decompressed a piece at a time with no file held open between pieces: each piece of
    compressed bytes is read by its offset (open, seek, read, close) into a decompressor kept in memory, so an
    expiry's delete never meets a reader's open file (Windows), and the work stays linear in the file's size. Members
    and zero padding read as gzip.GzipFile reads them; a damaged file raises as it did (BadGzipFile, EOFError)."""

    def __init__(self, path: Path, piece: int, work: dict[str, Any] | None = None) -> None:
        self.path, self.piece, self.at, self.back = path, piece, 0, b""
        self.inflate, self.pending, self.between = zlib.decompressobj(31), b"", True
        self.work = work  # scan2 (G2): every piece decompressed is counted here (pieces, bytes_read), once.

    def read(self) -> bytes | None:
        """Up to `piece` bytes (more only for bytes put back by _gz_skip); b"" at its end; None: the file is gone."""
        if self.back:
            data, self.back = self.back, b""
            return data
        while True:
            if not self.pending:
                try:
                    with self.path.open("rb") as source:
                        source.seek(self.at)
                        self.pending = source.read(self.piece)
                except FileNotFoundError:
                    return None
                if not self.pending:
                    if self.between:
                        return b""
                    raise EOFError("Compressed file ended before the end-of-stream marker was reached")
                self.at += len(self.pending)
            if self.between:
                self.pending = self.pending.lstrip(b"\0")
                if not self.pending:
                    continue
                self.between = False
            try:
                data = self.inflate.decompress(self.pending, self.piece)
            except zlib.error as error:
                raise gzip.BadGzipFile(f"invalid gzip data: {error}") from error
            if self.inflate.eof:
                self.pending, self.inflate, self.between = self.inflate.unused_data, zlib.decompressobj(31), True
            else:
                self.pending = self.inflate.unconsumed_tail
            if data:
                if self.work is not None:
                    self.work["pieces"] += 1
                    self.work["bytes_read"] += len(data)
                return data


# Step 1 slice 2: Python `logging` lines from AR's own modules (loggers under "agent_rocko") become rows of this log.
LOGGING_ROOT = "agent_rocko"
LOGGING_EVENT_TYPE = "python.logging"
# Loggers whose lines can carry text the log must not hold: "bridge.connectors" logs an OAuth provider's error text
# during a sign-in (connectors/runtime.py). It sits outside LOGGING_ROOT; it is named here so it stays out.
LOGGING_EXCLUDED = ("bridge.connectors",)
_LOGGING_LEVELS = ((logging.CRITICAL, "CRITICAL"), (logging.ERROR, "ERROR"), (logging.WARNING, "WARNING"),
                   (logging.INFO, "INFO"))
_COMPONENT_CHARS = re.compile(r"[^a-z0-9._-]+")
# Review 5c (and the auditor's order with slice 5): the same message logged again from the same place (logger, line)
# within this many seconds is counted, not written; the next row of that message says how many were counted. Different
# messages from one place are each written, at most LOGGING_MESSAGES_PER_PLACE of them a minute (a loop over models,
# each with its own reason, keeps its reasons; a flood from one line stays bounded): past that, they are counted on
# the place and the place's next row says how many. At most LOGGING_PLACES_KEPT messages are remembered.
LOGGING_REPEAT_SECONDS = 60.0
LOGGING_MESSAGES_PER_PLACE = 8
# Review round (9): a place formats at most this many lines a minute (written or counted as repeats); past it, its
# lines are counted without being formatted. The repeat key is a digest of the message's first LOGGING_KEY_CHARS.
LOGGING_FORMATS_PER_PLACE = 4 * LOGGING_MESSAGES_PER_PLACE
LOGGING_KEY_CHARS = 512
LOGGING_PLACES_KEPT = 1024
LOGGING_FRAMES_KEPT = 16


def error_frames(error: BaseException) -> dict[str, Any]:
    """Review 5b: an exception as its class name and its frames as "file-basename:line" (innermost last, at most
    LOGGING_FRAMES_KEPT): no exception text, no source line, no folder. Never raises."""
    try:
        frames = [f"{os.path.basename(frame.filename)[:96]}:{frame.lineno}"
                  for frame in traceback.extract_tb(error.__traceback__)][-LOGGING_FRAMES_KEPT:]
    except Exception:
        frames = []
    return {"type": type(error).__name__[:128], "frames": frames}


class OperationLogHandler(logging.Handler):
    """One handler: each `logging` record becomes a `python.logging` row (component = the logger's name, the level
    kept, the message sanitised by the log's own rules; an exception as its class and frames only). It never raises to
    the code that logged. A line logged while this handler is already writing on the same thread is not written (a
    failing log can't loop), and a line that could not be written goes to logging.lastResort when it is a WARNING or
    higher, so "the log could not be written" is never lost. Repeats from one place are written once a minute."""

    def __init__(self, log) -> None:
        super().__init__(level=logging.INFO)
        self.log = log
        self.previous_level: int | None = None  # The root logger's level before install, put back by remove.
        self._busy = threading.local()
        # Review round (9): (logger, line, digest of the message) -> [last written at, counted since].
        self._places: dict[tuple, list] = {}
        # (logger, line) -> [window start, written in the window, counted total, formatted in the window].
        self._busy_places: dict[tuple[str, int], list] = {}
        self._evicted_counts = 0  # Counts of places pushed out of the bound: written on the next row of any place.
        self._places_lock = threading.Lock()

    def handle(self, record: logging.LogRecord):
        """As logging's own, without the handler lock: the log has its own locks, so no second lock order exists."""
        kept = self.filter(record)
        if isinstance(kept, logging.LogRecord):
            record = kept
        if kept:
            self.emit(record)
        return kept

    def _place(self, place_key, now) -> list:
        """The place's window, a new one each LOGGING_REPEAT_SECONDS. A new window first moves the counts of this
        place's expired messages to the place's total. At most LOGGING_PLACES_KEPT places: past it the oldest is
        pushed out and its count goes to _evicted_counts. Called with the lock held."""
        place = self._busy_places.get(place_key)
        if place is not None and now - place[0] < LOGGING_REPEAT_SECONDS:
            return place
        if place is None:
            if len(self._busy_places) >= LOGGING_PLACES_KEPT:
                oldest = min(self._busy_places, key=lambda name: self._busy_places[name][0])
                self._evicted_counts += self._busy_places.pop(oldest)[2]
            place = self._busy_places[place_key] = [now, 0, 0, 0]
            return place
        for key in [key for key, kept in self._places.items()
                    if key[:2] == place_key and now - kept[0] >= LOGGING_REPEAT_SECONDS]:
            place[2] += self._places.pop(key)[1]
        place[0], place[1], place[3] = now, 0, 0
        return place

    def _admit(self, record: logging.LogRecord) -> bool:
        """Review round (9): False when the place's line is counted without being formatted: it already wrote
        LOGGING_MESSAGES_PER_PLACE rows or formatted LOGGING_FORMATS_PER_PLACE lines in this minute."""
        with self._places_lock:
            place = self._place((record.name, record.lineno), time.monotonic())
            if place[1] >= LOGGING_MESSAGES_PER_PLACE or place[3] >= LOGGING_FORMATS_PER_PLACE:
                place[2] += 1
                return False
            place[3] += 1
            return True

    def _repeats(self, record: logging.LogRecord, message: str) -> int | None:
        """None when the line is counted, not written: the same message (by the digest of its first
        LOGGING_KEY_CHARS) from this place wrote a row less than LOGGING_REPEAT_SECONDS ago, or this place already
        wrote LOGGING_MESSAGES_PER_PLACE different messages in this minute. Else how many lines were counted since: of
        this message, plus the place's counted others (and any pushed out of the bounds)."""
        place_key, now = (record.name, record.lineno), time.monotonic()
        digest = hashlib.sha256(message[:LOGGING_KEY_CHARS].encode("utf-8", "replace")).hexdigest()[:32]
        key = (record.name, record.lineno, digest)
        with self._places_lock:
            place = self._place(place_key, now)
            seen = self._places.get(key)
            if seen is not None and now - seen[0] < LOGGING_REPEAT_SECONDS:
                seen[1] += 1
                return None
            if place[1] >= LOGGING_MESSAGES_PER_PLACE:
                place[2] += 1
                return None
            place[1] += 1
            counted = (seen[1] if seen is not None else 0) + place[2] + self._evicted_counts
            place[2], self._evicted_counts = 0, 0
            if seen is None and len(self._places) >= LOGGING_PLACES_KEPT:
                oldest = min(self._places, key=lambda name: self._places[name][0])
                left = self._places.pop(oldest)
                owner = self._busy_places.get(oldest[:2])
                if owner is not None:
                    owner[2] += left[1]
                else:
                    self._evicted_counts += left[1]
            self._places[key] = [now, 0]
            return counted

    @staticmethod
    def _last_resort(record: logging.LogRecord) -> None:
        if record.levelno >= logging.WARNING and logging.lastResort is not None:
            try:
                logging.lastResort.handle(record)
            except Exception:
                pass

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith(LOGGING_EXCLUDED):
            return
        if getattr(self._busy, "on", False):
            self._last_resort(record)
            return
        self._busy.on = True
        try:
            if not self._admit(record):
                return
            message = record.getMessage()
            repeats = self._repeats(record, message if isinstance(message, str) else "")
            if repeats is None:
                return
            level = next((name for number, name in _LOGGING_LEVELS if record.levelno >= number), "DEBUG")
            component = _COMPONENT_CHARS.sub("-", record.name.lower()).strip("-._")[:128] or "python-logging"
            if not _IDENTIFIER.fullmatch(component):
                component = "python-logging"
            details: dict[str, Any] = {"logger": record.name, "function": record.funcName, "line": record.lineno}
            if repeats:
                details["repeats_not_written"] = repeats
            error = record.exc_info[1] if record.exc_info else None
            if isinstance(error, BaseException):
                details["exception"] = error_frames(error)
            self.log.emit(level=level, event_type=LOGGING_EVENT_TYPE, component=component,
                          message=message if isinstance(message, str) and message.strip() else record.name,
                          details=details)
        except Exception:
            self._last_resort(record)
        finally:
            self._busy.on = False


def install_logging_handler(log) -> OperationLogHandler | None:
    """Puts the one OperationLogHandler on AR's own logger, pointing at `log` (a second call points it at the newer
    log; it never adds a second handler). AR's loggers then pass INFO and up to it. Called by the serve start only
    (review 5d); remove_logging_handler() takes it off. It never raises."""
    if log is None:
        return None
    try:
        logger = logging.getLogger(LOGGING_ROOT)
        for handler in logger.handlers:
            if isinstance(handler, OperationLogHandler):
                handler.log = log
                return handler
        handler = OperationLogHandler(log)
        handler.previous_level = logger.level
        logger.addHandler(handler)
        if logger.level == logging.NOTSET or logger.level > logging.INFO:
            logger.setLevel(logging.INFO)
        return handler
    except Exception:
        return None


def remove_logging_handler() -> bool:
    """Takes the OperationLogHandler off AR's logger and puts the logger's level back. True when one was there."""
    logger = logging.getLogger(LOGGING_ROOT)
    found = False
    for handler in list(logger.handlers):
        if isinstance(handler, OperationLogHandler):
            logger.removeHandler(handler)
            if handler.previous_level is not None:
                logger.setLevel(handler.previous_level)
            found = True
    return found


__all__ = [
    "DEFAULT_MAX_LOG_COLLECTION_ITEMS",
    "DEFAULT_MAX_LOG_DEPTH",
    "DEFAULT_MAX_LOG_FILE_BYTES",
    "DEFAULT_MAX_LOG_RECORD_BYTES",
    "DEFAULT_MAX_LOG_STRING_CHARS",
    "DEFAULT_RETAINED_LOG_ARCHIVES",
    "DEFAULT_LOG_DISK_CAP_MB",
    "DEFAULT_LOG_HISTORY_DAYS",
    "LOG_CAP_SHARES",
    "LOG_DISK_CAP_MB_ENV",
    "LOG_HISTORY_DAYS_ENV",
    "MAX_LOG_QUERY_RECORDS",
    "RETENTION_RULE_NAME",
    "RETENTION_RULE_UNREADABLE",
    "OPERATION_DEBUG_EVENT_SCHEMA_VERSION",
    "OperationDebugLog",
    "OperationDebugLogError",
    "OperationDebugLogReadError",
    "OperationLogHandler",
    "error_frames",
    "install_logging_handler",
    "remove_logging_handler",
    "TASK_ID_KINDS",
    "TASK_ID_QUALIFIERS",
    "archive_stamp_ns",
    "current_task_ids",
    "link_ids",
    "log_disk_cap_bytes",
    "log_history_days",
    "read_retention_rule",
    "write_retention_rule",
    "task_ids",
]
