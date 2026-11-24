"""Cold transcription keeps its original deadline and uncertain replay fence."""
from dataclasses import replace
import json
import time

import pytest

from agent_rocko.model_cancellation import CombinedCancellationSignal
from agent_rocko.tts_private_api import TtsPrivateApiClient

from .test_tts_application_services import _Runtime, _context, _registry, _wav_bytes


class Clock:
    def __init__(self):
        self.monotonic = 10**12
        self.unix = time.time_ns()

    def advance(self, seconds):
        self.monotonic += int(seconds * 1e9)
        self.unix += int(seconds * 1e9)


class Stop:
    def __init__(self, deadline=None):
        self.deadline_unix_ns = deadline
        self.stopped = False

    def is_set(self):
        return self.stopped


class Transport:
    """One fake socket; each phase honors the timeout it actually received."""
    def __init__(self, clock, costs=None, after=None):
        self.clock = clock
        self.costs = costs or {}
        self.after = after or (lambda _name: None)
        self.connections = []
        self.transmissions = 0
        self.timeouts = []

    def phase(self, connection, name):
        cost = self.costs.get(name, 0)
        self.timeouts.append((name, connection.timeout))
        self.clock.advance(min(cost, connection.timeout))
        if cost > connection.timeout:
            raise TimeoutError(name)
        self.after(name)

    def connection(self, _host, _port, *, timeout):
        transport = self

        class Connection:
            def __init__(self):
                self.timeout = timeout
                self.sock = self
                self.closed = False

            def settimeout(self, value):
                self.timeout = value

            def request(self, method, path, body=None, headers=None):
                assert method == 'GET' and path == '/api/transcribe/attempts/protocol'
                self.legacy_protocol_query = True

            def putrequest(self, _method, _path):
                pass

            def putheader(self, *_args):
                pass

            def endheaders(self):
                transport.transmissions += 1
                transport.phase(self, 'headers')

            def send(self, _content):
                transport.phase(self, 'send')

            def getresponse(self):
                if getattr(self, 'legacy_protocol_query', False):
                    class Legacy:
                        status = 404
                        done = False

                        def getheader(self, name):
                            return '2' if name == 'Content-Length' else None

                        def read(self, _size):
                            if self.done:
                                return b''
                            self.done = True
                            return b'{}'

                        def close(self):
                            pass
                    return Legacy()
                transport.phase(self, 'response')
                connection = self

                class Response:
                    status = 200
                    done = False
                    body = json.dumps({'text': 'hello', 'words': [
                        {'word': 'hello', 'start': 0.1, 'end': 0.5}]}).encode()

                    def getheader(self, name):
                        return str(len(self.body)) if name == 'Content-Length' else None

                    def read(self, _size):
                        if self.done:
                            return b''
                        transport.phase(connection, 'read')
                        self.done = True
                        return self.body

                    read1 = read

                    def close(self):
                        pass

                return Response()

            def close(self):
                self.closed = True

        result = Connection()
        self.connections.append(result)
        return result


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(time, 'monotonic_ns', lambda: clock.monotonic)
    monkeypatch.setattr(time, 'time_ns', lambda: clock.unix)
    return clock


def submit(tmp_path, monkeypatch, clock, transport, *, context=None):
    monkeypatch.setattr('agent_rocko.tts_private_api.http.client.HTTPConnection', transport.connection)
    registry, artifacts, operations = _registry(tmp_path, _Runtime(18190))
    audio = artifacts.put_bytes(_wav_bytes(320), media_type='audio/wav', producer='lifetime-fixture')
    payload = {'action': 'transcribe', 'input_artifact_id': audio.artifact_id,
               'operation_id': 'cold-transcript', 'idempotency_key': 'cold-transcript',
               'word_timestamps': True, 'whisper_size': 'base'}
    result = registry.invoke('tts.transcribe', context or _context(), payload)
    return result, registry, artifacts, operations, audio, payload


