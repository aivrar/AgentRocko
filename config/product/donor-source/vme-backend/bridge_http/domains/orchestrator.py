"""AI orchestrator-domain HTTP controller registrations."""
from __future__ import annotations

from ..controller_registry import ControllerRegistry, handler_method


def register(registry: ControllerRegistry) -> None:
    registry.register_many("ai", {
        "ai.get_ai_orchestrator_jobs": handler_method(
            "_handle_ai_orchestrator_jobs_get"
        ),
        "ai.get_ai_orchestrator_jobs_job_id": handler_method(
            "_handle_ai_orchestrator_job_get", "job_id"
        ),
        "ai.get_ai_orchestrator_tool-jobs": handler_method(
            "_handle_ai_orchestrator_tool_jobs_get"
        ),
        "ai.get_ai_orchestrator_tool-jobs_job_id": handler_method(
            "_handle_ai_orchestrator_tool_job_get", "job_id"
        ),
        "ai.get_ai_orchestrator_tools": handler_method(
            "_handle_ai_orchestrator_tools_registered_get"
        ),
        "ai.get_ai_orchestrator_tools_tool_id": handler_method(
            "_handle_ai_orchestrator_tool_registered_get", "tool_id"
        ),
        "ai.post_ai_orchestrator_apply": handler_method(
            "_handle_ai_orchestrator_apply"
        ),
        "ai.post_ai_orchestrator_jobs": handler_method(
            "_handle_ai_orchestrator_job_create"
        ),
        "ai.post_ai_orchestrator_jobs_job_id_cancel": handler_method(
            "_handle_ai_orchestrator_job_cancel", "job_id"
        ),
        "ai.post_ai_orchestrator_plan": handler_method(
            "_handle_ai_orchestrator_plan"
        ),
        "ai.post_ai_orchestrator_tool-jobs": handler_method(
            "_handle_ai_orchestrator_tool_job_create"
        ),
        "ai.post_ai_orchestrator_tool-jobs_job_id_cancel": handler_method(
            "_handle_ai_orchestrator_tool_job_cancel", "job_id"
        ),
    })
