"""Guarded control tools for the local media-app mesh.

The orchestrator should not guess ports, scrape random localhost services, or
spray shell probes when coordinating TTS, video, and image-generation apps.
These tools expose a small, configured, token-aware HTTP bridge to the apps in
``app_integrations.json``.
"""
from __future__ import annotations

import json
import os
import re
import time
import ipaddress
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Any, Iterable

from agent.agent_errors import CODE_BLOCKED, CODE_UPSTREAM, CODE_VALIDATION, ToolError
from agent.agent_tools import register_tool
from tools.app_capability_tools import _discover_apps, _normalize_url

MAX_RESPONSE_CHARS = int(os.environ.get("TQ_MEDIA_MESH_MAX_RESPONSE_CHARS", "24000"))
MAX_JSON_RESPONSE_CHARS = int(os.environ.get("TQ_MEDIA_MESH_MAX_JSON_RESPONSE_CHARS", "4000000"))

_WINDOWS_COMPANION_RELAY_PORTS = {
    "mediabuddy": ("TQ_MEDIABUDDY_RELAY_PORT", 15000),
    "video": ("TQ_VIDEO_EDITOR_RELAY_PORT", 19764),
}
_ACTIVE_WINDOWS_RELAYS: dict[tuple[str, int], int] = {}

DEFAULT_VIDEO_WIDTH = 1920
DEFAULT_VIDEO_HEIGHT = 1080
DEFAULT_VIDEO_FPS = 30
MAX_VIDEO_PLAN_SCENES = 24

_APP_ALIASES = {
    "tts": "tts",
    "tts server": "tts",
    "tts_server": "tts",
    "speech": "tts",
    "voice": "tts",
    "video": "video",
    "video maker": "video",
    "video maker editor": "video",
    "video_maker_editor": "video",
    "video-maker-editor": "video",
    "vme": "video",
    "omni": "omni",
    "omni studio": "omni",
    "omni_studio": "omni",
    "comfy": "omni",
    "comfyui": "omni",
    "mediabuddy": "mediabuddy",
    "media buddy": "mediabuddy",
    "media_buddy": "mediabuddy",
    "imagebuddy": "mediabuddy",
    "image buddy": "mediabuddy",
    "image_buddy": "mediabuddy",
    "stock": "mediabuddy",
    "stock media": "mediabuddy",
}

_REGISTRY_NAMES = {
    "tts": ("tts_server",),
    "video": ("video_maker_editor",),
    "omni": ("omni_studio",),
    "mediabuddy": ("mediabuddy", "media_buddy", "imagebuddy", "image_buddy"),
}

_ALLOWED_PATH_PREFIXES = {
    "tts": (
        "/health",
        "/api/about",
        "/api/capabilities",
        "/api/config",
        "/api/devices",
        "/api/diagnostics",
        "/api/jobs",
        "/api/models",
        "/api/models/status",
        "/api/peers",
        "/api/ready",
        "/api/schema/tts",
        "/api/setup/",
        "/api/setup/status",
        "/api/shutdown",
        "/api/tts/",
        "/api/voices",
        "/api/workers",
    ),
    "video": (
        "/api/live",
        "/api/capabilities",
        "/api/system",
        "/api/shutdown",
        "/api/models",
        "/api/render/jobs",
        "/api/project/",
        "/api/media/",
        "/api/audio/",
        "/api/gpu/",
        "/api/tts/",
    ),
    "omni": (
        "/health",
        "/api/capabilities",
        "/api/session",
        "/api/config",
        "/api/devices",
        "/api/system/",
        "/api/workers",
        "/api/chat/",
        "/api/comfy",
        "/api/audio_lab",
        "/api/ace_step",
        "/api/workflows",
        "/api/workflow-templates",
        "/api/setup",
        "/api/assets",
        "/api/registry",
        "/api/jobs",
        "/api/search",
        "/api/variants",
        "/api/outputs",
        "/v1/",
    ),
    "mediabuddy": (
        "/api/v1/status",
        "/api/v1/stats",
        "/api/v1/images",
        "/api/v1/search",
        "/api/v1/download",
        "/api/v1/tasks",
        "/api/v1/topics",
        "/api/v1/vision",
        "/api/v1/combo",
    ),
}

_DESTRUCTIVE_TERMS = (
    "abort",
    "cancel",
    "clear",
    "delete",
    "kill",
    "remove",
    "reset",
    "shutdown",
    "stop",
    "uninstall",
    "unload",
)

_SECRET_KEY_RE = re.compile(r"(token|secret|api[_-]?key|authorization|password|credential)", re.I)
_NON_SECRET_TOKEN_KEYS = {
    "change_token",
    "current_change_token",
    "expected_change_token",
}
_LARGE_INLINE_VALUE_RE = re.compile(r"(audio|image|video|media|file)?_?base64$|^b64$|^data_url$", re.I)
_VIDEO_TOKEN_RE = re.compile(
    r"window\.__BRIDGE_TOKEN\s*=\s*([\"'])(?P<token>[A-Za-z0-9._~+\-/=]{16,})\1"
)
_SAFE_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_SAFE_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_SAFE_COMFY_CATEGORY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_SAFE_BLUEPRINT_FILENAME_RE = re.compile(r"^[^/\\]{1,180}\.json$")
_MEDIABUDDY_FILE_URL_RE = re.compile(r"/api/v1/images/([^/?#]+)/file(?:[?#].*)?$")


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=True, sort_keys=True)


