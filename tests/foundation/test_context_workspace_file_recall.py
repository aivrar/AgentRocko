"""Archived workspace source stays readable without nested JSON escaping."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_rollover import READ_TOOL_ID, READ_TOOL_NAME, ROLLOVER_EVENT, encoded
from agent_rocko.mediated_context_tools import context_read_definitions
from agent_rocko.mediated_tool_execution import MediatedToolDefinition, MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
from .test_mediated_context_rollover import _request
from .test_mediated_context_compact import _message
from .test_context_completion_observations import _project, _receipts


TEXT = ('def value():\n    return "quoted \\ path"  # \u03bb\n' * 700)


def _body(text=TEXT, *, full=True):
    return dict(schema_version=1, experiment_id='owned-copy', path='src/helper.py',
                exists=True, content=text, full_content=full, start_line=1 if full else 20,
                total_lines=1400, size_bytes=len(text.encode()) if full else 100000,
                sha256=hashlib.sha256(text.encode()).hexdigest() if full else 'a' * 64)


def _envelope(body):
    return dict(ok=True, status=200, capability_id='workspaces.read', result=body)


def _setup(tmp_path, *, batch=1, context=8192, full=True, view=None, find=None):
    env = _environment(tmp_path)
    effects = []
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id='application.workspaces.file', version='1.0.0', description='Read owned source.',
        category='workspace', effect='read_only', required_authorities=('tool.invoke',),
        required_skill_ids=(), approval_required=False, max_result_bytes=65536,
        argument_schema={'type': 'object', 'additionalProperties': False,
                         'properties': {'path': {'type': 'string'}}, 'required': ['path']}),
        lambda _ctx, args: effects.append('read') or _envelope({**_body(full=full), 'path': args['path']}))
    registry.seal()
    calls = tuple(ModelToolCall('file-'+str(i), 'application_workspaces_file',
                               {'path': f'src/helper{i}.py'}) for i in range(batch))
    arguments = {'offset': 0, 'limit': 8192}
    if view is not None: arguments['view'] = view
    if find is not None: arguments['find'] = find
    provider = _ScriptedProvider(env.binding.route, [('', calls),
        ('', tuple(ModelToolCall('page-'+str(i), READ_TOOL_NAME, {'result': i+1, **arguments}) for i in range(batch))),
        ('Read the source.', ())])
    provider.context_tokens = context
    runner, _ = _turn_runner(env, provider, registry)
    request = _request('workspace-source-recall')
    outcome = runner.run(request)
    pages = [json.loads(m.content) for m in provider.requests[-1].messages
             if m.role == 'tool' and m.tool_call_id.startswith('page-')]
    return env, provider, runner, request, outcome, pages, effects


@pytest.mark.parametrize('context,batch', [(4096, 1), (16384, 2)])
def test_source_pages_are_exact_plain_text_and_share_real_capacity(tmp_path, context, batch):
    env, provider, runner, request, outcome, pages, effects = _setup(tmp_path, context=context, batch=batch)
    assert len(pages) == batch
    for payload in pages:
        assert payload['status'] == 'succeeded'
        page = payload['result']
        assert page['view'] == 'file_content'
        assert page['text'] == TEXT[:page['next_offset']]
        assert '\n' in page['text'] and page['source_full_content'] is True
        assert page['file_sha256'] == hashlib.sha256(TEXT.encode()).hexdigest()
        assert page['content_sha256'] == page['file_sha256']
        assert page['total_characters'] == len(TEXT)
    for turn in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, turn), turn.max_output_tokens) <= context
    assert effects == ['read'] * batch
    assert runner.run(request).replayed and len(provider.requests) == 3
    assert all(r.status == 'succeeded' for r in outcome.tool_receipts)


def test_partial_source_search_and_continuation_use_source_offsets(tmp_path):
    env, provider, runner, request, _, pages, _ = _setup(tmp_path, full=False, find='return "quoted')
    page = pages[0]['result']
    assert page['view'] == 'file_content' and page['match_found']
    assert page['offset'] == TEXT.index('return "quoted')
    assert page['source_full_content'] is False and page['source_start_line'] == 20
    assert page['file_sha256'] == 'a' * 64
    assert page['content_sha256'] == hashlib.sha256(TEXT.encode()).hexdigest()
    event = next(e for e in runner._events(request.request_id) if e.event_type == ROLLOVER_EVENT)
    version = event.payload['context_version']
    reader = runner._context_reader(request.request_id, event.payload['base_request_sha256'], context_version=version)
    handler = reader.registry.resolve(READ_TOOL_ID, context_read_definitions()[version].version).handler
    follow = handler(SimpleNamespace(workload_id=runner.workload.workload_id),
                     {'result': 1, 'offset': page['next_offset'], 'limit': 8192})
    assert page['text'] + follow['text'] == TEXT[page['offset']:follow['next_offset']]


def test_full_original_exchange_still_available(tmp_path):
    _, _, _, _, _, pages, _ = _setup(tmp_path, view='exchange')
    page = pages[0]['result']
    assert page['view'] == 'exchange'
    assert 'assistant_content' in page['text'] and 'tool_call' in page['text']
    assert 'source_full_content' not in page


def test_saved_v31_keeps_original_reader_and_projection(tmp_path, monkeypatch):
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', 31)
    _, _, _, _, _, pages, _ = _setup(tmp_path)
    assert 'view' not in pages[0]['result']
    assert 'assistant_content' in pages[0]['result']['text']
    assert 'view' not in context_read_definitions()[31].argument_schema['properties']


def test_workspace_file_pointer_identifies_saved_source_without_claiming_freshness(tmp_path):
    call = ModelToolCall('file', 'application_workspaces_file', {})
    later = ModelToolCall('later', 'fixture_operation', {})
    messages = [ModelMessage('system', 'Only existing permissions.'), ModelMessage('user', 'Read source.'),
                ModelMessage('assistant', '', (call,)), _message(call, _envelope(_body())),
                ModelMessage('assistant', '', (later,)), _message(later, {'value': 'fresh'})]
    _, _, projected = _project(tmp_path, messages, 4000, version=32)
    receipt = _receipts(projected)[0]
    assert receipt['observed_read']['path'] == 'src/helper.py'
    assert receipt['observed_read']['archive_view'] == 'file_content'
    assert receipt['observed_read']['content_sha256'] == hashlib.sha256(TEXT.encode()).hexdigest()
    assert receipt['observed_read']['full_content'] is True
    assert 'content' not in receipt['observed_read']
    _, _, old = _project(tmp_path, messages, 4000, version=31)
    assert 'observed_read' not in _receipts(old)[0]


def test_unknown_view_is_rejected_without_repeating_source(tmp_path):
    _, _, _, _, _, pages, effects = _setup(tmp_path, view='other')
    assert pages[0]['status'] == 'failed'
    assert pages[0]['receipt']['error_code'] == 'invalid_arguments'
    assert effects == ['read']


@pytest.mark.parametrize('change', ['wrong_hash', 'wrong_capability', 'wrong_tool', 'failed', 'call_mismatch'])
def test_unrecognized_or_inconsistent_results_keep_original_exchange(change):
    from agent_rocko.context_workspace_file import archived_workspace_file
    from agent_rocko.mediated_context_rollover import _exchange_archive
    body = _body()
    wrapper = _envelope(body)
    tool_name = 'application_workspaces_file'
    if change == 'wrong_hash': body['sha256'] = '0' * 64
    if change == 'wrong_capability': wrapper['capability_id'] = 'unrelated.read'
    if change == 'wrong_tool': tool_name = 'unrelated_tool'
    call = ModelToolCall('file', tool_name, {})
    message = _message(call, wrapper).as_dict()
    if change == 'failed':
        payload = json.loads(message['content']); payload['status'] = 'failed'
        message['content'] = encoded(payload).decode()
    row = _exchange_archive(ModelMessage('assistant', '', (call,)).as_dict(), message)
    if change == 'call_mismatch': row['tool_call_id'] = 'another'
    assert archived_workspace_file(row) is None