@pytest.mark.parametrize('cold_seconds', [45, 240])
def test_cold_transcription_over_thirty_seconds_completes_once_with_audio_lineage(
        tmp_path, monkeypatch, clock, cold_seconds):
    transport = Transport(clock, {'response': cold_seconds})
    result, registry, artifacts, operations, audio, payload = submit(tmp_path, monkeypatch, clock, transport)
    assert result.ok, result.error_message
    transcript = artifacts.verify(result.result['transcript_artifact']['artifact_id'])
    assert transcript.parent_artifact_ids == (audio.artifact_id,)
    assert operations.load('tts:cold-transcript').document['state'] == 'completed'
    assert registry.invoke('tts.transcribe', _context(), payload).result == result.result
    assert transport.transmissions == 1
    assert all(c.closed for c in transport.connections)


@pytest.mark.parametrize('stage', ['parent', 'explicit', 'composed'])
def test_shorter_original_deadline_blocks_late_result_and_exact_retry(
        tmp_path, monkeypatch, clock, stage):
    short = Stop(clock.unix + 8_000_000_000)
    context = replace(_context(),
        deadline_monotonic_ns=clock.monotonic + (8 if stage == 'explicit' else 600) * 10**9,
        cancel_signal=(short if stage == 'parent' else
                       CombinedCancellationSignal(Stop(clock.unix + 60*10**9), short)
                       if stage == 'composed' else None))
    transport = Transport(clock, {'response': 9})
    result, registry, _artifacts, operations, _audio, payload = submit(
        tmp_path, monkeypatch, clock, transport, context=context)
    assert not result.ok
    assert operations.load('tts:cold-transcript').document['state'] == 'indeterminate'
    assert result.error_code == 'tts.private_failed'
    later = replace(_context(), deadline_monotonic_ns=clock.monotonic + 600*10**9)
    replay = registry.invoke('tts.transcribe', later, payload)
    assert replay.error_code == 'tts.indeterminate_prior_attempt'
    assert transport.transmissions == 1
    assert all(c.closed for c in transport.connections)


def test_socket_phases_cannot_each_get_a_fresh_deadline(tmp_path, monkeypatch, clock):
    transport = Transport(clock, {'headers': 25, 'send': 25, 'response': 25, 'read': 25})
    context = replace(_context(), deadline_monotonic_ns=clock.monotonic + 60*10**9)
    result, _registry_value, _artifacts, operations, _audio, _payload = submit(
        tmp_path, monkeypatch, clock, transport, context=context)
    assert not result.ok
    assert operations.load('tts:cold-transcript').document['state'] == 'indeterminate'
    assert clock.monotonic <= 10**12 + 60*10**9


@pytest.mark.parametrize('stage', ['response', 'read'])
def test_stop_during_a_successful_response_never_records_timely_success(
        tmp_path, monkeypatch, clock, stage):
    stop = Stop()
    transport = Transport(clock, after=lambda name: setattr(stop, 'stopped', True)
                          if name == stage else None)
    result, registry, _artifacts, operations, _audio, payload = submit(
        tmp_path, monkeypatch, clock, transport, context=replace(_context(), cancel_signal=stop))
    assert not result.ok
    assert operations.load('tts:cold-transcript').document['state'] == 'indeterminate'
    assert registry.invoke('tts.transcribe', _context(), payload).error_code == 'tts.indeterminate_prior_attempt'
    assert transport.transmissions == 1


@pytest.mark.parametrize('invalid', [False, 'deadline', -1])
def test_invalid_declared_parent_never_transmits(tmp_path, monkeypatch, clock, invalid):
    transport = Transport(clock)
    result, _registry_value, _artifacts, _operations, _audio, _payload = submit(
        tmp_path, monkeypatch, clock, transport,
        context=replace(_context(), cancel_signal=Stop(invalid)))
    assert not result.ok
    assert transport.transmissions == 0


def test_expired_declared_parent_is_definite_rejection_before_post(tmp_path, monkeypatch, clock):
    transport = Transport(clock)
    result, _registry_value, _artifacts, operations, _audio, _payload = submit(
        tmp_path, monkeypatch, clock, transport,
        context=replace(_context(), cancel_signal=Stop(clock.unix-1)))
    assert not result.ok
    assert transport.transmissions == 0
    assert operations.load('tts:cold-transcript').document['state'] == 'rejected'


