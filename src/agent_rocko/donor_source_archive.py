"""Integrity-checked, non-executing archives of donor source and behavior.

The archived files are evidence for feature-by-feature adaptation.  This
module deliberately offers metadata only: it never imports donor Python or
skill packages, activates donor prompts, invokes donor programs, adds archive
roots to ``sys.path``, or places retained behavior into production routing.
"""

from __future__ import annotations

import hashlib
import re
import stat
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .bounded_json import read_bounded_json


DONOR_SOURCE_ARCHIVE_SCHEMA_VERSION = 1
MAX_DONOR_SOURCE_ARCHIVE_PAYLOADS = 16
MAX_DONOR_SOURCE_ARCHIVE_FILES = 4096
MAX_DONOR_SOURCE_ARCHIVE_FILE_BYTES = 1024 * 1024
MAX_DONOR_SOURCE_ARCHIVE_TOTAL_BYTES = 16 * 1024 * 1024
MAX_DONOR_SOURCE_ARCHIVE_PAGE = 256
_ID = re.compile(r"\A[a-z0-9][a-z0-9._-]{0,127}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_ALLOWED_EXTENSIONS = frozenset(
    {".json", ".md", ".py", ".sh", ".txt", ".yaml"}
)


class DonorSourceArchiveError(RuntimeError):
    """A donor archive or its provenance manifest failed closed."""


class _InvalidArchivePayloadFilter(DonorSourceArchiveError, ValueError):
    """A caller supplied a malformed archive payload filter."""


def _safe_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise DonorSourceArchiveError(f"{field} is not a safe identifier")
    return value


def _bounded_text(value: Any, field: str, *, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise DonorSourceArchiveError(f"{field} must be bounded nonempty text")
    return value.strip()


@dataclass(frozen=True)
class DonorSourceArchiveEntry:
    """Immutable metadata for one retained donor source file."""

    payload_id: str
    source_path: str
    size_bytes: int
    sha256: str
    extension: str
    source_state: str = "preserved_pending_adaptation"

    def __post_init__(self) -> None:
        _safe_id(self.payload_id, "payload_id")
        path = Path(self.source_path)
        if (
            not self.source_path
            or "\\" in self.source_path
            or path.is_absolute()
            or ".." in path.parts
        ):
            raise ValueError("source_path must be normalized and relative")
        if (
            isinstance(self.size_bytes, bool)
            or not isinstance(self.size_bytes, int)
            or not 0 <= self.size_bytes <= MAX_DONOR_SOURCE_ARCHIVE_FILE_BYTES
        ):
            raise ValueError("size_bytes is outside its bound")
        if _SHA256.fullmatch(self.sha256) is None:
            raise ValueError("sha256 must be lowercase SHA-256")
        if self.extension not in _ALLOWED_EXTENSIONS:
            raise ValueError("extension is unsupported")
        if self.source_state != "preserved_pending_adaptation":
            raise ValueError("donor source cannot become qualified implicitly")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": DONOR_SOURCE_ARCHIVE_SCHEMA_VERSION,
            "payload_id": self.payload_id,
            "source_path": self.source_path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "extension": self.extension,
            "source_state": self.source_state,
            "production_import_enabled": False,
            "execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
        }


@dataclass(frozen=True)
class DonorSourcePayload:
    """Verified provenance and inventory for one donor payload."""

    payload_id: str
    donor: str
    repository_path_at_transfer: str
    source_subpath: str
    git_head_at_transfer: str | None
    dirty_tree_at_transfer: bool | None
    aggregate_sha256: str
    file_count: int
    total_bytes: int
    extensions: Mapping[str, int]
    preserved_feature_families: tuple[str, ...]
    current_ar_truth: str
    entries: tuple[DonorSourceArchiveEntry, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "payload_id": self.payload_id,
            "donor": self.donor,
            "repository_path_at_transfer": self.repository_path_at_transfer,
            "source_subpath": self.source_subpath,
            "git_head_at_transfer": self.git_head_at_transfer,
            "dirty_tree_at_transfer": self.dirty_tree_at_transfer,
            "aggregate_sha256": self.aggregate_sha256,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "extensions": dict(self.extensions),
            "preserved_feature_families": list(self.preserved_feature_families),
            "current_ar_truth": self.current_ar_truth,
            "source_preserved": True,
            "production_import_enabled": False,
            "execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
            "adaptation_required": True,
        }