def _cap_text(text: str, limit: int = MAX_RESPONSE_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n<truncated {len(text) - limit} chars>"


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            normalized_key = str(key).strip().lower()
            if normalized_key in _NON_SECRET_TOKEN_KEYS:
                # Video Maker uses these opaque revision identifiers for
                # optimistic concurrency, not authentication. Redacting them
                # makes every safe follow-up mutation fail with HTTP 409.
                out[key] = _redact(item)
            elif _SECRET_KEY_RE.search(str(key)):
                out[key] = "<redacted>" if item else item
            elif _LARGE_INLINE_VALUE_RE.search(str(key)):
                if isinstance(item, str) and item:
                    out[key] = f"<omitted {len(item)} chars>"
                else:
                    out[key] = "<omitted>"
            else:
                out[key] = _redact(item)
        return out
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _safe_load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8", errors="ignore"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _win_path_to_current_os(raw: str) -> Path:
    if os.name == "nt":
        match = re.match(r"^/mnt/([A-Za-z])/(.*)$", raw.replace("\\", "/"))
        if match:
            drive = match.group(1).upper()
            rest = match.group(2).replace("/", "\\")
            return Path(f"{drive}:\\{rest}")
        return Path(raw)
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", raw)
    if match:
        drive = match.group(1).lower()
        rest = match.group(2).replace("\\", "/")
        return Path(f"/mnt/{drive}/{rest}")
    return Path(raw)


def _path_exists_current_os(raw: str) -> bool:
    try:
        return _win_path_to_current_os(raw).expanduser().exists()
    except OSError:
        return False


def _registry_dirs(fallback_dirs: Iterable[Path] = ()) -> Iterable[Path]:
    seen: set[str] = set()
    candidates: list[Path] = []
    for raw in os.environ.get("TQ_APPHUB_REGISTRY", "").split(os.pathsep):
        if raw.strip():
            candidates.append(_win_path_to_current_os(raw.strip()).expanduser())
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(_win_path_to_current_os(local) / "AppHub" / "registry")
    profile = os.environ.get("USERPROFILE")
    if profile:
        candidates.append(_win_path_to_current_os(profile) / "AppData" / "Local" / "AppHub" / "registry")
    if os.name != "nt":
        xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        candidates.append(Path(xdg) / "AppHub" / "registry")
        username = os.environ.get("USERNAME") or os.environ.get("USER")
        if username:
            candidates.append(Path("/mnt/c/Users") / username / "AppData" / "Local" / "AppHub" / "registry")
        users_root = Path("/mnt/c/Users")
        try:
            candidates.extend(
                child / "AppData" / "Local" / "AppHub" / "registry"
                for child in users_root.iterdir()
                if child.is_dir()
            )
        except OSError:
            pass
    candidates.extend(fallback_dirs)
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        yield path


def _read_registry_entries(
    names: Iterable[str], fallback_dirs: Iterable[Path] = (),
) -> list[tuple[dict, str, int]]:
    """Return every distinct registry publication, newest first.

    Companion apps can legitimately have a source bridge and an installed
    portable bridge alive at the same time.  Keeping the full set lets typed
    callers bind a request to one instance instead of silently following the
    most recently touched registry file.
    """
    matches: list[tuple[int, int, dict, str]] = []
    directory_rank = 0
    for directory in _registry_dirs(fallback_dirs):
        for name in names:
            path = directory / f"{name}.json"
            data = _safe_load_json(path)
            if data:
                try:
                    modified_ns = path.stat().st_mtime_ns
                except OSError:
                    modified_ns = 0
                # Multiple runtimes may publish the same app identity (for
                # example a source/WSL VME and the native portable VME). A
                # crashed runtime can leave a valid-looking registry record,
                # so directory order alone is not an activity signal. Prefer
                # the most recently written record, with the original search
                # order retained as a deterministic tie-breaker.
                matches.append((modified_ns, -directory_rank, data, str(path)))
        directory_rank += 1
    matches.sort(key=lambda item: item[:2], reverse=True)
    return [(data, source, modified_ns) for modified_ns, _rank, data, source in matches]


def _read_registry_entry(names: Iterable[str], fallback_dirs: Iterable[Path] = ()) -> tuple[dict, str]:
    matches = _read_registry_entries(names, fallback_dirs)
    if matches:
        data, source, _modified_ns = matches[0]
        return data, source
    return {}, ""


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _filename_slug(value: str, fallback: str = "video") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return slug[:80] or fallback


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _clamp_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _derive_video_title(brief: str, title: str = "") -> str:
    raw_title = str(title or "").strip()
    if raw_title:
        return raw_title[:120]
    text = _slug(brief)
    if "existential" in text and ("crisis" in text or "dread" in text):
        return "The Question That Would Not End"
    if "scary" in text or "suspense" in text or "horror" in text:
        return "The Sound Behind the Thought"
    words = [w for w in re.split(r"\s+", str(brief or "").strip()) if w]
    if not words:
        return "Untitled Video"
    candidate = " ".join(words[:8]).strip(" .,:;!?")
    return candidate[:1].upper() + candidate[1:]


def _infer_video_tone(brief: str, style: str = "") -> str:
    explicit = str(style or "").strip()
    if explicit:
        return explicit[:160]
    text = _slug(brief)
    if any(word in text for word in ("scary", "horror", "suspense", "psychological", "existential")):
        return "psychological suspense, restrained horror, intimate dread"
    if any(word in text for word in ("tutorial", "explain", "educational", "guide")):
        return "clear, precise, educational"
    if any(word in text for word in ("cinematic", "movie", "trailer")):
        return "cinematic, dramatic, polished"
    return "cinematic, focused, polished"


def _needs_research(brief: str) -> bool:
    text = _slug(brief)
    return any(
        token in text
        for token in (
            "research",
            "sources",
            "cite",
            "current",
            "news",
            "history",
            "documentary",
            "facts",
            "case study",
            "compare",
        )
    )


def _split_duration(duration_s: int, scene_count: int) -> list[float]:
    if scene_count <= 0:
        return []
    base = round(float(duration_s) / float(scene_count), 2)
    durations = [base for _ in range(scene_count)]
    drift = round(float(duration_s) - sum(durations), 2)
    durations[-1] = round(durations[-1] + drift, 2)
    return durations


def _background_for_tone(text: str) -> dict[str, Any]:
    tone = _slug(text)
    if any(word in tone for word in ("scary", "horror", "suspense", "psychological", "existential", "dread")):
        return {
            "color": "#08070b",
            "opacity": 1.0,
            "pattern": "scanlines",
            "pattern_opacity": 0.18,
            "grain": 0.22,
            "animation": "shimmer",
            "speed": 0.22,
        }
    if any(word in tone for word in ("educational", "tutorial", "explain", "guide")):
        return {
            "color": "#101418",
            "opacity": 1.0,
            "pattern": "grid",
            "pattern_opacity": 0.12,
            "grain": 0.08,
            "animation": "slow_drift",
            "speed": 0.16,
        }
    return {
        "color": "#090b10",
        "opacity": 1.0,
        "pattern": "diagonal",
        "pattern_opacity": 0.12,
        "grain": 0.12,
        "animation": "slow_drift",
        "speed": 0.18,
    }


def _scene_template(brief: str, tone: str, index: int, scene_count: int) -> dict[str, str]:
    text = _slug(brief)
    psychological = any(word in text for word in ("existential", "psychological", "identity", "dread", "crisis"))
    horror = any(word in text for word in ("scary", "horror", "suspense", "haunted", "terrifying"))
    if psychological or horror:
        beats = [
            (
                "Inciting Doubt",
                "A quiet room, a single human figure frozen between ordinary objects that feel subtly wrong.",
                "The first sign is not a scream. It is the moment a familiar room stops agreeing with you.",
                "slow push-in, shallow depth of field",
            ),
            (
                "The Pattern",
                "Reflections and clocks repeat in impossible ways, suggesting the mind has found a hidden loop.",
                "You search for one thought that belongs to you, and every thought answers in someone else's voice.",
                "locked-off symmetry with creeping zoom",
            ),
            (
                "Loss of Self",
                "A hallway stretches beyond normal perspective while handwritten questions crawl across the walls.",
                "If every memory can be doubted, the question becomes unbearable: who is doing the doubting?",
                "wide lens distortion, slow lateral drift",
            ),
            (
                "The Answer Refuses",
                "A face half-lit by cold window light, surrounded by empty chairs as if an audience just left.",
                "The mind demands an ending, but existence offers only another door and a handle already turning.",
                "handheld micro-shake, dim practical light",
            ),
            (
                "Threshold",
                "A dark doorway breathing with faint light, dust floating like static in the air.",
                "You step forward because the silence behind you has become louder than whatever waits ahead.",
                "slow dolly through the doorway",
            ),
            (
                "Afterimage",
                "The room returns to normal, except one object is missing and the shadow remains.",
                "Morning arrives, but certainty does not. Some questions survive because they have learned your name.",
                "still frame, almost imperceptible zoom",
            ),
        ]
    else:
        beats = [
            (
                "Hook",
                f"A strong visual opening that introduces the subject: {brief}.",
                f"Here is the promise: {brief}.",
                "clean establishing shot",
            ),
            (
                "Context",
                "A concise sequence of supporting images that makes the stakes obvious.",
                "To understand why it matters, start with the forces already in motion.",
                "measured pan, clear composition",
            ),
            (
                "Development",
                "The central idea is broken into visual steps with clear pacing.",
                "The pattern becomes easier to see once each piece is placed in order.",
                "medium shots, steady cadence",
            ),
            (
                "Turn",
                "A contrasting image reframes the main idea and raises the energy.",
                "Then the story changes shape, and the obvious answer is no longer enough.",
                "push-in with stronger contrast",
            ),
            (
                "Resolution",
                "The visual language settles into a confident closing sequence.",
                "What remains is the practical lesson and the reason to remember it.",
                "slow pullback, composed ending",
            ),
        ]
    title, visual, narration, camera = beats[min(index, len(beats) - 1)]
    if scene_count > len(beats) and index >= len(beats):
        title = f"Expansion {index + 1}"
        visual = f"A cinematic supporting shot for {brief}, matching the established {tone} tone."
        narration = f"The idea deepens, adding one more pressure point to the central theme of {brief}."
        camera = "controlled cinematic movement"
    return {
        "title": title,
        "visual_prompt": visual,
        "narration": narration,
        "camera": camera,
    }


def _fit_narration_to_duration(text: str, duration_s: float) -> str:
    """Keep generated narration close to the requested scene duration."""
    words = str(text or "").split()
    if not words:
        return ""
    # Natural narration is roughly 2-2.5 words/sec. Leave a little air so
    # subtitles and visuals do not stretch far past short requested durations.
    max_words = max(4, int(float(duration_s or 0.0) * 2.1))
    if len(words) <= max_words:
        return " ".join(words)
    trimmed = " ".join(words[:max_words]).rstrip(" ,;:")
    return trimmed + "."


def _build_video_manifest(
    task_description: str,
    *,
    title: str = "",
    duration_s: int = 60,
    scene_count: int = 0,
    style: str = "",
    aspect_ratio: str = "16:9",
    include_research: bool | None = None,
) -> dict[str, Any]:
    brief = str(task_description or "").strip()
    if not brief:
        raise ToolError(CODE_VALIDATION, "task_description is required")
    duration_s = _clamp_int(duration_s, 15, 5, 3600)
    if scene_count <= 0:
        scene_count = max(3, min(MAX_VIDEO_PLAN_SCENES, round(duration_s / 8)))
    scene_count = _clamp_int(scene_count, 6, 1, MAX_VIDEO_PLAN_SCENES)
    tone = _infer_video_tone(brief, style)
    title = _derive_video_title(brief, title)
    slug = _filename_slug(title, "video")
    research = _needs_research(brief) if include_research is None else bool(include_research)
    durations = _split_duration(duration_s, scene_count)
    scenes: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, scene_duration in enumerate(durations):
        template = _scene_template(brief, tone, idx, scene_count)
        narration = _fit_narration_to_duration(
            template["narration"],
            scene_duration,
        )
        start = round(cursor, 2)
        end = round(cursor + scene_duration, 2)
        scenes.append({
            "id": f"scene_{idx + 1:02d}",
            "title": template["title"],
            "start_s": start,
            "end_s": end,
            "duration_s": scene_duration,
            "narration": narration,
            "caption": template["title"],
            "visual_prompt": (
                f"{template['visual_prompt']} Tone: {tone}. High detail, coherent lighting, "
                "no text baked into the image."
            ),
            "negative_prompt": "low quality, illegible text, watermark, distorted hands, extra faces",
            "camera": template["camera"],
            "effects": [
                {"type": "cinematic", "amount": 0.65},
                {"type": "vignette", "amount": 0.35},
                {"type": "grain", "amount": 0.18},
            ],
            "transition_out": "fadeblack" if idx in (0, scene_count - 2) else "dissolve",
            "audio_cues": ["low ambience", "subtle impact"] if idx in (0, scene_count - 1) else ["low ambience"],
        })
        cursor = end

    narration_text = "\n\n".join(scene["narration"] for scene in scenes)
    project = _manifest_to_video_project({
        "production": {
            "title": title,
            "slug": slug,
            "brief": brief,
            "tone": tone,
            "duration_s": duration_s,
            "width": DEFAULT_VIDEO_WIDTH,
            "height": DEFAULT_VIDEO_HEIGHT,
            "fps": DEFAULT_VIDEO_FPS,
        },
        "scenes": scenes,
    })
    return {
        "ok": True,
        "schema": "tq.media.video.production",
        "version": 1,
        "production": {
            "title": title,
            "slug": slug,
            "brief": brief,
            "tone": tone,
            "background": _background_for_tone(f"{brief} {tone}"),
            "duration_s": duration_s,
            "scene_count": scene_count,
            "aspect_ratio": aspect_ratio,
            "width": DEFAULT_VIDEO_WIDTH,
            "height": DEFAULT_VIDEO_HEIGHT,
            "fps": DEFAULT_VIDEO_FPS,
        },
        "research_plan": {
            "needed": research,
            "delegate_to": "BraveAuto or web tools",
            "queries": [
                f"{brief} background",
                f"{brief} visual references",
                f"{brief} audience expectations",
            ] if research else [],
            "acceptance": "Collect source notes before final script if factual claims are included.",
        },
        "resource_policy": {
            "status_first": True,
            "watch_vram_before_load": True,
            "load_one_heavy_media_stack_at_a_time": True,
            "capture_artifacts_to_disk_before_unload": True,
            "unload_after_each_media_stage": True,
            "preferred_order": [
                "TTS narration",
                "Omni/Comfy visual assets",
                "Omni Audio Lab / ACE-Step music and SFX when higher quality is needed",
                "Video Maker lightweight music/effects and assembly/render",
                "Video Maker assembly/render",
            ],
            "notes": (
                "Treat TTS, Comfy/Omni visuals, Omni audio generation, and final render as separate "
                "VRAM residency windows. Do not keep a generation model loaded after its "
                "artifact path has been captured unless the user explicitly asks."
            ),
        },
        "track_plan": [
            {
                "track": 0,
                "type": "text",
                "role": "titles_and_subtitles",
                "source": "TTS SRT or planned captions",
            },
            {
                "track": 1,
                "type": "video",
                "role": "primary_visual_scenes",
                "source": "Comfy/Omni generated images or video clips, or imported Media Buddy media; no procedural fallback cards",
            },
            {
                "track": 2,
                "type": "audio",
                "role": "narration_dialogue",
                "source": "TTS Server",
            },
            {
                "track": 3,
                "type": "audio",
                "role": "music_bed",
                "source": "ACE-Step or another live Omni audio engine for generated music; no procedural draft music",
            },
            {
                "track": 4,
                "type": "audio",
                "role": "sfx_ambience",
                "source": "A live Omni SFX engine for generated SFX/ambience; no procedural draft SFX",
            },
        ],
        "generator_catalog": {
            "mediabuddy": {
                "role": "stock/reference photos, videos, b-roll, and reusable local media library assets",
                "endpoints": [
                    "GET /api/v1/status",
                    "POST /api/v1/search",
                    "POST /api/v1/combo/search-download",
                    "POST /api/v1/topics",
                    "POST /api/v1/topics/{topic_id}/more",
                    "GET /api/v1/images?kind=video",
                    "GET /api/v1/images/{image_id}/file",
                ],
                "vram": "none unless optional MediaBuddy vision analysis is loaded",
                "timeline": "download assets, use local file paths or file endpoints, then place them in Video Maker or feed them to Comfy I2V/V2V workflows",
            },
            "lightweight_audio": {
                "role": "draft music, whooshes, risers, ambience",
                "endpoints": ["POST /api/audio/generate", "POST /api/audio/generate_random"],
                "vram": "none",
                "timeline": "save response item to media library, then place on an audio track",
            },
            "stable_audio": {
                "role": "higher quality SFX, ambience, short audio beds",
                "endpoints": [
                    "GET /api/audio_lab/status",
                    "POST /api/audio_lab/load",
                    "POST /api/audio_lab/generate",
                    "GET /api/audio_lab/outputs/{job_id}",
                    "POST /api/audio_lab/unload",
                ],
                "vram": "heavy; use a short residency window and unload after saving artifacts",
                "precision": "prefer the app's lower-memory variant/options when other media models are needed",
                "location": "Omni Studio Audio Lab",
            },
            "acestep": {
                "role": "music beds, songs, covers, stems",
                "endpoints": [
                    "GET /api/ace_step/status",
                    "POST /api/ace_step/load",
                    "POST /api/ace_step/generate",
                    "GET /api/ace_step/outputs/{job_id}",
                    "POST /api/ace_step/unload",
                ],
                "vram": "heavy; load only for music generation, save to library, then unload",
                "precision": "prefer the app's conservative/default precision before experimenting",
                "location": "Omni Studio ACE-Step",
                "fallback": "use lightweight_audio for drafts unless ACE has a known-good loaded variant",
            },
            "ltx": {
                "role": "visual video generation when exposed through Comfy workflows",
                "endpoints": ["POST /api/comfy/start", "POST /api/workflows/run", "POST /api/comfy/{instance_id}/stop"],
                "vram": "very heavy; load through Comfy only when the chosen workflow requires it",
                "precision": "use half precision or the workflow's lowest stable memory option for local dual-GPU systems",
                "location": "Omni Studio ComfyUI",
            },
            "wan": {
                "role": "T2V/I2V visual video generation when exposed through Comfy workflows",
                "endpoints": ["POST /api/comfy/start", "POST /api/workflows/run", "POST /api/comfy/{instance_id}/stop"],
                "vram": "very heavy; load through Comfy only when the chosen workflow requires it",
                "precision": "use half precision or the workflow's lowest stable memory option before attempting higher-quality variants",
                "location": "Omni Studio ComfyUI",
                "fallback": "use Comfy stills or verified imported Media Buddy media when video weights are not installed; do not synthesize placeholder cards",
            },
        },
        "script": {
            "narration_text": narration_text,
            "beats": [
                {"scene_id": scene["id"], "title": scene["title"], "narration": scene["narration"]}
                for scene in scenes
            ],
        },
        "scenes": scenes,
        "tts_plan": {
            "app": "TTS Server",
            "preferred_endpoint": "POST /api/tts/{model}/submit",
            "fallback_endpoint": "POST /api/tts/{model}",
            "generate_srt": True,
            "srt_words_per_line": 4,
            "text": narration_text,
            "chunks": [
                {"scene_id": scene["id"], "text": scene["narration"]}
                for scene in scenes
            ],
        },
        "omni_plan": {
            "app": "Omni Studio",
            "preferred_route": "Comfy workflow run",
            "assets": [
                {
                    "scene_id": scene["id"],
                    "kind": "image_or_video",
                    "prompt": scene["visual_prompt"],
                    "negative_prompt": scene["negative_prompt"],
                }
                for scene in scenes
            ],
            "cleanup": "Stop Comfy instance or unload heavy workers after assets are captured.",
        },
        "video_maker_project": project,
        "execution_plan": [
            {
                "step": "status_gate",
                "tool": "media_mesh_status",
                "goal": "Confirm TTS Server, Omni Studio, and Video Maker Editor are reachable before mutation.",
            },
            {
                "step": "research",
                "tool": "BraveAuto or web tools",
                "goal": "Only run when research_plan.needed is true; attach source notes to this manifest.",
            },
            {
                "step": "tts",
                "tool": "media_mesh_api_call",
                "goal": "Generate narration WAV plus SRT/timing, then read job output info.",
                "residency": "Load only the selected TTS worker/model, capture WAV/SRT, then unload or scale to zero.",
            },
            {
                "step": "visual_assets",
                "tool": "media_mesh_api_call",
                "goal": "Generate or select scene stills/video clips through Omni/Comfy.",
                "residency": "Start one Comfy or Omni media stack at a time, capture output paths, then stop/unload before the next heavy stack.",
            },
            {
                "step": "assemble",
                "tool": "media_mesh_video_prepare",
                "goal": "Convert manifest and artifact paths into a Video Maker project, validate, save/current it, and optionally queue render.",
            },
            {
                "step": "verify",
                "tool": "media_mesh_api_call",
                "goal": "Poll render job, confirm output path/export exists, and register result for canvas preview.",
            },
            {
                "step": "cleanup",
                "tool": "media_mesh_api_call",
                "goal": "Unload Comfy/Omni/TTS workers that are not needed after artifacts are saved.",
            },
        ],
        "acceptance_checks": [
            "Every scene has narration, visual direction, duration, and a timeline position.",
            "Narration audio exists and matches the script.",
            "Captions are either imported from SRT or represented as timed text clips.",
            "Video Maker project validates before render.",
            "Final render has audio, nonzero duration, and expected resolution.",
            "Heavy workers are unloaded after artifact capture unless the user asks to keep them resident.",
        ],
    }


def _manifest_to_video_project(manifest: dict[str, Any]) -> dict[str, Any]:
    production = manifest.get("production") if isinstance(manifest.get("production"), dict) else {}
    scenes = manifest.get("scenes") if isinstance(manifest.get("scenes"), list) else []
    title = str(production.get("title") or "Untitled Video")
    slug = _filename_slug(str(production.get("slug") or title), "video")
    width = _clamp_int(production.get("width"), DEFAULT_VIDEO_WIDTH, 320, 7680)
    height = _clamp_int(production.get("height"), DEFAULT_VIDEO_HEIGHT, 240, 4320)
    fps = _clamp_int(production.get("fps"), DEFAULT_VIDEO_FPS, 1, 120)
    duration = _clamp_float(production.get("duration_s"), 60.0, 1.0, 3600.0)
    clips: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    title_duration = min(3.0, max(1.0, duration * 0.08))
    clips.append({
        "type": "text",
        "text": title,
        "start": 0,
        "end": round(title_duration, 2),
        "start_at": 0,
        "track": 0,
        "text_style": {
            "font_family": "Segoe UI",
            "font_size": 72,
            "color": "#ffffff",
            "box": True,
            "box_color": "#000000",
            "box_opacity": 0.32,
            "align": "center",
            "valign": "middle",
            "stroke": True,
            "stroke_color": "#000000",
            "stroke_width": 2,
            "shadow": True,
        },
    })
    visual_sequence_index = 0
    last_visual_end = 0.0
    last_text_end = title_duration
    for index, scene in enumerate(scenes):
        if not isinstance(scene, dict):
            continue
        start = _clamp_float(scene.get("start_s", scene.get("start", 0)), 0.0, 0.0, 3600.0)
        end = _clamp_float(scene.get("end_s", scene.get("end", start + scene.get("duration_s", 5))), start + 5.0, start + 0.1, 7200.0)
        scene_duration = max(0.1, end - start)
        caption = str(scene.get("caption") or scene.get("title") or f"Scene {index + 1}").strip()
        if caption:
            caption_start = max(start + 0.25, last_text_end + 0.05)
            caption_end = min(end, caption_start + min(2.0, max(0.1, scene_duration - 0.1)))
        if caption and caption_end > caption_start:
            clips.append({
                "type": "text",
                "text": caption,
                "start": round(caption_start, 2),
                "end": round(caption_end, 2),
                "start_at": round(caption_start, 2),
                "track": 0,
                "text_style": {
                    "font_family": "Segoe UI",
                    "font_size": 46,
                    "color": "#ffffff",
                    "box": True,
                    "box_color": "#000000",
                    "box_opacity": 0.28,
                    "align": "center",
                    "valign": "bottom",
                    "stroke": True,
                    "stroke_color": "#000000",
                    "stroke_width": 2,
                    "shadow": True,
                },
            })
            last_text_end = caption_end
        source = str(scene.get("asset_path") or scene.get("path") or scene.get("source_path") or "").strip()
        if source:
            clip_type = str(scene.get("asset_type") or scene.get("type") or "image").strip().lower()
            if clip_type not in ("image", "video", "audio"):
                clip_type = "image"
            clip_start_at = round(start, 3)
            clip_duration = round(max(0.1, end - start), 3)
            if clip_type in ("image", "video"):
                if clip_start_at < last_visual_end:
                    clip_start_at = round(last_visual_end, 3)
                    clip_duration = round(max(0.1, end - clip_start_at), 3)
                last_visual_end = round(clip_start_at + clip_duration, 3)
            clips.append({
                "type": clip_type,
                "path": source,
                "start": 0,
                "end": clip_duration,
                "start_at": clip_start_at,
                "track": 1 if clip_type in ("image", "video") else 2,
                "effects": scene.get("effects") if isinstance(scene.get("effects"), list) else [],
            })
            if clip_type in ("image", "video"):
                if visual_sequence_index > 0:
                    transitions.append({
                        "type": str(scene.get("transition_in") or "dissolve"),
                        "from": visual_sequence_index - 1,
                        "to": visual_sequence_index,
                        "duration": 0.35,
                        "track": 1,
                    })
                visual_sequence_index += 1
    return {
        "schema": "vme.project",
        "version": 1,
        "name": slug,
        "output": {
            "width": width,
            "height": height,
            "fps": fps,
            "filename": f"{slug}.mp4",
            "duration": round(duration, 3),
            "fit_mode": "auto",
            "acceleration": "auto",
            "gpu_index": "auto",
            "threads": 0,
            "scale_quality": "auto",
            "fps_interpolation": "auto",
        },
        "timeline": {
            "tracks": [
                {"track": 0, "type": "text"},
                {"track": 1, "type": "video"},
                {"track": 2, "type": "audio"},
                {"track": 3, "type": "audio", "role": "music_bed"},
                {"track": 4, "type": "audio", "role": "sfx"},
            ],
            "clips": clips,
            "transitions": transitions,
            "background": production.get("background") if isinstance(production.get("background"), dict) else _background_for_tone(
                f"{production.get('brief', '')} {production.get('tone', '')} {title}"
            ),
            "intro": {"type": "fadeblack", "duration": 0.4},
            "outro": {"type": "fadeblack", "duration": 0.6},
        },
    }


def _load_json_object(raw: str, label: str) -> dict[str, Any]:
    try:
        data = json.loads(str(raw or "{}"))
    except json.JSONDecodeError as exc:
        raise ToolError(CODE_VALIDATION, f"{label} must be valid JSON", {"error": str(exc)}) from exc
    if not isinstance(data, dict):
        raise ToolError(CODE_VALIDATION, f"{label} must decode to a JSON object")
    return data


def _coerce_json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _srt_time_to_seconds(raw: str) -> float:
    match = re.match(r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*$", raw)
    if not match:
        raise ValueError(f"invalid SRT time {raw!r}")
    hours, minutes, seconds, millis = match.groups()
    return (
        int(hours) * 3600.0
        + int(minutes) * 60.0
        + int(seconds)
        + int(millis.ljust(3, "0")[:3]) / 1000.0
    )


def _text_style_from_json(style_json: str) -> dict[str, Any]:
    base = {
        "font_family": "Segoe UI",
        "font_size": 38,
        "color": "#ffffff",
        "box": True,
        "box_color": "#000000",
        "box_opacity": 0.35,
        "align": "center",
        "valign": "bottom",
        "stroke": True,
        "stroke_color": "#000000",
        "stroke_width": 2,
        "shadow": True,
    }
    if not str(style_json or "").strip():
        return base
    data = _load_json_object(style_json, "style_json")
    base.update(data)
    return base


def _parse_srt_to_clips(
    srt_text: str,
    *,
    track: int = 0,
    start_offset_s: float = 0.0,
    style: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    clips: list[dict[str, Any]] = []
    style = style or _text_style_from_json("")
    blocks = re.split(r"\n\s*\n", str(srt_text or "").replace("\r\n", "\n").replace("\r", "\n").strip())
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if re.match(r"^\d+$", lines[0]):
            lines = lines[1:]
        if not lines or "-->" not in lines[0]:
            continue
        start_raw, end_raw = [part.strip().split(" ", 1)[0] for part in lines[0].split("-->", 1)]
        try:
            start = _srt_time_to_seconds(start_raw) + start_offset_s
            end = _srt_time_to_seconds(end_raw) + start_offset_s
        except ValueError:
            continue
        text = " ".join(lines[1:]).strip()
        if not text or end <= start:
            continue
        clips.append({
            "type": "text",
            "text": text,
            "start": round(start, 3),
            "end": round(end, 3),
            "start_at": round(start, 3),
            "track": track,
            "text_style": dict(style),
        })
    return clips


def _timeline_end_for_clips(clips: list[dict[str, Any]]) -> float:
    latest = 0.0
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        start_at = _clamp_float(clip.get("start_at"), 0.0, 0.0, 24 * 3600.0)
        start = _clamp_float(clip.get("start"), 0.0, 0.0, 24 * 3600.0)
        end = _clamp_float(clip.get("end"), start, start, 24 * 3600.0)
        latest = max(latest, start_at + max(0.0, end - start))
    return round(latest, 3)


def _trim_clips_to_duration(clips: list[dict[str, Any]], duration_s: float) -> list[dict[str, Any]]:
    if duration_s <= 0:
        return clips
    trimmed: list[dict[str, Any]] = []
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        start_at = _clamp_float(clip.get("start_at"), 0.0, 0.0, 24 * 3600.0)
        start = _clamp_float(clip.get("start"), 0.0, 0.0, 24 * 3600.0)
        end = _clamp_float(clip.get("end"), start, start, 24 * 3600.0)
        timeline_end = start_at + max(0.0, end - start)
        if start_at >= duration_s - 0.01:
            continue
        item = dict(clip)
        if timeline_end > duration_s:
            item["end"] = round(start + max(0.1, duration_s - start_at), 3)
        trimmed.append(item)
    return trimmed


def _read_srt_text(srt_text: str = "", srt_path: str = "") -> str:
    if str(srt_text or "").strip():
        return str(srt_text)
    raw_path = str(srt_path or "").strip()
    if not raw_path:
        return ""
    path = _win_path_to_current_os(raw_path).expanduser()
    if path.suffix.lower() != ".srt":
        raise ToolError(CODE_VALIDATION, "srt_path must point to a .srt file")
    try:
        return path.read_text("utf-8", errors="replace")
    except OSError as exc:
        raise ToolError(CODE_VALIDATION, "could not read srt_path", {"path": raw_path, "error": str(exc)}) from exc


def _positive_duration(value: Any) -> float:
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return 0.0
    if duration <= 0:
        return 0.0
    return round(min(duration, 24 * 3600.0), 3)


def _wav_duration_seconds(path: str) -> float:
    raw = str(path or "").strip()
    if not raw:
        return 0.0
    candidate = _win_path_to_current_os(raw).expanduser()
    if candidate.suffix.lower() != ".wav":
        return 0.0
    try:
        with wave.open(str(candidate), "rb") as handle:
            rate = handle.getframerate()
            frames = handle.getnframes()
        if rate <= 0 or frames <= 0:
            return 0.0
        return round(frames / float(rate), 3)
    except (OSError, EOFError, wave.Error):
        return 0.0


def _resolve_narration_duration(audio_path: str, supplied_duration_s: Any) -> tuple[float, str, list[str]]:
    supplied = _positive_duration(supplied_duration_s)
    probed = _wav_duration_seconds(audio_path)
    warnings: list[str] = []
    if probed > 0:
        if supplied > 0 and abs(probed - supplied) > 0.25:
            warnings.append(
                f"reported TTS duration {supplied:.3f}s differs from audio file duration {probed:.3f}s; using audio file duration"
            )
        return probed, "audio_file", warnings
    if supplied > 0:
        return supplied, "reported_tts", warnings
    return 0.0, "", warnings


def _retime_manifest_to_duration(manifest: dict[str, Any], duration_s: float) -> dict[str, Any]:
    target = _positive_duration(duration_s)
    if target <= 0:
        return manifest
    production = manifest.setdefault("production", {})
    current = _positive_duration(production.get("duration_s"))
    if current <= 0:
        current = target
    production["duration_s"] = round(target, 3)
    scenes = manifest.get("scenes") if isinstance(manifest.get("scenes"), list) else []
    if not scenes:
        return manifest
    factor = target / current if current > 0 else 1.0
    for index, scene in enumerate(scenes):
        if not isinstance(scene, dict):
            continue
        start = _clamp_float(scene.get("start_s", scene.get("start", 0.0)), 0.0, 0.0, 24 * 3600.0)
        end = _clamp_float(
            scene.get("end_s", scene.get("end", start + scene.get("duration_s", current / max(1, len(scenes))))),
            start + 0.1,
            start + 0.1,
            24 * 3600.0,
        )
        new_start = round(start * factor, 3)
        new_end = round(end * factor, 3)
        if index == len(scenes) - 1:
            new_end = round(target, 3)
        if new_end <= new_start:
            new_end = round(new_start + 0.1, 3)
        scene["start_s"] = new_start
        scene["end_s"] = new_end
        scene["duration_s"] = round(new_end - new_start, 3)
    return manifest


def _media_mesh_asset_root() -> Path:
    return Path(__file__).resolve().parents[1] / ".codex_tmp" / "media_mesh_assets"


def _write_procedural_bmp(path: Path, *, width: int, height: int, seed: int, tone: str) -> None:
    row_stride = (width * 3 + 3) & ~3
    pixel_size = row_stride * height
    file_size = 54 + pixel_size
    path.parent.mkdir(parents=True, exist_ok=True)
    horror = any(word in _slug(tone) for word in ("scary", "horror", "suspense", "psychological", "existential", "dread"))
    if horror:
        palettes = [
            ((38, 39, 48), (94, 44, 72), (52, 92, 108)),
            ((42, 40, 54), (68, 82, 128), (122, 48, 86)),
            ((36, 47, 52), (72, 108, 96), (118, 62, 72)),
        ]
    else:
        palettes = [
            ((42, 52, 64), (72, 124, 148), (122, 86, 154)),
            ((46, 54, 64), (110, 126, 138), (66, 148, 166)),
            ((42, 48, 62), (112, 88, 142), (156, 118, 72)),
        ]
    c0, c1, c2 = palettes[seed % len(palettes)]
    header = bytearray()
    header.extend(b"BM")
    header.extend(file_size.to_bytes(4, "little"))
    header.extend((0).to_bytes(4, "little"))
    header.extend((54).to_bytes(4, "little"))
    header.extend((40).to_bytes(4, "little"))
    header.extend(width.to_bytes(4, "little", signed=True))
    header.extend(height.to_bytes(4, "little", signed=True))
    header.extend((1).to_bytes(2, "little"))
    header.extend((24).to_bytes(2, "little"))
    header.extend((0).to_bytes(4, "little"))
    header.extend(pixel_size.to_bytes(4, "little"))
    header.extend((2835).to_bytes(4, "little", signed=True))
    header.extend((2835).to_bytes(4, "little", signed=True))
    header.extend((0).to_bytes(4, "little"))
    header.extend((0).to_bytes(4, "little"))
    pad = b"\x00" * (row_stride - width * 3)
    # MAI-005: vectorize the per-pixel gradient with numpy for non-trivial
    # frames (the pure-Python triple loop is the latency hazard). Falls back
    # to the scalar loop when numpy is unavailable.
    if width * height > 800 * 600:
        try:
            _write_procedural_bmp_numpy(
                path, header=bytes(header), pad=pad, width=width, height=height,
                seed=seed, c0=c0, c1=c1, c2=c2, horror=horror)
            return
        except ImportError:
            pass  # numpy missing → scalar fallback below
    with path.open("wb") as handle:
        handle.write(header)
        for y in range(height - 1, -1, -1):
            row = bytearray()
            ny = y / max(1, height - 1)
            for x in range(width):
                nx = x / max(1, width - 1)
                diagonal = (nx * 0.62 + ny * 0.38 + (seed % 11) * 0.037) % 1.0
                vignette = max(0.0, 1.0 - (((nx - 0.5) ** 2 + (ny - 0.48) ** 2) ** 0.5) * 1.25)
                stripe = 18 if ((x + y * 2 + seed * 29) % 113) < 2 else 0
                grain = ((x * 17 + y * 31 + seed * 43) % 23) - 11
                r = c0[0] * (1 - nx) + c1[0] * nx + c2[0] * diagonal
                g = c0[1] * (1 - ny) + c1[1] * ny + c2[1] * (1 - diagonal)
                b = c0[2] * (1 - diagonal) + c1[2] * diagonal + c2[2] * ny
                lift = 24 if horror else 28
                r = int(max(0, min(255, r * (0.72 + vignette * 0.42) + lift + stripe + grain)))
                g = int(max(0, min(255, g * (0.72 + vignette * 0.40) + lift + stripe * 0.55 + grain)))
                b = int(max(0, min(255, b * (0.76 + vignette * 0.44) + lift + stripe * 0.25 + grain)))
                row.extend((b, g, r))
            handle.write(row)
            if pad:
                handle.write(pad)


def _write_procedural_bmp_numpy(path: Path, *, header: bytes, pad: bytes,
                                width: int, height: int, seed: int,
                                c0, c1, c2, horror: bool) -> None:
    """MAI-005: numpy-vectorized equivalent of the scalar gradient loop.
    Raises ImportError if numpy is unavailable (caller falls back)."""
    import numpy as np

    # Rows are emitted top-of-loop first (original y = height-1 .. 0), so row
    # index i corresponds to original y = height-1-i. Build descending y.
    y = np.arange(height - 1, -1, -1, dtype=np.float64)[:, None]
    x = np.arange(width, dtype=np.float64)[None, :]
    yi = np.arange(height - 1, -1, -1, dtype=np.int64)[:, None]
    xi = np.arange(width, dtype=np.int64)[None, :]

    ny = y / max(1, height - 1)
    nx = x / max(1, width - 1)
    diagonal = (nx * 0.62 + ny * 0.38 + (seed % 11) * 0.037) % 1.0
    vignette = np.maximum(0.0, 1.0 - (((nx - 0.5) ** 2 + (ny - 0.48) ** 2) ** 0.5) * 1.25)
    stripe = np.where(((xi + yi * 2 + seed * 29) % 113) < 2, 18.0, 0.0)
    grain = ((xi * 17 + yi * 31 + seed * 43) % 23) - 11
    lift = 24 if horror else 28

    r = c0[0] * (1 - nx) + c1[0] * nx + c2[0] * diagonal
    g = c0[1] * (1 - ny) + c1[1] * ny + c2[1] * (1 - diagonal)
    b = c0[2] * (1 - diagonal) + c1[2] * diagonal + c2[2] * ny
    r = np.clip(r * (0.72 + vignette * 0.42) + lift + stripe + grain, 0, 255).astype(np.uint8)
    g = np.clip(g * (0.72 + vignette * 0.40) + lift + stripe * 0.55 + grain, 0, 255).astype(np.uint8)
    b = np.clip(b * (0.76 + vignette * 0.44) + lift + stripe * 0.25 + grain, 0, 255).astype(np.uint8)

    # BGR interleave, broadcast x where needed, then one buffer per row.
    r = np.broadcast_to(r, (height, width))
    g = np.broadcast_to(g, (height, width))
    b = np.broadcast_to(b, (height, width))
    bgr = np.stack([b, g, r], axis=2)  # (height, width, 3), uint8
    with path.open("wb") as handle:
        handle.write(header)
        for i in range(height):
            handle.write(bgr[i].tobytes())
            if pad:
                handle.write(pad)


def _ensure_procedural_visuals(manifest: dict[str, Any]) -> int:
    production = manifest.get("production") if isinstance(manifest.get("production"), dict) else {}
    scenes = manifest.get("scenes") if isinstance(manifest.get("scenes"), list) else []
    if not scenes:
        return 0
    slug = _filename_slug(str(production.get("slug") or production.get("title") or "video"), "video")
    tone = f"{production.get('brief', '')} {production.get('tone', '')} {production.get('title', '')}"
    # MAI-005: cap the procedural-fallback resolution at 1080p. These are
    # emergency placeholder frames generated on the CPU; a 4K fallback drove
    # 30s+ of per-pixel work. The real asset path is unaffected (it clamps
    # higher elsewhere); only the synthetic fallback is bounded here.
    width = _clamp_int(production.get("width"), DEFAULT_VIDEO_WIDTH, 320, 1920)
    height = _clamp_int(production.get("height"), DEFAULT_VIDEO_HEIGHT, 240, 1080)
    root = _media_mesh_asset_root() / slug
    created = 0
    for index, scene in enumerate(scenes):
        if not isinstance(scene, dict):
            continue
        if str(scene.get("asset_path") or scene.get("path") or scene.get("source_path") or "").strip():
            continue
        scene_id = _filename_slug(str(scene.get("id") or f"scene-{index + 1:02d}"), f"scene-{index + 1:02d}")
        path = root / f"{scene_id}_{width}x{height}_v2.bmp"
        if not path.exists():
            _write_procedural_bmp(path, width=width, height=height, seed=index, tone=tone)
        scene["asset_path"] = str(path)
        scene["asset_type"] = "image"
        scene["procedural_fallback"] = True
        created += 1
    return created


def _apply_asset_map(manifest: dict[str, Any], asset_map: dict[str, Any]) -> dict[str, Any]:
    if not asset_map:
        return manifest
    scenes = manifest.get("scenes") if isinstance(manifest.get("scenes"), list) else []
    by_id: dict[str, dict[str, Any]] = {}
    if isinstance(asset_map.get("scenes"), list):
        for item in asset_map["scenes"]:
            if isinstance(item, dict) and item.get("scene_id"):
                by_id[str(item["scene_id"])] = item
    for key, value in asset_map.items():
        if key in (
            "scenes", "narration_audio_path", "srt_path", "music_audio_path",
            "music_bed_path", "music_path", "sfx", "sfx_clips",
        ):
            continue
        if isinstance(value, str):
            by_id[str(key)] = {"path": value}
        elif isinstance(value, dict):
            by_id[str(key)] = value
    for scene in scenes:
        if not isinstance(scene, dict):
            continue
        item = by_id.get(str(scene.get("id") or ""))
        if not item:
            continue
        for src_key, dst_key in (
            ("path", "asset_path"),
            ("source_path", "asset_path"),
            ("asset_path", "asset_path"),
            ("type", "asset_type"),
            ("asset_type", "asset_type"),
            ("ref", "ref"),
        ):
            if item.get(src_key):
                scene[dst_key] = item[src_key]
    return manifest


def _nested_api_data(payload: dict[str, Any]) -> Any:
    data: Any = (payload.get("response") or {}).get("data")
    if isinstance(data, dict) and "data" in data:
        return data.get("data")
    return data


def _resolve_mediabuddy_file_source(raw: str) -> str:
    source = str(raw or "").strip()
    if "/api/v1/images/" not in source or "/file" not in source:
        return source
    parsed = urllib.parse.urlsplit(source)
    match = _MEDIABUDDY_FILE_URL_RE.search(parsed.path)
    if not match:
        return source
    image_id = urllib.parse.unquote(match.group(1))
    try:
        result = json.loads(
            media_mesh_api_call(
                "mediabuddy",
                "GET",
                f"/api/v1/images/{urllib.parse.quote(image_id, safe='')}",
                timeout_s=5.0,
            )
        )
    except Exception:
        return source
    item = _nested_api_data(result)
    if not isinstance(item, dict):
        return source
    for key in ("absolute_path", "local_path", "resolved_path"):
        candidate = str(item.get(key) or "").strip()
        if candidate and _path_exists_current_os(candidate):
            return candidate
    return source


def _resolve_mediabuddy_sources(manifest: dict[str, Any]) -> None:
    scenes = manifest.get("scenes") if isinstance(manifest.get("scenes"), list) else []
    for scene in scenes:
        if not isinstance(scene, dict):
            continue
        for key in ("asset_path", "path", "source_path"):
            raw = str(scene.get(key) or "").strip()
            resolved = _resolve_mediabuddy_file_source(raw)
            if resolved and resolved != raw:
                scene[key] = resolved
                scene.setdefault("source_url", raw)


def _add_narration_audio(project: dict[str, Any], audio_path: str, duration_s: float) -> None:
    raw = str(audio_path or "").strip()
    if not raw:
        return
    timeline = project.setdefault("timeline", {})
    clips = timeline.setdefault("clips", [])
    clips.append({
        "type": "audio",
        "path": raw,
        "start": 0,
        "end": round(max(0.1, duration_s), 2),
        "start_at": 0,
        "track": 2,
        "volume": 1.0,
        "normalize": True,
        "normalize_target": -16,
    })


def _add_audio_clip(
    project: dict[str, Any],
    *,
    path: str,
    start_at: float,
    duration_s: float,
    track: int,
    volume: float,
    normalize: bool = False,
) -> bool:
    raw = str(path or "").strip()
    if not raw:
        return False
    duration = max(0.1, float(duration_s or 0.0))
    timeline = project.setdefault("timeline", {})
    clips = timeline.setdefault("clips", [])
    clips.append({
        "type": "audio",
        "path": raw,
        "start": 0,
        "end": round(duration, 2),
        "start_at": round(max(0.0, float(start_at or 0.0)), 2),
        "track": int(track),
        "volume": max(0.0, min(float(volume or 1.0), 4.0)),
        "normalize": bool(normalize),
    })
    return True


def _add_repeating_audio_bed(
    project: dict[str, Any],
    *,
    path: str,
    total_duration_s: float,
    source_duration_s: float,
    volume: float = 0.28,
) -> int:
    raw = str(path or "").strip()
    if not raw:
        return 0
    total = max(0.1, float(total_duration_s or 0.0))
    source = max(0.1, float(source_duration_s or total))
    count = 0
    cursor = 0.0
    while cursor < total - 0.05 and count < 200:
        clip_duration = min(source, total - cursor)
        if _add_audio_clip(
            project,
            path=raw,
            start_at=cursor,
            duration_s=clip_duration,
            track=3,
            volume=volume,
            normalize=False,
        ):
            count += 1
        cursor += clip_duration
    return count


def _sfx_items_from_inputs(asset_map: dict[str, Any], sfx_json: str) -> list[dict[str, Any]]:
    items: Any = asset_map.get("sfx") or asset_map.get("sfx_clips") or []
    raw = str(sfx_json or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ToolError(CODE_VALIDATION, "sfx_json must be valid JSON", {"error": str(exc)}) from exc
        if isinstance(parsed, list):
            items = parsed
        elif isinstance(parsed, dict):
            if parsed.get("path") or parsed.get("source_path") or parsed.get("asset_path"):
                items = [parsed]
            else:
                items = parsed.get("sfx") or parsed.get("items") or parsed.get("clips") or []
        else:
            raise ToolError(CODE_VALIDATION, "sfx_json must decode to a list or object")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _video_api_call(path: str, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    # Reuse the guarded mesh transport so native Windows VME receives the
    # same relay, candidate fallback, exact-page token binding, and mutation
    # policy as every other video-editor call.  The former direct `_base_url`
    # request worked only for a source bridge reachable inside WSL and failed
    # whenever the current native editor was bound to Windows loopback.
    result = json.loads(media_mesh_api_call(
        "video",
        "POST",
        path,
        json.dumps(body, ensure_ascii=False),
        allow_mutation=True,
        timeout_s=float(timeout_s),
    ))
    response = result.get("response") if isinstance(result.get("response"), dict) else {}
    data = response.get("data") if isinstance(response, dict) else None
    if isinstance(data, dict) and data.get("ok") is False:
        result["ok"] = False
    return result


def _infer_app_type(app: dict) -> str:
    configured = str(app.get("type") or app.get("app_type") or "").strip().lower()
    if configured in ("tts", "video", "omni", "mediabuddy"):
        return configured
    parts = [
        str(app.get("name") or ""),
        str(app.get("title") or ""),
        str(app.get("path") or ""),
        " ".join(str(c) for c in (app.get("capabilities") or [])),
    ]
    text = _slug(" ".join(parts))
    if "tts" in text or "speech" in text or "voice" in text:
        return "tts"
    if "omni" in text or "comfy" in text:
        return "omni"
    if (
        "mediabuddy" in text
        or "media buddy" in text
        or "imagebuddy" in text
        or "image buddy" in text
        or ("stock" in text and "media" in text)
    ):
        return "mediabuddy"
    if "video maker" in text or "video" in text:
        return "video"
    return ""


def _media_apps() -> dict[str, dict]:
    apps: dict[str, dict] = {}
    for app in _discover_apps(probe=False):
        app_type = _infer_app_type(app)
        if app_type not in ("tts", "video", "omni", "mediabuddy"):
            continue
        item = dict(app)
        item["app_type"] = app_type
        apps.setdefault(app_type, item)
        for alias in (app_type, str(app.get("name") or ""), str(app.get("title") or "")):
            normalized = _slug(alias)
            if normalized:
                apps.setdefault(normalized, item)
    return apps


def _resolve_app(app_name: str) -> dict:
    key = _slug(app_name or "")
    if key in _APP_ALIASES:
        key = _APP_ALIASES[key]
    apps = _media_apps()
    app = apps.get(key)
    if not app:
        raise ToolError(
            CODE_VALIDATION,
            "unknown media app",
            {"app_name": app_name, "known": sorted(k for k in apps if k in ("tts", "video", "omni", "mediabuddy"))},
        )
    return app


def _base_url(app: dict) -> str:
    app_type = str(app.get("app_type") or _infer_app_type(app))
    candidates = _candidate_base_urls(app, app_type)
    if not candidates:
        raise ToolError(CODE_VALIDATION, "configured app has no base_url", {"app": app.get("name")})
    return candidates[0]


def _configured_base_urls(app: dict) -> list[str]:
    values = [_normalize_url(app.get("base_url") or app.get("api_url") or app.get("ui_url"))]
    if app.get("port"):
        values.append(f"http://127.0.0.1:{app['port']}")
    return [value for value in values if value]


def _companion_instance_catalog(app: dict, app_type: str) -> list[dict[str, Any]]:
    """Return redacted, non-probing instance choices for a typed caller."""
    items: list[dict[str, Any]] = []
    configured = _configured_base_urls(app)
    if configured:
        items.append({
            "instance_id": "configured",
            "source": "app_integrations",
            "base_urls": configured,
            "updated_ns": None,
        })
    for entry, source, modified_ns in _read_registry_entries(
        _REGISTRY_NAMES.get(app_type, ()),
        fallback_dirs=_fallback_registry_dirs(app, app_type),
    ):
        instance = str(entry.get("instance_id") or entry.get("runtime_id") or "").strip()
        endpoints = _entry_endpoints(entry, app_type)
        if not instance or not endpoints:
            continue
        items.append({
            "instance_id": instance,
            "source": source,
            "base_urls": endpoints,
            "updated_ns": modified_ns,
            "pid": entry.get("pid"),
            "app_dir": entry.get("app_dir"),
            "version": entry.get("version"),
        })
    return items


def _candidate_base_urls(
    app: dict, app_type: str = "", instance_id: str = "",
) -> list[str]:
    app_type = app_type or str(app.get("app_type") or _infer_app_type(app))
    selector = str(instance_id or "").strip()
    raw_candidates: list[str] = []
    if selector == "configured":
        raw_candidates.extend(_configured_base_urls(app))
    elif selector:
        raw_candidates.extend(_registry_endpoints(app, app_type, selector))
    else:
        if app_type in ("tts", "video", "omni", "mediabuddy"):
            raw_candidates.append(_registry_endpoint(app, app_type))
        raw_candidates.extend(_configured_base_urls(app))
    seen: set[str] = set()
    out: list[str] = []
    for raw in raw_candidates:
        base = _normalize_url(raw)
        if not base:
            continue
        variants = [base]
        # Modern WSL networking normally makes Windows-localhost forwarded
        # services reachable unchanged from sibling distros.  Keep the exact
        # endpoint the app published as the primary candidate.  Older code
        # replaced loopback with the first private address harvested from any
        # AppHub registry entry; after a WSL restart that could silently route
        # Omni requests to an unrelated, stale address.  Private WSL addresses
        # remain useful compatibility fallbacks, but never override the
        # publisher's endpoint.
        parsed = urllib.parse.urlsplit(base)
        if os.name != "nt" and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1"):
            for wsl_host in _known_wsl_hosts():
                netloc = wsl_host
                if parsed.port:
                    netloc = f"{wsl_host}:{parsed.port}"
                variants.append(
                    urllib.parse.urlunsplit(
                        (parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment)
                    )
                )
        for variant in variants:
            candidate = _normalize_url(variant)
            parsed_candidate = urllib.parse.urlsplit(candidate)
            host = (parsed_candidate.hostname or "").lower()
            if parsed_candidate.scheme not in ("http", "https") or not _allowed_app_host(host):
                continue
            candidate = candidate.rstrip("/")
            if candidate in seen:
                continue
            seen.add(candidate)
            out.append(candidate)
    if os.name != "nt" and app_type in {"omni", "tts"}:
        # Apply the same locality rule across registry, configured, and
        # synthesized port candidates. Some older registry entries omit a
        # localhost field entirely while app_integrations still supplies the
        # correct port; sorting only inside _registry_endpoints would leave
        # the stale registry address first in that case.
        loopback: list[str] = []
        fallback: list[str] = []
        for url in out:
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
            target = loopback if host in {"127.0.0.1", "localhost", "::1"} else fallback
            target.append(url)
        out = loopback + fallback
    return out


def _windows_companion_transport_candidates(
    candidates: list[str], app_type: str
) -> list[str]:
    """Prepend a TQ-owned WSL relay for native Windows companions.

    Registry URLs remain operator-facing Windows-loopback addresses.  On WSL
    NAT, the hardened relay binds only the Windows WSL adapter and targets only
    Windows loopback; it never opens a physical-LAN listener or arbitrary host.
    """
    config = _WINDOWS_COMPANION_RELAY_PORTS.get(app_type)
    if os.name == "nt" or not config:
        return candidates
    env_name, default_port = config
    raw_port = str(os.environ.get(env_name) or default_port).strip()
    try:
        relay_port = int(raw_port)
    except ValueError as exc:
        raise ToolError(
            CODE_VALIDATION,
            f"{env_name} must be an integer port",
            {"value": raw_port},
        ) from exc
    if not 1 <= relay_port <= 65535:
        raise ToolError(
            CODE_VALIDATION,
            f"{env_name} must be between 1 and 65535",
            {"value": relay_port},
        )

    translated: list[str] = []
    for base in candidates:
        parsed = urllib.parse.urlsplit(base)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1"):
            continue
        target_port = parsed.port or 80
        try:
            from remote_api.lmstudio_transport import ensure_windows_loopback_relay

            endpoint = ensure_windows_loopback_relay(
                target_port,
                relay_port,
                allow_direct_wsl_loopback=False,
            )
        except Exception:
            continue
        netloc = f"{endpoint.host}:{endpoint.port}"
        relay_url = urllib.parse.urlunsplit(
            (parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment)
        ).rstrip("/")
        if relay_url and relay_url not in translated:
            translated.append(relay_url)
        if endpoint.relayed:
            _ACTIVE_WINDOWS_RELAYS[(endpoint.host.lower(), int(endpoint.port))] = int(
                target_port
            )
        break
    for base in candidates:
        if base not in translated:
            translated.append(base)
    return translated


def _windows_companion_request_headers(
    headers: dict[str, str], base_url: str
) -> dict[str, str]:
    """Preserve the Windows-loopback Host header across a raw TCP relay."""
    parsed = urllib.parse.urlsplit(base_url)
    target_port = _ACTIVE_WINDOWS_RELAYS.get(
        ((parsed.hostname or "").lower(), int(parsed.port or 80))
    )
    if target_port is None:
        return headers
    prepared = dict(headers)
    prepared["Host"] = f"127.0.0.1:{target_port}"
    return prepared


def _validate_base_url(base: str, app: dict) -> str:
    base = _normalize_url(base)
    if not base:
        raise ToolError(CODE_VALIDATION, "configured app has no base_url", {"app": app.get("name")})
    parsed = urllib.parse.urlsplit(base)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not _allowed_app_host(host):
        raise ToolError(
            CODE_BLOCKED,
            "media mesh only calls loopback or known WSL app endpoints",
            {"app": app.get("name"), "base_url": base},
        )
    return base.rstrip("/")


def _allowed_app_host(host: str) -> bool:
    host = (host or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    return host in {item.lower() for item in _known_wsl_hosts()}


def _normalize_path(path: str) -> str:
    raw = str(path or "").strip()
    if not raw:
        raise ToolError(CODE_VALIDATION, "path is required")
    if "\x00" in raw or "\\" in raw:
        raise ToolError(CODE_VALIDATION, "path contains invalid characters")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        raise ToolError(CODE_BLOCKED, "path must be relative to the configured app")
    normalized = parsed.path if parsed.path.startswith("/") else "/" + parsed.path
    # MAI-003: reject path-traversal segments (both literal and percent-encoded)
    # so a relative ``..`` can't climb above the app's allowed prefixes.
    decoded = urllib.parse.unquote(normalized)
    for seg in decoded.replace("\\", "/").split("/"):
        if seg == "..":
            raise ToolError(CODE_BLOCKED, "path traversal ('..') is not allowed")
    if parsed.query:
        normalized += "?" + parsed.query
    return normalized


def _path_allowed(app_type: str, path_with_query: str) -> bool:
    path = urllib.parse.urlsplit(path_with_query).path
    # MAI-002: require a path-segment boundary so prefix ``/api/foo`` does not
    # also match ``/api/foobar``. A prefix matches the path itself or the path
    # with the prefix followed by ``/``.
    for prefix in _ALLOWED_PATH_PREFIXES[app_type]:
        p = prefix.rstrip("/")
        if path == p or path == prefix or path.startswith(p + "/"):
            return True
    return False


def _is_destructive(method: str, path_with_query: str) -> bool:
    if method == "DELETE":
        return True
    path = urllib.parse.urlsplit(path_with_query).path.lower()
    return any(f"/{term}" in path or path.endswith(term) for term in _DESTRUCTIVE_TERMS)


def _http_request_json(
    base_url: str,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: Any = None,
    timeout_s: float = 10.0,
    redact_response: bool = True,
) -> dict:
    request_headers = {
        "Accept": "application/json, text/plain;q=0.9, */*;q=0.1",
        "User-Agent": "TQ-MediaMesh/1",
    }
    if headers:
        request_headers.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        base_url.rstrip("/") + path,
        data=data,
        headers=request_headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", 200)
            content_type = resp.headers.get("Content-Type", "")
            limit = MAX_JSON_RESPONSE_CHARS if "json" in content_type.lower() else MAX_RESPONSE_CHARS
            raw = resp.read(limit + 1)
    except urllib.error.HTTPError as exc:
        status = exc.code
        content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
        limit = MAX_JSON_RESPONSE_CHARS if "json" in content_type.lower() else MAX_RESPONSE_CHARS
        raw = exc.read(limit + 1)
    except TimeoutError as exc:
        raise ToolError(CODE_UPSTREAM, "media app request timed out", {"path": path}, retryable=True) from exc
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise ToolError(
            CODE_UPSTREAM,
            "media app request failed",
            {"path": path, "error": str(exc)},
            retryable=True,
        ) from exc

    text = raw.decode("utf-8", errors="replace")
    parsed: Any
    malformed_json = False
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = _cap_text(text)
        malformed_json = "json" in str(content_type or "").lower()
    if isinstance(parsed, str) and parsed.lstrip().startswith(("{", "[")):
        try:
            nested = json.loads(parsed)
        except json.JSONDecodeError:
            nested = None
        if isinstance(nested, (dict, list)):
            parsed = nested
            malformed_json = False
    return {
        "status": status,
        "content_type": content_type,
        "data": _redact(parsed) if redact_response else parsed,
        "malformed_json": malformed_json,
        "truncated": len(raw) > limit,
    }


def _summarize_mediabuddy_search_response(response: dict[str, Any]) -> dict[str, Any]:
    """Keep MediaBuddy search tool output compact after parsing full JSON."""
    if not isinstance(response, dict):
        return response
    data = response.get("data")
    if not isinstance(data, dict):
        return response
    inner = data.get("data") if isinstance(data.get("data"), dict) else data
    results = inner.get("results") if isinstance(inner, dict) else None
    if not isinstance(results, list):
        return response
    sample_keys = (
        "id",
        "source",
        "source_id",
        "kind",
        "query",
        "author_name",
        "source_page_url",
        "width",
        "height",
        "duration_secs",
    )
    sample = [
        {key: item.get(key) for key in sample_keys if isinstance(item, dict) and key in item}
        for item in results[:5]
        if isinstance(item, dict)
    ]
    inner["result_count"] = len(results)
    inner["results_sample_count"] = len(sample)
    inner["results_truncated"] = len(results) > len(sample)
    inner["results"] = sample
    return response


def _token_file_candidates(app: dict, app_type: str) -> list[Path]:
    root = _win_path_to_current_os(str(app.get("path") or "")).expanduser()
    if app_type == "tts":
        return [root / "output" / "run" / "api_token"]
    if app_type == "omni":
        return [root / "cache" / "runtime" / "api_token"]
    return []


def _mediabuddy_settings_candidates(app: dict) -> list[Path]:
    root = _win_path_to_current_os(str(app.get("path") or "")).expanduser()
    return [
        root / "data" / "config" / "settings.json",
        root / "src-tauri" / "target" / "release" / "data" / "config" / "settings.json",
    ]


def _mediabuddy_api_token(app: dict) -> tuple[str, str]:
    for path in _mediabuddy_settings_candidates(app):
        token = str(_safe_load_json(path).get("api_token") or "").strip()
        if token:
            return token, f"file:{path}"
    return "", ""


def _read_token_file(path: Path) -> str:
    try:
        return path.read_text("utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _fallback_registry_dirs(app: dict, app_type: str) -> list[Path]:
    root = _win_path_to_current_os(str(app.get("path") or "")).expanduser()
    if app_type == "tts":
        return [root / "output" / "run"]
    if app_type == "video":
        source_data = Path(str(root) + "-data")
        portable_data = (
            root.parent / f"{root.name}-portable-test" / "VideoMakerEditor_Data"
        )
        return [
            portable_data / "state" / "discovery",
            source_data / "state" / "discovery",
            root / "cache" / "run",
        ]
    return []


def _registry_auth(app: dict, app_type: str) -> tuple[dict[str, str], str]:
    entry, source = _read_registry_entry(
        _REGISTRY_NAMES.get(app_type, ()),
        fallback_dirs=_fallback_registry_dirs(app, app_type),
    )
    auth = entry.get("auth") if isinstance(entry.get("auth"), dict) else {}
    header = str(auth.get("header") or "").strip()
    scheme = str(auth.get("scheme") or "").strip()
    token = str(auth.get("token") or "").strip()
    if header and token:
        value = token
        if scheme and not token.lower().startswith(f"{scheme.lower()} "):
            value = f"{scheme} {token}"
        return {header: value}, f"registry:{source}"
    return {}, ""


def _registry_endpoint_keys(app_type: str) -> tuple[str, ...]:
    if os.name == "nt":
        if app_type == "omni":
            return ("api", "bridge", "web", "localhost_api", "gateway", "wsl_api", "wsl_web", "wsl_gateway")
        if app_type == "video":
            return ("localhost_api", "api", "gateway", "web", "wsl_api", "wsl_web")
        return ("api", "gateway", "localhost_api", "web", "wsl_api", "wsl_gateway", "wsl_web")
    if app_type == "omni":
        # Omni publishes both the WebView bridge (``api``/``bridge``) and the
        # actual media gateway. They are not interchangeable: the bridge may
        # return UI HTML for gateway-only API routes. Sibling WSL distros can
        # call the loopback gateway directly, so prefer it and keep the bridge
        # only as a compatibility fallback.
        return (
            "gateway", "localhost_gateway", "wsl_gateway",
            "api", "bridge", "localhost_api", "wsl_api",
            "web", "wsl_web",
        )
    if app_type == "tts":
        # TQ, Omni, and TTS sibling distros share the WSL VM network namespace
        # in the portable suite. Their services bind loopback; an old distro
        # address can therefore remain published yet non-serving. Prefer the
        # local API and retain explicit WSL/gateway endpoints as fallbacks.
        return (
            "api", "bridge", "localhost_api", "wsl_api",
            "gateway", "wsl_gateway", "web", "wsl_web",
        )
    return ("wsl_api", "api", "wsl_gateway", "gateway", "wsl_web", "web")


def _entry_endpoints(entry: dict, app_type: str) -> list[str]:
    endpoints = entry.get("endpoints") if isinstance(entry.get("endpoints"), dict) else {}
    out: list[str] = []
    seen: set[str] = set()
    for key in _registry_endpoint_keys(app_type):
        url = _normalize_url(endpoints.get(key))
        if url:
            if url and url not in seen:
                out.append(url)
                seen.add(url)
    if os.name != "nt" and app_type in {"omni", "tts"}:
        # These sibling distro services share TQ's WSL VM network namespace
        # and normally bind loopback. Registry field names are not reliable
        # indicators of address locality: an older publisher may leave a
        # stale private distro IP in ``api`` while ``localhost_api`` remains
        # the working endpoint. Stable-partition actual loopback URLs ahead
        # of private-address fallbacks so a stale registry entry cannot add a
        # full request timeout to every creator-suite call.
        loopback: list[str] = []
        fallback: list[str] = []
        for url in out:
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
            target = loopback if host in {"127.0.0.1", "localhost", "::1"} else fallback
            target.append(url)
        out = loopback + fallback
    return out


def _registry_endpoints(app: dict, app_type: str, instance_id: str = "") -> list[str]:
    selector = str(instance_id or "").strip()
    entries = _read_registry_entries(
        _REGISTRY_NAMES.get(app_type, ()),
        fallback_dirs=_fallback_registry_dirs(app, app_type),
    )
    entry: dict = {}
    if selector:
        for candidate, _source, _modified_ns in entries:
            candidate_id = str(
                candidate.get("instance_id") or candidate.get("runtime_id") or ""
            ).strip()
            if candidate_id == selector:
                entry = candidate
                break
    elif entries:
        entry = entries[0][0]
    return _entry_endpoints(entry, app_type) if entry else []


def _registry_endpoint(app: dict, app_type: str) -> str:
    endpoints = _registry_endpoints(app, app_type)
    return endpoints[0] if endpoints else ""


def _safe_auto_harvested_host(host: str) -> bool:
    """MAI-004: a host AUTO-harvested from a user-writable registry ``*.json``
    (or app discovery) may only be a private/unique-local IP literal — the
    legitimate shape of a WSL VM address. Reject link-local (169.254 cloud
    metadata / fe80::), loopback, multicast, reserved, public addresses, and
    bare hostnames, so a planted JSON can't add an arbitrary host to the
    allowlist that later receives requests + the local auth token. Operators
    can still allowlist any host explicitly via TQ_MEDIA_MESH_WSL_HOSTS."""
    h = (host or "").strip().strip("[]").lower()
    if not h or h in ("127.0.0.1", "localhost", "::1"):
        return False
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False  # hostname — not auto-trusted
    if (ip.is_link_local or ip.is_loopback or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified):
        return False
    return bool(ip.is_private)


def _wsl_windows_host_candidates() -> list[str]:
    """Return private Windows-host addresses published by WSL's resolver.

    In the default WSL NAT topology, ``/etc/resolv.conf`` points at the
    Windows host.  A native Windows companion that deliberately binds a
    wildcard address is reachable there even though its Windows-loopback URL
    is not reachable from a sibling distro.  Treat these addresses exactly
    like other auto-discovered hosts: only private IP literals survive.
    """
    if os.name == "nt":
        return []
    try:
        lines = Path("/etc/resolv.conf").read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
    except OSError:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        fields = line.split("#", 1)[0].split()
        if len(fields) < 2 or fields[0].lower() != "nameserver":
            continue
        host = fields[1].strip().strip("[]")
        if host in seen or not _safe_auto_harvested_host(host):
            continue
        seen.add(host)
        out.append(host)
    return out


def _known_wsl_hosts() -> list[str]:
    hosts: list[str] = []
    # Operator-provided hosts are trusted verbatim (explicit allowlist).
    for raw in os.environ.get("TQ_MEDIA_MESH_WSL_HOSTS", "").split(","):
        host = raw.strip()
        if host:
            hosts.append(host)
    hosts.extend(_wsl_windows_host_candidates())
    # Auto-harvested hosts (user-writable JSON / discovery) are filtered.
    for directory in _registry_dirs():
        try:
            entries = list(directory.glob("*.json"))
        except OSError:
            entries = []
        for path in entries:
            data = _safe_load_json(path)
            endpoints = data.get("endpoints") if isinstance(data.get("endpoints"), dict) else {}
            for value in endpoints.values():
                parsed = urllib.parse.urlsplit(str(value or ""))
                host = parsed.hostname or ""
                if host and _safe_auto_harvested_host(host):
                    hosts.append(host)
    try:
        from tools import braveauto_tools

        base, _source = braveauto_tools._discover_braveauto_base_url()
        parsed = urllib.parse.urlsplit(base)
        if parsed.hostname and _safe_auto_harvested_host(parsed.hostname):
            hosts.append(parsed.hostname)
    except Exception:
        pass
    seen: set[str] = set()
    result: list[str] = []
    for host in hosts:
        if host in seen or host in ("127.0.0.1", "localhost", "::1"):
            continue
        seen.add(host)
        result.append(host)
    return result


def _prefer_wsl_host_for_loopback(url: str) -> str:
    if os.name == "nt":
        return url
    parsed = urllib.parse.urlsplit(url)
    if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return url
    hosts = _known_wsl_hosts()
    if not hosts:
        return url
    netloc = hosts[0]
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _video_page_auth(base_url: str, timeout_s: float) -> tuple[dict[str, str], str]:
    try:
        result = _http_request_json(base_url, "GET", "/", timeout_s=timeout_s)
    except ToolError:
        return {}, ""
    data = result.get("data")
    if not isinstance(data, str):
        return {}, ""
    match = _VIDEO_TOKEN_RE.search(data)
    if not match:
        return {}, ""
    return {"X-Bridge-Token": match.group("token")}, "page"


def _omni_session_auth(base_url: str, timeout_s: float) -> tuple[dict[str, str], str]:
    try:
        result = _http_request_json(
            base_url,
            "GET",
            "/api/session",
            timeout_s=timeout_s,
            redact_response=False,
        )
    except ToolError:
        return {}, ""
    data = result.get("data")
    if not isinstance(data, dict):
        return {}, ""
    header = str(data.get("header") or "X-Omni-Token").strip()
    token = str(data.get("token") or "").strip()
    if header and token:
        return {header: token}, "session"
    return {}, ""


def _auth_headers(app: dict, app_type: str, base_url: str, timeout_s: float = 2.0) -> tuple[dict[str, str], str]:
    if app_type == "video":
        # VME embeds the token in its local bootstrap page for the WebView.
        # Resolve that token against the exact candidate URL first so a stale
        # registry entry from another VME runtime cannot authenticate a live
        # native/source instance with the wrong token.
        auth, source = _video_page_auth(base_url, timeout_s)
        if auth:
            return _windows_companion_request_headers(auth, base_url), source
    auth, source = _auth_headers_offline(app, app_type)
    if auth:
        return _windows_companion_request_headers(auth, base_url), source
    if app_type == "omni":
        auth, source = _omni_session_auth(base_url, timeout_s)
        return _windows_companion_request_headers(auth, base_url), source
    return {}, ""


def _auth_headers_offline(app: dict, app_type: str) -> tuple[dict[str, str], str]:
    if app_type == "tts":
        token = os.environ.get("TTS_API_TOKEN", "").strip()
        if token:
            return {"X-TTS-API-Token": token}, "env:TTS_API_TOKEN"
    auth, source = _registry_auth(app, app_type)
    if auth:
        return auth, source
    if app_type == "tts":
        for path in _token_file_candidates(app, app_type):
            token = _read_token_file(path)
            if token:
                return {"X-TTS-API-Token": token}, f"file:{path}"
    if app_type == "omni":
        token = os.environ.get("OMNI_API_TOKEN", "").strip()
        if token:
            return {"X-Omni-Token": token}, "env:OMNI_API_TOKEN"
        for path in _token_file_candidates(app, app_type):
            token = _read_token_file(path)
            if token:
                return {"X-Omni-Token": token}, f"file:{path}"
    if app_type == "mediabuddy":
        token = os.environ.get("MEDIABUDDY_API_TOKEN", "").strip()
        source = "env:MEDIABUDDY_API_TOKEN"
        if not token:
            token = os.environ.get("IMAGEBUDDY_API_TOKEN", "").strip()
            source = "env:IMAGEBUDDY_API_TOKEN"
        if not token:
            token, source = _mediabuddy_api_token(app)
        if token:
            return {"x-api-token": token}, source
    return {}, ""


def _status_probe(
    app: dict,
    app_type: str,
    base_url: str,
    auth: dict[str, str],
    timeout_s: float,
) -> dict:
    auth = _windows_companion_request_headers(auth, base_url)
    endpoints = {
        "tts": (("/health", False), ("/api/capabilities", True), ("/api/models/status", True)),
        "video": (("/api/live", False), ("/api/capabilities", True), ("/api/audio/styles", True)),
        "omni": (
            ("/health", False),
            ("/api/capabilities", True),
            ("/api/comfy/instances", True),
            ("/api/audio_lab/status", True),
            ("/api/ace_step/status", True),
        ),
        "mediabuddy": (
            ("/api/v1/status", False),
            ("/api/v1/stats", False),
            ("/api/v1/vision/status", False),
        ),
    }[app_type]
    probes: dict[str, Any] = {}
    first_ok = False
    for index, (path, needs_auth) in enumerate(endpoints):
        if index > 0 and not first_ok:
            probes[path] = {"skipped": True, "reason": "base health probe did not answer"}
            continue
        if needs_auth and not auth:
            probes[path] = {"skipped": True, "reason": "auth token unavailable"}
            continue
        try:
            probes[path] = _http_request_json(
                base_url,
                "GET",
                path,
                headers=auth if (needs_auth or auth) else {},
                timeout_s=timeout_s,
            )
        except ToolError as exc:
            probes[path] = {
                "ok": False,
                "error": exc.message,
                "details": _redact(exc.details),
            }
        if index == 0:
            first = probes[path]
            first_ok = (
                isinstance(first, dict)
                and isinstance(first.get("status"), int)
                and first["status"] < 500
            )
    reachable = any(
        isinstance(item, dict) and isinstance(item.get("status"), int) and item["status"] < 500
        for item in probes.values()
    )
    return {"reachable": reachable, "probes": probes}


def _compact_status_data(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    compact: dict[str, Any] = {}
    for key in ("app", "title", "version", "status", "ok", "message", "service", "worker_count"):
        if data.get(key) not in (None, "", [], {}):
            compact[key] = data.get(key)
    for key in (
        "total_images",
        "total_videos",
        "total_photos",
        "total_size_bytes",
        "vision_processed",
        "instances_total",
        "instances_loaded",
        "ready",
        "precision",
    ):
        if data.get(key) not in (None, "", [], {}):
            compact[key] = data.get(key)
    capabilities = data.get("capabilities")
    if isinstance(capabilities, list):
        compact["capability_count"] = len(capabilities)
        compact["capabilities"] = capabilities[:12]
    models = data.get("models")
    if isinstance(models, dict):
        loaded = models.get("loaded")
        registered = models.get("registered")
        compact["models"] = {
            "loaded_count": len(loaded) if isinstance(loaded, list) else None,
            "registered_count": len(registered) if isinstance(registered, list) else None,
            "loaded": loaded[:12] if isinstance(loaded, list) else loaded,
        }
    readiness = data.get("readiness")
    if isinstance(readiness, dict):
        compact["readiness"] = {
            key: readiness.get(key)
            for key in (
                "comfyui_installed", "comfy_generation_ready",
                "workflow_count", "comfy_model_count", "blockers",
            )
            if readiness.get(key) not in (None, "", [], {})
        }
    styles = data.get("styles")
    if isinstance(styles, list):
        compact["style_count"] = len(styles)
        compact["style_ids"] = [
            style.get("id")
            for style in styles[:16]
            if isinstance(style, dict) and style.get("id")
        ]
    instances = data.get("instances")
    if isinstance(instances, list):
        compact["instance_count"] = len(instances)
        compact["instances"] = [
            {
                "id": inst.get("id") or inst.get("instance_id"),
                "status": inst.get("status"),
                "port": inst.get("port"),
            }
            for inst in instances[:8]
            if isinstance(inst, dict)
        ]
    return {k: v for k, v in compact.items() if v is not None}


def _compact_media_status_item(item: dict[str, Any], include_probe_details: bool = False) -> dict[str, Any]:
    status = item.get("status") if isinstance(item.get("status"), dict) else {}
    probes = status.get("probes") if isinstance(status.get("probes"), dict) else {}
    compact_probes: dict[str, Any] = {}
    problem_probes: list[dict[str, Any]] = []
    for path, probe in probes.items():
        if not isinstance(probe, dict):
            continue
        http_status = probe.get("status")
        ok = bool(isinstance(http_status, int) and http_status < 400)
        compact_probe: dict[str, Any] = {
            "status": http_status,
            "ok": ok,
        }
        if probe.get("skipped"):
            compact_probe["skipped"] = True
            compact_probe["reason"] = probe.get("reason")
        if probe.get("error"):
            compact_probe["error"] = str(probe.get("error"))[:240]
        if not ok or probe.get("skipped") or probe.get("error"):
            problem_probes.append({
                "path": str(path),
                **{k: v for k, v in compact_probe.items() if k in {"status", "ok", "skipped", "reason", "error"}},
            })
        data_summary = _compact_status_data(probe.get("data"))
        if data_summary:
            compact_probe["summary"] = data_summary
        compact_probes[str(path)] = {
            k: v for k, v in compact_probe.items() if v is not None
        }
    out = {
        "name": item.get("name"),
        "app_type": item.get("app_type"),
        "base_url": item.get("base_url"),
        "ok": bool(item.get("ok")),
        "capabilities": item.get("capabilities") or [],
    }
    if status:
        out["status"] = {
            "reachable": bool(status.get("reachable")),
            "probe_count": len(compact_probes),
        }
        if include_probe_details:
            out["path"] = item.get("path")
            out["auth"] = item.get("auth")
            out["status"]["probes"] = compact_probes
        elif problem_probes:
            out["status"]["problems"] = problem_probes[:3]
        if status.get("fallback_attempts"):
            fallback_attempts = status.get("fallback_attempts")
            if include_probe_details:
                out["status"]["fallback_attempts"] = fallback_attempts
            else:
                out["status"]["fallback_count"] = len(fallback_attempts) if isinstance(fallback_attempts, list) else 1
    return out


def _detect_media_needs(task_description: str, quality: str = "auto") -> dict[str, Any]:
    text = str(task_description or "").lower()
    quality_text = str(quality or "auto").lower()
    needs = {
        "research": any(word in text for word in ("research", "web", "browse", "sources", "facts")),
        "tts": any(word in text for word in ("tts", "voice", "narrat", "speech", "read aloud", "voiceover", "subtitles")),
        "image": any(word in text for word in ("image", "thumbnail", "picture", "comfy", "storyboard", "art", "stills")),
        "video": any(word in text for word in ("video", "youtube", "clip", "movie", "render", "edit", "subtitles")),
        "music": any(word in text for word in (
            "music",
            "song",
            "soundtrack",
            "score",
            "sfx",
            "sound effect",
            "audio bed",
            "stable audio",
            "ace-step",
            "ambience",
        )),
        "comfy": any(word in text for word in ("comfy", "workflow", "blueprint", "ltx", "wan", "image", "storyboard", "stills", "ai video")),
        "stock_media": any(word in text for word in (
            "stock media",
            "stock image",
            "stock photo",
            "stock video",
            "b-roll",
            "b roll",
            "pixabay",
            "pexels",
            "unsplash",
            "mediabuddy",
            "media buddy",
            "image buddy",
            "download images",
            "download videos",
            "find images",
            "find videos",
            "reference images",
            "reference video",
        )),
        "high_quality": (
            quality_text in {"high", "production", "final", "best"}
            or any(word in text for word in ("high quality", "production quality", "final quality", "cinematic", "comfy", "ltx", "wan"))
        ),
    }
    if "youtube" in text or ("make" in text and "video" in text):
        needs["tts"] = True
        needs["video"] = True
    asset_harvest_only = (
        needs["stock_media"]
        and any(word in text for word in ("find", "download", "search", "reference", "stock"))
        and not any(word in text for word in ("make", "render", "youtube", "narrat", "voiceover", "subtitles"))
    )
    if needs["video"] and not asset_harvest_only:
        needs["tts"] = True
    if needs["comfy"]:
        needs["image"] = True
    if needs["stock_media"] and any(word in text for word in ("video", "clip", "b-roll", "b roll", "footage")):
        needs["video"] = True
    elif needs["stock_media"]:
        needs["image"] = True
    needs["omni_audio"] = bool(
        needs["music"]
        and (
            needs["high_quality"]
            or any(word in text for word in ("stable audio", "ace", "ace-step", "singing", "song", "stem", "cover"))
        )
    )
    return needs


def _duration_hint_seconds(task_description: str) -> int | None:
    text = str(task_description or "").lower()
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?)\b",
        text,
    )
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2)
    if unit.startswith("min"):
        value *= 60
    return max(1, int(round(value)))


def _media_mesh_gpu_snapshot() -> dict[str, Any]:
    try:
        from bridge_common import detect_gpus
        raw_gpus = detect_gpus()
    except Exception as exc:  # noqa: BLE001 - GPU visibility is optional
        return {
            "available": False,
            "error": str(exc)[:240],
            "policy": "No GPU snapshot available; do not load heavy media models without an explicit fleet/status check.",
        }
    gpus: list[dict[str, Any]] = []
    for gpu in raw_gpus or []:
        if not isinstance(gpu, dict):
            continue
        total = int(gpu.get("vram_total") or 0)
        used = int(gpu.get("vram_used") or 0)
        free = max(0, total - used)
        pct = round((used / total * 100.0), 1) if total else 0.0
        gpus.append({
            "id": gpu.get("id"),
            "name": gpu.get("name"),
            "vram_total_mb": total,
            "vram_used_mb": used,
            "vram_free_mb": free,
            "used_pct": pct,
            "temp_c": gpu.get("temp"),
        })
    best = max(gpus, key=lambda item: item.get("vram_free_mb") or 0, default=None)
    return {
        "available": bool(gpus),
        "gpus": gpus,
        "summary": {
            "count": len(gpus),
            "total_free_mb": sum(int(item.get("vram_free_mb") or 0) for item in gpus),
            "best_free_gpu": best,
        },
        "policy": (
            "Use one heavy media model residency window at a time. Capture artifacts to disk, "
            "then unload/free before the next heavy stage."
        ),
    }


def _media_app_ok(status: dict[str, Any], app_type: str) -> bool:
    apps = status.get("apps") if isinstance(status.get("apps"), list) else []
    for app in apps:
        if isinstance(app, dict) and app.get("app_type") == app_type:
            return bool(app.get("ok"))
    return False


def _safe_media_tool_json(callable_obj, *args, **kwargs) -> dict[str, Any]:
    try:
        raw = callable_obj(*args, **kwargs)
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"ok": False, "error": "tool returned non-object JSON"}
    except Exception as exc:  # noqa: BLE001 - readiness should report gaps, not crash
        return {"ok": False, "error": str(exc)[:500]}


@register_tool(
    "media_mesh_status",
    "Read-only status for configured local media apps (Omni Studio, TTS Server, "
    "Video Maker Editor, MediaBuddy). Defaults to a compact health summary. Pass "
    "detail='full' only when you need full endpoint payloads. Does not launch "
    "apps or load models.",
    category="apps",
)
def media_mesh_status(probe: bool = True, timeout_s: float = 2.0, detail: str = "summary") -> str:
    """Return configured media apps and optional light status probes."""
    detail_mode = str(detail or "summary").strip().lower()
    full_detail = detail_mode in {"full", "raw", "verbose", "all"}
    diagnostic_detail = detail_mode in {"diagnostic", "diagnostics", "probes", "compact_with_probes"}
    apps = []
    by_type = {}
    for app in _media_apps().values():
        app_type = app.get("app_type")
        if app_type in by_type:
            continue
        by_type[app_type] = app
    for app_type in ("tts", "video", "omni", "mediabuddy"):
        app = by_type.get(app_type)
        if not app:
            continue
        base_candidates = _candidate_base_urls(app, app_type)
        if probe:
            base_candidates = _windows_companion_transport_candidates(
                base_candidates, app_type
            )
        if not base_candidates:
            continue
        base = base_candidates[0]
        if probe:
            auth, source = _auth_headers_offline(app, app_type)
        else:
            auth, source = _auth_headers(app, app_type, base, timeout_s=timeout_s)
        item = {
            "name": app.get("name"),
            "app_type": app_type,
            "path": app.get("path"),
            "base_url": base,
            "capabilities": app.get("capabilities") or [],
            "auth": {
                "available": bool(auth),
                "header": next(iter(auth.keys()), ""),
                "source": source,
            },
        }
        if probe:
            status = _status_probe(app, app_type, base, auth, timeout_s)
            fallback_attempts: list[dict[str, Any]] = []
            if not status.get("reachable") and len(base_candidates) > 1:
                for fallback_base in base_candidates[1:]:
                    fallback_auth, fallback_source = _auth_headers_offline(app, app_type)
                    fallback_status = _status_probe(app, app_type, fallback_base, fallback_auth, timeout_s)
                    fallback_attempts.append({
                        "base_url": fallback_base,
                        "reachable": bool(fallback_status.get("reachable")),
                    })
                    if fallback_status.get("reachable"):
                        base = fallback_base
                        auth, source = fallback_auth, fallback_source
                        item["base_url"] = base
                        item["auth"] = {
                            "available": bool(auth),
                            "header": next(iter(auth.keys()), ""),
                            "source": source,
                        }
                        status = fallback_status
                        break
            if status.get("reachable") and not auth:
                auth, source = _auth_headers(app, app_type, base, timeout_s=timeout_s)
                item["auth"] = {
                    "available": bool(auth),
                    "header": next(iter(auth.keys()), ""),
                    "source": source,
                }
                if auth:
                    status = _status_probe(app, app_type, base, auth, timeout_s)
            if fallback_attempts:
                status["fallback_attempts"] = fallback_attempts
            item["status"] = status
            item["ok"] = bool(status.get("reachable"))
        else:
            item["ok"] = True
        apps.append(item if full_detail else _compact_media_status_item(
            item,
            include_probe_details=diagnostic_detail,
        ))
    return _json({"ok": True, "apps": _redact(apps)})


@register_tool(
    "media_mesh_production_readiness",
    "Build a compact, read-mostly readiness and routing packet for an autonomous "
    "media job. It checks the local media app mesh, optional TTS/Omni setup "
    "readiness, GPU headroom, blockers, VRAM policy, and recommends the next "
    "media tool to call. Use this before high-quality or multi-app media work.",
    category="apps",
)
def media_mesh_production_readiness(
    task_description: str,
    quality: str = "auto",
    include_setup: bool = True,
    include_vram: bool = True,
    timeout_s: float = 2.0,
) -> str:
    """Return one actionable readiness/route packet for media orchestration."""
    needs = _detect_media_needs(task_description, quality)
    duration_s = _duration_hint_seconds(task_description)
    status = _safe_media_tool_json(
        media_mesh_status,
        probe=True,
        timeout_s=max(0.5, min(float(timeout_s or 2.0), 10.0)),
        detail="summary",
    )
    setup: dict[str, Any] = {}
    if include_setup and needs.get("tts"):
        setup["tts"] = _safe_media_tool_json(
            media_mesh_tts_setup,
            "readiness",
            timeout_s=max(1.0, min(float(timeout_s or 2.0), 20.0)),
        )
    if include_setup and ((needs.get("image") and not needs.get("stock_media")) or needs.get("comfy") or needs.get("omni_audio")):
        setup["omni"] = _safe_media_tool_json(
            media_mesh_omni_setup,
            "readiness",
            timeout_s=max(1.0, min(float(timeout_s or 2.0), 20.0)),
        )
    gpu = _media_mesh_gpu_snapshot() if include_vram else {
        "available": False,
        "skipped": True,
        "policy": "VRAM snapshot skipped by caller.",
    }

    blockers: list[str] = []
    warnings: list[str] = []
    required_apps = ["video"] if needs.get("video") else []
    if needs.get("tts"):
        required_apps.append("tts")
    if (needs.get("image") and not needs.get("stock_media")) or needs.get("comfy") or needs.get("omni_audio"):
        required_apps.append("omni")
    if needs.get("stock_media"):
        required_apps.append("mediabuddy")
    required_apps = sorted(set(required_apps))
    for app_type in required_apps:
        if not _media_app_ok(status, app_type):
            blockers.append(f"{app_type} app is not reachable")
    for name, payload in setup.items():
        if not payload.get("ok"):
            warnings.append(f"{name} setup readiness returned an error")
    if include_vram and not gpu.get("available"):
        warnings.append("GPU/VRAM snapshot unavailable; heavy model scheduling needs an explicit check")

    simple_duration = duration_s is None or duration_s <= 90
    if needs.get("video"):
        if simple_duration and not needs.get("high_quality") and not needs.get("comfy"):
            next_tool = "media_mesh_make_video"
            route = "lightweight_one_pass_video"
        else:
            next_tool = "media_mesh_video_plan"
            route = "planned_multi_stage_media_production"
    elif needs.get("tts"):
        next_tool = "media_mesh_tts_setup"
        route = "tts_readiness_then_generation"
    elif needs.get("music"):
        if needs.get("omni_audio"):
            next_tool = "media_mesh_omni_setup"
            route = "omni_audio_asset_generation"
        else:
            next_tool = "media_mesh_api_call"
            route = "video_maker_lightweight_audio_generation"
    elif needs.get("stock_media"):
        next_tool = "media_mesh_api_call"
        route = "mediabuddy_search_download_asset_harvest"
    elif needs.get("image") or needs.get("comfy"):
        next_tool = "media_mesh_omni_setup"
        route = "omni_or_comfy_asset_generation"
    else:
        next_tool = "media_mesh_recipe"
        route = "media_recipe_only"

    if blockers:
        next_action = "start_or_repair_required_apps"
    elif next_tool == "media_mesh_make_video":
        next_action = "call media_mesh_make_video once, then verify artifact and stop"
    elif next_tool == "media_mesh_video_plan":
        next_action = "call media_mesh_video_plan, then generate assets in VRAM-safe order"
    else:
        next_action = f"call {next_tool}"

    readiness_score = 10
    readiness_score -= min(6, len(blockers) * 3)
    readiness_score -= min(3, len(warnings))
    if needs.get("high_quality") and not setup.get("omni", {}).get("ok", False):
        readiness_score -= 1
    readiness_score = max(0, min(10, readiness_score))

    return _json({
        "ok": not blockers,
        "task_description": task_description,
        "quality": quality,
        "duration_hint_s": duration_s,
        "detected_needs": needs,
        "required_apps": required_apps,
        "status": status,
        "setup": setup,
        "gpu": gpu,
        "route": route,
        "next_tool": next_tool,
        "next_action": next_action,
        "blockers": blockers,
        "warnings": warnings,
        "readiness_score": readiness_score,
        "resource_policy": {
            "status_first": True,
            "parent_owns_vram": True,
            "heavy_media_stages_are_serial": True,
            "capture_artifacts_before_unload": True,
            "preferred_order": [
                "readiness/status",
                "script and scene plan",
                "TTS narration and SRT",
                "music/SFX",
                "MediaBuddy stock/reference assets when useful",
                "Comfy/Omni visual assets",
                "Video Maker assembly/render",
                "cleanup/unload/free",
            ],
        },
    })


@register_tool(
    "media_mesh_api_call",
    "Call an allowed endpoint on a configured local media app. GET is allowed by "
    "default. POST/PUT/PATCH/DELETE require allow_mutation=true; unload/stop/"
    "cancel/delete/uninstall/kill/shutdown paths also require allow_destructive=true. "
    "Auth tokens are injected internally and redacted from results.",
    category="apps",
)
def media_mesh_api_call(
    app_name: str,
    method: str,
    path: str,
    body_json: str = "",
    instance_id: str = "",
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 30.0,
) -> str:
    """Call a configured media-app API endpoint with guardrails."""
    app = _resolve_app(app_name)
    app_type = app["app_type"]
    selector = str(instance_id or "").strip()
    raw_candidates = (
        _candidate_base_urls(app, app_type, selector)
        if selector else _candidate_base_urls(app, app_type)
    )
    base_candidates = _windows_companion_transport_candidates(
        raw_candidates, app_type
    )
    if not base_candidates:
        raw_base = _normalize_url(app.get("base_url") or app.get("api_url") or app.get("ui_url"))
        if raw_base:
            _validate_base_url(raw_base, app)
        available = [
            item.get("instance_id")
            for item in _companion_instance_catalog(app, app_type)
        ]
        raise ToolError(
            CODE_VALIDATION,
            "requested app instance is not discoverable" if selector else
            "configured app has no base_url",
            {
                "app": app.get("name"),
                "instance_id": selector or "auto",
                "available": available,
            },
        )
    normalized_path = _normalize_path(path)
    if not _path_allowed(app_type, normalized_path):
        raise ToolError(
            CODE_BLOCKED,
            "endpoint is outside the media mesh allowlist",
            {"app_type": app_type, "path": normalized_path},
        )
    request_method = str(method or "GET").strip().upper()
    if request_method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ToolError(CODE_VALIDATION, "unsupported HTTP method", {"method": method})
    if request_method != "GET" and not allow_mutation:
        raise ToolError(
            CODE_BLOCKED,
            "mutating media app calls require allow_mutation=true",
            {"method": request_method, "path": normalized_path},
        )
    if _is_destructive(request_method, normalized_path) and not allow_destructive:
        raise ToolError(
            CODE_BLOCKED,
            "destructive media app calls require allow_destructive=true",
            {"method": request_method, "path": normalized_path},
        )

    body: Any = None
    if body_json.strip():
        try:
            body = json.loads(body_json)
        except json.JSONDecodeError as exc:
            raise ToolError(CODE_VALIDATION, "body_json must be valid JSON", {"error": str(exc)}) from exc
        if not isinstance(body, (dict, list)):
            raise ToolError(CODE_VALIDATION, "body_json must decode to an object or array")

    last_error: ToolError | None = None
    fallback_attempts: list[dict[str, Any]] = []
    result: dict[str, Any] | None = None
    auth: dict[str, str] = {}
    auth_source = ""
    base = base_candidates[0]
    for candidate in base_candidates:
        try:
            candidate_auth, candidate_auth_source = _auth_headers(
                app,
                app_type,
                candidate,
                timeout_s=min(float(timeout_s), 5.0),
            )
            candidate_result = _http_request_json(
                candidate,
                request_method,
                normalized_path,
                headers=candidate_auth,
                body=body,
                timeout_s=float(timeout_s),
            )
            if candidate_result.get("malformed_json"):
                last_error = ToolError(
                    CODE_UPSTREAM,
                    "media app returned malformed JSON",
                    {"path": normalized_path, "base_url": candidate},
                    retryable=True,
                )
                fallback_attempts.append({
                    "base_url": candidate,
                    "ok": False,
                    "status": candidate_result.get("status"),
                    "malformed_json": True,
                })
                continue
        except ToolError as exc:
            if exc.code != CODE_UPSTREAM:
                raise
            last_error = exc
            fallback_attempts.append({"base_url": candidate, "ok": False, "error": exc.message})
            continue
        base = candidate
        auth = candidate_auth
        auth_source = candidate_auth_source
        result = candidate_result
        fallback_attempts.append({
            "base_url": candidate,
            "ok": 200 <= int(candidate_result.get("status", 0)) < 300,
            "status": candidate_result.get("status"),
        })
        break
    if result is None:
        assert last_error is not None
        last_error.details = dict(last_error.details or {}, fallback_attempts=fallback_attempts)
        raise last_error
    result = _redact(result)
    if app_type == "mediabuddy" and normalized_path == "/api/v1/search":
        result = _summarize_mediabuddy_search_response(result)
    return _json({
        "ok": 200 <= int(result.get("status", 0)) < 300,
        "app": app.get("name"),
        "app_type": app_type,
        "instance_id": selector or "auto",
        "base_url": base,
        "method": request_method,
        "path": normalized_path,
        "auth": {
            "available": bool(auth),
            "header": next(iter(auth.keys()), ""),
            "source": auth_source,
        },
        "fallback_attempts": fallback_attempts,
        "response": result,
    })


def _media_app_unavailable_json(app_type: str, action: str, exc: ToolError) -> str:
    details = dict(exc.details or {})
    return _json({
        "ok": False,
        "reachable": False,
        "app_type": app_type,
        "action": action,
        "error": exc.message,
        "details": details,
        "next_action": (
            "Treat this app route as unavailable for this turn; do not retry "
            "setup/status calls unless the user confirms the app is running."
        ),
    })


def _setup_status_summary(status_payload: dict[str, Any]) -> dict[str, Any]:
    models = status_payload.get("models")
    if not isinstance(models, dict):
        return {"counts": {}, "models": {}}
    counts: dict[str, int] = {}
    model_status: dict[str, str] = {}
    not_ready: dict[str, str] = {}
    for model_id, info in sorted(models.items()):
        status = "unknown"
        if isinstance(info, dict):
            status = str(info.get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
        model_status[str(model_id)] = status
        if status not in ("ready", "packages_only"):
            not_ready[str(model_id)] = status
    return {
        "counts": counts,
        "models": model_status,
        "not_ready": not_ready,
        "active_installs": status_payload.get("active_installs", {}),
    }


def _tts_readiness_summary(payloads: dict[str, dict[str, Any]]) -> dict[str, Any]:
    setup = _setup_status_summary(payloads.get("setup", {}))
    models_status = payloads.get("models_status", {})
    voices_payload = payloads.get("voices", {})
    schema_payload = payloads.get("schema", {})
    workers_payload = payloads.get("workers", {})

    ready_models = [
        model for model, status in setup.get("models", {}).items()
        if status in ("ready", "packages_only")
    ]
    active_installs = setup.get("active_installs", {})
    loaded = []
    if isinstance(models_status, dict):
        for model, info in models_status.items():
            if isinstance(info, dict) and info.get("loaded"):
                loaded.append(str(model))
    voices = voices_payload.get("voices") if isinstance(voices_payload, dict) else []
    schema_models = schema_payload.get("models") if isinstance(schema_payload, dict) else {}
    model_count = len(schema_models) if isinstance(schema_models, dict) else len(setup.get("models", {}))
    workers = workers_payload.get("workers") if isinstance(workers_payload, dict) else []
    worker_count = len(workers) if isinstance(workers, list) else 0

    next_actions: list[str] = []
    if active_installs and active_installs.get("count", 0):
        next_actions.append("poll setup status; an install is currently active")
    if not ready_models:
        next_actions.append("install at least one TTS model with media_mesh_tts_setup(action='install')")
    if not loaded and ready_models:
        next_actions.append("load or spawn a worker for the selected ready model before long narration")
    if isinstance(voices, list) and not voices:
        next_actions.append("upload a reference voice only when the selected model needs voice cloning")

    return {
        "ready_model_count": len(ready_models),
        "registered_model_count": model_count,
        "loaded_models": sorted(loaded),
        "worker_count": worker_count,
        "voice_reference_count": len(voices) if isinstance(voices, list) else 0,
        "setup": setup,
        "next_actions": next_actions,
    }


def _tts_model_plan_from_schema(schema: dict[str, Any], task_description: str) -> dict[str, Any]:
    models = schema.get("models") if isinstance(schema, dict) else {}
    if isinstance(models, list):
        models = {
            str(item.get("id") or item.get("model") or item.get("name") or ""): item
            for item in models
            if isinstance(item, dict) and (item.get("id") or item.get("model") or item.get("name"))
        }
    if not isinstance(models, dict):
        models = {}
    text = str(task_description or "").lower()
    wants_clone = any(word in text for word in ("clone", "reference voice", "my voice", "same voice", "voice sample"))
    wants_dialogue = any(word in text for word in ("dialogue", "conversation", "multi-speaker", "two speakers", "podcast"))
    wants_fast = any(word in text for word in ("fast", "quick", "draft", "preview"))
    wants_expressive = any(word in text for word in ("expressive", "emotion", "dramatic", "scary", "narration", "story"))

    candidates: list[dict[str, Any]] = []
    for model_id, info in models.items():
        if not isinstance(info, dict):
            continue
        caps = dict(info.get("capabilities")) if isinstance(info.get("capabilities"), dict) else {}
        desc = f"{info.get('desc') or ''} {info.get('name') or ''} {model_id}".lower()
        if not caps:
            caps = {
                "ref_audio": any(word in desc for word in ("clone", "reference", "speaker-conditioned")),
                "ref_text": "transcript" in desc or "reference text" in desc,
                "style_tags": any(word in desc for word in ("expressive", "emotion", "style", "dialogue", "conversation")),
                "builtin_voices": str(model_id) in {
                    "edge", "kokoro", "xtts", "bark", "speecht5", "parler", "outetts", "vits",
                    "voxtral", "csm", "orpheus",
                },
            }
        score = 0
        reasons = []
        if wants_fast and model_id in ("edge", "kokoro", "vits"):
            score += 3
            reasons.append("fast/lightweight")
        if wants_clone and caps.get("ref_audio"):
            score += 3
            reasons.append("supports reference audio")
        if wants_dialogue and model_id in ("dia", "vibevoice", "higgs", "csm", "orpheus"):
            score += 2
            reasons.append("better dialogue/multispeaker fit")
        if wants_expressive and (caps.get("style_tags") or model_id in ("orpheus", "dia", "chatterbox", "parler", "qwen")):
            score += 2
            reasons.append("expressive/style controls")
        if caps.get("builtin_voices"):
            score += 1
            reasons.append("has built-in voices")
        if model_id in ("qwen", "kokoro", "edge", "orpheus"):
            score += 1
            reasons.append("good general-purpose default")
        candidates.append({
            "model": model_id,
            "display": info.get("name") or info.get("display") or model_id,
            "score": score,
            "reasons": reasons[:4],
            "capabilities": caps,
        })
    candidates.sort(key=lambda item: (-item["score"], item["model"]))
    return {
        "task_description": task_description,
        "recommendations": candidates[:8],
        "selection_hints": {
            "voice_cloning": wants_clone,
            "dialogue": wants_dialogue,
            "fast_preview": wants_fast,
            "expressive": wants_expressive,
        },
    }


def _safe_setup_model(model: str) -> str:
    value = str(model or "").strip()
    if not value:
        raise ToolError(CODE_VALIDATION, "model is required")
    if value == "all":
        return value
    if not _SAFE_MODEL_ID_RE.fullmatch(value):
        raise ToolError(CODE_VALIDATION, "model must be a simple TTS model id", {"model": model})
    return value


def _safe_omni_model(model: str) -> str:
    value = str(model or "").strip()
    if not value:
        raise ToolError(CODE_VALIDATION, "model is required")
    if not _SAFE_MODEL_ID_RE.fullmatch(value):
        raise ToolError(CODE_VALIDATION, "model must be a simple Omni model id", {"model": model})
    return value


def _safe_blueprint_filename(filename: str) -> str:
    value = str(filename or "").strip()
    if not value:
        return ""
    if ".." in value or not _SAFE_BLUEPRINT_FILENAME_RE.fullmatch(value):
        raise ToolError(CODE_VALIDATION, "filename must be one ComfyUI blueprint .json file", {"filename": filename})
    return value


def _safe_comfy_category(category: str) -> str:
    value = str(category or "").strip()
    if not _SAFE_COMFY_CATEGORY_RE.fullmatch(value):
        raise ToolError(CODE_VALIDATION, "category must be a simple ComfyUI model category", {"category": category})
    return value


def _safe_job_id(job_id: str) -> str:
    value = str(job_id or "").strip()
    if not _SAFE_JOB_ID_RE.fullmatch(value):
        raise ToolError(CODE_VALIDATION, "job_id must be a simple job id", {"job_id": job_id})
    return value


def _resolve_video_music_style_id(requested: str, default_style: str, hint: str = "") -> tuple[str, list[str]]:
    requested_text = str(requested or "").strip()
    fallback = str(default_style or "cinematic_ambient").strip() or "cinematic_ambient"
    if not requested_text:
        return fallback, []
    normalized_request = re.sub(r"[^a-z0-9]+", "_", requested_text.lower()).strip("_")
    warnings: list[str] = []
    try:
        styles_call = json.loads(media_mesh_api_call(
            "video",
            "GET",
            "/api/audio/styles",
            timeout_s=12.0,
        ))
        styles = styles_call.get("response", {}).get("data", {}).get("styles")
    except Exception:
        styles = None
    if not isinstance(styles, list) or not styles:
        return normalized_request or fallback, []

    ids = {
        str(style.get("id") or "").strip(): style
        for style in styles
        if isinstance(style, dict) and str(style.get("id") or "").strip()
    }
    if requested_text in ids:
        return requested_text, []
    if normalized_request in ids:
        return normalized_request, []

    query = _slug(f"{requested_text} {hint}")
    keyword_preferences = [
        (("scary", "horror", "tense", "suspense", "dread", "dark", "impact", "trailer"), ("dark_trailer", "drone", "cinematic_ambient")),
        (("future", "futuristic", "synth", "neon", "pulse", "electronic", "cyber"), ("cinematic_ambient", "ambient_evolving", "synthwave")),
        (("subtle", "soft", "background", "non distracting", "atmosphere", "ambient"), ("cinematic_ambient", "ambient_evolving", "drone")),
        (("piano", "sad", "melancholy"), ("solo_piano_sad", "cinematic_ambient")),
        (("upbeat", "bright", "happy"), ("solo_piano_upbeat", "synthwave")),
        (("lofi", "chill", "chillhop"), ("lofi_chillhop", "lo_fi_house")),
        (("orchestral", "epic", "cinematic"), ("cinematic_orchestral", "dark_trailer", "cinematic_ambient")),
    ]
    for needles, preferred_ids in keyword_preferences:
        if any(needle in query for needle in needles):
            for style_id in preferred_ids:
                if style_id in ids:
                    warnings.append(f"normalized music style {requested_text!r} to {style_id!r}")
                    return style_id, warnings

    tokens = {
        token
        for token in re.split(r"\s+", query)
        if len(token) >= 4 and token not in {"style", "music", "sound", "audio", "track", "volume"}
    }
    best_id = fallback if fallback in ids else next(iter(ids))
    best_score = -1
    for style_id, style in ids.items():
        style_text = _slug(" ".join(
            str(style.get(key) or "")
            for key in ("id", "name", "description", "backend")
        ))
        score = sum(1 for token in tokens if token in style_text)
        if score > best_score:
            best_id = style_id
            best_score = score
    if best_id != requested_text:
        warnings.append(f"normalized music style {requested_text!r} to {best_id!r}")
    return best_id, warnings


def _remember_media_artifact_path(path: str) -> None:
    value = str(path or "").strip()
    if not value:
        return
    try:
        from tools.builtin import _remember_recent_agent_artifact_path
        _remember_recent_agent_artifact_path(value)
    except Exception:
        pass


def _resolve_video_artifact_path(raw_path: str) -> str:
    raw = str(raw_path or "").strip()
    if not raw:
        return ""
    if _path_exists_current_os(raw):
        return str(_win_path_to_current_os(raw).expanduser())
    normalized = raw.replace("\\", "/")
    if normalized.startswith("/exports/") or normalized.startswith("exports/"):
        try:
            app = _resolve_app("video")
            root = _win_path_to_current_os(str(app.get("path") or "")).expanduser()
            rel = normalized.lstrip("/")
            candidate = root / rel
            if candidate.exists():
                return str(candidate)
        except Exception:
            return ""
    return ""


def _compact_video_artifact(artifact: Any) -> dict[str, Any] | None:
    if not isinstance(artifact, dict):
        return None
    out: dict[str, Any] = {}
    for key in ("path", "url", "name", "filename", "mime", "media_type"):
        if artifact.get(key):
            out[key] = artifact.get(key)
    for key in ("duration", "duration_s", "size_bytes", "width", "height"):
        if artifact.get(key) is not None:
            out[key] = artifact.get(key)
    metadata = artifact.get("metadata")
    if isinstance(metadata, dict):
        for key in ("filename", "size_bytes"):
            if metadata.get(key) is not None and key not in out:
                out[key] = metadata.get(key)
    candidate_paths = [
        str(out.get("path") or ""),
        str(out.get("url") or ""),
    ]
    if not out.get("path") and out.get("filename"):
        candidate_paths.append(f"/exports/{out.get('filename')}")
    for candidate in candidate_paths:
        resolved = _resolve_video_artifact_path(candidate)
        if resolved:
            out["resolved_path"] = resolved
            out["canvas_path"] = resolved
            _remember_media_artifact_path(resolved)
            break
    return out or None


def _compact_video_job(job: Any) -> dict[str, Any] | None:
    if not isinstance(job, dict):
        return None
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    compact: dict[str, Any] = {}
    for key in ("id", "status", "progress", "created_at", "updated_at", "error", "message"):
        if job.get(key) is not None:
            compact[key] = job.get(key)
    artifact = _compact_video_artifact(result.get("artifact"))
    if artifact:
        compact["artifact"] = artifact
    return compact or None


def _compact_media_call(call: Any) -> dict[str, Any]:
    if not isinstance(call, dict):
        return {"ok": False, "error": "invalid call record"}
    compact: dict[str, Any] = {
        "path": call.get("path"),
        "ok": bool(call.get("ok")),
    }
    for key in ("method", "skipped", "reason", "error"):
        if call.get(key) is not None:
            compact[key] = call.get(key)
    response = call.get("response") if isinstance(call.get("response"), dict) else {}
    if response.get("status") is not None:
        compact["status"] = response.get("status")
    data = response.get("data") if isinstance(response.get("data"), dict) else {}
    for key in ("ok", "valid", "errors", "warnings", "message", "error"):
        if data.get(key) not in (None, "", [], {}):
            compact[key] = data.get(key)
    job = _compact_video_job(data.get("job"))
    if job:
        compact["job"] = job
    artifact = _compact_video_artifact(data.get("artifact"))
    if artifact:
        compact["artifact"] = artifact
    return compact


def _compact_cleanup_call(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {"ok": False, "error": str(item)[:200]}
    response = item.get("response") if isinstance(item.get("response"), dict) else {}
    data = response.get("data") if isinstance(response.get("data"), dict) else {}
    compact = {
        "path": item.get("path"),
        "ok": bool(item.get("ok")),
    }
    for key in ("model", "status", "workers_killed"):
        if data.get(key) is not None:
            compact[key] = data.get(key)
    if item.get("error"):
        compact["error"] = item.get("error")
    return compact


def _compact_video_plan(plan: dict[str, Any]) -> dict[str, Any]:
    production = plan.get("production") if isinstance(plan.get("production"), dict) else {}
    scenes = plan.get("scenes") if isinstance(plan.get("scenes"), list) else []
    return {
        "title": production.get("title"),
        "duration_s": production.get("duration_s"),
        "scene_count": len(scenes),
        "scenes": [
            {
                "id": scene.get("id"),
                "title": scene.get("title"),
                "start_s": scene.get("start_s"),
                "end_s": scene.get("end_s"),
                "duration_s": scene.get("duration_s"),
            }
            for scene in scenes
            if isinstance(scene, dict)
        ],
    }


def _compact_tts_job(job: Any, *, voice: str = "", voice_warnings: list[str] | None = None) -> dict[str, Any]:
    if not isinstance(job, dict):
        return {}
    chunks = job.get("chunks") if isinstance(job.get("chunks"), list) else []
    first_chunk = next((chunk for chunk in chunks if isinstance(chunk, dict)), {})
    compact: dict[str, Any] = {}
    for key in (
        "job_id", "model", "status", "failure_reason", "total_chunks",
        "chunks_completed", "duration_sec", "total_duration_sec",
        "final_file", "job_dir", "saved_to", "audio_path", "srt_path",
    ):
        if job.get(key) not in (None, "", [], {}):
            compact[key] = job.get(key)
    progress = job.get("progress") if isinstance(job.get("progress"), dict) else {}
    if progress:
        compact["progress"] = {
            key: progress.get(key)
            for key in ("stage", "message")
            if progress.get(key) not in (None, "")
        }
    if first_chunk:
        compact["chunk_error"] = {
            key: first_chunk.get(key)
            for key in ("index", "processing_error", "verification_passed")
            if first_chunk.get(key) not in (None, "")
        }
    if voice:
        compact["voice"] = voice
    if voice_warnings:
        compact["voice_warnings"] = voice_warnings
    return compact


def _normalize_tts_voice(model: str, voice: str) -> tuple[str, list[str]]:
    """Resolve vague local-model voice prose to concrete server voice IDs."""
    model_id = str(model or "").strip().lower().replace("-", "_")
    requested = str(voice or "").strip()
    warnings: list[str] = []
    if model_id == "edge":
        default_voice = "en-US-GuyNeural"
        if not requested:
            return default_voice, warnings
        # Edge voices are concrete IDs like en-US-GuyNeural. Small local
        # models often pass prose such as "clear English voice"; treat that
        # as a preference, not as a literal ID.
        if re.match(r"^[a-z]{2}-[A-Z]{2}-[A-Za-z0-9]+Neural$", requested):
            return requested, warnings
        warnings.append(f"normalized unsupported Edge voice {requested!r} to {default_voice}")
        return default_voice, warnings
    if requested.lower() in {
        "clear voice", "clear english voice", "english voice", "narrator",
        "male voice", "female voice", "voiceover", "voice over",
    }:
        warnings.append(f"ignored generic voice request {requested!r} for TTS model {model_id or 'unknown'}")
        return "", warnings
    return requested, warnings


def _omni_setup_summary(status_payload: dict[str, Any]) -> dict[str, Any]:
    status = status_payload.get("status")
    if not isinstance(status, dict):
        return {"counts": {}, "models": {}, "comfyui": {}}
    counts = {"installed": 0, "missing": 0}
    models: dict[str, dict[str, Any]] = {}
    not_ready: dict[str, str] = {}
    for model_id, info in sorted(status.items()):
        if model_id == "comfyui" or not isinstance(info, dict):
            continue
        installed = bool(info.get("installed"))
        counts["installed" if installed else "missing"] += 1
        variants = info.get("variants") if isinstance(info.get("variants"), list) else []
        installed_variants = sum(1 for item in variants if isinstance(item, dict) and item.get("installed"))
        models[str(model_id)] = {
            "installed": installed,
            "weights_installed": bool(info.get("weights_installed")),
            "override_installed": bool(info.get("override_installed")),
            "installed_variants": installed_variants,
            "total_variants": len(variants),
        }
        if not installed:
            not_ready[str(model_id)] = "missing_weights_or_packages"
    comfyui = status.get("comfyui") if isinstance(status.get("comfyui"), dict) else {}
    return {
        "counts": counts,
        "models": models,
        "not_ready": not_ready,
        "comfyui": {
            "installed": bool(comfyui.get("installed")),
            "manager_installed": bool(comfyui.get("manager_installed")),
        },
    }


def _omni_blueprint_summary(payload: dict[str, Any]) -> dict[str, Any]:
    missing = payload.get("missing")
    models = payload.get("models")
    missing_items = missing if isinstance(missing, list) else []
    model_items = models if isinstance(models, list) else []
    by_category: dict[str, int] = {}
    examples: list[str] = []
    for item in missing_items:
        if not isinstance(item, dict):
            continue
        category = str(item.get("category") or "unknown")
        by_category[category] = by_category.get(category, 0) + 1
        if len(examples) < 12:
            examples.append(f"{category}/{item.get('name')}")
    return {
        "summary_only": bool(payload.get("summary_only")),
        "total_blueprints": payload.get("total_blueprints", 0),
        "total_templates": payload.get("total_templates", payload.get("total_blueprints", 0)),
        "total_models": payload.get("total_models", len(model_items)),
        "total_missing": payload.get("total_missing", len(missing_items)),
        "missing_by_category": by_category,
        "missing_examples": examples,
        "source_counts": payload.get("source_counts", {}),
        "template_packages": payload.get("template_packages", []),
    }


def _omni_instances_summary(payload: dict[str, Any]) -> dict[str, Any]:
    instances = payload.get("instances") if isinstance(payload, dict) else []
    if not isinstance(instances, list):
        instances = []
    by_status: dict[str, int] = {}
    loaded: list[str] = []
    for item in instances:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "unknown")
        by_status[status] = by_status.get(status, 0) + 1
        model = item.get("model") or item.get("workflow") or item.get("id")
        if model:
            loaded.append(str(model))
    return {
        "count": len(instances),
        "by_status": by_status,
        "loaded_or_active": loaded[:20],
    }


def _omni_jobs_summary(payload: dict[str, Any]) -> dict[str, Any]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else []
    if not isinstance(jobs, list):
        jobs = []
    by_status: dict[str, int] = {}
    active: list[dict[str, Any]] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        status = str(job.get("status") or "unknown")
        by_status[status] = by_status.get(status, 0) + 1
        if status in ("queued", "running", "cancelling"):
            active.append({
                "job_id": job.get("job_id"),
                "kind": job.get("kind"),
                "status": status,
                "progress": job.get("progress"),
                "meta": job.get("meta"),
            })
    return {
        "count": len(jobs),
        "by_status": by_status,
        "active": active[:20],
    }


@register_tool(
    "media_mesh_tts_setup",
    "Check or start TTS Server package/model setup through the guarded media mesh. "
    "Use action=readiness/status before TTS work, action=plan to choose an engine, "
    "action=dryrun to validate text/chunking, action=install for one model, or "
    "action=install_all to finish TTS setup sequentially in the server background. "
    "Use action=cancel or cancel_all only to stop a bad active setup run.",
    category="apps",
)
def media_mesh_tts_setup(
    action: str = "status",
    model: str = "",
    task_description: str = "",
    text: str = "",
    voice: str = "",
    output_format: str = "wav",
    profile: str = "",
    wait_s: float = 0.0,
    poll_s: float = 12.0,
    timeout_s: float = 30.0,
) -> str:
    """Guarded TTS setup helper for local agents.

    The TTS server owns the real installer. This wrapper gives weaker local
    agents a simple, discoverable tool instead of requiring them to remember
    raw setup URLs and mutation flags.
    """
    requested = str(action or "status").strip().lower().replace("-", "_")
    if requested in ("status", "check"):
        try:
            result = json.loads(media_mesh_api_call("tts", "GET", "/api/setup/status", timeout_s=timeout_s))
        except ToolError as exc:
            if exc.code == CODE_UPSTREAM:
                return _media_app_unavailable_json("tts", "status", exc)
            raise
        data = result.get("response", {}).get("data", {})
        return _json({
            "ok": bool(result.get("ok")),
            "action": "status",
            "setup": _setup_status_summary(data if isinstance(data, dict) else {}),
            "response": result.get("response"),
        })

    if requested in ("readiness", "ready", "autonomy_status"):
        payloads: dict[str, dict[str, Any]] = {}
        for name, path in (
            ("setup", "/api/setup/status"),
            ("models_status", "/api/models/status"),
            ("voices", "/api/voices"),
            ("schema", "/api/schema/tts"),
            ("workers", "/api/workers"),
        ):
            try:
                result = json.loads(media_mesh_api_call("tts", "GET", path, timeout_s=timeout_s))
            except ToolError as exc:
                if exc.code == CODE_UPSTREAM:
                    return _media_app_unavailable_json("tts", "readiness", exc)
                raise
            payloads[name] = _coerce_json_dict(result.get("response", {}).get("data", {}))
        return _json({
            "ok": True,
            "action": "readiness",
            "readiness": _tts_readiness_summary(payloads),
        })

    if requested in ("plan", "recommend", "recommend_model"):
        try:
            schema = json.loads(media_mesh_api_call("tts", "GET", "/api/models", timeout_s=timeout_s))
        except ToolError as exc:
            if exc.code == CODE_UPSTREAM:
                return _media_app_unavailable_json("tts", "plan", exc)
            raise
        data = _coerce_json_dict(schema.get("response", {}).get("data", {}))
        return _json({
            "ok": bool(schema.get("ok")),
            "action": "plan",
            "plan": _tts_model_plan_from_schema(data, task_description),
        })

    if requested in ("capabilities", "model_capabilities"):
        target = _safe_setup_model(model)
        if target == "all":
            raise ToolError(CODE_VALIDATION, "model capabilities requires one TTS model id")
        result = json.loads(media_mesh_api_call(
            "tts",
            "GET",
            f"/api/tts/{target}/capabilities",
            timeout_s=timeout_s,
        ))
        return _json({
            "ok": bool(result.get("ok")),
            "action": "capabilities",
            "model": target,
            "capabilities": result.get("response", {}).get("data"),
        })

    if requested in ("dryrun", "preview"):
        target = _safe_setup_model(model)
        if target == "all":
            raise ToolError(CODE_VALIDATION, "TTS dryrun requires one model id")
        if not text.strip():
            raise ToolError(CODE_VALIDATION, "text is required for TTS dryrun")
        body: dict[str, Any] = {"text": text, "format": output_format or "wav"}
        if voice.strip():
            body["voice"] = voice.strip()
        if profile.strip():
            body["profile"] = profile.strip()
        result = json.loads(media_mesh_api_call(
            "tts",
            "POST",
            f"/api/tts/{target}/dryrun",
            json.dumps(body),
            allow_mutation=True,
            timeout_s=timeout_s,
        ))
        return _json({
            "ok": bool(result.get("ok")),
            "action": "dryrun",
            "model": target,
            "dryrun": result.get("response", {}).get("data"),
        })

    if requested in ("cancel", "stop"):
        target = _safe_setup_model(model)
        result = json.loads(media_mesh_api_call(
            "tts",
            "POST",
            f"/api/setup/cancel/{target}",
            allow_mutation=True,
            allow_destructive=True,
            timeout_s=timeout_s,
        ))
        return _json({
            "ok": bool(result.get("ok")),
            "action": "cancel",
            "model": target,
            "response": result.get("response"),
        })
    if requested in ("cancel_all", "stop_all"):
        target = "all"
        result = json.loads(media_mesh_api_call(
            "tts",
            "POST",
            "/api/setup/cancel/all",
            allow_mutation=True,
            allow_destructive=True,
            timeout_s=timeout_s,
        ))
        return _json({
            "ok": bool(result.get("ok")),
            "action": "cancel_all",
            "model": target,
            "response": result.get("response"),
        })

    if requested in ("install", "download"):
        target = _safe_setup_model(model)
        path = f"/api/setup/install/{target}"
    elif requested in ("install_all", "download_all", "finish", "finish_setup"):
        target = "all"
        path = "/api/setup/install/all"
    else:
        raise ToolError(
            CODE_VALIDATION,
            "unsupported TTS setup action",
            {
                "action": action,
                "allowed": [
                    "status", "readiness", "plan", "capabilities", "dryrun",
                    "install", "install_all", "cancel", "cancel_all",
                ],
            },
        )

    start = json.loads(media_mesh_api_call(
        "tts",
        "POST",
        path,
        allow_mutation=True,
        timeout_s=timeout_s,
    ))
    out: dict[str, Any] = {
        "ok": bool(start.get("ok")),
        "action": requested,
        "model": target,
        "started": start.get("response", {}).get("data"),
        "waited_s": 0.0,
    }
    max_wait = max(0.0, float(wait_s or 0.0))
    if max_wait <= 0:
        return _json(out)

    interval = max(2.0, min(float(poll_s or 12.0), 60.0))
    deadline = time.monotonic() + max_wait
    last_summary: dict[str, Any] = {}
    while time.monotonic() < deadline:
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
        status = json.loads(media_mesh_api_call("tts", "GET", "/api/setup/status", timeout_s=timeout_s))
        data = status.get("response", {}).get("data", {})
        last_summary = _setup_status_summary(data if isinstance(data, dict) else {})
        out["waited_s"] = round(max_wait - max(0.0, deadline - time.monotonic()), 1)
        out["setup"] = last_summary
        if target == "all":
            if "installing" not in last_summary.get("counts", {}):
                break
        else:
            model_status = last_summary.get("models", {}).get(target)
            if model_status and model_status != "installing":
                break
    return _json(out)


@register_tool(
    "media_mesh_omni_setup",
    "Check or start Omni Studio setup through the guarded media mesh. "
    "Use action=status before Comfy/Omni work, action=blueprints to inspect "
    "live ComfyUI blueprint model requirements, and action=install_blueprints "
    "to download missing blueprint assets in a single server-owned background job.",
    category="apps",
)
def media_mesh_omni_setup(
    action: str = "status",
    model: str = "",
    variant_id: str = "",
    category: str = "",
    repo: str = "",
    file: str = "",
    name: str = "",
    filename: str = "",
    repo_url: str = "",
    ref: str = "",
    job_id: str = "",
    missing_only: bool = True,
    summary_only: bool = True,
    include_templates: bool = False,
    limit: int = 500,
    wait_s: float = 0.0,
    poll_s: float = 12.0,
    timeout_s: float = 30.0,
) -> str:
    """Guarded Omni setup helper for local agents.

    The Omni server owns model, node, and Comfy asset installers. This wrapper
    gives agents a small set of explicit setup verbs instead of requiring raw
    endpoint guessing or shell access.
    """
    requested = str(action or "status").strip().lower().replace("-", "_")

    if requested in ("status", "check", "readiness", "ready"):
        try:
            setup = json.loads(media_mesh_api_call("omni", "GET", "/api/setup/status", timeout_s=timeout_s))
            blueprints = json.loads(media_mesh_api_call(
                "omni",
                "GET",
                "/api/assets/comfy/blueprints/requirements?missing_only=true&summary_only=true",
                timeout_s=timeout_s,
            ))
            jobs_result = json.loads(media_mesh_api_call(
                "omni",
                "GET",
                "/api/jobs?kind=comfy_asset_install&status=running&limit=20",
                timeout_s=timeout_s,
            ))
            instances = json.loads(media_mesh_api_call(
                "omni",
                "GET",
                "/api/comfy/instances",
                timeout_s=timeout_s,
            ))
        except ToolError as exc:
            if exc.code == CODE_UPSTREAM:
                return _media_app_unavailable_json("omni", requested, exc)
            raise
        setup_data = setup.get("response", {}).get("data", {})
        blueprint_data = blueprints.get("response", {}).get("data", {})
        jobs_data = jobs_result.get("response", {}).get("data", {})
        instances_data = instances.get("response", {}).get("data", {})
        job_summary = _omni_jobs_summary(jobs_data if isinstance(jobs_data, dict) else {})
        blueprint_summary = _omni_blueprint_summary(blueprint_data if isinstance(blueprint_data, dict) else {})
        next_actions = []
        blueprint_error = None
        if not blueprints.get("ok"):
            response = blueprints.get("response") if isinstance(blueprints.get("response"), dict) else {}
            blueprint_error = {
                "status": response.get("status"),
                "detail": response.get("data"),
            }
            next_actions.append("restart Omni Studio so the Comfy blueprint requirements endpoint is available")
        if blueprint_summary.get("total_missing", 0):
            next_actions.append("run media_mesh_omni_setup(action='install_blueprints') before blueprint workflow generation")
        if job_summary.get("active"):
            next_actions.append("poll media_mesh_omni_setup(action='jobs') or wait_job until active setup jobs finish")
        return _json({
            "ok": bool(setup.get("ok")) and bool(blueprints.get("ok")) and bool(jobs_result.get("ok")) and bool(instances.get("ok")),
            "action": requested,
            "setup": _omni_setup_summary(setup_data if isinstance(setup_data, dict) else {}),
            "blueprints": blueprint_summary,
            "blueprint_endpoint_error": blueprint_error,
            "comfy_instances": _omni_instances_summary(instances_data if isinstance(instances_data, dict) else {}),
            "jobs": job_summary,
            "next_actions": next_actions,
        })

    if requested in ("blueprints", "blueprint_status", "requirements"):
        blueprint_file = _safe_blueprint_filename(filename)
        # A repository-wide full requirement scan can exceed several MB as
        # Comfy's dynamic template catalog grows. Default to the fast inventory
        # summary; request full model-level details for one named template, or
        # explicitly opt out when the caller truly needs the entire report.
        use_summary = bool(summary_only) and not blueprint_file
        query = {
            "missing_only": "true" if missing_only else "false",
            "summary_only": "true" if use_summary else "false",
            "include_templates": "true" if include_templates else "false",
        }
        if blueprint_file:
            query["filename"] = blueprint_file
        path = "/api/assets/comfy/blueprints/requirements?" + urllib.parse.urlencode(query)
        try:
            result = json.loads(media_mesh_api_call("omni", "GET", path, timeout_s=timeout_s))
        except ToolError as exc:
            if exc.code == CODE_UPSTREAM:
                return _media_app_unavailable_json("omni", "blueprints", exc)
            raise
        data = result.get("response", {}).get("data", {})
        return _json({
            "ok": bool(result.get("ok")),
            "action": "blueprints",
            "filename": blueprint_file or None,
            "summary": _omni_blueprint_summary(data if isinstance(data, dict) else {}),
        })

    if requested in ("jobs", "asset_jobs"):
        safe_limit = max(1, min(int(limit or 200), 1000))
        path = f"/api/jobs?kind=comfy_asset_install&limit={safe_limit}"
        result = json.loads(media_mesh_api_call("omni", "GET", path, timeout_s=timeout_s))
        data = result.get("response", {}).get("data", {})
        return _json({
            "ok": bool(result.get("ok")),
            "action": "jobs",
            "summary": _omni_jobs_summary(data if isinstance(data, dict) else {}),
            "jobs": data.get("jobs", []) if isinstance(data, dict) else [],
        })

    if requested in ("wait_job", "job_status"):
        target_job = _safe_job_id(job_id)
        out: dict[str, Any] = {
            "ok": True,
            "action": requested,
            "job_id": target_job,
            "waited_s": 0.0,
        }
        max_wait = max(0.0, float(wait_s or 0.0))
        interval = max(2.0, min(float(poll_s or 12.0), 60.0))
        deadline = time.monotonic() + max_wait
        while True:
            result = json.loads(media_mesh_api_call(
                "omni",
                "GET",
                f"/api/jobs/{target_job}",
                timeout_s=timeout_s,
            ))
            job_data = result.get("response", {}).get("data", {})
            out["ok"] = bool(result.get("ok"))
            out["job"] = job_data
            status = str(job_data.get("status") or "") if isinstance(job_data, dict) else ""
            if status and status not in ("queued", "running", "cancelling"):
                break
            if max_wait <= 0 or time.monotonic() >= deadline:
                break
            time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
            out["waited_s"] = round(max_wait - max(0.0, deadline - time.monotonic()), 1)
        return _json(out)

    if requested in ("cancel", "cancel_job"):
        target_job = _safe_job_id(job_id)
        result = json.loads(media_mesh_api_call(
            "omni",
            "POST",
            f"/api/jobs/{target_job}/cancel",
            allow_mutation=True,
            allow_destructive=True,
            timeout_s=timeout_s,
        ))
        return _json({
            "ok": bool(result.get("ok")),
            "action": "cancel_job",
            "job_id": target_job,
            "response": result.get("response"),
        })

    body: dict[str, Any]
    path: str
    started_action = requested
    if requested in ("install_blueprints", "install_blueprint", "download_blueprints"):
        blueprint_file = _safe_blueprint_filename(filename)
        body = {
            "filename": blueprint_file or None,
            "missing_only": bool(missing_only),
            "limit": max(1, min(int(limit or 500), 2000)),
        }
        path = "/api/assets/comfy/blueprints/install"
    elif requested in ("install_model", "download_model"):
        target = _safe_omni_model(model)
        body = {}
        path = f"/api/setup/install/{target}"
    elif requested in ("install_variant", "download_variant"):
        target = _safe_omni_model(model)
        variant = str(variant_id or "").strip()
        if not _SAFE_MODEL_ID_RE.fullmatch(variant):
            raise ToolError(CODE_VALIDATION, "variant_id must be a simple id", {"variant_id": variant_id})
        body = {"model": target, "variant_id": variant}
        path = "/api/setup/install-variant"
    elif requested in ("install_asset", "download_asset"):
        asset_category = _safe_comfy_category(category)
        if not repo.strip():
            raise ToolError(CODE_VALIDATION, "repo is required for install_asset")
        body = {"repo": repo.strip()}
        if file.strip():
            body["file"] = file.strip()
        if name.strip():
            body["name"] = name.strip()
        path = f"/api/assets/comfy/{asset_category}/install"
    elif requested in ("install_node", "download_node"):
        if not repo_url.strip():
            raise ToolError(CODE_VALIDATION, "repo_url is required for install_node")
        body = {"repo_url": repo_url.strip()}
        if ref.strip():
            body["ref"] = ref.strip()
        path = "/api/assets/comfy/nodes/install"
    else:
        raise ToolError(
            CODE_VALIDATION,
            "unsupported Omni setup action",
            {
                "action": action,
                "allowed": [
                    "status", "blueprints", "install_blueprints", "install_model",
                    "install_variant", "install_asset", "install_node", "jobs",
                    "wait_job", "cancel_job",
                ],
            },
        )

    start = json.loads(media_mesh_api_call(
        "omni",
        "POST",
        path,
        json.dumps(body),
        allow_mutation=True,
        timeout_s=timeout_s,
    ))
    start_data = start.get("response", {}).get("data", {})
    out: dict[str, Any] = {
        "ok": bool(start.get("ok")),
        "action": started_action,
        "started": start_data,
        "waited_s": 0.0,
    }
    target_job = start_data.get("job_id") if isinstance(start_data, dict) else None
    max_wait = max(0.0, float(wait_s or 0.0))
    if not target_job or max_wait <= 0:
        return _json(out)

    interval = max(2.0, min(float(poll_s or 12.0), 60.0))
    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
        job_result = json.loads(media_mesh_api_call(
            "omni",
            "GET",
            f"/api/jobs/{_safe_job_id(str(target_job))}",
            timeout_s=timeout_s,
        ))
        job_data = job_result.get("response", {}).get("data", {})
        out["waited_s"] = round(max_wait - max(0.0, deadline - time.monotonic()), 1)
        out["job"] = job_data
        status = str(job_data.get("status") or "") if isinstance(job_data, dict) else ""
        if status and status not in ("queued", "running", "cancelling"):
            break
    return _json(out)


@register_tool(
    "media_mesh_recipe",
    "Return a structured coordination recipe for common local media tasks. "
    "Read-only; does not call apps. Use before coordinating TTS, Omni Studio, "
    "and Video Maker Editor for multi-step media production.",
    category="apps",
)
def media_mesh_recipe(task_description: str) -> str:
    """Return endpoint-level guidance for a local media workflow."""
    text = str(task_description or "").lower()
    needs_research = any(word in text for word in ("research", "web", "browse", "sources", "facts"))
    needs_tts = any(word in text for word in ("tts", "voice", "narrat", "speech", "read aloud", "voiceover"))
    needs_image = any(word in text for word in ("image", "thumbnail", "picture", "comfy", "storyboard", "art"))
    needs_video = any(word in text for word in ("video", "youtube", "clip", "movie", "render", "edit"))
    needs_music = any(word in text for word in ("music", "song", "soundtrack", "sfx", "sound effect", "audio bed"))
    needs_stock = any(word in text for word in (
        "stock media", "stock image", "stock photo", "stock video", "b-roll", "b roll",
        "pixabay", "pexels", "unsplash", "mediabuddy", "media buddy", "find images",
        "find videos", "download images", "download videos", "reference images",
    ))

    if "youtube" in text or ("make" in text and "video" in text):
        needs_tts = True
        needs_video = True
        needs_image = True
    if needs_video:
        needs_image = True
    if needs_stock:
        needs_image = True
    needs_ai_image = needs_image and (
        not needs_stock
        or any(word in text for word in ("comfy", "ai image", "ai video", "generate", "storyboard", "thumbnail", "art"))
    )

    steps: list[dict[str, Any]] = [
        {
            "step": "status_gate",
            "tool": "media_mesh_status",
            "purpose": "Confirm which configured apps are reachable and read their lightweight capabilities before loading any model or starting a generation job.",
            "mutation": False,
        }
    ]
    if needs_research:
        steps.append({
            "step": "research",
            "app": "BraveAuto or web tools",
            "purpose": "Gather facts/sources before script writing. Keep browser automation separate from media model residency.",
            "mutation": False,
        })
    steps.append({
        "step": "script_and_plan",
        "app": "TQ orchestrator",
        "purpose": "Draft outline, scenes, narration, shot list, asset list, and render acceptance criteria before media generation.",
        "mutation": False,
    })
    if needs_tts:
        steps.append({
            "step": "tts_setup_gate",
            "app": "TTS Server",
            "tool": "media_mesh_tts_setup",
            "purpose": "Check package/weight readiness, choose an engine, and dry-run the narration plan before generation.",
            "actions": ["readiness", "plan", "capabilities", "dryrun", "install", "install_all"],
            "mutation": True,
        })
        steps.append({
            "step": "narration",
            "app": "TTS Server",
            "status_endpoints": ["GET /health", "GET /api/capabilities", "GET /api/models/status", "GET /api/setup/status"],
            "generation_endpoints": [
                "POST /api/workers/spawn",
                "POST /api/tts/{model}/submit",
                "GET /api/jobs/{job_id}",
                "GET /api/jobs/{job_id}/output",
                "POST /api/workers/{worker_id}/unload",
            ],
            "notes": "Use async submit for long scripts; unload workers after final audio artifacts are captured.",
        })
    if needs_stock:
        steps.append({
            "step": "stock_asset_search",
            "app": "MediaBuddy",
            "tool": "media_mesh_api_call",
            "status_endpoints": ["GET /api/v1/status", "GET /api/v1/stats", "GET /api/v1/vision/status"],
            "generation_endpoints": [
                "POST /api/v1/search",
                "POST /api/v1/combo/search-download",
                "POST /api/v1/topics",
                "POST /api/v1/topics/{topic_id}/more",
                "GET /api/v1/images?kind=video",
            ],
            "purpose": "Search, download, and re-query stock/reference photos or clips before heavier AI generation.",
            "mutation": True,
        })
    if needs_ai_image:
        steps.append({
            "step": "omni_setup_gate",
            "app": "Omni Studio",
            "tool": "media_mesh_omni_setup",
            "purpose": "Check Omni/Comfy readiness and live ComfyUI blueprint model requirements before visual generation; start missing blueprint asset installs through Omni when needed.",
            "actions": ["readiness", "blueprints", "install_blueprints", "jobs", "wait_job", "install_asset", "install_node"],
            "mutation": True,
        })
        steps.append({
            "step": "image_or_storyboard_assets",
            "app": "Omni Studio",
            "status_endpoints": ["GET /health", "GET /api/capabilities", "GET /api/comfy/instances", "GET /api/assets/comfy/blueprints/requirements"],
            "generation_endpoints": [
                "POST /api/comfy/start",
                "POST /api/workflows/run or POST /api/workflows/{filename}/run",
                "GET /api/outputs",
                "POST /api/comfy/{instance_id}/stop",
            ],
            "notes": "Start Comfy only when needed, generate stills/storyboards/thumbnails, then stop the instance to free VRAM.",
        })
    if needs_music:
        steps.append({
            "step": "music_sfx_generation",
            "app": "Omni Studio or Video Maker Editor",
            "tool": "media_mesh_omni_setup",
            "status_endpoints": [
                "GET /api/audio_lab/status",
                "GET /api/ace_step/status",
                "GET /api/audio/styles",
            ],
            "generation_endpoints": [
                "POST /api/audio_lab/load",
                "POST /api/audio_lab/generate",
                "GET /api/audio_lab/outputs/{job_id}",
                "POST /api/audio_lab/unload",
                "POST /api/ace_step/load",
                "POST /api/ace_step/generate",
                "GET /api/ace_step/outputs/{job_id}",
                "POST /api/ace_step/unload",
                "POST /api/audio/generate",
                "POST /api/audio/generate_random",
            ],
            "notes": "Use Omni Audio Lab/ACE-Step for higher quality generated audio; use Video Maker lightweight audio for fast drafts and low-VRAM tests.",
        })
    if needs_video or needs_music:
        steps.append({
            "step": "video_assembly_and_render",
            "app": "Video Maker Editor",
            "status_endpoints": ["GET /api/live", "GET /api/capabilities", "GET /api/audio/styles"],
            "generation_endpoints": [
                "POST /api/audio/generate",
                "POST /api/audio/generate_random",
            ] if needs_music else [],
            "render_endpoints": [
                "GET /api/project/current",
                "POST /api/project/subtitles/import",
                "POST /api/project/current",
                "POST /api/render/jobs",
                "GET /api/render/jobs/{job_id}",
            ],
            "notes": "Use Video Maker for timeline assembly, subtitles, lightweight procedural audio/effects, and final render. Heavy AI image/video/music generation belongs to Omni/Comfy or Omni audio endpoints.",
        })
    steps.append({
        "step": "cleanup_and_verify",
        "tool": "media_mesh_status",
        "purpose": "Verify generated artifacts and confirm no unnecessary media workers/models remain loaded.",
        "mutation": False,
    })

    return _json({
        "ok": True,
        "task": task_description,
        "detected_needs": {
            "research": needs_research,
            "tts": needs_tts,
            "image": needs_image,
            "video": needs_video,
            "music_or_sfx": needs_music,
            "stock_media": needs_stock,
        },
        "policy": {
            "status_first": True,
            "load_one_heavy_media_stack_at_a_time": True,
            "unload_after_artifact_capture": True,
            "use_media_mesh_api_call_not_shell_or_curl": True,
        },
        "steps": steps,
    })


@register_tool(
    "media_mesh_video_plan",
    "Create a structured full-video production manifest from a user brief. "
    "Read-only; plans script, scenes, TTS, Omni/Comfy assets, Video Maker "
    "timeline, VRAM residency policy, and acceptance checks.",
    category="apps",
)
def media_mesh_video_plan(
    task_description: str,
    title: str = "",
    duration_s: int = 60,
    scene_count: int = 0,
    style: str = "",
    aspect_ratio: str = "16:9",
    research_mode: str = "auto",
) -> str:
    """Return a typed production manifest for full-video orchestration."""
    mode = str(research_mode or "auto").strip().lower()
    if mode not in ("auto", "always", "never"):
        raise ToolError(CODE_VALIDATION, "research_mode must be auto, always, or never")
    include_research = None
    if mode == "always":
        include_research = True
    elif mode == "never":
        include_research = False
    return _json(_build_video_manifest(
        task_description,
        title=title,
        duration_s=duration_s,
        scene_count=scene_count,
        style=style,
        aspect_ratio=aspect_ratio,
        include_research=include_research,
    ))


@register_tool(
    "media_mesh_srt_to_text_clips",
    "Convert SRT subtitle text or an SRT file into Video Maker timed text clips. "
    "Read-only helper for importing TTS captions into a project timeline.",
    category="apps",
)
def media_mesh_srt_to_text_clips(
    srt_text: str = "",
    srt_path: str = "",
    track: int = 0,
    start_offset_s: float = 0.0,
    style_json: str = "",
) -> str:
    """Convert SRT content into Video Maker text clip JSON."""
    text = _read_srt_text(srt_text=srt_text, srt_path=srt_path)
    if not text.strip():
        raise ToolError(CODE_VALIDATION, "srt_text or srt_path is required")
    style = _text_style_from_json(style_json)
    clips = _parse_srt_to_clips(
        text,
        track=_clamp_int(track, 0, 0, 99),
        start_offset_s=_clamp_float(start_offset_s, 0.0, -3600.0, 3600.0),
        style=style,
    )
    return _json({
        "ok": bool(clips),
        "clip_count": len(clips),
        "clips": clips,
    })


@register_tool(
    "media_mesh_video_prepare",
    "Prepare a Video Maker project from a media_mesh_video_plan manifest and "
    "optional generated asset paths. Can validate, save/set-current, or queue "
    "render only when allow_mutation=true.",
    category="apps",
)
def media_mesh_video_prepare(
    manifest_json: str,
    asset_map_json: str = "",
    narration_audio_path: str = "",
    narration_audio_duration_s: float = 0.0,
    srt_text: str = "",
    srt_path: str = "",
    music_audio_path: str = "",
    music_audio_duration_s: float = 0.0,
    music_volume: float = 0.28,
    sfx_json: str = "",
    generate_procedural_visuals: bool = False,
    validate_with_video: bool = False,
    save_project: bool = False,
    set_current: bool = False,
    queue_render: bool = False,
    allow_mutation: bool = False,
    timeout_s: float = 60.0,
) -> str:
    """Build and optionally submit a Video Maker project from a production manifest."""
    manifest = _load_json_object(manifest_json, "manifest_json")
    if isinstance(manifest.get("manifest"), dict):
        manifest = manifest["manifest"]
    asset_map = _load_json_object(asset_map_json, "asset_map_json") if str(asset_map_json or "").strip() else {}
    manifest = json.loads(json.dumps(manifest))
    manifest = _apply_asset_map(manifest, asset_map)
    _resolve_mediabuddy_sources(manifest)

    production = manifest.get("production") if isinstance(manifest.get("production"), dict) else {}
    requested_duration = _clamp_float(production.get("duration_s"), 60.0, 0.1, 7200.0)
    audio_path = str(narration_audio_path or asset_map.get("narration_audio_path") or "").strip()
    asset_duration = (
        asset_map.get("narration_audio_duration_s")
        or asset_map.get("audio_duration_s")
        or narration_audio_duration_s
    )
    srt_source_path = str(srt_path or asset_map.get("srt_path") or "").strip()
    srt_source_text = _read_srt_text(srt_text=srt_text, srt_path=srt_source_path)
    srt_duration = _timeline_end_for_clips(_parse_srt_to_clips(srt_source_text, track=0)) if srt_source_text.strip() else 0.0
    narration_duration, narration_duration_source, timing_warnings = _resolve_narration_duration(audio_path, asset_duration)
    duration_source = "plan"
    duration = requested_duration
    if narration_duration > 0:
        duration = narration_duration
        duration_source = narration_duration_source or "narration"
    elif srt_duration > 0:
        duration = srt_duration
        duration_source = "srt"
    if abs(duration - requested_duration) > 0.05:
        manifest = _retime_manifest_to_duration(manifest, duration)
        production = manifest.get("production") if isinstance(manifest.get("production"), dict) else {}
    if generate_procedural_visuals and not allow_mutation:
        raise ToolError(
            CODE_BLOCKED,
            "procedural visual generation requires allow_mutation=true",
            {"generate_procedural_visuals": True},
        )
    procedural_visual_count = 0
    if generate_procedural_visuals:
        procedural_visual_count = _ensure_procedural_visuals(manifest)

    project = _manifest_to_video_project(manifest)
    if procedural_visual_count:
        output = project.setdefault("output", {})
        output["scale_quality"] = "fast"
        output["fps_interpolation"] = "off"
        output["auto_download_models"] = False
    _add_narration_audio(project, audio_path, duration)
    music_path = str(
        music_audio_path
        or asset_map.get("music_audio_path")
        or asset_map.get("music_bed_path")
        or asset_map.get("music_path")
        or ""
    ).strip()
    music_duration, music_duration_source, music_warnings = _resolve_narration_duration(
        music_path,
        asset_map.get("music_audio_duration_s")
        or asset_map.get("music_duration_s")
        or music_audio_duration_s,
    )
    timing_warnings.extend(music_warnings)
    music_clip_count = _add_repeating_audio_bed(
        project,
        path=music_path,
        total_duration_s=duration,
        source_duration_s=music_duration or duration,
        volume=music_volume,
    )
    sfx_clip_count = 0
    for item in _sfx_items_from_inputs(asset_map, sfx_json):
        sfx_path = str(item.get("path") or item.get("source_path") or item.get("asset_path") or "").strip()
        if not sfx_path:
            continue
        sfx_start = _clamp_float(item.get("start_at", item.get("start_s", 0.0)), 0.0, 0.0, duration)
        sfx_duration, _sfx_duration_source, sfx_warnings = _resolve_narration_duration(
            sfx_path,
            item.get("duration_s") or item.get("duration") or item.get("length_s"),
        )
        timing_warnings.extend(sfx_warnings)
        remaining = max(0.1, duration - sfx_start)
        if _add_audio_clip(
            project,
            path=sfx_path,
            start_at=sfx_start,
            duration_s=min(sfx_duration or remaining, remaining),
            track=4,
            volume=_clamp_float(item.get("volume"), 0.72, 0.0, 4.0),
            normalize=False,
        ):
            sfx_clip_count += 1

    subtitle_clips: list[dict[str, Any]] = []
    subtitle_source = "none"
    if srt_source_text.strip():
        subtitle_clips = _parse_srt_to_clips(srt_source_text, track=0)
        subtitle_clips = _trim_clips_to_duration(subtitle_clips, duration)
        timeline = project.setdefault("timeline", {})
        clips = timeline.setdefault("clips", [])
        clips[:] = [clip for clip in clips if not (isinstance(clip, dict) and clip.get("type") == "text")]
        clips.extend(subtitle_clips)
        subtitle_source = "tts_srt"
    elif audio_path:
        timeline = project.setdefault("timeline", {})
        clips = timeline.setdefault("clips", [])
        removed = len([clip for clip in clips if isinstance(clip, dict) and clip.get("type") == "text"])
        if removed:
            clips[:] = [clip for clip in clips if not (isinstance(clip, dict) and clip.get("type") == "text")]
            timing_warnings.append(
                f"removed {removed} planned text clip(s) because narration audio is present but no TTS SRT was attached"
            )
        subtitle_source = "none_removed_planned_text"
    project.setdefault("timeline", {})["transitions"] = []

    needs_video_call = bool(validate_with_video or save_project or set_current or queue_render or generate_procedural_visuals)
    if needs_video_call and not allow_mutation:
        raise ToolError(
            CODE_BLOCKED,
            "video app validation/save/current/render or procedural visual generation requires allow_mutation=true",
            {
                "validate_with_video": bool(validate_with_video),
                "save_project": bool(save_project),
                "set_current": bool(set_current),
                "queue_render": bool(queue_render),
                "generate_procedural_visuals": bool(generate_procedural_visuals),
            },
        )

    calls: list[dict[str, Any]] = []
    blocked_by_prior_failure = False
    if validate_with_video:
        call = _video_api_call("/api/project/validate", {"project": project}, timeout_s)
        calls.append(call)
        blocked_by_prior_failure = not bool(call.get("ok"))
    for enabled, path, body in (
        (set_current, "/api/project/current", {"project": project}),
        (
            save_project,
            "/api/project/save",
            {"name": project.get("name") or "tq-video-project", "project": project},
        ),
        (queue_render, "/api/render/jobs", {"project": project}),
    ):
        if not enabled:
            continue
        if blocked_by_prior_failure:
            calls.append({
                "ok": False,
                "path": path,
                "skipped": True,
                "reason": "skipped because an earlier Video Maker validation or mutation call failed",
            })
            continue
        call = _video_api_call(path, body, timeout_s)
        calls.append(call)
        blocked_by_prior_failure = not bool(call.get("ok"))

    call_ok = all(bool(item.get("ok")) for item in calls) if calls else True
    clips = project.get("timeline", {}).get("clips", [])
    visual_clip_count = len([clip for clip in clips if clip.get("type") in ("image", "video")])
    text_clip_count = len([clip for clip in clips if clip.get("type") == "text"])
    renderable_clip_count = visual_clip_count + text_clip_count
    next_steps = [
        "Run with validate_with_video=true and allow_mutation=true while Video Maker is running.",
        "Queue render only after validation reports ok.",
    ]
    if visual_clip_count == 0:
        next_steps.insert(0, "Generate or attach visual scene asset paths for richer output; text-over-background render remains possible.")
    if not audio_path:
        next_steps.insert(0, "Attach narration audio before render.")

    return _json({
        "ok": call_ok,
        "project": project,
        "summary": {
            "title": production.get("title") or project.get("name"),
            "duration_s": duration,
            "requested_duration_s": requested_duration,
            "duration_source": duration_source,
            "audio_duration_s": narration_duration,
            "srt_duration_s": srt_duration,
            "scene_count": len(manifest.get("scenes") or []),
            "clip_count": len(clips),
            "visual_clip_count": visual_clip_count,
            "procedural_visual_count": procedural_visual_count,
            "text_clip_count": text_clip_count,
            "subtitle_clip_count": len(subtitle_clips),
            "subtitle_source": subtitle_source,
            "has_narration_audio": bool(audio_path),
            "music_clip_count": music_clip_count,
            "music_duration_s": music_duration,
            "music_duration_source": music_duration_source,
            "sfx_clip_count": sfx_clip_count,
            "ready_for_render": bool(audio_path and renderable_clip_count > 0),
        },
        "resource_policy": manifest.get("resource_policy") or {},
        "video_calls": calls,
        "timing_warnings": timing_warnings,
        "next_steps": next_steps,
    })


@register_tool(
    "media_mesh_make_video",
    "Execute a bounded narrated-video assembly path from a brief and verified "
    "app-produced assets: generate TTS narration/SRT, prepare a Video Maker "
    "project, queue/poll render, and unload TTS workers afterward. It does not "
    "manufacture placeholder visuals or captions outside the companion apps. "
    "This mutates local apps "
    "and may render media; do not call it for planning-only, no-render, "
    "no-download, no-install, or no-model-load dry runs.",
    category="apps",
)
def media_mesh_make_video(
    task_description: str,
    title: str = "",
    duration_s: int = 30,
    scene_count: int = 0,
    style: str = "",
    tts_model: str = "edge",
    voice: str = "en-US-GuyNeural",
    music_audio_path: str = "",
    music_style: str = "",
    generate_music: bool = False,
    music_volume: float = 0.28,
    sfx_json: str = "",
    render: bool = True,
    fallback_visuals: bool = False,
    require_tts_srt: bool = True,
    poll_timeout_s: float = 300.0,
    unload_after: bool = True,
) -> str:
    """Produce a basic narrated Video Maker render from a video brief."""
    if fallback_visuals:
        return _json({
            "ok": False,
            "stage": "visual_assets",
            "error": (
                "procedural placeholder visuals are disabled for creator work; "
                "supply verified image/video assets from Omni, ComfyUI, or Media Buddy"
            ),
        })
    plan = json.loads(media_mesh_video_plan(
        task_description,
        title=title,
        duration_s=duration_s,
        scene_count=scene_count,
        style=style,
        research_mode="never",
    ))
    narration_text = plan.get("script", {}).get("narration_text") or task_description
    model = _filename_slug(tts_model, "edge").replace("-", "_")
    resolved_voice, voice_warnings = _normalize_tts_voice(model, voice)
    cleanup: list[dict[str, Any]] = []
    pipeline_warnings: list[str] = []
    tts_attempts: list[dict[str, Any]] = []
    tts_submit: dict[str, Any] = {}
    tts_data: dict[str, Any] = {}
    tts_error = ""
    tts_job_id = ""  # MAI-006: bind up-front — the attempt loop only sets it
    #                  on a successful submit, but later code references it
    #                  unconditionally (would UnboundLocalError if every
    #                  attempt failed/continued).
    tts_attempt_specs: list[tuple[str, str, list[str], bool]] = [
        (model, resolved_voice, list(voice_warnings), False)
    ]
    if model != "edge":
        fallback_voice, fallback_warnings = _normalize_tts_voice(
            "edge",
            "en-US-GuyNeural",
        )
        fallback_warnings = list(fallback_warnings)
        fallback_warnings.append(
            f"fell back to edge after TTS model {model!r} did not complete"
        )
        tts_attempt_specs.append(("edge", fallback_voice, fallback_warnings, True))

    for attempt_model, attempt_voice, attempt_warnings, is_fallback in tts_attempt_specs:
        resolved_voice = attempt_voice
        voice_warnings = list(attempt_warnings)
        tts_body = {
            "text": narration_text,
            "voice": resolved_voice,
            "output_format": "wav",
            "generate_srt": True,
            "srt_words_per_line": 4,
            "srt_size": "base",
        }
        tts_submit = json.loads(media_mesh_api_call(
            "tts",
            "POST",
            f"/api/tts/{attempt_model}/submit",
            json.dumps(tts_body),
            allow_mutation=True,
            timeout_s=max(120.0, min(float(poll_timeout_s), 600.0)),
        ))
        submit_data = tts_submit.get("response", {}).get("data")
        if not isinstance(submit_data, dict) or not submit_data.get("job_id"):
            tts_error = "TTS submit response did not include a job_id"
            tts_attempts.append({
                "model": attempt_model,
                "fallback": is_fallback,
                "submit": _compact_media_call(tts_submit),
                "voice": resolved_voice,
                "voice_warnings": voice_warnings,
                "error": tts_error,
            })
            continue

        tts_job_id = str(submit_data["job_id"])
        tts_data = {}
        deadline = time.time() + max(1.0, float(poll_timeout_s))
        while time.time() < deadline:
            job_result = json.loads(media_mesh_api_call(
                "tts",
                "GET",
                f"/api/jobs/{tts_job_id}",
                timeout_s=20.0,
            ))
            job_data = job_result.get("response", {}).get("data")
            if isinstance(job_data, dict):
                tts_data = job_data
                if job_data.get("status") in ("completed", "failed", "cancelled", "canceled"):
                    break
            time.sleep(2.0)
        if tts_data.get("status") == "completed":
            model = attempt_model
            if is_fallback:
                pipeline_warnings.append(
                    f"TTS fallback used edge after {tts_model!r} failed"
                )
            break

        tts_error = "TTS job did not complete"
        tts_attempts.append({
            "model": attempt_model,
            "fallback": is_fallback,
            "submit": _compact_media_call(tts_submit),
            "job": _compact_tts_job(
                tts_data,
                voice=resolved_voice,
                voice_warnings=voice_warnings,
            ),
            "error": tts_error,
        })
    else:
        return _json({
            "ok": False,
            "stage": "tts",
            "plan": _compact_video_plan(plan),
            "tts": {
                "attempts": tts_attempts,
                "voice": resolved_voice,
                "voice_warnings": voice_warnings,
            },
            "error": tts_error or "TTS did not complete",
        })
    job_dir = str(tts_data.get("job_dir") or "")
    final_file = str(tts_data.get("final_file") or "")
    stem = str(tts_data.get("stem") or Path(final_file).stem)
    audio_path = str(tts_data.get("saved_to") or tts_data.get("audio_path") or "")
    if not audio_path and job_dir and final_file:
        sep = "/" if "/" in job_dir else os.sep
        audio_path = job_dir.rstrip("/\\") + sep + final_file
    srt_info = tts_data.get("srt") if isinstance(tts_data.get("srt"), dict) else {}
    srt_path = str(tts_data.get("srt_path") or srt_info.get("srt_path") or "")
    if not srt_path and job_dir and stem:
        sep = "/" if "/" in job_dir else os.sep
        srt_path = job_dir.rstrip("/\\") + sep + f"{stem}.srt"
    if isinstance(srt_info, dict) and srt_info.get("error"):
        pipeline_warnings.append(f"TTS SRT generation reported an error: {srt_info.get('error')}")
    if srt_path and not _path_exists_current_os(srt_path):
        srt_deadline = time.time() + min(10.0, max(1.0, float(poll_timeout_s) * 0.1))
        while time.time() < srt_deadline and not _path_exists_current_os(srt_path):
            time.sleep(0.5)
        if not _path_exists_current_os(srt_path):
            pipeline_warnings.append(f"TTS SRT path was reported or inferred but was not found: {srt_path}")
            srt_path = ""
    if not audio_path:
        return _json({
            "ok": False,
            "stage": "tts",
            "plan": _compact_video_plan(plan),
            "tts": {
                "submit": _compact_media_call(tts_submit),
                "job": _compact_tts_job(
                    tts_data,
                    voice=resolved_voice,
                    voice_warnings=voice_warnings,
                ),
            },
            "error": "TTS completed without an audio path",
        })
    reported_tts_duration = (
        tts_data.get("total_duration_sec")
        or tts_data.get("duration_sec")
        or tts_data.get("duration_s")
    )
    audio_file_duration, audio_duration_source, audio_duration_warnings = _resolve_narration_duration(
        audio_path,
        reported_tts_duration,
    )
    music_generation: dict[str, Any] | None = None
    music_path = str(music_audio_path or "").strip()
    music_duration_s = 0.0
    music_hint = f"{task_description} {title} {style}".lower()
    auto_generate_music = any(
        phrase in music_hint
        for phrase in (
            "music", "soundtrack", "score", "audio bed", "music bed",
            "background track", "song", "sfx", "sound effect",
        )
    )
    if not music_path and (generate_music or str(music_style or "").strip() or auto_generate_music):
        default_music_style = "tense_pulse" if any(
            word in music_hint
            for word in ("suspense", "horror", "tense", "scary", "dread", "psychological")
        ) else "cinematic_ambient"
        music_style_id, music_style_warnings = _resolve_video_music_style_id(
            str(music_style or default_music_style).strip(),
            default_music_style,
            music_hint,
        )
        pipeline_warnings.extend(music_style_warnings)
        music_name = _filename_slug(
            f"{plan.get('production', {}).get('slug') or title or 'media'}-music-{int(time.time())}",
            "media-music",
        )
        try:
            music_call = json.loads(media_mesh_api_call(
                "video",
                "POST",
                "/api/audio/generate",
                json.dumps({
                    "style": music_style_id,
                    "duration": audio_file_duration or _positive_duration(reported_tts_duration) or duration_s,
                    "name": music_name,
                }),
                allow_mutation=True,
                timeout_s=120.0,
            ))
            music_generation = _compact_media_call(music_call)
            music_item = (
                music_call.get("response", {}).get("data", {}).get("item")
                if isinstance(music_call, dict) else None
            )
            if isinstance(music_item, dict):
                music_path = str(music_item.get("path") or "").strip()
                music_duration_s = _positive_duration(music_item.get("duration") or music_item.get("duration_s"))
                music_generation["item"] = {
                    "path": music_path,
                    "duration_s": music_duration_s,
                    "style_id": music_item.get("style_id") or music_style_id,
                    "filename": music_item.get("filename"),
                }
            if not music_path:
                pipeline_warnings.append(f"music generation did not return a usable path for style {music_style_id!r}")
        except Exception as exc:
            music_generation = {"ok": False, "style": music_style_id, "error": str(exc)[:300]}
            pipeline_warnings.append(f"music generation failed for style {music_style_id!r}: {exc}")
    if not srt_path and require_tts_srt:
        return _json({
            "ok": False,
            "stage": "tts_srt",
            "plan": _compact_video_plan(plan),
            "tts": {
                "submit": _compact_media_call(tts_submit),
                "job": _compact_tts_job(
                    tts_data,
                    voice=resolved_voice,
                    voice_warnings=voice_warnings,
                ),
            },
            "error": (
                "TTS completed but its application did not produce a usable SRT; "
                "repair or retry the speech workflow before video assembly"
            ),
            "timing_warnings": pipeline_warnings,
        })

    prepare = json.loads(media_mesh_video_prepare(
        json.dumps(plan),
        narration_audio_path=audio_path,
        narration_audio_duration_s=audio_file_duration or _positive_duration(reported_tts_duration),
        srt_text="",
        srt_path=srt_path,
        music_audio_path=music_path,
        music_audio_duration_s=music_duration_s,
        music_volume=music_volume,
        sfx_json=sfx_json,
        generate_procedural_visuals=False,
        validate_with_video=True,
        set_current=True,
        save_project=True,
        queue_render=bool(render),
        allow_mutation=True,
        timeout_s=max(60.0, min(float(poll_timeout_s), 600.0)),
    ))

    render_job = None
    final_job = None
    final_artifact = None
    for call in prepare.get("video_calls") or []:
        if call.get("path") == "/api/render/jobs":
            data = call.get("response", {}).get("data")
            if isinstance(data, dict):
                render_job = data.get("job")
            break

    if render and isinstance(render_job, dict) and render_job.get("id"):
        job_id = str(render_job["id"])
        deadline = time.time() + max(1.0, float(poll_timeout_s))
        while time.time() < deadline:
            polled = json.loads(media_mesh_api_call(
                "video",
                "GET",
                f"/api/render/jobs/{job_id}",
                timeout_s=20.0,
            ))
            data = polled.get("response", {}).get("data")
            job = data.get("job") if isinstance(data, dict) else None
            if isinstance(job, dict):
                final_job = job
                if job.get("status") in ("completed", "failed", "canceled"):
                    break
            time.sleep(3.0)
        if isinstance(final_job, dict):
            result = final_job.get("result")
            if isinstance(result, dict):
                final_artifact = result.get("artifact")

    if unload_after:
        for cleanup_model in (model, "whisper"):
            try:
                cleanup.append(json.loads(media_mesh_api_call(
                    "tts",
                    "POST",
                    f"/api/models/{cleanup_model}/unload",
                    "{}",
                    allow_mutation=True,
                    allow_destructive=True,
                    timeout_s=30.0,
                )))
            except Exception as exc:
                cleanup.append({
                    "ok": False,
                    "model": cleanup_model,
                    "error": str(exc),
                })

    render_ok = True
    if render:
        render_ok = isinstance(final_job, dict) and final_job.get("status") == "completed"
    tts_ok = bool(tts_submit.get("ok")) and tts_data.get("status") == "completed"
    prepare_ok = bool(prepare.get("ok"))
    ok = bool(tts_ok and prepare_ok and render_ok)
    compact_calls = [_compact_media_call(call) for call in (prepare.get("video_calls") or [])]
    compact_cleanup = [_compact_cleanup_call(item) for item in cleanup]
    compact_render_job = _compact_video_job(final_job or render_job)
    compact_artifact = _compact_video_artifact(final_artifact)
    artifact_missing = False
    artifact_error = ""
    if render and render_ok:
        if not compact_artifact:
            artifact_missing = True
            artifact_error = "render completed but did not report an artifact"
        elif not (compact_artifact.get("resolved_path") or compact_artifact.get("canvas_path")):
            artifact_ref = (
                compact_artifact.get("path")
                or compact_artifact.get("filename")
                or compact_artifact.get("url")
                or "(not reported)"
            )
            artifact_missing = True
            artifact_error = f"render completed but artifact was not found on disk: {artifact_ref}"
    if artifact_missing:
        ok = False
    stage = (
        "complete"
        if ok
        else "artifact"
        if artifact_missing
        else "render"
        if prepare_ok and render
        else "prepare"
        if tts_ok
        else "tts"
    )
    error = ""
    if not prepare_ok:
        failed = next((call for call in compact_calls if not call.get("ok")), None)
        if failed:
            if failed.get("errors"):
                error = f"{failed.get('path')} failed: {failed.get('errors')}"
            else:
                error = f"{failed.get('path')} failed"
        else:
            error = "video project preparation failed"
    elif render and not render_ok:
        if compact_render_job:
            error = f"render job ended with status {compact_render_job.get('status') or 'unknown'}"
        else:
            error = "render job was not created or did not finish before poll_timeout_s"
    elif artifact_missing:
        error = artifact_error
    return _json({
        "ok": ok,
        "stage": stage,
        "error": error,
        "plan": _compact_video_plan(plan),
        "tts": {
            "ok": tts_ok,
            "job_id": tts_data.get("job_id") or tts_job_id,
            "voice": resolved_voice,
            "voice_warnings": voice_warnings,
            "audio_path": audio_path,
            "srt_path": srt_path,
            "srt_source": "tts_srt" if srt_path else "none",
            "duration_sec": audio_file_duration or _positive_duration(reported_tts_duration),
            "reported_duration_sec": _positive_duration(reported_tts_duration),
            "duration_source": audio_duration_source or "unknown",
        },
        "prepare": {
            "ok": prepare_ok,
            "summary": prepare.get("summary"),
            "video_calls": compact_calls,
        },
        "music": {
            "requested": bool(music_path or music_generation or generate_music or str(music_style or "").strip()),
            "path": music_path,
            "duration_s": music_duration_s,
            "generation": music_generation,
        },
        "render_job": compact_render_job,
        "artifact": compact_artifact,
        "artifact_status": {
            "ok": not artifact_missing,
            "missing": artifact_missing,
            "error": artifact_error,
        },
        "cleanup": compact_cleanup,
        "timing_warnings": pipeline_warnings + audio_duration_warnings + list(prepare.get("timing_warnings") or []),
        "resource_policy": plan.get("resource_policy") or {},
    })
