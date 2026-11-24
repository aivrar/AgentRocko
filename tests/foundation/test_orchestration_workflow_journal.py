import pytest
import sqlite3
from types import SimpleNamespace

from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.harness_artifacts import ImmutableHarnessArtifact, ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import (
    HarnessEventSpec, HarnessEventStore, HarnessExecutionLeaseUnavailable,
)
from agent_rocko.orchestration_workflow_journal import MAX_WORKFLOW_EVENTS, WorkflowJournal


@pytest.fixture
def journals(tmp_path):
    session = SessionIdentity(
        schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id='agent_rocko',
        build_id='build-test', instance_id='instance-test', session_id='session-test')

    def fresh():
        return WorkflowJournal(HarnessEventStore(tmp_path / 'events'),
                               ImmutableHarnessArtifactStore(tmp_path / 'artifacts'),
                               session=session, workflow_id='workflow-test')
    return fresh


def create(journal, **changes):
    config = dict(workflow_id='workflow-test', owner_capsule_id='owner',
                  original_workloads=['work'], policy={'max_repair_rounds': 1},
                  authority_fingerprint='authority-test')
    config.update(changes)
    return journal.create(config, command_id='create', created_at_ns=10)


def test_create_restart_and_duplicates(journals):
    journal = journals()
    with pytest.raises(KeyError):
        journal.snapshot()
    original = create(journal)
    assert original['run_requests'] == []
    assert original['latest_run_request'] is None
    assert journals().snapshot() == original
    assert journal.create(original['config'], command_id='retry', created_at_ns=99) == original
    with pytest.raises(ValueError):
        journal.create(dict(original['config'], owner_capsule_id='changed'),
                       command_id='different', created_at_ns=20)
    assert len(journal.store.read_stream(journal.stream_id)) == 1


def test_round_restart_duplicates_and_bounds(journals):
    journal = journals()
    with pytest.raises(KeyError):
        journal.prepare_round(0, [], {}, created_at_ns=11)
    create(journal)
    with pytest.raises(ValueError):
        journal.prepare_round(1, [], {}, created_at_ns=11)
    saved = journal.prepare_round(0, ['work'], {'note': 'context'}, created_at_ns=11)
    journal = journals()
    assert journal.snapshot() == saved
    assert journal.prepare_round(0, ['work'], {'note': 'context'}, created_at_ns=99) == saved
    assert saved['rounds'][0]['operation_id'] == journal.operation_id + '-r0'
    for index, workloads, context in [(0, ['changed'], {'note': 'context'}),
                                      (0, ['work'], {}), (2, [], {}), (5, [], {})]:
        with pytest.raises(ValueError):
            journal.prepare_round(index, workloads, context, created_at_ns=12)
    journal.prepare_round(1, [], {}, created_at_ns=12)
    with pytest.raises(ValueError):
        journal.prepare_round(2, [], {}, created_at_ns=13)
    assert len(journal.store.read_stream(journal.stream_id)) == 3


def test_driver_lock_allows_control_and_cancel_wins(journals):
    journal = journals()
    create(journal)
    other = journals()
    with journal.execution_lease():
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            with other.execution_lease():
                pytest.fail('second driver acquired the lease')
        assert other.control('pause', command_id='pause')['desired_control'] == 'paused'
        with pytest.raises(ValueError):
            journal.prepare_round(0, [], {}, created_at_ns=11)
        other.control('resume', command_id='resume')
        journal.prepare_round(0, [], {}, created_at_ns=11)
        cancelled = other.control('cancel', command_id='cancel')
    with other.execution_lease():
        assert other.snapshot() == cancelled
    assert cancelled['status'] == 'cancelled'
    assert cancelled['reason'] == 'user_cancelled'
    assert journal.control('cancel', command_id='again') == cancelled
    assert journal.finish('accepted', 'done', command_id='finish') == cancelled
    with pytest.raises(ValueError):
        journal.control('resume', command_id='undo')
    with pytest.raises(ValueError):
        journal.prepare_round(1, [], {}, created_at_ns=12)


