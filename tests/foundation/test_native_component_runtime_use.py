from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import uuid

import pytest

from agent_rocko.component_transaction import ComponentExecutionLockBusy, ManagedTreeInstallDriver
from agent_rocko.inference_model_contracts import InferenceResolvedRuntime
from agent_rocko.global_resource_contracts import GlobalResourceRequest, GLOBAL_RESOURCE_SCHEMA_VERSION
from agent_rocko.resource_contracts import AdmissionClass
from agent_rocko.native_component_usage import (
    NativeComponentInUse, claim_native_runtime_use, native_component_mutation_guard,
    release_native_runtime_use, native_runtime_use_guard, release_native_runtime_use_locked,
)
from .test_native_component_release import _installed
from .test_inference_model_fleet import _composition, _manager, _ready_record
from .test_inference_model_contracts import _llama_config


def _use(root, component_id="cli.codex"):
    return dict(claim_id="use-" + uuid.uuid4().hex, component_id=component_id,
                install_root=str(root.resolve()), configuration_sha256="1" * 64,
                runtime_identity_sha256="2" * 64)


def _claim_path(use):
    return (Path(use["install_root"]) / ".component-runtime-use" /
            use["component_id"] / "uses" / (use["claim_id"] + ".json"))


def test_release_refuses_each_live_use_then_succeeds_after_exact_cleanup(tmp_path):
    lock, authority, releaser, target, _source = _installed(tmp_path)
    uses = [_use(releaser.install_root), _use(releaser.install_root)]
    plan = releaser.plan(lock)
    state = authority.observe()
    for use in uses:
        claim_native_runtime_use(use, lambda: "2" * 64)
    for use in uses:
        with pytest.raises(NativeComponentInUse, match="release its model routes"):
            releaser.release(lock, plan, confirmed=True, operation_id="blocked-release")
        assert target.is_dir() and authority.observe() == state
        release_native_runtime_use(use)
    assert releaser.release(lock, plan, confirmed=True, operation_id="clean-release").status == "released"
    assert not target.exists()


def test_component_update_and_rollback_cannot_mutate_an_owned_tree(tmp_path):
    lock, _authority, releaser, target, source = _installed(tmp_path)
    driver = ManagedTreeInstallDriver(driver_key="fixture", install_root=releaser.install_root,
                                     sources={lock.component_id: source})
    receipt = driver.initialize(transaction_id="tx-" + "3" * 32,
                                step={"id": lock.component_id, "category": "component"})
    use = _use(releaser.install_root)
    claim_native_runtime_use(use, lambda: "2" * 64)
    with pytest.raises(NativeComponentInUse):
        driver.prepare(receipt)
    assert (target / "bin/fixture").is_file()
    # Refused preparation did not touch the tree; cleanup remains possible.
    driver.rollback(receipt)
    release_native_runtime_use(use)
    receipt = driver.prepare(receipt)
    with pytest.raises(NativeComponentInUse, match="maintenance is incomplete"):
        claim_native_runtime_use(use, lambda: "2" * 64)
    committed = driver.commit(receipt)
    # Dropping the writer object does not make its uncommitted tree loadable.
    with pytest.raises(NativeComponentInUse, match="maintenance is incomplete"):
        claim_native_runtime_use(use, lambda: "2" * 64)
    assert (target / "bin/fixture").is_file()
    driver = ManagedTreeInstallDriver(driver_key="fixture", install_root=releaser.install_root,
                                     sources={lock.component_id: source})
    driver.rollback(committed)
    driver.cleanup(committed)
    claim_native_runtime_use(use, lambda: "2" * 64)
    release_native_runtime_use(use)


