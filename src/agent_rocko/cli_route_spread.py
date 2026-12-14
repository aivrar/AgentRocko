"""Source224: spread new agents across the connected CLI logins, so one login's limit isn't spent first.

The user (2026-11-05): "i notice you seem to use it more than grok and sonnet. I want you to mix it up more".
Measured: 93% of model calls since 11-03 went to one login, because an agent created without a route inherits the
role's default (orchestrator_fabric._capsule_model_executor), and most agents are created without one.

The rule, for every login alike: when a worker or reviewer is created with no route and its role's default is a CLI
login, it gets the login that was least recently given to an agent. Only published CLI routes that take the role and
hold at least the backup floor's context count (Source276: that floor, not the default's window, since an automatic
default can report 1M while the others start at 32k); a cooling login, a busy one and (for a reviewer) its sibling workers'
logins are passed over; logins the person saved for last come after the rest. When nothing else is free the agent
inherits the default, as before. A replayed create keeps the route the agent already has.

Source332a review F11 (the user's yes): a login that reported it is near its limit (Claude's allowed_warning, whose
reset is still ahead: account_facts.near_limit) comes after every other free login, so new work goes to another free
CLI login first; it still takes work when nothing else is free. A login or route model that is held (cooling, out) is
passed over, its model's own mark included (review F2).

B1 (the user, 2026-11-16: "the user can decide dynamically? the user can AR to handle it?"): what a login near its limit
does is one choice (NEAR_LIMIT_CHOICES), read live from the saved settings once per new agent (as the logins saved
for last are) and named on the agent's route row:
- pass_over, the default and today's "on": near its limit (Claude's own warning), it goes after every other free login,
  the logins saved for last included;
- saved_last: it goes after the other free logins, before the logins saved for last;
- ar_decides: near by its own pace (account_facts.pace): a login whose pace lasts to its reset keeps its place, a
  warning alone does not move it; one that runs out first at its pace (or was warned with no pace known) goes after
  the logins saved for last too;
- ignore, today's "off": a limit's nearness makes no difference.
Old saved values keep their meaning: on (or none) is pass_over, off is ignore.

Settings: AR_HARNESS_SPREAD_CLI_WORK=0 turns it off (on by default); AR_HARNESS_CLI_SAVE_FOR_LAST lists provider IDs;
AR_HARNESS_CLI_AVOID_NEAR_LIMIT holds the near-limit choice (0: ignore; unset or 1: pass_over).
This is a scheduling choice at creation, not a lease or admission; the route's owner still admits every call.
"""
from __future__ import annotations

import os

from .gateway_cli_routes import PREFIX, PROVIDERS
from .log_failure_note import note_failure
from .model_route_cooling import left as cooling_left
from .model_route_selection import BACKUP_MINIMUM_CONTEXT_TOKENS, MAX_CANDIDATES, select_model_route

SPREAD_ENV = 'AR_HARNESS_SPREAD_CLI_WORK'
SAVE_FOR_LAST_ENV = 'AR_HARNESS_CLI_SAVE_FOR_LAST'
AVOID_NEAR_LIMIT_ENV = 'AR_HARNESS_CLI_AVOID_NEAR_LIMIT'  # Source332a review F11.
CLI_PROVIDERS = frozenset(PROVIDERS.values())
MINIMUM_CONTEXT_TOKENS = BACKUP_MINIMUM_CONTEXT_TOKENS  # The floor a backup route needs to carry on a chat.
ROLES = ('worker', 'reviewer')
FIXED_REFS = {'model-route:worker': 'worker', 'model-route:reviewer': 'reviewer'}


def spreading():
    from .harness_settings_live import live_env  # The saved setting now, by the start-up override rule.
    return (live_env(SPREAD_ENV, 'spread_cli_work') or '1') != '0'


NEAR_LIMIT_CHOICES = ('pass_over', 'saved_last', 'ar_decides', 'ignore')  # B1; the first is the default.


_UNREADABLE = object()  # The saved settings could not be read for this agent: the start values apply.


def _choice_of(value):
    """A saved or exported value as a choice. An old off (False, '0') is ignore; on (True, '1'), none or an unknown
    value is pass_over."""
    if value is False or value == '0':
        return 'ignore'
    return value if value in NEAR_LIMIT_CHOICES else 'pass_over'


