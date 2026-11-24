"""Orchestrator plan/tool/job service boundary."""
from __future__ import annotations

from typing import Any

import bridge_orchestrator
import bridge_orchestrator_tools


class OrchestratorService:
    """Coordinate plan and tool jobs without exposing managers to HTTP code."""

    VERSION = "1.0"

    def __init__(self, plan_jobs: Any, tool_jobs: Any):
        self._plan_jobs = plan_jobs
        self._tool_jobs = tool_jobs

    def tool_catalog(self, *, mode: str = "full") -> dict[str, Any]:
        return bridge_orchestrator_tools.tool_catalog(mode=mode)

    def tool_detail(self, tool_id: str) -> dict[str, Any]:
        return bridge_orchestrator_tools.tool_detail(tool_id)

    def create_tool_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._tool_jobs.create_job(payload)

    def list_tool_jobs(self) -> dict[str, Any]:
        return {
            "jobs": self._tool_jobs.list_jobs(),
            "metrics": self._tool_jobs.metrics(),
        }

    def get_tool_job(self, job_id: str) -> dict[str, Any] | None:
        return self._tool_jobs.get_job(job_id)

    def cancel_tool_job(self, job_id: str) -> dict[str, Any] | None:
        return self._tool_jobs.cancel_job(job_id)

    def create_plan_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._plan_jobs.create_job(payload)

    def list_plan_jobs(self) -> dict[str, Any]:
        return {
            "jobs": self._plan_jobs.list_jobs(),
            "metrics": self._plan_jobs.metrics(),
        }

    def get_plan_job(self, job_id: str) -> dict[str, Any] | None:
        return self._plan_jobs.get_job(job_id)

    def cancel_plan_job(self, job_id: str) -> dict[str, Any] | None:
        return self._plan_jobs.cancel_job(job_id)

    def generate_plan(self, *args: Any, **options: Any) -> dict[str, Any]:
        return bridge_orchestrator.generate_video_build_plan(*args, **options)

    def apply_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        return bridge_orchestrator.apply_video_build_plan(payload)

    def shutdown(self, timeout: float = 3.0) -> dict[str, Any]:
        return {
            "plan_jobs": self.shutdown_plan_jobs(timeout=timeout),
            "tool_jobs": self.shutdown_tool_jobs(timeout=timeout),
        }

    def shutdown_plan_jobs(self, timeout: float = 3.0) -> dict[str, Any]:
        return self._plan_jobs.shutdown(timeout=timeout)

    def shutdown_tool_jobs(self, timeout: float = 3.0) -> dict[str, Any]:
        return self._tool_jobs.shutdown(timeout=timeout)

    def metrics(self) -> dict[str, Any]:
        return {
            "plan_jobs": self.plan_job_metrics(),
            "tool_jobs": self.tool_job_metrics(),
        }

    def plan_job_metrics(self) -> dict[str, Any]:
        return self._plan_jobs.metrics()

    def tool_job_metrics(self) -> dict[str, Any]:
        return self._tool_jobs.metrics()
