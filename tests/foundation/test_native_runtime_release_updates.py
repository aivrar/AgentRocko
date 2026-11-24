"""Current-release dispatch keeps resource and exact-selection authority."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.native_component_installation import NativeComponentInstallationReceipt
from agent_rocko.qualified_native_component import validate_qualified_native_component_lock
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from .test_optional_native_releases import service
from .test_optional_release_scopes import install_scope


@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.parametrize("cpu,ram_gib,slots,build_jobs", [
    (8000, 12, 40, 4), (10800, 40, 256, 5), (64000, 128, 256, 32),
])
def test_current_release_dispatch_uses_bounded_resources_and_exact_selection(
        tmp_path, monkeypatch, prepared, cpu, ram_gib, slots, build_jobs):
    import agent_rocko.native_runtime_update as module
    releases, _, values = service(tmp_path)
    component = values[0]["component_id"]
    review = releases.review(owner_id="user", operation_id="review-one", component_id=component)
    scope_id = install_scope(tmp_path / "fixture-install", releases.scopes, *values)
    if prepared:
        archive = tmp_path / "input.tar.gz"
        archive.write_bytes(values[2])
        releases.scopes.retain_native_artifact(scope_id, archive)
        releases.retain_prepared(review["review_reference"], scope_id, owner_id="user")
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    budget = ResourceVector(cpu, ram_gib * 1024**3, slots, 64 * 1024**2, 64 * 1024**2, {},
        network_receive_bytes_per_second=0 if prepared else 64 * 1024**2)
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", ResourceBudget(budget, zero, zero))
    observed = []
    portable_control = str(tmp_path / "guardian-state/application-source")
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", portable_control)
    import agent_rocko.host_resource_pressure as pressure
    monkeypatch.setattr(pressure, "windows_host_observer_environment", lambda: {
        "AR_WINDOWS_RESOURCE_POWERSHELL": "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"})
    job_id = "runtime-update-" + "a" * 40

    class Runner:
        def __init__(self, *args, **kwargs):
            pass

        def run_admitted(self, receipt, arguments, **kwargs):
            observed.append(receipt.request.requested)
            assert kwargs["environment_overrides"]["AGENT_ROCKO_SOURCE_UPDATE_ROOT"] == portable_control
            assert kwargs["environment_overrides"]["AR_WINDOWS_RESOURCE_POWERSHELL"] == "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
            releases.scopes.activate(scope_id, expected_revision=0)
            lock = validate_qualified_native_component_lock(values[1])
            installed = NativeComponentInstallationReceipt(1, "install-" + "b" * 48,
                component, lock.lock_sha256, job_id, "sha256:" + "c" * 64,
                "no_changes", None, 1, None, None, None, None, None)
            result = {"schema_version": 2, "operation_id": job_id,
                "installation_receipt": installed.as_dict(),
                "selected_release": {"scope_id": scope_id, "component_id": component,
                    "version": values[0]["version"], "revision": values[0]["revision"], "activated": True},
                "components": [{"component_id": component, "update_phase": "updated"}]}
            (tmp_path / (job_id + ".result.json")).write_text(json.dumps(result))
            broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id, operation_id=job_id,
                now_ns=time.time_ns(), reason="fixture process stopped")
            return SimpleNamespace(status="completed")

    monkeypatch.setattr(module, "ResourceGovernedNativeProcessRunner", Runner)
    composition = SimpleNamespace(state_root=tmp_path, log_root=tmp_path / "logs", resource_broker=broker,
        resource_configuration=SimpleNamespace(owner_instance_id="fixture-instance"), containment=None)
    outcome = module.NativeRuntimeUpdate(composition, latest_releases=releases)(job_id,
        {"component_id": component, "reviewed_bundle": releases.bundle(review), "timeout_seconds": 30},
        threading.Event(), tmp_path)
    assert outcome["selected_release"]["scope_id"] == scope_id
    assert broker.active_leases() == ()
    assert len(observed) == 1
    resources = observed[0]
    assert resources.cpu_millicores == (1000 if prepared else build_jobs * 1000)
    assert resources.ram_bytes == (512 if prepared else build_jobs * 1536 + 512) * 1024**2
    assert resources.process_slots == (4 if prepared else build_jobs * 4 + 4)
    assert resources.network_receive_bytes_per_second == (0 if prepared else 32 * 1024**2)


def test_missing_download_capacity_refuses_before_admission_or_worker(tmp_path):
    from agent_rocko.native_runtime_update import NativeRuntimeUpdate
    releases, _, values = service(tmp_path)
    review = releases.review(owner_id="user", operation_id="review-one", component_id=values[0]["component_id"])
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3",
        ResourceBudget(ResourceVector(4000, 8 * 1024**3, 24, 0, 0, {}), zero, zero))
    composition = SimpleNamespace(state_root=tmp_path, log_root=tmp_path / "logs", resource_broker=broker,
        resource_configuration=SimpleNamespace(owner_instance_id="fixture-instance"), containment=None)
    with pytest.raises(RuntimeError, match="network receive"):
        NativeRuntimeUpdate(composition, latest_releases=releases)("runtime-update-" + "a" * 40,
            {"component_id": values[0]["component_id"], "reviewed_bundle": releases.bundle(review), "timeout_seconds": 30},
            threading.Event(), tmp_path)
    assert broker.active_leases() == ()
    assert not list(tmp_path.glob("*.request.json"))


def test_resource_refusal_keeps_reason_in_structured_log_without_starting_worker(tmp_path):
    from agent_rocko.native_runtime_update import NativeRuntimeUpdate
    releases, _, values = service(tmp_path)
    review = releases.review(owner_id="user", operation_id="review-one", component_id=values[0]["component_id"])
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    budget = ResourceVector(0, 1024**3, 4, 64 * 1024**2, 64 * 1024**2, {},
        network_receive_bytes_per_second=64 * 1024**2)
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", ResourceBudget(budget, zero, zero))
    logs = []
    composition = SimpleNamespace(state_root=tmp_path, log_root=tmp_path / "logs", resource_broker=broker,
        resource_configuration=SimpleNamespace(owner_instance_id="fixture-instance"), containment=None,
        operation_log=SimpleNamespace(emit=lambda **fields: logs.append(fields)))
    with pytest.raises(RuntimeError, match="resource admission refused") as failure:
        NativeRuntimeUpdate(composition, latest_releases=releases)("runtime-update-" + "a" * 40,
            {"component_id": values[0]["component_id"], "reviewed_bundle": releases.bundle(review), "timeout_seconds": 30},
            threading.Event(), tmp_path)
    assert len(logs) == 1 and logs[0]["event_type"] == "components.native.resource_refused"
    assert logs[0]["details"]["reason"] in str(failure.value)
    assert broker.active_leases() == () and not list(tmp_path.glob("*.request.json"))
