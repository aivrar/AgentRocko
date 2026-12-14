"""Bounded workflow metadata persisted through the existing H1 stores."""

import hashlib
import json
import sqlite3
import time
from collections.abc import Mapping

from .harness_artifacts import ImmutableHarnessArtifact
from .harness_event_store import HarnessEventSpec, HarnessExecutionLeaseUnavailable, operation_stream_id

MAX_WORKFLOW_EVENTS = 256
MAX_WORKFLOW_CONFIG_BYTES = 256 * 1024  # A workflow's saved config (Source330a R5 reads it too).
# Source305 (item 4, auditor 110500): a policy whose max_repair_rounds is None (the default) has no fixed round cap;
# repairs go on while each round makes progress. MAX_ROUND_INDEX is only a storage guard: each round is one event of
# MAX_WORKFLOW_EVENTS. Explicit caps 0-4 stay valid, so journals written before this replay unchanged.
MAX_ROUND_INDEX = 16


RESTART_RERUN_CODE = 'cli_job_interrupted'  # cli_job_fabric.INTERRUPTED: AR's restart ended the step's own-tools job.


def restart_rerun_limit():
    """Source323a (A6): how many reruns after AR's restart one step gets that count as no round. The number is the
    restart-repeat guard's own (Source319a), read from it."""
    from .orchestration_workflow import _REPEATED_WAITING_STOP
    return _REPEATED_WAITING_STOP


def free_restart_rounds(rounds):
    """Source323a (A6): (how many of `rounds` count as no round, how often each step was rerun after a restart).
    A round counts as no round when every decision of its recovery reruns, on the same route, a step that ended only
    because AR restarted, and each is among that step's first such reruns (restart_rerun_limit). Read from the
    rounds' own saved receipts, so every replay counts the same."""
    most, seen, free = restart_rerun_limit(), {}, 0
    for entry in rounds:
        recovery = entry.get('recovery') if isinstance(entry, dict) else None
        decisions = recovery.get('decisions') if isinstance(recovery, dict) else None
        decisions = decisions if isinstance(decisions, list) else []
        all_free = bool(decisions)
        for row in decisions:
            step = row.get('workload_id') if isinstance(row, dict) else None
            if (isinstance(step, str) and row.get('code') == RESTART_RERUN_CODE and row.get('action') == 'retry'
                    and 'to_route_ref' not in row):
                seen[step] = seen.get(step, 0) + 1
                all_free = all_free and seen[step] <= most
            else:
                all_free = False
        free += all_free
    return free, seen


def round_limit(policy, rounds=()):
    """The last round index a workflow policy allows: its explicit cap, else the storage guard.
    Source323a (A6): a rerun after AR's restart counts as no round, so each such round in `rounds` moves an explicit
    cap by one (free_restart_rounds), never past the storage guard."""
    cap = policy['max_repair_rounds']
    return MAX_ROUND_INDEX if cap is None else min(MAX_ROUND_INDEX, cap + free_restart_rounds(rounds)[0])

MAX_RUN_REQUESTS = 32
# Source310b: a pause, resume or Stop that meets a journal write in flight waits these seconds between tries (about
# 2.5 s in all) and then goes through; still refused after them, the caller gets the error as before.
CONTROL_WAITS = (.05, .1, .2, .4, .8, 1)
MAX_SLEEP_CREDITS = 32  # Source311a: a workflow's events are bounded; so are the sleeps it can be credited.
# Source317a: for the same reason, how often a running job may move its workflow's limit. Each move is one job-watch
# period (an hour), so 32 is past the 24 hours a request can last.
MAX_JOB_EXTENSIONS = 32


def validate_start_time(value):
    if value is not None:
        _require(type(value) is int and 1 <= value <= 253402300799999,
                 'not_before_at_ms must be an integer epoch millisecond timestamp')


def waiting_for_start(state, now_ns):
    request = state['latest_run_request'] or {}
    start = request.get('not_before_at_ms')
    return (state['status'] == 'ready' and not state['rounds']
            and start is not None and now_ns < start * 1_000_000)


