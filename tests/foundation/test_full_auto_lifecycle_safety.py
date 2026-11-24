"""A finite generation grant must never become authority over shared runtimes."""
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import _context_text, _POLICY_VERSION
from .test_task_execution_authorization import task, grant, invocation, PROMPT, USER  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('tool,actions', [
    ('application.comfy.manage', ('stop',)),
    ('application.models.fleet.effects', ('route_release',)),
    ('application.tts.manage', ('worker_stop', 'worker_unload', 'worker_restart', 'whisper_unload', 'unload')),
    ('application.omni.manage', ('unload', 'worker_unload', 'worker_abort', 'worker_stop')),
])
def test_runtime_wide_lifecycle_requires_explicit_approval_even_with_a_saved_auto_approval(task, tool, actions):  # noqa: F811
    # No target, owner ID, attempted load, or arbitrary saved approval can turn
    # a request permission into proof of exclusive process-generation ownership.
    grant(task)
    for action in actions:
        call = SimpleNamespace(tool_id=tool, arguments={'payload_json': json.dumps({
            'action': action, 'instance_id': 'user-started', 'worker_id': 'shared-worker'})})
        assert task[2].authorize(call) is None
        with pytest.raises(MediatedToolPermissionDenied, match='explicit approval'):
            task[2].authorize(call, previous=object())
    assert task[2].status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0


@pytest.mark.parametrize('version,allowed', [(66, False), (_POLICY_VERSION, True)])
def test_full_auto_installs_a_reviewed_self_build_only_from_a_new_grant(task, monkeypatch, version, allowed):  # noqa: F811
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task)
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, 'apply', 'application.self_build.application_update')
            call.arguments = {'candidate_id': 'candidate-one', 'checkpoint_id': 'checkpoint-one'}
            seen.append(authority.authorize(call) is not None)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert seen == [allowed]
    assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == int(allowed)
    _clear(scenario.broker)


@pytest.mark.parametrize('version,setting,action,allowed', [
    (67, None, 'checkpoint_capture', False),
    (_POLICY_VERSION, None, 'checkpoint_capture', True),
    (_POLICY_VERSION, None, 'experiment_materialize', True),
    (_POLICY_VERSION, '0', 'checkpoint_capture', False),
    (_POLICY_VERSION, None, 'promotion_prepare', False),
    (_POLICY_VERSION, None, 'experiment_file_write', False),
    (_POLICY_VERSION, None, 'folder_allow', False),  # Source181: always the person's click in chat.
    (68, None, 'patch', False),  # Source185: a saved policy 68 grant keeps its table.
    (_POLICY_VERSION, None, 'patch', True),
    (_POLICY_VERSION, '0', 'patch', True),  # The copy-in switch governs copying in, not the patch.
    (_POLICY_VERSION, '0', 'experiment_materialize', False),
    (70, None, 'write_back_prepare', False),  # Source192: a saved policy 70 grant keeps its table.
    (_POLICY_VERSION, None, 'write_back_prepare', True),  # Writes nothing anywhere.
    (_POLICY_VERSION, None, 'write_back', False),  # Always the person's approval of the exact call.
    (_POLICY_VERSION, None, 'write_back_undo', False),
])
def test_full_auto_copies_files_in_from_a_new_grant_and_never_writes_back(
        task, monkeypatch, version, setting, action, allowed):  # noqa: F811
    # Source175 (the user, 2026-11-04: "Copy in freely"): copy-in without asking; write-back and edits still ask.
    scenario, runtime, authority = task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    if setting is None:
        monkeypatch.delenv('AR_HARNESS_FULL_AUTO_COPY_IN', raising=False)
    else:
        monkeypatch.setenv('AR_HARNESS_FULL_AUTO_COPY_IN', setting)
    grant(task)
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action, 'application.workspaces.manage')
            call.arguments = {'payload_json': json.dumps({'action': action, 'selected_paths': ['notes.txt']})}
            seen.append(authority.authorize(call) is not None)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert seen == [allowed]
    _clear(scenario.broker)


def test_only_a_new_full_auto_context_says_how_workers_get_files():
    assert 'checkpoint_capture' not in _context_text(2, 67)
    text = _context_text(2, 68)
    assert 'checkpoint_capture' in text and 'seed_checkpoint_id' in text and 'still asks the user' in text
    assert 'mode=fork_experiment' not in text  # Source178: that path's workers were refused (P175L).
    assert 'Folders Rocko may copy from' in text and 'not built yet' in text  # Source179.
    assert '"action":"folder_allow"' in text and 'approves that call once in chat' in text  # Source181.
    assert '"action":"patch"' not in text and '"action":"patch"' in _context_text(2, 69)  # Source185.
    assert '"action":"patch"' not in _context_text(2, 70)  # Source189: the host saves the patch (Source186).


