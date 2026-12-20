"""Restartable composition for one repository-work vertical slice.

This module deliberately does not introduce another operation lifecycle.  The
existing :class:`FrozenWorkPath` remains authoritative for inspection,
assignment, evidence, verification, review, and completion.  This composition
keeps the associated control workspace, retained worker, mailbox, artifacts,
and client projection in one atomically persisted checkpoint.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable

from .bounded_json import BoundedJsonError, read_bounded_json
from .assignment_authority import AssignmentClaim
from .connection_authority import (
    CONNECTION_APPLIED,
    CONNECTION_DUPLICATE,
    replace_snapshot,
)
from .contract_spine import (
    CONNECTION_SCHEMA_VERSION,
    CONTROL_WORKSPACE_SCHEMA_VERSION,
    ArtifactIdentity,
    AgentMailboxSnapshot,
    ConnectionCursor,
    ConnectionSnapshot,
    ControlWorkspaceEntry,
    ControlWorkspaceSnapshot,
    OperationIdentity,
    ReceiptIdentity,
    RetainedAgentHandle,
    SessionIdentity,
)
from .control_workspace_authority import (
    CONTROL_WORKSPACE_APPLIED,
    CONTROL_WORKSPACE_DUPLICATE,
    create_control_workspace,
    put_control_entry,
)
from .contract_spine.json_value import encoded_json_size
from .receipt_authority import admit_receipt
from .retained_agent_authority import (
    RETAINED_AGENT_APPLIED,
    admit_retained_agent,
    create_agent_mailbox,
    enqueue_agent_message,
    transition_agent_message,
    transition_retained_agent,
)
from .review_authority import ReviewVerdict
from .work_path import FrozenWorkPath, WorkPathRejection


REPOSITORY_VERTICAL_SLICE_SCHEMA_VERSION = 1
MAX_REPOSITORY_SLICE_ARTIFACTS = 256
MAX_REPOSITORY_SLICE_ARTIFACT_BYTES = 262_144
_SLICE_FIELDS = (
    "schema_version",
    "path",
    "workspace",
    "worker",
    "mailbox",
    "connection",
    "artifacts",
)


def _identity_context(value: Any) -> tuple[Any, ...]:
    return tuple(
        getattr(value, field)
        for field in ("service_id", "build_id", "instance_id", "session_id")
    )


def _coerce_artifact(value: ArtifactIdentity | Mapping[str, Any]) -> ArtifactIdentity:
    if isinstance(value, ArtifactIdentity):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("artifact must be an ArtifactIdentity or mapping")
    return ArtifactIdentity(**dict(value))


def _coerce_operation(value: OperationIdentity | Mapping[str, Any]) -> OperationIdentity:
    if isinstance(value, OperationIdentity):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("operation must be an OperationIdentity or mapping")
    return OperationIdentity(**dict(value))


def _coerce_receipt(value: ReceiptIdentity | Mapping[str, Any]) -> ReceiptIdentity:
    if isinstance(value, ReceiptIdentity):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("receipt must be a ReceiptIdentity or mapping")
    return ReceiptIdentity(**dict(value))


def _path_transition(
    path: FrozenWorkPath,
    transition: Callable[[FrozenWorkPath], tuple[FrozenWorkPath | None, WorkPathRejection | None]],
) -> FrozenWorkPath:
    next_path, rejection = transition(path)
    if rejection is not None:
        raise ValueError("; ".join(str(issue) for issue in rejection.issues))
    if next_path is None:
        raise RuntimeError("accepted work-path transition returned no state")
    return next_path


def _workspace_put(
    workspace: ControlWorkspaceSnapshot,
    *,
    key: str,
    value_type: str,
    value: Any,
) -> ControlWorkspaceSnapshot:
    entry = ControlWorkspaceEntry(
        schema_version=CONTROL_WORKSPACE_SCHEMA_VERSION,
        key=key,
        value_type=value_type,
        value=value,
        source_event=None,
    )
    outcome = put_control_entry(
        workspace, entry, expected_revision=workspace.revision
    )
    if outcome.status not in (
        CONTROL_WORKSPACE_APPLIED,
        CONTROL_WORKSPACE_DUPLICATE,
    ):
        raise ValueError(f"control workspace rejected {key!r}: {outcome.reason}")
    return outcome.snapshot


def _artifact_for_operation(
    artifact: ArtifactIdentity, operation: OperationIdentity
) -> None:
    if _identity_context(artifact) != _identity_context(operation):
        raise ValueError("artifact identity context does not match operation")
    if artifact.operation_id != operation.operation_id:
        raise ValueError("artifact operation_id does not match operation")


def _project_state(
    path: FrozenWorkPath,
    workspace: ControlWorkspaceSnapshot,
    worker: RetainedAgentHandle | None,
    mailbox: AgentMailboxSnapshot | None,
    artifacts: Sequence[ArtifactIdentity],
) -> dict[str, Any]:
    """Build the complete transport-neutral client projection."""

    verdict = path.review_authority.verdict
    verification = path.verification
    completion = path.completion_receipt
    mailbox_messages = () if mailbox is None else mailbox.messages
    return {
        "operation_status": path.operation_status,
        "operation_id": (
            None if path.work is None else path.work.operation.operation_id
        ),
        "can_continue_after_reload": path.can_continue_after_reload,
        "inspection_paths": list(path.inspection_paths),
        "workspace": {
            "workspace_id": workspace.workspace_id,
            "revision": workspace.revision,
            "keys": [entry.key for entry in workspace.entries],
        },
        "worker": (
            None
            if worker is None
            else {
                "agent_id": worker.agent_id,
                "role": worker.role,
                "status": worker.status,
                "revision": worker.revision,
                "checkpoint_id": worker.checkpoint_id,
            }
        ),
        "mailbox": (
            None
            if mailbox is None
            else {
                "revision": mailbox.revision,
                "next_sequence": mailbox.next_sequence,
                "messages": [
                    {
                        "message_id": message.message_id,
                        "message_type": message.message_type,
                        "state": message.state,
                        "sequence": message.sequence,
                    }
                    for message in mailbox_messages
                ],
            }
        ),
        "artifacts": [artifact.as_dict() for artifact in artifacts],
        "verification_receipt_id": (
            None if verification is None else verification.receipt.receipt_id
        ),
        "review_verdict": None if verdict is None else verdict.verdict,
        "reviewer_identity": (
            None if verdict is None else verdict.reviewer_identity
        ),
        "completion_receipt_id": (
            None if completion is None else completion.receipt_id
        ),
    }


@dataclass(frozen=True)
class RepositoryVerticalSlice:
    """One coherent, checkpointable repository-work composition."""

    schema_version: int
    path: FrozenWorkPath
    workspace: ControlWorkspaceSnapshot
    worker: RetainedAgentHandle | None
    mailbox: AgentMailboxSnapshot | None
    connection: ConnectionSnapshot
    artifacts: tuple[ArtifactIdentity, ...] = ()

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != REPOSITORY_VERTICAL_SLICE_SCHEMA_VERSION
        ):
            raise ValueError(
                "schema_version must equal "
                f"{REPOSITORY_VERTICAL_SLICE_SCHEMA_VERSION}"
            )
        if not isinstance(self.path, FrozenWorkPath):
            raise TypeError("path must be a FrozenWorkPath")
        object.__setattr__(
            self, "workspace", ControlWorkspaceSnapshot.from_dict(self.workspace)
        )
        object.__setattr__(
            self, "connection", ConnectionSnapshot.from_dict(self.connection)
        )
        if self.worker is not None:
            object.__setattr__(
                self, "worker", RetainedAgentHandle.from_dict(self.worker)
            )
        if self.mailbox is not None:
            object.__setattr__(
                self, "mailbox", AgentMailboxSnapshot.from_dict(self.mailbox)
            )
        object.__setattr__(
            self,
            "artifacts",
            tuple(_coerce_artifact(item) for item in self.artifacts),
        )
        if len(self.artifacts) > MAX_REPOSITORY_SLICE_ARTIFACTS:
            raise ValueError(
                "artifacts exceeds the bounded vertical-slice artifact count"
            )
        if encoded_json_size(
            [artifact.as_dict() for artifact in self.artifacts]
        ) > MAX_REPOSITORY_SLICE_ARTIFACT_BYTES:
            raise ValueError(
                "artifacts exceeds the bounded vertical-slice artifact bytes"
            )

        if self.path.chat is None or self.path.chat.status != "active":
            raise ValueError("vertical slice requires one active chat authority")
        session = self.path.chat.session
        for name, candidate in (
            ("workspace", self.workspace.session),
            ("connection", self.connection.session),
        ):
            if _identity_context(candidate) != _identity_context(session):
                raise ValueError(f"{name} session does not match work path")
        if (self.worker is None) != (self.mailbox is None):
            raise ValueError("worker and mailbox must be present together")
        if (self.path.work is None) != (self.worker is None):
            raise ValueError("work path and retained worker must be present together")
        if self.worker is not None and self.mailbox is not None:
            if _identity_context(self.worker.session) != _identity_context(session):
                raise ValueError("worker session does not match work path")
            if _identity_context(self.mailbox.session) != _identity_context(session):
                raise ValueError("mailbox session does not match work path")
            if self.mailbox.owner_agent_id != self.worker.agent_id:
                raise ValueError("mailbox owner does not match retained worker")
            if not self.path.assignment.claims:
                raise ValueError("retained worker requires an owned assignment")
            if self.path.worker_identity != self.worker.agent_id:
                raise ValueError("retained worker does not match assignment authority")
        seen_artifacts: set[str] = set()
        for artifact in self.artifacts:
            if _identity_context(artifact) != _identity_context(session):
                raise ValueError("artifact session does not match work path")
            if artifact.artifact_id in seen_artifacts:
                raise ValueError(f"duplicate artifact_id {artifact.artifact_id!r}")
            seen_artifacts.add(artifact.artifact_id)
        if self.path.work is not None:
            for artifact in self.artifacts:
                _artifact_for_operation(artifact, self.path.work.operation)
        if self.path.inspection_paths and not self.artifacts:
            raise ValueError("recorded inspection requires an inspection artifact")

        workspace_keys = {entry.key for entry in self.workspace.entries}
        required_keys = {"repository.root"}
        if self.path.inspection_paths:
            required_keys.add("inspection.artifact")
        if self.path.work is not None:
            required_keys.add("assignment.claim")
        if self.path.evidence.evidence_records:
            required_keys.add("worker.result")
            if self.worker is None or self.worker.status not in (
                "completed",
                "released",
            ):
                raise ValueError("recorded worker evidence requires a completed worker")
        if self.path.verification is not None:
            required_keys.add("verification.observation")
        if self.path.review_authority.verdict is not None:
            required_keys.add("review.verdict")
        if self.path.operation_status == "completed":
            required_keys.add("completion.receipt")
            if self.worker is None or self.worker.status != "released":
                raise ValueError("completed work requires a released retained worker")
        elif self.worker is not None and self.worker.status == "released":
            raise ValueError("released retained worker requires completed work")
        missing_workspace_keys = sorted(required_keys - workspace_keys)
        if missing_workspace_keys:
            raise ValueError(
                "control workspace is missing required keys: "
                + ", ".join(missing_workspace_keys)
            )
        if self.worker is not None and self.worker.status in ("completed", "released"):
            if self.mailbox is None:
                raise ValueError("completed worker requires a mailbox")
            if not any(
                message.message_type == "assignment"
                and message.state == "acknowledged"
                for message in self.mailbox.messages
            ):
                raise ValueError("completed worker requires an acknowledged assignment")

        actual_state = self.connection.as_dict()["state"]
        expected_state = self._project_state()
        if actual_state != expected_state:
            raise ValueError("connection projection is stale or inconsistent")

    @classmethod
    def create(
        cls,
        session: SessionIdentity | Mapping[str, Any],
        *,
        repository_root: str,
        workspace_id: str = "repository-work",
        generation: int = 1,
    ) -> "RepositoryVerticalSlice":
        normalized_session = (
            session
            if isinstance(session, SessionIdentity)
            else SessionIdentity(**dict(session))
        )
        if not isinstance(repository_root, str) or not repository_root.strip():
            raise ValueError("repository_root must be a nonempty string")
        path = _path_transition(
            FrozenWorkPath(), lambda current: current.walk_chat(normalized_session)
        )
        workspace = create_control_workspace(normalized_session, workspace_id)
        workspace = _workspace_put(
            workspace,
            key="repository.root",
            value_type="text",
            value=repository_root,
        )
        connection = ConnectionSnapshot(
            schema_version=CONNECTION_SCHEMA_VERSION,
            session=normalized_session,
            cursor=ConnectionCursor(CONNECTION_SCHEMA_VERSION, generation, 0),
            state=_project_state(path, workspace, None, None, ()),
        )
        return cls(
            schema_version=REPOSITORY_VERTICAL_SLICE_SCHEMA_VERSION,
            path=path,
            workspace=workspace,
            worker=None,
            mailbox=None,
            connection=connection,
            artifacts=(),
        )

    @property
    def session(self) -> SessionIdentity:
        if self.path.chat is None:
            raise RuntimeError("vertical slice has no active chat")
        return self.path.chat.session

    def _project_state(self) -> dict[str, Any]:
        return _project_state(
            self.path,
            self.workspace,
            self.worker,
            self.mailbox,
            self.artifacts,
        )

    def _advance(
        self,
        *,
        path: FrozenWorkPath | None = None,
        workspace: ControlWorkspaceSnapshot | None = None,
        worker: RetainedAgentHandle | None | object = ...,
        mailbox: AgentMailboxSnapshot | None | object = ...,
        artifacts: Sequence[ArtifactIdentity] | None = None,
        generation: int | None = None,
        reset_sequence: bool = False,
    ) -> "RepositoryVerticalSlice":
        next_path = self.path if path is None else path
        next_workspace = self.workspace if workspace is None else workspace
        next_worker = self.worker if worker is ... else worker
        next_mailbox = self.mailbox if mailbox is ... else mailbox
        next_artifacts = self.artifacts if artifacts is None else tuple(artifacts)
        next_generation = (
            self.connection.cursor.generation if generation is None else generation
        )
        next_sequence = 0 if reset_sequence else self.connection.cursor.sequence + 1

        connection = ConnectionSnapshot(
            schema_version=CONNECTION_SCHEMA_VERSION,
            session=self.session,
            cursor=ConnectionCursor(
                CONNECTION_SCHEMA_VERSION, next_generation, next_sequence
            ),
            state=_project_state(
                next_path,
                next_workspace,
                next_worker,
                next_mailbox,
                next_artifacts,
            ),
        )
        return type(self)(
            schema_version=self.schema_version,
            path=next_path,
            workspace=next_workspace,
            worker=next_worker,
            mailbox=next_mailbox,
            connection=connection,
            artifacts=next_artifacts,
        )

    def record_repository_inspection(
        self,
        paths: Sequence[str],
        artifact: ArtifactIdentity | Mapping[str, Any],
    ) -> "RepositoryVerticalSlice":
        if self.path.inspection_paths:
            raise ValueError("repository inspection is already recorded")
        normalized_artifact = _coerce_artifact(artifact)
        next_path = _path_transition(
            self.path, lambda current: current.record_inspection(paths)
        )
        workspace = _workspace_put(
            self.workspace,
            key="inspection.artifact",
            value_type="artifact_ref",
            value=normalized_artifact.as_dict(),
        )
        return self._advance(
            path=next_path,
            workspace=workspace,
            artifacts=(*self.artifacts, normalized_artifact),
        )

    def delegate_assignment(
        self,
        *,
        operation: OperationIdentity | Mapping[str, Any],
        claim: AssignmentClaim | Mapping[str, Any],
        worker_identity: str,
        parent_agent_id: str,
        created_at_ms: int,
        deadline_at_ms: int,
        assignment_message_id: str = "assignment-1",
        resource_lease_ids: Sequence[str] = (),
    ) -> "RepositoryVerticalSlice":
        if self.worker is not None:
            raise ValueError("assignment is already delegated")
        normalized_operation = _coerce_operation(operation)
        for artifact in self.artifacts:
            _artifact_for_operation(artifact, normalized_operation)
        normalized_claim = (
            claim
            if isinstance(claim, AssignmentClaim)
            else AssignmentClaim.from_dict(claim)
        )
        path = _path_transition(
            self.path,
            lambda current: current.start_operation(normalized_operation),
        )
        path = _path_transition(path, lambda current: current.run_operation())
        path = _path_transition(
            path,
            lambda current: current.claim_owned_assignment(
                normalized_claim, worker_identity
            ),
        )
        worker = admit_retained_agent(
            session=self.session,
            agent_id=worker_identity,
            parent_agent_id=parent_agent_id,
            role="worker",
            visibility="delegated_control",
            created_at_ms=created_at_ms,
            deadline_at_ms=deadline_at_ms,
            resource_lease_ids=resource_lease_ids,
        )
        worker_update = transition_retained_agent(
            worker,
            "running",
            expected_revision=worker.revision,
            observed_at_ms=created_at_ms,
        )
        if worker_update.status != RETAINED_AGENT_APPLIED:
            raise ValueError(f"retained worker rejected: {worker_update.reason}")
        worker = worker_update.handle
        mailbox = create_agent_mailbox(self.session, worker_identity)
        message_update = enqueue_agent_message(
            mailbox,
            expected_revision=mailbox.revision,
            message_id=assignment_message_id,
            sender_agent_id=parent_agent_id,
            recipient_agent_id=worker_identity,
            message_type="assignment",
            visibility="delegated_control",
            created_at_ms=created_at_ms,
            deadline_at_ms=deadline_at_ms,
            payload={
                "assignment": normalized_claim.to_dict(),
                "inspection_paths": list(self.path.inspection_paths),
            },
            artifact_refs=self.artifacts,
        )
        if message_update.status != RETAINED_AGENT_APPLIED:
            raise ValueError(f"assignment message rejected: {message_update.reason}")
        mailbox = message_update.snapshot
        message_update = transition_agent_message(
            mailbox,
            assignment_message_id,
            "delivered",
            expected_revision=mailbox.revision,
            observed_at_ms=created_at_ms,
        )
        if message_update.status != RETAINED_AGENT_APPLIED:
            raise ValueError(f"assignment delivery rejected: {message_update.reason}")
        mailbox = message_update.snapshot
        workspace = _workspace_put(
            self.workspace,
            key="assignment.claim",
            value_type="json",
            value=normalized_claim.to_dict(),
        )
        return self._advance(
            path=path, workspace=workspace, worker=worker, mailbox=mailbox
        )

    def recover_after_restart(
        self,
        *,
        observed_at_ms: int,
        checkpoint_id: str,
        current_supervision_evidence: Any = (),
        supervision_now: float | None = None,
    ) -> "RepositoryVerticalSlice":
        path = FrozenWorkPath.recover_after_restart(
            self.path.to_dict(),
            current_supervision_evidence,
            now=supervision_now,
        )
        worker = self.worker
        if worker is not None and worker.status == "running":
            outcome = transition_retained_agent(
                worker,
                "waiting",
                expected_revision=worker.revision,
                observed_at_ms=observed_at_ms,
                checkpoint_id=checkpoint_id,
            )
            if outcome.status != RETAINED_AGENT_APPLIED:
                raise ValueError(f"retained worker recovery rejected: {outcome.reason}")
            worker = outcome.handle
        return self._advance(
            path=path,
            worker=worker,
            generation=self.connection.cursor.generation + 1,
            reset_sequence=True,
        )

    def resume_worker(self, *, observed_at_ms: int) -> "RepositoryVerticalSlice":
        if self.worker is None or self.worker.status != "waiting":
            raise ValueError("a waiting retained worker is required")
        outcome = transition_retained_agent(
            self.worker,
            "running",
            expected_revision=self.worker.revision,
            observed_at_ms=observed_at_ms,
        )
        if outcome.status != RETAINED_AGENT_APPLIED:
            raise ValueError(f"retained worker resume rejected: {outcome.reason}")
        return self._advance(worker=outcome.handle)

    def record_worker_result(
        self,
        *,
        artifact: ArtifactIdentity | Mapping[str, Any],
        evidence_id: str,
        watch_paths: Sequence[str],
        creating_receipt_id: str,
        assignment_message_id: str = "assignment-1",
        observed_at_ms: int,
    ) -> "RepositoryVerticalSlice":
        if self.worker is None or self.mailbox is None:
            raise ValueError("a retained worker and mailbox are required")
        if self.worker.status != "running":
            raise ValueError("retained worker must be running")
        if self.path.work is None:
            raise ValueError("a running operation is required")
        result_artifact = _coerce_artifact(artifact)
        _artifact_for_operation(result_artifact, self.path.work.operation)
        if any(item.artifact_id == result_artifact.artifact_id for item in self.artifacts):
            raise ValueError(f"duplicate artifact_id {result_artifact.artifact_id!r}")
        path = _path_transition(
            self.path,
            lambda current: current.record_evidence(
                evidence_id, watch_paths, creating_receipt_id
            ),
        )
        mailbox_outcome = transition_agent_message(
            self.mailbox,
            assignment_message_id,
            "acknowledged",
            expected_revision=self.mailbox.revision,
            observed_at_ms=observed_at_ms,
        )
        if mailbox_outcome.status != RETAINED_AGENT_APPLIED:
            raise ValueError(
                f"assignment acknowledgement rejected: {mailbox_outcome.reason}"
            )
        worker_outcome = transition_retained_agent(
            self.worker,
            "completed",
            expected_revision=self.worker.revision,
            observed_at_ms=observed_at_ms,
        )
        if worker_outcome.status != RETAINED_AGENT_APPLIED:
            raise ValueError(f"worker completion rejected: {worker_outcome.reason}")
        workspace = _workspace_put(
            self.workspace,
            key="worker.result",
            value_type="artifact_ref",
            value=result_artifact.as_dict(),
        )
        return self._advance(
            path=path,
            workspace=workspace,
            worker=worker_outcome.handle,
            mailbox=mailbox_outcome.snapshot,
            artifacts=(*self.artifacts, result_artifact),
        )

    def record_verification(
        self, observation: Mapping[str, Any]
    ) -> "RepositoryVerticalSlice":
        if self.path.verification is not None:
            raise ValueError("verification is already recorded")
        authority, rejection = admit_receipt(
            self.path.receipt_authority, observation
        )
        if rejection is not None:
            raise ValueError("; ".join(str(issue) for issue in rejection.issues))
        path = replace(self.path, receipt_authority=authority)
        path = _path_transition(
            path, lambda current: current.record_verification(observation)
        )
        path = _path_transition(path, lambda current: current.review())
        workspace = _workspace_put(
            self.workspace,
            key="verification.observation",
            value_type="json",
            value=dict(observation),
        )
        return self._advance(path=path, workspace=workspace)

    def record_independent_review(
        self, verdict: ReviewVerdict | Mapping[str, Any]
    ) -> "RepositoryVerticalSlice":
        normalized = (
            verdict
            if isinstance(verdict, ReviewVerdict)
            else ReviewVerdict.from_dict(verdict)
        )
        path = _path_transition(
            self.path,
            lambda current: current.record_review_verdict(normalized),
        )
        workspace = _workspace_put(
            self.workspace,
            key="review.verdict",
            value_type="json",
            value=normalized.as_dict(),
        )
        return self._advance(path=path, workspace=workspace)

    def complete(
        self, receipt: ReceiptIdentity | Mapping[str, Any], *, observed_at_ms: int
    ) -> "RepositoryVerticalSlice":
        normalized = _coerce_receipt(receipt)
        path = _path_transition(
            self.path, lambda current: current.complete(normalized)
        )
        worker = self.worker
        if worker is None or worker.status != "completed":
            raise ValueError("completed retained worker is required")
        outcome = transition_retained_agent(
            worker,
            "released",
            expected_revision=worker.revision,
            observed_at_ms=observed_at_ms,
        )
        if outcome.status != RETAINED_AGENT_APPLIED:
            raise ValueError(f"worker release rejected: {outcome.reason}")
        workspace = _workspace_put(
            self.workspace,
            key="completion.receipt",
            value_type="json",
            value=normalized.as_dict(),
        )
        return self._advance(
            path=path, workspace=workspace, worker=outcome.handle
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "path": self.path.to_dict(),
            "workspace": self.workspace.as_dict(),
            "worker": None if self.worker is None else self.worker.as_dict(),
            "mailbox": None if self.mailbox is None else self.mailbox.as_dict(),
            "connection": self.connection.as_dict(),
            "artifacts": [artifact.as_dict() for artifact in self.artifacts],
        }

    @classmethod
    def from_dict(cls, value: Any) -> "RepositoryVerticalSlice":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("repository vertical slice must be a mapping")
        unknown = tuple(sorted(key for key in value if key not in _SLICE_FIELDS))
        missing = tuple(key for key in _SLICE_FIELDS if key not in value)
        if unknown or missing:
            issues = [f"unexpected field {key!r}" for key in unknown]
            issues.extend(f"missing field {key!r}" for key in missing)
            raise ValueError("; ".join(issues))
        artifacts = value["artifacts"]
        if not isinstance(artifacts, Sequence) or isinstance(
            artifacts, (str, bytes, bytearray)
        ):
            raise ValueError("artifacts must be an array")
        return cls(
            schema_version=value["schema_version"],
            path=FrozenWorkPath.from_dict(value["path"]),
            workspace=ControlWorkspaceSnapshot.from_dict(value["workspace"]),
            worker=(
                None
                if value["worker"] is None
                else RetainedAgentHandle.from_dict(value["worker"])
            ),
            mailbox=(
                None
                if value["mailbox"] is None
                else AgentMailboxSnapshot.from_dict(value["mailbox"])
            ),
            connection=ConnectionSnapshot.from_dict(value["connection"]),
            artifacts=tuple(_coerce_artifact(item) for item in artifacts),
        )


def _fsync_directory(directory: Path) -> None:
    if sys.platform == "win32":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class RepositoryVerticalSliceOperation:
    """Atomic checkpoint driver for :class:`RepositoryVerticalSlice`."""

    checkpoint_path: Path
    state: RepositoryVerticalSlice

    def __post_init__(self) -> None:
        object.__setattr__(self, "checkpoint_path", Path(self.checkpoint_path))
        if not isinstance(self.state, RepositoryVerticalSlice):
            raise TypeError("state must be a RepositoryVerticalSlice")

    @classmethod
    def create(
        cls,
        checkpoint_path: str | Path,
        session: SessionIdentity | Mapping[str, Any],
        *,
        repository_root: str,
        workspace_id: str = "repository-work",
    ) -> "RepositoryVerticalSliceOperation":
        operation = cls(
            Path(checkpoint_path),
            RepositoryVerticalSlice.create(
                session,
                repository_root=repository_root,
                workspace_id=workspace_id,
            ),
        )
        operation._persist()
        return operation

    @classmethod
    def reconstruct(
        cls, checkpoint_path: str | Path
    ) -> "RepositoryVerticalSliceOperation":
        target = Path(checkpoint_path)
        try:
            payload = read_bounded_json(target)
        except OSError as exc:
            raise ValueError(f"checkpoint cannot be read: {target}") from exc
        except (UnicodeError, json.JSONDecodeError, BoundedJsonError) as exc:
            raise ValueError("checkpoint is not valid JSON") from exc
        return cls(target, RepositoryVerticalSlice.from_dict(payload))

    @classmethod
    def recover_after_restart(
        cls,
        checkpoint_path: str | Path,
        *,
        observed_at_ms: int,
        checkpoint_id: str,
        current_supervision_evidence: Any = (),
        supervision_now: float | None = None,
    ) -> "RepositoryVerticalSliceOperation":
        operation = cls.reconstruct(checkpoint_path)
        return operation.transition(
            lambda state: state.recover_after_restart(
                observed_at_ms=observed_at_ms,
                checkpoint_id=checkpoint_id,
                current_supervision_evidence=current_supervision_evidence,
                supervision_now=supervision_now,
            )
        )

    def transition(
        self, transition: Callable[[RepositoryVerticalSlice], RepositoryVerticalSlice]
    ) -> "RepositoryVerticalSliceOperation":
        next_state = transition(self.state)
        if not isinstance(next_state, RepositoryVerticalSlice):
            raise TypeError("transition must return a RepositoryVerticalSlice")
        next_operation = type(self)(self.checkpoint_path, next_state)
        next_operation._persist()
        return next_operation

    def replacement_snapshot_for(
        self, current: ConnectionSnapshot | Mapping[str, Any] | None
    ) -> ConnectionSnapshot:
        """Return the authoritative replacement, rejecting impossible conflicts."""

        outcome = replace_snapshot(current, self.state.connection)
        if outcome.status not in (CONNECTION_APPLIED, CONNECTION_DUPLICATE) or outcome.snapshot is None:
            raise ValueError(f"connection replacement rejected: {outcome.reason}")
        return outcome.snapshot

    def _persist(self) -> None:
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(
            self.state.to_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(
                mode="wb",
                dir=self.checkpoint_path.parent,
                prefix=f".{self.checkpoint_path.name}.",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.checkpoint_path)
            _fsync_directory(self.checkpoint_path.parent)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


__all__ = [
    "MAX_REPOSITORY_SLICE_ARTIFACTS",
    "MAX_REPOSITORY_SLICE_ARTIFACT_BYTES",
    "REPOSITORY_VERTICAL_SLICE_SCHEMA_VERSION",
    "RepositoryVerticalSlice",
    "RepositoryVerticalSliceOperation",
]
