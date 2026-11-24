"""Typed hosted-media requests adapted from the Video Editor donor.

API credentials and billing are separate from CLI subscriptions. Capabilities
describe AR's bounded supported surface, not every provider SDK option.
"""
from __future__ import annotations

import hashlib
import json
import re

from .provider_credentials import parse_credential_ref

MAX_IMAGE_BYTES = 64 * 1024 * 1024
MAX_VIDEO_BYTES = 1024 * 1024 * 1024
MAX_INPUT_BYTES = 256 * 1024 * 1024
PROVIDER_ROOTS = {"openai": "https://api.openai.com/v1", "xai": "https://api.x.ai/v1"}
ASPECTS = ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3"]
IMAGE_ASPECTS = ASPECTS + ["2:1", "1:2", "19.5:9", "9:19.5", "20:9", "9:20", "auto"]
_ARTIFACT = re.compile(r"sha256:[0-9a-f]{64}\Z")


def _choice(values, default):
    return {"type": "choice", "values": values, "default": default}


def _integer(minimum, maximum, default):
    return {"type": "integer", "minimum": minimum, "maximum": maximum, "default": default}


def capabilities():
    image = {
        "count": _integer(1, 4, 1),
        "size": _choice(["auto", "1024x1024", "1536x1024", "1024x1536"], "1024x1024"),
        "quality": _choice(["auto", "low", "medium", "high"], "auto"),
        "output_format": _choice(["png", "jpeg", "webp"], "png"),
    }
    return {
        "schema_version": 1, "reviewed_on": "2026-09-27",
        "credential_source": "saved_provider_api_key", "cli_subscription_accepted": False,
        "providers": [
            {"id": "openai", "title": "OpenAI", "base_url": PROVIDER_ROOTS["openai"],
             "image": {"models": ["gpt-image-2", "gpt-image-1.5", "gpt-image-1", "gpt-image-1-mini"],
                       "default_model": "gpt-image-2", "modes": ["generate", "edit"],
                       "max_source_images": 16, "settings": image,
                       "model_settings": {"gpt-image-2": {"size": _choice(
                           ["auto", "1024x1024", "1536x1024", "1024x1536", "2048x2048",
                            "2048x1152", "3840x2160", "2160x3840"], "1024x1024")}}},
             "video": {"available": False, "reason": "Sora and the Videos API were retired on 2026-09-24."}},
            {"id": "xai", "title": "xAI Imagine", "base_url": PROVIDER_ROOTS["xai"],
             "image": {"models": ["grok-imagine-image-2.0", "grok-imagine-image-quality", "grok-imagine-image"],
                       "default_model": "grok-imagine-image-2.0", "modes": ["generate", "edit"],
                       "max_source_images": 3,
                       "settings": {"count": _integer(1, 4, 1), "aspect_ratio": _choice(IMAGE_ASPECTS, "16:9"),
                                    "resolution": _choice(["1k", "2k"], "1k")}},
             "video": {"available": True, "models": ["grok-imagine-video", "grok-imagine-video-1.5"],
                       "default_model": "grok-imagine-video", "modes": ["generate", "image_to_video", "reference_to_video", "edit", "extend"],
                       "max_source_images": 7,
                       "model_modes": {"grok-imagine-video-1.5": ["generate", "image_to_video", "reference_to_video"]},
                       "mode_settings": {"edit": {}, "extend": {"duration": _integer(2, 10, 6)},
                                         "reference_to_video": {"duration": _integer(1, 10, 5)}},
                       "mode_setting_keys": {"edit": [], "extend": ["duration"]},
                       "model_settings": {"grok-imagine-video": {"resolution": _choice(["480p", "720p"], "720p")}},
                       "settings": {"aspect_ratio": _choice(ASPECTS, "16:9"),
                                    "resolution": _choice(["480p", "720p", "1080p"], "720p"),
                                    "duration": _integer(1, 15, 5)}}},
        ],
        "limits": {"prompt_characters": 8000, "input_bytes": MAX_INPUT_BYTES,
                   "image_bytes": MAX_IMAGE_BYTES, "video_bytes": MAX_VIDEO_BYTES,
                   "timeout_seconds": {"minimum": 60, "maximum": 3600, "default": 1200}},
        "cancellation": "Stops local waiting and import; submitted provider work may still run and incur charges.",
    }


