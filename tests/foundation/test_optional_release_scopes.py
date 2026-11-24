from copy import deepcopy

import pytest

from agent_rocko.component_transaction import ComponentTransactionError
from agent_rocko.job_document_store import JobDocumentConflict
from agent_rocko.native_component_installation import QualifiedNativeComponentInstaller
from agent_rocko.native_component_usage import NativeComponentInUse, claim_native_runtime_use, release_native_runtime_use
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.optional_release_scopes import OptionalReleaseScopes
from agent_rocko.qualified_native_component import QualifiedNativeComponentError, validate_qualified_native_component_lock
from agent_rocko.upstream_component_releases import _digest
from .test_native_component_installation import _archive, _lock, _installer, _request


def release_fixture(version="1.2.3", revision="a" * 40):
    payload = b"#!/bin/sh\nprintf 'fixture-cli 1.2.3\\n'\n"
    archive = _archive(payload)
    value = _lock(archive, payload).as_dict()
    value["component_id"] = "inference.llama-cpp.stock"
    value["target"] = {"version": version, "ref": revision}
    release = {"schema_version": 1, "component_id": value["component_id"], "channel": "default_branch",
        "version": revision, "revision": revision, "upstream_ref": revision,
        "source_url": f"https://github.com/ggml-org/llama.cpp/archive/{revision}.tar.gz",
        "checked_at_ns": 1, "metadata_sha256": "b" * 64}
    # A default-branch target uses its commit as the visible version too.
    value["target"]["version"] = revision
    release["resolution_sha256"] = _digest(release)
    value["qualification"]["source_authority"] = release["source_url"]
    return release, value, archive, payload


@pytest.mark.skipif(__import__('os').name!='posix',reason='metadata cache requires POSIX change times')
def test_scope_metadata_cache_reuses_validation_but_returns_independent_values(tmp_path,monkeypatch):
    from agent_rocko import optional_release_scopes as module
    scopes=OptionalReleaseScopes(tmp_path/'state',tmp_path/'base',catalog=load_optional_component_catalog())
    release,lock,*_=release_fixture();scope=scopes.prepare(release,lock)
    validate=module.validate_optional_component_catalog;calls=[]
    def checked(value):calls.append(1);return validate(value)
    monkeypatch.setattr(module,'validate_optional_component_catalog',checked)
    first,_=scopes.read(scope);first['lock']['target']['version']='caller edit'
    second,_=scopes.read(scope)
    assert second['lock']['target']['version']==release['version'] and len(calls)==1


@pytest.mark.parametrize('change',['same-size-restored-mtime','replace','symlink'])
@pytest.mark.skipif(__import__('os').name!='posix',reason='metadata cache requires POSIX change times')
def test_cached_scope_rechecks_file_identity_and_link_fences(tmp_path,change):
    import os
    from pathlib import Path
    scopes=OptionalReleaseScopes(tmp_path/'state',tmp_path/'base',catalog=load_optional_component_catalog())
    release,lock,*_=release_fixture();scope=scopes.prepare(release,lock);body,directory=scopes.read(scope)
    path=directory/'prepared.json';metadata=path.stat();original=path.read_bytes()
    if change=='same-size-restored-mtime':
        # Linux may timestamp multiple writes in the same coarse clock tick.
        # Move to the next tick so this case exercises ctime invalidation.
        __import__('time').sleep(.02)
        path.write_bytes(original.replace(b'inference.llama-cpp.stock',b'inference.llama-cpp.stuck'))
        os.utime(path,ns=(metadata.st_atime_ns,metadata.st_mtime_ns))
        assert path.stat().st_ctime_ns!=metadata.st_ctime_ns
        with pytest.raises(ValueError,match='identity'):scopes.read(scope)
    elif change=='replace':
        replacement=directory/'replacement';replacement.write_bytes(original);os.replace(replacement,path)
        assert scopes.read(scope)[0]==body
        assert scopes._read_cache[scope][0][1]==path.stat().st_ino
    else:
        target=directory/'real';path.rename(target);path.symlink_to(target)
        with pytest.raises(ValueError,match='linked'):scopes.read(scope)


@pytest.mark.skipif(__import__('os').name!='posix',reason='metadata cache requires POSIX change times')
def test_scope_cache_is_bounded_and_does_not_cache_component_state(tmp_path,monkeypatch):
    from agent_rocko import optional_release_scopes as module
    monkeypatch.setattr(module,'_MAX_CACHED_SCOPES',1)
    scopes=OptionalReleaseScopes(tmp_path/'state',tmp_path/'base',catalog=load_optional_component_catalog())
    for revision in ('a','c'):
        release,lock,*_=release_fixture(revision=revision*40);scope=scopes.prepare(release,lock);scopes.read(scope)
    assert len(scopes._read_cache)==1
    assert scopes._read_cache_bytes==sum(len(row[1])for row in scopes._read_cache.values())
    assert scopes._read_cache_bytes<=module._MAX_CACHED_SCOPE_BYTES
    # Activating still needs the actual install transaction; cached metadata is
    # not evidence of payload installation or permission to publish a route.
    with pytest.raises(ValueError,match='not completed'):scopes.activate(scope,expected_revision=0)


