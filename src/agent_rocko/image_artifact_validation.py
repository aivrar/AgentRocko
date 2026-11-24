"""Bounded image signature checks over verified product artifacts.

This preserves TQ image_validate semantics without exposing local paths or
base64 in model context. It does not claim full image decoding or OCR.
"""
from __future__ import annotations

from collections.abc import Callable

from .product_artifacts import ProductArtifactStore

MAX_IMAGE_BYTES = 20 * 1024 * 1024
_SIGNATURES = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),
    "image/bmp": (b"BM",),
}


def validate_image_artifact(store: ProductArtifactStore, artifact_id: str, *,
                            cancel_check: Callable[[], bool] | None = None) -> dict:
    manifest = store.require(artifact_id)
    if manifest.media_type not in _SIGNATURES:
        raise ValueError("Image checks support PNG, JPEG, GIF, WebP and BMP")
    if not 1 <= manifest.size_bytes <= MAX_IMAGE_BYTES:
        raise ValueError("Image checks require a nonempty file of at most 20 MiB")
    manifest = store.verify(artifact_id, cancel_check=cancel_check)
    header = b"".join(store.iter_verified_range(manifest, end_exclusive=min(16, manifest.size_bytes),
                                               cancel_check=cancel_check))
    if (not any(header.startswith(signature) for signature in _SIGNATURES[manifest.media_type])
            or manifest.media_type == "image/webp" and header[8:12] != b"WEBP"):
        raise ValueError("Image header does not match its declared media type")
    return {"artifact_id": manifest.artifact_id, "sha256": manifest.sha256,
            "media_type": manifest.media_type, "size_bytes": manifest.size_bytes,
            "validation": "signature_and_integrity"}
