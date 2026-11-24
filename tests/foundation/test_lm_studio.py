from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from agent_rocko.lm_studio import (
    LMStudioManagement, LMStudioModelAdapter, LMStudioNoEffectError, load_options, validate_load_config,
)
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest


@pytest.mark.parametrize('config', [
    {'contextLength': True}, {'contextLength': 0}, {'contextLength': 2097153},
    {'gpu': {'ratio': float('nan')}}, {'gpu': {'ratio': 2}},
    {'gpu': {'disabledGpus': [0, 0]}}, {'gpu': {'disabledGpus': [True]}},
    {'gpu': {'mainGpu': 0, 'disabledGpus': [0]}},
    {'llamaKCacheQuantizationType': 0}, {'physicalBatchSize': 512},
    {'llamaVCacheQuantizationType': 'q8_0', 'flashAttention': False},
    {'unknown': 1}, {'ropeFrequencyScale': float('inf')},
])
def test_load_options_reject_invalid_or_silently_ignored_values(config):
    with pytest.raises(ValueError):
        validate_load_config(config)


def test_config_is_copied_and_embedding_options_are_distinct():
    config = {'contextLength': 8192, 'gpu': {'mainGpu': 1, 'disabledGpus': [0]}}
    validated = validate_load_config(config)
    config['gpu']['disabledGpus'].clear()
    assert validated['gpu']['disabledGpus'] == [0]
    assert len(load_options()['unsupported_options']) == 3
    with pytest.raises(ValueError):
        validate_load_config({'flashAttention': True}, 'embedding')


class Value:
    def __init__(self, value):
        self.value = value

    def to_dict(self):
        return dict(self.value)


class Model:
    identifier = 'ar-test'
    context = 4096
    key = 'small-model'

    async def get_info(self):
        return Value({'identifier': self.identifier, 'modelKey': self.key})

    async def get_load_config(self):
        return Value({'contextLength': self.context})

    async def get_context_length(self):
        return self.context


class Namespace:
    def __init__(self):
        self.models = []
        self.loads = []
        self.unloads = []

    async def list_loaded(self):
        return list(self.models)

    async def load_new_instance(self, key, identifier, **kwargs):
        self.loads.append((key, identifier, kwargs))
        model = Model()
        model.identifier = identifier
        model.key = key
        model.context = kwargs['config']['contextLength']
        self.models.append(model)
        return model

    async def unload(self, identifier):
        self.unloads.append(identifier)
        self.models = [m for m in self.models if m.identifier != identifier]


def management():
    namespace = Namespace()
    closed = []

    @asynccontextmanager
    async def factory(host):
        assert host == '127.0.0.1:1234'
        try:
            yield SimpleNamespace(llm=namespace)
        finally:
            closed.append(True)

    return LMStudioManagement('http://127.0.0.1:1234/v1', client_factory=factory), namespace, closed


def test_exact_load_readback_duplicate_refusal_and_scoped_unload():
    service, namespace, closed = management()
    loaded = service.load('small-model', 'ar-test', config={'contextLength': 4096})
    assert loaded['context_length'] == 4096
    assert len(closed) == 1
    with pytest.raises(LMStudioNoEffectError, match='not dispatched'):
        service.load('different-model', 'ar-test', config={'contextLength': 8192})
    assert len(namespace.loads) == 1
    unrelated = Model()
    unrelated.identifier = 'user-model'
    namespace.models.append(unrelated)
    assert service.unload('ar-test')['state'] == 'unloaded'
    assert namespace.unloads == ['ar-test']
    assert namespace.models == [unrelated]
    assert service.unload('ar-test')['state'] == 'absent'


def test_inference_rejects_unloaded_or_changed_instance_before_http(monkeypatch):
    service, namespace, _ = management()
    service.load('small-model', 'ar-test', config={'contextLength': 4096})
    adapter = LMStudioModelAdapter(service, 'ar-test')
    assert adapter.context_tokens == 4096
    assert adapter.route.model == 'ar-test'
    request = ModelRequest('probe-1', (ModelMessage('user', 'hello'),))
    namespace.models[0].key = 'different-model'
    with pytest.raises(ModelProviderError, match='changed'):
        adapter.execute(request)
    namespace.models.clear()
    with pytest.raises(ModelProviderError, match='unloaded'):
        adapter.execute(request)


def test_inspecting_missing_instance_never_loads_it():
    service, namespace, _ = management()
    with pytest.raises(LookupError):
        service.inspect('missing')
    assert namespace.loads == []


@pytest.mark.parametrize("cancel", [False, True])
def test_public_async_sdk_load_has_absolute_deadline_and_owned_cancellation(cancel):
    import asyncio
    import threading

    service, namespace, closed = management()
    cleaned = []

    async def stalled(*args, **kwargs):
        try:
            await asyncio.sleep(60)
        finally:
            cleaned.append(True)

    namespace.load_new_instance = stalled
    service.load_timeout_seconds = 0.15 if not cancel else 5
    signal = threading.Event()
    timer = threading.Timer(0.03, signal.set) if cancel else None
    if timer:
        timer.start()
    try:
        with pytest.raises(RuntimeError if cancel else TimeoutError) as caught:
            service.load("small-model", "ar-test", config={"contextLength": 4096}, cancellation=signal)
        if not cancel:
            assert "0.15 seconds" in str(caught.value)
            assert "reservation is retained" in str(caught.value)
    finally:
        if timer:
            timer.join()
    assert cleaned == [True]
    assert closed == [True]
    assert namespace.models == []


def test_cancelled_load_does_not_dispatch_sdk():
    import threading

    service, namespace, closed = management()
    signal = threading.Event()
    signal.set()
    with pytest.raises(LMStudioNoEffectError, match="not dispatched"):
        service.load("small-model", "ar-test", config={"contextLength": 4096}, cancellation=signal)
    assert not namespace.loads
    assert closed == []
