"""Deterministic, rollback-aware routing for active H5 skill publications."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from sysconfig import get_path
from typing import Any, Protocol

from .agent_skill_packages import PublishedAgentSkill
from .bounded_json import read_bounded_json
from .harness_routing import (
    HarnessPhaseRoute,
    HarnessRoleProfile,
    HarnessRoutingError,
    HarnessRoutingPolicy,
    HarnessSkill,
    default_harness_routing_policy,
)
from .model_provider import ModelRoute
from .operation_debug_log import OperationDebugLog


PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION = 1
MAX_PUBLISHED_SKILL_ROUTE_ASSIGNMENTS = 64
_SOURCE_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "published-skill-routes.json"
)
_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_PRINCIPAL = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


class PublishedSkillRoutingError(RuntimeError):
    """A reviewed active skill could not be routed without ambiguity."""


class PublishedSkillRouteConflict(PublishedSkillRoutingError):
    """An immutable route identity was reused with different content."""


class PublishedSkillRouteIntegrityError(PublishedSkillRoutingError):
    """Durable reviewed route state failed integrity verification."""


class PublishedSkillResolver(Protocol):
    def resolve_published(self, skill_name: str) -> HarnessSkill | None: ...

    def resolve_published_metadata(
        self, skill_name: str
    ) -> PublishedAgentSkill | None: ...


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a lowercase dotted identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _principal(value: Any, field: str) -> str:
    if not isinstance(value, str) or _PRINCIPAL.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded principal identifier")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > 256 * 1024:
        raise ValueError("published skill route record exceeds its byte bound")
    return encoded


def _decode_record(encoded: bytes, field: str) -> Mapping[str, Any]:
    try:
        value = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PublishedSkillRouteIntegrityError(
            f"stored {field} is not canonical JSON"
        ) from exc
    if not isinstance(value, Mapping) or _canonical_json(value) != encoded:
        raise PublishedSkillRouteIntegrityError(
            f"stored {field} is not canonical JSON"
        )
    return value


def _identifiers(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be an array")
    result = tuple(sorted(_identifier(item, field) for item in value))
    if len(result) > 128 or len(result) != len(set(result)):
        raise ValueError(f"{field} is oversized or duplicated")
    return result


@dataclass(frozen=True)
class PublishedSkillRouteAssignment:
    assignment_id: str
    phase: str
    role_id: str
    skill_id: str
    package_manifest_sha256: str
    approved_tool_ids: tuple[str, ...]
    review_evidence_sha256: str

    def __post_init__(self) -> None:
        for field in ("assignment_id", "phase", "role_id", "skill_id"):
            object.__setattr__(
                self, field, _identifier(getattr(self, field), field)
            )
        object.__setattr__(
            self,
            "package_manifest_sha256",
            _sha256(self.package_manifest_sha256, "package_manifest_sha256"),
        )
        object.__setattr__(
            self,
            "approved_tool_ids",
            _identifiers(self.approved_tool_ids, "approved_tool_ids"),
        )
        object.__setattr__(
            self,
            "review_evidence_sha256",
            _sha256(self.review_evidence_sha256, "review_evidence_sha256"),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "assignment_id": self.assignment_id,
            "phase": self.phase,
            "role_id": self.role_id,
            "skill_id": self.skill_id,
            "package_manifest_sha256": self.package_manifest_sha256,
            "approved_tool_ids": list(self.approved_tool_ids),
            "review_evidence_sha256": self.review_evidence_sha256,
        }


@dataclass(frozen=True)
class PublishedSkillRouteManifest:
    schema_version: int
    manifest_id: str
    assignments: tuple[PublishedSkillRouteAssignment, ...]

    def __post_init__(self) -> None:
        if self.schema_version != PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION:
            raise ValueError("published skill route schema version is unsupported")
        object.__setattr__(self, "manifest_id", _identifier(self.manifest_id, "manifest_id"))
        assignments = tuple(self.assignments)
        if len(assignments) > MAX_PUBLISHED_SKILL_ROUTE_ASSIGNMENTS or any(
            not isinstance(item, PublishedSkillRouteAssignment)
            for item in assignments
        ):
            raise ValueError("published skill route assignments are invalid")
        keys = {
            "assignment_id": [item.assignment_id for item in assignments],
            "phase": [item.phase for item in assignments],
        }
        if any(len(values) != len(set(values)) for values in keys.values()):
            raise ValueError("published skill route assignments must be unique")
        object.__setattr__(
            self,
            "assignments",
            tuple(sorted(assignments, key=lambda item: item.assignment_id)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "manifest_id": self.manifest_id,
            "assignments": [item.as_dict() for item in self.assignments],
        }

    @property
    def sha256(self) -> str:
        return hashlib.sha256(
            json.dumps(
                self.as_dict(),
                ensure_ascii=True,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()


def _config_path() -> Path:
    candidates = (
        _SOURCE_CONFIG,
        Path(get_path("data"))
        / "agent_rocko_config/product/published-skill-routes.json",
        Path("/usr/local/share/agent-rocko/source/config/product/published-skill-routes.json"),
    )
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return _SOURCE_CONFIG


def load_published_skill_route_manifest(
    path: str | Path | None = None,
) -> PublishedSkillRouteManifest:
    selected = _config_path() if path is None else Path(path).resolve(strict=True)
    if selected.is_symlink() or not selected.is_file():
        raise PublishedSkillRoutingError("published skill route manifest must be a real file")
    value = read_bounded_json(selected, max_bytes=256 * 1024)
    if not isinstance(value, Mapping) or set(value) != {
        "schema_version",
        "manifest_id",
        "assignments",
    }:
        raise PublishedSkillRoutingError("published skill route manifest fields differ")
    rows = value["assignments"]
    if isinstance(rows, (str, bytes, bytearray)) or not isinstance(rows, Sequence):
        raise PublishedSkillRoutingError("published skill assignments must be an array")
    expected = {
        "assignment_id",
        "phase",
        "role_id",
        "skill_id",
        "package_manifest_sha256",
        "approved_tool_ids",
        "review_evidence_sha256",
    }
    assignments = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != expected:
            raise PublishedSkillRoutingError("published skill assignment fields differ")
        raw_tools = row["approved_tool_ids"]
        if isinstance(raw_tools, (str, bytes, bytearray)) or not isinstance(raw_tools, Sequence):
            raise PublishedSkillRoutingError("approved_tool_ids must be an array")
        assignments.append(
            PublishedSkillRouteAssignment(
                assignment_id=row["assignment_id"],
                phase=row["phase"],
                role_id=row["role_id"],
                skill_id=row["skill_id"],
                package_manifest_sha256=row["package_manifest_sha256"],
                approved_tool_ids=tuple(raw_tools),
                review_evidence_sha256=row["review_evidence_sha256"],
            )
        )
    return PublishedSkillRouteManifest(
        value["schema_version"], value["manifest_id"], tuple(assignments)
    )


def _resolve_assignment(
    assignment: PublishedSkillRouteAssignment,
    resolver: PublishedSkillResolver,
) -> tuple[HarnessSkill, PublishedAgentSkill]:
    skill = resolver.resolve_published(assignment.skill_id)
    metadata = resolver.resolve_published_metadata(assignment.skill_id)
    if skill is None or metadata is None:
        raise PublishedSkillRoutingError(
            f"published skill is not active: {assignment.skill_id}"
        )
    if (
        skill.skill_id != assignment.skill_id
        or metadata.skill_id != assignment.skill_id
        or metadata.version != skill.version
        or metadata.instruction_sha256 != skill.instruction_sha256
        or metadata.package_manifest_sha256 != assignment.package_manifest_sha256
        or tuple(metadata.approved_tools) != assignment.approved_tool_ids
    ):
        raise PublishedSkillRoutingError(
            f"published skill receipt differs: {assignment.skill_id}"
        )
    if assignment.approved_tool_ids:
        raise PublishedSkillRoutingError(
            "tool-bearing published skills require a separately qualified mediated-tool binding"
        )
    if assignment.review_evidence_sha256 not in metadata.evidence_sha256:
        raise PublishedSkillRoutingError(
            f"route review evidence is absent: {assignment.assignment_id}"
        )
    return skill, metadata


class ActivePublishedSkillRoutingPolicy(HarnessRoutingPolicy):
    """Immutable policy snapshot that rechecks publication activity per bind."""

    def __init__(
        self,
        policy_id: str,
        version: str,
        roles: tuple[HarnessRoleProfile, ...],
        skills: tuple[HarnessSkill, ...],
        phase_routes: tuple[HarnessPhaseRoute, ...],
        *,
        assignments: tuple[PublishedSkillRouteAssignment, ...],
        resolver: PublishedSkillResolver,
    ) -> None:
        super().__init__(policy_id, version, roles, skills, phase_routes)
        object.__setattr__(self, "_published_assignments", assignments)
        object.__setattr__(self, "_published_resolver", resolver)

    def bind(
        self,
        phase: str,
        route: ModelRoute,
        *,
        core_system_prompt: str,
    ):
        for assignment in self._published_assignments:
            if assignment.phase != phase:
                continue
            skill, metadata = _resolve_assignment(
                assignment, self._published_resolver
            )
            if (
                skill != self.skill_map.get(assignment.skill_id)
                or assignment.role_id not in metadata.allowed_roles
            ):
                raise HarnessRoutingError(
                    "active published skill differs from the bound routing snapshot"
                )
        return super().bind(phase, route, core_system_prompt=core_system_prompt)


def compose_published_skill_routing_policy(
    base_policy: HarnessRoutingPolicy,
    manifest: PublishedSkillRouteManifest,
    resolver: PublishedSkillResolver,
) -> HarnessRoutingPolicy:
    """Add only explicit, prompt-only active publications as new phases."""

    if not isinstance(base_policy, HarnessRoutingPolicy):
        raise TypeError("base_policy must be a HarnessRoutingPolicy")
    if not isinstance(manifest, PublishedSkillRouteManifest):
        raise TypeError("manifest must be a PublishedSkillRouteManifest")
    if not manifest.assignments:
        return base_policy
    roles = dict(base_policy.role_map)
    skills = dict(base_policy.skill_map)
    routes = dict(base_policy.phase_map)
    for assignment in manifest.assignments:
        if assignment.phase in routes:
            raise PublishedSkillRoutingError(
                f"published skill route cannot replace phase: {assignment.phase}"
            )
        role = roles.get(assignment.role_id)
        if role is None:
            raise PublishedSkillRoutingError(
                f"published skill route role is unknown: {assignment.role_id}"
            )
        skill, metadata = _resolve_assignment(assignment, resolver)
        if assignment.role_id not in metadata.allowed_roles:
            raise PublishedSkillRoutingError(
                f"publication review does not allow role: {assignment.role_id}"
            )
        if not set(skill.required_authorities) <= set(role.authorities):
            raise PublishedSkillRoutingError(
                f"published skill exceeds role authority: {assignment.skill_id}"
            )
        existing = skills.get(skill.skill_id)
        if existing is not None and existing != skill:
            raise PublishedSkillRoutingError(
                f"published skill collides with first-party skill: {skill.skill_id}"
            )
        skills[skill.skill_id] = skill
        roles[role.role_id] = HarnessRoleProfile(
            role.role_id,
            role.version,
            role.instructions,
            role.authorities,
            tuple(sorted({*role.allowed_skills, skill.skill_id})),
        )
        routes[assignment.phase] = HarnessPhaseRoute(
            assignment.phase, assignment.role_id, (assignment.skill_id,)
        )
    policy_id = f"{base_policy.policy_id}.published"
    if len(policy_id) > 128:
        raise PublishedSkillRoutingError("composed routing policy ID is too long")
    version = f"{base_policy.version}+p{manifest.sha256[:8]}"
    return ActivePublishedSkillRoutingPolicy(
        policy_id,
        version,
        tuple(roles.values()),
        tuple(skills.values()),
        tuple(routes.values()),
        assignments=manifest.assignments,
        resolver=resolver,
    )


class PublishedSkillRouteAuthority:
    """Durable independent review for activating qualified prompt-only skills.

    The authority records route decisions; it never imports, qualifies, executes,
    or edits a skill.  A newly reviewed route becomes visible on the next harness
    start.  Rolling back the H5 artifact automatically removes the route from the
    effective startup manifest without deleting its audit history.
    """

    def __init__(
        self,
        state_root: str | Path,
        resolver: PublishedSkillResolver,
        *,
        base_policy: HarnessRoutingPolicy | None = None,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        self.root = Path(os.path.abspath(os.fspath(state_root))) / "harness"
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink() or not self.root.is_dir():
            raise PublishedSkillRoutingError(
                "published skill route state root must be a real directory"
            )
        self.database_path = self.root / "published-skill-routes.sqlite3"
        if self.database_path.exists() and (
            self.database_path.is_symlink() or not self.database_path.is_file()
        ):
            raise PublishedSkillRoutingError(
                "published skill route database must be a real file"
            )
        if not callable(getattr(resolver, "resolve_published", None)) or not callable(
            getattr(resolver, "resolve_published_metadata", None)
        ):
            raise TypeError("resolver must expose published skill resolution")
        if base_policy is not None and not isinstance(base_policy, HarnessRoutingPolicy):
            raise TypeError("base_policy must be a HarnessRoutingPolicy or null")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        self.resolver = resolver
        self.base_policy = base_policy or default_harness_routing_policy()
        self.operation_log = operation_log
        connection = self._connect()
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS route_drafts (
                    draft_id TEXT PRIMARY KEY,
                    draft_sha256 TEXT NOT NULL,
                    draft_json BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS route_reviews (
                    review_id TEXT PRIMARY KEY,
                    draft_id TEXT NOT NULL UNIQUE,
                    review_sha256 TEXT NOT NULL,
                    review_json BLOB NOT NULL,
                    FOREIGN KEY(draft_id) REFERENCES route_drafts(draft_id)
                );
                CREATE TABLE IF NOT EXISTS active_routes (
                    assignment_id TEXT PRIMARY KEY,
                    phase TEXT NOT NULL UNIQUE,
                    review_id TEXT NOT NULL,
                    assignment_sha256 TEXT NOT NULL,
                    assignment_json BLOB NOT NULL,
                    FOREIGN KEY(review_id) REFERENCES route_reviews(review_id)
                );
                """
            )
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _validated_assignment(
        self,
        value: Mapping[str, Any],
        *,
        require_active: bool = True,
    ) -> PublishedSkillRouteAssignment:
        expected = {
            "assignment_id",
            "phase",
            "role_id",
            "skill_id",
            "package_manifest_sha256",
            "approved_tool_ids",
            "review_evidence_sha256",
        }
        if not isinstance(value, Mapping) or set(value) != expected:
            raise PublishedSkillRouteIntegrityError(
                "stored published skill route assignment fields differ"
            )
        raw_tools = value["approved_tool_ids"]
        if isinstance(raw_tools, (str, bytes, bytearray)) or not isinstance(raw_tools, Sequence):
            raise PublishedSkillRouteIntegrityError(
                "stored published skill route approved_tool_ids must be an array"
            )
        assignment = PublishedSkillRouteAssignment(
            assignment_id=value["assignment_id"],
            phase=value["phase"],
            role_id=value["role_id"],
            skill_id=value["skill_id"],
            package_manifest_sha256=value["package_manifest_sha256"],
            approved_tool_ids=tuple(raw_tools),
            review_evidence_sha256=value["review_evidence_sha256"],
        )
        if require_active:
            compose_published_skill_routing_policy(
                self.base_policy,
                PublishedSkillRouteManifest(
                    PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
                    "agent-rocko.route-validation",
                    (assignment,),
                ),
                self.resolver,
            )
        return assignment

    def prepare(
        self,
        *,
        draft_id: str,
        assignment_id: str,
        phase: str,
        role_id: str,
        skill_id: str,
        review_evidence_sha256: str,
        created_by: str,
        created_at_ns: int | None = None,
    ) -> Mapping[str, Any]:
        draft_id = _identifier(draft_id, "draft_id")
        assignment_id = _identifier(assignment_id, "assignment_id")
        phase = _identifier(phase, "phase")
        if not phase.startswith("operation.") or not phase.endswith(".worker"):
            raise ValueError("published skill phase must be operation.<name>.worker")
        role_id = _identifier(role_id, "role_id")
        skill_id = _identifier(skill_id, "skill_id")
        evidence = _sha256(review_evidence_sha256, "review_evidence_sha256")
        created_by = _principal(created_by, "created_by")
        connection = self._connect()
        try:
            existing = connection.execute(
                "SELECT draft_sha256,draft_json FROM route_drafts WHERE draft_id=?",
                (draft_id,),
            ).fetchone()
        finally:
            connection.close()
        if existing is not None:
            stored_encoded = bytes(existing["draft_json"])
            if (
                hashlib.sha256(stored_encoded).hexdigest()
                != existing["draft_sha256"]
            ):
                raise PublishedSkillRouteIntegrityError(
                    "published skill route draft hash mismatch"
                )
            stored = _decode_record(stored_encoded, "published skill route draft")
            stored_assignment = stored.get("assignment")
            if (
                not isinstance(stored_assignment, Mapping)
                or stored.get("draft_id") != draft_id
                or stored.get("created_by") != created_by
                or stored_assignment.get("assignment_id") != assignment_id
                or stored_assignment.get("phase") != phase
                or stored_assignment.get("role_id") != role_id
                or stored_assignment.get("skill_id") != skill_id
                or stored_assignment.get("review_evidence_sha256") != evidence
            ):
                raise PublishedSkillRouteConflict(
                    "published skill route draft collision"
                )
            return {
                **stored,
                "draft_sha256": existing["draft_sha256"],
                "replayed": True,
            }
        created_at_ns = _positive(
            max(time.time_ns(), 1) if created_at_ns is None else created_at_ns,
            "created_at_ns",
        )
        metadata = self.resolver.resolve_published_metadata(skill_id)
        if metadata is None:
            raise PublishedSkillRoutingError(f"published skill is not active: {skill_id}")
        if evidence not in metadata.evidence_sha256:
            raise PublishedSkillRoutingError(
                "route evidence is absent from the independent publication review"
            )
        assignment = PublishedSkillRouteAssignment(
            assignment_id,
            phase,
            role_id,
            skill_id,
            metadata.package_manifest_sha256,
            metadata.approved_tools,
            evidence,
        )
        self._validated_assignment(assignment.as_dict())
        draft = {
            "schema_version": PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
            "draft_id": draft_id,
            "assignment": assignment.as_dict(),
            "created_by": created_by,
            "created_at_ns": created_at_ns,
            "takes_effect": "next_harness_start_after_independent_approval",
        }
        encoded = _canonical_json(draft)
        digest = hashlib.sha256(encoded).hexdigest()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT draft_sha256,draft_json FROM route_drafts WHERE draft_id=?",
                (draft_id,),
            ).fetchone()
            if row is not None:
                stored_encoded = bytes(row["draft_json"])
                if hashlib.sha256(stored_encoded).hexdigest() != row["draft_sha256"]:
                    raise PublishedSkillRouteIntegrityError(
                        "published skill route draft hash mismatch"
                    )
                stored = _decode_record(
                    stored_encoded, "published skill route draft"
                )
                if (
                    stored.get("draft_id") != draft_id
                    or stored.get("assignment") != assignment.as_dict()
                    or stored.get("created_by") != created_by
                    or stored.get("takes_effect")
                    != "next_harness_start_after_independent_approval"
                ):
                    raise PublishedSkillRouteConflict("published skill route draft collision")
                connection.commit()
                return {
                    **stored,
                    "draft_sha256": row["draft_sha256"],
                    "replayed": True,
                }
            connection.execute(
                "INSERT INTO route_drafts VALUES (?,?,?)", (draft_id, digest, encoded)
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._emit(
            "harness.skill_route.prepared",
            "Prepared one exact qualified-skill route for independent review.",
            {"draft_id": draft_id, "assignment_id": assignment_id},
            "prepared",
        )
        return {**draft, "draft_sha256": digest, "replayed": False}

    def review(
        self,
        draft_id: str,
        *,
        review_id: str,
        expected_draft_sha256: str,
        reviewed_by: str,
        approved: bool,
        reason: str,
        reviewed_at_ns: int | None = None,
    ) -> Mapping[str, Any]:
        draft_id = _identifier(draft_id, "draft_id")
        review_id = _identifier(review_id, "review_id")
        expected = _sha256(expected_draft_sha256, "expected_draft_sha256")
        reviewed_by = _principal(reviewed_by, "reviewed_by")
        if not isinstance(approved, bool):
            raise TypeError("approved must be boolean")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2048:
            raise ValueError("reason must be bounded nonempty text")
        reviewed_at_ns = _positive(
            max(time.time_ns(), 1) if reviewed_at_ns is None else reviewed_at_ns,
            "reviewed_at_ns",
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT draft_sha256,draft_json FROM route_drafts WHERE draft_id=?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise KeyError(draft_id)
            draft_encoded = bytes(row["draft_json"])
            if (
                row["draft_sha256"] != expected
                or hashlib.sha256(draft_encoded).hexdigest() != expected
            ):
                raise PublishedSkillRouteIntegrityError(
                    "published skill route draft hash differs"
                )
            draft = _decode_record(draft_encoded, "published skill route draft")
            if reviewed_by == draft.get("created_by"):
                raise PublishedSkillRoutingError(
                    "published skill route preparer cannot review the route"
                )
            assignment_value = draft.get("assignment")
            if not isinstance(assignment_value, Mapping):
                raise PublishedSkillRouteIntegrityError(
                    "published skill route draft has no assignment"
                )
            prior = connection.execute(
                "SELECT review_sha256,review_json FROM route_reviews WHERE review_id=?",
                (review_id,),
            ).fetchone()
            if prior is not None:
                prior_encoded = bytes(prior["review_json"])
                if (
                    hashlib.sha256(prior_encoded).hexdigest()
                    != prior["review_sha256"]
                ):
                    raise PublishedSkillRouteIntegrityError(
                        "published skill route review hash mismatch"
                    )
                stored_review = _decode_record(
                    prior_encoded, "published skill route review"
                )
                if (
                    stored_review.get("review_id") != review_id
                    or stored_review.get("draft_id") != draft_id
                    or stored_review.get("draft_sha256") != expected
                    or stored_review.get("reviewed_by") != reviewed_by
                    or stored_review.get("approved") is not approved
                    or stored_review.get("reason") != reason.strip()
                ):
                    raise PublishedSkillRouteConflict(
                        "published skill route review collision"
                    )
                active = connection.execute(
                    "SELECT 1 FROM active_routes WHERE review_id=?", (review_id,)
                ).fetchone()
                connection.commit()
                return {
                    **stored_review,
                    "review_sha256": prior["review_sha256"],
                    "route_activated": active is not None,
                    "takes_effect": "next_harness_start",
                    "replayed": True,
                }
            prior_for_draft = connection.execute(
                "SELECT review_id FROM route_reviews WHERE draft_id=?", (draft_id,)
            ).fetchone()
            if prior_for_draft is not None:
                raise PublishedSkillRouteConflict(
                    "published skill route draft already has a review"
                )
            assignment = self._validated_assignment(
                assignment_value, require_active=approved
            )
            review = {
                "schema_version": PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
                "review_id": review_id,
                "draft_id": draft_id,
                "draft_sha256": expected,
                "reviewed_by": reviewed_by,
                "approved": approved,
                "reason": reason.strip(),
                "reviewed_at_ns": reviewed_at_ns,
            }
            review_encoded = _canonical_json(review)
            review_digest = hashlib.sha256(review_encoded).hexdigest()
            if approved:
                static_assignments = load_published_skill_route_manifest().assignments
                if any(
                    assignment.assignment_id == static.assignment_id
                    or assignment.phase == static.phase
                    for static in static_assignments
                ):
                    raise PublishedSkillRouteConflict(
                        "published skill route conflicts with a configured static assignment"
                    )
                phase_owner = connection.execute(
                    "SELECT assignment_id FROM active_routes WHERE phase=?",
                    (assignment.phase,),
                ).fetchone()
                if (
                    phase_owner is not None
                    and phase_owner["assignment_id"] != assignment.assignment_id
                ):
                    raise PublishedSkillRouteConflict(
                        "published skill route phase already belongs to another assignment"
                    )
                assignment_owner = connection.execute(
                    "SELECT assignment_id FROM active_routes WHERE assignment_id=?",
                    (assignment.assignment_id,),
                ).fetchone()
                active_count = int(
                    connection.execute("SELECT COUNT(*) FROM active_routes").fetchone()[0]
                )
                if (
                    assignment_owner is None
                    and active_count >= MAX_PUBLISHED_SKILL_ROUTE_ASSIGNMENTS
                ):
                    raise PublishedSkillRoutingError(
                        "published skill route count reached its bound"
                    )
            connection.execute(
                "INSERT INTO route_reviews VALUES (?,?,?,?)",
                (review_id, draft_id, review_digest, review_encoded),
            )
            if approved:
                assignment_encoded = _canonical_json(assignment.as_dict())
                assignment_digest = hashlib.sha256(assignment_encoded).hexdigest()
                connection.execute(
                    "INSERT INTO active_routes VALUES (?,?,?,?,?) "
                    "ON CONFLICT(assignment_id) DO UPDATE SET "
                    "phase=excluded.phase,review_id=excluded.review_id,"
                    "assignment_sha256=excluded.assignment_sha256,"
                    "assignment_json=excluded.assignment_json",
                    (
                        assignment.assignment_id,
                        assignment.phase,
                        review_id,
                        assignment_digest,
                        assignment_encoded,
                    ),
                )
            connection.commit()
        except sqlite3.IntegrityError as exc:
            connection.rollback()
            raise PublishedSkillRouteConflict(
                "published skill route activation conflicts with durable state"
            ) from exc
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._emit(
            "harness.skill_route.reviewed",
            "Recorded an independent qualified-skill route review.",
            {
                "draft_id": draft_id,
                "review_id": review_id,
                "assignment_id": assignment.assignment_id,
            },
            "approved" if approved else "rejected",
        )
        return {
            **review,
            "review_sha256": review_digest,
            "route_activated": approved,
            "takes_effect": "next_harness_start",
            "replayed": False,
        }

    def effective_manifest(self) -> PublishedSkillRouteManifest:
        rows = self._verified_active_rows()
        static_assignments = load_published_skill_route_manifest().assignments if rows else ()
        static_ids = {assignment.assignment_id for assignment in static_assignments}
        static_phases = {assignment.phase for assignment in static_assignments}
        assignments: list[PublishedSkillRouteAssignment] = []
        for row in rows:
            if row["assignment_id"] in static_ids or row["phase"] in static_phases:
                continue
            value = _decode_record(
                bytes(row["assignment_json"]), "published skill route assignment"
            )
            skill_id = value.get("skill_id")
            metadata = (
                None
                if not isinstance(skill_id, str)
                else self.resolver.resolve_published_metadata(skill_id)
            )
            if metadata is None:
                continue
            if (
                value.get("package_manifest_sha256")
                != metadata.package_manifest_sha256
                or tuple(value.get("approved_tool_ids", ()))
                != metadata.approved_tools
                or value.get("review_evidence_sha256")
                not in metadata.evidence_sha256
            ):
                continue
            assignments.append(self._validated_assignment(value))
        return PublishedSkillRouteManifest(
            PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
            "agent-rocko.reviewed-published-skill-routes",
            tuple(assignments),
        )

    def catalog(self) -> Mapping[str, Any]:
        rows = self._verified_active_rows()
        effective = {
            item.assignment_id for item in self.effective_manifest().assignments
        }
        entries = []
        for row in rows:
            assignment = _decode_record(
                bytes(row["assignment_json"]), "published skill route assignment"
            )
            entries.append(
                {
                    "assignment": dict(assignment),
                    "assignment_sha256": row["assignment_sha256"],
                    "review_id": row["review_id"],
                    "effective": assignment["assignment_id"] in effective,
                    "takes_effect": "current_harness_if_present_at_start",
                }
            )
        return {
            "schema_version": PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
            "entries": entries,
            "recorded_route_count": len(entries),
            "effective_route_count": len(effective),
            "maximum_route_count": MAX_PUBLISHED_SKILL_ROUTE_ASSIGNMENTS,
            "generic_skill_execution_exposed": False,
        }

    def get_draft(self, draft_id: str) -> Mapping[str, Any]:
        draft_id = _identifier(draft_id, "draft_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT draft_sha256,draft_json FROM route_drafts WHERE draft_id=?",
                (draft_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise KeyError(draft_id)
        encoded = bytes(row["draft_json"])
        if hashlib.sha256(encoded).hexdigest() != row["draft_sha256"]:
            raise PublishedSkillRouteIntegrityError("published skill route draft hash mismatch")
        return {**_decode_record(encoded, "published skill route draft"), "draft_sha256": row["draft_sha256"]}

    def integrity_check(self) -> Mapping[str, Any]:
        connection = self._connect()
        try:
            quick = connection.execute("PRAGMA quick_check").fetchone()[0]
            counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in ("route_drafts", "route_reviews", "active_routes")
            }
            for table, hash_field, json_field in (
                ("route_drafts", "draft_sha256", "draft_json"),
                ("route_reviews", "review_sha256", "review_json"),
                ("active_routes", "assignment_sha256", "assignment_json"),
            ):
                for row in connection.execute(
                    f"SELECT {hash_field},{json_field} FROM {table}"
                ).fetchall():
                    encoded = bytes(row[json_field])
                    if hashlib.sha256(encoded).hexdigest() != row[hash_field]:
                        raise PublishedSkillRouteIntegrityError(
                            f"published skill route {table} hash mismatch"
                        )
                    _decode_record(encoded, table)
        finally:
            connection.close()
        if quick != "ok":
            raise PublishedSkillRouteIntegrityError(
                "published skill route database integrity check failed"
            )
        return {
            "schema_version": PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
            "status": "verified",
            "counts": counts,
        }

    def _verified_active_rows(self) -> tuple[sqlite3.Row, ...]:
        connection = self._connect()
        try:
            rows = tuple(
                connection.execute(
                    "SELECT a.assignment_id,a.phase,a.review_id,a.assignment_sha256,"
                    "a.assignment_json,r.draft_id,r.review_sha256,r.review_json,"
                    "d.draft_sha256,d.draft_json FROM active_routes a "
                    "JOIN route_reviews r ON r.review_id=a.review_id "
                    "JOIN route_drafts d ON d.draft_id=r.draft_id "
                    "ORDER BY a.assignment_id"
                ).fetchall()
            )
        finally:
            connection.close()
        if len(rows) > MAX_PUBLISHED_SKILL_ROUTE_ASSIGNMENTS:
            raise PublishedSkillRouteIntegrityError(
                "published skill route count exceeds its bound"
            )
        for row in rows:
            encoded = bytes(row["assignment_json"])
            if hashlib.sha256(encoded).hexdigest() != row["assignment_sha256"]:
                raise PublishedSkillRouteIntegrityError(
                    "published skill route assignment hash mismatch"
                )
            value = _decode_record(encoded, "published skill route assignment")
            review_encoded = bytes(row["review_json"])
            draft_encoded = bytes(row["draft_json"])
            if (
                hashlib.sha256(review_encoded).hexdigest() != row["review_sha256"]
                or hashlib.sha256(draft_encoded).hexdigest() != row["draft_sha256"]
            ):
                raise PublishedSkillRouteIntegrityError(
                    "published skill route review chain hash mismatch"
                )
            review = _decode_record(review_encoded, "published skill route review")
            draft = _decode_record(draft_encoded, "published skill route draft")
            if (
                value.get("assignment_id") != row["assignment_id"]
                or value.get("phase") != row["phase"]
                or review.get("review_id") != row["review_id"]
                or review.get("draft_id") != row["draft_id"]
                or review.get("draft_sha256") != row["draft_sha256"]
                or review.get("approved") is not True
                or draft.get("draft_id") != row["draft_id"]
                or draft.get("assignment") != value
            ):
                raise PublishedSkillRouteIntegrityError(
                    "published skill route identity linkage differs"
                )
        return rows

    def _emit(
        self,
        event_type: str,
        message: str,
        correlation: Mapping[str, Any],
        outcome: str,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO",
            event_type=event_type,
            component="harness.published_skill_routes",
            message=message,
            correlation=dict(correlation),
            details={"generic_skill_execution_exposed": False},
            outcome=outcome,
            durable=True,
        )


__all__ = [
    "ActivePublishedSkillRoutingPolicy",
    "MAX_PUBLISHED_SKILL_ROUTE_ASSIGNMENTS",
    "PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION",
    "PublishedSkillRouteAssignment",
    "PublishedSkillRouteAuthority",
    "PublishedSkillRouteConflict",
    "PublishedSkillRouteIntegrityError",
    "PublishedSkillRouteManifest",
    "PublishedSkillRoutingError",
    "compose_published_skill_routing_policy",
    "load_published_skill_route_manifest",
]