def _settings_snapshot(fabric):
    from .harness_settings import HarnessSettingsStore
    return HarnessSettingsStore(fabric.workspace_experiments.database_path.parents[1]).snapshot()


def _live(fabric, field, snapshot, note, label):
    """(value, True) read live from the saved settings for this field; (None, False) when the start value applies: a
    start-up override of the field (the saved-settings status lists it), no fabric, or an unreadable store."""
    if fabric is None:
        return None, False
    try:
        from .harness_settings_live import start_override  # The one start-up override rule.
        if start_override(field):
            note(**{label: 'start_override'})
            return None, False
        if snapshot is _UNREADABLE:
            return None, False
        snapshot = _settings_snapshot(fabric) if snapshot is None else snapshot
        note(**{label: 'settings'}, **({'settings_revision': snapshot.get('revision')}
                                       if type(snapshot.get('revision')) is int else {}))
        return snapshot['settings'].get(field), True
    except Exception as noted:
        note_failure('cli_route_spread.status_read_failed',
                     "A login-spread setting's live status could not be read; its start value was used.",
                     component='cli_route_spread', error=noted, code='spread_status_unreadable', setting=field,
                     correlation={'setting': field})
        note(**{label: 'start_value'})
        return None, False


def near_limit_choice(fabric=None, facts=None, snapshot=None):
    """B1: the near-limit choice. Fix 8 (the user: "the user can decide dynamically"): read live from the saved
    settings at each new agent, as saved_for_last() is; a start-up override still wins and an unreadable store falls
    back to the value AR started with."""
    note = facts.update if isinstance(facts, dict) else (lambda **_: None)
    note(near_limit_from='start_value')
    value, live = _live(fabric, 'cli_avoid_near_limit', snapshot, note, 'near_limit_from')
    return _choice_of(value) if live else _choice_of(os.environ.get(AVOID_NEAR_LIMIT_ENV, '1'))


def avoiding_near_limit():
    return near_limit_choice() != 'ignore'


def _near_limit(provider_id, choice='pass_over'):
    try:
        if choice == 'ar_decides':  # B1: by the login's own pace.
            from .account_facts import pace
            return pace(provider_id) in ('runs_out', 'warned')
        from .account_facts import near_limit
        return near_limit(provider_id)
    except Exception as noted:
        note_failure('cli_route_spread.near_limit_read_failed',
                     "A login's near-limit status could not be read; it was not passed over for a new agent.",
                     component='cli_route_spread', error=noted, code='near_limit_unreadable',
                     correlation={'provider_id': provider_id})
        return False


def saved_for_last(fabric=None, facts=None, snapshot=None):
    """Source299 (auditor): read live from the saved settings, so a change applies to the next new agent without a
    restart. A start-up override of this setting (the saved-settings status lists it as overridden) still wins, and an
    unreadable store falls back to the value AR started with. Source338a (C): a `facts` dict is filled, for the log
    only, with where the value came from and the settings revision it was read at."""
    started = frozenset(os.environ.get(SAVE_FOR_LAST_ENV, '').split())
    note = facts.update if isinstance(facts, dict) else (lambda **_: None)
    note(save_for_last_from='start_value')
    value, live = _live(fabric, 'cli_save_for_last', snapshot, note, 'save_for_last_from')
    return frozenset(value or ()) if live else started


def _default_provider(runtime, role):
    executor = getattr(runtime, role, None)
    return getattr(getattr(executor, 'route', None), 'provider_id', None)


def _default_model(runtime, role):
    return getattr(getattr(getattr(runtime, role, None), 'route', None), 'model', None)


def _role(kind):
    return 'reviewer' if kind == 'reviewer' else 'worker'


