"""Fresh-source guidance reaches new grants without rewriting saved requests."""
from agent_rocko.task_execution_authorization import _context_text, _POLICY_VERSION
from .test_full_auto_owner_chat_budget import user_input
from .test_task_execution_authorization import USER, grant, task  # noqa: F401


def test_new_grant_checks_current_source_but_keeps_the_existing_finite_budget(task):  # noqa: F811
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    grant(task)
    user_input(authority, capsule)
    rows = authority._records(capsule, 'requirements-user')
    assert rows[0].payload['policy_version'] == _POLICY_VERSION
    assert authority.owner_chat_limits(capsule, 'requirements-user') == {
        'max_turns': 48, 'max_total_tool_calls': 128, 'task_budget_seconds': 1740}
    context = authority.context_suffix(capsule, 'requirements-user')
    assert 'latest named media' in context
    assert 'action=media_page' in context
    assert 'same selected input artifact' in context
    assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0


def test_reopened_old_grant_retains_exact_context_and_new_request_gets_freshness_guidance(task, monkeypatch):  # noqa: F811
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    with monkeypatch.context() as previous:
        previous.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 26)
        saved = grant(task)
        before = authority.context_suffix(capsule, 'requirements-user')
    assert grant(task) == saved
    assert authority.context_suffix(capsule, 'requirements-user') == before == _context_text(2, 26)
    assert 'latest named media' not in before
    grant(task, request='fresh-source-request')
    assert 'latest named media' in authority.context_suffix(capsule, 'fresh-source-request')
