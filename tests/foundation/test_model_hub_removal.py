from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from threading import RLock
from types import SimpleNamespace

import pytest

from agent_rocko import disk_shrink
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.comfy_model_bindings import ComfyModelBindings
from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory
from agent_rocko.endpoint_configuration_service import EndpointConfigurationManager
from agent_rocko.inference_model_contracts import HuggingFaceSnapshotBinding
from agent_rocko.model_hub import ModelHubDownloadManager
from agent_rocko.model_hub_application_services import build_model_hub_application_service_bindings
from agent_rocko.model_hub_removal import HubModelRemoval
from agent_rocko.on_demand_models import OnDemandModels
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore

from .test_inference_model_fleet import _composition, _configuration, _manager
from .test_model_hub_inventory_paging import store_file


def _context():
    return ApplicationServiceContext("hub-removal-test", ApplicationPrincipal(
        "first-party-ui:owner-" + "a" * 32, "http", ("models:manage",), True, False))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    fleet = _manager(tmp_path, _composition(tmp_path))
    hub = ModelHubDownloadManager(tmp_path / "downloads", artifact_store=ProductArtifactStore(tmp_path / "files"))
    binding = store_file(hub, "Test/Hub", "file.safetensors")
    config = replace(_configuration(18518), model_binding=HuggingFaceSnapshotBinding("Test/Hub", "a" * 40))
    demand = OnDemandModels(tmp_path, fleet=fleet)
    endpoints = EndpointConfigurationManager(tmp_path, SimpleNamespace(list=lambda: []), provider_limits={})
    comfy = ComfyModelBindings(tmp_path / "comfy", hub)
    supervisors = object.__new__(ComfySupervisorDirectory)
    supervisors._lock, supervisors._starting = RLock(), {}
    supervisors.lifecycle = SimpleNamespace(list=lambda **kw: [])
    owner = HubModelRemoval(hub, state_root=tmp_path, fleet=fleet, on_demand=demand, endpoints=endpoints,
                            comfy=comfy, supervisors=supervisors)
    hub.operation_log = OperationDebugLog(tmp_path / "log")
    services = build_application_service_registry(build_model_hub_application_service_bindings(hub, removal=owner))
    def call(action, **payload):
        return services.invoke("models.hub.read" if action == "remove_review" else "models.hub.manage", _context(),
                               {"action": action, "binding": binding, **payload})
    def approved_remove(**payload):
        read = call("remove_review", **{k: v for k, v in payload.items() if k in {"binding", "receipt_id"}})
        if not read.ok:
            return read
        return call("remove", review_sha256=read.result["review_sha256"], **payload)
    return SimpleNamespace(**locals())


@pytest.mark.parametrize("state,job,words", [("ready", 0, "unload"), ("starting", 0, "starting"),
                                             ("ready", 1, "job")])
def test_runtime_or_job_blocks_even_with_reference_consent(setup, monkeypatch, state, job, words):
    s = setup
    monkeypatch.setattr(s.fleet, "list_status", lambda **_: [{"configuration": s.config.as_dict(),
        "instance_id": "runtime-17", "state": state, "active_invocation_count": job}])
    result = s.approved_remove(also_remove_references=True)
    assert result.status == 409 and words in result.error_message and "runtime-17" in result.error_message
    assert s.hub.inventory()["returned"] == 1 and not s.hub.operation_log.tail()


def test_load_before_publication_and_active_download_block(setup, monkeypatch):
    s = setup
    def resolve(configuration):
        assert "is loading" in s.approved_remove().error_message
        raise RuntimeError("test ends before runtime startup")
    monkeypatch.setattr(s.fleet, "_resolved_plan", resolve)
    with pytest.raises(RuntimeError, match="test ends before runtime startup"):
        s.fleet.load(s.config, reviewed_plan_sha256="a"*64, operation_id="load", principal_id="owner",
                     idempotency_key="load-test", confirmed=True)
    assert not s.fleet._loading_models
    path = s.hub.resolve_downloaded_file(s.binding)
    s.hub._downloads["hub-in-flight"] = {"status": "downloading", "destination": path, "filename": path.name}
    result = s.approved_remove()
    assert result.status == 409 and "Stop download hub-in-flight" in result.error_message and path.exists()


