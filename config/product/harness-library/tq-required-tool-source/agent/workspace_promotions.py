"""Reviewed, compare-and-swap workspace promotion primitives.

Promotion is intentionally one path per apply call.  A reviewed plan may
approve several paths, but each mutation revalidates the experiment source and
target preimage and acquires the target workspace lease independently.  This
keeps every filesystem mutation atomic and restartable without pretending that
ordinary filesystems provide a multi-file transaction.

This module has no HTTP route.  Production exposure still requires the bridge
to authorize both roots and the acting session.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from shared.artifact_store import ArtifactStore
from tq_coding.snapshot_contracts import normalize_relative_path

from .conversation_history import (
    ConversationEvent,
    ConversationHistoryConflict,
    ConversationHistoryError,
    ConversationHistoryStore,
    ConversationHistoryValidation,
)
from .workspace_checkpoints import WorkspaceCheckpointService


PROMOTION_PLAN_CONTENT_TYPE = "application/vnd.tq.workspace-promotion-plan+json"
PROMOTION_BACKUP_CONTENT_TYPE = "application/vnd.tq.workspace-promotion-backup"
PROMOTION_PLAN_FORMAT = "tq.workspace-promotion-plan.v1"
MAX_PROMOTION_CHANGES = 500
_REPARSE_POINT = 0x0400
_COPY_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class PromotionChange:
    path: str
    operation: str
    disposition: str
    base_sha256: str
    base_mode: int
    experiment_sha256: str
    experiment_mode: int
    target_sha256: str
    target_mode: int


@dataclass(frozen=True, slots=True)
class WorkspacePromotionPlan:
    plan_event_id: str
    plan_artifact_ref: str
    checkpoint_id: str
    experiment_workspace_id: str
    experiment_root: str
    experiment_tree_sha256: str
    target_workspace_id: str
    target_root: str
    target_tree_sha256: str
    changes: tuple[PromotionChange, ...]
    created_at_us: int


@dataclass(frozen=True, slots=True)
class WorkspacePromotionResult:
    plan_event_id: str
    review_event_id: str
    applied_event_id: str
    path: str
    operation: str
    already_applied: bool
    backup_artifact_ref: str
    lease_id: str


@dataclass(frozen=True, slots=True)
class WorkspacePromotionBatchResult:
    review_event_id: str
    applied: tuple[WorkspacePromotionResult, ...]
    complete: bool


class WorkspacePromotionService:
    """Plan, review, and apply exact checkpoint-relative changes."""

    def __init__(
        self,
        history_store: ConversationHistoryStore,
        artifact_store: ArtifactStore,
        checkpoint_service: WorkspaceCheckpointService,
    ) -> None:
        if not isinstance(history_store, ConversationHistoryStore):
            raise TypeError("history_store must be ConversationHistoryStore")
        if not isinstance(artifact_store, ArtifactStore) or not artifact_store.enabled:
            raise ConversationHistoryValidation(
                "workspace promotion requires the artifact store"
            )
        if not isinstance(checkpoint_service, WorkspaceCheckpointService):
            raise TypeError("checkpoint_service must be WorkspaceCheckpointService")
        self.history_store = history_store
        self.artifact_store = artifact_store
        self.checkpoint_service = checkpoint_service

    def plan(
        self,
        checkpoint_id: str,
        experiment_root: Path,
        target_root: Path,
        *,
        experiment_workspace_id: str,
        target_workspace_id: str,
        planner_session_id: str,
        planner_agent_id: str = "",
        max_changes: int = MAX_PROMOTION_CHANGES,
    ) -> WorkspacePromotionPlan:
        """Create an immutable comparison plan; never mutate either root."""

        max_changes = _bounded_change_limit(max_changes)
        experiment = _real_root(experiment_root, "experiment_root")
        target = _real_root(target_root, "target_root")
        if experiment == target or _overlaps(experiment, target):
            raise ConversationHistoryValidation(
                "experiment_root and target_root must be disjoint"
            )
        if not experiment_workspace_id or not target_workspace_id:
            raise ConversationHistoryValidation("workspace identities are required")
        if experiment_workspace_id == target_workspace_id:
            raise ConversationHistoryValidation("workspace identities must be distinct")
        self.history_store.get_session(planner_session_id)

        record = self.history_store.get_workspace_checkpoint(checkpoint_id)
        if record.state != "ready":
            raise ConversationHistoryConflict(
                f"workspace checkpoint is {record.state}, not ready"
            )
        if target_workspace_id != record.workspace_id or target != Path(
            record.repository_root
        ).resolve(strict=True):
            raise ConversationHistoryValidation(
                "promotion target must be the checkpoint's exact source workspace"
            )
        experiment_leases = self.history_store.list_workspace_leases(
            workspace_id=experiment_workspace_id,
            state="active",
            limit=10,
        )
        if not any(
            lease.workspace_root == str(experiment)
            and lease.purpose == "experiment_write"
            and lease.metadata.get("checkpoint_id") == record.checkpoint_id
            for lease in experiment_leases
        ):
            raise ConversationHistoryConflict(
                "experiment workspace is not bound to an active checkpoint lease"
            )
        base = self.checkpoint_service.load_snapshot(record.checkpoint_id)
        snapshotter = self.checkpoint_service.snapshotter
        if base.policy_sha256 != snapshotter.policy.sha256:
            raise ConversationHistoryValidation(
                "checkpoint policy differs from the active promotion policy"
            )
        experiment_snapshot = snapshotter.capture(
            experiment,
            snapshot_id=str(uuid.uuid4()),
            created_at_us=time.time_ns() // 1_000,
            disjoint_roots=(self.artifact_store.root.resolve(), target),
        )
        target_snapshot = snapshotter.capture(
            target,
            snapshot_id=str(uuid.uuid4()),
            created_at_us=time.time_ns() // 1_000,
            disjoint_roots=(self.artifact_store.root.resolve(), experiment),
        )
        changes = _build_changes(base.entries, experiment_snapshot.entries, target_snapshot.entries)
        if len(changes) > max_changes:
            raise ConversationHistoryValidation(
                f"promotion plan has {len(changes)} changes; maximum is {max_changes}"
            )

        created_at_us = time.time_ns() // 1_000
        payload = {
            "format": PROMOTION_PLAN_FORMAT,
            "checkpoint_id": record.checkpoint_id,
            "experiment_workspace_id": experiment_workspace_id,
            "experiment_root": str(experiment),
            "experiment_tree_sha256": experiment_snapshot.tree_sha256,
            "target_workspace_id": target_workspace_id,
            "target_root": str(target),
            "target_tree_sha256": target_snapshot.tree_sha256,
            "changes": [asdict(change) for change in changes],
            "created_at_us": created_at_us,
        }
        plan_bytes = _canonical_bytes(payload)
        plan_ref = self.artifact_store.put(
            plan_bytes,
            content_type=PROMOTION_PLAN_CONTENT_TYPE,
            scope="global",
            tags=["workspace_promotion", "plan", PROMOTION_PLAN_FORMAT],
        )
        if not plan_ref or self.artifact_store.get(plan_ref, verify=True) != plan_bytes:
            raise ConversationHistoryError("workspace promotion plan could not be verified")
        ready = sum(change.disposition == "ready" for change in changes)
        conflicts = sum(change.disposition == "conflict" for change in changes)
        already = sum(change.disposition == "already_applied" for change in changes)
        event = self.history_store.append_events(
            planner_session_id,
            [
                {
                    "event_kind": "workspace_promotion_plan",
                    "role": "system",
                    "agent_id": planner_agent_id,
                    "workspace_checkpoint_id": record.checkpoint_id,
                    "artifact_refs": [plan_ref],
                    "content_text": (
                        f"Workspace promotion plan: {len(changes)} changes; "
                        f"{ready} ready, {already} already applied, {conflicts} conflicts."
                    ),
                    "metadata": {
                        "format": PROMOTION_PLAN_FORMAT,
                        "plan_artifact_ref": plan_ref,
                        "checkpoint_id": record.checkpoint_id,
                        "experiment_workspace_id": experiment_workspace_id,
                        "target_workspace_id": target_workspace_id,
                        "change_count": len(changes),
                        "ready_count": ready,
                        "already_applied_count": already,
                        "conflict_count": conflicts,
                    },
                    "occurred_at_us": created_at_us,
                }
            ],
        )[0]
        return _plan_from_payload(event.event_id, plan_ref, payload)

    def review(
        self,
        plan_event_id: str,
        *,
        reviewer_session_id: str,
        reviewer_authority: str,
        decision: str,
        reason: str,
        selected_paths: Sequence[str] = (),
        reviewer_agent_id: str = "",
    ) -> ConversationEvent:
        """Record one explicit immutable approval or rejection."""

        plan_event, plan = self._load_plan_event(plan_event_id)
        reviewer_authority = _required_text(
            reviewer_authority, "reviewer_authority", maximum=160
        )
        reason = _required_text(reason, "reason", maximum=2_000)
        if decision not in {"approve", "reject"}:
            raise ConversationHistoryValidation("decision must be approve or reject")
        selected = _normalized_paths(selected_paths)
        by_path = {change.path: change for change in plan.changes}
        unknown = [path for path in selected if path not in by_path]
        if unknown:
            raise ConversationHistoryValidation(
                f"selected path is not in the promotion plan: {unknown[0]}"
            )
        if decision == "approve":
            if not selected:
                raise ConversationHistoryValidation(
                    "an approval must select at least one ready path"
                )
            blocked = [path for path in selected if by_path[path].disposition != "ready"]
            if blocked:
                raise ConversationHistoryConflict(
                    f"only ready paths may be approved: {blocked[0]}"
                )
        elif selected:
            raise ConversationHistoryValidation("a rejection cannot select paths")
        self.history_store.get_session(reviewer_session_id)
        return self.history_store.append_events(
            reviewer_session_id,
            [
                {
                    "event_kind": "workspace_promotion_review",
                    "role": "reviewer",
                    "agent_id": reviewer_agent_id,
                    "parent_event_id": plan_event.event_id,
                    "workspace_checkpoint_id": plan.checkpoint_id,
                    "artifact_refs": [plan.plan_artifact_ref],
                    "content_text": f"Workspace promotion {decision}: {reason}",
                    "metadata": {
                        "format": PROMOTION_PLAN_FORMAT,
                        "plan_event_id": plan_event.event_id,
                        "plan_artifact_ref": plan.plan_artifact_ref,
                        "decision": decision,
                        "reviewer_authority": reviewer_authority,
                        "reason": reason,
                        "selected_paths": list(selected),
                    },
                }
            ],
        )[0]

    def get_plan(self, plan_event_id: str) -> WorkspacePromotionPlan:
        """Return one verified immutable plan without exposing store internals."""

        return self._load_plan_event(plan_event_id)[1]

    def apply_reviewed(
        self,
        review_event_id: str,
        *,
        holder_session_id: str,
        holder_agent_id: str = "",
        expected_target_root: Path | None = None,
        max_paths: int = MAX_PROMOTION_CHANGES,
    ) -> WorkspacePromotionBatchResult:
        """Restartably apply every exact path in one durable approval.

        Each path still goes through :meth:`apply_one`, including its source
        and target hash checks, independent lease, backup, atomic replace, and
        durable receipt. A failure stops the batch; a later call safely resumes
        because already-applied paths are recognized from exact content.
        """

        max_paths = _bounded_change_limit(max_paths)
        review = self.history_store.get_event(review_event_id)
        if review.event_kind != "workspace_promotion_review":
            raise ConversationHistoryValidation(
                "review_event_id is not a promotion review"
            )
        metadata = dict(review.metadata)
        if metadata.get("decision") != "approve":
            raise ConversationHistoryConflict("workspace promotion was not approved")
        selected = _normalized_paths(metadata.get("selected_paths", []))
        if not selected:
            raise ConversationHistoryConflict("workspace promotion approves no paths")
        if len(selected) > max_paths:
            raise ConversationHistoryValidation(
                f"review approves {len(selected)} paths; maximum is {max_paths}"
            )
        plan = self.get_plan(str(metadata.get("plan_event_id") or ""))
        if expected_target_root is not None:
            expected = _real_root(expected_target_root, "expected_target_root")
            if expected != Path(plan.target_root).resolve(strict=True):
                raise ConversationHistoryConflict(
                    "review target does not match the active request workspace"
                )
        applied: list[WorkspacePromotionResult] = []
        for path in selected:
            applied.append(
                self.apply_one(
                    review_event_id,
                    path,
                    holder_session_id=holder_session_id,
                    holder_agent_id=holder_agent_id,
                )
            )
        return WorkspacePromotionBatchResult(
            review_event_id=review_event_id,
            applied=tuple(applied),
            complete=len(applied) == len(selected),
        )

    def apply_one(
        self,
        review_event_id: str,
        path: str,
        *,
        holder_session_id: str,
        holder_agent_id: str = "",
        lease_ttl_seconds: int = 300,
    ) -> WorkspacePromotionResult:
        """Apply one reviewed path with exact source and target preconditions."""

        review = self.history_store.get_event(review_event_id)
        if review.event_kind != "workspace_promotion_review":
            raise ConversationHistoryValidation("review_event_id is not a promotion review")
        metadata = dict(review.metadata)
        if metadata.get("decision") != "approve":
            raise ConversationHistoryConflict("workspace promotion was not approved")
        normalized = normalize_relative_path(path)
        selected = _normalized_paths(metadata.get("selected_paths", []))
        if normalized not in selected:
            raise ConversationHistoryConflict("path was not selected by the review")
        plan_event_id = str(metadata.get("plan_event_id") or "")
        plan_event, plan = self._load_plan_event(plan_event_id)
        if (
            review.parent_event_id != plan_event.event_id
            or str(metadata.get("plan_artifact_ref") or "") != plan.plan_artifact_ref
            or plan.plan_artifact_ref not in review.artifact_refs
            or not str(metadata.get("reviewer_authority") or "").strip()
            or not str(metadata.get("reason") or "").strip()
        ):
            raise ConversationHistoryConflict("review does not reference the durable plan")
        changes = {change.path: change for change in plan.changes}
        change = changes.get(normalized)
        if not change or change.disposition != "ready":
            raise ConversationHistoryConflict("reviewed path is not ready for promotion")
        self.history_store.get_session(holder_session_id)

        experiment = _real_root(Path(plan.experiment_root), "experiment_root")
        target = _real_root(Path(plan.target_root), "target_root")
        source_path = _safe_path(experiment, normalized)
        target_path = _safe_path(target, normalized)
        lease_id = str(uuid.uuid4())
        self.history_store.acquire_workspace_lease(
            lease_id,
            workspace_id=plan.target_workspace_id,
            workspace_root=str(target),
            holder_session_id=holder_session_id,
            holder_agent_id=holder_agent_id,
            purpose="promotion_apply",
            ttl_seconds=lease_ttl_seconds,
            metadata={
                "plan_event_id": plan_event.event_id,
                "review_event_id": review.event_id,
                "path": normalized,
            },
        )
        backup_ref = ""
        already_applied = False
        mutated = False
        try:
            desired = _observed_file(source_path)
            current = _observed_file(target_path)
            desired_identity = (change.experiment_sha256, change.experiment_mode)
            target_identity = (change.target_sha256, change.target_mode)
            if change.operation == "delete":
                if desired is not None:
                    raise ConversationHistoryConflict(
                        "experiment deletion precondition no longer holds"
                    )
                if current is None:
                    already_applied = True
                elif current != target_identity:
                    raise ConversationHistoryConflict(
                        "target changed after promotion review"
                    )
                else:
                    backup_ref = self._backup(target_path, normalized)
                    target_path.unlink()
                    mutated = True
            else:
                if desired != desired_identity:
                    raise ConversationHistoryConflict(
                        "experiment source changed after promotion review"
                    )
                if current == desired_identity:
                    already_applied = True
                elif current != target_identity and not (
                    current is None and not change.target_sha256
                ):
                    raise ConversationHistoryConflict(
                        "target changed after promotion review"
                    )
                else:
                    if current is not None:
                        backup_ref = self._backup(target_path, normalized)
                    _atomic_copy(
                        source_path,
                        target_path,
                        change.experiment_sha256,
                        root=target,
                    )
                    mutated = True
                    os.chmod(target_path, change.experiment_mode & 0o777)
            if _observed_file(target_path) != (
                None if change.operation == "delete" else desired_identity
            ):
                raise ConversationHistoryError("promoted path failed post-write verification")

            applied = self.history_store.append_events(
                holder_session_id,
                [
                    {
                        "event_kind": "workspace_promotion_applied",
                        "role": "system",
                        "agent_id": holder_agent_id,
                        "parent_event_id": review.event_id,
                        "workspace_checkpoint_id": plan.checkpoint_id,
                        "artifact_refs": [
                            ref
                            for ref in (plan.plan_artifact_ref, backup_ref)
                            if ref
                        ],
                        "content_text": (
                            f"Workspace promotion applied for {normalized}."
                            if not already_applied
                            else f"Workspace promotion already present for {normalized}."
                        ),
                        "metadata": {
                            "format": PROMOTION_PLAN_FORMAT,
                            "plan_event_id": plan_event.event_id,
                            "review_event_id": review.event_id,
                            "path": normalized,
                            "operation": change.operation,
                            "already_applied": already_applied,
                            "backup_artifact_ref": backup_ref,
                            "reviewer_authority": metadata.get("reviewer_authority", ""),
                            "review_reason": metadata.get("reason", ""),
                        },
                    }
                ],
            )[0]
        except BaseException as exc:
            if mutated:
                try:
                    if backup_ref:
                        backup_path = self.artifact_store.verified_path(backup_ref)
                        if backup_path is None:
                            raise ConversationHistoryError(
                                "promotion rollback backup is missing or corrupt"
                            )
                        _atomic_copy(
                            backup_path,
                            target_path,
                            change.target_sha256,
                            root=target,
                        )
                        os.chmod(target_path, change.target_mode & 0o777)
                    elif target_path.exists():
                        target_path.unlink()
                except BaseException as rollback_error:
                    raise ConversationHistoryError(
                        f"single-path promotion failed and rollback failed: {rollback_error}"
                    ) from exc
            raise
        finally:
            self.history_store.release_workspace_lease(
                lease_id,
                holder_session_id=holder_session_id,
                reason="single-path promotion attempt completed",
            )
        return WorkspacePromotionResult(
            plan_event_id=plan_event.event_id,
            review_event_id=review.event_id,
            applied_event_id=applied.event_id,
            path=normalized,
            operation=change.operation,
            already_applied=already_applied,
            backup_artifact_ref=backup_ref,
            lease_id=lease_id,
        )

    def _load_plan_event(
        self, plan_event_id: str
    ) -> tuple[ConversationEvent, WorkspacePromotionPlan]:
        event = self.history_store.get_event(plan_event_id)
        if event.event_kind != "workspace_promotion_plan":
            raise ConversationHistoryValidation(
                "plan_event_id is not a workspace promotion plan"
            )
        plan_ref = str(event.metadata.get("plan_artifact_ref") or "")
        if not plan_ref or plan_ref not in event.artifact_refs:
            raise ConversationHistoryConflict("promotion plan artifact is not durable")
        payload_bytes = self.artifact_store.get(plan_ref, verify=True)
        if payload_bytes is None:
            raise ConversationHistoryError("promotion plan artifact is missing or corrupt")
        try:
            payload = json.loads(payload_bytes)
        except Exception as exc:
            raise ConversationHistoryError("promotion plan artifact is invalid") from exc
        return event, _plan_from_payload(event.event_id, plan_ref, payload)

    def _backup(self, path: Path, relative_path: str) -> str:
        maximum = self.checkpoint_service.snapshotter.policy.max_file_bytes
        reference = self.artifact_store.put_file(
            path,
            content_type=PROMOTION_BACKUP_CONTENT_TYPE,
            max_bytes=maximum,
            scope="global",
            tags=["workspace_promotion", "backup", relative_path],
        )
        if not reference or self.artifact_store.verified_path(reference) is None:
            raise ConversationHistoryError("promotion preimage backup could not be verified")
        return reference


def _build_changes(base_entries, experiment_entries, target_entries) -> tuple[PromotionChange, ...]:
    base = {entry.path: entry for entry in base_entries}
    experiment = {entry.path: entry for entry in experiment_entries}
    target = {entry.path: entry for entry in target_entries}
    changed_paths = sorted(
        path
        for path in set(base) | set(experiment)
        if _entry_identity(base.get(path)) != _entry_identity(experiment.get(path))
    )
    changes: list[PromotionChange] = []
    for path in changed_paths:
        old = base.get(path)
        new = experiment.get(path)
        current = target.get(path)
        old_identity = _entry_identity(old)
        new_identity = _entry_identity(new)
        current_identity = _entry_identity(current)
        if old is None:
            operation = "add"
        elif new is None:
            operation = "delete"
        elif old.content_sha256 != new.content_sha256 or old.kind != new.kind:
            operation = "modify"
        else:
            operation = "mode_change"
        if current_identity == new_identity:
            disposition = "already_applied"
        elif current_identity == old_identity:
            disposition = "ready"
        else:
            disposition = "conflict"
        changes.append(
            PromotionChange(
                path=path,
                operation=operation,
                disposition=disposition,
                base_sha256=old.content_sha256 if old else "",
                base_mode=int(old.mode) if old else 0,
                experiment_sha256=new.content_sha256 if new else "",
                experiment_mode=int(new.mode) if new else 0,
                target_sha256=current.content_sha256 if current else "",
                target_mode=int(current.mode) if current else 0,
            )
        )
    return tuple(changes)


def _entry_identity(entry) -> tuple[str, int, str] | None:
    if entry is None:
        return None
    return (entry.content_sha256, int(entry.mode), str(entry.kind.value))


def _plan_from_payload(
    event_id: str, artifact_ref: str, payload: Mapping[str, Any]
) -> WorkspacePromotionPlan:
    if not isinstance(payload, Mapping) or payload.get("format") != PROMOTION_PLAN_FORMAT:
        raise ConversationHistoryValidation("unsupported workspace promotion plan")
    raw_changes = payload.get("changes")
    if not isinstance(raw_changes, list) or len(raw_changes) > MAX_PROMOTION_CHANGES:
        raise ConversationHistoryValidation("promotion plan changes are invalid or unbounded")
    changes: list[PromotionChange] = []
    for value in raw_changes:
        if not isinstance(value, Mapping) or set(value) != set(PromotionChange.__annotations__):
            raise ConversationHistoryValidation("promotion plan change is invalid")
        change = PromotionChange(**dict(value))
        normalize_relative_path(change.path)
        if change.operation not in {"add", "modify", "delete", "mode_change"}:
            raise ConversationHistoryValidation("promotion operation is invalid")
        if change.disposition not in {"ready", "already_applied", "conflict"}:
            raise ConversationHistoryValidation("promotion disposition is invalid")
        changes.append(change)
    return WorkspacePromotionPlan(
        plan_event_id=event_id,
        plan_artifact_ref=artifact_ref,
        checkpoint_id=str(payload.get("checkpoint_id") or ""),
        experiment_workspace_id=str(payload.get("experiment_workspace_id") or ""),
        experiment_root=str(payload.get("experiment_root") or ""),
        experiment_tree_sha256=str(payload.get("experiment_tree_sha256") or ""),
        target_workspace_id=str(payload.get("target_workspace_id") or ""),
        target_root=str(payload.get("target_root") or ""),
        target_tree_sha256=str(payload.get("target_tree_sha256") or ""),
        changes=tuple(changes),
        created_at_us=int(payload.get("created_at_us") or 0),
    )


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _required_text(value: object, field: str, *, maximum: int) -> str:
    if not isinstance(value, str):
        raise ConversationHistoryValidation(f"{field} must be text")
    checked = value.strip()
    if not checked or len(checked.encode("utf-8")) > maximum:
        raise ConversationHistoryValidation(f"{field} is empty or too large")
    return checked


def _bounded_change_limit(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_PROMOTION_CHANGES:
        raise ConversationHistoryValidation(
            f"max_changes must be between 1 and {MAX_PROMOTION_CHANGES}"
        )
    return value


def _normalized_paths(values: Sequence[str]) -> tuple[str, ...]:
    if (
        not isinstance(values, Sequence)
        or isinstance(values, (str, bytes))
        or len(values) > MAX_PROMOTION_CHANGES
    ):
        raise ConversationHistoryValidation("selected_paths are invalid or unbounded")
    normalized = tuple(normalize_relative_path(value) for value in values)
    if len(normalized) != len(set(normalized)):
        raise ConversationHistoryValidation("selected_paths contain duplicates")
    return normalized


def _real_root(value: Path, field: str) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ConversationHistoryValidation(f"{field} must be an absolute Path")
    root = value.resolve(strict=True)
    metadata = root.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or int(
        getattr(metadata, "st_file_attributes", 0) or 0
    ) & _REPARSE_POINT:
        raise ConversationHistoryValidation(f"{field} must be a real directory")
    return root


def _overlaps(left: Path, right: Path) -> bool:
    try:
        left.relative_to(right)
        return True
    except ValueError:
        pass
    try:
        right.relative_to(left)
        return True
    except ValueError:
        return False


def _safe_path(root: Path, relative: str) -> Path:
    normalized = normalize_relative_path(relative)
    target = root.joinpath(*normalized.split("/"))
    target.relative_to(root)
    current = root
    for part in target.relative_to(root).parts[:-1]:
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(metadata.st_mode) or int(
            getattr(metadata, "st_file_attributes", 0) or 0
        ) & _REPARSE_POINT:
            raise ConversationHistoryConflict(
                "promotion path parent is not a real directory"
            )
    return target


def _observed_file(path: Path) -> tuple[str, int] | None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(metadata.st_mode) or int(
        getattr(metadata, "st_file_attributes", 0) or 0
    ) & _REPARSE_POINT:
        raise ConversationHistoryConflict("promotion path is not a real file")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_COPY_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest(), stat.S_IMODE(metadata.st_mode)


def _atomic_copy(
    source: Path, target: Path, expected_sha256: str, *, root: Path
) -> None:
    _ensure_real_parents(root, target.parent)
    temporary = tempfile.NamedTemporaryFile(
        delete=False,
        dir=str(target.parent),
        prefix=f".{target.name}.tq-promote-",
    )
    temporary_path = Path(temporary.name)
    digest = hashlib.sha256()
    try:
        try:
            with source.open("rb") as handle:
                while chunk := handle.read(_COPY_CHUNK_BYTES):
                    temporary.write(chunk)
                    digest.update(chunk)
            temporary.flush()
            os.fsync(temporary.fileno())
        finally:
            temporary.close()
        if digest.hexdigest() != expected_sha256:
            raise ConversationHistoryConflict("experiment source changed while copying")
        os.replace(temporary_path, target)
    except BaseException:
        try:
            temporary.close()
        except Exception:
            pass
        temporary_path.unlink(missing_ok=True)
        raise


def _ensure_real_parents(root: Path, parent: Path) -> None:
    current = root
    for part in parent.relative_to(root).parts:
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            current.mkdir()
            metadata = current.lstat()
        if not stat.S_ISDIR(metadata.st_mode) or int(
            getattr(metadata, "st_file_attributes", 0) or 0
        ) & _REPARSE_POINT:
            raise ConversationHistoryConflict(
                "promotion path parent is not a real directory"
            )
