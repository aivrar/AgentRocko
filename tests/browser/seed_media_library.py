"""Seed a small isolated artifact catalog for Media UI qualification."""

from __future__ import annotations

import argparse
import base64
from pathlib import Path

from agent_rocko.product_artifacts import ProductArtifactStore


_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("state_root", type=Path)
    args = parser.parse_args()
    store = ProductArtifactStore(args.state_root / "artifacts")
    for index in range(27):
        body = (
            f"Agent Rocko Media Library sample {index:02d}\n" * (index + 1)
        ).encode("utf-8")
        store.put_bytes(
            body,
            media_type="text/plain",
            producer="agent-rocko.ui-qualification",
            operation_id=f"media-operation-{index:02d}",
            metadata={"sample_index": index, "label": f"Text sample {index:02d}"},
            provenance={"source": "ui-qualification"},
        )
    store.put_bytes(
        _PIXEL_PNG,
        media_type="image/png",
        producer="agent-rocko.ui-qualification",
        operation_id="media-image-preview",
        metadata={"width": 1, "height": 1, "label": "Preview pixel"},
        provenance={"source": "ui-qualification"},
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
