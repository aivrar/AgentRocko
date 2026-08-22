"""Tests for immutable assignment authority claim adjudication."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import agent_rocko.assignment_authority as assignment_authority


def _state(
    *,
    assignment_id: str = "existing",
    role: str = "worker",
    owned_paths: tuple[str, ...] = ("team/worker",),
) -> assignment_authority.AssignmentAuthorityState:
    return assignment_authority.AssignmentAuthorityState(
        claims={
            assignment_id: assignment_authority.AssignmentClaim(
                assignment_id=assignment_id,
                role=role,
                owned_paths=owned_paths,
            )
        }
    )


def _claim(
    assignment_id: str,
    *,
    role: str = "worker",
    owned_paths: tuple[str, ...],
) -> assignment_authority.AssignmentClaim:
    return assignment_authority.AssignmentClaim(
        assignment_id=assignment_id,
        role=role,
        owned_paths=owned_paths,
    )


def test_worker_claims_path_is_accepted():
    state = assignment_authority.AssignmentAuthorityState()
    claim = _claim("worker-1", role="worker", owned_paths=("team/worker-1",))

    next_state, rejection = assignment_authority.claim_assignment(state, claim)

    assert rejection is None
    assert next_state is not None
    assert next_state.claims["worker-1"] == claim


def test_unknown_role_rejection_leaves_state_unchanged():
    state = assignment_authority.AssignmentAuthorityState()
    bad_claim = _claim("bad-role", role="admin", owned_paths=("team/bad",))

    next_state, rejection = assignment_authority.claim_assignment(state, bad_claim)

    assert next_state is None
    assert isinstance(rejection, assignment_authority.AssignmentAuthorityRejection)
    assert rejection.state == state
    assert rejection.state.claims == state.claims
    assert "role: unknown role 'admin'" in rejection.issues


def test_equal_path_overlap_rejection_leaves_state_unchanged():
    state = _state(assignment_id="worker-a", owned_paths=("shared/path",))
    new_claim = _claim("worker-b", owned_paths=("shared/path",))

    next_state, rejection = assignment_authority.claim_assignment(state, new_claim)

    assert next_state is None
    assert isinstance(rejection, assignment_authority.AssignmentAuthorityRejection)
    assert rejection.state == state
    assert rejection.state.claims == state.claims
    assert "owned_paths: overlap with existing claim" in rejection.issues


def test_ancestor_descendant_overlap_rejection_leaves_state_unchanged():
    state = _state(assignment_id="parent", owned_paths=("team/project",))
    new_claim = _claim("child", owned_paths=("team/project/module",))

    next_state, rejection = assignment_authority.claim_assignment(state, new_claim)

    assert next_state is None
    assert isinstance(rejection, assignment_authority.AssignmentAuthorityRejection)
    assert rejection.state == state
    assert rejection.state.claims == state.claims
    assert "owned_paths: overlap with existing claim" in rejection.issues
