"""Bounded image preparation at the provider boundary; durable requests keep IDs."""

from __future__ import annotations

import base64
import io
import threading
import warnings
from collections.abc import Callable

from .product_artifacts import ProductArtifactStore

_WARNINGS_LOCK = threading.Lock()

MAX_IMAGE_SOURCE_BYTES = 25 * 1024 * 1024
MAX_IMAGE_SOURCE_PIXELS = 16_000_000
MODEL_IMAGE_MAX_SIDE = 512
# Conservative reserve for each bounded 512px frame. Exact provider token counts
# remain model-dependent; a provider context rejection is still authoritative.
IMAGE_CONTEXT_RESERVE = 4096
# Baby step 8: Pillow is loaded where an image is prepared, so a start on the image's own packages still serves.
IMAGE_PACKAGES_UNAVAILABLE = ("Image handling needs AR's Python packages, and they are not loaded in this start. "
                              "Nothing was sent to the model.")


def model_image_limits(context_tokens: int, image_count: int) -> tuple[int, int]:
    """Keep small-context routes usable and give larger routes more OCR detail."""
    return (1024, 8192) if context_tokens // max(1, image_count) >= 16384 else (512, 4096)


def _pillow():
    """Pillow for this call, or the route's own vision_unavailable refusal when it is not loaded."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        from .model_provider import ModelProviderError
        raise ModelProviderError("vision_unavailable", IMAGE_PACKAGES_UNAVAILABLE) from None
    return Image, ImageOps


def prepare_model_image(store: ProductArtifactStore, artifact_id: str, *, check_active: Callable[[], None], max_side: int = MODEL_IMAGE_MAX_SIDE) -> dict:
    if max_side not in (512, 1024):
        raise ValueError("image size must use a supported context bound")
    Image, ImageOps = _pillow()
    check_active()
    manifest = store.get(artifact_id)
    if manifest.media_type not in {"image/png", "image/jpeg", "image/webp"} or not 1 <= manifest.size_bytes <= MAX_IMAGE_SOURCE_BYTES:
        raise ValueError("Vision requires a PNG, JPEG or WebP artifact up to 25 MiB")
    _, path = store.resolve_verified_path(artifact_id)
    with _WARNINGS_LOCK, warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as opened:
            if (opened.format not in {"PNG", "JPEG", "WEBP"} or getattr(opened, "n_frames", 1) != 1
                    or opened.width * opened.height > MAX_IMAGE_SOURCE_PIXELS):
                raise ValueError("Vision requires one still image up to 16 megapixels")
            check_active()
            with ImageOps.exif_transpose(opened) as oriented:
                oriented.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                with oriented.convert("RGB") as image, io.BytesIO() as output:
                    image.save(output, format="JPEG", quality=90)
                    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    check_active()
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}}
