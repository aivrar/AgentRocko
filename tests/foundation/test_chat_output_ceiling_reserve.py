"""Regression tests for _chat_output_ceiling mandatory checkpoint reserve."""

from __future__ import annotations

from contextlib import contextmanager
import json

import pytest

from agent_rocko.harness_context import ContextCapacityError
from agent_rocko.harness_event_store import (
    HarnessEventSpec,
    operation_stream_id,
    session_stream_id,
)
from agent_rocko.model_harness_runtime import DEFAULT_HARNESS_SYSTEM_PROMPT, ModelHarnessRuntime
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice
from .test_model_harness_runtime import _runtime, _session


def _runtime_with_orchestrator_prompt(tmp_path, outputs, *, context_tokens=32768, reasoning_reserve=8192):
    base, worker, reviewer = _runtime(tmp_path, outputs)
    worker.context_tokens = context_tokens
    worker.reasoning_output_reserve = reasoning_reserve
    runtime = ModelHarnessRuntime(
        base.store,
        worker,
        reviewer=reviewer,
        artifact_root=tmp_path / "artifacts-reserve",
        system_prompt=DEFAULT_HARNESS_SYSTEM_PROMPT,
    )
    return runtime, worker


def _workflow_notice(runtime, session, *, workflow_id="cycle2c-clean-finish", reason_padding=600):
    operation_id = "op-cycle2c"
    reason = ("Workflow model recovery blocked. " + ("r" * reason_padding))[:512]
    event = runtime.store.append_command(
        command_id=f"workflow-complete-{workflow_id}",
        command={"workflow_id": workflow_id},
        stream_id=operation_stream_id(session, operation_id),
        stream_kind="operation",
        session=session,
        operation_id=operation_id,
        correlation_id=operation_id,
        events=(
            HarnessEventSpec(
                "workflow.completion",
                {
                    "schema_version": 1,
                    "workflow_id": workflow_id,
                    "owner_capsule_id": "rocko",
                    "status": "blocked",
                    "reason": reason,
                    "current_operation_id": operation_id,
                    "round_count": 1,
                },
            ),
        ),
    )[0]
    return WorkflowCompletionNotice.from_event(
        event,
        owner_capsule_id="rocko",
        workflow_id=workflow_id,
    )


def _admission(worker):
    @contextmanager
    def admit(request, binding, **_kwargs):
        def execute(actual, actual_binding, **options):
            assert actual == request and actual_binding == binding
            return worker.execute(actual, **options)

        yield execute

    return admit


def test_cycle2c_full_auto_notification_steps_down_output_ceiling_and_projects_cleanly(tmp_path):
    """Reproduce the 32,768-token + 21,154 B full card + 5.3 KB prompt + notice scenario."""
    runtime, worker = _runtime_with_orchestrator_prompt(tmp_path, ["ok-prior", "ok-notify"])
    session = _session()
    stream = session_stream_id(session)
    runtime._ensure_session(session)

    # Seed a pinned constraint (~230 B, matching e1 overhead) plus prior turns so an earlier checkpoint exists.
    runtime.store.append_command(
        command_id="seed-system-and-history",
        command={"seed": True},
        stream_id=stream,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="seed-system-and-history",
        events=(
            HarnessEventSpec("operation.constraint.accepted", {"content": "Pinned constraint. " + ("s" * 170)}),
            *(
                HarnessEventSpec("chat.user.message", {"content": f"earlier-{i} " + ("h" * 2200)})
                for i in range(4)
            ),
        ),
    )

    prior_system_context = "p" * 19_035
    snapshot = json.dumps(
        {
            "schema_version": 1,
            "instruction_authority": False,
            "records": [{"id": "mem-1", "summary": "m" * 3400}],
            "unavailable": [],
        },
        separators=(",", ":"),
    )
    prior_outcome = runtime.chat(
        session,
        request_id="prior-full-auto-turn",
        prompt="Create the clean-finish deliverable. " + ("u" * 1660),
        system_context=prior_system_context,
        recall_memory=lambda: snapshot,
    )
    assert prior_outcome.status == "completed"

    full_card_system_context = "c" * 21_154
    notice = _workflow_notice(runtime, session)
    # At 12,288 output tokens, projector.max_bytes is starved (~7.8 KB), causing hard_ceiling
    # (< 6,850 B) to fail mandatory automatic checkpointing if _chat_output_ceiling picked 12,288.
    starved = runtime._chat_context_projector(
        worker,
        phase="chat",
        system_context=full_card_system_context,
        max_output_tokens=12288,
    )
    assert starved.max_bytes < 8500

    outcome = runtime.notify(
        session,
        notice=notice,
        validate_notice=lambda _s, _n: None,
        model_admission=_admission(worker),
        system_context=full_card_system_context,
    )
    assert outcome.status == "completed"
    assert worker.requests[-1].max_output_tokens == 4096
    assert any(notice.content in message.content for message in worker.requests[-1].messages)
    assert any("Create the clean-finish deliverable." in message.content for message in worker.requests[-1].messages)


