"""Frozen work-path orchestrator state for Agent-Rocko reviews.

This module composes existing authority/state modules into a single immutable path
that can be replayed from JSON-like mappings via ``to_dict`` / ``from_dict``.

Verification integration
------------------------
A path carries a ``verification`` authority whose state tracks the most recent
ownership-scoped verification outcome.  Verification starts neutral, and only a
successful verification with the current ownership scope may unlock review.
``record_verification`` is the immutable transition that records an outcome.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

from .assignment_authority import (
    AssignmentAuthorityState,
    AssignmentClaim,
    claim_assignment,
)
from .cancellation_authority import (
    CancellationAuthorityState,
    cancel as apply_cancellation_cancel,
    complete as apply_cancellation_complete,
)
from .conversation_authority import ConversationAuthorityState, start_session
from .contract_spine import ReceiptIdentity
from .evidence_authority import EvidenceAuthorityState, record_evidence
from .receipt_authority import ReceiptAuthorityRecord, ReceiptAuthorityState
from .operation_authority import OperationAuthorityState, ready, review as review_operation
from .operation_authority import run as run_operation
from .operation_authority import complete as complete_operation
from .operation_authority import stop as stop_operation
from .steering_authority import SteeringAuthorityState, record_review, record_steer, mark_steer_handled
from .verification_authority import (
    VerificationAuthorityState,
    verify_observation,
)
from .review_authority import (
    ReviewAuthorityState,
    ReviewBinding,
    ReviewVerdict,
    record_review_verdict,
)
from .supervision_authority import (
    SupervisionAuthorityState,
    apply_lifecycle_command as apply_supervision_lifecycle_command,
    observe_readiness as apply_supervision_readiness,
    recover_authority_state as recover_supervision_authority_state,
)
from .contract_spine import SessionIdentity, OperationIdentity


_INSPECTION_PATH_ALIASES = ("inspect", "inspect_paths", "inspection", "inspection_paths")


@dataclass(frozen=True)
class WorkPathRejection:
    """Structured rejection object for frozen path transitions."""

    state: "FrozenWorkPath"
    issues: tuple[Any, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "state": self.state.to_dict(),
            "issues": list(self.issues),
        }


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError("path payload must be a mapping")


def _coerce_session(value: Any) -> SessionIdentity:
    if isinstance(value, SessionIdentity):
        return value
    if isinstance(value, Mapping):
        return SessionIdentity(**dict(value))
    raise TypeError("session must be a SessionIdentity or mapping")


def _coerce_operation(value: Any) -> OperationIdentity:
    if isinstance(value, OperationIdentity):
        return value
    if isinstance(value, Mapping):
        return OperationIdentity(**dict(value))
    raise TypeError("operation must be an OperationIdentity or mapping")


def _coerce_receipt(value: Any) -> ReceiptIdentity:
    if isinstance(value, ReceiptIdentity):
        return value
    if isinstance(value, Mapping):
        return ReceiptIdentity(**dict(value))
    raise TypeError("receipt must be a ReceiptIdentity or mapping")


def _coerce_claim(value: Any) -> AssignmentClaim:
    if isinstance(value, AssignmentClaim):
        return value
    if isinstance(value, Mapping):
        return AssignmentClaim.from_dict(value)
    raise TypeError("assignment claim must be an AssignmentClaim or mapping")


def _coerce_paths(paths: Iterable[str] | None) -> tuple[str, ...]:
    if paths is None:
        return ()
    if isinstance(paths, str):
        paths = [paths]
    if not isinstance(paths, Iterable):
        raise TypeError("inspection paths must be iterable")

    normalized: list[str] = []
    for path in paths:
        if not isinstance(path, str) or not path.strip():
            raise TypeError("inspection paths must contain non-empty strings")
        candidate = path.strip().replace("\\", "/")
        if candidate.startswith("/") or (
            len(candidate) >= 2 and candidate[1] == ":"
        ):
            raise ValueError("inspection paths must be workspace-relative")
        parts = [part for part in candidate.split("/") if part and part != "."]
        if not parts or ".." in parts:
            raise ValueError(
                "inspection paths must be normalized workspace-relative paths"
            )
        normalized.append("/".join(parts))
    return tuple(dict.fromkeys(normalized))


def _identity_context(value: Any) -> tuple[Any, ...]:
    return tuple(
        getattr(value, field)
        for field in ("service_id", "build_id", "instance_id", "session_id")
    )


def _find_receipt_record(
    authority: ReceiptAuthorityState, receipt: ReceiptIdentity
) -> ReceiptAuthorityRecord | None:
    for record in authority.records:
        if record.receipt == receipt:
            return record
    return None


def _path_is_within(path: str, owned_path: str) -> bool:
    path = path.replace("\\", "/").strip("/")
    owned_path = owned_path.replace("\\", "/").strip("/")
    return path == owned_path or path.startswith(f"{owned_path}/")


def _validated_supervision(value: SupervisionAuthorityState) -> SupervisionAuthorityState:
    """Return a detached, structurally validated supervision state.

    The supervision authority owns the transition rules, but its state object
    intentionally exposes mutable mapping attributes.  Canonicalising the
    state at this boundary keeps a frozen work path from sharing those
    mappings and lets snapshot reconstruction apply the authority's own
    validation path consistently.
    """

    if not isinstance(value, SupervisionAuthorityState):
        raise TypeError("supervision must be a SupervisionAuthorityState")
    try:
        payload = value.to_dict()
        if not isinstance(payload, Mapping):
            raise TypeError("supervision state serialization must be a mapping")
        return SupervisionAuthorityState.from_dict(dict(payload))
    except (TypeError, ValueError) as exc:
        raise ValueError("supervision must be a valid SupervisionAuthorityState") from exc


@dataclass(frozen=True)
class FrozenWorkPath:
    """Immutable frozen path that carries all nested authorities.

    Attributes
    ----------
    chat:
        Chat/session authority state.
    inspection_paths:
        Ordered tuple of repository paths inspected for this assignment.
    work:
        Operation authority state for the owned operation.
    assignment:
        Assignment authority state, normally containing one claim.
    evidence:
        Evidence authority state.
    steering:
        Steering authority state for in-flight steer requests.
    cancellation:
        Cancellation authority state.
    verification:
        Verification authority state for the most recent ownership-scoped check.
    """

    chat: ConversationAuthorityState | None = None
    inspection_paths: tuple[str, ...] = ()
    work: OperationAuthorityState | None = None
    assignment: AssignmentAuthorityState = field(default_factory=AssignmentAuthorityState)
    evidence: EvidenceAuthorityState = field(default_factory=EvidenceAuthorityState)
    steering: SteeringAuthorityState = field(default_factory=SteeringAuthorityState)
    cancellation: CancellationAuthorityState = field(default_factory=CancellationAuthorityState)
    supervision: SupervisionAuthorityState = field(default_factory=SupervisionAuthorityState)
    verification: VerificationAuthorityState | None = None
    receipt_authority: ReceiptAuthorityState = field(default_factory=ReceiptAuthorityState)
    worker_identity: str | None = None
    review_authority: ReviewAuthorityState = field(default_factory=ReviewAuthorityState)

    def __post_init__(self) -> None:
        if self.chat is not None and not isinstance(self.chat, ConversationAuthorityState):
            raise TypeError("chat must be a ConversationAuthorityState")
        if self.work is not None and not isinstance(self.work, OperationAuthorityState):
            raise TypeError("work must be an OperationAuthorityState")
        if not isinstance(self.assignment, AssignmentAuthorityState):
            raise TypeError("assignment must be an AssignmentAuthorityState")
        if not isinstance(self.evidence, EvidenceAuthorityState):
            raise TypeError("evidence must be an EvidenceAuthorityState")
        if not isinstance(self.steering, SteeringAuthorityState):
            raise TypeError("steering must be a SteeringAuthorityState")
        if not isinstance(self.cancellation, CancellationAuthorityState):
            raise TypeError("cancellation must be a CancellationAuthorityState")
        if self.verification is not None and not isinstance(
            self.verification, VerificationAuthorityState
        ):
            raise TypeError("verification must be a VerificationAuthorityState or None")
        if not isinstance(self.receipt_authority, ReceiptAuthorityState):
            # A checkpoint may cross an import boundary (for example, when
            # the package is loaded once as ``src.agent_rocko`` and once as
            # ``agent_rocko``).  Preserve the authoritative shape while
            # canonicalising the foreign class instance into this module's
            # ReceiptAuthorityState rather than rejecting it by identity.
            try:
                receipt_authority = ReceiptAuthorityState.from_dict(
                    self.receipt_authority.to_dict()
                )
            except (AttributeError, TypeError, ValueError) as exc:
                raise TypeError(
                    "receipt_authority must be a ReceiptAuthorityState"
                ) from exc
            object.__setattr__(self, "receipt_authority", receipt_authority)
        if self.worker_identity is not None and (
            not isinstance(self.worker_identity, str) or not self.worker_identity
        ):
            raise TypeError("worker_identity must be a non-empty string or None")
        if not isinstance(self.review_authority, ReviewAuthorityState):
            raise TypeError("review_authority must be a ReviewAuthorityState")
        object.__setattr__(self, "supervision", _validated_supervision(self.supervision))
        if len(self.assignment.claims) > 1:
            raise ValueError("only one owned assignment may be claimed")
        object.__setattr__(self, "inspection_paths", _coerce_paths(self.inspection_paths))
        if self.work is not None:
            if self.chat is None:
                raise ValueError("work requires a chat identity")
            if not self.inspection_paths:
                raise ValueError("work requires at least one inspected path")
            if _identity_context(self.chat.session) != _identity_context(
                self.work.operation
            ):
                raise ValueError("chat and operation identity contexts must match")
        if self.assignment.claims and self.work is None:
            raise ValueError("assignment requires an operation")
        if self.assignment.claims and self.worker_identity is None:
            raise ValueError("assignment requires a durably bound worker identity")
        if self.worker_identity is not None and not self.assignment.claims:
            raise ValueError("worker identity requires an owned assignment")
        if self.evidence.evidence_records and not self.assignment.claims:
            raise ValueError("evidence requires an owned assignment")
        if self.verification is not None and self.work is not None:
            operation = self.work.operation
            receipt = self.verification.receipt
            if (
                _identity_context(operation) != _identity_context(receipt)
                or operation.operation_id != receipt.operation_id
            ):
                raise ValueError("verification receipt identity does not match operation")
        expected_cancellation = {
            "ready": "active",
            "running": "running",
            "paused": "paused",
            "reviewing": "reviewing",
            "completed": "completed",
            "stopped": "cancelled",
        }.get(self.operation_status, "active")
        if self.cancellation.status != expected_cancellation:
            raise ValueError(
                "cancellation status does not match operation status: "
                f"expected {expected_cancellation}, got {self.cancellation.status}"
            )
        if self.work is not None and self.work.status in {"reviewing", "completed"}:
            if not self.assignment.claims:
                raise ValueError("reviewed work requires an owned assignment")
            if not self.evidence.evidence_records:
                raise ValueError("reviewed work requires evidence")
            if any(record.stale for record in self.evidence.evidence_records.values()):
                raise ValueError("reviewed work cannot rely on stale evidence")
            if self.verification is None:
                raise ValueError(
                    "reviewed work requires successful ownership-scoped verification"
                )
            authority_record = _find_receipt_record(
                self.receipt_authority,
                self.verification.receipt,
            )
            if authority_record is None:
                raise ValueError(
                    "reviewed work requires successful ownership-scoped verification"
                )
            if authority_record.exit_code != 0:
                raise ValueError("reviewed work requires successful verification")
            owned_paths = next(iter(self.assignment.claims.values())).owned_paths
            if set(authority_record.owned_paths) != set(owned_paths):
                raise ValueError(
                    "verification ownership scope does not match the owned assignment"
                )
            if self.work.status == "completed":
                if self.review_authority.verdict is None:
                    raise ValueError("completed work requires an independent review verdict")
                if not self.review_authority.approved:
                    raise ValueError("completed work requires an approved review verdict")
                binding = self._review_binding()
                verdict = self.review_authority.verdict
                if (
                    verdict.worker_identity != binding.worker_identity
                    or verdict.assignment_id != binding.assignment_id
                    or verdict.verification_receipt_id != binding.verification_receipt_id
                    or verdict.evidence_ids != binding.evidence_ids
                ):
                    raise ValueError("review verdict bindings do not match current work")

    @property
    def completion_receipt(self) -> ReceiptIdentity | None:
        return None if self.work is None else self.work.completion_receipt

    @property
    def operation_status(self) -> str:
        return "idle" if self.work is None else self.work.status

    @property
    def can_continue_after_reload(self) -> bool:
        """Whether this path has a safe, reconciled restart continuation."""
        if (
            (self.work is not None and self.work.status in {"completed", "stopped"})
            or self.cancellation.status == "cancelled"
        ):
            return False

        targets = self.supervision.targets
        readiness = self.supervision.readiness_map
        if not isinstance(targets, Mapping) or not isinstance(readiness, Mapping):
            return False
        if set(targets) != set(readiness):
            return False
        if not targets:
            return True
        return all(
            targets.get(target_id) == "ready" and readiness.get(target_id) == "ready"
            for target_id in targets
        )

    @classmethod
    def recover_after_restart(
        cls,
        checkpoint: Any,
        current_evidence: Any = (),
        *,
        now: float | None = None,
    ) -> "FrozenWorkPath":
        """Restore a checkpoint and reconcile persisted supervision evidence."""
        path = cls.from_dict(checkpoint)
        try:
            result = recover_supervision_authority_state(
                path.supervision,
                current_evidence,
                now=now,
            )
        except (TypeError, ValueError):
            # Recovery evidence is an external restart boundary.  Preserve the
            # authority's conservative outcome even when its envelope cannot be
            # structurally interpreted; malformed evidence must never unlock a
            # persisted target.
            result = recover_supervision_authority_state(
                path.supervision,
                [object()],
                now=None,
            )
        if not result.get("ok", False):
            recovered_payload = SupervisionAuthorityState(
                targets={target_id: "degraded" for target_id in path.supervision.targets},
                readiness_map={target_id: "unknown" for target_id in path.supervision.targets},
                schema_version=path.supervision.schema_version,
            ).to_dict()
        else:
            recovered_payload = result.get("state")
            if not isinstance(recovered_payload, Mapping):
                recovered_payload = SupervisionAuthorityState().to_dict()
        recovered_supervision = SupervisionAuthorityState.from_dict(recovered_payload)
        return replace(path, supervision=recovered_supervision)

    @property
    def can_complete(self) -> bool:
        if self.work is None or self.work.status != "reviewing":
            return False
        if self.cancellation.status != "reviewing":
            return False
        if not self.assignment.claims or not self.evidence.evidence_records:
            return False
        if any(record.stale for record in self.evidence.evidence_records.values()):
            return False
        return self.steering.complete_allowed and self.review_authority.approved

    def start_chat(
        self,
        session: SessionIdentity | Mapping[str, Any],
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Start the chat authority for this path."""
        normalized_session = _coerce_session(session)
        if self.chat is not None:
            return None, WorkPathRejection(self, ("chat is already established",))
        initial = ConversationAuthorityState(session=normalized_session)
        next_state, rejection = start_session(initial)
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        return replace(self, chat=next_state), None

    def walk_chat(
        self,
        session: SessionIdentity | Mapping[str, Any],
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Alias for stage-one chat walk transition."""
        return self.start_chat(session)

    def record_inspection(
        self,
        paths: Iterable[str] | None,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Record repository inspection paths for this path."""
        if self.chat is None or self.chat.status != "active":
            return None, WorkPathRejection(
                self, ("active chat is required before inspection",)
            )
        if self.work is not None:
            return None, WorkPathRejection(
                self, ("inspection cannot be replaced after work begins",)
            )
        try:
            normalized = _coerce_paths(paths)
        except (TypeError, ValueError) as exc:
            return None, WorkPathRejection(self, (str(exc),))
        if not normalized:
            return None, WorkPathRejection(
                self, ("at least one inspection path is required",)
            )
        return replace(self, inspection_paths=normalized), None

    def walk_inspect(
        self,
        paths: Iterable[str] | None,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Alias for inspection walk transition."""
        return self.record_inspection(paths)

    def start_operation(
        self,
        operation: OperationIdentity | Mapping[str, Any],
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Create a new operation and move it to ready state."""
        if self.work is not None:
            return None, WorkPathRejection(self, ("operation is already established",))
        if self.chat is None or self.chat.status != "active":
            return None, WorkPathRejection(
                self, ("active chat is required before work",)
            )
        if not self.inspection_paths:
            return None, WorkPathRejection(
                self, ("inspection is required before work",)
            )
        normalized_operation = _coerce_operation(operation)
        if _identity_context(self.chat.session) != _identity_context(
            normalized_operation
        ):
            return None, WorkPathRejection(
                self, ("chat and operation identity contexts must match",)
            )
        operation_state = OperationAuthorityState(operation=normalized_operation)
        next_state, rejection = ready(operation_state)
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        return replace(
            self,
            work=next_state,
            cancellation=CancellationAuthorityState(status="active"),
        ), None

    def walk_work(
        self,
        operation: OperationIdentity | Mapping[str, Any],
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Alias for work-walk transition."""
        return self.start_operation(operation)

    def run_operation(self) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Run an operation once it is ready."""
        if self.work is None:
            return None, WorkPathRejection(self, ("operation is required",))
        next_state, rejection = run_operation(self.work)
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        return replace(
            self,
            work=next_state,
            cancellation=CancellationAuthorityState(status="running"),
        ), None

    def claim_owned_assignment(
        self,
        claim: AssignmentClaim | Mapping[str, Any],
        worker_identity: str | None = None,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Claim exactly one assignment for this path."""
        if len(self.assignment.claims) >= 1:
            return None, WorkPathRejection(self, ("already owns one assignment",))
        if self.work is None or self.work.status != "running":
            return None, WorkPathRejection(
                self, ("a running operation is required before assignment",)
            )
        normalized = _coerce_claim(claim)
        if worker_identity is None:
            worker_identity = f"worker:{normalized.assignment_id}"
        if not isinstance(worker_identity, str) or not worker_identity:
            return None, WorkPathRejection(self, ("worker_identity must be a non-empty string",))
        next_assignment, rejection = claim_assignment(self.assignment, normalized)
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        return replace(
            self, assignment=next_assignment, worker_identity=worker_identity
        ), None

    def record_verification(
        self,
        observation: VerificationAuthorityState | Mapping[str, Any],
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Immutable transition that records a verification outcome.

        The observation is validated by the verification authority against the
        exact command text, exit outcome, watched paths, and ownership scope.
        A rejected observation returns a structured rejection without mutating
        this path.  Recording an outcome does not by itself unlock review:
        only a successful (exit code 0) verification whose ownership scope
        matches the currently owned assignment may satisfy the review gate.
        """
        if self.work is None or self.work.status != "running":
            return None, WorkPathRejection(
                self, ("a running operation is required before verification",)
            )
        if not self.assignment.claims:
            return None, WorkPathRejection(
                self, ("an owned assignment is required before verification",)
            )
        if not self.evidence.evidence_records:
            return None, WorkPathRejection(
                self, ("evidence is required before verification",)
            )
        next_state, rejection = verify_observation(
            observation,
            receipt_authority=self.receipt_authority,
            operation=self.work.operation,
        )
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        return replace(self, verification=next_state), None

    def record_evidence(
        self,
        evidence_id: str,
        watch_paths: Iterable[str],
        creating_receipt_id: str,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Attach an evidence record to this path."""
        if self.work is None or self.work.status != "running":
            return None, WorkPathRejection(
                self, ("a running operation is required before evidence",)
            )
        if not self.assignment.claims:
            return None, WorkPathRejection(
                self, ("an owned assignment is required before evidence",)
            )
        try:
            watch_paths = _coerce_paths(watch_paths)
        except (TypeError, ValueError) as exc:
            return None, WorkPathRejection(self, (str(exc),))
        owned_paths = next(iter(self.assignment.claims.values())).owned_paths
        if any(
            not any(_path_is_within(path, owned) for owned in owned_paths)
            for path in watch_paths
        ):
            return None, WorkPathRejection(
                self, ("evidence paths must stay within the owned assignment",)
            )
        try:
            next_evidence = record_evidence(
                self.evidence,
                evidence_id=evidence_id,
                watch_paths=watch_paths,
                creating_receipt_id=creating_receipt_id,
            )
        except (TypeError, ValueError) as exc:
            return None, WorkPathRejection(self, (str(exc),))
        return replace(self, evidence=next_evidence, verification=None), None

    def review(self) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Move operation into review state."""
        if self.work is None:
            return None, WorkPathRejection(self, ("operation is required",))
        if not self.assignment.claims:
            return None, WorkPathRejection(
                self, ("owned assignment is required before review",)
            )
        if self.verification is None:
            return None, WorkPathRejection(
                self,
                ("successful ownership-scoped verification is required before review",),
            )
        verification_state, verification_rejection = verify_observation(
            self.verification,
            receipt_authority=self.receipt_authority,
            operation=self.work.operation,
        )
        if verification_rejection is not None:
            return None, WorkPathRejection(self, tuple(verification_rejection.issues))
        if verification_state is None:
            return None, WorkPathRejection(
                self,
                ("verification authority returned no accepted state",),
            )
        authority_record = _find_receipt_record(
            self.receipt_authority, verification_state.receipt
        )
        if authority_record is None:
            return None, WorkPathRejection(
                self,
                ("reviewed work requires successful ownership-scoped verification",),
            )
        if self.work is not None and (
            _identity_context(self.work.operation)
            != _identity_context(verification_state.receipt)
            or self.work.operation.operation_id != verification_state.receipt.operation_id
        ):
            return None, WorkPathRejection(
                self, ("verification receipt identity does not match operation",)
            )
        owned_paths = next(iter(self.assignment.claims.values())).owned_paths
        if set(authority_record.owned_paths) != set(owned_paths):
            return None, WorkPathRejection(
                self,
                ("verification ownership scope does not match the owned assignment",),
            )
        if not self.evidence.evidence_records:
            return None, WorkPathRejection(
                self, ("fresh evidence is required before review",)
            )
        if any(record.stale for record in self.evidence.evidence_records.values()):
            return None, WorkPathRejection(
                self, ("stale evidence cannot enter review",)
            )
        next_state, rejection = review_operation(self.work)
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        # Review state is entered before the independent reviewer records a
        # verdict; completion remains locked until record_review_verdict().
        return replace(
            self,
            work=next_state,
            steering=record_review(self.steering),
            cancellation=CancellationAuthorityState(status="reviewing"),
        ), None

    def _review_binding(self) -> ReviewBinding:
        if not self.assignment.claims or self.worker_identity is None or self.verification is None:
            raise ValueError("worker assignment and verification are required for review")
        claim = next(iter(self.assignment.claims.values()))
        return ReviewBinding(
            worker_identity=self.worker_identity,
            assignment_id=claim.assignment_id,
            verification_receipt_id=self.verification.receipt.receipt_id,
            evidence_ids=tuple(self.evidence.evidence_records),
        )

    def record_review_verdict(
        self,
        verdict: ReviewVerdict | Mapping[str, Any],
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Record the one independent verdict that can unlock completion."""
        if self.work is None or self.work.status != "reviewing":
            return None, WorkPathRejection(self, ("reviewing work is required before a verdict",))
        if any(record.stale for record in self.evidence.evidence_records.values()):
            return None, WorkPathRejection(self, ("stale evidence cannot be reviewed",))
        try:
            binding = self._review_binding()
        except ValueError as exc:
            return None, WorkPathRejection(self, (str(exc),))
        next_authority, rejection = record_review_verdict(
            self.review_authority, verdict, binding
        )
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        return replace(self, review_authority=next_authority), None

    def walk_check(
        self,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Alias for check/review walk transition."""
        return self.review()

    def complete(self, receipt: ReceiptIdentity | Mapping[str, Any]) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Complete the path with a full receipt.

        Completion is blocked when a steer is waiting or cancellation is terminal.
        """
        if not self.can_complete:
            return None, WorkPathRejection(
                self,
                ("reviewed work with fresh evidence and handled steering is required",),
            )
        normalized_receipt = _coerce_receipt(receipt)
        next_state, rejection = complete_operation(self.work, normalized_receipt)
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        next_cancellation, cancellation_rejection = apply_cancellation_complete(
            self.cancellation
        )
        if cancellation_rejection is not None:
            return None, WorkPathRejection(
                self, tuple(cancellation_rejection.issues)
            )
        return replace(
            self,
            work=next_state,
            cancellation=next_cancellation,
        ), None

    def walk_receipt(
        self,
        receipt: ReceiptIdentity | Mapping[str, Any],
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Alias for completion with a full receipt."""
        return self.complete(receipt)

    def record_steer(
        self,
        steer_id: str,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        try:
            next_steering = record_steer(self.steering, steer_id)
        except (TypeError, ValueError) as exc:
            return None, WorkPathRejection(self, (str(exc),))
        return replace(self, steering=next_steering), None

    def handle_steer(
        self,
        steer_id: str,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        try:
            next_steering = mark_steer_handled(self.steering, steer_id)
        except (TypeError, ValueError) as exc:
            return None, WorkPathRejection(self, (str(exc),))
        return replace(self, steering=next_steering), None

    def review_steers(self) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        try:
            next_steering = record_review(self.steering)
        except (TypeError, ValueError) as exc:
            return None, WorkPathRejection(self, (str(exc),))
        return replace(self, steering=next_steering), None

    def cancel(self) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        if self.work is None:
            return None, WorkPathRejection(self, ("operation is required",))
        if self.work.status not in {"running", "reviewing", "paused"}:
            return None, WorkPathRejection(
                self, (f"operation status {self.work.status} cannot be cancelled",)
            )
        current_cancellation = CancellationAuthorityState(status=self.work.status)
        next_state, rejection = apply_cancellation_cancel(current_cancellation)
        if rejection is not None:
            return None, WorkPathRejection(self, tuple(rejection.issues))
        next_work, work_rejection = stop_operation(self.work)
        if work_rejection is not None:
            return None, WorkPathRejection(self, tuple(work_rejection.issues))
        return replace(self, work=next_work, cancellation=next_state), None

    def apply_lifecycle_command(
        self,
        command: Any,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Apply a supervision lifecycle command without mutating this path."""
        result = apply_supervision_lifecycle_command(self.supervision, command)
        if result.get("ok"):
            next_supervision = SupervisionAuthorityState.from_dict(result["state"])
            return replace(self, supervision=next_supervision), None
        return None, WorkPathRejection(self, tuple(result.get("issues", ())))

    def observe_readiness(
        self,
        observation: Any,
    ) -> tuple["FrozenWorkPath", None] | tuple[None, WorkPathRejection]:
        """Apply a supervision readiness observation without mutating this path."""
        result = apply_supervision_readiness(self.supervision, observation)
        if result.get("ok"):
            next_supervision = SupervisionAuthorityState.from_dict(result["state"])
            return replace(self, supervision=next_supervision), None
        return None, WorkPathRejection(self, tuple(result.get("issues", ())))

    def to_dict(self) -> dict[str, Any]:
        """Serialize the full path state for deterministic checkpointing."""
        payload: dict[str, Any] = {
            "chat": None if self.chat is None else self.chat.to_dict(),
            "inspect": {"paths": list(self.inspection_paths)},
            "work": None if self.work is None else self.work.to_dict(),
            "assignment": self.assignment.to_dict(),
            "evidence": self.evidence.to_dict(),
            "check": {
                "steering": self.steering.to_dict(),
                "cancellation": self.cancellation.to_dict(),
            },
            "supervision": self.supervision.to_dict(),
            "operation_status": self.operation_status,
            "can_continue_after_reload": (
                self.can_continue_after_reload
            ),
            "receipt_ids": [
                self.completion_receipt.receipt_id
            ] if self.completion_receipt is not None else [],
        }
        payload["session"] = None if self.chat is None else self.chat.session.as_dict()
        payload["receipt"] = None if self.completion_receipt is None else self.completion_receipt.as_dict()
        payload["inspection_paths"] = list(self.inspection_paths)

        # Compatibility aliases expected by callers that inspect flattened keys.
        payload["chat_authority"] = payload["chat"]
        payload["inspect_authority"] = payload["inspect"]
        payload["work_authority"] = payload["work"]
        payload["assignment_authority"] = payload["assignment"]
        payload["evidence_authority"] = payload["evidence"]
        payload["check_authority"] = payload["check"]
        payload["steering_authority"] = payload["check"]["steering"]
        payload["cancellation_authority"] = payload["check"]["cancellation"]
        payload["supervision_authority"] = payload["supervision"]
        payload["receipt_authority"] = self.receipt_authority.to_dict()
        payload["receipt_authority_state"] = payload["receipt_authority"]
        payload["verification"] = (
            None
            if self.verification is None
            else self.verification.to_dict()
        )
        payload["verification_authority"] = payload["verification"]
        payload["worker_identity"] = self.worker_identity
        payload["review_authority"] = self.review_authority.to_dict()
        return payload

    @classmethod
    def from_dict(cls, value: Any) -> "FrozenWorkPath":
        """Recreate a path from its ``to_dict`` round-trip payload."""
        if isinstance(value, FrozenWorkPath):
            return value
        payload = _as_mapping(value)

        chat_payload = payload.get("chat")
        if chat_payload is None and payload.get("chat_authority") is not None:
            chat_payload = payload.get("chat_authority")
        if chat_payload is not None and not isinstance(chat_payload, Mapping):
            raise TypeError("chat must be absent or mapping")
        chat_state = (
            None
            if chat_payload is None
            else ConversationAuthorityState.from_dict(chat_payload)
        )

        # Accept inspection paths from multiple historical key names.
        raw_inspection = payload.get("inspection_paths")
        if raw_inspection is None:
            inspect_payload = payload.get("inspect")
            if isinstance(inspect_payload, Mapping):
                raw_inspection = inspect_payload.get("paths")
            if raw_inspection is None:
                raw_inspection = inspect_payload
        if raw_inspection is None:
            for key in _INSPECTION_PATH_ALIASES:
                candidate = payload.get(key)
                if candidate is not None:
                    raw_inspection = candidate
                    break
        if isinstance(raw_inspection, Mapping) and "paths" in raw_inspection:
            raw_inspection = raw_inspection.get("paths")
        inspection_paths = _coerce_paths(raw_inspection)

        work_payload = payload.get("work")
        if work_payload is None and payload.get("work_authority") is not None:
            work_payload = payload.get("work_authority")
        work_state = None if work_payload is None else OperationAuthorityState.from_dict(work_payload)

        assignment_payload = payload.get("assignment")
        if assignment_payload is None and payload.get("assignment_authority") is not None:
            assignment_payload = payload.get("assignment_authority")
        assignment_state = AssignmentAuthorityState.from_dict(
            {} if assignment_payload is None else assignment_payload
        )
        if len(assignment_state.claims) > 1:
            raise ValueError(
                "snapshot contains multiple owned assignments; refusing data loss"
            )

        evidence_payload = payload.get("evidence")
        if evidence_payload is None and payload.get("evidence_authority") is not None:
            evidence_payload = payload.get("evidence_authority")
        evidence_state = EvidenceAuthorityState.from_dict({} if evidence_payload is None else evidence_payload)

        check_payload = payload.get("check")
        if check_payload is None and payload.get("check_authority") is not None:
            check_payload = payload.get("check_authority")
        check_payload = {} if check_payload is None else check_payload
        if not isinstance(check_payload, Mapping):
            raise TypeError("check must be a mapping")

        steering_payload = check_payload.get("steering")
        if steering_payload is None and payload.get("steering_authority") is not None:
            steering_payload = payload.get("steering_authority")
        steering_state = SteeringAuthorityState.from_dict(
            {} if steering_payload is None else steering_payload
        )

        cancellation_payload = check_payload.get("cancellation")
        if cancellation_payload is None and payload.get("cancellation_authority") is not None:
            cancellation_payload = payload.get("cancellation_authority")
        cancellation_state = CancellationAuthorityState.from_dict(
            {} if cancellation_payload is None else cancellation_payload
        )

        supervision_payload = payload.get("supervision")
        if supervision_payload is None and payload.get("supervision_authority") is not None:
            supervision_payload = payload.get("supervision_authority")
        supervision_state = (
            SupervisionAuthorityState()
            if supervision_payload is None
            else SupervisionAuthorityState.from_dict(supervision_payload)
        )

        verification_payload = payload.get("verification")
        if (
            verification_payload is None
            and payload.get("verification_authority") is not None
        ):
            verification_payload = payload.get("verification_authority")
        verification_state = (
            None
            if verification_payload is None
            else VerificationAuthorityState.from_dict(verification_payload)
        )
        receipt_authority_payload = payload.get("receipt_authority")
        if (
            receipt_authority_payload is None
            and payload.get("receipt_authority_state") is not None
        ):
            receipt_authority_payload = payload.get("receipt_authority_state")
        receipt_authority_state = (
            ReceiptAuthorityState()
            if receipt_authority_payload is None
            else ReceiptAuthorityState.from_dict(receipt_authority_payload)
        )
        review_authority_payload = payload.get("review_authority")
        review_authority_state = (
            ReviewAuthorityState()
            if review_authority_payload is None
            else ReviewAuthorityState.from_dict(review_authority_payload)
        )

        return cls(
            chat=chat_state,
            inspection_paths=inspection_paths,
            work=work_state,
            assignment=assignment_state,
            evidence=evidence_state,
            steering=steering_state,
            cancellation=cancellation_state,
            supervision=supervision_state,
            verification=verification_state,
            receipt_authority=receipt_authority_state,
            worker_identity=payload.get("worker_identity"),
            review_authority=review_authority_state,
        )


def to_dict(value: FrozenWorkPath | Mapping[str, Any]) -> dict[str, Any]:
    """Module helper for duck-typed path snapshot serialization."""
    path = value if isinstance(value, FrozenWorkPath) else FrozenWorkPath.from_dict(value)
    return path.to_dict()


def from_dict(value: Any) -> FrozenWorkPath:
    """Module helper for duck-typed path snapshot reconstruction."""
    if isinstance(value, FrozenWorkPath):
        return value
    return FrozenWorkPath.from_dict(value)


__all__ = [
    "WorkPathRejection",
    "FrozenWorkPath",
    "from_dict",
    "to_dict",
]
