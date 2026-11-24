"""Use the ordinary pack installer and shared CAS for exact optional scopes."""
from contextlib import contextmanager
import json
from pathlib import Path
import time

from .component_packs import MappingPackArtifactProvider, QualifiedComponentPackManager
from .group_launch import base_interpreter
from .component_transaction import ComponentDriverError
from .optional_components import OptionalComponentStateAuthority


class ScopedPackReleaseFactory:
    def __init__(self, base_manager, *, python_assembler=None):
        if not isinstance(base_manager, QualifiedComponentPackManager):
            raise TypeError("Scoped optional packs require the existing pack service")
        self.base_manager = base_manager
        self.python_assembler = python_assembler or base_manager.python_assembler

    def __call__(self, body, directory):
        directory = Path(directory)
        lock = body["lock"]
        return QualifiedComponentPackManager(
            state_authority=OptionalComponentStateAuthority(directory / "state", catalog=body["catalog"],
                operation_log=self.base_manager.operation_log),
            artifact_store=self.base_manager.artifact_store, install_root=directory / "runtime",
            legacy_artifact_store=self.base_manager.legacy_artifact_store,
            locks={body["component_id"]: lock},
            artifact_provider=MappingPackArtifactProvider({row["sha256"]: directory / "inputs" / row["sha256"]
                for row in lock["files"]}), operation_log=self.base_manager.operation_log,
            python_assembler=self.python_assembler)


class ParentOwnedPythonAssembler:
    """Offline assembly inherits the exact updater's process group and lease.

    A failed child retains its transaction until the outer updater has fenced
    that entire group. Recovery never deletes files under an uncertain child.
    """
    def __init__(self, runner, broker):
        from .optional_native_installation import ParentOwnedPreparationRunner
        if not isinstance(runner, ParentOwnedPreparationRunner):
            raise TypeError("Current Python assembly requires its contained updater")
        self.runner, self.broker = runner, broker
        self._uncertain_child = False

    def preflight(self, cancellation_requested):
        if cancellation_requested():
            raise ComponentDriverError("Current Python installation was cancelled")
        # This assembler owns a separate interpreter and dependency closure.
        # The outer lease governs resource contention; the component use holds
        # govern activation/repair. Unrelated provider calls can keep running.

    def assert_stopped(self, transaction_id, component_id):
        if self._uncertain_child:
            raise ComponentDriverError("Current assembly needs its outer updater's exact process cleanup before recovery")
        for lease in self.broker.active_leases():
            request = lease.receipt.request
            if (request.operation_id.startswith("runtime-update-") and request.workload_kind == "system"
                    and lease.receipt.lease_id != self.runner.receipt.lease_id):
                raise ComponentDriverError("A previous runtime update still needs exact process/resource cleanup")

    recover_stopped = assert_stopped

    @contextmanager
    def file_phase(self, receipt, *, phase, timeout_seconds, cancellation_requested):
        deadline = time.monotonic() + timeout_seconds
        def cancelled():
            return cancellation_requested() or time.monotonic() >= deadline
        reason = self.broker.effect_headroom(self.runner.receipt, interrupted=cancelled)
        if reason or cancelled():
            raise ComponentDriverError("Current runtime file phase has insufficient headroom or was cancelled")
        yield cancelled
        if cancelled():
            raise ComponentDriverError("Current runtime file phase was cancelled or timed out")

    def assemble(self, target, lock, receipt, cancellation_requested):
        from .component_packs import component_pack_lock_sha256
        from .isolated_python_runtime import RuntimeAssemblyCancellation, verify_runtime
        target = Path(target)
        request = target / "runtime-request.json"
        request.write_text(json.dumps(lock, sort_keys=True), encoding="utf-8")
        self._uncertain_child = True
        native = lock["activation"] == "native_inference_runtime"
        if native:
            from .native_inference_runtime import verify_runtime
        worker = Path(__file__).with_name("native_inference_runtime_worker.py" if native else "isolated_python_runtime_worker.py")
        result = self.runner.run("python-assemble", [base_interpreter(), "-B", str(worker), str(request)],
            cwd=target, timeout_seconds=lock["isolated_runtime"]["timeout_seconds"],
            cancellation=RuntimeAssemblyCancellation(cancellation_requested))
        if result.status != "completed" or result.returncode != 0:
            raise ComponentDriverError("Current Python assembly failed; inspect its contained updater log")
        # The ordinary worker waits for uv and all synchronous probes before a
        # successful exit. No detached process is launched by its known recipe.
        self._uncertain_child = False
        with self.file_phase(receipt, phase="assembled-verification", timeout_seconds=lock["isolated_runtime"]["timeout_seconds"],
                cancellation_requested=cancellation_requested) as cancelled:
            proof, _ = verify_runtime(target, lock, cancellation_requested=cancelled)
        return {**proof, "lock_sha256": component_pack_lock_sha256(lock),
            "process_log_sha256": result.log_sha256, "lease_id": self.runner.receipt.lease_id}
