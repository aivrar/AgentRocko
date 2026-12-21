"""Bounded, provenance-checked donor profile and skill preservation catalog.

This module deliberately does not execute donor tool sequences.  It makes the
transferred behavioral assets visible to Agent Rocko while qualification and
AR-native tool/authority adaptation proceed entry by entry.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from .bounded_json import read_bounded_json


HARNESS_BEHAVIOR_LIBRARY_SCHEMA_VERSION = 1
MAX_HARNESS_BEHAVIOR_FILE_BYTES = 128 * 1024
MAX_HARNESS_BEHAVIOR_LIBRARY_BYTES = 2 * 1024 * 1024
MAX_HARNESS_BEHAVIOR_ENTRIES = 256
MAX_HARNESS_BEHAVIOR_PAGE = 128
MAX_HARNESS_BEHAVIOR_QUERY_BYTES = 512
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_NAME = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")


class HarnessBehaviorLibraryError(RuntimeError):
    """The preserved behavioral library failed a bounded integrity check."""


def _text(value: Any, field: str, *, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise HarnessBehaviorLibraryError(f"{field} must be bounded nonempty text")
    return value.strip()


def _name(value: Any, field: str) -> str:
    text = _text(value, field, maximum=128)
    if _NAME.fullmatch(text) is None:
        raise HarnessBehaviorLibraryError(f"{field} is not a safe identifier")
    return text


def _tool_ids(values: Any, field: str) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, list) or len(values) > 128:
        raise HarnessBehaviorLibraryError(f"{field} must be a bounded array")
    result: list[str] = []
    for value in values:
        if not isinstance(value, str) or not value or len(value) > 256:
            raise HarnessBehaviorLibraryError(f"{field} contains an invalid tool ID")
        result.append(value)
    return tuple(sorted(set(result)))


def _boolean(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise HarnessBehaviorLibraryError(f"{field} must be boolean")
    return value


def _frontmatter(raw: bytes, source_path: str) -> tuple[Mapping[str, Any], str]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise HarnessBehaviorLibraryError(
            f"{source_path} is not strict UTF-8"
        ) from error
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise HarnessBehaviorLibraryError(f"{source_path} omitted frontmatter")
    try:
        closing = next(
            index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"
        )
    except StopIteration as error:
        raise HarnessBehaviorLibraryError(
            f"{source_path} omitted the closing frontmatter delimiter"
        ) from error
    try:
        metadata = yaml.safe_load("\n".join(lines[1:closing])) or {}
    except yaml.YAMLError as error:
        raise HarnessBehaviorLibraryError(
            f"{source_path} has invalid YAML frontmatter"
        ) from error
    if not isinstance(metadata, Mapping):
        raise HarnessBehaviorLibraryError(f"{source_path} frontmatter is not an object")
    body = "\n".join(lines[closing + 1 :]).strip()
    if not body:
        raise HarnessBehaviorLibraryError(f"{source_path} has no instruction body")
    return metadata, body


@dataclass(frozen=True)
class HarnessPromptMetadata:
    """Non-routing metadata retained beside one maintained donor skill."""

    source_path: str
    source_sha256: str
    display_name: str
    short_description: str
    default_prompt_sha256: str
    default_prompt_bytes: int

    def __post_init__(self) -> None:
        if (
            not self.source_path
            or "\\" in self.source_path
            or ".." in Path(self.source_path).parts
        ):
            raise ValueError("prompt metadata source_path must be normalized and relative")
        if _SHA256.fullmatch(self.source_sha256) is None:
            raise ValueError("prompt metadata source_sha256 must be lowercase SHA-256")
        _text(self.display_name, "prompt_metadata.display_name", maximum=128)
        _text(
            self.short_description,
            "prompt_metadata.short_description",
            maximum=512,
        )
        if _SHA256.fullmatch(self.default_prompt_sha256) is None:
            raise ValueError("default_prompt_sha256 must be lowercase SHA-256")
        if (
            isinstance(self.default_prompt_bytes, bool)
            or not isinstance(self.default_prompt_bytes, int)
            or not 1 <= self.default_prompt_bytes <= 4096
        ):
            raise ValueError("default_prompt_bytes is outside its bound")

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "display_name": self.display_name,
            "short_description": self.short_description,
            "default_prompt_sha256": self.default_prompt_sha256,
            "default_prompt_bytes": self.default_prompt_bytes,
            "prompt_content_exposed": False,
            "production_routing_enabled": False,
        }


@dataclass(frozen=True)
class HarnessBehaviorEntry:
    entry_id: str
    kind: str
    name: str
    description: str
    version: str
    source_path: str
    source_sha256: str
    instruction_sha256: str
    required_tool_ids: tuple[str, ...]
    auto_route: bool
    prompt_metadata: HarnessPromptMetadata | None = None
    source_state: str = "preserved_unqualified"

    def __post_init__(self) -> None:
        _name(self.entry_id, "entry_id")
        if self.kind not in {"profile", "maintained_skill", "curated_skill"}:
            raise ValueError("unsupported behavior entry kind")
        _name(self.name, "name")
        _text(self.description, "description", maximum=4096)
        _text(self.version, "version", maximum=64)
        if not self.source_path or "\\" in self.source_path or ".." in Path(
            self.source_path
        ).parts:
            raise ValueError("source_path must be normalized and relative")
        if _SHA256.fullmatch(self.source_sha256) is None:
            raise ValueError("source_sha256 must be lowercase SHA-256")
        if _SHA256.fullmatch(self.instruction_sha256) is None:
            raise ValueError("instruction_sha256 must be lowercase SHA-256")
        if not isinstance(self.required_tool_ids, tuple):
            raise TypeError("required_tool_ids must be a tuple")
        if not isinstance(self.auto_route, bool):
            raise TypeError("auto_route must be boolean")
        if self.prompt_metadata is not None and self.kind != "maintained_skill":
            raise ValueError("prompt metadata belongs only to maintained skills")
        if self.source_state != "preserved_unqualified":
            raise ValueError("donor behavior cannot become qualified implicitly")

    def as_dict(self, *, available_tool_ids: frozenset[str]) -> dict[str, Any]:
        missing = tuple(
            tool_id
            for tool_id in self.required_tool_ids
            if tool_id not in available_tool_ids
        )
        return {
            "schema_version": HARNESS_BEHAVIOR_LIBRARY_SCHEMA_VERSION,
            "entry_id": self.entry_id,
            "kind": self.kind,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "instruction_sha256": self.instruction_sha256,
            "required_tool_ids": list(self.required_tool_ids),
            "missing_tool_ids": list(missing),
            "tool_requirements_satisfied": not missing,
            "auto_route": self.auto_route,
            "prompt_metadata": (
                None if self.prompt_metadata is None else self.prompt_metadata.as_dict()
            ),
            "source_state": self.source_state,
            "production_routing_enabled": False,
        }


class HarnessBehaviorLibrary:
    """Read-only exact inventory of retained TQ behavioral assets."""

    def __init__(self, library_root: str | Path) -> None:
        self.library_root = Path(library_root).resolve(strict=True)
        if self.library_root.is_symlink() or not self.library_root.is_dir():
            raise HarnessBehaviorLibraryError("library root must be a real directory")
        manifest_path = self.library_root / "source-manifest.json"
        source_root = self.library_root / "tq-source"
        if manifest_path.is_symlink() or source_root.is_symlink():
            raise HarnessBehaviorLibraryError("library paths cannot be symlinks")
        manifest = read_bounded_json(manifest_path, max_bytes=64 * 1024)
        if not isinstance(manifest, Mapping) or manifest.get("schema_version") != 1:
            raise HarnessBehaviorLibraryError("library manifest is invalid")
        payload = manifest.get("payload")
        qualification = manifest.get("qualification")
        if not isinstance(payload, Mapping) or not isinstance(qualification, Mapping):
            raise HarnessBehaviorLibraryError("library manifest sections are invalid")
        if qualification.get("production_routing_enabled") is not False:
            raise HarnessBehaviorLibraryError(
                "source manifest cannot implicitly enable donor routing"
            )
        self.manifest = MappingProxyType(dict(manifest))
        self.source_root = source_root.resolve(strict=True)
        if self.source_root.parent != self.library_root:
            raise HarnessBehaviorLibraryError("source root escaped the library")
        entries, aggregate, total_bytes, file_count, counts = self._load_entries()
        expected_sha = payload.get("aggregate_sha256")
        if not isinstance(expected_sha, str) or expected_sha != aggregate:
            raise HarnessBehaviorLibraryError("library aggregate SHA-256 differs")
        if payload.get("file_count") != file_count:
            raise HarnessBehaviorLibraryError("library file count differs")
        if payload.get("total_bytes") != total_bytes:
            raise HarnessBehaviorLibraryError("library byte count differs")
        expected_counts = {
            "profile": payload.get("profiles"),
            "maintained_skill": payload.get("maintained_skills"),
            "curated_skill": payload.get("curated_skills"),
        }
        if counts != expected_counts:
            raise HarnessBehaviorLibraryError("library kind counts differ")
        self.aggregate_sha256 = aggregate
        self.total_bytes = total_bytes
        self.file_count = int(payload["file_count"])
        self.entries = entries
        self.entry_map = MappingProxyType({item.entry_id: item for item in entries})

    def _files(self) -> tuple[tuple[str, Path, bytes, str], ...]:
        pending = [self.source_root]
        found: list[tuple[str, Path, bytes, str]] = []
        total_bytes = 0
        while pending:
            directory = pending.pop()
            if stat.S_ISLNK(directory.lstat().st_mode):
                raise HarnessBehaviorLibraryError("library contains a symlink directory")
            for path in sorted(directory.iterdir(), key=lambda item: item.name):
                observed = path.lstat()
                if stat.S_ISLNK(observed.st_mode):
                    raise HarnessBehaviorLibraryError("library contains a symlink")
                if stat.S_ISDIR(observed.st_mode):
                    pending.append(path)
                    continue
                if not stat.S_ISREG(observed.st_mode):
                    raise HarnessBehaviorLibraryError("library contains a special file")
                if observed.st_size > MAX_HARNESS_BEHAVIOR_FILE_BYTES:
                    raise HarnessBehaviorLibraryError("library file exceeds its byte bound")
                total_bytes += observed.st_size
                if total_bytes > MAX_HARNESS_BEHAVIOR_LIBRARY_BYTES:
                    raise HarnessBehaviorLibraryError("library exceeds its total byte bound")
                raw = path.read_bytes()
                if len(raw) != observed.st_size:
                    raise HarnessBehaviorLibraryError("library file changed while loading")
                relative = path.relative_to(self.source_root).as_posix()
                found.append((relative, path, raw, hashlib.sha256(raw).hexdigest()))
                if len(found) > MAX_HARNESS_BEHAVIOR_ENTRIES:
                    raise HarnessBehaviorLibraryError("library has too many files")
        return tuple(sorted(found, key=lambda item: item[0]))

    def _load_entries(
        self,
    ) -> tuple[
        tuple[HarnessBehaviorEntry, ...],
        str,
        int,
        int,
        dict[str, int],
    ]:
        entries: list[HarnessBehaviorEntry] = []
        prompt_metadata: dict[str, HarnessPromptMetadata] = {}
        digest = hashlib.sha256()
        total_bytes = 0
        file_count = 0
        counts = {"profile": 0, "maintained_skill": 0, "curated_skill": 0}
        source_files = self._files()
        for relative, _path, raw, source_sha256 in source_files:
            file_count += 1
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            digest.update(source_sha256.encode("ascii"))
            digest.update(b"\n")
            total_bytes += len(raw)
            if relative.startswith("native_skills/") and relative.endswith(
                "/agents/openai.yaml"
            ):
                try:
                    value = yaml.safe_load(raw)
                except (UnicodeDecodeError, yaml.YAMLError) as error:
                    raise HarnessBehaviorLibraryError(
                        f"{relative} is not strict YAML"
                    ) from error
                if not isinstance(value, Mapping) or set(value) != {"interface"}:
                    raise HarnessBehaviorLibraryError(
                        f"{relative} prompt metadata is not an exact interface object"
                    )
                interface = value.get("interface")
                if not isinstance(interface, Mapping) or set(interface) != {
                    "default_prompt",
                    "display_name",
                    "short_description",
                }:
                    raise HarnessBehaviorLibraryError(
                        f"{relative}.interface fields differ from the prompt contract"
                    )
                default_prompt = _text(
                    interface.get("default_prompt"),
                    f"{relative}.interface.default_prompt",
                    maximum=4096,
                )
                skill_name = relative.split("/", 2)[1]
                if skill_name in prompt_metadata:
                    raise HarnessBehaviorLibraryError(
                        f"{relative} duplicates prompt metadata for {skill_name}"
                    )
                prompt_metadata[skill_name] = HarnessPromptMetadata(
                    source_path=relative,
                    source_sha256=source_sha256,
                    display_name=_text(
                        interface.get("display_name"),
                        f"{relative}.interface.display_name",
                        maximum=128,
                    ),
                    short_description=_text(
                        interface.get("short_description"),
                        f"{relative}.interface.short_description",
                        maximum=512,
                    ),
                    default_prompt_sha256=hashlib.sha256(
                        default_prompt.encode("utf-8")
                    ).hexdigest(),
                    default_prompt_bytes=len(default_prompt.encode("utf-8")),
                )

        for relative, _path, raw, source_sha256 in source_files:
            entry: HarnessBehaviorEntry | None = None
            if relative.startswith("profiles/") and relative.endswith(".md"):
                metadata, body = _frontmatter(raw, relative)
                name = _name(metadata.get("name"), f"{relative}.name")
                required_tools = _tool_ids(
                    metadata.get("tool_filter_floor", []),
                    f"{relative}.tool_filter_floor",
                )
                entry = HarnessBehaviorEntry(
                    entry_id=f"profile.{name}",
                    kind="profile",
                    name=name,
                    description=_text(
                        metadata.get("description"),
                        f"{relative}.description",
                        maximum=4096,
                    ),
                    version=str(metadata.get("version", "1")),
                    source_path=relative,
                    source_sha256=source_sha256,
                    instruction_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
                    required_tool_ids=required_tools,
                    auto_route=_boolean(
                        metadata.get("auto_route", True),
                        f"{relative}.auto_route",
                    ),
                )
                counts["profile"] += 1
            elif relative.endswith("/SKILL.md"):
                metadata, body = _frontmatter(raw, relative)
                name = _name(metadata.get("name"), f"{relative}.name")
                declared_tools: list[Any] = []
                for key in ("tools", "allowed-tools"):
                    values = metadata.get(key, [])
                    if values is None:
                        continue
                    if not isinstance(values, list):
                        raise HarnessBehaviorLibraryError(
                            f"{relative}.{key} must be a bounded array"
                        )
                    declared_tools.extend(values)
                entry = HarnessBehaviorEntry(
                    entry_id=f"maintained-skill.{name}",
                    kind="maintained_skill",
                    name=name,
                    description=_text(
                        metadata.get("description"),
                        f"{relative}.description",
                        maximum=4096,
                    ),
                    version="1",
                    source_path=relative,
                    source_sha256=source_sha256,
                    instruction_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
                    required_tool_ids=_tool_ids(
                        declared_tools,
                        f"{relative}.tools_or_allowed_tools",
                    ),
                    auto_route=False,
                    prompt_metadata=prompt_metadata.get(name),
                )
                counts["maintained_skill"] += 1
            elif relative.startswith("curated_skills/") and relative.endswith(".json"):
                try:
                    value = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise HarnessBehaviorLibraryError(
                        f"{relative} is not strict JSON"
                    ) from error
                if not isinstance(value, Mapping):
                    raise HarnessBehaviorLibraryError(f"{relative} is not an object")
                name = _name(value.get("name"), f"{relative}.name")
                sequence = value.get("tool_sequence")
                if not isinstance(sequence, list) or len(sequence) > 64:
                    raise HarnessBehaviorLibraryError(
                        f"{relative}.tool_sequence must be a bounded array"
                    )
                if any(not isinstance(item, Mapping) for item in sequence):
                    raise HarnessBehaviorLibraryError(
                        f"{relative}.tool_sequence items must be objects"
                    )
                tool_ids = _tool_ids(
                    [item.get("tool") for item in sequence],
                    f"{relative}.tool_sequence",
                )
                if len(tool_ids) == 0 and sequence:
                    raise HarnessBehaviorLibraryError(
                        f"{relative}.tool_sequence contains no valid tools"
                    )
                entry = HarnessBehaviorEntry(
                    entry_id=f"curated-skill.{name.replace('_', '-')}",
                    kind="curated_skill",
                    name=name.replace("_", "-"),
                    description=_text(
                        value.get("description"),
                        f"{relative}.description",
                        maximum=4096,
                    ),
                    version="1",
                    source_path=relative,
                    source_sha256=source_sha256,
                    instruction_sha256=source_sha256,
                    required_tool_ids=tool_ids,
                    auto_route=False,
                )
                counts["curated_skill"] += 1
            elif relative.startswith("native_skills/") and relative.endswith(
                "/agents/openai.yaml"
            ):
                continue
            else:
                raise HarnessBehaviorLibraryError(
                    f"library contains an unclassified file: {relative}"
                )
            if entry is not None:
                entries.append(entry)
        if len({item.entry_id for item in entries}) != len(entries):
            raise HarnessBehaviorLibraryError("library contains duplicate entry IDs")
        maintained_names = {
            item.name for item in entries if item.kind == "maintained_skill"
        }
        orphaned_metadata = sorted(set(prompt_metadata) - maintained_names)
        if orphaned_metadata:
            raise HarnessBehaviorLibraryError(
                f"prompt metadata has no maintained skill: {orphaned_metadata}"
            )
        expected_prompt_count = self.manifest["payload"].get(
            "prompt_metadata_files"
        )
        if expected_prompt_count != len(prompt_metadata):
            raise HarnessBehaviorLibraryError("library prompt metadata count differs")
        return (
            tuple(sorted(entries, key=lambda item: item.entry_id)),
            digest.hexdigest(),
            total_bytes,
            file_count,
            counts,
        )

    def summary(self, *, available_tool_ids: Iterable[str] = ()) -> dict[str, Any]:
        available = frozenset(available_tool_ids)
        kinds = {
            kind: sum(item.kind == kind for item in self.entries)
            for kind in ("profile", "maintained_skill", "curated_skill")
        }
        entries_with_tool_requirements = tuple(
            item for item in self.entries if item.required_tool_ids
        )
        tool_satisfied = sum(
            set(item.required_tool_ids) <= available
            for item in entries_with_tool_requirements
        )
        prompt_metadata_count = sum(
            item.prompt_metadata is not None for item in self.entries
        )
        maintained_tool_entries = tuple(
            item
            for item in self.entries
            if item.kind == "maintained_skill" and item.required_tool_ids
        )
        return {
            "schema_version": HARNESS_BEHAVIOR_LIBRARY_SCHEMA_VERSION,
            "library_id": self.manifest["library_id"],
            "aggregate_sha256": self.aggregate_sha256,
            "file_count": self.file_count,
            "entry_count": len(self.entries),
            "total_bytes": self.total_bytes,
            "counts": kinds,
            "declared_tool_requirement_entry_count": len(
                entries_with_tool_requirements
            ),
            "declared_tool_requirement_reference_count": sum(
                len(item.required_tool_ids) for item in entries_with_tool_requirements
            ),
            "maintained_skill_tool_requirement_entry_count": len(
                maintained_tool_entries
            ),
            "maintained_skill_tool_requirement_reference_count": sum(
                len(item.required_tool_ids) for item in maintained_tool_entries
            ),
            "prompt_metadata_count": prompt_metadata_count,
            "tool_requirements_satisfied_count": tool_satisfied,
            "production_routing_enabled_count": 0,
            "source_preserved": True,
            "production_routing_enabled": False,
        }

    def page(
        self,
        *,
        kind: str | None = None,
        query: str | None = None,
        tool_requirement_state: str | None = None,
        offset: int = 0,
        limit: int = 64,
        available_tool_ids: Iterable[str] = (),
    ) -> dict[str, Any]:
        if kind is not None and kind not in {
            "profile",
            "maintained_skill",
            "curated_skill",
        }:
            raise ValueError("kind is unsupported")
        if query is not None:
            if (
                not isinstance(query, str)
                or not query.strip()
                or len(query.encode("utf-8")) > MAX_HARNESS_BEHAVIOR_QUERY_BYTES
            ):
                raise ValueError("query must be bounded nonempty text")
            query_tokens = tuple(query.casefold().split())
            if len(query_tokens) > 16:
                raise ValueError("query contains too many terms")
        else:
            query_tokens = ()
        if tool_requirement_state not in {None, "none", "satisfied", "missing"}:
            raise ValueError("tool_requirement_state is unsupported")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HARNESS_BEHAVIOR_PAGE
        ):
            raise ValueError("limit is outside its bound")
        available = frozenset(available_tool_ids)

        def matches(item: HarnessBehaviorEntry) -> bool:
            if kind is not None and item.kind != kind:
                return False
            if query_tokens:
                haystack = " ".join(
                    (
                        item.entry_id,
                        item.name,
                        item.description,
                        item.kind,
                        *item.required_tool_ids,
                    )
                ).casefold()
                if any(token not in haystack for token in query_tokens):
                    return False
            has_requirements = bool(item.required_tool_ids)
            requirements_satisfied = set(item.required_tool_ids) <= available
            if tool_requirement_state == "none" and has_requirements:
                return False
            if tool_requirement_state == "satisfied" and (
                not has_requirements or not requirements_satisfied
            ):
                return False
            if tool_requirement_state == "missing" and (
                not has_requirements or requirements_satisfied
            ):
                return False
            return True

        selected = tuple(item for item in self.entries if matches(item))
        page = selected[offset : offset + limit]
        return {
            "schema_version": HARNESS_BEHAVIOR_LIBRARY_SCHEMA_VERSION,
            "kind": kind,
            "query": query,
            "tool_requirement_state": tool_requirement_state,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(page) < len(selected),
            "entries": [item.as_dict(available_tool_ids=available) for item in page],
        }


__all__ = [
    "HARNESS_BEHAVIOR_LIBRARY_SCHEMA_VERSION",
    "HarnessBehaviorEntry",
    "HarnessBehaviorLibrary",
    "HarnessBehaviorLibraryError",
    "HarnessPromptMetadata",
]
