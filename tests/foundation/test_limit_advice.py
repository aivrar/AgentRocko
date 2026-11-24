"""Source282: a workflow blocked by a limit AR enforces tells its owner what to do; every other notice keeps its bytes."""
import json
import re
from pathlib import Path

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, operation_stream_id
from agent_rocko.harness_reportable_errors import ADVICE, REPORTABLE, limit_advice
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice, _canonical

from .test_harness_event_store import _session

ROOT = Path(__file__).resolve().parents[2]


def _notice(tmp_path, status, reason):
    store, session = HarnessEventStore(tmp_path / "events.sqlite3"), _session()
    event = store.append_command(
        command_id="completion-" + status, command={"action": "completion-fixture"},
        stream_id=operation_stream_id(session, "op-1"), stream_kind="operation", session=session,
        operation_id="op-1", correlation_id="op-1",
        events=(HarnessEventSpec("workflow.completion", {
            "schema_version": 1, "workflow_id": "workflow-test", "owner_capsule_id": "rocko", "status": status,
            "reason": reason, "current_operation_id": "op-1", "round_count": 1}),),
    )[0]
    return event, WorkflowCompletionNotice.from_event(event, owner_capsule_id="rocko", workflow_id="workflow-test")


@pytest.mark.parametrize("code", sorted(REPORTABLE))
def test_a_limit_block_carries_its_advice(tmp_path, code):
    _, notice = _notice(tmp_path, "blocked", code + ":ra")
    value = notice.as_dict()
    assert value["limit_advice"] == ADVICE[code] and value["completion"]["reason"] == code + ":ra"
    assert value["instruction_authority"] is False
    assert limit_advice(code) == ADVICE[code]  # The assessment's reason has no workload part.


@pytest.mark.parametrize("status,reason", [
    ("blocked", "workload_execution_failed:ra"), ("blocked", "review_or_output_invalid:evidence prompt exceeds"),
    ("accepted", "reviews_accepted"), ("cancelled", "user_cancelled"),
    ("accepted", "evidence_prompt_over_bound"),  # Only a block gets advice.
])
def test_every_other_notice_keeps_its_exact_bytes(tmp_path, status, reason):
    event, notice = _notice(tmp_path, status, reason)
    source = dict(stream_id=event.stream_id, event_id=event.event_id, event_hash=event.event_hash)
    assert notice.content == _canonical(dict(schema_version=1, origin="workflow.completion",
                                             instruction_authority=False, source=source,
                                             completion=dict(event.payload)))


def test_no_advice_for_anything_unregistered():
    for reason in (None, 3, "", "ValueError", "executor_error:evidence_prompt_over_bound", "toString:x"):
        assert limit_advice(reason) is None


def test_the_panels_say_exactly_what_the_agent_is_told():
    text = (ROOT / "src/agent_rocko/ui/saved-chat-activity.js").read_text(encoding="utf-8")
    block = text[text.index("export const HARNESS_LIMIT_EXPLANATIONS"):]
    block = block[:block.index("});")]
    pairs = dict(re.findall(r'^\s+(\w+): ("(?:[^"\\]|\\.)*"),?$', block, re.M))
    assert {code: json.loads(value) for code, value in pairs.items()} == ADVICE