@pytest.mark.parametrize('status', ['accepted', 'blocked', 'cancelled'])
def test_terminal_idempotence(journals, status):
    journal = journals()
    create(journal)
    requested = journal.request_run('run', command_id='create', requested_at_ns=11)
    journal.control('pause', command_id='pause')
    final = journal.finish(status, 'explicit result', command_id='finish')
    assert final['run_requests'] == requested['run_requests']
    assert journals().request_run('later', command_id='later', requested_at_ns=99) == final
    assert journals().finish(status, 'explicit result', command_id='retry') == final
    with pytest.raises(ValueError):
        journal.finish(status, 'different', command_id='changed')
    with pytest.raises(ValueError):
        journal.control('resume', command_id='resume')


def test_event_limit_reserves_cancellation(journals):
    journal = journals()
    create(journal)
    saved = journal.prepare_round(0, ['work'], {}, created_at_ns=11)
    for index in range(MAX_WORKFLOW_EVENTS - 1 - saved['revision']):
        journal.control('pause' if index % 2 == 0 else 'resume',
                        command_id=f'control-{index}')
    full = journals().snapshot()
    assert full['revision'] == 255
    assert full['rounds'] == saved['rounds']
    with pytest.raises(ValueError, match='final slot reserved for cancellation'):
        journal.control('resume', command_id='overflow')
    with pytest.raises(ValueError, match='final slot reserved for cancellation'):
        journal.finish('accepted', 'done', command_id='finish')
    assert journals().snapshot() == full
    cancelled = journal.control('cancel', command_id='cancel')
    assert cancelled['revision'] == 256
    assert cancelled['status'] == 'cancelled'
    assert cancelled['reason'] == 'user_cancelled'
    assert cancelled['rounds'] == saved['rounds']
    assert journals().snapshot() == cancelled
    assert journal.request_run('late', command_id='late', requested_at_ns=99) == cancelled
    assert journal.finish('accepted', 'done', command_id='finish') == cancelled


def test_run_intent_restart_duplicates_and_limit(journals):
    journal = journals()
    with pytest.raises(KeyError):
        journal.request_run('run', command_id='create', requested_at_ns=11)
    create(journal)
    first = journal.request_run('run', command_id='create', requested_at_ns=11)
    assert first['run_requests'] == [{'run_id': 'run', 'requested_at_ns': 11}]
    assert first['latest_run_request'] == first['run_requests'][-1]
    assert first['status'] == 'ready' and first['rounds'] == []
    journal = journals()
    assert journal.snapshot() == first
    assert journal.request_run('run', command_id='retry', requested_at_ns=99) == first
    events = journal.store.read_stream(journal.stream_id)
    assert [event.event_type for event in events] == ['workflow.created', 'workflow.run_requested']
    assert events[-1].payload == first['latest_run_request']
    for index in range(1, 32):
        full = journal.request_run(f'run-{index}', command_id='create', requested_at_ns=12)
    assert len(full['run_requests']) == 32
    assert full['latest_run_request']['run_id'] == 'run-31'
    assert journal.request_run('run', command_id='retry', requested_at_ns=100) == full
    with pytest.raises(ValueError, match='run request limit'):
        journal.request_run('overflow', command_id='create', requested_at_ns=13)
    assert journals().snapshot() == full


def test_paused_run_request_rejected(journals):
    journal = journals()
    create(journal)
    journal.request_run('run', command_id='run', requested_at_ns=11)
    paused = journal.control('pause', command_id='pause')
    journal.request_run('run', command_id='request', requested_at_ns=12)
    with pytest.raises(ValueError, match='paused'):
        journal.request_run('new', command_id='request', requested_at_ns=12)
    assert journals().snapshot() == paused


@pytest.mark.parametrize('run_id,timestamp', [
    ('', 1), ('x' * 129, 1), ('é', 1), ('a\nb', 1), ('a b', 1),
    ('run', True), ('run', 0), ('run', 1.5),
])
def test_invalid_run_request(journals, run_id, timestamp):
    journal = journals()
    initial = create(journal)
    with pytest.raises(ValueError):
        journal.request_run(run_id, command_id='request', requested_at_ns=timestamp)
    assert journal.snapshot() == initial


