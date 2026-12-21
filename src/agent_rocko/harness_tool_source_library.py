"""Exact, non-executing inventory of the preserved TQ tool source.

The donor files are evidence and an adaptation backlog, not an import path.
This module parses their registration decorators with the standard-library AST
and never imports or executes donor code.
"""

from __future__ import annotations

import ast
import hashlib
import re
import stat
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import read_bounded_json


HARNESS_TOOL_SOURCE_LIBRARY_SCHEMA_VERSION = 1
MAX_HARNESS_TOOL_SOURCE_FILE_BYTES = 512 * 1024
MAX_HARNESS_TOOL_SOURCE_LIBRARY_BYTES = 4 * 1024 * 1024
MAX_HARNESS_TOOL_SOURCE_FILES = 128
MAX_HARNESS_TOOL_SOURCE_ENTRIES = 1024
MAX_HARNESS_TOOL_SOURCE_PAGE = 128
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_TOOL_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}\Z")
_FILTER = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_./:-]{0,255}\Z")
_REGISTER_DECORATORS = frozenset(
    {"register_tool", "register", "_maybe_register", "_maybe_register_v2"}
)


class HarnessToolSourceLibraryError(RuntimeError):
    """The retained donor tool payload failed an integrity check."""


def _decorator_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _literal_string(node: ast.expr, field: str, *, maximum: int) -> str:
    if (
        not isinstance(node, ast.Constant)
        or not isinstance(node.value, str)
        or not node.value.strip()
        or len(node.value) > maximum
    ):
        raise HarnessToolSourceLibraryError(f"{field} must be bounded literal text")
    return node.value.strip()


def _literal_bool(node: ast.expr, field: str) -> bool:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, bool):
        raise HarnessToolSourceLibraryError(f"{field} must be a literal boolean")
    return node.value


@dataclass(frozen=True)
class HarnessToolSourceEntry:
    """One statically observed donor tool registration."""

    tool_id: str
    description: str
    category: str
    source_path: str
    source_sha256: str
    function_name: str
    line: int
    registration_gate: str
    parallel_safe: bool | None
    retryable: bool | None
    adaptation_state: str = "preserved_pending_adaptation"

    def __post_init__(self) -> None:
        if _TOOL_ID.fullmatch(self.tool_id) is None:
            raise ValueError("tool_id is not a safe identifier")
        if not self.description or len(self.description) > 4096:
            raise ValueError("description must be bounded nonempty text")
        if _FILTER.fullmatch(self.category) is None:
            raise ValueError("category is not a safe identifier")
        if (
            not self.source_path
            or "\\" in self.source_path
            or ".." in Path(self.source_path).parts
        ):
            raise ValueError("source_path must be normalized and relative")
        if _SHA256.fullmatch(self.source_sha256) is None:
            raise ValueError("source_sha256 must be lowercase SHA-256")
        if not self.function_name or len(self.function_name) > 256:
            raise ValueError("function_name must be bounded nonempty text")
        if isinstance(self.line, bool) or not isinstance(self.line, int) or self.line < 1:
            raise ValueError("line must be a positive integer")
        if self.registration_gate not in _REGISTER_DECORATORS:
            raise ValueError("registration_gate is unsupported")
        if self.parallel_safe is not None and not isinstance(self.parallel_safe, bool):
            raise TypeError("parallel_safe must be boolean or None")
        if self.retryable is not None and not isinstance(self.retryable, bool):
            raise TypeError("retryable must be boolean or None")
        if self.adaptation_state != "preserved_pending_adaptation":
            raise ValueError("donor source cannot become qualified implicitly")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": HARNESS_TOOL_SOURCE_LIBRARY_SCHEMA_VERSION,
            "tool_id": self.tool_id,
            "description": self.description,
            "category": self.category,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "function_name": self.function_name,
            "line": self.line,
            "registration_gate": self.registration_gate,
            "parallel_safe": self.parallel_safe,
            "retryable": self.retryable,
            "adaptation_state": self.adaptation_state,
            "source_preserved": True,
            "production_registry_enabled": False,
            "execution_enabled": False,
        }


