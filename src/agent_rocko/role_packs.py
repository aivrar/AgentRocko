"""Portable craft, reviewed skill drafts, and non-destructive pack installation."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .agent_graph_contracts import CAPSULE_KINDS, MAX_AGENT_GRAPH_CHILD_DEPTH
from .capsule_memory import MemoryConflict
from .git_attribution_filter import strip_ai_contributor_trailers
from .rocko_apps_contracts import (
    WINDOWS_RESERVED_NAMES,
    _SECRET_PATTERNS,
    parse_github_app_url,
    parse_strict_json_bytes,
)
from .skill_candidate_inventory import read_candidates
from .skill_promotion import promote_from_source
from .workflow_skill_candidates import validate_candidate_name

MANIFEST = "rocko-role.json"
TOPICS = {"role_pack": "agent-rocko-role", "skill_pack": "agent-rocko-skill"}
MAX_ENTRY = 256 * 1024
MAX_ARCHIVE = 4 * 1024 * 1024
MAX_FILES = 128
MAX_ITEMS = 50
MAX_SKILL_PROCEDURE_CHARS = 32 * 1024
PLAN_SECONDS = 900

_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,62}[a-z0-9]")
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}")
_SHA = re.compile(r"[0-9a-f]{40}")
_APP = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_TIER_HINTS = (None, "economy", "standard", "high")
_SYMBOL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
_ITEM_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_PATH = re.compile(
    r"""(?i)(?<![\w/])(?:file:///?(?=[a-z]:)|file://(?=/))?"""
    r"""(?:[a-z]:[\\/]|\\\\[^\\\s]+\\|/mnt/[a-z](?:/|\b)|"""
    r"""(?:/home|/Users|/var/lib/agent-rocko)(?:/|\b))[^\n\r`"'<>|,;\])}]*"""
)
_EMAIL = re.compile(r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b")
_ROUTE = re.compile(r"\bmodel-route:[A-Za-z0-9_./:-]+")
_PRIVATE_REPO = re.compile(
    r"(?i)(?:https?://(?:github\.com|gitlab\.com|bitbucket\.org)/|"
    r"(?:ssh://)?git@[\w.-]+[:/]|\b(?:private repo(?:sitory)?|repo_slug)[\s:=\"']+)"
    r"[\w.-]+/[\w.-]+(?:/[^\s`<>\"']*)?"
)
_DOC_PRIVATE_REPO = re.compile(
    r"(?i)(?:(?:ssh://)?git@[\w.-]+[:/]|\b(?:private repo(?:sitory)?|repo_slug)[\s:=\"']+)"
    r"[\w.-]+/[\w.-]+(?:/[^\s`<>\"']*)?"
)
_BARE_REPO = re.compile(r"(?<![\w./:-])(?!and/or\b)[A-Za-z0-9][\w.-]{0,99}/[A-Za-z0-9][\w.-]{0,99}(?![\w./-])")
_IDENTITY = re.compile(
    r"(?i)\b(?:birth[ -]stor(?:y|ies)|personal identity|identity memor(?:y|ies)|"
    r"(?:i was|you were|my agent was) born|my (?:real )?name is|"
    r"my (?:creator|user|owner) is|install(?:ation)? birth|raw (?:chat|transcript))\b"
)
_TRANSCRIPT_LINE = re.compile(r"(?im)^\s*(?:user|assistant|system):")
_TRAILER = re.compile(r"(?i)^\s*(?:co-authored-by|assisted-by|generated-by):")
_CRAFT_CATEGORIES = {"pattern", "warning", "tip", "tool_insight"}


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def _stable_id(*parts):
    return _digest(_json(parts))[:32]


def sanitize_portable_text(text, *, strip_identity=True):
    """Scrub identifying context and keep secrets available to the blocking scan."""
    if not isinstance(text, str):
        raise ValueError("Portable content must be text")
    if strip_identity and _TRANSCRIPT_LINE.search(text):
        return "<PRIVATE_TRANSCRIPT>", 1
    filtered = strip_ai_contributor_trailers(text)
    count = len(text.splitlines()) - len(filtered.splitlines()) if filtered != text else 0
    lines = []
    for line in filtered.splitlines():
        if _TRAILER.match(line) or (strip_identity and _IDENTITY.search(line)):
            count += 1
        else:
            lines.append(line)
    result = "\n".join(lines)
    for pattern, replacement in (
        (_PATH, lambda match: "<AR_STATE_ROOT>" if "/var/lib/agent-rocko" in match[0].lower()
         else "<WORKSPACE>"),
        (_PRIVATE_REPO, "<REPOSITORY>"),
        (_EMAIL, "<EMAIL>"),
        (_ROUTE, "<MODEL_TIER>"),
        (_BARE_REPO, "<REPOSITORY>"),
    ):
        result, found = pattern.subn(replacement, result)
        count += found
    return result, count


def scan_pack_files_for_secrets(files):
    """Return file and finding type only. Never echo matched credentials."""
    try:
        from .chat_secret_guard import detect_unvaulted_secret
    except ImportError:
        detect_unvaulted_secret = None

    findings = []
    for path, value in files.items() if isinstance(files, Mapping) else files:
        decoded = value.decode("utf-8") if isinstance(value, bytes) else value
        kinds = [kind for kind, pattern in _SECRET_PATTERNS if pattern.search(decoded)]
        if not kinds and detect_unvaulted_secret is not None and detect_unvaulted_secret(decoded):
            kinds.append("unvaulted_secret")
        findings.extend({"path": path, "kind": kind} for kind in kinds)
    return findings


def _check_secrets(files):
    if scan_pack_files_for_secrets(files):
        raise ValueError("Pack content contains a secret. Remove it from the source and preview again.")


def _portable(text):
    _check_secrets({"content": text})
    return sanitize_portable_text(text)


def _bounded(value, field, maximum, *, empty=False):
    if (not isinstance(value, str) or (not empty and not value.strip()) or "\0" in value
            or len(value.encode("utf-8")) > maximum):
        raise ValueError(f"{field} must be bounded UTF-8 text")
    return value


def _closed(value, required, optional=()):
    required = set(required)
    if not isinstance(value, Mapping) or not required <= value.keys() or value.keys() - required - set(optional):
        raise ValueError("Pack object fields differ from the v1 schema")
    return dict(value)


def _match(value, pattern, field):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {field}")
    return value


def _slug(value, field):
    _match(value, _SLUG, field)
    if value.upper() in WINDOWS_RESERVED_NAMES:
        raise ValueError(f"Invalid {field}")
    return value


def _app_slug(value):
    _bounded(value, "app slug", 64)
    _match(value, _APP, "app slug")
    if value.upper() in WINDOWS_RESERVED_NAMES:
        raise ValueError("Invalid app slug")
    return value


def _choices(value, validator):
    if not isinstance(value, list) or len(value) > MAX_FILES:
        raise ValueError("Pack list exceeds its v1 bounds")
    result = [validator(item) for item in value]
    if len(result) != len(set(result)):
        raise ValueError("Pack list contains duplicate entries")
    return result


def _kind(value):
    if not isinstance(value, str) or value not in TOPICS:
        raise ValueError("Choose role_pack or skill_pack")
    return value


def validate_role_pack_manifest(value):
    if isinstance(value, bytes):
        value = parse_strict_json_bytes(value, max_bytes=MAX_ENTRY)
    manifest = _closed(value, (
        "schema_version", "pack_id", "pack_kind", "name", "version", "description", "author",
        "recommended_apps", "skills", "seasoning_receipt", "source",
    ), ("license", "role_template"))
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise ValueError("Unsupported role pack schema version")
    _slug(manifest["pack_id"], "pack_id")
    kind = _kind(manifest["pack_kind"])
    _match(manifest["version"], _VERSION, "version")
    manifest.setdefault("license", "MIT")
    for field, limit in (("name", 256), ("description", 1024), ("license", 128), ("author", 256)):
        _bounded(manifest[field], field, limit)
    _choices(manifest["recommended_apps"], _app_slug)
    if kind == "skill_pack" and (manifest["recommended_apps"] or "role_template" in manifest):
        raise ValueError("Skill packs carry skills and lessons only")
    if kind == "role_pack":
        template = _closed(manifest.get("role_template"), (
            "capsule_kind", "objective", "recommended_capabilities", "can_create_children",
            "max_descendant_depth", "model_tier_hint",
        ))
        if template["capsule_kind"] not in CAPSULE_KINDS:
            raise ValueError("Invalid role kind")
        _bounded(template["objective"], "objective", 4096)
        _choices(template["recommended_capabilities"], lambda key: _match(key, _SYMBOL, "capability"))
        depth = template["max_descendant_depth"]
        creates = template["can_create_children"]
        if (type(creates) is not bool or type(depth) is not int or not 0 <= depth <= MAX_AGENT_GRAPH_CHILD_DEPTH
                or (not creates and depth) or (creates and template["capsule_kind"] not in CAPSULE_KINDS[:2])):
            raise ValueError("Invalid role delegation controls")
        if template["model_tier_hint"] not in _TIER_HINTS:
            raise ValueError("Invalid model tier hint")
    skills = manifest["skills"]
    if not isinstance(skills, list) or len(skills) > MAX_ITEMS:
        raise ValueError("Too many skills in the pack")
    seen = set()
    for item in skills:
        skill = _closed(item, ("name", "description", "file", "allowed_tools"))
        name = skill["name"]
        validate_candidate_name(name)
        if name in seen or skill["file"] != f"skills/{name}.md":
            raise ValueError("Duplicate skill or incorrect skill file")
        seen.add(name)
        _bounded(skill["description"], "description", 512)
        _choices(skill["allowed_tools"], lambda tool: _match(tool, _SYMBOL, "tool ID"))
    counts = ("mined_patterns", "curated_lessons", "knowledge_records", "distilled_skills", "redactions_applied")
    receipt = _closed(manifest["seasoning_receipt"], (*counts, "built_at"))
    if any(type(receipt[key]) is not int or not 0 <= receipt[key] <= 1000000 for key in counts):
        raise ValueError("Invalid seasoning receipt count")
    if not isinstance(receipt["built_at"], str) or len(receipt["built_at"]) > 40:
        raise ValueError("Invalid seasoning receipt timestamp")
    if datetime.fromisoformat(receipt["built_at"]).utcoffset() is None:
        raise ValueError("Seasoning receipt timestamp must specify a timezone")
    source = _closed(manifest["source"], ("kind", "repo_slug", "commit_sha", "tag"))
    if source["kind"] not in ("local", "zip", "github"):
        raise ValueError("Invalid pack source kind")
    if source["kind"] == "github":
        _match(source["repo_slug"], _REPO, "GitHub repository")
        _match(source["commit_sha"], _SHA, "GitHub commit SHA")
    elif source["repo_slug"] is not None or source["commit_sha"] is not None:
        raise ValueError("Local packs cannot claim a GitHub origin")
    if source["tag"] is not None and source["tag"] != "v" + manifest["version"]:
        raise ValueError("Invalid pack version tag")
    return manifest


def _jsonl(raw):
    records = {}
    lines = raw.splitlines()
    if len(lines) > MAX_ITEMS:
        raise ValueError("Pack contains too many records")
    for line in lines:
        row = _closed(parse_strict_json_bytes(line, max_bytes=MAX_ENTRY), ("item_id", "title", "content"))
        key = _match(row["item_id"], _ITEM_ID, "item ID")
        if key in records:
            raise ValueError("Duplicate pack item ID")
        _bounded(row["title"], "title", 256)
        _bounded(row["content"], "content", 4096)
        records[key] = row
    return records


def _skill_document(name, description, procedure, tools):
    requested = "\nallowed-tools: " + json.dumps(" ".join(tools)) if tools else ""
    return (
        f"---\nname: {name}\ndescription: {json.dumps(description, ensure_ascii=False)}"
        f"{requested}\n---\n\n{procedure.strip()}\n"
    )


def _skill_procedure(raw, item):
    text = raw.decode("utf-8")
    if text.startswith("---\n"):
        fields, separator, body = text[4:].partition("\n---\n")
        if not separator:
            raise ValueError("Invalid skill front matter")
        lines = fields.splitlines()
        if (len(lines) not in (2, 3) or lines[0] != "name: " + item["name"]
                or not lines[1].startswith("description: ") or json.loads(lines[1][13:]) != item["description"]):
            raise ValueError("Skill front matter must match the pack manifest")
        if len(lines) == 3 and (not lines[2].startswith("allowed-tools: ")
                                or json.loads(lines[2][15:]) != " ".join(item["allowed_tools"])):
            raise ValueError("Skill tool list must match the pack manifest")
        text = body
    return _bounded(text.strip(), "procedure", MAX_SKILL_PROCEDURE_CHARS)


def _check_portable(text):
    clean, count = _portable(text)
    if count:
        raise ValueError("Pack contains identifying content. Use a sanitized copy.")
    return clean


def _check_doc_portable(text):
    """Validate pack README.md / LICENSE: allow public doc links while refusing private identifiers."""
    _check_secrets({"content": text})
    if not isinstance(text, str):
        raise ValueError("Portable content must be text")
    if _TRANSCRIPT_LINE.search(text):
        raise ValueError("Pack contains identifying content. Use a sanitized copy.")
    if strip_ai_contributor_trailers(text) != text:
        raise ValueError("Pack contains identifying content. Use a sanitized copy.")
    for line in text.splitlines():
        if _TRAILER.match(line) or _IDENTITY.search(line):
            raise ValueError("Pack contains identifying content. Use a sanitized copy.")
    for pattern in (_PATH, _DOC_PRIVATE_REPO, _EMAIL, _ROUTE):
        if pattern.search(text):
            raise ValueError("Pack contains identifying content. Use a sanitized copy.")
    return text


def _read_pack(files):
    if MANIFEST not in files or "lessons.jsonl" not in files:
        raise ValueError("Pack requires rocko-role.json and lessons.jsonl")
    _check_secrets(files)
    manifest = validate_role_pack_manifest(files[MANIFEST])
    # Scan decoded manifest fields as well, including identifiers represented with JSON escapes.
    _check_secrets({MANIFEST: _json(manifest)})
    for field in ("name", "description", "author", "license"):
        _check_portable(manifest[field])
    template = manifest.get("role_template")
    if template:
        _check_portable(template["objective"])
    expected = {MANIFEST, "lessons.jsonl", *(item["file"] for item in manifest["skills"])}
    if manifest["pack_kind"] == "role_pack":
        expected.update(("README.md", "LICENSE"))
        if "knowledge.jsonl" in files:
            expected.add("knowledge.jsonl")
    else:
        for name in ("README.md", "LICENSE"):
            if name in files:
                expected.add(name)
    for name in ("README.md", "LICENSE"):
        if name in files:
            _check_doc_portable(files[name].decode("utf-8"))
    if set(files) != expected:
        raise ValueError("Pack has missing files or files outside its manifest")
    lessons = _jsonl(files["lessons.jsonl"])
    knowledge = _jsonl(files.get("knowledge.jsonl", b""))
    for row in (*lessons.values(), *knowledge.values()):
        _check_portable(row["title"])
        _check_portable(row["content"])
    for item in manifest["skills"]:
        _check_portable(item["description"])
        _check_portable(_skill_procedure(files[item["file"]], item))
    return manifest, lessons, knowledge


def _zip_files(raw, *, github=False):
    if len(raw) > MAX_ARCHIVE:
        raise ValueError("ZIP exceeds the pack size limit")
    files, seen, total = {}, set(), 0
    root = None
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            parts_list = archive.infolist()
            if len(parts_list) > MAX_FILES:
                raise ValueError("ZIP contains too many entries")
            for entry in parts_list:
                name = entry.orig_filename
                parts = name.removesuffix("/").split("/")
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (name != entry.filename or len(name) > 256 or entry.flag_bits & 1
                        or entry.external_attr & 0x400  # Windows reparse point.
                        or mode not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                        or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part in {".", ".."}
                               or part.endswith(".") or part.split(".")[0].upper() in WINDOWS_RESERVED_NAMES
                               for part in parts)):
                    raise ValueError("ZIP contains an unsafe path or file type")
                identity = "/".join(parts).casefold()
                if identity in seen:
                    raise ValueError("ZIP contains duplicate paths")
                seen.add(identity)
                if github:
                    root = root or parts[0]
                    if root != parts[0]:
                        raise ValueError("GitHub ZIP must have one repository root")
                    parts = parts[1:]
                if entry.is_dir():
                    if parts not in ([], ["skills"]):
                        raise ValueError("ZIP contains an unexpected directory")
                    continue
                total += entry.file_size
                if entry.file_size > MAX_ENTRY or total > MAX_ARCHIVE:
                    raise ValueError("ZIP entries exceed the pack size limit")
                with archive.open(entry) as stream:
                    data = stream.read(MAX_ENTRY + 1)
                if len(data) != entry.file_size:
                    raise ValueError("ZIP entry differs from its declared size")
                files["/".join(parts)] = data
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError("Invalid role pack ZIP") from exc
    return files


