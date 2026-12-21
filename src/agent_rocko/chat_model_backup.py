"""A chat whose model failed carries on with the next connected route.

The host saves one request naming the failed turn and the next route, then runs a new turn from it. That turn stands in
for the failed one: it keeps the person's request, that request's permission and what's left of its limits, and holds no
permission of its own. Nothing a model writes can start one, because the notice is rebuilt from saved host events.
"""
from dataclasses import dataclass, field, InitVar, replace
import hashlib
import json
import threading
import time

from .chat_activity import activity_event
from .harness_event_store import HarnessEventSpec, session_stream_id
from .model_cancellation import HostShutdownSignal
from .log_failure_note import note_failure
from .model_failure_steps import next_step
from .model_harness_runtime import HarnessNotificationDeferred
from .model_provider import ModelProviderError
from .model_route_cooling import ceiling as route_ceiling, left as cooling_left, local_time
from .model_route_selection import BACKUP_MINIMUM_CONTEXT_TOKENS, require_agent_tool_support, select_model_route
from .model_route_switching import _chat_fit, read_pin
from .model_request_context import bytes_for, tokens_for
from .provider_failure_receipts import request_context_need
from .route_limits import DEFAULT_BYTES_PER_TOKEN, valid_bytes_per_token
from . import backup_order

EVENT = 'chat.model_backup.requested'
ORIGIN = 'model.backup'
MAX_BACKUPS = 16  # The same bound as a route list. What ends a dead run is the limits it spends.
MIN_SECONDS, MIN_TURNS, MIN_TOOL_CALLS = 120, 2, 1  # Less than this can't finish anything.
MINIMUM_CONTEXT_TOKENS = BACKUP_MINIMUM_CONTEXT_TOKENS  # The floor; a smaller failed request lowers it (next_route).
BUSY_WAIT_SECONDS = 10
_now_ns = time.time_ns  # The saved events' clock (harness_event_store stamps occurred_at_ns with it).
# A user switch, empty by default: the saved harness setting `backup_held_providers`, read at each use
# (harness_settings_live), keeps those logins out of chat backups and recovery's pool. Nothing is held unless the user
# says so.
HELD_ENV = 'AR_HARNESS_BACKUP_HELD_PROVIDERS'


def held_providers():
    from .harness_settings_live import live_env
    return frozenset((live_env(HELD_ENV, 'backup_held_providers') or '').split())
_STOPPED = frozenset({'model.execution.cancelled', 'chat.turn.cancelled', 'chat.notification.cancelled'})
_BACKS_UP = frozenset({'user', 'workflow.completion'})
_FIELDS = frozenset({'owner_capsule_id', 'failed_request_id', 'failed_event_id', 'failed_event_hash', 'failed_route_ref',
                     'failed_provider_id', 'code', 'next_route_ref', 'number', 'line'})
_WHY = {'provider_account_unavailable': 'is out of its limit or needs signing in',
        'provider_rate_limited': 'is rate limited', 'provider_server_error': 'had a server error',
        'provider_unavailable': 'is unavailable', 'transport_error': 'lost its connection',
        'name_resolution_failed': "couldn't be reached", 'timeout': 'took too long',
        'route_unreliable': 'lost more time failing and waiting than it worked'}  # Source337a
_WHY_STATUS = {401: 'refused its key', 402: 'is out of credit', 403: 'refused its key', 429: 'is rate limited'}
_WATCH = {'no_start': 'never started', 'gone_quiet': 'went quiet', 'thinking_too_long': 'thought for too long'}


def find_route(resolver, routes, ref):
    """OW31: (row, exact). An exact route_ref wins; else the catalog alias of `ref` (selection_alias)."""
    row = next((r for r in routes if r['route_ref'] == ref), None)
    if row is not None or resolver is None:
        return row, row is not None
    lookup = getattr(resolver, 'selection_alias', None)
    alias = lookup(ref) if callable(lookup) else None
    if not isinstance(alias, str) or not alias:
        return None, False
    return next((r for r in routes if r['route_ref'] == alias), None), False


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _why(error):
    watched = _WATCH.get(getattr(error, 'watch_reason', None))
    if watched:
        return watched
    if error.code == 'upstream_status':
        status = getattr(error, 'status_code', None)
        if status in _WHY_STATUS:
            return _WHY_STATUS[status]
        if type(status) is int and 500 <= status <= 599:
            return 'had a server error'
    return _WHY.get(error.code, 'failed')


def plain_line(model, next_model, error, wait_until=None):
    if wait_until is not None:  # Second review B8: a wait says so, with the local time it ends at the latest.
        return f'{model} {_why(error)}. Waiting for {next_model} until {local_time(wait_until)}, then carrying on.'
    return f'{model} {_why(error)}. Carrying on with {next_model}.'


def needed_tokens(error):
    """What the failed request needed (its input, its reply reserve and the estimate's overhead), when the turn's
    runner put it on the error; else None and the shared floor applies."""
    value = getattr(error, 'request_context_tokens', None)
    return value if type(value) is int and 512 <= value <= 2_097_152 else None