@pytest.mark.parametrize('scenario', ['duplicate', 'paused', 'terminal', 'limit'])
def test_replay_rejects_illegal_run_requests(journals, scenario):
    journal = journals()
    create(journal)
    journal.request_run('run', command_id='request', requested_at_ns=11)
    if scenario == 'paused':
        journal.control('pause', command_id='pause')
    elif scenario == 'terminal':
        journal.finish('accepted', 'done', command_id='finish')
    elif scenario == 'limit':
        for index in range(31):
            journal.request_run(str(index), command_id='request', requested_at_ns=12)
    payload = {'run_id': 'run' if scenario == 'duplicate' else 'new', 'requested_at_ns': 13}
    journal.store.append_command(
        command_id='illegal-run', command=payload, stream_id=journal.stream_id,
        stream_kind='operation', session=journal.session,
        operation_id=journal.operation_id, correlation_id=journal.operation_id,
        events=(HarnessEventSpec('workflow.run_requested', payload),))
    with pytest.raises(ValueError):
        journals().snapshot()


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_artifact_tampering(journals, tmp_path):
    journal = journals()
    create(journal)
    event = journal.store.read_stream(journal.stream_id)[0]
    raw = journal.artifacts.read(ImmutableHarnessArtifact(**dict(event.payload['artifact'])))
    matches = [p for p in (tmp_path / 'artifacts').rglob('*')
               if p.is_file() and p.read_bytes() == raw]
    assert matches
    for path in matches:
        path.write_bytes(raw + b' ')
    with pytest.raises(Exception):
        journals().snapshot()


@pytest.mark.parametrize('kind,payload', [
    ('workflow.unknown', {}),
    ('workflow.finished', {'status': 'accepted', 'reason': ''}),
    ('workflow.control', {'desired_control': 'invalid'}),
    ('workflow.run_requested', {'run_id': 'run', 'requested_at_ns': True}),
    ('workflow.run_requested', {'run_id': 'é', 'requested_at_ns': 11}),
    ('workflow.run_requested', {'run_id': 'run', 'requested_at_ns': 11, 'extra': 0}),
])
def test_replay_rejects_invalid_events(journals, kind, payload):
    journal = journals()
    create(journal)
    journal.store.append_command(
        command_id='invalid-event', command={'kind': kind, 'payload': payload},
        stream_id=journal.stream_id, stream_kind='operation', session=journal.session,
        operation_id=journal.operation_id, correlation_id=journal.operation_id,
        events=(HarnessEventSpec(kind, payload),))
    with pytest.raises(ValueError):
        journals().snapshot()


@pytest.mark.parametrize('terminal', ['accepted', 'blocked', 'cancelled'])
def test_cancel_projection_matches_journal_without_loading_artifacts(journals, monkeypatch, terminal):
    journal = journals()
    with pytest.raises(KeyError):
        journal.cancellation_requested()
    def check():
        state = journal.snapshot()
        expected = state['desired_control'] == 'cancelled' or state['status'] in ('blocked', 'cancelled')
        with monkeypatch.context() as patch:
            patch.setattr(journal, '_load', lambda *_: pytest.fail('control poll loaded an artifact'))
            assert journal.cancellation_requested() is expected
    create(journal)
    check()
    journal.request_run('run-one', command_id='run', requested_at_ns=11)
    check()
    journal.control('pause', command_id='pause')
    check()
    journal.control('resume', command_id='resume')
    check()
    journal.prepare_round(0, ['work'], {'note': 'context'}, created_at_ns=12)
    check()
    if terminal == 'cancelled':
        journal.control('cancel', command_id='cancel')
    else:
        journal.finish(terminal, 'saved result', command_id='finish')
    check()


def _busy_read():
    error = sqlite3.OperationalError('database is locked')
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
    raise error


