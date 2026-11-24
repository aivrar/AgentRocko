"""Project repository and domain-service adapters.

The mature normalization and atomic persistence implementation remains in
``bridge_project``.  These adapters give controllers a small, injectable
interface so HTTP code no longer depends on that module's file-layout details.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import bridge_project


ProjectConflictError = bridge_project.ProjectConflictError


class ProjectRepository:
    """Own project, draft, and project-owned media persistence operations."""

    VERSION = "1.0"

    def list_files(self, *, lightweight: bool = False) -> list[dict[str, Any]]:
        return bridge_project.list_project_files(lightweight=lightweight)

    def current_path(self) -> Path:
        return bridge_project.CURRENT_PROJECT_PATH

    def named_file(self, name: str) -> Path:
        return bridge_project.named_project_file(self.sanitize_name(name))

    def sanitize_name(self, name: str) -> str:
        return bridge_project._sanitize_project_name(str(name))

    def load_current_details(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return bridge_project.load_project_with_recovery_details()

    def load_details(
        self,
        path: str | None = None,
        name: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        return bridge_project.load_project_with_recovery_details(path, name)

    def load(
        self,
        path: str | None = None,
        name: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        return bridge_project.load_project_with_recovery(path, name)

    def load_file(
        self,
        path: str | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        return bridge_project.load_project_file(path, name)

    def save_current(self, project: dict[str, Any], **options: Any) -> dict[str, Any]:
        return bridge_project.save_current_project(project, **options)

    def save_named(
        self,
        project: dict[str, Any],
        name: str,
        **options: Any,
    ) -> dict[str, Any]:
        return bridge_project.save_named_project(project, name, **options)

    def delete_named(self, names: list[str]) -> dict[str, Any]:
        return bridge_project.delete_named_projects(names)

    def import_project(
        self,
        source_path: str,
        name: str | None = None,
        **options: Any,
    ) -> dict[str, Any]:
        return bridge_project.import_project(source_path, name, **options)

    def save_draft(
        self,
        draft_id: str | None,
        payload: dict[str, Any],
        **options: Any,
    ) -> dict[str, Any]:
        return bridge_project.save_recovery_draft(draft_id, payload, **options)

    def load_draft(self, draft_id: str | None, **options: Any) -> dict[str, Any]:
        return bridge_project.load_recovery_draft(draft_id, **options)

    def clear_draft(self, draft_id: str | None, **options: Any) -> dict[str, Any]:
        return bridge_project.clear_recovery_draft(draft_id, **options)

    def project_dir(
        self,
        path: str | None = None,
        name: str | None = None,
    ) -> Path:
        return bridge_project.project_dir_for_locator(path, name)

    def resolve_owned_path(
        self,
        path: str,
        *,
        project_dir: Path | None = None,
    ) -> str | None:
        return bridge_project._resolve_project_path(path, project_dir=project_dir)

    def ensure_current(self) -> Path:
        return bridge_project.ensure_current_project()

    def metrics(self) -> dict[str, Any]:
        return bridge_project.project_persistence_metrics()


class ProjectService:
    """Project schema/normalization operations above the repository boundary."""

    VERSION = "1.0"

    def __init__(self, repository: ProjectRepository):
        self.repository = repository

    def catalog(self) -> dict[str, Any]:
        return bridge_project.project_api_catalog()

    def request_to_project(
        self,
        body: dict[str, Any],
        *,
        allow_empty: bool = True,
        require_sources: bool = True,
    ) -> tuple[dict[str, Any], list[str]]:
        return bridge_project.request_to_project(
            body,
            allow_empty=allow_empty,
            require_sources=require_sources,
        )

    def normalize(
        self,
        project: dict[str, Any],
        *,
        allow_empty: bool = True,
        require_sources: bool = True,
        project_dir: Path | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        return bridge_project.normalize_project(
            project,
            allow_empty=allow_empty,
            require_sources=require_sources,
            project_dir=project_dir,
        )

    def apply_patch(
        self,
        project: dict[str, Any],
        operations: Any,
    ) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
        return bridge_project.apply_project_patch(project, operations)

    def apply_beat_reactors(
        self,
        project: dict[str, Any],
        body: dict[str, Any],
        **options: Any,
    ) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
        return bridge_project.apply_beat_reactors(project, body, **options)

    def render_payload(
        self,
        project: dict[str, Any],
        **options: Any,
    ) -> tuple[dict[str, Any], list[str]]:
        return bridge_project.project_to_render_payload(project, **options)
