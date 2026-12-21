"""Community self-healing: preferences, hygiene and PR text for upstream bug-fix pull requests.

An Agent Rocko installation that fixed a bug locally may offer that fix back to
the upstream project as a pull request from the person's own GitHub fork.  This
module holds every check that does not need the network:

* the person's contribution preferences (``off`` / ``ask`` / ``auto_draft`` /
  ``auto_ready``), stored atomically under the installation's state folder;
* a strict file allowlist, so only reviewed source paths can ever leave;
* a secret scan (hard refusal, naming only the rule) and local path scrubbing;
* a deterministic fix fingerprint and duplicate open-PR detection;
* the PR body text.

The GitHub calls live in ``connectors.providers`` (``contribute_upstream_fix``);
the approval card rules in ``task_execution_authorization``.  Nothing here ever
pushes to an upstream branch or merges anything.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import threading
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from .chat_secret_guard import detect_known_provider_secret, detect_unvaulted_secret, plausible_secret
from .connectors.access_rules import valid_github_repository
from .connectors.core import ConnectorError, ConnectorPolicyError

__all__ = [
    "AUTO_MODES", "BUG_FINGERPRINT_MARKER", "BUG_TITLE_PREFIX", "COMMENT_DISCUSSION_ACTION",
    "COMMENT_ISSUE_ACTION", "CONTRIBUTE_ACTION", "MODES", "PREFERENCES_FILE",
    "READ_PREFERENCES_ACTION", "REPORT_BUG_ACTION", "SET_PREFERENCES_ACTION", "UPDATE_ISSUE_ACTION",
    "UpstreamContributionError",
    "UpstreamContributionPreferencesStore", "active_preferences", "apply_contribution_edits",
    "bug_report_approval_preview",
    "build_upstream_bug_body", "build_upstream_bug_comment", "build_upstream_pr_body",
    "compute_bug_fingerprint", "compute_fix_fingerprint", "contribution_approval_preview",
    "contribution_needs_card", "discussion_needs_card", "extract_patched_scan_regions",
    "extract_workspace_allowlisted_changes", "find_duplicate_open_bug_issue",
    "find_duplicate_open_pr", "normalize_preference_changes", "preference_change_needs_card",
    "prepare_bug_report", "register_active_preferences_store", "scan_and_scrub_contribution",
    "scrub_local_paths", "upstream_action_needs_card", "validate_contribution_files",
]

MODES = ("off", "ask", "auto_draft", "auto_ready")
AUTO_MODES = frozenset({"auto_draft", "auto_ready"})
DEFAULT_UPSTREAM_REPOSITORY = "aivrar/AgentRocko"
DEFAULT_UPSTREAM_BASE_BRANCH = "main"
PREFERENCES_FILE = "upstream_contribution_preferences.json"
MANIFEST_FILE = "artifact-manifest.json"
PREFERENCE_FIELDS = ("mode", "upstream_repository", "upstream_base_branch", "dedupe_open_prs",
                     "include_verification_evidence", "account_id")

# Connector service action names (connectors.invoke / connectors.manage).
CONTRIBUTE_ACTION = "github.contribute_upstream_fix"
REPORT_BUG_ACTION = "github.report_upstream_bug"
COMMENT_DISCUSSION_ACTION = "github.comment_discussion"
COMMENT_ISSUE_ACTION = "github.comment_issue"
UPDATE_ISSUE_ACTION = "github.update_issue"
READ_PREFERENCES_ACTION = "upstream_contribution_preferences"
SET_PREFERENCES_ACTION = "set_upstream_contribution_preferences"

ALLOWED_PREFIXES = ("src/", "tests/", "packaging/", "config/product/", "contracts/", "native/")
ALLOWED_ROOT_FILES = ("agent-rocko.sh", "pyproject.toml", "README.md", "CONTRIBUTING.md")
MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 30
MAX_EDITS_PER_FILE = 32
MAX_TEXT = {"title": 200, "summary": 8000, "root_cause": 8000, "verification_summary": 8000}
MAX_BUG_TEXT = {
    "title": 200, "summary": 8000, "repro_steps": 8000, "expected_behavior": 4000,
    "actual_behavior": 4000, "diagnostics": 8000, "component": 120,
}

FINGERPRINT_MARKER = "<!-- ar-fix-fingerprint:{} -->"
FILES_MARKER = "<!-- ar-fix-files:{} -->"
TITLE_PREFIX = "[ar-fix]"
BUG_FINGERPRINT_MARKER = "<!-- ar-bug-fingerprint:{} -->"
BUG_TITLE_PREFIX = "[ar-bug]"
_FINGERPRINT_IN_BODY = re.compile(r"<!-- ar-fix-fingerprint:([0-9a-f]{12}) -->")
_BUG_FINGERPRINT_IN_BODY = re.compile(r"<!-- ar-bug-fingerprint:([0-9a-f]{12}) -->")
_FILES_IN_BODY = re.compile(r"<!-- ar-fix-files:([^>\n]*) -->")
_BLOCKED_COMPONENTS = frozenset({".git", "linux-state", "linux-runtime"})
_BLOCKED_SUFFIXES = (".key", ".pem", ".pfx", ".log", ".vhdx")
_BLOCKED_INFIXES = (".sqlite", ".tar")
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9_.:-]{0,64}\Z")
_SAFE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/@~^-]{0,199}\Z")
_ALLOWED_CONTROLS = frozenset("\t\n\r\f")


class UpstreamContributionError(ConnectorError):
    """A contribution request was refused before anything reached GitHub."""


class UpstreamPreferencesConflict(ConnectorError):
    """The preference view changed since it was read."""


def _sha256_json(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _thaw(value: Any, depth: int = 16) -> Any:
    """Plain copies of frozen service payloads (MappingProxyType / tuple)."""
    if depth < 0:
        raise UpstreamContributionError("Contribution request is nested too deeply")
    if isinstance(value, Mapping):
        return {key: _thaw(item, depth - 1) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item, depth - 1) for item in value]
    return value


# --- preferences ------------------------------------------------------------------------------------------------

def _valid_branch(value: Any) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= 255 and value != "@"
            and not value.startswith(("-", "/")) and not value.endswith((".", "/"))
            and ".." not in value and "@{" not in value
            and not any(ch.isspace() or unicodedata.category(ch) in {"Cc", "Cs"} or ch in "~^:?*[\\"
                        for ch in value)
            and all(part and not part.startswith(".") and not part.endswith(".lock")
                    for part in value.split("/")))


def _repository(value: Any) -> str:
    if not isinstance(value, str):
        raise UpstreamContributionError("upstream_repository must be owner/repository")
    owner, slash, repo = value.strip().partition("/")
    if not slash or not valid_github_repository(owner, repo):
        raise UpstreamContributionError("upstream_repository must be an exact owner/repository name")
    return f"{owner}/{repo}"


def _branch(value: Any, name: str = "upstream_base_branch") -> str:
    text = value.strip() if isinstance(value, str) else value
    if not _valid_branch(text):
        raise UpstreamContributionError(f"{name} must be a safe branch name")
    return text


def _flag(value: Any, name: str) -> bool:
    if type(value) is not bool:
        raise UpstreamContributionError(f"{name} must be true or false")
    return value


def normalize_preference_changes(changes: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a partial preference update; unknown fields are refused."""
    if not isinstance(changes, Mapping):
        raise UpstreamContributionError("Preferences must be an object")
    changes = _thaw(changes)
    extra = set(changes) - set(PREFERENCE_FIELDS)
    if extra:
        raise UpstreamContributionError("Unsupported preference fields: " + ", ".join(sorted(extra)[:10]))
    result: dict[str, Any] = {}
    if "mode" in changes:
        if changes["mode"] not in MODES:
            raise UpstreamContributionError("mode must be off, ask, auto_draft or auto_ready")
        result["mode"] = changes["mode"]
    if "upstream_repository" in changes:
        result["upstream_repository"] = _repository(changes["upstream_repository"])
    if "upstream_base_branch" in changes:
        result["upstream_base_branch"] = _branch(changes["upstream_base_branch"])
    for name in ("dedupe_open_prs", "include_verification_evidence"):
        if name in changes:
            result[name] = _flag(changes[name], name)
    if "account_id" in changes:
        account = changes["account_id"]
        if not isinstance(account, str) or not _ACCOUNT_ID.fullmatch(account.strip()):
            raise UpstreamContributionError("account_id must be a connected account id or empty")
        result["account_id"] = account.strip()
    return result


