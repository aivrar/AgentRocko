from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "tests/foundation/fixtures/ui-control-transfer-ledger.schema.json"
LEDGER_PATH = ROOT / "config/migration/ui-control-transfer-ledger.json"
EXPECTED_DONORS = {"tq", "omni", "tts", "vme"}
VME_WINDOWS_BUILD = "video-maker-editor-windows"


def _json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _ledger() -> dict[str, Any]:
    return _json(LEDGER_PATH)


def _surfaces(
    ledger: dict[str, Any],
) -> Iterator[tuple[str, dict[str, Any]]]:
    for donor_id, donor in ledger["donors"].items():
        for surface in donor["surfaces"]:
            yield donor_id, surface


def _normalized_path(value: str) -> str:
    return value.replace("\\", "/").casefold()


def test_ui_control_transfer_schema_is_valid_and_ledger_conforms() -> None:
    schema = _json(SCHEMA_PATH)
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(
        schema,
        format_checker=FormatChecker(),
    ).validate(_ledger())


def test_ui_control_transfer_ledger_has_exactly_four_expected_donors() -> None:
    assert set(_ledger()["donors"]) == EXPECTED_DONORS


def test_source_audits_are_present_for_every_donor() -> None:
    for donor_id, donor in _ledger()["donors"].items():
        assert donor["audit_status"] == "source_audited"
        report = ROOT / donor["audit_report"]
        assert report.is_file(), f"{donor_id} audit report is missing: {report}"


def test_surface_source_ids_are_unique_within_each_donor() -> None:
    for donor_id, donor in _ledger()["donors"].items():
        source_ids = [surface["source_id"] for surface in donor["surfaces"]]
        assert len(source_ids) == len(set(source_ids)), (
            f"{donor_id} has duplicate surface source_id values"
        )


def test_vme_windows_build_is_explicitly_excluded_from_active_sources() -> None:
    vme = _ledger()["donors"]["vme"]
    active_paths = [vme["source_root"], *vme["authoritative_ui_sources"]]
    active_paths.extend(
        source_path
        for surface in vme["surfaces"]
        for source_path in surface["source_paths"]
    )

    assert all(
        VME_WINDOWS_BUILD not in _normalized_path(path) for path in active_paths
    ), "the separate VME Windows build must not be an active donor source"
    assert any(
        VME_WINDOWS_BUILD in _normalized_path(path)
        for path in vme["excluded_sources"]
    ), "the VME donor must record the separate Windows build as excluded"


def test_mapping_counts_are_bounded_and_match_control_records() -> None:
    for donor_id, surface in _surfaces(_ledger()):
        coverage = surface["coverage"]
        controls = surface["controls"]
        exact = coverage["exact_mapping_records"]
        qualified = coverage["qualified_mapping_records"]
        observed = coverage["observed_control_count"]
        context = f"{donor_id}/{surface['source_id']}"

        assert exact == len(controls), (
            f"{context} exact_mapping_records must match its control records"
        )
        assert qualified == sum(
            control["status"] == "qualified" for control in controls
        ), f"{context} qualified_mapping_records must count qualified controls"
        assert qualified <= exact, (
            f"{context} cannot qualify more mappings than it has recorded"
        )
        if observed is not None:
            assert exact <= observed, (
                f"{context} cannot map more controls than the donor inventory observed"
            )


def test_mount_ready_requires_complete_qualified_transfer() -> None:
    for donor_id, surface in _surfaces(_ledger()):
        if not surface["mount_ready"]:
            continue

        context = f"{donor_id}/{surface['source_id']}"
        coverage = surface["coverage"]
        observed = coverage["observed_control_count"]
        exact = coverage["exact_mapping_records"]
        qualified = coverage["qualified_mapping_records"]

        assert surface["transfer_state"] == "qualified", (
            f"{context} is mount-ready without a qualified transfer"
        )
        assert not surface["current_gaps"], (
            f"{context} is mount-ready while it still has open gaps"
        )
        assert observed is not None, (
            f"{context} is mount-ready without a bounded donor control inventory"
        )
        assert exact == qualified == observed, (
            f"{context} is mount-ready without full mapped and qualified coverage"
        )
        assert all(
            control["status"] == "qualified" for control in surface["controls"]
        ), f"{context} is mount-ready with unqualified control records"


def test_no_donor_ui_surface_is_currently_claimed_mount_ready() -> None:
    ready_surfaces = [
        f"{donor_id}/{surface['source_id']}"
        for donor_id, surface in _surfaces(_ledger())
        if surface["mount_ready"]
    ]
    assert ready_surfaces == [], (
        "the current inventory phase must not claim donor UI mounting readiness: "
        f"{ready_surfaces}"
    )
