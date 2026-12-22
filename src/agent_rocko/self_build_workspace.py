"""Explicit isolated candidate assembly and immutable build sealing for H4."""

from __future__ import annotations

import concurrent.futures
import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .implementation_graph import (
    CapabilityImplementationRecord,
    ImplementationGraphError,
    ImplementationGraphIndex,
)
from .operation_debug_log import OperationDebugLog


SELF_BUILD_SCHEMA_VERSION = 1
MAX_SELF_BUILD_FILES = 50_000
MAX_SELF_BUILD_BYTES = 512 * 1024 * 1024
MAX_SELF_BUILD_FILE_BYTES = 4 * 1024 * 1024
MAX_SELF_BUILD_CHANGES = 2_048
MAX_SELF_BUILD_SOURCE_PATHS = 64
MAX_SELF_BUILD_REQUIREMENTS = 512
MAX_SELF_BUILD_RECEIPT_BYTES = 2 * 1024 * 1024
SELF_BUILD_EFFECTS = (
    "candidate.read",
    "candidate.write",
    "candidate.process",
    "artifact.write",
)
SELF_BUILD_CHANGE_ACTIONS = ("add", "replace", "delete")

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_EXCLUDED_PARTS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".recovery",
        "node_modules",
        "build",
        "dist",
    }
)
_EXCLUDED_ROOTS = frozenset({"linux"})
_EXCLUDED_SUBTREES = frozenset(
    {
        "config/product/browser-runtime",
        "config/product/component-pack-assets",
        "config/product/native-artifacts",
        "config/product/python-wheels",
        "engines/comfy/upstream/comfy/text_encoders/llama_tokenizer",
        "engines/comfy/upstream/comfy/text_encoders/qwen35_tokenizer",
    }
)
_EXCLUDED_FILES = frozenset(
    {
        "AgentRocko.exe",
        "webview.dll",
        "artifact-manifest.json",
        ".env",
        ".env.local",
        "credentials.json",
        "secrets.json",
    }
)


class SelfBuildWorkspaceError(RuntimeError):
    """Base candidate workspace failure."""


class SelfBuildWorkspaceConflict(SelfBuildWorkspaceError):
    """Raised when reviewed source or candidate identity changed."""


class SelfBuildWorkspaceIntegrityError(SelfBuildWorkspaceError):
    """Raised when copied or sealed bytes fail identity verification."""


class SelfBuildCandidateNotFound(KeyError):
    """The requested candidate has no saved journal; existing evidence was not corrupted."""


class SelfBuildInvalidCandidateId(ValueError):
    """A supplied candidate identifier failed syntax validation before journal access."""


class SelfBuildAssessmentRefused(ValueError):
    """A recorded assessment cannot authorize new candidate work."""


class SelfBuildProposalReferenceError(ValueError):
    """The caller supplied an invalid or unavailable task-scoped proposal reference."""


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


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _is_excluded_subtree(path: str) -> bool:
    return any(
        path == subtree or path.startswith(subtree + "/")
        for subtree in _EXCLUDED_SUBTREES
    )


def _normalized_path(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError(f"{field} must be a normalized relative POSIX path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"{field} must be a normalized relative POSIX path")
    normalized = path.as_posix()
    if (
        normalized != value
        or path.parts[0] in _EXCLUDED_ROOTS
        or any(part in _EXCLUDED_PARTS for part in path.parts)
        or _is_excluded_subtree(normalized)
    ):
        raise ValueError(f"{field} is outside the self-build source policy")
    if path.name in _EXCLUDED_FILES or path.name.lower().endswith(".env") or path.suffix.lower() in (
        ".pem",
        ".key",
        ".p12",
        ".pfx",
    ):
        raise ValueError(f"{field} is excluded from self-build source")
    if len(value.encode("utf-8")) > 1_024:
        raise ValueError(f"{field} exceeds its byte limit")
    return normalized


def _paths(value: Any, field: str, *, maximum: int) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_normalized_path(item, field) for item in value))
    if not result or len(result) > maximum:
        raise ValueError(f"{field} count is outside its bound")
    if len(result) != len(set(result)):
        raise ValueError(f"{field} must contain unique paths")
    for index, path in enumerate(result):
        if any(path.startswith(other + "/") for other in result[:index]):
            raise ValueError(f"{field} cannot contain overlapping roots")
    return result


def _ids(
    value: Any, field: str, *, maximum: int = MAX_SELF_BUILD_REQUIREMENTS
) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > maximum or len(result) != len(set(result)):
        raise ValueError(f"{field} exceeds its bound or contains duplicates")
    return result


def _inside(root: Path, relative_path: str) -> Path:
    candidate = (root / Path(relative_path)).resolve(strict=False)
    resolved_root = root.resolve(strict=False)
    if candidate == resolved_root or resolved_root not in candidate.parents:
        raise SelfBuildWorkspaceError("candidate path escaped its managed root")
    return candidate


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _filesystem_token(identifier: str) -> str:
    """Map an opaque ID to one unambiguous, traversal-proof path component."""

    _identifier(identifier, "identifier")
    return hashlib.sha256(identifier.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SelfBuildEffectPolicy:
    schema_version: int
    policy_id: str
    source_paths: tuple[str, ...]
    allowed_effects: tuple[str, ...]
    allowed_executable_ids: tuple[str, ...]
    network_allowed: bool
    max_files: int
    max_total_bytes: int
    max_file_bytes: int

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.policy_id, "policy_id")
        object.__setattr__(
            self,
            "source_paths",
            _paths(
                self.source_paths, "source_paths", maximum=MAX_SELF_BUILD_SOURCE_PATHS
            ),
        )
        effects = tuple(sorted(self.allowed_effects))
        if not effects or len(effects) != len(set(effects)):
            raise ValueError("allowed_effects must be a nonempty unique tuple")
        unknown = sorted(set(effects) - set(SELF_BUILD_EFFECTS))
        if unknown:
            raise ValueError(
                f"allowed_effects contains unsupported effect: {unknown[0]}"
            )
        object.__setattr__(self, "allowed_effects", effects)
        object.__setattr__(
            self,
            "allowed_executable_ids",
            _ids(self.allowed_executable_ids, "allowed_executable_id"),
        )
        if not isinstance(self.network_allowed, bool):
            raise TypeError("network_allowed must be a boolean")
        _positive(self.max_files, "max_files", maximum=MAX_SELF_BUILD_FILES)
        _positive(
            self.max_total_bytes,
            "max_total_bytes",
            maximum=MAX_SELF_BUILD_BYTES,
        )
        _positive(
            self.max_file_bytes,
            "max_file_bytes",
            maximum=MAX_SELF_BUILD_FILE_BYTES,
        )
        if self.max_file_bytes > self.max_total_bytes:
            raise ValueError("max_file_bytes cannot exceed max_total_bytes")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "policy_id": self.policy_id,
            "source_paths": list(self.source_paths),
            "allowed_effects": list(self.allowed_effects),
            "allowed_executable_ids": list(self.allowed_executable_ids),
            "network_allowed": self.network_allowed,
            "max_files": self.max_files,
            "max_total_bytes": self.max_total_bytes,
            "max_file_bytes": self.max_file_bytes,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