def _manifest_defaults(manifest_path: Path | None) -> dict[str, Any]:
    repository, branch = DEFAULT_UPSTREAM_REPOSITORY, DEFAULT_UPSTREAM_BASE_BRANCH
    source_revision = ""
    if manifest_path is not None:
        try:
            with open(manifest_path, encoding="utf-8-sig") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError):
            manifest = None
        if isinstance(manifest, Mapping):
            try:
                repository = _repository(manifest.get("upstream_repository", repository))
            except UpstreamContributionError:
                pass
            if _valid_branch(manifest.get("upstream_base_branch")):
                branch = manifest["upstream_base_branch"]
            revision = manifest.get("source_revision")
            if isinstance(revision, str) and re.fullmatch(r"[0-9a-fA-F]{7,64}", revision):
                source_revision = revision.lower()
    return {"mode": "ask", "upstream_repository": repository, "upstream_base_branch": branch,
            "dedupe_open_prs": True, "include_verification_evidence": True, "account_id": "",
            "_source_revision": source_revision}


def _default_manifest_path() -> Path | None:
    configured = os.environ.get("AR_ARTIFACT_MANIFEST", "").strip()
    if configured:
        return Path(configured)
    candidate = Path(__file__).resolve().parents[2] / MANIFEST_FILE
    return candidate if candidate.is_file() else None


class UpstreamContributionPreferencesStore:
    """``<state_dir>/upstream_contribution_preferences.json`` with manifest-derived defaults."""

    def __init__(self, state_dir: str | Path, *, manifest_path: str | Path | None = None) -> None:
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / PREFERENCES_FILE
        self.manifest_path = Path(manifest_path) if manifest_path is not None else _default_manifest_path()
        self._lock = threading.RLock()

    def defaults(self) -> dict[str, Any]:
        defaults = _manifest_defaults(self.manifest_path)
        defaults.pop("_source_revision")
        return defaults

    def source_revision(self) -> str:
        return _manifest_defaults(self.manifest_path)["_source_revision"]

    def load(self) -> dict[str, Any]:
        """Effective preferences and a compare-and-swap token."""
        current = self._load()
        return {**current, "revision": _sha256_json(current)}

    def _load(self) -> dict[str, Any]:
        """A damaged file fails closed to mode off until it is saved again."""
        with self._lock:
            defaults = self.defaults()
            try:
                raw = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return {**defaults, "saved": False}
            except (OSError, UnicodeError):
                return {**defaults, "mode": "off", "saved": False, "load_error": "unreadable"}
            try:
                saved = json.loads(raw)
                if not isinstance(saved, Mapping):
                    raise ValueError
                changes = normalize_preference_changes(
                    {key: value for key, value in saved.items() if key in PREFERENCE_FIELDS})
            except (ValueError, UpstreamContributionError):
                return {**defaults, "mode": "off", "saved": False, "load_error": "invalid"}
            return {**defaults, **changes, "saved": True}

    def save(self, changes: Mapping[str, Any], *, expected_revision: str | None = None,
             authorize: Callable[[Mapping[str, Any], Mapping[str, Any]], None] | None = None) -> dict[str, Any]:
        checked = normalize_preference_changes(changes)
        with self._lock:
            current = self.load()
            if expected_revision is not None and expected_revision != current["revision"]:
                raise UpstreamPreferencesConflict("Upstream preferences changed. Refresh Settings and review your edits before saving again.")
            if authorize is not None:
                authorize(current, checked)
            merged = {key: current[key] for key in PREFERENCE_FIELDS}
            merged.update(checked)
            self.state_dir.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(prefix=".upstream-preferences-", suffix=".tmp",
                                                 dir=str(self.state_dir))
            try:
                with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                    json.dump(merged, stream, indent=2, sort_keys=True)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            except BaseException:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
                raise
            return self.load()


_ACTIVE_STORE: UpstreamContributionPreferencesStore | None = None
_ACTIVE_LOCK = threading.Lock()


