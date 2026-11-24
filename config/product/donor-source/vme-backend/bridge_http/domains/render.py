"""Render-domain HTTP controller registrations."""
from __future__ import annotations

from ..controller_registry import ControllerRegistry, handler_method


def register(registry: ControllerRegistry) -> None:
    registry.register_many("render", {
        "render.get_render_jobs": handler_method("_handle_render_jobs_get"),
        "render.get_render_jobs_job_id": handler_method(
            "_handle_render_job_get", "job_id"
        ),
        "render.post_render": handler_method("_handle_render"),
        "render.post_render_jobs": handler_method("_handle_render_job_submit"),
        "render.post_render_jobs_job_id_cancel": handler_method(
            "_handle_render_job_cancel", "job_id"
        ),
        "render.post_render_jobs_job_id_retry": handler_method(
            "_handle_render_job_retry", "job_id"
        ),
    })