def test_the_fast_path_guidance_tells_rocko_to_skip_the_reviewer_for_a_small_change():
    # Source197 (P196F): "may be left out" lost to the paragraph that says to create a reviewer.
    current = _context_text(128, _POLICY_VERSION)
    assert 'skip the reviewer unless asked' in current and 'unchanged test file already in the project' in current
    saved = _context_text(128, 72)
    assert 'the reviewer may be left out' in saved and 'skip the reviewer unless asked' not in saved
    assert 'Small change' not in _context_text(128, 71)


def test_policy_74_guidance_names_start_change_and_is_shorter():
    from agent_rocko.task_execution_authorization import _POLICY_VERSION, _context_text
    assert _POLICY_VERSION >= 74  # It checks policy 74's own text; 75 (Source213) changes only research requests.
    current, saved = _context_text(128, 74), _context_text(128, 73)
    assert 'application.orchestrators.start_change' in current and 'start_change' not in saved
    for kept in ('Folders Rocko may copy from', '"action":"folder_allow"', 'approves that call once in chat',
                 'still asks the user', 'seed_checkpoint_id', 'skip the reviewer unless asked'):
        assert kept in current, kept
    assert len(current) < len(saved)


def test_full_auto_guidance_leaves_room_for_the_continuation_card_and_media_recipes_are_a_read():
    # Source189 (auditor 114653 item 2): past the routing limit, the host silently drops the continuation card,
    # synthesis lines and blocked framing. The current policy's text must leave them room.
    from agent_rocko.task_execution_authorization import creative_recipe_guide
    current = _context_text(128, _POLICY_VERSION)
    assert len(current) <= 13_000, len(current)
    saved = _context_text(128, 69)
    assert 'Creative recipe index' in saved and 'YuE2 music: read omni-yue2-generate' in saved  # Saved grants keep it.
    assert 'Creative recipe index' not in current and 'omni-yue2-generate' not in current
    assert '{"action":"guide","guide_id":"creative-recipes"}' in current
    guide = creative_recipe_guide()
    assert guide.startswith('Creative recipe index') and 'omni-yue2-generate' in guide
    assert 'Creative recipe index' + saved.split('Creative recipe index', 1)[1].split(' Installing Agent Rocko')[0] \
        == guide  # The read returns exactly what saved grants carry.



def test_research_recipe_is_a_read_and_a_research_request_fits_the_guard():
    # Source213 (auditor 212151): the research recipe left the context of a research request, as media did in 189.
    from agent_rocko.task_execution_authorization import public_research_guide
    current = _context_text(128, _POLICY_VERSION, public_research=True)
    assert len(current) <= 13_000, len(current)
    saved = _context_text(128, 74, public_research=True)
    start = saved.index(' Public research is explicitly allowed') + 1
    end = saved.index('browser-control permission is granted.', start) + len('browser-control permission is granted.')
    assert public_research_guide() == saved[start:end]  # The read returns exactly what saved grants carry.
    assert 'Verify its workload preview' not in current and 'Verify its workload preview' in public_research_guide()
    assert '"public-research"' in current and '"creative-recipes"' in current
    assert 'public-research' not in _context_text(128, _POLICY_VERSION)
    assert _context_text(128, 75) == _context_text(128, 74)  # Without research nothing changed at 75.


def test_only_a_new_full_auto_context_tells_rocko_when_to_install():
    assert 'application.self_build.application_update' not in _context_text(2, 66)
    text = _context_text(2, 67)
    assert 'application.self_build.application_update' in text and 'not only proposed' in text
    assert 'Do not install when the user said not to promote or install' in text


def test_a_reserved_start_cannot_claim_a_shared_or_restarted_instance(task):  # noqa: F811
    scenario, runtime, authority = task
    grant(task, maximum=2)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            # A start approval precedes execution: it can fail or return an
            # existing instance. It cannot authorize a later destructive stop.
            assert authority.authorize(invocation(scenario, document, 'start', 'application.comfy.manage'))
            assert authority.authorize(invocation(scenario, document, 'stop', 'application.comfy.manage')) is None
            assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


