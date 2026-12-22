"""Deterministic evidence authority with immutable state.

The module tracks evidence records and performs pure invalidation when observed paths
change.  It intentionally carries no external dependencies and uses frozen
dataclasses so callers receive new state objects instead of mutating existing
state in place.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

EvidencePath = str
ReceiptId = str
EvidenceId = str


@dataclass(frozen=True)
class EvidenceRecord:
    """Single evidence claim tracked by the authority."""

    evidence_id: EvidenceId
    watch_paths: tuple[EvidencePath, ...]
    creating_receipt_id: ReceiptId
    stale: bool = False
    stale_paths: tuple[EvidencePath, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_id", _coerce_evidence_id(self.evidence_id))
        object.__setattr__(
            self,
            "creating_receipt_id",
            _coerce_receipt_id(self.creating_receipt_id),
        )
        object.__setattr__(self, "watch_paths", _coerce_watch_paths(self.watch_paths))
        object.__setattr__(self, "stale", bool(self.stale))
        object.__setattr__(
            self,
            "stale_paths",
            _coerce_stale_paths(self.stale_paths),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "watch_paths": list(self.watch_paths),
            "creating_receipt_id": self.creating_receipt_id,
            "stale": self.stale,
            "stale_paths": list(self.stale_paths),
        }

    @classmethod
    def from_dict(
        cls,
        value: "EvidenceRecord | Mapping[str, Any]",
    ) -> "EvidenceRecord":
        if isinstance(value, EvidenceRecord):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("record must be an EvidenceRecord or mapping")
        return cls(
            evidence_id=value.get("evidence_id"),
            watch_paths=value.get("watch_paths", ()),
            creating_receipt_id=value.get("creating_receipt_id"),
            stale=bool(value.get("stale", False)),
            stale_paths=value.get("stale_paths", ()),
        )


@dataclass(frozen=True)
class EvidenceAuthorityState:
    """Frozen immutable collection of evidence records and stale-index metadata."""

    evidence_records: Mapping[EvidenceId, EvidenceRecord] = field(default_factory=dict)
    stale_by_receipt: Mapping[ReceiptId, tuple[EvidenceId, ...]] = field(
        default_factory=dict,
    )
    stale_paths: Mapping[EvidenceId, tuple[EvidencePath, ...]] = field(
        default_factory=dict,
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "evidence_records",
            MappingProxyType(_coerce_evidence_records(self.evidence_records)),
        )
        object.__setattr__(
            self,
            "stale_by_receipt",
            MappingProxyType(_coerce_stale_by_receipt(self.stale_by_receipt)),
        )
        object.__setattr__(
            self,
            "stale_paths",
            MappingProxyType(_coerce_stale_paths_by_record(self.stale_paths)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_records": {
                key: record.to_dict() for key, record in self.evidence_records.items()
            },
            "stale_by_receipt": {
                receipt: list(evidence_ids)
                for receipt, evidence_ids in self.stale_by_receipt.items()
            },
            "stale_paths": {
                evidence_id: list(paths)
                for evidence_id, paths in self.stale_paths.items()
            },
        }

    @classmethod
    def from_dict(
        cls, value: "EvidenceAuthorityState | Mapping[str, Any]"
    ) -> "EvidenceAuthorityState":
        if isinstance(value, EvidenceAuthorityState):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("state must be an EvidenceAuthorityState or mapping")

        return cls(
            evidence_records=_coerce_evidence_records(
                value.get("evidence_records", {})
            ),
            stale_by_receipt=_coerce_stale_by_receipt(
                value.get("stale_by_receipt", {})
            ),
            stale_paths=_coerce_stale_paths_by_record(
                value.get("stale_paths", {})
            ),
        )


def record_evidence(
    state: EvidenceAuthorityState | Mapping[str, Any],
    evidence_id: EvidenceId,
    watch_paths: Iterable[EvidencePath],
    creating_receipt_id: ReceiptId,
) -> EvidenceAuthorityState:
    """Return a new state with a fresh non-stale evidence record added."""

    normalized_state = _coerce_state(state)
    record = EvidenceRecord(
        evidence_id=evidence_id,
        watch_paths=tuple(watch_paths),
        creating_receipt_id=creating_receipt_id,
        stale=False,
        stale_paths=(),
    )
    if record.evidence_id in normalized_state.evidence_records:
        raise ValueError(f"evidence_id already exists: {record.evidence_id}")

    next_records = dict(normalized_state.evidence_records)
    next_records[record.evidence_id] = record
    return EvidenceAuthorityState(
        evidence_records=next_records,
        stale_by_receipt=normalized_state.stale_by_receipt,
        stale_paths=normalized_state.stale_paths,
    )


def apply_path_changes(
    state: EvidenceAuthorityState | Mapping[str, Any],
    changed_paths: Iterable[EvidencePath],
    creating_receipt_id: ReceiptId,
) -> EvidenceAuthorityState:
    """Mark evidence stale when watched paths overlap changed paths.

    The record that created the receipt used in ``creating_receipt_id`` is exempt
    from being stale from that same receipt.
    """

    normalized_state = _coerce_state(state)
    changes = _coerce_changed_paths(changed_paths)
    if not changes:
        return normalized_state

    next_records = dict(normalized_state.evidence_records)
    next_stale_by_receipt: dict[ReceiptId, list[str]] = {
        receipt: list(evidence_ids)
        for receipt, evidence_ids in normalized_state.stale_by_receipt.items()
    }
    next_stale_paths = {
        evidence_id: list(paths)
        for evidence_id, paths in normalized_state.stale_paths.items()
    }

    changed_ids: list[EvidenceId] = []
    for evidence_id, record in normalized_state.evidence_records.items():
        if record.creating_receipt_id == creating_receipt_id:
            continue

        overlap = _overlapping_paths(record.watch_paths, changes)
        if not overlap:
            continue

        next_records[evidence_id] = EvidenceRecord(
            evidence_id=record.evidence_id,
            watch_paths=record.watch_paths,
            creating_receipt_id=record.creating_receipt_id,
            stale=True,
            stale_paths=tuple(
                _ordered_unique_paths(record.stale_paths + tuple(overlap))
            ),
        )

        existing = next_stale_paths.get(evidence_id, [])
        next_stale_paths[evidence_id] = _ordered_unique_paths(
            tuple(existing) + tuple(overlap)
        )
        changed_ids.append(evidence_id)

    if changed_ids:
        next_stale_by_receipt.setdefault(creating_receipt_id, [])
        next_stale_by_receipt[creating_receipt_id] = _ordered_unique_paths(
            tuple(next_stale_by_receipt[creating_receipt_id]) + tuple(changed_ids)
        )

    return EvidenceAuthorityState(
        evidence_records=next_records,
        stale_by_receipt={
            receipt: tuple(values) for receipt, values in next_stale_by_receipt.items()
        },
        stale_paths={
            evidence_id: tuple(paths) for evidence_id, paths in next_stale_paths.items()
        },
    )


def _coerce_state(
    value: EvidenceAuthorityState | Mapping[str, Any],
) -> EvidenceAuthorityState:
    if isinstance(value, EvidenceAuthorityState):
        return value
    return EvidenceAuthorityState.from_dict(value)


def _coerce_evidence_id(value: Any) -> EvidenceId:
    if not isinstance(value, str) or not value:
        raise ValueError("evidence_id must be a non-empty string")
    return value


def _coerce_receipt_id(value: Any) -> ReceiptId:
    if not isinstance(value, str) or not value:
        raise ValueError("creating_receipt_id must be a non-empty string")
    return value


def _coerce_watch_paths(value: Any) -> tuple[EvidencePath, ...]:
    if value is None:
        raise TypeError("watch_paths is required")
    if isinstance(value, str):
        value = (value,)
    if not isinstance(value, Iterable):
        raise TypeError("watch_paths must be an iterable of strings")
    paths = [
        _coerce_path(path, field="watch_paths")
        for path in value
    ]
    return _ordered_unique_paths(paths)


def _coerce_stale_paths(value: Any) -> tuple[EvidencePath, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = (value,)
    if not isinstance(value, Iterable):
        raise TypeError("stale_paths must be an iterable of strings")
    return _ordered_unique_paths(_coerce_path(path, field="stale_paths") for path in value)


def _coerce_changed_paths(value: Iterable[EvidencePath]) -> tuple[EvidencePath, ...]:
    return _ordered_unique_paths(_coerce_path(path, field="changed_paths") for path in value)


def _coerce_evidence_records(
    value: Any,
) -> dict[EvidenceId, EvidenceRecord]:
    if not isinstance(value, Mapping):
        raise TypeError("evidence_records must be a mapping")

    records: dict[EvidenceId, EvidenceRecord] = {}
    for evidence_id, payload in value.items():
        resolved = payload if isinstance(payload, EvidenceRecord) else EvidenceRecord.from_dict(payload)
        if resolved.evidence_id != _coerce_evidence_id(evidence_id):
            raise ValueError("evidence record key must match evidence_id")
        records[resolved.evidence_id] = resolved
    return records


def _coerce_stale_by_receipt(value: Any) -> dict[ReceiptId, tuple[EvidenceId, ...]]:
    if not isinstance(value, Mapping):
        raise TypeError("stale_by_receipt must be a mapping")
    result: dict[ReceiptId, tuple[EvidenceId, ...]] = {}
    for receipt_id, evidence_ids in value.items():
        normalized_receipt = _coerce_receipt_id(receipt_id)
        if evidence_ids is None:
            result[normalized_receipt] = ()
            continue
        if not isinstance(evidence_ids, Iterable):
            raise TypeError("stale_by_receipt values must be iterables")
        normalized_ids = tuple(_coerce_evidence_id(evid_id) for evid_id in evidence_ids)
        result[normalized_receipt] = _ordered_unique_paths(normalized_ids)
    return result


def _coerce_stale_paths_by_record(
    value: Any,
) -> dict[EvidenceId, tuple[EvidencePath, ...]]:
    if not isinstance(value, Mapping):
        raise TypeError("stale_paths must be a mapping")
    result: dict[EvidenceId, tuple[EvidencePath, ...]] = {}
    for evidence_id, paths in value.items():
        normalized_id = _coerce_evidence_id(evidence_id)
        if paths is None:
            result[normalized_id] = ()
            continue
        if not isinstance(paths, Iterable):
            raise TypeError("stale_paths values must be iterables")
        result[normalized_id] = tuple(
            _coerce_path(path, field="stale_paths") for path in paths
        )
    return result


def _coerce_path(value: Any, field: str) -> EvidencePath:
    if not isinstance(value, str) or not value:
        raise TypeError(f"{field} must contain non-empty path strings")
    return value


def _normalize_path(value: EvidencePath) -> EvidencePath:
    normalized = value.replace("\\", "/")
    while "//" in normalized:
        normalized = normalized.replace("//", "/")
    return normalized.rstrip("/") or "/"


def _overlapping_paths(
    watch_paths: tuple[EvidencePath, ...],
    changed_paths: tuple[EvidencePath, ...],
) -> list[EvidencePath]:
    normalized_watch = {_normalize_path(path): path for path in watch_paths}
    normalized_changed = {_normalize_path(path): path for path in changed_paths}

    overlaps: list[EvidencePath] = []
    for norm_changed, changed in normalized_changed.items():
        for norm_watch in normalized_watch:
            if _paths_overlap(norm_watch, norm_changed):
                overlaps.append(changed)
                break

    return _ordered_unique_paths(tuple(overlaps))


def _paths_overlap(left: EvidencePath, right: EvidencePath) -> bool:
    if left == right:
        return True
    if not left or not right:
        return False
    left_prefix = left if left.endswith("/") else f"{left}/"
    right_prefix = right if right.endswith("/") else f"{right}/"
    return left.startswith(right_prefix) or right.startswith(left_prefix)


def _ordered_unique_paths(
    values: Iterable[EvidencePath] | Iterable[EvidenceId],
) -> tuple[EvidencePath, ...]:
    return tuple(sorted(dict.fromkeys(values).keys()))


__all__ = [
    "EvidenceAuthorityState",
    "EvidenceRecord",
    "record_evidence",
    "apply_path_changes",
]
