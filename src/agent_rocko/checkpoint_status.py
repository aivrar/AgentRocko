"""Read-only status adapter for authoritative and legacy operation checkpoints.

Provides read-only checkpoint inspection without invoking lifecycle-advancing actions.
Exposes stable JSON-serializable status data with explicit error handling for
missing or malformed checkpoints suitable for CLI error reporting.
"""

import json
from pathlib import Path
from typing import Any, Dict, Optional

from .bounded_json import BoundedJsonError, read_bounded_json
from .single_assignment_operation import SingleAssignmentOperation
from .repository_vertical_slice import RepositoryVerticalSliceOperation
from .work_path_view import render


class CheckpointStatusError(Exception):
    """Base exception for checkpoint-related errors."""
    pass


class CheckpointMissingError(CheckpointStatusError):
    """Raised when a required checkpoint file is not found."""
    
    def __init__(self, checkpoint_path: Path):
        self.checkpoint_path = checkpoint_path
        super().__init__(f"Checkpoint not found at: {checkpoint_path}")


class CheckpointMalformedError(CheckpointStatusError):
    """Raised when a checkpoint file exists but has invalid content."""
    
    def __init__(self, checkpoint_path: Path, reason: str):
        self.checkpoint_path = checkpoint_path
        self.reason = reason
        super().__init__(f"Checkpoint malformed at {checkpoint_path}: {reason}")