def save_refs(s):
    actor = _context().principal.principal_id
    s.fleet.save_load_preset(s.config, principal_id=actor, name="Large setup", confirmed=True)
    recipe = {"backend": "local", "configuration": s.config.as_dict(), "idle_seconds": 0}
    s.monkeypatch.setattr(s.fleet, "plan_load", lambda _: {"plan_sha256": "a"*64})
    plan = s.demand.plan("Use when needed", recipe)
    s.demand.save(principal=actor, name=plan["name"], recipe=recipe, reviewed_sha256=plan["reviewed_sha256"],
                  expected_revision=0, command_id="save-demand", confirmed=True)
    s.comfy.bind("checkpoints", s.binding, dry_run=False)
    route = dict(route_ref="endpoint:local", provider_id="test", endpoint="http://localhost:18518/v1",
                 model=s.config.served_model_id, privacy="local_only", context_tokens=4096)
    s.endpoints.store.replace([route], expected_revision=0, command_id="save-route", actor_id=actor)


def test_named_references_review_cascade_and_log(setup, monkeypatch):
    s = setup
    save_refs(s)
    info = s.hub.resolve_downloaded_file(s.binding).stat()
    disk_bytes = info.st_blocks * 512 if hasattr(info, "st_blocks") else info.st_size
    review = s.call("remove_review").result
    assert {row["kind"] for row in review["references"]} == {"local setup", "on-demand setup", "Comfy binding"}
    assert "Endpoint endpoint:local may use this model: check." in review["advisories"]
    refused = s.approved_remove()
    assert refused.status == 409
    for name in ("Large setup", "Use when needed", "Comfy binding"):
        assert name in refused.error_message
    assert s.call("remove", also_remove_references=True, review_sha256="stale").status == 409
    monkeypatch.setattr(disk_shrink, "delete_note", lambda disk, **kw: {"disk": disk, "words": "Give space back"})
    result = s.call("remove", also_remove_references=True, review_sha256=review["review_sha256"])
    assert result.ok and result.result["status"] == "removed", result.as_dict()
    assert result.result["model_disk_freed_bytes"] == disk_bytes and result.result["give_back"]["disk"] == "models"
    assert not s.hub.inventory()["models"] and not s.comfy.inventory()["bindings"]
    assert not s.demand.snapshot()["setups"] and not s.fleet.saved_load_preset_owners() and s.endpoints.store.snapshot()["routes"][0]["route_ref"] == "endpoint:local"
    (row,) = s.hub.operation_log.tail()
    assert row["event_type"] == "model.hub.removal"
    details = row["details"]
    assert details["actor"] == _context().principal.principal_id and details["model"]["binding"] == s.binding
    assert details["freed_bytes"] == 1 and details["references_removed"] == thaw_json_value(review["references"])


@pytest.mark.parametrize("field,kind", [("primary_local_setup", "primary local setup"),
                                       ("primary_route_ref", "primary endpoint selection")])
def test_primary_selection_is_cleared_with_its_local_dependency(setup, field, kind):
    s = setup
    save_refs(s)
    original = s.endpoints.harness_settings.snapshot()
    selected = s.config.as_dict() if field == "primary_local_setup" else "endpoint:local"
    s.endpoints.harness_settings.save({**original["settings"], field: selected}, expected_revision=0,
                                      command_id="primary", actor_id=_context().principal.principal_id)
    review = s.call("remove_review").result
    assert (kind in {r["kind"] for r in review["references"]}) == (field == "primary_local_setup")
    result = s.call("remove", also_remove_references=True, review_sha256=review["review_sha256"])
    assert result.ok and result.result["status"] == "removed", result.as_dict()
    assert s.endpoints.harness_settings.snapshot()["settings"] == {**original["settings"], field: None if field == "primary_local_setup" else selected}


def test_comfy_start_blocks_link_removal_and_grants_cannot_bypass_card(setup):
    s = setup
    s.comfy.bind("checkpoints", s.binding, dry_run=False)
    s.supervisors._starting["test"] = True
    result = s.approved_remove(also_remove_references=True)
    assert result.status == 409 and "Stop Comfy" in result.error_message
    from .test_disk_shrink import _model
    context = replace(_model(grant=True), principal=ApplicationPrincipal.internal("capsule/rocko", ("models:manage",)))
    refused = s.services.invoke("models.hub.manage", context, {"action": "remove", "binding": s.binding})
    assert refused.status == 403 and "card" in refused.error_message