def _capsule(fabric, capsule_id):
    return next(item for item in fabric.agent_graph.snapshot().capsules if item.capsule_id == capsule_id)


def _role_authority(fabric, principal_id, capsule_id):
    authority = fabric.history_authority(principal_id)
    if capsule_id not in authority.readable_capsule_ids:
        raise PermissionError("History is not readable for the selected role")
    return replace(authority, readable_capsule_ids=(capsule_id,), readable_stream_ids=())


def _truncate(text, limit):
    return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore").strip()


def _craft_record(source, record_id, title, content, *, strict):
    if (_IDENTITY.search(title) or _IDENTITY.search(content)
            or _TRANSCRIPT_LINE.search(content)
            or re.search(r"(?i)\b(?:chat transcript|conversation transcript)\b", title)):
        return None, 1
    try:
        title, count = _portable(title)
        content, more = _portable(content)
    except ValueError:
        if strict:
            raise
        return None, 1
    title, content = _truncate(title, 256), _truncate(content, 4096)
    if not title or not content:
        return None, count + more
    return {"item_id": "item-" + _stable_id(source, record_id), "title": title, "content": content}, count + more


def _role_craft(fabric, *, principal_id, capsule_id, window_limit, min_support, check, strict=False):
    def check_read():
        check()
        _role_authority(fabric, principal_id, capsule_id)

    check_read()
    if type(min_support) is not int or not 2 <= min_support <= 50:
        raise ValueError("min_support must be between 2 and 50")
    if type(window_limit) is not int or not 1 <= window_limit <= 500:
        raise ValueError("window_limit must be between 1 and 500")
    authority = _role_authority(fabric, principal_id, capsule_id)
    capsule = _capsule(fabric, capsule_id)
    mined = fabric.execution_archive.mine_tool_patterns(
        authority=authority, window_limit=window_limit, min_support=min_support,
    )
    patterns = []
    for pattern in mined["patterns"]:
        sequence = pattern["tool_sequence"]
        if (pattern["success_rate"] != 1 or pattern["support"] < min_support or not sequence
                or not all(_SYMBOL.fullmatch(tool) for tool in sequence)):
            continue
        if scan_pack_files_for_secrets({"archive": "\n".join(sequence)}):
            if strict:
                raise ValueError("Archived tool metadata contains a secret")
            continue
        patterns.append(pattern)
    lessons, knowledge = {}, {}
    redactions = 0
    cursor = ""
    now_ms = time.time_ns() // 1_000_000
    # Bound work even on installations whose master role has retained thousands of records.
    for _ in range(10):
        result = fabric.memory.search(capsule_id=capsule_id, after_id=cursor, limit=50, check=check)
        for hit in result["hits"]:
            attributes = hit.get("attributes", {})
            tags = hit.get("tags", ())
            category = attributes.get("category")
            auto = "auto-lesson" in tags or str(hit.get("memory_id", "")).startswith("auto-lesson-")
            personal = {"identity", "birth", "birth-story", "personal", "private"} & set(tags)
            imported = "role-pack" in tags
            expires = attributes.get("valid_to_ms")
            if (personal or imported or category == "preference" or attributes.get("invalidated")
                    or (expires is not None and expires <= now_ms)
                    or (not auto and hit["kind"] != "knowledge" and category not in _CRAFT_CATEGORIES)):
                continue
            record = fabric.memory.get(capsule_id=capsule_id, memory_id=hit["memory_id"],
                                       revision=hit["revision"], check=check)
            if auto and record.get("outcome") == "failed":
                continue
            # Automatic episode content can hold context. Use its dedicated learning field.
            content = record.get("episode", {}).get("learnings") if auto else record["content"]
            if auto and not content:
                continue
            item, count = _craft_record("memory", record["memory_id"], record["title"], content, strict=strict)
            redactions += count
            if item:
                if record["kind"] == "knowledge" and category not in _CRAFT_CATEGORIES:
                    knowledge[item["item_id"]] = (item, count)
                else:
                    lessons[item["item_id"]] = (item, "auto_lesson", count)
        cursor = result.get("next_after_id")
        if not cursor:
            break

    # Authors may use either an exact role ID or a kind-wide role ID. Private
    # orchestrator lessons are scoped to the caller, including across readable roles.
    caller = principal_id.removeprefix("capsule/")
    is_agent = principal_id.startswith("capsule/")
    def orchestrator_owner(role):
        if role.capsule_kind in CAPSULE_KINDS[:2]:
            return role.capsule_id
        return role.parent_capsule_id or role.capsule_id

    caller_capsule = _capsule(fabric, caller) if is_agent else None
    caller_owner = orchestrator_owner(caller_capsule if is_agent else capsule)
    readable_sources = set(fabric.history_authority(principal_id).readable_capsule_ids)
    consumed_sources = set()
    for role in dict.fromkeys((capsule_id, capsule.capsule_kind)):
        if role == "all":
            continue
        caller_role = None if not is_agent else caller if role == capsule_id else caller_capsule.capsule_kind
        shared = fabric.shared_lessons.search(
            role_id=role, caller_orq_id=caller_owner, caller_role_id=caller_role,
            enforce_read_policy=is_agent, limit=100,
        )
        for lesson in shared["lessons"]:
            source_owner = lesson.get("source_capsule_id")
            if (lesson["role_id"] != role or source_owner not in readable_sources
                    or (role != capsule_id and source_owner != capsule_id)):
                continue
            consumed_sources.add(source_owner)
            item, count = _craft_record("shared", lesson["lesson_id"], lesson["title"], lesson["lesson"], strict=strict)
            redactions += count
            if item:
                lessons[item["item_id"]] = (item, "shared_lesson", count)
    check_read()
    if not consumed_sources.issubset(fabric.history_authority(principal_id).readable_capsule_ids):
        raise PermissionError("Shared lesson permissions changed during the read")
    return capsule, patterns, lessons, knowledge, redactions


