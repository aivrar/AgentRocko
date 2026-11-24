"""Interrupted startup projection must not strand or overwrite retained state."""

import json

import pytest

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    OptionalComponentStateConflictError,
    OptionalComponentStateError,
)


def seeded(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path)
    target = next(c for c in authority.catalog["components"] if c["id"] == "cli.grok")["target"]
    authority.record_component_state(
        "cli.grok", status="installed", installed_version=target["version"],
        installed_ref=target["ref"], expected_revision=0, operation_id="existing-install",
    )
    return authority


def project(authority, operation_id="startup-candidate"):
    return authority.reconcile_rootfs_projection(
        expected_revision=authority.observe()["revision"], operation_id=operation_id,
        runtime_build_id="build-candidate", installed_component_ids=[],
        installed_dependency_group_ids=[], dependency_component_ids=[],
    )


def test_projection_restore_preserves_exact_prior_rows_and_restart_fence(tmp_path):
    authority = seeded(tmp_path)
    before = authority.path.read_bytes()
    after = project(authority)
    journal = authority.root / "rootfs-projection.json"
    first_journal = journal.read_bytes()
    project(authority)
    assert journal.read_bytes() == first_journal
    assert authority.observe()["revision"] == after["revision"]
    restarted = OptionalComponentStateAuthority(tmp_path)
    assert restarted.revert_rootfs_projection(build_id="build-candidate")["replayed"] is False
    assert authority.path.read_bytes() == before
    assert restarted.revert_rootfs_projection(build_id="build-candidate")["replayed"] is True
    with pytest.raises(OptionalComponentStateError, match="aborted"):
        project(restarted)
    assert authority.path.read_bytes() == before


def test_projection_intent_recovers_crash_before_state_commit(tmp_path, monkeypatch):
    from agent_rocko import optional_components

    authority = seeded(tmp_path)
    before = authority.path.read_bytes()

    def interrupted(_state):
        raise OSError("interrupted before state commit")

    monkeypatch.setattr(authority, "_atomic_write", interrupted)
    with pytest.raises(OSError):
        project(authority)
    journal = authority.root / "rootfs-projection.json"
    prepared = json.loads(journal.read_bytes())
    assert authority.path.read_bytes() == before
    monkeypatch.setattr(optional_components, "_utc_now", lambda: "2026-09-20T01:00:00+00:00")
    restarted = OptionalComponentStateAuthority(tmp_path)
    project(restarted)
    assert json.loads(authority.path.read_bytes()) == prepared["after"]
    assert json.loads(journal.read_bytes()) == prepared


def test_projection_abort_recovers_crash_after_durable_fence(tmp_path, monkeypatch):
    authority = seeded(tmp_path)
    before = authority.path.read_bytes()
    project(authority)

    def interrupted(_state):
        raise OSError("interrupted after abort intent")

    monkeypatch.setattr(authority, "_atomic_write", interrupted)
    with pytest.raises(OSError):
        authority.revert_rootfs_projection(build_id="build-candidate")
    restarted = OptionalComponentStateAuthority(tmp_path)
    with pytest.raises(OptionalComponentStateError, match="aborted"):
        project(restarted)
    restarted.revert_rootfs_projection(build_id="build-candidate")
    assert authority.path.read_bytes() == before


def test_projection_abort_refuses_later_user_write_and_wrong_build(tmp_path):
    authority = seeded(tmp_path)
    project(authority)
    current = authority.observe()
    authority.record_component_state("cli.codex", status="absent", expected_revision=current["revision"])
    before = authority.path.read_bytes()
    journal = authority.root / "rootfs-projection.json"
    prior_journal = journal.read_bytes()
    with pytest.raises(OptionalComponentStateConflictError):
        authority.revert_rootfs_projection(build_id="build-candidate")
    with pytest.raises(OptionalComponentStateError, match="no recovery journal"):
        authority.revert_rootfs_projection(build_id="build-another")
    assert journal.read_bytes() == prior_journal
    assert authority.path.read_bytes() == before


def test_projection_journal_failure_prevents_state_commit(tmp_path, monkeypatch):
    authority = seeded(tmp_path)
    before = authority.path.read_bytes()
    real_write = authority._atomic_write_bytes

    def cannot_save_journal(path, raw):
        if path.name == "rootfs-projection.json":
            raise OSError("disk unavailable")
        return real_write(path, raw)

    monkeypatch.setattr(authority, "_atomic_write_bytes", cannot_save_journal)
    with pytest.raises(OSError, match="disk unavailable"):
        project(authority)
    assert authority.path.read_bytes() == before


def test_catalog_and_startup_projection_can_be_reversed_in_order(tmp_path):
    from tests.foundation.test_component_catalog_transition import setup_transition, review, approval

    old, prior, current, manager = setup_transition(tmp_path)
    before = prior.path.read_bytes()
    reviewed = review(manager, old)
    approved = approval(reviewed)
    manager.apply_catalog_transition(old, reviewed, approved, observed_at_ns=12)
    project(current)
    with pytest.raises(OptionalComponentStateConflictError):
        manager.abort_catalog_transition(old, reviewed, approved, observed_at_ns=13)
    current.revert_rootfs_projection(build_id="build-candidate")
    manager.abort_catalog_transition(old, reviewed, approved, observed_at_ns=14)
    assert prior.path.read_bytes() == before
