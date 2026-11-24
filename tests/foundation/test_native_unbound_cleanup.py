"""An untracked native child must not make its resource reservation disappear."""
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from agent_rocko import resource_governed_native_process as native
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from tests.foundation.test_resource_governed_native_process import _broker, _request


@pytest.mark.parametrize("entry", ["run", "admitted", "borrowed"])
@pytest.mark.parametrize("cleanup_confirmed", [True, False])
def test_unbound_native_child_must_be_reaped_before_capacity_release(
    tmp_path, monkeypatch, entry, cleanup_confirmed,
):
    broker = _broker(tmp_path)
    request = _request("unbound-" + entry)
    receipt = None if entry == "run" else broker.admit(request, now_ns=time.time_ns()).receipt
    phase = broker.acquire_model_load(receipt, now_ns=time.time_ns()) if entry == "borrowed" else None
    operations = []

    class Child:
        pid = 424242
        returncode = None

        def poll(self):
            return self.returncode

        def wait(self, timeout):
            operations.append("wait")
            if not cleanup_confirmed:
                raise subprocess.TimeoutExpired("fake-native", timeout)
            self.returncode = -9
            return self.returncode

    child = Child()
    monkeypatch.setattr(native.subprocess, "Popen", lambda *a, **k: child)
    monkeypatch.setattr(native, "_terminate_process_tree", lambda process: operations.append("kill-requested"))
    def no_identity(*args, **kwargs):
        raise RuntimeError("identity observation failed")
    monkeypatch.setattr(native, "observe_process_identity", no_identity)
    runner = native.ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    options = dict(cwd=tmp_path, timeout_seconds=5)
    with pytest.raises(RuntimeError):
        if entry == "run":
            runner.run(request, [sys.executable, "-c", "pass"], **options)
        elif entry == "admitted":
            runner.run_admitted(receipt, [sys.executable, "-c", "pass"], **options)
        else:
            runner.run_borrowed(receipt, [sys.executable, "-c", "pass"], execution_id="borrowed", **options)
    assert operations == ["kill-requested", "wait"]
    view = broker.request_lease_view(request)
    receipt = view.receipt
    assert not broker.process_bindings(active_only=True, lease_id=receipt.lease_id)
    active = [row for row in broker.activity_bindings(active_only=True) if row.lease_id == receipt.lease_id]
    if cleanup_confirmed:
        assert not active
        assert view.status == ("active" if entry == "borrowed" else "released")
        if phase:
            broker.release_model_load(receipt, phase)
            broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                           owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
                           now_ns=time.time_ns(), reason="test_child_reaped")
    else:
        assert len(active) == 1 and active[0].activity_kind == "native_process_launch"
        assert view.status == "active"
        if phase:
            with pytest.raises(GlobalResourceLeaseRejected, match="native launch cleanup"):
                broker.release_model_load(receipt, phase)
            assert broker.model_load_phase(receipt) == phase
        with pytest.raises(GlobalResourceLeaseRejected):
            broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                           owner_instance_id=request.owner_instance_id, operation_id=request.operation_id,
                           now_ns=time.time_ns(), reason="caller_attempted_cleanup")
        broker.recover_expired(now_ns=receipt.expires_at_ns+1)
        assert broker.lease_view(receipt.lease_id).status == "cleanup_required"
        assert broker.snapshot()["active_count"] == 1


def test_posix_native_escalation_waits_after_kill(monkeypatch):
    operations = []
    monkeypatch.setattr(native, "signal", SimpleNamespace(SIGTERM=15, SIGKILL=9))
    class Child:
        pid = 424242

        def poll(self):
            return None

        def wait(self, timeout):
            operations.append(("wait", timeout))
            if timeout == 3:
                raise subprocess.TimeoutExpired("fake-native", timeout)
            return -9

    monkeypatch.setattr(native, "os", SimpleNamespace(name="posix", killpg=lambda pid, sig: operations.append(("signal", sig))))
    native._terminate_process_tree(Child())
    assert operations == [("signal", native.signal.SIGTERM), ("wait", 3),
                          ("signal", native.signal.SIGKILL), ("wait", 5)]


