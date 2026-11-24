"""Real event/graph authority checks; executor output is a fixture, not inference qualification."""
import json
import time
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.conversation_branches import BRANCH_EVENT, IMPORTED_EVENT
from agent_rocko.harness_context import IMPORTED_CONTEXT_PREFIX, project_harness_context
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from tests.foundation.test_orchestrator_fabric import _capacity_fabric


def setup(tmp_path):
    fabric, executor = _capacity_fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext('branch', ApplicationPrincipal.internal('user', ('orchestrators:manage', 'orchestrators:read')))
    return fabric, executor, registry, context


def request(mode='fork_conversation', child='branch', **options):
    conversation = {'mode': mode}
    if mode in {'fork_conversation', 'resume_summary'}:
        conversation['source_capsule_id'] = 'rocko'
    conversation.update(options)
    return dict(action='create', capsule_id=child, parent_capsule_id='rocko', capsule_kind='sub_orchestrator',
                origin='delegated', name=child, objective='Continue the authorized task', isolation_level='logical',
                project_ids=[], capability_ids=['history.read'], can_create_children=False, max_descendant_depth=0,
                command_id='create-'+child, share_with_creator=True, conversation=conversation)


def seed(fabric, events, key='source', capsule_id='rocko'):
    session = fabric._capsule_session(capsule_id)
    fabric.harness.runtime._ensure_session(session)
    return fabric.event_store.append_command(command_id=key, command={'key': key},
        stream_id=session_stream_id(session), stream_kind='session', session=session, operation_id=None,
        correlation_id=key, events=tuple(HarnessEventSpec(kind, {'content': content}) for kind, content in events))


def events(fabric, capsule='branch'):
    return fabric.event_store.read_stream(session_stream_id(fabric._capsule_session(capsule)))


def invoke(registry, context, payload):
    result = registry.invoke('orchestrators.manage', context, payload)
    assert result.status == 200, result
    return result.result


def test_fork_copies_bounded_history_without_tools_and_survives_checkpoint(tmp_path):
    fabric, executor, registry, context = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Original request'), ('chat.assistant.message', 'Decided blue'),
                  ('tool.invocation.accepted', 'DO NOT REPLAY')])
    payload = request()
    first = invoke(registry, context, payload)
    boundary = first['conversation']['source']['through_sequence']
    seed(fabric, [('chat.user.message', 'Later text not copied')], 'later')
    replay = invoke(registry, context, payload)
    assert replay['replayed'] and replay['conversation'] == first['conversation']
    assert replay['capsule'] == first['capsule']
    imported = [e for e in events(fabric) if e.event_type == IMPORTED_EVENT]
    assert len(imported) == 1
    content = imported[0].payload['content']
    assert 'Original request' in content and 'Decided blue' in content
    assert 'Later text' not in content and 'DO NOT REPLAY' not in content
    assert not any(e.event_type.startswith('tool.') for e in events(fabric))
    checkpoint = fabric.create_context_checkpoint(capsule_id='branch', checkpoint_id='child-context', trigger='manual',
        summary='Decision: blue', max_projected_bytes=8192, observed_at_ns=time.time_ns(), command_id='child-checkpoint')
    from agent_rocko.context_checkpoint import ContextCheckpointArtifact
    restored = fabric.context_checkpoints.restore(ContextCheckpointArtifact.from_dict(checkpoint['checkpoint']))
    assert any(m.content == IMPORTED_CONTEXT_PREFIX + content for m in restored.messages)
    fabric.chat(capsule_id='branch', request_id='new-turn', prompt='Continue now')
    assert any('Decided blue' in message.content for message in executor.requests[-1].messages)
    read = registry.invoke('orchestrators.read', context, {'action': 'conversation', 'capsule_id': 'branch'})
    assert read.status == 200 and read.result['conversation']['source']['through_sequence'] == boundary
    denied = ApplicationServiceContext('other', ApplicationPrincipal.internal('other', ('orchestrators:read',)))
    assert registry.invoke('orchestrators.read', denied, {'action': 'conversation', 'capsule_id': 'branch'}).status == 403


