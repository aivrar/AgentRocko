from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.product_operations import (
    DiagnosticBundleBuilder,
    DoctorRuntimeSnapshot,
    ProductDoctor,
    ProductUpdateProjection,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]


def _vector() -> ResourceVector:
    return ResourceVector(100, 1000, 2, 100, 100, {})


def _broker(root: Path) -> GlobalResourceBroker:
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    return GlobalResourceBroker(
        root / "resources.sqlite3", ResourceBudget(_vector(), zero, zero)
    )


def _runtime(*, version: str = "3.14.7") -> DoctorRuntimeSnapshot:
    return DoctorRuntimeSnapshot(
        version,
        "/usr/local/bin/python3.14",
        "/usr/local",
        "/usr/local",
        "Linux",
        True,
        dict(line.strip().split("==", 1) for line in
             (ROOT / "packaging/linux/requirements/qualified-core-cp314.lock").read_text().splitlines()
             if line.strip() and not line.startswith("#")),
    )


def _doctor(tmp_path: Path, *, runtime: DoctorRuntimeSnapshot | None = None) -> ProductDoctor:
    state_root = tmp_path / "state"
    log_root = tmp_path / "logs"
    state_root.mkdir(parents=True)
    log = OperationDebugLog(log_root)
    log.emit(
        level="INFO",
        event_type="test.product.ready",
        component="test.product",
        message="ready",
        outcome="ready",
    )
    optional = OptionalComponentStateAuthority(state_root, operation_log=log)
    optional.load()
    return ProductDoctor(
        ROOT,
        mode="source",
        state_root=state_root,
        log_root=log_root,
        runtime=runtime or _runtime(),
        optional_state=optional,
        resource_broker=_broker(tmp_path),
        operation_log=log,
        release_marker_path=tmp_path / "not-used-release",
    )


def test_product_doctor_passes_coherent_source_and_hashes_exact_report(tmp_path: Path):
    doctor = _doctor(tmp_path)
    report = doctor.run(observed_at_ns=100)
    assert report.status == "pass"
    assert [item.check_id for item in report.checks] == sorted(
        item.check_id for item in report.checks
    )
    assert {item.status for item in report.checks} <= {"pass", "not_applicable"}
    assert report.report_id.startswith("doctor-")
    body = report.as_dict()
    digest = body.pop("report_sha256")
    assert hashlib.sha256(
        json.dumps(
            body,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest() == digest
    schema = json.loads(
        (ROOT / "contracts/product/product-doctor.schema.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(report.as_dict())


def test_product_doctor_reports_source_python_drift_and_installed_failures(tmp_path: Path, monkeypatch):
    # The installed-mode containment check reads the real host's /sys/fs/cgroup (product_operations.py
    # _containment_check), not the runtime snapshot below: on a cgroup-v2 Linux host (the distro) it passes. Hide only
    # those two probe files so "no cgroup-v2 hierarchy" is the same on every host.
    cgroup_probes = {"/sys/fs/cgroup/cgroup.controllers", "/sys/fs/cgroup/unified/cgroup.controllers"}
    real_is_file = Path.is_file
    monkeypatch.setattr(
        Path, "is_file",
        lambda self, *args, **kwargs: False if str(self).replace("\\", "/") in cgroup_probes
        else real_is_file(self, *args, **kwargs),
    )
    source = _doctor(tmp_path / "source", runtime=_runtime(version="3.13.11")).run(
        observed_at_ns=100
    )
    assert source.status == "warn"
    python_check = next(
        item for item in source.checks if item.check_id == "python.direct-runtime"
    )
    assert python_check.status == "warn"

    installed_root = tmp_path / "installed"
    installed_root.mkdir()
    installed = ProductDoctor(
        ROOT,
        mode="installed",
        state_root=installed_root / "missing-state",
        log_root=installed_root / "missing-logs",
        runtime=DoctorRuntimeSnapshot(
            "3.13.11",
            "C:/Python/python.exe",
            "C:/venv",
            "C:/Python",
            "Windows",
            False,
            {},
        ),
        release_marker_path=installed_root / "missing-release",
    ).run(observed_at_ns=100)
    assert installed.status == "fail"
    failed = {item.check_id for item in installed.checks if item.status == "fail"}
    assert {
        "containment.cgroup-v2",
        "dependencies.lean-core",
        "directories.logs",
        "directories.state",
        "python.direct-runtime",
        "release.marker",
    } <= failed


def test_update_projection_exposes_qualified_work_without_execution(
    tmp_path: Path,
):
    state = OptionalComponentStateAuthority(tmp_path / "state")
    projection = ProductUpdateProjection(state)
    plan = projection.plan(
        ("inference.llama-cpp.stock",), expensive_work_confirmed=False
    )
    assert plan["executes_commands"] is False
    assert plan["execution_ready"] is False
    assert plan["blocked"] is False
    assert plan["confirmation"]["required"] is True
    assert plan["confirmation"]["confirmed"] is False
    assert plan["components"][0]["id"] == "inference.llama-cpp.stock"
    assert plan["shared_dependency_groups"] == []
    assert plan["authority"] == "optional-component-planner"
    assert plan["promotion_authority"] == "H4-qualified-component-transaction"
    empty = projection.installed_update_status()
    assert empty["selected_components"] == ["omni.core", "tts.core"]
    assert empty["execution_ready"] is True
    assert not (tmp_path / "state").exists()
    assert projection.installed_update_status()["plan_digest"] == empty["plan_digest"]


def test_diagnostic_bundle_is_deterministic_redacted_manifested_and_no_overwrite(
    tmp_path: Path,
):
    report = _doctor(tmp_path / "doctor").run(observed_at_ns=100)
    builder = DiagnosticBundleBuilder()
    attachments = {
        "operation-tail.json": [
            {
                "event": "provider",
                "api_token": "must-not-escape",
                "message": "Authorization: Bearer secret-token",
            }
        ],
        "component-state.json": {"status": "ready"},
    }
    first = builder.build(tmp_path / "first.zip", report, attachments=attachments)
    second = builder.build(tmp_path / "second.zip", report, attachments=attachments)
    assert first.bundle_sha256 == second.bundle_sha256
    assert first.bundle_id == second.bundle_id
    assert Path(first.path).read_bytes() == Path(second.path).read_bytes()
    with zipfile.ZipFile(first.path) as archive:
        names = sorted(archive.namelist())
        assert names == [
            "component-state.json",
            "doctor-report.json",
            "manifest.json",
            "operation-tail.json",
        ]
        combined = b"".join(archive.read(name) for name in names)
        assert b"must-not-escape" not in combined
        assert b"secret-token" not in combined
        assert b"[REDACTED]" in combined
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["bundle_id"] == first.bundle_id
        assert manifest["contains_raw_credentials"] is False
        for item in manifest["entries"]:
            payload = archive.read(item["name"])
            assert len(payload) == item["bytes"]
            assert hashlib.sha256(payload).hexdigest() == item["sha256"]
    with pytest.raises(FileExistsError):
        builder.build(tmp_path / "first.zip", report)
    schema = json.loads(
        (ROOT / "contracts/product/diagnostic-bundle.schema.json").read_text()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(first.as_dict())
