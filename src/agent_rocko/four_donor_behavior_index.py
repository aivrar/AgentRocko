"""Hash-bound semantic decisions for every named behavior from four donors.

The index delegates TQ's 349 exact records to its validated disposition
ledger and itemizes the remaining TTS, Omni, and authoritative Linux VME
behavioral scope.  This module exposes metadata only.  It does not import or
execute donor code, activate donor prompts, add aliases, assemble skills, or
change production routing.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import read_bounded_json
from .donor_feature_dispositions import DonorFeatureDispositionLedger
from .donor_source_archive import DonorSourceArchive
from .harness_behavior_dispositions import HarnessBehaviorDispositionLedger


FOUR_DONOR_BEHAVIOR_INDEX_SCHEMA_VERSION = 1
MAX_FOUR_DONOR_BEHAVIOR_INDEX_BYTES = 512 * 1024
MAX_FOUR_DONOR_BEHAVIOR_INDEX_PAGE = 128
MAX_FOUR_DONOR_BEHAVIOR_INDEX_QUERY_BYTES = 512
_INDEX_PATH = "config/product/four-donor-behavior-dispositions.json"
_TQ_LEDGER_PATH = (
    "config/product/harness-library/full-behavior-semantic-dispositions.json"
)
_ARCHIVE_MANIFEST_PATH = "config/product/donor-source/source-manifests.json"
_FEATURE_MANIFEST_PATH = "config/product/donor-source/feature-dispositions.json"
_APPLICATION_CATALOG_PATH = "config/product/application-services.json"
_VME_TOOL_SOURCE_PATH = "bridge_orchestrator_tools.py"
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}\Z")
_DONORS = ("omni", "tts", "vme-linux")
_KINDS = ("chat_behavior", "orchestrator_tool", "role_prompt", "skill_package")
_ALL_KINDS = (
    "chat_behavior",
    "curated_skill",
    "maintained_skill",
    "orchestrator_tool",
    "profile",
    "role_prompt",
    "skill_package",
    "tool",
)
_DISPOSITIONS = ("adapt", "optional", "reject", "retire", "unify")
_STATES = (
    "composed",
    "conditionally_composed",
    "implementation_only",
    "intentionally_rejected",
    "intentionally_retired",
    "missing",
    "partial",
)
_QUALIFICATIONS = (
    "adaptation_required",
    "conditionally_qualified",
    "implementation_present_uncomposed",
    "intentional_decision",
    "production_qualified",
)
_QUALIFICATION_BY_STATE = MappingProxyType(
    {
        "composed": "production_qualified",
        "conditionally_composed": "conditionally_qualified",
        "implementation_only": "implementation_present_uncomposed",
        "intentionally_rejected": "intentional_decision",
        "intentionally_retired": "intentional_decision",
        "missing": "adaptation_required",
        "partial": "adaptation_required",
    }
)
_INVARIANTS = MappingProxyType(
    {
        "donor_aliases_added": False,
        "donor_execution_enabled": False,
        "donor_prompt_assembly_enabled": False,
        "donor_routing_enabled": False,
        "production_composition_changed_by_index": False,
        "semantic_decisions_enable_behavior": False,
        "windows_vme_included": False,
    }
)
_TTS_GROUP = "tts-donor-skill-package"
_TTS_RECORD = "tts.skill-package.use-tts-server"
_OMNI_PACKAGE_GROUPS = MappingProxyType(
    {
        "omni.skill-package.omni-audio-api": "omni-audio-api-skill-package",
        "omni.skill-package.omni-capability-audit": (
            "omni-capability-audit-skill-package"
        ),
        "omni.skill-package.omni-comfy-api": "omni-comfy-api-skill-package",
        "omni.skill-package.omni-comfy-testing": (
            "omni-comfy-testing-skill-package"
        ),
        "omni.skill-package.omni-gpu-orchestration": (
            "omni-gpu-orchestration-skill-package"
        ),
        "omni.skill-package.omni-model-api": "omni-model-api-skill-package",
    }
)
_OMNI_CHAT_RECORD = "omni.chat.sessions-and-model-playground"
_OMNI_CHAT_GROUPS = (
    "omni-chat-session-routes",
    "omni-control-authorities",
    "omni-engine-worker-source",
    "omni-worker-routes",
)
_OMNI_CHAT_PATHS = (
    "chat_sessions.py",
    "omni_worker.py",
    "routers/chat_sessions_routes.py",
    "routers/workers.py",
)
_VME_TOOL_GROUP = "vme-ai-beats-models-providers-and-orchestration"
_VME_PROMPT_GROUP = "vme-linux-ai-role-prompts"
_CHAT_DESCRIPTION = (
    "Stateful multi-turn Omni model chat, streaming and cancellation, "
    "OpenAI-compatible projection, and model-specific multimodal worker dispatch."
)


class FourDonorBehaviorIndexError(RuntimeError):
    """The four-donor behavioral decision index failed closed."""


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise FourDonorBehaviorIndexError(f"{field} must be an object")
    return value


def _array(value: Any, field: str, *, maximum: int) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise FourDonorBehaviorIndexError(f"{field} must be an array")
    result = tuple(value)
    if len(result) > maximum:
        raise FourDonorBehaviorIndexError(f"{field} exceeds its bound")
    return result


def _text(value: Any, field: str, *, maximum: int = 16 * 1024) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FourDonorBehaviorIndexError(f"{field} must be nonempty text")
    selected = value.strip()
    if len(selected.encode("utf-8")) > maximum:
        raise FourDonorBehaviorIndexError(f"{field} exceeds its byte bound")
    return selected


def _identifier(value: Any, field: str) -> str:
    selected = _text(value, field, maximum=256)
    if _ID.fullmatch(selected) is None:
        raise FourDonorBehaviorIndexError(f"{field} is not a safe identifier")
    return selected


def _relative_path(value: Any, field: str) -> str:
    selected = _text(value, field, maximum=4096)
    path = Path(selected)
    if (
        "\\" in selected
        or path.is_absolute()
        or ".." in path.parts
        or path.as_posix() != selected
    ):
        raise FourDonorBehaviorIndexError(
            f"{field} must be a normalized relative path"
        )
    return selected


def _exact_fields(value: Mapping[str, Any], expected: set[str], field: str) -> None:
    if set(value) != expected:
        raise FourDonorBehaviorIndexError(
            f"{field} fields differ from the four-donor contract"
        )


def _file_sha256(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise FourDonorBehaviorIndexError(f"authority must be a real file: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _line_set_sha256(values: Sequence[str]) -> str:
    digest = hashlib.sha256()
    for value in sorted(values):
        digest.update(value.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _frontmatter(path: Path) -> Mapping[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        raise FourDonorBehaviorIndexError(f"source frontmatter is absent: {path}")
    result: dict[str, str] = {}
    closed = False
    for line in lines[1:]:
        if line == "---":
            closed = True
            break
        key, separator, value = line.partition(":")
        if separator:
            result[key.strip()] = value.strip()
    if not closed:
        raise FourDonorBehaviorIndexError(f"source frontmatter is unclosed: {path}")
    return MappingProxyType(result)


def _static_vme_tool_catalog(path: Path) -> Mapping[str, Mapping[str, Any]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeError) as exc:
        raise FourDonorBehaviorIndexError(
            "Linux VME tool source cannot be statically parsed"
        ) from exc
    values: list[ast.expr] = []
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "TOOL_DEFINITIONS"
        ):
            values.append(node.value)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "TOOL_DEFINITIONS"
            for target in node.targets
        ):
            values.append(node.value)
    if len(values) != 1 or not isinstance(values[0], ast.Dict):
        raise FourDonorBehaviorIndexError(
            "Linux VME TOOL_DEFINITIONS must remain one static dictionary"
        )
    catalog: dict[str, Mapping[str, Any]] = {}
    for key_node, value_node in zip(values[0].keys, values[0].values, strict=True):
        if not isinstance(key_node, ast.Constant) or not isinstance(key_node.value, str):
            raise FourDonorBehaviorIndexError("Linux VME tool ID must be static text")
        if not isinstance(value_node, ast.Dict):
            raise FourDonorBehaviorIndexError(
                "Linux VME tool definition must be a static dictionary"
            )
        fields: dict[str, Any] = {}
        for field_node, item_node in zip(
            value_node.keys, value_node.values, strict=True
        ):
            if not isinstance(field_node, ast.Constant) or not isinstance(
                field_node.value, str
            ):
                continue
            if field_node.value == "input_schema":
                continue
            try:
                fields[field_node.value] = ast.literal_eval(item_node)
            except (ValueError, TypeError):
                continue
        tool_id = key_node.value
        if tool_id in catalog:
            raise FourDonorBehaviorIndexError("Linux VME tool IDs are duplicated")
        if not isinstance(fields.get("description"), str):
            raise FourDonorBehaviorIndexError(
                f"Linux VME tool lacks a static description: {tool_id}"
            )
        catalog[tool_id] = MappingProxyType(fields)
    return MappingProxyType(catalog)


@dataclass(frozen=True)
class FourDonorSourceBinding:
    payload_id: str
    feature_disposition_group_ids: tuple[str, ...]
    source_paths: tuple[str, ...]
    source_symbols: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "payload_id": self.payload_id,
            "feature_disposition_group_ids": list(
                self.feature_disposition_group_ids
            ),
            "source_paths": list(self.source_paths),
            "source_symbols": list(self.source_symbols),
        }


@dataclass(frozen=True)
class FourDonorBehaviorDisposition:
    record_id: str
    donor: str
    kind: str
    description: str
    source_binding: FourDonorSourceBinding
    preliminary_disposition: str
    semantic_target: str
    production_equivalent_state: str
    qualification_state: str
    production_composed_equivalent: bool
    authority_paths: tuple[str, ...]
    exact_gap: str | None
    decision_basis: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": FOUR_DONOR_BEHAVIOR_INDEX_SCHEMA_VERSION,
            "record_id": self.record_id,
            "donor": self.donor,
            "kind": self.kind,
            "description": self.description,
            "source_binding": self.source_binding.as_dict(),
            "preliminary_disposition": self.preliminary_disposition,
            "semantic_target": self.semantic_target,
            "production_equivalent_state": self.production_equivalent_state,
            "qualification_state": self.qualification_state,
            "production_composed_equivalent": (
                self.production_composed_equivalent
            ),
            "authority_paths": list(self.authority_paths),
            "exact_gap": self.exact_gap,
            "decision_basis": self.decision_basis,
            "donor_alias_added": False,
            "donor_execution_enabled": False,
            "donor_prompt_assembly_enabled": False,
            "donor_routing_enabled": False,
        }


class FourDonorBehaviorIndex:
    """Validate the compact aggregate index against all source authorities."""

    def __init__(
        self,
        project_root: str | Path,
        *,
        index_path: str | Path | None = None,
    ) -> None:
        candidate = Path(project_root)
        if candidate.is_symlink() or not candidate.is_dir():
            raise FourDonorBehaviorIndexError(
                "project_root must be a real directory"
            )
        self.project_root = candidate.resolve(strict=True)
        selected_index = (
            self.project_root / _INDEX_PATH
            if index_path is None
            else Path(index_path)
        )
        if selected_index.is_symlink() or not selected_index.is_file():
            raise FourDonorBehaviorIndexError("index must be a real regular file")
        self.index_path = selected_index.resolve(strict=True)
        self.tq_ledger = HarnessBehaviorDispositionLedger(
            self.project_root / "config/product/harness-library"
        )
        self.archive = DonorSourceArchive(
            self.project_root / "config/product/donor-source"
        )
        self.feature_dispositions = DonorFeatureDispositionLedger(self.archive)
        raw = read_bounded_json(
            self.index_path,
            max_bytes=MAX_FOUR_DONOR_BEHAVIOR_INDEX_BYTES,
        )
        index = _object(raw, "index")
        self._validate_top_level(index)
        self._validate_source_authorities(index)
        self._validate_production_basis(index)
        declared_scope = dict(_object(index.get("scope"), "index.scope"))
        entries = tuple(
            self._parse_creative_entry(value, position)
            for position, value in enumerate(
                _array(
                    index.get("creative_entries"),
                    "index.creative_entries",
                    maximum=128,
                )
            )
        )
        self._validate_creative_coverage(entries, declared_scope)
        self.entries = entries
        self.entry_map = MappingProxyType(
            {entry.record_id: entry for entry in self.entries}
        )
        if set(self.entry_map) & set(self.tq_ledger.entry_map):
            raise FourDonorBehaviorIndexError(
                "creative and delegated TQ record IDs collide"
            )
        self.item_map = MappingProxyType(
            {**self.tq_ledger.entry_map, **self.entry_map}
        )
        self.index_id = _text(index.get("index_id"), "index.index_id", maximum=256)
        aggregate = self._aggregate_truth()
        declared_aggregate = dict(
            _object(index.get("aggregate_truth"), "index.aggregate_truth")
        )
        if declared_aggregate != aggregate:
            raise FourDonorBehaviorIndexError(
                "declared aggregate truth differs from exact item decisions"
            )
        self.aggregate_truth = MappingProxyType(aggregate)

    def _validate_top_level(self, index: Mapping[str, Any]) -> None:
        _exact_fields(
            index,
            {
                "aggregate_truth",
                "allowed_preliminary_dispositions",
                "allowed_production_equivalent_states",
                "allowed_qualification_states",
                "creative_entries",
                "index_id",
                "invariants",
                "production_basis",
                "recorded_at",
                "schema_version",
                "scope",
                "source_authorities",
            },
            "index",
        )
        if index.get("schema_version") != FOUR_DONOR_BEHAVIOR_INDEX_SCHEMA_VERSION:
            raise FourDonorBehaviorIndexError("index schema version is unsupported")
        if tuple(
            _array(
                index.get("allowed_preliminary_dispositions"),
                "index.allowed_preliminary_dispositions",
                maximum=16,
            )
        ) != _DISPOSITIONS:
            raise FourDonorBehaviorIndexError("disposition vocabulary changed")
        if tuple(
            _array(
                index.get("allowed_production_equivalent_states"),
                "index.allowed_production_equivalent_states",
                maximum=16,
            )
        ) != _STATES:
            raise FourDonorBehaviorIndexError(
                "production-equivalent vocabulary changed"
            )
        if tuple(
            _array(
                index.get("allowed_qualification_states"),
                "index.allowed_qualification_states",
                maximum=16,
            )
        ) != _QUALIFICATIONS:
            raise FourDonorBehaviorIndexError("qualification vocabulary changed")
        if dict(_object(index.get("invariants"), "index.invariants")) != dict(
            _INVARIANTS
        ):
            raise FourDonorBehaviorIndexError(
                "index invariants cannot enable donor behavior or Windows VME"
            )
        _text(index.get("index_id"), "index.index_id", maximum=256)
        _text(index.get("recorded_at"), "index.recorded_at", maximum=64)

    def _authority_path(self, value: Any, field: str) -> Path:
        relative = _relative_path(value, field)
        selected = (self.project_root / relative).resolve(strict=True)
        try:
            selected.relative_to(self.project_root)
        except ValueError as exc:
            raise FourDonorBehaviorIndexError(
                f"{field} escaped the project root"
            ) from exc
        if selected.is_symlink() or not selected.is_file():
            raise FourDonorBehaviorIndexError(f"{field} must identify a real file")
        return selected

    def _validate_source_authorities(self, index: Mapping[str, Any]) -> None:
        authorities = _object(
            index.get("source_authorities"), "index.source_authorities"
        )
        _exact_fields(
            authorities,
            {
                "creative_feature_dispositions",
                "creative_source_archive",
                "linux_vme_tool_catalog",
                "tq_behavior_ledger",
            },
            "index.source_authorities",
        )
        tq = _object(
            authorities.get("tq_behavior_ledger"),
            "source_authorities.tq_behavior_ledger",
        )
        _exact_fields(
            tq,
            {
                "item_count",
                "ledger_id",
                "path",
                "record_ids_sha256",
                "schema_version",
                "sha256",
            },
            "source_authorities.tq_behavior_ledger",
        )
        if tq.get("path") != _TQ_LEDGER_PATH:
            raise FourDonorBehaviorIndexError("TQ ledger path differs")
        tq_path = self._authority_path(tq.get("path"), "TQ ledger path")
        expected_tq = {
            "path": _TQ_LEDGER_PATH,
            "sha256": _file_sha256(tq_path),
            "ledger_id": self.tq_ledger.ledger_id,
            "schema_version": self.tq_ledger.summary()["schema_version"],
            "item_count": len(self.tq_ledger.entries),
            "record_ids_sha256": _line_set_sha256(
                [entry.record_id for entry in self.tq_ledger.entries]
            ),
        }
        if dict(tq) != expected_tq:
            raise FourDonorBehaviorIndexError(
                "TQ ledger hash/reference identity differs"
            )

        archive = _object(
            authorities.get("creative_source_archive"),
            "source_authorities.creative_source_archive",
        )
        _exact_fields(
            archive,
            {
                "archive_id",
                "file_count",
                "path",
                "payload_count",
                "relevant_payloads",
                "sha256",
            },
            "source_authorities.creative_source_archive",
        )
        if archive.get("path") != _ARCHIVE_MANIFEST_PATH:
            raise FourDonorBehaviorIndexError("creative archive path differs")
        archive_path = self._authority_path(
            archive.get("path"), "creative archive path"
        )
        relevant_ids = (
            "omni-backend",
            "omni-skills",
            "tts-skills",
            "vme-ai-prompts",
            "vme-backend",
        )
        relevant = {
            payload_id: {
                "aggregate_sha256": self.archive.payload_map[
                    payload_id
                ].aggregate_sha256,
                "file_count": self.archive.payload_map[payload_id].file_count,
                "total_bytes": self.archive.payload_map[payload_id].total_bytes,
            }
            for payload_id in relevant_ids
        }
        expected_archive = {
            "path": _ARCHIVE_MANIFEST_PATH,
            "sha256": _file_sha256(archive_path),
            "archive_id": self.archive.manifest["archive_id"],
            "payload_count": len(self.archive.payloads),
            "file_count": self.archive.file_count,
            "relevant_payloads": relevant,
        }
        if dict(archive) != expected_archive:
            raise FourDonorBehaviorIndexError(
                "creative archive hash/reference identity differs"
            )

        dispositions = _object(
            authorities.get("creative_feature_dispositions"),
            "source_authorities.creative_feature_dispositions",
        )
        _exact_fields(
            dispositions,
            {
                "covered_file_count",
                "group_count",
                "ledger_id",
                "path",
                "sha256",
            },
            "source_authorities.creative_feature_dispositions",
        )
        if dispositions.get("path") != _FEATURE_MANIFEST_PATH:
            raise FourDonorBehaviorIndexError("feature disposition path differs")
        disposition_path = self._authority_path(
            dispositions.get("path"), "feature disposition path"
        )
        expected_dispositions = {
            "path": _FEATURE_MANIFEST_PATH,
            "sha256": _file_sha256(disposition_path),
            "ledger_id": self.feature_dispositions.manifest["ledger_id"],
            "group_count": len(self.feature_dispositions.groups),
            "covered_file_count": self.feature_dispositions.covered_file_count,
        }
        if dict(dispositions) != expected_dispositions:
            raise FourDonorBehaviorIndexError(
                "creative feature-disposition hash/reference identity differs"
            )

        vme = _object(
            authorities.get("linux_vme_tool_catalog"),
            "source_authorities.linux_vme_tool_catalog",
        )
        _exact_fields(
            vme,
            {
                "payload_id",
                "repository_path_at_transfer",
                "source_path",
                "source_sha256",
                "tool_count",
                "tool_ids_sha256",
                "tool_metadata_sha256",
            },
            "source_authorities.linux_vme_tool_catalog",
        )
        payload = self.archive.payload_map.get("vme-backend")
        if payload is None or payload.repository_path_at_transfer != (
            "E:/video-maker-editor"
        ):
            raise FourDonorBehaviorIndexError(
                "authoritative Linux VME provenance differs"
            )
        source = self.archive.archive_root / "vme-backend" / _VME_TOOL_SOURCE_PATH
        catalog = _static_vme_tool_catalog(source)
        expected_vme = {
            "payload_id": "vme-backend",
            "source_path": _VME_TOOL_SOURCE_PATH,
            "source_sha256": _file_sha256(source),
            "tool_count": len(catalog),
            "tool_ids_sha256": _line_set_sha256(list(catalog)),
            "tool_metadata_sha256": _canonical_sha256(
                {tool_id: dict(metadata) for tool_id, metadata in catalog.items()}
            ),
            "repository_path_at_transfer": "E:/video-maker-editor",
        }
        if dict(vme) != expected_vme:
            raise FourDonorBehaviorIndexError(
                "authoritative Linux VME tool catalog identity differs"
            )
        self._vme_tool_catalog = catalog

    def _validate_production_basis(self, index: Mapping[str, Any]) -> None:
        from .harness_routing import default_harness_routing_policy
        from .mediated_application_services import (
            specialist_read_projection_inventory,
        )

        basis = _object(index.get("production_basis"), "index.production_basis")
        _exact_fields(
            basis,
            {
                "application_service_catalog_path",
                "application_service_catalog_sha256",
                "harness_phase_count",
                "harness_role_count",
                "harness_routing_policy_id",
                "harness_routing_policy_sha256",
                "harness_routing_policy_version",
                "harness_skill_count",
                "specialist_read_projection_count",
                "specialist_read_projection_sha256",
                "tq_profile_count",
                "tq_profile_production_composed_equivalent_count",
                "tq_skill_count",
                "tq_skill_production_composed_equivalent_count",
                "whole_donor_prompt_parity_inferred",
            },
            "index.production_basis",
        )
        if basis.get("application_service_catalog_path") != _APPLICATION_CATALOG_PATH:
            raise FourDonorBehaviorIndexError(
                "application-service catalog path differs"
            )
        catalog_path = self._authority_path(
            basis.get("application_service_catalog_path"),
            "application-service catalog path",
        )
        policy = default_harness_routing_policy()
        projections = specialist_read_projection_inventory()
        profiles = [entry for entry in self.tq_ledger.entries if entry.kind == "profile"]
        skills = [
            entry
            for entry in self.tq_ledger.entries
            if entry.kind in {"maintained_skill", "curated_skill"}
        ]
        expected = {
            "application_service_catalog_path": _APPLICATION_CATALOG_PATH,
            "application_service_catalog_sha256": _file_sha256(catalog_path),
            "harness_routing_policy_id": policy.policy_id,
            "harness_routing_policy_version": policy.version,
            "harness_routing_policy_sha256": policy.policy_sha256,
            "harness_role_count": len(policy.roles),
            "harness_skill_count": len(policy.skills),
            "harness_phase_count": len(policy.phase_routes),
            "specialist_read_projection_count": len(projections),
            "specialist_read_projection_sha256": _canonical_sha256(projections),
            "tq_profile_count": len(profiles),
            "tq_profile_production_composed_equivalent_count": sum(
                entry.production_composed_equivalent for entry in profiles
            ),
            "tq_skill_count": len(skills),
            "tq_skill_production_composed_equivalent_count": sum(
                entry.production_composed_equivalent for entry in skills
            ),
            "whole_donor_prompt_parity_inferred": False,
        }
        if dict(basis) != expected:
            raise FourDonorBehaviorIndexError(
                "production policy/service basis differs from reviewed truth"
            )
        if expected["tq_profile_production_composed_equivalent_count"] != 0:
            raise FourDonorBehaviorIndexError(
                "a related AR role cannot establish whole TQ profile prompt parity"
            )
        self.production_basis = MappingProxyType(expected)

    def _parse_creative_entry(
        self, value: Any, position: int
    ) -> FourDonorBehaviorDisposition:
        field = f"index.creative_entries[{position}]"
        item = _object(value, field)
        _exact_fields(
            item,
            {
                "authority_paths",
                "decision_basis",
                "description",
                "donor",
                "donor_alias_added",
                "donor_execution_enabled",
                "donor_prompt_assembly_enabled",
                "donor_routing_enabled",
                "exact_gap",
                "kind",
                "preliminary_disposition",
                "production_composed_equivalent",
                "production_equivalent_state",
                "qualification_state",
                "record_id",
                "schema_version",
                "semantic_target",
                "source_binding",
            },
            field,
        )
        if item.get("schema_version") != FOUR_DONOR_BEHAVIOR_INDEX_SCHEMA_VERSION:
            raise FourDonorBehaviorIndexError(f"{field} schema version differs")
        record_id = _identifier(item.get("record_id"), f"{field}.record_id")
        donor = _text(item.get("donor"), f"{field}.donor", maximum=32)
        if donor not in _DONORS:
            raise FourDonorBehaviorIndexError(f"{field}.donor is unsupported")
        kind = _text(item.get("kind"), f"{field}.kind", maximum=32)
        if kind not in _KINDS:
            raise FourDonorBehaviorIndexError(f"{field}.kind is unsupported")
        source = self._parse_source_binding(
            item.get("source_binding"), f"{field}.source_binding"
        )
        disposition = _text(
            item.get("preliminary_disposition"),
            f"{field}.preliminary_disposition",
            maximum=32,
        )
        if disposition not in _DISPOSITIONS:
            raise FourDonorBehaviorIndexError(
                f"{field}.preliminary_disposition is unsupported"
            )
        state = _text(
            item.get("production_equivalent_state"),
            f"{field}.production_equivalent_state",
            maximum=64,
        )
        if state not in _STATES:
            raise FourDonorBehaviorIndexError(
                f"{field}.production_equivalent_state is unsupported"
            )
        qualification = _text(
            item.get("qualification_state"),
            f"{field}.qualification_state",
            maximum=64,
        )
        if qualification != _QUALIFICATION_BY_STATE[state]:
            raise FourDonorBehaviorIndexError(
                f"{field} qualification/state mismatch"
            )
        composed = item.get("production_composed_equivalent")
        if not isinstance(composed, bool):
            raise FourDonorBehaviorIndexError(
                f"{field}.production_composed_equivalent must be boolean"
            )
        expected_composed = state in {"composed", "conditionally_composed"}
        if composed is not expected_composed:
            raise FourDonorBehaviorIndexError(
                f"{field} composition/state mismatch"
            )
        authorities = tuple(
            _relative_path(authority, f"{field}.authority_paths[]")
            for authority in _array(
                item.get("authority_paths"),
                f"{field}.authority_paths",
                maximum=32,
            )
        )
        if authorities != tuple(sorted(set(authorities))):
            raise FourDonorBehaviorIndexError(
                f"{field}.authority_paths must be exact, unique, and sorted"
            )
        for authority in authorities:
            self._authority_path(authority, f"{field}.authority_paths[]")
        gap_value = item.get("exact_gap")
        gap = (
            None
            if gap_value is None
            else _text(gap_value, f"{field}.exact_gap", maximum=8192)
        )
        if composed and (not authorities or gap is not None):
            raise FourDonorBehaviorIndexError(
                f"{field} composed equivalence requires authority and no gap"
            )
        if not composed and gap is None:
            raise FourDonorBehaviorIndexError(
                f"{field} non-composed decision requires an exact gap"
            )
        if (disposition == "reject") != (state == "intentionally_rejected"):
            raise FourDonorBehaviorIndexError(f"{field} reject disposition mismatch")
        if (disposition == "retire") != (state == "intentionally_retired"):
            raise FourDonorBehaviorIndexError(f"{field} retire disposition mismatch")
        for key in (
            "donor_alias_added",
            "donor_execution_enabled",
            "donor_prompt_assembly_enabled",
            "donor_routing_enabled",
        ):
            if item.get(key) is not False:
                raise FourDonorBehaviorIndexError(f"{field}.{key} must remain false")
        return FourDonorBehaviorDisposition(
            record_id=record_id,
            donor=donor,
            kind=kind,
            description=_text(
                item.get("description"), f"{field}.description", maximum=4096
            ),
            source_binding=source,
            preliminary_disposition=disposition,
            semantic_target=_text(
                item.get("semantic_target"),
                f"{field}.semantic_target",
                maximum=8192,
            ),
            production_equivalent_state=state,
            qualification_state=qualification,
            production_composed_equivalent=composed,
            authority_paths=authorities,
            exact_gap=gap,
            decision_basis=_text(
                item.get("decision_basis"),
                f"{field}.decision_basis",
                maximum=8192,
            ),
        )

    def _parse_source_binding(self, value: Any, field: str) -> FourDonorSourceBinding:
        item = _object(value, field)
        _exact_fields(
            item,
            {
                "feature_disposition_group_ids",
                "payload_id",
                "source_paths",
                "source_symbols",
            },
            field,
        )
        payload_id = _identifier(item.get("payload_id"), f"{field}.payload_id")
        if payload_id not in self.archive.payload_map:
            raise FourDonorBehaviorIndexError(f"{field}.payload_id is unknown")
        groups = tuple(
            _identifier(group_id, f"{field}.feature_disposition_group_ids[]")
            for group_id in _array(
                item.get("feature_disposition_group_ids"),
                f"{field}.feature_disposition_group_ids",
                maximum=8,
            )
        )
        paths = tuple(
            _relative_path(path, f"{field}.source_paths[]")
            for path in _array(
                item.get("source_paths"), f"{field}.source_paths", maximum=64
            )
        )
        symbols = tuple(
            _identifier(symbol, f"{field}.source_symbols[]")
            for symbol in _array(
                item.get("source_symbols"), f"{field}.source_symbols", maximum=8
            )
        )
        for values, name in (
            (groups, "feature_disposition_group_ids"),
            (paths, "source_paths"),
            (symbols, "source_symbols"),
        ):
            if values != tuple(sorted(set(values))):
                raise FourDonorBehaviorIndexError(
                    f"{field}.{name} must be exact, unique, and sorted"
                )
        if not groups or not paths:
            raise FourDonorBehaviorIndexError(
                f"{field} requires disposition groups and exact source paths"
            )
        archive_keys = {
            (entry.payload_id, entry.source_path) for entry in self.archive.entries
        }
        for path in paths:
            if (payload_id, path) not in archive_keys:
                raise FourDonorBehaviorIndexError(
                    f"{field} references unknown preserved source: {payload_id}/{path}"
                )
        covered_by_groups: set[str] = set()
        for group_id in groups:
            group = self.feature_dispositions.group_map.get(group_id)
            if group is None or group.payload_id != payload_id:
                raise FourDonorBehaviorIndexError(
                    f"{field} references an unrelated disposition group"
                )
            covered_by_groups.update(group.source_paths)
        if not set(paths) <= covered_by_groups:
            raise FourDonorBehaviorIndexError(
                f"{field} source paths lack feature-disposition authority"
            )
        return FourDonorSourceBinding(
            payload_id=payload_id,
            feature_disposition_group_ids=groups,
            source_paths=paths,
            source_symbols=symbols,
        )

    def _validate_creative_coverage(
        self,
        entries: tuple[FourDonorBehaviorDisposition, ...],
        declared_scope: Mapping[str, Any],
    ) -> None:
        record_ids = tuple(entry.record_id for entry in entries)
        if record_ids != tuple(sorted(set(record_ids))):
            raise FourDonorBehaviorIndexError(
                "creative record IDs must be exact, unique, and sorted"
            )
        if len(entries) != 63:
            raise FourDonorBehaviorIndexError(
                "creative behavioral scope must contain exactly 63 items"
            )
        by_id = {entry.record_id: entry for entry in entries}
        tts = by_id.get(_TTS_RECORD)
        tts_group = self.feature_dispositions.group_map[_TTS_GROUP]
        if (
            tts is None
            or tts.donor != "tts"
            or tts.kind != "skill_package"
            or tts.source_binding.payload_id != "tts-skills"
            or tts.source_binding.feature_disposition_group_ids != (_TTS_GROUP,)
            or tts.source_binding.source_paths
            != tuple(sorted(tts_group.source_paths))
            or tts.source_binding.source_symbols
        ):
            raise FourDonorBehaviorIndexError(
                "TTS six-file skill package coverage differs"
            )
        tts_frontmatter = _frontmatter(
            self.archive.archive_root
            / "tts-skills"
            / "use-tts-server/SKILL.md"
        )
        if tts.description != tts_frontmatter.get("description"):
            raise FourDonorBehaviorIndexError("TTS skill description drifted")

        omni_skill_paths: list[str] = []
        for record_id, group_id in _OMNI_PACKAGE_GROUPS.items():
            entry = by_id.get(record_id)
            group = self.feature_dispositions.group_map[group_id]
            if (
                entry is None
                or entry.donor != "omni"
                or entry.kind != "skill_package"
                or entry.source_binding.payload_id != "omni-skills"
                or entry.source_binding.feature_disposition_group_ids != (group_id,)
                or entry.source_binding.source_paths
                != tuple(sorted(group.source_paths))
                or entry.source_binding.source_symbols
            ):
                raise FourDonorBehaviorIndexError(
                    f"Omni skill package coverage differs: {record_id}"
                )
            skill_path = next(
                path for path in entry.source_binding.source_paths if path.endswith("SKILL.md")
            )
            frontmatter = _frontmatter(
                self.archive.archive_root / "omni-skills" / skill_path
            )
            if entry.description != frontmatter.get("description"):
                raise FourDonorBehaviorIndexError(
                    f"Omni skill description drifted: {record_id}"
                )
            omni_skill_paths.extend(entry.source_binding.source_paths)
        expected_omni_skill_paths = {
            item.source_path
            for item in self.archive.payload_map["omni-skills"].entries
        }
        if (
            len(omni_skill_paths) != 22
            or len(set(omni_skill_paths)) != 22
            or set(omni_skill_paths) != expected_omni_skill_paths
        ):
            raise FourDonorBehaviorIndexError(
                "Omni six-package source files are omitted, duplicated, or drifted"
            )

        chat = by_id.get(_OMNI_CHAT_RECORD)
        if (
            chat is None
            or chat.donor != "omni"
            or chat.kind != "chat_behavior"
            or chat.description != _CHAT_DESCRIPTION
            or chat.source_binding.payload_id != "omni-backend"
            or chat.source_binding.feature_disposition_group_ids
            != _OMNI_CHAT_GROUPS
            or chat.source_binding.source_paths != _OMNI_CHAT_PATHS
            or chat.source_binding.source_symbols
        ):
            raise FourDonorBehaviorIndexError("Omni donor chat coverage differs")

        tool_entries = tuple(
            entry for entry in entries if entry.kind == "orchestrator_tool"
        )
        tool_symbols: list[str] = []
        for entry in tool_entries:
            if (
                entry.donor != "vme-linux"
                or entry.source_binding.payload_id != "vme-backend"
                or entry.source_binding.feature_disposition_group_ids
                != (_VME_TOOL_GROUP,)
                or entry.source_binding.source_paths != (_VME_TOOL_SOURCE_PATH,)
                or len(entry.source_binding.source_symbols) != 1
            ):
                raise FourDonorBehaviorIndexError(
                    f"Linux VME tool binding differs: {entry.record_id}"
                )
            tool_id = entry.source_binding.source_symbols[0]
            if entry.record_id != f"vme-linux.tool.{tool_id}":
                raise FourDonorBehaviorIndexError(
                    f"Linux VME tool record identity differs: {entry.record_id}"
                )
            metadata = self._vme_tool_catalog.get(tool_id)
            if metadata is None or entry.description != metadata["description"]:
                raise FourDonorBehaviorIndexError(
                    f"Linux VME tool metadata differs: {tool_id}"
                )
            tool_symbols.append(tool_id)
        if (
            len(tool_symbols) != 46
            or len(set(tool_symbols)) != 46
            or set(tool_symbols) != set(self._vme_tool_catalog)
        ):
            raise FourDonorBehaviorIndexError(
                "Linux VME tool symbols are omitted, duplicated, or drifted"
            )

        prompt_entries = tuple(entry for entry in entries if entry.kind == "role_prompt")
        prompt_paths: list[str] = []
        for entry in prompt_entries:
            if (
                entry.donor != "vme-linux"
                or entry.source_binding.payload_id != "vme-ai-prompts"
                or entry.source_binding.feature_disposition_group_ids
                != (_VME_PROMPT_GROUP,)
                or len(entry.source_binding.source_paths) != 1
                or entry.source_binding.source_symbols
            ):
                raise FourDonorBehaviorIndexError(
                    f"Linux VME prompt binding differs: {entry.record_id}"
                )
            source_path = entry.source_binding.source_paths[0]
            frontmatter = _frontmatter(
                self.archive.archive_root / "vme-ai-prompts" / source_path
            )
            prompt_id = frontmatter.get("id")
            if (
                prompt_id is None
                or entry.record_id != f"vme-linux.prompt.{prompt_id}"
                or Path(source_path).stem != prompt_id
                or entry.description != frontmatter.get("summary")
            ):
                raise FourDonorBehaviorIndexError(
                    f"Linux VME prompt identity differs: {source_path}"
                )
            prompt_paths.append(source_path)
        expected_prompt_paths = {
            item.source_path
            for item in self.archive.payload_map["vme-ai-prompts"].entries
        }
        if (
            len(prompt_paths) != 9
            or len(set(prompt_paths)) != 9
            or set(prompt_paths) != expected_prompt_paths
        ):
            raise FourDonorBehaviorIndexError(
                "Linux VME prompts are omitted, duplicated, or drifted"
            )
        if any(
            "windows" in value.casefold()
            for entry in entries
            for value in (
                entry.donor,
                entry.source_binding.payload_id,
                *entry.source_binding.source_paths,
            )
        ):
            raise FourDonorBehaviorIndexError("Windows VME is excluded")

        expected_scope = {
            "tq": {
                "semantic_item_count": len(self.tq_ledger.entries),
                "delegated_by_exact_hash_reference": True,
            },
            "tts": {
                "skill_package_count": 1,
                "skill_package_file_count": len(tts.source_binding.source_paths),
            },
            "omni": {
                "skill_package_count": len(_OMNI_PACKAGE_GROUPS),
                "skill_package_file_count": len(omni_skill_paths),
                "chat_behavior_count": 1,
                "chat_source_file_count": len(chat.source_binding.source_paths),
            },
            "vme_linux": {
                "orchestrator_tool_count": len(tool_entries),
                "role_prompt_count": len(prompt_entries),
                "windows_vme_included": False,
            },
        }
        if dict(declared_scope) != expected_scope:
            raise FourDonorBehaviorIndexError(
                "declared four-donor scope differs from exact coverage"
            )

    def _aggregate_truth(self) -> dict[str, Any]:
        tq = self.tq_ledger.summary()
        dispositions = Counter(tq["preliminary_disposition_counts"])
        states = Counter(tq["production_equivalent_state_counts"])
        qualifications = Counter(tq["qualification_state_counts"])
        for entry in self.entries:
            dispositions[entry.preliminary_disposition] += 1
            states[entry.production_equivalent_state] += 1
            qualifications[entry.qualification_state] += 1
        creative_kinds = Counter(entry.kind for entry in self.entries)
        return {
            "semantic_item_count": len(self.tq_ledger.entries) + len(self.entries),
            "tq_delegated_item_count": len(self.tq_ledger.entries),
            "creative_item_count": len(self.entries),
            "donor_item_counts": {
                "omni": sum(entry.donor == "omni" for entry in self.entries),
                "tq": len(self.tq_ledger.entries),
                "tts": sum(entry.donor == "tts" for entry in self.entries),
                "vme-linux": sum(
                    entry.donor == "vme-linux" for entry in self.entries
                ),
            },
            "kind_counts": {
                **tq["kind_counts"],
                **dict(sorted(creative_kinds.items())),
            },
            "preliminary_disposition_counts": dict(sorted(dispositions.items())),
            "production_equivalent_state_counts": dict(sorted(states.items())),
            "qualification_state_counts": dict(sorted(qualifications.items())),
            "production_composed_equivalent_count": (
                tq["production_composed_equivalent_count"]
                + sum(entry.production_composed_equivalent for entry in self.entries)
            ),
            "production_gap_count": tq["production_gap_count"]
            + sum(entry.exact_gap is not None for entry in self.entries),
            "authority_bound_item_count": tq["authority_bound_entry_count"]
            + sum(bool(entry.authority_paths) for entry in self.entries),
        }

    def summary(self) -> dict[str, Any]:
        return {
            "schema_version": FOUR_DONOR_BEHAVIOR_INDEX_SCHEMA_VERSION,
            "index_id": self.index_id,
            **dict(self.aggregate_truth),
            "tq_ledger_id": self.tq_ledger.ledger_id,
            "harness_routing_policy_id": self.production_basis[
                "harness_routing_policy_id"
            ],
            "harness_routing_policy_version": self.production_basis[
                "harness_routing_policy_version"
            ],
            "specialist_read_projection_count": self.production_basis[
                "specialist_read_projection_count"
            ],
            **dict(_INVARIANTS),
        }

    def page(
        self,
        *,
        donor: str | None = None,
        kind: str | None = None,
        preliminary_disposition: str | None = None,
        query: str | None = None,
        offset: int = 0,
        limit: int = 64,
    ) -> dict[str, Any]:
        if donor is not None and donor not in {*_DONORS, "tq"}:
            raise ValueError("donor is unsupported")
        if kind is not None and kind not in _ALL_KINDS:
            raise ValueError("kind is unsupported")
        if (
            preliminary_disposition is not None
            and preliminary_disposition not in _DISPOSITIONS
        ):
            raise ValueError("preliminary_disposition is unsupported")
        if query is None:
            tokens: tuple[str, ...] = ()
        elif (
            not isinstance(query, str)
            or not query.strip()
            or len(query.encode("utf-8")) > MAX_FOUR_DONOR_BEHAVIOR_INDEX_QUERY_BYTES
        ):
            raise ValueError("query must be bounded nonempty text")
        else:
            tokens = tuple(query.casefold().split())
            if len(tokens) > 16:
                raise ValueError("query contains too many terms")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_FOUR_DONOR_BEHAVIOR_INDEX_PAGE
        ):
            raise ValueError("limit is outside its bound")
        rows: list[dict[str, Any]] = []
        for entry in self.tq_ledger.entries:
            row = entry.as_dict()
            row["donor"] = "tq"
            row["delegated_source_ledger_id"] = self.tq_ledger.ledger_id
            rows.append(row)
        rows.extend(entry.as_dict() for entry in self.entries)
        rows.sort(key=lambda item: item["record_id"])

        def matches(row: Mapping[str, Any]) -> bool:
            if donor is not None and row["donor"] != donor:
                return False
            if kind is not None and row["kind"] != kind:
                return False
            if (
                preliminary_disposition is not None
                and row["preliminary_disposition"] != preliminary_disposition
            ):
                return False
            if not tokens:
                return True
            haystack = " ".join(
                (
                    str(row.get("record_id", "")),
                    str(row.get("description", "")),
                    str(row.get("semantic_target", "")),
                    str(row.get("exact_gap", "")),
                    str(row.get("decision_basis", "")),
                )
            ).casefold()
            return all(token in haystack for token in tokens)

        selected = [row for row in rows if matches(row)]
        page = selected[offset : offset + limit]
        return {
            "schema_version": FOUR_DONOR_BEHAVIOR_INDEX_SCHEMA_VERSION,
            "donor": donor,
            "kind": kind,
            "preliminary_disposition": preliminary_disposition,
            "query": query,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(page) < len(selected),
            "items": page,
        }


__all__ = [
    "FOUR_DONOR_BEHAVIOR_INDEX_SCHEMA_VERSION",
    "MAX_FOUR_DONOR_BEHAVIOR_INDEX_BYTES",
    "MAX_FOUR_DONOR_BEHAVIOR_INDEX_PAGE",
    "FourDonorBehaviorDisposition",
    "FourDonorBehaviorIndex",
    "FourDonorBehaviorIndexError",
    "FourDonorSourceBinding",
]
