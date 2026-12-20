"""Source309b (auditor item 1 part B): follow-up work the person starts with one press.

With "Rocko may start follow-up work by itself" switched off, a start_change or create_workflow from a result turn
makes nothing. The host saves the call as a suggestion, the chat shows it as a card, and one press sends an ordinary
message from the person. Only the turn that answers that press can start the saved call, through the same checks as
any typed call under that message.

Records live beside the request's limits, in their own streams, never in the chat's event stream (whose events
become model context): one stream per suggestion, and one per result turn listing its suggestions.

A press is one record. Its request id names the suggestion and the attempt, so the turn that answers it is found from
the id alone, and a crash can't leave half a press. A start is recorded as intended before the saved call runs, so a
crash between the run and its record is reconciled on the next press instead of starting the work twice.
"""
import json
import re
import threading
from collections.abc import Mapping
from contextlib import contextmanager

from .harness_event_store import HarnessExecutionLeaseUnavailable
from .workflow_delivery_journal import _hash, _id

SUGGESTED = 'chat.follow_up.suggested'
PRESSED = 'chat.follow_up.pressed'
STARTING = 'chat.follow_up.starting'
STARTED = 'chat.follow_up.started'
FAILED = 'chat.follow_up.failed'
START_SUGGESTED_TOOL_ID = 'application.orchestrators.start_suggested'
START_CHANGE = 'application.orchestrators.start_change'
CREATE_WORKFLOW = 'application.orchestrators.create_workflow'
MAX_PER_TURN = 4  # Open cards one result turn may add, so a switched-off lead can't flood the chat.
SUGGESTED_NEXT = ('Suggested; the person decides. Nothing was started. The chat now shows a card with your reason and '
                  'a Start it button. Tell the person in a sentence what you suggested and why, and go on with '
                  'anything else this result needs.')
_TOO_MANY = (f'This result turn already suggested {MAX_PER_TURN} follow-ups, the most one turn may add. Nothing was '
             'saved. Tell the person about the rest in your reply.')


_PRESS_ID = re.compile(r'follow-up-([0-9a-f]{40})-([1-9][0-9]{0,5})')


class SuggestionRefused(PermissionError):
    """A press or a start that can't go ahead; `state` is what the card shows."""

    def __init__(self, message, state='failed'):
        super().__init__(message)
        self.state = state


def _plain(value):
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def summary(tool_id, arguments):
    """One plain line saying what would start, written by the host from the saved call."""
    if tool_id == START_CHANGE:
        files = list(arguments.get('editable_paths') or ())
        steps = ['edit'] + (['test'] if arguments.get('test_command') else [])
        reviewers = len(arguments.get('reviewer_routes') or ()) or (1 if arguments.get('default_reviewer') else 0)
        steps += [f'{reviewers} review' + ('s' if reviewers != 1 else '')] if reviewers else []
        shown = ', '.join(files[:3]) + (f' and {len(files) - 3} more' if len(files) > 3 else '')
        where = f" from {arguments['folder']}" if arguments.get('folder') else ''
        text = f"Project {arguments.get('project')}{where}: {shown or 'no files named'}. Steps: {', '.join(steps)}."
    else:
        workloads = [row for row in arguments.get('workloads') or () if isinstance(row, Mapping)]
        workers = sum(row.get('role') == 'worker' for row in workloads)
        reviewers = sum(row.get('role') == 'reviewer' for row in workloads)
        text = (f"Workflow {arguments.get('workflow_id')}: {workers} worker step" + ('s' if workers != 1 else '')
                + f", {reviewers} review" + ('s' if reviewers != 1 else '') + '.')
    from .start_change import clean_reason
    return (clean_reason(text) or 'A follow-up workflow.')[:200]


