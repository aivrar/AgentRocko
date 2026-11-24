from __future__ import annotations

import sqlite3
import time
from dataclasses import replace
from pathlib import Path

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationPrincipal,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.control_application_services import (
    DurableControlReceiptStore,
    OperationControlAdapter,
    application_service_cancel_adapter,
    build_control_application_service_bindings,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.product_operation_contracts import (
    PRODUCT_LIFECYCLE_PHASES,
    ProductLifecycleStep,
    ProductOperationProjectionDirectory,
    ProductOperationSnapshot,
)
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector


def _vector(*, cpu: int = 0, ram: int = 0, processes: int = 0) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=cpu,
        ram_bytes=ram,
        process_slots=processes,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={},
    )


def _budget() -> ResourceBudget:
    return ResourceBudget(
        total=_vector(cpu=1_000, ram=10_000, processes=10),
        interactive_reserve=_vector(cpu=100, ram=1_000, processes=1),
        recovery_reserve=_vector(cpu=100, ram=1_000, processes=1),
    )


def _operation(
    operation_id: str,
    *,
    owner_id: str = "owner-one",
    source_authority: str = "test.cancel",
    state: str = "active",
    revision: int = 1,
) -> ProductOperationSnapshot:
    phase = "cancel" if state in {"cancel_requested", "cancelled"} else "progress"
    return ProductOperationSnapshot(
        schema_version=1,
        generation=f"generation-{operation_id}",
        operation_id=operation_id,
        owner_id=owner_id,
        source_authority=source_authority,
        source_revision=revision,
        mode="job",
        state=state,
        phase=phase,
        lifecycle=tuple(
            ProductLifecycleStep(
                phase=item,
                state="completed" if item in {"validate", "submit"} else "pending",
                observed_at_ns=1,
            )
            for item in PRODUCT_LIFECYCLE_PHASES
        ),
        jobs=(),
        idempotency_key="original-submit",
        donor_provenance={},
        final_receipt=None,
        failure=None,
        created_at_ns=1,
        updated_at_ns=revision,
        event_cursor=revision,
    )


class _MutableOperationSource:
    source_locator: str

    def __init__(self, snapshot: ProductOperationSnapshot) -> None:
        self.operation_id = snapshot.operation_id
        self.source_authority = snapshot.source_authority
        self.source_locator = f"source:{snapshot.operation_id}"
        self.current = snapshot

    def snapshot(self) -> ProductOperationSnapshot:
        return self.current

    def cancel(self) -> None:
        self.current = replace(
            self.current,
            state="cancel_requested",
            phase="cancel",
            source_revision=self.current.source_revision + 1,
            updated_at_ns=self.current.updated_at_ns + 1,
            event_cursor=self.current.event_cursor + 1,
        )

    def events(self, **_kwargs):
        raise AssertionError("operation control must not enumerate event history")


def _context(principal_id: str, *scopes: str) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "request-control",
        ApplicationPrincipal.internal(principal_id, scopes),
    )


def _resource_request(*, observed_at_ns: int) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="resource-request-one",
        operation_id="resource-operation-one",
        workload_id="resource-workload-one",
        workload_kind="model",
        owner_instance_id="instance-one",
        admission_class=AdmissionClass("batch"),
        requested=_vector(cpu=100, ram=100, processes=1),
        submitted_at_ns=observed_at_ns,
        lease_duration_ns=60_000_000_000,
        priority=100,
        preemptible=True,
    )


def _registry(tmp_path: Path, source: _MutableOperationSource):
    directory = ProductOperationProjectionDirectory((source,))
    calls: list[str] = []

    def native_cancel(_context, payload):
        calls.append(payload["operation_id"])
        source.cancel()
        return {"accepted": True}

    native = ApplicationServiceBinding(
        "comfy.workflows",
        native_cancel,
        lambda: ApplicationCapabilityStatus(
            "comfy.workflows", "available", "ready", "verified", True
        ),
    )
    adapter = application_service_cancel_adapter(
        source.source_authority,
        native,
        fixed_payload={"engine_id": "explicit-engine"},
    )
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget())
    receipts = DurableControlReceiptStore(tmp_path / "controls.sqlite3")
    bindings = build_control_application_service_bindings(
        directory,
        (adapter,),
        broker,
        owner_instance_id="instance-one",
        receipt_store=receipts,
    )
    return build_application_service_registry(bindings), broker, calls