def _inbox(packages, capsule_id):
    rows = {}
    cursor = None
    if packages is not None:
        for _ in range(9):  # The inbox retains at most 128 candidates, 16 per page.
            page = read_candidates(packages, capsule_id, after_package_id=cursor, include_archived=True)
            rows.update((item["name"], item) for item in page["candidates"] if not item.get("cleanup_pending"))
            cursor = page["next_after_package_id"]
            if not cursor:
                break
    return rows


def _published_names(packages, capsule):
    names = set()
    if packages is not None:
        for role in {capsule.capsule_id, capsule.capsule_kind}:
            cursor = None
            for _ in range(8):
                page = packages.published_page(role_id=role, role_authorities=capsule.capability_ids,
                                               after_package_id=cursor)
                names.update(item["skill_id"] for item in page["entries"])
                cursor = page["next_after_package_id"]
                if cursor is None:
                    break
    return names


def _existing(packages, name):
    return packages is not None and (
        packages.resolve_published_metadata(name) is not None
        or packages.learned_artifacts.resolve("skill", name) is not None
    )


def _drafts(patterns, lessons, knowledge, packages, inbox, *, include_existing=False):
    candidates, text_hashes = [], set()

    def add(source_kind, source_id, title, procedure, tools=(), redactions=0):
        prefix = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:38].rstrip("-") or "craft"
        name = f"{prefix}-{_stable_id(source_kind, source_id)[:16]}"
        validate_candidate_name(name)
        procedure = _truncate(procedure, MAX_SKILL_PROCEDURE_CHARS)
        identity = _digest(procedure.casefold().encode())
        if identity in text_hashes:
            return
        names = (name,) if prefix.upper() in WINDOWS_RESERVED_NAMES else (name, prefix)
        if not include_existing and any(key in inbox or _existing(packages, key) for key in names):
            return
        text_hashes.add(identity)
        description = _truncate(title, 512)
        source_text = description + "\n\n" + procedure
        candidates.append({
            "name": name, "description": description, "procedure": procedure, "allowed_tools": list(tools),
            "source_kind": source_kind, "source_ref": "role-distill:" + source_id,
            "source_text": source_text, "expected_sha256": _digest(source_text.encode()),
            "redactions_applied": redactions, "skill_md": _skill_document(name, description, procedure, tools),
        })

    def add_pattern(pattern):
        sequence = pattern["tool_sequence"]
        title = "Repeat " + " then ".join(sequence)
        steps = "\n".join(f"{number}. Use `{tool}` for the current task and inspect its result."
                          for number, tool in enumerate(sequence, 1))
        procedure = (
            f"Observed successful runs across {pattern['support']} separate operations. "
            "Confirm the current task has the same prerequisites and required approvals.\n\n"
            f"{steps}\n\n"
            "Stop on a failed step. Verify the final result against the requested outcome before reporting it."
        )
        add("archive_pattern", pattern["pattern_id"], title, procedure, tuple(dict.fromkeys(sequence)))
    split = MAX_ITEMS // 2
    for pattern in patterns[:split]:
        add_pattern(pattern)
    for item, kind, count in (*lessons.values(), *((item, "auto_lesson", count) for item, count in knowledge.values())):
        if len(candidates) >= MAX_ITEMS:
            break
        add(kind, item["item_id"], item["title"], item["content"], redactions=count)
    for pattern in patterns[split:]:
        if len(candidates) >= MAX_ITEMS:
            break
        add_pattern(pattern)
    return candidates