def test_partial_failure_leaves_hub_file_and_reports_remaining_owners(setup, monkeypatch):
    s = setup
    s.fleet.save_load_preset(s.config, principal_id=_context().principal.principal_id, name="Preset", confirmed=True)
    s.comfy.bind("checkpoints", s.binding, dry_run=False)
    def fail(*args, **kwargs):
        raise OSError("locked")
    monkeypatch.setattr(s.supervisors, "remove_model_binding", fail)
    result = s.approved_remove(also_remove_references=True).result
    assert result["status"] == "incomplete" and result["model_file_present"] and result["receipt_present"]
    assert [r["name"] for r in result["references_removed"]] == ["Preset"]
    assert [r["kind"] for r in result["references_remaining"]] == ["Comfy binding"]
    assert s.hub.inventory()["returned"] == 1 and s.comfy.inventory()["bindings"][0]["present"]
    (row,) = s.hub.operation_log.tail()
    assert row["outcome"] == "incomplete"


def test_failed_final_receipt_cleanup_describes_the_deleted_file(setup, monkeypatch):
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    receipt = path.with_name(path.name + ".agent-rocko-model.json")
    unlink = Path.unlink
    def locked_receipt(candidate, **kwargs):
        if candidate.resolve() == receipt:
            raise PermissionError("receipt is locked")
        return unlink(candidate, **kwargs)
    monkeypatch.setattr(Path, "unlink", locked_receipt)
    result = s.approved_remove().result
    assert result["status"] == "incomplete" and not result["model_file_present"] and result["receipt_present"]
    assert json.loads(receipt.read_text())["removal_pending"] is True
    assert result["freed_bytes"] == 1
    assert s.hub.inventory()["pending_removals"][0]["status"] == "removal being finished"
    monkeypatch.setattr(Path, "unlink", unlink)
    assert not s.hub.inventory()["models"] and not receipt.exists()