class DonorSourceArchive:
    """Load exact retained source without providing an execution seam."""

    def __init__(self, archive_root: str | Path) -> None:
        self.archive_root = Path(archive_root).resolve(strict=True)
        if self.archive_root.is_symlink() or not self.archive_root.is_dir():
            raise DonorSourceArchiveError("archive root must be a real directory")
        manifest_path = self.archive_root / "source-manifests.json"
        if manifest_path.is_symlink():
            raise DonorSourceArchiveError("archive manifest cannot be a symlink")
        manifest = read_bounded_json(manifest_path, max_bytes=256 * 1024)
        if not isinstance(manifest, Mapping) or manifest.get("schema_version") != 1:
            raise DonorSourceArchiveError("archive manifest is invalid")
        policy = manifest.get("policy")
        rows = manifest.get("payloads")
        if not isinstance(policy, Mapping) or not isinstance(rows, Sequence):
            raise DonorSourceArchiveError("archive manifest sections are invalid")
        if isinstance(rows, (str, bytes, bytearray)) or not 1 <= len(rows) <= (
            MAX_DONOR_SOURCE_ARCHIVE_PAYLOADS
        ):
            raise DonorSourceArchiveError("archive payload count is outside its bound")
        required_policy = {
            "source_preservation_only": True,
            "production_import_enabled": False,
            "execution_enabled": False,
            "installer_execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
            "adaptation_required": True,
            "ui_assets_included": False,
        }
        if any(policy.get(key) is not expected for key, expected in required_policy.items()):
            raise DonorSourceArchiveError(
                "archive policy cannot import, execute, activate, route, or qualify donor source"
            )
        self.manifest = MappingProxyType(dict(manifest))
        payloads: list[DonorSourcePayload] = []
        entries: list[DonorSourceArchiveEntry] = []
        observed_ids: set[str] = set()
        total_files = 0
        total_bytes = 0
        for row in rows:
            if not isinstance(row, Mapping):
                raise DonorSourceArchiveError("archive payload must be an object")
            payload = self._load_payload(row)
            if payload.payload_id in observed_ids:
                raise DonorSourceArchiveError("archive payload IDs must be unique")
            observed_ids.add(payload.payload_id)
            payloads.append(payload)
            entries.extend(payload.entries)
            total_files += payload.file_count
            total_bytes += payload.total_bytes
            if total_files > MAX_DONOR_SOURCE_ARCHIVE_FILES:
                raise DonorSourceArchiveError("archive has too many files")
            if total_bytes > MAX_DONOR_SOURCE_ARCHIVE_TOTAL_BYTES:
                raise DonorSourceArchiveError("archive exceeds its total byte bound")
        self.payloads = tuple(sorted(payloads, key=lambda item: item.payload_id))
        self.payload_map = MappingProxyType(
            {item.payload_id: item for item in self.payloads}
        )
        self.entries = tuple(
            sorted(entries, key=lambda item: (item.payload_id, item.source_path))
        )
        self.file_count = total_files
        self.total_bytes = total_bytes

    def _load_payload(self, row: Mapping[str, Any]) -> DonorSourcePayload:
        payload_id = _safe_id(row.get("payload_id"), "payload_id")
        root_value = row.get("root")
        if root_value != payload_id:
            raise DonorSourceArchiveError("payload root must equal its payload ID")
        candidate = self.archive_root / payload_id
        if candidate.is_symlink() or not candidate.is_dir():
            raise DonorSourceArchiveError("payload root must be a real directory")
        source_root = candidate.resolve(strict=True)
        if source_root.parent != self.archive_root:
            raise DonorSourceArchiveError("payload root escaped the archive")
        entries, aggregate, total_bytes, extensions = self._scan_payload(
            payload_id,
            source_root,
        )
        if row.get("aggregate_sha256") != aggregate:
            raise DonorSourceArchiveError(
                f"{payload_id} aggregate SHA-256 differs"
            )
        if row.get("file_count") != len(entries):
            raise DonorSourceArchiveError(f"{payload_id} file count differs")
        if row.get("total_bytes") != total_bytes:
            raise DonorSourceArchiveError(f"{payload_id} byte count differs")
        declared_extensions = row.get("extensions")
        if not isinstance(declared_extensions, Mapping) or dict(
            sorted(declared_extensions.items())
        ) != dict(sorted(extensions.items())):
            raise DonorSourceArchiveError(f"{payload_id} extension counts differ")
        features = row.get("preserved_feature_families")
        if (
            isinstance(features, (str, bytes, bytearray))
            or not isinstance(features, Sequence)
            or not 1 <= len(features) <= 128
        ):
            raise DonorSourceArchiveError(
                f"{payload_id} feature families are invalid"
            )
        normalized_features = tuple(
            _safe_id(value, f"{payload_id}.preserved_feature_family")
            for value in features
        )
        if len(normalized_features) != len(set(normalized_features)):
            raise DonorSourceArchiveError(
                f"{payload_id} feature families must be unique"
            )
        git_head = row.get("git_head_at_transfer")
        if git_head is not None and (
            not isinstance(git_head, str) or re.fullmatch(r"[0-9a-f]{40}", git_head) is None
        ):
            raise DonorSourceArchiveError(
                f"{payload_id} git head is invalid"
            )
        dirty = row.get("dirty_tree_at_transfer")
        if dirty is not None and not isinstance(dirty, bool):
            raise DonorSourceArchiveError(
                f"{payload_id} dirty-tree state is invalid"
            )
        return DonorSourcePayload(
            payload_id=payload_id,
            donor=_bounded_text(row.get("donor"), f"{payload_id}.donor", maximum=256),
            repository_path_at_transfer=_bounded_text(
                row.get("repository_path_at_transfer"),
                f"{payload_id}.repository_path_at_transfer",
                maximum=4096,
            ),
            source_subpath=_bounded_text(
                row.get("source_subpath"),
                f"{payload_id}.source_subpath",
                maximum=1024,
            ),
            git_head_at_transfer=git_head,
            dirty_tree_at_transfer=dirty,
            aggregate_sha256=aggregate,
            file_count=len(entries),
            total_bytes=total_bytes,
            extensions=MappingProxyType(dict(sorted(extensions.items()))),
            preserved_feature_families=normalized_features,
            current_ar_truth=_bounded_text(
                row.get("current_ar_truth"),
                f"{payload_id}.current_ar_truth",
                maximum=4096,
            ),
            entries=entries,
        )

    @staticmethod
    def _scan_payload(
        payload_id: str,
        source_root: Path,
    ) -> tuple[
        tuple[DonorSourceArchiveEntry, ...],
        str,
        int,
        dict[str, int],
    ]:
        pending = [source_root]
        files: list[Path] = []
        while pending:
            directory = pending.pop()
            if stat.S_ISLNK(directory.lstat().st_mode):
                raise DonorSourceArchiveError("archive contains a symlink directory")
            for path in sorted(directory.iterdir(), key=lambda item: item.name):
                observed = path.lstat()
                if stat.S_ISLNK(observed.st_mode):
                    raise DonorSourceArchiveError("archive contains a symlink")
                if stat.S_ISDIR(observed.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(observed.st_mode):
                    files.append(path)
                else:
                    raise DonorSourceArchiveError("archive contains a special file")
                if len(files) > MAX_DONOR_SOURCE_ARCHIVE_FILES:
                    raise DonorSourceArchiveError("archive has too many files")
        digest = hashlib.sha256()
        entries: list[DonorSourceArchiveEntry] = []
        total_bytes = 0
        extensions: Counter[str] = Counter()
        for path in sorted(files, key=lambda item: item.relative_to(source_root).as_posix()):
            relative = path.relative_to(source_root).as_posix()
            extension = path.suffix.lower()
            if extension not in _ALLOWED_EXTENSIONS:
                raise DonorSourceArchiveError(
                    f"{payload_id}/{relative} has an unsupported extension"
                )
            observed = path.lstat()
            if observed.st_size > MAX_DONOR_SOURCE_ARCHIVE_FILE_BYTES:
                raise DonorSourceArchiveError(
                    f"{payload_id}/{relative} exceeds its file byte bound"
                )
            raw = path.read_bytes()
            if len(raw) != observed.st_size:
                raise DonorSourceArchiveError("archive file changed while loading")
            total_bytes += len(raw)
            if total_bytes > MAX_DONOR_SOURCE_ARCHIVE_TOTAL_BYTES:
                raise DonorSourceArchiveError("payload exceeds its total byte bound")
            sha256 = hashlib.sha256(raw).hexdigest()
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            digest.update(sha256.encode("ascii"))
            digest.update(b"\n")
            extensions[extension] += 1
            entries.append(
                DonorSourceArchiveEntry(
                    payload_id=payload_id,
                    source_path=relative,
                    size_bytes=len(raw),
                    sha256=sha256,
                    extension=extension,
                )
            )
        if not entries:
            raise DonorSourceArchiveError("payload cannot be empty")
        return tuple(entries), digest.hexdigest(), total_bytes, dict(extensions)

    def summary(self) -> dict[str, Any]:
        return {
            "schema_version": DONOR_SOURCE_ARCHIVE_SCHEMA_VERSION,
            "archive_id": self.manifest["archive_id"],
            "payload_count": len(self.payloads),
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "payloads": [payload.as_dict() for payload in self.payloads],
            "source_preserved": True,
            "production_import_enabled": False,
            "execution_enabled": False,
            "installer_execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
            "adaptation_required": True,
        }

    def page(
        self,
        *,
        payload_id: str | None = None,
        extension: str | None = None,
        offset: int = 0,
        limit: int = 64,
    ) -> dict[str, Any]:
        if payload_id is not None:
            try:
                _safe_id(payload_id, "payload_id")
            except DonorSourceArchiveError as error:
                raise _InvalidArchivePayloadFilter(str(error)) from error
            if payload_id not in self.payload_map:
                raise KeyError(payload_id)
        if extension is not None and extension not in _ALLOWED_EXTENSIONS:
            raise ValueError("extension is unsupported")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_DONOR_SOURCE_ARCHIVE_PAGE
        ):
            raise ValueError("limit is outside its bound")
        selected = tuple(
            entry
            for entry in self.entries
            if (payload_id is None or entry.payload_id == payload_id)
            and (extension is None or entry.extension == extension)
        )
        page = selected[offset : offset + limit]
        return {
            "schema_version": DONOR_SOURCE_ARCHIVE_SCHEMA_VERSION,
            "payload_id": payload_id,
            "extension": extension,
            "offset": offset,
            "limit": limit,
            "total": len(selected),
            "has_more": offset + len(page) < len(selected),
            "entries": [entry.as_dict() for entry in page],
        }


__all__ = [
    "DONOR_SOURCE_ARCHIVE_SCHEMA_VERSION",
    "DonorSourceArchive",
    "DonorSourceArchiveEntry",
    "DonorSourceArchiveError",
    "DonorSourcePayload",
]
