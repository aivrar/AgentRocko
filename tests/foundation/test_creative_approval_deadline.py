"""Real saved approvals cannot grant work after the chat turn expires."""
import json
import time

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


def test_expired_chat_approval_is_hidden_and_refused_without_granting(tmp_path, monkeypatch):
    worker = _ToolExecutor((("Apply this exact fixture effect.", (ModelToolCall(
        "fixture-write", "application_fixture_write", {"payload": {"value": 7}}),)),))
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    # Scripted calls do not discover tools; advertise this already authorized fixture.
    monkeypatch.setattr(fabric, "_recent_chat_tool_ids", lambda *_: ["application.fixture.write"])
    waiting = fabric.chat(capsule_id="rocko", request_id="expiry-request", prompt="Assess the missing capability.")
    assert waiting["status"] == "waiting_approval"
    pending = waiting["pause"]["details"]["tool"]["pending"]
    current = fabric.chat_tool_control(capsule_id="rocko", request_id="expiry-request", action="pending")
    assert len(current["pending"]) == 1 and current["approval_window"]["expired"] is False
    deadline = current["approval_window"]["deadline_at_ms"] * 1_000_000
    monkeypatch.setattr(time, "time_ns", lambda: deadline + 1_000_000)
    expired = fabric.chat_tool_control(capsule_id="rocko", request_id="expiry-request", action="pending")
    assert expired["pending"] == [] and expired["approval_window"]["expired"] is True
    invocation_id = pending["invocation"]["invocation_id"]
    assert fabric.chat_tool_control(capsule_id="rocko", request_id="expiry-request", action="status",
                                   invocation_id=invocation_id)["state"] == "expired"
    with pytest.raises(ValueError, match="turn has expired; no approval was saved"):
        fabric.chat_tool_control(capsule_id="rocko", request_id="expiry-request", action="approve",
            invocation_id=invocation_id, expected_invocation_sha256=pending["invocation_sha256"],
            approval_id="late-approval", approved_by="user", expires_at_ns=deadline + 60_000_000_000)
    # Pending remains an unapproved historical request; no handler or new model call ran.
    assert len(worker.requests) == 1 and not calls