def choose(*, role, routes, statuses, capsules, runtime, parent_capsule_id=None, last=frozenset(), facts=None,
           near=None, among=None):
    """The route a new agent of this role should take, or None to inherit the role's default. Pure. Source338a (C):
    a `facts` dict is filled with why (each login weighed, in the order taken, and the rule that picked); the answer is
    the same either way.
    markfix1: `among` (route_refs: a picture worker's marked routes) weighs only those routes, CLI or not, by the same
    order; the role default counts only by its own ref; nothing free there gives the first that would queue, else
    None (the caller refuses). None (every other agent): exactly as before."""
    facts = facts if isinstance(facts, dict) else {}
    default = _default_provider(runtime, role)
    facts.update(default_provider=default)
    if role not in ROLES or (among is None and default not in CLI_PROVIDERS
                              and not (role == 'reviewer' and default is None)):
        facts.update(rule='default_not_a_cli_login')
        return None  # The person's default isn't a CLI login: nothing to spread.
    providers = {row['route_ref']: row.get('provider_id') for row in routes}

    def provider(capsule):
        ref = capsule.model_route_ref
        if ref is None:
            return _default_provider(runtime, _role(capsule.capsule_kind))
        if ref in FIXED_REFS:  # The configured role default by name (orchestrator_application_services create).
            return _default_provider(runtime, FIXED_REFS[ref])
        return providers.get(ref)

    given = {}  # Provider -> when it was last given to an agent.
    for capsule in capsules:
        if capsule.capsule_kind in ROLES:
            key = provider(capsule)
            given[key] = max(given.get(key, 0), capsule.created_at_ns)
    avoid = set()
    if role == 'reviewer' and parent_capsule_id is not None:
        avoid = {provider(c) for c in capsules if c.parent_capsule_id == parent_capsule_id and c.capsule_kind == 'worker'}
    options = ([] if default is None else [(default, None)]) + [
        (row['provider_id'], row['route_ref']) for row in routes
        if row['route_ref'].startswith(PREFIX) and row.get('provider_id') in CLI_PROVIDERS
        and row['provider_id'] != default]  # Role, context floor, publication and capacity: select_model_route.
    if among is not None:  # markfix1: only the marked routes.
        options = [(row.get('provider_id'), row['route_ref']) for row in routes if row['route_ref'] in among]
    models = {row['route_ref']: row.get('model') for row in routes}
    models[None] = _default_model(runtime, role)
    weighed = facts.setdefault('weighed', [])
    kept = []  # Source338a (L2): the same filter, in the same order, each login's cooling read once; a label is noted.
    for p, ref in options:
        if p in avoid:
            weighed.append({'provider_id': p, 'route_ref': ref, 'left_out': 'sibling_worker_login'})
            continue
        if cooling_left(p, models.get(ref)) > 0:
            weighed.append({'provider_id': p, 'route_ref': ref, 'left_out': 'cooling'})
            continue
        kept.append((p, ref))
    options = kept
    refs = [ref for _, ref in options if ref is not None]
    # Source276: the floor a route needs to carry on, not the default's window (Source225's "an equal login holds what
    # the default holds" is false once the default reports 1M). A new agent packs to the route it gets.
    floor = MINIMUM_CONTEXT_TOKENS
    free, eligible = set(), set()
    for start in range(0, len(refs), MAX_CANDIDATES):
        batch = refs[start:start + MAX_CANDIDATES]
        batch_refs = set(batch)
        picked = select_model_route({'candidate_route_refs': batch, 'role': role,
                                     'minimum_context_tokens': floor, 'privacy': 'remote_allowed'},
                                    routes=[row for row in routes if row['route_ref'] in batch_refs],
                                    statuses=[row for row in statuses if row['route_ref'] in batch_refs])
        for row in picked['candidates']:
            if row['eligible']:
                eligible.add(row['route_ref'])
                if 'queued_invocation_count' not in row:
                    free.add(row['route_ref'])
    choice = near_limit_choice() if near is None else near  # B1: read once for this agent, and named on its row.
    facts.update(near_limit_choice=choice)
    warned = {p for p, _ in options if _near_limit(p, choice)} if choice != 'ignore' else set()  # Review F11

    def place(item):
        near, saved = item[1][0] in warned, item[1][0] in last
        first = (saved, near) if choice == 'saved_last' else (near, saved)
        return (*first, given.get(item[1][0], 0), item[0])

    order = sorted(enumerate(options), key=place)
    try:  # Source338a (L2): labels only; one that can't be made reads 'unknown' and the choice goes on.
        for _, (p, ref) in order:
            weighed.append({'provider_id': p, 'route_ref': ref, 'near_limit': p in warned,
                            'saved_for_last': p in last, 'last_given_ns': given.get(p, 0),
                            'state': 'default' if ref is None else 'free' if ref in free
                            else 'queued' if ref in eligible else 'not_eligible'})
    except Exception:
        weighed.append({'weighed': 'unknown'})
    for _, (_, ref) in order:
        if ref is None or ref in free:
            facts.update(rule='default_first_in_order' if ref is None else 'free_login_least_recently_given',
                         chosen_route_ref=ref)
            return ref  # The default itself, or the free login given out least recently.
    if among is not None:  # markfix1: a marked route that would queue, else none.
        chosen = next((ref for _, (_, ref) in order if ref in eligible), None)
        facts.update(rule='picture_route_would_queue' if chosen else 'no_picture_route', chosen_route_ref=chosen)
        return chosen
    if default is not None and default in avoid:
        # Source263: the default is a sibling's login, so inheriting it breaks independence; a login that would queue
        # (same order) is better than that, and None only when there is none.
        chosen = next((ref for _, (_, ref) in order if ref in eligible), None)
        facts.update(rule='default_is_sibling_login', chosen_route_ref=chosen)
        return chosen
    facts.update(rule='nothing_free_default_inherited', chosen_route_ref=None)
    return None  # Nothing else is free: inherit the default, as before.