@pytest.mark.parametrize("policy_version", [1, 2])
def test_legacy_grant_replay_keeps_its_exact_context_and_never_restores_unsafe_lifecycle(task, monkeypatch, policy_version):  # noqa: F811
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric.harness.runtime._ensure_session(capsule.session)
    now = time.time_ns()
    import hashlib
    value = dict(schema_version=1, policy_version=policy_version, capsule_id='rocko', request_id='requirements-user',
        prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(), options={'mode':'full_auto','max_effects':2},
        granted_by='user', granted_at_ns=now,
        expires_at_ns=now + min(86400, task[1].delivery.journal.limits.lifetime_seconds)*10**9)
    correlation = authority._correlation('rocko', 'requirements-user')
    event = scenario.fabric.event_store.append_command(command_id=correlation, command=value,
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=correlation, events=(HarnessEventSpec('task.execution.granted', value),))[0]
    # A valid old grant must not acquire the new card, even at the old size cap.
    monkeypatch.setattr(scenario.fabric, '_capsule_system_context',
        lambda _capsule: 'x'*(32*1024-len(_context_text(2, policy_version).encode())))
    assert grant(task) == {key:getattr(event,key) for key in ('stream_id','event_id','event_hash')}
    assert authority.context_suffix(capsule, 'requirements-user') == _context_text(2, policy_version)
    assert ('Creative recipe card' in authority.context_suffix(capsule, 'requirements-user')) == (policy_version == 2)
    assert 'vme-timeline-text-layout' not in authority.context_suffix(capsule, 'requirements-user')
    call = SimpleNamespace(tool_id='application.comfy.manage', arguments={'payload_json':'{"action":"stop"}'})
    assert authority.authorize(call) is None


def test_new_request_has_bounded_recipe_guidance_without_changing_legacy_grants(task):  # noqa: F811
    scenario, _, authority = task
    grant(task)
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority._records(capsule, 'requirements-user')[0].payload['policy_version'] == _POLICY_VERSION
    context = authority.context_suffix(capsule, 'requirements-user')
    assert len(context.encode()) < 16 * 1024
    # Source189: a new grant carries the pointer; the recipes are one guide read away.
    from agent_rocko.task_execution_authorization import creative_recipe_guide
    guide = creative_recipe_guide()
    assert '{"action":"guide","guide_id":"creative-recipes"}' in context and 'vme-timeline-text-layout' not in context
    assert 'vme-timeline-text-layout' in guide
    assert 'creator-production-start' in guide and 'NOT independent perceptual approval' in guide
    assert 'submit the same named-socket plan' in guide
    assert 'raw workflow' in guide
    assert 'batch_size=N' in guide and 'Runtime-wide stops/unloads still ask' in guide


def test_saved_v11_grant_replays_without_new_comfy_submission_guidance(task):  # noqa: F811
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric.harness.runtime._ensure_session(capsule.session)
    now = time.time_ns()
    import hashlib
    value = dict(schema_version=1, policy_version=11, capsule_id='rocko', request_id='requirements-user',
        prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(), options={'mode':'full_auto','max_effects':2},
        granted_by='user', granted_at_ns=now,
        expires_at_ns=now + min(86400, task[1].delivery.journal.limits.lifetime_seconds)*10**9)
    correlation = authority._correlation('rocko', 'requirements-user')
    event = scenario.fabric.event_store.append_command(command_id=correlation, command=value,
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=correlation, events=(HarnessEventSpec('task.execution.granted', value),))[0]
    assert grant(task) == {key:getattr(event,key) for key in ('stream_id','event_id','event_hash')}
    assert authority.context_suffix(capsule, 'requirements-user') == _context_text(2, 11)
    assert 'submit the same named-socket plan' not in authority.context_suffix(capsule, 'requirements-user')



def test_saved_v13_grant_does_not_gain_project_load_authority(task):  # noqa: F811
    scenario, runtime, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric.harness.runtime._ensure_session(capsule.session)
    now = time.time_ns()
    import hashlib
    value = dict(schema_version=1, policy_version=13, capsule_id='rocko', request_id='requirements-user',
        prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(), options={'mode':'full_auto','max_effects':2},
        granted_by='user', granted_at_ns=now,
        expires_at_ns=now + min(86400, runtime.delivery.journal.limits.lifetime_seconds)*10**9)
    correlation = authority._correlation('rocko', 'requirements-user')
    event = scenario.fabric.event_store.append_command(command_id=correlation, command=value,
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=correlation, events=(HarnessEventSpec('task.execution.granted', value),))[0]
    assert grant(task) == {key:getattr(event,key) for key in ('stream_id','event_id','event_hash')}
    assert authority.context_suffix(capsule, 'requirements-user') == _context_text(2, 13)
    create_from_user(scenario, runtime, PROMPT)
    original = scenario.worker.reply

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(invocation(scenario, document, 'load', 'application.vme.projects')) is None
            assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
