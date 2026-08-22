"""Tests for steering-authority complete-guard behavior."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import agent_rocko.steering_authority as steering_authority


def test_waiting_steer_blocks_complete():
    state = steering_authority.record_steer(steering_authority.SteeringAuthorityState(), "s-1")

    assert not state.complete_allowed


def test_handled_steer_allows_complete():
    state = steering_authority.record_steer(steering_authority.SteeringAuthorityState(), "s-1")
    state = steering_authority.mark_steer_handled(state, "s-1")
    state = steering_authority.record_review(state)

    assert state.complete_allowed


def test_steer_after_latest_review_blocks_complete():
    state = steering_authority.record_steer(steering_authority.SteeringAuthorityState(), "s-1")
    state = steering_authority.mark_steer_handled(state, "s-1")
    state = steering_authority.record_review(state)
    state = steering_authority.record_steer(state, "s-2")

    assert not state.complete_allowed


def test_handled_steer_after_multiple_reviews_requires_a_new_review():
    state = steering_authority.SteeringAuthorityState()
    state = steering_authority.record_review(state)
    state = steering_authority.record_review(state)
    state = steering_authority.record_steer(state, "s-late")
    state = steering_authority.mark_steer_handled(state, "s-late")

    assert not state.complete_allowed

    state = steering_authority.record_review(state)
    assert state.complete_allowed


def test_frozen_steer_mapping_cannot_be_mutated():
    state = steering_authority.record_steer(
        steering_authority.SteeringAuthorityState(), "s-1"
    )

    with pytest.raises(TypeError):
        state.steers["s-2"] = state.steers["s-1"]
