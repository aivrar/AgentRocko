"""Small AR-owned built-in mediated tools and invocation construction."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
from collections.abc import Callable, Mapping
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote_to_bytes

from .harness_routing import HarnessRoutingBinding
from .hosted_providers import hosted_providers
from .mediated_tool_contracts import (
    TOOL_DISCOVERY_SCHEMA_VERSIONS,
    MAX_MEDIATED_TOOL_DEFINITIONS,
    MAX_MEDIATED_TOOL_FILE_BYTES,
    MAX_MEDIATED_TOOL_RESULT_BYTES,
    MEDIATED_TOOL_SCHEMA_VERSION,
    MediatedToolContext,
    MediatedToolDefinition,
    MediatedToolInvocation,
    MediatedToolPermissionDenied,
    _canonical_json,
    _routing_sha256,
)
from .mediated_tool_registry import MediatedToolRegistry
from .mediated_self_build import (
    MediatedSelfBuildCandidatePreparer,
    mediated_self_build_definition,
    mediated_self_build_plan_definition,
    mediated_self_build_status_definition,
)
from .mediated_candidate_commands import (
    MediatedCandidateCommandRunner,
    mediated_candidate_command_catalog_definition,
    mediated_candidate_command_definition,
)
from .mediated_backend_tools import MediatedBackendToolCatalog


MAX_REPOSITORY_READ_LINES = 256
MAX_REPOSITORY_READ_CONTENT_BYTES = 48 * 1024
MAX_REPOSITORY_MANIFEST_DEPTH = 12
MAX_REPOSITORY_MANIFEST_EXTENSION_BUCKETS = 256
MAX_REPOSITORY_MANIFEST_EXTENSION_BYTES = 8 * 1024
MAX_REPOSITORY_MANIFEST_LARGEST_FILES = 25
MAX_REPOSITORY_MANIFEST_LARGEST_BYTES = 8 * 1024
MAX_REPOSITORY_MANIFEST_SAMPLE_FILES = 200
MAX_REPOSITORY_MANIFEST_SAMPLE_BYTES = 20 * 1024
MAX_REPOSITORY_REF_AUDIT_DEPTH = 12
MAX_REPOSITORY_REF_AUDIT_FILES = 500
MAX_REPOSITORY_REF_AUDIT_FILE_BYTES = 1024 * 1024
MAX_REPOSITORY_REF_AUDIT_TOTAL_BYTES = 16 * 1024 * 1024
MAX_REPOSITORY_REF_AUDIT_REFERENCES = 4096
MAX_REPOSITORY_REF_AUDIT_REFERENCE_CHARS = 2048
MAX_REPOSITORY_REF_AUDIT_REFERENCE_DEPTH = 64
MAX_REPOSITORY_REF_AUDIT_MISSING_ROWS = 256
MAX_REPOSITORY_REF_AUDIT_MISSING_BYTES = 40 * 1024
MAX_REPOSITORY_REF_AUDIT_PATH_BYTES = 4096
MAX_REPOSITORY_REF_AUDIT_JS_TOKENS = 65_536
MAX_REPOSITORY_REF_AUDIT_RESULT_BYTES = 60 * 1024
MAX_REPOSITORY_SEARCH_RESULTS = 128
MAX_REPOSITORY_SEARCH_DIRECTORIES = 1024
MAX_REPOSITORY_SEARCH_ENTRIES = 8192
MAX_REPOSITORY_SEARCH_FILES = 4096
MAX_REPOSITORY_SEARCH_MATCH_BYTES = 32 * 1024
MAX_REPOSITORY_SEARCH_REGEX_LINE_BYTES = 64 * 1024
MAX_REPOSITORY_SEARCH_REGEX_TIMEOUT_SECONDS = 9.0
MAX_REPOSITORY_SEARCH_TOTAL_BYTES = 32 * 1024 * 1024
MAX_REPOSITORY_SEARCH_PREVIEW_CHARS = 240
_REPOSITORY_IGNORED_DIRECTORIES = frozenset(
    {
        ".git",
        ".hg",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "node_modules",
    }
)
_SECRET_FILE_NAMES = frozenset({
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "credentials.json", "secrets.json",
    ".netrc", ".pgpass", ".pypirc", ".npmrc",
})
_SECRET_FILE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".env")
_SECRET_DATA_SUFFIXES = frozenset({"", ".txt", ".ini", ".cfg", ".conf", ".yaml", ".yml", ".json", ".toml"})
_SECRET_WORDS = frozenset({"secret", "secrets", "credential", "credentials", "password", "passwords", "passwd",
                           "apikey", "apikeys"})
# Ordinary words too (tokenizer files, key bindings): secret only alone or after a qualifier (Source139).
_SECRET_WEAK_WORDS = frozenset({"key", "keys", "token", "tokens"})
_SECRET_QUALIFIERS = frozenset({"api", "access", "auth", "bearer", "refresh", "private", "ssh", "session", "client",
                                "ai", "github", "gh", "hf", "openai", "aws", "provider",
                                # Source134: owners, and CLI or vendor names outside the hosted directory.
                                "free", "my", "user", "personal", "anthropic", "claude", "codex", "xai", "grok",
                                "google", "cerebras", "together", "fireworks", "perplexity", "azure", "gcp"}
                               # Every hosted provider AR connects to: its id and its key variable's name words.
                               | {row["provider_id"] for row in hosted_providers()}
                               | {part for row in hosted_providers() for part in row["key_variable"].lower().split("_")
                                  if part not in {"api", "key", "token"}})
_ENV_TEMPLATES = (".example", ".sample", ".template", ".dist")


def looks_secret(name: str) -> bool:
    """A file name model tools never read (Source138). Whole name parts only (Source139), so `tokenizer.json` and
    `keymap.json` stay readable. Code and schemas stay readable, so a self-build can patch `provider_credentials.py`.
    Every .env file is secret except a template such as `.env.example`."""
    lower = name.lower()
    if lower.startswith(".env") or lower.endswith(".env"):
        return not lower.endswith(_ENV_TEMPLATES)
    if lower in _SECRET_FILE_NAMES or lower.endswith(_SECRET_FILE_SUFFIXES):
        return True
    if lower.endswith(".schema.json"):
        return False
    stem, suffix = os.path.splitext(lower)
    if suffix not in _SECRET_DATA_SUFFIXES:
        return False
    parts = [part for part in re.split(r"[^a-z0-9]+", stem) if part]
    if not _SECRET_WORDS.isdisjoint(parts):
        return True
    return bool(parts) and parts[-1] in _SECRET_WEAK_WORDS and (
        len(parts) == 1 or parts[-2] in _SECRET_QUALIFIERS)


_WINDOWS_REPARSE_POINT = int(
    getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x00000400)
)
_REPOSITORY_REF_AUDIT_EXTENSIONS = frozenset(
    {".cjs", ".css", ".htm", ".html", ".js", ".mjs"}
)
_REPOSITORY_EXTERNAL_REF_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_REPOSITORY_WINDOWS_DRIVE_REF_RE = re.compile(r"^[A-Za-z]:")
_REPOSITORY_INVALID_PERCENT_ESCAPE_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_REPOSITORY_EXTERNAL_OPAQUE_SCHEMES = frozenset(
    {
        "about",
        "blob",
        "data",
        "file",
        "ftp",
        "ftps",
        "http",
        "https",
        "javascript",
        "mailto",
        "sms",
        "ssh",
        "tel",
        "urn",
        "ws",
        "wss",
    }
)
_REPOSITORY_RESERVED_WINDOWS_BASENAMES = frozenset(
    {"aux", "clock$", "con", "conin$", "conout$", "nul", "prn"}
    | {f"com{index}" for index in range(1, 10)}
    | {f"lpt{index}" for index in range(1, 10)}
    | {f"com{index}" for index in "¹²³"}
    | {f"lpt{index}" for index in "¹²³"}
)
_REPOSITORY_REF_AUDIT_SUPPORTED_SYNTAX = (
    "html.href_src.quoted_or_unquoted",
    "html.style.css_url",
    "css.url.quoted_or_unquoted_without_css_escapes",
    "javascript.fetch.static_string_without_escapes",
    "javascript.import.dynamic_static_string_without_escapes",
    "javascript.import.bare_static_string_without_escapes",
    "javascript.import.from_static_string_without_escapes",
)


def _relative_workspace_path(value: str, *, allow_root: bool = False) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("workspace path must be nonempty text")
    supplied = Path(value)
    if supplied.is_absolute() or supplied.drive or value.startswith(("/", "\\")):
        raise ValueError("workspace path must be relative")
    normalized = value.replace("\\", "/").strip("/")
    if allow_root and normalized in {"", "."}:
        return Path()
    parts = tuple(part for part in normalized.split("/") if part and part != ".")
    if not parts or ".." in parts:
        raise ValueError("workspace path traversal is not allowed")
    return Path(*parts)


def _identity(observed: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        observed.st_dev,
        observed.st_ino,
        observed.st_mode,
        observed.st_size,
        observed.st_mtime_ns,
    )


def _is_link_like(observed: os.stat_result) -> bool:
    file_attributes = getattr(observed, "st_file_attributes", 0) or 0
    return stat.S_ISLNK(observed.st_mode) or bool(
        int(file_attributes) & _WINDOWS_REPARSE_POINT
    )


def _in_private_copy(root: Path) -> bool:
    """Source174: the unbound worker copy that `session_isolation.private_workspace` creates."""
    return root.parent.name == "private-workspaces" and root.parent.parent.name == "harness"


class WorkspacePathMissing(ValueError):
    """Source280: a workspace path that does not exist, worded for the model. Callers that treat a missing path as
    data (the reference audit's "missing") catch this; it is a ValueError, so every tool still fails cleanly."""


def _missing_workspace_path(root: Path, relative: Path) -> str:
    existing, kind = Path(), ""
    for component in relative.parts:
        candidate = root / existing / component
        if not os.path.lexists(candidate):
            break
        existing /= component
        if not candidate.is_dir():
            kind = " (a file, not a folder)"  # the path needs a folder here
            break
    found = f"; {existing.as_posix()} exists{kind}" if existing.parts else ""
    return (f"{relative.as_posix()} does not exist in this workspace{found}. List what is there with "
            "repository.manifest (path '.' for the root) before trying another path.")


def _workspace_target(
    context: MediatedToolContext,
    relative: Path,
    *,
    expected: str,
) -> tuple[Path, os.stat_result]:
    target = context.workspace_root / relative
    observed_component = context.workspace_root
    try:
        for component in relative.parts:
            observed_component /= component
            if _is_link_like(observed_component.lstat()):
                raise ValueError("workspace path cannot contain links or reparse points")
        before = target.lstat()
    except (FileNotFoundError, NotADirectoryError):
        if not _in_private_copy(context.workspace_root):
            # Source280: the model's to correct, in workspace terms; never an OS error carrying the host path.
            raise WorkspacePathMissing(_missing_workspace_path(context.workspace_root, relative)) from None
        # Source174 (P173L): say why, so neither this worker nor its owner spends calls finding out.
        raise WorkspacePathMissing(
            f"{relative.as_posix()} is not in this worker's workspace. A workflow its owner runs directly gives each "
            "worker its own copy, which starts empty; the owner's files are not in it. Workers share files only "
            "through a project owner above them (a new_project, or a copy the owner makes with workspaces.manage "
            "checkpoint_capture). Tell the owner which files you need; do not retry this path.") from None
    if _is_link_like(before):
        raise ValueError("workspace path cannot be a link or reparse point")
    if expected == "file" and (
        not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
    ):
        raise ValueError("workspace path must be a regular single-link file")
    if expected == "file" and looks_secret(relative.name):
        raise ValueError(f"workspace file {relative.name!r} looks like a secret, so model tools do not read it. "
                         "Tell the user its name; do not retry it or work around it.")
    if expected == "directory" and not stat.S_ISDIR(before.st_mode):
        raise ValueError("workspace path must be a real directory")
    if expected == "file_or_directory" and not stat.S_ISDIR(before.st_mode) and (
        not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
    ):
        raise ValueError("workspace path must be a real directory or regular single-link file")
    resolved = target.resolve(strict=True)
    if resolved != context.workspace_root and context.workspace_root not in resolved.parents:
        raise ValueError("workspace path escapes the workspace root")
    return target, before


def _verify_stable(target: Path, before: os.stat_result, *, kind: str) -> None:
    try:
        after = target.lstat()
    except FileNotFoundError as exc:
        raise RuntimeError(f"workspace {kind} changed during inspection") from exc
    if _identity(before) != _identity(after):
        raise RuntimeError(f"workspace {kind} changed during inspection")


def _revalidate_workspace_target(
    context: MediatedToolContext,
    target: Path,
    relative: Path,
    before: os.stat_result,
    *,
    expected: str,
    kind: str,
) -> os.stat_result:
    verified_target, current = _workspace_target(
        context,
        relative,
        expected=expected,
    )
    if verified_target != target or _identity(current) != _identity(before):
        raise RuntimeError(f"workspace {kind} changed during inspection")
    _verify_stable(target, before, kind=kind)
    return current


def _check_repository_cancelled(context: MediatedToolContext) -> None:
    if context.cancellation is not None and context.cancellation.is_set():
        raise RuntimeError("repository inspection was cancelled")


def _bounded_json_sequence(
    values: list[Any],
    *,
    max_items: int,
    max_bytes: int,
    name: str,
) -> list[Any]:
    selected: list[Any] = []
    used_bytes = 2
    for value in values:
        value_bytes = len(_canonical_json(value, name=name))
        separator_bytes = 1 if selected else 0
        if len(selected) >= max_items or used_bytes + separator_bytes + value_bytes > max_bytes:
            break
        selected.append(value)
        used_bytes += separator_bytes + value_bytes
    return selected


def _bounded_extension_counts(
    counts: Mapping[str, int],
) -> tuple[dict[str, int], int, int]:
    selected: dict[str, int] = {}
    used_bytes = 2
    ordered = sorted(counts)
    for index, extension in enumerate(ordered):
        count = counts[extension]
        item_bytes = (
            len(_canonical_json(extension, name="repository manifest extension"))
            + 1
            + len(str(count))
        )
        separator_bytes = 1 if selected else 0
        if (
            len(selected) >= MAX_REPOSITORY_MANIFEST_EXTENSION_BUCKETS
            or used_bytes + separator_bytes + item_bytes
            > MAX_REPOSITORY_MANIFEST_EXTENSION_BYTES
        ):
            omitted = ordered[index:]
            return selected, len(omitted), sum(counts[name] for name in omitted)
        selected[extension] = count
        used_bytes += separator_bytes + item_bytes
    return selected, 0, 0


def repository_file_hash(
    context: MediatedToolContext,
    arguments: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Hash one stable, bounded, non-symlink file inside the assigned workspace."""

    relative = _relative_workspace_path(str(arguments["path"]))
    target, before = _workspace_target(context, relative, expected="file")
    if before.st_size > MAX_MEDIATED_TOOL_FILE_BYTES:
        raise ValueError("workspace file exceeds the hash tool limit")
    digest = hashlib.sha256()
    observed = 0
    with target.open("rb") as stream:
        while True:
            chunk = stream.read(256 * 1024)
            if not chunk:
                break
            observed += len(chunk)
            if observed > MAX_MEDIATED_TOOL_FILE_BYTES:
                raise ValueError("workspace file grew beyond the hash tool limit")
            digest.update(chunk)
    _verify_stable(target, before, kind="file")
    return {
        "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        "path": relative.as_posix(),
        "size_bytes": observed,
        "sha256": digest.hexdigest(),
    }


def repository_read_range(
    context: MediatedToolContext,
    arguments: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Read one bounded UTF-8 line range from a stable workspace file."""

    relative = _relative_workspace_path(str(arguments["path"]))
    target, before = _workspace_target(context, relative, expected="file")
    if before.st_size > MAX_MEDIATED_TOOL_FILE_BYTES:
        raise ValueError("workspace file exceeds the read-range tool limit")
    start_line = int(arguments["start_line"])
    line_count = int(arguments["line_count"])
    selected: list[str] = []
    eof = True
    with target.open("r", encoding="utf-8", errors="strict", newline="") as stream:
        for line_number, line in enumerate(stream, 1):
            if line_number < start_line:
                continue
            if len(selected) >= line_count:
                eof = False
                break
            selected.append(line)
            content = "".join(selected)
            if len(content.encode("utf-8")) > MAX_REPOSITORY_READ_CONTENT_BYTES:
                raise ValueError("requested line range exceeds the content byte limit")
    _verify_stable(target, before, kind="file")
    content = "".join(selected)
    end_line = start_line + len(selected) - 1
    return {
        "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        "path": relative.as_posix(),
        "start_line": start_line,
        "end_line": end_line,
        "line_count": len(selected),
        "eof": eof,
        "next_start_line": None if eof else end_line + 1,
        "content": content,
        "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
    }


def _search_snapshot(
    context: MediatedToolContext,
    relative_root: Path,
    *,
    max_files: int = MAX_REPOSITORY_SEARCH_FILES,
    max_depth: int | None = None,
    include_hidden: bool = False,
    allow_truncation: bool = False,
    allow_file_root: bool = False,
) -> tuple[
    list[tuple[Path, Path, os.stat_result]],
    list[tuple[Path, os.stat_result]],
    int,
    int,
    int,
    int,
    bool,
]:
    root, root_before = _workspace_target(
        context,
        relative_root,
        expected="file_or_directory" if allow_file_root else "directory",
    )
    if allow_file_root and stat.S_ISREG(root_before.st_mode):
        _check_repository_cancelled(context)
        return ([(root, relative_root, root_before)], [], 0, 0, 0, 0, True)
    pending: list[tuple[Path, Path, os.stat_result, int]] = [
        (root, relative_root, root_before, 0)
    ]
    directories: list[tuple[Path, os.stat_result]] = []
    files: list[tuple[Path, Path, os.stat_result]] = []
    skipped_symlinks = 0
    skipped_special = 0
    skipped_hidden = 0
    skipped_ignored_directories = 0
    coverage_complete = True
    stop = False
    observed_entries = 0
    while pending:
        _check_repository_cancelled(context)
        directory, relative_directory, before, depth = pending.pop()
        if len(directories) >= MAX_REPOSITORY_SEARCH_DIRECTORIES:
            if allow_truncation:
                coverage_complete = False
                break
            raise ValueError("repository search exceeds the directory limit")
        current = _revalidate_workspace_target(
            context,
            directory,
            relative_directory,
            before,
            expected="directory",
            kind="directory",
        )
        directories.append((directory, current))
        child_directories: list[tuple[Path, Path, os.stat_result, int]] = []
        entry_limit_reached = False
        entries: list[os.DirEntry[str]] = []
        with os.scandir(directory) as stream:
            for entry in stream:
                _check_repository_cancelled(context)
                if observed_entries >= MAX_REPOSITORY_SEARCH_ENTRIES:
                    entry_limit_reached = True
                    break
                entries.append(entry)
                observed_entries += 1
        if entry_limit_reached:
            if allow_truncation:
                coverage_complete = False
                break
            raise ValueError("repository search exceeds the entry limit")
        entries.sort(key=lambda item: item.name)
        for entry in entries:
            _check_repository_cancelled(context)
            child = directory / entry.name
            relative = relative_directory / entry.name
            if entry.name in _REPOSITORY_IGNORED_DIRECTORIES:
                skipped_ignored_directories += 1
                continue
            if not include_hidden and entry.name.startswith("."):
                skipped_hidden += 1
                continue
            if entry.is_file(follow_symlinks=False) and looks_secret(entry.name):
                skipped_hidden += 1  # Never listed or searched, even with include_hidden (Source138).
                continue
            observed = child.lstat()
            if _is_link_like(observed):
                skipped_symlinks += 1
            elif stat.S_ISDIR(observed.st_mode):
                if max_depth is not None and depth >= max_depth:
                    coverage_complete = False
                else:
                    child_directories.append(
                        (child, relative, observed, depth + 1)
                    )
            elif stat.S_ISREG(observed.st_mode):
                if observed.st_nlink != 1:
                    skipped_special += 1
                elif len(files) >= max_files:
                    if allow_truncation:
                        coverage_complete = False
                        stop = True
                        break
                    raise ValueError("repository search exceeds the file limit")
                else:
                    files.append((child, relative, observed))
            else:
                skipped_special += 1
        if stop:
            break
        pending.extend(reversed(child_directories))
    files.sort(key=lambda item: item[1].as_posix())
    return (
        files,
        directories,
        skipped_symlinks,
        skipped_special,
        skipped_hidden,
        skipped_ignored_directories,
        coverage_complete,
    )


def repository_manifest(
    context: MediatedToolContext,
    arguments: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Return one bounded, stable, content-free workspace manifest."""

    relative_root = _relative_workspace_path(
        str(arguments["path"]),
        allow_root=True,
    )
    max_files = int(arguments["max_files"])
    max_depth = int(arguments["max_depth"])
    include_hidden = bool(arguments.get("include_hidden", False))
    (
        files,
        directories,
        skipped_symlinks,
        skipped_special,
        skipped_hidden,
        skipped_ignored_directories,
        coverage_complete,
    ) = _search_snapshot(
        context,
        relative_root,
        max_files=max_files,
        max_depth=max_depth,
        include_hidden=include_hidden,
        allow_truncation=True,
    )
    all_extension_counts: dict[str, int] = {}
    for _target, relative, _before in files:
        extension = relative.suffix.lower() or "<none>"
        all_extension_counts[extension] = all_extension_counts.get(extension, 0) + 1
    extension_counts, omitted_extension_count, omitted_extension_file_count = (
        _bounded_extension_counts(all_extension_counts)
    )
    sample_candidates = [
        relative.as_posix() for _target, relative, _before in files
    ]
    sample_files = _bounded_json_sequence(
        sample_candidates,
        max_items=MAX_REPOSITORY_MANIFEST_SAMPLE_FILES,
        max_bytes=MAX_REPOSITORY_MANIFEST_SAMPLE_BYTES,
        name="repository manifest sample path",
    )
    largest_candidates = [
        {"path": relative.as_posix(), "size_bytes": before.st_size}
        for _target, relative, before in sorted(
            files,
            key=lambda item: (-item[2].st_size, item[1].as_posix()),
        )
    ]
    largest = _bounded_json_sequence(
        largest_candidates,
        max_items=MAX_REPOSITORY_MANIFEST_LARGEST_FILES,
        max_bytes=MAX_REPOSITORY_MANIFEST_LARGEST_BYTES,
        name="repository manifest largest-file row",
    )
    for target, relative, before in files:
        _check_repository_cancelled(context)
        _revalidate_workspace_target(
            context,
            target,
            relative,
            before,
            expected="file",
            kind="file",
        )
    for directory, before in directories:
        _check_repository_cancelled(context)
        relative = directory.relative_to(context.workspace_root)
        _revalidate_workspace_target(
            context,
            directory,
            relative,
            before,
            expected="directory",
            kind="directory",
        )
    extension_counts_truncated = bool(omitted_extension_count)
    sample_truncated = len(files) > len(sample_files)
    largest_truncated = len(files) > len(largest)
    return {
        "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        "path": relative_root.as_posix(),
        "max_files": max_files,
        "max_depth": max_depth,
        "include_hidden": include_hidden,
        "observed_file_count": len(files),
        "observed_directory_count": len(directories),
        "extension_counts": extension_counts,
        "extension_counts_truncated": extension_counts_truncated,
        "omitted_extension_count": omitted_extension_count,
        "omitted_extension_file_count": omitted_extension_file_count,
        "sample_files": sample_files,
        "sample_truncated": sample_truncated,
        "largest": largest,
        "largest_truncated": largest_truncated,
        "skipped_symlinks": skipped_symlinks,
        "skipped_special": skipped_special,
        "skipped_hidden": skipped_hidden,
        "skipped_ignored_directories": skipped_ignored_directories,
        "coverage_complete": coverage_complete,
        "truncated": (
            not coverage_complete
            or extension_counts_truncated
            or sample_truncated
            or largest_truncated
        ),
    }


def _repository_windows_component_is_ambiguous(component: str) -> bool:
    if (
        any(char in '<>:"|?*' for char in component)
        or component.endswith((" ", "."))
    ):
        return True
    basename = component.split(".", 1)[0].rstrip(" .").lower()
    return basename in _REPOSITORY_RESERVED_WINDOWS_BASENAMES


def _repository_reference_has_external_scheme(reference: str) -> bool:
    match = _REPOSITORY_EXTERNAL_REF_RE.match(reference)
    if match is None:
        return False
    scheme = reference[: reference.index(":")].lower()
    remainder = reference[reference.index(":") + 1 :]
    return remainder.startswith("//") or scheme in _REPOSITORY_EXTERNAL_OPAQUE_SCHEMES


def _repository_ref_audit_path_argument(
    value: str,
    *,
    name: str,
    allow_root: bool = False,
) -> Path:
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{name} must be valid UTF-8 text") from exc
    if len(encoded) > MAX_REPOSITORY_REF_AUDIT_PATH_BYTES:
        raise ValueError(
            f"{name} exceeds the {MAX_REPOSITORY_REF_AUDIT_PATH_BYTES}-byte limit"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{name} must not contain control characters")
    relative = _relative_workspace_path(value, allow_root=allow_root)
    if any(_repository_windows_component_is_ambiguous(part) for part in relative.parts):
        raise ValueError(f"{name} contains a Windows-ambiguous path component")
    return relative


def _repository_quoted_end(text: str, start: int) -> tuple[int, bool, bool]:
    quote = text[start]
    escaped = False
    index = start + 1
    while index < len(text):
        if text[index] in {"\r", "\n"}:
            return index, False, escaped
        if text[index] == "\\":
            escaped = True
            index += 2
            continue
        if text[index] == quote:
            return index + 1, True, escaped
        index += 1
    return index, False, escaped


def _repository_css_references(
    text: str,
    context: MediatedToolContext,
    max_references: int,
) -> tuple[list[tuple[str, str]], int, bool]:
    references: list[tuple[str, str]] = []
    unsupported = 0
    reference_limit_reached = False
    length = len(text)
    index = 0

    def emit(value: str) -> bool:
        nonlocal reference_limit_reached
        if len(references) >= max_references:
            reference_limit_reached = True
            return False
        references.append(("css_url", value))
        return True

    while index < length:
        if index % 1024 == 0:
            _check_repository_cancelled(context)
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end < 0:
                unsupported += 1
                break
            index = end + 2
            continue
        char = text[index]
        if char in {"\"", "'"}:
            index, closed, _escaped = _repository_quoted_end(text, index)
            if not closed:
                unsupported += 1
            continue
        if not (char.isalpha() or char in {"_", "-"}):
            index += 1
            continue
        identifier_start = index
        index += 1
        while index < length and (
            text[index].isalnum() or text[index] in {"_", "-"}
        ):
            index += 1
        if text[identifier_start:index].lower() != "url":
            continue
        cursor = index
        comment_incomplete = False
        while cursor < length:
            while cursor < length and text[cursor].isspace():
                cursor += 1
            if not text.startswith("/*", cursor):
                break
            comment_end = text.find("*/", cursor + 2)
            if comment_end < 0:
                unsupported += 1
                comment_incomplete = True
                break
            cursor = comment_end + 2
            _check_repository_cancelled(context)
        if comment_incomplete:
            break
        if cursor >= length or text[cursor] != "(":
            continue
        cursor += 1
        while cursor < length and text[cursor].isspace():
            cursor += 1
        if cursor >= length:
            unsupported += 1
            break

        quote = text[cursor] if text[cursor] in {"\"", "'"} else None
        if quote is not None:
            value_start = cursor + 1
            cursor, closed, escaped = _repository_quoted_end(text, cursor)
            if not closed:
                unsupported += 1
                break
            value = text[value_start : cursor - 1]
            while cursor < length and text[cursor].isspace():
                cursor += 1
            if cursor >= length or text[cursor] != ")":
                unsupported += 1
                index = cursor
                continue
            index = cursor + 1
            if escaped:
                unsupported += 1
                continue
        else:
            value_start = cursor
            while cursor < length and text[cursor] != ")":
                cursor += 1
            if cursor >= length:
                unsupported += 1
                break
            value = text[value_start:cursor].strip()
            index = cursor + 1
            if (
                "\\" in value
                or "/*" in value
                or any(char.isspace() for char in value)
                or any(char in {"\"", "'", "("} for char in value)
            ):
                unsupported += 1
                continue
        if not emit(value):
            break

    return references, unsupported, reference_limit_reached


class _RepositoryHTMLReferenceParser(HTMLParser):
    def __init__(
        self,
        context: MediatedToolContext,
        max_references: int,
    ) -> None:
        super().__init__(convert_charrefs=True)
        self._context = context
        self._max_references = max_references
        self._style_depth = 0
        self.references: list[tuple[str, str]] = []
        self.unsupported = 0
        self.reference_limit_reached = False

    def _emit(self, kind: str, value: str) -> None:
        if self.reference_limit_reached:
            return
        if len(self.references) >= self._max_references:
            self.reference_limit_reached = True
            return
        self.references.append((kind, value))

    def _scan_css(self, value: str) -> None:
        if self.reference_limit_reached:
            return
        references, unsupported, limit_reached = _repository_css_references(
            value,
            self._context,
            self._max_references - len(self.references),
        )
        self.references.extend(references)
        self.unsupported += unsupported
        self.reference_limit_reached = limit_reached

    def _handle_attributes(self, attrs: list[tuple[str, str | None]]) -> None:
        _check_repository_cancelled(self._context)
        for name, unescaped_value in attrs:
            if unescaped_value is None:
                continue
            lowered = name.lower()
            if lowered in {"href", "src"}:
                self._emit(f"html_{lowered}", unescaped_value)
            elif lowered == "style":
                self._scan_css(unescaped_value)
            elif lowered in {"imagesrcset", "srcset"}:
                self.unsupported += 1

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self._handle_attributes(attrs)
        if tag.lower() == "style":
            self._style_depth += 1

    def handle_startendtag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        del tag
        self._handle_attributes(attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "style" and self._style_depth:
            self._style_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._style_depth:
            self._scan_css(data)


def _repository_html_references(
    text: str,
    context: MediatedToolContext,
    max_references: int,
) -> tuple[list[tuple[str, str]], int, bool]:
    parser = _RepositoryHTMLReferenceParser(context, max_references)
    parser.feed(text)
    parser.close()
    return parser.references, parser.unsupported, parser.reference_limit_reached


def _repository_js_string(
    text: str,
    start: int,
) -> tuple[int, str, str]:
    end, closed, escaped = _repository_quoted_end(text, start)
    if not closed:
        return end, "", "unsupported_string"
    if escaped:
        return end, "", "escaped_string"
    return end, text[start + 1 : end - 1], "string"


def _repository_js_references(
    text: str,
    context: MediatedToolContext,
    max_references: int,
) -> tuple[list[tuple[str, str]], int, bool, bool, bool]:
    tokens: list[tuple[str, str]] = []
    unsupported = 0
    scan_complete = True
    js_token_limit_reached = False
    index = 0
    length = len(text)
    while index < length:
        if index % 1024 == 0:
            _check_repository_cancelled(context)
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if text.startswith("//", index):
            end = text.find("\n", index + 2)
            index = length if end < 0 else end + 1
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end < 0:
                unsupported += 1
                scan_complete = False
                break
            index = end + 2
            continue
        if char == "/":
            unsupported += 1
            scan_complete = False
            break
        if len(tokens) >= MAX_REPOSITORY_REF_AUDIT_JS_TOKENS:
            js_token_limit_reached = True
            scan_complete = False
            break
        if char in {"\"", "'"}:
            index, value, string_kind = _repository_js_string(text, index)
            tokens.append((string_kind, value))
            continue
        if char == "`":
            unsupported += 1
            scan_complete = False
            break
        if char.isalpha() or char in {"_", "$"}:
            start = index
            index += 1
            while index < length and (
                text[index].isalnum() or text[index] in {"_", "$"}
            ):
                index += 1
            tokens.append(("identifier", text[start:index]))
            continue
        tokens.append(("punct", char))
        index += 1

    references: list[tuple[str, str]] = []
    reference_limit_reached = False

    def emit(kind: str, value: str) -> None:
        nonlocal reference_limit_reached
        if len(references) >= max_references:
            reference_limit_reached = True
            return
        references.append((kind, value))

    def emit_candidate(kind: str, token_index: int) -> None:
        nonlocal unsupported
        if token_index >= len(tokens):
            unsupported += 1
            return
        argument_kind, argument = tokens[token_index]
        if argument_kind == "string":
            emit(kind, argument)
        elif argument_kind in {"escaped_string", "unsupported_string"}:
            unsupported += 1

    def emit_call(kind: str, open_index: int) -> None:
        nonlocal unsupported
        depth = 0
        close_index: int | None = None
        for cursor in range(open_index, len(tokens)):
            if tokens[cursor] == ("punct", "("):
                depth += 1
            elif tokens[cursor] == ("punct", ")"):
                depth -= 1
                if depth == 0:
                    close_index = cursor
                    break
        if close_index is None:
            unsupported += 1
            return
        arguments = tokens[open_index + 1 : close_index]
        if len(arguments) != 1 or arguments[0][0] != "string":
            unsupported += 1
            return
        emit(kind, arguments[0][1])

    for token_index, (kind, value) in enumerate(tokens):
        if token_index % 1024 == 0:
            _check_repository_cancelled(context)
        if kind != "identifier" or value not in {"fetch", "import"}:
            continue
        if (
            value == "import"
            and token_index
            and tokens[token_index - 1] == ("punct", ".")
        ):
            continue
        next_index = token_index + 1
        if value == "fetch":
            if next_index < len(tokens) and tokens[next_index] == ("punct", "("):
                emit_call("javascript_fetch", next_index)
            continue
        if next_index >= len(tokens) or tokens[next_index] == ("punct", "."):
            continue
        next_kind, next_value = tokens[next_index]
        if next_kind == "string":
            emit("javascript_import_bare", next_value)
            continue
        if next_kind in {"escaped_string", "unsupported_string"}:
            unsupported += 1
            continue
        if next_kind == "punct" and next_value == "(":
            emit_call("javascript_import_dynamic", next_index)
            continue
        search_end = min(len(tokens), token_index + 129)
        cursor = next_index
        found_from = False
        while cursor < search_end:
            candidate_kind, candidate_value = tokens[cursor]
            if candidate_kind == "punct" and candidate_value == ";":
                break
            if candidate_kind == "identifier" and candidate_value == "from":
                found_from = True
                emit_candidate("javascript_import_from", cursor + 1)
                break
            cursor += 1
        if not found_from and cursor >= search_end:
            unsupported += 1
    return (
        references,
        unsupported,
        reference_limit_reached,
        scan_complete,
        js_token_limit_reached,
    )


def _repository_reference_scan(
    suffix: str,
    text: str,
    context: MediatedToolContext,
    max_references: int,
) -> tuple[list[tuple[str, str]], int, bool, bool, bool]:
    if suffix in {".htm", ".html"}:
        references, unsupported, limit_reached = _repository_html_references(
            text,
            context,
            max_references,
        )
        return references, unsupported, limit_reached, True, False
    if suffix == ".css":
        references, unsupported, limit_reached = _repository_css_references(
            text,
            context,
            max_references,
        )
        return references, unsupported, limit_reached, True, False
    return _repository_js_references(text, context, max_references)


def _repository_strip_reference_suffix(reference: str) -> str:
    indices = [index for marker in ("?", "#") if (index := reference.find(marker)) >= 0]
    return reference[: min(indices)] if indices else reference


def _repository_prepared_reference(
    kind: str,
    raw_reference: str,
) -> tuple[str | None, str]:
    reference = raw_reference.strip()
    if not reference:
        return None, "empty"
    try:
        reference.encode("utf-8")
    except UnicodeEncodeError:
        return None, "invalid_reference"
    raw_drive_reference = _REPOSITORY_WINDOWS_DRIVE_REF_RE.match(reference) is not None
    if reference.startswith("//"):
        return None, "external"
    if reference.startswith("#") or (
        not raw_drive_reference
        and _repository_reference_has_external_scheme(reference)
    ):
        return None, "external"

    reference = _repository_strip_reference_suffix(reference).strip()
    if not reference:
        return None, "empty"
    if _REPOSITORY_INVALID_PERCENT_ESCAPE_RE.search(reference):
        return None, "invalid_reference"
    try:
        decoded = unquote_to_bytes(reference).decode("utf-8", errors="strict")
    except (UnicodeDecodeError, UnicodeEncodeError):
        return None, "invalid_reference"
    decoded = _repository_strip_reference_suffix(decoded).strip()
    if not decoded:
        return None, "empty"
    if _REPOSITORY_WINDOWS_DRIVE_REF_RE.match(decoded):
        return decoded, "escapes_root"
    if decoded.startswith(("/", "\\")):
        return decoded, "escapes_root"
    if decoded.startswith("#") or _repository_reference_has_external_scheme(decoded):
        return None, "external"
    if kind.startswith("javascript_import") and not decoded.startswith(("./", "../")):
        return None, "external"
    if "\\" in decoded:
        return decoded, "escapes_root"
    if any(ord(char) < 32 or ord(char) == 127 for char in decoded):
        return None, "invalid_reference"
    return decoded, "local"


def _repository_reference_target(
    relative_root: Path,
    source_relative: Path,
    reference: str,
) -> tuple[Path | None, str | None]:
    reference_parts = reference.split("/")
    if len(reference_parts) > MAX_REPOSITORY_REF_AUDIT_REFERENCE_DEPTH:
        return None, "invalid_reference"
    try:
        source_from_root = source_relative.relative_to(relative_root)
    except ValueError:
        return None, "escapes_root"
    parts = list(source_from_root.parent.parts)
    for part in reference_parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                return None, "escapes_root"
            parts.pop()
            continue
        if _repository_windows_component_is_ambiguous(part):
            return None, "invalid_reference"
        parts.append(part)
    target = relative_root.joinpath(*parts)
    if relative_root.parts:
        try:
            target.relative_to(relative_root)
        except ValueError:
            return None, "escapes_root"
    elif target.is_absolute() or target.drive:
        return None, "escapes_root"
    return target, None


def _repository_reference_status(
    context: MediatedToolContext,
    relative: Path,
) -> str | None:
    for expected in ("file", "directory"):
        try:
            target, before = _workspace_target(
                context,
                relative,
                expected=expected,
            )
        except (FileNotFoundError, NotADirectoryError, WorkspacePathMissing):
            return "missing"  # Source280: also inside a private copy, where Source174's text is raised
        except ValueError:
            continue
        _revalidate_workspace_target(
            context,
            target,
            relative,
            before,
            expected=expected,
            kind="reference target",
        )
        return None
    return "unsafe_target"


def repository_local_ref_audit(
    context: MediatedToolContext,
    arguments: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Audit bounded relative HTML/CSS/JavaScript file references."""

    relative_root = _repository_ref_audit_path_argument(
        str(arguments["path"]),
        name="path",
        allow_root=True,
    )
    _check_repository_cancelled(context)
    max_files = int(arguments["max_files"])
    entry_value = arguments.get("entry")
    entry_relative: Path | None = None
    if entry_value is not None:
        entry_relative = _repository_ref_audit_path_argument(
            str(entry_value),
            name="entry",
        )
        root, root_before = _workspace_target(
            context,
            relative_root,
            expected="directory",
        )
        source_relative = relative_root / entry_relative
        source, source_before = _workspace_target(
            context,
            source_relative,
            expected="file",
        )
        files = [(source, source_relative, source_before)]
        directories = [(root, root_before)]
        skipped_symlinks = 0
        skipped_special = 0
        skipped_hidden = 0
        skipped_ignored_directories = 0
        walker_coverage_complete = True
    else:
        (
            files,
            directories,
            skipped_symlinks,
            skipped_special,
            skipped_hidden,
            skipped_ignored_directories,
            walker_coverage_complete,
        ) = _search_snapshot(
            context,
            relative_root,
            max_files=max_files,
            max_depth=MAX_REPOSITORY_REF_AUDIT_DEPTH,
            include_hidden=False,
            allow_truncation=True,
        )

    candidates = [
        item
        for item in files
        if item[1].suffix.lower() in _REPOSITORY_REF_AUDIT_EXTENSIONS
    ]
    missing: list[dict[str, str]] = []
    missing_bytes = 2
    missing_count = 0
    missing_projection_truncated = False
    scanned_files = 0
    scanned_bytes = 0
    observed_reference_count = 0
    checked_ref_count = 0
    skipped_external_ref_count = 0
    skipped_empty_ref_count = 0
    skipped_invalid_ref_count = 0
    skipped_oversize_ref_count = 0
    skipped_oversize_files = 0
    skipped_binary_files = 0
    unsupported_reference_syntax_count = 0
    byte_limit_reached = False
    reference_limit_reached = False
    js_token_limit_reached = False
    inspection_complete = walker_coverage_complete

    def record_missing(source_path: str, reference: str, reason: str) -> None:
        nonlocal missing_bytes, missing_count, missing_projection_truncated
        missing_count += 1
        row = {"from": source_path, "ref": reference, "reason": reason}
        row_bytes = len(_canonical_json(row, name="repository local-reference row"))
        separator_bytes = 1 if missing else 0
        if (
            len(missing) >= MAX_REPOSITORY_REF_AUDIT_MISSING_ROWS
            or missing_bytes + separator_bytes + row_bytes
            > MAX_REPOSITORY_REF_AUDIT_MISSING_BYTES
        ):
            missing_projection_truncated = True
            return
        missing.append(row)
        missing_bytes += separator_bytes + row_bytes

    stop = False
    for target, source_relative, before in candidates:
        _check_repository_cancelled(context)
        before = _revalidate_workspace_target(
            context,
            target,
            source_relative,
            before,
            expected="file",
            kind="file",
        )
        if before.st_size > MAX_REPOSITORY_REF_AUDIT_FILE_BYTES:
            skipped_oversize_files += 1
            inspection_complete = False
            continue
        if scanned_bytes + before.st_size > MAX_REPOSITORY_REF_AUDIT_TOTAL_BYTES:
            byte_limit_reached = True
            inspection_complete = False
            break
        with target.open("rb") as stream:
            material = stream.read(MAX_REPOSITORY_REF_AUDIT_FILE_BYTES + 1)
        _check_repository_cancelled(context)
        if len(material) > MAX_REPOSITORY_REF_AUDIT_FILE_BYTES:
            raise RuntimeError("workspace file grew beyond the reference-audit limit")
        _verify_stable(target, before, kind="file")
        scanned_files += 1
        scanned_bytes += len(material)
        if b"\x00" in material:
            skipped_binary_files += 1
            inspection_complete = False
            continue
        try:
            text = material.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            skipped_binary_files += 1
            inspection_complete = False
            continue
        source_path = source_relative.relative_to(relative_root).as_posix()
        (
            references,
            unsupported,
            scanner_reference_limit_reached,
            scanner_complete,
            scanner_js_token_limit_reached,
        ) = _repository_reference_scan(
            source_relative.suffix.lower(),
            text,
            context,
            MAX_REPOSITORY_REF_AUDIT_REFERENCES - observed_reference_count,
        )
        unsupported_reference_syntax_count += unsupported
        if unsupported or not scanner_complete:
            inspection_complete = False
        if scanner_js_token_limit_reached:
            js_token_limit_reached = True
        for kind, raw_reference in references:
            _check_repository_cancelled(context)
            observed_reference_count += 1
            if len(raw_reference) > MAX_REPOSITORY_REF_AUDIT_REFERENCE_CHARS:
                skipped_oversize_ref_count += 1
                inspection_complete = False
                continue
            reference, disposition = _repository_prepared_reference(
                kind,
                raw_reference,
            )
            if disposition == "empty":
                skipped_empty_ref_count += 1
                continue
            if disposition == "external":
                skipped_external_ref_count += 1
                continue
            if disposition == "invalid_reference":
                skipped_invalid_ref_count += 1
                inspection_complete = False
                continue
            if reference is None:
                raise RuntimeError(
                    "repository reference preparation returned no local reference"
                )
            checked_ref_count += 1
            if disposition == "escapes_root":
                record_missing(source_path, reference, disposition)
                continue
            reference_target, reason = _repository_reference_target(
                relative_root,
                source_relative,
                reference,
            )
            if reason == "invalid_reference":
                skipped_invalid_ref_count += 1
                inspection_complete = False
                continue
            if reason is not None:
                record_missing(source_path, reference, reason)
                continue
            if reference_target is None:
                raise RuntimeError(
                    "repository reference resolution returned no local target"
                )
            status = _repository_reference_status(context, reference_target)
            if status is not None:
                record_missing(source_path, reference, status)
        if scanner_reference_limit_reached:
            reference_limit_reached = True
            inspection_complete = False
            stop = True
        if stop:
            break

    for directory, before in directories:
        _check_repository_cancelled(context)
        relative = directory.relative_to(context.workspace_root)
        _revalidate_workspace_target(
            context,
            directory,
            relative,
            before,
            expected="directory",
            kind="directory",
        )

    coverage_complete = inspection_complete
    result: dict[str, Any] = {
        "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        "path": relative_root.as_posix(),
        "entry": None if entry_relative is None else entry_relative.as_posix(),
        "max_files": max_files,
        "observed_file_count": len(files),
        "candidate_file_count": len(candidates),
        "scanned_file_count": scanned_files,
        "scanned_bytes": scanned_bytes,
        "observed_reference_count": observed_reference_count,
        "checked_ref_count": checked_ref_count,
        "missing": missing,
        "missing_count": missing_count,
        "returned_missing_count": len(missing),
        "missing_projection_truncated": missing_projection_truncated,
        "skipped_external_ref_count": skipped_external_ref_count,
        "skipped_empty_ref_count": skipped_empty_ref_count,
        "skipped_invalid_ref_count": skipped_invalid_ref_count,
        "skipped_oversize_ref_count": skipped_oversize_ref_count,
        "skipped_oversize_files": skipped_oversize_files,
        "skipped_binary_files": skipped_binary_files,
        "unsupported_reference_syntax_count": unsupported_reference_syntax_count,
        "skipped_symlinks": skipped_symlinks,
        "skipped_special": skipped_special,
        "skipped_hidden": skipped_hidden,
        "skipped_ignored_directories": skipped_ignored_directories,
        "byte_limit_reached": byte_limit_reached,
        "reference_limit_reached": reference_limit_reached,
        "js_token_limit_reached": js_token_limit_reached,
        "coverage_scope": "declared_supported_reference_syntax_only",
        "full_language_coverage": False,
        "supported_syntax": list(_REPOSITORY_REF_AUDIT_SUPPORTED_SYNTAX),
        "scan_coverage_complete": coverage_complete,
        "coverage_complete": coverage_complete,
        "truncated": not coverage_complete or missing_projection_truncated,
        "limits": {
            "max_files": max_files,
            "max_depth": MAX_REPOSITORY_REF_AUDIT_DEPTH,
            "max_file_bytes": MAX_REPOSITORY_REF_AUDIT_FILE_BYTES,
            "max_total_bytes": MAX_REPOSITORY_REF_AUDIT_TOTAL_BYTES,
            "max_references": MAX_REPOSITORY_REF_AUDIT_REFERENCES,
            "max_reference_chars": MAX_REPOSITORY_REF_AUDIT_REFERENCE_CHARS,
            "max_reference_depth": MAX_REPOSITORY_REF_AUDIT_REFERENCE_DEPTH,
            "max_missing_rows": MAX_REPOSITORY_REF_AUDIT_MISSING_ROWS,
            "max_missing_bytes": MAX_REPOSITORY_REF_AUDIT_MISSING_BYTES,
            "max_path_bytes": MAX_REPOSITORY_REF_AUDIT_PATH_BYTES,
            "max_javascript_tokens": MAX_REPOSITORY_REF_AUDIT_JS_TOKENS,
            "max_result_bytes": MAX_REPOSITORY_REF_AUDIT_RESULT_BYTES,
        },
    }
    while (
        len(_canonical_json(result, name="repository local-reference result"))
        > MAX_REPOSITORY_REF_AUDIT_RESULT_BYTES
    ):
        if not missing:
            raise RuntimeError("repository local-reference result exceeds its byte limit")
        missing.pop()
        missing_projection_truncated = True
        result["returned_missing_count"] = len(missing)
        result["missing_projection_truncated"] = True
        result["truncated"] = True
    return result


def _search_preview(line: str, match_index: int) -> str:
    if len(line) <= MAX_REPOSITORY_SEARCH_PREVIEW_CHARS:
        return line
    half = MAX_REPOSITORY_SEARCH_PREVIEW_CHARS // 2
    start = max(0, match_index - half)
    end = min(len(line), start + MAX_REPOSITORY_SEARCH_PREVIEW_CHARS)
    start = max(0, end - MAX_REPOSITORY_SEARCH_PREVIEW_CHARS)
    return ("..." if start else "") + line[start:end] + ("..." if end < len(line) else "")


def _validate_safe_repository_regex(pattern: str) -> None:
    escaped = False
    in_class = False
    class_has_content = False
    for index, char in enumerate(pattern):
        if escaped:
            if char.isalnum():
                raise ValueError("safe regex rejects character-class escape aliases")
            escaped = False
            if in_class:
                class_has_content = True
            continue
        if char == "\\":
            escaped = True
            continue
        if in_class:
            if char == "]":
                if not class_has_content:
                    raise ValueError("safe regex character class is empty")
                in_class = False
            else:
                if char == "[":
                    raise ValueError("safe regex character class is nested")
                class_has_content = True
            continue
        if char == "[":
            in_class = True
            class_has_content = False
            continue
        if char in "*+?{}()|":
            raise ValueError(
                "safe regex rejects repetition, grouping, and alternation"
            )
        if char in "^$" and index not in {0, len(pattern) - 1}:
            raise ValueError("safe regex anchors are only valid at pattern boundaries")
    if escaped or in_class:
        raise ValueError("safe regex contains an incomplete escape or character class")


def _repository_search_matcher(
    query: str,
    *,
    mode: str,
    case_sensitive: bool,
) -> Callable[[str], int]:
    if mode == "literal":
        if case_sensitive:
            return lambda line: line.find(query)
        needle = query.casefold()

        def literal_match(line: str) -> int:
            folded_index = line.casefold().find(needle)
            if folded_index <= 0:
                return folded_index
            folded_offset = 0
            for original_index, char in enumerate(line):
                folded_offset += len(char.casefold())
                if folded_index < folded_offset:
                    return original_index
            return len(line)

        return literal_match
    if mode != "safe_regex_v1":
        raise ValueError("repository search mode is unsupported")
    _validate_safe_repository_regex(query)
    try:
        compiled = re.compile(query, 0 if case_sensitive else re.IGNORECASE)
    except re.error as exc:
        raise ValueError("safe repository regex is malformed") from exc

    def regex_match(line: str) -> int:
        match = compiled.search(line)
        return -1 if match is None else match.start()

    return regex_match


def repository_search(
    context: MediatedToolContext,
    arguments: Mapping[str, Any],
    *,
    allow_file_root: bool = False,
) -> Mapping[str, Any]:
    """Search bounded stable UTF-8 files with the selected matching mode."""

    query = str(arguments["query"])
    if "\x00" in query or "\n" in query or "\r" in query:
        raise ValueError("repository search query must be one text line")
    case_sensitive = bool(arguments.get("case_sensitive", True))
    mode = str(arguments.get("mode", "literal"))
    match_index_for = _repository_search_matcher(
        query,
        mode=mode,
        case_sensitive=case_sensitive,
    )
    safe_regex_deadline = (
        time.monotonic() + MAX_REPOSITORY_SEARCH_REGEX_TIMEOUT_SECONDS
        if mode == "safe_regex_v1"
        else None
    )
    max_results = int(arguments["max_results"])
    relative_root = _relative_workspace_path(
        str(arguments.get("path", ".")),
        allow_root=True,
    )
    (
        files,
        directories,
        skipped_symlinks,
        skipped_special,
        skipped_hidden,
        skipped_ignored_directories,
        _coverage_complete,
    ) = _search_snapshot(
        context,
        relative_root,
        allow_file_root=allow_file_root,
    )
    matches: list[dict[str, Any]] = []
    scanned_files = 0
    scanned_bytes = 0
    skipped_binary_or_non_utf8 = 0
    skipped_oversize = 0
    truncated = False
    match_bytes = 2
    for target, relative, before in files:
        _check_repository_cancelled(context)
        before = _revalidate_workspace_target(
            context,
            target,
            relative,
            before,
            expected="file",
            kind="file",
        )
        if before.st_size > MAX_MEDIATED_TOOL_FILE_BYTES:
            skipped_oversize += 1
            continue
        if scanned_bytes + before.st_size > MAX_REPOSITORY_SEARCH_TOTAL_BYTES:
            raise ValueError("repository search exceeds the total byte limit")
        with target.open("rb") as stream:
            material = stream.read(MAX_MEDIATED_TOOL_FILE_BYTES + 1)
        _check_repository_cancelled(context)
        if len(material) > MAX_MEDIATED_TOOL_FILE_BYTES:
            raise RuntimeError("workspace file grew beyond the search file limit")
        _verify_stable(target, before, kind="file")
        scanned_files += 1
        scanned_bytes += len(material)
        if b"\x00" in material:
            skipped_binary_or_non_utf8 += 1
            continue
        try:
            text = material.decode("utf-8")
        except UnicodeDecodeError:
            skipped_binary_or_non_utf8 += 1
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            _check_repository_cancelled(context)
            if safe_regex_deadline is not None:
                if len(line.encode("utf-8")) > MAX_REPOSITORY_SEARCH_REGEX_LINE_BYTES:
                    raise ValueError("safe repository regex line exceeds its byte limit")
                if time.monotonic() >= safe_regex_deadline:
                    raise RuntimeError("safe repository regex exceeded its time limit")
            match_index = match_index_for(line)
            if (
                safe_regex_deadline is not None
                and time.monotonic() >= safe_regex_deadline
            ):
                raise RuntimeError("safe repository regex exceeded its time limit")
            if match_index < 0:
                continue
            match = {
                "path": relative.as_posix(),
                "line": line_number,
                "preview": _search_preview(line, match_index),
                "line_sha256": hashlib.sha256(line.encode("utf-8")).hexdigest(),
            }
            encoded_match_bytes = len(
                _canonical_json(match, name="repository search match")
            )
            separator_bytes = 1 if matches else 0
            if (
                match_bytes + separator_bytes + encoded_match_bytes
                > MAX_REPOSITORY_SEARCH_MATCH_BYTES
            ):
                truncated = True
                break
            matches.append(match)
            match_bytes += separator_bytes + encoded_match_bytes
            if len(matches) >= max_results:
                truncated = True
                break
        if truncated:
            break
    for directory, before in directories:
        _check_repository_cancelled(context)
        relative = directory.relative_to(context.workspace_root)
        _revalidate_workspace_target(
            context,
            directory,
            relative,
            before,
            expected="directory",
            kind="directory",
        )
    return {
        "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
        "path": relative_root.as_posix(),
        "query": query,
        "mode": mode,
        "case_sensitive": case_sensitive,
        "matches": matches,
        "match_count": len(matches),
        "truncated": truncated,
        "scanned_files": scanned_files,
        "scanned_bytes": scanned_bytes,
        "skipped_binary_or_non_utf8": skipped_binary_or_non_utf8,
        "skipped_oversize": skipped_oversize,
        "skipped_symlinks": skipped_symlinks,
        "skipped_special": skipped_special,
        "skipped_hidden": skipped_hidden,
        "skipped_ignored_directories": skipped_ignored_directories,
    }


def tool_discovery_version_for_binding(binding: HarnessRoutingBinding) -> int:
    """Enroll only the explicitly versioned policy; legacy bindings stay exact."""
    if not isinstance(binding, HarnessRoutingBinding):
        raise TypeError("tool discovery requires a routing binding")
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.170.0":
        return 145  # Rocko Apps actions 49152-byte payload limit and apps.actions/omni.manage guidance.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.169.0":
        return 144  # First-class Node runtime and upfront new_project guidance.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.168.0":
        return 143  # VME projects and timeline 49152-byte payload limit.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.167.0":
        return 142  # Rocko Apps v1: apps.read and apps.actions.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.166.0":
        return 141  # Wave 17: orchestrators.manage retire_capsules.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.165.0":
        return 140  # Dynamic latest-upstream engine review and install tools.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.164.0":
        return 139  # Built-in upstream bug-fix PR skill and connector actions.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.163.0":
        return 138
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.162.0":
        return 137
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.161.0":
        return 136
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.160.0":
        return 135
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.159.0":
        return 134  # Installed source map and verified source reads.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.158.0":
        return 133  # Paged conversation recall.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.157.0":
        return 132  # Model Hub removal.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.156.0":
        return 131  # Storage shrink status and requests.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.155.0":
        return 130  # parity-1: page actions a model may now ask for; application update status
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.154.0":
        return 129  # imgnodes1: application.workspaces.image_nodes, the job tool's node read for a mediated worker
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.153.0":
        return 128  # imgtool1: application.workspaces.image_generate, a worker's own picture in its copy
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.152.0":
        return 127  # guidefix1: models.fleet says a CLI login's capacity is its server.cli route row
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.151.0":
        return 126  # planfix1: start_change's editable_paths words name a picture
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.150.0":
        return 125  # merge1: create_workflow's file_scopes words say a file two editors share is merged
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.149.0":
        return 124  # sw26: a listed tool is the model's own to use; only a refusal from a call says no
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.148.0":
        return 123  # Source354: speech reads that change nothing join application.tts.manage.observe
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.147.0":
        return 122  # GB (baby step 7): application.self_build.application_restart
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.146.0":
        return 121  # Source329a: the time a test stage's two commands share; how a keep path is named
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.145.0":
        return 120  # Source317a: the truth about a change's two time fields
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.144.0":
        return 119  # Source315a: a connection's level, and which to take
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.143.0":
        return 118  # Source314a: generate's true words; recommendations are added or rejected
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.142.0":
        return 117  # Source311a: brief; control brief
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.141.0":
        return 116  # Source309b: start_suggested
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.140.0":
        return 115  # Source309a: start_change reason
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.139.0":
        return 114
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.138.0":
        return 113
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.137.0":
        return 112
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.136.0":
        return 111
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.135.0":
        return 110
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.134.0":
        return 109
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.133.0":
        return 108
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.132.0":
        return 107
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.131.0":
        return 106
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.130.0":
        return 105
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.129.0":
        return 104
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.128.0":
        return 103
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.127.0":
        return 102
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.126.0":
        return 101
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.125.0":
        return 100
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.124.0":
        return 99
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.123.0":
        return 98
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.122.0":
        return 97
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.121.0":
        return 96
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.120.0":
        return 95
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.119.0":
        return 94
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.118.0":
        return 93
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.117.0":
        return 92
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.116.0":
        return 91
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.115.0":
        return 90
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.114.0":
        return 89
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.113.0":
        return 88
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.112.0":
        return 87
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.111.0":
        return 86
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.110.0":
        return 85
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.109.0":
        return 84
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.108.0":
        return 83
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.107.0":
        return 82
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.106.0":
        return 81
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.105.0":
        return 80
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.104.0":
        return 79
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.103.0":
        return 78
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.102.0":
        return 78
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.101.0":
        return 77
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.100.0":
        return 76
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.99.0":
        return 75
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.98.0":
        return 74
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.97.0":
        return 73
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.96.0":
        return 72
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.95.0":
        return 71
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.94.0":
        return 70
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.93.0":
        return 69
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.92.0":
        return 68
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.90.0", "2.91.0"}:
        return 67
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.88.0", "2.89.0"}:
        return 66
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.86.0", "2.87.0"}:
        return 65
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.84.0", "2.85.0"}:
        return 64
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.83.0":
        return 63
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.82.0":
        return 62
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.81.0":
        return 61
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.80.0":
        return 60
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.79.0":
        return 59
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.78.0":
        return 58
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.77.0":
        return 57
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.74.0", "2.75.0", "2.76.0"}:
        return 56
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.73.0":
        return 55
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.72.0":
        return 54
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.71.0":
        return 53
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.70.0":
        return 52
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.69.0":
        return 51
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.68.0":
        return 50
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.67.0":
        return 49
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.66.0":
        return 48
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.64.0", "2.65.0"}:
        return 47
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.62.0", "2.63.0"}:
        return 46
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.60.0", "2.61.0"}:
        return 45
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.59.0":
        return 44
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.57.0", "2.58.0"}:
        return 43
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.55.0", "2.56.0"}:
        return 42
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.54.0":
        return 41
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.53.0":
        return 40
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.52.0":
        return 39
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.51.0":
        return 38
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.50.0":
        return 37
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.49.0":
        return 36
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.47.0", "2.48.0"}:
        return 35
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.46.0":
        return 34
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.45.0":
        return 33
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.44.0":
        return 32
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.43.0":
        return 31
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.42.0":
        return 30
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.41.0":
        return 29
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.40.0":
        return 28
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.39.0":
        return 27
    # These policies add phases without changing tool schemas.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.36.0", "2.37.0", "2.38.0"}:
        return 26
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.35.0":
        return 25
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.32.0", "2.33.0", "2.34.0"}:
        return 24
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.31.0":
        return 23
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.30.0":
        return 22
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.29.0", "2.29.1"}:
        return 21
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.28.0":
        return 20
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.27.0":
        return 19
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.26.0":
        return 18
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.25.0":
        return 17
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.24.0":
        return 16
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.23.0":
        return 15
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.22.0":
        return 14
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.21.0":
        return 13
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.20.0":
        return 12
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.19.0":
        return 11
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.18.0":
        return 10
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.17.0":
        return 9
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.16.0":
        return 8
    # Policy2.15 accidentally used discovery1. Preserve that saved fingerprint;
    # an explicit idle-session rebind to2.16 selects the corrected catalog.
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.13.0", "2.14.0"}:
        return 7
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.12.0":
        return 6
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.11.0":
        return 5
    if binding.policy_id == "agent-rocko.default" and binding.policy_version in {"2.9.0", "2.10.0"}:
        return 4
    if binding.policy_id == "agent-rocko.default" and binding.policy_version == "2.8.0":
        return 3
    return 2 if (binding.policy_id == "agent-rocko.default"
                 and binding.policy_version in {"2.5.0", "2.6.0", "2.7.0"}) else 1


def default_mediated_tool_registry(
    *,
    self_build_preparer: MediatedSelfBuildCandidatePreparer | None = None,
    candidate_command_runner: MediatedCandidateCommandRunner | None = None,
    backend_tool_catalog: MediatedBackendToolCatalog | None = None,
    application_tool_catalog: Any | None = None,
    include_model_discovery: bool = False,
    discovery_version: int = 1,
    excluded_application_tool_ids: frozenset[str] = frozenset(),
    granted_effects: frozenset[str] | None = None,
) -> MediatedToolRegistry:
    """Return a sealed AR-owned catalog with only explicitly configured effects."""

    if self_build_preparer is not None and not isinstance(
        self_build_preparer,
        MediatedSelfBuildCandidatePreparer,
    ):
        raise TypeError(
            "self_build_preparer must be a MediatedSelfBuildCandidatePreparer or null"
        )
    if candidate_command_runner is not None and not isinstance(
        candidate_command_runner,
        MediatedCandidateCommandRunner,
    ):
        raise TypeError(
            "candidate_command_runner must be a MediatedCandidateCommandRunner or null"
        )
    if backend_tool_catalog is not None and not isinstance(
        backend_tool_catalog,
        MediatedBackendToolCatalog,
    ):
        raise TypeError(
            "backend_tool_catalog must be a MediatedBackendToolCatalog or null"
        )
    if application_tool_catalog is not None and not callable(
        getattr(application_tool_catalog, "register_into", None)
    ):
        raise TypeError(
            "application_tool_catalog must expose register_into or be null"
        )
    if not isinstance(include_model_discovery, bool):
        raise TypeError("include_model_discovery must be boolean")
    if type(discovery_version) is not int or discovery_version not in TOOL_DISCOVERY_SCHEMA_VERSIONS:
        raise ValueError("unsupported tool discovery version")

    registry = MediatedToolRegistry(granted_effects=granted_effects)

    def register_discovery(definition: MediatedToolDefinition, handler: Any) -> None:
        if include_model_discovery:
            registry.register(definition, handler)

    def catalog_page(
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Return one bounded page of every tool visible to this exact role."""

        if context.routing_binding is None:
            raise RuntimeError("tool discovery requires an exact routing binding")
        offset = int(arguments.get("offset", 0))
        limit = int(arguments.get("limit", 8 if discovery_version >= 43 else 32))
        query = str(arguments.get("query", "")).strip().casefold()
        manifest = registry.manifest(context.routing_binding)
        rows = list(manifest["tools"])
        action_hints = {}
        connector_matches = []
        if discovery_version >= 85:
            # Descriptions are excerpted below. Keep the exact read/action
            # distinction visible without changing definitions or permissions.
            from .mediated_application_services import UPSTREAM_CONTRIBUTION_DISCOVERY, _read_projections
            visible = {row["tool_id"]: row for row in rows}
            if discovery_version >= UPSTREAM_CONTRIBUTION_DISCOVERY and query in {
                "github", "github connectors", "connectors github", "connectors.invoke", "application.connectors.invoke",
            }:
                connector_matches = [visible[tool_id] for tool_id in (
                    "application.connectors.invoke", "application.connectors.invoke.effects",
                ) if tool_id in visible]
            for projection in _read_projections(discovery_version):
                observer = visible.get(projection.tool_id)
                if (observer is None or observer["effect"] != "read_only"
                        or projection.allowed_actions is None):
                    continue
                actions = sorted(projection.allowed_actions)
                action_hints[projection.tool_id] = {"allowed_actions": actions}
                base = "application." + projection.capability_id
                for target in (base, base + ".effects"):
                    if target in visible and visible[target]["effect"] == "external_effect":
                        action_hints.setdefault(target, {}).setdefault("read_projections", []).append(
                            {"tool_id": projection.tool_id, "actions": actions})
        if query and discovery_version >= 23:
            # Search only the already-visible manifest. Keep exact lookups narrow;
            # otherwise retain description matches instead of hiding useful tools.
            exact = [row for row in rows if
                     str(row["tool_id"]).casefold() == query or
                     str(row["tool_id"]).casefold().endswith("." + query)]
            if exact:
                rows = exact
            else:
                terms = query.split()
                ranked = []
                for row in rows:
                    name = (str(row["tool_id"]) + " " + str(row["category"])).casefold()
                    text = name + " " + str(row.get("description", "")).casefold()
                    if discovery_version >= 43:
                        # Names win over boilerplate cross-references. Partial
                        # keyword matches keep useful tools such as child
                        # creation discoverable when a query adds a synonym.
                        unique_terms = set(terms)
                        name_hits = sum(term in name for term in unique_terms)
                        total_hits = sum(term in text for term in unique_terms)
                        if total_hits:
                            ranked.append((-name_hits, -total_hits, row["tool_id"], row))
                    elif all(term in text for term in terms):
                        ranked.append((not all(term in name for term in terms), row["tool_id"], row))
                rows = [item[-1] for item in sorted(ranked, key=lambda item: item[:-1])]
        elif query:
            matches = [
                row
                for row in rows
                if query
                in " ".join(
                    (
                        str(row.get("tool_id", "")),
                        str(row.get("category", "")),
                        str(row.get("description", "")),
                    )
                ).casefold()
            ]
            if discovery_version >= 2:
                # Prefer actual identifiers over cross-references in shared help.
                # Filter before slicing so subsequent pages have stable offsets.
                exact = [row for row in matches if
                         str(row["tool_id"]).casefold() == query or
                         str(row["tool_id"]).casefold().endswith("." + query)]
                named = [row for row in matches if query in
                         (str(row["tool_id"]) + " " + str(row["category"])).casefold()]
                matches = exact or named or matches
            rows = matches
        if connector_matches:
            # The exact read-tool query also offers its write counterpart. For a GitHub
            # keyword search, put both ahead of incidental mentions in other tools.
            rows = connector_matches + [row for row in rows if row not in connector_matches]
        page = rows[offset : offset + limit]
        if discovery_version >= 43:
            header = {
                "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                "catalog_sha256": manifest["catalog_sha256"],
                "routing_receipt_sha256": manifest["routing_receipt_sha256"],
                "offset": offset, "limit": limit, "match_count": len(rows),
                "next_step": ("Every tool listed here is yours to use. One not in your current tool list is "
                              "only not loaded yet: call tool.schema with its exact tool_id, then call it in "
                              "the next step. Only a refusal from that call means it is not allowed."
                              if discovery_version >= 124 else  # sw26
                              "These are discovery summaries, not argument schemas. Use tool.schema "
                              "with the exact tool_id to expose a missing tool's complete schema before "
                              "invoking it."),
            }
            summaries = []
            # Keep the connector pair together on its first page even under a tight soft byte budget.
            min_page_rows = 2 if offset == 0 and len(connector_matches) == 2 else 1
            byte_budget = 16 * 1024 if context.result_page_bytes is None else min(16 * 1024, context.result_page_bytes)
            for row in page:
                description = str(row.get("description", ""))
                excerpt = description.encode("utf-8")[:512].decode("utf-8", errors="ignore")
                summary = {**row, "description": excerpt, "description_truncated": excerpt != description,
                           **action_hints.get(row["tool_id"], {})}
                count = offset + len(summaries) + 1
                candidate = {**header, "tools": [*summaries, summary],
                             "next_offset": count if count < len(rows) else None}
                size = len(_canonical_json(candidate, name="tool discovery page"))
                # ctxfit1 F5: the room the next turn leaves on this route's window, when the runner carries it,
                # can only lower the 16 KiB bound. While rows remain a page holds at least one.
                if size > 16 * 1024:
                    if not summaries:
                        raise ValueError("one discovery summary exceeds the page byte limit")
                    break
                if size > byte_budget and len(summaries) >= min_page_rows:
                    break
                summaries.append(summary)
            count = offset + len(summaries)
            return {**header, "tools": summaries, "next_offset": count if count < len(rows) else None}
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "catalog_sha256": manifest["catalog_sha256"],
            "routing_receipt_sha256": manifest["routing_receipt_sha256"],
            "offset": offset,
            "limit": limit,
            "match_count": len(rows),
            "next_offset": offset + len(page) if offset + len(page) < len(rows) else None,
            "tools": page,
        }

    def tool_schema(
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Return one exact visible schema for promotion on the next model turn."""

        if context.routing_binding is None:
            raise RuntimeError("tool discovery requires an exact routing binding")
        tool_id = str(arguments["tool_id"]).strip()
        lookup = registry.model_schema if discovery_version >= 3 else registry.schema
        try:
            schema = lookup(tool_id, context.routing_binding)
        except MediatedToolPermissionDenied as exc:
            # Burst3: accept unambiguous MCP-prefixed or underscore aliases (e.g. mcp__ar__application_self_build_review_file
            # or application_self_build_review_file) ONLY against tools already visible to this exact routing binding
            # (discovery_version >= 3; legacy v1/v2 keep exact canonical ID lookup).
            matches: list[str] = []
            if discovery_version >= 3:
                normalized = tool_id[len("mcp__ar__"):] if tool_id.startswith("mcp__ar__") else tool_id
                visible = registry.manifest(context.routing_binding)["tools"]
                matches = [
                    row["tool_id"]
                    for row in visible
                    if row["tool_id"] == normalized or row["tool_id"].replace(".", "_") == normalized
                ]
            if len(matches) == 1:
                schema = lookup(matches[0], context.routing_binding)
            else:
                if discovery_version < 6:
                    raise
                # A schema query does not request execution or additional authority.
                # Unknown and hidden names have the same result, without disclosing
                # which exists. Actual invocation checks remain in the executor.
                raise LookupError(
                    "No tool schema is available for that name in this role. "
                    "Use tool.catalog_page to find the exact tool ID; any tool it lists can be loaded here and "
                    "then called. This lookup ran nothing and changed no permission."
                    if discovery_version >= 124 else  # sw26
                    "No tool schema is available for that name in this role. "
                    "Use tool.catalog_page to find an exact visible tool ID. "
                    "This lookup did not invoke the requested tool or grant access."
                ) from exc
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "catalog_sha256": registry.catalog_sha256,
            "tool": schema,
        }

    register_discovery(
        MediatedToolDefinition(
            tool_id="tool.catalog_page",
            version="1.4.0" if discovery_version >= 124 else "1.3.0" if discovery_version >= 43 else "1.2.0" if discovery_version >= 23 else "1.0.0" if discovery_version == 1 else "1.1.0",
            description=(
                "Find the tools this role may use. Every tool listed here is yours to use. One that is not in "
                "your current tool list is only not loaded yet: call tool.schema with its exact tool_id, then "
                "call the tool in the next step. Only a refusal from that call means it is not allowed. "
                "Exact IDs or dotted suffixes return only exact matches. Otherwise keywords rank by name/category "
                "matches, then total description matches; partial matches are included. Default 8 rows, at most "
                "16 KiB per page; descriptions are explicit excerpts. Use next_offset with the same query to "
                "continue. If an exact ID is known, skip search."
                if discovery_version >= 124 else
                "Find tools visible to this role. Exact IDs or dotted suffixes return only exact matches. "
                "Otherwise keywords rank by name/category matches, then total description matches; "
                "partial matches are included. Results are bounded summaries, not callable schemas. "
                "Call tool.schema with the selected exact tool_id to expose its complete schema. "
                "Default8 summaries, at most16KiB per page; descriptions are explicit excerpts. "
                "Use next_offset with the same query to continue. If an exact ID is known, skip search."
                if discovery_version >= 43 else
                "Find tools visible to this role. Exact tool IDs or dotted suffixes "
                "return only exact matches. Otherwise all space-separated keywords "
                "must match a name, category or description, case-insensitively. "
                "Names/categories appear first; description matches remain available. "
                "Keep the query unchanged while paging. If an exact tool ID is known, "
                "call tool.schema directly."
                if discovery_version >= 23 else
                "List one bounded page of all tools visible to this role. Use query "
                "to find a capability, then call tool.schema before using a tool whose "
                "full schema is not present in the current turn."
                if discovery_version == 1 else
                "Find tools visible to this role. An exact tool ID or dotted suffix "
                "takes priority, then names/categories, then description text. Keep "
                "the query unchanged while paging. If an exact tool ID is already "
                "known, call tool.schema directly without searching first."
            ),
            category="tool.discovery",
            effect="read_only",
            required_authorities=("tool.invoke",),
            required_skill_ids=(),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "offset": {
                        "type": "integer",
                        "description": "Zero-based result offset.",
                        "minimum": 0,
                        "maximum": MAX_MEDIATED_TOOL_DEFINITIONS - 1,
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum summaries returned in this page.",
                        "minimum": 1,
                        "maximum": 64,
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional case-insensitive text filter.",
                        "minLength": 1,
                        "maxLength": 256,
                    },
                },
                "required": [],
            },
            approval_required=False,
            max_result_bytes=16 * 1024 if discovery_version >= 43 else 60 * 1024,
        ),
        catalog_page,
    )
    register_discovery(
        MediatedToolDefinition(
            tool_id="tool.schema",
            version=TOOL_DISCOVERY_SCHEMA_VERSIONS[discovery_version],
            description=(
                "Load the full schema of a tool this role may use, by its exact tool ID or function name; you "
                "can call the tool in the next step. Every tool tool.catalog_page lists for this role may be "
                "called once its schema is loaded; only a refusal from that call means it is not allowed. A name "
                "with no tool for this role is a lookup miss: use tool.catalog_page to find the exact ID. API "
                "action names are not tool IDs. A lookup changes no permission."
                if discovery_version >= 124 else
                "Return and promote the full schema for an exact visible tool ID "
                "or advertised function name. An unavailable name is a lookup "
                "miss: use tool.catalog_page to find a visible ID. API action "
                "names are not tool IDs. Discovery never grants execution access."
                if discovery_version >= 6 else
                "Return the exact full schema for one visible tool and promote that "
                "schema into the next model turn."
                if discovery_version == 1 else
                "Return the full schema for one visible tool and promote it into "
                "the next turn. Accepts its exact dotted tool ID or exact function "
                "name shown in the model's tool list. No catalog search is required."
                if discovery_version >= 3 else
                "Return the full schema for one visible tool and promote it into "
                "the next turn. Use a known exact dotted ID directly, including IDs "
                "in published tool guidance; a catalog search is not required."
            ),
            category="tool.discovery",
            effect="read_only",
            required_authorities=("tool.invoke",),
            required_skill_ids=(),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "tool_id": {
                        "type": "string",
                        "description": (
                            "Exact dotted tool_id returned by tool.catalog_page."
                            if discovery_version == 1 else
                            "Exact dotted tool ID or exact function name shown in the model's tool list."
                            if discovery_version >= 3 else
                            "Exact dotted tool_id from the catalog or published tool guidance."
                        ),
                        "minLength": 1,
                        "maxLength": 128,
                    }
                },
                "required": ["tool_id"],
            },
            approval_required=False,
            max_result_bytes=MAX_MEDIATED_TOOL_RESULT_BYTES,
        ),
        tool_schema,
    )
    registry.register(
        MediatedToolDefinition(
            tool_id="repository.file_hash",
            version="1.0.0",
            description=(
                "Hash one bounded regular file inside the assigned workspace without "
                "returning its content."
            ),
            category="repository",
            effect="read_only",
            required_authorities=("repository.read", "tool.invoke"),
            required_skill_ids=("repository.tool-inspect",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Workspace-relative regular file path.",
                        "minLength": 1,
                        "maxLength": 4096,
                    }
                },
                "required": ["path"],
            },
            approval_required=False,
            max_result_bytes=8 * 1024,
        ),
        repository_file_hash,
    )
    registry.register(
        MediatedToolDefinition(
            tool_id="repository.local_ref_audit",
            version="1.0.0",
            description=(
                "Audit bounded relative href, src, CSS url(), and static "
                "fetch/import references in stable HTML, CSS, and JavaScript "
                "files without returning file contents."
            ),
            category="repository",
            effect="read_only",
            required_authorities=("repository.read", "tool.invoke"),
            required_skill_ids=("repository.tool-inspect",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "path": {
                        "type": "string",
                        "description": (
                            "Workspace-relative audit root; use . for the root."
                        ),
                        "minLength": 1,
                        "maxLength": 4096,
                    },
                    "entry": {
                        "type": "string",
                        "description": (
                            "Optional regular file path relative to the audit root."
                        ),
                        "minLength": 1,
                        "maxLength": 4096,
                    },
                    "max_files": {
                        "type": "integer",
                        "description": "Maximum regular files to observe.",
                        "minimum": 1,
                        "maximum": MAX_REPOSITORY_REF_AUDIT_FILES,
                    },
                },
                "required": ["path", "max_files"],
            },
            approval_required=False,
            max_result_bytes=MAX_REPOSITORY_REF_AUDIT_RESULT_BYTES,
        ),
        repository_local_ref_audit,
    )
    registry.register(
        MediatedToolDefinition(
            tool_id="repository.manifest",
            version="1.0.0",
            description=(
                "Return one bounded stable content-free manifest of regular files "
                "under a workspace-relative directory while excluding dependency "
                "and cache trees."
            ),
            category="repository",
            effect="read_only",
            required_authorities=("repository.read", "tool.invoke"),
            required_skill_ids=("repository.tool-inspect",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Workspace-relative directory path; use . for the root.",
                        "minLength": 1,
                        "maxLength": 4096,
                    },
                    "max_files": {
                        "type": "integer",
                        "description": "Maximum regular files to observe.",
                        "minimum": 1,
                        "maximum": MAX_REPOSITORY_SEARCH_FILES,
                    },
                    "max_depth": {
                        "type": "integer",
                        "description": "Maximum directory depth below the selected root.",
                        "minimum": 0,
                        "maximum": MAX_REPOSITORY_MANIFEST_DEPTH,
                    },
                    "include_hidden": {
                        "type": "boolean",
                        "description": (
                            "Include hidden files and directories; dependency and "
                            "cache trees remain excluded."
                        ),
                    },
                },
                "required": ["path", "max_files", "max_depth"],
            },
            approval_required=False,
            max_result_bytes=60 * 1024,
        ),
        repository_manifest,
    )
    registry.register(
        MediatedToolDefinition(
            tool_id="repository.read_range",
            version="1.0.0",
            description=(
                "Read one bounded UTF-8 line range from a stable regular file inside "
                "the assigned workspace."
            ),
            category="repository",
            effect="read_only",
            required_authorities=("repository.read", "tool.invoke"),
            required_skill_ids=("repository.tool-inspect",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Workspace-relative regular UTF-8 file path.",
                        "minLength": 1,
                        "maxLength": 4096,
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "One-based first line to return.",
                        "minimum": 1,
                        "maximum": 10_000_000,
                    },
                    "line_count": {
                        "type": "integer",
                        "description": "Maximum number of consecutive lines to return.",
                        "minimum": 1,
                        "maximum": MAX_REPOSITORY_READ_LINES,
                    },
                },
                "required": ["path", "start_line", "line_count"],
            },
            approval_required=False,
            max_result_bytes=56 * 1024,
        ),
        repository_read_range,
    )
    def search(context: MediatedToolContext, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        return repository_search(context, arguments, allow_file_root=discovery_version >= 5)

    registry.register(
        MediatedToolDefinition(
            tool_id="repository.search",
            version="1.3.0" if discovery_version >= 25 else "1.2.0" if discovery_version >= 5 else "1.1.0",
            description=(
                "Search one workspace-relative UTF-8 file or files under a directory "
                "using a literal string or restricted safe_regex_v1. Bounded and read-only."
                if discovery_version >= 5 else
                "Search bounded stable UTF-8 files under one workspace-relative "
                "directory using a literal string or restricted safe_regex_v1."
            ),
            category="repository",
            effect="read_only",
            required_authorities=("repository.read", "tool.invoke"),
            required_skill_ids=("repository.tool-inspect",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "path": {
                        "type": "string",
                        "description": (
                            "Workspace-relative file or directory path; omit for the root."
                            if discovery_version >= 5 else
                            "Workspace-relative directory path; omit for the root."
                        ),
                        "minLength": 1,
                        "maxLength": 4096,
                    },
                    "query": {
                        "type": "string",
                        "description": (
                            "Single-line literal text or safe_regex_v1. Regex forbids alternation (|), "
                            "grouping (parentheses), and repetition (* + ? {n}); use separate literal "
                            "queries for alternatives."
                            if discovery_version >= 25 else
                            "Single-line literal text or restricted safe regex, according to mode."
                        ),
                        "minLength": 1,
                        "maxLength": 512,
                    },
                    "case_sensitive": {
                        "type": "boolean",
                        "description": "Whether matching preserves case.",
                    },
                    "mode": {
                        "type": "string",
                        "description": "Literal matching or restricted safe regex.",
                        "enum": ["literal", "safe_regex_v1"],
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum matching lines to return.",
                        "minimum": 1,
                        "maximum": MAX_REPOSITORY_SEARCH_RESULTS,
                    },
                },
                "required": ["query", "max_results"],
            },
            approval_required=False,
            max_result_bytes=60 * 1024,
        ),
        search,
    )
    if self_build_preparer is not None:
        registry.register(
            mediated_self_build_status_definition(),
            self_build_preparer.status,
        )
        registry.register(
            mediated_self_build_definition(),
            self_build_preparer,
        )
        if self_build_preparer.qualification_templates:
            registry.register(
                mediated_self_build_plan_definition(),
                self_build_preparer.prepare_plan,
            )
    if candidate_command_runner is not None:
        registry.register(
            mediated_candidate_command_catalog_definition(candidate_command_runner),
            candidate_command_runner.catalog_status,
        )
        registry.register(
            mediated_candidate_command_definition(candidate_command_runner),
            candidate_command_runner.execute,
        )
    if backend_tool_catalog is not None and discovery_version < 66:
        # Preserve both legacy definitions and the catalog hash in backend results.
        bindings = tuple(item for item in backend_tool_catalog.bindings
                         if item.definition.tool_id != "web.read_page")
        backend_tool_catalog = (MediatedBackendToolCatalog(
            bindings, operation_log=backend_tool_catalog.operation_log) if bindings else None)
    if backend_tool_catalog is not None:
        backend_tool_catalog.register_into(registry)
    if application_tool_catalog is not None:
        if excluded_application_tool_ids:
            application_tool_catalog.register_into(registry, excluded_tool_ids=excluded_application_tool_ids)
        else:
            application_tool_catalog.register_into(registry)
    registry.seal()
    return registry


