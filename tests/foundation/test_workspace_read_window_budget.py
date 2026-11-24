"""Keep a fitting workspace read window without raising the route's limits."""
import hashlib
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_tool_execution import MediatedToolDefinition, MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_fresh_result_reply_budget import assert_bounded
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def setup(tmp_path, *, version=None, oversized=False):
    env = _environment(tmp_path)
    texts = {f'src/{i}.py': (f'# exact source {i}\n' * 180) for i in range(4)}
    if oversized:
        texts['src/0.py'] *= 10
    effects = []
    def read(_context, args):
        path = args['path']; text = texts[path]; effects.append(path)
        return {'ok': True, 'status': 200, 'capability_id': 'workspaces.read', 'result': {
            'schema_version': 1, 'experiment_id': 'owned-copy', 'path': path,
            'exists': True, 'content': text, 'full_content': True, 'start_line': 1,
            'total_lines': text.count('\n'), 'size_bytes': len(text.encode()),
            'sha256': hashlib.sha256(text.encode()).hexdigest()}}
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id='application.workspaces.file', version='1.0.0', description='Read owned source.',
        category='workspace', effect='read_only', required_authorities=('tool.invoke',),
        required_skill_ids=(), approval_required=False, max_result_bytes=65536,
        argument_schema={'type': 'object', 'additionalProperties': False,
                         'properties': {'path': {'type': 'string'}}, 'required': ['path']}), read)
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall(f'read-{i}', 'application_workspaces_file', {'path': path}),))
        for i, path in enumerate(texts)] + [('Finished from the four exact files.', ())])
    provider.context_tokens = 16384
    runner, _ = _turn_runner(env, provider, registry)
    request = replace(_request('workspace-read-window'), messages=(
        ModelMessage('system', 'Original task and constraints: ' + 'x' * 13000),
        ModelMessage('user', 'Read the four files and answer once.')),
        max_output_tokens=8192)
    if version is not None:
        append = runner._append
        def old(*args, **kwargs):
            if kwargs.get('event_type') == POLICY_EVENT:
                kwargs['payload']['fresh_result_reply_budget'] = version
            return append(*args, **kwargs)
        runner._append = old
    return env, registry, provider, runner, request, effects, texts


def visible(request):
    bodies = []
    for message in request.messages:
        try: value = json.loads(message.content)
        except ValueError: continue
        if message.role == 'tool' and 'archived_result' not in value:
            bodies.append(value.get('result'))
        bodies += [r.get('exact_tool_result') for r in value.get('archived_tool_exchange', [])]
    return {b['result']['path']: b['result']['content'] for b in bodies
            if isinstance(b, dict) and b.get('capability_id') == 'workspaces.read'}


def test_four_separate_reads_remain_whole_in_real_16k_request(tmp_path):
    _, _, provider, runner, request, effects, texts = setup(tmp_path)
    runner.run(request)
    assert visible(provider.requests[-1]) == texts
    assert effects == list(texts)
    assert 2048 <= provider.requests[-1].max_output_tokens < request.max_output_tokens
    assert_bounded(provider, request.max_output_tokens)
    assert runner.run(request).replayed and len(provider.requests) == 5


def test_saved_version_three_keeps_previous_two_group_allocation(tmp_path):
    _, _, provider, runner, request, effects, texts = setup(tmp_path, version=3)
    runner.run(request)
    assert set(visible(provider.requests[-1])) == {'src/2.py', 'src/3.py'}
    assert effects == list(texts)
    assert_bounded(provider, request.max_output_tokens)


def test_oversized_older_read_falls_back_without_starving_latest_or_reply(tmp_path):
    _, _, provider, runner, request, effects, texts = setup(tmp_path, oversized=True)
    runner.run(request)
    assert visible(provider.requests[-1]) == {k: texts[k] for k in ('src/2.py', 'src/3.py')}
    assert provider.requests[-1].max_output_tokens >= 2048
    assert effects == list(texts)
    assert_bounded(provider, request.max_output_tokens)


def test_restart_reuses_observed_window_request_without_tools_or_model_again(tmp_path):
    env, registry, provider, runner, request, effects, texts = setup(tmp_path)
    observed = runner._observed_turn
    class Crash(BaseException): pass
    def crash(*args, **kwargs):
        value = observed(*args, **kwargs)
        if kwargs['turn'] == 5: raise Crash()
        return value
    runner._observed_turn = crash
    with pytest.raises(Crash): runner.run(request)
    sent = provider.requests[-1]
    assert visible(sent) == texts
    resumed, _ = _turn_runner(env, provider, registry)
    assert resumed.run(request).final_result.content == 'Finished from the four exact files.'
    assert len(provider.requests) == 5 and effects == list(texts)
    assert provider.requests[-1] == sent


@pytest.mark.parametrize('change', ['same', 'new_content', 'copy', 'page'])
def test_read_window_keeps_copies_pages_versions_and_intervening_test_evidence(change):
    from agent_rocko.mediated_context_rollover import fresh_projection_rows
    from .test_mediated_context_compact import _message
    from .test_context_workspace_file_recall import _body, _envelope
    messages = [ModelMessage('system', 'Original authority.')]
    def read(ident, path, *, copy='copy-a', start=1, text='exact\n'):
        args = {'experiment_id': copy, 'path': path, 'start_line': start}
        call = ModelToolCall(ident, 'application_workspaces_file', args)
        body = {**_body(text), 'experiment_id': copy, 'path': path, 'start_line': start}
        if start != 1:
            body.update(full_content=False, size_bytes=1000, sha256='a' * 64)
        messages.extend([ModelMessage('assistant', '', (call,)), _message(call, _envelope(body))])
    read('first', 'a.py')
    read('other', 'b.py')
    test = ModelToolCall('test', 'application_workspaces_run_tests', {'run_id': 'run1'})
    facts = {'experiment_id': 'copy-a', 'run_id': 'run1', 'state': 'completed',
             'returncode': 0, 'record_sha256': 'b' * 64, 'log_tail': 'all tests passed'}
    messages.extend([ModelMessage('assistant', '', (test,)), _message(test, {
        'ok': True, 'status': 200, 'capability_id': 'workspaces.manage', 'result': facts})])
    read('again', 'a.py', copy='copy-b' if change == 'copy' else 'copy-a',
         start=10 if change == 'page' else 1, text='changed\n' if change == 'new_content' else 'exact\n')
    read('other-again', 'b.py')
    rows = fresh_projection_rows(messages, 1, version=32, complete_groups=2, workspace_reads=True)
    full = {row['tool_call_id']: row for row in rows if row['role'] == 'tool'}
    assert ('first' in full) == (change in ('copy', 'page'))
    assert full['again'] == messages[-3].as_dict()
    assert rows[0] == messages[0].as_dict()
    if change in ('copy', 'page'):
        assert full['test'] == messages[6].as_dict()
    else:
        receipts = [r for row in rows if row['role'] == 'assistant' and not row.get('tool_calls')
                    for r in json.loads(row['content']).get('archived_tool_exchange', [])]
        observed = next(r for r in receipts if r['tool_call_id'] == 'test')
        assert observed['observed_completion'] == facts
        assert observed['receipt'] == json.loads(messages[6].content)['receipt']