class FollowUpSuggestions:
    def __init__(self, runtime):
        self.runtime = runtime
        self.fabric = runtime.controller.fabric
        self.journal = runtime.delivery.journal
        self._empty = set()  # Ended result turns known to hold no suggestion (this process only).
        self._held = threading.local()  # The suggestion whose lock this thread holds, inside start_suggested.

    # --- which chat turn a call belongs to
    def turn(self, operation_id, workload_id):
        """(capsule_id, request_id) of the chat turn that owns this call; None for a workflow's own round."""
        snapshot = self.fabric._operation_authority(operation_id).snapshot()
        node = next((n for n in snapshot.graph.items if n.request.workload_id == workload_id), None) if snapshot else None
        workload = next((w for w in snapshot.workloads if w.workload_id == workload_id), None) if snapshot else None
        prefix = 'resource/chat/'
        if node is None or workload is None or node.request.workload_kind != 'chat' \
                or not node.request.request_id.startswith(prefix):
            return None
        return workload.owner_capsule_id, node.request.request_id[len(prefix):]

    # --- reading
    def _events(self, kind, identity):
        # The whole stream, read in pages: repeated presses can pass any fixed count.
        return self.journal.store.read_stream(self.journal._stream(kind, identity)[1])

    def _turn_running(self, capsule_id, request_id):
        """Whether that chat turn exists and has no saved end (finished, failed or stopped). A press whose
        message the chat never admitted has no turn, so it holds nothing."""
        from .harness_event_store import session_stream_id
        capsule = self.fabric._chat_capsule(capsule_id)
        events = self.fabric.event_store.read_correlation(session_stream_id(capsule.session), request_id)
        states = [event.event_type for event in events if event.event_type.startswith('model.execution.')]
        if any(state in {'model.execution.completed', 'model.execution.failed', 'model.execution.cancelled'}
               for state in states):
            return False
        if states and states[-1] == 'model.execution.paused':
            return True  # Waiting for the person's approval: it leaves the live table but can still be resumed.
        # No saved end: it runs only if this process is running it. A press whose message the chat never admitted
        # isn't. Nor is a turn cut off by a restart: the harness refuses to replay such a request
        # (IndeterminateModelAttempt), so it has ended for the card.
        with self.fabric._active_chat_lock:
            return (capsule_id, request_id) in self.fabric._active_chat_cancellations

    @staticmethod
    def _press_id(suggestion_id, attempt):
        return f'follow-up-{suggestion_id[3:]}-{attempt}'

    def read(self, suggestion_id):
        """One suggestion with its state. None when unknown.
        - started: the saved call ran; the suggestion is used up.
        - pressed: a press's turn is still running; another press replays that same request.
        - open: no press yet, or the last press's turn ended without a start (detail says why, when it was refused).
        - expired: its request's root ran out, or the permission of the message that began the work was revoked."""
        events = self._events('follow-up', _id(suggestion_id))
        if not events or events[0].event_type != SUGGESTED:
            return None
        value = _plain(events[0].payload)
        presses = [_plain(event.payload) for event in events[1:] if event.event_type == PRESSED]
        failures = {event.payload['attempt']: event.payload['why'] for event in events[1:]
                    if event.event_type == FAILED}
        started = next((_plain(event.payload) for event in events[1:] if event.event_type == STARTED), None)
        # The attempts whose start_suggested is running now: begun, with neither a result nor a refusal yet.
        begun = {event.payload['attempt'] for event in events[1:] if event.event_type == STARTING} - set(failures)
        last = presses[-1] if presses else None
        state, detail, mode = 'open', None, None
        if started is not None:
            state = 'started'
        elif last is not None and self._turn_running(value['capsule_id'], last['request_id']):
            state = 'pressed'
        else:
            detail = failures.get(last['attempt']) if last is not None else None
        if state != 'started':
            try:
                policy = self._policy(value)
                mode = None if policy is None else policy['mode']
            except SuggestionRefused:
                state = 'expired' if state == 'open' else state
        attempt = last['attempt'] if state == 'pressed' else len(presses) + 1
        return {**value, 'state': state, 'detail': detail, 'mode': mode, 'pressed': last, 'started': started,
                'attempt': attempt, 'starting': sorted(begun) if started is None else [],
                'press_request_id': self._press_id(suggestion_id, attempt)}

    def _policy(self, value):
        """The mode and action limit of the message that began the work, while its permission is still valid; None
        when that message had none (guided). Refused when the root ran out or the permission was revoked."""
        try:
            root = self.journal.root(value['root_id'])
        except (KeyError, ValueError):
            raise SuggestionRefused('This suggestion has expired with its request.', 'expired') from None
        if self.journal.clock() >= root['expires_at_ns']:
            raise SuggestionRefused('This suggestion has expired with its request.', 'expired')
        authority = getattr(self.fabric, 'task_execution_authority', None)
        if root['origin'].get('kind') != 'user_message' or authority is None:
            return None
        try:
            return authority.press_policy(root['origin'], root)  # mode, max_effects, the switches it recorded
        except PermissionError as error:
            raise SuggestionRefused(str(error), 'expired') from None

    def rows(self, request_id, *, ended=False):
        """The cards of one result turn, oldest first, for the transcript. Arguments stay on the host. A store
        error shows no card and never stops the transcript. A turn that has ended can't gain a suggestion, so one
        found empty is remembered and not read again."""
        if request_id in self._empty:
            return []
        try:
            rows = self._rows(request_id)
        except Exception:  # The transcript must load whatever this store does.
            return []
        if ended and not rows:
            if len(self._empty) >= 4096:
                self._empty.clear()
            self._empty.add(request_id)
        return rows

    def _rows(self, request_id):
        rows = []
        for event in self._events('follow-ups', _id(request_id)):
            value = self.read(event.payload['suggestion_id'])
            if value is not None:
                rows.append({'suggestion_id': value['suggestion_id'], 'reason': value['reason'],
                             'summary': value['summary'], 'state': value['state'], 'mode': value['mode'],
                             'press_request_id': value['press_request_id'], 'press_prompt': value['press_prompt'],
                             **({'detail': value['detail']} if value['detail'] else {})})
        return rows

    # --- the switched-off follow-up becomes a suggestion
    def suggest(self, operation_id, workload_id, *, root_id, tool_id, arguments, reason):
        """Save one suggestion for the result turn that made this call; the same call again is the same suggestion.
        Returns the tool result, or None when the call can't be saved as one event (the caller then gives the plain
        switched-off refusal)."""
        from .harness_event_store import MAX_HARNESS_EVENT_PAYLOAD_BYTES
        from .start_change import clean_reason
        turn = self.turn(operation_id, workload_id)
        reason = clean_reason(reason)
        if turn is None or reason is None or tool_id not in {START_CHANGE, CREATE_WORKFLOW}:
            return None
        capsule_id, request_id = turn
        arguments = _plain(arguments)
        suggestion_id = 'fu-' + _hash([capsule_id, request_id, tool_id, arguments])[:40]
        value = {'schema_version': 1, 'suggestion_id': suggestion_id, 'capsule_id': capsule_id,
                 'request_id': request_id, 'root_id': _id(root_id), 'tool_id': tool_id, 'arguments': arguments,
                 'reason': reason, 'summary': summary(tool_id, arguments),
                 'press_prompt': 'Start this follow-up: ' + reason}
        encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        if len(encoded) > MAX_HARNESS_EVENT_PAYLOAD_BYTES - 1024:  # The whole event, with room for its envelope.
            return None
        index = self.journal._stream('follow-ups', request_id)[1]
        with self.journal.store.acquire_execution_lease(index):
            listed = [event.payload['suggestion_id'] for event in self._events('follow-ups', request_id)]
            if suggestion_id not in listed:
                if len(listed) >= MAX_PER_TURN:
                    raise PermissionError(_TOO_MANY)
                self.journal._append('follow-up', suggestion_id, SUGGESTED, value, 'suggested')
                self.journal._append('follow-ups', request_id, SUGGESTED, {'suggestion_id': suggestion_id},
                                     ['listed', suggestion_id])
        return {'status': 'suggested', 'suggestion_id': suggestion_id, 'reason': reason,
                'summary': value['summary'], 'next': SUGGESTED_NEXT}

    # --- the press
    def check_press(self, capsule_id, suggestion_id, *, request_id, prompt):
        """Read-only check of a press. Returns (suggestion, policy): the mode and action limit the new message runs
        with, None for guided. Refusals carry what the card shows."""
        value = self.read(suggestion_id)
        if value is None or value['capsule_id'] != capsule_id:
            raise SuggestionRefused('This suggestion is not in this chat.')
        if value['state'] == 'started':
            raise SuggestionRefused('This follow-up was already started.', 'started')
        policy = self._policy(value)
        if request_id != value['press_request_id'] or prompt != value['press_prompt']:
            raise SuggestionRefused('The press does not match its saved suggestion; reload the chat and press again.')
        return value, policy

    def reserve_press(self, capsule_id, suggestion_id, *, request_id, prompt):
        """Record the press. Called after the chat admitted the message, so a busy chat consumes nothing. Two presses
        of the same attempt record one, and both run the same request."""
        with self.lock(suggestion_id):
            value, policy = self.check_press(capsule_id, suggestion_id, request_id=request_id, prompt=prompt)
            if value['state'] != 'pressed':
                self.journal._append('follow-up', suggestion_id, PRESSED,
                                     {'attempt': value['attempt'], 'request_id': request_id},
                                     ['pressed', value['attempt']])
        return policy

    # --- the turn that answers the press
    def answering(self, operation_id, workload_id):
        """The suggestion whose press this chat turn answers, or None. Only that turn may start the saved call."""
        turn = self.turn(operation_id, workload_id)
        match = _PRESS_ID.fullmatch(turn[1]) if turn is not None else None
        if match is None:
            return None
        suggestion_id, attempt = 'fu-' + match.group(1), int(match.group(2))
        value = self.read(suggestion_id)
        if value is None or value['capsule_id'] != turn[0]:
            return None
        # The press itself is the record: this attempt was pressed, with this turn's request id.
        if not any(event.event_type == PRESSED and event.payload['attempt'] == attempt
                   and event.payload['request_id'] == turn[1] for event in self._events('follow-up', suggestion_id)):
            return None
        return {**value, 'answering_attempt': attempt}

    def saved_call(self, operation_id, workload_id, suggestion_id):
        """The saved call for start_suggested, or a refusal in plain words."""
        value = self.answering(operation_id, workload_id)
        if value is None or value['suggestion_id'] != suggestion_id:
            raise SuggestionRefused('start_suggested runs only in the turn that answers the person\'s press on that '
                                    'suggestion\'s Start it button. Nothing was started.')
        return value

    @staticmethod
    def workflow_id(value):
        """The workflow the saved call names."""
        workflow_id = value['arguments'].get('project' if value['tool_id'] == START_CHANGE else 'workflow_id')
        return workflow_id if isinstance(workflow_id, str) else None

    def in_progress(self, operation_id, workload_id):
        """The suggestion whose start_suggested is running right now in this turn, or None. Only that call
        carries a suggestion's reason onto the workflow it makes; any other call in the press's turn is the person's
        own request."""
        value = self.answering(operation_id, workload_id)
        return value if value is not None and value['answering_attempt'] in value['starting'] else None

    def made(self, value):
        """The workflow an earlier attempt at this suggestion already made, or None. It is the workflow the
        saved call names, and it counts only when start_suggested made it for this suggestion: the host wrote the
        suggestion's id on it then. A workflow of that name made any other way isn't its work."""
        workflow_id = self.workflow_id(value)
        if workflow_id is None:
            return None
        state = self.runtime.controller._journal(workflow_id)._read()
        marked = None if state is None else state['config'].get('follow_up', {}).get('suggestion_id')
        if marked != value['suggestion_id']:
            return None
        if value['tool_id'] == START_CHANGE:
            expected_run = workflow_id + '-run'
            if not any(row.get('run_id') == expected_run for row in state.get('run_requests') or ()):
                return None
        return workflow_id

    @contextmanager
    def lock(self, suggestion_id):
        """This suggestion's own lock. Held by one caller at a time, in this process or another; a second one is
        told the follow-up is being started and nothing is done twice."""
        stream = self.journal._stream('follow-up', _id(suggestion_id))[1]
        try:
            lease = self.journal.store.acquire_execution_lease(stream)
        except HarnessExecutionLeaseUnavailable:
            raise SuggestionRefused('This follow-up is being started right now by another turn. Nothing was started '
                                    'twice; look at its card in a moment.', 'pressed') from None
        with lease:
            self._held.suggestion_id = suggestion_id
            try:
                yield
            finally:
                self._held.suggestion_id = None

    def record(self, suggestion_id, event_type, payload):
        """starting and failed (one each per attempt), or started (once; it uses the suggestion up)."""
        if getattr(self._held, 'suggestion_id', None) == _id(suggestion_id):
            return self._record(suggestion_id, event_type, payload)  # start_suggested already holds the lock.
        with self.lock(suggestion_id):
            return self._record(suggestion_id, event_type, payload)

    def _record(self, suggestion_id, event_type, payload):
        events = self._events('follow-up', suggestion_id)
        if any(event.event_type == STARTED for event in events):
            return
        if event_type != STARTED and any(event.event_type == event_type and event.payload['attempt']
                                         == payload['attempt'] for event in events):
            return
        self.journal._append('follow-up', suggestion_id, event_type, payload, [event_type, payload.get('attempt')])