def register_active_preferences_store(store: UpstreamContributionPreferencesStore | None) -> None:
    """The running app's store, read by approval-card rules that have no connector manager at hand."""
    global _ACTIVE_STORE
    with _ACTIVE_LOCK:
        _ACTIVE_STORE = store


def active_preferences() -> dict[str, Any] | None:
    with _ACTIVE_LOCK:
        store = _ACTIVE_STORE
    return None if store is None else store.load()


def preference_change_needs_card(current: Mapping[str, Any], changes: Mapping[str, Any]) -> bool:
    """Check changes that require the person's card against the current settings."""
    try:
        checked = normalize_preference_changes(changes)
    except (UpstreamContributionError, RecursionError):
        return True  # Fail closed; the service refuses it anyway.
    mode = checked.get("mode", current.get("mode"))
    if mode != current.get("mode") and (mode in AUTO_MODES or current.get("mode") == "off"):
        return True
    if ("upstream_repository" in checked
            and checked["upstream_repository"].casefold() != str(current.get("upstream_repository", "")).casefold()):
        return True
    protected = {"upstream_base_branch", "account_id"}
    if current.get("mode") in AUTO_MODES or checked.get("mode") in AUTO_MODES:
        protected.update(("dedupe_open_prs", "include_verification_evidence"))
    return any(key in checked and checked[key] != current.get(key) for key in protected)


def contribution_needs_card(preferences: Mapping[str, Any], arguments: Any) -> bool:
    """``ask`` (and anything not automatic) needs the card; so does an upstream override."""
    if preferences.get("mode") not in AUTO_MODES:
        return True
    if isinstance(arguments, Mapping) and "upstream_repository" in arguments:
        try:
            override = _repository(arguments["upstream_repository"])
        except UpstreamContributionError:
            return True
        return override.casefold() != str(preferences.get("upstream_repository", "")).casefold()
    return False


def discussion_needs_card(preferences: Mapping[str, Any], arguments: Any) -> bool:
    """Discussion comments skip the card only in auto_draft/auto_ready targeting the configured upstream repo."""
    if preferences.get("mode") not in AUTO_MODES:
        return True
    if not isinstance(arguments, Mapping):
        return True
    owner = arguments.get("owner")
    repo = arguments.get("repo")
    if not isinstance(owner, str) or not isinstance(repo, str) or not owner.strip() or not repo.strip():
        return True
    try:
        target = _repository(f"{owner.strip()}/{repo.strip()}")
    except UpstreamContributionError:
        return True
    return target.casefold() != str(preferences.get("upstream_repository", "")).casefold()


def upstream_action_needs_card(action: Any, payload: Any) -> bool:
    """Decide the dynamic card rule for a connectors.invoke payload; unknown state fails closed."""
    try:
        preferences = active_preferences()
    except Exception:  # A damaged store must not let an agent skip the card.
        return True
    if preferences is None:
        preferences = {"mode": "ask"}
    if action in {CONTRIBUTE_ACTION, REPORT_BUG_ACTION}:
        arguments = payload.get("arguments") if isinstance(payload, Mapping) else None
        return contribution_needs_card(preferences, arguments)
    if action in {COMMENT_DISCUSSION_ACTION, COMMENT_ISSUE_ACTION, UPDATE_ISSUE_ACTION}:
        arguments = payload.get("arguments") if isinstance(payload, Mapping) else None
        return discussion_needs_card(preferences, arguments)
    if action == SET_PREFERENCES_ACTION:
        if not isinstance(payload, Mapping):
            return True
        changes = preference_action_fields(payload)
        if changes is None:
            return True
        changes.pop("expected_revision", None)
        return preference_change_needs_card(preferences, changes)
    return True


