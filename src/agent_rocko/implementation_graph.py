"""Bounded incremental implementation and capability graph for Agent Rocko."""

from __future__ import annotations

import ast
import base64
import hashlib
import json
import os
import posixpath
import re
import sqlite3
import stat
import threading
from contextlib import contextmanager
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .history_index_recovery import open_history_index
from .history_pages import encoded_size, fitted_prefix
from .implementation_map import fit_map_entry, map_bindings, rebuild_map, source_kind
from .implementation_watch import SourceWatch


IMPLEMENTATION_GRAPH_SCHEMA_VERSION = 1
IMPLEMENTATION_ANALYSIS_VERSION = "3"
# Allow space for the service envelope, freshness, coordinates and cursor.
PAGE_BYTES = 58 * 1024
MAX_IMPLEMENTATION_GRAPH_JSON_BYTES = 2 * 1024 * 1024
MAX_IMPLEMENTATION_FILES = 50_000
MAX_IMPLEMENTATION_FILE_BYTES = 2 * 1024 * 1024
MAX_IMPLEMENTATION_TOTAL_BYTES = 512 * 1024 * 1024
MAX_IMPLEMENTATION_SYMBOLS_PER_FILE = 10_000
MAX_IMPLEMENTATION_RELATIONS_PER_FILE = 50_000
MAX_IMPLEMENTATION_QUERY_RESULTS = 200
MAX_IMPLEMENTATION_QUERY_BYTES = 4_096
MAX_IMPLEMENTATION_EXCERPT_BYTES = 2_048
MAX_CAPABILITY_RECORDS = 10_000
MAX_CAPABILITY_REFERENCES = 512

CAPABILITY_IMPLEMENTATION_STATUSES = (
    "implemented",
    "partial",
    "disabled",
    "unqualified",
    "blocked",
    "obsolete",
)

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_TEXT_SUFFIXES = frozenset(
    {
        ".py",
        ".pyi",
        ".json",
        ".md",
        ".toml",
        ".yaml",
        ".yml",
        ".txt",
        ".ini",
        ".cfg",
        ".sh",
        ".ps1",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".css",
        ".html",
        ".sql",
        ".proto",
        ".rs",
        ".go",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
    }
)
_EXCLUDED_DIRECTORIES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        "dist",
        "build",
        ".recovery", ".team", "credentials", "secrets",
    }
)
_EXCLUDED_DIRECTORY_PREFIXES = (".pytest", "pytest-of-")
_GENERATED_ARTIFACT_TREES = frozenset({"artifacts/qa", "artifacts/maintenance", "state"})
_SECRET_NAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        "id_rsa",
        "id_ed25519",
        "credentials.json",
        "secrets.json",
    }
)
_SECRET_SUFFIXES = frozenset((".pem", ".key", ".p12", ".pfx"))


class ImplementationGraphError(RuntimeError):
    """Base implementation graph failure."""


class ImplementationGraphBusy(ImplementationGraphError):
    """Raised when another process owns the bounded refresh."""


class ImplementationGraphStaleCursor(ImplementationGraphError):
    """Raised when a query cursor belongs to another index generation."""


class ImplementationGraphIntegrityError(ImplementationGraphError):
    """Raised when durable graph content or source snapshots are inconsistent."""