def test_verified_cancel_poll_tolerates_one_busy_read_and_observes_stop(journals, monkeypatch):
    from agent_rocko.orchestration_workflow import _Cancellation
    import agent_rocko.orchestration_workflow_journal as module
    journal = journals()
    create(journal)
    journal.store.busy_timeout_ms = 50  # Isolated fixture, no runtime timeout change.
    clock = [100.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    signal = _Cancellation(journal, None, 2**63-1)
    assert not signal.is_set()
    clock[0] += 1
    blocker = sqlite3.connect(journal.store.database_path, isolation_level=None)
    try:
        blocker.execute('BEGIN EXCLUSIVE')
        assert not signal.is_set()
        assert signal.control_poll.missing_since is None  # In WAL a held write never stops this read.
    finally:
        blocker.close()
    clock[0] += 1
    with monkeypatch.context() as patch:  # Recovery can still make a read busy.
        patch.setattr(journal, 'cancellation_requested', _busy_read)
        assert not signal.is_set()
        assert signal.control_poll.missing_since == clock[0]
    journal.control('cancel', command_id='after-lock')
    clock[0] += 1
    assert signal.is_set() and signal.reason == 'user_cancelled'
    assert signal.control_poll.missing_since is None


@pytest.mark.parametrize('code', [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED])
def test_control_poll_first_read_and_persistent_contention_fail_closed(monkeypatch, code):
    from agent_rocko.orchestration_workflow_journal import WorkflowControlPoll
    import agent_rocko.orchestration_workflow_journal as module
    clock = [100.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    failure = sqlite3.OperationalError('private storage error')
    failure.sqlite_errorcode = code
    state = [failure]
    calls = []
    def read():
        calls.append(clock[0])
        if isinstance(state[0], Exception):
            raise state[0]
        return state[0]
    journal = SimpleNamespace(cancellation_requested=read)
    poll = WorkflowControlPoll()
    with pytest.raises(sqlite3.OperationalError):
        poll.is_cancelled(journal)
    state[0] = False
    assert poll.is_cancelled(journal) is False
    clock[0] += 1
    state[0] = failure
    assert poll.is_cancelled(journal) is False
    count = len(calls)
    assert poll.is_cancelled(journal) is False and len(calls) == count
    clock[0] += 30
    with pytest.raises(sqlite3.OperationalError) as raised:
        poll.is_cancelled(journal)
    assert raised.value is failure


@pytest.mark.parametrize('code', [None, sqlite3.SQLITE_NOTADB, True])
def test_control_poll_never_hides_corruption_or_unclassified_errors(monkeypatch, code):
    from agent_rocko.orchestration_workflow_journal import WorkflowControlPoll
    import agent_rocko.orchestration_workflow_journal as module
    clock = [100.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    journal = SimpleNamespace(cancellation_requested=lambda: False)
    poll = WorkflowControlPoll()
    assert not poll.is_cancelled(journal)
    clock[0] += 1
    failure = sqlite3.OperationalError('private')
    if code is not None:
        failure.sqlite_errorcode = code
    journal.cancellation_requested = lambda: (_ for _ in ()).throw(failure)
    with pytest.raises(sqlite3.OperationalError) as raised:
        poll.is_cancelled(journal)
    assert raised.value is failure



def test_nested_parent_control_lock_is_bounded_and_has_exact_storage_site(journals, monkeypatch):
    from agent_rocko.orchestration_workflow import _Cancellation
    from agent_rocko.nested_workflow import NestedWorkflows
    from agent_rocko.mediated_model_tools import _storage_failure_site
    import agent_rocko.orchestration_workflow_journal as module
    journal = journals()
    create(journal)
    journal.store.busy_timeout_ms = 50
    clock = [100.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    nested = object.__new__(NestedWorkflows)
    nested.controller = SimpleNamespace(_journal=lambda _: journal)
    nested.clock = lambda: 100
    nested.deadline = lambda *args, **kwargs: 2**63-1
    parent_signal = nested.cancellation({'completion_delivery': {'parent': {'workflow_id':'workflow-test'}}}, None)
    outer = _Cancellation(SimpleNamespace(cancellation_requested=lambda: False), parent_signal, 2**63-1)
    assert not outer.is_set()
    clock[0] += 1
    with monkeypatch.context() as patch:
        patch.setattr(journal, 'cancellation_requested', _busy_read)
        assert not outer.is_set()
        clock[0] += 31
        with pytest.raises(sqlite3.OperationalError) as raised:
            outer.is_set()
    assert _storage_failure_site(raised.value) == 'parent_workflow_control_poll'
    journal.control('cancel', command_id='parent-after-lock')
    clock[0] += 1
    assert outer.is_set() and parent_signal.reason == 'user_cancelled'
