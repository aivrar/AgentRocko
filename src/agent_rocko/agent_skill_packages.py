"""Inert Agent Skills import and H5-gated publication authority."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml
from yaml.tokens import AliasToken, AnchorToken, TagToken

from .benchmarked_learning import BenchmarkedLearningAuthority
from .bounded_json import loads_bounded_json
from .harness_routing import HarnessSkill
from .learned_artifact_authority import LearnedArtifactAuthority
from .operation_debug_log import OperationDebugLog


AGENT_SKILL_PACKAGE_SCHEMA_VERSION = 1
MAX_SKILL_PACKAGE_BYTES = 4 * 1024 * 1024
MAX_SKILL_PACKAGE_FILE_BYTES = 1024 * 1024
MAX_SKILL_PACKAGE_FILES = 256
MAX_SKILL_INSTRUCTION_BYTES = 136 * 1024
MAX_SKILL_INSTRUCTION_CHARS = 32 * 1024
MAX_SKILL_LINES = 1000
MAX_SKILL_YAML_TOKENS = 2048
MAX_SKILL_METADATA_BYTES = 16 * 1024
MAX_SKILL_METADATA_ITEMS = 64
MAX_SKILL_TOOLS = 128
MAX_PUBLISHED_SKILL_SEARCH_BYTES = 512
MAX_PUBLISHED_SKILL_SEARCH_TERMS = 16
MAX_PUBLISHED_SKILL_SEARCH_RESULTS = 64
MAX_PUBLISHED_SKILL_SEARCH_SCAN = 256

_SKILL_NAME = re.compile(r"\A[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_TOOL_NAME = re.compile(r"\A[A-Za-z0-9_.-]{1,128}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_FRONTMATTER_FIELDS = frozenset(
    {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
)
_SECRET_FILENAMES = frozenset(
    {".env", ".env.local", "credentials.json", "secrets.json", "token.json"}
)
_SECRET_SUFFIXES = frozenset({".key", ".p12", ".pem", ".pfx"})
_SEARCH_TERM = re.compile(r"[a-z0-9]+")


class AgentSkillPackageError(RuntimeError):
    """Base skill package import or publication failure."""


class AgentSkillPackageConflict(AgentSkillPackageError):
    """Raised when an immutable package or publication identity collides."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded lowercase identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _bounded_text(
    value: Any,
    field: str,
    *,
    maximum: int,
    required: bool = False,
) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(value) > maximum:
        raise ValueError(f"{field} exceeds its character bound")
    if required and not value:
        raise ValueError(f"{field} is required")
    return value


def _canonical_json(value: Any, *, maximum: int = MAX_SKILL_PACKAGE_BYTES) -> bytes:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > maximum:
        raise ValueError("skill package value exceeds its byte bound")
    return encoded


def _is_reparse(metadata: os.stat_result) -> bool:
    return bool(int(getattr(metadata, "st_file_attributes", 0) or 0) & 0x400)


def _read_bounded_file(path: Path, maximum: int) -> bytes:
    with path.open("rb") as stream:
        payload = stream.read(maximum + 1)
    if len(payload) > maximum:
        raise AgentSkillPackageError("skill package file exceeds its byte bound")
    return payload