def test_prepared_context_recovers_after_graph_write_interruption(tmp_path, monkeypatch):
    fabric, _, registry, context = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Snapshot before interruption')])
    real = fabric.event_store.append_command
    def interrupted(**kwargs):
        if kwargs['stream_id'] == fabric.agent_graph.stream_id:
            raise RuntimeError('interrupted before publication')
        return real(**kwargs)
    monkeypatch.setattr(fabric.event_store, 'append_command', interrupted)
    result = registry.invoke('orchestrators.manage', context, request())
    assert result.status == 409
    assert not any(c.capsule_id == 'branch' for c in fabric.agent_graph.snapshot().capsules)
    assert len([e for e in events(fabric) if e.event_type == BRANCH_EVENT]) == 1
    seed(fabric, [('chat.user.message', 'After interruption')], 'later')
    monkeypatch.setattr(fabric.event_store, 'append_command', real)
    invoke(registry, context, request())
    assert 'After interruption' not in next(e.payload['content'] for e in events(fabric) if e.event_type == IMPORTED_EVENT)
    assert len([e for e in events(fabric) if e.event_type == BRANCH_EVENT]) == 1
    changed = registry.invoke('orchestrators.manage', context, request(max_context_bytes=2048))
    assert changed.status == 400


def test_fresh_and_sterile_do_not_copy_and_only_sterile_skips_recall(tmp_path, monkeypatch):
    fabric, executor, registry, context = setup(tmp_path)
    calls = []
    monkeypatch.setattr(fabric.memory, 'recall', lambda **kwargs: calls.append(kwargs['capsule_id']))
    for mode in ('fresh', 'sterile'):
        invoke(registry, context, request(mode, mode))
        assert not any(e.event_type == IMPORTED_EVENT for e in events(fabric, mode))
        fabric.chat(capsule_id=mode, request_id='turn-'+mode, prompt='A new request')
    assert calls == ['fresh'] and len(executor.requests) == 2


def test_resume_uses_latest_verified_summary_without_replaying_messages(tmp_path):
    fabric, _, registry, context = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Large source input')])
    for i in range(2):
        fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id=f'summary-{i}', trigger='manual',
            summary=f'Verified summary {i}', max_projected_bytes=8192, observed_at_ns=time.time_ns(), command_id=f'summary-{i}')
    result = invoke(registry, context, request('resume_summary'))
    assert result['conversation']['source']['checkpoint']['checkpoint_id'] == 'summary-1'
    content = next(e.payload['content'] for e in events(fabric) if e.event_type == IMPORTED_EVENT)
    assert 'Verified summary 1' in content and 'Large source input' not in content


def test_resume_preserves_exact_middle_constraint_after_automatic_compact_and_restart(tmp_path):
    from agent_rocko.context_checkpoint import CheckpointAwareContextProjector, ContextCheckpointArtifact
    fabric, _, _, _ = setup(tmp_path)
    constraint = 'Keep the original media. Never delete it when exporting.'
    corpus = [('chat.user.message', f'Historical input {i}: ' + 'x' * 700) for i in range(12)]
    corpus.insert(5, ('operation.constraint.accepted', constraint))
    originals = seed(fabric, corpus)
    exact = next(e for e in originals if e.event_type == 'operation.constraint.accepted')
    session = fabric._capsule_session('rocko')
    stream = session_stream_id(session)
    fabric.event_store.append_command(command_id='accept-current', command={'request': 'current'},
        stream_id=stream, stream_kind='session', session=session, operation_id=None, correlation_id='current',
        events=(HarnessEventSpec('chat.user.message', {'content': 'Continue the export task.'}),
                HarnessEventSpec('model.execution.started', {'provider_id': 'fixture'})))
    projector = CheckpointAwareContextProjector(fabric.context_checkpoints, max_bytes=8192)
    projector.project_chat(fabric.event_store.read_stream(stream), session=session, request_id='current')
    commit = next(e for e in reversed(fabric.event_store.read_stream(stream))
                  if e.event_type == 'context.checkpoint.committed')
    reference = ContextCheckpointArtifact.from_dict({k: commit.payload[k]
        for k in ('checkpoint_id', 'checkpoint_sha256', 'artifact')})
    checkpoint = fabric.context_checkpoints.load(reference)
    assert checkpoint.trigger == 'high_watermark' and exact.event_id in checkpoint.required_event_ids
    assert constraint not in checkpoint.summary  # The narrative alone cannot recover this decision.

    fabric, executor, registry, context = setup(tmp_path)
    invoke(registry, context, request('resume_summary'))
    imported = next(e for e in events(fabric) if e.event_type == IMPORTED_EVENT)
    copied = json.loads(imported.payload['content'])
    retained = next(m for m in copied['messages'] if m['source_event_id'] == exact.event_id)
    assert retained['source_event_hash'] == exact.event_hash and constraint in retained['content']
    assert imported.payload['instruction_authority'] is False
    assert copied['truncated'] is True  # The checkpoint omitted unrelated historical text.
    assert not any(e.event_type.startswith('tool.') for e in events(fabric))
    fabric.chat(capsule_id='branch', request_id='continue-branch', prompt='What must be preserved?')
    assert any(constraint in m.content and IMPORTED_CONTEXT_PREFIX in m.content
               for m in executor.requests[-1].messages)
    assert exact in fabric.event_store.read_stream(stream)