_INDEX_PROBLEMS = {
    "index_empty": "The implementation index is empty.",
    "index_behind": "The implementation index is behind the installed source.",
    "index_building": "The implementation index is building.",
    "index_failed": "The implementation index could not be verified.",
    "not_reconciled": "Capabilities have not been reconciled for this source generation.",
}


def self_build_refresh_guidance(reason: str) -> str:
    return (
        f"{_INDEX_PROBLEMS[reason]} Refresh the implementation index "
        "(implementation.read action refresh) or wait for its current refresh, then reassess."
    )


@dataclass(frozen=True)
class SelfBuildGapAssessment:
    schema_version: int
    assessment_id: str
    requested_capability_id: str
    implementation_generation: int
    observed_status: str
    gap_present: bool
    requirement_ids: tuple[str, ...]
    relevant_file_paths: tuple[str, ...]
    evidence_sha256: tuple[str, ...]
    assessed_at_ns: int
    source_revision: str | None
    unknown_reason: str | None

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.assessment_id, "assessment_id")
        _identifier(self.requested_capability_id, "requested_capability_id")
        if (
            isinstance(self.implementation_generation, bool)
            or not isinstance(self.implementation_generation, int)
            or self.implementation_generation < 0
        ):
            raise ValueError("implementation_generation must be nonnegative")
        if self.observed_status not in (
            "unknown",
            "absent",
            "implemented",
            "partial",
            "disabled",
            "unqualified",
            "blocked",
            "obsolete",
        ):
            raise ValueError("observed_status is unsupported")
        if not isinstance(self.gap_present, bool):
            raise TypeError("gap_present must be a boolean")
        if self.gap_present != (self.observed_status not in ("implemented", "unknown")):
            raise ValueError("gap_present disagrees with observed_status")
        if self.observed_status == "unknown":
            if self.unknown_reason not in _INDEX_PROBLEMS or self.source_revision is not None:
                raise ValueError("unknown assessment requires a freshness reason")
        elif self.unknown_reason is not None or not isinstance(self.source_revision, str) or not self.source_revision:
            raise ValueError("decided assessment requires a reconciled source revision")
        object.__setattr__(
            self,
            "requirement_ids",
            _ids(self.requirement_ids, "requirement_id"),
        )
        if not self.requirement_ids:
            raise ValueError("requirement_ids cannot be empty")
        object.__setattr__(
            self,
            "relevant_file_paths",
            tuple(
                sorted(
                    _normalized_path(item, "relevant_file_path")
                    for item in self.relevant_file_paths
                )
            ),
        )
        if len(self.relevant_file_paths) > MAX_SELF_BUILD_FILES or len(
            self.relevant_file_paths
        ) != len(set(self.relevant_file_paths)):
            raise ValueError(
                "relevant_file_paths exceeds its bound or contains duplicates"
            )
        evidence = tuple(
            sorted(_sha256(item, "evidence_sha256") for item in self.evidence_sha256)
        )
        if (
            len(evidence) != len(set(evidence))
            or len(evidence) > MAX_SELF_BUILD_REQUIREMENTS
        ):
            raise ValueError("evidence_sha256 exceeds its bound or contains duplicates")
        object.__setattr__(self, "evidence_sha256", evidence)
        _positive(self.assessed_at_ns, "assessed_at_ns")

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> SelfBuildGapAssessment:
        assessment = cls(**{field: value[field] for field in cls.__dataclass_fields__})
        if not isinstance(value.get("guidance"), str) or not value["guidance"].strip():
            raise ValueError("assessment guidance is missing")
        if value.get("requirements_verified") is not False:
            raise ValueError("assessment requirement verification is invalid")
        return assessment

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "assessment_id": self.assessment_id,
            "requested_capability_id": self.requested_capability_id,
            "implementation_generation": self.implementation_generation,
            "observed_status": self.observed_status,
            "gap_present": self.gap_present,
            "requirement_ids": list(self.requirement_ids),
            "relevant_file_paths": list(self.relevant_file_paths),
            "evidence_sha256": list(self.evidence_sha256),
            "assessed_at_ns": self.assessed_at_ns,
            "source_revision": self.source_revision,
            "unknown_reason": self.unknown_reason,
            "requirements_verified": False,
            "guidance": (
                self_build_refresh_guidance(self.unknown_reason)
                if self.unknown_reason is not None
                else "This is a capability catalog assessment. Requirement IDs were recorded for qualification."
            ),
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


def publish_self_build_reconciliation(
    graph: ImplementationGraphIndex,
    *,
    generation: int,
    source_revision: str,
    capability_ids: Sequence[str],
    index_state: Callable[[int], str],
) -> None:
    """Record the catalog published for this generation after reconciliation completes."""
    graph.publish_reconciliation(generation, source_revision, capability_ids)
    graph.state_provider = index_state


def _gap_assessment_snapshot(
    graph: ImplementationGraphIndex | None, capability_id: str | None = None,
) -> tuple[int, str | None, CapabilityImplementationRecord | None, str | None]:
    """Read the generation and reconciliation that can support a gap decision."""
    if graph is None:
        return 0, None, None, "index_failed"
    generation = 0
    try:
        status = graph.verify()
        generation = status["generation"]
        if not status["ok"]:
            return generation, None, None, "index_failed"
        read_state = getattr(graph, "self_build_source_state", None)
        state = read_state(generation) if read_state is not None else {}
        reason = {
            "behind": "index_behind",
            "building": "index_building",
            "failed": "index_failed",
        }.get(state.get("status"))
        if reason in (None, "index_behind") and (not generation or not status["files"]):
            return generation, None, None, "index_empty"
        if reason is not None:
            return generation, None, None, reason

        catalog = state.get("capability_ids")
        in_catalog = capability_id is not None and (catalog is None or capability_id in catalog)
        record = graph.capability(capability_id) if in_catalog else None
        for path in record.file_paths if record is not None else ():
            try:
                description = graph.describe(path, relation_limit=1)
            except (KeyError, OSError):
                return generation, None, None, "index_behind"
            if (
                description["source_status"] != "current"
                or description["requires_refresh"]
                or description["file"]["generation"] != generation
            ):
                return generation, None, None, "index_behind"

        # File hashes can spot a stale record, but only the publisher can certify
        # that the full capability reconciliation completed for the active revision.
        revision = state.get("source_revision")
        if (
            state.get("status") != "current"
            or not isinstance(revision, str) or not revision
            or state.get("reconciled_generation") != generation
            or (in_catalog and record is None)
        ):
            return generation, None, None, "not_reconciled"
        if capability_id is not None and read_state(generation) != state:
            return generation, None, None, "index_behind"
        return generation, revision, record, None
    except (ImplementationGraphError, sqlite3.Error, OSError):
        return generation, None, None, "index_failed"