def _remove_temporary_tree(path: Path, expected_parent: Path) -> None:
    if (
        path.parent.resolve(strict=False) != expected_parent.resolve(strict=False)
        or not path.name.startswith(".skill-package-")
    ):
        raise AgentSkillPackageError("refusing to remove an unexpected temporary tree")
    for item in sorted(path.rglob("*"), key=lambda value: len(value.parts), reverse=True):
        if item.is_file() and not item.is_symlink():
            os.chmod(item, stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(path)


def _safe_relative_path(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError("skill package path is invalid")
    path = Path(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("skill package path is unsafe")
    normalized = path.as_posix()
    if "\\" in value or len(path.parts) > 8:
        raise ValueError("skill package path is too deep or non-portable")
    return normalized


def _metadata_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        raise ValueError("skill metadata exceeds its nesting bound")
    if value is None or isinstance(value, (bool, int, str)):
        if isinstance(value, str) and len(value) > 2048:
            raise ValueError("skill metadata text exceeds its bound")
        return value
    if isinstance(value, list):
        if len(value) > MAX_SKILL_METADATA_ITEMS:
            raise ValueError("skill metadata array exceeds its bound")
        return [_metadata_value(item, depth=depth + 1) for item in value]
    if isinstance(value, Mapping):
        if len(value) > MAX_SKILL_METADATA_ITEMS:
            raise ValueError("skill metadata object exceeds its bound")
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not 1 <= len(key) <= 128:
                raise ValueError("skill metadata key is invalid")
            result[key] = _metadata_value(item, depth=depth + 1)
        return result
    raise ValueError("skill metadata contains an unsupported YAML value")


def _parse_skill_document(content: bytes) -> dict[str, Any]:
    if not isinstance(content, bytes) or not 1 <= len(content) <= MAX_SKILL_INSTRUCTION_BYTES:
        raise ValueError("SKILL.md is outside its byte bound")
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise ValueError("SKILL.md must be UTF-8") from error
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---\n"):
        raise ValueError("SKILL.md must begin with YAML frontmatter")
    marker = text.find("\n---\n", 4)
    if marker < 0:
        raise ValueError("SKILL.md frontmatter has no closing delimiter")
    frontmatter = text[4:marker]
    body = text[marker + 5 :].strip()
    try:
        tokens = tuple(yaml.scan(frontmatter))
    except yaml.YAMLError as error:
        raise ValueError("SKILL.md frontmatter is invalid YAML") from error
    if len(tokens) > MAX_SKILL_YAML_TOKENS:
        raise ValueError("SKILL.md frontmatter exceeds its token bound")
    if any(isinstance(item, (AliasToken, AnchorToken, TagToken)) for item in tokens):
        raise ValueError("SKILL.md frontmatter cannot use aliases, anchors, or tags")
    try:
        values = yaml.safe_load(frontmatter)
    except yaml.YAMLError as error:
        raise ValueError("SKILL.md frontmatter is invalid YAML") from error
    if not isinstance(values, Mapping):
        raise ValueError("SKILL.md frontmatter must be an object")
    if any(not isinstance(key, str) for key in values):
        raise ValueError("SKILL.md frontmatter keys must be text")
    unknown = frozenset(values) - _FRONTMATTER_FIELDS
    if unknown:
        raise ValueError("SKILL.md frontmatter contains unsupported fields")
    name = _bounded_text(values.get("name"), "name", maximum=64, required=True)
    if _SKILL_NAME.fullmatch(name) is None:
        raise ValueError("skill name must use lowercase letters, numbers, and hyphens")
    description = _bounded_text(
        values.get("description"), "description", maximum=1024, required=True
    )
    license_value = _bounded_text(values.get("license"), "license", maximum=512)
    compatibility = _bounded_text(
        values.get("compatibility"), "compatibility", maximum=500
    )
    if not body or len(body) > MAX_SKILL_INSTRUCTION_CHARS:
        raise ValueError("skill instructions are empty or exceed the routing bound")
    if len(body.splitlines()) > MAX_SKILL_LINES:
        raise ValueError("skill instructions exceed the line bound")
    metadata = _metadata_value(values.get("metadata") or {})
    metadata_json = _canonical_json(metadata, maximum=MAX_SKILL_METADATA_BYTES).decode(
        "utf-8"
    )
    allowed_tools_value = values.get("allowed-tools", "")
    if not isinstance(allowed_tools_value, str):
        raise ValueError("allowed-tools must be a space-separated string")
    allowed_tools = tuple(sorted(item for item in allowed_tools_value.split() if item))
    if len(allowed_tools) > MAX_SKILL_TOOLS or len(allowed_tools) != len(
        set(allowed_tools)
    ):
        raise ValueError("allowed-tools exceeds its bound or contains duplicates")
    if any(_TOOL_NAME.fullmatch(item) is None for item in allowed_tools):
        raise ValueError("allowed-tools contains an invalid tool name")
    return {
        "skill_name": name,
        "description": description,
        "instructions": body,
        "license": license_value,
        "compatibility": compatibility,
        "metadata_json": metadata_json,
        "requested_tools": allowed_tools,
    }


@dataclass(frozen=True)
class SkillPackageFile:
    relative_path: str
    size_bytes: int
    sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "relative_path", _safe_relative_path(self.relative_path))
        _positive(self.size_bytes, "size_bytes")
        if self.size_bytes > MAX_SKILL_PACKAGE_FILE_BYTES:
            raise ValueError("skill package file exceeds its byte bound")
        _sha256(self.sha256, "sha256")

    def as_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SkillPackageFile":
        if not isinstance(value, Mapping) or frozenset(value) != frozenset(
            cls.__dataclass_fields__
        ):
            raise ValueError("skill package file has incorrect fields")
        return cls(**dict(value))


@dataclass(frozen=True)
class ImportedAgentSkillPackage:
    schema_version: int
    package_id: str
    skill_name: str
    description: str
    instructions: str
    license: str
    compatibility: str
    metadata_json: str
    requested_tools: tuple[str, ...]
    source_sha256: str
    package_manifest_sha256: str
    files: tuple[SkillPackageFile, ...]
    importer_id: str
    immutable_root: str
    imported_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_SKILL_PACKAGE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.package_id, "package_id")
        _identifier(self.importer_id, "importer_id")
        if _SKILL_NAME.fullmatch(self.skill_name) is None:
            raise ValueError("skill_name is invalid")
        _bounded_text(self.description, "description", maximum=1024, required=True)
        _bounded_text(
            self.instructions,
            "instructions",
            maximum=MAX_SKILL_INSTRUCTION_CHARS,
            required=True,
        )
        _bounded_text(self.license, "license", maximum=512)
        _bounded_text(self.compatibility, "compatibility", maximum=500)
        metadata = loads_bounded_json(
            self.metadata_json.encode("utf-8"), max_bytes=MAX_SKILL_METADATA_BYTES
        )
        if not isinstance(metadata, Mapping):
            raise ValueError("metadata_json must contain an object")
        tools = tuple(sorted(self.requested_tools))
        if (
            len(tools) > MAX_SKILL_TOOLS
            or len(tools) != len(set(tools))
            or any(_TOOL_NAME.fullmatch(item) is None for item in tools)
        ):
            raise ValueError("requested_tools is invalid")
        object.__setattr__(self, "requested_tools", tools)
        _sha256(self.source_sha256, "source_sha256")
        _sha256(self.package_manifest_sha256, "package_manifest_sha256")
        if (
            not isinstance(self.files, tuple)
            or not self.files
            or len(self.files) > MAX_SKILL_PACKAGE_FILES
            or any(not isinstance(item, SkillPackageFile) for item in self.files)
        ):
            raise ValueError("files is empty, oversized, or invalid")
        paths = tuple(item.relative_path for item in self.files)
        if paths != tuple(sorted(paths)) or len(paths) != len(set(paths)):
            raise ValueError("skill package file paths must be unique and sorted")
        if "SKILL.md" not in paths:
            raise ValueError("skill package manifest is missing SKILL.md")
        if sum(item.size_bytes for item in self.files) > MAX_SKILL_PACKAGE_BYTES:
            raise ValueError("skill package exceeds its total byte bound")
        root = Path(self.immutable_root)
        if not root.is_absolute() or len(self.immutable_root) > 4096:
            raise ValueError("immutable_root must be a bounded absolute path")
        _positive(self.imported_at_ns, "imported_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package_id": self.package_id,
            "skill_name": self.skill_name,
            "description": self.description,
            "instructions": self.instructions,
            "license": self.license,
            "compatibility": self.compatibility,
            "metadata_json": self.metadata_json,
            "requested_tools": list(self.requested_tools),
            "source_sha256": self.source_sha256,
            "package_manifest_sha256": self.package_manifest_sha256,
            "files": [item.as_dict() for item in self.files],
            "importer_id": self.importer_id,
            "immutable_root": self.immutable_root,
            "imported_at_ns": self.imported_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ImportedAgentSkillPackage":
        if not isinstance(value, Mapping) or frozenset(value) != frozenset(
            cls.__dataclass_fields__
        ):
            raise ValueError("imported skill package has incorrect fields")
        return cls(
            **{
                **dict(value),
                "requested_tools": tuple(value["requested_tools"]),
                "files": tuple(
                    SkillPackageFile.from_dict(item) for item in value["files"]
                ),
            }
        )

    def promotion_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package_id": self.package_id,
            "skill_name": self.skill_name,
            "description": self.description,
            "instructions": self.instructions,
            "license": self.license,
            "compatibility": self.compatibility,
            "metadata": loads_bounded_json(
                self.metadata_json.encode("utf-8"), max_bytes=MAX_SKILL_METADATA_BYTES
            ),
            "requested_tools": list(self.requested_tools),
            "source_sha256": self.source_sha256,
            "package_manifest_sha256": self.package_manifest_sha256,
            "files": [item.as_dict() for item in self.files],
        }

    def promotion_content(self) -> bytes:
        return _canonical_json(self.promotion_dict())


@dataclass(frozen=True)
class SkillPublicationReview:
    schema_version: int
    package_id: str
    learned_artifact_id: str
    reviewer_id: str
    approved: bool
    allowed_roles: tuple[str, ...]
    required_authorities: tuple[str, ...]
    approved_tools: tuple[str, ...]
    evidence_sha256: tuple[str, ...]
    observed_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != AGENT_SKILL_PACKAGE_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in ("package_id", "learned_artifact_id", "reviewer_id"):
            _identifier(getattr(self, field), field)
        if not isinstance(self.approved, bool):
            raise TypeError("approved must be boolean")
        for field in ("allowed_roles", "required_authorities"):
            values = tuple(sorted(_identifier(item, field) for item in getattr(self, field)))
            if not values or len(values) > 128 or len(values) != len(set(values)):
                raise ValueError(f"{field} is empty, oversized, or duplicated")
            object.__setattr__(self, field, values)
        tools = tuple(sorted(self.approved_tools))
        if len(tools) > MAX_SKILL_TOOLS or len(tools) != len(set(tools)):
            raise ValueError("approved_tools is oversized or duplicated")
        if any(_TOOL_NAME.fullmatch(item) is None for item in tools):
            raise ValueError("approved_tools contains an invalid tool name")
        object.__setattr__(self, "approved_tools", tools)
        evidence = tuple(sorted(_sha256(item, "evidence_sha256") for item in self.evidence_sha256))
        if not evidence or len(evidence) > 256 or len(evidence) != len(set(evidence)):
            raise ValueError("publication evidence is empty, oversized, or duplicated")
        object.__setattr__(self, "evidence_sha256", evidence)
        _positive(self.observed_at_ns, "observed_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package_id": self.package_id,
            "learned_artifact_id": self.learned_artifact_id,
            "reviewer_id": self.reviewer_id,
            "approved": self.approved,
            "allowed_roles": list(self.allowed_roles),
            "required_authorities": list(self.required_authorities),
            "approved_tools": list(self.approved_tools),
            "evidence_sha256": list(self.evidence_sha256),
            "observed_at_ns": self.observed_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SkillPublicationReview":
        if not isinstance(value, Mapping) or frozenset(value) != frozenset(
            cls.__dataclass_fields__
        ):
            raise ValueError("skill publication review has incorrect fields")
        return cls(
            **{
                **dict(value),
                "allowed_roles": tuple(value["allowed_roles"]),
                "required_authorities": tuple(value["required_authorities"]),
                "approved_tools": tuple(value["approved_tools"]),
                "evidence_sha256": tuple(value["evidence_sha256"]),
            }
        )


@dataclass(frozen=True)
class PublishedAgentSkill:
    """Content-free search projection of one verified active publication."""

    skill_id: str
    version: str
    description: str
    instruction_sha256: str
    package_id: str
    package_manifest_sha256: str
    learned_artifact_id: str
    reviewer_id: str
    allowed_roles: tuple[str, ...]
    required_authorities: tuple[str, ...]
    approved_tools: tuple[str, ...]
    evidence_sha256: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": AGENT_SKILL_PACKAGE_SCHEMA_VERSION,
            "skill_id": self.skill_id,
            "version": self.version,
            "description": self.description,
            "instruction_sha256": self.instruction_sha256,
            "package_id": self.package_id,
            "package_manifest_sha256": self.package_manifest_sha256,
            "learned_artifact_id": self.learned_artifact_id,
            "reviewer_id": self.reviewer_id,
            "allowed_roles": list(self.allowed_roles),
            "required_authorities": list(self.required_authorities),
            "approved_tools": list(self.approved_tools),
            "evidence_sha256": list(self.evidence_sha256),
            "qualification_state": "active_h5_qualified",
            "publication_state": "published",
            "source_kind": "immutable_agent_skill_package",
            "instructions_included": False,
            "generic_execution_exposed": False,
        }


@dataclass(frozen=True)
class _VerifiedSkillPublication:
    package: ImportedAgentSkillPackage
    review: SkillPublicationReview
    skill: HarnessSkill


class AgentSkillPackageAuthority:
    """Import inert packages and publish only an active H5-qualified skill."""

    def __init__(
        self,
        state_root: str | Path,
        learned_artifacts: LearnedArtifactAuthority,
        *,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(learned_artifacts, LearnedArtifactAuthority):
            raise TypeError("learned_artifacts must be a LearnedArtifactAuthority")
        self.learned_artifacts = learned_artifacts
        self.root = Path(os.path.abspath(os.fspath(state_root))) / "ecosystem" / "skills"
        self.content_root = self.root / "packages" / "sha256"
        self.database_path = self.root / "skill-packages.sqlite3"
        self.content_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.content_root.is_symlink() or not self.content_root.is_dir():
            raise AgentSkillPackageError("skill package root must be a real directory")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA synchronous=FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS skill_packages (
                    package_id TEXT PRIMARY KEY,
                    skill_name TEXT NOT NULL,
                    package_sha256 TEXT NOT NULL,
                    package_json BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS skill_candidate_inbox (
                    package_id TEXT PRIMARY KEY,
                    owner_capsule_id TEXT NOT NULL,
                    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1))
                );
                CREATE TABLE IF NOT EXISTS skill_candidate_deletions (
                    package_id TEXT PRIMARY KEY,
                    owner_capsule_id TEXT NOT NULL,
                    package_sha256 TEXT NOT NULL,
                    complete INTEGER NOT NULL DEFAULT 0 CHECK(complete IN (0,1))
                );
                CREATE TABLE IF NOT EXISTS skill_candidate_index_state (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    legacy_complete INTEGER NOT NULL CHECK(legacy_complete IN (0,1))
                );
                CREATE INDEX IF NOT EXISTS skill_candidate_owner_idx
                    ON skill_candidate_inbox(owner_capsule_id,package_id);
                CREATE TABLE IF NOT EXISTS published_skills (
                    package_id TEXT PRIMARY KEY,
                    skill_name TEXT NOT NULL,
                    learned_artifact_id TEXT NOT NULL UNIQUE,
                    review_sha256 TEXT NOT NULL,
                    skill_sha256 TEXT NOT NULL,
                    review_json BLOB NOT NULL,
                    skill_json BLOB NOT NULL
                );
                """
            )
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM skill_candidate_index_state").fetchone() is None:
                complete, scanned_bytes = True, 0
                cursor = connection.execute("SELECT package_id,package_sha256,package_json FROM skill_packages ORDER BY package_id LIMIT 1025")
                for index, row in enumerate(cursor):
                    encoded = bytes(row["package_json"])
                    scanned_bytes += len(encoded)
                    if index >= 1024 or scanned_bytes > 8 * 1024 * 1024:
                        complete = False
                        break
                    if hashlib.sha256(encoded).hexdigest() != row["package_sha256"]:
                        complete = False
                        continue
                    try:
                        package = self._decode_package(encoded)
                        metadata = json.loads(package.metadata_json)
                        owner = metadata.get("owner_capsule_id")
                        if (metadata.get("status") == "inert_candidate" and isinstance(owner, str)
                                and 0 < len(owner) <= 192 and metadata.get("captured_by")):
                            connection.execute("INSERT OR IGNORE INTO skill_candidate_inbox VALUES (?,?,0)",
                                               (package.package_id, owner))
                    except (KeyError, ValueError, TypeError, AgentSkillPackageError):
                        complete = False
                connection.execute("INSERT INTO skill_candidate_index_state VALUES (1,?)", (int(complete),))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path, timeout=5, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def import_package(
        self,
        package_path: str | Path,
        *,
        allowed_root: str | Path,
        importer_id: str,
        imported_at_ns: int,
        candidate_owner: str | None = None,
    ) -> tuple[ImportedAgentSkillPackage, bool]:
        importer_id = _identifier(importer_id, "importer_id")
        _positive(imported_at_ns, "imported_at_ns")
        source = self._safe_source(package_path, allowed_root)
        files, payloads = self._read_source(source)
        parsed = _parse_skill_document(payloads["SKILL.md"])
        if source.name != parsed["skill_name"]:
            raise AgentSkillPackageError(
                "skill directory name must exactly match frontmatter name"
            )
        manifest_sha256 = hashlib.sha256(
            _canonical_json([item.as_dict() for item in files])
        ).hexdigest()
        package_id = f"skill-package.{parsed['skill_name']}.{manifest_sha256[:16]}"
        target = self.content_root / manifest_sha256
        candidate = ImportedAgentSkillPackage(
            AGENT_SKILL_PACKAGE_SCHEMA_VERSION,
            package_id,
            parsed["skill_name"],
            parsed["description"],
            parsed["instructions"],
            parsed["license"],
            parsed["compatibility"],
            parsed["metadata_json"],
            parsed["requested_tools"],
            hashlib.sha256(payloads["SKILL.md"]).hexdigest(),
            manifest_sha256,
            files,
            importer_id,
            str(target),
            imported_at_ns,
        )
        if candidate_owner is not None:
            candidate_owner = _bounded_text(candidate_owner, "candidate_owner", maximum=192, required=True)
            metadata = json.loads(candidate.metadata_json)
            if (metadata.get("owner_capsule_id") != candidate_owner
                    or metadata.get("status") != "inert_candidate"):
                raise ValueError("Candidate owner must match captured package provenance")
        encoded = _canonical_json(candidate.as_dict())
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM skill_candidate_deletions WHERE package_id=?",
                                  (package_id,)).fetchone() is not None:
                raise AgentSkillPackageError("Candidate was explicitly deleted; capture a new proposal instead")
            if candidate_owner is not None:
                registered = connection.execute(
                    "SELECT owner_capsule_id FROM skill_candidate_inbox WHERE package_id=?",
                    (package_id,),
                ).fetchone()
                if registered is not None and registered[0] != candidate_owner:
                    raise AgentSkillPackageConflict("Candidate already belongs to another owner")
                if registered is None:
                    total = connection.execute("SELECT COUNT(*) FROM skill_candidate_inbox").fetchone()[0]
                    owned = connection.execute(
                        "SELECT COUNT(*) FROM skill_candidate_inbox WHERE owner_capsule_id=?",
                        (candidate_owner,),
                    ).fetchone()[0]
                    if total >= 1024 or owned >= 128:
                        raise AgentSkillPackageError(
                            "Retained skill candidate limit reached; explicitly delete an archived, unqualified candidate to free space")
                    connection.execute("INSERT INTO skill_candidate_inbox VALUES (?,?,0)",
                                       (package_id, candidate_owner))
            row = connection.execute(
                "SELECT package_id,package_sha256,package_json FROM skill_packages WHERE package_id=?",
                (candidate.package_id,),
            ).fetchone()
            if row is not None:
                if hashlib.sha256(bytes(row["package_json"])).hexdigest() != row[
                    "package_sha256"
                ]:
                    raise AgentSkillPackageError("stored skill package record hash mismatch")
                observed = self._package_record(row)
                if observed.promotion_dict() != candidate.promotion_dict():
                    raise AgentSkillPackageConflict(
                        "skill package ID already belongs to another package"
                    )
                self._verify_package(observed)
                connection.commit()
                return observed, True
            if target.exists() or target.is_symlink():
                self._verify_package(candidate)
            else:
                temporary = Path(tempfile.mkdtemp(prefix=".skill-package-", dir=self.content_root))
                try:
                    for item in files:
                        destination = temporary / item.relative_path
                        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        destination.write_bytes(payloads[item.relative_path])
                        os.chmod(destination, stat.S_IREAD)
                    os.replace(temporary, target)
                finally:
                    if temporary.exists():
                        _remove_temporary_tree(temporary, self.content_root)
            connection.execute(
                "INSERT INTO skill_packages VALUES (?,?,?,?)",
                (
                    candidate.package_id,
                    candidate.skill_name,
                    hashlib.sha256(encoded).hexdigest(),
                    encoded,
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as error:
            connection.rollback()
            raise AgentSkillPackageConflict("skill package identity collision") from error
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._emit(
            "ecosystem.skill.imported",
            "Imported an inert content-addressed Agent Skills package.",
            candidate,
            "imported",
        )
        return candidate, False

    def ensure_absent_baseline(
        self,
        skill_name: str,
        *,
        proposer_id: str,
        observed_at_ns: int,
    ) -> str:
        if _SKILL_NAME.fullmatch(skill_name) is None:
            raise ValueError("skill_name is invalid")
        existing = self.learned_artifacts.resolve("skill", skill_name)
        if existing is not None:
            return existing.artifact_id
        artifact_id = f"skill.{skill_name}.absent"
        content = _canonical_json({"skill_name": skill_name, "status": "absent"})
        content_sha256 = hashlib.sha256(content).hexdigest()
        provenance_sha256 = (hashlib.sha256(skill_name.encode()).hexdigest(),)
        try:
            record = self.learned_artifacts.state(artifact_id)
        except KeyError:
            record, _ = self.learned_artifacts.propose(
                artifact_id=artifact_id,
                artifact_type="skill",
                scope_id=skill_name,
                version=1,
                content=content,
                proposer_id=proposer_id,
                provenance_sha256=provenance_sha256,
                baseline_artifact_id=None,
                created_at_ns=observed_at_ns,
            )
        else:
            candidate = record.candidate
            if (
                record.status not in {"shadow", "active"}
                or candidate.artifact_type != "skill"
                or candidate.scope_id != skill_name
                or candidate.version != 1
                or candidate.baseline_artifact_id is not None
                or candidate.content_sha256 != content_sha256
                or candidate.provenance_sha256 != provenance_sha256
            ):
                raise AgentSkillPackageConflict("absent baseline identity collision")
        self.learned_artifacts.bootstrap_active(
            record.candidate.artifact_id, observed_at_ns=observed_at_ns
        )
        return artifact_id

    def propose_for_qualification(
        self,
        package_id: str,
        learning: BenchmarkedLearningAuthority,
        *,
        proposer_id: str,
        version: int,
        created_at_ns: int,
    ) -> str:
        if not isinstance(learning, BenchmarkedLearningAuthority):
            raise TypeError("learning must be a BenchmarkedLearningAuthority")
        # Serialize package qualification with explicit deletion. The learned
        # record is durable before releasing this package's write transaction.
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            package = self.load(package_id)
            return self._propose_package(package, learning, proposer_id=proposer_id,
                                         version=version, created_at_ns=created_at_ns)
        finally:
            connection.rollback()
            connection.close()

    def propose_owned_candidate(
        self,
        package_id: str,
        learning: BenchmarkedLearningAuthority,
        *,
        owner: str,
        expected_package_sha256: str,
        version: int,
        created_at_ns: int,
    ) -> tuple[str, bool]:
        """LRN1a: the person's Send to qualification; returns (learned artifact ID, replayed).

        The owner's unarchived inbox row, the exact hash and replay are checked inside the same package write
        transaction that propose_for_qualification, archive and delete take, so none can land in between.
        """
        if not isinstance(learning, BenchmarkedLearningAuthority):
            raise TypeError("learning must be a BenchmarkedLearningAuthority")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT archived FROM skill_candidate_inbox WHERE owner_capsule_id=? "
                                     "AND package_id=?", (owner, package_id)).fetchone()
            deleting = connection.execute("SELECT 1 FROM skill_candidate_deletions WHERE package_id=?",
                                          (package_id,)).fetchone()
            if row is None or row["archived"] or deleting is not None:
                raise ValueError("Only this owner's unarchived candidate can be sent to qualification")
            size = connection.execute("SELECT length(package_json) AS n FROM skill_packages WHERE package_id=?",
                                      (package_id,)).fetchone()
            if size is None or size["n"] is None or size["n"] > MAX_SKILL_PACKAGE_BYTES:
                raise ValueError("Candidate changed; reload its exact evidence")
            stored = self._package_record(connection.execute(
                "SELECT package_id,package_sha256,package_json FROM skill_packages WHERE package_id=?",
                (package_id,)).fetchone())
            if stored.package_manifest_sha256 != expected_package_sha256:
                raise ValueError("Candidate changed; reload its exact evidence")
            package = self.load(package_id)
            artifact_id = f"skill.{package.skill_name}.{package.package_manifest_sha256[:16]}"
            try:
                self.learned_artifacts.state(artifact_id)
                return artifact_id, True
            except KeyError:
                pass
            self.ensure_absent_baseline(package.skill_name, proposer_id=owner, observed_at_ns=created_at_ns)
            return self._propose_package(package, learning, proposer_id=owner,
                                         version=version, created_at_ns=created_at_ns), False
        finally:
            connection.rollback()
            connection.close()

    def _propose_package(self, package, learning, *, proposer_id, version, created_at_ns):
        baseline = self.learned_artifacts.resolve("skill", package.skill_name)
        if baseline is None:
            raise AgentSkillPackageError("skill has no explicit absent/active baseline")
        artifact_id = f"skill.{package.skill_name}.{package.package_manifest_sha256[:16]}"
        learning.propose_candidate(
            artifact_id=artifact_id,
            artifact_type="skill",
            scope_id=package.skill_name,
            version=version,
            content=package.promotion_content(),
            proposer_id=proposer_id,
            provenance_sha256=(
                package.source_sha256,
                package.package_manifest_sha256,
            ),
            baseline_artifact_id=baseline.artifact_id,
            created_at_ns=created_at_ns,
        )
        return artifact_id

    def publish_active(
        self,
        package_id: str,
        review: SkillPublicationReview,
    ) -> tuple[HarnessSkill, bool]:
        package = self.load(package_id)
        if not isinstance(review, SkillPublicationReview):
            raise TypeError("review must be a SkillPublicationReview")
        if review.package_id != package.package_id or not review.approved:
            raise AgentSkillPackageError("publication review does not approve the package")
        if review.reviewer_id == package.importer_id:
            raise AgentSkillPackageError("skill importer cannot approve publication")
        if not set(review.approved_tools) <= set(package.requested_tools):
            raise AgentSkillPackageError("review approved tools not requested by package")
        active = self.learned_artifacts.resolve("skill", package.skill_name)
        if active is None or active.artifact_id != review.learned_artifact_id:
            raise AgentSkillPackageError("learned skill artifact is not active")
        state = self.learned_artifacts.state(review.learned_artifact_id)
        if state.candidate.content_sha256 != hashlib.sha256(
            package.promotion_content()
        ).hexdigest():
            raise AgentSkillPackageError("active learned artifact differs from package")
        evaluation = self.learned_artifacts.require_evaluation_gate_binding(
            review.learned_artifact_id
        )
        gate = evaluation["gate"]
        outcome = evaluation["outcome"]
        self.learned_artifacts.require_skill_replay_evidence(
            review.learned_artifact_id, gate, evaluation["regression"])
        if (
            gate.get("artifact_type") != "skill"
            or gate.get("reviewer_id") != review.reviewer_id
            or outcome.get("passed") is not True
        ):
            raise AgentSkillPackageError("publication review differs from H5 evidence")
        skill = HarnessSkill(
            package.skill_name,
            f"sha256-{package.package_manifest_sha256[:12]}",
            package.description,
            package.instructions,
            review.allowed_roles,
            review.required_authorities,
            (),
            True,
            True,
        )
        review_encoded = _canonical_json(review.as_dict())
        skill_encoded = _canonical_json(skill.as_dict())
        review_sha256 = hashlib.sha256(review_encoded).hexdigest()
        skill_sha256 = hashlib.sha256(skill_encoded).hexdigest()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM skill_candidate_deletions WHERE package_id=?",
                                  (package.package_id,)).fetchone() is not None:
                raise AgentSkillPackageError("Deleted candidate cannot be published")
            row = connection.execute(
                "SELECT review_sha256,skill_sha256,review_json,skill_json "
                "FROM published_skills WHERE package_id=?",
                (package.package_id,),
            ).fetchone()
            if row is not None:
                if (
                    row["review_sha256"] != review_sha256
                    or row["skill_sha256"] != skill_sha256
                    or bytes(row["review_json"]) != review_encoded
                    or bytes(row["skill_json"]) != skill_encoded
                ):
                    raise AgentSkillPackageConflict("published skill identity collision")
                connection.commit()
                return skill, True
            connection.execute(
                "INSERT INTO published_skills VALUES (?,?,?,?,?,?,?)",
                (
                    package.package_id,
                    package.skill_name,
                    review.learned_artifact_id,
                    review_sha256,
                    skill_sha256,
                    review_encoded,
                    skill_encoded,
                ),
            )
            connection.commit()
        except sqlite3.IntegrityError as error:
            connection.rollback()
            raise AgentSkillPackageConflict("published skill identity collision") from error
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._emit(
            "ecosystem.skill.published",
            "Published an active H5-qualified Agent Skills package.",
            package,
            "published",
            {"learned_artifact_id": review.learned_artifact_id},
        )
        return skill, False

    def resolve_published(self, skill_name: str) -> HarnessSkill | None:
        if _SKILL_NAME.fullmatch(skill_name) is None:
            raise ValueError("skill_name is invalid")
        active = self.learned_artifacts.resolve("skill", skill_name)
        if active is None:
            return None
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT package_id,skill_name,learned_artifact_id,"
                "review_sha256,skill_sha256,review_json,skill_json "
                "FROM published_skills WHERE skill_name=? "
                "AND learned_artifact_id=?",
                (skill_name, active.artifact_id),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        publication = self._verified_publication(
            row, expected_active_artifact_id=active.artifact_id
        )
        if publication is None:
            return None
        return publication.skill

    def resolve_published_metadata(
        self, skill_name: str
    ) -> PublishedAgentSkill | None:
        """Resolve one active publication with its independent review receipt."""

        if _SKILL_NAME.fullmatch(skill_name) is None:
            raise ValueError("skill_name is invalid")
        active = self.learned_artifacts.resolve("skill", skill_name)
        if active is None:
            return None
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT package_id,skill_name,learned_artifact_id,"
                "review_sha256,skill_sha256,review_json,skill_json "
                "FROM published_skills WHERE skill_name=? "
                "AND learned_artifact_id=?",
                (skill_name, active.artifact_id),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        publication = self._verified_publication(
            row, expected_active_artifact_id=active.artifact_id
        )
        if publication is None:
            return None
        return PublishedAgentSkill(
            publication.skill.skill_id,
            publication.skill.version,
            publication.skill.description,
            publication.skill.instruction_sha256,
            publication.package.package_id,
            publication.package.package_manifest_sha256,
            publication.review.learned_artifact_id,
            publication.review.reviewer_id,
            publication.skill.allowed_roles,
            publication.skill.required_authorities,
            publication.review.approved_tools,
            publication.review.evidence_sha256,
        )

    def search_published(
        self,
        query: str,
        *,
        role_id: str,
        role_authorities: tuple[str, ...],
        limit: int = 16,
    ) -> dict[str, Any]:
        """Search only active H5 publications visible to one reviewed role.

        The projection never returns instructions or package paths and cannot execute
        a skill.  ``role_authorities`` must come from the caller's immutable routing
        policy; it is checked again here so an over-broad publication review cannot
        make a skill visible to a role lacking its required authorities.
        """

        terms, normalized_query = self._search_terms(query)
        role_id = _identifier(role_id, "role_id")
        if not isinstance(role_authorities, tuple):
            raise TypeError("role_authorities must be a tuple")
        authorities = tuple(
            sorted(_identifier(item, "role_authorities") for item in role_authorities)
        )
        if len(authorities) > 128 or len(authorities) != len(set(authorities)):
            raise ValueError("role_authorities is oversized or duplicated")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_PUBLISHED_SKILL_SEARCH_RESULTS
        ):
            raise ValueError("limit is outside its supported bound")

        connection = self._connect()
        try:
            rows = tuple(
                connection.execute(
                    "SELECT package_id,skill_name,learned_artifact_id,"
                    "review_sha256,skill_sha256,review_json,skill_json "
                    "FROM published_skills ORDER BY skill_name,package_id LIMIT ?",
                    (MAX_PUBLISHED_SKILL_SEARCH_SCAN + 1,),
                ).fetchall()
            )
        finally:
            connection.close()
        scan_limit_reached = len(rows) > MAX_PUBLISHED_SKILL_SEARCH_SCAN
        visible = []
        active_count = 0
        role_visible_count = 0
        authority_visible_count = 0
        for row in rows[:MAX_PUBLISHED_SKILL_SEARCH_SCAN]:
            review, skill, _package_id, artifact_id, name = self._publication_header(row)
            active = self.learned_artifacts.resolve("skill", name)
            if active is None or active.artifact_id != artifact_id:
                continue
            active_count += 1
            if role_id not in skill.allowed_roles:
                continue
            role_visible_count += 1
            if not set(skill.required_authorities) <= set(authorities):
                continue
            authority_visible_count += 1
            rank = self._search_rank(
                terms,
                normalized_query,
                skill,
                review.approved_tools,
            )
            if rank is None:
                continue
            visible.append((rank, skill.skill_id, skill.version, row))
        visible.sort(key=lambda item: item[:3])
        selected = []
        for _rank, _name, _version, row in visible:
            if len(selected) >= limit:
                break
            publication = self._verified_publication(row)
            if publication is not None:
                selected.append(publication)
        result = {
            "schema_version": AGENT_SKILL_PACKAGE_SCHEMA_VERSION,
            "query": query.strip(),
            "role_id": role_id,
            "role_authorities": list(authorities),
            "entries": [self._publication_metadata(item).as_dict() for item in selected],
            "returned_count": len(selected),
            "matched_count": len(visible),
            "active_publication_count": active_count,
            "count_semantics": "hash_checked_active_metadata; returned_entries_fully_verified",
            "role_visible_count": role_visible_count,
            "authority_visible_count": authority_visible_count,
            "scanned_publication_count": min(
                len(rows), MAX_PUBLISHED_SKILL_SEARCH_SCAN
            ),
            "scan_limit_reached": scan_limit_reached,
            "has_more": scan_limit_reached or len(visible) > limit,
            "qualification_filter": "active_h5_qualified_publications_only",
            "tool_visibility": "independent_publication_review_approved_only",
            "instructions_included": False,
            "generic_execution_exposed": False,
        }
        if self.operation_log is not None:
            self.operation_log.emit(
                level="INFO",
                event_type="ecosystem.skill.search.completed",
                component="ecosystem.skill_packages",
                message="Searched active qualified skill publications.",
                correlation={"role_id": role_id},
                details={
                    "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest(),
                    "query_bytes": len(query.encode("utf-8")),
                    "returned_count": len(selected),
                    "matched_count": len(visible),
                    "scan_limit_reached": scan_limit_reached,
                },
                outcome="completed",
                durable=True,
            )
        return result

    @staticmethod
    def _publication_metadata(publication):
        skill, package, review = publication.skill, publication.package, publication.review
        return PublishedAgentSkill(
            skill.skill_id, skill.version, skill.description, skill.instruction_sha256,
            package.package_id, package.package_manifest_sha256,
            review.learned_artifact_id, review.reviewer_id, skill.allowed_roles,
            skill.required_authorities, review.approved_tools, review.evidence_sha256,
        )

    def published_page(self, *, query=None, role_id=None, role_authorities=None,
                       after_package_id=None, limit=16):
        """Keyset discovery: bounded metadata scan, full verification of hits only."""
        from .skill_search import search_terms, matches
        terms = search_terms(query)
        if role_id is not None:
            role_id = _identifier(role_id, "role_id")
        if after_package_id is not None:
            after_package_id = _identifier(after_package_id, "after_package_id")
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("Skill page limit must be 1 to 16")
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM published_skills WHERE package_id>? ORDER BY package_id LIMIT ?",
                (after_package_id or "", MAX_PUBLISHED_SKILL_SEARCH_SCAN + 1),
            ).fetchall()
        finally:
            connection.close()
        entries = []
        last = after_package_id
        scanned = 0
        for row in rows[:MAX_PUBLISHED_SKILL_SEARCH_SCAN]:
            last = row["package_id"]
            scanned += 1
            review, skill, _package_id, artifact_id, name = self._publication_header(row)
            if role_id is not None and role_id not in skill.allowed_roles:
                continue
            if role_authorities is not None and not set(skill.required_authorities) <= set(role_authorities):
                continue
            if not matches(terms, skill.skill_id, skill.description, *review.approved_tools):
                continue
            active = self.learned_artifacts.resolve("skill", name)
            if active is None or active.artifact_id != artifact_id:
                continue
            publication = self._verified_publication(row)
            if publication is not None:
                entries.append(self._publication_metadata(publication).as_dict())
            if len(entries) == limit:
                break
        return {"entries": entries, "scanned_count": scanned,
                "next_after_package_id": last if scanned < len(rows) else None,
                "instructions_included": False}

    @staticmethod
    def _search_terms(query: str) -> tuple[tuple[str, ...], str]:
        if not isinstance(query, str):
            raise TypeError("query must be text")
        encoded = query.encode("utf-8")
        if not query.strip() or len(encoded) > MAX_PUBLISHED_SKILL_SEARCH_BYTES:
            raise ValueError("query must be bounded nonempty text")
        terms = tuple(_SEARCH_TERM.findall(query.casefold()))
        if not terms or len(terms) > MAX_PUBLISHED_SKILL_SEARCH_TERMS:
            raise ValueError("query has no searchable terms or exceeds its term bound")
        return terms, " ".join(terms)

    @staticmethod
    def _search_rank(
        terms: tuple[str, ...],
        normalized_query: str,
        skill: HarnessSkill,
        approved_tools: tuple[str, ...],
    ) -> int | None:
        normalized_name = " ".join(_SEARCH_TERM.findall(skill.skill_id.casefold()))
        if normalized_name == normalized_query:
            return 0
        if normalized_name.startswith(normalized_query):
            return 1
        name_terms = frozenset(_SEARCH_TERM.findall(skill.skill_id.casefold()))
        if all(term in name_terms for term in terms):
            return 2
        searchable = " ".join(
            (
                skill.skill_id,
                skill.description,
                *skill.allowed_roles,
                *skill.required_authorities,
                *approved_tools,
            )
        ).casefold()
        if all(term in searchable for term in terms):
            return 3
        return None

    def _publication_header(self, row):
        """Validate immutable publication metadata without reading package content."""
        skill_encoded = bytes(row["skill_json"])
        review_encoded = bytes(row["review_json"])
        if hashlib.sha256(skill_encoded).hexdigest() != row["skill_sha256"]:
            raise AgentSkillPackageError("stored published skill hash mismatch")
        if hashlib.sha256(review_encoded).hexdigest() != row["review_sha256"]:
            raise AgentSkillPackageError("stored publication review hash mismatch")
        review = SkillPublicationReview.from_dict(
            loads_bounded_json(review_encoded, max_bytes=MAX_SKILL_PACKAGE_BYTES)
        )
        skill = self._decode_skill(
            loads_bounded_json(skill_encoded, max_bytes=MAX_SKILL_PACKAGE_BYTES)
        )
        package_id = str(row["package_id"])
        learned_artifact_id = str(row["learned_artifact_id"])
        skill_name = str(row["skill_name"])
        if (
            not review.approved
            or review.package_id != package_id
            or review.learned_artifact_id != learned_artifact_id
            or skill.skill_id != skill_name
        ):
            raise AgentSkillPackageError("stored publication linkage is invalid")
        return review, skill, package_id, learned_artifact_id, skill_name

    def _verified_publication(
        self,
        row: sqlite3.Row,
        *,
        expected_active_artifact_id: str | None = None,
    ) -> _VerifiedSkillPublication | None:
        review, skill, package_id, learned_artifact_id, skill_name = self._publication_header(row)
        active = self.learned_artifacts.resolve("skill", skill_name)
        if active is None or active.artifact_id != learned_artifact_id:
            return None
        if (
            expected_active_artifact_id is not None
            and learned_artifact_id != expected_active_artifact_id
        ):
            return None
        package = self.load(package_id)
        if package.skill_name != skill_name:
            raise AgentSkillPackageError("published package skill name differs")
        if review.reviewer_id == package.importer_id:
            raise AgentSkillPackageError("skill importer approved its own publication")
        if not set(review.approved_tools) <= set(package.requested_tools):
            raise AgentSkillPackageError("published tools exceed package requests")
        expected_skill = HarnessSkill(
            package.skill_name,
            f"sha256-{package.package_manifest_sha256[:12]}",
            package.description,
            package.instructions,
            review.allowed_roles,
            review.required_authorities,
            (),
            True,
            True,
        )
        if skill != expected_skill:
            raise AgentSkillPackageError("published skill differs from immutable package")
        state = self.learned_artifacts.state(learned_artifact_id)
        if state.candidate.content_sha256 != hashlib.sha256(
            package.promotion_content()
        ).hexdigest():
            raise AgentSkillPackageError("active learned artifact differs from package")
        evaluation = self.learned_artifacts.evaluation_snapshot(learned_artifact_id)
        gate = evaluation["gate"]
        outcome = evaluation["outcome"]
        self.learned_artifacts.require_skill_replay_evidence(
            review.learned_artifact_id, gate, evaluation["regression"])
        if (
            gate.get("artifact_type") != "skill"
            or gate.get("reviewer_id") != review.reviewer_id
            or outcome.get("passed") is not True
        ):
            raise AgentSkillPackageError("publication review differs from H5 evidence")
        return _VerifiedSkillPublication(package, review, skill)

    def _package_record(self, row):
        if row is None or row["package_json"] is None:
            raise AgentSkillPackageError("Stored skill package is unavailable")
        encoded = bytes(row["package_json"])
        if hashlib.sha256(encoded).hexdigest() != row["package_sha256"]:
            raise AgentSkillPackageError("Stored skill package record hash mismatch")
        package = AgentSkillPackageAuthority._decode_package(encoded)
        if package.package_id != row["package_id"]:
            raise AgentSkillPackageError("Stored skill package identity differs")
        suffix = ["ecosystem", "skills", "packages", "sha256", package.package_manifest_sha256]
        if package.immutable_root.replace("\\", "/").split("/")[-5:] != suffix:
            raise AgentSkillPackageError("Skill package path escaped its content store")
        return replace(package, immutable_root=str(self.content_root / package.package_manifest_sha256))

    def load(self, package_id: str) -> ImportedAgentSkillPackage:
        package_id = _identifier(package_id, "package_id")
        connection = self._connect()
        try:
            if connection.execute("SELECT 1 FROM skill_candidate_deletions WHERE package_id=?",
                                  (package_id,)).fetchone() is not None:
                raise AgentSkillPackageError("Candidate was explicitly deleted")
            row = connection.execute(
                "SELECT package_id,package_sha256,package_json FROM skill_packages WHERE package_id=?",
                (package_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(package_id)
        package = self._package_record(row)
        self._verify_package(package)
        return package

    def _safe_source(self, package_path: str | Path, allowed_root: str | Path) -> Path:
        declared_root = Path(allowed_root)
        root_metadata = declared_root.lstat()
        if stat.S_ISLNK(root_metadata.st_mode) or _is_reparse(root_metadata):
            raise AgentSkillPackageError("approved import root cannot be a link")
        root = declared_root.resolve(strict=True)
        candidate = Path(package_path)
        if not candidate.is_absolute():
            candidate = root / candidate
        lexical = Path(os.path.abspath(os.path.normpath(os.fspath(candidate))))
        try:
            relative = lexical.relative_to(root)
        except ValueError as error:
            raise AgentSkillPackageError("skill package is outside approved root") from error
        current = root
        try:
            for component in relative.parts:
                current = current / component
                metadata = current.lstat()
                if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
                    raise AgentSkillPackageError(
                        "skill package path contains a link or reparse point"
                    )
        except OSError as error:
            raise AgentSkillPackageError("skill package path is inaccessible") from error
        if not lexical.is_dir():
            raise AgentSkillPackageError("skill package must be a directory")
        return lexical

    def _read_source(
        self, source: Path
    ) -> tuple[tuple[SkillPackageFile, ...], dict[str, bytes]]:
        files: list[SkillPackageFile] = []
        payloads: dict[str, bytes] = {}
        total = 0
        for path in sorted(source.rglob("*"), key=lambda item: item.as_posix()):
            metadata = path.lstat()
            if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
                raise AgentSkillPackageError(
                    "skill package contains a link or reparse point"
                )
            if path.is_dir():
                continue
            if not path.is_file():
                raise AgentSkillPackageError("skill package contains a special file")
            relative = _safe_relative_path(path.relative_to(source).as_posix())
            name = path.name.casefold()
            if name in _SECRET_FILENAMES or path.suffix.casefold() in _SECRET_SUFFIXES:
                raise AgentSkillPackageError("skill package contains a secret-shaped file")
            if metadata.st_size < 1 or metadata.st_size > MAX_SKILL_PACKAGE_FILE_BYTES:
                raise AgentSkillPackageError("skill package file is outside its byte bound")
            payload = _read_bounded_file(path, MAX_SKILL_PACKAGE_FILE_BYTES)
            if len(payload) != metadata.st_size or len(payload) > MAX_SKILL_PACKAGE_FILE_BYTES:
                raise AgentSkillPackageError("skill package file changed or exceeded its bound")
            total += len(payload)
            if total > MAX_SKILL_PACKAGE_BYTES:
                raise AgentSkillPackageError("skill package exceeds its total byte bound")
            payloads[relative] = payload
            files.append(
                SkillPackageFile(relative, len(payload), hashlib.sha256(payload).hexdigest())
            )
            if len(files) > MAX_SKILL_PACKAGE_FILES:
                raise AgentSkillPackageError("skill package exceeds its file bound")
        if "SKILL.md" not in payloads:
            raise AgentSkillPackageError("skill package is missing SKILL.md")
        return tuple(files), payloads

    def _verify_package(self, package: ImportedAgentSkillPackage) -> None:
        root = Path(package.immutable_root)
        expected = self.content_root / package.package_manifest_sha256
        if root.resolve(strict=False) != expected.resolve(strict=False):
            raise AgentSkillPackageError("skill package path escaped its content store")
        if root.is_symlink() or not root.is_dir():
            raise AgentSkillPackageError("skill package content is missing or unsafe")
        observed: list[SkillPackageFile] = []
        for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
            metadata = path.lstat()
            if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
                raise AgentSkillPackageError("stored skill package contains a link")
            if path.is_dir():
                continue
            if not path.is_file():
                raise AgentSkillPackageError("stored skill package contains a special file")
            relative = _safe_relative_path(path.relative_to(root).as_posix())
            payload = _read_bounded_file(path, MAX_SKILL_PACKAGE_FILE_BYTES)
            observed.append(
                SkillPackageFile(relative, len(payload), hashlib.sha256(payload).hexdigest())
            )
        if tuple(observed) != package.files:
            raise AgentSkillPackageError("stored skill package manifest mismatch")
        manifest = hashlib.sha256(
            _canonical_json([item.as_dict() for item in observed])
        ).hexdigest()
        if manifest != package.package_manifest_sha256:
            raise AgentSkillPackageError("stored skill package hash mismatch")
        skill_path = root / "SKILL.md"
        skill_content = _read_bounded_file(skill_path, MAX_SKILL_INSTRUCTION_BYTES)
        parsed = _parse_skill_document(skill_content)
        if (
            parsed["skill_name"] != package.skill_name
            or parsed["description"] != package.description
            or parsed["instructions"] != package.instructions
            or parsed["license"] != package.license
            or parsed["compatibility"] != package.compatibility
            or parsed["metadata_json"] != package.metadata_json
            or parsed["requested_tools"] != package.requested_tools
            or hashlib.sha256(skill_content).hexdigest() != package.source_sha256
        ):
            raise AgentSkillPackageError("stored SKILL.md differs from package record")

    def _emit(
        self,
        event_type: str,
        message: str,
        package: ImportedAgentSkillPackage,
        outcome: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO",
            event_type=event_type,
            component="ecosystem.skill_packages",
            message=message,
            correlation={"package_id": package.package_id},
            details=details,
            outcome=outcome,
            durable=True,
        )

    @staticmethod
    def _decode_package(encoded: bytes) -> ImportedAgentSkillPackage:
        return ImportedAgentSkillPackage.from_dict(
            loads_bounded_json(encoded, max_bytes=MAX_SKILL_PACKAGE_BYTES)
        )

    @staticmethod
    def _decode_skill(value: Mapping[str, Any]) -> HarnessSkill:
        expected = {
            "skill_id",
            "version",
            "description",
            "instruction_sha256",
            "required_authorities",
            "instructions",
            "allowed_roles",
            "incompatible_skills",
            "qualified",
            "enabled",
        }
        if not isinstance(value, Mapping) or set(value) != expected:
            raise AgentSkillPackageError("stored published skill has incorrect fields")
        skill = HarnessSkill(
            value["skill_id"],
            value["version"],
            value["description"],
            value["instructions"],
            tuple(value["allowed_roles"]),
            tuple(value["required_authorities"]),
            tuple(value["incompatible_skills"]),
            value["qualified"],
            value["enabled"],
        )
        if value["instruction_sha256"] != skill.instruction_sha256:
            raise AgentSkillPackageError("stored published skill instruction hash mismatch")
        return skill


__all__ = [
    "AGENT_SKILL_PACKAGE_SCHEMA_VERSION",
    "MAX_SKILL_INSTRUCTION_BYTES",
    "MAX_SKILL_LINES",
    "MAX_SKILL_METADATA_BYTES",
    "MAX_SKILL_PACKAGE_BYTES",
    "MAX_SKILL_PACKAGE_FILE_BYTES",
    "MAX_SKILL_PACKAGE_FILES",
    "AgentSkillPackageAuthority",
    "AgentSkillPackageConflict",
    "AgentSkillPackageError",
    "ImportedAgentSkillPackage",
    "PublishedAgentSkill",
    "SkillPackageFile",
    "SkillPublicationReview",
]