def test_failed_popen_clears_launch_guard_without_claiming_a_child(tmp_path, monkeypatch):
    broker = _broker(tmp_path)
    def failed_launch(*args, **kwargs):
        raise OSError("launch refused")
    monkeypatch.setattr(native.subprocess, "Popen", failed_launch)
    runner = native.ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    with pytest.raises(OSError, match="launch refused"):
        runner.run(_request("no-child"), [sys.executable, "-c", "pass"], cwd=tmp_path, timeout_seconds=5)
    assert broker.snapshot()["active_count"] == 0
    assert not broker.activity_bindings(active_only=True)
    assert not broker.process_bindings()


@pytest.mark.parametrize("guard_stopped", [True, False])
def test_launch_guard_preserves_request_recovery_boundary(tmp_path, monkeypatch, guard_stopped):
    from agent_rocko import global_resource_broker as global_broker
    broker = _broker(tmp_path)
    receipt = broker.admit(_request("request-recovery"), now_ns=time.time_ns()).receipt
    broker.bind_activity(receipt, activity_kind="provider_request", activity_id="owner",
                         local_owner=True, now_ns=time.time_ns())
    broker.bind_activity(receipt, activity_kind="native_process_launch", activity_id="child-launch",
                         now_ns=time.time_ns())
    if guard_stopped:
        broker.confirm_activity_stopped(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id, operation_id=receipt.request.operation_id,
            activity_kind="native_process_launch", activity_id="child-launch", now_ns=time.time_ns(),
            reason="child_reaped")
    monkeypatch.setattr(global_broker, "observe_process_identity",
                        lambda *a, **k: SimpleNamespace(state="absent", process_start_token=None))
    assert broker.recover_stopped_local_requests(receipt, now_ns=time.time_ns()) is guard_stopped
    assert broker.snapshot()["active_count"] == (0 if guard_stopped else 1)


def test_native_launch_binding_roundtrips_against_published_contract(tmp_path):
    import json
    from pathlib import Path
    from jsonschema import Draft202012Validator
    from agent_rocko.global_resource_contracts import GlobalResourceActivityBinding
    broker = _broker(tmp_path)
    receipt = broker.admit(_request("contract"), now_ns=time.time_ns()).receipt
    binding = broker.bind_activity(receipt, activity_kind="native_process_launch",
                                   activity_id="launch", now_ns=time.time_ns())
    schema_path = Path(__file__).resolve().parents[2] / "contracts/product/global-resource-broker.schema.json"
    Draft202012Validator(json.loads(schema_path.read_bytes())).validate(binding.as_dict())
    assert GlobalResourceActivityBinding.from_json(binding.to_json()) == binding


@pytest.mark.parametrize("missing", ["local_owner_pid", "local_owner_start_token", "both"])
def test_residency_binding_matches_schema_and_requires_exact_owner(tmp_path, missing):
    import json
    from pathlib import Path
    from jsonschema import Draft202012Validator, ValidationError
    from agent_rocko.global_resource_contracts import GlobalResourceActivityBinding
    binding = GlobalResourceActivityBinding(
        schema_version=1, lease_id="lease", fencing_token=1, owner_instance_id="owner",
        operation_id="op", workload_id="work", activity_kind="model_residency",
        activity_id="resident", bound_at_ns=1, status="active", stopped_at_ns=None,
        stop_reason=None, local_owner_pid=1234, local_owner_start_token="process-identity")
    schema = json.loads((Path(__file__).resolve().parents[2] /
        "contracts/product/global-resource-broker.schema.json").read_bytes())
    validator = Draft202012Validator(schema)
    validator.validate(binding.as_dict())
    assert GlobalResourceActivityBinding.from_json(binding.to_json()) == binding
    invalid = binding.as_dict()
    for key in ("local_owner_pid", "local_owner_start_token") if missing == "both" else (missing,):
        invalid.pop(key)
    with pytest.raises(ValidationError):
        validator.validate(invalid)
    with pytest.raises(ValueError):
        GlobalResourceActivityBinding.from_json(json.dumps(invalid))