def test_resume_refuses_to_truncate_required_checkpoint_evidence(tmp_path):
    fabric, _, registry, context = setup(tmp_path)
    seed(fabric, [('operation.constraint.accepted', 'Exact user constraint. ' * 100)])
    fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id='large-constraint', trigger='manual',
        summary='Short narrative', max_projected_bytes=8192, observed_at_ns=time.time_ns(), command_id='large-constraint')
    result = registry.invoke('orchestrators.manage', context, request('resume_summary', max_context_bytes=1024))
    assert result.status == 400
    assert not any(c.capsule_id == 'branch' for c in fabric.agent_graph.snapshot().capsules)
    assert events(fabric) == ()


def test_unicode_budget_and_nested_fork_remain_bounded_and_loss_is_explicit(tmp_path):
    fabric, _, registry, context = setup(tmp_path)
    seed(fabric, [('chat.user.message', '😀' * 5000)])
    invoke(registry, context, request(max_context_bytes=1024))
    first = next(e for e in events(fabric) if e.event_type == IMPORTED_EVENT)
    assert len(first.payload['content'].encode()) <= 1024
    assert json.loads(first.payload['content'])['truncated'] is True
    invoke(registry, context, request(child='nested', source_capsule_id='branch', max_context_bytes=1024))
    copied = next(e for e in events(fabric, 'nested') if e.event_type == IMPORTED_EVENT)
    assert len(copied.payload['content'].encode()) <= 1024
    projection = project_harness_context(events(fabric, 'nested'), max_bytes=1024)
    assert projection.projected_bytes <= 1024
    assert projection.loss_receipt is not None


@pytest.mark.parametrize('options', [dict(mode=[]), dict(mode='fork_experiment'), dict(mode='fresh', source_capsule_id='rocko'),
    dict(mode='fork_conversation', source_capsule_id='rocko', through_sequence=True),
    dict(mode='fork_conversation', source_capsule_id='rocko', max_context_bytes=512),
    dict(mode='resume_summary', source_capsule_id='rocko', checkpoint_id=[]), dict(mode='fresh', extra=True)])
def test_invalid_options_do_not_publish_a_child(tmp_path, options):
    fabric, _, registry, context = setup(tmp_path)
    payload = request()
    payload['conversation'] = options
    assert registry.invoke('orchestrators.manage', context, payload).status == 400
    assert not any(c.capsule_id == 'branch' for c in fabric.agent_graph.snapshot().capsules)
    assert events(fabric) == ()


def test_child_cannot_copy_unreadable_source(tmp_path):
    fabric, _, registry, context = setup(tmp_path)
    invoke(registry, context, {**request('fresh', 'private'), 'share_with_creator': False})
    result = registry.invoke('orchestrators.manage', context, request(source_capsule_id='private'))
    assert result.status == 403
    assert events(fabric) == ()


def test_current_catalog_exposes_conversation_only_in_new_schema(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    binding = fabric.harness.runtime.routing_policy.bind('chat', executor.route, core_system_prompt='Core')
    version = tool_discovery_version_for_binding(binding)
    assert version >= 45  # Later catalogs retain the conversation creation contract.
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.38.0')) == 26
    for old in (1, 26):
        assert 'conversation' not in _typed_request('application.orchestrators.create', discovery_version=old)['schema']['properties']
    schema = _typed_request('application.orchestrators.create', discovery_version=version)['schema']
    assert set(schema['properties']['conversation']['properties']['mode']['enum']) == {'fresh','sterile','fork_conversation','resume_summary','fork_experiment','new_project'}
    retained = _typed_request('application.orchestrators.create', discovery_version=77)['schema']
    assert 'new_project' not in retained['properties']['conversation']['properties']['mode']['enum']
    assert 'project_task' not in retained['properties']['conversation']['properties']
    for old in (27, 28):
        earlier = _typed_request('application.orchestrators.create', discovery_version=old)['schema']['properties']['conversation']
        assert 'experiment_id' not in earlier['properties']
        assert 'fork_experiment' not in earlier['properties']['mode']['enum']