def distill_role_skills_preview(fabric, *, capsule_id, principal_id, window_limit=200, min_support=2,
                               after_name=None, limit=MAX_ITEMS, check=lambda: None):
    if type(limit) is not int or not 1 <= limit <= MAX_ITEMS:
        raise ValueError("Draft limit must be between 1 and 50")
    if after_name is not None:
        validate_candidate_name(after_name)
    _role_authority(fabric, principal_id, capsule_id)
    check()
    # Read the indexed execution archive directly so interactive previews stay responsive
    # on large event stores; callers can invoke history.read(action="refresh_execution") explicitly.
    _, patterns, lessons, knowledge, redactions = _role_craft(
        fabric, principal_id=principal_id, capsule_id=capsule_id, window_limit=window_limit,
        min_support=min_support, check=check,
    )
    packages = fabric.skill_packages
    candidates = _drafts(patterns, lessons, knowledge, packages, _inbox(packages, capsule_id))
    _role_authority(fabric, principal_id, capsule_id)
    candidates.sort(key=lambda item: item["name"])
    page = [candidate for candidate in candidates if after_name is None or candidate["name"] > after_name]
    return {"schema_version": 1, "capsule_id": capsule_id, "candidates": page[:limit],
            "next_after_name": page[limit - 1]["name"] if len(page) > limit else None,
            "mined_pattern_count": len(patterns), "curated_lesson_count": len(lessons),
            "knowledge_count": len(knowledge), "redactions_applied": redactions, "instruction_authority": False}


def stage_distilled_skills(fabric, *, capsule_id, principal_id, name, expected_sha256,
                           window_limit=200, min_support=2, is_person=False, approved_card=False,
                           check=lambda: None):
    validate_candidate_name(name)
    _match(expected_sha256, re.compile(r"[0-9a-f]{64}"), "draft SHA-256")

    def check_write():
        check()
        fabric.require_capsule_permission(principal_id=principal_id, capsule_id=capsule_id,
                                          permission="publish_content")
        _role_authority(fabric, principal_id, capsule_id)

    with _STAGE_LOCK:
        check_write()
        preview = distill_role_skills_preview(fabric, capsule_id=capsule_id, principal_id=principal_id,
                                            window_limit=window_limit, min_support=min_support, check=check_write)
        draft = next((draft for draft in preview["candidates"]
                      if draft["name"] == name and draft["expected_sha256"] == expected_sha256), None)
        if draft is None:
            raise ValueError("Draft changed or is already staged. Refresh the distiller preview.")
        check_write()
        return _promote(fabric.skill_packages, capsule_id, principal_id, draft, is_person, approved_card)


_STAGE_LOCK = threading.Lock()


def _promote(packages, capsule_id, principal_id, draft, is_person, approved_card):
    if packages is None:
        raise ValueError("Skill candidate storage is unavailable")
    return promote_from_source(
        packages, policy_root=packages.root, principal_id=principal_id, owner_capsule_id=capsule_id,
        source_kind=draft["source_kind"], source_ref=draft["source_ref"],
        source_bytes=draft["source_text"].encode("utf-8"), expected_sha256=draft["expected_sha256"],
        name=draft["name"], description=draft["description"], procedure=draft["procedure"],
        is_person=is_person, approved_card=approved_card, allowed_tools=draft.get("allowed_tools", ()),
    )


def _version_tuple(version):
    return tuple(map(int, version.split(".")))


def _tier_suggestion(last):
    major, minor, _ = _version_tuple(last or "1.0.0")
    return f"{major}.{minor + 1}.0" if last else "1.0.0"


def _atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".role-pack-", delete=False) as temp:
        temporary = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            temp.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _safe_directory(path):
    for candidate in reversed((path, *path.parents)):
        if candidate.is_symlink() or (candidate.exists() and not candidate.is_dir()):
            raise ValueError("Role pack storage must use ordinary directories")
    path.mkdir(parents=True, exist_ok=True)


def _bounded_file(path, maximum):
    if any(parent.is_symlink() for parent in path.parents) or path.is_symlink():
        raise ValueError("Role pack input cannot use symbolic links")
    mode = path.lstat()
    if not stat.S_ISREG(mode.st_mode) or mode.st_size > maximum:
        raise ValueError("Role pack input must be an ordinary file within the size limit")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Role pack input must be an ordinary file")
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Role pack input exceeds its size limit")
    return raw


def _github_request(url, maximum):
    from .rocko_apps_host import _AllowedHostRedirectHandler

    opener = urllib.request.build_opener(_AllowedHostRedirectHandler())
    req = urllib.request.Request(url, headers={"User-Agent": "Agent-Rocko-Role-Packs/1"})
    with opener.open(req, timeout=12) as response:
        raw = response.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("GitHub response exceeds the pack size limit")
    return raw


def _github_fetch(url):
    owner, repo, ref = parse_github_app_url(url)
    base = f"https://api.github.com/repos/{owner}/{repo}"
    if ref is None:
        ref = parse_strict_json_bytes(_github_request(base, MAX_ENTRY), max_bytes=MAX_ENTRY)["default_branch"]
    metadata = _github_request(f"{base}/commits/{urllib.parse.quote(ref, safe='')}", MAX_ENTRY)
    sha = _match(parse_strict_json_bytes(metadata, max_bytes=MAX_ENTRY)["sha"], _SHA, "GitHub commit SHA")
    url = f"https://codeload.github.com/{owner}/{repo}/zip/{sha}"
    return _github_request(url, MAX_ARCHIVE), f"{owner}/{repo}", sha


