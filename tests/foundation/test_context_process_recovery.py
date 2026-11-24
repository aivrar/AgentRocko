"""Exact context and tool receipts survive a real process exit at two boundaries."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]
CHILD = r'''
import hashlib
import json
import os
from pathlib import Path
import sys

from agent_rocko.mediated_context_rollover import ROLLOVER_EVENT, READ_TOOL_NAME, encoded
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from tests.foundation.test_mediated_context_rollover import _call, _registry, _request
from tests.foundation.test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner

root, phase, boundary = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
env = _environment(root, reopen=phase == 'resume')
request = _request('process-context')
calls = root / 'model-calls'
calls.mkdir(exist_ok=True)

def durable(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())

def effect(_context, args):
    durable(root / 'effect.json', args)
    return {'text': 'EXACT_ARCHIVED_NEEDLE ' + 'x' * 45000}

responses = [('', (_call(1),)),
             ('', (ModelToolCall('read-1', READ_TOOL_NAME, {'result':1, 'offset':0, 'limit':2048}),)),
             ('Done with exact evidence.', ())]
prior_count = len(list(calls.iterdir()))

class Provider(_ScriptedProvider):
    context_tokens = 8192

    def execute(self, current, **kwargs):
        turn = prior_count + len(self.requests) + 1
        assert current.messages[0] == request.messages[0]
        assert [m.role for m in current.messages if m.content.startswith('Host execution limits:')] == ['user']
        assert current.messages[1:len(request.messages)] == request.messages[1:]
        assert estimate_http_context_tokens(encode_http_model_request(self.route, current), current.max_output_tokens) <= self.context_tokens
        durable(calls / f'{turn}.json', current.as_dict())
        if turn == 3:
            page = json.loads(next(m for m in reversed(current.messages) if m.role == 'tool').content)['result']
            assert 'EXACT_ARCHIVED_NEEDLE' in page['text']
            assert page['next_offset'] == 2048
        return super().execute(current, **kwargs)

provider = Provider(env.binding.route, responses[prior_count:])
runner, _ = _turn_runner(env, provider, _registry(effect))
original = runner._append

def append(*args, **kwargs):
    event = original(*args, **kwargs)
    stop = (boundary == 'checkpoint' and event.event_type == ROLLOVER_EVENT
            or boundary == 'prepared-reader' and event.event_type == 'mediated_model_turn.model_prepared' and event.payload['turn'] == 3)
    if phase == 'interrupt' and stop:
        os._exit(83)
    return event

runner._append = append
if phase == 'interrupt':
    runner.run(request)
    raise AssertionError('Expected context interruption boundary')

before = runner._events(request.request_id)
if boundary == 'prepared-reader':
    captured = []
    original_observed = runner._observed_turn
    def observed(*args, **kwargs):
        if kwargs['turn'] == 3:
            captured.append(kwargs['request'])
        return original_observed(*args, **kwargs)
    runner._observed_turn = observed
    try:
        runner.run(request)
    except MediatedModelToolTurnIndeterminate:
        pass
    else:
        raise AssertionError('Uncertain model preparation must not be replayed')
    assert not provider.requests
    assert runner._events(request.request_id) == before
    prepared = [e for e in before if e.event_type == 'mediated_model_turn.model_prepared'][-1]
    assert hashlib.sha256(encoded(captured[0].as_dict())).hexdigest() == prepared.payload['request_sha256']
    assert 'EXACT_ARCHIVED_NEEDLE' in json.loads(next(m for m in reversed(captured[0].messages) if m.role == 'tool').content)['result']['text']
    assert len(list(calls.iterdir())) == 2
else:
    outcome = runner.run(request)
    assert outcome.tool_call_count == 2
    assert all(receipt.status == 'succeeded' for receipt in outcome.tool_receipts)
    after = runner._events(request.request_id)
    assert after[:len(before)] == before
    count = len(provider.requests)
    assert runner.run(request).replayed
    assert len(provider.requests) == count
    assert runner._events(request.request_id) == after
    assert len(list(calls.iterdir())) == 3
assert json.loads((root / 'effect.json').read_text()) == {'value':1}
print(json.dumps({'boundary':boundary, 'exact_context':True, 'effect_count':1,
                  'model_calls':len(list(calls.iterdir()))}))
'''


@pytest.mark.parametrize('boundary', ['checkpoint', 'prepared-reader'])
def test_context_recovers_after_process_exit(tmp_path, boundary):
    environment = dict(os.environ)
    environment['PYTHONPATH'] = os.pathsep.join(dict.fromkeys(
        (str(ROOT / 'src'), str(ROOT), *sys.path),
    ))
    command = [sys.executable, '-B', '-c', CHILD, str(tmp_path)]
    for phase, expected in (('interrupt', 83), ('resume', 0)):
        completed = subprocess.run(
            [*command, phase, boundary], cwd=ROOT, env=environment,
            capture_output=True, text=True, timeout=30,
        )
        assert completed.returncode == expected, completed.stdout + completed.stderr
    result = json.loads(completed.stdout)
    assert result['exact_context'] and result['effect_count'] == 1
