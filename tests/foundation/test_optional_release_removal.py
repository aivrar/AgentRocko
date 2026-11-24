"""Removing an updated engine acts on its selected scope, retaining rollback data."""
from types import SimpleNamespace

import pytest

from agent_rocko.job_document_store import JobDocumentConflict
from agent_rocko.native_component_release import NativeComponentReleaser
from agent_rocko.native_component_usage import NativeComponentInUse, claim_native_runtime_use, release_native_runtime_use
from agent_rocko.qualified_native_component import validate_qualified_native_component_lock
from .test_optional_native_releases import service
from .test_optional_release_scopes import install_scope, release_fixture


def test_busy_selected_release_is_retained_and_removal_cannot_resurrect_old_review(tmp_path, monkeypatch):
    releases, _, values = service(tmp_path)
    scope_id = install_scope(tmp_path / "first-install", releases.scopes, *values)
    component = values[0]["component_id"]
    releases.scopes.activate(scope_id, expected_revision=0)
    directory = releases.scopes.read(scope_id)[1]
    base = SimpleNamespace(cache_root=tmp_path / "cache", log_root=tmp_path / "logs")
    native_manager = releases.scopes.native_manager

    def manager(scope, **kwargs):
        result = native_manager(scope, **kwargs)
        lock = validate_qualified_native_component_lock(releases.scopes.read(scope)[0]["lock"])
        releaser = NativeComponentReleaser(state_authority=result.state_authority,
            operation_log=result.operation_log, install_root=result.install_root)
        # Use the actual transactional releaser without the Linux-only product
        # admission wrapper; its resource wrapper is covered separately.
        result.release = lambda component, plan, **options: releaser.release(lock, plan, **options)
        return result

    monkeypatch.setattr(releases.scopes, "native_manager", manager)
    plan = releases.scopes.plan_native_release(component, base_manager=base)
    claim = {"claim_id": "use-" + "d" * 32, "component_id": component,
        "install_root": str(directory / "runtime"), "configuration_sha256": "e" * 64,
        "runtime_identity_sha256": "f" * 64}
    claim_native_runtime_use(claim, lambda: "f" * 64)
    try:
        with pytest.raises(NativeComponentInUse):
            releases.scopes.release_native(component, plan, base_manager=base, confirmed=True, operation_id="release-busy")
        assert releases.scopes.selected(component)["scope_id"] == scope_id
    finally:
        release_native_runtime_use(claim)
    receipt = releases.scopes.release_native(component, plan, base_manager=base, confirmed=True, operation_id="release-ready")
    assert receipt.status == "released"
    assert releases.scopes.selected(component) is None
    assert releases.scopes.selection_revision(component) == 2
    assert not (directory / "runtime/components" / component).exists()
    assert (directory / "prepared.json").exists()
    other = release_fixture(revision="c" * 40)
    next_scope = install_scope(tmp_path / "next-install", releases.scopes, *other)
    with pytest.raises(JobDocumentConflict):
        releases.scopes.activate(next_scope, expected_revision=0)
    releases.scopes.activate(next_scope, expected_revision=2)
    assert releases.scopes.selection_revision(component) == 3
