"""Read-only inspection for callers that manage local model storage."""

from pathlib import Path

from .gguf_safety_scanner import scan_gguf_file


def inspect_gguf_model(path: Path) -> dict:
    """Inspect a caller-selected local file without opening any model runtime."""
    return scan_gguf_file(path)