def _v1_license(author):
    return f"""MIT License

Copyright (c) {author}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


class RolePacksHost:
    """Keep imported content separate from sessions and route skill staging through Value Check."""

    def __init__(self, root, *, github_publisher=None, github_searcher=None, github_fetcher=None,
                 github_private_fetcher=None):
        self._root_on_c_drive = _on_c_drive(Path(root))
        self.root = Path(os.path.abspath(root))
        self.github_publisher = github_publisher
        self.github_searcher = github_searcher
        self.github_fetcher = github_fetcher or _github_fetch
        self.github_private_fetcher = github_private_fetcher
        self._lock = threading.RLock()

    def _registry(self):
        if self._root_on_c_drive or _on_c_drive(self.root):
            raise ValueError("Role pack storage requires a non-C: state root")
        try:
            raw = _bounded_file(self.root / "registry.json", 16 * MAX_ARCHIVE)
        except FileNotFoundError:
            return {"schema_version": 1, "roles": {}, "installed": {}, "exports": {}}
        result = parse_strict_json_bytes(raw, max_bytes=16 * MAX_ARCHIVE)
        if result.get("schema_version") != 1:
            raise ValueError("Unsupported role pack registry version")
        return result

    def _save(self, registry):
        _safe_directory(self.root)
        _atomic_write(self.root / "registry.json", _json(registry))

    def list_packs(self, *, readable_capsule_ids=None):
        with self._lock:
            entries = self._registry()["installed"]
            visible = None if readable_capsule_ids is None else set(readable_capsule_ids)
            return {"schema_version": 1, "packs": [
                {key: value for key, value in entry.items() if key in {
                    "pack_id", "pack_kind", "name", "version", "source", "capsule_id",
                }}
                for per_pack in entries.values() for capsule_id, entry in per_pack.items()
                if visible is None or capsule_id in visible
            ], "github_publish_available": self.github_publisher is not None}

    def _summary(self, capsule_id, settings, counts, baseline):
        last = settings.get("last_published_version")
        lesson_ids, skill_ids = baseline
        delta_lessons = len(set(lesson_ids) - set(settings.get("published_lessons", ())))
        delta_skills = len(set(skill_ids) - set(settings.get("published_skills", ())))
        threshold = settings.get("milestone_threshold", 5)
        return {
            "schema_version": 1, "capsule_id": capsule_id, **counts, "last_published_version": last,
            "delta_lessons": delta_lessons, "delta_skills": delta_skills,
            "milestone_threshold": threshold, "update_ready": delta_lessons + delta_skills >= threshold,
            "suggested_version": _tier_suggestion(last),
        }

    def seasoning_summary(self, fabric, *, capsule_id, principal_id, check=lambda: None):
        _role_authority(fabric, principal_id, capsule_id)
        check()
        capsule, patterns, lessons, knowledge, _ = _role_craft(
            fabric, principal_id=principal_id, capsule_id=capsule_id, window_limit=200, min_support=2, check=check,
        )
        packages = fabric.skill_packages
        inbox = _inbox(packages, capsule_id)
        candidates = _drafts(patterns, lessons, knowledge, packages, inbox, include_existing=True)
        existing = set(inbox) | _published_names(packages, capsule)
        _role_authority(fabric, principal_id, capsule_id)
        with self._lock:
            settings = self._registry()["roles"].get(capsule_id, {})
            return self._summary(capsule_id, settings, _seasoning_counts(patterns, lessons, knowledge, existing),
                                 _seasoning_ids(lessons, candidates))

    def configure_milestone(self, capsule_id, threshold):
        if type(threshold) is not int or not 1 <= threshold <= 1000:
            raise ValueError("Milestone threshold must be between 1 and 1000")
        with self._lock:
            registry = self._registry()
            settings = registry["roles"].setdefault(capsule_id, {})
            settings["milestone_threshold"] = threshold
            snapshot = settings.get("seasoning")
            if snapshot is not None:
                snapshot.update(milestone_threshold=threshold,
                                update_ready=snapshot["delta_lessons"] + snapshot["delta_skills"] >= threshold)
            self._save(registry)
        return {"capsule_id": capsule_id, "milestone_threshold": threshold}

    def _build(self, fabric, *, principal_id, capsule_id, pack_kind, pack_id, version,
               name=None, description=None, author="Community contributors", recommended_apps=None,
               model_tier_hint=None, include_knowledge=True, check=lambda: None):
        kind = _kind(pack_kind)
        _slug(pack_id, "pack_id")
        _match(version, _VERSION, "version")
        if type(include_knowledge) is not bool:
            raise ValueError("include_knowledge must be boolean")
        _role_authority(fabric, principal_id, capsule_id)
        check()
        capsule, patterns, lessons, knowledge, redactions = _role_craft(
            fabric, principal_id=principal_id, capsule_id=capsule_id, window_limit=200, min_support=2,
            check=check, strict=True,
        )
        candidates = _drafts(patterns, lessons, knowledge, None, {}, include_existing=True)

        def portable(text, limit, fallback):
            nonlocal redactions
            cleaned, count = _portable(_bounded(text, "pack text", limit, empty=True))
            redactions += count
            return _truncate(cleaned, limit) or fallback

        # A role's display name can be personal. The pack uses its own title.
        public_name = portable(name if name is not None else pack_id.replace("-", " ").title(), 256, pack_id)
        public_author = portable(author, 256, "Community contributors")
        public_description = portable(description if description is not None else "Reusable agent workflows.",
                                      1024, "Reusable agent workflows.")
        manifest = {
            "schema_version": 1, "pack_id": pack_id, "pack_kind": kind, "version": version, "name": public_name,
            "description": public_description, "author": public_author, "license": "MIT",
            "recommended_apps": [] if recommended_apps is None else recommended_apps,
            "skills": [],
            "source": {"kind": "local", "repo_slug": None, "commit_sha": None, "tag": "v" + version},
        }
        files = {}
        for item in candidates:
            file = f"skills/{item['name']}.md"
            manifest["skills"].append({key: item[key] for key in ("name", "description", "allowed_tools")} | {"file": file})
            files[file] = item["skill_md"].encode()
        exported_lessons = [item for item, _, _ in list(lessons.values())[:MAX_ITEMS]]
        files["lessons.jsonl"] = b"".join(_json(item) + b"\n" for item in exported_lessons)
        exported_knowledge = []
        if kind == "role_pack":
            objective = portable(capsule.objective, 16384, "Apply the reviewed workflow to the current task.")
            recommended = [cap for cap in capsule.capability_ids if _SYMBOL.fullmatch(cap)][:MAX_FILES]
            manifest["role_template"] = {
                "capsule_kind": capsule.capsule_kind, "objective": _truncate(objective, 4096),
                "recommended_capabilities": recommended, "can_create_children": capsule.can_create_children,
                "max_descendant_depth": capsule.max_descendant_depth, "model_tier_hint": model_tier_hint,
            }
            if include_knowledge:
                exported_knowledge = [item for item, _ in list(knowledge.values())[:MAX_ITEMS]]
                if exported_knowledge:
                    files["knowledge.jsonl"] = b"".join(_json(item) + b"\n" for item in exported_knowledge)
        files["README.md"] = f"# {public_name}\n\n{public_description}\n".encode()
        files["LICENSE"] = _v1_license(public_author).encode()
        manifest["seasoning_receipt"] = {
            "mined_patterns": len(patterns), "curated_lessons": len(exported_lessons),
            "knowledge_records": len(exported_knowledge), "distilled_skills": len(candidates),
            "redactions_applied": redactions, "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        files[MANIFEST] = _json(manifest)
        if any(len(raw) > MAX_ENTRY for raw in files.values()) or sum(map(len, files.values())) > MAX_ARCHIVE:
            raise ValueError("Pack exceeds its portable size limit")
        _read_pack(files)
        _role_authority(fabric, principal_id, capsule_id)
        packages = fabric.skill_packages
        existing = set(_inbox(packages, capsule_id)) | _published_names(packages, capsule)
        return files, _seasoning_ids(lessons, candidates), _seasoning_counts(patterns, lessons, knowledge, existing)

    def _save_plan(self, action, principal_id, capsule_id, files, **extra):
        folder = self.root / "plans"
        if self._root_on_c_drive or _on_c_drive(folder):
            raise ValueError("Role pack storage requires a non-C: state root")
        _safe_directory(folder)
        now = time.time()
        active = 0
        for path in folder.glob("*.json"):
            if not re.fullmatch(r"[0-9a-f]{48}\.json", path.name):
                continue
            if now - path.lstat().st_mtime >= PLAN_SECONDS:
                path.unlink(missing_ok=True)
            else:
                active += 1
        if active >= 32:
            raise ValueError("Too many active pack previews. Wait for an existing preview to expire.")
        plan_id = secrets.token_hex(24)
        plan = {"action": action, "principal_id": principal_id, "capsule_id": capsule_id,
                "files": {path: raw.decode("utf-8") for path, raw in files.items()},
                "digest": _pack_digest(files), "expires": now + PLAN_SECONDS, **extra}
        _atomic_write(folder / f"{plan_id}.json", _json(plan))
        return plan_id

    def _plan(self, plan_id, action, principal_id, capsule_id):
        _match(plan_id, re.compile(r"[0-9a-f]{48}"), "plan ID")
        if self._root_on_c_drive or _on_c_drive(self.root):
            raise ValueError("Role pack storage requires a non-C: state root")
        try:
            raw = _bounded_file(self.root / "plans" / f"{plan_id}.json", 6 * MAX_ARCHIVE)
        except FileNotFoundError:
            raw = None
        plan = parse_strict_json_bytes(raw, max_bytes=6 * MAX_ARCHIVE) if raw is not None else None
        if (not plan or plan["action"] != action or plan["principal_id"] != principal_id
                or plan["capsule_id"] != capsule_id or plan["expires"] <= time.time()):
            raise ValueError("Pack preview is unavailable or expired. Preview again for this role.")
        plan["files"] = {path: text.encode("utf-8") for path, text in plan["files"].items()}
        if _pack_digest(plan["files"]) != plan["digest"]:
            raise ValueError("Pack preview has changed. Preview it again.")
        return plan

    def _drop_plan(self, plan_id):
        (self.root / "plans" / f"{plan_id}.json").unlink(missing_ok=True)

    def _preview(self, files, *, source=None, previous=None):
        manifest, lessons, knowledge = _read_pack(files)
        skills = [{**item, "procedure": _skill_procedure(files[item["file"]], item)} for item in manifest["skills"]]
        preview = {
            "schema_version": 1, "manifest": manifest, "skills": skills, "lessons": list(lessons.values()),
            "knowledge": list(knowledge.values()), "secret_scan": "passed",
            "redactions_applied": manifest["seasoning_receipt"]["redactions_applied"],
            "recommended_capabilities": manifest.get("role_template", {}).get("recommended_capabilities", []),
            "source": source or manifest["source"], "instruction_authority": False,
        }
        if previous is not None:
            before = previous.get("upstream", {})
            after = _item_digests(files, manifest, lessons, knowledge)
            preview["diff"] = {
                "added": sorted(after.keys() - before.keys()), "removed": sorted(before.keys() - after.keys()),
                "changed": sorted(key for key in after.keys() & before.keys() if after[key] != before[key]),
            }
        return preview

    def export_preview(self, fabric, *, principal_id, capsule_id, **options):
        files, baseline, counts = self._build(fabric, principal_id=principal_id, capsule_id=capsule_id, **options)
        with self._lock:
            preview = self._preview(files)
            preview["plan_id"] = self._save_plan("export", principal_id, capsule_id, files,
                                                baseline=baseline, seasoning_counts=counts)
            preview["expires_in_seconds"] = PLAN_SECONDS
            return preview

    def export_zip(self, *, plan_id, principal_id, capsule_id, check=lambda: None):
        with self._lock:
            plan = self._plan(plan_id, "export", principal_id, capsule_id)
            registry = self._registry()
            manifest, _, _ = _read_pack(plan["files"])
            folder = self.root / "exports"
            name = f"{manifest['pack_id']}-v{manifest['version']}.rocko-role.zip"
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path, raw in sorted(plan["files"].items()):
                    archive.writestr(path, raw)
            raw = output.getvalue()
            _zip_files(raw)
            check()
            _safe_directory(folder)
            path = folder / name
            if path.exists() or path.is_symlink():
                previous = _zip_files(_bounded_file(path, MAX_ARCHIVE))
                previous_manifest, _, _ = _read_pack(previous)
                comparable = {
                    **manifest,
                    "seasoning_receipt": {
                        **manifest["seasoning_receipt"],
                        "built_at": previous_manifest["seasoning_receipt"]["built_at"],
                    },
                }
                if {**plan["files"], MANIFEST: _json(comparable)} != previous:
                    raise ValueError("This pack version already exists. Choose a new version.")
                manifest = previous_manifest
            else:
                _atomic_write(path, raw)
            digest = _digest(_bounded_file(path, MAX_ARCHIVE))
            exports = registry.setdefault("exports", {})
            if name not in exports:
                exports[name] = {"capsule_id": capsule_id, "sha256": digest}
            if "seasoning_counts" in plan:
                settings = registry["roles"].setdefault(capsule_id, {})
                settings["seasoning"] = self._summary(capsule_id, settings, plan["seasoning_counts"], plan["baseline"])
            self._save(registry)
            self._drop_plan(plan_id)
            return {"path": str(path), "file": name, "sha256": digest, "manifest": manifest}

    def search_github(self, query="", *, pack_kind="role_pack"):
        topic = TOPICS[_kind(pack_kind)]
        query = _bounded(query, "query", 128, empty=True).strip()
        if not re.fullmatch(r"[\w -]*", query):
            raise ValueError("Search with keywords or a repository name")
        _check_secrets({"query": query})
        try:
            connected = self.github_searcher(f"{query} is:public".strip(), 1, 20, topic=topic) if self.github_searcher else None
            if connected is not None:
                data = connected
            else:
                params = urllib.parse.urlencode({"q": f"topic:{topic} is:public {query}".strip(), "per_page": 20})
                data = parse_strict_json_bytes(
                    _github_request(f"https://api.github.com/search/repositories?{params}", MAX_ENTRY),
                    max_bytes=MAX_ENTRY,
                )
        except OSError:
            return {"topic": topic, "items": [], "offline": True, "untrusted": True}
        items = []
        for item in data.get("items", ())[:20]:
            if not isinstance(item, Mapping) or item.get("private") is True:
                continue
            slug = item.get("full_name")
            if (not isinstance(slug, str) or not _REPO.fullmatch(slug)
                    or topic not in (item.get("topics") or ())):
                continue
            items.append({"full_name": slug, "html_url": f"https://github.com/{slug}",
                          "description": str(item.get("description") or "")[:512]})
        return {"topic": topic, "items": items, "offline": False, "untrusted": True}

    def preflight(self, *, source_kind, source, principal_id, target_capsule_id, local_file=False,
                  can_read_export=lambda _owner: False, check=lambda: None):
        check()
        if source_kind == "zip":
            source = _bounded(source, "ZIP path", 4096)
            if os.name != "nt" and re.match(r"^[a-zA-Z]:[\\/]", source):
                source = "/mnt/" + source[0].lower() + "/" + source[3:].replace("\\", "/")
            path = Path(source)
            if not path.name.endswith(".rocko-role.zip") or ".." in path.parts:
                raise ValueError("Choose a .rocko-role.zip file")
            if not path.is_absolute():
                path = self.root / "exports" / path
            saved_export = None
            if not local_file:
                with self._lock:
                    if path.parent == self.root / "exports":
                        saved_export = self._registry().get("exports", {}).get(path.name)
                if not saved_export or not can_read_export(saved_export["capsule_id"]):
                    raise PermissionError("The saved ZIP is unavailable to the calling agent")
            raw = _bounded_file(path, MAX_ARCHIVE)
            if saved_export and (_digest(raw) != saved_export["sha256"] or not can_read_export(saved_export["capsule_id"])):
                raise PermissionError("The saved ZIP changed or is unavailable to the calling agent")
            files = _zip_files(raw)
            verified_source = {"kind": "zip", "repo_slug": None, "commit_sha": None, "tag": None}
        elif source_kind == "github":
            parse_github_app_url(source)
            try:
                connected = self.github_private_fetcher(source) if local_file and self.github_private_fetcher else None
                raw, repo, sha = connected or self.github_fetcher(source)
            except OSError:
                raise ValueError("GitHub repository is unavailable. Import a local pack ZIP when offline.") from None
            verified_source = {"kind": "github", "repo_slug": _match(repo, _REPO, "GitHub repository"),
                               "commit_sha": _match(sha, _SHA, "GitHub commit SHA"), "tag": None}
            files = _zip_files(raw, github=True)
        else:
            raise ValueError("Choose zip or github as the source")
        manifest, _, _ = _read_pack(files)
        check()
        with self._lock:
            registry = self._registry()
            previous = registry["installed"].get(manifest["pack_id"], {}).get(target_capsule_id, {})
            version = previous.get("version")
            prior_repo = previous.get("source", {}).get("repo_slug")
            next_repo = verified_source["repo_slug"]
            if prior_repo and next_repo and prior_repo.casefold() != next_repo.casefold():
                raise ValueError("This pack ID already belongs to a different GitHub repository")
            requested = manifest["version"]
            if version and _version_tuple(requested) < _version_tuple(version):
                raise ValueError("Pack downgrades are unsupported")
            digest = _pack_digest(files)
            if version == requested and previous.get("sha256") != digest:
                raise ValueError("Installed version has different contents. Use a new version.")
            preview = self._preview(files, source=verified_source, previous=previous)
            preview.update(
                plan_id=self._save_plan("install", principal_id, target_capsule_id, files,
                                        base_version=version, base_digest=previous.get("sha256"),
                                        source=verified_source, digest=digest),
                expires_in_seconds=PLAN_SECONDS, installed_version=version,
                install_kind="fresh" if version is None else "reinstall" if version == requested else "upgrade",
            )
            return preview

    def install(self, plan_id, *, fabric, agent_profiles, target_capsule_id, principal_id,
                import_profile=True, import_lessons=True, stage_skills=True, is_person=True, approved_card=False,
                check=lambda: None):
        if not (is_person or approved_card):
            raise PermissionError("Installing a pack requires explicit approval")
        if any(type(value) is not bool for value in (import_profile, import_lessons, stage_skills)):
            raise ValueError("Pack installation choices must be boolean")

        def check_write():
            check()
            fabric.require_capsule_permission(principal_id=principal_id, capsule_id=target_capsule_id,
                                              permission="publish_content")
            _role_authority(fabric, principal_id, target_capsule_id)

        check_write()
        with self._lock:
            plan = self._plan(plan_id, "install", principal_id, target_capsule_id)
            files = plan["files"]
            manifest, lessons, knowledge = _read_pack(files)
            pack_id, version = manifest["pack_id"], manifest["version"]
            registry = self._registry()
            entries = registry["installed"].setdefault(pack_id, {})
            previous = entries.get(target_capsule_id, {})
            if (previous.get("version"), previous.get("sha256")) != (plan["base_version"], plan["base_digest"]):
                raise ValueError("Installed pack changed since preflight. Preview it again.")
            saved_items = dict(previous.get("items", {}))
            profile_result = previous.get("profile", {})
            catalog = self.root / "installed" / pack_id / version / plan["digest"]
            _safe_directory(catalog)
            for path, raw in files.items():
                target = catalog / path
                _safe_directory(target.parent)
                _atomic_write(target, raw)
            changes = {"added": [], "updated": [], "preserved": [], "unchanged": []}
            if import_lessons:
                for kind, items in (("lesson", lessons), ("knowledge", knowledge)):
                    for item in items.values():
                        key = f"{kind}/{item['item_id']}"
                        change, state = _merge_memory(
                            fabric.memory, target_capsule_id, principal_id, pack_id, version, kind,
                            item, saved_items.get(key), check_write,
                        )
                        if state is not None:
                            saved_items[key] = state
                        changes[change].append(key)
            if import_profile and agent_profiles is not None and manifest.get("role_template"):
                profile_result = _merge_profile(agent_profiles, principal_id, manifest, profile_result, check_write)
            skill_results = []
            if stage_skills and fabric.skill_packages is not None:
                with _STAGE_LOCK:
                    inbox = _inbox(fabric.skill_packages, target_capsule_id)
                    for item in manifest["skills"]:
                        check_write()
                        skill_results.append(_stage_pack_skill(
                            fabric.skill_packages, item, files[item["file"]], pack_id, version,
                            target_capsule_id, principal_id, inbox, is_person, approved_card,
                        ))
            entries[target_capsule_id] = {
                **{key: manifest[key] for key in ("pack_id", "pack_kind", "name", "version")},
                "capsule_id": target_capsule_id, "source": plan["source"], "sha256": plan["digest"],
                "items": saved_items, "upstream": _item_digests(files, manifest, lessons, knowledge),
                "profile": profile_result,
            }
            self._save(registry)
            self._drop_plan(plan_id)
            return {"pack_id": pack_id, "version": version, "changes": changes, "skills": skill_results,
                    "cataloged_skills": [item["name"] for item in manifest["skills"]],
                    "profile": profile_result.get("status"), "activation_performed": False}

    def publish_preview(self, fabric, *, principal_id, capsule_id, repo_name, visibility, **options):
        _match(repo_name, re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}"), "repository name")
        if visibility not in ("public", "private"):
            raise ValueError("Choose public or private visibility")
        files, baseline, counts = self._build(fabric, principal_id=principal_id, capsule_id=capsule_id, **options)
        with self._lock:
            preview = self._preview(files)
            preview["topic"] = TOPICS[preview["manifest"]["pack_kind"]]
            preview["repo_name"] = repo_name
            preview["visibility"] = visibility
            preview["github_publish_available"] = self.github_publisher is not None
            preview["plan_id"] = self._save_plan("publish", principal_id, capsule_id, files,
                                                repo_name=repo_name, visibility=visibility, baseline=baseline,
                                                seasoning_counts=counts)
            preview["expires_in_seconds"] = PLAN_SECONDS
            return preview

    def publish(self, *, plan_id, principal_id, capsule_id, is_person=False, approved_card=False,
                check=lambda: None):
        if not (is_person or approved_card):
            raise PermissionError("Publishing a pack requires explicit approval")
        if self.github_publisher is None:
            raise ValueError("Connect GitHub to publish this role pack. ZIP export is available offline.")
        with self._lock:
            plan = self._plan(plan_id, "publish", principal_id, capsule_id)
            files = plan["files"]
            manifest, _, _ = _read_pack(files)
            version, pack_id = manifest["version"], manifest["pack_id"]
            registry = self._registry()
            state = registry["roles"].setdefault(capsule_id, {})
            publications = state.setdefault("publications", {})
            old = publications.get(pack_id, {})
            if old and _version_tuple(version) <= _version_tuple(old["version"]):
                raise ValueError("Choose a version newer than the published pack")
            repo_name = plan["repo_name"]
            if old and old["repository"].rsplit("/", 1)[-1].casefold() != repo_name.casefold():
                raise ValueError("Use the original repository for a pack update")
            topic = TOPICS[manifest["pack_kind"]]
            check()
            def save_destination(repository, base_sha):
                plan["attempt_repository"] = repository
                plan["attempt_base_sha"] = base_sha
                disk = {**plan, "files": {path: raw.decode("utf-8") for path, raw in files.items()}}
                _atomic_write(self.root / "plans" / f"{plan_id}.json", _json(disk))

            result = self.github_publisher({
                "app_id": pack_id, "repo_name": repo_name, "visibility": plan["visibility"],
                "description": manifest["description"], "topic": topic,
                "commit_message": f"Publish {pack_id} v{version}", "role_pack_version": version,
                "expected_commit_sha": old.get("commit_sha") or plan.get("attempt_base_sha"),
                "expected_repository": old.get("repository") or plan.get("attempt_repository"),
                "save_destination": save_destination,
                "file_contents": [{"path": path, "content_bytes": raw} for path, raw in sorted(files.items())],
            })
            sha = _match(result.get("commit_sha"), _SHA, "published commit SHA")
            repo = _match(result.get("repository"), _REPO, "published repository")
            publications[pack_id] = {"version": version, "commit_sha": sha, "repository": repo}
            lesson_ids, skill_ids = plan["baseline"]
            state.update(last_published_version=version, published_lessons=lesson_ids, published_skills=skill_ids,
                         last_published_receipt=manifest["seasoning_receipt"])
            if "seasoning_counts" in plan:
                state["seasoning"] = self._summary(capsule_id, state, plan["seasoning_counts"], plan["baseline"])
            self._save(registry)
            self._drop_plan(plan_id)
            return {"pack_id": pack_id, "version": version, "topic": topic, "commit_sha": sha,
                    "repository": repo, "html_url": f"https://github.com/{repo}"}

    def remove_pack(self, pack_id, *, capsule_id):
        _slug(pack_id, "pack_id")
        with self._lock:
            registry = self._registry()
            entries = registry["installed"].get(pack_id, {})
            entry = entries.pop(capsule_id, None)
            if entry is None:
                return {"pack_id": pack_id, "removed": False}
            # Remove only a catalog no other target references. Imported notes
            # and separately staged skills remain with their owners.
            if not entries:
                folder = self.root / "installed" / pack_id
                if folder.is_dir() and not folder.is_symlink():
                    _safe_directory(folder.parent)
                    shutil.rmtree(folder)
                del registry["installed"][pack_id]
            self._save(registry)
            return {"pack_id": pack_id, "removed": True}


def _seasoning_counts(patterns, lessons, knowledge, existing):
    return {
        "mined_pattern_count": len(patterns), "curated_lesson_count": len(lessons),
        "knowledge_count": len(knowledge), "existing_skill_count": len(existing),
    }


def _seasoning_ids(lessons, candidates):
    return (
        sorted(_digest(_json(item)) for item, _, _ in lessons.values()),
        sorted(item["expected_sha256"] for item in candidates),
    )


def _on_c_drive(path):
    raw = str(path).replace("\\", "/")
    if raw.startswith("//?/"):
        raw = raw[4:]
    drive = path.drive.upper().removeprefix("\\\\?\\")
    head = tuple(part.lower() for part in path.parts[:3])
    return (
        drive == "C:"
        or (len(raw) >= 2 and raw[0].upper() == "C" and raw[1] == ":")
        or head in {("/", "mnt", "c"), ("\\", "mnt", "c")}
    )


def _pack_digest(files):
    return _digest(_json({path: _digest(raw) for path, raw in files.items()}))


def _item_digests(files, manifest, lessons, knowledge):
    return {
        **{f"lesson/{key}": _digest(_json(item)) for key, item in lessons.items()},
        **{f"knowledge/{key}": _digest(_json(item)) for key, item in knowledge.items()},
        **{f"skill/{item['name']}": _digest(_json([item, _digest(files[item["file"]])]))
           for item in manifest["skills"]},
    }


def _merge_memory(memory, capsule_id, principal_id, pack_id, version, kind, item, previous, check):
    origin = {"origin_pack": pack_id, "origin_item_id": item["item_id"], "origin_version": version}
    source = _json(origin).decode("utf-8")
    item_digest = _digest(_json(item))
    memory_id = "role-pack-" + _stable_id(pack_id, kind, item["item_id"])
    stored_kind = "knowledge" if kind == "knowledge" else "note"
    tags = ["role-pack"]
    attributes = {"recall_mode": "off", "category": "fact" if kind == "knowledge" else "pattern"}
    try:
        current = memory.get(capsule_id=capsule_id, memory_id=memory_id, check=check)
    except KeyError:
        current = None
    if current is not None:
        # Recognize the exact note written by a partially completed install.
        expected_revision = (previous or {}).get("revision", 0) + 1
        if (current["revision"] == expected_revision and current["source"] == source
                and current["actor"] == principal_id and current["title"] == item["title"]
                and current["content"] == item["content"] and current["kind"] == stored_kind
                and current["tags"] == tags and not current["archived"]
                and all(current.get("attributes", {}).get(key) == value for key, value in attributes.items())):
            return "unchanged", {**origin, "sha256": current["sha256"], "revision": current["revision"],
                                 "item_sha256": item_digest}
        if previous is None or current["sha256"] != previous["sha256"]:
            return "preserved", previous
        if current["source"] == source or previous.get("item_sha256") == item_digest:
            return "unchanged", previous
    elif previous is not None:
        return "preserved", previous
    revision = current["revision"] if current else 0
    try:
        result = memory.save(
            capsule_id=capsule_id, memory_id=memory_id, expected_revision=revision, kind=stored_kind,
            title=item["title"], content=item["content"], tags=tags, source=source, outcome="unknown",
            archived=False, command_id="role-pack-" + _stable_id(memory_id, revision, version, item_digest),
            actor=principal_id, check=check, attributes=attributes,
        )["record"]
    except MemoryConflict:
        return "preserved", previous
    return ("updated" if current else "added",
            {**origin, "sha256": result["sha256"], "revision": result["revision"], "item_sha256": item_digest})


def _merge_profile(profiles, principal_id, manifest, previous, check):
    template = manifest["role_template"]
    kind = template["capsule_kind"]
    if kind == "master_orchestrator":
        kind = "sub_orchestrator"
    profile_id = "role-pack-" + manifest["pack_id"]
    profile = {
        "profile_id": profile_id, "description": manifest["description"],
        "template": {
            "name": manifest["name"], "objective": template["objective"], "capsule_kind": kind,
            "capability_ids": template["recommended_capabilities"], "project_ids": [],
            "model_route_ref": None, "can_create_children": template["can_create_children"],
            "max_descendant_depth": template["max_descendant_depth"],
        },
    }
    snapshot = profiles.read(principal_id)
    entries = snapshot["profiles"]
    current = next((item for item in entries if item["profile_id"] == profile_id), None)
    digest = _digest(_json(profile))
    if current == profile:
        return {"status": "unchanged", "sha256": digest}
    if current is not None and _digest(_json(current)) != previous.get("sha256"):
        return {**previous, "status": "preserved"}
    if current is None and previous.get("sha256"):
        return {**previous, "status": "preserved"}
    check()
    try:
        from .agent_profiles import JobDocumentConflict

        profiles.save(principal_id, profiles=[item for item in entries if item["profile_id"] != profile_id] + [profile],
                      default_profile_id=snapshot["default_profile_id"], expected_revision=snapshot["revision"],
                      command_id="role-pack-" + _stable_id(profile_id, snapshot["revision"], digest))
    except JobDocumentConflict:
        return {**previous, "status": "preserved"}
    return {"status": "updated" if current else "added", "sha256": digest}


def _stage_pack_skill(packages, item, raw, pack_id, version, capsule_id, principal_id, inbox,
                      is_person, approved_card):
    name = item["name"]
    if name in inbox or _existing(packages, name):
        return {"skill_name": name, "status": "catalog_only", "reason": "Skill name already exists"}
    procedure = _skill_procedure(raw, item)
    draft = {**item, "procedure": procedure, "source_kind": "shared_lesson",
             "source_ref": f"role-pack:{pack_id}:{version}:{name}", "source_text": raw.decode(),
             "expected_sha256": _digest(raw)}
    try:
        return _promote(packages, capsule_id, principal_id, draft, is_person, approved_card)
    except (ValueError, PermissionError) as exc:
        return {"skill_name": name, "status": "catalog_only", "reason": str(exc)}
