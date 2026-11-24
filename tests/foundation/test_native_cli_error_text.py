"""A failed CLI's words reach the operator and no model."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko import native_cli_error_text as saved
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.native_cli_provider import NativeCliModelAdapter
from agent_rocko.operation_debug_log import OperationDebugLog


def entries(root):
    return [json.loads(line) for line in (root / saved.FILE_NAME).read_text(encoding='utf-8').splitlines()]


def fail(log, stdout=b'', stderr=b''):
    process = SimpleNamespace(stdout=stdout, stderr=stderr, returncode=1, stdout_lines=(), started_monotonic_ns=1,
                              completed_monotonic_ns=2)
    adapter = SimpleNamespace(provider_name='grok', operation_log=log, environment={},
                              route=SimpleNamespace(provider_id='xai.grok-cli'))
    NativeCliModelAdapter._record_response_failure(adapter, ModelProviderError('cli_exit_error', 'native CLI failed'), process,
        ModelRequest('request', (ModelMessage('user', 'Synthetic task'),)), event_type='native_cli.exit_error', message='Failed')


def error_record(message):
    return json.dumps({'type': 'error', 'message': message}).encode()


def test_a_failed_call_saves_the_message_and_stderr(tmp_path):
    fail(OperationDebugLog(tmp_path), stdout=error_record('The model refused this request'), stderr=b'panic: out of memory')
    entry = entries(tmp_path)[0]
    assert entry['message'] == 'The model refused this request' and entry['stderr'] == 'panic: out of memory'
    assert entry['provider_id'] == 'xai.grok-cli' and entry['request_id'] == 'request' and entry['returncode'] == 1


def test_logs_read_never_sees_it(tmp_path):
    log = OperationDebugLog(tmp_path)
    fail(log, stdout=error_record('private words from the CLI'), stderr=b'more private words')
    records = log.tail(limit=10)
    assert records and all('private words' not in json.dumps(record) for record in records)
    assert 'private words' in (tmp_path / saved.FILE_NAME).read_text(encoding='utf-8')


@pytest.mark.parametrize('secret', ['Bearer abcDEF123456', 'api_key=abc123', '"token": "abc123xyz"', 'sk-ant-api03-abcdefghijkl',
                                    'xai-abcdefghijklmnopqrstuvwx', 'gsk_abcdefghijklmnopqrst', 'AIzaSyA1234567890abcdefghijklm',
                                    'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghij', 'a' * 40])
def test_secrets_are_scrubbed(tmp_path, secret):
    saved.save_error_text(tmp_path, provider_id='p', request_id='r', returncode=1, stdout=b'',
                          stderr=b'failed with ' + secret.encode() + b' at the end')
    text = entries(tmp_path)[0]['stderr']
    assert text.startswith('failed with') and text.endswith('at the end')
    assert '[scrubbed]' in text and secret.split()[-1].split('=')[-1] not in text


def test_a_secret_on_a_cut_is_gone_from_both_sides(tmp_path):
    secret = 'sk-' + 'b' * 600
    saved.save_error_text(tmp_path, provider_id='p', request_id='r', returncode=1, stdout=b'',
                          stderr=b'x ' * 100 + secret.encode() + b' y' * 100)
    assert 'bbbbbbbb' not in entries(tmp_path)[0]['stderr']


def test_the_reply_in_stdout_is_not_kept(tmp_path):
    reply = b'{"type":"message","message":"the model reply"}\nplain reply text'
    saved.save_error_text(tmp_path, provider_id='p', request_id='r', returncode=1, stdout=reply, stderr=b'')
    assert entries(tmp_path)[0]['message'] == ''


def test_an_error_record_after_progress_lines_is_found(tmp_path):
    lines = b'{"type":"progress"}\n' + json.dumps({'error': {'message': 'nested words'}}).encode()
    saved.save_error_text(tmp_path, provider_id='p', request_id='r', returncode=1, stdout=lines, stderr=b'')
    assert entries(tmp_path)[0]['message'] == 'nested words'


def test_a_claude_failure_keeps_its_reason_and_state(tmp_path):
    line = {'schema_version': 1, 'error': 'SdkBoundaryError', 'reason': 'SDK assistant failed or entered a nested agent',
            'state': {'assistant_error': 'server_error', 'nested_agent': False}}
    saved.save_error_text(tmp_path, provider_id='anthropic.claude-sdk', request_id='r', returncode=0,
                          stdout=json.dumps(line).encode(), stderr=b'')
    assert entries(tmp_path)[0]['message'] == ('SdkBoundaryError: SDK assistant failed or entered a nested agent '
                                               '{"assistant_error":"server_error","nested_agent":false}')


def test_long_text_keeps_both_ends(tmp_path):
    saved.save_error_text(tmp_path, provider_id='p', request_id='r', returncode=1, stdout=b'',
                          stderr=b'first words ' + b'filler ' * 400 + b'last words')
    text = entries(tmp_path)[0]['stderr']
    assert len(text) <= saved.MAX_CHARS + 5
    assert text.startswith('first words') and text.endswith('last words')


def refused(body, stalled=False):
    class Socket:
        timeout = None

        def settimeout(self, seconds):
            Socket.timeout = seconds

    class Response:
        fp = SimpleNamespace(raw=SimpleNamespace(_sock=Socket()))
        limit = None

        def read1(self, limit):
            Response.limit = limit
            if stalled:
                raise TimeoutError
            return body[:limit]
    return Response, Socket


def test_a_hosted_refusal_saves_its_words_scrubbed(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_LOG_ROOT', str(tmp_path))
    response, socket = refused(b'{"error":"bad max_tokens","key":"sk-abcdefghijklmnop"}')
    saved.save_error_body(response(), provider_id='sambanova', request_id='r', status=400)
    entry = entries(tmp_path)[0]
    assert entry['http_status'] == 400 and 'bad max_tokens' in entry['body'] and 'sk-abcdefghijklmnop' not in entry['body']
    assert socket.timeout == saved.BODY_SECONDS and response.limit == saved.BODY_BYTES


def test_a_stalled_refusal_body_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_LOG_ROOT', str(tmp_path))
    response, _ = refused(b'', stalled=True)
    saved.save_error_body(response(), provider_id='p', request_id='r', status=503)
    assert not (tmp_path / saved.FILE_NAME).exists()


def test_no_log_root_means_no_read(monkeypatch):
    monkeypatch.delenv('AR_LOG_ROOT', raising=False)
    response, _ = refused(b'words')
    assert saved.save_error_body(response(), provider_id='p', request_id='r', status=503) == ''
    assert response.limit is None


def test_a_refusal_whose_kind_matters_is_read_without_a_log_root(monkeypatch):
    monkeypatch.delenv('AR_LOG_ROOT', raising=False)
    response, _ = refused(b'{"error":"json mode cannot be combined with tool/function calling"}')
    assert 'cannot be combined' in saved.save_error_body(response(), provider_id='p', request_id='r', status=400)


def test_a_write_failure_changes_nothing(tmp_path):
    saved.save_error_text(tmp_path / 'missing', provider_id='p', request_id='r', returncode=1, stdout=b'', stderr=b'x')
    saved.save_error_text(None, provider_id='p', request_id='r', returncode=1, stdout=b'', stderr=b'x')


def test_the_file_stays_small(tmp_path, monkeypatch):
    monkeypatch.setattr(saved, 'MAX_FILE_BYTES', 200)
    for number in range(8):
        saved.save_error_text(tmp_path, provider_id='p', request_id=f'r{number}', returncode=1, stdout=b'', stderr=b'x' * 20)
    assert (tmp_path / saved.FILE_NAME).stat().st_size < 400
    assert (tmp_path / 'native-cli-errors.old.jsonl').exists()
    assert entries(tmp_path)[-1]['request_id'] == 'r7'
