
import pytest

from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentConflict
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.optional_release_scopes import OptionalReleaseScopes
from agent_rocko.optional_native_releases import OptionalNativeReleases
from .test_optional_release_scopes import release_fixture, install_scope


def service(tmp_path):
    release, value, archive, payload = release_fixture()
    from agent_rocko.optional_native_build_tools import identity
    value["qualification"]["evidence"].append("prepared-support-sha256:" + identity())
    class Resolver:
        calls = 0
        def resolve(self, component_id, **kwargs):
            self.calls += 1
            if self.calls > 1:
                raise AssertionError("saved review must not access a moving upstream again")
            assert component_id == release["component_id"]
            return release
    resolver = Resolver()
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base", catalog=load_optional_component_catalog())
    store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    result = OptionalNativeReleases(store=store, scopes=scopes, resolver=resolver, architecture="x86_64")
    return result, resolver, (release, value, archive, payload)


def test_exact_review_replays_offline_after_restart_and_refuses_repurposed_id(tmp_path):
    manager, resolver, values = service(tmp_path)
    kwargs = dict(owner_id="worker", operation_id="review-one", component_id=values[0]["component_id"])
    review = manager.review(**kwargs)
    assert not review["executes_commands"] and review["preparation"]["may_compile"]
    restarted = OptionalNativeReleases(store=manager.store, scopes=manager.scopes,
        resolver=resolver, architecture="x86_64")
    assert restarted.review(**kwargs) == review
    assert resolver.calls == 1
    with pytest.raises(JobDocumentConflict):
        restarted.review(**{**kwargs, "component_id": "inference.llama-cpp.buun"})
    with pytest.raises(JobDocumentConflict):
        restarted.review(**{**kwargs, "ref": "another-tag"})
    with pytest.raises(PermissionError):
        restarted.read(review["review_reference"], owner_id="other-worker")
    assert restarted.read(review["review_reference"], owner_id="user")["owner_id"] == "worker"


def test_exact_preparation_is_retained_for_later_install_without_source_resolution(tmp_path):
    manager, resolver, values = service(tmp_path)
    review = manager.review(owner_id="user", operation_id="one", component_id=values[0]["component_id"])
    reference = review["review_reference"]
    assert manager.prepared(reference, owner_id="user") is None
    scope = manager.scopes.prepare(values[0], values[1])
    archive = tmp_path / "archive.tar.gz"
    archive.write_bytes(values[2])
    manager.scopes.retain_native_artifact(scope, archive)
    assert manager.retain_prepared(reference, scope, owner_id="user") == scope
    assert manager.retain_prepared(reference, scope, owner_id="user") == scope
    assert manager.prepared(reference, owner_id="user") == scope
    assert manager.scopes.selected(values[0]["component_id"]) is None
    assert resolver.calls == 1


def test_another_source_cannot_poison_the_saved_preparation(tmp_path):
    manager, _, values = service(tmp_path)
    review = manager.review(owner_id="user", operation_id="one", component_id=values[0]["component_id"])
    other = release_fixture(revision="c" * 40)
    wrong = manager.scopes.prepare(other[0], other[1])
    with pytest.raises(ValueError, match="differs"):
        manager.retain_prepared(review["review_reference"], wrong, owner_id="user")
    assert manager.prepared(review["review_reference"], owner_id="user") is None


def test_changed_runtime_refuses_old_review_but_same_completed_source_can_be_inspected(tmp_path):
    manager, _, values = service(tmp_path)
    review = manager.review(owner_id="user", operation_id="one", component_id=values[0]["component_id"])
    same = install_scope(tmp_path / "install-one", manager.scopes, *values)
    manager.scopes.activate(same, expected_revision=0)
    assert manager.check_install(review["review_reference"], owner_id="user")
    other = release_fixture(revision="c" * 40)
    different = install_scope(tmp_path / "install-two", manager.scopes, *other)
    manager.scopes.activate(different, expected_revision=1)
    with pytest.raises(JobDocumentConflict, match="changed"):
        manager.check_install(review["review_reference"], owner_id="user")


def test_review_document_must_remain_immutable_and_architecture_bound(tmp_path):
    manager, _, values = service(tmp_path)
    review = manager.review(owner_id="user", operation_id="one", component_id=values[0]["component_id"])
    reference = review["review_reference"]
    wrong_machine = OptionalNativeReleases(store=manager.store, scopes=manager.scopes, architecture="aarch64")
    with pytest.raises(ValueError, match="architecture"):
        wrong_machine.read(reference, owner_id="user")
    key = "optional-review-" + reference.rsplit("-", 1)[-1]
    row = manager.store.load(key)
    manager.store.save(key, thaw_json_value(row.document), expected_revision=row.revision, command_id="unexpected-review-edit")
    with pytest.raises(ValueError, match="invalid"):
        manager.read(reference, owner_id="user")


