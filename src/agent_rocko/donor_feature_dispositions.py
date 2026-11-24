"""Exact, non-executing disposition ledger for retained donor backend source.

Source preservation prevents irreversible loss, but a broad archive label does
not explain what Agent Rocko did with each donor file.  This module requires an
exactly-once disposition for every verified archive entry.  It never imports,
executes, or places donor source on ``sys.path``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import read_bounded_json
from .donor_source_archive import DonorSourceArchive


DONOR_FEATURE_DISPOSITION_SCHEMA_VERSION = 1
MAX_DONOR_DISPOSITION_GROUPS = 256
MAX_DONOR_DISPOSITION_PATHS = 4096
MAX_DONOR_DISPOSITION_PAGE = 256
_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_STATUSES = frozenset(
    {
        "adapted_bound",
        "adapted_partial",
        "superseded_by_unified_ar",
        "preserved_unbound",
        "installer_evidence_only",
    }
)


class DonorFeatureDispositionError(RuntimeError):
    """The donor disposition ledger is incomplete, ambiguous, or unsafe."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise DonorFeatureDispositionError(f"{field} is not a safe identifier")
    return value


def _text(value: Any, field: str, *, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise DonorFeatureDispositionError(f"{field} must be bounded nonempty text")
    return value.strip()


def _paths(value: Any, field: str, *, maximum: int) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise DonorFeatureDispositionError(f"{field} must be an array")
    if not 1 <= len(value) <= maximum:
        raise DonorFeatureDispositionError(f"{field} is outside its item bound")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item or len(item) > 512:
            raise DonorFeatureDispositionError(f"{field} contains an invalid path")
        path = Path(item)
        if "\\" in item or path.is_absolute() or ".." in path.parts:
            raise DonorFeatureDispositionError(f"{field} contains an unsafe path")
        normalized.append(item)
    if len(normalized) != len(set(normalized)):
        raise DonorFeatureDispositionError(f"{field} contains duplicate paths")
    return tuple(normalized)


@dataclass(frozen=True)
class DonorFeatureDisposition:
    group_id: str
    payload_id: str
    feature_family: str
    status: str
    source_paths: tuple[str, ...]
    ar_paths: tuple[str, ...]
    production_enabled: bool
    reason: str

    def __post_init__(self) -> None:
        _identifier(self.group_id, "group_id")
        _identifier(self.payload_id, "payload_id")
        _identifier(self.feature_family, "feature_family")
        if self.status not in _STATUSES:
            raise ValueError("unsupported donor feature disposition status")
        if not isinstance(self.source_paths, tuple) or not self.source_paths:
            raise TypeError("source_paths must be a nonempty tuple")
        if not isinstance(self.ar_paths, tuple):
            raise TypeError("ar_paths must be a tuple")
        if not isinstance(self.production_enabled, bool):
            raise TypeError("production_enabled must be boolean")
        if self.production_enabled and self.status not in {
            "adapted_bound",
            "superseded_by_unified_ar",
        }:
            raise ValueError("an unresolved disposition cannot be production enabled")
        if self.status in {"adapted_bound", "adapted_partial", "superseded_by_unified_ar"}:
            if not self.ar_paths:
                raise ValueError("an adapted disposition must identify AR-owned paths")
        if self.status in {"preserved_unbound", "installer_evidence_only"}:
            if self.production_enabled:
                raise ValueError("preserved source cannot be production enabled")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": DONOR_FEATURE_DISPOSITION_SCHEMA_VERSION,
            "group_id": self.group_id,
            "payload_id": self.payload_id,
            "feature_family": self.feature_family,
            "status": self.status,
            "source_file_count": len(self.source_paths),
            "source_paths": list(self.source_paths),
            "ar_paths": list(self.ar_paths),
            "production_enabled": self.production_enabled,
            "reason": self.reason,
        }


