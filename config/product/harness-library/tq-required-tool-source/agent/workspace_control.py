"""Authorized orchestration around checkpoint and promotion primitives.

The low-level snapshot and promotion services deliberately accept paths. This
facade removes arbitrary destination selection, derives stable workspace
identities, and makes reviewed multi-path application restartable while every
individual mutation remains compare-and-swap guarded.
"""

from __future__ import annotations

import hashlib
import os
import stat
import threading
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

from bridge_common import MEMORY_DIR
from shared.artifact_store import ArtifactStore

from .conversation_history import (
    ConversationHistoryConflict,
    ConversationHistoryStore,
    ConversationHistoryValidation,
)
from .workspace_checkpoints import WorkspaceCheckpointService
from .workspace_promotions import WorkspacePromotionService


EXPERIMENT_ROOT_NAME = "workspace_experiments"
_REPARSE_POINT = 0x0400
_control_lock = threading.Lock()
_control_instance: WorkspaceControlService | None = None


def stable_workspace_id(workspace_root: str | Path) -> str:
    root = _real_directory(workspace_root, "workspace_root")
    digest = _workspace_digest(root)
    return f"workspace-{digest[:32]}"


class WorkspaceControlService:
    """Request-safe workspace branching and reviewed promotion workflow."""

    def __init__(
        self,
        history: ConversationHistoryStore,
        artifacts: ArtifactStore,
        *,
        experiments_root: Path | None = None,
    ) -> None:
        self.history = history
        self.artifacts = artifacts
        self.checkpoints = WorkspaceCheckpointService(history, artifacts)
        self.promotions = WorkspacePromotionService(
            history, artifacts, self.checkpoints
        )
        root = experiments_root or Path(MEMORY_DIR) / EXPERIMENT_ROOT_NAME
        self.experiments_root = _ensure_real_directory(root)

    def capture(
        self,
        workspace_root: str | Path,
        *,
        session_id: str,
        workspace_index_generation: int = 0,
    ) -> dict[str, Any]:
        root = _real_directory(workspace_root, "workspace_root")
        workspace_id = stable_workspace_id(root)
        session = self.history.bind_session_scope(
            session_id,
            workspace_id=workspace_id,
            metadata={
                "workspace_root_sha256": _workspace_digest(root),
            },
        )
        record = self.checkpoints.capture(
            root,
            workspace_id=workspace_id,
            workspace_index_generation=workspace_index_generation,
            created_session_id=session.session_id,
            disjoint_roots=(self.experiments_root,),
        )
        return asdict(record)

    def materialize(
        self,
        checkpoint_id: str,
        *,
        session_id: str,
        source_workspace_root: str | Path,
        holder_agent_id: str = "",
    ) -> dict[str, Any]:
        self.history.get_session(session_id)
        self.assert_checkpoint_source(checkpoint_id, source_workspace_root)
        historical_workspace_id = f"workspace-experiment-{uuid.uuid4().hex}"
        destination = self.experiments_root / historical_workspace_id
        result = self.checkpoints.materialize(
            checkpoint_id,
            destination,
            historical_workspace_id=historical_workspace_id,
            holder_session_id=session_id,
            holder_agent_id=holder_agent_id,
        )
        return asdict(result)

    def compare(
        self,
        checkpoint_id: str,
        *,
        experiment_workspace_id: str,
    ) -> dict[str, Any]:
        root = self._active_experiment_root(
            checkpoint_id, experiment_workspace_id
        )
        return asdict(self.checkpoints.compare(checkpoint_id, root))

    def plan_promotion(
        self,
        checkpoint_id: str,
        *,
        experiment_workspace_id: str,
        planner_session_id: str,
        planner_agent_id: str = "",
    ) -> dict[str, Any]:
        record = self.history.get_workspace_checkpoint(checkpoint_id)
        experiment = self._active_experiment_root(
            checkpoint_id, experiment_workspace_id
        )
        plan = self.promotions.plan(
            checkpoint_id,
            experiment,
            Path(record.repository_root),
            experiment_workspace_id=experiment_workspace_id,
            target_workspace_id=record.workspace_id,
            planner_session_id=planner_session_id,
            planner_agent_id=planner_agent_id,
        )
        return asdict(plan)

    def review_promotion(
        self,
        plan_event_id: str,
        *,
        reviewer_session_id: str,
        reviewer_authority: str,
        decision: str,
        reason: str,
        selected_paths: Sequence[str] = (),
        reviewer_agent_id: str = "",
    ) -> dict[str, Any]:
        event = self.promotions.review(
            plan_event_id,
            reviewer_session_id=reviewer_session_id,
            reviewer_authority=reviewer_authority,
            decision=decision,
            reason=reason,
            selected_paths=selected_paths,
            reviewer_agent_id=reviewer_agent_id,
        )
        return asdict(event)

    def apply_reviewed(
        self,
        review_event_id: str,
        *,
        holder_session_id: str,
        active_workspace_root: str | Path,
        holder_agent_id: str = "",
        max_paths: int = 500,
    ) -> dict[str, Any]:
        root = _real_directory(active_workspace_root, "active_workspace_root")
        result = self.promotions.apply_reviewed(
            review_event_id,
            holder_session_id=holder_session_id,
            holder_agent_id=holder_agent_id,
            expected_target_root=root,
            max_paths=max_paths,
        )
        return asdict(result)

    def list_checkpoints_for_root(
        self, workspace_root: str | Path, *, limit: int = 50
    ) -> list[dict[str, Any]]:
        records = self.history.list_workspace_checkpoints(
            workspace_id=stable_workspace_id(workspace_root), limit=limit
        )
        return [asdict(record) for record in records]

    def list_active_experiments(
        self, *, checkpoint_id: str = "", limit: int = 100
    ) -> list[dict[str, Any]]:
        leases = self.history.list_workspace_leases(state="active", limit=limit)
        return [
            asdict(lease)
            for lease in leases
            if lease.purpose == "experiment_write"
            and (
                not checkpoint_id
                or str(lease.metadata.get("checkpoint_id") or "") == checkpoint_id
            )
        ]

    def assert_checkpoint_source(
        self, checkpoint_id: str, workspace_root: str | Path
    ) -> None:
        """Require a checkpoint to belong to the exact active workspace."""

        record = self.history.get_workspace_checkpoint(checkpoint_id)
        root = _real_directory(workspace_root, "workspace_root")
        if (
            record.workspace_id != stable_workspace_id(root)
            or Path(record.repository_root).resolve(strict=True) != root
        ):
            raise ConversationHistoryConflict(
                "checkpoint does not belong to the active request workspace"
            )

    def assert_plan_target(
        self, plan_event_id: str, workspace_root: str | Path
    ) -> None:
        plan = self.promotions.get_plan(plan_event_id)
        root = _real_directory(workspace_root, "workspace_root")
        if Path(plan.target_root).resolve(strict=True) != root:
            raise ConversationHistoryConflict(
                "promotion plan does not target the active request workspace"
            )

    def _active_experiment_root(
        self, checkpoint_id: str, experiment_workspace_id: str
    ) -> Path:
        leases = self.history.list_workspace_leases(
            workspace_id=experiment_workspace_id,
            state="active",
            limit=10,
        )
        matching = [
            lease
            for lease in leases
            if lease.purpose == "experiment_write"
            and str(lease.metadata.get("checkpoint_id") or "") == checkpoint_id
        ]
        if len(matching) != 1:
            raise ConversationHistoryConflict(
                "exactly one active experiment lease is required"
            )
        root = _real_directory(matching[0].workspace_root, "experiment_root")
        try:
            root.relative_to(self.experiments_root)
        except ValueError as exc:
            raise ConversationHistoryConflict(
                "experiment lease is outside the managed experiment root"
            ) from exc
        return root