def test_mutation_and_claim_are_exclusive_and_runtime_drift_never_claims(tmp_path):
    use = _use(tmp_path)
    with native_component_mutation_guard(tmp_path, use["component_id"]):
        with pytest.raises(ComponentExecutionLockBusy):
            claim_native_runtime_use(use, lambda: "2" * 64)
    assert not _claim_path(use).exists()
    with pytest.raises(NativeComponentInUse, match="changed before"):
        claim_native_runtime_use(use, lambda: "3" * 64)
    assert not _claim_path(use).exists()
    def identity():
        with pytest.raises(ComponentExecutionLockBusy):
            with native_component_mutation_guard(tmp_path, use["component_id"]):
                pytest.fail("mutation acquired launch's verification fence")
        return "2" * 64
    claim_native_runtime_use(use, identity)
    release_native_runtime_use(use)


def test_mismatched_owner_and_unknown_residue_block_without_deleting(tmp_path):
    use = _use(tmp_path)
    claim_native_runtime_use(use, lambda: "2" * 64)
    path = _claim_path(use)
    original = path.read_bytes()
    with pytest.raises(NativeComponentInUse, match="saved owner"):
        release_native_runtime_use({**use, "configuration_sha256": "4" * 64})
    assert path.read_bytes() == original
    release_native_runtime_use(use)
    path.write_bytes(b"torn or unknown claim")
    with pytest.raises(NativeComponentInUse):
        with native_component_mutation_guard(tmp_path, use["component_id"]):
            pytest.fail("unknown claim was ignored")
    # An unrelated component is not stopped or blocked.
    with native_component_mutation_guard(tmp_path, "cli.grok"):
        pass
    assert path.read_bytes() == b"torn or unknown claim"


def test_controller_exit_does_not_free_runtime_hold(tmp_path):
    use = _use(tmp_path)
    code = ("import json,sys; from agent_rocko.native_component_usage import claim_native_runtime_use; "
            "claim_native_runtime_use(json.loads(sys.argv[1]), lambda: '2'*64)")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    source = str(Path(__file__).resolve().parents[2] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    subprocess.run([sys.executable, "-B", "-c", code, json.dumps(use)], env=env,
                   check=True, timeout=30, capture_output=True)
    with pytest.raises(NativeComponentInUse):
        with native_component_mutation_guard(tmp_path, use["component_id"]):
            pytest.fail("controller exit freed its durable use")
    release_native_runtime_use(use)
    with native_component_mutation_guard(tmp_path, use["component_id"]):
        pass


def _native_fleet(tmp_path):
    composition = list(_composition(tmp_path))
    config = _llama_config()
    root = tmp_path / "native"
    executable = root / "components/inference.llama-cpp.stock/bin/llama-server"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"runtime fixture")
    runtime = InferenceResolvedRuntime(
        component_id="inference.llama-cpp.stock", engine="llama_cpp", runtime_build="stock",
        executable=executable, version_ref="test", runtime_identity_sha256="2" * 64,
        working_directory=executable.parent, native_component_root=root)
    composition[4] = SimpleNamespace(resolve=lambda _configuration: runtime)
    manager = _manager(tmp_path, composition)
    return config, runtime, manager, composition


def test_saved_fleet_use_survives_reconstruction_and_exact_fallback_clears_it(tmp_path):
    config, runtime, manager, composition = _native_fleet(tmp_path)
    record = _ready_record(config)
    manager._save_record(record)
    with manager._lock, manager._process_lock():
        manager._claim_native_runtime_use(record, config, runtime)
    use = manager._get_record(config.instance_id)["native_runtime_use"]
    restarted = _manager(tmp_path, composition)
    with pytest.raises(NativeComponentInUse):
        with native_component_mutation_guard(runtime.native_component_root, runtime.component_id):
            pytest.fail("reconstruction forgot the persisted hold")
    # No owned child or resource binding exists in this fixture; fallback proves
    # that using the real authorities before it clears the saved claim.
    restarted._fallback_stop(config)
    assert not _claim_path(use).exists()
    assert manager._get_record(config.instance_id)["native_runtime_use"] == use


