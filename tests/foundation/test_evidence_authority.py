"""Focused tests for evidence authority stale handling."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import agent_rocko.evidence_authority as evidence_authority


def _state() -> evidence_authority.EvidenceAuthorityState:
    return evidence_authority.EvidenceAuthorityState()


def test_record_evidence():
    state = _state()
    recorded = evidence_authority.record_evidence(
        state=state,
        evidence_id="evidence-1",
        watch_paths=("foo.txt", "bar/baz.txt"),
        creating_receipt_id="receipt-1",
    )

    assert recorded.evidence_records["evidence-1"].stale is False
    assert recorded.evidence_records["evidence-1"].stale_paths == ()


def test_overlapping_later_change_marks_stale():
    state = evidence_authority.record_evidence(
        _state(),
        evidence_id="evidence-1",
        watch_paths=("watch/area/file.txt",),
        creating_receipt_id="receipt-1",
    )
    changed = evidence_authority.apply_path_changes(
        state=state,
        changed_paths=("other/file.txt", "watch/area"),
        creating_receipt_id="receipt-2",
    )

    record = changed.evidence_records["evidence-1"]
    assert record.stale is True
    assert record.stale_paths == ("watch/area",)
    assert changed.stale_by_receipt["receipt-2"] == ("evidence-1",)


def test_creating_receipt_does_not_stale_itself():
    state = evidence_authority.record_evidence(
        _state(),
        evidence_id="evidence-1",
        watch_paths=("watch/area/file.txt",),
        creating_receipt_id="receipt-1",
    )
    unchanged = evidence_authority.apply_path_changes(
        state=state,
        changed_paths=("watch/area/file.txt",),
        creating_receipt_id="receipt-1",
    )

    record = unchanged.evidence_records["evidence-1"]
    assert record.stale is False
    assert record.stale_paths == ()
    assert unchanged.stale_by_receipt == {}


def test_non_overlapping_change_stays_fresh():
    state = evidence_authority.record_evidence(
        _state(),
        evidence_id="evidence-1",
        watch_paths=("watch/area/file.txt",),
        creating_receipt_id="receipt-1",
    )
    unchanged = evidence_authority.apply_path_changes(
        state=state,
        changed_paths=("other/file.txt",),
        creating_receipt_id="receipt-2",
    )

    record = unchanged.evidence_records["evidence-1"]
    assert record.stale is False
    assert record.stale_paths == ()