def test_direct_receipts_share_one_owned_artifact_until_last_release(setup, monkeypatch):
    s = setup
    data = b"GGUF-data"
    sha = hashlib.sha256(data).hexdigest()
    for identifier in ("a"*64, "b"*64):
        dest = s.hub.model_root / "direct" / identifier / "transfer.bin"
        dest.parent.mkdir(parents=True)
        dest.write_bytes(data)
        entry = dict(destination=dest, status="downloading", kind="gguf", repository_id=None, revision=None,
                     filename="url.gguf", source_kind="direct_url", source_origin="https://example.org",
                     bytes_downloaded=len(data), maximum_bytes=len(data), sha256=sha)
        entry["binding"] = s.hub._import_direct(entry, entry)
        s.hub._write_file_receipt(entry)
        dest.unlink()
    hold = ProductArtifactReference("job/active", entry["binding"]["artifact_id"], "job", "job-37", "using-model", 1, None)
    s.hub.artifact_store.add_reference(hold)
    blocked = s.approved_remove(binding=entry["binding"], receipt_id="a"*64, also_remove_references=True)
    assert blocked.status == 409 and "job-37" in blocked.error_message and "Stop the job" in blocked.error_message
    s.hub.artifact_store.remove_reference(hold.reference_id, expected_artifact_id=hold.artifact_id)
    first = s.approved_remove(binding=entry["binding"], receipt_id="a"*64)
    assert first.ok and first.result["freed_bytes"] == 0
    store = s.hub.artifact_store
    delete = store.delete
    def concurrent_hold(artifact_id, **kwargs):
        store.add_reference(hold)
        return delete(artifact_id, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(store, "delete", concurrent_hold)
        partial = s.approved_remove(binding=entry["binding"], receipt_id="b"*64).result
    assert partial["status"] == "incomplete" and partial["receipt_present"] and partial["artifact_manifest_present"]
    assert partial["model_file_present"] and partial["freed_bytes"] == 0
    assert store.get_reference("model-hub/" + sha) and store.get_reference(hold.reference_id)
    store.remove_reference(hold.reference_id, expected_artifact_id=hold.artifact_id)
    last = s.approved_remove(binding=entry["binding"], receipt_id="b"*64)
    assert last.ok and last.result["freed_bytes"] == len(data), last.as_dict()
    assert s.hub.artifact_store.get(entry["binding"]["artifact_id"]) is None


def test_review_is_required_and_cannot_include_later_references(setup):
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    review = s.call("remove_review").result
    s.fleet.save_load_preset(s.config, principal_id=_context().principal.principal_id,
                             name="Added after review", confirmed=True)
    for args in ({}, {"review_sha256": review["review_sha256"]}):
        refused = s.call("remove", also_remove_references=True, **args)
        assert refused.status == 409 and "review removal again" in refused.error_message.lower()
        assert path.exists() and s.fleet.saved_load_preset_owners()


@pytest.mark.parametrize("replacement", [b"y", b"more bytes", None])
def test_changed_payload_or_file_identity_refuses(setup, replacement):
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    review = s.call("remove_review").result
    path.rename(path.with_suffix(".original"))
    path.write_bytes(b"x" if replacement is None else replacement)
    result = s.call("remove", review_sha256=review["review_sha256"])
    assert result.status == 409 and "review removal again" in result.error_message.lower()
    assert path.read_bytes() == (replacement or b"x")


def test_path_substitution_after_open_preserves_both_files(setup, monkeypatch):
    from agent_rocko import model_hub_removal_storage as storage
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    moved = path.with_suffix(".original")
    change = storage._receipt_change
    def swap(hub, receipt, old, new):
        change(hub, receipt, old, new)
        if new and new.get("removal_pending"):
            path.rename(moved)
            path.write_bytes(b"z")
    monkeypatch.setattr(storage, "_receipt_change", swap)
    result = s.approved_remove().result
    assert result["status"] == "incomplete" and not result["freed_bytes"]
    assert path.read_bytes() == b"z" and moved.read_bytes() == b"x"


def test_final_handle_path_controls_containment(setup, monkeypatch):
    from agent_rocko import model_removal_files as handles
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    review = s.call("remove_review").result
    handle_path = handles._handle_path
    monkeypatch.setattr(handles, "_handle_path", lambda fd:
                        s.tmp_path / "outside" if handle_path(fd) == path else handle_path(fd))
    result = s.call("remove", review_sha256=review["review_sha256"])
    assert result.status == 409 and "not the downloaded one" in result.error_message and path.exists()


@pytest.mark.parametrize("different", [b"different size", b"x", None])
def test_replaced_or_missing_comfy_target_is_never_unlinked(setup, different):
    s = setup
    s.comfy.bind("checkpoints", s.binding, dry_run=False)
    row = s.comfy.inventory()["bindings"][0]
    target = s.comfy._target(row["category"], row["source"], entry=row)[2]
    target.unlink()
    if different:
        target.write_bytes(different)
    result = s.approved_remove(also_remove_references=True)
    assert result.status == 409 and row["name"] in result.error_message
    assert s.comfy.inventory()["bindings"] and s.hub.resolve_downloaded_file(s.binding).is_file()
    assert target.read_bytes() == different if different else not target.exists()


def test_comfy_target_replaced_during_unbind_is_kept(setup, monkeypatch):
    s = setup
    s.comfy.bind("checkpoints", s.binding, dry_run=False)
    row = s.comfy.inventory()["bindings"][0]
    target = s.comfy._target(row["category"], row["source"], entry=row)[2]
    remove = s.supervisors.remove_model_binding
    def swap(*args, **kwargs):
        target.unlink()
        target.write_bytes(b"other")
        return remove(*args, **kwargs)
    monkeypatch.setattr(s.supervisors, "remove_model_binding", swap)
    result = s.approved_remove(also_remove_references=True).result
    assert result["status"] == "incomplete" and row["name"] in result["error"]
    assert target.read_bytes() == b"other" and s.hub.inventory()["returned"] == 1


def shard_set(s):
    return [store_file(s.hub, "Test/Split", f"mix-{i:05d}-of-00002.gguf") for i in (1, 2)]


def test_shard_two_reviews_first_shard_users_and_removes_complete_set(setup, monkeypatch):
    s = setup
    first, second = shard_set(s)
    config = {**s.config.as_dict(), "model_binding": first}
    monkeypatch.setattr(s.fleet, "saved_load_preset_owners", lambda: ["user"])
    monkeypatch.setattr(s.fleet, "load_presets", lambda **_: {"presets": [{"name": "Shard one setup",
                        "configuration": config, "configuration_sha256": "1"*64}]})
    held = s.approved_remove(binding=second)
    assert held.status == 409 and "Shard one setup" in held.error_message
    monkeypatch.setattr(s.fleet, "saved_load_preset_owners", lambda: [])
    with monkeypatch.context() as patch:
        patch.setattr(s.fleet, "list_status", lambda **_: [{"configuration": config, "instance_id": "Shard one",
                      "state": "ready", "active_invocation_count": 0}])
        held = s.approved_remove(binding=second, also_remove_references=True)
        assert held.status == 409 and "Runtime Shard one" in held.error_message
    review = s.call("remove_review", binding=second).result
    assert [f["filename"] for f in review["files"]] == [first["filename"], second["filename"]]
    assert review["model"]["size_bytes"] == 2
    result = s.call("remove", binding=second, review_sha256=review["review_sha256"]).result
    assert result["status"] == "removed" and result["freed_bytes"] == 2, result
    assert not s.hub.inventory(repository_id="Test/Split")["models"]
    assert len(s.hub.operation_log.tail()) == 1


def test_shard_set_with_unproven_member_refuses(setup):
    s = setup
    first = store_file(s.hub, "Test/Split", "mix-00001-of-00002.gguf")
    result = s.call("remove_review", binding=first)
    assert result.status == 409 and "mix-00002" in result.error_message
    assert s.hub.resolve_downloaded_file(first).exists()


def test_interrupted_staging_restores_entire_set(setup, monkeypatch):
    s = setup
    first, second = shard_set(s)
    rename = os.rename
    def stop_before_second(src, dst):
        if Path(src).name == second["filename"]:
            raise PermissionError("staging interrupted")
        return rename(src, dst)
    monkeypatch.setattr(os, "rename", stop_before_second)
    result = s.approved_remove(binding=first).result
    assert result["status"] == "incomplete" and result["freed_bytes"] == 0, result
    assert all(s.hub.resolve_downloaded_file(binding).exists() for binding in (first, second))
    assert s.hub.inventory(repository_id="Test/Split")["returned"] == 2


@pytest.mark.parametrize("late", ["link", "job", "download"])
def test_rechecks_hardlinks_and_jobs_at_deletion(setup, monkeypatch, late):
    from agent_rocko import model_hub_removal_storage as storage
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    change = storage._receipt_change
    def inject(hub, receipt, old, new):
        change(hub, receipt, old, new)
        if new and new.get("removal_pending"):
            if late == "link":
                os.link(path, s.tmp_path / "late-link")
            elif late == "download":
                s.hub._downloads["late-download"] = {"status": "downloading", "destination": path, "filename": path.name}
            else:
                monkeypatch.setattr(s.fleet, "list_status", lambda **_: [{"configuration": s.config.as_dict(),
                    "instance_id": "late-job", "state": "ready", "active_invocation_count": 1}])
    monkeypatch.setattr(storage, "_receipt_change", inject)
    result = s.approved_remove().result
    assert result["status"] == "incomplete" and result["freed_bytes"] == 0
    assert {"link": "hard link", "job": "late-job", "download": "late-download"}[late] in result["error"] and path.exists()


def test_omni_publication_cannot_link_after_hub_removal(setup, monkeypatch):
    from agent_rocko.omni_model_assets import OmniModelAssets
    from agent_rocko.model_hub import ModelHubError
    s = setup
    omni = OmniModelAssets(s.tmp_path / "omni", s.hub)
    owner_lock = omni._lock
    class FinishRemovalBeforePublication:
        def __enter__(self):
            result = s.approved_remove().result
            assert result["status"] == "removed"
            return owner_lock.__enter__()

        def __exit__(self, *args):
            return owner_lock.__exit__(*args)

    monkeypatch.setattr(omni, "_lock", FinishRemovalBeforePublication())
    with pytest.raises(ModelHubError):
        omni.register("audio_lab", "vae", "late", [s.binding], dry_run=False)
    assert not omni.models.exists()


def test_direct_committed_orphan_is_only_reported_by_hub(setup, monkeypatch):
    from agent_rocko.model_removal_files import VerifiedModelFile
    s = setup
    dest = s.hub.model_root / "direct" / ("d"*64) / "transfer.bin"
    data = b"GGUF-direct"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(data)
    entry = dict(destination=dest, status="downloading", kind="gguf", repository_id=None, revision=None,
                 filename="url.gguf", source_kind="direct_url", source_origin="https://example.org",
                 bytes_downloaded=len(data), maximum_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    entry["binding"] = s.hub._import_direct(entry, entry)
    s.hub._write_file_receipt(entry)
    dest.unlink()
    with monkeypatch.context() as patch:
        def locked(*args, **kwargs):
            raise PermissionError("locked")
        patch.setattr(VerifiedModelFile, "unlink", locked)
        result = s.approved_remove(binding=entry["binding"], receipt_id="d"*64).result
        assert result["status"] == "incomplete" and not result["artifact_manifest_present"]
        orphan = result["artifact_leftover"]
        path = Path(orphan["path"])
        assert path.read_bytes() == data and orphan["size_bytes"] == len(data) and not result["freed_bytes"]
        pending = s.hub.inventory()["pending_removals"][0]
        assert pending["error"] and pending["artifact_leftover"] == orphan
    retained = path.with_name("original-for-retry")
    path.rename(retained)
    path.write_bytes(b"z" * len(data))
    assert s.hub.inventory()["pending_removals"][0]["error"] and path.read_bytes() == b"z" * len(data)
    path.unlink()
    retained.rename(path)
    assert s.hub.inventory()["pending_removals"][0]["status"] == "removal being finished"
    assert path.read_bytes() == data
    with monkeypatch.context() as patch:
        patch.setattr(VerifiedModelFile, "verify_content", lambda *_: pytest.fail("inventory hashed a blob"))
        receipt = dest.with_name(dest.name + ".agent-rocko-model.json")
        raw = json.loads(receipt.read_bytes())
        del raw["removal_file_identity"]  # Legacy tombstone, identical restored bytes.
        receipt.write_text(json.dumps(raw))
        refused = s.call("remove_review", binding=entry["binding"], receipt_id="d"*64)
        assert str(path) in refused.error_message and path.read_bytes() == data
        assert s.hub.inventory()["pending_removals"][0]["artifact_leftover"] == orphan
    path.unlink()  # Simulate completion by the artifact owner.
    s.hub.inventory()
    assert not receipt.exists()


@pytest.mark.parametrize("redownload", [False, True])
def test_interrupted_shards_wait_for_a_fresh_review(setup, monkeypatch, redownload):
    from agent_rocko.model_removal_files import VerifiedModelFile
    s = setup
    first, second = shard_set(s)
    unlink = VerifiedModelFile.unlink
    def stop_at_second(file, path, **kwargs):
        if path.name == second["filename"]:
            raise PermissionError("simulated interrupted cleanup")
        return unlink(file, path, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(VerifiedModelFile, "unlink", stop_at_second)
        result = s.approved_remove(binding=second).result
        assert result["status"] == "incomplete" and result["freed_bytes"] == 1
        assert list(result["files_remaining"]) == [second["filename"]]
    if redownload:
        store_file(s.hub, "Test/Split", first["filename"])
    with monkeypatch.context() as patch:
        patch.setattr(VerifiedModelFile, "verify_content", lambda *_: pytest.fail("inventory hashed a shard"))
        patch.setattr(VerifiedModelFile, "unlink", lambda *_: pytest.fail("inventory unlinked a shard"))
        progress = s.hub.inventory(repository_id="Test/Split")
    expected = [first["filename"], second["filename"]] if redownload else [second["filename"]]
    assert sorted(f["filename"] for f in progress["models"]) == expected
    review = s.call("remove_review", binding=second).result
    assert [f["filename"] for f in review["files"]] == expected
    assert s.hub.resolve_downloaded_file(second).read_bytes() == b"x"
    assert s.call("remove", binding=second, review_sha256=review["review_sha256"]).result["status"] == "removed"
    assert not list(s.hub.model_root.rglob(".ar-removing-*"))
    assert "pending_removals" not in s.hub.inventory()


def test_address_only_endpoint_is_advisory_and_does_not_block(setup, monkeypatch):
    s = setup
    actor = _context().principal.principal_id
    route = dict(route_ref="endpoint:independent", provider_id="test", endpoint="http://localhost:18518/v1",
                 model=s.config.served_model_id, privacy="local_only", context_tokens=4096)
    s.endpoints.store.replace([route], expected_revision=0, command_id="independent-route", actor_id=actor)
    monkeypatch.setattr(s.fleet, "list_status", lambda **_: [{"configuration": s.config.as_dict(),
        "instance_id": "stopped", "state": "stopped", "active_invocation_count": 0}])
    review = s.call("remove_review").result
    assert review["advisories"] and not review["references"] and not review["blockers"]
    assert s.call("remove", review_sha256=review["review_sha256"]).result["status"] == "removed"
    assert s.endpoints.store.snapshot()["routes"][0]["route_ref"] == route["route_ref"]


@pytest.mark.parametrize("refresh", [True, False])
def test_pending_present_requires_new_review_even_if_the_same_file_returned(setup, monkeypatch, refresh):
    from agent_rocko.model_removal_files import VerifiedModelFile
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    receipt = path.with_name(path.name + ".agent-rocko-model.json")
    old = s.call("remove_review").result["review_sha256"]
    receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "removal_pending": True}))
    with monkeypatch.context() as patch:
        patch.setattr(VerifiedModelFile, "verify_content", lambda *_: pytest.fail("recovery or stale request hashed"))
        if refresh:
            assert s.hub.inventory()["returned"] == 1
        assert s.call("remove", review_sha256=old).status == 409
    assert path.read_bytes() == b"x" and not json.loads(receipt.read_bytes()).get("removal_pending")
    assert s.approved_remove().result["status"] == "removed"