def test_roomy_route_keeps_full_output_ceiling_with_full_card_and_required_history(tmp_path):
    runtime, worker = _runtime_with_orchestrator_prompt(tmp_path, [], context_tokens=65536)
    session = _session()
    stream = session_stream_id(session)
    events = runtime.store.append_command(
        command_id="seed-roomy",
        command={"seed": True},
        stream_id=stream,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="seed-roomy",
        events=(
            HarnessEventSpec("operation.constraint.accepted", {"content": "s" * 190}),
            HarnessEventSpec("chat.user.message", {"content": "u" * 5200}),
            HarnessEventSpec("chat.notification.message", {"content": "n" * 900}),
        ),
    )
    ceiling = runtime._chat_output_ceiling(
        worker,
        system_context="c" * 21_154,
        retained_events=events[-2:],
        events=events,
        request_id="seed-roomy",
    )
    assert ceiling == 12288


def test_output_ceiling_accounts_for_checkpoint_reserve_above_raw_required(tmp_path):
    """Even if max_bytes >= required + 1024, hard_ceiling = max_bytes - max(1024, max_bytes // 16) must fit."""
    runtime, worker = _runtime_with_orchestrator_prompt(tmp_path, [], context_tokens=32768)
    session = _session()
    stream = session_stream_id(session)
    # 5,300 B + 950 B + 230 B + 1,024 B overhead = ~7,500 B needed for hard_ceiling,
    # while projector.max_bytes at 12,288 tokens is ~7,858 B (> required + 1024, but hard_ceiling = 6,834 B!).
    events = runtime.store.append_command(
        command_id="seed-tight-reserve",
        command={"seed": True},
        stream_id=stream,
        stream_kind="session",
        session=session,
        operation_id=None,
        correlation_id="seed-tight-reserve",
        events=(
            HarnessEventSpec("operation.constraint.accepted", {"content": "s" * 190}),
            HarnessEventSpec("chat.user.message", {"content": "u" * 5250}),
            HarnessEventSpec("chat.notification.message", {"content": "n" * 900}),
        ),
    )
    ceiling = runtime._chat_output_ceiling(
        worker,
        system_context="c" * 21_154,
        retained_events=events[-2:],
        events=events,
        request_id="seed-tight-reserve",
    )
    assert ceiling == 4096


def test_irreducible_turn_still_fails_closed_with_context_capacity_error(tmp_path):
    runtime, worker = _runtime_with_orchestrator_prompt(tmp_path, ["must-not-run"], context_tokens=32768)
    session = _session()
    # Even at floor = 512 output tokens (~43 KB max_bytes), a 44 KB required prompt cannot fit.
    with pytest.raises(ContextCapacityError):
        runtime.chat(
            session,
            request_id="irreducible-chat",
            prompt="x" * 44_000,
            system_context="c" * 21_154,
        )
    assert worker.requests == []
