"""OW31: a catalog-aliased 'model-route:worker' primary is found by ChatModelBackups (exact ref, then selection_alias)."""
from contextlib import ExitStack
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest import mock

from agent_rocko import chat_model_backup as cmb

CLAUDE = {'route_ref': 'model-route:cli/claude', 'provider_id': 'anthropic.claude-sdk', 'model': 'opus',
          'privacy': 'remote_allowed'}
CODEX = {'route_ref': 'model-route:cli/codex', 'provider_id': 'openai.codex', 'model': 'gpt-6.2-sol',
         'privacy': 'remote_allowed'}
LOCAL = {'route_ref': 'endpoint:local', 'provider_id': 'local.lm', 'model': 'm', 'privacy': 'local_only'}


class Resolver:
    def __init__(self, rows, aliases):
        self.rows, self.aliases = rows, aliases

    def configured_model_routes(self):
        return [dict(r) for r in self.rows]

    def selection_alias(self, ref):
        return self.aliases.get(ref)


def _select(request, routes, **_):
    private = {r['route_ref'] for r in routes if r.get('privacy') != 'remote_allowed'}
    refs = [r for r in request['candidate_route_refs']
            if request['privacy'] == 'remote_allowed' or r in private]
    return {'selected_route_ref': refs[0] if refs else None,
            'candidates': [{'route_ref': r, 'reasons': []} for r in refs]}


def _wait_choice(entries, rows, *, usable, for_what, once=()):
    for row in rows:
        if row['route_ref'].startswith('model-route:cli/') and usable(row):
            return row, 30.0, 600
    return None


def _backups(resolver, cooling=0.0):
    obj = cmb.ChatModelBackups.__new__(cmb.ChatModelBackups)
    obj.fabric = SimpleNamespace(model_route_execution_resolver=resolver)
    obj._events = lambda capsule, request_id: []
    return obj


def _patched(entries, cooling=0.0):
    stack = ExitStack()
    for name, value in (('_chat_fit', lambda *a: {}), ('held_providers', lambda: set()),
                        ('require_agent_tool_support', lambda *a: None), ('select_model_route', _select),
                        ('route_ceiling', lambda *a: None), ('read_pin', lambda *a: None),
                        ('cooling_left', lambda *a: cooling)):
        stack.enter_context(mock.patch.object(cmb, name, value))
    stack.enter_context(mock.patch.object(cmb.backup_order, 'saved', lambda fabric=None, facts=None: entries))
    stack.enter_context(mock.patch.object(cmb.backup_order, 'not_waited', lambda *a, **k: None))
    stack.enter_context(mock.patch.object(cmb.backup_order, 'wait_choice', _wait_choice))
    stack.enter_context(mock.patch.object(cmb.backup_order, 'begin', lambda *a, **k: 30.0))
    stack.enter_context(mock.patch('agent_rocko.endpoint_model_pool.route_host', lambda *a: None))
    return stack


@dataclass(frozen=True)
class _Capsule:
    capsule_kind: str = 'worker'
    session: object = field(default_factory=lambda: SimpleNamespace(session_id='s'))
    model_route_ref: object = None
    capsule_id: str = 'c'


CAPSULE = _Capsule()
ALIASED = {'model-route:worker': CLAUDE['route_ref']}


def test_find_route_exact_then_alias():
    resolver = Resolver([CLAUDE, CODEX], ALIASED)
    routes = resolver.configured_model_routes()
    assert cmb.find_route(resolver, routes, CODEX['route_ref'])[1] is True
    row, exact = cmb.find_route(resolver, routes, 'model-route:worker')
    assert row['route_ref'] == CLAUDE['route_ref'] and exact is False
    assert cmb.find_route(resolver, routes, 'model-route:nope') == (None, False)


def test_next_route_aliased_primary_fails_over_remote_not_local_only():
    backups = _backups(Resolver([CLAUDE, CODEX, LOCAL], ALIASED))
    with _patched(None):
        target = backups.next_route(CAPSULE, failed_ref='model-route:worker', tried={CLAUDE['provider_id']},
                                    money=False)
    assert target['route_ref'] == CODEX['route_ref']


def test_next_route_unresolved_ref_stays_private():
    backups = _backups(Resolver([CLAUDE, CODEX, LOCAL], {}))
    with _patched(None):
        target = backups.next_route(CAPSULE, failed_ref='model-route:worker', tried=set(), money=False)
    assert target['route_ref'] == LOCAL['route_ref']


def test_next_route_local_only_primary_stays_private():
    backups = _backups(Resolver([LOCAL, CODEX, CLAUDE], {'model-route:worker': LOCAL['route_ref']}))
    with _patched(None):
        target = backups.next_route(CAPSULE, failed_ref='model-route:worker', tried={LOCAL['provider_id']},
                                    money=False)
    assert target is None


def test_steer_aliased_primary_cooling_steers_to_backup():
    backups = _backups(Resolver([CLAUDE, CODEX], ALIASED))
    with _patched(None, cooling=60.0):
        out = backups._steered(CAPSULE, 'r1', None)
    assert out.model_route_ref == CODEX['route_ref']


def test_steer_aliased_primary_not_cooling_unchanged():
    backups = _backups(Resolver([CLAUDE, CODEX], ALIASED))
    with _patched(None, cooling=0.0):
        assert backups._steered(CAPSULE, 'r1', None) is CAPSULE


def test_wait_never_selects_aliased_failed_row():
    entries = ['wait:10', 'claude', 'codex']
    backups = _backups(Resolver([CLAUDE, CODEX], ALIASED))
    ranks = {CLAUDE['route_ref']: 1, CODEX['route_ref']: 2}
    with _patched(entries), mock.patch.object(cmb.backup_order, 'rank', lambda e, row: ranks.get(row['route_ref'])), \
            mock.patch.object(cmb.backup_order, 'wait_entry', lambda e: (0, 600)):
        target = backups.next_route(CAPSULE, failed_ref='model-route:worker', tried={CLAUDE['provider_id']},
                                    money=False)
    assert target is not None and target['route_ref'] == CODEX['route_ref']
    assert 'backup_wait_until' not in target or target['route_ref'] != CLAUDE['route_ref']


def test_wait_exact_failed_login_may_still_be_waited_for():
    entries = ['wait:10', 'claude']
    backups = _backups(Resolver([CLAUDE, CODEX], {}))
    with _patched(entries), mock.patch.object(cmb.backup_order, 'rank',
                                              lambda e, row: 1 if row['route_ref'] == CLAUDE['route_ref'] else None), \
            mock.patch.object(cmb.backup_order, 'wait_entry', lambda e: (0, 600)):
        target = backups.next_route(CAPSULE, failed_ref=CLAUDE['route_ref'], tried={CLAUDE['provider_id']},
                                    money=False)
    assert target['route_ref'] == CLAUDE['route_ref'] and target['backup_wait_until'] == 30.0