START_SUGGESTED_DISCOVERY = 116
START_SUGGESTED_VERSION = '1.0.0'
START_SUGGESTED_DESCRIPTION = (
    'Start the follow-up the person just pressed Start it on. Give only suggestion_id, from this turn\'s '
    'instructions; the host loads the exact call you suggested earlier and runs it under this message\'s checks. '
    'It works only in the turn that answers that press, and once: a second call returns the first result.')
START_SUGGESTED_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['suggestion_id'],
    'properties': {'suggestion_id': {'type': 'string', 'minLength': 4, 'maxLength': 64,
                                     'description': 'The id of the pressed suggestion.'}}}


def handle_start_suggested(context, arguments):
    """The tool handler. The saved call runs as one whole mediated call of its own tool, so it gets that tool's
    current schema check, permission checks and receipt; nothing here rewrites it."""
    from .mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolExecutionError
    runner = getattr(context, 'start_change', None)
    if runner is None:
        raise PermissionError('start_suggested runs only as a model tool call')
    saved = runner.suggestion(arguments['suggestion_id'])  # Refuses any turn but the one that answers the press.
    # One start at a time: the suggestion's own lock is held from the look for earlier work, through the saved call,
    # to its record. A second attempt (a paused turn resumed beside a newer press) can't get between them.
    with runner.suggestion_lock(saved['suggestion_id']):
        saved = runner.suggestion(arguments['suggestion_id'])
        follow_up = {'follow_up': {'reason': saved['reason']}}
        if saved['state'] == 'started':  # One suggestion, one start: the first result again.
            return {'status': 'started', 'replayed': True, 'suggestion_id': saved['suggestion_id'],
                    'result': {'workflow_id': saved['started']['workflow_id']}, **follow_up}
        attempt = saved['answering_attempt']
        # Whatever earlier attempts recorded (nothing after a crash, or a refusal that came after the work was made,
        # such as a result too large to return), what they made is this suggestion's work: record it and return it.
        # The saved call runs only if nothing was made.
        made = runner.suggestion_made(saved)
        if made is not None:
            result = {'workflow_id': made, 'reconciled': True}
            runner.suggestion_result(saved['suggestion_id'], STARTED, {'attempt': attempt, **result})
            return {'status': 'started', 'suggestion_id': saved['suggestion_id'], 'result': result, **follow_up}
        runner.suggestion_result(saved['suggestion_id'], STARTING, {'attempt': attempt})

        def refused(why):
            runner.suggestion_result(saved['suggestion_id'], FAILED, {'attempt': attempt, 'why': why[:600]})
            return SuggestionRefused("Can't start: " + why[:600] + ' The saved call was not changed; tell the '
                                     'person what stopped it.')
        try:
            outcome = runner.run('suggested', saved['tool_id'], saved['arguments'])
        except MediatedToolExecutionError as error:
            raise refused(str(_plain(error.failure_detail) or error)) from None
        except MediatedToolApprovalRequired:
            raise refused("it needs an approval the card can't give; ask Rocko in the chat to start it") from None
        except PermissionError as error:  # A check that refuses before the saved call's own handler runs.
            raise refused(str(error)) from None
        result = _plain(outcome.result)
        inner = result.get('result') if isinstance(result.get('result'), Mapping) else result
        if inner.get('status') == 'stopped':  # start_change stopped at a refused step: not started.
            refused(str((inner.get('refused') or {}).get('reason') or 'a step was refused'))
            return {'status': 'stopped', 'suggestion_id': saved['suggestion_id'], 'result': result}
        # The record keeps the workflow's id, not the tool's whole result, which can be as large as an event may be.
        runner.suggestion_result(saved['suggestion_id'], STARTED, {
            'attempt': attempt, 'workflow_id': runner.suggestion_workflow(saved), 'reconciled': False})
        return {'status': 'started', 'suggestion_id': saved['suggestion_id'], 'result': result, **follow_up}


__all__ = ['FollowUpSuggestions', 'SuggestionRefused', 'START_SUGGESTED_TOOL_ID', 'handle_start_suggested']