def normalize_request(value):
    required = {"provider", "kind", "mode", "prompt", "credential_ref", "billing_confirmed"}
    optional = {"model", "settings", "source_artifact_ids", "timeout_seconds"}
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
        raise ValueError("Hosted media request fields are invalid")
    if value["billing_confirmed"] is not True:
        raise ValueError("Confirm that this provider API request may incur charges")
    providers = {row["id"]: row for row in capabilities()["providers"]}
    provider = value["provider"]
    if not isinstance(provider, str) or provider not in providers:
        raise ValueError("Choose OpenAI or xAI API credentials")
    kind = value["kind"]
    if kind not in ("image", "video"):
        raise ValueError("Media kind must be image or video")
    caps = providers[provider][kind]
    if caps.get("available") is False:
        raise ValueError(caps["reason"])
    mode = value["mode"]
    model = value.get("model", caps["default_model"])
    if (not isinstance(model, str) or model not in caps["models"] or not isinstance(mode, str)
            or mode not in caps.get("model_modes", {}).get(model, caps["modes"])):
        raise ValueError("Unsupported hosted media model or mode")
    prompt = value["prompt"]
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000 or "\x00" in prompt:
        raise ValueError("Prompt must contain 1-8000 characters")
    credential_provider, _ = parse_credential_ref(value["credential_ref"])
    if credential_provider != provider:
        raise ValueError("Saved API key must belong to the selected provider")
    sources = value.get("source_artifact_ids", [])
    if (not isinstance(sources, list) or len(sources) > 16
            or any(not isinstance(s, str) or _ARTIFACT.fullmatch(s) is None for s in sources)
            or len(set(sources)) != len(sources)):
        raise ValueError("Source images or videos must be distinct saved artifact IDs")
    low, high = (0, 0) if mode == "generate" else (1, caps["max_source_images"])
    if kind == "video" and mode != "reference_to_video" and mode != "generate":
        low = high = 1
    if not low <= len(sources) <= high:
        raise ValueError(f"{mode} requires {low}-{high} source artifacts")
    settings = value.get("settings", {})
    definitions = {**caps["settings"], **caps.get("model_settings", {}).get(model, {})}
    definitions.update(caps.get("mode_settings", {}).get(mode, {}))
    if mode in caps.get("mode_setting_keys", {}):
        definitions = {key: spec for key, spec in definitions.items() if key in caps["mode_setting_keys"][mode]}
    if not isinstance(settings, dict) or set(settings) - set(definitions):
        raise ValueError("Settings contain unsupported provider parameters")
    accepted = {}
    for key, spec in definitions.items():
        supplied = settings.get(key, spec["default"])
        if spec["type"] == "choice":
            if supplied not in spec["values"]:
                raise ValueError(f"Unsupported {key}")
        elif type(supplied) is not int or not spec["minimum"] <= supplied <= spec["maximum"]:
            raise ValueError(f"{key} is outside its supported range")
        accepted[key] = supplied
    if kind == "video":
        if model == "grok-imagine-video" and accepted.get("resolution") == "1080p":
            raise ValueError("1080p requires grok-imagine-video-1.5")
        if mode == "extend" and not 2 <= accepted["duration"] <= 10:
            raise ValueError("Video extension duration must be 2-10 seconds")
        if mode == "reference_to_video" and accepted["duration"] > 10:
            raise ValueError("Reference video duration must not exceed 10 seconds")
    timeout = value.get("timeout_seconds", 1200)
    if type(timeout) is not int or not 60 <= timeout <= 3600:
        raise ValueError("Media timeout must be 60-3600 seconds")
    return {"schema_version": 1, "provider": provider, "kind": kind, "mode": mode, "model": model,
            "prompt": prompt.strip(), "credential_ref": value["credential_ref"], "billing_confirmed": True,
            "source_artifact_ids": list(sources), "settings": accepted, "timeout_seconds": timeout}


def request_sha256(request):
    return hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
