"""Grant changes stop fresh inference; saved results and final answers remain usable."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from .test_public_research_workflow import setup
from .test_workflow_task_requirements import create_from_user
from . import test_task_execution_authorization as support


def prepared(tmp_path, monkeypatch):
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    authority = scenario.fabric.task_execution_authority
    authority.grant(support.USER, capsule_id='rocko', request_id='requirements-user',
                    prompt=support.PROMPT,
                    options={'mode': 'full_auto', 'max_effects': 1, 'allow_public_research': True})
    create_from_user(scenario, runtime, support.PROMPT)
    original = scenario.worker.execute
    calls = []

    def execute(request, **kwargs):
        calls.append(request)
        result = original(request, **kwargs)
        if len(calls) == 1:
            return replace(result, content='', finish_reason='tool_calls',
                           tool_calls=(ModelToolCall('search-one', 'web_search', {'query': 'public reference'}),))
        return result

    scenario.worker.execute = execute
    return scenario, authority, transport, calls


@pytest.mark.parametrize('change', ['revoke', 'expire', 'pending_revoke'])
def test_changed_grant_blocks_first_dispatch_without_model_or_http(tmp_path, monkeypatch, change):
    scenario, authority, transport, calls = prepared(tmp_path, monkeypatch)

    def invalidate():
        if change == 'expire':
            owner = scenario.fabric._chat_capsule('rocko')
            expiry = authority._records(owner, 'requirements-user')[0].payload['expires_at_ns']
            monkeypatch.setattr('agent_rocko.task_execution_authorization.time',
                                SimpleNamespace(time_ns=lambda: expiry))
        else:
            authority.revoke(support.USER, capsule_id='rocko', request_id='requirements-user')

    if change == 'pending_revoke':
        original = scenario.fabric.run_operation

        def pending(**kwargs):
            # The workflow has already prepared and bound its pending round.
            assert scenario.controller._journal(scenario.workflow_id).snapshot()['rounds']
            invalidate()
            return original(**kwargs)

        monkeypatch.setattr(scenario.fabric, 'run_operation', pending)
    else:
        invalidate()
    assert scenario.run()['status'] == 'blocked'
    assert not calls and not transport.calls
    support._clear(scenario.broker)


def test_revocation_after_a_search_prevents_the_next_model_call(tmp_path, monkeypatch):
    scenario, authority, transport, calls = prepared(tmp_path, monkeypatch)
    fetch = transport.fetch

    def fetch_then_revoke(*args, **kwargs):
        result = fetch(*args, **kwargs)
        authority.revoke(support.USER, capsule_id='rocko', request_id='requirements-user')
        return result

    transport.fetch = fetch_then_revoke
    assert scenario.run()['status'] == 'blocked'
    assert len(calls) == len(transport.calls) == 1
    support._clear(scenario.broker)


@pytest.mark.parametrize('repair', [False, True])
def test_last_search_can_be_answered_and_a_repair_gets_only_the_saved_results(tmp_path, monkeypatch, repair):
    # Source193 (auditor 153313): the limit counts actions, not inference (policy 37). A repair round of the same
    # workflow starts on its own saved, succeeded sources: provider_preflight waives only the "actions left" check,
    # through eligible_saved_repair. Every further search is refused with the saved-results message and never sent.
    scenario, authority, transport, calls = prepared(tmp_path, monkeypatch)
    if repair:
        scenario.mode = 'repair'
        inner = scenario.worker.execute

        def execute(request, **kwargs):
            result = inner(request, **kwargs)
            if len(calls) == 3:  # The repair round's first call asks for one more search.
                return replace(result, content='', finish_reason='tool_calls',
                               tool_calls=(ModelToolCall('search-two', 'web_search', {'query': 'once more'}),))
            return result

        scenario.worker.execute = execute
    result = scenario.run()
    assert result['status'] == 'accepted' and len(transport.calls) == 1
    if repair:
        assert len(calls) == 4 and len(result['rounds']) == 2
        refused = [message.content for message in calls[3].messages
                   if 'Automatic action limit reached' in message.content]
        assert refused and 'Use the saved results to answer' in refused[0]
    else:
        assert len(calls) == 2
        authority.revoke(support.USER, capsule_id='rocko', request_id='requirements-user')
        assert scenario.run()['status'] == 'accepted'
        assert len(calls) == 2 and len(transport.calls) == 1
    support._clear(scenario.broker)


def test_a_repair_on_saved_results_stops_at_the_repair_round_limit(tmp_path, monkeypatch):
    scenario, authority, transport, calls = prepared(tmp_path, monkeypatch)
    scenario.mode = 'always_reject'
    result = scenario.run()
    limit = result['policy']['max_repair_rounds']
    assert result['status'] == 'blocked' and result['reason'].startswith('no_progress:not_reduced:')
    expected_rounds = 3 if limit is None else limit + 1
    assert len(result['rounds']) == expected_rounds
    assert len(calls) == 1 + expected_rounds and len(transport.calls) == 1
    support._clear(scenario.broker)


def test_a_revoked_grant_stops_the_repair_before_its_model_call(tmp_path, monkeypatch):
    scenario, authority, transport, calls = prepared(tmp_path, monkeypatch)
    scenario.mode = 'repair'
    review = scenario.reviewer.execute

    def execute(request, **kwargs):
        result = review(request, **kwargs)
        authority.revoke(support.USER, capsule_id='rocko', request_id='requirements-user')
        return result

    scenario.reviewer.execute = execute
    assert scenario.run()['status'] == 'blocked'
    assert len(calls) == 2 and len(transport.calls) == 1
    support._clear(scenario.broker)