def _valid_context(value):
    return value if type(value) is int and 512 <= value <= 2_097_152 else None


def _route_context_info(resolver, capsule, row, status=None):
    """Return (effective_context_ceiling, native_tool_owner) for a configured route without loading or executing."""
    if row is None:
        return None, False
    native = bool(row.get('native_tool_owner'))
    local_owned = row.get('provider_id') == 'agent-rocko-local'
    row_context = (_valid_context(None if status is None else status.get('request_context_tokens'))
                   if local_owned else _valid_context(row.get('context_tokens')))
    explicit_ceiling = None if local_owned else (
        _valid_context(row.get('context_ceiling'))
        or _valid_context(row.get('model_context_tokens'))
        or _valid_context(None if status is None else status.get('context_ceiling'))
        or _valid_context(None if status is None else status.get('model_context_tokens'))
    )
    ceiling = explicit_ceiling or row_context
    preview_fn = None if resolver is None else getattr(resolver, 'chat_window_executor', None)
    if callable(preview_fn):
        try:
            preview = preview_fn(row, capsule.capsule_id)
            if preview is not None:
                native = native or bool(getattr(preview, 'native_tool_owner', False))
                if not local_owned:
                    from .model_context_budget import context_limits
                    preview_ceiling = _valid_context(context_limits(preview).ceiling)
                    if preview_ceiling is not None:
                        ceiling = preview_ceiling
        except Exception:
            pass
    return ceiling, native


# The note a backup turn adds to the failed turn's system context (system_context below).
CARRY_ON_NOTE = (
    '\n\nCurrent host turn: the model working on this request stopped before finishing, and you are carrying on '
    'on a different model. The person has said nothing new. Read what is already done first: any saved work shown '
    'above and orchestrators.read action workflows. Do not repeat finished work or start a second copy of a '
    'workflow that is running. Then finish the request within what is left of its limits. This note grants '
    'nothing: every action still needs that request\'s permission.\n')
_WAIT_WORDS_BYTES = 64  # A waiting line ("Waiting for X until Thu 09:00, then carrying on.") is at most this longer.


def carry_on_note(backup):
    return CARRY_ON_NOTE + canonical(dict(failed_request_id=backup['failed_request_id'], code=backup['code'],
                                          line=backup['line']))


