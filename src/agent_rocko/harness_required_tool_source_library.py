"""Static provenance for TQ tools registered outside the donor tools tree.

The retained payload is review evidence, not an import path.  This module
verifies every exact source hash and uses only the standard-library AST to
identify actual execution registrations.  It never imports or executes donor
code, and humanization/profile mentions cannot become tool registrations.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import stat
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import read_bounded_json


HARNESS_REQUIRED_TOOL_SOURCE_SCHEMA_VERSION = 1
MAX_REQUIRED_TOOL_SOURCE_FILE_BYTES = 1024 * 1024
MAX_REQUIRED_TOOL_SOURCE_LIBRARY_BYTES = 4 * 1024 * 1024
MAX_REQUIRED_TOOL_SOURCE_FILES = 64
MAX_REQUIRED_TOOL_REGISTRATIONS = 128
MAX_REQUIRED_TOOL_PAGE = 64
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_TOOL_ID = re.compile(r"\A[a-z][a-z0-9_]{0,127}\Z")
_FILTER = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_./:-]{0,255}\Z")
_REGISTRATION_GATES = frozenset(
    {"register_tool", "registry.register", "server.tool"}
)


class HarnessRequiredToolSourceLibraryError(RuntimeError):
    """The required-tool donor evidence failed closed."""


def _call_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _call_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _literal_text(node: ast.expr | None, field: str, *, maximum: int) -> str:
    if (
        not isinstance(node, ast.Constant)
        or not isinstance(node.value, str)
        or not node.value.strip()
    ):
        raise HarnessRequiredToolSourceLibraryError(
            f"{field} must be literal non-empty text"
        )
    value = node.value.strip()
    if len(value.encode("utf-8")) > maximum:
        raise HarnessRequiredToolSourceLibraryError(f"{field} exceeds its byte limit")
    return value


def _optional_literal_bool(
    keywords: Mapping[str, ast.expr], field: str
) -> bool | None:
    node = keywords.get(field)
    if node is None:
        return None
    if not isinstance(node, ast.Constant) or not isinstance(node.value, bool):
        raise HarnessRequiredToolSourceLibraryError(
            f"{field} must be a literal boolean"
        )
    return node.value


def _safe_relative_path(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise HarnessRequiredToolSourceLibraryError(
            f"{field} must be a normalized relative path"
        )
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != value:
        raise HarnessRequiredToolSourceLibraryError(
            f"{field} must be a normalized relative path"
        )
    return value


@dataclass(frozen=True)
class RequiredToolSourceRegistration:
    """One real static donor registration for a required tool ID."""

    tool_id: str
    description: str
    category: str
    source_path: str
    source_sha256: str
    function_name: str
    line: int
    registration_gate: str
    registration_surface: str
    parallel_safe: bool | None
    retryable: bool | None
    implementation_paths: tuple[str, ...]
    adaptation_state: str = "preserved_pending_adaptation"

    def __post_init__(self) -> None:
        if _TOOL_ID.fullmatch(self.tool_id) is None:
            raise ValueError("tool_id is invalid")
        if not self.description or len(self.description.encode("utf-8")) > 16 * 1024:
            raise ValueError("description is invalid")
        if _FILTER.fullmatch(self.category) is None:
            raise ValueError("category is invalid")
        _safe_relative_path(self.source_path, "source_path")
        if _SHA256.fullmatch(self.source_sha256) is None:
            raise ValueError("source_sha256 is invalid")
        if not self.function_name or len(self.function_name) > 256:
            raise ValueError("function_name is invalid")
        if isinstance(self.line, bool) or not isinstance(self.line, int) or self.line < 1:
            raise ValueError("line is invalid")
        if self.registration_gate not in _REGISTRATION_GATES:
            raise ValueError("registration_gate is invalid")
        if self.registration_surface not in {
            "agent_tool_registry",
            "native_mcp",
            "orchestrator_request_registry",
        }:
            raise ValueError("registration_surface is invalid")
        if self.parallel_safe is not None and not isinstance(
            self.parallel_safe, bool
        ):
            raise TypeError("parallel_safe must be boolean or null")
        if self.retryable is not None and not isinstance(self.retryable, bool):
            raise TypeError("retryable must be boolean or null")
        if not self.implementation_paths:
            raise ValueError("implementation_paths cannot be empty")
        if self.adaptation_state != "preserved_pending_adaptation":
            raise ValueError("donor source cannot become qualified implicitly")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": HARNESS_REQUIRED_TOOL_SOURCE_SCHEMA_VERSION,
            "tool_id": self.tool_id,
            "description": self.description,
            "category": self.category,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "function_name": self.function_name,
            "line": self.line,
            "registration_gate": self.registration_gate,
            "registration_surface": self.registration_surface,
            "parallel_safe": self.parallel_safe,
            "retryable": self.retryable,
            "implementation_paths": list(self.implementation_paths),
            "adaptation_state": self.adaptation_state,
            "source_preserved": True,
            "production_registry_enabled": False,
            "execution_enabled": False,
        }


class HarnessRequiredToolSourceLibrary:
    """Verify and inventory exact non-executing donor implementation evidence."""

    def __init__(self, library_root: str | Path) -> None:
        library_candidate = Path(os.path.abspath(os.fspath(library_root)))
        if library_candidate.is_symlink() or not library_candidate.is_dir():
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool library root must be a real directory"
            )
        self.library_root = library_candidate.resolve(strict=True)
        manifest_path = self.library_root / "required-tool-source-manifest.json"
        if manifest_path.is_symlink():
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool manifest cannot be a symlink"
            )
        manifest = read_bounded_json(manifest_path, max_bytes=128 * 1024)
        if not isinstance(manifest, Mapping) or manifest.get("schema_version") != 1:
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool manifest is invalid"
            )
        payload = manifest.get("payload")
        provenance = manifest.get("tool_provenance")
        qualification = manifest.get("qualification")
        if (
            not isinstance(payload, Mapping)
            or not isinstance(provenance, Mapping)
            or not isinstance(qualification, Mapping)
        ):
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool manifest sections are invalid"
            )
        if (
            qualification.get("source_preserved") is not True
            or qualification.get("production_registry_enabled") is not False
            or qualification.get("execution_enabled") is not False
            or qualification.get("adaptation_required") is not True
        ):
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source cannot be implicitly qualified"
            )
        if payload.get("root") != "tq-required-tool-source":
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source root is not canonical"
            )
        source_candidate = self.library_root / "tq-required-tool-source"
        if source_candidate.is_symlink() or not source_candidate.is_dir():
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source root must be a real directory"
            )
        source_root = source_candidate.resolve(strict=True)
        try:
            source_root.relative_to(self.library_root)
        except ValueError as error:
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source root escaped the library"
            ) from error
        self.source_root = source_root
        self.manifest = MappingProxyType(dict(manifest))

        files, aggregate_sha256, total_bytes = self._load_files()
        self.files = MappingProxyType(files)
        self.aggregate_sha256 = aggregate_sha256
        self.total_bytes = total_bytes
        self._verify_file_manifest(payload)

        tool_ids = payload.get("target_tool_ids")
        if (
            not isinstance(tool_ids, list)
            or tool_ids != sorted(tool_ids)
            or len(tool_ids) != len(set(tool_ids))
            or any(not isinstance(item, str) or _TOOL_ID.fullmatch(item) is None for item in tool_ids)
        ):
            raise HarnessRequiredToolSourceLibraryError(
                "target tool IDs are invalid"
            )
        self.target_tool_ids = tuple(tool_ids)
        if payload.get("target_tool_count") != len(self.target_tool_ids):
            raise HarnessRequiredToolSourceLibraryError(
                "target tool count differs"
            )
        mentions = manifest.get("non_execution_mentions")
        if not isinstance(mentions, list):
            raise HarnessRequiredToolSourceLibraryError(
                "non-execution mention evidence is invalid"
            )
        normalized_mentions: list[dict[str, Any]] = []
        for mention in mentions:
            if not isinstance(mention, Mapping) or set(mention) != {
                "path",
                "tool_ids",
                "classification",
                "included_in_payload",
            }:
                raise HarnessRequiredToolSourceLibraryError(
                    "non-execution mention evidence is invalid"
                )
            path = _safe_relative_path(mention.get("path"), "mention path")
            mentioned_ids = mention.get("tool_ids")
            if (
                not isinstance(mentioned_ids, list)
                or not mentioned_ids
                or mentioned_ids != sorted(mentioned_ids)
                or any(tool_id not in self.target_tool_ids for tool_id in mentioned_ids)
                or mention.get("classification") != "display_humanization_only"
                or mention.get("included_in_payload") is not False
                or path in self.files
            ):
                raise HarnessRequiredToolSourceLibraryError(
                    "non-execution mention evidence is invalid"
                )
            normalized_mentions.append(dict(mention))
        self.non_execution_mentions = tuple(normalized_mentions)

        registration_paths = payload.get("registration_paths")
        if (
            not isinstance(registration_paths, list)
            or registration_paths != sorted(registration_paths)
            or len(registration_paths) != len(set(registration_paths))
        ):
            raise HarnessRequiredToolSourceLibraryError(
                "registration paths are invalid"
            )
        self.registration_paths = tuple(
            _safe_relative_path(value, "registration path")
            for value in registration_paths
        )
        if any(path not in self.files for path in self.registration_paths):
            raise HarnessRequiredToolSourceLibraryError(
                "registration path is absent from the payload"
            )

        self.provenance = self._load_provenance(provenance)
        registrations = self._load_registrations()
        expected_counts = payload.get("expected_registration_counts")
        if not isinstance(expected_counts, Mapping):
            raise HarnessRequiredToolSourceLibraryError(
                "expected registration counts are invalid"
            )
        observed_counts = Counter(item.tool_id for item in registrations)
        normalized_expected: dict[str, int] = {}
        for tool_id, value in expected_counts.items():
            if (
                tool_id not in self.target_tool_ids
                or isinstance(value, bool)
                or not isinstance(value, int)
                or value < 1
            ):
                raise HarnessRequiredToolSourceLibraryError(
                    "expected registration count is invalid"
                )
            normalized_expected[tool_id] = value
        if set(normalized_expected) != set(self.target_tool_ids):
            raise HarnessRequiredToolSourceLibraryError(
                "expected registration counts omit a target tool"
            )
        if dict(sorted(observed_counts.items())) != dict(
            sorted(normalized_expected.items())
        ):
            raise HarnessRequiredToolSourceLibraryError(
                "execution registration counts differ from the manifest"
            )
        if payload.get("execution_registration_count") != len(registrations):
            raise HarnessRequiredToolSourceLibraryError(
                "execution registration total differs"
            )
        for tool_id, paths in self.provenance.items():
            registration_sources = {
                item.source_path
                for item in registrations
                if item.tool_id == tool_id
            }
            if not registration_sources.issubset(paths):
                raise HarnessRequiredToolSourceLibraryError(
                    "tool provenance omits an execution registration source"
                )
        self.registrations = tuple(
            sorted(
                registrations,
                key=lambda item: (
                    item.tool_id,
                    item.registration_surface,
                    item.source_path,
                    item.line,
                ),
            )
        )
        self.registration_map = MappingProxyType(
            {
                tool_id: tuple(
                    item for item in self.registrations if item.tool_id == tool_id
                )
                for tool_id in self.target_tool_ids
            }
        )

    def _load_files(self) -> tuple[dict[str, tuple[bytes, str]], str, int]:
        pending = [self.source_root]
        found: dict[str, tuple[bytes, str]] = {}
        total_bytes = 0
        while pending:
            directory = pending.pop()
            if stat.S_ISLNK(directory.lstat().st_mode):
                raise HarnessRequiredToolSourceLibraryError(
                    "required-tool source contains a symlink directory"
                )
            for path in sorted(directory.iterdir(), key=lambda item: item.name):
                observed = path.lstat()
                if stat.S_ISLNK(observed.st_mode):
                    raise HarnessRequiredToolSourceLibraryError(
                        "required-tool source contains a symlink"
                    )
                if stat.S_ISDIR(observed.st_mode):
                    pending.append(path)
                    continue
                if not stat.S_ISREG(observed.st_mode) or path.suffix != ".py":
                    raise HarnessRequiredToolSourceLibraryError(
                        "required-tool source contains an unsupported file"
                    )
                if observed.st_size > MAX_REQUIRED_TOOL_SOURCE_FILE_BYTES:
                    raise HarnessRequiredToolSourceLibraryError(
                        "required-tool source file exceeds its byte bound"
                    )
                total_bytes += observed.st_size
                if total_bytes > MAX_REQUIRED_TOOL_SOURCE_LIBRARY_BYTES:
                    raise HarnessRequiredToolSourceLibraryError(
                        "required-tool source exceeds its total byte bound"
                    )
                if len(found) >= MAX_REQUIRED_TOOL_SOURCE_FILES:
                    raise HarnessRequiredToolSourceLibraryError(
                        "required-tool source has too many files"
                    )
                raw = path.read_bytes()
                if len(raw) != observed.st_size:
                    raise HarnessRequiredToolSourceLibraryError(
                        "required-tool source changed while loading"
                    )
                relative = path.relative_to(self.source_root).as_posix()
                found[relative] = (raw, hashlib.sha256(raw).hexdigest())
        aggregate = hashlib.sha256()
        for relative, (_, sha256) in sorted(found.items()):
            aggregate.update(relative.encode("utf-8"))
            aggregate.update(b"\0")
            aggregate.update(sha256.encode("ascii"))
            aggregate.update(b"\n")
        return found, aggregate.hexdigest(), total_bytes

    def _verify_file_manifest(self, payload: Mapping[str, Any]) -> None:
        records = payload.get("files")
        if not isinstance(records, list) or len(records) != len(self.files):
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool file manifest differs"
            )
        expected: dict[str, tuple[int, str]] = {}
        for record in records:
            if not isinstance(record, Mapping) or set(record) != {
                "path",
                "bytes",
                "sha256",
            }:
                raise HarnessRequiredToolSourceLibraryError(
                    "required-tool file record is invalid"
                )
            path = _safe_relative_path(record.get("path"), "file path")
            byte_count = record.get("bytes")
            sha256 = record.get("sha256")
            if (
                path in expected
                or isinstance(byte_count, bool)
                or not isinstance(byte_count, int)
                or byte_count < 1
                or not isinstance(sha256, str)
                or _SHA256.fullmatch(sha256) is None
            ):
                raise HarnessRequiredToolSourceLibraryError(
                    "required-tool file record is invalid"
                )
            expected[path] = (byte_count, sha256)
        observed = {
            path: (len(raw), sha256)
            for path, (raw, sha256) in self.files.items()
        }
        if expected != observed:
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source file hashes differ"
            )
        if payload.get("file_count") != len(self.files):
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source file count differs"
            )
        if payload.get("total_bytes") != self.total_bytes:
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source byte count differs"
            )
        if payload.get("aggregate_sha256") != self.aggregate_sha256:
            raise HarnessRequiredToolSourceLibraryError(
                "required-tool source aggregate SHA-256 differs"
            )

    def _load_provenance(
        self, value: Mapping[str, Any]
    ) -> Mapping[str, frozenset[str]]:
        if set(value) != set(self.target_tool_ids):
            raise HarnessRequiredToolSourceLibraryError(
                "tool provenance does not match target tools"
            )
        result: dict[str, frozenset[str]] = {}
        for tool_id in self.target_tool_ids:
            paths = value.get(tool_id)
            if (
                isinstance(paths, (str, bytes, bytearray))
                or not isinstance(paths, Sequence)
                or not paths
            ):
                raise HarnessRequiredToolSourceLibraryError(
                    "tool provenance paths are invalid"
                )
            normalized = tuple(
                _safe_relative_path(path, "provenance path") for path in paths
            )
            if len(normalized) != len(set(normalized)):
                raise HarnessRequiredToolSourceLibraryError(
                    "tool provenance paths contain duplicates"
                )
            if any(path not in self.files for path in normalized):
                raise HarnessRequiredToolSourceLibraryError(
                    "tool provenance references an absent source file"
                )
            result[tool_id] = frozenset(normalized)
        return MappingProxyType(result)

    def _entry(
        self,
        *,
        tool_id: str,
        description: str,
        category: str,
        source_path: str,
        function_name: str,
        line: int,
        registration_gate: str,
        registration_surface: str,
        parallel_safe: bool | None,
        retryable: bool | None,
    ) -> RequiredToolSourceRegistration:
        return RequiredToolSourceRegistration(
            tool_id,
            description,
            category,
            source_path,
            self.files[source_path][1],
            function_name,
            line,
            registration_gate,
            registration_surface,
            parallel_safe,
            retryable,
            tuple(sorted(self.provenance[tool_id])),
        )

    def _load_registrations(self) -> tuple[RequiredToolSourceRegistration, ...]:
        target_ids = set(self.target_tool_ids)
        result: list[RequiredToolSourceRegistration] = []
        for source_path in self.registration_paths:
            raw = self.files[source_path][0]
            try:
                tree = ast.parse(raw, filename=source_path)
            except (SyntaxError, UnicodeDecodeError) as error:
                raise HarnessRequiredToolSourceLibraryError(
                    f"{source_path} is not valid UTF-8 Python source"
                ) from error
            definitions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    definitions[node.name] = node
                    for decorator in node.decorator_list:
                        if (
                            not isinstance(decorator, ast.Call)
                            or _call_name(decorator.func).split(".")[-1]
                            != "register_tool"
                            or not decorator.args
                        ):
                            continue
                        if not isinstance(
                            decorator.args[0], ast.Constant
                        ) or not isinstance(decorator.args[0].value, str):
                            continue
                        tool_id = _literal_text(
                            decorator.args[0],
                            f"{source_path}:{decorator.lineno}.tool_id",
                            maximum=128,
                        )
                        if tool_id not in target_ids:
                            continue
                        if len(decorator.args) < 2:
                            raise HarnessRequiredToolSourceLibraryError(
                                "register_tool registration omitted its description"
                            )
                        keywords = {
                            keyword.arg: keyword.value
                            for keyword in decorator.keywords
                            if keyword.arg is not None
                        }
                        result.append(
                            self._entry(
                                tool_id=tool_id,
                                description=_literal_text(
                                    decorator.args[1],
                                    f"{source_path}:{decorator.lineno}.description",
                                    maximum=16 * 1024,
                                ),
                                category=_literal_text(
                                    keywords.get("category"),
                                    f"{source_path}:{decorator.lineno}.category",
                                    maximum=256,
                                ),
                                source_path=source_path,
                                function_name=node.name,
                                line=decorator.lineno,
                                registration_gate="register_tool",
                                registration_surface="agent_tool_registry",
                                parallel_safe=_optional_literal_bool(
                                    keywords, "parallel_safe"
                                ),
                                retryable=_optional_literal_bool(
                                    keywords, "retryable"
                                ),
                            )
                        )
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if _call_name(node.func) == "registry.register" and node.args:
                    if not isinstance(node.args[0], ast.Constant) or not isinstance(
                        node.args[0].value, str
                    ):
                        continue
                    tool_id = _literal_text(
                        node.args[0],
                        f"{source_path}:{node.lineno}.tool_id",
                        maximum=128,
                    )
                    if tool_id not in target_ids:
                        continue
                    if len(node.args) < 3:
                        raise HarnessRequiredToolSourceLibraryError(
                            "registry registration omitted behavior"
                        )
                    keywords = {
                        keyword.arg: keyword.value
                        for keyword in node.keywords
                        if keyword.arg is not None
                    }
                    function_name = _call_name(node.args[2])
                    if not function_name:
                        raise HarnessRequiredToolSourceLibraryError(
                            "registry registration behavior is not statically named"
                        )
                    result.append(
                        self._entry(
                            tool_id=tool_id,
                            description=_literal_text(
                                node.args[1],
                                f"{source_path}:{node.lineno}.description",
                                maximum=16 * 1024,
                            ),
                            category=_literal_text(
                                keywords.get("category"),
                                f"{source_path}:{node.lineno}.category",
                                maximum=256,
                            ),
                            source_path=source_path,
                            function_name=function_name,
                            line=node.lineno,
                            registration_gate="registry.register",
                            registration_surface="orchestrator_request_registry",
                            parallel_safe=_optional_literal_bool(
                                keywords, "parallel_safe"
                            ),
                            retryable=_optional_literal_bool(keywords, "retryable"),
                        )
                    )
                    continue
                if (
                    not isinstance(node.func, ast.Call)
                    or _call_name(node.func.func) != "server.tool"
                ):
                    continue
                inner_keywords = {
                    keyword.arg: keyword.value
                    for keyword in node.func.keywords
                    if keyword.arg is not None
                }
                name_node = inner_keywords.get("name")
                if not isinstance(name_node, ast.Constant) or not isinstance(
                    name_node.value, str
                ):
                    continue
                tool_id = name_node.value.strip()
                if tool_id not in target_ids:
                    continue
                if not node.args:
                    raise HarnessRequiredToolSourceLibraryError(
                        "MCP tool registration omitted behavior"
                    )
                function_name = _call_name(node.args[0])
                definition = definitions.get(function_name)
                description = None if definition is None else ast.get_docstring(
                    definition, clean=True
                )
                if not description:
                    raise HarnessRequiredToolSourceLibraryError(
                        "MCP tool registration behavior lacks a docstring"
                    )
                result.append(
                    self._entry(
                        tool_id=tool_id,
                        description=description,
                        category="native_mcp",
                        source_path=source_path,
                        function_name=function_name,
                        line=node.lineno,
                        registration_gate="server.tool",
                        registration_surface="native_mcp",
                        parallel_safe=None,
                        retryable=None,
                    )
                )
            if len(result) > MAX_REQUIRED_TOOL_REGISTRATIONS:
                raise HarnessRequiredToolSourceLibraryError(
                    "required-tool registration count exceeds its bound"
                )
        return tuple(result)

    def summary(self) -> dict[str, Any]:
        gates = Counter(item.registration_gate for item in self.registrations)
        surfaces = Counter(item.registration_surface for item in self.registrations)
        return {
            "schema_version": HARNESS_REQUIRED_TOOL_SOURCE_SCHEMA_VERSION,
            "library_id": self.manifest["library_id"],
            "aggregate_sha256": self.aggregate_sha256,
            "file_count": len(self.files),
            "total_bytes": self.total_bytes,
            "target_tool_count": len(self.target_tool_ids),
            "execution_registration_count": len(self.registrations),
            "registration_gates": dict(sorted(gates.items())),
            "registration_surfaces": dict(sorted(surfaces.items())),
            "non_execution_mentions": [
                {**item, "tool_ids": list(item["tool_ids"])}
                for item in self.non_execution_mentions
            ],
            "adaptation_state_counts": {
                "preserved_pending_adaptation": len(self.target_tool_ids),
                "production_enabled": 0,
            },
            "source_preserved": True,
            "production_registry_enabled": False,
            "execution_enabled": False,
        }

    def page(
        self,
        *,
        tool_id: str | None = None,
        source_path: str | None = None,
        registration_surface: str | None = None,
        offset: int = 0,
        limit: int = 32,
    ) -> dict[str, Any]:
        for value, field in (
            (tool_id, "tool_id"),
            (source_path, "source_path"),
            (registration_surface, "registration_surface"),
        ):
            if value is not None and (
                not isinstance(value, str) or _FILTER.fullmatch(value) is None
            ):
                raise ValueError(f"{field} is not a safe filter")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_REQUIRED_TOOL_PAGE
        ):
            raise ValueError("limit is outside its bound")
        selected = tuple(
            item
            for item in self.registrations
            if (tool_id is None or item.tool_id == tool_id)
            and (source_path is None or item.source_path == source_path)
            and (
                registration_surface is None
                or item.registration_surface == registration_surface
            )
        )
        page = selected[offset : offset + limit]
        return {
            "schema_version": HARNESS_REQUIRED_TOOL_SOURCE_SCHEMA_VERSION,
            "tool_id": tool_id,
            "source_path": source_path,
            "registration_surface": registration_surface,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(page) < len(selected),
            "entries": [item.as_dict() for item in page],
        }


__all__ = [
    "HARNESS_REQUIRED_TOOL_SOURCE_SCHEMA_VERSION",
    "MAX_REQUIRED_TOOL_PAGE",
    "MAX_REQUIRED_TOOL_REGISTRATIONS",
    "MAX_REQUIRED_TOOL_SOURCE_FILES",
    "MAX_REQUIRED_TOOL_SOURCE_FILE_BYTES",
    "MAX_REQUIRED_TOOL_SOURCE_LIBRARY_BYTES",
    "HarnessRequiredToolSourceLibrary",
    "HarnessRequiredToolSourceLibraryError",
    "RequiredToolSourceRegistration",
]