def mediated_tool_invocation_for_binding(
    *,
    invocation_id: str,
    operation_id: str,
    workload_id: str,
    workload_attempt: int,
    tool_id: str,
    tool_version: str,
    arguments: Mapping[str, Any],
    binding: HarnessRoutingBinding,
    lease_id: str,
    fencing_token: int,
    created_at_ns: int,
) -> MediatedToolInvocation:
    """Construct an invocation from one exact already-qualified routing binding."""

    if not isinstance(binding, HarnessRoutingBinding):
        raise TypeError("binding must be a HarnessRoutingBinding")
    return MediatedToolInvocation(
        invocation_id=invocation_id,
        operation_id=operation_id,
        workload_id=workload_id,
        workload_attempt=workload_attempt,
        tool_id=tool_id,
        tool_version=tool_version,
        arguments=arguments,
        routing_receipt_sha256=_routing_sha256(binding),
        role_id=binding.role.role_id,
        selected_skill_ids=tuple(item.skill_id for item in binding.selected_skills),
        lease_id=lease_id,
        fencing_token=fencing_token,
        created_at_ns=created_at_ns,
    )


__all__ = [
    "MAX_REPOSITORY_MANIFEST_DEPTH",
    "MAX_REPOSITORY_MANIFEST_EXTENSION_BUCKETS",
    "MAX_REPOSITORY_MANIFEST_EXTENSION_BYTES",
    "MAX_REPOSITORY_MANIFEST_LARGEST_FILES",
    "MAX_REPOSITORY_MANIFEST_LARGEST_BYTES",
    "MAX_REPOSITORY_MANIFEST_SAMPLE_FILES",
    "MAX_REPOSITORY_MANIFEST_SAMPLE_BYTES",
    "MAX_REPOSITORY_READ_CONTENT_BYTES",
    "MAX_REPOSITORY_READ_LINES",
    "MAX_REPOSITORY_REF_AUDIT_DEPTH",
    "MAX_REPOSITORY_REF_AUDIT_FILES",
    "MAX_REPOSITORY_REF_AUDIT_FILE_BYTES",
    "MAX_REPOSITORY_REF_AUDIT_MISSING_BYTES",
    "MAX_REPOSITORY_REF_AUDIT_MISSING_ROWS",
    "MAX_REPOSITORY_REF_AUDIT_PATH_BYTES",
    "MAX_REPOSITORY_REF_AUDIT_REFERENCES",
    "MAX_REPOSITORY_REF_AUDIT_REFERENCE_CHARS",
    "MAX_REPOSITORY_REF_AUDIT_REFERENCE_DEPTH",
    "MAX_REPOSITORY_REF_AUDIT_RESULT_BYTES",
    "MAX_REPOSITORY_REF_AUDIT_JS_TOKENS",
    "MAX_REPOSITORY_REF_AUDIT_TOTAL_BYTES",
    "MAX_REPOSITORY_SEARCH_DIRECTORIES",
    "MAX_REPOSITORY_SEARCH_ENTRIES",
    "MAX_REPOSITORY_SEARCH_FILES",
    "MAX_REPOSITORY_SEARCH_MATCH_BYTES",
    "MAX_REPOSITORY_SEARCH_PREVIEW_CHARS",
    "MAX_REPOSITORY_SEARCH_RESULTS",
    "MAX_REPOSITORY_SEARCH_TOTAL_BYTES",
    "default_mediated_tool_registry",
    "mediated_tool_invocation_for_binding",
    "tool_discovery_version_for_binding",
    "repository_file_hash",
    "repository_local_ref_audit",
    "repository_manifest",
    "repository_read_range",
    "repository_search",
]