def self_build_index_problem(graph: ImplementationGraphIndex | None) -> str | None:
    return _gap_assessment_snapshot(graph)[3]


def assess_capability_gap(
    implementation_graph: ImplementationGraphIndex | None,
    *,
    assessment_id: str,
    requested_capability_id: str,
    requirement_ids: Sequence[str],
    evidence_sha256: Sequence[str],
    assessed_at_ns: int,
) -> SelfBuildGapAssessment:
    if implementation_graph is not None and not isinstance(implementation_graph, ImplementationGraphIndex):
        raise TypeError("implementation_graph must be an ImplementationGraphIndex")
    generation, revision, record, reason = _gap_assessment_snapshot(
        implementation_graph, _identifier(requested_capability_id, "requested_capability_id")
    )
    if reason is not None:
        observed_status = "unknown"
    else:
        observed_status = "absent" if record is None else record.status
    return SelfBuildGapAssessment(
        SELF_BUILD_SCHEMA_VERSION,
        assessment_id,
        requested_capability_id,
        generation,
        observed_status,
        observed_status not in ("implemented", "unknown"),
        tuple(requirement_ids),
        () if record is None else record.file_paths,
        tuple(evidence_sha256),
        assessed_at_ns,
        revision,
        reason,
    )


@dataclass(frozen=True)
class SelfBuildFileChange:
    action: str
    path: str
    before_sha256: str | None
    after_sha256: str | None
    size_bytes: int

    def __post_init__(self) -> None:
        if self.action not in SELF_BUILD_CHANGE_ACTIONS:
            raise ValueError("change action is unsupported")
        object.__setattr__(self, "path", _normalized_path(self.path, "change.path"))
        if self.before_sha256 is not None:
            _sha256(self.before_sha256, "before_sha256")
        if self.after_sha256 is not None:
            _sha256(self.after_sha256, "after_sha256")
        if self.action == "add" and self.before_sha256 is not None:
            raise ValueError("add cannot have before_sha256")
        if self.action in ("replace", "delete") and self.before_sha256 is None:
            raise ValueError(f"{self.action} requires before_sha256")
        if self.action == "delete":
            if self.after_sha256 is not None or self.size_bytes != 0:
                raise ValueError("delete cannot have after content")
        else:
            if self.after_sha256 is None:
                raise ValueError(f"{self.action} requires after_sha256")
            if (
                isinstance(self.size_bytes, bool)
                or not isinstance(self.size_bytes, int)
                or self.size_bytes < 0
                or self.size_bytes > MAX_SELF_BUILD_FILE_BYTES
            ):
                raise ValueError("size_bytes is outside its bound")

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "path": self.path,
            "before_sha256": self.before_sha256,
            "after_sha256": self.after_sha256,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "SelfBuildFileChange":
        if not isinstance(value, Mapping):
            raise TypeError("self-build file change must be an object")
        fields = dict(value)
        expected = {
            "action",
            "path",
            "before_sha256",
            "after_sha256",
            "size_bytes",
        }
        if set(fields) != expected:
            raise ValueError("self-build file change has incorrect fields")
        return cls(
            fields["action"],
            fields["path"],
            fields["before_sha256"],
            fields["after_sha256"],
            fields["size_bytes"],
        )


