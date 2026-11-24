"""Every owner reply carries the host's record of the turn, and a claim the host can disprove gets one correction."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import mediated_model_tools
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import MediatedModelToolWorkload
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import MAX_MODEL_CONTENT_CHARS, ModelExecutionResult, ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestration_workflow_journal import WorkflowJournal
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.owner_turn_record import TurnRecord, unbacked_claim
from .test_mediated_tool_execution import (
    CORE_SYSTEM_PROMPT, _environment, _ScriptedProvider, _turn_runner, default_mediated_tool_registry,
)
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor
from .test_workflow_activity import journal

CREATE = 'application.orchestrators.create_workflow'
RUN = 'application.orchestrators.run_workflow'
LOOK = 'application.orchestrators.read'
FALSE_REPLY = 'The sitemap work is queued and will run in the background as workflow `bloggen-sitemap` (run `run-1`). I will report back.'
NOTHING = 'Host record for this turn: no workflow was started and no file changed.'
IDLE = ({'state': 'available', 'workflows': []}, lambda name: False)
BUSY = ({'state': 'available', 'workflows': [{'workflow_id': 'real', 'state': 'working'}]}, lambda name: name == 'real')


def result_of(text):
    return ModelExecutionResult(request_id='r', provider_id='test.provider', endpoint_origin='http://127.0.0.1:1',
        requested_model='m', observed_model='m', privacy='local_only', content=text, finish_reason='stop', usage=None,
        started_at_ns=1, completed_at_ns=2, latency_ms=0.001, time_to_first_token_ms=0.001, stream_event_count=1,
        response_sha256='0' * 64)


def test_a_turn_that_started_a_workflow_says_so():
    record = TurnRecord()
    record.note(CREATE, {'workflow_id': 'w'}, {'ok': True})
    record.note(RUN, {'workflow_id': 'w'}, {'ok': True})
    assert record.line() == 'Host record for this turn: started workflow `w`.'


def test_a_workflow_created_and_not_run_says_that():
    record = TurnRecord()
    record.note(CREATE, {'workflow_id': 'w'}, {'ok': True})
    assert record.line() == 'Host record for this turn: created but did not start workflow `w`.'


def test_a_turn_that_did_nothing_says_so():
    assert TurnRecord().line() == 'Host record for this turn: no workflow was started and no file changed.'


def test_files_tests_and_build_steps_are_counted():
    record = TurnRecord()
    record.note('application.workspaces.write_file', {}, {'ok': True})
    record.note('application.workspaces.replace_text', {}, {'ok': True})
    record.note('application.workspaces.run_tests', {}, {'ok': True})
    record.note('application.self_build.author', {}, {'ok': True})
    assert record.line() == 'Host record for this turn: changed files 2 times; ran tests 1 time; ran 1 self-build step.'


def test_a_look_only_turn_called_only_read_only_tools_and_has_no_work_and_no_host_stop():
    record = TurnRecord()
    assert record.looked_only(0) is False and record.looked_only(3) is True
    record.called('read_only')
    assert record.looked_only(3) is True
    for effect in ('coordination', 'workspace_write', 'external_effect', None):
        acted = TurnRecord()
        acted.called('read_only')
        acted.called(effect)  # Anything but a declared read-only tool: the turn did more than look.
        acted.called('read_only')
        assert acted.looked_only(3) is False
    record.stops.append({'kind': 'repeated_target', 'files': ['a.py'], 'reasons': ['blocked']})
    assert record.looked_only(3) is False  # The host's own line already says why nothing started.
    worked = TurnRecord()
    worked.note(RUN, {'workflow_id': 'x'}, {'ok': True, 'result': {'state': 'saved'}})
    assert worked.looked_only(3) is False


def test_the_nothing_ran_sentence_goes_above_the_answer_in_place_of_the_line():
    from agent_rocko.owner_turn_record import NOTHING_RAN
    marked = TurnRecord().marked(result_of('Built it. All tests passed.\n\n' + NOTHING), nothing_ran=True)
    assert marked.content == NOTHING_RAN + '\n\nBuilt it. All tests passed.'
    assert TurnRecord().marked(result_of(''), nothing_ran=True).content == NOTHING_RAN
    full = TurnRecord().marked(result_of('x' * MAX_MODEL_CONTENT_CHARS), nothing_ran=True).content
    assert full.startswith(NOTHING_RAN + '\n\nx') and len(full) == MAX_MODEL_CONTENT_CHARS


def test_a_read_counts_for_nothing():
    record = TurnRecord()
    record.note('application.orchestrators.read', {'workflow_id': 'w'}, {'ok': True})
    assert not record.did_work


def test_a_result_the_host_never_saw_counts_for_nothing():
    record = TurnRecord()
    record.note(RUN, {'workflow_id': 'w'}, {'ok': False, 'status': 413})
    assert not record.started


def test_a_line_the_model_wrote_is_replaced_by_the_hosts():
    marked = TurnRecord().marked(result_of('Done.\n\nHost record for this turn: started workflow `fake`.'))
    assert 'fake' not in marked.content and marked.content == 'Done.\n\n' + NOTHING


def test_a_reply_that_was_only_a_fake_line_keeps_the_true_one():
    assert TurnRecord().marked(result_of('Host record for this turn: started workflow `fake`.')).content == NOTHING


def test_a_quiet_reply_with_no_work_is_left_alone():
    result = result_of('The workflow finished.')
    assert TurnRecord().marked(result, quiet=True) is result


def test_a_quiet_reply_with_work_still_says_so():
    record = TurnRecord()
    record.note(RUN, {'workflow_id': 'next'}, {'ok': True})
    assert 'started workflow `next`' in record.marked(result_of('Next step.'), quiet=True).content


def test_a_quiet_reply_cant_keep_a_fake_line():
    marked = TurnRecord().marked(result_of('Done.\nHost record for this turn: started workflow `fake`.'), quiet=True)
    assert marked.content == 'Done.\n\n' + NOTHING


def test_the_providers_hash_is_kept():
    assert TurnRecord().marked(result_of('Hello.')).response_sha256 == '0' * 64


def test_a_reply_at_the_size_limit_still_gets_its_line():
    marked = TurnRecord().marked(result_of('x' * MAX_MODEL_CONTENT_CHARS))
    assert len(marked.content) == MAX_MODEL_CONTENT_CHARS and marked.content.endswith(NOTHING)


@pytest.mark.parametrize('text,state,expected', [
    (FALSE_REPLY, IDLE, True),
    ('Status: queued, not started. Workflow `bloggen-sitemap`.', IDLE, True),
    ('It is queued as a workflow.', IDLE, True),
    ('It is queued as a workflow.', BUSY, False),
    ('Workflow `real` is running.', BUSY, False),
    ('Workflow `gone` is running.', BUSY, True),
    ('Two plus two is four.', IDLE, False),
    ('Your song is queued.', IDLE, False),
    ('It is queued as a workflow.', ({'state': 'unconfirmed', 'workflows': []}, lambda name: False), False),
])
def test_what_counts_as_a_claim_with_nothing_behind_it(text, state, expected):
    assert unbacked_claim(text, TurnRecord(), lambda: state) is expected


@pytest.mark.parametrize('asked,text,expected', [
    ({'workflow_id': 'gone'}, 'Workflow `gone` does not exist.', False),
    ({'payload': {'action': 'status', 'workflow_id': 'gone'}}, 'Workflow `gone` does not exist.', False),
    ({'payload': {'action': 'status', 'workflow_id': 'gone'}}, 'Workflow `gone` is now running.', True),
    ({'payload': {'action': 'status', 'workflow_id': 'other'}}, 'Workflow `gone` does not exist.', True),
    (None, 'Workflow `gone` does not exist.', True),
])
def test_a_workflow_this_turn_asked_about_is_proof_only_with_a_claim(asked, text, expected):
    # Source162: naming a workflow the turn looked up is a report; a claim about it is still checked.
    # Source165: the real read tool nests the request in `payload`.
    record = TurnRecord()
    if asked is not None:
        record.asked([ModelToolCall('look-1', 'look', asked)])
    assert unbacked_claim(text, record, lambda: BUSY) is expected


def test_a_reply_about_something_else_never_reads_the_state():
    reads = []
    assert unbacked_claim('Your song is queued.', TurnRecord(), lambda: reads.append(1) or IDLE) is False
    assert reads == []


def test_a_workflow_started_this_turn_backs_the_claim():
    record = TurnRecord()
    record.note(CREATE, {'workflow_id': 'bloggen-sitemap'}, {'ok': True})
    record.note(RUN, {'workflow_id': 'bloggen-sitemap'}, {'ok': True})
    assert unbacked_claim(FALSE_REPLY, record, lambda: IDLE) is False


def test_a_failed_state_read_cant_fail_a_turn():
    def broken():
        raise OSError('gone')
    assert unbacked_claim(FALSE_REPLY, TurnRecord(), broken) is False
    assert unbacked_claim(FALSE_REPLY, TurnRecord(), None) is False
    assert unbacked_claim(FALSE_REPLY, TurnRecord(), lambda: None) is False


def request(name='owner-claim'):
    return ModelRequest(name, (ModelMessage('user', 'Add a sitemap.'),), max_output_tokens=512, stream=False)


def owner_environment(tmp_path):
    env = _environment(tmp_path)
    return replace(env, binding=default_harness_routing_policy().bind('chat', env.binding.route, core_system_prompt=CORE_SYSTEM_PROMPT))


def owner_runner(env, provider, *, state=IDLE, registry=None, max_turns=4, **options):
    runner, _ = _turn_runner(env, provider, registry, max_turns=max_turns)
    runner.work_state = lambda: state
    for key, value in options.items():
        setattr(runner, key, value)
    return runner


def owner(tmp_path, replies, **options):
    env = owner_environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, replies)
    return owner_runner(env, provider, **options), provider


def test_a_false_claim_gets_one_correction_and_the_reply_carries_the_record(tmp_path):
    runner, provider = owner(tmp_path, [(FALSE_REPLY, ()), ('Nothing has started yet.', ())])
    progress = []
    result = runner.run(request(), on_stream_event=progress.append)
    assert len(provider.requests) == 2
    assert any('Host check:' in message.content for message in provider.requests[-1].messages)
    assert not any('Host check:' in message.content for message in provider.requests[0].messages)
    assert result.final_result.content == 'Nothing has started yet.\n\n' + NOTHING
    assert any(event.activity and event.activity['activity_id'] == 'unbacked-claim-1' for event in progress)


def test_a_correction_leaves_a_log_row(tmp_path):
    runner, _provider = owner(tmp_path, [(FALSE_REPLY, ()), ('Nothing has started yet.', ())])
    emitted = []
    emit = runner._emit
    runner._emit = lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1]
    runner.run(request())
    assert [row['outcome'] for row in emitted if row['event_type'] == 'harness.model_tools.unbacked_claim'] == ['corrected']


def test_every_call_tells_the_owner_what_starts_a_workflow(tmp_path):
    runner, provider = owner(tmp_path, [('Two plus two is four.', ())])
    runner.run(request())
    assert any('Saying a workflow is queued or running starts nothing.' in message.content for message in provider.requests[0].messages)


def test_a_second_false_claim_is_delivered_with_the_true_record_and_a_log_row(tmp_path):
    runner, provider = owner(tmp_path, [(FALSE_REPLY, ()), (FALSE_REPLY, ())])
    emitted = []
    emit = runner._emit
    runner._emit = lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1]
    result = runner.run(request())
    assert len(provider.requests) == 2
    assert result.final_result.content == FALSE_REPLY + '\n\n' + NOTHING
    assert [row['outcome'] for row in emitted if row['event_type'] == 'harness.model_tools.unbacked_claim'] == ['corrected', 'delivered_with_record']


def test_the_last_allowed_turn_is_delivered_with_the_true_record(tmp_path):
    runner, provider = owner(tmp_path, [(FALSE_REPLY, ())], max_turns=1)
    assert runner.run(request()).final_result.content == FALSE_REPLY + '\n\n' + NOTHING
    assert len(provider.requests) == 1


def test_a_run_begun_on_the_old_version_keeps_its_old_behaviour(tmp_path, monkeypatch):
    monkeypatch.setattr(mediated_model_tools, 'CURRENT_CONTEXT_VERSION', 36)
    runner, provider = owner(tmp_path, [(FALSE_REPLY, ())])
    assert runner.run(request()).final_result.content == FALSE_REPLY and len(provider.requests) == 1
    assert not any('Saying a workflow is queued' in message.content for message in provider.requests[0].messages)


def test_the_composition_hands_the_state_read_to_the_runner(tmp_path):
    env = owner_environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    workload = MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1, env.lease_id, env.fencing_token)
    composed = compose_mediated_harness_operation(provider, env.graph, env.broker, env.binding, workload,
        workspace_root=env.root, registry=default_mediated_tool_registry(), work_state=print)
    assert composed.runner.work_state is print


def test_a_plain_answer_costs_no_extra_call(tmp_path):
    runner, provider = owner(tmp_path, [('Two plus two is four.', ())])
    assert runner.run(request()).final_result.content == 'Two plus two is four.\n\n' + NOTHING
    assert len(provider.requests) == 1


def test_a_true_running_workflow_costs_no_extra_call(tmp_path):
    runner, provider = owner(tmp_path, [('Workflow `real` is running.', ())], state=BUSY)
    assert runner.run(request()).final_result.content == 'Workflow `real` is running.\n\n' + NOTHING
    assert len(provider.requests) == 1


def test_a_worker_reply_is_left_alone(tmp_path):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [(FALSE_REPLY, ())])
    runner = owner_runner(env, provider)
    assert runner.run(request()).final_result.content == FALSE_REPLY and len(provider.requests) == 1


def test_a_reply_that_must_be_json_is_left_alone(tmp_path):
    runner, provider = owner(tmp_path, [('{"answer": "queued as a workflow"}', ())])
    asked = replace(request(), require_json_object=True)
    assert runner.run(asked).final_result.content == '{"answer": "queued as a workflow"}' and len(provider.requests) == 1


@pytest.mark.parametrize('state,words', [
    ('completed', 'the application update this task requested was installed (source aaaaaaaaaaaa) and Rocko restarted'),
    ('rolled_back', 'the application update this task requested was rolled back'),
    ('cancelled', 'the application update this task requested was cancelled and not applied')])
def test_the_turn_after_a_self_install_says_what_the_update_did(tmp_path, state, words):
    # Source155 (P135O finding c): this turn read "no workflow was started and no file changed" under "Installed".
    import hashlib
    from agent_rocko.application_source_update import ApplicationUpdateNotice, EVENT
    from agent_rocko.harness_context import WORKFLOW_NOTIFICATION_PREFIX
    event = SimpleNamespace(event_type=EVENT, stream_kind='session', stream_id='session-1', event_id='event-1',
        event_hash='b' * 64, payload={'request_id': 'source-update-one', 'owner_capsule_id': 'rocko', 'state': state,
                                      'source_revision': 'a' * 64, 'checkpoint_id': 'checkpoint'})
    notice = ApplicationUpdateNotice(event=event)
    runner, provider = owner(tmp_path, [('Installation: completed.', ())])
    asked = ModelRequest(notice.request_id, (ModelMessage('user', WORKFLOW_NOTIFICATION_PREFIX + notice.content),),
                         max_output_tokens=512, stream=False)
    content = runner.run(asked).final_result.content
    assert content.startswith('Installation: completed.\n\nHost record for this turn: ' + words) and 'no file changed' not in content
    # Only the host's own notice counts: the same words under another request id, or a changed notice, are nothing.
    for number, other in enumerate((replace(asked, request_id='owner-update-words'),
                                    replace(asked, messages=(ModelMessage('user', notice.content + ' '),)))):
        (tmp_path / f'other-{number}').mkdir()
        runner, provider = owner(tmp_path / f'other-{number}', [('Installation: completed.', ())])
        assert runner.run(other).final_result.content == 'Installation: completed.\n\n' + NOTHING


@pytest.mark.parametrize('reason,line', [
    ('reviews_accepted_untested', 'Host record for this turn: workflow `site-build` was accepted on reviewer approval; it ran no test stage of its own.'),
    ('host_test_accepted_unreviewed', 'Host record for this turn: workflow `site-build` was accepted on its own passing test with no separate reviewer, as a small change.'),
    ('reviews_accepted', None)])
def test_an_untested_acceptance_carries_the_host_line_even_on_a_quiet_turn(tmp_path, reason, line):
    # G4 (Source160): "done and verified" must not stand alone when no test ran.
    from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
    from agent_rocko.harness_context import WORKFLOW_NOTIFICATION_PREFIX
    from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, operation_stream_id
    from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice
    payload = {'schema_version': 1, 'workflow_id': 'site-build', 'owner_capsule_id': 'rocko', 'status': 'accepted',
               'reason': reason, 'current_operation_id': None, 'round_count': 1}
    session = SessionIdentity(schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id='agent_rocko',
                              build_id='build-test', instance_id='instance-test', session_id='session-test')
    event = HarnessEventStore(tmp_path / 'notice-events').append_command(
        command_id='completion-command', command={'payload': payload},
        stream_id=operation_stream_id(session, 'completion-operation'), stream_kind='operation', session=session,
        operation_id='completion-operation', correlation_id='completion-operation',
        events=(HarnessEventSpec('workflow.completion', payload),))[0]
    notice = WorkflowCompletionNotice(event=event, owner_capsule_id='rocko', workflow_id='site-build')
    (tmp_path / 'runner').mkdir()
    runner, provider = owner(tmp_path / 'runner', [('The site is built and verified.', ())], workflow_completion=True)
    asked = ModelRequest(notice.request_id, (ModelMessage('user', WORKFLOW_NOTIFICATION_PREFIX + notice.content),),
                         max_output_tokens=512, stream=False)
    content = runner.run(asked).final_result.content
    assert content == ('The site is built and verified.' if line is None else 'The site is built and verified.\n\n' + line)


def completion_turn(tmp_path, status):
    from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
    from agent_rocko.harness_context import WORKFLOW_NOTIFICATION_PREFIX
    from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, operation_stream_id
    from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice
    payload = {'schema_version': 1, 'workflow_id': 'wordcount-fix', 'owner_capsule_id': 'rocko', 'status': status,
               'reason': 'reviews_accepted', 'current_operation_id': None, 'round_count': 1}
    session = SessionIdentity(schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id='agent_rocko',
                              build_id='build-test', instance_id='instance-test', session_id='session-test')
    event = HarnessEventStore(tmp_path / 'notice-events').append_command(
        command_id='completion-command', command={'payload': payload},
        stream_id=operation_stream_id(session, 'completion-operation'), stream_kind='operation', session=session,
        operation_id='completion-operation', correlation_id='completion-operation',
        events=(HarnessEventSpec('workflow.completion', payload),))[0]
    notice = WorkflowCompletionNotice(event=event, owner_capsule_id='rocko', workflow_id='wordcount-fix')
    return ModelRequest(notice.request_id, (ModelMessage('user', WORKFLOW_NOTIFICATION_PREFIX + notice.content),),
                        max_output_tokens=512, stream=False)


PATCH = {'experiment_id': 'new-project-x', 'patch_path': '\\\\wsl.localhost\\d\\x\\changes.patch',
         'files': [{'path': 'wc.py', 'change': 'modified'}], 'left_out': [{'path': '.env', 'reason': 'secret-looking name'}],
         'left_out_count': 1}


def test_an_accepted_project_workflow_carries_the_saved_patch_even_on_a_quiet_turn(tmp_path):
    # Source186 (P185L): the report turn never sees the "call patch" sentence, so the host saves it and says where.
    asked = []
    (tmp_path / 'runner').mkdir()
    runner, _provider = owner(tmp_path / 'runner', [('The word count is fixed.', ())], workflow_completion=True,
                              project_patch=lambda workflow_id: asked.append(workflow_id) or PATCH)
    content = runner.run(completion_turn(tmp_path, 'accepted')).final_result.content
    assert asked == ['wordcount-fix']
    # Source193 (P192H, P192W): the model is told the host writes the patch under its reply.
    assert any('Host note: under your reply the host writes where it saved this project\'s changes as a patch'
               in message.content for message in _provider.requests[0].messages)
    assert content == ('The word count is fixed.\n\nHost record for this turn: saved this project\'s changes as a patch '
                       '(1 file: wc.py): ' + PATCH['patch_path'] + '; to apply it, in the folder the project\'s files '
                       'came from run git apply --check with that file, then git apply (or patch -p1 -i); only AR\'s '
                       'copy was changed; 1 file left out of the patch: .env (secret-looking name).')


def test_a_branch_written_this_turn_is_counted_from_the_approved_request_and_not_offered_again():
    # Source196 (proof 1): the live record said "wrote 0 files" for a 3-file branch, and still offered to write it.
    record = TurnRecord(patch={**PATCH, 'git_folder': 'E:/work/repo', 'capsule_id': 'worker'})
    files = ['docs/testing.md', 'tests/test_anchors.py', 'tools/guard.py']
    record.note('application.workspaces.manage', {'payload': {'action': 'write_back', 'capsule_id': 'worker',
                                                              'files': files, 'branch': 'rocko/anchors'}},
                {'ok': True, 'result': {'branch': 'rocko/anchors', 'commit': 'a' * 40, 'folder': 'E:/work/repo',
                                        'files': '(3 items, left out)'}})
    line = record.line()
    assert 'wrote 3 files to the new branch rocko/anchors (commit aaaaaaaaaaaa)' in line
    assert 'write_back_prepare' not in line and 'if the person asks' not in line


def test_a_patch_from_a_git_repo_says_a_branch_can_be_written_there():
    # Source192: the host line names the repo and the capsule, so the person can ask and Rocko knows the call.
    from agent_rocko.owner_turn_record import _patch_part
    plain = _patch_part(PATCH)
    assert 'write_back' not in plain and plain == _patch_part({**PATCH, 'git_folder': None, 'capsule_id': 'worker'})
    text = _patch_part({**PATCH, 'git_folder': 'E:\\work\\repo', 'capsule_id': 'worker'})
    assert text.startswith(plain + '; the files came from the git repo at E:\\work\\repo')
    assert 'write_back_prepare with capsule_id worker, then the write_back it returns' in text
    assert "waits for the person's approval" in text


def test_a_write_back_and_a_saved_file_are_in_the_record(monkeypatch):
    # Source193 (P192W): the record said "no file changed" after a branch was written to the person's repo.
    monkeypatch.setenv('AR_PORT', '10191')
    manage = 'application.workspaces.manage'
    record = TurnRecord()
    record.note(manage, {'payload_json': '{"action": "write_back_prepare", "capsule_id": "w"}'},
                {'ok': True, 'result': {'branch': 'rocko/greet-fix', 'files': [{'path': 'greet.py'}]}})
    assert not record.did_work
    record.note(manage, {'payload_json': '{"action": "write_back", "capsule_id": "w"}'},
                {'ok': True, 'result': {'branch': 'rocko/greet-fix', 'commit': 'a' * 40, 'folder': 'E:\\work\\greet',
                                        'files': [{'path': 'greet.py'}]}})
    record.note(manage, {'payload': {'action': 'write_back_undo', 'capsule_id': 'w'}},
                {'branch': 'rocko/old', 'removed': True, 'commit': 'b' * 40, 'folder': 'E:\\work\\greet'})
    saved, read = 'sha256:' + 'c' * 64, 'sha256:' + 'd' * 64
    record.note('application.tts.synthesize', {'payload_json': '{"action": "output_import"}'},
                {'ok': True, 'result': {'artifact': {'artifact_id': saved, 'media_type': 'audio/wav'}}})
    record.note('application.orchestrators.read', {}, {'ok': True, 'result': {
        'artifact': {'artifact_id': read, 'media_type': 'text/plain'}, 'artifact_store': 'harness'}})
    record.note('application.media.generate', {}, {'ok': True, 'result': {
        'artifact': {'artifact_id': read, 'media_type': 'text/plain'}, 'artifact_store': 'harness'}})
    line = record.line()
    assert record.did_work and 'no file changed' not in line
    assert ('wrote 1 file to the new branch rocko/greet-fix (commit aaaaaaaaaaaa) in the git repo at E:\\work\\greet; '
            "the person's working files and current branch were not changed") in line
    assert 'removed the branch rocko/old from the git repo at E:\\work\\greet' in line
    assert ('saved a file (audio/wav): open it at http://127.0.0.1:10191/api/ui/v1/artifacts/sha256%3A' + 'c' * 64
            + '/content (it is also in the Media Library)') in line
    assert 'd' * 64 not in line


def test_a_workflow_not_accepted_gets_no_patch_and_a_failed_patch_never_fails_the_turn(tmp_path):
    asked = []
    (tmp_path / 'blocked').mkdir()
    runner, _provider = owner(tmp_path / 'blocked', [('It stopped.', ())], workflow_completion=True,
                              project_patch=lambda workflow_id: asked.append(workflow_id) or PATCH)
    assert runner.run(completion_turn(tmp_path / 'blocked', 'blocked')).final_result.content == 'It stopped.'
    assert asked == []
    assert not any('Host note: under your reply' in message.content for message in _provider.requests[0].messages)

    def broken(workflow_id):
        raise OSError('disk full')
    (tmp_path / 'broken').mkdir()
    runner, _provider = owner(tmp_path / 'broken', [('The word count is fixed.', ())], workflow_completion=True,
                              project_patch=broken)
    emitted = []
    emit = runner._emit
    runner._emit = lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1]
    assert runner.run(completion_turn(tmp_path / 'broken', 'accepted')).final_result.content == 'The word count is fixed.'
    assert [(row['outcome'], row['details']['error_type']) for row in emitted
            if row['event_type'] == 'harness.model_tools.project_patch'] == [('failed', 'OSError')]


def test_the_host_patches_the_one_project_copy_its_finished_workflow_used(tmp_path, monkeypatch):
    from agent_rocko import workspace_session_bindings
    from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
    from agent_rocko.workspace_materialization import experiment_root, materialize_checkpoint
    from .test_workspace_experiments import _authority
    authority = _authority(tmp_path)
    (authority.workspace_root / 'wc.py').write_text('count = len\n')
    checkpoint = authority.capture_checkpoint(['wc.py'], created_by='capsule/rocko')
    for experiment_id in ('new-project-one', 'new-project-two'):
        materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id=experiment_id, created_by='capsule/rocko')
        (experiment_root(authority, experiment_id) / 'wc.py').write_text('count = lambda text: len(text.split())\n')
    bindings = {'worker': {'experiment_id': 'new-project-one'}, 'reviewer': {'experiment_id': 'new-project-one'},
                'other': {'experiment_id': 'new-project-two'}, 'fork': {'experiment_id': 'fork-1'}, 'plain': None}

    def binding(fabric, capsule_id):
        if capsule_id == 'gone':
            raise WorkspaceExperimentConflict('Session workspace lineage is unavailable')
        return bindings[capsule_id]
    monkeypatch.setattr(workspace_session_bindings, '_capsule_workspace_binding', binding)
    configs = {}
    controller = SimpleNamespace(_journal=lambda workflow_id: SimpleNamespace(snapshot=lambda: {'config': configs[workflow_id]}))
    fabric = SimpleNamespace(task_execution_authority=SimpleNamespace(runtime=SimpleNamespace(controller=controller)),
                             workspace_experiments=authority)
    rocko = SimpleNamespace(capsule_id='rocko')

    def patched(workflow_id, owner_id, *capsules):
        configs[workflow_id] = {'owner_capsule_id': owner_id,
                                'original_workloads': [{'capsule_id': name} for name in capsules]}
        return OrchestratorFabric._workflow_project_patch(fabric, rocko, workflow_id)
    result = patched('one', 'rocko', 'worker', 'reviewer', 'gone', 'plain', 'fork')
    assert result['experiment_id'] == 'new-project-one' and result['files'] == [{'path': 'wc.py', 'change': 'modified'}]
    assert result['capsule_id'] == 'worker' and result['git_folder'] is None  # Source192: not from a listed repo.
    assert result['patch_path'] and (experiment_root(authority, 'new-project-one').parent / 'changes.patch').exists()
    assert patched('both', 'rocko', 'worker', 'other') is None  # Two copies: nothing guessed.
    assert patched('none', 'rocko', 'plain', 'fork') is None
    assert patched('theirs', 'someone-else', 'worker') is None
    (experiment_root(authority, 'new-project-two') / 'wc.py').write_text('count = len\n')
    assert patched('unchanged', 'rocko', 'other') is None  # No changes: no line.


def test_a_real_chat_hands_the_owner_and_workflow_to_the_patch_saver(tmp_path, monkeypatch):
    from agent_rocko import owner_turn_record
    worker = _ToolExecutor((('The word count is fixed.', ()),))
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    fabric._owner_work_state = lambda capsule: IDLE
    asked = []
    fabric._workflow_project_patch = lambda capsule, workflow_id: asked.append((capsule.capsule_id, workflow_id)) or PATCH
    monkeypatch.setattr(owner_turn_record, 'completion_result',
                        lambda request: {'workflow_id': 'wordcount-fix', 'status': 'accepted'})
    reply = fabric.chat(capsule_id='rocko', request_id='patch-one', prompt='Is it done?')
    assert asked == [('rocko', 'wordcount-fix')] and PATCH['patch_path'] in reply['result']['content']


def test_the_composition_hands_the_patch_saver_to_the_runner(tmp_path):
    env = owner_environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    workload = MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1, env.lease_id, env.fencing_token)
    composed = compose_mediated_harness_operation(provider, env.graph, env.broker, env.binding, workload,
        workspace_root=env.root, registry=default_mediated_tool_registry(), project_patch=print)
    assert composed.runner.project_patch is print


def test_a_completion_notice_turn_stays_quiet(tmp_path):
    runner, provider = owner(tmp_path, [('The workflow finished and all tests pass.', ())], workflow_completion=True)
    assert runner.run(request()).final_result.content == 'The workflow finished and all tests pass.'
    assert len(provider.requests) == 1


def tool_registry():
    calls = []
    registry = MediatedToolRegistry()
    for tool_id in (CREATE, RUN):
        registry.register(MediatedToolDefinition(tool_id=tool_id, version='1.0.0', description='Test stand-in for a workflow tool.',
            category='fixture', effect='read_only', required_authorities=('tool.invoke',),
            required_skill_ids=('tts.observe',), approval_required=False, max_result_bytes=4096,
            argument_schema={'type': 'object', 'additionalProperties': False, 'required': ['workflow_id'],
                             'properties': {'workflow_id': {'type': 'string', 'minLength': 1, 'maxLength': 128}}}),
            lambda _context, arguments, tool_id=tool_id: calls.append((tool_id, arguments['workflow_id'])) or {'state': 'saved'})
    registry.seal()
    return registry, calls


def name_of(runner, tool_id):
    return next(item.provider_name for item in runner.catalog.bindings if item.tool_id == tool_id)


def test_the_loop_records_what_real_receipts_show(tmp_path):
    env = owner_environment(tmp_path)
    registry, calls = tool_registry()
    provider = _ScriptedProvider(env.binding.route, [])
    runner = owner_runner(env, provider, registry=registry, required_tool_ids=(CREATE, RUN))
    provider.responses = [
        ('', (ModelToolCall('create-1', name_of(runner, CREATE), {'workflow_id': 'bloggen-sitemap'}),)),
        ('', (ModelToolCall('run-1', name_of(runner, RUN), {'workflow_id': 'bloggen-sitemap'}),)),
        (FALSE_REPLY, ()),
    ]
    result = runner.run(request())
    assert calls == [(CREATE, 'bloggen-sitemap'), (RUN, 'bloggen-sitemap')] and len(provider.requests) == 3
    assert result.final_result.content == FALSE_REPLY + '\n\nHost record for this turn: started workflow `bloggen-sitemap`.'


@pytest.mark.parametrize('fails', [True, False])
def test_an_honest_not_found_reply_is_never_taken_as_a_claim(tmp_path, fails):
    # Source162 (P152L live): the lookup failed (or said not found), the reply said so, and the host corrected it twice.
    env = owner_environment(tmp_path)
    looked = []

    def look(_context, arguments):
        looked.append(arguments['payload']['workflow_id'])
        if fails:
            raise LookupError('no such workflow')
        return {'state': 'not_found'}
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(tool_id=LOOK, version='1.0.0', description='Read an orchestrator workflow.',
        category='fixture', effect='read_only', required_authorities=('tool.invoke',),
        required_skill_ids=('tts.observe',), approval_required=False, max_result_bytes=4096,
        argument_schema={'type': 'object', 'additionalProperties': False, 'required': ['payload'],
                         'properties': {'payload': {'type': 'object', 'additionalProperties': False,
                             'required': ['action', 'workflow_id'],
                             'properties': {'action': {'type': 'string', 'minLength': 1, 'maxLength': 32},
                                            'workflow_id': {'type': 'string', 'minLength': 1, 'maxLength': 128}}}}}),
        look)
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, [])
    runner = owner_runner(env, provider, state=BUSY, registry=registry, required_tool_ids=(LOOK,))
    provider.responses = [
        ('', (ModelToolCall('look-1', name_of(runner, LOOK), {'payload': {'action': 'status', 'workflow_id': 'ghost-flow'}}),)),
        ('Workflow `ghost-flow` does not exist.', ()),
        ('Workflow `ghost-flow` does not exist.', ()),
    ]
    result = runner.run(request())
    # Source313a: one extra call, the telling after a look-only turn; none from the claim check.
    assert looked == ['ghost-flow'] and len(provider.requests) == 3
    assert not any('Host check:' in message.content for sent in provider.requests for message in sent.messages)
    assert result.final_result.content == 'Workflow `ghost-flow` does not exist.\n\n' + NOTHING


def test_the_marked_reply_is_what_comes_back_after_a_restart(tmp_path):
    env = owner_environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [(FALSE_REPLY, ()), ('Nothing has started yet.', ())])
    first = owner_runner(env, provider).run(request())
    again = owner_runner(env, provider, state=BUSY).run(request())
    assert again.final_result == first.final_result and len(provider.requests) == 2


def test_a_resume_follows_the_correction_already_saved(tmp_path, monkeypatch):
    env = owner_environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [(FALSE_REPLY, ()), ('Nothing has started yet.', ())])
    runner = owner_runner(env, provider)
    monkeypatch.setattr(runner, '_persist_outcome', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('host stopped')))
    with pytest.raises(OSError):
        runner.run(request())
    assert len(provider.requests) == 2
    # The named workflow exists by now, so a fresh look would take the first reply as the answer.
    resumed = owner_runner(env, provider, state=({'state': 'available', 'workflows': [{'workflow_id': 'x'}]}, lambda name: True))
    assert resumed.run(request()).final_result.content == 'Nothing has started yet.\n\n' + NOTHING
    assert len(provider.requests) == 2


def test_a_real_chat_is_corrected_and_the_record_reaches_the_next_turn(tmp_path):
    worker = _ToolExecutor(((FALSE_REPLY, ()), ('Nothing has started yet.', ()), ('Second reply.', ())))
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    fabric._owner_work_state = lambda capsule: IDLE
    first = fabric.chat(capsule_id='rocko', request_id='record-one', prompt='Add a sitemap.')
    assert first['result']['content'] == 'Nothing has started yet.\n\n' + NOTHING
    fabric.chat(capsule_id='rocko', request_id='record-two', prompt='Is it running?')
    assert 'Nothing has started yet.\n\n' + NOTHING in [
        message.content for message in worker.requests[-1].messages if message.role == 'assistant']


def fabric_for(tmp_path):
    saved = journal(tmp_path)
    open_journal = lambda name: WorkflowJournal(saved.store, saved.artifacts, session=saved.session, workflow_id=name)
    runtime = SimpleNamespace(owned_workflows=lambda: (True, {'flow': 'working'}), controller=SimpleNamespace(_journal=open_journal))
    return SimpleNamespace(task_execution_authority=SimpleNamespace(runtime=runtime))


def test_the_real_state_read_knows_a_saved_workflow_from_a_made_up_one(tmp_path):
    activity, known = OrchestratorFabric._owner_work_state(fabric_for(tmp_path), SimpleNamespace(capsule_id='rocko'))
    assert activity == {'state': 'available', 'workflows': [{'workflow_id': 'flow', 'state': 'working'}]}
    assert known('flow') is True and known('made-up') is False and known('x' * 200) is False


def test_the_real_state_read_only_lists_this_owners_work(tmp_path):
    activity, _ = OrchestratorFabric._owner_work_state(fabric_for(tmp_path), SimpleNamespace(capsule_id='someone-else'))
    assert activity == {'state': 'available', 'workflows': []}


def test_no_runtime_means_no_check():
    fabric = SimpleNamespace(task_execution_authority=None)
    assert OrchestratorFabric._owner_work_state(fabric, SimpleNamespace(capsule_id='rocko')) is None


def start_change_result(steps, replayed=False):
    return {'ok': True, 'result': {'status': 'started' if 'run' in steps else 'stopped',
                                   'steps_done': [{'step': step, 'replayed': replayed} for step in steps]}}


@pytest.mark.parametrize('steps,replayed,line', [
    (['capture', 'owner', 'worker', 'workflow', 'run'], False, 'started workflow `wc-fix`.'),
    (['capture', 'owner', 'worker', 'workflow'], False, 'created but did not start workflow `wc-fix`.'),
    (['capture', 'owner', 'worker', 'workflow', 'run'], True, 'no workflow was started and no file changed.'),
    (['capture', 'owner'], False, 'no workflow was started and no file changed.'),
])
def test_a_workflow_start_change_created_or_started_this_call_is_in_the_record(steps, replayed, line):
    # Source210 (P206F): start_change started wordcount-fix-206, and the line said nothing was started.
    record = TurnRecord()
    record.note('application.orchestrators.start_change', {'project': 'wc-fix', 'command_id': 'c'},
                start_change_result(steps, replayed))
    assert record.line() == 'Host record for this turn: ' + line


def test_a_start_change_that_finishes_on_a_second_call_counts_each_step_once():
    record = TurnRecord()
    tool, arguments = 'application.orchestrators.start_change', {'project': 'wc-fix', 'command_id': 'c'}
    record.note(tool, arguments, start_change_result(['capture', 'owner', 'worker', 'workflow']))
    again = start_change_result(['capture', 'owner', 'worker', 'workflow', 'run'], replayed=True)
    again['result']['steps_done'][-1]['replayed'] = False
    record.note(tool, arguments, again)
    assert record.created == ['wc-fix'] and record.started == ['wc-fix']
    assert record.line() == 'Host record for this turn: started workflow `wc-fix`.'


def test_a_patch_line_links_each_saved_file_and_says_when_a_copy_was_not_saved(monkeypatch):
    # Source210 (F3): the person opens the changed file from the line; a copy not saved is said, not hidden.
    from agent_rocko.owner_turn_record import _patch_part
    monkeypatch.setenv('AR_PORT', '10191')
    saved = 'sha256:' + 'e' * 64
    text = _patch_part({**PATCH, 'snapshots': [{'path': 'wc.py', 'artifact_id': saved},
                                               {'path': 'bad.py', 'artifact_id': 'not-an-id'}]})
    assert text.startswith(_patch_part(PATCH) + '; to read a changed file as it is now, open wc.py at '
                           'http://127.0.0.1:10191/api/ui/v1/artifacts/sha256%3A' + 'e' * 64 + '/content')
    assert 'bad.py' not in text and 'could not be saved' not in text
    failed = _patch_part({**PATCH, 'snapshot_errors': [{'path': 'wc.py', 'error': 'OSError'}]})
    assert failed == _patch_part(PATCH) + ('; a readable copy of 1 changed file could not be saved, but the patch '
                                           'holds the change')