def test_sub_fifty_millisecond_parent_is_not_rounded_up(tmp_path, monkeypatch, clock):
    transport = Transport(clock, {'response': .01})
    result, _registry_value, _artifacts, operations, _audio, _payload = submit(
        tmp_path, monkeypatch, clock, transport,
        context=replace(_context(), cancel_signal=Stop(clock.unix + 5_000_000)))
    assert not result.ok
    assert transport.transmissions == 1
    assert max(timeout for _name, timeout in transport.timeouts) <= .005
    assert operations.load('tts:cold-transcript').document['state'] == 'indeterminate'


def test_ordinary_reads_keep_existing_timeout_selection(tmp_path, monkeypatch, clock):
    registry, _artifacts, _operations = _registry(tmp_path, _Runtime(18190))
    seen = []

    def read(client, _method, _path, **_kwargs):
        seen.append(client.timeout_seconds)
        return {'ready': True}

    monkeypatch.setattr(TtsPrivateApiClient, 'request_json', read)
    assert registry.invoke('tts.manage', _context(), {'action': 'whisper_status'}).ok
    context = replace(_context(), deadline_monotonic_ns=clock.monotonic+120*10**9)
    assert registry.invoke('tts.manage', context, {'action': 'whisper_status'}).ok
    assert seen == [30, 120]


def test_long_outer_deadline_does_not_extend_the_transcription_cap(tmp_path, monkeypatch, clock):
    transport = Transport(clock, {'response': 871})
    context = replace(_context(), deadline_monotonic_ns=clock.monotonic+1000*10**9)
    result, _registry_value, _artifacts, operations, _audio, _payload = submit(
        tmp_path, monkeypatch, clock, transport, context=context)
    assert not result.ok
    assert clock.monotonic == 10**12+840*10**9
    assert operations.load('tts:cold-transcript').document['state'] == 'indeterminate'


def test_late_response_even_from_uncooperative_transport_is_not_success(tmp_path, monkeypatch, clock):
    transport = Transport(clock, after=lambda name: clock.advance(871) if name == 'response' else None)
    result, _registry_value, _artifacts, operations, _audio, _payload = submit(
        tmp_path, monkeypatch, clock, transport)
    assert not result.ok
    assert 'deadline expired' in result.error_message
    assert operations.load('tts:cold-transcript').document['state'] == 'indeterminate'
    assert all(c.closed for c in transport.connections)


def test_expiry_during_persistence_retains_linked_evidence_but_denies_success(
        tmp_path, monkeypatch, clock):
    from agent_rocko.product_artifacts import ProductArtifactStore
    original = ProductArtifactStore.put_bytes
    late_artifacts = []

    def persist(store, data, **kwargs):
        artifact = original(store, data, **kwargs)
        if kwargs.get('producer') == 'agent-rocko.tts.transcription':
            late_artifacts.append(artifact)
            clock.advance(871)
        return artifact

    monkeypatch.setattr(ProductArtifactStore, 'put_bytes', persist)
    transport = Transport(clock)
    result, registry, artifacts, operations, audio, payload = submit(tmp_path, monkeypatch, clock, transport)
    assert not result.ok
    assert len(late_artifacts) == 1
    artifact = artifacts.verify(late_artifacts[0].artifact_id)
    assert artifact.operation_id == 'cold-transcript' and artifact.parent_artifact_ids == (audio.artifact_id,)
    assert operations.load('tts:cold-transcript').document['state'] == 'indeterminate'
    assert registry.invoke('tts.transcribe', _context(), payload).error_code == 'tts.indeterminate_prior_attempt'
    assert transport.transmissions == 1


def test_expiry_before_headers_is_definite_and_sends_no_post(tmp_path, monkeypatch, clock):
    transport = Transport(clock)
    connection = transport.connection

    def prepare_connection(*args, **kwargs):
        result = connection(*args, **kwargs)
        clock.advance(.006)
        return result

    transport.connection = prepare_connection
    result, _registry_value, _artifacts, operations, _audio, _payload = submit(
        tmp_path, monkeypatch, clock, transport,
        context=replace(_context(), cancel_signal=Stop(clock.unix+5_000_000)))
    assert not result.ok
    assert transport.transmissions == 0
    assert operations.load('tts:cold-transcript').document['state'] == 'rejected'
    assert all(c.closed for c in transport.connections)
