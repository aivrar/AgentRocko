"""FFmpeg graph/process service boundary for timeline rendering."""
from __future__ import annotations

from typing import Any, Callable, Protocol

import bridge_tools


class TimelineRenderer(Protocol):
    """Callable contract consumed by the render-job coordinator."""

    def __call__(
        self,
        clips: list[dict[str, Any]],
        transitions: list[dict[str, Any]],
        output: dict[str, Any],
        **options: Any,
    ) -> dict[str, Any]: ...


class FFmpegRenderService:
    """Adapter around the canonical filter-graph and process implementation."""

    VERSION = "1.0"

    def __init__(self, renderer: Callable[..., dict[str, Any]] | None = None):
        self._renderer = renderer or bridge_tools.render_timeline
        if not callable(self._renderer):
            raise TypeError("renderer must be callable")

    def render_timeline(
        self,
        clips: list[dict[str, Any]],
        transitions: list[dict[str, Any]],
        output: dict[str, Any],
        **options: Any,
    ) -> dict[str, Any]:
        return self._renderer(clips, transitions, output, **options)
