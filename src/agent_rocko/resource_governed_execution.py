"""Explicit execution guards backed by AR's global resource broker."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from collections.abc import Callable, Mapping
from typing import Any

from .global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceBrokerError,
)
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    MAX_PROVIDER_QUOTA_VALUE,
    MAX_RESOURCE_LEASE_DURATION_NS,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .distro_containment import ContainedProcessRecord, DistroProcessContainment
from .model_provider import (
    CancellationSignal,
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelProviderError,
    ModelRequest,
    ModelStreamEvent,
)
from .native_cli_provider import NativeProcessModelExecutor, NativeProcessObserver
from .resource_contracts import AdmissionClass, ResourceVector
from .route_call_line import route_call_class


def _retry_resource_cleanup(operation, **kwargs):
    """At most one extra attempt of an exact idempotent stop/release write.

    Never use for provider execution, admission or binding. Each attempt keeps
    the broker's existing busy timeout; unknown/corruption errors are not retried.
    """
    try:
        return operation(**kwargs)
    except sqlite3.OperationalError as error:
        code = getattr(error, "sqlite_errorcode", None)
        if type(code) is not int or code & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
    return operation(**kwargs)


class GlobalResourceAdmissionDenied(RuntimeError):
    """A governed non-model workload was not admitted."""


class GlobalResourceNativeProcessObserver(NativeProcessObserver):
    """Bind native CLI child incarnations to one fenced resource receipt."""

    def __init__(
        self,
        broker: GlobalResourceBroker,
        receipt: GlobalResourceLeaseReceipt,
        *,
        containment: DistroProcessContainment | None = None,
        record_process_group: bool = True,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        if containment is not None and not isinstance(
            containment, DistroProcessContainment
        ):
            raise TypeError("containment must be a DistroProcessContainment or null")
        self.broker = broker
        self.receipt = receipt
        self.containment = containment
        if type(record_process_group) is not bool:
            raise TypeError("record_process_group must be a boolean")
        self.record_process_group = record_process_group
        self.contained_record: ContainedProcessRecord | None = None
        self._broker_bound = False

    def process_started(
        self,
        *,
        pid: int,
        process_start_token: str,
        started_at_ns: int,
    ) -> None:
        self._broker_bound = False
        self.broker.bind_process(
            self.receipt,
            pid=pid,
            process_start_token=process_start_token,
            now_ns=started_at_ns,
            process_group_id=pid if os.name == "posix" and self.record_process_group else None,
        )
        self._broker_bound = True
        if self.containment is not None:
            group_id = os.getpgid(pid) if os.name == "posix" else pid
            record = self.containment.register(
                component_id="model-native-cli",
                operation_id=self.receipt.request.operation_id,
                pid=pid,
                process_group_id=group_id,
                observed_at_ns=started_at_ns,
            )
            if record.process_start_token != process_start_token:
                self.containment.stop_exact(
                    record,
                    observed_at_ns=max(time.time_ns(), started_at_ns),
                    graceful_timeout_seconds=0,
                )
                raise RuntimeError(
                    "native CLI containment identity differs from resource identity"
                )
            self.contained_record = record

    def process_stopped(
        self,
        *,
        pid: int,
        process_start_token: str,
        stopped_at_ns: int,
        reason: str,
    ) -> None:
        if not self._broker_bound:
            # bind_process can fail before insertion or after committing its
            # record. Retire only the exact partial registration, if it exists.
            bindings = self.broker.process_bindings(lease_id=self.receipt.lease_id)
            if not any(binding.pid == pid and binding.process_start_token == process_start_token
                       for binding in bindings):
                return
        self.broker.confirm_process_stopped(
            lease_id=self.receipt.lease_id,
            fencing_token=self.receipt.fencing_token,
            owner_instance_id=self.receipt.request.owner_instance_id,
            operation_id=self.receipt.request.operation_id,
            pid=pid,
            process_start_token=process_start_token,
            now_ns=stopped_at_ns,
            reason=reason,
        )
        if self.containment is not None and self.contained_record is not None:
            record = self.contained_record
            if record.pid != pid or record.process_start_token != process_start_token:
                raise RuntimeError("native CLI stopped identity differs from containment")
            _, survivor = self.containment.stop_exact(
                record,
                observed_at_ns=stopped_at_ns,
                graceful_timeout_seconds=0,
            )
            if survivor is not None:
                raise RuntimeError("native CLI survived terminal lifecycle reporting")
            self.contained_record = None


_HARNESS_PHASES = {
    "chat": ("chat", "interactive", 900, False),
    "worker": ("model", "batch", 500, True),
    "reviewer": ("review", "batch", 600, False),
}


def _provider_prices(value: Mapping[str, int] | None) -> dict[str, int]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError("provider_cost_microunits_per_token must be an object")
    normalized: dict[str, int] = {}
    for provider_id, price in value.items():
        if not isinstance(provider_id, str) or not provider_id:
            raise ValueError("provider price keys must be nonempty text")
        if (
            isinstance(price, bool)
            or not isinstance(price, int)
            or not 1 <= price <= MAX_PROVIDER_QUOTA_VALUE
        ):
            raise ValueError("provider cost per token must be a positive integer")
        normalized[provider_id] = price
    return normalized


def _estimated_token_ceiling(request: ModelRequest) -> int:
    message_bytes = sum(
        len(message.content.encode("utf-8")) for message in request.messages
    )
    return message_bytes + request.max_output_tokens + 64 + 16 * len(request.messages)


def _provider_quota_budgets(
    broker: GlobalResourceBroker,
    provider_id: str,
    request: ModelRequest,
    provider_prices: Mapping[str, int],
    *,
    additional_input_bytes: int = 0,
) -> tuple[dict[str, int], dict[str, int]]:
    if (
        isinstance(additional_input_bytes, bool)
        or not isinstance(additional_input_bytes, int)
        or not 0 <= additional_input_bytes <= MAX_PROVIDER_QUOTA_VALUE
    ):
        raise ValueError("additional_input_bytes is outside its bound")
    limit = broker.provider_quota_limits.get(provider_id)
    if limit is None:
        return {}, {}
    token_ceiling = _estimated_token_ceiling(request) + additional_input_bytes
    if token_ceiling > MAX_PROVIDER_QUOTA_VALUE:
        raise ValueError("estimated provider token use exceeds the supported bound")
    token_budget = {provider_id: token_ceiling} if limit.token_limit > 0 else {}
    cost_budget: dict[str, int] = {}
    if limit.cost_limit_microunits > 0:
        price = provider_prices.get(provider_id)
        if price is None:
            raise ValueError(
                f"cost-limited provider quota requires price for {provider_id!r}"
            )
        estimated_cost = token_ceiling * price
        if estimated_cost > MAX_PROVIDER_QUOTA_VALUE:
            raise ValueError("estimated provider cost exceeds the supported bound")
        cost_budget[provider_id] = estimated_cost
    return token_budget, cost_budget


def _clock(value: Callable[[], int] | None) -> Callable[[], int]:
    if value is None:
        return time.time_ns
    if not callable(value):
        raise TypeError("clock_ns must be callable")
    return value


class GlobalResourceLeaseGuard:
    """A small synchronous guard for explicit non-model workload lifecycles."""

    def __init__(
        self,
        broker: GlobalResourceBroker,
        request: GlobalResourceRequest,
        *,
        clock_ns: Callable[[], int] | None = None,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not isinstance(request, GlobalResourceRequest):
            raise TypeError("request must be a GlobalResourceRequest")
        self.broker = broker
        self.request = request
        self.clock_ns = _clock(clock_ns)
        self.receipt: GlobalResourceLeaseReceipt | None = None

    def __enter__(self) -> GlobalResourceLeaseReceipt:
        if self.receipt is not None:
            raise RuntimeError("resource guard cannot be entered twice")
        outcome = self.broker.admit(self.request, now_ns=self.clock_ns())
        if not outcome.admitted or outcome.receipt is None:
            raise GlobalResourceAdmissionDenied(
                outcome.reason or "resource admission rejected"
            )
        self.receipt = outcome.receipt
        return outcome.receipt

    def __exit__(self, error_type: Any, error: Any, traceback: Any) -> bool:
        if self.receipt is None:
            return False
        reason = "completed" if error_type is None else "workload_failed"
        try:
            # A transient SQLite busy/locked write gets one exact retry, and any
            # SQLite failure is handled like a broker failure rather than
            # escaping as an unattributed error that halts every workflow.
            _retry_resource_cleanup(
                self.broker.release,
                lease_id=self.receipt.lease_id,
                fencing_token=self.receipt.fencing_token,
                owner_instance_id=self.request.owner_instance_id,
                operation_id=self.request.operation_id,
                now_ns=self.clock_ns(),
                reason=reason,
            )
        except (GlobalResourceBrokerError, sqlite3.Error) as release_error:
            if error is None:
                raise
            if hasattr(error, "add_note"):
                error.add_note(f"resource release also failed: {release_error}")
        return False


class ResourceGovernedModelExecutor:
    """Model-executor adapter that acquires and releases one global lease."""

    def __init__(
        self,
        inner: Any,
        broker: GlobalResourceBroker,
        *,
        owner_instance_id: str,
        requested: ResourceVector,
        workload_kind: str = "model",
        admission_class: str = "batch",
        priority: int = 100,
        preemptible: bool = True,
        lease_duration_ns: int = 60 * 60 * 1_000_000_000,
        clock_ns: Callable[[], int] | None = None,
        provider_cost_microunits_per_token: Mapping[str, int] | None = None,
        on_resource_lease: Callable[[GlobalResourceLeaseReceipt], None] | None = None,
        containment: DistroProcessContainment | None = None,
    ) -> None:
        if not hasattr(inner, "route") or not callable(getattr(inner, "execute", None)):
            raise TypeError("inner must implement the model executor protocol")
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not isinstance(requested, ResourceVector):
            raise TypeError("requested must be a ResourceVector")
        if on_resource_lease is not None and not callable(on_resource_lease):
            raise TypeError("on_resource_lease must be callable")
        if containment is not None and not isinstance(
            containment, DistroProcessContainment
        ):
            raise TypeError("containment must be a DistroProcessContainment or null")
        self.inner = inner
        self.route = inner.route
        self.broker = broker
        self.owner_instance_id = owner_instance_id
        self.requested = requested
        self.workload_kind = workload_kind
        self.admission_class = AdmissionClass(admission_class)
        self.priority = priority
        self.preemptible = preemptible
        self.lease_duration_ns = lease_duration_ns
        self.clock_ns = _clock(clock_ns)
        self.provider_cost_microunits_per_token = _provider_prices(
            provider_cost_microunits_per_token
        )
        self.on_resource_lease = on_resource_lease
        self.containment = containment

    def execute(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult:
        if not isinstance(request, ModelRequest):
            raise TypeError("request must be a ModelRequest")
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        admitted_at_ns = self.clock_ns()
        provider_id = self.route.provider_id
        token_budget, cost_budget = _provider_quota_budgets(
            self.broker,
            provider_id,
            request,
            self.provider_cost_microunits_per_token,
        )
        resource_request = GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"resource/{self.workload_kind}/{request.request_id}",
            operation_id=request.request_id,
            workload_id=f"{self.workload_kind}/{request.request_id}",
            workload_kind=self.workload_kind,
            owner_instance_id=self.owner_instance_id,
            admission_class=self.admission_class,
            requested=self.requested,
            submitted_at_ns=admitted_at_ns,
            lease_duration_ns=self.lease_duration_ns,
            priority=self.priority,
            preemptible=self.preemptible,
            provider_token_budget_by_provider=token_budget,
            provider_cost_microunits_budget_by_provider=cost_budget,
        )
        return _execute_governed_model(
            executor=self.inner,
            broker=self.broker,
            resource_request=resource_request,
            model_request=request,
            clock_ns=self.clock_ns,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
            on_resource_lease=self.on_resource_lease,
            provider_cost_microunits_per_token=(
                self.provider_cost_microunits_per_token
            ),
            containment=self.containment,
        )


class HarnessResourceGovernor:
    """Explicit phase-aware resource authority for one model harness runtime."""

    def __init__(
        self,
        broker: GlobalResourceBroker,
        *,
        owner_instance_id: str,
        phase_resources: dict[str, ResourceVector],
        lease_duration_ns: int = 60 * 60 * 1_000_000_000,
        clock_ns: Callable[[], int] | None = None,
        provider_cost_microunits_per_token: Mapping[str, int] | None = None,
        containment: DistroProcessContainment | None = None,
    ) -> None:
        if not isinstance(broker, GlobalResourceBroker):
            raise TypeError("broker must be a GlobalResourceBroker")
        if not isinstance(phase_resources, dict) or set(phase_resources) != set(
            _HARNESS_PHASES
        ):
            raise ValueError("phase_resources must contain chat, worker, and reviewer")
        if any(not isinstance(value, ResourceVector) for value in phase_resources.values()):
            raise TypeError("phase_resources values must be ResourceVector instances")
        if containment is not None and not isinstance(
            containment, DistroProcessContainment
        ):
            raise TypeError("containment must be a DistroProcessContainment or null")
        self.broker = broker
        self.owner_instance_id = owner_instance_id
        self.phase_resources = dict(phase_resources)
        self.lease_duration_ns = lease_duration_ns
        self.clock_ns = _clock(clock_ns)
        self.provider_cost_microunits_per_token = _provider_prices(
            provider_cost_microunits_per_token
        )
        self.containment = containment

    def resource_request(
        self,
        executor: Any,
        request: ModelRequest,
        *,
        phase: str,
        operation_id: str,
        workload_id: str,
        owner_instance_id: str | None = None,
        submitted_at_ns: int | None = None,
        additional_input_bytes: int = 0,
        lease_duration_ns: int | None = None,
        admission_class_override: str | None = None,
    ) -> GlobalResourceRequest:
        """Build the exact H2 request used by direct or supervisor-owned execution. A workflow round may give its
        steps a longer lease (Source307b, A1); the default is the configured one."""

        if phase not in _HARNESS_PHASES:
            raise ValueError("phase must be chat, worker, or reviewer")
        if not hasattr(executor, "route") or not callable(getattr(executor, "execute", None)):
            raise TypeError("executor must implement the model executor protocol")
        if not isinstance(request, ModelRequest):
            raise TypeError("request must be a ModelRequest")
        workload_kind, admission_class, priority, preemptible = _HARNESS_PHASES[phase]
        if admission_class_override is not None:
            if admission_class_override != "batch":
                raise ValueError("admission_class_override supports only 'batch'")
            # Wave 22: autonomous background mailbox wakes share batch capacity and
            # never consume human interactive_reserve or starve waiting interactive chats.
            admission_class = "batch"
            priority = 500
            preemptible = True
        admitted_at_ns = self.clock_ns() if submitted_at_ns is None else submitted_at_ns
        provider_id = executor.route.provider_id
        phase_resource = self.phase_resources[phase]
        requested = ResourceVector.from_dict(
            {
                **phase_resource.as_dict(),
                "provider_slots_by_provider": self._provider_slots(executor, phase),
            }
        )
        token_budget, cost_budget = _provider_quota_budgets(
            self.broker,
            provider_id,
            request,
            self.provider_cost_microunits_per_token,
            additional_input_bytes=additional_input_bytes,
        )
        return GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"resource/{phase}/{request.request_id}",
            operation_id=operation_id,
            workload_id=workload_id,
            workload_kind=workload_kind,
            owner_instance_id=(
                self.owner_instance_id
                if owner_instance_id is None
                else owner_instance_id
            ),
            admission_class=AdmissionClass(admission_class),
            requested=requested,
            submitted_at_ns=admitted_at_ns,
            lease_duration_ns=self.lease_duration_ns if lease_duration_ns is None else lease_duration_ns,
            priority=priority,
            preemptible=preemptible,
            provider_token_budget_by_provider=token_budget,
            provider_cost_microunits_budget_by_provider=cost_budget,
        )

    def _provider_slots(self, executor: Any, phase: str) -> dict[str, int]:
        """The provider permit resource_request reserves for the executor's route."""
        provider_id = executor.route.provider_id
        # Charge the actual provider, including local HTTP providers explicitly
        # added to the shared pool. Residency reservations never own this permit.
        # Local fleets without a provider bucket retain their existing permits.
        configured_slots = self.phase_resources[phase].provider_slots_by_provider
        if (executor.route.privacy == "remote_allowed"
                or provider_id in self.broker.budget.total.provider_slots_by_provider):
            return {provider_id: max(configured_slots.get(provider_id, 0), 1)}
        if provider_id in configured_slots:
            return {provider_id: configured_slots[provider_id]}
        return {}

    def charges_provider(self, executor: Any, *, phase: str) -> bool:
        """Source330a (R1): whether resource_request charges the executor's route a provider permit or a provider
        budget, by its own rule (the one execute_borrowed compares a lease with), without building a request."""
        if phase not in _HARNESS_PHASES:
            raise ValueError("phase must be chat, worker, or reviewer")
        limit = self.broker.provider_quota_limits.get(executor.route.provider_id)
        return bool(self._provider_slots(executor, phase)) or (
            limit is not None and (limit.token_limit > 0 or limit.cost_limit_microunits > 0))

    def execute(
        self,
        executor: Any,
        request: ModelRequest,
        *,
        phase: str,
        operation_id: str,
        workload_id: str,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        on_resource_lease: Callable[[GlobalResourceLeaseReceipt], None] | None = None,
        capacity_wait: Callable[..., Any] | None = None,
        owner_instance_id: str | None = None,
        additional_input_bytes: int = 0,
        admission_class_override: str | None = None,
    ) -> ModelExecutionResult:
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        resource_request = self.resource_request(
            executor,
            request,
            phase=phase,
            operation_id=operation_id,
            workload_id=workload_id,
            owner_instance_id=owner_instance_id,
            additional_input_bytes=additional_input_bytes,
            admission_class_override=admission_class_override,
        )
        return _execute_governed_model(
            executor=executor,
            broker=self.broker,
            resource_request=resource_request,
            model_request=request,
            clock_ns=self.clock_ns,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
            on_resource_lease=on_resource_lease,
            provider_cost_microunits_per_token=(
                self.provider_cost_microunits_per_token
            ),
            containment=self.containment,
            capacity_wait=capacity_wait,
        )

    def execute_borrowed(
        self,
        executor: Any,
        request: ModelRequest,
        *,
        phase: str,
        receipt: GlobalResourceLeaseReceipt,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
        admission_class_override: str | None = None,
    ) -> ModelExecutionResult:
        """Execute under the exact supervisor-owned lease without admitting twice."""

        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        expected = self.resource_request(
            executor,
            request,
            phase=phase,
            operation_id=receipt.request.operation_id,
            workload_id=receipt.request.workload_id,
            owner_instance_id=receipt.request.owner_instance_id,
            submitted_at_ns=receipt.request.submitted_at_ns,
            # Source307b (A1): a workflow round's longer step lease, within the configured one and the broker's maximum.
            lease_duration_ns=(receipt.request.lease_duration_ns
                               if self.lease_duration_ns <= receipt.request.lease_duration_ns
                               <= MAX_RESOURCE_LEASE_DURATION_NS else None),
            admission_class_override=admission_class_override,
        )
        exact_fields_match = all(
            getattr(expected, field) == getattr(receipt.request, field)
            for field in (
                "schema_version",
                "request_id",
                "operation_id",
                "workload_id",
                "workload_kind",
                "owner_instance_id",
                "admission_class",
                "requested",
                "submitted_at_ns",
                "lease_duration_ns",
                "priority",
                "preemptible",
                "exclusive_workspace_ids",
            )
        )
        quota_sufficient = all(
            receipt.request.provider_token_budget_by_provider.get(provider_id, 0)
            >= amount
            for provider_id, amount in expected.provider_token_budget_by_provider.items()
        ) and all(
            receipt.request.provider_cost_microunits_budget_by_provider.get(
                provider_id, 0
            )
            >= amount
            for provider_id, amount in expected.provider_cost_microunits_budget_by_provider.items()
        )
        if not exact_fields_match or not quota_sufficient:
            raise ModelProviderError(
                "resource_lease_mismatch",
                "supervisor lease does not exactly authorize this model request",
            )
        view = self.broker.lease_view(receipt.lease_id)
        if view.status != "active" or view.receipt != receipt:
            raise ModelProviderError(
                "stale_resource_lease",
                "supervisor model lease is not the exact active H2 receipt",
            )
        return _execute_bound_model(
            executor=executor,
            broker=self.broker,
            receipt=receipt,
            resource_request=receipt.request,
            model_request=request,
            clock_ns=self.clock_ns,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
            provider_cost_microunits_per_token=(
                self.provider_cost_microunits_per_token
            ),
            containment=self.containment,
            release_receipt=False,
        )


