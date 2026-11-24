"""Small-context workers keep factual completion evidence, not whole commands."""
import json

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    create_projection, digest, encoded, media_type, read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message


def _source(*, returncode=0, capability='workspaces.manage'):
    write = ModelToolCall('write', 'application_workspaces_write_file', {})
    test = ModelToolCall('test', 'application_workspaces_run_tests', {})
    read = ModelToolCall('read', 'application_workspaces_file', {})
    facts = dict(experiment_id='copy', run_id='run', state='completed', outcome='completed',
                 returncode=returncode, record_sha256='a' * 64, log_sha256='b' * 64,
                 log_bytes=28, log_tail='8 tests passed' if returncode == 0 else 'FAIL: case 8',
                 source_modified=False, coverage='bounded workspace test, not review')
    def envelope(value):
        return dict(ok=True, status=200, capability_id=capability, result=value)
    messages = [ModelMessage('system', 'Exact granted constraints ' + 'x' * 4000),
                ModelMessage('user', 'Edit and test once. Report the saved evidence.'),
                ModelMessage('assistant', '', (write,)),
                _message(write, envelope(dict(experiment_id='copy', path='code.py', sha256='c' * 64,
                                             deleted=False, source_modified=False))),
                ModelMessage('assistant', '', (test,)),
                _message(test, envelope({**facts, 'command': {'arguments': ['frozen ' * 5000]},
                                        'native_diagnostics': 'd' * 10000})),
                ModelMessage('assistant', '', (read,)),
                _message(read, dict(content='newest exact source'))]
    return messages, facts


def _project(tmp_path, messages, budget, version=16):
    store = ImmutableHarnessArtifactStore(tmp_path)
    saved = create_projection(store, messages, 2, budget, version=version)
    projected = validate_projection(store, saved, messages=messages, base_count=2, version=version)
    return store, saved, projected


def _receipts(messages):
    return [r for m in messages if m.role == 'assistant' and not m.tool_calls
            for r in json.loads(m.content).get('archived_tool_exchange', [])]


@pytest.mark.parametrize('returncode', [0, 1])
def test_write_and_test_facts_survive_large_command_without_claiming_review(tmp_path, returncode):
    messages, facts = _source(returncode=returncode)
    store, saved, projected = _project(tmp_path, messages, 8500)
    receipts = _receipts(projected)
    assert projected[:2] == messages[:2] and projected[-2:] == messages[-2:]
    assert receipts[0]['exact_tool_result']['result']['sha256'] == 'c' * 64
    assert receipts[1]['observed_completion'] == facts
    assert 'command' not in receipts[1]['observed_completion']
    assert receipts[1]['receipt'] == json.loads(messages[5].content)['receipt']
    reference, exact = validate_projection(store, saved, version=16)[2]
    assert json.loads(read_artifact(store, reference, version=16)) == exact
    assert json.loads(exact['content'])['tool_result'] == messages[5].as_dict()
    assert len(encoded([m.as_dict() for m in projected])) <= 8500
    _, _, old = _project(tmp_path, messages, 8500, version=15)
    assert all('observed_completion' not in r for r in _receipts(old))


def test_minimum_capacity_and_unknown_tools_do_not_gain_observations(tmp_path):
    messages, _ = _source(capability='unrelated.manage')
    _, _, projected = _project(tmp_path, messages, 8500)
    assert all('observed_completion' not in r for r in _receipts(projected))
    messages, _ = _source()
    _, _, old = _project(tmp_path, messages, 8500, version=14)
    budget = len(encoded([m.as_dict() for m in old]))
    _, _, minimal = _project(tmp_path, messages, budget)
    assert minimal == old


def test_rehashed_fabricated_success_is_rejected(tmp_path):
    messages, _ = _source(returncode=1)
    store, saved, _ = _project(tmp_path, messages, 8500)
    rows = json.loads(read_artifact(store, saved['projection_artifact'], version=16))
    payload = json.loads(rows[3]['content'])
    payload['archived_tool_exchange'][0]['observed_completion']['returncode'] = 0
    rows[3]['content'] = encoded(payload).decode()
    changed = {**saved, 'projection_artifact': store.put_bytes(encoded(rows), media_type=media_type(16)).as_dict(),
               'projection_sha256': digest(rows)}
    with pytest.raises(ValueError, match='exact allowed replacements'):
        validate_projection(store, changed, messages=messages, version=16)
