import json
import time
from http.server import BaseHTTPRequestHandler
import threading

import pytest

from agent_rocko.model_provider import (
    ModelExecutionCancelled, ModelProviderError, OpenAICompatibleModelAdapter,
)
from agent_rocko.model_http_control import HTTPExecutionControl
from .test_model_provider import RunningServer, _request, _route


@pytest.fixture(autouse=True)
def _calls_sent_as_asked(monkeypatch):
    """Source306: these tests pin the wire of a call sent as asked, as on a route that doesn't stream. Calls sent
    streaming on the wire are tested in test_hosted_calls_stream.py."""
    monkeypatch.setattr("agent_rocko.model_request_context.streams", lambda route: False)


def handler(statuses, observed, *, retry_after='0'):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            observed.append(self.rfile.read(int(self.headers['Content-Length'])))
            status = statuses[min(len(observed) - 1, len(statuses) - 1)]
            self.send_response(status)
            self.send_header('Retry-After', retry_after)
            body = json.dumps({'model': 'qualified-model', 'choices': [
                {'message': {'content': 'hello'}, 'finish_reason': 'stop'}]}).encode()
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def test_explicit_rate_rejection_retries_same_request_then_returns_once():
    observed = []
    with RunningServer(handler([429, 200], observed)) as server:
        result = OpenAICompatibleModelAdapter(_route(server)).execute(_request(stream=False))
    assert result.content == 'hello'
    assert len(observed) == 2 and observed[0] == observed[1]


@pytest.mark.parametrize('status', [400, 401, 402, 403, 500, 503, 504])
def test_other_failures_are_not_blindly_replayed(status):
    observed = []
    with RunningServer(handler([status], observed)) as server:
        with pytest.raises(ModelProviderError):
            OpenAICompatibleModelAdapter(_route(server)).execute(_request(stream=False))
    assert len(observed) == 1


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('status', [401, 429, 503])
def test_rejected_status_does_not_wait_for_an_unused_error_body(stream, status):
    """A stalled rejection body must not replace known HTTP status with timeout."""
    release = threading.Event()
    finished = threading.Event()
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            observed.append(self.rfile.read(int(self.headers['Content-Length'])))
            self.send_response(status)
            self.send_header('Content-Length', '1000')
            self.end_headers()
            self.wfile.flush()
            try:
                release.wait(2)
            finally:
                finished.set()

    with RunningServer(Handler) as server:
        try:
            with pytest.raises(ModelProviderError) as error:
                OpenAICompatibleModelAdapter(_route(server), timeout_seconds=0.3,
                    max_rate_limit_retries=0).execute(_request(stream=stream))
            assert error.value.code == 'upstream_status'
            assert error.value.status_code == status
            assert len(observed) == 1
        finally:
            release.set()
            assert finished.wait(2)


def test_a_refusal_body_reaches_the_operator_file_and_not_the_error(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_LOG_ROOT', str(tmp_path))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            body = b'{"error":"max_tokens is too large"}'
            self.send_response(400)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        with pytest.raises(ModelProviderError) as error:
            OpenAICompatibleModelAdapter(_route(server), timeout_seconds=5,
                max_rate_limit_retries=0).execute(_request(stream=False))
    assert error.value.status_code == 400 and 'max_tokens' not in str(error.value)
    entry = json.loads((tmp_path / 'native-cli-errors.jsonl').read_text(encoding='utf-8'))
    assert entry['http_status'] == 400 and 'max_tokens is too large' in entry['body']


def test_retry_limit_and_server_wait_are_respected():
    observed = []
    with RunningServer(handler([429], observed)) as server:
        with pytest.raises(ModelProviderError):
            OpenAICompatibleModelAdapter(_route(server)).execute(_request(stream=False))
    assert len(observed) == 3
    observed = []
    with RunningServer(handler([429], observed, retry_after='60')) as server:
        with pytest.raises(ModelProviderError):
            OpenAICompatibleModelAdapter(_route(server), timeout_seconds=1).execute(_request(stream=False))
    assert len(observed) == 1


def test_cancel_during_retry_feedback_starts_no_second_request():
    observed, events = [], []
    cancellation = threading.Event()

    def feedback(event):
        events.append(event)
        cancellation.set()

    with RunningServer(handler([429], observed, retry_after='1')) as server:
        with pytest.raises(ModelExecutionCancelled):
            OpenAICompatibleModelAdapter(_route(server)).execute(
                _request(), cancellation=cancellation, on_stream_event=feedback)
    assert len(observed) == 1
    assert events[0].activity['status'] == 'waiting'
    assert [event.sequence for event in events] == [1, 2]
    assert events[1].activity['status'] == 'cancelled'
    assert events[1].activity['label'] == 'Provider retry cancelled'


def test_deadline_during_retry_feedback_finishes_wait_without_second_request():
    observed, events = [], []

    def feedback(event):
        events.append(event)
        if event.activity['status'] == 'waiting':
            time.sleep(0.25)

    with RunningServer(handler([429], observed, retry_after='0')) as server:
        with pytest.raises(ModelProviderError) as error:
            OpenAICompatibleModelAdapter(_route(server), timeout_seconds=0.2).execute(
                _request(), on_stream_event=feedback)
    assert error.value.code == 'timeout'
    assert len(observed) == 1
    assert [event.sequence for event in events] == [1, 2]
    assert [event.activity['status'] for event in events] == ['waiting', 'failed']


def test_retry_feedback_failure_preserves_original_and_finishes_wait():
    observed, events = [], []
    primary = RuntimeError('original feedback failure')

    def feedback(event):
        events.append(event)
        if event.activity['status'] == 'waiting':
            raise primary
        raise RuntimeError('secondary feedback failure')

    with RunningServer(handler([429], observed, retry_after='0')) as server:
        with pytest.raises(RuntimeError) as error:
            OpenAICompatibleModelAdapter(_route(server)).execute(_request(), on_stream_event=feedback)
    assert error.value is primary
    assert len(observed) == 1
    assert [event.activity['status'] for event in events] == ['waiting', 'failed']


def test_retry_connection_setup_failure_finishes_wait(monkeypatch):
    observed, events, connections = [], [], []
    original = HTTPExecutionControl.connection

    def connection(control, *args, **kwargs):
        if connections:
            raise OSError('PRIVATE setup diagnostic')
        created = original(control, *args, **kwargs)
        connections.append(created)
        return created

    monkeypatch.setattr(HTTPExecutionControl, 'connection', connection)
    with RunningServer(handler([429], observed, retry_after='0')) as server:
        with pytest.raises(ModelProviderError) as error:
            OpenAICompatibleModelAdapter(_route(server)).execute(_request(), on_stream_event=events.append)
    assert error.value.code == 'transport_error'
    assert 'PRIVATE' not in str(error.value)
    assert len(observed) == 1
    assert [event.activity['status'] for event in events] == ['waiting', 'failed']
    assert connections[0].sock is None
