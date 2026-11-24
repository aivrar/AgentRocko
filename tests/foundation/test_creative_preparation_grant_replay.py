"""A preparation hint must not alter an already authorized creative request."""
import hashlib
import time

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.task_execution_authorization import _context_text
from .test_task_execution_authorization import PROMPT, grant, task  # noqa: F401


def test_saved_v17_grant_keeps_exact_context_and_budget_after_new_guidance(task):  # noqa: F811
    scenario, runtime, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric.harness.runtime._ensure_session(capsule.session)
    now = time.time_ns()
    value = dict(schema_version=1, policy_version=17, capsule_id='rocko', request_id='requirements-user',
        prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(), options={'mode': 'full_auto', 'max_effects': 2},
        granted_by='user', granted_at_ns=now,
        expires_at_ns=now + min(86400, runtime.delivery.journal.limits.lifetime_seconds)*10**9)
    correlation = authority._correlation('rocko', 'requirements-user')
    event = scenario.fabric.event_store.append_command(command_id=correlation, command=value,
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=correlation, events=(HarnessEventSpec('task.execution.granted', value),))[0]
    expected = _context_text(2, 17)
    assert grant(task) == {key: getattr(event, key) for key in ('stream_id', 'event_id', 'event_hash')}
    assert authority.context_suffix(capsule, 'requirements-user') == expected
    assert authority._records(capsule, 'requirements-user')[0].payload == value
    assert 'comfy-private-start' not in expected
    assert 'comfy-private-start' in _context_text(2, 18)
