"""B1 (2026-11-16): what a CLI login near its usage limit does is one choice, with "let AR decide" judging by the
login's own pace (no fixed number). The default orders logins exactly as before; old saved on/off keep their meaning.
Real account_facts (in memory, as AR keeps them between saves) and the real choose(); only the cooling read is fixed
at zero, as the route spread's own tests do."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from agent_rocko import account_facts
from agent_rocko import cli_route_spread as spread
from agent_rocko.harness_settings import STATUS_ENV, HarnessSettingsStore, defaults, normalize_settings, startup_environment
from .test_cli_route_spread import CLAUDE, CODEX, GROK, _capsule, _routes, choose

CLAUDE_DEFAULT = NS(worker=NS(route=NS(provider_id=CLAUDE, model='m')), reviewer=NS(route=NS(provider_id=CLAUDE)))
AGENTS = [_capsule('a', 'worker', 10, 'model-route:cli/grok'), _capsule('b', 'worker', 20, 'model-route:cli/codex')]
GROK_REF = 'model-route:cli/grok'


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(spread, 'cooling_left', lambda provider, model=None: 0)
    monkeypatch.setattr(account_facts, '_limits', {})
    monkeypatch.delenv(spread.AVOID_NEAR_LIMIT_ENV, raising=False)
    monkeypatch.delenv(STATUS_ENV, raising=False)


def _claude(utilization=None, status='allowed_warning', reset_in=3600, kind='five_hour'):
    facts = {'status': status, 'rate_limit_type': kind, 'resets_at': int(time.time()) + reset_in}
    if utilization is not None:
        facts['utilization'] = utilization
    account_facts.note_limit(CLAUDE, facts)


def _pick(monkeypatch, choice, **kwargs):
    if choice is None:
        monkeypatch.delenv(spread.AVOID_NEAR_LIMIT_ENV, raising=False)
    else:
        monkeypatch.setenv(spread.AVOID_NEAR_LIMIT_ENV, choice)
    # Codex busy; Grok saved for last; Claude (the default, never given out) near its limit.
    return choose(AGENTS, runtime=CLAUDE_DEFAULT, busy={CODEX}, last=frozenset({GROK}), **kwargs)


def test_the_four_choices_order_a_login_near_its_limit_against_the_logins_saved_for_last(monkeypatch):
    assert _pick(monkeypatch, None) is None  # Nothing known: Claude, the default, keeps its turn.
    _claude(utilization=0.9)  # Five-hour window, 80% passed, 90% used: warned, and on pace to run out.
    assert _pick(monkeypatch, None) == GROK_REF  # Default (pass_over): after everything, saved-for-last included.
    assert _pick(monkeypatch, '1') == GROK_REF  # An old saved "on" is the same.
    assert _pick(monkeypatch, 'pass_over') == GROK_REF
    assert _pick(monkeypatch, 'saved_last') is None  # Before the logins saved for last: Claude goes first.
    assert _pick(monkeypatch, 'ar_decides') == GROK_REF  # Its pace runs out before the reset.
    assert _pick(monkeypatch, 'ignore') is None
    assert _pick(monkeypatch, '0') is None  # An old saved "off" is ignore.
    assert _pick(monkeypatch, 'something-else') == GROK_REF  # Unknown: the default.


def test_let_ar_decide_keeps_a_warned_login_whose_pace_lasts_and_ignores_stale_facts(monkeypatch):
    _claude(utilization=0.5)  # Warned, but 50% used with 80% of the window passed: it lasts.
    assert account_facts.pace(CLAUDE) == 'lasts'
    assert _pick(monkeypatch, 'ar_decides') is None  # The warning alone does not move it.
    assert _pick(monkeypatch, None) == GROK_REF  # The default still passes it over, as before.
    seen = account_facts._limits[CLAUDE]['five_hour']
    account_facts._limits[CLAUDE]['five_hour'] = {**seen, 'utilization': 0.95,
                                                  'seen_at': time.time() - account_facts.recheck_seconds() - 1}
    assert account_facts.pace(CLAUDE) is None and account_facts.notes(CLAUDE)  # Older than the recheck: shown only.
    assert _pick(monkeypatch, 'ar_decides') is None


def test_let_ar_decide_counts_a_warning_with_no_pace_and_a_used_up_window(monkeypatch):
    _claude()  # Warned, no share used known.
    assert account_facts.pace(CLAUDE) == 'warned' and _pick(monkeypatch, 'ar_decides') == GROK_REF
    account_facts._limits.clear()
    _claude(status='rejected', kind='seven_day', reset_in=86400)
    assert account_facts.pace(CLAUDE) == 'runs_out'


def test_the_pace_of_codex_and_grok_windows_from_their_usage_read():
    now = time.time()
    # Grok's weekly window, half passed: 60% used runs out first; 40% lasts.
    account_facts.note_limit(GROK, {'status': 'allowed', 'utilization': 0.6, 'window_minutes': 10080,
                                    'rate_limit_type': 'seven_day', 'resets_at': int(now + 3.5 * 86400)})
    assert account_facts.pace(GROK, now=now) == 'runs_out'
    account_facts.note_limit(GROK, {'status': 'allowed', 'utilization': 0.4, 'window_minutes': 10080,
                                    'rate_limit_type': 'seven_day', 'resets_at': int(now + 3.5 * 86400)})
    assert account_facts.pace(GROK, now=now) == 'lasts'
    account_facts.note_limit(CODEX, {'status': 'allowed', 'utilization': 0.1, 'window_minutes': 300,
                                     'rate_limit_type': 'five_hour', 'resets_at': int(now + 3 * 3600)})
    assert account_facts.pace(CODEX, now=now) == 'lasts'  # 40% passed, 10% used.
    assert account_facts.pace('nobody') is None


def test_the_choice_is_named_on_the_new_agent_s_route_row(monkeypatch):
    monkeypatch.setenv(spread.AVOID_NEAR_LIMIT_ENV, 'saved_last')
    facts = {}
    spread.choose(role='worker', routes=_routes(), statuses=[], capsules=AGENTS, runtime=CLAUDE_DEFAULT,
                  last=frozenset(), facts=facts)
    rows = []
    spread._chosen_row(NS(_emit=lambda **row: rows.append(row)), 'worker', {'capsule_id': 'new'}, None, facts)
    assert rows[0]['details']['near_limit_choice'] == 'saved_last'


def test_the_setting_saves_the_four_choices_and_keeps_old_values():
    for old, exported in ((True, None), (False, '0')):
        saved = normalize_settings({**defaults(), 'cli_avoid_near_limit': old})
        assert saved['cli_avoid_near_limit'] is old  # Saved as it was.
        env = startup_environment({'revision': 1, 'sha256': 'x', 'settings': saved}, {})
        assert env.get(spread.AVOID_NEAR_LIMIT_ENV) == exported
    for choice, exported in (('pass_over', None), ('saved_last', 'saved_last'), ('ar_decides', 'ar_decides'),
                             ('ignore', '0')):
        saved = normalize_settings({**defaults(), 'cli_avoid_near_limit': choice})
        env = startup_environment({'revision': 1, 'sha256': 'x', 'settings': saved}, {})
        assert env.get(spread.AVOID_NEAR_LIMIT_ENV) == exported, choice
    assert spread.AVOID_NEAR_LIMIT_ENV not in startup_environment(
        {'revision': 1, 'sha256': 'x', 'settings': defaults()}, {})  # Nothing chosen: nothing changes.
    for bad in ('later', 1, None):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), 'cli_avoid_near_limit': bad})


def test_fix8_the_choice_is_read_live_from_the_saved_settings_at_each_new_agent(tmp_path, monkeypatch):
    monkeypatch.setenv(spread.AVOID_NEAR_LIMIT_ENV, 'saved_last')  # What AR started with.
    fabric = NS(workspace_experiments=NS(database_path=Path(tmp_path) / 'workspaces' / 'experiments.sqlite3'))
    store = HarnessSettingsStore(tmp_path)
    store.save({**defaults(), 'cli_avoid_near_limit': 'ignore'}, expected_revision=0, command_id='one', actor_id='user')
    facts = {}
    assert spread.near_limit_choice(fabric, facts) == 'ignore' and facts['near_limit_from'] == 'settings'
    store.save({**defaults(), 'cli_avoid_near_limit': 'ar_decides'}, expected_revision=1, command_id='two',
               actor_id='user')
    assert spread.near_limit_choice(fabric) == 'ar_decides'  # The next new agent, no restart.
    monkeypatch.setenv(STATUS_ENV, '{"overridden": ["cli_avoid_near_limit"]}')
    assert spread.near_limit_choice(fabric) == 'saved_last'  # A start-up override still wins.


def test_fix6_the_weekly_sonnet_limit_has_its_window_and_its_words():
    now = time.time()
    account_facts.note_limit(CLAUDE, {'status': 'allowed', 'utilization': 0.9, 'rate_limit_type': 'seven_day_sonnet',
                                      'resets_at': int(now + 86400)})
    assert account_facts.pace(CLAUDE, now=now) == 'runs_out'  # 6 of 7 days passed, 90% used.
    assert account_facts._LIMIT_WORDS['seven_day_sonnet'] == 'weekly Sonnet limit'
    assert all(minutes or kind in ('overage', 'primary', 'secondary')
               for kind, (_, minutes) in account_facts._LIMIT_KINDS.items())