def test_operation_cancel_is_exact_owner_checked_durable_and_idempotent(tmp_path: Path):
    source = _MutableOperationSource(_operation("operation-one"))
    registry, _broker, calls = _registry(tmp_path, source)
    payload = {
        "action": "cancel",
        "operation_id": "operation-one",
        "idempotency_key": "cancel-command-one",
    }

    first = registry.invoke(
        "operations.control", _context("owner-one", "operations:control"), payload
    )
    replay = registry.invoke(
        "operations.control", _context("owner-one", "operations:control"), payload
    )

    assert first.ok and replay.ok
    assert first.result["replayed"] is False
    assert replay.result["replayed"] is True
    assert first.result["control_receipt"] == replay.result["control_receipt"]

    assert first.result["operation"]["state"] == "cancel_requested"
    assert calls == ["operation-one"]

    restarted = DurableControlReceiptStore(tmp_path / "controls.sqlite3")
    assert (
        restarted.prepare(
            capability_id="operations.control",
            principal_id="owner-one",
            idempotency_key="cancel-command-one",
            request_sha256=first.result["control_receipt"]["request_sha256"],
            created_at_ns=time.time_ns(),
        ).as_dict()
        == first.result["control_receipt"]
    )


def test_operation_control_rejects_non_owner_unregistered_and_changed_replay(
    tmp_path: Path,
):
    source = _MutableOperationSource(_operation("operation-one"))
    registry, _broker, calls = _registry(tmp_path, source)
    payload = {
        "action": "cancel",
        "operation_id": "operation-one",
        "idempotency_key": "cancel-command-one",
    }
    denied = registry.invoke(
        "operations.control", _context("owner-two", "operations:control"), payload
    )
    assert denied.status == 403
    assert denied.error_code == "operations.owner_forbidden"
    assert calls == []

    source.current = replace(source.current, source_authority="unregistered.source")
    unsupported = registry.invoke(
        "operations.control", _context("owner-one", "operations:control"), payload
    )
    assert unsupported.status == 409
    assert unsupported.error_code == "operations.control_unsupported"
    assert calls == []


def test_operation_control_idempotency_key_cannot_be_rebound(tmp_path: Path):
    source = _MutableOperationSource(_operation("operation-one"))
    registry, _broker, calls = _registry(tmp_path, source)
    context = _context("owner-one", "operations:control")
    first = registry.invoke(
        "operations.control",
        context,
        {
            "action": "cancel",
            "operation_id": "operation-one",
            "idempotency_key": "shared-key",
        },
    )
    assert first.ok
    source.current = replace(source.current, state="active", phase="progress")
    changed = registry.invoke(
        "operations.control",
        context,
        {
            "action": "cancel",
            "operation_id": "operation-one",
            "idempotency_key": "shared-key",
            "unexpected": True,
        },
    )
    assert changed.status == 400
    assert calls == ["operation-one"]


def test_terminal_operation_cancel_records_no_duplicate_effect(tmp_path: Path):
    source = _MutableOperationSource(
        _operation("operation-terminal", state="completed")
    )
    registry, _broker, calls = _registry(tmp_path, source)
    result = registry.invoke(
        "operations.control",
        _context("owner-one", "operations:control"),
        {
            "action": "cancel",
            "operation_id": "operation-terminal",
            "idempotency_key": "terminal-cancel",
        },
    )
    assert result.ok
    assert result.result["control_receipt"]["outcome"] == "already_terminal"
    assert calls == []


def test_resource_release_uses_native_fencing_cleanup_and_durable_replay(tmp_path: Path):
    source = _MutableOperationSource(_operation("operation-one"))
    registry, broker, _calls = _registry(tmp_path, source)
    now = time.time_ns()
    admitted = broker.admit(_resource_request(observed_at_ns=now), now_ns=now)
    assert admitted.receipt is not None
    native = admitted.receipt
    payload = {
        "action": "release",
        "lease_id": native.lease_id,
        "fencing_token": native.fencing_token,
        "owner_instance_id": "instance-one",
        "operation_id": "resource-operation-one",
        "reason": "operation_complete",
        "idempotency_key": "release-command-one",
    }
    context = _context("resource-admin", "resources:control")

    first = registry.invoke("resources.control", context, payload)
    replay = registry.invoke("resources.control", context, payload)

    assert first.ok and replay.ok
    assert first.result["lease"]["status"] == "released"
    assert first.result["replayed"] is False
    assert replay.result["replayed"] is True
    assert first.result["control_receipt"] == replay.result["control_receipt"]

    conflict = registry.invoke(
        "resources.control",
        context,
        {**payload, "reason": "different_reason"},
    )
    assert conflict.status == 409
    assert conflict.error_code == "resources.control.idempotency_conflict"


