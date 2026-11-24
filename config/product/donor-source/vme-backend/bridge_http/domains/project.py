"""Project-domain HTTP controller registrations."""
from __future__ import annotations

from ..controller_registry import ControllerRegistry, handler_method


def register(registry: ControllerRegistry) -> None:
    registry.register_many("project", {
        "project.get_project_catalog": handler_method("_handle_project_catalog_get"),
        "project.get_project_current": handler_method("_handle_project_current_get"),
        "project.get_project_files": handler_method("_handle_project_files_get"),
        "project.get_project_schema": handler_method("_handle_project_schema_get"),
        "project.post_project_beat_reactors_apply": handler_method(
            "_handle_project_beat_reactors_apply"
        ),
        "project.post_project_clips_add": handler_method("_handle_project_clips_add"),
        "project.post_project_current": handler_method("_handle_project_current_post"),
        "project.post_project_delete": handler_method("_handle_project_delete"),
        "project.post_project_draft": handler_method("_handle_project_draft"),
        "project.post_project_import": handler_method("_handle_project_import"),
        "project.post_project_load": handler_method("_handle_project_load"),
        "project.post_project_patch": handler_method("_handle_project_patch"),
        "project.post_project_relink": handler_method("_handle_project_relink"),
        "project.post_project_render": handler_method("_handle_project_render"),
        "project.post_project_save": handler_method("_handle_project_save"),
        "project.post_project_subtitles_import": handler_method(
            "_handle_project_subtitles_import"
        ),
        "project.post_project_validate": handler_method("_handle_project_validate"),
    })