class SourceTreeChanged(ImplementationGraphIntegrityError):
    """A scan overlapped a source update and must be discarded."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds {maximum}")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _strict(value: Any, field: str, expected: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be an object")
    if any(not isinstance(key, str) for key in value):
        raise TypeError(f"{field} keys must be strings")
    missing = [name for name in expected if name not in value]
    unexpected = sorted(key for key in value if key not in expected)
    if missing or unexpected:
        raise ValueError(
            f"{field} fields differ: missing={missing}; unexpected={unexpected}"
        )
    return {name: value[name] for name in expected}


def _ids(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > MAX_CAPABILITY_REFERENCES:
        raise ValueError(f"{field} exceeds its item limit")
    if len(set(result)) != len(result):
        raise ValueError(f"{field} must contain unique values")
    return result


def _bounded_strings(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ValueError(f"{field} must contain nonempty text")
        if len(item.encode("utf-8")) > 512:
            raise ValueError(f"{field} value exceeds its byte limit")
        result.append(item)
    normalized = tuple(sorted(result))
    if len(normalized) > MAX_CAPABILITY_REFERENCES:
        raise ValueError(f"{field} exceeds its item limit")
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field} must contain unique values")
    return normalized


def _paths(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    for path in value:
        if (
            not isinstance(path, str)
            or not path
            or path.startswith("/")
            or ".." in Path(path).parts
            or "\\" in path
        ):
            raise ValueError(f"{field} must contain normalized relative paths")
    return _ids(value, field)


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_IMPLEMENTATION_GRAPH_JSON_BYTES:
        raise ValueError("implementation graph JSON exceeds its limit")
    return encoded


@dataclass(frozen=True)
class ImplementationGraphPolicy:
    max_files: int = MAX_IMPLEMENTATION_FILES
    max_file_bytes: int = MAX_IMPLEMENTATION_FILE_BYTES
    max_total_bytes: int = MAX_IMPLEMENTATION_TOTAL_BYTES
    max_refresh_seconds: int = 120
    include_generated: bool = False

    def __post_init__(self) -> None:
        _positive(self.max_files, "max_files", maximum=MAX_IMPLEMENTATION_FILES)
        _positive(
            self.max_file_bytes,
            "max_file_bytes",
            maximum=MAX_IMPLEMENTATION_FILE_BYTES,
        )
        _positive(
            self.max_total_bytes,
            "max_total_bytes",
            maximum=MAX_IMPLEMENTATION_TOTAL_BYTES,
        )
        _positive(self.max_refresh_seconds, "max_refresh_seconds", maximum=3_600)
        if not isinstance(self.include_generated, bool):
            raise TypeError("include_generated must be a boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "max_files": self.max_files,
            "max_file_bytes": self.max_file_bytes,
            "max_total_bytes": self.max_total_bytes,
            "max_refresh_seconds": self.max_refresh_seconds,
            "include_generated": self.include_generated,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True)
class CapabilityImplementationRecord:
    schema_version: int
    capability_id: str
    display_name: str
    status: str
    owner_capsule_id: str
    build_id: str
    ingress_routes: tuple[str, ...]
    tool_ids: tuple[str, ...]
    file_paths: tuple[str, ...]
    dependency_ids: tuple[str, ...]
    model_route_ids: tuple[str, ...]
    test_ids: tuple[str, ...]
    permission_ids: tuple[str, ...]
    evidence_sha256: tuple[str, ...]
    revision: int
    updated_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != IMPLEMENTATION_GRAPH_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("capability_id", "owner_capsule_id", "build_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.display_name, str) or not self.display_name:
            raise ValueError("display_name must be nonempty text")
        if len(self.display_name.encode("utf-8")) > 512:
            raise ValueError("display_name exceeds its byte limit")
        if self.status not in CAPABILITY_IMPLEMENTATION_STATUSES:
            raise ValueError("capability status is unsupported")
        object.__setattr__(
            self,
            "ingress_routes",
            _bounded_strings(self.ingress_routes, "ingress_routes"),
        )
        for field in (
            "tool_ids",
            "dependency_ids",
            "model_route_ids",
            "test_ids",
            "permission_ids",
        ):
            object.__setattr__(self, field, _ids(getattr(self, field), field))
        object.__setattr__(self, "file_paths", _paths(self.file_paths, "file_paths"))
        evidence = tuple(sorted(_sha256(item, "evidence_sha256") for item in self.evidence_sha256))
        if len(evidence) > MAX_CAPABILITY_REFERENCES:
            raise ValueError("evidence_sha256 exceeds its item limit")
        if len(set(evidence)) != len(evidence):
            raise ValueError("evidence_sha256 must contain unique values")
        object.__setattr__(self, "evidence_sha256", evidence)
        _nonnegative(self.revision, "revision")
        _positive(self.updated_at_ns, "updated_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capability_id": self.capability_id,
            "display_name": self.display_name,
            "status": self.status,
            "owner_capsule_id": self.owner_capsule_id,
            "build_id": self.build_id,
            "ingress_routes": list(self.ingress_routes),
            "tool_ids": list(self.tool_ids),
            "file_paths": list(self.file_paths),
            "dependency_ids": list(self.dependency_ids),
            "model_route_ids": list(self.model_route_ids),
            "test_ids": list(self.test_ids),
            "permission_ids": list(self.permission_ids),
            "evidence_sha256": list(self.evidence_sha256),
            "revision": self.revision,
            "updated_at_ns": self.updated_at_ns,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.as_dict())

    def sha256(self) -> str:
        return hashlib.sha256(self.to_json()).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "CapabilityImplementationRecord":
        fields = _strict(value, "capability", tuple(cls.__dataclass_fields__))
        return cls(
            **{
                **fields,
                "ingress_routes": tuple(fields["ingress_routes"]),
                "tool_ids": tuple(fields["tool_ids"]),
                "file_paths": tuple(fields["file_paths"]),
                "dependency_ids": tuple(fields["dependency_ids"]),
                "model_route_ids": tuple(fields["model_route_ids"]),
                "test_ids": tuple(fields["test_ids"]),
                "permission_ids": tuple(fields["permission_ids"]),
                "evidence_sha256": tuple(fields["evidence_sha256"]),
            }
        )

    @classmethod
    def from_json(cls, value: bytes | str) -> "CapabilityImplementationRecord":
        return cls.from_dict(
            loads_bounded_json(value, max_bytes=MAX_IMPLEMENTATION_GRAPH_JSON_BYTES)
        )


@dataclass(frozen=True)
class ImplementationGraphRefreshResult:
    generation: int
    scanned_files: int
    indexed_files: int
    changed_files: int
    removed_files: int
    skipped_files: int
    indexed_bytes: int
    symbol_count: int
    relation_count: int
    elapsed_ns: int
    policy_sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "scanned_files": self.scanned_files,
            "indexed_files": self.indexed_files,
            "changed_files": self.changed_files,
            "removed_files": self.removed_files,
            "skipped_files": self.skipped_files,
            "indexed_bytes": self.indexed_bytes,
            "symbol_count": self.symbol_count,
            "relation_count": self.relation_count,
            "elapsed_ns": self.elapsed_ns,
            "policy_sha256": self.policy_sha256,
        }


@dataclass(frozen=True)
class ImplementationGraphSearchHit:
    path: str
    language: str
    role: str
    sha256: str
    score_microunits: int
    excerpt: str
    symbol_names: tuple[str, ...]
    capability_ids: tuple[str, ...]

    @property
    def kind(self) -> str:
        return source_kind(self.path)

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "language": self.language,
            "role": self.role,
            "sha256": self.sha256,
            "kind": self.kind,
            "score_microunits": self.score_microunits,
            "excerpt": self.excerpt,
            "symbol_names": list(self.symbol_names),
            "capability_ids": list(self.capability_ids),
        }


@dataclass(frozen=True)
class ImplementationGraphSearchPage:
    generation: int
    query_sha256: str
    hits: tuple[ImplementationGraphSearchHit, ...]
    next_cursor: str | None
    truncated: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "query_sha256": self.query_sha256,
            "hits": [item.as_dict() for item in self.hits],
            "next_cursor": self.next_cursor,
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class _IndexedFile:
    path: str
    size_bytes: int
    modified_ns: int
    sha256: str
    language: str
    role: str
    content: str
    summary: str
    symbols: tuple[tuple[str, str, str, int, int, str], ...]
    relations: tuple[tuple[str, str, str, int], ...]


def _language(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return {
        ".py": "python",
        ".pyi": "python",
        ".json": "json",
        ".md": "markdown",
        ".toml": "toml",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".js": "javascript",
        ".mjs": "javascript",
        ".cjs": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".jsx": "javascript",
        ".sh": "shell",
        ".ps1": "powershell",
        ".sql": "sql",
        ".proto": "protobuf",
        ".rs": "rust",
        ".go": "go",
        ".c": "c",
        ".h": "c",
        ".cpp": "cpp",
        ".hpp": "cpp",
    }.get(suffix, "text")


def _role(path: str) -> str:
    parts = Path(path).parts
    name = Path(path).name.lower()
    if parts and parts[0] == "tests" or name.startswith("test_"):
        return "test"
    if parts and parts[0] == "contracts":
        return "contract"
    if parts and parts[0] in ("docs", "appendices") or Path(path).suffix.lower() == ".md":
        return "documentation"
    if parts and parts[0] in ("config", "packaging"):
        return "configuration"
    return "source"


def _dotted_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return None if prefix is None else f"{prefix}.{node.attr}"
    return None


def _python_graph(
    path: str, content: str
) -> tuple[
    tuple[tuple[str, str, str, int, int, str], ...],
    tuple[tuple[str, str, str, int], ...],
    str,
]:
    try:
        tree = ast.parse(content, filename=path)
    except (SyntaxError, ValueError, RecursionError):
        return (), (), ""
    symbols: list[tuple[str, str, str, int, int, str]] = []
    relations: list[tuple[str, str, str, int]] = []
    scope: list[str] = []
    definition_occurrences: dict[tuple[str, str], int] = {}

    class Visitor(ast.NodeVisitor):
        def _definition(self, node: Any, kind: str) -> None:
            qualified = ".".join((*scope, node.name))
            occurrence_key = (qualified, kind)
            occurrence = definition_occurrences.get(occurrence_key, 0) + 1
            definition_occurrences[occurrence_key] = occurrence
            identity = f"{path}\0{qualified}\0{kind}"
            if occurrence > 1:
                identity = f"{identity}\0occurrence:{occurrence}"
            symbol_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            args = ""
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = ",".join(argument.arg for argument in node.args.args)
            symbols.append(
                (
                    symbol_id,
                    qualified,
                    kind,
                    min((deco.lineno for deco in node.decorator_list), default=node.lineno),
                    int(getattr(node, "end_lineno", node.lineno)),
                    args,
                )
            )
            scope.append(node.name)
            self.generic_visit(node)
            scope.pop()

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self._definition(node, "class")

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._definition(node, "function")

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._definition(node, "async_function")

        def visit_Import(self, node: ast.Import) -> None:
            source = ".".join(scope) or path
            for alias in node.names:
                relations.append((source, alias.name, "imports", int(node.lineno)))

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            source = ".".join(scope) or path
            module = node.module or ""
            if node.level:
                package = path.split("/")[:-1]
                if node.level <= len(package):
                    module = ".".join((*package[:len(package) - node.level + 1], module)).strip(".")
            for alias in node.names:
                target = f"{module}.{alias.name}".strip(".")
                relations.append((source, target, "imports", int(node.lineno)))

        def visit_Call(self, node: ast.Call) -> None:
            target = _dotted_name(node.func)
            if target is not None:
                relations.append(
                    (".".join(scope) or path, target, "calls", int(node.lineno))
                )
            self.generic_visit(node)

    try:
        Visitor().visit(tree)
    except RecursionError:
        return (), (), ""
    if len(symbols) > MAX_IMPLEMENTATION_SYMBOLS_PER_FILE:
        raise ImplementationGraphError("file symbol count exceeds its limit")
    if len(relations) > MAX_IMPLEMENTATION_RELATIONS_PER_FILE:
        raise ImplementationGraphError("file relation count exceeds its limit")
    summary = " ".join((ast.get_docstring(tree, clean=False) or "").split())[:500]
    return tuple(symbols), tuple(relations), summary


_SCRIPT_IMPORT = re.compile(r"(?:from\s+|require\s*\(\s*|import\s*(?:\(\s*)?)['\"]([^'\"]+)['\"]")
_SCRIPT_SYMBOL = re.compile(
    r"^\s*(?:export\s+)?(?:(?:async\s+)?function|class)\s+([A-Za-z_$][\w$]*)"
    r"|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
    r"(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
)
_GENERIC_SYMBOL = re.compile(
    r"^\s*(?:pub\s+|public\s+|private\s+|protected\s+|static\s+|async\s+)*"
    r"(?:class|struct|interface|enum|trait|fn|func|function|def)\s+([A-Za-z_]\w*)"
)
_MARKDOWN_LINK = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def _text_graph(path: str, content: str, language: str):
    """Bounded donor-style lexical hints, not a language server or executable code."""
    symbols, relations = [], []
    summary = ""
    lines = content.splitlines()
    frontmatter = language == "markdown" and bool(lines) and lines[0].strip() == "---"
    for number, line in enumerate(lines, 1):
        stripped = line.strip()
        if number <= 120 and not summary:
            if frontmatter:
                if number > 1 and stripped == "---":
                    frontmatter = False
            elif language == "markdown" and stripped:
                summary = stripped.lstrip("# ")[:500]
            elif stripped.startswith(("//", "#", ";", "/*", "*")) and not stripped.startswith("#!"):
                summary = stripped.lstrip("#/*; ").rstrip("*/ ")[:500]
        pattern = _SCRIPT_SYMBOL if language in {"javascript", "typescript", "html"} else _GENERIC_SYMBOL
        match = pattern.search(line)
        if match and len(symbols) < 2048:
            name = next(value for value in match.groups() if value)
            identity = hashlib.sha256(f"{path}\0{name}\0{number}".encode()).hexdigest()
            symbols.append((identity, name, "lexical_symbol", number, number, stripped[:500]))
        matches = (_SCRIPT_IMPORT.finditer(line) if language in {"javascript", "typescript"}
                   else _MARKDOWN_LINK.finditer(line) if language == "markdown" else ())
        for match in matches:
            target = match.group(1).strip().split("#", 1)[0]
            if not target or "://" in target or target.startswith(("mailto:", "data:")):
                continue
            if target.startswith(".") or language == "markdown":
                target = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            relations.append((path, target[:500], "references" if language == "markdown" else "imports", number))
            if len(relations) > MAX_IMPLEMENTATION_RELATIONS_PER_FILE:
                raise ImplementationGraphError("file relation count exceeds its limit")
    return tuple(symbols), tuple(relations), summary


def _link(metadata: os.stat_result) -> bool:
    return stat.S_ISLNK(metadata.st_mode) or bool(getattr(metadata, "st_file_attributes", 0) & 0x400)


def _file_identity(metadata: os.stat_result) -> tuple[int, int, int, int]:
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns


def _verify_windows_handle(descriptor, root, target):
    import ctypes
    import msvcrt
    from ctypes import wintypes
    final_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    final_path.restype = wintypes.DWORD
    handle = msvcrt.get_osfhandle(descriptor)
    buffer = ctypes.create_unicode_buffer(32768)
    count = final_path(handle, buffer, len(buffer), 0)
    if not 0 < count < len(buffer):
        raise ImplementationGraphIntegrityError("cannot verify opened workspace source")
    name = buffer.value
    if name.startswith("\\\\?\\UNC\\"):
        name = "\\\\" + name[8:]
    else:
        name = name.removeprefix("\\\\?\\")
    opened_path = Path(name)
    if not opened_path.is_relative_to(root):
        raise ImplementationGraphIntegrityError("opened workspace source escaped its root")
    if opened_path != target:
        raise ImplementationGraphIntegrityError("opened workspace source differs from its indexed path")


def _read_source(root: Path, relative: str, maximum: int) -> tuple[bytes, os.stat_result]:
    """Read a bounded regular file; reject path links and source replacement."""
    target = root
    for part in relative.split("/"):
        target = target / part
        if _link(target.lstat()):
            raise ImplementationGraphIntegrityError("workspace source contains a link or reparse point")
    if not target.resolve(strict=True).is_relative_to(root):
        raise ImplementationGraphIntegrityError("workspace source escaped its root")
    before = target.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ImplementationGraphIntegrityError("workspace source is not a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    if os.name == "posix" and os.open in os.supports_dir_fd:
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory_fd = os.open(root, directory_flags)
        try:
            parts = relative.split("/")
            for part in parts[:-1]:
                next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd
            descriptor = os.open(parts[-1], flags, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
    else:
        descriptor = os.open(target, flags)
    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or _file_identity(before) != _file_identity(opened):
            raise SourceTreeChanged("workspace source changed while opening")
        if os.name == "nt":
            _verify_windows_handle(descriptor, root, target)
        payload = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    if len(payload) > maximum:
        raise ImplementationGraphIntegrityError("workspace source exceeds its byte bound")
    if (not target.resolve(strict=True).is_relative_to(root)
            or _file_identity(opened) != _file_identity(after)
            or _link(target.lstat()) or _file_identity(target.lstat()) != _file_identity(after)):
        raise SourceTreeChanged("workspace source changed while reading")
    return payload, after


def _source_path(value):
    if (not isinstance(value, str) or not value or len(value.encode("utf-8")) > 4096
            or any(part in ("", ".", "..") for part in value.split("/"))
            or any(ch in value for ch in ("\\", ":", "\0"))):
        raise ValueError("path must be a normalized relative source path")
    return value


def _is_secret(path: Path) -> bool:
    return (path.name.lower().startswith(".env.") or path.name.lower() in _SECRET_NAMES or path.suffix.lower() in _SECRET_SUFFIXES
            or path.name.lower().endswith(".env"))  # Any .env file, e.g. free-ai-keys.env (Source138).


def _query_terms(query: str) -> tuple[str, ...]:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be nonempty text")
    if len(query.encode("utf-8")) > MAX_IMPLEMENTATION_QUERY_BYTES:
        raise ValueError("query exceeds its byte limit")
    terms: list[str] = []
    current: list[str] = []
    for character in query:
        if character.isalnum() or character in "_./:-":
            current.append(character)
        elif current:
            terms.append("".join(current))
            current = []
    if current:
        terms.append("".join(current))
    normalized = tuple(term for term in terms if any(char.isalnum() for char in term))
    if not normalized:
        raise ValueError("query contains no searchable terms")
    return normalized[:32]


def _fts_query(terms: Sequence[str]) -> str:
    return " AND ".join('"' + term.replace('"', '""') + '"' for term in terms)


def _cursor_encode(generation: int, query_sha256: str, offset: int) -> str:
    payload = {"generation": generation, "query_sha256": query_sha256, "offset": offset}
    encoded = _canonical_json(payload)
    envelope = {"payload": payload, "sha256": hashlib.sha256(encoded).hexdigest()}
    return base64.urlsafe_b64encode(_canonical_json(envelope)).decode("ascii").rstrip("=")


def _cursor_decode(cursor: str, generation: int, query_sha256: str) -> int:
    if not isinstance(cursor, str) or not cursor:
        raise ValueError("cursor must be nonempty text")
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        envelope = loads_bounded_json(raw, max_bytes=4096)
        fields = _strict(envelope, "cursor", ("payload", "sha256"))
        payload = _strict(
            fields["payload"], "cursor.payload", ("generation", "query_sha256", "offset")
        )
        if hashlib.sha256(_canonical_json(payload)).hexdigest() != fields["sha256"]:
            raise ValueError("cursor hash mismatch")
    except Exception as exc:
        raise ValueError("cursor is malformed") from exc
    if payload["generation"] != generation or payload["query_sha256"] != query_sha256:
        raise ImplementationGraphStaleCursor("cursor belongs to another generation/query")
    return _nonnegative(payload["offset"], "cursor.offset")


def _page_coordinates(material, scope, cursor, generation):
    legacy_hash = hashlib.sha256(_canonical_json(material)).hexdigest()
    if cursor and scope in (None, "all"):
        try:
            offset = _cursor_decode(cursor, generation, legacy_hash)
            return "all", legacy_hash, offset, True
        except ImplementationGraphStaleCursor:
            pass
    scope = "own" if scope is None else scope
    if scope not in ("own", "vendor", "donor", "all"):
        raise ValueError("scope must be own, vendor, donor or all")
    digest = hashlib.sha256(_canonical_json({**material, "scope": scope})).hexdigest()
    return scope, digest, _cursor_decode(cursor, generation, digest) if cursor is not None else 0, False


class _RefreshLease:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.descriptor: int | None = None

    def __enter__(self) -> "_RefreshLease":
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError) as exc:
            os.close(descriptor)
            raise ImplementationGraphBusy(
                "implementation graph refresh is already active"
            ) from exc
        self.descriptor = descriptor
        return self

    def __exit__(self, *_: Any) -> None:
        descriptor = self.descriptor
        self.descriptor = None
        if descriptor is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


class ImplementationGraphIndex:
    """One private workspace index with exact generation-bound queries."""

    def __init__(
        self,
        workspace_root: str | Path,
        database_path: str | Path,
        *,
        policy: ImplementationGraphPolicy | None = None,
        state_root: Path | None = None,
        defer_open: bool = False,
        on_recovery=None,
    ) -> None:
        self.workspace_root = Path(os.path.abspath(os.fspath(workspace_root)))
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.policy = policy or ImplementationGraphPolicy()
        self.refresh_lock_path = self.database_path.with_suffix(
            self.database_path.suffix + ".refresh.lock"
        )
        self.observed_changed_generation = None
        self.state_root = None if state_root is None else Path(os.path.abspath(state_root))
        self.watch_publication = (None, None)
        self.is_open = False
        self.open_error = None
        self.state_provider = None
        self._opening = threading.Lock()
        self._lease_owner = threading.local()
        self.on_recovery = on_recovery
        if not defer_open:
            self.ensure_open()

    def ensure_open(self, *, retry=False, stopping=None):
        if self.is_open:
            return
        if stopping is not None and stopping.is_set():
            raise ImplementationGraphError("implementation index open stopped")
        if not self._opening.acquire(blocking=False):
            raise ImplementationGraphBusy("implementation index is opening")
        try:
            if self.is_open:
                return
            if stopping is not None and stopping.is_set():
                raise ImplementationGraphError("implementation index open stopped")
            if self.open_error and not retry:
                raise ImplementationGraphError(self.open_error)
            if self.workspace_root.is_symlink() or not self.workspace_root.is_dir():
                raise ImplementationGraphError("workspace root must be a real directory")
            self.workspace_root = self.workspace_root.resolve(strict=True)
            if self.state_root is not None:
                self.state_root = self.state_root.resolve()
            self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.database_path.exists() and (_link(self.database_path.lstat())
                    or not stat.S_ISREG(self.database_path.lstat().st_mode)):
                raise ImplementationGraphError("index database must be a regular file")
            open_history_index(
                self.database_path,
                lambda: self._initialize(stopping=stopping),
                self.on_recovery,
            )
            if os.name != "nt":
                os.chmod(self.database_path, 0o600)
            self.open_error = None
            self.is_open = True
        except Exception as exc:
            if stopping is None or not stopping.is_set():
                self.open_error = str(exc)[:240]
            raise
        finally:
            self._opening.release()

    @contextmanager
    def refresh_lease(self):
        self.ensure_open(retry=True)
        if getattr(self._lease_owner, "active", False):
            yield
            return
        with _RefreshLease(self.refresh_lock_path):
            self._lease_owner.active = True
            try:
                yield
            finally:
                self._lease_owner.active = False

    def _connect(self) -> sqlite3.Connection:
        self.ensure_open()
        return self._raw_connect()

    def _raw_connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.create_function("source_kind", 1, source_kind, deterministic=True)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _initialize(self, *, stopping=None) -> None:
        connection = self._raw_connect()
        try:
            connection.execute("PRAGMA busy_timeout=100")
            if stopping is not None:
                if stopping.is_set():
                    raise ImplementationGraphError("implementation index open stopped")
                connection.set_progress_handler(stopping.is_set, 10_000)
            try:
                mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                if str(mode).lower() != "wal":
                    raise ImplementationGraphError("index requires WAL journal mode")
                check = connection.execute("PRAGMA quick_check").fetchone()[0]
            except sqlite3.OperationalError as exc:
                if stopping is not None and stopping.is_set():
                    raise ImplementationGraphError("implementation index open stopped") from exc
                raise
            finally:
                if stopping is not None:
                    connection.set_progress_handler(None, 0)
            if check != "ok":
                error = sqlite3.DatabaseError("implementation index failed quick_check")
                error.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
                raise error
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS implementation_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                ) STRICT;
                CREATE TABLE IF NOT EXISTS implementation_files (
                    path TEXT PRIMARY KEY,
                    size_bytes INTEGER NOT NULL,
                    modified_ns INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    language TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    generation INTEGER NOT NULL
                ) STRICT;
                CREATE TABLE IF NOT EXISTS implementation_inputs (
                    path TEXT PRIMARY KEY, stamp TEXT NOT NULL, is_text INTEGER NOT NULL
                ) STRICT;
                CREATE TABLE IF NOT EXISTS implementation_map (
                    path TEXT NOT NULL, kind TEXT NOT NULL, directory INTEGER NOT NULL, entry TEXT NOT NULL,
                    PRIMARY KEY(path,kind,directory)
                ) STRICT;
                CREATE TABLE IF NOT EXISTS implementation_symbols (
                    symbol_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL REFERENCES implementation_files(path) ON DELETE CASCADE,
                    qualified_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    line INTEGER NOT NULL,
                    end_line INTEGER NOT NULL,
                    signature TEXT NOT NULL
                ) STRICT;
                CREATE INDEX IF NOT EXISTS implementation_symbols_name
                    ON implementation_symbols(qualified_name,path);
                CREATE INDEX IF NOT EXISTS implementation_symbols_path
                    ON implementation_symbols(path);
                CREATE TABLE IF NOT EXISTS implementation_relations (
                    relation_id INTEGER PRIMARY KEY,
                    path TEXT NOT NULL REFERENCES implementation_files(path) ON DELETE CASCADE,
                    source_name TEXT NOT NULL,
                    target_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    line INTEGER NOT NULL
                ) STRICT;
                CREATE INDEX IF NOT EXISTS implementation_relations_target
                    ON implementation_relations(target_name,path);
                CREATE INDEX IF NOT EXISTS implementation_relations_path
                    ON implementation_relations(path);
                CREATE TABLE IF NOT EXISTS implementation_capabilities (
                    capability_id TEXT PRIMARY KEY,
                    record_json BLOB NOT NULL,
                    record_sha256 TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    updated_at_ns INTEGER NOT NULL
                ) STRICT;
                CREATE TABLE IF NOT EXISTS implementation_capability_files (
                    capability_id TEXT NOT NULL REFERENCES implementation_capabilities(capability_id) ON DELETE CASCADE,
                    path TEXT NOT NULL,
                    PRIMARY KEY(capability_id,path)
                ) STRICT;
                """
            )
            if "summary" not in {row["name"] for row in connection.execute("PRAGMA table_info(implementation_files)")}:
                connection.execute("ALTER TABLE implementation_files ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
            try:
                connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS implementation_fts "
                    "USING fts5(path UNINDEXED, content, tokenize='unicode61')"
                )
            except sqlite3.OperationalError as exc:
                if "no such module" not in str(exc):
                    raise
                raise ImplementationGraphError(
                    "SQLite FTS5 is required for bounded workspace search"
                ) from exc
            metadata = {
                "schema_version": str(IMPLEMENTATION_GRAPH_SCHEMA_VERSION),
                "workspace_root": str(self.workspace_root),
                "policy_sha256": self.policy.sha256(),
                "generation": "0",
            }
            # An independent reader may open for the first time during a source build.
            # Existing metadata can be validated without taking the writer's lock.
            current = dict(connection.execute("SELECT key,value FROM implementation_meta "
                                              "WHERE key IN ('schema_version','workspace_root','policy_sha256','generation')"))
            if not metadata.keys() <= current.keys():
                connection.execute("BEGIN IMMEDIATE")
                connection.executemany("INSERT OR IGNORE INTO implementation_meta(key,value) VALUES (?,?)",
                                       metadata.items())
                current = dict(connection.execute("SELECT key,value FROM implementation_meta"))
            for key in ("schema_version", "workspace_root", "policy_sha256"):
                if current[key] != metadata[key]:
                    raise ImplementationGraphError(f"index metadata mismatch for {key}; rebuild is required")
            if connection.in_transaction:
                connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _generation(self, connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT value FROM implementation_meta WHERE key='generation'"
        ).fetchone()
        if row is None:
            raise ImplementationGraphIntegrityError("index generation is missing")
        return int(row[0])

    def _candidates(self, started, stopping, watch):
        scanned = 0
        if watch is not None:
            watch.directory(self.workspace_root)
        for directory, names, files in os.walk(self.workspace_root, followlinks=False):
            if time.monotonic() - started > self.policy.max_refresh_seconds:
                raise ImplementationGraphError("implementation graph refresh timed out")
            if stopping is not None and stopping.is_set():
                raise ImplementationGraphError("implementation refresh stopped")
            directory_path = Path(directory)
            # Generated QA and maintenance artifacts are not implementation source.
            # Prune before descent so their files consume no scan or byte budget.
            names[:] = sorted(
                name
                for name in names
                if name.lower() not in _EXCLUDED_DIRECTORIES
                and (directory_path / name) != self.state_root
                and not name.startswith(_EXCLUDED_DIRECTORY_PREFIXES)
                and (directory_path / name).relative_to(self.workspace_root).as_posix()
                not in _GENERATED_ARTIFACT_TREES
                and not _link((directory_path / name).lstat())
            )
            if watch is not None:
                for name in names:
                    watch.directory(directory_path / name)
            for name in sorted(files):
                if stopping is not None and stopping.is_set():
                    raise ImplementationGraphError("implementation refresh stopped")
                if time.monotonic() - started > self.policy.max_refresh_seconds:
                    raise ImplementationGraphError("implementation graph refresh timed out")
                scanned += 1
                if scanned > self.policy.max_files:
                    raise ImplementationGraphError("workspace file count exceeds policy")
                target = directory_path / name
                relative = target.relative_to(self.workspace_root).as_posix()
                if _is_secret(target) or target.suffix.lower() not in _TEXT_SUFFIXES:
                    yield relative, None
                    continue
                info = target.lstat()
                if _link(info) or not stat.S_ISREG(info.st_mode) or info.st_size > self.policy.max_file_bytes:
                    yield relative, None
                else:
                    yield relative, self._stamp(info)

    @staticmethod
    def _stamp(info):
        return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"

    def _inventory(self, started, existing_hashes=None, watch=None, stopping=None):
        inputs, indexed = {}, {}
        scanned = skipped = total = 0
        for relative, stamp in self._candidates(started, stopping, watch):
            scanned += 1
            if stamp is None:
                skipped += 1
                continue
            payload, after = _read_source(self.workspace_root, relative, self.policy.max_file_bytes)
            inputs[relative] = (stamp, True)
            total += len(payload)
            if total > self.policy.max_total_bytes:
                raise ImplementationGraphError("workspace text bytes exceed policy")
            try:
                content = payload.decode("utf-8")
            except UnicodeDecodeError:
                inputs[relative] = (stamp, False)
                skipped += 1
                continue
            language = _language(relative)
            digest = hashlib.sha256(payload).hexdigest()
            unchanged = existing_hashes is not None and existing_hashes.get(relative) == digest
            symbols: tuple[tuple[str, str, str, int, int, str], ...] = ()
            relations: tuple[tuple[str, str, str, int], ...] = ()
            summary = ""
            if not unchanged:
                symbols, relations, summary = (_python_graph(relative, content) if language == "python"
                                               else _text_graph(relative, content, language))
            indexed[relative] = _IndexedFile(
                path=relative,
                size_bytes=len(payload),
                modified_ns=after.st_mtime_ns,
                sha256=digest,
                language=language,
                role=_role(relative),
                content="" if unchanged else content,
                summary=summary,
                symbols=symbols,
                relations=relations,
            )
        return indexed, inputs, scanned, skipped

    def refresh(self, *, revision: str = "", revision_provider=None, stopping=None) -> ImplementationGraphRefreshResult:
        started = time.monotonic()
        with self.refresh_lease():
            while True:
                sampled = revision_provider() if revision_provider else revision
                try:
                    return self._refresh_generation(started, sampled, revision_provider, stopping)
                except (SourceTreeChanged, FileNotFoundError, NotADirectoryError):
                    if time.monotonic() - started >= self.policy.max_refresh_seconds:
                        raise ImplementationGraphError("implementation graph refresh timed out during source updates")

    def _refresh_generation(self, started, revision, revision_provider, stopping):
        connection = self._connect()
        try:
            existing = {
                row["path"]: row["sha256"]
                for row in connection.execute("SELECT path,sha256 FROM implementation_files")
            }
            analysis = connection.execute("SELECT value FROM implementation_meta WHERE key='analysis_version'").fetchone()
            analysis_changed = analysis is None or analysis[0] != IMPLEMENTATION_ANALYSIS_VERSION
        finally:
            connection.close()
        # Always verify source bytes, but reuse the stored syntax graph for
        # unchanged content. A refresh must not repeatedly parse every file.
        watch = self._new_watch()
        indexed, inputs, scanned, skipped = self._inventory(
            started, None if analysis_changed else existing, watch, stopping)
        connection = self._connect()
        try:
            deadline = started + self.policy.max_refresh_seconds
            connection.execute("BEGIN IMMEDIATE")
            def interrupted():
                return time.monotonic() > deadline or (stopping is not None and stopping.is_set())
            connection.set_progress_handler(interrupted, 10_000)
            generation = self._generation(connection) + 1
            removed = sorted(set(existing) - set(indexed))
            changed = sorted(
                path
                for path, item in indexed.items()
                if analysis_changed or existing.get(path) != item.sha256
            )
            # path is intentionally UNINDEXED in FTS5. Resolve row identities
            # once, then delete by rowid instead of scanning the entire text
            # table for every file, including files that are new to the index.
            replacing = set(removed) | (set(changed) & set(existing))
            if replacing:
                obsolete_rows = [
                    (row["rowid"],) for row in connection.execute("SELECT rowid,path FROM implementation_fts")
                    if row["path"] in replacing
                ]
                connection.executemany("DELETE FROM implementation_fts WHERE rowid=?", obsolete_rows)
            for path in removed:
                connection.execute(
                    "DELETE FROM implementation_files WHERE path=?", (path,)
                )
            for path in changed:
                item = indexed[path]
                if path in existing:
                    connection.execute("DELETE FROM implementation_files WHERE path=?", (path,))
                connection.execute(
                    "INSERT INTO implementation_files "
                    "(path,size_bytes,modified_ns,sha256,language,role,content,generation,summary) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        item.path,
                        item.size_bytes,
                        item.modified_ns,
                        item.sha256,
                        item.language,
                        item.role,
                        item.content,
                        generation,
                        item.summary,
                    ),
                )
                connection.execute(
                    "INSERT INTO implementation_fts(path,content) VALUES (?,?)",
                    (item.path, item.content),
                )
                connection.executemany(
                    "INSERT INTO implementation_symbols "
                    "(symbol_id,path,qualified_name,kind,line,end_line,signature) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        (symbol_id, path, name, kind, line, end_line, signature)
                        for symbol_id, name, kind, line, end_line, signature in item.symbols
                    ),
                )
                connection.executemany(
                    "INSERT INTO implementation_relations "
                    "(path,source_name,target_name,kind,line) VALUES (?,?,?,?,?)",
                    (
                        (path, source, target, kind, line)
                        for source, target, kind, line in item.relations
                    ),
                )
            for path in sorted(set(indexed) - set(changed)):
                connection.execute(
                    "UPDATE implementation_files SET generation=?,modified_ns=? WHERE path=?",
                    (generation, indexed[path].modified_ns, path),
                )
            connection.execute(
                "UPDATE implementation_meta SET value=? WHERE key='generation'",
                (str(generation),),
            )
            connection.execute(
                "INSERT OR REPLACE INTO implementation_meta(key,value) VALUES ('analysis_version',?)",
                (IMPLEMENTATION_ANALYSIS_VERSION,),
            )
            connection.execute("DELETE FROM implementation_inputs")
            connection.executemany("INSERT INTO implementation_inputs VALUES (?,?,?)",
                                   ((path, stamp, eligible) for path, (stamp, eligible) in inputs.items()))
            rebuild_map(connection)
            manifest = hashlib.sha256()
            for path in sorted(indexed):
                manifest.update(path.encode("utf-8") + b"\0" + indexed[path].sha256.encode("ascii"))
            connection.executemany("INSERT OR REPLACE INTO implementation_meta(key,value) VALUES (?,?)",
                                   (("source_revision", revision), ("manifest", manifest.hexdigest()),
                                    ("file_count", str(len(indexed)))))
            if time.monotonic() > deadline:
                raise ImplementationGraphError("implementation graph refresh timed out")
            counts = connection.execute(
                "SELECT "
                "(SELECT COUNT(*) FROM implementation_symbols),"
                "(SELECT COUNT(*) FROM implementation_relations)"
            ).fetchone()
            while watch is None or watch.handle is None or watch.changed():
                replacement = self._new_watch() if watch and watch.handle is not None else None
                if self._inputs_changed(inputs, started, stopping, replacement):
                    raise SourceTreeChanged("installed source changed during scan")
                watch = replacement
                if watch is None or watch.handle is None:
                    break  # Without notifications, the metadata verification is our final source check.
            if revision_provider and revision_provider() != revision:
                raise SourceTreeChanged("installed revision changed during scan")
            if interrupted():
                raise ImplementationGraphError("implementation graph refresh timed out or stopped")
            connection.execute("COMMIT")
            self.watch_publication = (generation, watch)
        except BaseException as exc:
            connection.set_progress_handler(None, 0)
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            if isinstance(exc, sqlite3.OperationalError) and time.monotonic() >= deadline:
                raise ImplementationGraphError("implementation graph refresh timed out") from exc
            raise
        finally:
            connection.close()
        return ImplementationGraphRefreshResult(
            generation=generation,
            scanned_files=scanned,
            indexed_files=len(indexed),
            changed_files=len(changed),
            removed_files=len(removed),
            skipped_files=skipped,
            indexed_bytes=sum(item.size_bytes for item in indexed.values()),
            symbol_count=int(counts[0]),
            relation_count=int(counts[1]),
            elapsed_ns=max(1, int((time.monotonic() - started) * 1_000_000_000)),
            policy_sha256=self.policy.sha256(),
        )

    def register_capability(
        self,
        record: CapabilityImplementationRecord,
        *,
        expected_revision: int | None,
    ) -> CapabilityImplementationRecord:
        if not isinstance(record, CapabilityImplementationRecord):
            raise TypeError("record must be a CapabilityImplementationRecord")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                "SELECT record_json,revision FROM implementation_capabilities "
                "WHERE capability_id=?",
                (record.capability_id,),
            ).fetchone()
            if current is None:
                if expected_revision is not None or record.revision != 0:
                    raise ImplementationGraphStaleCursor(
                        "new capability requires null expected revision and revision zero"
                    )
            else:
                current_revision = int(current["revision"])
                if expected_revision != current_revision:
                    raise ImplementationGraphStaleCursor(
                        "capability revision mismatch"
                    )
                if record.revision != current_revision + 1:
                    raise ValueError("replacement capability revision must increment once")
            missing = [
                path
                for path in record.file_paths
                if connection.execute(
                    "SELECT 1 FROM implementation_files WHERE path=?", (path,)
                ).fetchone()
                is None
            ]
            if missing:
                raise ValueError(f"capability references unindexed files: {missing}")
            payload = record.to_json()
            digest = record.sha256()
            connection.execute(
                "INSERT INTO implementation_capabilities "
                "(capability_id,record_json,record_sha256,revision,updated_at_ns) "
                "VALUES (?,?,?,?,?) ON CONFLICT(capability_id) DO UPDATE SET "
                "record_json=excluded.record_json,record_sha256=excluded.record_sha256,"
                "revision=excluded.revision,updated_at_ns=excluded.updated_at_ns",
                (
                    record.capability_id,
                    payload,
                    digest,
                    record.revision,
                    record.updated_at_ns,
                ),
            )
            connection.execute(
                "DELETE FROM implementation_capability_files WHERE capability_id=?",
                (record.capability_id,),
            )
            connection.executemany(
                "INSERT INTO implementation_capability_files(capability_id,path) VALUES (?,?)",
                ((record.capability_id, path) for path in record.file_paths),
            )
            count = connection.execute(
                "SELECT COUNT(*) FROM implementation_capabilities"
            ).fetchone()[0]
            if int(count) > MAX_CAPABILITY_RECORDS:
                raise ImplementationGraphError("capability record limit exceeded")
            connection.execute("COMMIT")
            return record
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def capability(self, capability_id: str) -> CapabilityImplementationRecord | None:
        capability_id = _identifier(capability_id, "capability_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT record_json,record_sha256 FROM implementation_capabilities "
                "WHERE capability_id=?",
                (capability_id,),
            ).fetchone()
            if row is None:
                return None
            record = CapabilityImplementationRecord.from_json(bytes(row["record_json"]))
            if record.sha256() != row["record_sha256"]:
                raise ImplementationGraphIntegrityError(
                    "capability record hash mismatch"
                )
            return record
        finally:
            connection.close()

    def capability_page(self, capability_id, cursor=None):
        record = self.capability(capability_id)
        if record is None:
            raise KeyError(capability_id)
        result = record.as_dict()
        if cursor is None and encoded_size(result) <= PAGE_BYTES:
            return result
        digest = record.sha256()
        offset = 0 if cursor is None else _cursor_decode(cursor, record.revision, digest)
        collections = {key: values for key, values in result.items() if isinstance(values, list)}
        count = max(map(len, collections.values()))
        while True:
            result.update({key: values[offset:offset + count] for key, values in collections.items()})
            if encoded_size(result) <= PAGE_BYTES:
                break
            count = max(1, count // 2)
        more = any(offset + count < len(values) for values in collections.values())
        result["next_cursor"] = _cursor_encode(record.revision, digest, offset + count) if more else None
        return result

    def publish_reconciliation(self, generation, revision, capability_ids):
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            published = dict(connection.execute("SELECT key,value FROM implementation_meta "
                                                "WHERE key IN ('generation','source_revision')"))
            if (published.get("generation"), published.get("source_revision")) != (str(generation), revision):
                raise ImplementationGraphError("source generation changed before capability reconciliation")
            connection.executemany("INSERT OR REPLACE INTO implementation_meta(key,value) VALUES (?,?)", (
                ("reconciled_generation", str(generation)), ("reconciled_revision", revision),
                ("reconciled_catalog", json.dumps(sorted(capability_ids), separators=(",", ":")))))
            connection.execute("COMMIT")
        finally:
            connection.close()

    def publication(self, *, catalog=False):
        connection = self._connect()
        try:
            rows = dict(connection.execute("SELECT key,value FROM implementation_meta WHERE key IN "
                "('generation','source_revision','manifest','analysis_version','file_count','reconciled_generation',"
                "'reconciled_revision',?)", ("reconciled_catalog" if catalog else "",)))
            if catalog:
                rows["capability_ids"] = frozenset(json.loads(rows.pop("reconciled_catalog", "[]")))
            return rows
        finally:
            connection.close()

    def index_state(self, generation=None):
        if self.open_error:
            return f"failed: {self.open_error}. Use action refresh to retry."
        if self.state_provider:
            return self.state_provider(generation)
        return "behind. Installed revision is unverified. Use the application index refresh."

    def self_build_source_state(self, generation):
        meta = self.publication(catalog=True)
        status = self.index_state(generation).split(maxsplit=1)[0].rstrip(".:") if self.state_provider else None
        return {"status": status,
                "reconciled_generation": int(meta.get("reconciled_generation", 0)),
                "source_revision": meta.get("reconciled_revision"),
                "capability_ids": meta["capability_ids"] if "reconciled_generation" in meta else None}

    def _new_watch(self):
        # Standalone readers and maintenance commands do not need a persistent notification handle.
        if self.state_root is None:
            return None
        try:
            return SourceWatch(self.workspace_root, self.database_path)
        except (AttributeError, OSError):
            return None

    def notification_state(self, generation):
        observed, watch = self.watch_publication
        if generation != observed or watch is None or watch.handle is None:
            return None
        return watch.changed()

    def _inputs_changed(self, previous, started, stopping, watch):
        seen = set()
        for path, stamp in self._candidates(started, stopping, watch):
            if stamp is None:
                continue
            seen.add(path)
            old = previous.get(path)
            if old and old[0] == stamp:
                continue
            if old and old[1]:
                return True
            # A newly created eligible filename can still be binary. Probe only that candidate.
            data, _ = _read_source(self.workspace_root, path, self.policy.max_file_bytes)
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                continue
            return True
        return any(is_text and path not in seen for path, (_, is_text) in previous.items())

    def metadata_changed(self, *, stopping=None):
        """Confirm a coarse notification against eligible source before scheduling any rehash."""
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            generation = self._generation(connection)
            if self.notification_state(generation) is False:
                return False
            previous = {path: (stamp, is_text) for path, stamp, is_text in
                        connection.execute("SELECT path,stamp,is_text FROM implementation_inputs")}
            watch = self._new_watch()
            try:
                changed = self._inputs_changed(previous, time.monotonic(), stopping, watch)
            except (SourceTreeChanged, FileNotFoundError, NotADirectoryError):
                changed = True
            if changed:
                self.observed_changed_generation = generation
                return True
            self.watch_publication = (generation, watch)
            return False
        finally:
            connection.close()

    def search(self, query: str, *, limit: int = 20, cursor: str | None = None,
               role: str | None = None, language: str | None = None,
               scope: str | None = None) -> ImplementationGraphSearchPage:
        limit = _positive(limit, "limit", maximum=MAX_IMPLEMENTATION_QUERY_RESULTS)
        terms = _query_terms(query)
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            generation = self._generation(connection)
            material = {"terms": list(terms), "role": role, "language": language}
            scope, query_hash, offset, legacy = _page_coordinates(material, scope, cursor, generation)
            conditions = ["implementation_fts MATCH ?"]
            arguments = [_fts_query(terms)]
            if scope != "all":
                conditions.append("source_kind(f.path)=?")
                arguments.append(scope)
            for name, value in (("role", role), ("language", language)):
                if value is not None:
                    conditions.append("f." + name + "=?")
                    arguments.append(value)
            order = "score,f.path"
            phrase = " ".join(terms).lower()
            if not legacy:
                order = "(instr(lower(f.content),?)>0) DESC,(f.role='source') DESC," + order
                arguments.append(phrase)
                if scope == "all":
                    order = "(source_kind(f.path)='own') DESC," + order
            rows = connection.execute(
                "SELECT f.path,f.language,f.role,f.sha256,f.content,f.modified_ns,f.size_bytes,"
                "bm25(implementation_fts) AS score FROM implementation_fts JOIN implementation_files f "
                "ON f.path=implementation_fts.path WHERE " + " AND ".join(conditions)
                + " ORDER BY " + order + " LIMIT ? OFFSET ?", (*arguments, limit + 1, offset))
            hits = []
            more = False
            for row in rows:
                if len(hits) == limit:
                    more = True
                    break
                self._check_row(row, generation)
                content = row["content"]
                lowered = content.lower()
                position = lowered.find(phrase)
                if position < 0:
                    position = min((n for term in terms if (n := lowered.find(term.lower())) >= 0), default=0)
                start = max(0, position - MAX_IMPLEMENTATION_EXCERPT_BYTES // 4)
                excerpt = content[start:start + MAX_IMPLEMENTATION_EXCERPT_BYTES].encode("utf-8")
                excerpt = excerpt[:MAX_IMPLEMENTATION_EXCERPT_BYTES].decode("utf-8", "ignore")
                symbols = tuple(r[0] for r in connection.execute(
                    "SELECT qualified_name FROM implementation_symbols WHERE path=? ORDER BY line LIMIT 32", (row["path"],)))
                caps = tuple(r[0] for r in connection.execute(
                    "SELECT capability_id FROM implementation_capability_files WHERE path=? ORDER BY capability_id LIMIT 32",
                    (row["path"],)))
                hit = ImplementationGraphSearchHit(row["path"], row["language"], row["role"], row["sha256"],
                    int(round(row["score"] * 1_000_000)), excerpt, symbols, caps)
                hits.append(hit)
            sizes = [encoded_size(h.as_dict()) + 2 for h in hits]
            used = sum(sizes)
            if used > PAGE_BYTES:
                # Spend the budget on distinct hits before optional symbol previews.
                for i in reversed(range(len(hits))):
                    if used <= PAGE_BYTES:
                        break
                    hits[i] = replace(hits[i], symbol_names=())
                    smaller = encoded_size(hits[i].as_dict()) + 2
                    used += smaller - sizes[i]
                    sizes[i] = smaller
                while used > PAGE_BYTES:
                    used -= sizes.pop()
                    hits.pop()
                    more = True
            return ImplementationGraphSearchPage(generation, query_hash, tuple(hits),
                _cursor_encode(generation, query_hash, offset + len(hits)) if more else None, more)
        finally:
            connection.close()

    def _check_row(self, row, generation):
        try:
            info = (self.workspace_root / row["path"]).lstat()
            if not _link(info) and (info.st_size, info.st_mtime_ns) == (row["size_bytes"], row["modified_ns"]):
                return
        except OSError:
            pass
        self.observed_changed_generation = generation

    def inventory(
        self, *, prefix: str = "", limit: int = 50, cursor: str | None = None,
        role: str | None = None, language: str | None = None, scope: str | None = None,
    ) -> dict[str, Any]:
        """Page the shared index, without a filesystem walk or a competing cache."""
        if not isinstance(prefix, str):
            raise TypeError("prefix must be text")
        if prefix:
            prefix = _source_path(prefix.rstrip("/")) + "/"
        limit = _positive(limit, "limit", maximum=MAX_IMPLEMENTATION_QUERY_RESULTS)
        for name, value in (("role", role), ("language", language)):
            if value is not None:
                _identifier(value, name)
        material = {"inventory": prefix, "role": role, "language": language}
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            generation = self._generation(connection)
            scope, query_hash, offset, _ = _page_coordinates(material, scope, cursor, generation)
            conditions, arguments = [], []
            if scope != "all":
                conditions.append("source_kind(path)=?")
                arguments.append(scope)
            if prefix:
                conditions.append("path>=? AND path<?")
                arguments.extend((prefix, prefix + "\uffff"))
            for name, value in (("role", role), ("language", language)):
                if value is not None:
                    conditions.append(name + "=?")
                    arguments.append(value)
            rows = connection.execute(
                "SELECT path,size_bytes,modified_ns,sha256,language,role,summary FROM implementation_files"
                + (" WHERE " + " AND ".join(conditions) if conditions else "")
                + " ORDER BY path LIMIT ? OFFSET ?", (*arguments, limit + 1, offset),
            ).fetchall()
            files = []
            used = 0
            for row in rows[:limit]:
                entry = dict(row, kind=source_kind(row["path"]))
                used += encoded_size(entry) + 2
                if used > PAGE_BYTES:
                    break
                self._check_row(row, generation)
                files.append(entry)
            return {"generation": generation, "files": files,
                    "next_cursor": _cursor_encode(generation, query_hash, offset + len(files)) if len(rows) > len(files) else None,
                    "source_status": "indexed_snapshot", "prefix": prefix}
        finally:
            connection.close()

    def describe(self, path: str, *, relation_limit: int = 200, cursor=None) -> dict[str, Any]:
        normalized = _source_path(path)
        query_hash = hashlib.sha256(_canonical_json({"describe": normalized})).hexdigest()
        relation_limit = _positive(
            relation_limit,
            "relation_limit",
            maximum=MAX_IMPLEMENTATION_QUERY_RESULTS,
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            generation = self._generation(connection)
            offset = 0 if cursor is None else _cursor_decode(cursor, generation, query_hash)
            file_row = connection.execute(
                "SELECT path,size_bytes,modified_ns,sha256,language,role,generation,summary "
                "FROM implementation_files WHERE path=?",
                (normalized,),
            ).fetchone()
            if file_row is None:
                raise KeyError(normalized)
            symbols = [
                dict(row)
                for row in connection.execute(
                    "SELECT symbol_id,qualified_name,kind,line,end_line,signature "
                    "FROM implementation_symbols WHERE path=? ORDER BY line,symbol_id LIMIT ? OFFSET ?",
                    (normalized, relation_limit + 1, offset),
                )
            ]
            relations = [
                dict(row)
                for row in connection.execute(
                    "SELECT source_name,target_name,kind,line FROM implementation_relations "
                    "WHERE path=? ORDER BY line,target_name,relation_id LIMIT ? OFFSET ?",
                    (normalized, relation_limit + 1, offset),
                )
            ]
            capabilities = [
                row[0]
                for row in connection.execute(
                    "SELECT capability_id FROM implementation_capability_files "
                    "WHERE path=? ORDER BY capability_id LIMIT ? OFFSET ?",
                    (normalized, relation_limit + 1, offset),
                )
            ]
            # Import-module prefixes resolve filesystem-relative Python imports and
            # both conventional src layouts. Lexical links are evidence, not calls proven at runtime.
            module = normalized.rsplit(".", 1)[0].replace("/", ".")
            if module.endswith(".__init__"):
                module = module[:-9]
            targets = {normalized}
            if file_row["language"] == "python":
                targets.add(module)
                if module.startswith("src."):
                    targets.add(module[4:])
            elif file_row["language"] in {"javascript", "typescript"}:
                targets.add(normalized.rsplit(".", 1)[0])
            clauses, arguments = [], []
            for target in sorted(targets):
                clauses.append("(r.target_name=? OR (r.target_name>=? AND r.target_name<?))")
                arguments.extend((target, target + ".", target + ".\uffff"))
            incoming = [dict(row) for row in connection.execute(
                "SELECT r.path,r.source_name,r.target_name,r.kind,r.line,f.role "
                "FROM implementation_relations r JOIN implementation_files f ON f.path=r.path "
                "WHERE r.kind IN ('imports','references') AND r.path<>? AND ("
                + " OR ".join(clauses) + ") ORDER BY r.path,r.line,r.relation_id LIMIT ? OFFSET ?",
                (normalized, *arguments, relation_limit + 1, offset),
            )]
            rows = dict(symbols=symbols, relations=relations, incoming=incoming, capability_ids=capabilities)
            # A single generated identifier or signature may itself exceed a tool page.
            for collection in (symbols, relations, incoming):
                for row in collection:
                    for key, value in tuple(row.items()):
                        if isinstance(value, str) and encoded_size(value) > 2048:
                            row[key] = fitted_prefix(value, 2046)
                            row["fields_shortened"] = True
            count = relation_limit
            while True:
                result = {name: entries[:count] for name, entries in rows.items()}
                result["related_tests"] = sorted({row["path"] for row in result["incoming"] if row["role"] == "test"})
                if encoded_size(result) <= PAGE_BYTES or count == 1:
                    break
                count = max(1, count // 2)
            more = any(len(entries) > count for entries in rows.values())
            result.update(file=dict(file_row, kind=source_kind(normalized)), generation=generation,
                          analysis_kind="python_ast" if file_row["language"] == "python" else "lexical_hints",
                          truncated=more, next_cursor=_cursor_encode(generation, query_hash, offset + count) if more else None)
        finally:
            connection.close()
        try:
            payload, _ = _read_source(self.workspace_root, normalized, self.policy.max_file_bytes)
            current_hash = hashlib.sha256(payload).hexdigest()
            result["source_status"] = "current" if current_hash == result["file"]["sha256"] else "changed"
        except FileNotFoundError:
            result["source_status"] = "missing"
        result["requires_refresh"] = result["source_status"] != "current"
        if result["requires_refresh"]:
            # Do not return obsolete symbols/relationships as a current description.
            result.update(symbols=[], relations=[], incoming=[], related_tests=[], capability_ids=[])
            result["file"]["summary"] = ""
            result.update(next_cursor=None, truncated=False)
            self.observed_changed_generation = generation
        return result

    def map(self, *, prefix="", scope=None, limit=50, cursor=None, overview_reserved_bytes=0):
        if not isinstance(prefix, str):
            raise TypeError("prefix must be text")
        prefix = _source_path(prefix.rstrip("/")) if prefix else ""
        limit = _positive(limit, "limit", maximum=MAX_IMPLEMENTATION_QUERY_RESULTS)
        db = self._connect()
        try:
            db.execute("BEGIN")
            generation = self._generation(db)
            scope, digest, offset, _ = _page_coordinates({"map": prefix}, scope, cursor, generation)
            if prefix:
                where = "((path>=? AND path<? AND (directory=0 OR instr(substr(path,?),'/')=0)) OR (path=? AND directory=1))"
                args = [prefix + "/", prefix + "/\uffff", len(prefix) + 2, prefix]
            else:
                where = "directory=1 AND instr(path,'/')=0"
                args = []
            if scope != "all":
                where += " AND kind=?"
                args.append(scope)
            rows = db.execute("SELECT directory,entry FROM implementation_map WHERE " + where +
                              " ORDER BY directory DESC,path,kind LIMIT ? OFFSET ?", (*args, limit + 1, offset))
            entries = []
            used = 0
            has_tests = db.execute("SELECT 1 FROM implementation_files WHERE role='test' LIMIT 1").fetchone()
            budget = PAGE_BYTES if prefix else 7100 - overview_reserved_bytes
            more = False
            for directory, raw in rows:
                entry = json.loads(raw)
                map_bindings(db, entry, directory)
                if not has_tests:
                    for field in ("related_tests", "test_count", "declared_test_count"):
                        entry.pop(field, None)
                entry["type"] = "area" if directory else "module"
                if not prefix:
                    for field in ("capability_ids", "related_tests", "tool_ids"):
                        if field in entry:
                            entry[field] = entry[field][:2]
                fit_map_entry(entry, budget)
                used += encoded_size(entry) + 2
                if len(entries) == limit or (entries and used > budget):
                    more = True
                    break
                entries.append(entry)
            return dict(generation=generation, entries=entries, scope=scope,
                        next_cursor=_cursor_encode(generation, digest, offset + len(entries)) if more else None)
        finally:
            db.close()

    def source(self, path, *, symbol=None, start_line=None, end_line=None, start_column=0, indexed_sha256=None):
        path = _source_path(path)
        parts = Path(path).parts
        if (_is_secret(Path(path)) or Path(path).suffix.lower() not in _TEXT_SUFFIXES
                or any(p.lower() in _EXCLUDED_DIRECTORIES or p.startswith(_EXCLUDED_DIRECTORY_PREFIXES) for p in parts[:-1])
                or any(path.startswith(tree + "/") for tree in _GENERATED_ARTIFACT_TREES)
                or (self.state_root is not None and (self.workspace_root / path).is_relative_to(self.state_root))):
            raise ValueError("path is excluded from source reads")
        if symbol is not None and (not isinstance(symbol, str) or not symbol or end_line is not None):
            raise ValueError("use a symbol name or a line range")
        if symbol is None and start_line is None:
            raise ValueError("source needs a symbol or a start_line")
        db = self._connect()
        try:
            db.execute("BEGIN")
            row = db.execute("SELECT generation,sha256 FROM implementation_files WHERE path=?", (path,)).fetchone()
            if row is None:
                if indexed_sha256 is not None:
                    return dict(path=path, generation=self._generation(db), source_status="missing", restart_required=True,
                                guidance="File left the index between pages. Start again with search.")
                raise KeyError(path)
            matches = [] if symbol is None else db.execute(
                "SELECT line,end_line FROM implementation_symbols WHERE path=? AND qualified_name=? LIMIT 2",
                (path, symbol)).fetchall()
            if symbol is not None and not matches and "." not in symbol:
                matches = db.execute("SELECT line,end_line FROM implementation_symbols "
                                     "WHERE path=? AND substr(qualified_name,?)=? LIMIT 2",
                                     (path, -len(symbol) - 1, "." + symbol)).fetchall()
        finally:
            db.close()
        result = dict(path=path, generation=row["generation"], indexed_sha256=row["sha256"])
        if indexed_sha256 is not None and indexed_sha256 != row["sha256"]:
            return dict(result, source_status="changed", restart_required=True,
                        guidance="Source changed between pages. Start again from the first page.")
        try:
            data, _ = _read_source(self.workspace_root, path, self.policy.max_file_bytes)
        except FileNotFoundError:
            self.observed_changed_generation = row["generation"]
            return dict(result, source_status="missing", requires_refresh=True, restart_required=True,
                        guidance="File disappeared. Refresh and start again with search.")
        actual = hashlib.sha256(data).hexdigest()
        if actual != row["sha256"]:
            self.observed_changed_generation = row["generation"]
            return dict(result, source_status="changed", sha256=actual, requires_refresh=True, restart_required=True,
                        guidance="Refresh the index and start again from the first page.")
        if symbol is not None:
            if len(matches) != 1:
                raise ValueError("symbol is absent or ambiguous; use describe and a line range")
            first, end_line = matches[0]
            if start_line is None:
                start_line = first
            elif _positive(start_line, "start_line") < first:
                raise ValueError("start_line precedes the symbol")
        start = _positive(start_line, "start_line")
        column = _nonnegative(start_column, "start_column")
        # Keep physical line endings (including CRLF) and page oversized lines by character.
        lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$", data.decode("utf-8"))
        end = len(lines) if end_line is None else _positive(end_line, "end_line")
        if (end_line is not None and end < start) or start > max(len(lines), 1):
            raise ValueError("line range is outside the requested source")
        selected = lines[start - 1:min(end, start + 255)]
        if column and (not selected or column >= len(selected[0])):
            raise ValueError("start_column is outside the line")
        chunks = []
        # Both the response and its continuation carry this path.
        room = PAGE_BYTES - 2 * encoded_size(path)
        next_line, next_column = start, column
        for line in selected:
            text = line[next_column:]
            size = encoded_size(text) - 2
            if size > room:
                if not chunks:
                    chunk = fitted_prefix(text, room)
                    chunks.append(chunk)
                    next_column += len(chunk)
                break
            chunks.append(text)
            room -= size
            next_line += 1
            next_column = 0
        more = next_line <= min(end, len(lines))
        continuation = dict(action="source", path=path, indexed_sha256=actual, start_line=next_line,
                            start_column=next_column, end_line=end) if more else None
        return dict(result, next_page=continuation, source_status="current", hash_verified=True, sha256=actual,
                    content="".join(chunks), start_line=start, next_start_line=next_line if more else None,
                    next_start_column=next_column if more else None)

    def verify(self) -> dict[str, Any]:
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            quick = connection.execute("PRAGMA quick_check").fetchone()[0]
            if quick != "ok":
                raise ImplementationGraphIntegrityError(
                    f"SQLite quick_check failed: {quick}"
                )
            orphan_symbols = connection.execute(
                "SELECT COUNT(*) FROM implementation_symbols s LEFT JOIN "
                "implementation_files f ON f.path=s.path WHERE f.path IS NULL"
            ).fetchone()[0]
            orphan_relations = connection.execute(
                "SELECT COUNT(*) FROM implementation_relations r LEFT JOIN "
                "implementation_files f ON f.path=r.path WHERE f.path IS NULL"
            ).fetchone()[0]
            if orphan_symbols or orphan_relations:
                raise ImplementationGraphIntegrityError(
                    "implementation graph contains orphan relations"
                )
            return {
                "ok": True,
                "generation": self._generation(connection),
                "files": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM implementation_files"
                    ).fetchone()[0]
                ),
                "symbols": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM implementation_symbols"
                    ).fetchone()[0]
                ),
                "relations": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM implementation_relations"
                    ).fetchone()[0]
                ),
                "capabilities": int(
                    connection.execute(
                        "SELECT COUNT(*) FROM implementation_capabilities"
                    ).fetchone()[0]
                ),
                "policy_sha256": self.policy.sha256(),
            }
        finally:
            connection.close()


__all__ = [
    "CAPABILITY_IMPLEMENTATION_STATUSES",
    "IMPLEMENTATION_GRAPH_SCHEMA_VERSION",
    "MAX_CAPABILITY_RECORDS",
    "MAX_IMPLEMENTATION_FILES",
    "MAX_IMPLEMENTATION_QUERY_RESULTS",
    "CapabilityImplementationRecord",
    "ImplementationGraphBusy",
    "ImplementationGraphError",
    "ImplementationGraphIndex",
    "ImplementationGraphIntegrityError",
    "ImplementationGraphPolicy",
    "ImplementationGraphRefreshResult",
    "ImplementationGraphSearchHit",
    "ImplementationGraphSearchPage",
    "ImplementationGraphStaleCursor",
]
