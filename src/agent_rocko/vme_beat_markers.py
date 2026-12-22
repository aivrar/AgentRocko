"""Verified analyzed beat markers for timeline editing, not model execution."""

from collections.abc import Callable, Mapping
from typing import Any

from .product_artifacts import ProductArtifactCancellationError, ProductArtifactStore
from .vme_beat_artifacts import load_vme_beat_attachments

MAX_EDIT_BEAT_MARKERS = 20_000


def analyzed_beat_markers(
    project: Mapping[str, Any], artifacts: ProductArtifactStore, source_id: str,
    *, limit: int = 500, cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_EDIT_BEAT_MARKERS:
        raise ValueError("Beat marker limit must be between 1 and 20000")
    timeline = project.get("timeline", {})
    raw_sources = timeline.get("beat_sources") if isinstance(timeline, Mapping) else None
    sources = (
        [s for s in raw_sources if isinstance(s, Mapping) and s.get("id") == source_id]
        if isinstance(raw_sources, (list, tuple))
        else []
    )
    if (
        len(sources) != 1
        or not isinstance(sources[0].get("mode"), str)
        or sources[0]["mode"] not in {"audio_clip", "audio_track"}
    ):
        raise ValueError("Choose one analyzed audio clip or audio track beat source")
    # Read only the selected source; an unrelated unfinished attachment must not
    # block it. The existing qualifier still checks all selected members, CAS
    # bytes, producer receipts, exact source identities and source in/out points.
    selected = {**project, "timeline": {**timeline, "beat_sources": sources}}
    loaded = load_vme_beat_attachments(selected, artifacts, cancel_check=cancel_check)
    markers: dict[float, dict[str, Any]] = {}
    priority = {"beat": 0, "strong": 1, "downbeat": 2}
    for member in loaded.attachments:
        for index, event in enumerate(member.events):
            if cancel_check is not None and index % 256 == 0 and cancel_check():
                raise ProductArtifactCancellationError("Beat marker projection cancelled")
            # Same alignment as the render compiler's analyzed beat reactors.
            time = member.source_timeline_start + event.time - member.source_in_time + member.offset
            if not 0 <= time <= 86400:
                continue
            time = round(time, 6)
            previous = markers.get(time)
            if previous is None:
                if len(markers) >= MAX_EDIT_BEAT_MARKERS:
                    raise ValueError("This source exceeds 20000 timeline beats; shorten its audio clips")
                markers[time] = {"time": time, "strength": event.strength, "kind": event.kind}
            else:
                previous["strength"] = max(previous["strength"], event.strength)
                if priority[event.kind] > priority[previous["kind"]]:
                    previous["kind"] = event.kind
    events = [markers[time] for time in sorted(markers)]
    return {
        "source_id": source_id, "source_mode": sources[0]["mode"],
        "events": events[:limit], "total_events": len(events), "truncated": len(events) > limit,
        "qualified": True, "paths_exposed": False, "executes": False,
    }