def install_scope(tmp_path, scopes, release, value, archive, payload, *, fail=False):
    scope_id = scopes.prepare(release, value)
    body, directory = scopes.read(scope_id)
    lock = validate_qualified_native_component_lock(value)
    original, _, _, _, log = _installer(tmp_path, lock, archive, payload, fail_probe=fail)
    installer = QualifiedNativeComponentInstaller(state_authority=scopes.authority(scope_id),
        operation_log=log, acquirer=original.acquirer, install_root=directory / "runtime",
        probe=original.probe, lock_resolver=lambda _: (directory / "prepared.json", lock))
    installer.install(lock, installer._plan(lock, confirmed=True), _request("install-" + scope_id[:12]),
        confirmed=True, operation_id="install-" + scope_id[:12], timeout_seconds=30)
    return scope_id


def test_separate_installation_survives_restart_and_keeps_base_catalog(tmp_path):
    catalog = load_optional_component_catalog()
    baseline = deepcopy(catalog)
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=catalog)
    release, value, archive, payload = release_fixture()
    scope_id = scopes.prepare(release, value)
    assert scopes.selected(release["component_id"]) is None
    with pytest.raises(ValueError, match="not completed"):
        scopes.activate(scope_id, expected_revision=0)
    assert install_scope(tmp_path / "install", scopes, release, value, archive, payload) == scope_id
    selected = scopes.activate(scope_id, expected_revision=0)
    assert selected["revision"] == 1
    restarted = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=catalog)
    assert restarted.selected(release["component_id"])["scope_id"] == scope_id
    assert restarted.activate(scope_id, expected_revision=1)["revision"] == 1
    assert catalog == baseline
    assert not (tmp_path / "state/components/installed-state.json").exists()
    assert not (tmp_path / "base/components").exists()


def test_failed_probe_or_tampered_tree_never_replaces_working_release(tmp_path):
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=load_optional_component_catalog())
    first = release_fixture()
    old = install_scope(tmp_path / "one", scopes, *first)
    scopes.activate(old, expected_revision=0)
    second = release_fixture(revision="c" * 40)
    with pytest.raises(ComponentTransactionError, match="rolled back"):
        install_scope(tmp_path / "two", scopes, *second, fail=True)
    pending = scopes.prepare(second[0], second[1])
    with pytest.raises(ValueError, match="not completed"):
        scopes.activate(pending, expected_revision=1)
    assert scopes.selected(first[0]["component_id"])["scope_id"] == old
    body, directory = scopes.read(old)
    (directory / "runtime/components" / body["component_id"] / "bin/fixture").write_bytes(b"tampered")
    with pytest.raises(QualifiedNativeComponentError, match="differs"):
        scopes.activate(old, expected_revision=1)
    assert scopes.selected(first[0]["component_id"])["revision"] == 1


def test_activation_respects_live_runtime_claim_and_selection_revision(tmp_path):
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=load_optional_component_catalog())
    first = release_fixture()
    old = install_scope(tmp_path / "one", scopes, *first)
    scopes.activate(old, expected_revision=0)
    second = release_fixture(revision="c" * 40)
    new = install_scope(tmp_path / "two", scopes, *second)
    claim = {"claim_id": "use-" + "d" * 32, "component_id": first[0]["component_id"],
        "install_root": str(scopes.read(old)[1] / "runtime"),
        "configuration_sha256": "e" * 64, "runtime_identity_sha256": "f" * 64}
    claim_native_runtime_use(claim, lambda: "f" * 64)
    try:
        with pytest.raises(NativeComponentInUse):
            scopes.activate(new, expected_revision=1)
        assert scopes.selected(first[0]["component_id"])["scope_id"] == old
    finally:
        release_native_runtime_use(claim)
    with pytest.raises(JobDocumentConflict):
        scopes.activate(new, expected_revision=0)
    assert scopes.activate(new, expected_revision=1)["scope_id"] == new


def test_release_mismatch_and_mutated_preparation_are_refused(tmp_path):
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=load_optional_component_catalog())
    release, value, _, _ = release_fixture()
    wrong = deepcopy(value)
    wrong["target"]["ref"] = "c" * 40
    with pytest.raises(ValueError, match="differs"):
        scopes.prepare(release, wrong)
    scope_id = scopes.prepare(release, value)
    path = scopes.read(scope_id)[1] / "prepared.json"
    path.write_text(path.read_text().replace('"bytes":', '"unknown_bytes":', 1))
    with pytest.raises(ValueError, match="identity"):
        scopes.read(scope_id)
    with pytest.raises(ValueError, match="identity"):
        scopes.read("../other")


def test_large_exact_qualification_is_not_limited_by_small_cli_document_writer(tmp_path):
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=load_optional_component_catalog())
    release, value, _, _ = release_fixture()
    value["qualification"]["evidence"] = ["evidence:" + "a" * (140 * 1024)]
    scope_id = scopes.prepare(release, value)
    body, _ = scopes.read(scope_id)
    assert body["lock"] == value


def test_scoped_product_review_uses_prepared_lock_and_rejects_changed_archive(tmp_path):
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=load_optional_component_catalog())
    release, value, archive, _ = release_fixture()
    scope_id = scopes.prepare(release, value)
    original = tmp_path / "prepared.tar.gz"
    original.write_bytes(archive)
    retained = scopes.retain_native_artifact(scope_id, original)
    assert retained.read_bytes() == archive
    manager = scopes.native_manager(scope_id, cache_root=tmp_path / "cache", log_root=tmp_path / "logs")
    review = manager.plan(release["component_id"], confirm_expensive=True)
    assert review["qualified_lock_sha256"] == validate_qualified_native_component_lock(value).lock_sha256
    assert review["reviewed_plan"]["execution_ready"] is True
    original.write_bytes(b"broken")
    with pytest.raises(ValueError, match="exact regular"):
        scopes.retain_native_artifact(scope_id, original)
    assert retained.read_bytes() == archive