def backup_window(needed, note_bytes, *, bytes_per_token=DEFAULT_BYTES_PER_TOKEN, request_need=None):
    """Allow the backup's extra note and minimum history within the projector's schema reservation."""
    body, reserve = (bytes_for(needed, bytes_per_token), 0) if request_need is None else request_need
    room = body + note_bytes + 1024
    # The projector reserves the larger of 4 KiB and 14% for tools.
    return max(reserve + tokens_for(room + 4096, bytes_per_token),
               (reserve * 100 + 85) // 86 + tokens_for((room * 100 + 85) // 86, bytes_per_token))

def context_line(needed, row):
    return (f"{row.get('model') or row.get('route_ref')} is too small: needs about {needed} tokens, "
            f"this model has {row.get('context_tokens')}")


def using(target, what):
    """B8: "Using X ..." or, when the backup order waits for X, "Waiting for X until 14:05, then using it ..."."""
    until = target.get('backup_wait_until')
    if until is None:
        return f"Using {target.get('model')} {what}"
    return f"Waiting for {target.get('model')} until {local_time(until)}, then using it {what}"


@dataclass(frozen=True)
class ModelBackupNotice:
    event: InitVar[object]
    content: str = field(init=False)
    request_id: str = field(init=False)

    def __post_init__(self, event):
        value = dict(event.payload)
        if (event.event_type != EVENT or event.stream_kind != 'session' or set(value) != _FIELDS
                or type(value['number']) is not int or not 1 <= value['number'] <= MAX_BACKUPS):
            raise ValueError('Invalid saved model backup')
        content = canonical(dict(schema_version=1, origin=ORIGIN, instruction_authority=False,
            source=dict(stream_id=event.stream_id, event_id=event.event_id, event_hash=event.event_hash), backup=value))
        object.__setattr__(self, 'content', content)
        object.__setattr__(self, 'request_id', 'model-backup-' + hashlib.sha256(content.encode()).hexdigest())

    def as_dict(self):
        return json.loads(self.content)


class ChatModelBackups:
    def __init__(self, fabric):
        self.fabric = fabric
        self._stop = HostShutdownSignal()
        self._threads = []
        self._lock = threading.Lock()

    def _events(self, capsule, request_id):
        return self.fabric.event_store.read_correlation(session_stream_id(capsule.session), request_id)

    @staticmethod
    def _input(events):
        rows = [e for e in events if e.event_type in {'chat.user.message', 'chat.notification.message'}]
        if len(rows) != 1:
            raise ValueError('A saved turn needs exactly one input')
        return rows[0]

    @staticmethod
    def _kind(source):
        if source.event_type == 'chat.user.message':
            return 'user'
        if source.payload.get('task_continuation_sha256') is not None:
            return None
        return json.loads(source.payload['content']).get('origin')

    def accepted_notice(self, event):
        value = json.loads(event.payload['content'])
        source = value['source']
        saved = self.fabric.event_store.read_event(source['stream_id'], source['event_id'])
        if saved is None or saved.event_hash != source['event_hash']:
            raise ValueError('Model backup source changed')
        notice = ModelBackupNotice(event=saved)
        if notice.content != event.payload['content'] or notice.request_id != event.correlation_id:
            raise ValueError('Model backup notice changed')
        return notice

    def _chain(self, capsule, source):
        """The backups behind this turn, newest first, and the turn they all stand in for."""
        found = []
        while self._kind(source) == ORIGIN:
            found.append(self.accepted_notice(source))
            if len(found) > MAX_BACKUPS:
                raise PermissionError('Model backup chain is longer than its limit')
            source = self._input(self._events(capsule, found[-1].as_dict()['backup']['failed_request_id']))
        return found, source

    def stands_in_for(self, capsule, source):
        """The input whose permission this turn uses. A backup has none of its own."""
        return self._chain(capsule, source)[1]

    def _policy(self, capsule, request_id):
        operation, _, _ = self.fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
        graph = self.fabric._operation_authority(operation)
        return tuple(graph.event_store.read_stream(graph.stream_id))

    @staticmethod
    def _saved_limits(events):
        """A turn's limits as the runner takes them. Its seconds are saved apart from its turns and calls."""
        policy = next((e for e in events if e.event_type == 'mediated_model_turn.context_policy'), None)
        budget = next((e for e in events if e.event_type == 'mediated_model_turn.budget_started'), None)
        limits = None if policy is None else policy.payload.get('run_limits')
        if not limits or budget is None:
            return None
        return {'max_turns': limits['max_turns'], 'max_total_tool_calls': limits['max_total_tool_calls'],
                'task_budget_seconds': budget.payload['duration_ns'] // 1_000_000_000}

    def _left(self, capsule, request_id, until_ns=None):
        """What a finished turn left of its seconds, model turns and tool calls. None if too little is left to help.
        `until_ns`: count its seconds up to then rather than to its last saved event."""
        events = self._policy(capsule, request_id)
        limits = self._saved_limits(events)
        if limits is None:
            return None
        started = next(e for e in events if e.event_type == 'mediated_model_turn.budget_started')
        # A clock set back never adds time: the elapsed time is never below zero nor below what was saved.
        ended = events[-1].occurred_at_ns if until_ns is None else max(until_ns, events[-1].occurred_at_ns)
        seconds = limits['task_budget_seconds'] - max(0, ended - started.occurred_at_ns) // 1_000_000_000
        turns = limits['max_turns'] - sum(e.event_type == 'mediated_model_turn.model_prepared' for e in events)
        tools = limits['max_total_tool_calls'] - len({e.correlation_id for e in events if e.event_type.startswith('mediated_tool.')})
        if seconds < MIN_SECONDS or turns < MIN_TURNS or tools < MIN_TOOL_CALLS:
            return None
        return {'max_turns': turns, 'max_total_tool_calls': tools, 'task_budget_seconds': seconds}

    def _turn_left(self, capsule, request_id):
        """What a failed turn left (_left). B1: a backup turn that failed before its model started saved no limits and
        spent no turns or calls: it has what the turn it stood in for left, up the chain, less the time that has
        passed since that turn's last saved event (the waits and preparations of the backups between)."""
        inherited = False
        for _ in range(MAX_BACKUPS + 1):
            if self._saved_limits(self._policy(capsule, request_id)) is not None:
                return self._left(capsule, request_id, _now_ns() if inherited else None)
            inherited = True
            events = self._events(capsule, request_id)
            rows = [e for e in events if e.event_type == 'chat.notification.message']
            if (len(rows) != 1 or self._kind(rows[0]) != ORIGIN
                    or any(e.event_type == 'model.execution.started' for e in events)):
                return None
            request_id = self.accepted_notice(rows[0]).as_dict()['backup']['failed_request_id']
        return None

    def _unstarted_pin(self, capsule, events):
        """B1: a backup turn that failed before its admission pinned its route still names it: the route its saved
        notice sent it to. Only its ref, provider and model are read (the line, `tried` and the next notice)."""
        if any(e.event_type == 'model.execution.started' for e in events):
            return None
        source = self._input(events)
        if self._kind(source) != ORIGIN:
            return None
        ref = self.accepted_notice(source).as_dict()['backup']['next_route_ref']
        resolver = self.fabric.model_route_execution_resolver
        row, _ = find_route(resolver, [] if resolver is None else resolver.configured_model_routes(), ref)
        if row is None or not isinstance(row.get('provider_id'), str) or not row['provider_id']:
            return None
        return {'model_route_ref': row['route_ref'], 'executor': {'provider_id': row['provider_id'],
                                                                  'model': row.get('model') or ref}}

    def chat_limits(self, capsule, request_id):
        """A backup turn gets what the failed turn left, all three limits. A saved turn keeps what it was given."""
        rows = [e for e in self._events(capsule, request_id) if e.event_type == 'chat.notification.message']
        if len(rows) != 1 or self._kind(rows[0]) != ORIGIN:
            return {}
        saved = self._saved_limits(self._policy(capsule, request_id))
        if saved is not None:
            return saved
        limits = self._turn_left(capsule, self.accepted_notice(rows[0]).as_dict()['backup']['failed_request_id'])
        if limits is None:
            raise ValueError('The failed turn left too little to carry on with')
        return limits

    def _newer_message(self, capsule, failed):
        newest = self.fabric.event_store.read_stream_events_by_type(
            session_stream_id(capsule.session), 'chat.user.message', newest=True, limit=1)
        return bool(newest) and newest[-1].sequence > failed.sequence

    def _full_auto(self, capsule, source):
        authority = self.fabric.task_execution_authority
        if authority is None:
            return False
        if self._kind(source) != 'user':
            content = json.loads(source.payload['content'])
            config = authority.runtime.controller._journal(content['completion']['workflow_id']).snapshot()['config']
            root = authority.runtime.delivery.journal.validate_workflow(config)
            origin = root['origin']
            if origin.get('kind') != 'user_message':
                return False
            source = self.fabric.event_store.read_event(origin['stream_id'], origin['event_id'])
            if source is None or source.event_hash != origin['event_hash']:
                return False
        rows = authority._records(capsule, source.correlation_id)
        return bool(rows) and rows[0].payload['options']['mode'] == 'full_auto'

    def next_route(self, capsule, *, failed_ref, tried, money, turn=(), needed=None, facts=None,
                   request_need=None, note_bytes=0, failure_code=None,
                   failed_context_ceiling=None, failed_context_tokens=None,
                   failed_native_tool_owner=None):
        """The first free route in the default order, or else the shortest line. None if there's nowhere to go.

        Other CLI logins, then free hosted, unlabelled hosted, paid hosted when the money rule allows, then local.
        A failed login is skipped whole. A private route's work stays private. Source333a: a saved backup order
        replaces this order and its money rule (a paid entry is the person's consent); "as today" keeps it. When its
        wait entry is taken, the row returned carries `backup_wait_until`; `turn` names this chat turn's requests, so
        it waits at most once for a login (second review N1).
        When `failure_code == 'context_budget_exhausted'`, eligible candidates with a strictly larger effective
        context ceiling (or same ceiling with `native_tool_owner` when the failed route did not own tools) are
        preferred ahead of equal- or smaller-window candidates; equal-window eligible candidates remain the fallback
        when no larger-window eligible candidate exists. Non-context failures keep the default order unchanged.
        `needed`: the failed request's estimated size (needed_tokens). It can only widen the choice: the floor is the
        smaller of it and the shared floor, since the backup turn re-packs a longer history to its own window
        (model_harness_runtime._chat_context_projector). `facts` (a dict, optional) gets the floor used and the routes
        refused for their window, with the numbers compared.
        """
        floor = MINIMUM_CONTEXT_TOKENS if needed is None else min(needed, MINIMUM_CONTEXT_TOKENS)
        if isinstance(facts, dict):
            facts['floor_tokens'] = floor
        resolver = self.fabric.model_route_execution_resolver
        routes = [] if resolver is None else list(resolver.configured_model_routes())
        reader = getattr(resolver, 'route_statuses', None)
        statuses = reader() if callable(reader) else []
        minimum_by_route = {}
        if request_need is not None:
            by_ref = {row["route_ref"]: row for row in statuses}
            for row in routes:
                ref = row["route_ref"]
                rate = by_ref.get(ref, {}).get("learned_bytes_per_token")
                if not valid_bytes_per_token(rate):
                    rate = DEFAULT_BYTES_PER_TOKEN
                minimum_by_route[ref] = min(MINIMUM_CONTEXT_TOKENS,
                    backup_window(None, note_bytes, bytes_per_token=rate, request_need=request_need))
        for index, row in enumerate(routes):
            try:
                fit = _chat_fit(self.fabric, capsule, row)
            except Exception:
                fit = {}
            if fit.get("chat_window_message"):
                ref, window = row["route_ref"], fit["chat_window_tokens"]
                routes[index] = {**row, "context_tokens": window}
                statuses = [{**s, "request_context_tokens": window} if s["route_ref"] == ref else s for s in statuses]
                if window >= minimum_by_route.get(ref, floor):
                    minimum_by_route[ref] = fit["minimum_chat_tokens"]
        failed, failed_exact = find_route(resolver, routes, failed_ref)
        private = failed is None or failed.get('privacy') != 'remote_allowed'
        held = held_providers()
        role = ('reviewer' if capsule.capsule_kind == 'reviewer' else
                'orchestrator' if capsule.capsule_kind in {'master_orchestrator', 'sub_orchestrator'} else 'worker')
        entries = backup_order.saved(self.fabric)  # Source333a: None is "as today".
        prefer_larger = failure_code == 'context_budget_exhausted'
        status_by_ref = {row['route_ref']: row for row in statuses} if prefer_larger else {}
        failed_ceiling = None
        failed_native = False
        ceiling_by_route = {}
        native_by_route = {}
        if prefer_larger:
            failed_ceiling = _valid_context(failed_context_ceiling) or _valid_context(failed_context_tokens)
            inferred_ceiling, inferred_native = _route_context_info(
                resolver, capsule, failed, None if failed is None else status_by_ref.get(failed['route_ref']))
            if failed_ceiling is None:
                failed_ceiling = inferred_ceiling
            failed_native = (bool(failed_native_tool_owner) if failed_native_tool_owner is not None
                             else inferred_native)
            if isinstance(facts, dict) and failed_ceiling is not None:
                facts['failed_context_ceiling'] = failed_ceiling
            for row in routes:
                ref = row['route_ref']
                cand_ceiling, cand_native = _route_context_info(resolver, capsule, row, status_by_ref.get(ref))
                if cand_ceiling is not None:
                    ceiling_by_route[ref] = cand_ceiling
                if cand_native:
                    native_by_route[ref] = True

        def context_bucket(row):
            if not prefer_larger or failed_ceiling is None:
                return 0
            ref = row['route_ref']
            cand_ceiling = ceiling_by_route.get(ref)
            if cand_ceiling is not None and cand_ceiling > failed_ceiling:
                return 0
            if (cand_ceiling is not None and cand_ceiling == failed_ceiling
                    and native_by_route.get(ref, False) and not failed_native):
                return 1
            if cand_ceiling is not None and cand_ceiling == failed_ceiling:
                return 2
            return 3

        def tier(row):
            if entries is not None:
                return backup_order.rank(entries, row)
            if row.get('privacy') != 'remote_allowed':
                return 4
            if not row['route_ref'].startswith('endpoint:'):
                return 0
            return {'free_tier': 1, 'trial': 1, 'metered': 3}.get(row.get('usage_policy'), 2)

        def usable(row, skipped=tried):
            place = tier(row)
            if (place is None or row.get('provider_id') in skipped or row.get('provider_id') in held
                    or (entries is None and place == 3 and not money)):
                return False
            try:
                # Rocko's own list is empty because it inherits the catalog, and every chat turn here uses tools.
                require_agent_tool_support(row, ('chat tools',))
            except ValueError:
                return False
            return True

        order_key = (lambda row: (context_bucket(row), tier(row))) if (prefer_larger and failed_ceiling is not None) else tier
        ranked = sorted((row for row in routes if usable(row)), key=order_key)
        waits = None if entries is None or private else backup_order.wait_entry(entries)
        if entries is not None and private:
            backup_order.not_waited(entries, 'local_only', for_what='chat')  # Z5: one wait row, as in recovery.
        if not ranked and waits is None:
            return None
        target = None
        best_rank = None
        refused = []
        def priority(row):
            return (context_bucket(row), 0 if entries is None else tier(row))

        by_ref_ranked = {row['route_ref']: (idx, row) for idx, row in enumerate(ranked)}
        for start in range(0, len(ranked), 16):
            chunk = ranked[start:start + 16]
            if best_rank is not None and priority(chunk[0]) > best_rank[:2]:
                break
            selection = select_model_route({'candidate_route_refs': [row['route_ref'] for row in chunk], 'role': role,
                'minimum_context_tokens': floor, 'privacy': 'local_only' if private else 'remote_allowed'},
                routes=routes, statuses=statuses, minimum_context_by_route=minimum_by_route,
                prefer_context_above=failed_ceiling if prefer_larger else None,
                prefer_native_tool_owner=failed_native if prefer_larger else False,
                context_ceiling_by_route=ceiling_by_route if prefer_larger else None,
                native_tool_owner_by_route=native_by_route if prefer_larger else None)
            if isinstance(facts, dict) and len(refused) < 8:
                models = {row['route_ref']: row.get('model') for row in chunk}
                for cand in selection['candidates']:
                    if 'context_too_small' in cand['reasons'] and len(refused) < 8:
                        minimum = minimum_by_route.get(cand['route_ref'], floor)
                        refused.append({'route_ref': cand['route_ref'], 'needed_tokens': minimum,
                            'context_tokens': cand['context_tokens'],
                            'line': context_line(minimum, {**cand, 'model': models.get(cand['route_ref'])})})
            if entries is None:
                candidates = (cand for cand in selection['candidates']
                              if cand['route_ref'] == selection['selected_route_ref'])
            else:
                candidates = (cand for cand in selection['candidates'] if not cand['reasons'])
            for cand in candidates:
                pos, row = by_ref_ranked[cand['route_ref']]
                queued = cand.get('queued_invocation_count')
                rank = (*priority(row), 0 if queued is None else 1, 0 if queued is None else queued, pos)
                if best_rank is None or rank < best_rank:
                    best_rank, target = rank, row
            if best_rank is not None and best_rank[2] == 0:
                break
        if isinstance(facts, dict) and ranked:
            facts['context_refused'] = refused
        if waits is not None and (target is None or tier(target) > waits[0]):
            # Source333a: nothing before the order's wait entry can take it now; wait for a CLI login due back.
            def fits(row):
                # Second review B2: recovery's checks for a held login (role, context, privacy), its hold the only
                # refusal. N1: the login that just failed may be waited for too.
                if (prefer_larger and failed_ceiling is not None and target is not None
                        and context_bucket(row) > context_bucket(target)):
                    return False
                minimum = minimum_by_route.get(row['route_ref'], floor)
                if not usable(row, () if row is failed and failed_exact else tried) or (route_ceiling(row.get('provider_id'),
                        row.get('model')) or minimum) < minimum:
                    return False
                picked = select_model_route({'candidate_route_refs': [row['route_ref']], 'role': role,
                    'minimum_context_tokens': minimum, 'privacy': 'remote_allowed'},
                    routes=routes, statuses=statuses)['candidates']
                return bool(picked) and set(picked[0]['reasons']) <= {'rate_limited'}
            session_id = capsule.session.session_id
            found = backup_order.wait_choice(entries, routes, usable=fits, for_what='chat',
                                             once=[[session_id, request] for request in turn])
            if found is not None:
                # B4: the wait is kept for this chat's own call; N1: this turn's first request names it.
                until = backup_order.begin(*found, for_what='chat', owner=(session_id, None),
                                           once=[session_id, turn[0] if turn else None])
                return found[0] if until is None else dict(found[0], backup_wait_until=until)
        elif waits is not None:  # Z5: the target stands before the wait entry and takes the work; still one row.
            backup_order.not_waited(entries, 'usable_route_ahead', for_what='chat')
        return target

    def steer(self, capsule, request_id, on_stream_event=None):
        """A new message doesn't spend a call on a login the host knows is out. The agent's saved route doesn't change.

        It runs on every message, so its own failure leaves the message on its route.
        """
        try:
            return self._steered(capsule, request_id, on_stream_event)
        except Exception as problem:
            self._skip(capsule, request_id, 'steer_error:' + type(problem).__name__)
            return capsule

    def _steered(self, capsule, request_id, on_stream_event):
        if read_pin(self.fabric, capsule, request_id) is not None or any(
                e.event_type == 'model.execution.started' for e in self._events(capsule, request_id)):
            return capsule
        resolver = self.fabric.model_route_execution_resolver
        routes = [] if resolver is None else list(resolver.configured_model_routes())
        ref = capsule.model_route_ref or 'model-route:worker'
        route, _ = find_route(resolver, routes, ref)
        from .endpoint_model_pool import route_host
        if route is None or cooling_left(route.get('provider_id'), route.get('model'),  # Source332a F2
                                         route_host(resolver, route['route_ref'])) <= 0:  # Second review Q1: its own host.
            return capsule
        target = self.next_route(capsule, failed_ref=ref, tried={route.get('provider_id')},
                                 money=route.get('usage_policy') == 'metered', turn=(request_id,))
        if target is None:
            return capsule
        if on_stream_event is not None:
            on_stream_event(activity_event('route-steered', 'system', 'completed',
                f"{route.get('model')} can't take calls right now. " + using(target, 'for this message.')))
        return replace(capsule, model_route_ref=target['route_ref'])

    def _skip(self, capsule, request_id, reason, **details):
        refused = details.get('context_refused') or ()
        message = 'A failed chat turn was not carried on by another model.'
        if refused:  # The real reason, with the numbers.
            message += ' ' + '; '.join(row['line'] for row in refused) + '.'
        try:
            self.fabric._emit(level='INFO', event_type='orchestrator.chat.backup_skipped',
                message=message, outcome='skipped',
                details={'capsule_id': capsule.capsule_id, 'request_id': request_id, 'reason': reason, **details})
        except Exception:
            pass

    def _prepare(self, capsule, request_id, error, stopped=None):
        if not isinstance(error, ModelProviderError):
            return None
        if next_step(error.code, getattr(error, 'status_code', None)) is None:
            return self._skip(capsule, request_id, 'stop_code')
        events = self._events(capsule, request_id)
        failed = next((e for e in reversed(events) if e.event_type == 'model.execution.failed'), None)
        pin = read_pin(self.fabric, capsule, request_id)
        if pin is None and failed is not None:
            pin = self._unstarted_pin(capsule, events)
        if failed is None or pin is None:
            return self._skip(capsule, request_id, 'never_started')
        if any(e.event_type in _STOPPED for e in events):
            return self._skip(capsule, request_id, 'stopped')
        token = hashlib.sha256(canonical([capsule.capsule_id, request_id]).encode()).hexdigest()
        stream = session_stream_id(capsule.session)
        if any(e.event_type == EVENT for e in self.fabric.event_store.read_correlation(stream, 'chat-model-backup/' + token)):
            return self._skip(capsule, request_id, 'already_backed_up')
        chain, first = self._chain(capsule, self._input(events))
        if len(chain) >= MAX_BACKUPS:
            return self._skip(capsule, request_id, 'too_many_backups')
        if self._kind(first) not in _BACKS_UP:
            return self._skip(capsule, request_id, 'turn_kind')
        if self._newer_message(capsule, failed):
            return self._skip(capsule, request_id, 'newer_message')
        if self._turn_left(capsule, request_id) is None:
            return self._skip(capsule, request_id, 'limits_used')
        tried = {pin['executor']['provider_id'], *(n.as_dict()['backup']['failed_provider_id'] for n in chain)}
        resolver = self.fabric.model_route_execution_resolver
        routes = [] if resolver is None else list(resolver.configured_model_routes())
        ref = pin['model_route_ref'] or 'model-route:worker'
        failed_route, _ = find_route(resolver, routes, ref)
        money = (failed_route is not None and failed_route.get('usage_policy') == 'metered') or self._full_auto(capsule, first)
        needed, facts = needed_tokens(error), {}
        request_need = request_context_need(error)
        note_bytes = 0
        if needed is not None or request_need is not None:
            # The backup turn adds its note; the longest route model name bounds its line.
            longest = max((str(row.get('model') or '') for row in routes), key=lambda name: len(canonical(name)),
                          default='')
            note = carry_on_note({'failed_request_id': request_id, 'code': error.code,
                                  'line': plain_line(pin['executor']['model'], longest, error)})
            # As the projector measures it: inside a JSON message.
            note_bytes = len(json.dumps(note).encode()) + _WAIT_WORDS_BYTES
            needed = min(backup_window(needed, note_bytes, request_need=request_need), 2_097_152)
        failed_ceiling = None
        failed_native = None
        if error.code == 'context_budget_exhausted':
            pin_exec = pin.get('executor') or {}
            failed_ceiling = (
                _valid_context(getattr(error, 'failed_context_ceiling', None))
                or _valid_context(getattr(error, 'failed_context_tokens', None))
                or _valid_context(pin_exec.get('context_ceiling'))
                or _valid_context(pin_exec.get('context_tokens'))
            )
            raw_native = getattr(error, 'failed_native_tool_owner', None)
            if type(raw_native) is bool:
                failed_native = raw_native
        target = self.next_route(capsule, failed_ref=ref, tried=tried, money=money,
                                 turn=(request_id, *(n.as_dict()['backup']['failed_request_id'] for n in chain)),
                                 needed=needed, request_need=request_need, note_bytes=note_bytes, facts=facts,
                                 failure_code=error.code, failed_context_ceiling=failed_ceiling,
                                 failed_native_tool_owner=failed_native)
        if target is None:
            return self._skip(capsule, request_id, 'no_next_route', request_tokens=needed_tokens(error), **facts)
        payload = dict(owner_capsule_id=capsule.capsule_id, failed_request_id=request_id, failed_event_id=failed.event_id,
            failed_event_hash=failed.event_hash, failed_route_ref=ref, failed_provider_id=pin['executor']['provider_id'],
            code=error.code, next_route_ref=target['route_ref'], number=len(chain) + 1,
            line=plain_line(pin['executor']['model'], target.get('model'), error, target.get('backup_wait_until')))
        if stopped is not None and stopped():  # B1: the last check before saving; a Stop accepted until here wins.
            return self._skip(capsule, request_id, 'stopped')
        event = self.fabric.event_store.append_command(command_id='chat-model-backup-' + token, command=payload,
            stream_id=stream, stream_kind='session', session=capsule.session, operation_id=None,
            correlation_id='chat-model-backup/' + token, events=(HarnessEventSpec(EVENT, payload),))[0]
        return ModelBackupNotice(event=event)

    def _facts_row(self, capsule, request_id, error, *, outcome, **details):
        """failfact1: why the failed turn's model connection failed (the closed set the job's watch kept, or all None),
        on the backup's own row. The durable backup event keeps its fixed fields."""
        try:  # Fix round (3): best-effort; it never stands in the backup's way.
            from .cli_job_watch import failure_fields
            self.fabric._emit(level='INFO', event_type='orchestrator.chat.backup_failure_facts',
                message='Why the failed chat turn\'s model connection failed.', outcome=outcome,
                details={'capsule_id': capsule.capsule_id, 'request_id': request_id,
                         'code': getattr(error, 'code', None), **details,
                         **failure_fields(getattr(error, 'failure_facts', None))})
        except Exception:
            pass

    def _requested_row(self, capsule, request_id, error, notice):
        """failfact1 fix round (3): the 'requested' facts row of a backup that has started. Its own try: nothing read
        here can reach after_failure's skip row for a backup that did start."""
        try:
            backup = notice.as_dict()['backup']
            self._facts_row(capsule, request_id, error, outcome='requested',
                            failed_route_ref=backup['failed_route_ref'], next_route_ref=backup['next_route_ref'],
                            number=backup['number'])
        except Exception:
            pass

    def after_failure(self, capsule, request_id, error, stopped=None):
        """Runs once a failed turn has let go of its session. It can't change that failure. `stopped`: whether the
        person's Stop for this turn was accepted, read again just before a backup is saved."""
        try:
            if isinstance(error, ModelProviderError) and next_step(error.code, getattr(error, 'status_code', None)) \
                    is None:
                self._facts_row(capsule, request_id, error, outcome='not_backed_up')  # failfact1: a stop code.
            notice = self._prepare(capsule, request_id, error, stopped)
            if notice is not None:
                self._start(capsule.capsule_id, notice)
                self._requested_row(capsule, request_id, error, notice)  # Fix round (3): after the start.
        except Exception as problem:
            self._skip(capsule, request_id, 'error:' + type(problem).__name__)

    def validate_notice(self, session, notice):
        value = notice.as_dict()
        backup, source = value['backup'], value['source']
        capsule = self.fabric._chat_capsule(backup['owner_capsule_id'])
        saved = self.fabric.event_store.read_event(source['stream_id'], source['event_id'])
        if (session != capsule.session or saved is None or saved.event_hash != source['event_hash']
                or ModelBackupNotice(event=saved) != notice):
            raise PermissionError('Model backup notice differs from its saved request')
        events = self._events(capsule, backup['failed_request_id'])
        failed = next((e for e in reversed(events) if e.event_type == 'model.execution.failed'), None)
        if (failed is None or failed.event_id != backup['failed_event_id'] or failed.event_hash != backup['failed_event_hash']
                or failed.payload.get('error_code') != backup['code']):
            raise PermissionError('Model backup differs from the saved failed turn')
        if any(e.event_type in _STOPPED for e in events):
            raise PermissionError('The failed turn was stopped')
        own = self._events(capsule, notice.request_id)
        if any(e.event_type in _STOPPED for e in own):
            raise PermissionError('This model backup was stopped')
        if not any(e.event_type == 'model.execution.started' for e in own) and self._newer_message(capsule, failed):
            raise PermissionError('A newer message replaces this model backup')

    def system_context(self, capsule, notice):
        self.validate_notice(capsule.session, notice)
        backup = notice.as_dict()['backup']
        _, first = self._chain(capsule, self._input(self._events(capsule, backup['failed_request_id'])))
        return self.fabric._chat_request_system_context(capsule, first.correlation_id) + carry_on_note(backup)

    def _start(self, capsule_id, notice):
        def run():
            try:
                left = self._turn_left(self.fabric._chat_capsule(capsule_id),
                                       notice.as_dict()['backup']['failed_request_id'])
            except Exception as noted:
                if not self._stop.is_set():  # AR's shutdown can close the stores under this read: that is not a failure.
                    note_failure('chat_backup.time_left_failed',
                                 "What the failed turn left of its time could not be read; the backup does not wait in line.",
                                 component='chat_model_backup', error=noted, code='turn_time_left_unreadable',
                                 correlation={'capsule_id': capsule_id})
                left = None
            waiting_until = time.monotonic() + (left or {}).get('task_budget_seconds', 0)
            attempted = False
            last_busy_reason = None
            while not self._stop.is_set():
                if attempted and time.monotonic() >= waiting_until:
                    self.fabric._emit(level='WARNING', event_type='orchestrator.chat.backup_gave_up',
                        message='A model backup waited in line until its time ran out.', outcome='failed',
                        details={'capsule_id': capsule_id, 'request_id': notice.request_id, 'reason': last_busy_reason})
                    return
                attempted = True
                try:
                    self.fabric.notify(capsule_id=capsule_id, notice=notice, validate_notice=self.validate_notice,
                                       cancellation=self._stop)
                    return
                except HarnessNotificationDeferred as busy:
                    remaining = waiting_until - time.monotonic()
                    if remaining <= 0:
                        self.fabric._emit(level='WARNING', event_type='orchestrator.chat.backup_gave_up',
                            message='A model backup waited in line until its time ran out.', outcome='failed',
                            details={'capsule_id': capsule_id, 'request_id': notice.request_id, 'reason': busy.reason})
                        return
                    last_busy_reason = busy.reason
                    self._stop.wait(min(BUSY_WAIT_SECONDS, remaining))
                except Exception as problem:
                    # chat1 (M2): the backup turn's own rows counted its failure (or this counts and marks it).
                    from .model_harness_runtime import _chat_failure_details, _chat_failure_written
                    ended = {'capsule_id': capsule_id, 'request_id': notice.request_id,
                             'error_type': type(problem).__name__,
                             **_chat_failure_details(problem, 'orchestrator.chat.backup_failed')}
                    self.fabric._emit(level='WARNING', event_type='orchestrator.chat.backup_failed',
                        message='A model backup turn ended early.', outcome='failed', details=ended)
                    _chat_failure_written(problem, 'orchestrator.chat.backup_failed', {'outcome': 'failed', 'details': ended})
                    return
        thread = threading.Thread(target=run, name='ar-chat-model-backup', daemon=True)
        with self._lock:
            self._threads = [item for item in self._threads if item.is_alive()] + [thread]
        thread.start()

    def request_resume(self, model_backup_id, *, capsule_id, request_id):
        if model_backup_id != request_id:
            raise ValueError('Model backup resume does not match the saved request')
        capsule = self.fabric._chat_capsule(capsule_id)
        self._start(capsule.capsule_id, self.accepted_notice(self._input(self._events(capsule, request_id))))
        return {'capsule_id': capsule_id, 'request_id': request_id, 'model_backup_id': model_backup_id,
                'status': 'resume_requested'}

    def threads(self):
        with self._lock:
            return tuple(item for item in self._threads if item.is_alive())

    def request_stop(self):
        self._stop.set()

    def prepare_start(self):
        self._stop.clear()