def _execute_governed_model(
    *,
    executor: Any,
    broker: GlobalResourceBroker,
    resource_request: GlobalResourceRequest,
    model_request: ModelRequest,
    clock_ns: Callable[[], int],
    cancellation: CancellationSignal | None,
    on_stream_event: Callable[[ModelStreamEvent], None] | None,
    on_resource_lease: Callable[[GlobalResourceLeaseReceipt], None] | None,
    provider_cost_microunits_per_token: Mapping[str, int],
    containment: DistroProcessContainment | None,
    capacity_wait: Callable[..., Any] | None = None,
) -> ModelExecutionResult:
    if cancellation is not None and cancellation.is_set():
        raise ModelExecutionCancelled()

    def attempt(at_ns):
        return broker.admit(resource_request, now_ns=at_ns)

    def denial(result):
        return None if result.admitted else result.reason or "resource_not_admitted"

    outcome = (
        attempt(resource_request.submitted_at_ns)
        if capacity_wait is None
        else capacity_wait(broker, resource_request, attempt, denial=denial,
                           now_ns=resource_request.submitted_at_ns, clock_ns=clock_ns)
    )
    if not outcome.admitted or outcome.receipt is None:
        raise ModelProviderError(
            "resource_not_admitted",
            outcome.reason or "global resource admission rejected",
        )
    return _execute_bound_model(
        executor=executor,
        broker=broker,
        receipt=outcome.receipt,
        resource_request=resource_request,
        model_request=model_request,
        clock_ns=clock_ns,
        cancellation=cancellation,
        on_stream_event=on_stream_event,
        provider_cost_microunits_per_token=provider_cost_microunits_per_token,
        containment=containment,
        release_receipt=True,
        on_resource_lease=on_resource_lease,
    )


