"""Retain provider cache facts without changing model results or trusting extra text."""
import json
import sys

import pytest

from agent_rocko.native_cli_provider import CodexCliModelAdapter
import agent_rocko.native_cli_provider as provider
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_provider import _captured, _request


_FAKE_CODEX = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
state = Path(os.environ["FAKE_CODEX_STATE"])
with (state / "calls.jsonl").open("a") as log:
    print(json.dumps({"argv": sys.argv[1:]}), file=log)
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 0,
                                                      "output_tokens": 1}}))
'''


def test_codex_calls_are_plain_ephemeral_calls_with_no_seed_resume_or_delete(tmp_path, monkeypatch):
    # Source187: the Codex cache seeds (Sources 182-184) are gone. P182L measured `exec resume --ephemeral` keeping
    # each call in the seed (about 7x the tokens), so every call is one plain `exec --ephemeral` again.
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    monkeypatch.delenv('AR_HARNESS_CLI_CACHE_SESSIONS', raising=False)
    state, work, scratch = tmp_path / 'codex-state', tmp_path / 'work', tmp_path / 'scratch'
    for folder in (state, work, scratch):
        folder.mkdir()
    script = tmp_path / 'codex'
    script.write_text(_FAKE_CODEX)
    script.chmod(0o755)
    adapter = CodexCliModelAdapter(executable=script, workspace_root=work, scratch_root=scratch,
                                   environment={'FAKE_CODEX_STATE': str(state)})
    adapter._host_mediated = True  # AR's own tool loop: the calls the seeds used to cover.
    system = ModelMessage('system', 'You are a worker.')
    for name in ('one', 'two'):
        request = ModelRequest(name, (system, ModelMessage('user', 'Fix the bug')), stream=False)
        assert adapter.execute(request).content == 'ok'
    rows = [json.loads(line)['argv'] for line in (state / 'calls.jsonl').read_text().splitlines()]
    assert len(rows) == 2 and all(argv[:3] == ['exec', '--json', '--ephemeral'] for argv in rows)
    assert not list(scratch.glob('codex-cache-seeds.json'))


def _response(usage, *, prefix=()):
    return _captured(b'\n'.join(json.dumps(event).encode() for event in [*prefix,
        {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'exact answer'}},
        {'type': 'turn.completed', 'usage': usage}]) + b'\n')


def _execute(tmp_path, monkeypatch, response, *, broken_log=False):
    monkeypatch.setattr(provider, '_run_bounded_process', lambda *args, **kwargs: response)
    log = OperationDebugLog(tmp_path / 'logs')
    emitted = []
    original = log.emit
    def emit(**kwargs):
        if broken_log:
            raise OSError('log unavailable')
        value = original(**kwargs)
        if value['event_type'] == 'native_cli.cache_usage':
            emitted.append(value)
        return value
    monkeypatch.setattr(log, 'emit', emit)
    adapter = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path,
        scratch_root=tmp_path, operation_log=log)
    return adapter.execute(_request(stream=False)), emitted


def test_the_prompt_shape_shows_where_two_prompts_first_differ_without_their_text(tmp_path, monkeypatch):
    from agent_rocko.model_provider import ModelMessage, ModelRequest  # Source233
    monkeypatch.setattr(provider, '_run_bounded_process', lambda *args, **kwargs: _response(
        {'input_tokens': 11, 'cached_input_tokens': 0, 'output_tokens': 3}))
    log = OperationDebugLog(tmp_path / 'logs')
    shapes = []
    original = log.emit
    def emit(**kwargs):
        value = original(**kwargs)
        if value['event_type'] == 'native_cli.prompt_shape':
            shapes.append(value['details'])
        return value
    monkeypatch.setattr(log, 'emit', emit)
    adapter = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                   operation_log=log)
    system = ModelMessage('system', 'stable rules ' * 600)  # About 7.8 KiB: several chunks before the change.
    for name, text in (('one', 'private question one'), ('two', 'private question two')):
        adapter.execute(ModelRequest(name, (system, ModelMessage('user', text)), stream=False))
    first, second = shapes
    assert first['part_shapes'][0] == second['part_shapes'][0] and first['part_shapes'][1] != second['part_shapes'][1]
    differ = next(index for index, (a, b) in enumerate(zip(first['chunk_hashes'], second['chunk_hashes'])) if a != b)
    assert differ >= 3, 'the stable system text keeps the first chunks equal'
    assert 'private question' not in json.dumps(shapes) and 'stable rules' not in json.dumps(shapes)


@pytest.mark.parametrize('cached', [0, 2, 11])
def test_terminal_cache_facts_leave_exact_result_and_usage_unchanged(tmp_path, monkeypatch, cached):
    response = _response({'input_tokens': 11, 'cached_input_tokens': cached, 'output_tokens': 3,
        'prompt': 'private text must not enter diagnostics', 'credential': 'private key'})
    result, events = _execute(tmp_path, monkeypatch, response)
    assert result.content == 'exact answer'
    assert result.usage.as_dict() == {'prompt_tokens': 11, 'completion_tokens': 3, 'total_tokens': 14}
    assert len(events) == 1
    event = events[0]
    assert event['event_type'] == 'native_cli.cache_usage'
    assert event['correlation'] == {'request_id': 'native-request-1', 'provider_id': 'openai.codex-cli'}
    assert event['details'] == {'basis': 'provider_reported_terminal_usage', 'input_tokens': 11, 'cached_input_tokens': cached}
    # No new saved-result key, prompt, response hash or token admission semantics.
    monkeypatch.setattr(provider, '_run_bounded_process', lambda *args, **kwargs: response)
    without_log = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path,
        scratch_root=tmp_path).execute(_request(stream=False))
    assert result.as_dict() == without_log.as_dict()


@pytest.mark.parametrize('usage', [None, {}, {'input_tokens': 11}, {'cached_input_tokens': 2},
    {'input_tokens': 11, 'cached_input_tokens': True},
    {'input_tokens': 11, 'cached_input_tokens': -1},
    {'input_tokens': 11, 'cached_input_tokens': 12},
    {'input_tokens': 11, 'cached_input_tokens': '2'},
    {'input_tokens': 2**64, 'cached_input_tokens': 2}])
def test_missing_or_invalid_cache_data_stays_unknown_and_does_not_fail(tmp_path, monkeypatch, usage):
    result, events = _execute(tmp_path, monkeypatch, _response(usage))
    assert result.content == 'exact answer'
    assert events == []


def test_cache_data_comes_only_from_final_terminal_event(tmp_path, monkeypatch):
    prefix = [{'type': 'item.completed', 'usage': {'input_tokens': 99, 'cached_input_tokens': 90}},
              {'type': 'error', 'message': 'private retry text'}]
    result, events = _execute(tmp_path, monkeypatch,
        _response({'input_tokens': 11, 'output_tokens': 3}, prefix=prefix))
    assert result.content == 'exact answer'
    assert events == []


def test_diagnostic_failure_never_discards_successful_answer(tmp_path, monkeypatch):
    result, events = _execute(tmp_path, monkeypatch,
        _response({'input_tokens': 11, 'cached_input_tokens': 2, 'output_tokens': 3}), broken_log=True)
    assert result.content == 'exact answer'
    assert events == []