def route_for_new_agent(fabric, creation, among=None):
    """The route to save on a new worker or reviewer that asked for none. A replay keeps the agent's own route.
    markfix1: `among` (a picture worker's marked routes) chooses among those only, with the spread on or off."""
    kind = creation.get('capsule_kind')
    if kind not in ROLES or (among is None and not spreading()):
        return None
    capsules = fabric.agent_graph.snapshot().capsules
    existing = next((c for c in capsules if c.capsule_id == creation.get('capsule_id')), None)
    if existing is not None:
        return existing.model_route_ref
    runtime = getattr(getattr(fabric, 'harness', None), 'runtime', None)
    resolver = getattr(fabric, 'model_route_execution_resolver', None)
    catalog, observe = getattr(resolver, 'configured_model_routes', None), getattr(resolver, 'route_statuses', None)
    if runtime is None or not callable(catalog) or not callable(observe):
        return None
    try:
        facts = {}
        try:  # One read of the saved settings for both of this agent's settings.
            snapshot = _settings_snapshot(fabric)
        except Exception as noted:
            note_failure('cli_route_spread.settings_read_failed',
                         "The saved settings could not be read for a new agent's login; the start values were used.",
                         component='cli_route_spread', error=noted, code='spread_settings_unreadable')
            snapshot = _UNREADABLE
        last = saved_for_last(fabric, facts=facts, snapshot=snapshot)
        near = near_limit_choice(fabric, facts=facts, snapshot=snapshot)
        chosen = choose(role=kind, routes=list(catalog()), statuses=list(observe()), capsules=capsules,
                        runtime=runtime, parent_capsule_id=creation.get('parent_capsule_id'), last=last, facts=facts,
                        near=near, among=among)
        _chosen_row(fabric, kind, creation, chosen, facts)
        return chosen
    except (OSError, RuntimeError, ValueError, LookupError) as error:
        # Unknown is never counted as free: inherit the default, as before, and leave a trace (Source226), so a
        # broken spread path can't silently put every new agent back on one login.
        emit = getattr(fabric, '_emit', None)
        if callable(emit):
            emit(level='WARNING', event_type='orchestrator.route_spread.fallback',
                 message='A new agent kept the default route: the route list could not be read.',
                 details={'role': kind, 'error_type': type(error).__name__}, outcome='degraded')
        return None


def _chosen_row(fabric, role, creation, chosen, facts):
    """Source338a (C): one row for a new agent's route: the login picked (None: the role's default), the rule that
    picked it, and each login weighed with why it was left out or where it stood. Typed fields only. It can't fail a
    create."""
    emit = getattr(fabric, '_emit', None)
    if not callable(emit):
        return
    try:
        emit(level='INFO', event_type='orchestrator.route_spread.chosen',
             message='A route was chosen for a new agent',
             details={'role': role, 'capsule_id': str(creation.get('capsule_id') or '')[:128],
                      'parent_capsule_id': str(creation.get('parent_capsule_id') or '')[:128] or None,
                      'chosen_route_ref': chosen, **{key: value for key, value in facts.items() if key != 'weighed'},
                      'weighed': facts.get('weighed', [])[:12]},
             outcome='chosen')
    except Exception:
        pass
