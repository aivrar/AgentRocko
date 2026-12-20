"""Independent H2 compilation of an inert model-authored self-build plan."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .global_resource_contracts import GlobalResourceRequest
from .global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
    MAX_WORK_ESTIMATED_DURATION_NS,
)
from .mediated_tool_contracts import MEDIATED_TOOL_SCHEMA_VERSION
from .self_build_qualification import SelfBuildQualificationSpec
from .self_build_workspace import (
    SelfBuildCandidateBuild,
    SelfBuildCandidatePlan,
    SelfBuildWorkspaceAssembler,
)


class MediatedSelfBuildPlanError(RuntimeError):
    """A prepared plan cannot cross the independent qualification boundary."""


def _clone_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _clone_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_clone_json(item) for item in value]
    return value


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            _clone_json(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise MediatedSelfBuildPlanError("prepared plan must be finite JSON") from exc


def _rows(value: Any, field_name: str) -> tuple[Mapping[str, Any], ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise MediatedSelfBuildPlanError(f"{field_name} must be an array")
    rows = tuple(value)
    if not rows or any(not isinstance(row, Mapping) for row in rows):
        raise MediatedSelfBuildPlanError(f"{field_name} contains an invalid row")
    return rows


@dataclass(frozen=True)
class CompiledMediatedSelfBuildQualification:
    """Verified candidate plus independently supplied H2 scheduling inputs."""

    plan: SelfBuildCandidatePlan
    build: SelfBuildCandidateBuild
    graph: GlobalWorkGraph
    specs_by_workload_id: Mapping[str, SelfBuildQualificationSpec]
    qualification_plan_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.plan, SelfBuildCandidatePlan):
            raise TypeError("plan must be a SelfBuildCandidatePlan")
        if not isinstance(self.build, SelfBuildCandidateBuild):
            raise TypeError("build must be a SelfBuildCandidateBuild")
        if not isinstance(self.graph, GlobalWorkGraph):
            raise TypeError("graph must be a GlobalWorkGraph")
        if not isinstance(self.specs_by_workload_id, Mapping) or any(
            not isinstance(key, str)
            or not isinstance(value, SelfBuildQualificationSpec)
            for key, value in self.specs_by_workload_id.items()
        ):
            raise TypeError("specs_by_workload_id contains an invalid value")
        object.__setattr__(
            self,
            "specs_by_workload_id",
            MappingProxyType(dict(self.specs_by_workload_id)),
        )
        if (
            not isinstance(self.qualification_plan_sha256, str)
            or len(self.qualification_plan_sha256) != 64
            or any(character not in "0123456789abcdef" for character in self.qualification_plan_sha256)
        ):
            raise ValueError("qualification_plan_sha256 must be lowercase SHA-256")


@dataclass(frozen=True)
class IndependentMediatedSelfBuildPlanCompiler:
    """Reverify provider output and bind it to host-owned specs and resources."""

    assembler: SelfBuildWorkspaceAssembler
    qualification_templates: Mapping[str, SelfBuildQualificationSpec]
    resource_requests_by_check_id: Mapping[str, GlobalResourceRequest]
    estimated_duration_ns_by_check_id: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.assembler, SelfBuildWorkspaceAssembler):
            raise TypeError("assembler must be a SelfBuildWorkspaceAssembler")
        templates = dict(self.qualification_templates)
        requests = dict(self.resource_requests_by_check_id)
        durations = dict(self.estimated_duration_ns_by_check_id)
        if not templates or any(
            not isinstance(key, str)
            or not isinstance(value, SelfBuildQualificationSpec)
            for key, value in templates.items()
        ):
            raise TypeError("qualification_templates contains an invalid value")
        if not requests or any(
            not isinstance(key, str) or not isinstance(value, GlobalResourceRequest)
            for key, value in requests.items()
        ):
            raise TypeError("resource_requests_by_check_id contains an invalid value")
        if set(requests) != {value.check_id for value in templates.values()}:
            raise ValueError("resource requests must cover exactly the template checks")
        if len({value.workload_id for value in requests.values()}) != len(requests):
            raise ValueError("qualification resource workload IDs must be unique")
        if durations and set(durations) != set(requests):
            raise ValueError("estimated durations must cover exactly the template checks")
        if any(
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 1
            or value > MAX_WORK_ESTIMATED_DURATION_NS
            for value in durations.values()
        ):
            raise ValueError(
                f"estimated qualification durations must be integers between 1 and {MAX_WORK_ESTIMATED_DURATION_NS}"
            )
        object.__setattr__(self, "qualification_templates", MappingProxyType(templates))
        object.__setattr__(
            self,
            "resource_requests_by_check_id",
            MappingProxyType(requests),
        )
        object.__setattr__(
            self,
            "estimated_duration_ns_by_check_id",
            MappingProxyType(durations),
        )

    @staticmethod
    def _expected_result_fields() -> set[str]:
        return {
            "schema_version",
            "candidate_id",
            "build_id",
            "build_sha256",
            "plan_sha256",
            "base_tree_sha256",
            "candidate_tree_sha256",
            "candidate_manifest_sha256",
            "sbom_sha256",
            "dependency_lock_sha256",
            "required_check_ids",
            "file_count",
            "total_bytes",
            "changes",
            "change_count",
            "candidate_plan",
            "qualification_plan",
            "qualification_plan_sha256",
            "source_repository_unchanged",
            "qualification_execution_performed",
            "review_performed",
            "promotion_performed",
        }

    def _verified_plan_and_build(
        self, prepared: Mapping[str, Any]
    ) -> tuple[SelfBuildCandidatePlan, SelfBuildCandidateBuild]:
        if set(prepared) != self._expected_result_fields():
            raise MediatedSelfBuildPlanError("prepared result has an invalid shape")
        if prepared["schema_version"] != MEDIATED_TOOL_SCHEMA_VERSION:
            raise MediatedSelfBuildPlanError("prepared result schema is unsupported")
        for flag in (
            "qualification_execution_performed",
            "review_performed",
            "promotion_performed",
        ):
            if prepared[flag] is not False:
                raise MediatedSelfBuildPlanError(
                    "provider result claims authority beyond candidate preparation"
                )
        if prepared["source_repository_unchanged"] is not True:
            raise MediatedSelfBuildPlanError("provider did not preserve the source repository")
        try:
            plan = SelfBuildCandidatePlan.from_dict(prepared["candidate_plan"])
            build = self.assembler.load_candidate(plan.candidate_id)
        except (TypeError, ValueError, RuntimeError) as exc:
            raise MediatedSelfBuildPlanError(
                "candidate plan or durable build receipt is invalid"
            ) from exc
        if self.assembler.inspect_base().tree_sha256 != plan.base_tree_sha256:
            raise MediatedSelfBuildPlanError(
                "source repository changed after candidate preparation"
            )
        expected = {
            "candidate_id": build.candidate_id,
            "build_id": build.build_id,
            "build_sha256": build.sha256(),
            "plan_sha256": plan.sha256(),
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
        }
        if any(_clone_json(prepared[key]) != value for key, value in expected.items()):
            raise MediatedSelfBuildPlanError(
                "prepared identities differ from the sealed candidate"
            )
        if (
            build.candidate_id != plan.candidate_id
            or build.plan_sha256 != plan.sha256()
            or build.required_check_ids != plan.required_check_ids
        ):
            raise MediatedSelfBuildPlanError("candidate plan and build identities differ")
        return plan, build

    def compile(
        self, prepared_result: Mapping[str, Any]
    ) -> CompiledMediatedSelfBuildQualification:
        """Compile only after independently reverifying every provider-held identity."""

        if not isinstance(prepared_result, Mapping):
            raise TypeError("prepared_result must be an object")
        prepared = dict(prepared_result)
        plan, build = self._verified_plan_and_build(prepared)
        rows = _rows(prepared["qualification_plan"], "qualification_plan")
        normalized_rows = [_clone_json(row) for row in rows]
        observed_plan_hash = hashlib.sha256(
            _canonical_json(normalized_rows)
        ).hexdigest()
        if observed_plan_hash != prepared["qualification_plan_sha256"]:
            raise MediatedSelfBuildPlanError("qualification plan hash differs")

        selected: dict[str, tuple[str, tuple[str, ...]]] = {}
        for row in rows:
            if set(row) != {"check_id", "template_id", "depends_on_check_ids", "spec"}:
                raise MediatedSelfBuildPlanError("qualification plan row has an invalid shape")
            check_id = row["check_id"]
            template_id = row["template_id"]
            dependencies = row["depends_on_check_ids"]
            if not isinstance(check_id, str) or not isinstance(template_id, str):
                raise MediatedSelfBuildPlanError("qualification identities must be strings")
            if (
                isinstance(dependencies, (str, bytes, bytearray))
                or not isinstance(dependencies, Sequence)
                or any(not isinstance(item, str) for item in dependencies)
            ):
                raise MediatedSelfBuildPlanError(
                    "qualification dependencies must be an array of strings"
                )
            dependency_ids = tuple(dependencies)
            if len(set(dependency_ids)) != len(dependency_ids):
                raise MediatedSelfBuildPlanError(
                    "qualification dependencies must be unique"
                )
            if check_id in selected:
                raise MediatedSelfBuildPlanError("qualification check IDs must be unique")
            template = self.qualification_templates.get(template_id)
            if (
                template is None
                or template.check_id != check_id
                or _clone_json(row["spec"]) != template.as_dict()
            ):
                raise MediatedSelfBuildPlanError(
                    "qualification row differs from its independent template"
                )
            selected[check_id] = (template_id, dependency_ids)
        if tuple(row["check_id"] for row in rows) != tuple(sorted(selected)):
            raise MediatedSelfBuildPlanError("qualification plan is not canonical")
        if set(selected) != set(plan.required_check_ids):
            raise MediatedSelfBuildPlanError(
                "qualification plan differs from required checks"
            )
        if set(self.resource_requests_by_check_id) != set(selected):
            raise MediatedSelfBuildPlanError(
                "independent resource policy differs from required checks"
            )

        workload_by_check = {
            check_id: request.workload_id
            for check_id, request in self.resource_requests_by_check_id.items()
        }
        items: list[GlobalScheduledWork] = []
        specs: dict[str, SelfBuildQualificationSpec] = {}
        for check_id in sorted(selected):
            request = self.resource_requests_by_check_id[check_id]
            if request.operation_id != plan.operation_id:
                raise MediatedSelfBuildPlanError(
                    "qualification resource belongs to another operation"
                )
            _, dependency_check_ids = selected[check_id]
            if not set(dependency_check_ids) <= set(selected):
                raise MediatedSelfBuildPlanError(
                    "qualification dependency is outside the required checks"
                )
            items.append(
                GlobalScheduledWork(
                    request,
                    tuple(workload_by_check[item] for item in dependency_check_ids),
                    self.estimated_duration_ns_by_check_id.get(check_id, 1),
                    (check_id,),
                )
            )
            template_id, _ = selected[check_id]
            specs[request.workload_id] = self.qualification_templates[template_id]
        try:
            graph = GlobalWorkGraph(
                GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
                "self-build-q-" + observed_plan_hash[:40],
                1,
                tuple(items),
            )
        except (TypeError, ValueError) as exc:
            raise MediatedSelfBuildPlanError(
                "qualification plan cannot form an acyclic work graph"
            ) from exc
        return CompiledMediatedSelfBuildQualification(
            plan,
            build,
            graph,
            specs,
            observed_plan_hash,
        )


__all__ = [
    "CompiledMediatedSelfBuildQualification",
    "IndependentMediatedSelfBuildPlanCompiler",
    "MediatedSelfBuildPlanError",
]