class HarnessToolSourceLibrary:
    """Read-only, bounded, provenance-checked donor tool inventory."""

    def __init__(self, library_root: str | Path) -> None:
        self.library_root = Path(library_root).resolve(strict=True)
        if self.library_root.is_symlink() or not self.library_root.is_dir():
            raise HarnessToolSourceLibraryError(
                "tool source library root must be a real directory"
            )
        manifest_path = self.library_root / "tool-source-manifest.json"
        if manifest_path.is_symlink():
            raise HarnessToolSourceLibraryError("tool source manifest cannot be a symlink")
        manifest = read_bounded_json(manifest_path, max_bytes=64 * 1024)
        if (
            not isinstance(manifest, Mapping)
            or type(manifest.get("schema_version")) is not int
            or manifest.get("schema_version") != 1
        ):
            raise HarnessToolSourceLibraryError("tool source manifest is invalid")
        library_id = manifest.get("library_id")
        if not isinstance(library_id, str) or _FILTER.fullmatch(library_id) is None:
            raise HarnessToolSourceLibraryError("tool source manifest library_id is invalid")
        payload = manifest.get("payload")
        qualification = manifest.get("qualification")
        if not isinstance(payload, Mapping) or not isinstance(qualification, Mapping):
            raise HarnessToolSourceLibraryError(
                "tool source manifest sections are invalid"
            )
        if (
            qualification.get("source_preserved") is not True
            or qualification.get("production_registry_enabled") is not False
            or qualification.get("execution_enabled") is not False
            or qualification.get("adaptation_required") is not True
        ):
            raise HarnessToolSourceLibraryError(
                "tool source manifest cannot implicitly qualify donor code"
            )
        root_value = payload.get("root")
        if root_value != "tq-tool-source/tools":
            raise HarnessToolSourceLibraryError("tool source root is not canonical")
        source_root = (self.library_root / root_value).resolve(strict=True)
        try:
            source_root.relative_to(self.library_root)
        except ValueError as error:
            raise HarnessToolSourceLibraryError(
                "tool source root escaped the library"
            ) from error
        if source_root.is_symlink() or not source_root.is_dir():
            raise HarnessToolSourceLibraryError(
                "tool source root must be a real directory"
            )
        self.manifest = MappingProxyType(dict(manifest))
        self.source_root = source_root
        entries, aggregate, total_bytes, file_count = self._load_entries()
        if payload.get("aggregate_sha256") != aggregate:
            raise HarnessToolSourceLibraryError(
                "tool source aggregate SHA-256 differs"
            )
        if (
            type(payload.get("file_count")) is not int
            or payload.get("file_count") != file_count
        ):
            raise HarnessToolSourceLibraryError("tool source file count differs")
        if (
            type(payload.get("total_bytes")) is not int
            or payload.get("total_bytes") != total_bytes
        ):
            raise HarnessToolSourceLibraryError("tool source byte count differs")
        if (
            type(payload.get("tool_registration_count")) is not int
            or payload.get("tool_registration_count") != len(entries)
        ):
            raise HarnessToolSourceLibraryError(
                "tool source registration count differs"
            )
        unique_count = len({entry.tool_id for entry in entries})
        if (
            type(payload.get("unique_tool_count")) is not int
            or payload.get("unique_tool_count") != unique_count
        ):
            raise HarnessToolSourceLibraryError("tool source unique tool count differs")
        if unique_count != len(entries):
            raise HarnessToolSourceLibraryError(
                "tool source contains duplicate registered tool IDs"
            )
        self.aggregate_sha256 = aggregate
        self.total_bytes = total_bytes
        self.file_count = file_count
        self.entries = entries
        self.entry_map = MappingProxyType({entry.tool_id: entry for entry in entries})

    def _files(self) -> tuple[tuple[str, bytes, str], ...]:
        pending = [self.source_root]
        found: list[tuple[str, bytes, str]] = []
        total_bytes = 0
        while pending:
            directory = pending.pop()
            if stat.S_ISLNK(directory.lstat().st_mode):
                raise HarnessToolSourceLibraryError(
                    "tool source contains a symlink directory"
                )
            for path in sorted(directory.iterdir(), key=lambda item: item.name):
                observed = path.lstat()
                if stat.S_ISLNK(observed.st_mode):
                    raise HarnessToolSourceLibraryError("tool source contains a symlink")
                if stat.S_ISDIR(observed.st_mode):
                    pending.append(path)
                    continue
                if not stat.S_ISREG(observed.st_mode):
                    raise HarnessToolSourceLibraryError(
                        "tool source contains a special file"
                    )
                if path.suffix != ".py":
                    raise HarnessToolSourceLibraryError(
                        "tool source contains a non-Python file"
                    )
                if observed.st_size > MAX_HARNESS_TOOL_SOURCE_FILE_BYTES:
                    raise HarnessToolSourceLibraryError(
                        "tool source file exceeds its byte bound"
                    )
                total_bytes += observed.st_size
                if total_bytes > MAX_HARNESS_TOOL_SOURCE_LIBRARY_BYTES:
                    raise HarnessToolSourceLibraryError(
                        "tool source exceeds its total byte bound"
                    )
                with path.open("rb") as handle:
                    raw = handle.read(MAX_HARNESS_TOOL_SOURCE_FILE_BYTES + 1)
                if len(raw) > MAX_HARNESS_TOOL_SOURCE_FILE_BYTES or len(raw) != observed.st_size:
                    raise HarnessToolSourceLibraryError(
                        "tool source file changed while loading"
                    )
                relative = path.relative_to(self.source_root).as_posix()
                found.append((relative, raw, hashlib.sha256(raw).hexdigest()))
                if len(found) > MAX_HARNESS_TOOL_SOURCE_FILES:
                    raise HarnessToolSourceLibraryError(
                        "tool source has too many files"
                    )
        return tuple(sorted(found, key=lambda item: item[0]))

    def _load_entries(
        self,
    ) -> tuple[tuple[HarnessToolSourceEntry, ...], str, int, int]:
        entries: list[HarnessToolSourceEntry] = []
        aggregate = hashlib.sha256()
        total_bytes = 0
        file_count = 0
        for relative, raw, source_sha256 in self._files():
            aggregate.update(relative.encode("utf-8"))
            aggregate.update(b"\0")
            aggregate.update(source_sha256.encode("ascii"))
            aggregate.update(b"\n")
            total_bytes += len(raw)
            file_count += 1
            try:
                tree = ast.parse(raw, filename=relative)
            except (SyntaxError, UnicodeDecodeError) as error:
                raise HarnessToolSourceLibraryError(
                    f"{relative} is not valid UTF-8 Python source"
                ) from error
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not isinstance(decorator, ast.Call):
                        continue
                    gate = _decorator_name(decorator.func)
                    if gate not in _REGISTER_DECORATORS:
                        continue
                    if len(decorator.args) < 2:
                        raise HarnessToolSourceLibraryError(
                            f"{relative}:{node.lineno} has an incomplete registration"
                        )
                    tool_id = _literal_string(
                        decorator.args[0],
                        f"{relative}:{node.lineno}.tool_id",
                        maximum=256,
                    )
                    if _TOOL_ID.fullmatch(tool_id) is None:
                        raise HarnessToolSourceLibraryError(
                            f"{relative}:{node.lineno} has an unsafe tool ID"
                        )
                    description = _literal_string(
                        decorator.args[1],
                        f"{relative}:{node.lineno}.description",
                        maximum=4096,
                    )
                    keywords = {
                        keyword.arg: keyword.value
                        for keyword in decorator.keywords
                        if keyword.arg is not None
                    }
                    category_node = keywords.get("category")
                    if category_node is None:
                        raise HarnessToolSourceLibraryError(
                            f"{relative}:{node.lineno} omitted its category"
                        )
                    category = _literal_string(
                        category_node,
                        f"{relative}:{node.lineno}.category",
                        maximum=256,
                    )
                    if _FILTER.fullmatch(category) is None:
                        raise HarnessToolSourceLibraryError(
                            f"{relative}:{node.lineno} has an unsafe category"
                        )
                    parallel_node = keywords.get("parallel_safe")
                    retryable_node = keywords.get("retryable")
                    entries.append(
                        HarnessToolSourceEntry(
                            tool_id=tool_id,
                            description=description,
                            category=category,
                            source_path=relative,
                            source_sha256=source_sha256,
                            function_name=node.name,
                            line=node.lineno,
                            registration_gate=gate,
                            parallel_safe=(
                                None
                                if parallel_node is None
                                else _literal_bool(
                                    parallel_node,
                                    f"{relative}:{node.lineno}.parallel_safe",
                                )
                            ),
                            retryable=(
                                None
                                if retryable_node is None
                                else _literal_bool(
                                    retryable_node,
                                    f"{relative}:{node.lineno}.retryable",
                                )
                            ),
                        )
                    )
                    if len(entries) > MAX_HARNESS_TOOL_SOURCE_ENTRIES:
                        raise HarnessToolSourceLibraryError(
                            "tool source has too many registrations"
                        )
        return (
            tuple(sorted(entries, key=lambda entry: entry.tool_id)),
            aggregate.hexdigest(),
            total_bytes,
            file_count,
        )

    def summary(self) -> dict[str, Any]:
        categories = Counter(entry.category for entry in self.entries)
        modules = Counter(entry.source_path for entry in self.entries)
        gates = Counter(entry.registration_gate for entry in self.entries)
        return {
            "schema_version": HARNESS_TOOL_SOURCE_LIBRARY_SCHEMA_VERSION,
            "library_id": self.manifest["library_id"],
            "aggregate_sha256": self.aggregate_sha256,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "tool_registration_count": len(self.entries),
            "unique_tool_count": len(self.entry_map),
            "categories": dict(sorted(categories.items())),
            "modules": dict(sorted(modules.items())),
            "registration_gates": dict(sorted(gates.items())),
            "adaptation_state_counts": {
                "preserved_pending_adaptation": len(self.entries),
                "production_enabled": 0,
            },
            "source_preserved": True,
            "production_registry_enabled": False,
            "execution_enabled": False,
        }

    def page(
        self,
        *,
        category: str | None = None,
        source_path: str | None = None,
        offset: int = 0,
        limit: int = 64,
    ) -> dict[str, Any]:
        for value, field in ((category, "category"), (source_path, "source_path")):
            if value is not None and (
                not isinstance(value, str) or _FILTER.fullmatch(value) is None
            ):
                raise ValueError(f"{field} is not a safe filter")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HARNESS_TOOL_SOURCE_PAGE
        ):
            raise ValueError("limit is outside its bound")
        selected = tuple(
            entry
            for entry in self.entries
            if (category is None or entry.category == category)
            and (source_path is None or entry.source_path == source_path)
        )
        page = selected[offset : offset + limit]
        return {
            "schema_version": HARNESS_TOOL_SOURCE_LIBRARY_SCHEMA_VERSION,
            "category": category,
            "source_path": source_path,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(page) < len(selected),
            "entries": [entry.as_dict() for entry in page],
        }


__all__ = [
    "HARNESS_TOOL_SOURCE_LIBRARY_SCHEMA_VERSION",
    "HarnessToolSourceEntry",
    "HarnessToolSourceLibrary",
    "HarnessToolSourceLibraryError",
]
