from copy import deepcopy

import pytest

from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.optional_pack_releases import ScopedPackReleaseFactory
from agent_rocko.optional_release_scopes import OptionalReleaseScopes
from agent_rocko.upstream_component_releases import _digest
from .test_isolated_python_runtime import runtime_fixture


def test_current_isolated_pack_owns_its_closure_and_uses_existing_transaction_verifier(tmp_path):
    base, authority, lock, assembler = runtime_fixture(tmp_path)
    catalog = load_optional_component_catalog()
    baseline = deepcopy(catalog)
    source = {"schema_version": 1, "component_id": "inference.vllm", "channel": "stable", "version": "0.28.0",
        "revision": "a" * 40, "upstream_ref": "v0.28.0",
        "source_url": "https://github.com/vllm-project/vllm/archive/" + "a" * 40 + ".tar.gz",
        "checked_at_ns": 1, "metadata_sha256": "b" * 64}
    source["resolution_sha256"] = _digest(source)
    lock["ref"] = source["revision"]
    factory = ScopedPackReleaseFactory(base)
    scopes = OptionalReleaseScopes(tmp_path / "optional", tmp_path / "base-native", catalog=catalog, pack_manager_factory=factory)
    scope = scopes.prepare(source, lock)
    body, directory = scopes.read(scope)
    component = body["catalog"]["components"][0]
    assert component["shared_dependency_groups"] == component["depends_on"] == []
    assert component["install_method"] == "isolated_python"
    assert component["compatibility"]["python"] == "3.12.14"
    scopes.retain_pack_artifacts(scope, base.artifact_provider.paths)
    # Removing staging names must leave exact retained files available.
    for path in base.artifact_provider.paths.values():
        path.unlink()
    manager = scopes.pack_manager(scope)
    assert manager.artifact_store is base.artifact_store
    before = authority.observe()
    review = manager.review([source["component_id"]], confirm_expensive=True)
    assert review["execution_ready"], review["blockers"]
    installed = manager.install(review, accepted_license_sha256={}, confirmed=True, operation_id="current-isolated")
    assert installed["status"] == "installed"
    assert scopes.activate(scope, expected_revision=0)["scope_id"] == scope
    assert scopes._verify(scope)[0]["lock_sha256"] == body["lock_sha256"]
    assert authority.observe() == before and catalog == baseline
    target = directory / "inputs" / lock["files"][0]["sha256"]
    target.chmod(0o644)
    target.write_bytes(b"tampered")
    # Installed files are verified against their own durable proof, independently
    # of disposable preparation inputs.
    assert manager.verify(source["component_id"])["isolated_runtime"]["file_count"] == 1
    (directory / "runtime/components/inference.vllm/runtime/sample.py").write_bytes(b"tampered")
    with pytest.raises(ComponentDriverError, match="integrity"):
        scopes._verify(scope)