def test_recovery_restores_receipt_when_payload_returns_during_receipt_cleanup(setup, monkeypatch):
    from agent_rocko import model_hub_removal_storage as storage
    s = setup
    path = s.hub.resolve_downloaded_file(s.binding)
    receipt = path.with_name(path.name + storage.SUFFIX)
    receipt.write_text(json.dumps({**json.loads(receipt.read_bytes()), "removal_pending": True}))
    path.unlink()
    change = storage._receipt_change
    def publish(hub, sidecar, expected, body):
        if body is None:
            path.write_bytes(b"x")
        change(hub, sidecar, expected, body)
    monkeypatch.setattr(storage, "_receipt_change", publish)
    inventory = s.hub.inventory()
    assert inventory["returned"] == 1 and not json.loads(receipt.read_bytes()).get("removal_pending")
    assert s.hub.resolve_downloaded_file(s.binding).read_bytes() == b"x"


@pytest.mark.parametrize("busy", ["job", "loaded runtime"])
def test_busy_advisory_endpoint_blocks_with_its_name(setup, monkeypatch, busy):
    s = setup
    save_refs(s)
    s.endpoints.loaded_pool = SimpleNamespace(route_statuses=lambda: [
        {"route_ref": "endpoint:local", "active_invocation_count": int(busy == "job")}])
    if busy == "loaded runtime":
        config = {**s.config.as_dict(), "model_binding": {"kind": "product_artifact", "artifact_id": "sha256:"+"b"*64}}
        monkeypatch.setattr(s.fleet, "list_status", lambda **_: [{"configuration": config, "instance_id": "other",
                            "state": "ready", "active_invocation_count": 0}])
    result = s.approved_remove(also_remove_references=True)
    assert result.status == 409 and "endpoint:local" in result.error_message
    assert s.fleet.saved_load_preset_owners() and s.endpoints.store.snapshot()["routes"]
    assert s.hub.resolve_downloaded_file(s.binding).is_file()