@pytest.mark.parametrize("expired", [False, True])
def test_unconfirmed_launch_keeps_engine_owned_during_fallback(tmp_path, expired):
    from agent_rocko.global_resource_broker import GlobalResourceBrokerConflict
    from agent_rocko.inference_model_fleet import InferenceModelFleetError

    config, runtime, manager, _composition_value = _native_fleet(tmp_path)
    record = _ready_record(config)
    manager._save_record(record)
    with manager._lock, manager._process_lock():
        manager._claim_native_runtime_use(record, config, runtime)
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION, "interrupted-load", config.operation_id,
        "interrupted-worker", "model", manager.resource_owner_instance_id,
        AdmissionClass("batch"), config.resource_request, 100, 100, 200, False)
    receipt = manager.resource_broker.admit(request, now_ns=100).receipt
    assert receipt is not None
    manager.resource_broker.bind_activity(
        receipt, activity_kind="native_process_launch", activity_id="unbound-launch", now_ns=100)
    if expired:
        manager.resource_broker.recover_expired(now_ns=201)
    with pytest.raises((InferenceModelFleetError, GlobalResourceBrokerConflict)):
        manager._fallback_stop(config)
    assert _claim_path(record["native_runtime_use"]).exists()
    assert len(manager.resource_broker.activity_bindings(active_only=True)) == 1
    with pytest.raises(NativeComponentInUse):
        with native_component_mutation_guard(runtime.native_component_root, runtime.component_id):
            pytest.fail("unconfirmed launch allowed engine mutation")


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_load_failure_releases_use_only_after_cleanup_proof(tmp_path, monkeypatch, cleanup_fails):
    config, runtime, manager, _composition_value = _native_fleet(tmp_path)
    model = SimpleNamespace(content_identity_sha256="3" * 64, draft=None)
    monkeypatch.setattr(manager, "_resolved_plan", lambda _config: (
        {"plan_sha256": "a" * 64, "launch_contract_sha256": "c" * 64}, runtime, model))  # Source236: as real plans
    monkeypatch.setattr(manager, "_artifact_references", lambda *args, **kwargs: [])
    monkeypatch.setattr(manager, "_add_artifact_reference", lambda *args, **kwargs: None)
    def start(**kwargs):
        use = manager._get_record(config.instance_id)["native_runtime_use"]
        assert _claim_path(use).exists(), "child start preceded durable use claim"
        raise RuntimeError("simulated start failure")
    def stop(**kwargs):
        if cleanup_fails:
            raise RuntimeError("cleanup unconfirmed")
    monkeypatch.setattr(manager, "_supervisor", lambda *args: SimpleNamespace(start=start, stop=stop))
    with pytest.raises(RuntimeError, match="simulated start failure"):
        manager.load(config, reviewed_plan_sha256="a" * 64, principal_id="operator",
                     idempotency_key="native-use-load", operation_id="native-use-load", confirmed=True)
    record = manager._get_record(config.instance_id)
    assert record["state"] == ("cleanup_incomplete" if cleanup_fails else "start_failed")
    assert _claim_path(record["native_runtime_use"]).exists() is cleanup_fails
    if cleanup_fails:
        manager._fallback_stop(config)
        assert not _claim_path(record["native_runtime_use"]).exists()


def test_native_runtime_cannot_claim_an_unrelated_component_tree(tmp_path):
    _config, runtime, _manager_value, _composition_value = _native_fleet(tmp_path)
    with pytest.raises(ValueError, match="belong to its component"):
        replace(runtime, component_id="inference.llama-cpp.buun")


def test_installer_refuses_before_download_and_public_error_is_actionable(tmp_path):
    from .test_native_component_installation import _archive, _lock, _installer, _request
    from agent_rocko.component_application_services import _application_error
    payload = b"fixture"
    archive = _archive(payload)
    lock = _lock(archive, payload)
    installer, state, broker, downloader, _log = _installer(tmp_path, lock, archive, payload)
    plan = installer.plan(lock)
    use = _use(installer.install_root)
    claim_native_runtime_use(use, lambda: "2" * 64)
    with pytest.raises(NativeComponentInUse) as refused:
        installer.install(lock, plan, _request("busy-install"), confirmed=True,
                          operation_id="busy-install", timeout_seconds=30)
    error = _application_error(refused.value)
    assert error.status == 409 and error.code == "components.busy"
    assert "release its model routes" in str(error)
    assert downloader.calls == 0 and broker.snapshot()["active_count"] == 0
    assert state.observe()["revision"] == 0


