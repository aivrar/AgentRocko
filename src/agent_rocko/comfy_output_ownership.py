"""Operation-specific names for audited Comfy save nodes.

Only the save stage changes identity; expensive upstream sampling stays cacheable.
Unknown nodes and linked filename inputs retain their original behavior and files.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

OWNED_SAVE_TYPES = frozenset({
    "SaveImage", "SaveAnimatedWEBP", "SaveAnimatedPNG", "SaveAudio",
    "SaveAudioMP3", "SaveAudioOpus", "SaveWEBM", "SaveVideo",
})
MAX_OWNED_OUTPUTS = 256


def output_prefix(operation_id: str, node_id: str) -> str:
    operation = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()
    node = hashlib.sha256(node_id.encode("utf-8")).hexdigest()[:32]
    return f"ar-output-{operation}/{node}"


def bind_output_names(workflow: dict[str, Any], operation_id: str) -> list[str]:
    """Bind a private cloned graph and return its explicitly owned save nodes."""
    owned = []
    for node_id, node in workflow.items():
        inputs = node.get("inputs")
        if (node.get("class_type") in OWNED_SAVE_TYPES
                and isinstance(inputs, dict)
                and isinstance(inputs.get("filename_prefix", ""), str)):
            inputs["filename_prefix"] = output_prefix(operation_id, node_id)
            owned.append(node_id)
    return owned


def owned_output(operation_id: str, nodes: list[str], descriptor: Mapping[str, Any]) -> bool:
    node_id = descriptor.get("node_id")
    if node_id not in nodes or descriptor.get("storage_type") != "output":
        return False
    folder, name = output_prefix(operation_id, node_id).split("/")
    filename = descriptor.get("filename")
    return (descriptor.get("subfolder") == folder
            and isinstance(filename, str) and filename.startswith(name + "_"))
