"""Telemetry rows leave the thread doing the work, in order, with nothing dropped."""
import threading
import time
from unittest.mock import Mock

from agent_rocko.cli import _combined_application_service_audit_sink
from agent_rocko.model_provider import OpenAICompatibleModelAdapter
from agent_rocko.observability import CollectorDefinition, ObservabilityAuthority
from agent_rocko.telemetry_writer import TelemetryWriter
from .test_chat_model_backup import host
from .test_model_provider import RunningServer, _route
from .test_wrong_tool_correction import server, text_reply


def held(writer):
    """Keep the writer's thread busy until the returned event is set."""
    release = threading.Event()
    writer.wrap(lambda value: release.wait(10))({})
    return release


def test_the_caller_does_not_wait_for_a_slow_row():
    writer = TelemetryWriter()
    release = threading.Event()
    rows = []
    def slow(value):
        release.wait(10)
        rows.append(value)
    emit = writer.wrap(slow)
    started = time.monotonic()
    emit({'row': 1})
    assert time.monotonic() - started < 0.5 and rows == []
    release.set()
    assert writer.stop(10) == 0 and rows == [{'row': 1}]


def test_rows_are_written_in_order_and_stop_writes_the_rest():
    writer = TelemetryWriter()
    release = held(writer)
    rows = []
    emit = writer.wrap(rows.append)
    for number in range(50):
        emit({'row': number})
    release.set()
    assert writer.stop(10) == 0
    assert [row['row'] for row in rows] == list(range(50))


def test_a_full_queue_writes_on_the_callers_thread_and_drops_nothing(caplog):
    writer = TelemetryWriter(limit=1)
    release = held(writer)
    rows = []
    emit = writer.wrap(rows.append)
    deadline = time.monotonic() + 5
    while writer.pending() and time.monotonic() < deadline:
        time.sleep(0.01)
    emit({'row': 'queued'})
    with caplog.at_level('WARNING', logger='agent_rocko.telemetry_writer'):
        emit({'row': 'dropped'})
    assert rows == [] and writer.inline == 0 and writer.dropped == 1
    assert any('The telemetry queue is full: 1 rows dropped so far (1 waiting)' in rec.getMessage()
               for rec in caplog.records)
    release.set()
    assert writer.stop(10) == 0 and {'row': 'queued'} in rows


def test_a_row_that_fails_does_not_stop_the_next():
    writer = TelemetryWriter()
    rows = []
    def sink(value):
        if value['row'] == 1:
            raise ValueError('broken row')
        rows.append(value)
    emit = writer.wrap(sink)
    emit({'row': 1})
    emit({'row': 2})
    assert writer.stop(10) == 0
    assert rows == [{'row': 2}] and writer.failed == 1


def test_after_stop_rows_are_written_by_the_caller():
    writer = TelemetryWriter()
    writer.stop(10)
    rows = []
    writer.wrap(rows.append)({'row': 'late'})
    assert rows == [{'row': 'late'}]


def test_a_queued_audit_row_keeps_the_time_it_happened(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'observability.sqlite3')
    authority.register_collector(CollectorDefinition('application-audit', '1.0.0', ('operation',), 'live',
                                                     60_000_000_000, 1000, 'application.audit'))
    writer = TelemetryWriter()
    release = held(writer)
    emit = writer.wrap(authority.application_service_audit_sink('application-audit'), stamp=True)
    before = time.time_ns()
    emit({'event_type': 'capability.invoke.completed', 'capability_id': 'vme.timeline', 'request_id': 'request-1',
          'operation_id': 'operation-1', 'principal_id': 'remote-client-1', 'transport': 'http', 'remote': True,
          'elapsed_ms': 12})
    after = time.time_ns()
    time.sleep(0.5)
    release.set()
    assert writer.stop(10) == 0
    event = authority.query(identities={'operation_id': 'operation-1'})['events'][0]
    assert before <= event['occurred_at_ns'] <= after


def test_the_audit_log_line_stays_on_the_callers_thread_and_the_store_row_is_queued():
    log, observations = Mock(), Mock()
    store = observations.application_service_audit_sink.return_value
    writer = TelemetryWriter()
    release = held(writer)
    _combined_application_service_audit_sink(log, observations, writer=writer)({
        'event_type': 'capability.invoke.completed', 'request_id': 'tool-1', 'capability_id': 'workspaces.write',
        'principal_id': 'capsule/rocko', 'operation_id': 'operation-1', 'transport': 'internal', 'remote': False,
        'elapsed_ms': 3})
    assert log.emit.call_count == 1 and store.call_count == 0
    release.set()
    assert writer.stop(10) == 0 and store.call_count == 1
    assert store.call_args.args[0]['request_id'] == 'tool-1' and store.call_args.args[0]['observed_at_ns'] > 0


def test_a_real_turn_on_a_real_server_does_not_wait_for_its_telemetry_row(tmp_path):
    writer = TelemetryWriter()
    release = threading.Event()
    rows = []
    seen = []
    with RunningServer(server([text_reply('Done here.')], seen, stream=True)) as running:
        adapter = OpenAICompatibleModelAdapter(_route(running), api_key='k')
        fabric = host(tmp_path, [('endpoint:hosted', adapter, {'usage_policy': 'free_tier'})])
        def slow(value):
            release.wait(30)
            rows.append(value)
        fabric.harness.runtime.model_observation_sink = writer.wrap(slow)
        fabric.chat(capsule_id='rocko', request_id='quick', prompt='Say done.')
    assert len(seen) == 1 and rows == []
    release.set()
    assert writer.stop(10) == 0
    assert len(rows) == 1 and rows[0]['request_id']


def test_a_busy_minute_reports_its_backlog_and_an_idle_one_stays_quiet():
    reports = []
    writer = TelemetryWriter(report=reports.append, report_seconds=0.2)
    release = held(writer)
    emit = writer.wrap(lambda value: None)
    emit({'row': 1})
    time.sleep(0.3)
    release.set()
    deadline = time.monotonic() + 5
    while not reports and time.monotonic() < deadline:
        time.sleep(0.05)
    assert reports and reports[0]['reason'] == 'minute' and reports[0]['pending'] == 1 and reports[0]['oldest_wait_ms'] >= 0
    deadline = time.monotonic() + 5
    while writer.pending() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.5)
    settled = len(reports)
    time.sleep(0.6)
    assert len(reports) == settled
    writer.stop(5)
    assert reports[-1]['reason'] == 'shutdown' and reports[-1]['written'] == 2 and reports[-1]['pending'] == 0


def test_stop_gives_up_after_its_timeout_and_says_what_is_left():
    reports = []
    writer = TelemetryWriter(report=reports.append)
    release = held(writer)
    writer.wrap(lambda value: None)({'row': 'left'})
    started = time.monotonic()
    assert writer.stop(0.3) == 2
    assert time.monotonic() - started < 2 and reports[-1] == {**reports[-1], 'reason': 'shutdown', 'pending': 2}
    release.set()