def test_failed_parent_owned_assembly_retains_recovery_until_outer_group_is_fenced(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.optional_native_installation import ParentOwnedPreparationRunner
    from agent_rocko.optional_pack_releases import ParentOwnedPythonAssembler
    runner = object.__new__(ParentOwnedPreparationRunner)
    runner.receipt = SimpleNamespace(lease_id="current")
    calls = []
    def run(phase, arguments, **kwargs):
        calls.append((phase, arguments))
        return SimpleNamespace(status="failed", returncode=1)
    runner.run = run
    broker = SimpleNamespace(active_leases=lambda: [])
    assembler = ParentOwnedPythonAssembler(runner, broker)
    with pytest.raises(ComponentDriverError, match="assembly failed"):
        assembler.assemble(tmp_path, {"activation":"isolated_python_runtime","isolated_runtime": {"timeout_seconds": 1}}, {}, lambda: False)
    assert calls[0][0] == "python-assemble"
    with pytest.raises(ComponentDriverError, match="outer updater"):
        assembler.recover_stopped("transaction", "inference.vllm")
    # A restarted owner remains blocked if the old exact updater lease persists.
    old = SimpleNamespace(receipt=SimpleNamespace(lease_id="old", request=SimpleNamespace(
        operation_id="runtime-update-" + "a" * 40, workload_kind="system")))
    restarted = ParentOwnedPythonAssembler(runner, SimpleNamespace(active_leases=lambda: [old]))
    with pytest.raises(ComponentDriverError, match="previous runtime update"):
        restarted.assert_stopped("transaction", "inference.vllm")


def test_isolated_preparation_allows_other_provider_work_and_still_honors_cancel():
    from types import SimpleNamespace
    from agent_rocko.optional_native_installation import ParentOwnedPreparationRunner
    from agent_rocko.optional_pack_releases import ParentOwnedPythonAssembler
    runner = object.__new__(ParentOwnedPreparationRunner)
    runner.receipt = SimpleNamespace(lease_id='current')
    broker = SimpleNamespace(activity_bindings=lambda **kwargs: [SimpleNamespace(activity_kind='provider_request')])
    assembler = ParentOwnedPythonAssembler(runner, broker)
    assembler.preflight(lambda: False)
    with pytest.raises(ComponentDriverError, match='cancelled'):
        assembler.preflight(lambda: True)


def test_prepared_license_review_binds_owner_source_and_exact_approval(tmp_path):
    import hashlib
    from types import SimpleNamespace
    from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentConflict
    from agent_rocko.optional_native_releases import OptionalNativeReleases
    from agent_rocko.optional_pack_reviews import save_pack_review, read_pack_review, validate_pack_approval
    from agent_rocko.python_release_preparation import python_source_identity
    base, _, lock, _ = runtime_fixture(tmp_path)
    source = {"schema_version": 1, "component_id": "inference.vllm", "version": "0.28.0", "revision": "a" * 40,
        "channel": "stable", "upstream_ref": "v0.28.0",
        "source_url": "https://github.com/vllm-project/vllm/archive/" + "a" * 40 + ".tar.gz",
        "checked_at_ns": 1, "metadata_sha256": "b" * 64}
    source["resolution_sha256"] = _digest(source)
    scopes = OptionalReleaseScopes(tmp_path / "optional", tmp_path / "native", catalog=load_optional_component_catalog(),
        pack_manager_factory=ScopedPackReleaseFactory(base))
    releases = OptionalNativeReleases(store=DurableJobDocumentStore(tmp_path / "reviews.sqlite3"), scopes=scopes,
        resolver=SimpleNamespace(resolve=lambda *a, **k: source), architecture="x86_64")
    reviews = [releases.review(owner_id="worker", operation_id=op, component_id=source["component_id"])
        for op in ("review-a", "review-b")]
    lock["ref"] = source["revision"]
    payload = python_source_identity(reviews[0]["preparation"])
    proof = tmp_path / "source-proof.json"
    proof.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    lock["files"].append({**lock["files"][0], "relative_path": "preparation/source-release.json",
        "sha256": digest, "size_bytes": len(payload)})
    paths = dict(base.artifact_provider.paths) | {digest: proof}
    scope = scopes.prepare(source, lock)
    scopes.retain_pack_artifacts(scope, paths)
    pack_review = scopes.pack_manager(scope).review([source["component_id"]], confirm_expensive=True)
    # Two legitimate source reviews can share an identical exact pack plan.
    for review in reviews:
        reference = review["review_reference"]
        releases.retain_prepared(reference, scope, owner_id="worker")
        saved = save_pack_review(releases, reference, scope, pack_review, owner_id="worker")
        assert validate_pack_approval(releases, reference, saved["review_sha256"],
            pack_review["required_license_acceptances"], owner_id="worker") == saved
        with pytest.raises(PermissionError): read_pack_review(releases, reference, owner_id="other")
        with pytest.raises(JobDocumentConflict):
            validate_pack_approval(releases, reference, "f" * 64, {}, owner_id="worker")
    assert scopes.selected(source["component_id"]) is None
