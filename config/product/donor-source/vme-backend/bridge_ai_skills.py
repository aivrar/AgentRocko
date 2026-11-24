"""Compact AI skill registry for Video Maker Editor orchestration."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent
SKILL_DIR = ROOT_DIR / "docs" / "ai_skills"
SKILL_SCHEMA = "vme.ai.skill"
CATALOG_SCHEMA = "vme.ai.skill_catalog"
PROMPT_PACK_SCHEMA = "vme.ai.skill_prompt_pack"
REGISTRY_VERSION = 1
DEFAULT_PROMPT_BUDGET_CHARS = 16000
MAX_PROMPT_BUDGET_CHARS = 64000
MAX_SKILL_FILE_CHARS = 24000
SKILL_ID_RE = re.compile(r"^[a-z0-9_]{2,80}$")

REQUIRED_SKILL_IDS = (
    "video_director",
    "timeline_json_builder",
    "effects_designer",
    "tts_script_writer",
    "music_video_planner",
    "omni_media_generator",
    "local_endpoint_operator",
    "gpu_model_operator",
    "critic_validator",
)

SKILL_ALIASES = {
    "video_builder": "video_director",
    "video_planner": "video_director",
    "timeline_builder": "timeline_json_builder",
    "json_builder": "timeline_json_builder",
    "effect_designer": "effects_designer",
    "effects": "effects_designer",
    "tts_planner": "tts_script_writer",
    "script_writer": "tts_script_writer",
    "music_planner": "music_video_planner",
    "omni_generator": "omni_media_generator",
    "endpoint_operator": "local_endpoint_operator",
    "gpu_operator": "gpu_model_operator",
    "model_placement": "gpu_model_operator",
    "critic": "critic_validator",
}

SECRET_MARKERS = (
    "sk-",
    "ghp_",
    "xoxb-",
    "BEGIN PRIVATE KEY",
    "X-Bridge-Token:",
    "X-TTS-API-Token:",
    "Authorization: Bearer",
)


def _safe_string(value: Any, default: str = "", limit: int = 4000) -> str:
    text = str(value if value is not None else default).strip()
    if not text:
        text = default
    return text[:limit]


def _normalize_id(value: Any) -> str:
    text = _safe_string(value, "", 120).lower().replace("-", "_")
    text = re.sub(r"[^a-z0-9_]+", "_", text).strip("_")
    return text[:80]


def resolve_skill_id(value: Any) -> dict[str, Any]:
    requested = _normalize_id(value)
    canonical = SKILL_ALIASES.get(requested, requested)
    ok = bool(canonical and SKILL_ID_RE.match(canonical))
    if ok and canonical not in REQUIRED_SKILL_IDS:
        ok = False
    return {
        "ok": ok,
        "requested_id": requested,
        "canonical_id": canonical if ok else "",
        "aliased": bool(requested and canonical != requested and ok),
    }


def _parse_csv(value: str) -> list[str]:
    out: list[str] = []
    for part in str(value or "").split(","):
        item = _normalize_id(part)
        if item and item not in out:
            out.append(item)
    return out


def _parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized
    parts = normalized.split("\n---\n", 1)
    if len(parts) != 2:
        return {}, normalized
    header = parts[0].split("\n", 1)[1]
    meta: dict[str, str] = {}
    for raw in header.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = _normalize_id(key)
        if key:
            meta[key] = value.strip()
    return meta, parts[1].strip()


def _extract_section(body: str, heading: str) -> str:
    pattern = re.compile(
        r"(?ms)^##\s+" + re.escape(heading).replace(r"\ ", r"\s+") + r"\s*$\n(.*?)(?=^##\s+|\Z)"
    )
    match = pattern.search(body)
    return match.group(1).strip() if match else body.strip()


def _skill_path(skill_id: str) -> Path:
    path = (SKILL_DIR / f"{skill_id}.md").resolve()
    root = SKILL_DIR.resolve()
    try:
        relative = path.is_relative_to(root)
    except AttributeError:
        relative = str(path).startswith(str(root))
    if not relative:
        raise ValueError(f"skill path escaped registry directory: {skill_id}")
    return path


def _read_skill_file(skill_id: str) -> tuple[Path, str]:
    path = _skill_path(skill_id)
    if not path.is_file():
        raise FileNotFoundError(f"missing AI skill file: {skill_id}")
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_SKILL_FILE_CHARS:
        raise ValueError(f"AI skill file is too large: {skill_id}")
    for marker in SECRET_MARKERS:
        if marker in text:
            raise ValueError(f"AI skill file contains forbidden secret-like marker: {skill_id}")
    return path, text


def load_skill(skill_id: Any) -> dict[str, Any]:
    resolved = resolve_skill_id(skill_id)
    if not resolved["ok"]:
        return {
            "ok": False,
            "error": f"unknown AI skill id: {_safe_string(skill_id, '', 120)}",
            **resolved,
        }
    canonical = str(resolved["canonical_id"])
    try:
        path, text = _read_skill_file(canonical)
        meta, body = _parse_front_matter(text)
        prompt_pack = _extract_section(body, "Prompt Pack")
        version = int(meta.get("version") or REGISTRY_VERSION)
        max_prompt_chars = int(meta.get("max_prompt_chars") or 2000)
        source = path.relative_to(ROOT_DIR).as_posix()
        return {
            "ok": True,
            "schema": SKILL_SCHEMA,
            "id": canonical,
            "requested_id": resolved["requested_id"],
            "aliased": resolved["aliased"],
            "name": _safe_string(meta.get("name"), canonical.replace("_", " ").title(), 120),
            "version": max(1, version),
            "summary": _safe_string(meta.get("summary"), "", 800),
            "tool_families": _parse_csv(meta.get("tool_families", "")),
            "task_types": _parse_csv(meta.get("task_types", "")),
            "max_prompt_chars": max(400, min(6000, max_prompt_chars)),
            "source": source,
            "size_chars": len(text),
            "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
            "prompt_pack": prompt_pack,
        }
    except Exception as exc:
        return {
            **resolved,
            "ok": False,
            "error": str(exc),
        }


def list_skills(*, include_content: bool = False) -> dict[str, Any]:
    skills: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for skill_id in REQUIRED_SKILL_IDS:
        skill = load_skill(skill_id)
        if not skill.get("ok"):
            errors.append({"id": skill_id, "error": str(skill.get("error") or "load failed")})
            continue
        public = {key: value for key, value in skill.items() if key not in {"ok", "prompt_pack"}}
        if include_content:
            public["prompt_pack"] = skill.get("prompt_pack", "")
        skills.append(public)
    alias_rows = [
        {"alias": alias, "skill_id": canonical}
        for alias, canonical in sorted(SKILL_ALIASES.items())
    ]
    return {
        "ok": not errors,
        "schema": CATALOG_SCHEMA,
        "version": REGISTRY_VERSION,
        "count": len(skills),
        "skills": skills,
        "aliases": alias_rows,
        "errors": errors,
    }


def build_skill_prompt_pack(skill_ids: Any, *, max_chars: int = DEFAULT_PROMPT_BUDGET_CHARS) -> dict[str, Any]:
    raw_ids = skill_ids if isinstance(skill_ids, list) else []
    requested_ids = [_normalize_id(item) for item in raw_ids[:32]]
    budget = max(1000, min(MAX_PROMPT_BUDGET_CHARS, int(max_chars or DEFAULT_PROMPT_BUDGET_CHARS)))
    selected: list[dict[str, Any]] = []
    selected_ids: list[str] = []
    aliases: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    for requested in requested_ids:
        if not requested:
            continue
        resolved = resolve_skill_id(requested)
        if not resolved.get("ok"):
            errors.append({"id": requested, "error": "unknown AI skill id"})
            continue
        canonical = str(resolved["canonical_id"])
        if canonical in selected_ids:
            if resolved.get("aliased"):
                aliases.append({"alias": requested, "skill_id": canonical})
            continue
        skill = load_skill(canonical)
        if not skill.get("ok"):
            errors.append({"id": requested, "error": str(skill.get("error") or "skill load failed")})
            continue
        selected_ids.append(canonical)
        if resolved.get("aliased"):
            aliases.append({"alias": requested, "skill_id": canonical})
        selected.append(skill)
    if errors:
        return {
            "ok": False,
            "status": 400,
            "schema": PROMPT_PACK_SCHEMA,
            "error": "AI skill validation failed",
            "errors": errors,
            "requested_ids": requested_ids,
            "selected_ids": selected_ids,
            "aliases": aliases,
        }

    segments: list[str] = []
    omitted: list[dict[str, str]] = []
    used = 0
    public_skills: list[dict[str, Any]] = []
    for skill in selected:
        per_skill = max(400, min(int(skill.get("max_prompt_chars") or 2000), budget))
        prompt = _safe_string(skill.get("prompt_pack"), "", per_skill)
        segment = (
            f"### {skill['name']} ({skill['id']})\n"
            f"Summary: {skill.get('summary', '')}\n"
            f"{prompt}"
        ).strip()
        if not segment:
            continue
        remaining = budget - used
        if remaining <= 0:
            omitted.append({"id": str(skill["id"]), "reason": "prompt budget exhausted"})
            continue
        if len(segment) > remaining:
            segment = segment[:max(0, remaining - 28)].rstrip() + "\n...(skill truncated)"
        segments.append(segment)
        used += len(segment) + 2
        public_skills.append({
            "id": skill["id"],
            "name": skill["name"],
            "version": skill["version"],
            "summary": skill["summary"],
            "source": skill["source"],
            "size_chars": skill["size_chars"],
            "prompt_chars": min(len(segment), per_skill),
            "tool_families": skill.get("tool_families") or [],
            "task_types": skill.get("task_types") or [],
        })

    prompt = "\n\n".join(segments)
    return {
        "ok": True,
        "schema": PROMPT_PACK_SCHEMA,
        "version": REGISTRY_VERSION,
        "requested_ids": requested_ids,
        "selected_ids": selected_ids,
        "aliases": aliases,
        "skills": public_skills,
        "prompt": prompt,
        "prompt_chars": len(prompt),
        "omitted": omitted,
        "budget": {
            "max_chars": budget,
            "used_chars": len(prompt),
            "remaining_chars": max(0, budget - len(prompt)),
        },
    }
