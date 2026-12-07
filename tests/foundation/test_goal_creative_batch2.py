from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_application_services import _translate as comfy_translate
from agent_rocko.component_transaction import ComponentExecutionLockBusy
from agent_rocko.resource_governed_native_process import NativeProcessAdmissionRejected
from agent_rocko.speech_native_runtime import _process_leases, _retain_process_read_lease
from tests.foundation.test_vme_video_encoders import GPU, runtime_fixture


def test_comfy_translate_maps_component_execution_lock_busy_to_409() -> None:
    err = comfy_translate(ComponentExecutionLockBusy("runtime verify active"))
    assert err.status == 409
    assert err.code == "comfy.conflict"
    assert "already in progress" in err.message


def test_vme_probe_encoders_handles_gpu_admission_rejection_without_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, runner, _ = runtime_fixture(tmp_path, monkeypatch)
    original_run = runner.run

    def reject_gpu(request, arguments, **kwargs):
        if "h264_nvenc" in arguments:
            raise NativeProcessAdmissionRejected(
                "host_pressure_loading: GPU busy with pending model load",
            )
        return original_run(request, arguments, **kwargs)

    runner.run = reject_gpu
    try:
        snapshot = runtime.probe_encoders()
        assert snapshot["cpu"]["available"] is True
        assert len(snapshot["devices"]) == 1
        gpu_row = snapshot["devices"][0]
        assert gpu_row["device_uuid"] == GPU
        assert gpu_row["available"] is False
        assert gpu_row["process"] is None
        assert "host_pressure_loading" in gpu_row["reason"]
    finally:
        runtime.shutdown(timeout_seconds=2)


def test_speech_native_lease_releases_on_pending_maintenance_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = []
    exited = []

    class FakeLock:
        def __enter__(self):
            entered.append(True)
            return self

        def __exit__(self, exc_type, exc, tb):
            exited.append(True)
            return False

    monkeypatch.setattr(
        "agent_rocko.speech_native_runtime.component_execution_lock",
        lambda *args, **kwargs: FakeLock(),
    )
    monkeypatch.setattr(
        "agent_rocko.speech_native_runtime.assert_no_pending_native_maintenance",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("maintenance pending")),
    )
    key = str(tmp_path.absolute())
    _process_leases.pop(key, None)
    try:
        with pytest.raises(RuntimeError, match="maintenance pending"):
            _retain_process_read_lease(tmp_path)
        assert entered == [True]
        assert exited == [True]
        assert key not in _process_leases
    finally:
        _process_leases.pop(key, None)


def test_implementation_read_unsupported_action_lists_supported_actions(tmp_path: Path) -> None:
    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        ApplicationServiceError,
    )
    from agent_rocko.orchestrator_application_services import (
        build_orchestrator_application_service_bindings,
    )
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.orchestrator_fabric import OrchestratorFabric

    class _StubFabric(OrchestratorFabric):
        master_capsule_id = "master"

    (tmp_path / "harness").mkdir(parents=True, exist_ok=True)
    fabric = object.__new__(_StubFabric)
    fabric.self_index = SimpleNamespace(state=lambda gen=None: "current", overview=lambda: {})
    fabric.event_store = None
    fabric.operation_log = None
    fabric.self_build = SimpleNamespace(state_root=tmp_path)
    fabric.chat_backups = None
    fabric.state_root = tmp_path
    wf_rt = object.__new__(BoundedWorkflowRuntime)
    wf_rt.controller = SimpleNamespace(fabric=fabric)
    wf_rt.delivery = SimpleNamespace(journal=None)
    services = build_orchestrator_application_service_bindings(fabric, workflow_runtime=wf_rt)
    impl_service = next(s for s in services if s.capability_id == "implementation.read")
    ctx = ApplicationServiceContext(
        request_id="req-impl-test",
        principal=ApplicationPrincipal(
            principal_id="test-owner",
            authenticated=True,
            scopes=frozenset({"implementation:read"}),
            transport="http",
            remote=False,
        ),
    )
    with pytest.raises(ApplicationServiceError) as exc_info:
        impl_service.handler(ctx, {"action": "examples"})
    msg = exc_info.value.message
    assert "Supported actions:" in msg
    for expected in ("capabilities", "describe", "inventory", "map", "search", "source"):
        assert expected in msg