def test_resource_release_rejects_wrong_instance_fence_and_active_activity(
    tmp_path: Path,
):
    source = _MutableOperationSource(_operation("operation-one"))
    registry, broker, _calls = _registry(tmp_path, source)
    now = time.time_ns()
    admitted = broker.admit(_resource_request(observed_at_ns=now), now_ns=now)
    assert admitted.receipt is not None
    native = admitted.receipt
    base = {
        "action": "release",
        "lease_id": native.lease_id,
        "fencing_token": native.fencing_token,
        "owner_instance_id": "instance-one",
        "operation_id": "resource-operation-one",
        "reason": "operation_complete",
        "idempotency_key": "release-command-one",
    }
    context = _context("resource-admin", "resources:control")

    wrong_owner = registry.invoke(
        "resources.control", context, {**base, "owner_instance_id": "instance-two"}
    )
    wrong_fence = registry.invoke(
        "resources.control", context, {**base, "fencing_token": native.fencing_token + 1}
    )
    assert wrong_owner.status == 403
    assert wrong_owner.error_code == "resources.owner_forbidden"
    assert wrong_fence.status == 409
    assert wrong_fence.error_code == "resources.identity_conflict"
    assert broker.lease_view(native.lease_id).status == "active"

    broker.bind_activity(
        native,
        activity_kind="provider_request",
        activity_id="provider-call-one",
        now_ns=now + 1,
    )
    cleanup_blocked = registry.invoke("resources.control", context, base)
    assert cleanup_blocked.status == 409
    assert cleanup_blocked.error_code == "resources.release_rejected"
    assert broker.lease_view(native.lease_id).status == "active"


def test_corrupt_control_receipt_fails_closed_without_repeating_effect(tmp_path: Path):
    source = _MutableOperationSource(_operation("operation-one"))
    registry, _broker, calls = _registry(tmp_path, source)
    payload = {
        "action": "cancel",
        "operation_id": "operation-one",
        "idempotency_key": "cancel-command-one",
    }
    context = _context("owner-one", "operations:control")
    assert registry.invoke("operations.control", context, payload).ok
    connection = sqlite3.connect(tmp_path / "controls.sqlite3")
    try:
        connection.execute(
            "UPDATE control_receipts SET receipt_json=? WHERE capability_id=?",
            (b"{}", "operations.control"),
        )
        connection.commit()
    finally:
        connection.close()

    replay = registry.invoke("operations.control", context, payload)
    assert replay.status == 500
    assert replay.error_code == "operations.control.receipt_integrity_failed"
    assert calls == ["operation-one"]


def test_adapter_directory_and_payload_are_explicit_and_collision_refusing():
    binding = ApplicationServiceBinding(
        "comfy.workflows",
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "comfy.workflows", "available", "ready", "verified", True
        ),
    )
    adapter = application_service_cancel_adapter("comfy.workflow", binding)
    assert isinstance(adapter, OperationControlAdapter)
    try:
        application_service_cancel_adapter(
            "comfy.workflow", binding, fixed_payload={"operation_id": "override"}
        )
    except ValueError as exc:
        assert "cannot replace" in str(exc)
    else:  # pragma: no cover - explicit fail-closed assertion
        raise AssertionError("reserved adapter fields were accepted")


def test_missing_h2_broker_leaves_only_resource_control_unbound(tmp_path: Path):
    source = _MutableOperationSource(_operation("operation-one"))
    directory = ProductOperationProjectionDirectory((source,))
    bindings = build_control_application_service_bindings(
        directory,
        (OperationControlAdapter("test.cancel", lambda _context, _operation: {}),),
        None,
        owner_instance_id="instance-one",
        receipt_store=DurableControlReceiptStore(tmp_path / "controls.sqlite3"),
    )
    assert tuple(item.capability_id for item in bindings) == ("operations.control",)


def test_native_adapter_errors_remain_safe_application_service_errors(tmp_path: Path):
    source = _MutableOperationSource(_operation("operation-one"))
    directory = ProductOperationProjectionDirectory((source,))

    def reject(_context, _operation_id):
        raise ApplicationServiceError(
            "native.cancel_rejected", "Native cancellation refused", status=409
        )

    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget())
    bindings = build_control_application_service_bindings(
        directory,
        (OperationControlAdapter("test.cancel", reject),),
        broker,
        owner_instance_id="instance-one",
        receipt_store=DurableControlReceiptStore(tmp_path / "controls.sqlite3"),
    )
    registry = build_application_service_registry(bindings)
    result = registry.invoke(
        "operations.control",
        _context("owner-one", "operations:control"),
        {
            "action": "cancel",
            "operation_id": "operation-one",
            "idempotency_key": "cancel-command-one",
        },
    )
    assert result.status == 409
    assert result.error_code == "native.cancel_rejected"
