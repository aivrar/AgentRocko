from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.native_component_release import (
    NativeComponentReleaseError,
    NativeComponentReleaser,
    build_native_component_release_plan,
    validate_native_component_release_journal,
    validate_native_component_release_plan,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from agent_rocko.qualified_native_component import (
    NativeComponentPayload,
    QualifiedNativeComponentError,
    QualifiedNativeComponentLock,
)


ROOT = Path(__file__).resolve().parents[2]


def _lock(payload: bytes = b"fixture native component\n") -> QualifiedNativeComponentLock:
    item = NativeComponentPayload(
        "fixture",
        "bin/fixture",
        len(payload),
        hashlib.sha256(payload).hexdigest(),
        0o755,
    )
    return QualifiedNativeComponentLock(
        "cli.codex",
        "linux",
        "x86_64",
        "1.2.3",
        "fixture-v1.2.3",
        "fixture.tar.gz",
        "https://example.invalid/fixture.tar.gz",
        100,
        "f" * 64,
        "exact_members",
        (item,),
        "bin/fixture",
        ("--version",),
        "fixture 1.2.3\n",
        5,
        {
            "status": "qualified",
            "qualified_at": "2026-08-28T00:00:00Z",
            "source_authority": "test fixture",
            "evidence": ["bounded exact-payload fixture"],
        },
    )


def _catalog() -> dict:
    catalog = copy.deepcopy(load_optional_component_catalog())
    component = next(item for item in catalog["components"] if item["id"] == "cli.codex")
    component["target"].update(
        {
            "version": "1.2.3",
            "ref": "fixture-v1.2.3",
            "source": "fixture-lock.json",
            "qualification_status": "qualified",
        }
    )
    return validate_optional_component_catalog(catalog)


def _tree(path: Path, payload: bytes) -> None:
    executable = path / "bin/fixture"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(payload)
    if os.name != "nt":
        executable.chmod(0o755)


def _installed(
    tmp_path: Path,
) -> tuple[
    QualifiedNativeComponentLock,
    OptionalComponentStateAuthority,
    NativeComponentReleaser,
    Path,
    Path,
]:
    payload = b"fixture native component\n"
    lock = _lock(payload)
    authority = OptionalComponentStateAuthority(
        tmp_path / "state",
        catalog=_catalog(),
    )
    state = authority.record_component_state(
        lock.component_id,
        status="installed",
        expected_revision=0,
        installed_version=lock.target_version,
        installed_ref=lock.target_ref,
        operation_id="operation-install-fixture",
    )
    assert state["revision"] == 1
    install_root = tmp_path / "runtime"
    target = install_root / "components" / lock.component_id
    source = install_root / ".qualified-component-sources" / lock.lock_sha256
    _tree(target, payload)
    _tree(source, payload)
    releaser = NativeComponentReleaser(
        state_authority=authority,
        operation_log=OperationDebugLog(tmp_path / "logs"),
        install_root=install_root,
    )
    return lock, authority, releaser, target, source


def test_release_plan_and_receipt_are_strict_schema_valid_and_non_executing(
    tmp_path: Path,
):
    lock, authority, releaser, target, source = _installed(tmp_path)
    plan = releaser.plan(lock)
    assert plan["action"] == "remove"
    assert plan["estimated_reclaim_bytes"] == 2 * lock.payloads[0].bytes
    assert plan["executes_commands"] is False
    assert validate_native_component_release_plan(plan, lock) == plan
    plan_schema = json.loads(
        (ROOT / "contracts/product/native-component-release-plan.schema.json").read_text()
    )
    Draft202012Validator.check_schema(plan_schema)
    Draft202012Validator(plan_schema).validate(plan)

    receipt = releaser.release(
        lock,
        plan,
        confirmed=True,
        operation_id="operation-release-fixture",
        h2_lease_id="lease-release-fixture",
    )

    assert receipt.status == "released"
    assert receipt.estimated_reclaim_bytes == 2 * lock.payloads[0].bytes
    assert receipt.journal_phase == "completed"
    assert not target.exists()
    assert not source.exists()
    state = authority.load()
    assert state["components"][lock.component_id]["status"] == "absent"
    journal = releaser.journals.list()[0]
    assert journal["phase"] == "completed"
    assert validate_native_component_release_journal(journal) == journal
    for name, value in (
        ("native-component-release-journal.schema.json", journal),
        ("native-component-release.schema.json", receipt.as_dict()),
    ):
        schema = json.loads((ROOT / "contracts/product" / name).read_text())
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(value)


def test_release_no_changes_is_bounded_and_creates_no_journal(tmp_path: Path):
    lock = _lock()
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    releaser = NativeComponentReleaser(
        state_authority=authority,
        operation_log=OperationDebugLog(tmp_path / "logs"),
        install_root=tmp_path / "runtime",
    )
    plan = build_native_component_release_plan(lock, authority, tmp_path / "runtime")
    assert plan["action"] == "no_changes"

    receipt = releaser.release(
        lock,
        plan,
        confirmed=True,
        operation_id="operation-release-unchanged",
    )

    assert receipt.status == "no_changes"
    assert receipt.journal_phase is None
    assert releaser.journals.list() == []


def test_release_refuses_no_confirmation_stale_plan_and_orphan_source(tmp_path: Path):
    lock, authority, releaser, _target, _source = _installed(tmp_path)
    plan = releaser.plan(lock)
    with pytest.raises(NativeComponentReleaseError, match="confirmation"):
        releaser.release(
            lock,
            plan,
            confirmed=False,
            operation_id="operation-release-unconfirmed",
        )
    current = authority.load()
    authority.record_component_state(
        lock.component_id,
        status="installed",
        expected_revision=current["revision"],
        installed_version=lock.target_version,
        installed_ref=lock.target_ref,
        operation_id="operation-state-changed",
    )
    with pytest.raises(NativeComponentReleaseError, match="stale"):
        releaser.release(
            lock,
            plan,
            confirmed=True,
            operation_id="operation-release-stale",
        )

    orphan_root = tmp_path / "orphan-runtime"
    orphan_authority = OptionalComponentStateAuthority(
        tmp_path / "orphan-state", catalog=_catalog()
    )
    _tree(
        orphan_root / ".qualified-component-sources" / lock.lock_sha256,
        b"fixture native component\n",
    )
    orphan = build_native_component_release_plan(lock, orphan_authority, orphan_root)
    assert orphan["action"] == "blocked"
    assert "without installed state" in orphan["blocked_reason"]


def test_release_verifies_exact_tree_before_any_mutation(tmp_path: Path):
    lock, authority, releaser, target, source = _installed(tmp_path)
    plan = releaser.plan(lock)
    (target / "bin/fixture").write_bytes(b"tampered")

    with pytest.raises(QualifiedNativeComponentError, match="differs from lock"):
        releaser.release(
            lock,
            plan,
            confirmed=True,
            operation_id="operation-release-tampered",
        )

    assert target.exists()
    assert source.exists()
    assert authority.load()["components"][lock.component_id]["status"] == "installed"
    assert releaser.journals.list() == []


def test_release_rolls_back_files_when_state_commit_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    lock, authority, releaser, target, source = _installed(tmp_path)
    plan = releaser.plan(lock)

    def fail_state(*args, **kwargs):
        raise RuntimeError("injected state failure")

    monkeypatch.setattr(authority, "record_component_state", fail_state)
    with pytest.raises(NativeComponentReleaseError, match="rolled back"):
        releaser.release(
            lock,
            plan,
            confirmed=True,
            operation_id="operation-release-rollback",
        )

    assert target.exists()
    assert source.exists()
    assert authority.load()["components"][lock.component_id]["status"] == "installed"
    assert releaser.journals.list()[0]["phase"] == "rolled_back"


def test_restart_recovery_restores_staged_release_before_state_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    lock, authority, releaser, target, source = _installed(tmp_path)
    plan = releaser.plan(lock)
    original_save = releaser._save

    def crash_after_staging(journal: dict, phase: str):
        result = original_save(journal, phase)
        if phase == "staged":
            raise SystemExit("simulated process loss")
        return result

    monkeypatch.setattr(releaser, "_save", crash_after_staging)
    with pytest.raises(SystemExit, match="process loss"):
        releaser.release(
            lock,
            plan,
            confirmed=True,
            operation_id="operation-release-crash-staged",
        )
    assert not target.exists()
    assert not source.exists()

    recovered = NativeComponentReleaser(
        state_authority=authority,
        operation_log=OperationDebugLog(tmp_path / "recovery-logs"),
        install_root=tmp_path / "runtime",
    ).recover(lock)

    assert len(recovered) == 1
    assert target.exists()
    assert source.exists()
    assert authority.load()["components"][lock.component_id]["status"] == "installed"


def test_restart_recovery_finishes_cleanup_after_state_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    lock, authority, releaser, target, source = _installed(tmp_path)
    plan = releaser.plan(lock)

    def crash_before_cleanup(lock_value, journal, state_revision):
        raise SystemExit("simulated post-commit process loss")

    monkeypatch.setattr(releaser, "_complete", crash_before_cleanup)
    with pytest.raises(SystemExit, match="post-commit"):
        releaser.release(
            lock,
            plan,
            confirmed=True,
            operation_id="operation-release-crash-committed",
        )
    assert not target.exists()
    assert not source.exists()
    assert authority.load()["components"][lock.component_id]["status"] == "absent"

    recovered_releaser = NativeComponentReleaser(
        state_authority=authority,
        operation_log=OperationDebugLog(tmp_path / "recovery-logs"),
        install_root=tmp_path / "runtime",
    )
    recovered = recovered_releaser.recover(lock)

    assert len(recovered) == 1
    assert recovered_releaser.journals.list()[0]["phase"] == "completed"
    assert not (tmp_path / "runtime/.component-releases").exists()