def get_workspace_control_service() -> WorkspaceControlService:
    """Return the process-wide service over the shared durable stores."""

    global _control_instance
    with _control_lock:
        if _control_instance is None:
            from shared.artifact_store import get_store

            from .conversation_history_api import _history_store

            _control_instance = WorkspaceControlService(_history_store(), get_store())
        return _control_instance


def _real_directory(value: str | Path, field: str) -> Path:
    if not isinstance(value, (str, Path)):
        raise ConversationHistoryValidation(f"{field} must be a path")
    text = str(value).strip()
    if not text:
        raise ConversationHistoryValidation(f"{field} is required")
    path = Path(text)
    if not path.is_absolute():
        raise ConversationHistoryValidation(f"{field} must be absolute")
    try:
        resolved = path.resolve(strict=True)
        metadata = resolved.lstat()
    except OSError as exc:
        raise ConversationHistoryValidation(
            f"{field} must be an existing directory"
        ) from exc
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or int(getattr(metadata, "st_file_attributes", 0) or 0) & _REPARSE_POINT
    ):
        raise ConversationHistoryValidation(f"{field} must be a real directory")
    return resolved


def _workspace_digest(root: Path) -> str:
    return hashlib.sha256(
        os.path.normcase(str(root)).encode("utf-8")
    ).hexdigest()


def _ensure_real_directory(value: Path) -> Path:
    if not value.is_absolute():
        raise ConversationHistoryValidation("experiments_root must be absolute")
    value.mkdir(parents=True, exist_ok=True)
    return _real_directory(value, "experiments_root")