def test_cleanup_and_spawn_fence_prevents_late_launch_after_cleanup(tmp_path):
    use = _use(tmp_path)
    claim_native_runtime_use(use, lambda: "2" * 64)
    with native_runtime_use_guard(use, require_present=False):
        with pytest.raises(ComponentExecutionLockBusy):
            with native_runtime_use_guard(use):
                pytest.fail("spawn raced cleanup")
        release_native_runtime_use_locked(use)
    with pytest.raises(NativeComponentInUse, match="regular file"):
        with native_runtime_use_guard(use):
            pytest.fail("a late launch ignored completed cleanup")


@pytest.mark.parametrize("cleanup_before_start", [False, True])
def test_real_owned_child_is_fenced_before_spawn_and_releases_hold_on_stop(tmp_path, monkeypatch, cleanup_before_start):
    from .test_inference_model_worker import _owners, _runtime_and_model, _helper_script, _port
    from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor
    from agent_rocko.native_component_usage import new_native_runtime_use
    config = replace(_llama_config(), port=_port())
    root = tmp_path / "native"
    executable = root / "components" / config.required_component_id / "bin/llama-server"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"qualified runtime fixture")
    runtime, model = _runtime_and_model(tmp_path, config)
    runtime = replace(runtime, executable=executable, working_directory=executable.parent,
                      native_component_root=root)
    use = new_native_runtime_use(runtime, config)
    claim_native_runtime_use(use, lambda: runtime.runtime_identity_sha256)
    if cleanup_before_start:
        release_native_runtime_use(use)
    instance_id, containment, lifecycle, broker = _owners(tmp_path)
    helper = _helper_script(tmp_path)
    original_popen = subprocess.Popen
    children = []
    def launch(argv, **kwargs):
        if "--model" not in argv:
            return original_popen(argv, **kwargs)
        assert _claim_path(use).exists()
        child = original_popen([sys.executable, str(helper), str(config.port), config.served_model_id], **kwargs)
        children.append(child)
        return child
    monkeypatch.setattr(subprocess, "Popen", launch)
    owner = InferenceModelWorkerSupervisor(
        config, runtime=runtime, model=model, cache_root=tmp_path / "cache",
        run_root=tmp_path / "run", log_root=tmp_path / "logs", containment=containment,
        worker_lifecycle=lifecycle, resource_broker=broker, resource_owner_instance_id=instance_id,
        startup_timeout_seconds=10, require_linux=False, native_runtime_use=use)
    try:
        if cleanup_before_start:
            with pytest.raises(NativeComponentInUse, match="regular file"):
                owner.start()
            assert not children
        else:
            assert owner.start()["state"] == "loaded"
            with pytest.raises(NativeComponentInUse):
                with native_component_mutation_guard(root, runtime.component_id):
                    pytest.fail("live native worker was not held")
            assert children[0].poll() is None
    finally:
        owner.stop()
    assert not _claim_path(use).exists()
    assert not containment.active()
    assert broker.snapshot()["active_count"] == 0
    assert all(child.returncode is not None for child in children)


def test_product_shutdown_clears_saved_use_after_supervisor_cleanup(tmp_path, monkeypatch):
    config, runtime, manager, _composition_value = _native_fleet(tmp_path)
    record = _ready_record(config)
    manager._save_record(record)
    with manager._lock, manager._process_lock():
        manager._claim_native_runtime_use(record, config, runtime)
    use = record["native_runtime_use"]
    stopped = []
    manager._supervisors[config.instance_id] = SimpleNamespace(stop=lambda: stopped.append(True))
    monkeypatch.setattr(manager, "list_status", lambda: [{"state": "ready", "instance_id": config.instance_id}])
    monkeypatch.setattr(manager, "_remove_artifact_reference", lambda _configuration: None)
    manager.shutdown()
    assert stopped == [True]
    assert not _claim_path(use).exists()
    assert manager._get_record(config.instance_id)["state"] == "stopped"


