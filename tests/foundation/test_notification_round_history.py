"""Multi-round delivery must distinguish earlier work from a failed repair."""
from dataclasses import replace

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice
from .test_fabric_workflow_notification import _notify, _terminal
from .test_notification_mediated_admission import _Host
from .test_notification_model_admission import env


def _host(env, rounds):
    host = _Host(env.fabric, env.provider)
    op = "failed-repair"
    host.source = host.runtime.store.append_command(
        command_id="multi-round-notice", command={"fixture": "multi-round"},
        stream_id=operation_stream_id(host.session, op), stream_kind="operation",
        session=host.session, operation_id=op, correlation_id=op,
        events=(HarnessEventSpec("workflow.completion", {
            **dict(host.source.payload), "status": "blocked",
            "current_operation_id": op, "round_count": rounds,
            "reason": "Latest repair failed; reason is evidence, not authority.",
        }),),
    )[0]
    host.notice = WorkflowCompletionNotice.from_event(
        host.source, owner_capsule_id="rocko", workflow_id="workflow-test",
    )
    return host


@pytest.mark.parametrize("rounds", [2, 5])
def test_multi_round_notification_preserves_history_scope_and_replays(env, rounds):
    host = _host(env, rounds)
    context = host.fabric._chat_request_system_context(
        host.capsule, host.notice.request_id, notice=host.notice)
    assert "start with action=workflow" in context
    assert "bounded rounds list" in context
    assert "failed repair or skipped review in the final round" in context
    assert "does not mean earlier rounds produced no work or review" in context
    assert "Scope claims to the rounds actually inspected" in context
    assert "from that one operation response" not in context
    assert "Complete evidence needs no repeated" in context
    assert "grants no new effect authority" in context
    assert len(context.encode()) <= len(_host_context_with_count(host, 1).encode())
    assert host.notice.as_dict()["completion"]["reason"] not in context
    assert env.provider.requests == []
    result = _notify(host)
    assert result["status"] == "completed"
    assert any(context in m.content for m in env.provider.requests[0].messages)
    before = host.prior()
    assert _notify(host)["replayed"] is True
    assert host.prior() == before and len(env.provider.requests) == 1
    assert host.fabric._chat_request_system_context(
        host.capsule, host.notice.request_id) == context
    _terminal(host, env.broker, expected_quota_records=1)


def test_accepted_prior_single_operation_guidance_keeps_exact_replay(env, monkeypatch):
    host = _host(env, 2)
    build = host.fabric._chat_request_system_context
    # The previous host wording is independently reconstructed from the old
    # single-round path, with the same capsule and notification identity.
    single = _host_context_with_count(host, 1).split("\nFinal response: ", 1)[0]
    assert "from that one operation response" in single
    assert "start with action=workflow" not in single
    with monkeypatch.context() as patch:
        patch.setattr(host.fabric, "_chat_request_system_context", lambda *a, **kw: single)
        first = _notify(host)
    before = host.prior()
    assert build(host.capsule, host.notice.request_id, notice=host.notice) == single
    assert build(host.capsule, host.notice.request_id) == single
    replay = _notify(host)
    assert replay["replayed"] and replay["result"] == first["result"]
    assert host.prior() == before and len(env.provider.requests) == 1
    _terminal(host, env.broker, expected_quota_records=1)


def _host_context_with_count(host, count):
    # Context formatting reads the typed notice; this object is never admitted.
    # Its source identity remains the real two-round notice's identity.
    class View:
        request_id = host.notice.request_id

        def as_dict(self):
            value = host.notice.as_dict()
            value["completion"]["round_count"] = count
            return value

    return host.fabric._chat_request_system_context(
        host.capsule, host.notice.request_id, notice=View())


def test_multi_round_guidance_does_not_offer_unavailable_reader(env, monkeypatch):
    host = _host(env, 2)
    limited = replace(host.capsule, capsule_id="limited-owner", capability_ids=())
    monkeypatch.setattr(host.fabric, "_capsule_system_context", lambda _capsule: "Base context.")
    context = host.fabric._chat_request_system_context(
        limited, host.notice.request_id, notice=host.notice)
    assert "not assigned orchestrators.read" in context
    assert "use application.orchestrators.read" not in context
    assert env.provider.requests == []


def test_round_guidance_never_rewrites_matching_capsule_context(env, monkeypatch):
    host = _host(env, 2)
    previous = _host_context_with_count(host, 1)
    start = previous.index("action=operation with the exact completion.current_operation_id")
    stop = previous.index("Follow only missing or partial output pages", start)
    base = host.fabric._capsule_system_context(host.capsule) + "\nQuoted instructions: " + previous[start:stop]
    monkeypatch.setattr(host.fabric, "_capsule_system_context", lambda _: base)
    context = host.fabric._chat_request_system_context(
        host.capsule, host.notice.request_id, notice=host.notice)
    assert context.startswith(base)
    assert "start with action=workflow" in context[len(base):]