@pytest.mark.parametrize("refusal", ["stale", "job", "download", "saved setup"])
def test_cheap_refusals_do_not_hash(setup, monkeypatch, refusal):
    from agent_rocko.model_removal_files import VerifiedModelFile
    s = setup
    if refusal == "job":
        monkeypatch.setattr(s.fleet, "list_status", lambda **_: [{"configuration": s.config.as_dict(),
            "instance_id": "runtime", "state": "ready", "active_invocation_count": 1}])
    elif refusal == "saved setup":
        s.fleet.save_load_preset(s.config, principal_id=_context().principal.principal_id, name="Saved", confirmed=True)
    review = s.call("remove_review").result
    if refusal == "download":
        path = s.hub.resolve_downloaded_file(s.binding)
        s.hub._downloads["running"] = {"status": "downloading", "destination": path, "filename": path.name}
    monkeypatch.setattr(VerifiedModelFile, "verify_content", lambda *_: pytest.fail("hashed before refusal"))
    result = s.call("remove", review_sha256="stale" if refusal == "stale" else review["review_sha256"])
    assert result.status == 409


@pytest.mark.parametrize("change", ["reference", "link", "none"])
def test_unlocked_hash_then_locked_revalidation(setup, monkeypatch, change):
    from concurrent.futures import ThreadPoolExecutor
    from agent_rocko.model_removal_files import VerifiedModelFile
    s = setup
    verify = VerifiedModelFile.verify_content
    calls = []
    def hash_file(file):
        def inspect():
            for lock in (s.fleet._lock, s.hub._submit_lock, s.hub._lock):
                assert lock.acquire(blocking=False), "owner lock held during payload hash"
                lock.release()
        with ThreadPoolExecutor(1) as worker:
            worker.submit(inspect).result()
        verify(file)
        calls.append(file.path)
        if change == "link":
            os.link(file.path, s.tmp_path / "late-link")
        elif change == "reference":
            s.fleet.save_load_preset(s.config, principal_id=_context().principal.principal_id, name="Late", confirmed=True)
    monkeypatch.setattr(VerifiedModelFile, "verify_content", hash_file)
    result = s.approved_remove(also_remove_references=True)
    assert len(calls) == 1
    if change == "none":
        assert result.result["status"] == "removed"
    else:
        assert result.status == 409 and calls[0].exists()
        if change == "reference":
            assert s.fleet.saved_load_preset_owners()