def validate_message_trigger(value):
    if value is not None:
        _require(isinstance(value, Mapping) and set(value) == {'message_id', 'sender_capsule_id'},
                 'wait_for_message needs exact message_id and sender_capsule_id')
        for name in ('message_id', 'sender_capsule_id'):
            _run_id(value[name])


def waiting_for_message(state):
    return (state['status'] == 'ready' and not state['rounds']
            and (state['latest_run_request'] or {}).get('wait_for_message') is not None
            and 'message_trigger' not in state)


def validate_trigger_receipt(state, receipt):
    _require(type(receipt) is dict, 'invalid trigger receipt')
    _require(set(receipt) == {'message_id', 'sender_capsule_id', 'recipient_capsule_id',
                             'message_sha256', 'observed_at_ns'}, 'invalid trigger receipt')
    _require({k: receipt[k] for k in ('message_id', 'sender_capsule_id')}
             == state['latest_run_request']['wait_for_message']
             and receipt['recipient_capsule_id'] == state['config']['owner_capsule_id'],
             'message trigger identity differs')
    digest = receipt['message_sha256']
    _require(type(digest) is str and len(digest) == 64
             and all(c in '0123456789abcdef' for c in digest), 'invalid message digest')
    _time(receipt['observed_at_ns'])


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False).encode('utf-8')


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_catch_all(value):
    """Source307b: a round's frozen catch-all growth (see orchestration_workflow.catch_all_of)."""
    _require(isinstance(value, dict) and set(value) == {'version', 'allowances', 'extension_s', 'lease_s'}
             and type(value['version']) is int and value['version'] == 1 and isinstance(value['allowances'], dict)
             and len(value['allowances']) <= 64
             and all(isinstance(key, str) and type(seconds) is int and 1 <= seconds <= 7 * 24 * 3600
                     for key, seconds in value['allowances'].items())
             and type(value['extension_s']) is int and 0 <= value['extension_s'] <= 7 * 24 * 3600
             and type(value['lease_s']) is int and 1 <= value['lease_s'] <= 7 * 24 * 3600,
             'invalid round catch-all')
    return value


def _time(value):
    _require(type(value) is int and value > 0, 'invalid creation time')


def _run_id(value):
    _require(isinstance(value, str) and 0 < len(value) <= 128
             and all(33 <= ord(c) <= 126 for c in value), 'invalid run ID')


class WorkflowControlPoll:
    """Bounded observation only; never execution, approval or completion authority.

    An initial unreadable state fails closed. After a verified observation,
    transient BUSY/LOCKED misses may span at most 30 seconds, plus one existing
    store busy wait. Caller signals and deadlines remain checked by the owner.
    """
    def __init__(self):
        self.next_read = 0.0
        self.observed = False
        self.missing_since = None

    def read_now(self, journal):
        """Source339a F5: whether a Cancel is in the journal, read at once, for a look that must not miss one (the
        looks before an own-tools job's copy and before its capture). No pace and no pass while busy: a read that
        can't be made raises and changes nothing here. A read made is the poll's latest observation, so its quarter
        second pace runs from it and the next ordinary look does not read the same rows again at once."""
        cancelled = journal.cancellation_requested()
        self.observed = True
        self.missing_since = None
        self.next_read = time.monotonic() + 0.25
        return cancelled

    def is_cancelled(self, journal):
        now = time.monotonic()
        if now < self.next_read:
            return False
        try:
            cancelled = journal.cancellation_requested()
        except sqlite3.OperationalError as error:
            code = getattr(error, 'sqlite_errorcode', None)
            if (not self.observed or type(code) is not int
                    or code & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)):
                raise
            if self.missing_since is None:
                self.missing_since = now
            if time.monotonic() - self.missing_since >= 30.0:
                raise
            # A busy read may have outlasted the interval. Do not immediately
            # poll it again from the native process's 10 ms monitoring loop.
            self.next_read = time.monotonic() + 0.25
            return False
        self.observed = True
        self.missing_since = None
        self.next_read = time.monotonic() + 0.25
        return cancelled


