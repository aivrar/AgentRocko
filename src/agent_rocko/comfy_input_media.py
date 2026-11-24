"""Known native Comfy file loaders and immutable library-media staging types.

Node names and fields follow the bundled Comfy schemas. Extensions need an
explicit adapter; an arbitrary node advertising an upload widget gets no bypass.
"""
from types import MappingProxyType


COMFY_INPUT_NODES = MappingProxyType({
    "LoadImage": ("image", frozenset({"image"})),
    "LoadImageMask": ("image", frozenset({"image"})),
    "LoadAudio": ("audio", frozenset({"audio", "video"})),
    "LoadVideo": ("file", frozenset({"video"})),
})
COMFY_INPUT_MEDIA = MappingProxyType({
    "image/png": (".png", "image"),
    "image/jpeg": (".jpg", "image"),
    "image/webp": (".webp", "image"),
    "image/gif": (".gif", "image"),
    "audio/wav": (".wav", "audio"),
    "audio/x-wav": (".wav", "audio"),
    "audio/flac": (".flac", "audio"),
    "audio/x-flac": (".flac", "audio"),
    "audio/mpeg": (".mp3", "audio"),
    "audio/ogg": (".ogg", "audio"),
    "audio/opus": (".opus", "audio"),
    "video/mp4": (".mp4", "video"),
    "video/webm": (".webm", "video"),
})
COMFY_INPUT_SUFFIXES = tuple(sorted({row[0] for row in COMFY_INPUT_MEDIA.values()}))
MAX_COMFY_INPUT_MEDIA_BYTES = 512 * 1024 * 1024
# Bound additional per-operation staging, counting repeated CAS inputs once.
MAX_COMFY_STAGED_INPUT_BYTES = 2 * 1024 * 1024 * 1024