class CheckpointStatusAdapter:
    """Read-only adapter for inspecting checkpoint status without advancing lifecycle.
    
    Reconstructs the SingleAssignmentOperation/work-path model from a valid checkpoint
    and exposes stable JSON-serializable status fields.
    """
    
    def __init__(self, checkpoint_path: Path):
        """Initialize adapter with path to checkpoint file.
        
        Args:
            checkpoint_path: Path to the checkpoint JSON file.
            
        Raises:
            CheckpointMissingError: If checkpoint file does not exist.
        """
        self.checkpoint_path = checkpoint_path
        self._data: Optional[Dict[str, Any]] = None
        self._operation: Optional[SingleAssignmentOperation] = None
        self._repository_operation: Optional[RepositoryVerticalSliceOperation] = None
        
    def load(self) -> bool:
        """Load checkpoint data from disk.
        
        Returns:
            True if checkpoint was successfully loaded.
            
        Raises:
            CheckpointMissingError: If checkpoint file does not exist.
            CheckpointMalformedError: If checkpoint content is invalid.
        """
        # Read the payload here only to provide CLI-friendly errors.  Model
        # reconstruction below is deliberately read-only; unlike ``create``
        # it never persists an initial state or applies a transition.
        try:
            raw_data = read_bounded_json(self.checkpoint_path)
        except FileNotFoundError as exc:
            raise CheckpointMissingError(self.checkpoint_path) from exc
        except (OSError, UnicodeError, json.JSONDecodeError, BoundedJsonError) as e:
            raise CheckpointMalformedError(
                self.checkpoint_path,
                f"Invalid JSON: {e}" if isinstance(e, json.JSONDecodeError) else str(e)
            ) from e
        if not isinstance(raw_data, dict):
            raise CheckpointMalformedError(self.checkpoint_path, "Checkpoint root must be a JSON object")
        legacy_fields = {"session_id", "operation_type", "work_path", "assignment", "receipt_ids"}
        # The runner's real checkpoint also contains ``assignment`` and
        # ``receipt_ids``; those names alone must not make its nested path
        # payload look like the older flat adapter format.  The flat format
        # is identified by one of its top-level identity/path fields.
        present_legacy = {"session_id", "operation_type", "work_path"}.intersection(raw_data)
        if present_legacy and not legacy_fields.issubset(raw_data):
            missing = ", ".join(sorted(legacy_fields - raw_data.keys()))
            raise CheckpointMalformedError(
                self.checkpoint_path, f"Missing required fields: {missing}"
            )
        if legacy_fields.issubset(raw_data):
            if not isinstance(raw_data["assignment"], dict) or not isinstance(raw_data["receipt_ids"], list):
                raise CheckpointMalformedError(
                    self.checkpoint_path, "assignment must be an object and receipt_ids must be an array"
                )
            if (
                "inspected_paths" in raw_data
                and raw_data["inspected_paths"] is not None
                and not isinstance(raw_data["inspected_paths"], list)
            ):
                raise CheckpointMalformedError(
                    self.checkpoint_path, "inspected_paths must be an array"
                )
            self._data = raw_data
            return True
        repository_fields = {
            "schema_version",
            "path",
            "workspace",
            "worker",
            "mailbox",
            "connection",
            "artifacts",
        }
        repository_unique_fields = {
            "workspace",
            "worker",
            "mailbox",
            "connection",
            "artifacts",
        }
        if repository_unique_fields.intersection(raw_data):
            if not repository_fields.issubset(raw_data):
                missing = ", ".join(sorted(repository_fields - raw_data.keys()))
                raise CheckpointMalformedError(
                    self.checkpoint_path,
                    f"Missing required repository fields: {missing}",
                )
            try:
                self._repository_operation = (
                    RepositoryVerticalSliceOperation.reconstruct(
                        self.checkpoint_path
                    )
                )
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                raise CheckpointMalformedError(
                    self.checkpoint_path, str(exc) or "invalid repository checkpoint"
                ) from exc
            self._data = self._repository_operation.state.to_dict()
            return True
        try:
            self._operation = SingleAssignmentOperation.reconstruct(self.checkpoint_path)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            raise CheckpointMalformedError(
                self.checkpoint_path, str(e) or "invalid checkpoint"
            ) from e
        # Keep the reconstructed path as the source of truth.  In particular,
        # do not call an operation action merely to discover its status.
        self._data = self._operation.path.to_dict()
        return True

    @property
    def operation(self) -> SingleAssignmentOperation:
        """Return the reconstructed operation without advancing its path."""
        if self._operation is None:
            self.load()
        if self._operation is None:
            raise CheckpointStatusError(
                "legacy checkpoints do not expose SingleAssignmentOperation"
            )
        return self._operation

    @property
    def repository_operation(self) -> RepositoryVerticalSliceOperation:
        """Return the authoritative repository operation without advancing it."""
        if self._data is None:
            self.load()
        if self._repository_operation is None:
            raise CheckpointStatusError(
                "checkpoint does not expose RepositoryVerticalSliceOperation"
            )
        return self._repository_operation
    
    @property
    def session_id(self) -> str:
        """Get session identifier from checkpoint."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return self._repository_operation.state.session.session_id
        return str(self._data["session_id"]) if self._operation is None else render(self.operation.path)["session"]
    
    @property
    def operation_type(self) -> str:
        """Get operation type from checkpoint."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return "repository-vertical-slice"
        return str(self._data["operation_type"]) if self._operation is None else "single-assignment"
    
    @property
    def work_path(self) -> Optional[str]:
        """Get the serialized work path without host-platform normalization.

        Checkpoints may move between the Linux control plane and Windows
        clients.  Converting a serialized POSIX path through ``Path`` on
        Windows changes its separators and therefore violates the stable JSON
        contract.  Filesystem access continues to use ``checkpoint_path``;
        this property is the opaque path recorded by the checkpoint.
        """
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            for entry in self._repository_operation.state.workspace.entries:
                if entry.key == "repository.root":
                    return str(entry.value)
            return None
        if self._operation is None:
            return str(self._data["work_path"])
        return None
    
    @property
    def assignment(self) -> Dict[str, Any]:
        """Get assignment details from checkpoint."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return render(self._repository_operation.state.path)["assignment"]
        return self._data["assignment"] if self._operation is None else render(self.operation.path)["assignment"]
    
    @property
    def receipt_ids(self) -> list:
        """Get receipt IDs from checkpoint."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return render(self._repository_operation.state.path)["receipt_ids"] or []
        return self._data.get("receipt_ids", []) if self._operation is None else (render(self.operation.path)["receipt_ids"] or [])
    
    @property
    def status(self) -> Optional[str]:
        """Get operation status if present."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return self._repository_operation.state.path.operation_status
        return self._data.get("status") if self._operation is None else render(self.operation.path)["operation_status"]
    
    @property
    def progress(self) -> Optional[float]:
        """Get progress percentage if present."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return None
        return self._data.get("progress") if self._operation is None else None
    
    @property
    def inspected_paths(self) -> list:
        """Get list of inspected paths if present."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return list(self._repository_operation.state.path.inspection_paths)
        return self._data.get("inspected_paths", []) if self._operation is None else render(self.operation.path)["inspection_paths"]
    
    @property
    def resumable(self) -> bool:
        """Check if checkpoint indicates resumability."""
        if self._data is None:
            self.load()
        if self._repository_operation is not None:
            return self._repository_operation.state.path.can_continue_after_reload
        return bool(self._data.get("resumable", False)) if self._operation is None else render(self.operation.path)["can_continue_after_reload"]
    
    def to_json_serializable(self) -> Dict[str, Any]:
        """Return stable JSON-serializable status dictionary.
        
        Returns:
            Dictionary containing all status fields suitable for JSON serialization.
        """
        if self._data is None:
            self.load()
        
        result: Dict[str, Any] = {
            "session": self.session_id,
            "operation_status": self.status,
            "operation_type": self.operation_type,
            "work_path": self.work_path,
            "assignment": self.assignment,
            "receipt_ids": self.receipt_ids,
            "resumable": self.resumable,
        }
        if self.progress is not None:
            result["progress"] = self.progress
        if self.inspected_paths:
            result["inspected_paths"] = self.inspected_paths
        # The work-path view is intentionally duck-typed, so enforce the
        # adapter's public contract at its boundary.  This also prevents a
        # Path, dataclass, or other model object leaking into CLI JSON.
        try:
            return json.loads(json.dumps(result, ensure_ascii=False))
        except (TypeError, ValueError) as exc:
            raise CheckpointMalformedError(
                self.checkpoint_path,
                f"status contains non-serializable data: {exc}",
            ) from exc
    
    def validate_checkpoint(self) -> bool:
        """Validate checkpoint structure without loading full model.
        
        Returns:
            True if checkpoint is valid.
            
        Raises:
            CheckpointMissingError: If checkpoint file does not exist.
            CheckpointMalformedError: If checkpoint content is invalid.
        """
        return self.load()


def create_status_adapter(checkpoint_path: str | Path) -> CheckpointStatusAdapter:
    """Factory function to create a checkpoint status adapter.
    
    Args:
        checkpoint_path: Path to checkpoint file (string or Path).
        
    Returns:
        Configured CheckpointStatusAdapter instance.
    """
    return CheckpointStatusAdapter(Path(checkpoint_path))