def test_background_admission_keeps_latest_review_exact_and_exposes_bounded_progress(tmp_path):
    import threading
    from types import SimpleNamespace
    from agent_rocko.native_cli_runtime import write_document
    from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
    from .test_runtime_update_controls import finish

    manager, _, values = service(tmp_path)
    review = manager.review(owner_id="worker", operation_id="one", component_id=values[0]["component_id"])
    bundle = manager.bundle(review)
    release, started, calls = threading.Event(), threading.Event(), []

    def runner(job_id, request, cancellation, root):
        calls.append(job_id)
        write_document(root / (job_id + ".progress.json"), {"schema_version": 1,
            "operation_id": job_id, "component_id": request["component_id"],
            "phase": "downloading", "bytes_received": 1024**2, "total_bytes": 2 * 1024**2})
        started.set()
        assert release.wait(3)
        return {"components": [{"component_id": request["component_id"], "update_phase": "deferred"}]}

    jobs = RuntimeUpdateJobs(tmp_path / "runtime-jobs", inventory=None, cli_updates=None,
        native_manager=SimpleNamespace(install_root=tmp_path / "base"), native_runner=runner, latest_releases=manager)
    kwargs = dict(owner_id="worker", operation_id="install-one", component_id=values[0]["component_id"],
        reviewed_bundle=bundle, confirmed=True, timeout_seconds=300)
    try:
        row = jobs.submit("native_install", **kwargs)
        assert started.wait(2)
        assert "1.0 MiB received of 2.0 MiB" in jobs.status(row["job_id"])["message"]
        progress = jobs.root / (row["job_id"] + ".progress.json")
        write_document(progress, {"schema_version": 1, "operation_id": row["job_id"],
            "component_id": values[0]["component_id"], "phase": {"malformed": "value"}})
        assert jobs.status(row["job_id"])["active"]  # Bad progress is never authority or a status failure.
        release.set()
        assert finish(jobs, row["job_id"])["state"] == "deferred"
        assert jobs.submit("native_install", **kwargs)["state"] == "deferred"
        assert len(calls) == 1
        with pytest.raises(JobDocumentConflict):
            jobs.submit("native_install", **{**kwargs, "reviewed_bundle": {**bundle, "executes_commands": True}})
        staging = jobs.root / (row["job_id"] + ".preparing")
        staging.mkdir()
        (staging / "temporary-source").write_text("temporary")
        current = jobs.status(row["job_id"])
        jobs.remove(row["job_id"], owner_id="user", revision=current["revision"])
        assert not progress.exists() and not staging.exists()
        with pytest.raises(KeyError):
            manager.read(review["review_reference"], owner_id="user")
    finally:
        release.set()
        jobs.stop()


def test_changed_bundle_is_refused_before_a_background_job_exists(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
    manager, _, values = service(tmp_path)
    review = manager.review(owner_id="worker", operation_id="one", component_id=values[0]["component_id"])
    bundle = manager.bundle(review)
    bundle["upstream_review"]["preparation"]["download_bytes_upper_bound"] *= 2
    jobs = RuntimeUpdateJobs(tmp_path / "runtime-jobs", inventory=None, cli_updates=None,
        native_manager=SimpleNamespace(install_root=tmp_path / "base"), native_runner=lambda *args: None, latest_releases=manager)
    try:
        with pytest.raises(ValueError):
            jobs.submit("native_install", owner_id="worker", operation_id="one", component_id=values[0]["component_id"],
                reviewed_bundle=bundle, confirmed=True, timeout_seconds=300)
        assert jobs.list()["jobs"] == []
    finally:
        jobs.stop()


def test_fresh_review_reuses_the_same_verified_source(tmp_path):
    manager, _, values = service(tmp_path)
    source, lock, archive, payload = values
    review = manager.review(owner_id="user", operation_id="review-current", component_id=source["component_id"])
    lock["qualification"]["source_authority"] = source["source_url"]
    installed = install_scope(tmp_path / "install", manager.scopes, source, lock, archive, payload)
    manager.scopes.activate(installed, expected_revision=0)
    assert manager.prepared(review["review_reference"], owner_id="user") == installed
    assert manager.scopes.selection_revision(source["component_id"]) == 1
    assert manager.scopes.read(installed)[0]["lock"]["qualification"]["source_authority"] == source["source_url"]


@pytest.mark.parametrize("changed_asset", [False, True])
def test_binary_reuse_requires_exact_publisher_asset_not_just_same_commit(tmp_path, changed_asset):
    from types import SimpleNamespace
    from .test_native_release_preparation import fixture
    preparer, source, asset = fixture(tmp_path)
    manager, _, values = service(tmp_path)
    lock, archive, payload = values[1:]
    lock["target"] = {"version": source["version"], "ref": source["revision"]}
    lock["qualification"]["source_authority"] = asset["browser_download_url"]
    lock["qualification"]["evidence"].append("prepared-input-sha256:" + asset["digest"][7:])
    installed = install_scope(tmp_path / "install", manager.scopes, source, lock, archive, payload)
    manager.scopes.activate(installed, expected_revision=0)
    if changed_asset:
        asset["digest"] = "sha256:" + "f" * 64
    manager = OptionalNativeReleases(store=manager.store, scopes=manager.scopes,
        preparer=preparer, architecture="x86_64", resolver=SimpleNamespace(resolve=lambda *a, **kw: source))
    review = manager.review(owner_id="user", operation_id="new-binary-review", component_id=source["component_id"])
    assert manager.prepared(review["review_reference"], owner_id="user") == (None if changed_asset else installed)


def test_same_commit_from_different_download_cannot_be_retained(tmp_path):
    manager, _, values = service(tmp_path)
    review = manager.review(owner_id="user", operation_id="review", component_id=values[0]["component_id"])
    values[1]["qualification"]["source_authority"] = "https://github.com/ggml-org/llama.cpp/archive/" + "f" * 40 + ".tar.gz"
    wrong = manager.scopes.prepare(values[0], values[1])
    with pytest.raises(ValueError, match="exact input"):
        manager.retain_prepared(review["review_reference"], wrong, owner_id="user")
    assert manager.prepared(review["review_reference"], owner_id="user") is None
    assert manager.scopes.selected(values[0]["component_id"]) is None