class WorkflowJournal:
    def __init__(self, store, artifacts, *, session, workflow_id):
        _require(isinstance(workflow_id, str) and bool(workflow_id)
                 and len(workflow_id.encode('utf-8')) <= 128
                 and all(ord(c) >= 32 and ord(c) != 127 for c in workflow_id),
                 'invalid workflow ID')
        self.store, self.artifacts, self.session = store, artifacts, session
        self.workflow_id = workflow_id
        self.operation_id = 'workflow-' + _hash(workflow_id.encode('utf-8'))[:32]
        self.stream_id = operation_stream_id(session, self.operation_id)

    def execution_lease(self):
        key = _hash((self.workflow_id + self.stream_id).encode('utf-8'))
        return self.store.acquire_execution_lease('workflow-driver-' + key)

    def _mutation(self):
        return self.store.acquire_execution_lease(self.stream_id)

    def _config(self, config):
        _require(isinstance(config, dict)
                 and config.get('workflow_id') == self.workflow_id,
                 'config identity mismatch')
        if 'context_version' in config:
            _require(type(config['context_version']) is int and config['context_version'] in (5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20),
                     'unsupported workflow context version')
        policy = config.get('policy')
        _require(isinstance(policy, dict) and 'max_repair_rounds' in policy, 'invalid max_repair_rounds')
        maximum = policy['max_repair_rounds']  # Source305: None means no fixed cap.
        _require(maximum is None or type(maximum) is int and 0 <= maximum <= 4,
                 'invalid max_repair_rounds')

    def _artifact(self, value, limit):
        raw = _json(value)
        _require(len(raw) <= limit, 'artifact too large')
        ref = self.artifacts.put_bytes(raw, media_type='application/json')
        return {'artifact': ref.as_dict(), 'fingerprint': _hash(raw)}

    def _load(self, payload, limit):
        _require(isinstance(payload['artifact'], dict), 'invalid artifact reference')
        raw = self.artifacts.read(ImmutableHarnessArtifact(**dict(payload['artifact'])))
        _require(len(raw) <= limit and _hash(raw) == payload['fingerprint'],
                 'artifact fingerprint or size mismatch')
        value = json.loads(raw)
        _require(_json(value) == raw, 'artifact is not canonical JSON')
        return value

    def _append(self, kind, payload, command_id):
        _require(isinstance(command_id, str) and bool(command_id), 'invalid command ID')
        cancelling = kind == 'workflow.control' and payload == {'desired_control': 'cancelled'}
        limit = MAX_WORKFLOW_EVENTS if cancelling else MAX_WORKFLOW_EVENTS - 1
        # Wave 19.5: the head's sequence is the event count (read_stream() fails closed unless they match), so
        # one descriptor lookup replaces re-reading and re-verifying the whole stream from sequence 0.
        head = self.store.read_stream_head(self.stream_id)
        _require((0 if head is None else head[0]) < limit,
                 'workflow event limit exceeded' if cancelling else
                 'workflow normal event limit exceeded; final slot reserved for cancellation')
        bounded_id = self.operation_id + '-' + _hash(command_id.encode('utf-8'))
        if kind == 'workflow.run_requested':
            bounded_id = self.operation_id + '-run-' + _hash(payload['run_id'].encode('ascii'))
        self.store.append_command(
            command_id=bounded_id, command={'event_type': kind, 'payload': payload},
            stream_id=self.stream_id, stream_kind='operation', session=self.session,
            operation_id=self.operation_id, correlation_id=self.operation_id,
            events=(HarnessEventSpec(kind, payload),))

    def _read(self):
        return self._project(self.store.read_stream(self.stream_id))

    def _project(self, events):
        """Project one complete workflow stream already verified by H1."""
        _require(len(events) <= MAX_WORKFLOW_EVENTS, 'workflow event limit exceeded')
        if not events:
            return None
        state = None
        for event in events:
            kind, payload = event.event_type, event.payload
            _require(isinstance(payload, dict), 'invalid workflow payload')
            if kind == 'workflow.created':
                _require(state is None and set(payload) == {
                    'artifact', 'fingerprint', 'created_at_ns'}, 'invalid create event')
                config = self._load(payload, MAX_WORKFLOW_CONFIG_BYTES)
                self._config(config)
                _time(payload['created_at_ns'])
                state = dict(workflow_id=self.workflow_id, operation_id=self.operation_id,
                             config=config, created_at_ns=payload['created_at_ns'],
                             rounds=[], desired_control='active', status='ready',
                             reason=None, revision=0, run_requests=[], latest_run_request=None,
                             paused_ns=0, paused_since_ns=None)
            else:
                _require(state is not None and state['status'] == 'ready',
                         'event before creation or after termination')
                if kind == 'workflow.round_prepared':
                    _require(set(payload) == {'artifact', 'fingerprint'}
                             and state['desired_control'] == 'active',
                             'invalid round event')
                    round_data = self._load(payload, 512 * 1024)
                    _require(isinstance(round_data, dict) and set(round_data) - {'recovery', 'catch_all'} == {
                        'round_index', 'operation_id', 'workloads', 'context',
                        'created_at_ns'}, 'invalid round artifact')
                    if 'catch_all' in round_data:
                        validate_catch_all(round_data['catch_all'])
                    if 'recovery' in round_data:
                        from .workflow_failure_recovery import validate_receipt
                        validate_receipt(round_data['recovery'])
                        _require(state['rounds'] and round_data['recovery']['source_operation_id'] == state['rounds'][-1]['operation_id'],
                                 'recovery source differs from preceding round')
                    index = round_data['round_index']
                    _require(type(index) is int and index == len(state['rounds'])
                             and 0 <= index <= round_limit(state['config']['policy'],
                                                           [*state['rounds'], round_data])
                             and round_data['operation_id'] == self.operation_id + '-r' + str(index),
                             'invalid round identity or order')
                    _time(round_data['created_at_ns'])
                    state['rounds'].append(round_data)
                elif kind == 'workflow.run_requested':
                    _require({'run_id', 'requested_at_ns'} <= set(payload)
                             <= {'run_id', 'requested_at_ns', 'not_before_at_ms', 'wait_for_message'}
                             and state['desired_control'] == 'active',
                             'invalid run request event')
                    _run_id(payload['run_id'])
                    _time(payload['requested_at_ns'])
                    if 'not_before_at_ms' in payload:
                        _require(payload['not_before_at_ms'] is not None,
                                 'scheduled run needs a start time')
                        validate_start_time(payload['not_before_at_ms'])
                        _require(not state['rounds'], 'cannot schedule an already started workflow')
                    if 'wait_for_message' in payload:
                        _require(payload['wait_for_message'] is not None and not state['rounds'],
                                 'message trigger requires unstarted work and a named message')
                        validate_message_trigger(payload['wait_for_message'])
                    if state['run_requests']:
                        _require(payload.get('not_before_at_ms') ==
                                 state['run_requests'][0].get('not_before_at_ms'),
                                 'workflow start time changed')
                        _require(payload.get('wait_for_message') == state['run_requests'][0].get('wait_for_message'),
                                 'workflow message trigger changed')
                    _require(len(state['run_requests']) < MAX_RUN_REQUESTS,
                             'workflow run request limit exceeded')
                    _require(all(item['run_id'] != payload['run_id']
                                 for item in state['run_requests']), 'duplicate run request')
                    state['run_requests'].append(dict(payload))
                    state['latest_run_request'] = dict(payload)
                elif kind == 'workflow.message_observed':
                    _require(waiting_for_message(state) and state['desired_control'] == 'active',
                             'message observed outside its waiting workflow')
                    validate_trigger_receipt(state, payload)
                    state['message_trigger'] = dict(payload)
                elif kind == 'workflow.inbox_selected':
                    from .workflow_inbox import validate_selection
                    _require(state['run_requests'] and state['desired_control'] == 'active',
                             'inbox input selected outside an active run')
                    selected = validate_selection(state, self._load(payload, 64 * 1024))
                    state.setdefault('inbox_inputs', []).append(selected)
                elif kind == 'workflow.control':
                    _require(set(payload) == {'desired_control'}
                             and payload['desired_control'] in ('active', 'paused', 'cancelled')
                             and payload['desired_control'] != state['desired_control'],
                             'invalid control event')
                    # Source307b: time spent paused doesn't count against the workflow's limit.
                    at = event.occurred_at_ns
                    if payload['desired_control'] == 'paused':
                        state['paused_since_ns'] = at
                    elif state['paused_since_ns'] is not None:
                        state['paused_ns'] += max(0, at - state['paused_since_ns'])
                        state['paused_since_ns'] = None
                    state['desired_control'] = payload['desired_control']
                    if state['desired_control'] == 'cancelled':
                        state.update(status='cancelled', reason='user_cancelled')
                elif kind == 'workflow.slept':
                    # Source311a (road line 2): time the machine slept counts as paused time (307b), so it is not
                    # charged to the workflow's limit.
                    _require(set(payload) == {'slept_ns', 'woke_at_ns'} and type(payload['slept_ns']) is int
                             and payload['slept_ns'] > 0 and type(payload['woke_at_ns']) is int
                             and state['status'] == 'ready', 'invalid sleep credit')
                    state['paused_ns'] += payload['slept_ns']
                    state['sleeps'] = state.get('sleeps', 0) + 1
                elif kind == 'workflow.job_extended':
                    # Source317a: a running job its watch vouched for moved the workflow's limit (catch_all_of) from
                    # the end it had. That end names the move: a move is recorded once.
                    _require(set(payload) == {'extension_s', 'from_end_ns'} and type(payload['extension_s']) is int
                             and 0 < payload['extension_s'] <= 4 * 3600 and type(payload['from_end_ns']) is int
                             and payload['from_end_ns'] > state.get('job_moved_from_ns', 0)
                             and state.get('job_extensions', 0) < MAX_JOB_EXTENSIONS, 'invalid job extension')
                    state['job_extension_s'] = state.get('job_extension_s', 0) + payload['extension_s']
                    state['job_extensions'] = state.get('job_extensions', 0) + 1
                    state['job_moved_from_ns'] = payload['from_end_ns']
                elif kind == 'workflow.finished':
                    _require(set(payload) == {'status', 'reason'}, 'invalid finish event')
                    if state['paused_since_ns'] is not None:  # Source307b: a finish closes an open pause.
                        state['paused_ns'] += max(0, event.occurred_at_ns - state['paused_since_ns'])
                        state['paused_since_ns'] = None
                    self._result(payload['status'], payload['reason'])
                    state.update(payload)
                else:
                    raise ValueError('unknown workflow event type')
            state['revision'] += 1
        return state

    def snapshot(self):
        state = self._read()
        if state is None:
            raise KeyError(self.workflow_id)
        return state

    def cancellation_requested(self):
        """Observe only cancel/blocked terminal hints from two verified pages.

        Cancel and finish are terminal under journal mutation rules, so their
        events stay at the tail. This intentionally does not reconstruct pause
        state or confer execution authority; those still require snapshot().
        No config or round artifact is loaded by a process-monitoring tick.
        """
        page = self.store.read_stream_page(self.stream_id, limit=1)
        if not page.events:
            raise KeyError(self.workflow_id)
        first = page.events[0]
        _require(first.sequence == 1 and first.event_type == 'workflow.created'
                 and first.operation_id == self.operation_id,
                 'workflow creation identity mismatch')
        _require(page.stream_sequence <= MAX_WORKFLOW_EVENTS, 'workflow event limit exceeded')
        last = first
        if page.stream_sequence > 1:
            tail = self.store.read_stream_page(
                self.stream_id, after_sequence=page.stream_sequence - 1, limit=1)
            _require(len(tail.events) == 1 and tail.events[0].operation_id == self.operation_id,
                     'workflow tail is missing or mismatched')
            last = tail.events[0]
        if last.event_type == 'workflow.control':
            _require(set(last.payload) == {'desired_control'}
                     and last.payload['desired_control'] in ('active', 'paused', 'cancelled'),
                     'invalid control event')
            return last.payload['desired_control'] == 'cancelled'
        if last.event_type == 'workflow.finished':
            _require(set(last.payload) == {'status', 'reason'}, 'invalid finish event')
            self._result(last.payload['status'], last.payload['reason'])
            return last.payload['status'] in ('cancelled', 'blocked')
        _require(last.event_type in ('workflow.created', 'workflow.round_prepared',
                 'workflow.run_requested', 'workflow.message_observed', 'workflow.inbox_selected',
                 'workflow.slept', 'workflow.job_extended'),
                 'unknown workflow event type')
        return False

    def activity_identity(self):
        """Read immutable ownership and a terminal hint, without round artifacts.

        This is an observation for live UI feedback, never execution/approval
        authority. Both pages and the creation artifact retain H1 verification.
        """
        page = self.store.read_stream_page(self.stream_id, limit=1)
        _require(len(page.events) == 1, 'workflow creation is missing')
        first = page.events[0]
        _require(first.sequence == 1 and first.event_type == 'workflow.created'
                 and first.operation_id == self.operation_id,
                 'workflow creation identity mismatch')
        config = self._load(first.payload, MAX_WORKFLOW_CONFIG_BYTES)
        self._config(config)
        owner = config.get('owner_capsule_id')
        _require(isinstance(owner, str) and 0 < len(owner) <= 256,
                 'workflow owner is invalid')
        terminal = None
        if page.stream_sequence > 1:
            tail = self.store.read_stream_page(
                self.stream_id, after_sequence=page.stream_sequence - 1, limit=1)
            _require(len(tail.events) == 1, 'workflow tail is missing')
            last = tail.events[0]
            if last.event_type == 'workflow.finished':
                _require(set(last.payload) == {'status', 'reason'}, 'invalid finish event')
                self._result(last.payload['status'], last.payload['reason'])
                terminal = last.payload['status']
            elif last.event_type == 'workflow.control' and last.payload == {'desired_control': 'cancelled'}:
                terminal = 'cancelled'
        return {'owner_capsule_id': owner, 'terminal_status': terminal}

    def create(self, config, *, command_id, created_at_ns):
        _time(created_at_ns)
        raw = _json(config)
        _require(len(raw) <= MAX_WORKFLOW_CONFIG_BYTES, 'artifact too large')
        config = json.loads(raw)
        self._config(config)
        with self._mutation():
            state = self._read()
            if state is not None:
                _require(_json(state['config']) == raw, 'workflow config changed')
                return state
            payload = self._artifact(config, MAX_WORKFLOW_CONFIG_BYTES)
            payload['created_at_ns'] = created_at_ns
            self._append('workflow.created', payload, command_id)
            created = self.snapshot()
        # Source338a (L5): the link row is written once the journal's lock is released.
        self._linked('workflow', {'operation_id': self.operation_id})
        return created

    def _linked(self, link, child, parent=None):
        """Source338a (B10): a new workflow or round leaves one row in AR's operation log tying its name to its
        event-store operation (and a round to its workflow's), so a search joins the log, the journal and the round
        operations. Written after the append, outside the journal's lock (L5); it can't fail the journal."""
        try:
            from .model_call_watch import app_log
            from .operation_debug_log import link_ids
            link_ids(app_log(), link=link, component='orchestration.workflow-journal',
                     ids={'workflow_id': self.workflow_id, 'operation_id': child['operation_id']},
                     parent=parent, child=child)
        except Exception:
            pass

    def prepare_round(self, index, workloads, context, *, created_at_ns, recovery=None, catch_all=None):
        _require(type(index) is int and 0 <= index <= MAX_ROUND_INDEX, 'invalid round index')
        _time(created_at_ns)
        with self._mutation():
            state = self.snapshot()
            _require(state['status'] == 'ready' and state['desired_control'] == 'active',
                     'workflow is paused or terminal')
            # Source323a (A6): with the round being prepared, when it is a new one: its own receipt says
            # whether it counts.
            _require(index <= round_limit(state['config']['policy'], state['rounds'] if recovery is None
                                          or index < len(state['rounds']) else [*state['rounds'],
                                                                                {'recovery': recovery}]),
                     'round exceeds policy')
            if index < len(state['rounds']):
                saved = state['rounds'][index]
                _require(_json([saved['workloads'], saved['context']]) ==
                         _json([workloads, context]) and saved.get('recovery') == recovery, 'round content changed')
                return state
            _require(index == len(state['rounds']), 'round gap')
            round_data = dict(round_index=index, operation_id=self.operation_id + '-r' + str(index),
                              workloads=workloads, context=context, created_at_ns=created_at_ns)
            if catch_all is not None:
                round_data['catch_all'] = validate_catch_all(catch_all)
            if recovery is not None:
                from .workflow_failure_recovery import validate_receipt
                round_data['recovery'] = validate_receipt(recovery)
                _require(state['rounds'] and recovery['source_operation_id'] == state['rounds'][-1]['operation_id'],
                         'recovery source differs from preceding round')
            self._append('workflow.round_prepared', self._artifact(round_data, 512 * 1024),
                         'prepare-round-' + str(index))
            prepared = self.snapshot()
        # Source338a (L5): the link row is written once the journal's lock is released.
        self._linked('workflow_round', {'operation_id': round_data['operation_id'], 'round_index': index,
                                        **({'source_operation_id': recovery['source_operation_id']}
                                           if recovery is not None else {})},
                     parent={'operation_id': self.operation_id})
        return prepared

    def select_inbox(self, selected):
        from .workflow_inbox import validate_selection
        with self._mutation():
            state = self.snapshot()
            _require(state['status'] == 'ready' and state['desired_control'] == 'active'
                     and state['run_requests'], 'inbox series is not running')
            selected = validate_selection(state, selected)
            self._append('workflow.inbox_selected', self._artifact(selected, 64 * 1024),
                         'inbox-input-' + str(selected['index']))
            return self.snapshot()

    def request_run(self, run_id, *, command_id, requested_at_ns, not_before_at_ms=None, wait_for_message=None):
        """Persist explicit execution intent; starting a runner is the caller's job."""
        _run_id(run_id)
        _time(requested_at_ns)
        validate_start_time(not_before_at_ms)
        validate_message_trigger(wait_for_message)
        _require(isinstance(command_id, str) and bool(command_id), 'invalid command ID')
        with self._mutation():
            state = self.snapshot()
            previous = next((item for item in state['run_requests'] if item['run_id'] == run_id), None)
            if previous is not None:
                _require(previous.get('not_before_at_ms') == not_before_at_ms,
                         'run ID reused with a different start time')
                _require(previous.get('wait_for_message') == wait_for_message,
                         'run ID reused with a different message trigger')
                return state
            if state['run_requests']:
                _require(state['run_requests'][0].get('not_before_at_ms') == not_before_at_ms,
                         'workflow start time is fixed; cancel and create a new workflow to change it')
                _require(state['run_requests'][0].get('wait_for_message') == wait_for_message,
                         'workflow message trigger is fixed; cancel and create a new workflow to change it')
            if state['status'] != 'ready':
                return state
            _require(state['desired_control'] == 'active', 'workflow is paused')
            if not_before_at_ms is not None or wait_for_message is not None:
                _require(not state['rounds'], 'cannot schedule an already started workflow')
            _require(len(state['run_requests']) < MAX_RUN_REQUESTS,
                     'workflow run request limit exceeded')
            self._append('workflow.run_requested',
                         {'run_id': run_id, 'requested_at_ns': requested_at_ns,
                          **({'not_before_at_ms': not_before_at_ms}
                             if not_before_at_ms is not None else {}),
                          **({'wait_for_message': dict(wait_for_message)}
                             if wait_for_message is not None else {})}, command_id)
            return self.snapshot()

    def observe_message(self, receipt):
        """Bind one host-observed signal; it supplies no work or model authority."""
        with self._mutation():
            state = self.snapshot()
            if not waiting_for_message(state) or state['desired_control'] != 'active':
                return state
            validate_trigger_receipt(state, receipt)
            self._append('workflow.message_observed', receipt, 'message-trigger')
            return self.snapshot()

    def _mutation_soon(self):
        """Source310b: the write lease, tried again for about 2.5 seconds when another write is in flight; still
        refused after that, the error as before."""
        for wait in (*CONTROL_WAITS, None):
            try:
                return self._mutation()
            except HarnessExecutionLeaseUnavailable:
                if wait is None:
                    raise
                time.sleep(wait)

    def credit_sleep(self, slept_ns, *, woke_at_ns):
        """Source311a: add time the machine slept to an unfinished workflow's paused time. The same wake credits
        once. Returns the workflow as it stands."""
        _require(type(slept_ns) is int and slept_ns > 0 and type(woke_at_ns) is int, 'invalid sleep credit')
        with self._mutation_soon():
            state = self.snapshot()
            # An open pause already covers this time: its resume adds the whole interval.
            if (state['status'] != 'ready' or state['paused_since_ns'] is not None
                    or state.get('sleeps', 0) >= MAX_SLEEP_CREDITS):
                return state
            self._append('workflow.slept', {'slept_ns': slept_ns, 'woke_at_ns': woke_at_ns},
                         f'slept-{woke_at_ns}')
            return self.snapshot()

    def extend_for_job(self, seconds, *, from_end_ns, end_of):
        """Source317a: move this workflow's limit, which ends at `from_end_ns`, by `seconds` (one job-watch period)
        for a running job its watch vouches for. `end_of(state)` gives a workflow's end. Returns the workflow as it
        stands afterwards; the move is in the record when its 'job_moved_from_ns' is `from_end_ns`.

        Nothing is written, and nothing is raised, when the limit then stands: the workflow has finished; its end is
        not `from_end_ns` (another workflow's limit is the near one, or this move is already recorded, so a try
        repeated after a failed read writes nothing twice); the move would not move the end (a campaign's end); it
        has had MAX_JOB_EXTENSIONS; or the record has no slot to spare. Slots are kept for every round the policy
        still allows, the finish, and the last one (a cancel's, as _append keeps it)."""
        _require(type(seconds) is int and 0 < seconds <= 4 * 3600 and type(from_end_ns) is int and from_end_ns > 0,
                 'invalid job extension')
        with self._mutation_soon():
            state = self.snapshot()
            # Source323a (A6): the limit the rounds are checked against, free reruns included.
            kept = round_limit(state['config']['policy'], state['rounds']) + 1 - len(state['rounds']) + 2
            moved = {**state, 'job_extension_s': state.get('job_extension_s', 0) + seconds}
            if (state['status'] != 'ready' or state.get('job_extensions', 0) >= MAX_JOB_EXTENSIONS
                    or state['revision'] + kept >= MAX_WORKFLOW_EVENTS
                    or end_of(state) != from_end_ns or not end_of(moved) > from_end_ns):
                return state
            self._append('workflow.job_extended', {'extension_s': seconds, 'from_end_ns': from_end_ns},
                         f'job-extended-{from_end_ns}')
            return self.snapshot()

    def control(self, action, *, command_id):
        _require(isinstance(action, str) and action in ('pause', 'resume', 'cancel'),
                 'invalid control action')
        desired = {'pause': 'paused', 'resume': 'active', 'cancel': 'cancelled'}[action]
        with self._mutation_soon():
            state = self.snapshot()
            if state['status'] == 'cancelled' and action == 'cancel':
                return state
            _require(state['status'] == 'ready', 'workflow is terminal')
            if state['desired_control'] == desired:
                return state
            self._append('workflow.control', {'desired_control': desired}, command_id)
            return self.snapshot()

    @staticmethod
    def _result(status, reason):
        _require(isinstance(status, str) and status in ('accepted', 'blocked', 'cancelled'),
                 'invalid terminal status')
        _require(isinstance(reason, str) and bool(reason.strip())
                 and len(reason.encode('utf-8')) <= 512, 'invalid terminal reason')

    def finish(self, status, reason, *, command_id):
        self._result(status, reason)
        with self._mutation_soon():
            state = self.snapshot()
            if state['desired_control'] == 'cancelled':
                return state
            if state['status'] != 'ready':
                _require((state['status'], state['reason']) == (status, reason),
                         'terminal result changed')
                return state
            self._append('workflow.finished', {'status': status, 'reason': reason}, command_id)
            return self.snapshot()
