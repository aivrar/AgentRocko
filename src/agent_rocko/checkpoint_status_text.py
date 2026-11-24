"""Deterministic human-readable rendering for checkpoint status payloads."""

from __future__ import annotations

import json
from typing import Any, Mapping


def render_status_text(status: Mapping[str, Any]) -> str:
    """Render the adapter's JSON-serializable status data without inventing facts."""
    lines: list[str] = []

    labels = (
        ("operation_status", "Operation status"),
        ("progress", "Progress"),
        ("resumable", "Resumable"),
        ("session", "Session"),
        ("operation_type", "Operation type"),
        ("work_path", "Work path"),
    )
    for key, label in labels:
        if key in status and status[key] is not None:
            value = status[key]
            if key == "progress":
                value = f"{value}%"
            lines.append(f"{label}: {value}")

    if status.get("assignment") is not None:
        assignment = status["assignment"]
        rendered = json.dumps(assignment, ensure_ascii=False, sort_keys=True, separators=(", ", ": "))
        lines.append(f"Assignment: {rendered}")
    if status.get("inspected_paths"):
        lines.append("Inspection paths:")
        lines.extend(f"- {path}" for path in status["inspected_paths"])
    if status.get("receipt_ids"):
        lines.append("Completion receipt IDs:")
        lines.extend(f"- {receipt_id}" for receipt_id in status["receipt_ids"])

    return "\n".join(lines)

