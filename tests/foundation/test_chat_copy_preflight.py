"""Reject an unavailable copy before saving chat permissions or mailbox work."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.harness_event_store import session_stream_id
from .test_conversation_branches import invoke
from .test_workspace_session_release import _fork_fixture


def setup(tmp_path):
    fabric, registry, context, creation = _fork_fixture(tmp_path)
    invoke(registry, context, creation)
    fabric.grant_visibility(grant_id='user-can-send', subject_capsule_id='branch',
        grantee_kind='user', grantee_id='user', scope_kind='capsule', scope_id='branch',
        permissions=['publish_content'], expires_at_ns=None, command_id='allow-user-chat')
    context = replace(context, principal=ApplicationPrincipal.internal('user', ('orchestrators:chat',)))
    return fabric, registry, context


@pytest.mark.parametrize('options', [
    {},
    {'execution_policy': {'mode': 'full_auto', 'max_effects': 4}},
    {'isolated_builds': {'max_candidates': 1}},
    {'execution_policy': {'mode': 'full_auto', 'max_effects': 4},
     'workspace_task': {'experiment_id': 'project-copy',
                        'editable_paths': ['pyproject.toml'], 'commands': [],
                        'max_writes': 1, 'max_runs': 0}},
])
def test_missing_copy_leaves_no_grant_mailbox_or_authorized_activity(tmp_path, options):
    fabric, registry, context = setup(tmp_path)
    capsule = fabric._chat_capsule('branch')
    root = fabric.capsule_workspace_root('branch')
    root.rename(root.with_name('missing-copy'))
    graph_before = fabric.event_store.read_stream(fabric.agent_graph.stream_id)
    session_before = fabric.event_store.read_stream(session_stream_id(capsule.session))
    activity = []
    result = registry.stream('orchestrators.chat',
        context,
        {'action': 'send', 'capsule_id': 'branch', 'request_id': 'missing',
         'prompt': 'Inspect the project.', 'stream': True, **options},
        lambda event: activity.append(event.as_dict()) or True)
    assert not result.ok
    assert result.status != 403, result
    assert not fabric.harness.runtime.worker.requests
    assert fabric.event_store.read_stream(fabric.agent_graph.stream_id) == graph_before
    assert fabric.event_store.read_stream(session_stream_id(capsule.session)) == session_before
    assert not any('authorization' in str(event) and 'completed' in str(event) for event in activity)
    for authority in (fabric.task_execution_authority, fabric.task_build_authority,
                      fabric.task_workspace_authority):
        assert not authority._records(capsule, 'missing')


def test_exact_completed_request_replays_without_live_copy_or_renewed_grant(tmp_path):
    fabric, registry, context = setup(tmp_path)
    payload = {'action': 'send', 'capsule_id': 'branch', 'request_id': 'saved',
               'prompt': 'Inspect the project.', 'stream': False,
               'execution_policy': {'mode': 'full_auto', 'max_effects': 4}}
    first = registry.invoke('orchestrators.chat', context, payload)
    assert first.ok, first
    capsule = fabric._chat_capsule('branch')
    before = fabric.task_execution_authority._records(capsule, 'saved')
    assert before
    root = fabric.capsule_workspace_root('branch')
    root.rename(root.with_name('missing-copy'))
    again = registry.invoke('orchestrators.chat', context, payload)
    assert again.ok and again.result['replayed'], again
    assert again.result['result'] == first.result['result']
    assert fabric.task_execution_authority._records(capsule, 'saved') == before
    assert len(fabric.harness.runtime.worker.requests) == 1
