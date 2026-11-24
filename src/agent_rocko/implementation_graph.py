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
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json


IMPLEMENTATION_GRAPH_SCHEMA_VERSION = 1
IMPLEMENTATION_ANALYSIS_VERSION = "2"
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
        ".recovery",
    }
)
_EXCLUDED_DIRECTORY_PREFIXES = (".pytest", "pytest-of-")
_GENERATED_ARTIFACT_TREES = frozenset({"artifacts/qa", "artifacts/maintenance"})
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

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "language": self.language,
            "role": self.role,
            "sha256": self.sha256,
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
    except (SyntaxError, ValueError):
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
                    int(node.lineno),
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

    Visitor().visit(tree)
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
            raise ImplementationGraphIntegrityError("workspace source changed while opening")
        payload = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    if len(payload) > maximum:
        raise ImplementationGraphIntegrityError("workspace source exceeds its byte bound")
    if (not target.resolve(strict=True).is_relative_to(root)
            or _file_identity(opened) != _file_identity(after)
            or _link(target.lstat()) or _file_identity(target.lstat()) != _file_identity(after)):
        raise ImplementationGraphIntegrityError("workspace source changed while reading")
    return payload, after


def _is_secret(path: Path) -> bool:
    return (path.name.lower() in _SECRET_NAMES or path.suffix.lower() in _SECRET_SUFFIXES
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
    ) -> None:
        self.workspace_root = Path(os.path.abspath(os.fspath(workspace_root)))
        if not self.workspace_root.exists() or self.workspace_root.is_symlink():
            raise ImplementationGraphError("workspace root must be a real directory")
        if not stat.S_ISDIR(self.workspace_root.lstat().st_mode):
            raise ImplementationGraphError("workspace root must be a directory")
        self.workspace_root = self.workspace_root.resolve(strict=True)
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.database_path.exists() and (
            self.database_path.is_symlink()
            or not stat.S_ISREG(self.database_path.lstat().st_mode)
        ):
            raise ImplementationGraphError("index database must be a regular file")
        self.policy = policy or ImplementationGraphPolicy()
        self.refresh_lock_path = self.database_path.with_suffix(
            self.database_path.suffix + ".refresh.lock"
        )
        self._initialize()
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            if str(mode).lower() != "delete":
                raise ImplementationGraphError("index requires DELETE journal mode")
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
                raise ImplementationGraphError(
                    "SQLite FTS5 is required for bounded workspace search"
                ) from exc
            metadata = {
                "schema_version": str(IMPLEMENTATION_GRAPH_SCHEMA_VERSION),
                "workspace_root": str(self.workspace_root),
                "policy_sha256": self.policy.sha256(),
                "generation": "0",
            }
            connection.execute("BEGIN IMMEDIATE")
            for key, value in metadata.items():
                existing = connection.execute(
                    "SELECT value FROM implementation_meta WHERE key=?", (key,)
                ).fetchone()
                if existing is None:
                    connection.execute(
                        "INSERT INTO implementation_meta(key,value) VALUES (?,?)",
                        (key, value),
                    )
                elif key in ("schema_version", "workspace_root", "policy_sha256") and existing[0] != value:
                    raise ImplementationGraphError(
                        f"index metadata mismatch for {key}; rebuild is required"
                    )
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

    def _inventory(
        self, started: float, existing_hashes: Mapping[str, str] | None = None,
    ) -> tuple[dict[str, _IndexedFile], int, int]:
        indexed: dict[str, _IndexedFile] = {}
        scanned = 0
        skipped = 0
        total = 0
        for directory, names, files in os.walk(self.workspace_root, followlinks=False):
            if time.monotonic() - started > self.policy.max_refresh_seconds:
                raise ImplementationGraphError("implementation graph refresh timed out")
            directory_path = Path(directory)
            # Generated QA and maintenance artifacts are not implementation source.
            # Prune before descent so their files consume no scan or byte budget.
            names[:] = sorted(
                name
                for name in names
                if name not in _EXCLUDED_DIRECTORIES
                and not name.startswith(_EXCLUDED_DIRECTORY_PREFIXES)
                and (directory_path / name).relative_to(self.workspace_root).as_posix()
                not in _GENERATED_ARTIFACT_TREES
                and not _link((directory_path / name).lstat())
            )
            for name in sorted(files):
                if time.monotonic() - started > self.policy.max_refresh_seconds:
                    raise ImplementationGraphError("implementation graph refresh timed out")
                scanned += 1
                if scanned > self.policy.max_files:
                    raise ImplementationGraphError("workspace file count exceeds policy")
                target = directory_path / name
                relative = target.relative_to(self.workspace_root).as_posix()
                if _link(target.lstat()) or _is_secret(target):
                    skipped += 1
                    continue
                if target.suffix.lower() not in _TEXT_SUFFIXES:
                    skipped += 1
                    continue
                before = target.stat()
                if not stat.S_ISREG(before.st_mode) or before.st_size > self.policy.max_file_bytes:
                    skipped += 1
                    continue
                payload, after = _read_source(self.workspace_root, relative, self.policy.max_file_bytes)
                total += len(payload)
                if total > self.policy.max_total_bytes:
                    raise ImplementationGraphError("workspace text bytes exceed policy")
                try:
                    content = payload.decode("utf-8")
                except UnicodeDecodeError:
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
        return indexed, scanned, skipped

    def refresh(self) -> ImplementationGraphRefreshResult:
        started = time.monotonic()
        with _RefreshLease(self.refresh_lock_path):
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
            indexed, scanned, skipped = self._inventory(started, None if analysis_changed else existing)
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                deadline = started + self.policy.max_refresh_seconds
                connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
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
                connection.execute("COMMIT")
                counts = connection.execute(
                    "SELECT "
                    "(SELECT COUNT(*) FROM implementation_symbols),"
                    "(SELECT COUNT(*) FROM implementation_relations)"
                ).fetchone()
            except BaseException:
                connection.set_progress_handler(None, 0)
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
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

    def search(
        self,
        query: str,
        *,
        limit: int = 20,
        cursor: str | None = None,
        role: str | None = None,
        language: str | None = None,
    ) -> ImplementationGraphSearchPage:
        limit = _positive(limit, "limit", maximum=MAX_IMPLEMENTATION_QUERY_RESULTS)
        terms = _query_terms(query)
        query_material = {
            "terms": list(terms),
            "role": role,
            "language": language,
        }
        query_sha256 = hashlib.sha256(_canonical_json(query_material)).hexdigest()
        connection = self._connect()
        try:
            generation = self._generation(connection)
            offset = 0 if cursor is None else _cursor_decode(cursor, generation, query_sha256)
            conditions = ["implementation_fts MATCH ?"]
            arguments: list[Any] = [_fts_query(terms)]
            if role is not None:
                conditions.append("f.role=?")
                arguments.append(role)
            if language is not None:
                conditions.append("f.language=?")
                arguments.append(language)
            arguments.extend((limit + 1, offset))
            rows = connection.execute(
                "SELECT f.path,f.language,f.role,f.sha256,f.content,bm25(implementation_fts) AS score "
                "FROM implementation_fts JOIN implementation_files f "
                "ON f.path=implementation_fts.path WHERE "
                + " AND ".join(conditions)
                + " ORDER BY score,f.path LIMIT ? OFFSET ?",
                tuple(arguments),
            ).fetchall()
            truncated = len(rows) > limit
            selected = rows[:limit]
            hits = []
            for row in selected:
                content = row["content"]
                lowered = content.casefold()
                position = min(
                    (lowered.find(term.casefold()) for term in terms if lowered.find(term.casefold()) >= 0),
                    default=0,
                )
                start = max(0, position - MAX_IMPLEMENTATION_EXCERPT_BYTES // 4)
                excerpt = content[start : start + MAX_IMPLEMENTATION_EXCERPT_BYTES]
                while (
                    len(excerpt.encode("utf-8")) > MAX_IMPLEMENTATION_EXCERPT_BYTES
                ):
                    excerpt = excerpt[:-1]
                symbols = tuple(
                    item[0]
                    for item in connection.execute(
                        "SELECT qualified_name FROM implementation_symbols "
                        "WHERE path=? ORDER BY line LIMIT 32",
                        (row["path"],),
                    )
                )
                capabilities = tuple(
                    item[0]
                    for item in connection.execute(
                        "SELECT capability_id FROM implementation_capability_files "
                        "WHERE path=? ORDER BY capability_id LIMIT 32",
                        (row["path"],),
                    )
                )
                hits.append(
                    ImplementationGraphSearchHit(
                        path=row["path"],
                        language=row["language"],
                        role=row["role"],
                        sha256=row["sha256"],
                        score_microunits=int(round(float(row["score"]) * 1_000_000)),
                        excerpt=excerpt,
                        symbol_names=symbols,
                        capability_ids=capabilities,
                    )
                )
            next_cursor = (
                _cursor_encode(generation, query_sha256, offset + limit)
                if truncated
                else None
            )
            return ImplementationGraphSearchPage(
                generation=generation,
                query_sha256=query_sha256,
                hits=tuple(hits),
                next_cursor=next_cursor,
                truncated=truncated,
            )
        finally:
            connection.close()

    def inventory(
        self, *, prefix: str = "", limit: int = 50, cursor: str | None = None,
        role: str | None = None, language: str | None = None,
    ) -> dict[str, Any]:
        """Page the shared index, without a filesystem walk or a competing cache."""
        if not isinstance(prefix, str):
            raise TypeError("prefix must be text")
        if prefix:
            prefix = _paths((prefix.rstrip("/"),), "prefix")[0] + "/"
        limit = _positive(limit, "limit", maximum=MAX_IMPLEMENTATION_QUERY_RESULTS)
        for name, value in (("role", role), ("language", language)):
            if value is not None:
                _identifier(value, name)
        query_hash = hashlib.sha256(_canonical_json({"inventory": prefix, "role": role, "language": language})).hexdigest()
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            generation = self._generation(connection)
            offset = 0 if cursor is None else _cursor_decode(cursor, generation, query_hash)
            conditions, arguments = [], []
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
            return {"generation": generation, "files": [dict(row) for row in rows[:limit]],
                    "next_cursor": _cursor_encode(generation, query_hash, offset + limit) if len(rows) > limit else None,
                    "source_status": "indexed_snapshot", "prefix": prefix}
        finally:
            connection.close()

    def describe(self, path: str, *, relation_limit: int = 200) -> dict[str, Any]:
        normalized = _paths((path,), "path")[0]
        relation_limit = _positive(
            relation_limit,
            "relation_limit",
            maximum=MAX_IMPLEMENTATION_QUERY_RESULTS,
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN")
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
                    "FROM implementation_symbols WHERE path=? ORDER BY line LIMIT ?",
                    (normalized, relation_limit + 1),
                )
            ]
            relations = [
                dict(row)
                for row in connection.execute(
                    "SELECT source_name,target_name,kind,line FROM implementation_relations "
                    "WHERE path=? ORDER BY line,target_name LIMIT ?",
                    (normalized, relation_limit + 1),
                )
            ]
            truncated = len(symbols) > relation_limit or len(relations) > relation_limit
            symbols = symbols[:relation_limit]
            relations = relations[:relation_limit]
            capabilities = [
                row[0]
                for row in connection.execute(
                    "SELECT capability_id FROM implementation_capability_files "
                    "WHERE path=? ORDER BY capability_id LIMIT ?",
                    (normalized, relation_limit + 1),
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
                + " OR ".join(clauses) + ") ORDER BY r.path,r.line LIMIT ?",
                (normalized, *arguments, relation_limit + 1),
            )]
            result = {
                "file": dict(file_row),
                "symbols": symbols,
                "relations": relations,
                "capability_ids": capabilities[:relation_limit],
                "incoming": incoming[:relation_limit],
                "related_tests": sorted({row["path"] for row in incoming[:relation_limit] if row["role"] == "test"}),
                "analysis_kind": "python_ast" if file_row["language"] == "python" else "lexical_hints",
                "truncated": truncated or len(incoming) > relation_limit or len(capabilities) > relation_limit,
            }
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
        return result

    def verify(self) -> dict[str, Any]:
        connection = self._connect()
        try:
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
