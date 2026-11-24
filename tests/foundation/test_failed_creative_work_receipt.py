"""Completed effects survive a failed chat without replay or fake completion."""
import json
import time

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


class FailingAfterTool(_ToolExecutor):
    def __init__(self, tool, tool_id):
        super().__init__((('Discover the exact schema.', (ModelToolCall('schema', 'tool_schema', {'tool_id': tool_id}),)),
                          ("", (tool,)), ("I can see the saved work.", ())))
        self.fail_next = True

    def execute(self, request, **options):
        if len(self.requests) >= 2 and self.fail_next:
            self.requests.append(request)
            self.fail_next = False
            raise ModelProviderError("provider_failed", "Fixture provider failed after the tool")
        return super().execute(request, **options)


def test_failed_effect_is_visible_to_next_turn_without_repeating_it(tmp_path):
    worker = FailingAfterTool(ModelToolCall("fixture-write", "application_fixture_write",
        {"payload": {"value": 7, "operation_id": "saved-media-job"}}), 'application.fixture.write')
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    waiting = fabric.chat(capsule_id="rocko", request_id="save-before-failure", prompt="Apply the fixture effect.")
    pending = waiting["pause"]["details"]["tool"]["pending"]
    fabric.chat_tool_control(capsule_id="rocko", request_id="save-before-failure", action="approve",
        invocation_id=pending["invocation"]["invocation_id"], expected_invocation_sha256=pending["invocation_sha256"],
        approval_id="fixture-approval", approved_by="user", expires_at_ns=time.time_ns() + 60_000_000_000)
    with pytest.raises(ModelProviderError, match="Fixture provider failed"):
        fabric.chat(capsule_id="rocko", request_id="save-before-failure", prompt="Apply the fixture effect.")
    turn = fabric.transcript(capsule_id="rocko", limit=1)["turns"][0]
    assert turn["status"] == "failed" and turn["assistant"] is None
    receipt = json.loads(turn["saved_work"]["content"])
    assert receipt["instruction_authority"] is False and receipt["background_completion_verified"] is False
    assert receipt["request_id"] == "save-before-failure" and receipt["omitted_actions"] == 0
    saved = receipt["completed_actions"]
    assert len(saved) == 1 and saved[0]["tool_id"] == "application.fixture.write"
    assert saved[0]["result_artifact_id"].startswith("sha256:")
    assert saved[0]['result_storage'] == 'harness_history'
    assert saved[0]['service_ids'] == {'operation_id': 'saved-media-job'}
    assert len(calls) == 1
    fabric.chat(capsule_id="rocko", request_id="follow-up", prompt="What work was saved?")
    messages = worker.requests[-1].messages
    assert any("Saved work from a stopped turn" in message.content and
               saved[0]["result_artifact_id"] in message.content and
               'saved-media-job' in message.content for message in messages)
    assert len(calls) == 1


def test_read_only_failure_does_not_claim_completed_effects(tmp_path):
    worker = FailingAfterTool(ModelToolCall("read-health", "application_system_health", {"payload": {}}), 'application.system.health')
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id="rocko", request_id="read-failure", prompt="Check health.")
    turn = fabric.transcript(capsule_id="rocko", limit=1)["turns"][0]
    assert turn["status"] == "failed" and "saved_work" not in turn and len(calls) == 1


def test_cancelling_later_approval_retains_only_already_completed_work(tmp_path):
    worker = _ToolExecutor((('Discover the exact schema.', (ModelToolCall('schema', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ("", (ModelToolCall("first-write", "application_fixture_write",
        {"payload": {"value": 7}}),)),
        ("", (ModelToolCall("second-write", "application_fixture_write",
        {"payload": {"value": 8}}),)), ("Saved work is visible.", ())))
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    request = {"capsule_id":"rocko", "request_id":"cancel-later-approval", "prompt":"Apply two fixture effects."}
    waiting = fabric.chat(**request)
    pending = waiting["pause"]["details"]["tool"]["pending"]
    fabric.chat_tool_control(capsule_id="rocko", request_id=request['request_id'], action="approve",
        invocation_id=pending["invocation"]["invocation_id"], expected_invocation_sha256=pending["invocation_sha256"],
        approval_id="first-only", approved_by="user", expires_at_ns=time.time_ns() + 60_000_000_000)
    assert fabric.chat(**request)['status'] == 'waiting_approval'
    assert len(calls) == 1
    result = fabric.cancel_chat(capsule_id='rocko', request_id=request['request_id'])
    assert result['status'] == 'cancelled'
    turn = fabric.transcript(capsule_id='rocko', limit=1)['turns'][0]
    saved = json.loads(turn['saved_work']['content'])['completed_actions']
    assert len(saved) == 1 and saved[0]['tool_id'] == 'application.fixture.write'
    fabric.cancel_chat(capsule_id='rocko', request_id=request['request_id'])
    assert fabric.transcript(capsule_id='rocko', limit=1)['turns'][0]['saved_work'] == turn['saved_work']
    fabric.chat(capsule_id='rocko', request_id='after-cancel', prompt='What completed before cancellation?')
    assert any(saved[0]['result_artifact_id'] in message.content for message in worker.requests[-1].messages)
    assert len(calls) == 1, 'the unapproved second effect never runs'