def test_failed_release_staging_blocks_start_until_existing_recovery_finishes(tmp_path, monkeypatch):
    from agent_rocko.native_component_release import NativeComponentReleaseRecoveryRequired, NativeComponentReleaser
    from agent_rocko.operation_debug_log import OperationDebugLog
    lock, authority, releaser, target, _source = _installed(tmp_path)
    plan = releaser.plan(lock)
    original_save = releaser._save
    def save(journal, phase):
        if phase == "staged":
            raise OSError("lost writer")
        return original_save(journal, phase)
    monkeypatch.setattr(releaser, "_save", save)
    monkeypatch.setattr(releaser, "_restore", lambda *args: (_ for _ in ()).throw(OSError("interrupted restore")))
    with pytest.raises(NativeComponentReleaseRecoveryRequired):
        releaser.release(lock, plan, confirmed=True, operation_id="interrupted-release")
    use = _use(releaser.install_root)
    with pytest.raises(NativeComponentInUse, match="release needs recovery"):
        claim_native_runtime_use(use, lambda: "2" * 64)
    # Known release ownership does not block an unrelated engine.
    other = _use(releaser.install_root, "cli.grok")
    claim_native_runtime_use(other, lambda: "2" * 64)
    release_native_runtime_use(other)
    recovered = NativeComponentReleaser(state_authority=authority,
        operation_log=OperationDebugLog(tmp_path / "recovery-logs"), install_root=releaser.install_root)
    assert len(recovered.recover(lock)) == 1
    assert target.is_dir()
    claim_native_runtime_use(use, lambda: "2" * 64)
    release_native_runtime_use(use)


def test_committed_install_retry_recovers_writer_without_another_download(tmp_path, monkeypatch):
    from .test_native_component_installation import _archive, _lock, _installer, _request
    from agent_rocko.component_transaction import ComponentRecoveryRequiredError
    from agent_rocko.qualified_native_component import QualifiedNativeArchiveInstallDriver
    payload = b"fixture"
    archive = _archive(payload)
    lock = _lock(archive, payload)
    installer, state, _broker, downloader, _log = _installer(tmp_path, lock, archive, payload)
    cleanup = QualifiedNativeArchiveInstallDriver.cleanup
    def interrupted(*args):
        raise OSError("lost cleanup")
    monkeypatch.setattr(QualifiedNativeArchiveInstallDriver, "cleanup", interrupted)
    with pytest.raises(ComponentRecoveryRequiredError):
        installer.install(lock, installer.plan(lock), _request("first-install"), confirmed=True,
                          operation_id="first-install", timeout_seconds=30)
    assert state.observe()["components"][lock.component_id]["status"] == "installed"
    use = _use(installer.install_root)
    with pytest.raises(NativeComponentInUse, match="maintenance is incomplete"):
        claim_native_runtime_use(use, lambda: "2" * 64)
    # Ordinary no-change retry must supply the recovery driver; no fresh model,
    # archive acquisition, probe or invented journal cleanup is needed.
    monkeypatch.setattr(QualifiedNativeArchiveInstallDriver, "cleanup", cleanup)
    monkeypatch.setattr(installer.acquirer, "acquire", lambda *args, **kw: pytest.fail("recovery downloaded again"))
    result = installer.install(lock, installer.plan(lock), _request("retry-install", 2), confirmed=True,
                               operation_id="retry-install", timeout_seconds=30)
    assert result.status == "no_changes" and downloader.calls == 1
    claim_native_runtime_use(use, lambda: "2" * 64)
    release_native_runtime_use(use)
