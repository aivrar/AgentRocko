"""Mediated bridge from an approved model tool call to an H4 candidate tree."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .mediated_tool_contracts import (
    MEDIATED_TOOL_SCHEMA_VERSION,
    MediatedToolContext,
    MediatedToolDefinition,
)
from .self_build_workspace import (
    SELF_BUILD_SCHEMA_VERSION,
    SelfBuildCandidatePlan,
    SelfBuildFileChange,
    SelfBuildSbom,
    SelfBuildWorkspaceAssembler,
)
from .self_build_qualification import SelfBuildQualificationSpec


MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS = 32768
MAX_MEDIATED_SELF_BUILD_CHANGES = 8
MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_BYTES = 32 * 1024
# Coarse character upper bound retained for status/consumers; validation enforces UTF-8 bytes.
MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_CHARS = MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_BYTES
MAX_MEDIATED_SELF_BUILD_QUALIFICATION_CHECKS = 16
MAX_MEDIATED_SELF_BUILD_TEMPLATE_BYTES = 32 * 1024
_OPAQUE_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


def _opaque_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _OPAQUE_ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _ids(values: Sequence[str], field: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)):
        raise TypeError(f"{field} must be a sequence of identifiers")
    result = tuple(sorted(_opaque_id(item, field) for item in values))
    if not result or len(result) != len(set(result)):
        raise ValueError(f"{field} must be nonempty and unique")
    return result


def _optional_ids(values: Sequence[str], field: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)):
        raise TypeError(f"{field} must be a sequence of identifiers")
    result = tuple(sorted(_opaque_id(item, field) for item in values))
    if len(result) != len(set(result)):
        raise ValueError(f"{field} must be unique")
    return result


def mediated_self_build_definition() -> MediatedToolDefinition:
    """Return the exact model-visible contract for one isolated file change."""

    return MediatedToolDefinition(
        tool_id="repository.prepare_candidate_file",
        version="1.0.0",
        description=(
            "Prepare and seal one exact file change in an isolated H4 candidate tree. "
            "This never edits or promotes the running repository."
        ),
        category="repository",
        effect="workspace_write",
        required_authorities=(
            "repository.candidate.write",
            "repository.read",
            "tool.invoke",
        ),
        required_skill_ids=("repository.self-build",),
        argument_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Normalized repository-relative file path.",
                    "minLength": 1,
                    "maxLength": 4096,
                },
                "action": {
                    "type": "string",
                    "description": "Exact file change action.",
                    "enum": ["add", "replace", "delete"],
                },
                "expected_base_tree_sha256": {
                    "type": "string",
                    "description": "Reviewed H4 base-tree identity.",
                    "minLength": 64,
                    "maxLength": 64,
                },
                "expected_before_sha256": {
                    "type": "string",
                    "description": "Required prior file hash for replace or delete.",
                    "minLength": 64,
                    "maxLength": 64,
                },
                "expected_after_sha256": {
                    "type": "string",
                    "description": "Required UTF-8 content hash for add or replace.",
                    "minLength": 64,
                    "maxLength": 64,
                },
                "after_content": {
                    "type": "string",
                    "description": "Exact UTF-8 content for add or replace.",
                    "maxLength": MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS,
                },
            },
            "required": ["path", "action", "expected_base_tree_sha256"],
        },
        approval_required=True,
        max_result_bytes=32 * 1024,
    )


def mediated_self_build_plan_definition() -> MediatedToolDefinition:
    """Return the exact contract for one bounded multi-file candidate plan."""

    change_properties = {
        "path": {
            "type": "string",
            "description": "Normalized repository-relative file path.",
            "minLength": 1,
            "maxLength": 4096,
        },
        "action": {
            "type": "string",
            "description": "Exact file change action; patch applies sequential literal UTF-8 edits.",
            "enum": ["add", "replace", "delete", "patch"],
        },
        "expected_before_sha256": {
            "type": "string",
            "description": "Required prior file hash for replace, delete, or patch.",
            "minLength": 64,
            "maxLength": 64,
        },
        "expected_after_sha256": {
            "type": "string",
            "description": "Required UTF-8 content hash for add or replace; optional for patch, whose output hash is host-computed.",
            "minLength": 64,
            "maxLength": 64,
        },
        "after_content": {
            "type": "string",
            "description": "Exact UTF-8 content for add or replace only.",
            "maxLength": MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS,
        },
        "edits": {
            "type": "array",
            "description": "Required for patch only; sequential literal edits, each old value matching exactly once.",
            "minItems": 1,
            "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {
                    "old": {
                        "type": "string",
                        "description": "Exact nonempty text to replace once.",
                        "minLength": 1,
                        "maxLength": MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS,
                    },
                    "new": {
                        "type": "string",
                        "description": "Exact replacement text; empty removes the matched text.",
                        "maxLength": MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS,
                    },
                },
                "required": ["old", "new"],
                "additionalProperties": False,
            },
        },
    }
    qualification_properties = {
        "check_id": {
            "type": "string",
            "description": "Required reviewed qualification check identity.",
            "minLength": 1,
            "maxLength": 256,
        },
        "template_id": {
            "type": "string",
            "description": "Exact independently configured check template.",
            "minLength": 1,
            "maxLength": 256,
        },
        "depends_on_check_ids": {
            "type": "array",
            "description": "Required checks that must pass before this check.",
            "items": {
                "type": "string",
                "minLength": 1,
                "maxLength": 256,
            },
            "minItems": 0,
            "maxItems": MAX_MEDIATED_SELF_BUILD_QUALIFICATION_CHECKS,
        },
    }
    return MediatedToolDefinition(
        tool_id="repository.prepare_candidate_plan",
        version="1.1.0",
        description=(
            "Prepare and seal one bounded multi-file H4 candidate plus a bounded "
            "qualification plan selecting only independently configured templates. "
            "This never qualifies, reviews, or promotes the candidate."
        ),
        category="repository",
        effect="workspace_write",
        required_authorities=(
            "repository.candidate.write",
            "repository.read",
            "tool.invoke",
        ),
        required_skill_ids=("repository.self-build",),
        argument_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "expected_base_tree_sha256": {
                    "type": "string",
                    "description": "Reviewed H4 base-tree identity.",
                    "minLength": 64,
                    "maxLength": 64,
                },
                "changes": {
                    "type": "array",
                    "description": "Exact unique-path candidate changes.",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": change_properties,
                        "required": ["path", "action"],
                    },
                    "minItems": 1,
                    "maxItems": MAX_MEDIATED_SELF_BUILD_CHANGES,
                },
                "qualification_checks": {
                    "type": "array",
                    "description": (
                        "Exact required check/template selections and dependencies."
                    ),
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": qualification_properties,
                        "required": [
                            "check_id",
                            "template_id",
                            "depends_on_check_ids",
                        ],
                    },
                    "minItems": 1,
                    "maxItems": MAX_MEDIATED_SELF_BUILD_QUALIFICATION_CHECKS,
                },
            },
            "required": [
                "expected_base_tree_sha256",
                "changes",
                "qualification_checks",
            ],
        },
        approval_required=True,
        max_result_bytes=64 * 1024,
    )


def mediated_self_build_status_definition() -> MediatedToolDefinition:
    """Return the read-only contract exposing exact candidate preparation inputs."""

    return MediatedToolDefinition(
        tool_id="repository.self_build_status",
        version="1.0.0",
        description=(
            "Inspect the exact H4 base tree, source policy, dependency identity, and "
            "required qualification checks for an isolated candidate."
        ),
        category="repository",
        effect="read_only",
        required_authorities=("repository.read", "tool.invoke"),
        required_skill_ids=("repository.self-build",),
        argument_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {},
            "required": [],
        },
        approval_required=False,
        max_result_bytes=32 * 1024,
    )


@dataclass(frozen=True)
class MediatedSelfBuildCandidatePreparer:
    """Create one sealed candidate only after mediation grants exact approval."""

    assembler: SelfBuildWorkspaceAssembler
    proposer_capsule_id: str
    base_build_id: str
    gap_assessment_sha256: str
    sbom: SelfBuildSbom
    required_check_ids: tuple[str, ...]
    qualification_templates: Mapping[str, SelfBuildQualificationSpec] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        if not isinstance(self.assembler, SelfBuildWorkspaceAssembler):
            raise TypeError("assembler must be a SelfBuildWorkspaceAssembler")
        _opaque_id(self.proposer_capsule_id, "proposer_capsule_id")
        _opaque_id(self.base_build_id, "base_build_id")
        _sha256(self.gap_assessment_sha256, "gap_assessment_sha256")
        if not isinstance(self.sbom, SelfBuildSbom):
            raise TypeError("sbom must be a SelfBuildSbom")
        object.__setattr__(
            self,
            "required_check_ids",
            _ids(self.required_check_ids, "required_check_id"),
        )
        if not isinstance(self.qualification_templates, Mapping):
            raise TypeError("qualification_templates must be a mapping")
        templates: dict[str, SelfBuildQualificationSpec] = {}
        for template_id, spec in sorted(self.qualification_templates.items()):
            template_id = _opaque_id(template_id, "qualification_template_id")
            if not isinstance(spec, SelfBuildQualificationSpec):
                raise TypeError("qualification template contains an invalid spec")
            templates[template_id] = spec
        if templates and {
            spec.check_id for spec in templates.values()
        } != set(self.required_check_ids):
            raise ValueError(
                "qualification templates must cover exactly the required checks"
            )
        encoded_templates = json.dumps(
            {
                template_id: spec.as_dict()
                for template_id, spec in templates.items()
            },
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded_templates) > MAX_MEDIATED_SELF_BUILD_TEMPLATE_BYTES:
            raise ValueError("qualification templates exceed their encoded byte bound")
        object.__setattr__(
            self,
            "qualification_templates",
            MappingProxyType(templates),
        )

    @staticmethod
    def _content(arguments: Mapping[str, Any], action: str) -> tuple[bytes, str | None]:
        present = "after_content" in arguments
        expected_present = "expected_after_sha256" in arguments
        if action == "delete":
            if present or expected_present:
                raise ValueError("delete cannot include after content or hash")
            return b"", None
        if not present or not expected_present:
            raise ValueError("add and replace require exact after content and hash")
        after_content = arguments["after_content"]
        if not isinstance(after_content, str):
            raise TypeError("after_content must be a string")
        if len(after_content) > MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS:
            raise ValueError("after_content exceeds its character bound")
        content = after_content.encode("utf-8")
        if len(content) > MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_BYTES:
            raise ValueError("after_content exceeds its UTF-8 byte bound")
        expected = _sha256(arguments["expected_after_sha256"], "expected_after_sha256")
        observed = hashlib.sha256(content).hexdigest()
        if observed != expected:
            raise ValueError("after content differs from expected_after_sha256")
        return content, observed

    @staticmethod
    def _before(arguments: Mapping[str, Any], action: str) -> str | None:
        present = "expected_before_sha256" in arguments
        if action == "add":
            if present:
                raise ValueError("add cannot include expected_before_sha256")
            return None
        if not present:
            raise ValueError("replace and delete require expected_before_sha256")
        return _sha256(arguments["expected_before_sha256"], "expected_before_sha256")

    def __call__(
        self,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        workspace = context.workspace_root.resolve(strict=True)
        repository = self.assembler.repository_root.resolve(strict=True)
        if workspace != repository:
            raise ValueError("mediated workspace differs from the H4 repository root")

        action = arguments["action"]
        if not isinstance(action, str):
            raise TypeError("action must be a string")
        before_sha256 = self._before(arguments, action)
        content, after_sha256 = self._content(arguments, action)
        expected_base = _sha256(
            arguments["expected_base_tree_sha256"],
            "expected_base_tree_sha256",
        )
        observed_base = self.assembler.inspect_base()
        if observed_base.tree_sha256 != expected_base:
            raise ValueError("reviewed H4 base tree changed before candidate preparation")

        path = arguments["path"]
        change = SelfBuildFileChange(
            action,
            path,
            before_sha256,
            after_sha256,
            0 if action == "delete" else len(content),
        )
        identity_material = json.dumps(
            {
                "invocation_id": context.invocation_id,
                "operation_id": context.operation_id,
                "base_tree_sha256": expected_base,
                "change": change.as_dict(),
            },
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        candidate_id = "candidate-tool-" + hashlib.sha256(identity_material).hexdigest()[:32]
        plan = SelfBuildCandidatePlan(
            SELF_BUILD_SCHEMA_VERSION,
            candidate_id,
            context.operation_id,
            self.proposer_capsule_id,
            self.base_build_id,
            expected_base,
            self.assembler.policy.sha256(),
            self.gap_assessment_sha256,
            self.sbom.dependency_lock_sha256,
            (change,),
            self.required_check_ids,
            context.started_at_ns,
        )
        content_by_path = {} if action == "delete" else {path: content}
        build = self.assembler.assemble_and_seal(
            plan,
            content_by_path=content_by_path,
            sbom=self.sbom,
            sealed_at_ns=context.started_at_ns,
        )
        self.assembler.verify_build(build)
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "candidate_id": build.candidate_id,
            "build_id": build.build_id,
            "build_sha256": build.sha256(),
            "plan_sha256": build.plan_sha256,
            "base_tree_sha256": build.base_tree_sha256,
            "candidate_tree_sha256": build.tree.tree_sha256,
            "candidate_manifest_sha256": build.tree.manifest_sha256,
            "sbom_sha256": build.sbom_sha256,
            "dependency_lock_sha256": build.dependency_lock_sha256,
            "required_check_ids": list(build.required_check_ids),
            "file_count": build.tree.file_count,
            "total_bytes": build.tree.total_bytes,
            "change": change.as_dict(),
            "source_repository_unchanged": self.assembler.inspect_base() == observed_base,
            "promotion_performed": False,
        }

    @staticmethod
    def _rows(value: Any, field_name: str, maximum: int) -> tuple[Mapping[str, Any], ...]:
        if isinstance(value, (str, bytes, bytearray)) or not isinstance(
            value, Sequence
        ):
            raise TypeError(f"{field_name} must be an array")
        rows = tuple(value)
        if not 1 <= len(rows) <= maximum or any(
            not isinstance(row, Mapping) for row in rows
        ):
            raise ValueError(f"{field_name} count or value is invalid")
        return rows

    def _patched_content(self, row: Mapping[str, Any]) -> tuple[bytes, str, int]:
        if not isinstance(row, Mapping):
            raise TypeError("patch must be an object")
        required = {"path", "action", "expected_before_sha256", "edits"}
        if not required <= set(row) or not set(row) <= required | {
            "expected_after_sha256"
        }:
            raise ValueError("patch has an invalid shape")
        if not isinstance(row["action"], str) or row["action"] != "patch":
            raise ValueError("patch action must be patch")
        if not isinstance(row["path"], str):
            raise TypeError("patch path must be a string")
        before_sha256 = _sha256(
            row["expected_before_sha256"], "expected_before_sha256"
        )
        expected_after = (
            _sha256(row["expected_after_sha256"], "expected_after_sha256")
            if "expected_after_sha256" in row
            else None
        )
        edits: list[tuple[bytes, bytes]] = []
        total_bytes = 0
        for edit in self._rows(row["edits"], "edits", 8):
            if set(edit) != {"old", "new"}:
                raise ValueError("patch edit has an invalid shape")
            old, new = edit["old"], edit["new"]
            if not isinstance(old, str) or not isinstance(new, str):
                raise TypeError("patch old and new must be strings")
            if not 1 <= len(old) <= MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS:
                raise ValueError("patch old length is invalid")
            if len(new) > MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS:
                raise ValueError("patch new exceeds its bound")
            old_bytes = old.encode("utf-8")
            new_bytes = new.encode("utf-8")
            total_bytes += len(old_bytes) + len(new_bytes)
            if total_bytes > MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_BYTES:
                raise ValueError("combined patch content exceeds its bound")
            edits.append((old_bytes, new_bytes))
        content = self.assembler.read_source_file(
            row["path"], expected_sha256=before_sha256
        )
        content.decode("utf-8", errors="strict")
        limit = self.assembler.policy.max_file_bytes
        for old, new in edits:
            position = content.find(old)
            if position < 0 or content.find(old, position + 1) >= 0:
                raise ValueError("patch old must occur exactly once")
            if len(content) - len(old) + len(new) > limit:
                raise ValueError("patched content exceeds policy.max_file_bytes")
            content = content.replace(old, new, 1)
        digest = hashlib.sha256(content).hexdigest()
        if expected_after is not None and digest != expected_after:
            raise ValueError("patched content differs from expected_after_sha256")
        return content, digest, total_bytes

    def _changes(
        self,
        value: Any,
    ) -> tuple[tuple[SelfBuildFileChange, ...], dict[str, bytes]]:
        changes: list[SelfBuildFileChange] = []
        content_by_path: dict[str, bytes] = {}
        total_content_bytes = 0
        for row in self._rows(
            value,
            "changes",
            MAX_MEDIATED_SELF_BUILD_CHANGES,
        ):
            if not {"path", "action"} <= set(row) or not set(row) <= {
                "path",
                "action",
                "expected_before_sha256",
                "expected_after_sha256",
                "after_content",
                "edits",
            }:
                raise ValueError("change has an invalid shape")
            action = row["action"]
            if not isinstance(action, str):
                raise TypeError("change action must be a string")
            if action not in {"add", "replace", "delete", "patch"}:
                raise ValueError("change action is unsupported")
            if action == "patch":
                content, after_sha256, input_bytes = self._patched_content(row)
                before_sha256 = self._before(row, action)
                action = "replace"
            else:
                if "edits" in row:
                    raise ValueError("edits are only allowed for patch")
                before_sha256 = self._before(row, action)
                content, after_sha256 = self._content(row, action)
                input_bytes = 0 if action == "delete" else len(content)
            total_content_bytes += input_bytes
            if total_content_bytes > MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_BYTES:
                raise ValueError("combined input content exceeds its bound")
            path = row["path"]
            change = SelfBuildFileChange(
                action,
                path,
                before_sha256,
                after_sha256,
                0 if action == "delete" else len(content),
            )
            changes.append(change)
            if action != "delete":
                content_by_path[change.path] = content
        if len({item.path for item in changes}) != len(changes):
            raise ValueError("changes must target unique paths")
        return tuple(changes), content_by_path

    def _qualification_plan(self, value: Any) -> tuple[dict[str, Any], ...]:
        if not self.qualification_templates:
            raise ValueError("multi-file qualification templates are not configured")
        rows = self._rows(
            value,
            "qualification_checks",
            MAX_MEDIATED_SELF_BUILD_QUALIFICATION_CHECKS,
        )
        selected: dict[str, dict[str, Any]] = {}
        for row in rows:
            if set(row) != {"check_id", "template_id", "depends_on_check_ids"}:
                raise ValueError("qualification check has an invalid shape")
            check_id = _opaque_id(row["check_id"], "qualification_check_id")
            template_id = _opaque_id(
                row["template_id"], "qualification_template_id"
            )
            dependencies = _optional_ids(
                row["depends_on_check_ids"],
                "qualification_dependency_id",
            )
            if check_id in selected:
                raise ValueError("qualification check IDs must be unique")
            spec = self.qualification_templates.get(template_id)
            if spec is None or spec.check_id != check_id:
                raise ValueError(
                    "qualification check does not match an independent template"
                )
            if check_id in dependencies:
                raise ValueError("qualification check cannot depend on itself")
            selected[check_id] = {
                "check_id": check_id,
                "template_id": template_id,
                "depends_on_check_ids": list(dependencies),
                "spec": spec.as_dict(),
            }
        if set(selected) != set(self.required_check_ids):
            raise ValueError("qualification plan must cover every required check")
        for item in selected.values():
            if not set(item["depends_on_check_ids"]) <= set(selected):
                raise ValueError("qualification dependency is outside the plan")
        pending = {key: set(item["depends_on_check_ids"]) for key, item in selected.items()}
        completed: set[str] = set()
        while pending:
            ready = sorted(key for key, dependencies in pending.items() if dependencies <= completed)
            if not ready:
                raise ValueError("qualification dependencies contain a cycle")
            completed.update(ready)
            for key in ready:
                pending.pop(key)
        return tuple(selected[key] for key in sorted(selected))

    def prepare_plan(
        self,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Seal a bounded multi-file candidate and its inert check-template plan."""

        workspace = context.workspace_root.resolve(strict=True)
        repository = self.assembler.repository_root.resolve(strict=True)
        if workspace != repository:
            raise ValueError("mediated workspace differs from the H4 repository root")
        expected_base = _sha256(
            arguments["expected_base_tree_sha256"],
            "expected_base_tree_sha256",
        )
        observed_base = self.assembler.inspect_base()
        if observed_base.tree_sha256 != expected_base:
            raise ValueError("reviewed H4 base tree changed before candidate preparation")
        changes, content_by_path = self._changes(arguments["changes"])
        qualification_plan = self._qualification_plan(
            arguments["qualification_checks"]
        )
        qualification_plan_sha256 = hashlib.sha256(
            json.dumps(
                qualification_plan,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        candidate_id = self._candidate_id_for_validated_plan(
            context,
            expected_base=expected_base,
            changes=changes,
            qualification_plan_sha256=qualification_plan_sha256,
        )
        plan = SelfBuildCandidatePlan(
            SELF_BUILD_SCHEMA_VERSION,
            candidate_id,
            context.operation_id,
            self.proposer_capsule_id,
            self.base_build_id,
            expected_base,
            self.assembler.policy.sha256(),
            self.gap_assessment_sha256,
            self.sbom.dependency_lock_sha256,
            changes,
            self.required_check_ids,
            context.started_at_ns,
        )
        build = self.assembler.assemble_and_seal(
            plan,
            content_by_path=content_by_path,
            sbom=self.sbom,
            sealed_at_ns=context.started_at_ns,
        )
        self.assembler.verify_build(build)
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "candidate_id": build.candidate_id,
            "build_id": build.build_id,
            "build_sha256": build.sha256(),
            "plan_sha256": build.plan_sha256,
            "base_tree_sha256": build.base_tree_sha256,
            "candidate_tree_sha256": build.tree.tree_sha256,
            "candidate_manifest_sha256": build.tree.manifest_sha256,
            "sbom_sha256": build.sbom_sha256,
            "dependency_lock_sha256": build.dependency_lock_sha256,
            "required_check_ids": list(build.required_check_ids),
            "file_count": build.tree.file_count,
            "total_bytes": build.tree.total_bytes,
            "changes": [item.as_dict() for item in plan.changes],
            "change_count": len(plan.changes),
            "candidate_plan": plan.as_dict(),
            "qualification_plan": list(qualification_plan),
            "qualification_plan_sha256": qualification_plan_sha256,
            "source_repository_unchanged": self.assembler.inspect_base() == observed_base,
            "qualification_execution_performed": False,
            "review_performed": False,
            "promotion_performed": False,
        }

    def validate_plan_arguments(
        self, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """Validate a multi-file candidate request without assembling any bytes."""

        if not isinstance(arguments, Mapping):
            raise TypeError("candidate plan arguments must be an object")
        expected_base = _sha256(
            arguments["expected_base_tree_sha256"],
            "expected_base_tree_sha256",
        )
        observed_base = self.assembler.inspect_base()
        if observed_base.tree_sha256 != expected_base:
            raise ValueError("reviewed H4 base tree changed before candidate preparation")
        changes, _ = self._changes(arguments["changes"])
        # Reject stale or conflicting drafts before asking for approval or
        # copying a tree. Assembly still rechecks the actual copied bytes.
        target_paths = {change.path for change in changes}
        base_hashes = {path: digest for path, _size, digest in observed_base.files
                       if path in target_paths}
        base_dirs: set[str] = set()
        for path, _size, _digest in observed_base.files:
            prefix = path
            while "/" in prefix:
                prefix = prefix.rsplit("/", 1)[0]
                base_dirs.add(prefix)
        base_root = getattr(self.assembler, "repository_root", None)
        for change in changes:
            if change.action == "add" and (
                change.path in base_hashes
                or change.path in base_dirs
                or (base_root is not None and (base_root / change.path).exists())
            ):
                raise ValueError("add target already exists")
            if (change.action in {"replace", "delete"}
                    and base_hashes.get(change.path) != change.before_sha256):
                raise ValueError(f"candidate before hash differs: {change.path}")
            if (
                change.action == "add"
                and not self.assembler._change_is_in_source_scope(change.path)
            ):
                raise ValueError(
                    f"candidate change is outside declared source scope: {change.path}"
                )
        qualification_plan = self._qualification_plan(
            arguments["qualification_checks"]
        )
        return {
            "base_tree_sha256": expected_base,
            "change_count": len(changes),
            "changed_paths": [item.path for item in changes],
            "qualification_check_ids": [
                item["check_id"] for item in qualification_plan
            ],
            "effect_policy_sha256": self.assembler.policy.sha256(),
            "candidate_assembly_performed": False,
        }

    @staticmethod
    def _candidate_id_for_validated_plan(
        context: MediatedToolContext,
        *,
        expected_base: str,
        changes: tuple[SelfBuildFileChange, ...],
        qualification_plan_sha256: str,
    ) -> str:
        identity_material = json.dumps(
            {
                "invocation_id": context.invocation_id,
                "operation_id": context.operation_id,
                "base_tree_sha256": expected_base,
                "changes": [item.as_dict() for item in changes],
                "qualification_plan_sha256": qualification_plan_sha256,
            },
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return "candidate-plan-" + hashlib.sha256(identity_material).hexdigest()[:32]

    def candidate_id_for_plan(
        self,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> str:
        """Return the deterministic candidate ID without assembling a candidate."""

        self.validate_plan_arguments(arguments)
        changes, _ = self._changes(arguments["changes"])
        qualification_plan = self._qualification_plan(
            arguments["qualification_checks"]
        )
        qualification_plan_sha256 = hashlib.sha256(
            json.dumps(
                qualification_plan,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        return self._candidate_id_for_validated_plan(
            context,
            expected_base=arguments["expected_base_tree_sha256"],
            changes=changes,
            qualification_plan_sha256=qualification_plan_sha256,
        )

    def status(
        self,
        context: MediatedToolContext,
        _arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Expose exact reviewed identities without preparing or changing a candidate."""

        workspace = context.workspace_root.resolve(strict=True)
        repository = self.assembler.repository_root.resolve(strict=True)
        if workspace != repository:
            raise ValueError("mediated workspace differs from the H4 repository root")
        base = self.assembler.inspect_base()
        return {
            "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
            "base_build_id": self.base_build_id,
            "base_tree_sha256": base.tree_sha256,
            "base_manifest_sha256": base.manifest_sha256,
            "base_file_count": base.file_count,
            "base_total_bytes": base.total_bytes,
            "effect_policy_sha256": self.assembler.policy.sha256(),
            "source_paths": list(self.assembler.policy.source_paths),
            "allowed_effects": list(self.assembler.policy.allowed_effects),
            "network_allowed": self.assembler.policy.network_allowed,
            "gap_assessment_sha256": self.gap_assessment_sha256,
            "dependency_lock_sha256": self.sbom.dependency_lock_sha256,
            "sbom_sha256": self.sbom.sha256(),
            "required_check_ids": list(self.required_check_ids),
            "qualification_templates": [
                {
                    "template_id": template_id,
                    "check_id": spec.check_id,
                    "executor_id": spec.executor_id,
                    "executable_id": spec.executable_id,
                    "cwd_relative": spec.cwd_relative,
                    "timeout_seconds": float(spec.timeout_seconds),
                }
                for template_id, spec in self.qualification_templates.items()
            ],
            "max_after_content_chars": MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS,
            "max_changes": MAX_MEDIATED_SELF_BUILD_CHANGES,
            "max_total_after_content_chars": MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_CHARS,
            "max_total_input_bytes": MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_BYTES,
            "max_qualification_checks": MAX_MEDIATED_SELF_BUILD_QUALIFICATION_CHECKS,
            "multi_file_plan_available": bool(self.qualification_templates),
            "candidate_only": True,
            "qualification_required": True,
            "promotion_requires_guardian": True,
        }


__all__ = [
    "MAX_MEDIATED_SELF_BUILD_CHANGES",
    "MAX_MEDIATED_SELF_BUILD_CONTENT_CHARS",
    "MAX_MEDIATED_SELF_BUILD_QUALIFICATION_CHECKS",
    "MAX_MEDIATED_SELF_BUILD_TEMPLATE_BYTES",
    "MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_BYTES",
    "MAX_MEDIATED_SELF_BUILD_TOTAL_CONTENT_CHARS",
    "MediatedSelfBuildCandidatePreparer",
    "mediated_self_build_definition",
    "mediated_self_build_plan_definition",
    "mediated_self_build_status_definition",
]
