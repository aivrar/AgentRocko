"""Complete SDK prompt counting and the final HTTP context guard."""
import asyncio
from dataclasses import replace
import json
import threading
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.lm_studio import LMStudioModelAdapter
from agent_rocko.model_http_control import HTTPExecutionControl
from agent_rocko.model_provider import ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition
from .test_lm_studio import management, Model, Value


@pytest.fixture(autouse=True)
def public_sdk_history_types(monkeypatch):
    # These tests isolate transport/ownership. The pinned real SDK history
    # conversion is exercised separately in test_lm_studio_sdk_history.py.
    class History:
        @classmethod
        def from_dict(cls, value):
            result = cls()
            result.value = value
            return result
    class Chat:
        @staticmethod
        def from_history(value):
            assert isinstance(value, History)
            return value.value
    monkeypatch.setitem(sys.modules, 'lmstudio', SimpleNamespace(Chat=Chat, ChatHistoryData=History))


def fixture():
    service, namespace, closed = management()
    class CountingModel(Model):
        reference = 'exact-instance'
        context = 16384
        count = 7000
        changed = False
        async def get_info(self):
            return Value({'modelKey': self.key, 'instanceReference': self.reference})
        async def apply_prompt_template(self, history, opts):
            self.history, self.opts = history, opts
            return 'formatted complete prompt'
        async def count_tokens(self, text):
            assert text == 'formatted complete prompt'
            if self.changed:
                self.reference = 'replacement'
            return self.count
    model = CountingModel()
    namespace.models.append(model)
    adapter = LMStudioModelAdapter(service, model.identifier)
    tool = ModelToolDefinition('read_file', 'Read a complete authorized file.', {
        'type': 'object', 'properties': {'name': {'type': 'string', 'maxLength': 8000}},
        'required': ['name'], 'additionalProperties': False}, strict=False)
    request = ModelRequest('prompt-count', (
        ModelMessage('system', 'Keep exact Unicode and tools. café'),
        ModelMessage('user', 'Read the evidence.'),
        ModelMessage('assistant', '', (ModelToolCall('read-1', 'read_file', {'name': 'nested/source.py'}),)),
        ModelMessage('tool', 'exact "\\\n café body\n' * 2000, tool_call_id='read-1'),
    ), max_output_tokens=8192, tools=(tool,))
    return adapter, model, namespace, closed, request


def test_template_contains_exact_wire_tools_calls_results_and_all_text():
    adapter, model, namespace, closed, request = fixture()
    assert adapter.measure_prompt_tokens(request) == 7000
    wire = json.loads(encode_http_model_request(adapter.route, request))
    assert wire['tools'][0]['function'].pop('strict') is False
    assert model.opts == {'toolDefinitions': wire['tools']}
    assert json.loads(encode_http_model_request(adapter.route, request))['tools'][0]['function']['strict'] is False
    assert 'maxLength' not in model.opts['toolDefinitions'][0]['function']['parameters']['properties']['name']
    rows = model.history['messages']
    assert rows[0]['content'] == [{'type': 'text', 'text': request.messages[0].content}]
    assert rows[1]['content'] == [{'type': 'text', 'text': request.messages[1].content}]
    assert rows[2]['content'] == [{'type': 'toolCallRequest', 'toolCallRequest': {
        'type': 'function', 'id': 'read-1', 'name': 'read_file', 'arguments': {'name': 'nested/source.py'}}}]
    assert rows[3]['content'] == [{'type': 'toolCallResult', 'content': request.messages[3].content,
                                  'toolCallId': 'read-1'}]
    assert namespace.loads == [] and namespace.unloads == [] and len(closed) == 2


@pytest.mark.parametrize('count', [True, -1, 2_097_153])
def test_invalid_counts_fail_closed(count):
    adapter, model, _namespace, _closed, request = fixture()
    model.count = count
    with pytest.raises(ModelProviderError) as error:
        adapter.measure_prompt_tokens(request)
    assert error.value.code == 'invalid_token_count'


@pytest.mark.parametrize('when', ['before', 'during', 'unloaded'])
def test_exact_instance_change_or_unload_refuses_measurement(when):
    adapter, model, namespace, _closed, request = fixture()
    if when == 'before':
        model.reference = 'replaced'
    elif when == 'during':
        model.changed = True
    else:
        namespace.models.clear()
    with pytest.raises(ModelProviderError) as error:
        adapter.measure_prompt_tokens(request)
    assert error.value.code == ('model_unloaded' if when == 'unloaded' else 'model_configuration_changed')
    assert namespace.loads == []


@pytest.mark.parametrize('unsupported', ['grammar', 'image', 'strict', 'hostname'])
def test_incomplete_or_unqualified_forms_keep_estimate_without_sdk(unsupported):
    adapter, model, _namespace, closed, request = fixture()
    if unsupported == 'grammar':
        request = replace(request, messages=request.messages[:2], tools=(), require_json_object=True)
    elif unsupported == 'image':
        request = replace(request, messages=(ModelMessage('user', 'image', image_artifact_ids=('sha256:'+'a'*64,)),))
    elif unsupported == 'strict':
        tool = ModelToolDefinition(**{**request.tools[0].as_dict(), 'strict': True})
        request = replace(request, tools=(tool,))
    else:
        adapter.route = replace(adapter.route, endpoint='http://localhost:1234/v1')
    assert adapter.measure_prompt_tokens(request) is None
    assert not hasattr(model, 'history') and len(closed) == 1


@pytest.mark.parametrize('cancel', [False, True])
def test_counter_timeout_or_cancellation_closes_owned_sdk_tasks(cancel):
    adapter, model, _namespace, closed, request = fixture()
    ended = []
    async def stuck(*args):
        try:
            await asyncio.sleep(30)
        finally:
            ended.append(True)
    model.apply_prompt_template = stuck
    signal = threading.Event()
    timer = threading.Timer(0.02, signal.set) if cancel else None
    if timer:
        timer.start()
    try:
        if cancel:
            with pytest.raises(ModelExecutionCancelled):
                adapter.measure_prompt_tokens(request, cancellation=signal, timeout_seconds=1)
        else:
            assert adapter.measure_prompt_tokens(request, timeout_seconds=0.03) is None
    finally:
        if timer:
            timer.join()
    assert ended == [True] and len(closed) == 2


@pytest.mark.parametrize('count,should_dispatch', [(7000, True), (9000, False), (None, False)])
def test_http_guard_rechecks_count_before_sending_over_conservative_limit(monkeypatch, count, should_dispatch):
    adapter, _model, _namespace, _closed, request = fixture()
    measured, sent = [], []
    def measure(*args, **kwargs):
        measured.append(True)
        return count
    adapter.measure_prompt_tokens = measure
    class ReachedHTTP(Exception):
        pass
    def connect(*args, **kwargs):
        sent.append(True)
        raise ReachedHTTP()
    monkeypatch.setattr(HTTPExecutionControl, 'connection', connect)
    with pytest.raises(ReachedHTTP if should_dispatch else ModelProviderError) as error:
        adapter.execute(request)
    assert measured == [True] and bool(sent) == should_dispatch
    if not should_dispatch:
        assert error.value.code == 'context_budget_exhausted'