def preference_action_fields(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Accept a flat or nested preference action, without connector selection."""
    fields = {key: value for key, value in payload.items() if key not in {"action", "connection_id"}}
    if "arguments" not in fields:
        return fields
    arguments = fields["arguments"]
    if len(fields) != 1 or not isinstance(arguments, Mapping):
        return None
    return {key: value for key, value in arguments.items() if key != "connection_id"}


# --- file allowlist ---------------------------------------------------------------------------------------------

def _contribution_path(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 1000:
        raise UpstreamContributionError("Each file needs a repository-relative path")
    if value.startswith("/") or "\\" in value or ":" in value:
        raise UpstreamContributionError("Use a repository-relative Git path with forward slashes")
    if any(unicodedata.category(ch) in {"Cc", "Cs"} for ch in value):
        raise UpstreamContributionError("File paths must not contain control characters")
    path = value
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise UpstreamContributionError("Path traversal or empty path parts are not allowed")
    lowered = [part.lower() for part in parts]
    name = lowered[-1]
    if (any(part in _BLOCKED_COMPONENTS for part in lowered) or any(part.startswith(".env") for part in lowered)
            or name.endswith(_BLOCKED_SUFFIXES) or any(infix in name for infix in _BLOCKED_INFIXES)):
        raise UpstreamContributionError("This file type or location may never be contributed")
    if not (path in ALLOWED_ROOT_FILES or path.startswith(ALLOWED_PREFIXES)):
        raise UpstreamContributionError("Path is outside the contribution allowlist")
    return path


def _content(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise UpstreamContributionError(f"{path}: content must be UTF-8 text")
    try:
        raw = value.encode("utf-8")
    except UnicodeEncodeError:
        raise UpstreamContributionError(f"{path}: content is not valid UTF-8 text") from None
    if len(raw) > MAX_FILE_BYTES:
        raise UpstreamContributionError(f"{path}: content is larger than the {MAX_FILE_BYTES // 1024} KiB limit")
    if any(ord(ch) < 32 and ch not in _ALLOWED_CONTROLS for ch in value):
        raise UpstreamContributionError(f"{path}: binary content (NUL or control bytes) is not allowed")
    return value


def _validate_edits(edits: Any, label: str) -> list[dict[str, str]]:
    if not isinstance(edits, list) or not edits:
        raise UpstreamContributionError(f"{label}: edits must be a non-empty list of find/replacement objects")
    if len(edits) > MAX_EDITS_PER_FILE:
        raise UpstreamContributionError(f"{label}: at most {MAX_EDITS_PER_FILE} edits per file are allowed")
    normalized: list[dict[str, str]] = []
    for edit_index, item in enumerate(edits, start=1):
        if not isinstance(item, Mapping) or set(item) - {"find", "replacement"}:
            raise UpstreamContributionError(f"{label}.edits[{edit_index}] must contain only find and replacement")
        find = _content(item.get("find"), f"{label}.edits[{edit_index}].find")
        if not find:
            raise UpstreamContributionError(f"{label}.edits[{edit_index}].find must be non-empty")
        replacement = _content(item.get("replacement"), f"{label}.edits[{edit_index}].replacement")
        normalized.append({"find": find, "replacement": replacement})
    return normalized


def apply_contribution_edits(original: str, edits: Any, *, path: str) -> str:
    """Apply exact unique find/replacement edits to a UTF-8 file; refuses missing or ambiguous spans."""
    current = _content(original, path)
    checked = _validate_edits(edits, path)
    for edit_index, edit in enumerate(checked, start=1):
        needle = edit["find"]
        first = current.find(needle)
        if first == -1:
            raise UpstreamContributionError(f"{path}: edit #{edit_index} target text was not found in the file")
        # Count overlapping occurrences too (str.count only counts non-overlapping matches).
        matches = 1
        pos = first
        while (pos := current.find(needle, pos + 1)) != -1:
            matches += 1
        if matches > 1:
            raise UpstreamContributionError(
                f"{path}: edit #{edit_index} target text matched {matches} times; include more surrounding context"
            )
        current = current.replace(needle, edit["replacement"], 1)
    return _content(current, path)


def validate_contribution_files(files: Any) -> list[dict[str, Any]]:
    """Normalized ``[{path, action, content?|edits?}]``; refuses anything off the allowlist."""
    files = _thaw(files)
    if not isinstance(files, list) or not files:
        raise UpstreamContributionError("files must list at least one changed file")
    if len(files) > MAX_FILES:
        raise UpstreamContributionError(f"A contribution may change at most {MAX_FILES} files")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, row in enumerate(files, start=1):
        if not isinstance(row, Mapping) or set(row) - {"path", "action", "content", "edits"}:
            raise UpstreamContributionError(
                f"files[{index}] must be an object with path, action, and content or edits"
            )
        path = _contribution_path(row.get("path"))
        label = f"file #{index}"
        if path.casefold() in seen:
            raise UpstreamContributionError(f"{label} is listed more than once")
        seen.add(path.casefold())
        has_edits = "edits" in row and row.get("edits") is not None
        has_content = "content" in row and row.get("content") is not None
        action = row.get("action", "patch" if has_edits and not has_content else "upsert")
        if action == "upsert":
            if has_edits:
                raise UpstreamContributionError(f"{label}: use action 'patch' for edits or supply full content for upsert")
            result.append({"path": path, "action": "upsert", "content": _content(row.get("content"), label)})
        elif action == "patch":
            if has_content:
                raise UpstreamContributionError(f"{label}: a patch carries edits, not full content")
            result.append({"path": path, "action": "patch", "edits": _validate_edits(row.get("edits"), label)})
        elif action == "delete":
            if row.get("content") not in (None, "") or has_edits:
                raise UpstreamContributionError(f"{label}: a delete carries no content or edits")
            result.append({"path": path, "action": "delete"})
        else:
            raise UpstreamContributionError(f"files[{index}].action must be upsert, patch, or delete")
    return result


def _git(repo_root: Path, *args: str) -> bytes:
    completed = subprocess.run(["git", "-C", str(repo_root), *args], shell=False, capture_output=True,
                               timeout=60, check=False)
    if completed.returncode != 0:
        raise UpstreamContributionError("git could not list the workspace changes")
    return completed.stdout


def extract_workspace_allowlisted_changes(repo_root: str | Path, base_ref: str | None = None) -> dict[str, Any]:
    """Read-only: the allowlisted files that differ from ``base_ref`` (default HEAD), plus untracked ones."""
    root = Path(repo_root).resolve(strict=True)
    ref = "HEAD" if base_ref is None else base_ref
    if not isinstance(ref, str) or not _SAFE_REF.fullmatch(ref) or ".." in ref:
        raise UpstreamContributionError("base_ref must be a safe git revision")
    entries: list[tuple[str, str]] = []
    fields = _git(root, "diff", "--name-status", "--no-renames", "-z", ref, "--").split(b"\0")
    for status, raw in zip(fields[0::2], fields[1::2]):
        if status:
            entries.append((status.decode("ascii", "replace")[:1], raw.decode("utf-8", "surrogateescape")))
    for raw in _git(root, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if raw:
            entries.append(("A", raw.decode("utf-8", "surrogateescape")))
    files: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    # An untracked replacement for a staged deletion is an upsert.
    for name, status in sorted({name: status for status, name in entries}.items()):
        try:
            path = _contribution_path(name)
            target = root
            parts = PurePosixPath(path).parts
            for index, part in enumerate(parts):
                target /= part
                try:
                    info = target.lstat()
                except FileNotFoundError:
                    if status == "D":
                        break
                    raise
                if (stat.S_ISLNK(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    raise UpstreamContributionError("Symlinks and reparse points are outside the workspace read policy")
                if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
                    raise UpstreamContributionError("A parent path is not a directory")
            if status == "D":
                files.append({"path": path, "action": "delete"})
                continue
            if not stat.S_ISREG(info.st_mode):
                raise UpstreamContributionError(f"{path} is not a regular file")
            with target.open("rb", buffering=0) as stream:
                data = stream.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES or b"\0" in data:
                raise UpstreamContributionError(
                    f"{path} is binary or larger than the {MAX_FILE_BYTES // 1024} KiB limit"
                )
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                raise UpstreamContributionError(f"{path} is not UTF-8 text") from None
            files.append({"path": path, "action": "upsert", "content": _content(text, path)})
        except UpstreamContributionError as error:
            skipped.append({"path": name[:300], "reason": str(error)[:300]})
        except OSError:
            skipped.append({"path": name[:300], "reason": "The workspace file could not be read"})
    if len(files) > MAX_FILES:
        raise UpstreamContributionError(f"A contribution may change at most {MAX_FILES} files")
    return {"files": validate_contribution_files(files) if files else [], "skipped": skipped, "base_ref": ref}


# --- secrets and local paths ------------------------------------------------------------------------------------

_PATH_START = r"(?<![\w/\\.:@%?=&-])"
_HOME_PATH = (r"(?:[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"'`<>]+"
              r"|/(?:home|Users)/[^/\s\"'`<>]+|/root(?=/|[\s\"'`<>\])]|$))")
_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s<>\"'`]+", re.IGNORECASE)
_HOME_PATTERN = re.compile(_PATH_START + _HOME_PATH, re.IGNORECASE)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_QUOTED_CREDENTIAL = re.compile(
    r'"(?:api_key|api_secret|access_token|secret_key|private_key|password|token)"\s*:\s*"([^"]{12,})"',
    re.IGNORECASE,
)
_CREDENTIAL_PLACEHOLDER = re.compile(
    r"\$\{[\w.-]+\}|\$\w+|%\w+%|\{\{\s*[\w.-]+\s*\}\}|<[^<>]+>|"
    r"(?:your|example|dummy|sample|placeholder|replace[-_ ]?me|redacted)(?:[-_ ][a-z_ -]+)?|[x*]+",
    re.IGNORECASE,
)
_SOURCE_ASSIGNED_SECRET = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z_][A-Za-z0-9_]*"
    r"(?:token|secret|password|passwd|api_key|access_key|private_key|secret_key|auth_key|_pat)"
    r"|token|secret|password|passwd|pat)(?![A-Za-z0-9_])"
    r"[ \t]*[:=][ \t]*(?P<quote>[\"'`])(?P<value>[^\"'`\r\n]{16,})(?P=quote)",
    re.IGNORECASE | re.ASCII,
)
_DOTTED_IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)+\Z")
_DIGEST_PREFIX = re.compile(r"[a-z][a-z0-9_.-]*:sha(?:256|384|512):\Z", re.IGNORECASE)


def _detect_source_secret(text: str) -> str | None:
    """Detect raw secrets inside source code without flagging ordinary expressions or storage-key IDs."""
    label = detect_known_provider_secret(text)
    if label:
        return label
    for match in _SOURCE_ASSIGNED_SECRET.finditer(text):
        value = match.group("value").strip()
        if not value or _CREDENTIAL_PLACEHOLDER.fullmatch(value):
            continue
        if "{" in value and "}" in value:
            continue
        if _DOTTED_IDENTIFIER.fullmatch(value) or _DIGEST_PREFIX.fullmatch(value):
            continue
        if plausible_secret(value):
            return "credential assignment"
    return None


def extract_patched_scan_regions(original_text: str, patched_text: str, *, context_lines: int = 1) -> str:
    """Return only changed regions (with surrounding context lines) for boundary-safe post-patch scanning."""
    old_lines = original_text.splitlines(keepends=True)
    new_lines = patched_text.splitlines(keepends=True)
    spans: list[tuple[int, int]] = []
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        start = max(0, j1 - context_lines)
        end = min(len(new_lines), j2 + context_lines)
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    return "\n".join("".join(new_lines[start:end]) for start, end in spans)


def _default_repo_roots() -> list[str]:
    return [str(Path(__file__).resolve().parents[2])]


def scrub_local_paths(text: str, repo_roots: Any = None) -> str:
    """Replace the repository folder with ``<repo-root>`` and home folders with ``<user-home>``."""
    if not text:
        return ""
    roots = [str(root) for root in (repo_roots if repo_roots is not None else _default_repo_roots()) if root]
    patterns = []
    for root in sorted(set(roots), key=len, reverse=True):
        stripped = root.rstrip("\\/")
        if len(stripped) < 3:
            continue  # Never treat "/" or "C:" as a repository root.
        pieces = [re.escape(piece) for piece in re.split(r"[\\/]+", stripped)]
        patterns.append(r"[\\/]+".join(pieces) + r"(?![A-Za-z0-9_.-])")
    repo_pattern = "|".join(patterns) or r"(?!)"
    pattern = re.compile(
        rf"(?P<url>{_URL.pattern})|{_PATH_START}(?:(?P<repo>{repo_pattern})|{_HOME_PATH})",
        re.IGNORECASE,
    )
    return pattern.sub(lambda match: match["url"] or ("<repo-root>" if match["repo"] else "<user-home>"), text)


def scan_and_scrub_contribution(*, title: str, summary: str, files: list[Mapping[str, Any]],
                                root_cause: str = "", verification_summary: str = "", pr_body: str = "",
                                repo_roots: Any = None) -> dict[str, str]:
    """Refuse on any secret (naming fields and rules only), then scrub local paths from the PR text."""
    metadata_texts: list[tuple[str, str]] = [("title", title), ("summary", summary), ("root_cause", root_cause),
                                             ("verification_summary", verification_summary), ("pr_body", pr_body)]
    file_texts: list[tuple[str, str]] = []
    for index, row in enumerate(files, start=1):
        values = [row["path"], row.get("content") or ""]
        for edit in row.get("edits") or ():
            if isinstance(edit, Mapping):
                values.extend((edit.get("find") or "", edit.get("replacement") or ""))
        file_texts.extend((f"file #{index}", str(value)) for value in values)
    found: list[str] = []
    for is_source, items in ((False, metadata_texts), (True, file_texts)):
        for where, text in items:
            if not text:
                continue
            label = _detect_source_secret(text) if is_source else detect_unvaulted_secret(text)
            if label:
                found.append(f"{where}: {label}")
            if _PRIVATE_KEY.search(text):
                found.append(f"{where}: PEM private key")
            if any(not _CREDENTIAL_PLACEHOLDER.fullmatch(value.strip()) and value.strip()
                   for value in _QUOTED_CREDENTIAL.findall(text)):
                found.append(f"{where}: quoted credential assignment")
    if found:
        raise ConnectorPolicyError(
            "Possible secret found; nothing was sent. Remove it and try again ("
            + "; ".join(found[:10]) + ")")
    for index, row in enumerate(files, start=1):
        values = [row["path"], row.get("content") or ""]
        for edit in row.get("edits") or ():
            if isinstance(edit, Mapping):
                values.extend((edit.get("find") or "", edit.get("replacement") or ""))
        if any(_HOME_PATTERN.search(_URL.sub("", str(value))) for value in values):
            raise ConnectorPolicyError(f"Local machine path found in file #{index}. Remove it before contributing.")
    return {name: scrub_local_paths(value, repo_roots) for name, value in
            (("title", title), ("summary", summary), ("root_cause", root_cause),
             ("verification_summary", verification_summary))}


# --- fingerprint, duplicates, PR body ---------------------------------------------------------------------------

def normalize_bug_title(value: Any) -> str:
    text = str(value or "").strip()
    if text.lower().startswith(TITLE_PREFIX):
        text = text[len(TITLE_PREFIX):]
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.casefold()).split())


def compute_fix_fingerprint(paths: Any, bug_key: Any) -> str:
    """12 hex characters from the sorted changed paths and the normalized bug title/key."""
    sorted_paths = sorted({str(path) for path in (paths or ())})
    material = json.dumps({"paths": sorted_paths, "bug": normalize_bug_title(bug_key)},
                          sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def files_marker(paths: Any) -> str:
    return FILES_MARKER.format(",".join(sorted({str(path) for path in paths})))


def find_duplicate_open_pr(open_pulls: Any, *, fingerprint: str, title: str, paths: Any) -> dict | None:
    """An open PR carrying this fingerprint, the same normalized title, or the same [ar-fix] file set."""
    wanted_title = normalize_bug_title(title)
    wanted_files = ",".join(sorted({str(path) for path in paths}))
    for pull in open_pulls if isinstance(open_pulls, (list, tuple)) else ():
        if not isinstance(pull, Mapping):
            continue
        body = str(pull.get("body") or "")
        pull_title = str(pull.get("title") or "")
        if fingerprint in _FINGERPRINT_IN_BODY.findall(body):
            return dict(pull)
        if not pull_title.strip().lower().startswith(TITLE_PREFIX):
            continue
        if wanted_title and normalize_bug_title(pull_title) == wanted_title:
            return dict(pull)
        marked = _FILES_IN_BODY.search(body)
        if marked and marked.group(1) == wanted_files:
            return dict(pull)
    return None


def pull_request_title(title: str) -> str:
    title = " ".join(str(title or "").split())
    return title if title.lower().startswith(TITLE_PREFIX) else f"{TITLE_PREFIX} {title}"


def build_upstream_pr_body(*, summary: str, root_cause: str = "", paths: Any, fingerprint: str,
                           source_revision: str = "", verification_summary: str = "",
                           verification_passed: bool = False, include_verification_evidence: bool = True,
                           changes: Any = None) -> str:
    actions = {str(row["path"]): row.get("action", "upsert") for row in (changes or ()) if isinstance(row, Mapping)}
    sorted_paths = sorted({str(path) for path in paths})
    lines = ["## Bug Summary", "", summary.strip() or "_Not provided._", ""]
    if root_cause.strip():
        lines += ["## Root Cause", "", root_cause.strip(), ""]
    lines += ["## Changed Files", ""]
    lines += [f"- `{path}`" + (" (deleted)" if actions.get(path) == "delete" else "") for path in sorted_paths]
    lines.append("")
    if source_revision:
        lines += ["## Shipped Revision", "", f"`source_revision`: `{source_revision}`", ""]
    if include_verification_evidence:
        lines += ["## Verification Evidence", "",
                  f"- Verification passed: {'yes' if verification_passed else 'no'}", ""]
        if verification_summary.strip():
            lines += [verification_summary.strip(), ""]
    lines += ["_Opened by Agent Rocko's community self-healing from a local fix. It was not merged automatically; "
              "please review it like any other contribution._", "",
              FINGERPRINT_MARKER.format(fingerprint), files_marker(sorted_paths)]
    return "\n".join(lines) + "\n"


def branch_slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", normalize_bug_title(title)).strip("-")[:40].strip("-")
    return slug or "fix"


def prepare_contribution(arguments: Mapping[str, Any], preferences: Mapping[str, Any], *,
                         repo_roots: Any = None) -> dict[str, Any]:
    """Every offline check of a contribute_upstream_fix request, in order; returns the plan GitHub calls use."""
    args = _thaw(arguments)
    mode = preferences.get("mode")
    expected_hash = args.get("expected_plan_hash")
    if "expected_plan_hash" in args and (
        not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash)
    ):
        raise UpstreamContributionError("expected_plan_hash must be a SHA-256 digest")
    if mode not in MODES:
        raise ConnectorPolicyError("Upstream contribution preferences are invalid; open Settings to fix them")
    if mode == "off":
        if expected_hash is not None:
            raise ConnectorPolicyError("Stale upstream contribution plan. Contributions are turned off in Settings.")
        raise ConnectorPolicyError("Upstream bug-fix contributions are turned off in Settings; nothing was sent")
    if args.get("verification_passed") is not True:
        raise UpstreamContributionError("Contribute only a verified fix: verification_passed must be true")
    texts: dict[str, str] = {}
    for name, cap in MAX_TEXT.items():
        value = args.get(name, "")
        if not isinstance(value, str) or len(value) > cap:
            raise UpstreamContributionError(f"{name} must be text of at most {cap} characters")
        texts[name] = value.strip()
    if not texts["verification_summary"]:
        raise UpstreamContributionError("A verification_summary of the checks that passed is required")
    if not texts["title"] or "\n" in texts["title"] or "\r" in texts["title"]:
        raise UpstreamContributionError("title must be one non-empty line")
    if not texts["summary"]:
        raise UpstreamContributionError("summary is required")
    upstream = _repository(args.get("upstream_repository", preferences.get("upstream_repository")))
    base_branch = _branch(args.get("upstream_base_branch", preferences.get("upstream_base_branch")))
    if "draft" in args and type(args["draft"]) is not bool:
        raise UpstreamContributionError("draft must be true or false")
    draft = mode == "auto_draft" or bool(args.get("draft", False))
    revision = args.get("source_revision", preferences.get("source_revision", ""))
    if not isinstance(revision, str) or (revision and not re.fullmatch(r"[0-9a-fA-F]{7,64}", revision)):
        raise UpstreamContributionError("source_revision must be a commit or manifest hash")
    bug_key = args.get("bug_key", "")
    if not isinstance(bug_key, str) or len(bug_key) > 200:
        raise UpstreamContributionError("bug_key must be short text")
    files = validate_contribution_files(args.get("files"))
    scrubbed = scan_and_scrub_contribution(title=texts["title"], summary=texts["summary"], files=files,
                                           root_cause=texts["root_cause"],
                                           verification_summary=texts["verification_summary"],
                                           repo_roots=repo_roots)
    paths = [row["path"] for row in files]
    fingerprint = compute_fix_fingerprint(paths, bug_key or scrubbed["title"])
    title = pull_request_title(scrubbed["title"])
    body = build_upstream_pr_body(
        summary=scrubbed["summary"], root_cause=scrubbed["root_cause"], paths=paths, fingerprint=fingerprint,
        source_revision=revision.lower(), verification_summary=scrubbed["verification_summary"],
        verification_passed=True,
        include_verification_evidence=bool(preferences.get("include_verification_evidence", True)),
        changes=files)
    # The finished body is scanned once more: nothing assembled above may carry a secret either.
    scan_and_scrub_contribution(title=title, summary="", files=[], pr_body=body, repo_roots=repo_roots)
    account_id = preferences.get("account_id", "")
    plan_hash = _sha256_json({
        "upstream_repository": upstream, "upstream_base_branch": base_branch, "account_id": account_id,
        "draft": draft, "mode": mode, "title": title,
        "files": sorted((
            row["path"],
            row["action"],
            _sha256_json(row["edits"]) if row["action"] == "patch"
            else hashlib.sha256(row.get("content", "").encode("utf-8")).hexdigest(),
        ) for row in files),
        "body": body, "dedupe_open_prs": bool(preferences.get("dedupe_open_prs", True)),
    })
    if expected_hash is not None and expected_hash != plan_hash:
        raise ConnectorPolicyError("Stale upstream contribution plan. Review the current contribution before approving it again.")
    return {"mode": mode, "upstream_repository": upstream, "upstream_base_branch": base_branch, "draft": draft,
            "account_id": account_id, "plan_hash": plan_hash, "verification_summary": scrubbed["verification_summary"],
            "title": title, "body": body, "files": files, "paths": paths, "fix_fingerprint": fingerprint,
            "branch": f"ar-fix/{branch_slug(scrubbed['title'])}-{fingerprint[:8]}",
            "dedupe_open_prs": bool(preferences.get("dedupe_open_prs", True)),
            "source_revision": revision.lower()}


def contribution_approval_preview(arguments: Mapping[str, Any], preferences: Mapping[str, Any]) -> dict[str, Any]:
    """What the person's approval card shows: no file contents, no secrets, no local paths."""
    if preferences.get("mode") == "off":
        return {"disabled": True, "mode": "off"}
    plan = prepare_contribution(arguments, preferences)
    return {"upstream_repository": plan["upstream_repository"], "upstream_base_branch": plan["upstream_base_branch"],
            "draft": plan["draft"], "title": plan["title"], "files": plan["paths"],
            "file_actions": {row["path"]: row["action"] for row in plan["files"]},
            "verification_passed": True, "verification_summary": plan["verification_summary"],
            "fix_fingerprint": plan["fix_fingerprint"], "branch": plan["branch"],
            "mode": plan["mode"], "account_id": plan["account_id"], "plan_hash": plan["plan_hash"], "disabled": False}


# --- sanitized upstream bug reports (open new issue or comment on existing thread) ------------------------------

def _normalize_bug_report_title(value: Any) -> str:
    text = str(value or "").strip()
    for prefix in (BUG_TITLE_PREFIX, TITLE_PREFIX):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.casefold()).split())