@pytest.mark.parametrize("level", ["ask", "read_only"])
def test_removal_effect_card_and_old_catalog(tmp_path, level):
    from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
    from agent_rocko.task_execution_authorization import _lifting_switch
    from .test_parity1_page_actions import _registry, environment, _executor, approval
    calls = []
    payload = {"action": "remove", "binding": {"kind": "product_artifact", "artifact_id": "sha256:"+"a"*64},
               "receipt_id": "b"*64, "also_remove_references": True, "review_sha256": "c"*64}
    tool_id = "application.models.hub.remove"
    old = _registry("models.hub.manage", [], discovery=131)
    assert tool_id not in old._entries
    with pytest.raises(ValueError):
        old._entries["application.models.hub.manage"].validate_arguments({"payload": payload})
    registry = _registry("models.hub.manage", calls, discovery=132)
    with pytest.raises(ValueError, match="review_sha256"):
        registry._entries[tool_id].validate_arguments({"payload": {k: v for k, v in payload.items()
                                                                   if k != "review_sha256"}})
    tool = registry._entries[tool_id].definition
    assert tool.approval_required and _lifting_switch(tool_id, payload) is None
    assert len(tool.description) <= 4096
    env = environment(tmp_path)
    executor = _executor(env, registry)
    call = env.invocation("hub-remove", tool_id=tool_id, tool_version=tool.version, arguments={"payload": payload})
    if level == "read_only":
        executor.task_approval_authority = SimpleNamespace(level_refusal=lambda invocation: "Rocko is on Read only.")
        with pytest.raises(MediatedToolExecutionError) as error:
            executor.execute(call, env.binding)
        assert error.value.receipt.approval_id is None and "Read only" in error.value.failure_detail and calls == []
    else:
        with pytest.raises(MediatedToolApprovalRequired):
            executor.execute(call, env.binding)
        assert calls == []
        executor.approve(call, env.binding, approval(env, call))
        executor.execute(call, env.binding)
        assert calls[0]["payload"] == payload