@dataclass(frozen=True)
class SelfBuildCandidatePlan:
    schema_version: int
    candidate_id: str
    operation_id: str
    proposer_capsule_id: str
    base_build_id: str
    base_tree_sha256: str
    effect_policy_sha256: str
    gap_assessment_sha256: str
    dependency_lock_sha256: str
    changes: tuple[SelfBuildFileChange, ...]
    required_check_ids: tuple[str, ...]
    created_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in (
            "candidate_id",
            "operation_id",
            "proposer_capsule_id",
            "base_build_id",
        ):
            _identifier(getattr(self, field), field)
        for field in (
            "base_tree_sha256",
            "effect_policy_sha256",
            "gap_assessment_sha256",
            "dependency_lock_sha256",
        ):
            _sha256(getattr(self, field), field)
        if not isinstance(self.changes, tuple) or not self.changes:
            raise ValueError("changes must be a nonempty tuple")
        if len(self.changes) > MAX_SELF_BUILD_CHANGES or any(
            not isinstance(item, SelfBuildFileChange) for item in self.changes
        ):
            raise ValueError("changes exceeds its bound or contains invalid values")
        normalized = tuple(sorted(self.changes, key=lambda item: item.path))
        if len({item.path for item in normalized}) != len(normalized):
            raise ValueError("changes must target unique paths")
        object.__setattr__(self, "changes", normalized)
        object.__setattr__(
            self,
            "required_check_ids",
            _ids(self.required_check_ids, "required_check_id"),
        )
        if not self.required_check_ids:
            raise ValueError("required_check_ids cannot be empty")
        _positive(self.created_at_ns, "created_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "operation_id": self.operation_id,
            "proposer_capsule_id": self.proposer_capsule_id,
            "base_build_id": self.base_build_id,
            "base_tree_sha256": self.base_tree_sha256,
            "effect_policy_sha256": self.effect_policy_sha256,
            "gap_assessment_sha256": self.gap_assessment_sha256,
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "changes": [item.as_dict() for item in self.changes],
            "required_check_ids": list(self.required_check_ids),
            "created_at_ns": self.created_at_ns,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "SelfBuildCandidatePlan":
        if not isinstance(value, Mapping):
            raise TypeError("self-build candidate plan must be an object")
        fields = dict(value)
        expected = {
            "schema_version",
            "candidate_id",
            "operation_id",
            "proposer_capsule_id",
            "base_build_id",
            "base_tree_sha256",
            "effect_policy_sha256",
            "gap_assessment_sha256",
            "dependency_lock_sha256",
            "changes",
            "required_check_ids",
            "created_at_ns",
        }
        if set(fields) != expected:
            raise ValueError("self-build candidate plan has incorrect fields")
        changes = fields["changes"]
        checks = fields["required_check_ids"]
        if isinstance(changes, (str, bytes, bytearray)) or not isinstance(
            changes, Sequence
        ):
            raise TypeError("self-build candidate changes must be an array")
        if isinstance(checks, (str, bytes, bytearray)) or not isinstance(
            checks, Sequence
        ):
            raise TypeError("self-build required checks must be an array")
        return cls(
            fields["schema_version"],
            fields["candidate_id"],
            fields["operation_id"],
            fields["proposer_capsule_id"],
            fields["base_build_id"],
            fields["base_tree_sha256"],
            fields["effect_policy_sha256"],
            fields["gap_assessment_sha256"],
            fields["dependency_lock_sha256"],
            tuple(SelfBuildFileChange.from_dict(item) for item in changes),
            tuple(checks),
            fields["created_at_ns"],
        )


@dataclass(frozen=True)
class SelfBuildTreeSnapshot:
    tree_sha256: str
    manifest_sha256: str
    file_count: int
    total_bytes: int
    files: tuple[tuple[str, int, str], ...]

    def __post_init__(self) -> None:
        _sha256(self.tree_sha256, "tree_sha256")
        _sha256(self.manifest_sha256, "manifest_sha256")
        if (
            isinstance(self.file_count, bool)
            or not isinstance(self.file_count, int)
            or self.file_count < 0
            or self.file_count > MAX_SELF_BUILD_FILES
        ):
            raise ValueError("file_count is outside its bound")
        if (
            isinstance(self.total_bytes, bool)
            or not isinstance(self.total_bytes, int)
            or self.total_bytes < 0
            or self.total_bytes > MAX_SELF_BUILD_BYTES
        ):
            raise ValueError("total_bytes is outside its bound")
        if not isinstance(self.files, tuple) or len(self.files) != self.file_count:
            raise ValueError("files does not match file_count")
        normalized: list[tuple[str, int, str]] = []
        for path, size, digest in self.files:
            if (
                isinstance(size, bool)
                or not isinstance(size, int)
                or size < 0
                or size > MAX_SELF_BUILD_FILE_BYTES
            ):
                raise ValueError("tree file size is outside its bound")
            normalized.append(
                (
                    _normalized_path(path, "tree file path"),
                    size,
                    _sha256(digest, "tree file sha256"),
                )
            )
        if tuple(sorted(normalized)) != tuple(normalized):
            raise ValueError("tree files must be sorted")
        if len({item[0] for item in normalized}) != len(normalized):
            raise ValueError("tree files must have unique paths")
        if sum(item[1] for item in normalized) != self.total_bytes:
            raise ValueError("tree file sizes do not match total_bytes")

    def as_dict(self) -> dict[str, Any]:
        return {
            "tree_sha256": self.tree_sha256,
            "manifest_sha256": self.manifest_sha256,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "files": [
                {"path": path, "size_bytes": size, "sha256": digest}
                for path, size, digest in self.files
            ],
        }

    @classmethod
    def from_dict(cls, value: Any) -> "SelfBuildTreeSnapshot":
        if not isinstance(value, Mapping):
            raise TypeError("self-build tree snapshot must be an object")
        fields = dict(value)
        expected = {
            "tree_sha256",
            "manifest_sha256",
            "file_count",
            "total_bytes",
            "files",
        }
        if set(fields) != expected:
            raise ValueError("self-build tree snapshot has incorrect fields")
        rows = fields["files"]
        if isinstance(rows, (str, bytes, bytearray)) or not isinstance(rows, Sequence):
            raise TypeError("self-build tree files must be an array")
        files: list[tuple[str, int, str]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                raise TypeError("self-build tree file must be an object")
            item = dict(row)
            if set(item) != {"path", "size_bytes", "sha256"}:
                raise ValueError("self-build tree file has incorrect fields")
            files.append((item["path"], item["size_bytes"], item["sha256"]))
        return cls(
            fields["tree_sha256"],
            fields["manifest_sha256"],
            fields["file_count"],
            fields["total_bytes"],
            tuple(files),
        )


@dataclass(frozen=True)
class SelfBuildSbomComponent:
    component_id: str
    version: str
    source_sha256: str
    license_id: str

    def __post_init__(self) -> None:
        _identifier(self.component_id, "component_id")
        _identifier(self.version, "version")
        _sha256(self.source_sha256, "source_sha256")
        _identifier(self.license_id, "license_id")

    def as_dict(self) -> dict[str, Any]:
        return {
            "component_id": self.component_id,
            "version": self.version,
            "source_sha256": self.source_sha256,
            "license_id": self.license_id,
        }


@dataclass(frozen=True)
class SelfBuildSbom:
    schema_version: int
    document_id: str
    dependency_lock_sha256: str
    components: tuple[SelfBuildSbomComponent, ...]

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.document_id, "document_id")
        _sha256(self.dependency_lock_sha256, "dependency_lock_sha256")
        if not isinstance(self.components, tuple) or any(
            not isinstance(item, SelfBuildSbomComponent) for item in self.components
        ):
            raise TypeError("components must contain SelfBuildSbomComponent values")
        normalized = tuple(sorted(self.components, key=lambda item: item.component_id))
        if len(normalized) > MAX_SELF_BUILD_REQUIREMENTS:
            raise ValueError("SBOM component count exceeds its bound")
        if len({item.component_id for item in normalized}) != len(normalized):
            raise ValueError("SBOM component IDs must be unique")
        object.__setattr__(self, "components", normalized)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "document_id": self.document_id,
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "components": [item.as_dict() for item in self.components],
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True)
class SelfBuildCandidateBuild:
    schema_version: int
    candidate_id: str
    build_id: str
    plan_sha256: str
    base_tree_sha256: str
    tree: SelfBuildTreeSnapshot
    dependency_lock_sha256: str
    sbom_sha256: str
    required_check_ids: tuple[str, ...]
    immutable_path: str
    sealed_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != SELF_BUILD_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("candidate_id", "build_id"):
            _identifier(getattr(self, field), field)
        for field in (
            "plan_sha256",
            "base_tree_sha256",
            "dependency_lock_sha256",
            "sbom_sha256",
        ):
            _sha256(getattr(self, field), field)
        if not isinstance(self.tree, SelfBuildTreeSnapshot):
            raise TypeError("tree must be a SelfBuildTreeSnapshot")
        object.__setattr__(
            self,
            "required_check_ids",
            _ids(self.required_check_ids, "required_check_id"),
        )
        if not self.required_check_ids:
            raise ValueError("required_check_ids cannot be empty")
        if not isinstance(self.immutable_path, str) or not self.immutable_path:
            raise ValueError("immutable_path must be nonempty text")
        _positive(self.sealed_at_ns, "sealed_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "build_id": self.build_id,
            "plan_sha256": self.plan_sha256,
            "base_tree_sha256": self.base_tree_sha256,
            "tree": self.tree.as_dict(),
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "sbom_sha256": self.sbom_sha256,
            "required_check_ids": list(self.required_check_ids),
            "immutable_path": self.immutable_path,
            "sealed_at_ns": self.sealed_at_ns,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()

    @classmethod
    def from_dict(cls, value: Any) -> "SelfBuildCandidateBuild":
        if not isinstance(value, Mapping):
            raise TypeError("self-build candidate build must be an object")
        fields = dict(value)
        expected = {
            "schema_version",
            "candidate_id",
            "build_id",
            "plan_sha256",
            "base_tree_sha256",
            "tree",
            "dependency_lock_sha256",
            "sbom_sha256",
            "required_check_ids",
            "immutable_path",
            "sealed_at_ns",
        }
        if set(fields) != expected:
            raise ValueError("self-build candidate build has incorrect fields")
        check_ids = fields["required_check_ids"]
        if isinstance(check_ids, (str, bytes, bytearray)) or not isinstance(
            check_ids, Sequence
        ):
            raise TypeError("required_check_ids must be an array")
        return cls(
            fields["schema_version"],
            fields["candidate_id"],
            fields["build_id"],
            fields["plan_sha256"],
            fields["base_tree_sha256"],
            SelfBuildTreeSnapshot.from_dict(fields["tree"]),
            fields["dependency_lock_sha256"],
            fields["sbom_sha256"],
            tuple(check_ids),
            fields["immutable_path"],
            fields["sealed_at_ns"],
        )


class SelfBuildWorkspaceAssembler:
    """Copy reviewed sources, apply exact deltas, and seal an immutable tree."""

    def __init__(
        self,
        repository_root: str | Path,
        state_root: str | Path,
        *,
        policy: SelfBuildEffectPolicy,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(policy, SelfBuildEffectPolicy):
            raise TypeError("policy must be a SelfBuildEffectPolicy")
        self.repository_root = Path(os.path.abspath(os.fspath(repository_root)))
        self.state_root = Path(os.path.abspath(os.fspath(state_root)))
        self.policy = policy
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        if not self.repository_root.is_dir() or self.repository_root.is_symlink():
            raise ValueError("repository_root must be a real directory")
        if (
            self.state_root == self.repository_root
            or self.repository_root in self.state_root.parents
        ):
            pass
        elif self.state_root in self.repository_root.parents:
            raise ValueError("state_root cannot contain repository_root")
        self.candidate_root = self.state_root / "self-build" / "candidates"
        self.build_root = self.state_root / "self-build" / "builds" / "sha256"
        self.candidate_root.mkdir(parents=True, exist_ok=True)
        self.build_root.mkdir(parents=True, exist_ok=True)

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        correlation: Mapping[str, Any] | None = None,
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="self_build.workspace",
            message=message,
            correlation=dict(correlation or {}),
            details=details,
            outcome=outcome,
            durable=durable,
        )

    def _change_is_in_source_scope(self, relative_path: str) -> bool:
        for source_path in self.policy.source_paths:
            source = _inside(self.repository_root, source_path)
            if source.is_file() and relative_path == source_path:
                return True
            if source.is_dir() and (
                relative_path == source_path
                or relative_path.startswith(source_path + "/")
            ):
                return True
        return False

    def _inventory(self, root: Path) -> SelfBuildTreeSnapshot:
        items: list[tuple[str, Path, int]] = []
        seen_paths: set[str] = set()
        total = 0
        for source_path in self.policy.source_paths:
            source = _inside(root, source_path)
            if not source.exists():
                if root.resolve(strict=False).parent == self.build_root.resolve(strict=False):
                    # Source150 (P135N): a sealed candidate from before the boundary grew is stale, not damaged.
                    raise SelfBuildWorkspaceIntegrityError(
                        f"this candidate was sealed before the self-build source boundary included {source_path}, "
                        "so it can never install. Prepare a new candidate with the same changes (propose, qualify "
                        "and review again); do not retry this one."
                    )
                raise SelfBuildWorkspaceIntegrityError(
                    f"declared source path is missing: {source_path}"
                )
            candidates = (
                (source,)
                if source.is_file()
                else tuple(
                    path
                    for path in source.rglob("*")
                    if (path.is_file() or path.is_symlink())
                    and path.relative_to(root).parts[0] not in _EXCLUDED_ROOTS
                    and not any(
                        part in _EXCLUDED_PARTS
                        for part in path.relative_to(root).parts
                    )
                    and not _is_excluded_subtree(path.relative_to(root).as_posix())
                )
            )
            for path in candidates:
                relative = path.relative_to(root).as_posix()
                _normalized_path(relative, "inventory path")
                if relative in seen_paths:
                    raise SelfBuildWorkspaceIntegrityError("source paths overlap in inventory")
                seen_paths.add(relative)
                status = path.lstat()
                mode = status.st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                    raise SelfBuildWorkspaceIntegrityError(
                        "self-build source can contain only regular files"
                    )
                size = status.st_size
                if size > self.policy.max_file_bytes:
                    raise SelfBuildWorkspaceIntegrityError(
                        f"source file exceeds its limit: {relative}"
                    )
                total += size
                if total > self.policy.max_total_bytes:
                    raise SelfBuildWorkspaceIntegrityError(
                        "self-build source exceeds total byte limit"
                    )
                items.append((relative, path, size))
                if len(items) > self.policy.max_files:
                    raise SelfBuildWorkspaceIntegrityError(
                        "self-build source exceeds file-count limit"
                    )
        if len(items) >= 32:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=4, thread_name_prefix="ar-self-build-hash"
            ) as pool:
                digests = list(pool.map(_file_sha256, (item[1] for item in items)))
        else:
            digests = [_file_sha256(item[1]) for item in items]
        rows = sorted(
            (relative, size, digest)
            for (relative, _path, size), digest in zip(items, digests)
        )
        material = [
            {"path": path, "size_bytes": size, "sha256": digest}
            for path, size, digest in rows
        ]
        manifest_sha256 = hashlib.sha256(_canonical_json(material)).hexdigest()
        tree_sha256 = hashlib.sha256(
            _canonical_json(
                {
                    "policy_sha256": self.policy.sha256(),
                    "manifest_sha256": manifest_sha256,
                    "file_count": len(rows),
                    "total_bytes": total,
                }
            )
        ).hexdigest()
        return SelfBuildTreeSnapshot(
            tree_sha256,
            manifest_sha256,
            len(rows),
            total,
            tuple(rows),
        )

    def inspect_base(self) -> SelfBuildTreeSnapshot:
        return self._inventory(self.repository_root)

    def read_source_file(self, relative_path: str, *, expected_sha256: str) -> bytes:
        normalized = _normalized_path(relative_path, "relative_path")
        if not self._change_is_in_source_scope(normalized):
            raise ValueError("relative_path is outside the self-build source policy")
        expected = _sha256(expected_sha256, "expected_sha256")
        return self._read_verified_file(self.repository_root, normalized, expected)

    @staticmethod
    def _closest_manifest_paths(hashes: Mapping[str, str], normalized: str) -> list[str]:
        """Suggest up to 5 closest manifest paths when a reviewer guesses a slightly wrong module name."""
        stem = PurePosixPath(normalized).stem.casefold()
        suffix = PurePosixPath(normalized).suffix.casefold()
        tokens = {tok for tok in re.split(r"[_.-]+", stem) if len(tok) >= 3 and tok not in {"test", "src", "app", "agent", "rocko"}}
        if not tokens:
            return []
        ranked: list[tuple[int, int, str]] = []
        for path in hashes:
            candidate = PurePosixPath(path)
            if suffix and candidate.suffix.casefold() != suffix:
                continue
            cand_tokens = {tok for tok in re.split(r"[_.-]+", candidate.stem.casefold()) if len(tok) >= 3}
            overlap = tokens & cand_tokens
            if not overlap:
                continue
            if len(overlap) == 1 and max(len(tok) for tok in overlap) < 4:
                continue
            ranked.append((-len(overlap), len(cand_tokens - overlap), path))
        ranked.sort()
        return [path for _, _, path in ranked[:5]]

    def read_candidate_file(self, build: SelfBuildCandidateBuild, relative_path: str) -> bytes:
        """Read one manifested sealed file with the same bounded file checks as source."""
        if not isinstance(build, SelfBuildCandidateBuild):
            raise TypeError("build must be a SelfBuildCandidateBuild")
        normalized = _normalized_path(relative_path, "relative_path")
        hashes = {path: digest for path, _size, digest in build.tree.files}
        if normalized not in hashes:
            # G7 (Source148): name the candidate's files with this file name, so the next read can be right.
            name = PurePosixPath(normalized).name
            same = sorted(path for path in hashes if PurePosixPath(path).name == name)[:5]
            if same:
                hint = f"files with that name in it: {', '.join(same)}"
            else:
                closest = self._closest_manifest_paths(hashes, normalized)
                hint = "paths are repository-relative, such as src/agent_rocko/<module>.py" + (
                    f" (closest files: {', '.join(closest)})" if closest else ""
                )
            raise ValueError("relative_path is outside the sealed candidate manifest; " + hint)
        return self._read_verified_file(Path(build.immutable_path), normalized, hashes[normalized])

    def _read_verified_file(self, root: Path, normalized: str, expected: str) -> bytes:
        target = root
        for part in PurePosixPath(normalized).parts:
            target = target / part
            try:
                status = os.lstat(target)
            except OSError as exc:
                raise SelfBuildWorkspaceError(
                    "source path is not a readable regular file"
                ) from exc
            if stat.S_ISLNK(status.st_mode) or (
                getattr(status, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            ):
                raise SelfBuildWorkspaceError(
                    "source path may not include symlink or junction components"
                )
        _inside(root, normalized)
        if not stat.S_ISREG(status.st_mode):
            raise SelfBuildWorkspaceError("source path is not a regular file")
        limit = self.policy.max_file_bytes
        if status.st_size > limit:
            raise SelfBuildWorkspaceError("source file exceeds policy.max_file_bytes")
        fd = None
        try:
            flags = os.O_RDONLY
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            if hasattr(os, "O_NONBLOCK"):
                flags |= os.O_NONBLOCK
            fd = os.open(target, flags)
            opened_status = os.fstat(fd)
            if not stat.S_ISREG(opened_status.st_mode):
                raise SelfBuildWorkspaceError("source path is not a regular file")
            if (opened_status.st_dev, opened_status.st_ino) != (
                status.st_dev,
                status.st_ino,
            ):
                raise SelfBuildWorkspaceError("source file changed while opening")
            if opened_status.st_size > limit:
                raise SelfBuildWorkspaceError(
                    "source file exceeds policy.max_file_bytes"
                )
            with os.fdopen(fd, "rb") as handle:
                fd = None
                payload = handle.read(limit + 1)
        except OSError as exc:
            raise SelfBuildWorkspaceError(
                "source path is not a readable regular file"
            ) from exc
        finally:
            if fd is not None:
                os.close(fd)
        if len(payload) > limit:
            raise SelfBuildWorkspaceError("source file exceeds policy.max_file_bytes")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != expected:
            raise SelfBuildWorkspaceIntegrityError(
                "source file failed SHA-256 verification"
            )
        return payload

    def inspect_tree(self, root: str | Path) -> SelfBuildTreeSnapshot:
        path = Path(os.path.abspath(os.fspath(root)))
        if not path.is_dir() or path.is_symlink():
            raise SelfBuildWorkspaceIntegrityError("tree root must be a real directory")
        return self._inventory(path)

    @staticmethod
    def _copy_and_verify_one(item: tuple[Path, Path, str]) -> None:
        source, target, digest = item
        flags = os.O_RDONLY
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(source, flags)
        except OSError as exc:
            raise SelfBuildWorkspaceIntegrityError("candidate copy source is unreadable or a symlink") from exc
        hasher = hashlib.sha256()
        with os.fdopen(fd, "rb") as src_stream:
            if not stat.S_ISREG(os.fstat(src_stream.fileno()).st_mode):
                raise SelfBuildWorkspaceIntegrityError("candidate copy source is not a regular file")
            with target.open("wb") as dst_stream:
                while chunk := src_stream.read(262_144):
                    hasher.update(chunk)
                    dst_stream.write(chunk)
        if hasher.hexdigest() != digest:
            raise SelfBuildWorkspaceIntegrityError("candidate copy hash mismatch")

    def _copy_snapshot(
        self, source_root: Path, target_root: Path, snapshot: SelfBuildTreeSnapshot
    ) -> None:
        items: list[tuple[Path, Path, str]] = []
        # The manifest records files only, but inventory requires declared directories.
        parents = {
            _inside(target_root, source_path)
            for source_path in self.policy.source_paths
            if _inside(source_root, source_path).is_dir()
        }
        for relative, _, digest in snapshot.files:
            source = _inside(source_root, relative)
            target = _inside(target_root, relative)
            parents.add(target.parent)
            items.append((source, target, digest))
        for parent in sorted(parents):
            parent.mkdir(parents=True, exist_ok=True)
        if len(items) >= 32:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=4, thread_name_prefix="ar-self-build-copy"
            ) as pool:
                for _ in pool.map(self._copy_and_verify_one, items):
                    pass
        else:
            for item in items:
                self._copy_and_verify_one(item)

    def copy_snapshot(
        self,
        source_root: str | Path,
        target_root: str | Path,
        snapshot: SelfBuildTreeSnapshot,
    ) -> None:
        if not isinstance(snapshot, SelfBuildTreeSnapshot):
            raise TypeError("snapshot must be a SelfBuildTreeSnapshot")
        source = Path(os.path.abspath(os.fspath(source_root)))
        target = Path(os.path.abspath(os.fspath(target_root)))
        if not source.is_dir() or source.is_symlink():
            raise SelfBuildWorkspaceIntegrityError(
                "copy source must be a real directory"
            )
        if not target.is_dir() or target.is_symlink():
            raise SelfBuildWorkspaceIntegrityError(
                "copy target must be a real directory"
            )
        self._copy_snapshot(source, target, snapshot)
        if self._inventory(target) != snapshot:
            raise SelfBuildWorkspaceIntegrityError("copied tree differs from snapshot")

    def load_candidate(self, candidate_id: str, *, verify_tree: bool = True) -> SelfBuildCandidateBuild:
        """Load and verify one exact durable candidate assembly receipt.

        When `verify_tree` is False (used by single-file review readers that cryptographically verify each
        requested file against `build.tree.files` via `read_candidate_file`), skip re-hashing the full tree
        while still enforcing receipt integrity, build-root containment, build-id identity and boundary scope.
        """

        candidate_id = _identifier(candidate_id, "candidate_id")
        candidate_path = self.candidate_root / _filesystem_token(candidate_id)
        receipt_path = candidate_path / "candidate-build.json"
        if candidate_path.is_symlink() or receipt_path.is_symlink():
            raise SelfBuildWorkspaceIntegrityError(
                "candidate receipt path cannot contain symlinks"
            )
        if not candidate_path.is_dir() or not receipt_path.is_file():
            raise SelfBuildWorkspaceError("candidate receipt does not exist")
        receipt = loads_bounded_json(
            read_bounded_bytes(receipt_path, max_bytes=MAX_SELF_BUILD_RECEIPT_BYTES),
            max_bytes=MAX_SELF_BUILD_RECEIPT_BYTES,
        )
        build = SelfBuildCandidateBuild.from_dict(receipt)
        if build.candidate_id != candidate_id:
            raise SelfBuildWorkspaceIntegrityError(
                "candidate receipt belongs to another candidate"
            )
        if verify_tree:
            self.verify_build(build)
        else:
            path = Path(build.immutable_path)
            if path.resolve(strict=False).parent != self.build_root.resolve(strict=False):
                raise SelfBuildWorkspaceIntegrityError("immutable build escaped build root")
            rows = sorted(build.tree.files)
            if len({rel for rel, _size, _digest in rows}) != len(rows):
                raise SelfBuildWorkspaceIntegrityError("candidate receipt has duplicate paths")
            for source_path in self.policy.source_paths:
                if not _inside(path, source_path).exists():
                    raise SelfBuildWorkspaceIntegrityError(
                        f"this candidate was sealed before the self-build source boundary included {source_path}, "
                        "so it can never install. Prepare a new candidate with the same changes (propose, qualify "
                        "and review again); do not retry this one."
                    )
            total = sum(size for _rel, size, _digest in rows)
            material = [
                {"path": rel, "size_bytes": size, "sha256": digest}
                for rel, size, digest in rows
            ]
            manifest_sha256 = hashlib.sha256(_canonical_json(material)).hexdigest()
            tree_sha256 = hashlib.sha256(
                _canonical_json(
                    {
                        "policy_sha256": self.policy.sha256(),
                        "manifest_sha256": manifest_sha256,
                        "file_count": len(rows),
                        "total_bytes": total,
                    }
                )
            ).hexdigest()
            if (
                build.tree.manifest_sha256 != manifest_sha256
                or build.tree.tree_sha256 != tree_sha256
                or build.tree.file_count != len(rows)
                or build.tree.total_bytes != total
                or path.name != tree_sha256
                or "build-" + tree_sha256[:32] != build.build_id
            ):
                raise SelfBuildWorkspaceIntegrityError("immutable build failed verification")
        return build

    def assemble_and_seal(
        self,
        plan: SelfBuildCandidatePlan,
        *,
        content_by_path: Mapping[str, bytes],
        sbom: SelfBuildSbom,
        sealed_at_ns: int,
    ) -> SelfBuildCandidateBuild:
        if not isinstance(plan, SelfBuildCandidatePlan):
            raise TypeError("plan must be a SelfBuildCandidatePlan")
        self._emit(
            level="INFO",
            event_type="self_build.candidate.assembly.started",
            message="Started exact isolated candidate assembly.",
            correlation={
                "candidate_id": plan.candidate_id,
                "operation_id": plan.operation_id,
            },
            details={
                "plan_sha256": plan.sha256(),
                "change_count": len(plan.changes),
                "changed_paths": [item.path for item in plan.changes],
            },
            outcome="started",
            durable=True,
        )
        if plan.effect_policy_sha256 != self.policy.sha256():
            raise SelfBuildWorkspaceConflict("plan effect policy changed")
        required_effects = {"candidate.read", "candidate.write", "artifact.write"}
        if not required_effects <= set(self.policy.allowed_effects):
            raise SelfBuildWorkspaceConflict(
                "effect policy does not authorize candidate assembly"
            )
        if not isinstance(content_by_path, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, bytes)
            for key, value in content_by_path.items()
        ):
            raise TypeError("content_by_path must map paths to bytes")
        required_content = {
            item.path for item in plan.changes if item.action in ("add", "replace")
        }
        if set(content_by_path) != required_content:
            raise SelfBuildWorkspaceConflict(
                "candidate content paths differ from the reviewed changes"
            )
        outside_scope = [
            item.path
            for item in plan.changes
            if not self._change_is_in_source_scope(item.path)
        ]
        if outside_scope:
            raise SelfBuildWorkspaceConflict(
                f"candidate change is outside declared source scope: {outside_scope[0]}"
            )
        base = self.inspect_base()
        if base.tree_sha256 != plan.base_tree_sha256:
            raise SelfBuildWorkspaceConflict("reviewed base tree changed")
        if not isinstance(sbom, SelfBuildSbom):
            raise TypeError("sbom must be a SelfBuildSbom")
        if sbom.dependency_lock_sha256 != plan.dependency_lock_sha256:
            raise SelfBuildWorkspaceConflict("SBOM dependency lock differs from plan")
        sbom_sha256 = sbom.sha256()
        _positive(sealed_at_ns, "sealed_at_ns")

        candidate_path = self.candidate_root / _filesystem_token(plan.candidate_id)
        receipt_path = candidate_path / "candidate-build.json"
        if receipt_path.is_file():
            replay = self.load_candidate(plan.candidate_id)
            if replay.plan_sha256 != plan.sha256():
                raise SelfBuildWorkspaceConflict(
                    "candidate_id already has another plan"
                )
            self._emit(
                level="INFO",
                event_type="self_build.candidate.assembly.replayed",
                message="Replayed an existing verified sealed candidate.",
                correlation={
                    "candidate_id": plan.candidate_id,
                    "operation_id": plan.operation_id,
                },
                details={
                    "build_id": replay.build_id,
                    "build_sha256": replay.sha256(),
                },
                outcome="replayed",
                durable=True,
            )
            return replay
        if candidate_path.exists() or candidate_path.is_symlink():
            raise SelfBuildWorkspaceConflict("candidate path already exists")

        candidate_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(
            tempfile.mkdtemp(prefix=f".{_filesystem_token(plan.candidate_id)}.", dir=candidate_path.parent)
        )
        workspace = temporary / "workspace"
        workspace.mkdir()
        try:
            self._copy_snapshot(self.repository_root, workspace, base)
            protected_roots = {workspace.resolve(strict=False)} | {
                _inside(workspace, source_path) for source_path in self.policy.source_paths
            }
            for change in plan.changes:
                target = _inside(workspace, change.path)
                exists = target.is_file() and not target.is_symlink()
                if change.action == "add" and exists:
                    raise SelfBuildWorkspaceConflict("add target already exists")
                if change.action in ("replace", "delete"):
                    if not exists or _file_sha256(target) != change.before_sha256:
                        raise SelfBuildWorkspaceConflict(
                            f"candidate before hash differs: {change.path}"
                        )
                if change.action == "delete":
                    target.unlink()
                    parent = target.parent
                    while parent not in protected_roots:
                        try:
                            parent.rmdir()
                        except OSError:
                            break
                        parent = parent.parent
                else:
                    content = content_by_path[change.path]
                    if (
                        len(content) != change.size_bytes
                        or hashlib.sha256(content).hexdigest() != change.after_sha256
                    ):
                        raise SelfBuildWorkspaceIntegrityError(
                            f"candidate after content differs: {change.path}"
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open(
                        "xb" if change.action == "add" else "wb"
                    ) as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
            candidate_tree = self._inventory(workspace)
            build_id = "build-" + candidate_tree.tree_sha256[:32]
            immutable_path = self.build_root / candidate_tree.tree_sha256
            if immutable_path.exists():
                observed = self._inventory(immutable_path)
                if observed != candidate_tree:
                    raise SelfBuildWorkspaceIntegrityError(
                        "immutable build identity collision"
                    )
                shutil.rmtree(workspace)
            else:
                created_immutable = False
                try:
                    os.replace(workspace, immutable_path)
                    created_immutable = True
                except OSError as exc:
                    if immutable_path.exists():
                        observed = self._inventory(immutable_path)
                        if observed != candidate_tree:
                            raise SelfBuildWorkspaceIntegrityError(
                                "immutable build identity collision"
                            ) from exc
                        shutil.rmtree(workspace)
                    elif exc.errno == errno.EXDEV:
                        sealed_temp = Path(
                            tempfile.mkdtemp(prefix=".sealed.", dir=self.build_root)
                        )
                        try:
                            self._copy_snapshot(workspace, sealed_temp, candidate_tree)
                            if self._inventory(sealed_temp) != candidate_tree:
                                raise SelfBuildWorkspaceIntegrityError(
                                    "copied sealed build differs from candidate tree"
                                )
                            os.replace(sealed_temp, immutable_path)
                            created_immutable = True
                        except BaseException:
                            shutil.rmtree(sealed_temp, ignore_errors=True)
                            raise
                        shutil.rmtree(workspace)
                    else:
                        raise
                if created_immutable and os.name != "nt":
                    for path in immutable_path.rglob("*"):
                        path.chmod(0o500 if path.is_dir() else 0o400)
                    immutable_path.chmod(0o500)
            build = SelfBuildCandidateBuild(
                SELF_BUILD_SCHEMA_VERSION,
                plan.candidate_id,
                build_id,
                plan.sha256(),
                plan.base_tree_sha256,
                candidate_tree,
                plan.dependency_lock_sha256,
                sbom_sha256,
                plan.required_check_ids,
                str(immutable_path),
                sealed_at_ns,
            )
            temporary_receipt = temporary / "candidate-build.json"
            receipt_bytes = _canonical_json(build.as_dict())
            if len(receipt_bytes) > MAX_SELF_BUILD_RECEIPT_BYTES:
                raise SelfBuildWorkspaceError(
                    f"candidate receipt size {len(receipt_bytes)} exceeds "
                    f"{MAX_SELF_BUILD_RECEIPT_BYTES} byte limit"
                )
            temporary_receipt.write_bytes(receipt_bytes)
            os.replace(temporary, candidate_path)
            self._emit(
                level="INFO",
                event_type="self_build.candidate.assembly.completed",
                message="Sealed an immutable content-addressed candidate build.",
                correlation={
                    "candidate_id": plan.candidate_id,
                    "operation_id": plan.operation_id,
                },
                details={
                    "build_id": build.build_id,
                    "build_sha256": build.sha256(),
                    "tree_sha256": build.tree.tree_sha256,
                    "sbom_sha256": build.sbom_sha256,
                    "file_count": build.tree.file_count,
                    "total_bytes": build.tree.total_bytes,
                },
                outcome="sealed",
                durable=True,
            )
            return build
        except BaseException as error:
            if temporary.exists():
                shutil.rmtree(temporary)
            self._emit(
                level="ERROR",
                event_type="self_build.candidate.assembly.failed",
                message="Candidate assembly failed without changing the trusted source.",
                correlation={
                    "candidate_id": plan.candidate_id,
                    "operation_id": plan.operation_id,
                },
                details={"error": error},
                outcome="failed",
                durable=True,
            )
            raise

    def verify_build(self, build: SelfBuildCandidateBuild) -> SelfBuildTreeSnapshot:
        if not isinstance(build, SelfBuildCandidateBuild):
            raise TypeError("build must be a SelfBuildCandidateBuild")
        path = Path(build.immutable_path)
        if path.resolve(strict=False).parent != self.build_root.resolve(strict=False):
            raise SelfBuildWorkspaceIntegrityError("immutable build escaped build root")
        observed = self._inventory(path)
        if (
            observed != build.tree
            or "build-" + observed.tree_sha256[:32] != build.build_id
        ):
            raise SelfBuildWorkspaceIntegrityError(
                "immutable build failed verification"
            )
        self._emit(
            level="INFO",
            event_type="self_build.candidate.verified",
            message="Verified an immutable candidate against its sealed tree identity.",
            correlation={"candidate_id": build.candidate_id},
            details={
                "build_id": build.build_id,
                "tree_sha256": observed.tree_sha256,
            },
            outcome="passed",
        )
        return observed


__all__ = [
    "MAX_SELF_BUILD_BYTES",
    "MAX_SELF_BUILD_CHANGES",
    "MAX_SELF_BUILD_FILES",
    "MAX_SELF_BUILD_FILE_BYTES",
    "MAX_SELF_BUILD_REQUIREMENTS",
    "MAX_SELF_BUILD_RECEIPT_BYTES",
    "MAX_SELF_BUILD_SOURCE_PATHS",
    "SELF_BUILD_CHANGE_ACTIONS",
    "SELF_BUILD_EFFECTS",
    "SELF_BUILD_SCHEMA_VERSION",
    "SelfBuildAssessmentRefused",
    "SelfBuildCandidateBuild",
    "SelfBuildCandidateNotFound",
    "SelfBuildInvalidCandidateId",
    "SelfBuildProposalReferenceError",
    "SelfBuildCandidatePlan",
    "SelfBuildEffectPolicy",
    "SelfBuildFileChange",
    "SelfBuildGapAssessment",
    "SelfBuildSbom",
    "SelfBuildSbomComponent",
    "SelfBuildTreeSnapshot",
    "SelfBuildWorkspaceAssembler",
    "SelfBuildWorkspaceConflict",
    "SelfBuildWorkspaceError",
    "SelfBuildWorkspaceIntegrityError",
    "assess_capability_gap",
    "publish_self_build_reconciliation",
]