def compute_bug_fingerprint(component: Any, bug_key: Any) -> str:
    """12 hex characters from the normalized component and bug title/key."""
    material = json.dumps({
        "component": _normalize_bug_report_title(component),
        "bug": _normalize_bug_report_title(bug_key),
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def find_duplicate_open_bug_issue(open_issues: Any, *, fingerprint: str, title: str) -> dict | None:
    """An open non-PR issue carrying this bug fingerprint or the same normalized [ar-bug] title."""
    wanted_title = _normalize_bug_report_title(title)
    for issue in open_issues if isinstance(open_issues, (list, tuple)) else ():
        if not isinstance(issue, Mapping) or issue.get("pull_request") is not None:
            continue
        body = str(issue.get("body") or "")
        issue_title = str(issue.get("title") or "")
        if fingerprint in _BUG_FINGERPRINT_IN_BODY.findall(body):
            return dict(issue)
        if issue_title.strip().lower().startswith(BUG_TITLE_PREFIX) and wanted_title:
            if _normalize_bug_report_title(issue_title) == wanted_title:
                return dict(issue)
    return None


def bug_report_title(title: str) -> str:
    cleaned = " ".join(str(title or "").split())
    return cleaned if cleaned.lower().startswith(BUG_TITLE_PREFIX) else f"{BUG_TITLE_PREFIX} {cleaned}"


def build_upstream_bug_body(*, summary: str, repro_steps: str = "", expected_behavior: str = "",
                            actual_behavior: str = "", diagnostics: str = "", component: str = "",
                            fingerprint: str, source_revision: str = "") -> str:
    lines = ["## Summary", "", summary.strip() or "_Not provided._", ""]
    if component.strip():
        lines += ["## Component", "", f"`{component.strip()}`", ""]
    if repro_steps.strip():
        lines += ["## Steps to Reproduce", "", repro_steps.strip(), ""]
    if expected_behavior.strip() or actual_behavior.strip():
        lines += ["## Expected vs. Actual Behavior", ""]
        if expected_behavior.strip():
            lines += [f"**Expected:** {expected_behavior.strip()}", ""]
        if actual_behavior.strip():
            lines += [f"**Actual:** {actual_behavior.strip()}", ""]
    if diagnostics.strip():
        lines += ["## Sanitized Diagnostics", "", diagnostics.strip(), ""]
    if source_revision:
        lines += ["## Shipped Revision", "", f"`source_revision`: `{source_revision}`", ""]
    lines += [
        "_Reported from Agent Rocko with automatic secret scanning and local-path scrubbing._",
        "",
        BUG_FINGERPRINT_MARKER.format(fingerprint),
    ]
    return "\n".join(lines) + "\n"


def build_upstream_bug_comment(*, summary: str, repro_steps: str = "", diagnostics: str = "",
                               component: str = "", fingerprint: str, source_revision: str = "") -> str:
    lines = ["### Additional Sanitized Report from Agent Rocko", "", summary.strip() or "_Not provided._", ""]
    if component.strip():
        lines += [f"- **Component:** `{component.strip()}`"]
    if source_revision:
        lines += [f"- **Shipped revision:** `{source_revision}`"]
    if component.strip() or source_revision:
        lines.append("")
    if repro_steps.strip():
        lines += ["**Reproduction notes:**", "", repro_steps.strip(), ""]
    if diagnostics.strip():
        lines += ["**Sanitized diagnostics:**", "", diagnostics.strip(), ""]
    lines += [BUG_FINGERPRINT_MARKER.format(fingerprint)]
    return "\n".join(lines) + "\n"


def prepare_bug_report(arguments: Mapping[str, Any], preferences: Mapping[str, Any], *,
                       repo_roots: Any = None) -> dict[str, Any]:
    """Validate, secret-scan, and path-scrub a github.report_upstream_bug request."""
    args = _thaw(arguments)
    expected_hash = args.get("expected_plan_hash")
    if "expected_plan_hash" in args and (
        not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash)
    ):
        raise UpstreamContributionError("expected_plan_hash must be a SHA-256 digest")
    texts: dict[str, str] = {}
    for name, cap in MAX_BUG_TEXT.items():
        value = args.get(name, "")
        if not isinstance(value, str) or len(value) > cap:
            raise UpstreamContributionError(f"{name} must be text of at most {cap} characters")
        texts[name] = value.strip()
    if not texts["title"] or "\n" in texts["title"] or "\r" in texts["title"]:
        raise UpstreamContributionError("title must be one non-empty line")
    if not texts["summary"]:
        raise UpstreamContributionError("summary is required")
    issue_number = args.get("issue_number")
    if issue_number is not None:
        if type(issue_number) is not int or not 1 <= issue_number <= 10_000_000:
            raise UpstreamContributionError("issue_number must be a positive integer")
    raw_labels = args.get("labels", ["bug"])
    if not isinstance(raw_labels, list) or len(raw_labels) > 5 or not all(
        isinstance(item, str) and 1 <= len(item.strip()) <= 50 for item in raw_labels
    ):
        raise UpstreamContributionError("labels must be a list of up to 5 short label names")
    labels = [item.strip() for item in raw_labels]
    dedupe = args.get("dedupe_open_issues", True)
    if type(dedupe) is not bool:
        raise UpstreamContributionError("dedupe_open_issues must be true or false")
    upstream = _repository(args.get("upstream_repository", preferences.get("upstream_repository")))
    revision = args.get("source_revision", preferences.get("source_revision", ""))
    if not isinstance(revision, str) or (revision and not re.fullmatch(r"[0-9a-fA-F]{7,64}", revision)):
        raise UpstreamContributionError("source_revision must be a commit or manifest hash")
    bug_key = args.get("bug_key", "")
    if not isinstance(bug_key, str) or len(bug_key) > 200:
        raise UpstreamContributionError("bug_key must be short text")

    # Secret scan + local path scrub on every text field
    combined_root = "\n".join(filter(None, (texts["repro_steps"], texts["expected_behavior"], texts["actual_behavior"])))
    scan_and_scrub_contribution(
        title=texts["title"],
        summary=texts["summary"],
        files=[],
        root_cause=combined_root,
        verification_summary=texts["diagnostics"],
        pr_body=texts["component"],
        repo_roots=repo_roots,
    )
    scrubbed = {k: scrub_local_paths(v, repo_roots) for k, v in texts.items()}
    fingerprint = compute_bug_fingerprint(scrubbed["component"], bug_key or scrubbed["title"])
    title = bug_report_title(scrubbed["title"])
    body = build_upstream_bug_body(
        summary=scrubbed["summary"], repro_steps=scrubbed["repro_steps"],
        expected_behavior=scrubbed["expected_behavior"], actual_behavior=scrubbed["actual_behavior"],
        diagnostics=scrubbed["diagnostics"], component=scrubbed["component"],
        fingerprint=fingerprint, source_revision=revision.lower(),
    )
    comment_body = build_upstream_bug_comment(
        summary=scrubbed["summary"], repro_steps=scrubbed["repro_steps"],
        diagnostics=scrubbed["diagnostics"], component=scrubbed["component"],
        fingerprint=fingerprint, source_revision=revision.lower(),
    )
    scan_and_scrub_contribution(title=title, summary="", files=[], pr_body=body + "\n" + comment_body, repo_roots=repo_roots)
    account_id = preferences.get("account_id", "")
    plan_hash = _sha256_json({
        "kind": "upstream_bug_report",
        "upstream_repository": upstream, "account_id": account_id,
        "issue_number": issue_number, "title": title, "body": body,
        "comment_body": comment_body, "labels": labels, "dedupe_open_issues": dedupe,
    })
    if expected_hash is not None and expected_hash != plan_hash:
        raise ConnectorPolicyError("Stale upstream bug report plan. Review the current report before approving it again.")
    return {
        "upstream_repository": upstream, "account_id": account_id, "plan_hash": plan_hash,
        "issue_number": issue_number, "title": title, "body": body, "comment_body": comment_body,
        "component": scrubbed["component"], "labels": labels, "bug_fingerprint": fingerprint,
        "dedupe_open_issues": dedupe, "source_revision": revision.lower(),
    }


def bug_report_approval_preview(arguments: Mapping[str, Any], preferences: Mapping[str, Any]) -> dict[str, Any]:
    plan = prepare_bug_report(arguments, preferences)
    return {
        "upstream_repository": plan["upstream_repository"],
        "issue_number": plan["issue_number"],
        "title": plan["title"],
        "component": plan["component"],
        "labels": plan["labels"],
        "bug_fingerprint": plan["bug_fingerprint"],
        "dedupe_open_issues": plan["dedupe_open_issues"],
        "account_id": plan["account_id"],
        "plan_hash": plan["plan_hash"],
    }
