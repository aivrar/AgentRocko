"""Render request/job service independent of HTTP response handling."""
from __future__ import annotations

from typing import Any, Protocol

from .projects import ProjectService


class RenderJobCoordinator(Protocol):
    def limits(self) -> dict[str, Any]: ...
    def page(self, *, limit: int | None = None, offset: int = 0) -> dict[str, Any]: ...
    def get(self, job_id: str) -> dict[str, Any] | None: ...
    def render_project(self, project: dict[str, Any]) -> dict[str, Any]: ...
    def submit(self, project: dict[str, Any]) -> dict[str, Any]: ...
    def cancel(self, job_id: str) -> dict[str, Any] | None: ...
    def retry(self, job_id: str) -> dict[str, Any] | None: ...
    def shutdown(self, timeout: float = 5.0) -> dict[str, Any]: ...
    def metrics(self) -> dict[str, Any]: ...


class RenderJobService:
    """Validate project requests and coordinate bounded render jobs."""

    VERSION = "1.0"

    def __init__(self, projects: ProjectService, jobs: RenderJobCoordinator):
        self.projects = projects
        self.jobs = jobs

    def project_from_request(
        self,
        body: dict[str, Any],
    ) -> tuple[dict[str, Any], list[str]]:
        return self.projects.request_to_project(
            body,
            allow_empty=False,
            require_sources=True,
        )

    def limits(self) -> dict[str, Any]:
        return self.jobs.limits()

    def page(self, *, limit: int | None = None, offset: int = 0) -> dict[str, Any]:
        return self.jobs.page(limit=limit, offset=offset)

    def get(self, job_id: str) -> dict[str, Any] | None:
        return self.jobs.get(job_id)

    def render(self, project: dict[str, Any]) -> dict[str, Any]:
        return self.jobs.render_project(project)

    def submit(self, project: dict[str, Any]) -> dict[str, Any]:
        return self.jobs.submit(project)

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        return self.jobs.cancel(job_id)

    def retry(self, job_id: str) -> dict[str, Any] | None:
        return self.jobs.retry(job_id)

    def shutdown(self, timeout: float = 5.0) -> dict[str, Any]:
        return self.jobs.shutdown(timeout=timeout)

    def metrics(self) -> dict[str, Any]:
        return self.jobs.metrics()