class DonorFeatureDispositionLedger:
    """Verify exactly-once disposition coverage over a donor source archive."""

    def __init__(
        self,
        archive: DonorSourceArchive,
        manifest_path: str | Path | None = None,
    ) -> None:
        if not isinstance(archive, DonorSourceArchive):
            raise TypeError("archive must be a DonorSourceArchive")
        self.archive = archive
        path = (
            archive.archive_root / "feature-dispositions.json"
            if manifest_path is None
            else Path(manifest_path).resolve(strict=True)
        )
        if path.is_symlink() or not path.is_file():
            raise DonorFeatureDispositionError(
                "disposition manifest must be a real regular file"
            )
        value = read_bounded_json(path, max_bytes=512 * 1024)
        if not isinstance(value, Mapping) or value.get("schema_version") != 1:
            raise DonorFeatureDispositionError("disposition manifest is invalid")
        if value.get("archive_id") != archive.manifest.get("archive_id"):
            raise DonorFeatureDispositionError("disposition archive identity differs")
        policy = value.get("policy")
        rows = value.get("groups")
        if not isinstance(policy, Mapping) or not isinstance(rows, Sequence):
            raise DonorFeatureDispositionError("disposition sections are invalid")
        if any(
            policy.get(key) is not expected
            for key, expected in {
                "exactly_once_source_coverage": True,
                "production_import_enabled": False,
                "donor_execution_enabled": False,
                "skill_import_enabled": False,
                "prompt_activation_enabled": False,
                "production_routing_enabled": False,
                "unresolved_features_visible": True,
            }.items()
        ):
            raise DonorFeatureDispositionError("disposition policy is unsafe")
        if isinstance(rows, (str, bytes, bytearray)) or not 1 <= len(rows) <= (
            MAX_DONOR_DISPOSITION_GROUPS
        ):
            raise DonorFeatureDispositionError("disposition group count is invalid")
        groups: list[DonorFeatureDisposition] = []
        seen_groups: set[str] = set()
        covered: dict[tuple[str, str], str] = {}
        archive_keys = {
            (entry.payload_id, entry.source_path) for entry in archive.entries
        }
        for row in rows:
            group = self._decode_group(row)
            if group.group_id in seen_groups:
                raise DonorFeatureDispositionError("disposition group IDs must be unique")
            if group.payload_id not in archive.payload_map:
                raise DonorFeatureDispositionError("disposition payload is unknown")
            seen_groups.add(group.group_id)
            for source_path in group.source_paths:
                key = (group.payload_id, source_path)
                if key not in archive_keys:
                    raise DonorFeatureDispositionError(
                        f"disposition references unknown source: {group.payload_id}/{source_path}"
                    )
                previous = covered.setdefault(key, group.group_id)
                if previous != group.group_id:
                    raise DonorFeatureDispositionError(
                        f"source has multiple dispositions: {group.payload_id}/{source_path}"
                    )
            groups.append(group)
        missing = sorted(archive_keys - set(covered))
        if missing:
            payload_id, source_path = missing[0]
            raise DonorFeatureDispositionError(
                f"source has no disposition: {payload_id}/{source_path}"
            )
        self.manifest = MappingProxyType(dict(value))
        self.groups = tuple(sorted(groups, key=lambda item: item.group_id))
        self.group_map = MappingProxyType({item.group_id: item for item in self.groups})
        self.covered_file_count = len(covered)

    @staticmethod
    def _decode_group(value: Any) -> DonorFeatureDisposition:
        if not isinstance(value, Mapping):
            raise DonorFeatureDispositionError("disposition group must be an object")
        expected = {
            "group_id",
            "payload_id",
            "feature_family",
            "status",
            "source_paths",
            "ar_paths",
            "production_enabled",
            "reason",
        }
        if set(value) != expected:
            raise DonorFeatureDispositionError("disposition group fields differ")
        production_enabled = value["production_enabled"]
        if not isinstance(production_enabled, bool):
            raise DonorFeatureDispositionError("production_enabled must be boolean")
        return DonorFeatureDisposition(
            group_id=_identifier(value["group_id"], "group_id"),
            payload_id=_identifier(value["payload_id"], "payload_id"),
            feature_family=_identifier(value["feature_family"], "feature_family"),
            status=_text(value["status"], "status", maximum=64),
            source_paths=_paths(
                value["source_paths"],
                "source_paths",
                maximum=MAX_DONOR_DISPOSITION_PATHS,
            ),
            ar_paths=(
                ()
                if value["ar_paths"] == []
                else _paths(
                    value["ar_paths"],
                    "ar_paths",
                    maximum=MAX_DONOR_DISPOSITION_PATHS,
                )
            ),
            production_enabled=production_enabled,
            reason=_text(value["reason"], "reason", maximum=4096),
        )

    def summary(self) -> dict[str, Any]:
        status_counts = Counter(group.status for group in self.groups)
        file_status_counts: Counter[str] = Counter()
        for group in self.groups:
            file_status_counts[group.status] += len(group.source_paths)
        unresolved = sum(
            count
            for status, count in file_status_counts.items()
            if status in {"adapted_partial", "preserved_unbound", "installer_evidence_only"}
        )
        return {
            "schema_version": DONOR_FEATURE_DISPOSITION_SCHEMA_VERSION,
            "ledger_id": self.manifest["ledger_id"],
            "archive_id": self.manifest["archive_id"],
            "group_count": len(self.groups),
            "covered_file_count": self.covered_file_count,
            "archive_file_count": self.archive.file_count,
            "complete_source_coverage": self.covered_file_count == self.archive.file_count,
            "group_status_counts": dict(sorted(status_counts.items())),
            "file_status_counts": dict(sorted(file_status_counts.items())),
            "unresolved_file_count": unresolved,
            "production_import_enabled": False,
            "donor_execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
        }

    def page(
        self,
        *,
        payload_id: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 64,
    ) -> dict[str, Any]:
        if payload_id is not None:
            _identifier(payload_id, "payload_id")
            if payload_id not in self.archive.payload_map:
                raise KeyError(payload_id)
        if status is not None and status not in _STATUSES:
            raise ValueError("status is unsupported")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_DONOR_DISPOSITION_PAGE
        ):
            raise ValueError("limit is outside its bound")
        selected = tuple(
            group
            for group in self.groups
            if (payload_id is None or group.payload_id == payload_id)
            and (status is None or group.status == status)
        )
        rows = selected[offset : offset + limit]
        return {
            "schema_version": DONOR_FEATURE_DISPOSITION_SCHEMA_VERSION,
            "payload_id": payload_id,
            "status": status,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(rows) < len(selected),
            "groups": [row.as_dict() for row in rows],
        }


__all__ = [
    "DONOR_FEATURE_DISPOSITION_SCHEMA_VERSION",
    "DonorFeatureDisposition",
    "DonorFeatureDispositionError",
    "DonorFeatureDispositionLedger",
]
