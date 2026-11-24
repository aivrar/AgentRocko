"""Canonical operation-scoped composition for provider turns and mediated tools."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .durable_operation_graph import DurableOperationGraphAuthority
from .global_resource_broker import GlobalResourceBroker
from .harness_routing import HarnessRoutingBinding
from .mediated_model_tools import (
    DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS,
    MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS,
    MAX_MEDIATED_MODEL_TURNS,
    MediatedModelToolTurnRunner,
    MediatedModelToolWorkload,
)
from .mediated_candidate_commands import MediatedCandidateCommandRunner
from .mediated_backend_tools import MediatedBackendToolCatalog
from .mediated_self_build import MediatedSelfBuildCandidatePreparer
from .mediated_tool_builtin import default_mediated_tool_registry
from .mediated_tool_control import MediatedToolControlAuthority
from .mediated_tool_execution import MediatedToolExecutor
from .mediated_tool_registry import MediatedToolRegistry
from .operation_debug_log import OperationDebugLog


@dataclass(frozen=True)
class MediatedHarnessOperationComposition:
    """One exact catalog, dispatcher, provider runner, and approval authority."""

    registry: MediatedToolRegistry
    executor: MediatedToolExecutor
    runner: MediatedModelToolTurnRunner
    control: MediatedToolControlAuthority

    def __post_init__(self) -> None:
        if self.executor.registry is not self.registry:
            raise ValueError("mediated composition registry identity differs")
        if self.runner.tool_executor is not self.executor:
            raise ValueError("mediated composition runner uses another executor")
        if self.control.executor is not self.executor:
            raise ValueError("mediated composition control uses another executor")
        if self.runner.routing_binding != self.control.binding:
            raise ValueError("mediated composition routing bindings differ")


def compose_mediated_harness_operation(
    provider: Any,
    operation_graph: DurableOperationGraphAuthority,
    resource_broker: GlobalResourceBroker,
    routing_binding: HarnessRoutingBinding,
    workload: MediatedModelToolWorkload,
    *,
    workspace_root: str | Path,
    self_build_preparer: MediatedSelfBuildCandidatePreparer | None = None,
    candidate_command_runner: MediatedCandidateCommandRunner | None = None,
    backend_tool_catalog: MediatedBackendToolCatalog | None = None,
    registry: MediatedToolRegistry | None = None,
    debug_log: OperationDebugLog | None = None,
    max_turns: int = MAX_MEDIATED_MODEL_TURNS,
    max_total_tool_calls: int = MAX_MEDIATED_MODEL_TOTAL_TOOL_CALLS,
    task_budget_seconds: int | float = DEFAULT_MEDIATED_MODEL_TASK_BUDGET_SECONDS,
    task_budget_extension_seconds: int | None = None,
    task_approval_authority=None,
    recent_tool_ids=None,
    required_tool_ids=(),
    provider_preflight=None,
    base_evidence_reply_budget=False,
    workflow_completion=False,
    work_state=None,
    project_patch=None,
) -> MediatedHarnessOperationComposition:
    """Wire the sole mediated runtime path without ambient globals or a second broker."""

    if registry is not None and (
        self_build_preparer is not None
        or candidate_command_runner is not None
        or backend_tool_catalog is not None
    ):
        raise ValueError(
            "an explicit registry cannot also request implicit tool registration"
        )
    selected_registry = (
        default_mediated_tool_registry(
            self_build_preparer=self_build_preparer,
            candidate_command_runner=candidate_command_runner,
            backend_tool_catalog=backend_tool_catalog,
            include_model_discovery=True,
        )
        if registry is None
        else registry
    )
    executor = MediatedToolExecutor(
        selected_registry,
        operation_graph,
        resource_broker,
        workspace_root=workspace_root,
        debug_log=debug_log,
        task_approval_authority=task_approval_authority,
    )
    runner = MediatedModelToolTurnRunner(
        provider,
        executor,
        routing_binding,
        workload,
        debug_log=debug_log,
        max_turns=max_turns,
        max_total_tool_calls=max_total_tool_calls,
        task_budget_seconds=task_budget_seconds,
        task_budget_extension_seconds=task_budget_extension_seconds,
        recent_tool_ids=recent_tool_ids,
        required_tool_ids=required_tool_ids,
        provider_preflight=provider_preflight,
        base_evidence_reply_budget=base_evidence_reply_budget,
        workflow_completion=workflow_completion,
        work_state=work_state,
        project_patch=project_patch,
    )
    return MediatedHarnessOperationComposition(
        selected_registry,
        executor,
        runner,
        MediatedToolControlAuthority(executor, routing_binding),
    )


__all__ = [
    "MediatedHarnessOperationComposition",
    "compose_mediated_harness_operation",
]