def _execute_bound_model(
    *,
    executor: Any,
    broker: GlobalResourceBroker,
    receipt: GlobalResourceLeaseReceipt,
    resource_request: GlobalResourceRequest,
    model_request: ModelRequest,
    clock_ns: Callable[[], int],
    cancellation: CancellationSignal | None,
    on_stream_event: Callable[[ModelStreamEvent], None] | None,
    provider_cost_microunits_per_token: Mapping[str, int],
    containment: DistroProcessContainment | None,
    release_receipt: bool,
    on_resource_lease: Callable[[GlobalResourceLeaseReceipt], None] | None = None,
) -> ModelExecutionResult:
    """Bind provider activity and quota settlement to one already active receipt."""

    primary_error: BaseException | None = None
    had_execution_error = False
    provider_activity_id: str | None = None
    provider_activity_bound = False
    terminal_now_ns: int | None = None
    try:
        if on_resource_lease is not None:
            on_resource_lease(receipt)
        if not isinstance(executor, NativeProcessModelExecutor) or executor.process_group_recovery_supported:
            # For Linux CLIs, the ownership-gated namespace launch cannot execute
            # the CLI before a child binding exists. A crashed pre-launch owner
            # can therefore release its unused local reservation without a PID.
            provider_activity_id = (
                "provider-request-" + hashlib.sha256(resource_request.to_json()).hexdigest()
            )
            broker.bind_activity(
                receipt, activity_kind="provider_request", activity_id=provider_activity_id,
                now_ns=clock_ns(), local_owner=True,
            )
            provider_activity_bound = True
        from .step_lease import bound_for as bound_step_lease
        with route_call_class(receipt.request.admission_class.name, receipt.expires_at_ns), \
                bound_step_lease(broker, receipt, clock_ns=clock_ns):  # Source307b part 2
            if isinstance(executor, NativeProcessModelExecutor):
                result = executor.execute_with_process_observer(
                    model_request,
                    cpu_millicores=receipt.request.requested.cpu_millicores,
                    operation_id=receipt.request.operation_id,
                    process_observer=GlobalResourceNativeProcessObserver(
                        broker,
                        receipt,
                        containment=containment,
                        record_process_group=executor.process_group_recovery_supported,
                    ),
                    cancellation=cancellation,
                    on_stream_event=on_stream_event,
                )
            else:
                result = executor.execute(
                    model_request,
                    cancellation=cancellation,
                    on_stream_event=on_stream_event,
                )
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        terminal_now_ns = clock_ns()
        broker.recover_expired(now_ns=terminal_now_ns)
        if broker.lease_view(receipt.lease_id).status != "active":
            raise ModelProviderError(
                "stale_resource_lease",
                "model result completed after its fenced resource lease expired",
            )
        provider_id = executor.route.provider_id
        if (
            result.usage is not None
            and (
                provider_id in resource_request.provider_token_budget_by_provider
                or provider_id
                in resource_request.provider_cost_microunits_budget_by_provider
            )
        ):
            actual_cost = (
                result.usage.total_tokens
                * provider_cost_microunits_per_token.get(provider_id, 0)
            )
            if actual_cost > MAX_PROVIDER_QUOTA_VALUE:
                raise ModelProviderError(
                    "provider_quota_settlement_failed",
                    "observed provider cost exceeds the supported accounting bound",
                )
            try:
                broker.settle_provider_quota(
                    receipt,
                    provider_id=provider_id,
                    actual_tokens=result.usage.total_tokens,
                    actual_cost_microunits=actual_cost,
                    now_ns=terminal_now_ns,
                )
            except GlobalResourceBrokerError as settlement_error:
                raise ModelProviderError(
                    "provider_quota_settlement_failed",
                    "provider execution completed but quota settlement failed",
                ) from settlement_error
        return result
    except BaseException as error:
        had_execution_error = True
        primary_error = error
        raise
    finally:
        if terminal_now_ns is None:
            terminal_now_ns = clock_ns()
        # A control-state read may fail. Cleanup uses the already observed
        # outcome and must not poll that storage again before retiring activity.
        reason = (
            "cancelled" if isinstance(primary_error, ModelExecutionCancelled)
            else "completed" if primary_error is None else "model_execution_failed"
        )
        if provider_activity_bound and provider_activity_id is not None:
            try:
                _retry_resource_cleanup(broker.confirm_activity_stopped,
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=resource_request.owner_instance_id,
                    operation_id=resource_request.operation_id,
                    activity_kind="provider_request",
                    activity_id=provider_activity_id,
                    now_ns=terminal_now_ns,
                    reason=reason,
                )
            except (GlobalResourceBrokerError, sqlite3.Error) as activity_error:
                if primary_error is None:
                    primary_error = activity_error
                elif hasattr(primary_error, "add_note"):
                    primary_error.add_note(
                        "provider activity cleanup also failed"
                    )
        if release_receipt:
            try:
                _retry_resource_cleanup(broker.release,
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=resource_request.owner_instance_id,
                    operation_id=resource_request.operation_id,
                    now_ns=terminal_now_ns,
                    reason=reason,
                )
            except (GlobalResourceBrokerError, sqlite3.Error) as release_error:
                if primary_error is None:
                    primary_error = release_error
                if hasattr(primary_error, "add_note"):
                    primary_error.add_note(
                        "global resource lease release also failed"
                    )
        if primary_error is not None and not had_execution_error:
            raise ModelProviderError(
                "resource_release_failed",
                "model completed but its global resource ownership could not be closed",
            ) from primary_error


__all__ = [
    "GlobalResourceAdmissionDenied",
    "GlobalResourceLeaseGuard",
    "GlobalResourceNativeProcessObserver",
    "HarnessResourceGovernor",
    "ResourceGovernedModelExecutor",
]
