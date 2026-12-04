"""Source218: Full auto stop switches and "Full auto never asks" (the user, 2026-11-05: "Build it, with UNLOCK")."""
import hashlib
import json
import os
import subprocess
import sys
import time
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.harness_settings import (FULL_AUTO_NEVER_ASKS_ENV, FULL_AUTO_SKIP_STOPS_ENV, PERSON_ONLY_SETTINGS,
                                          defaults, normalize_settings, startup_environment)
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.start_change import START_CHANGE_TOOL_ID
from agent_rocko.task_connection_setup import permits
from agent_rocko.task_execution_authorization import (_POLICY_VERSION, _context_text, _switches_at_start,
                                                      TaskExecutionAuthorization)
from .test_model_settings_path_guard import manager, save
from .test_task_execution_authorization import task, grant, invocation, PROMPT, USER  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear

AT = 'agent_rocko.task_execution_authorization.FULL_AUTO_SWITCHES_AT_START'
ALL = frozenset({'folder_access', 'research', 'runtime_stops', 'workspace_edits', 'write_back', 'never_asks'})
WORKSPACE = 'application.workspaces.manage'


def _snapshot(settings):
    return {"settings": settings, "revision": 1, "sha256": "0" * 64}


def test_the_switches_are_saved_settings_and_exported_only_when_chosen():
    environment = startup_environment(_snapshot(defaults()), {})
    assert FULL_AUTO_SKIP_STOPS_ENV not in environment and FULL_AUTO_NEVER_ASKS_ENV not in environment
    saved = normalize_settings({**defaults(), "full_auto_skip_stops": ["write_back", "research"],
                                "full_auto_never_asks": "UNLOCK"})
    assert saved["full_auto_skip_stops"] == ["research", "write_back"]
    environment = startup_environment(_snapshot(saved), {})
    assert environment[FULL_AUTO_SKIP_STOPS_ENV] == "research write_back"
    assert environment[FULL_AUTO_NEVER_ASKS_ENV] == "1"
    assert normalize_settings({**defaults(), "full_auto_skip_stops": []}) == normalize_settings(defaults())
    for key, bad in [("full_auto_skip_stops", None), ("full_auto_skip_stops", ["downloads"]),
                     ("full_auto_skip_stops", ["research", "research"]), ("full_auto_skip_stops", "research"),
                     ("full_auto_never_asks", "unlock"), ("full_auto_never_asks", True), ("full_auto_never_asks", "")]:
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), key: bad})


def test_the_switches_are_read_once_at_start():
    # A fresh interpreter with the exported names: the app's start. A running task can't set them later.
    environment = {**os.environ, FULL_AUTO_SKIP_STOPS_ENV: "write_back folder_access", FULL_AUTO_NEVER_ASKS_ENV: "0"}
    code = ('import agent_rocko.application_source_update as u, agent_rocko.task_execution_authorization as t; '
            'print(u.FULL_AUTO_NEVER_ASKS, sorted(t.FULL_AUTO_SWITCHES_AT_START))')
    run = lambda env: subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True,
                                     timeout=120, check=True).stdout.strip()
    assert run(environment) == "False ['folder_access', 'write_back']"
    assert run({**environment, FULL_AUTO_NEVER_ASKS_ENV: "1"}) == "True " + str(sorted(ALL))
    assert _switches_at_start({FULL_AUTO_SKIP_STOPS_ENV: "write_back downloads"}) == {'write_back'}
    assert _switches_at_start({}) == frozenset()


@pytest.mark.parametrize('key,on', [("safety_self_install", True), ("full_auto_skip_stops", ["write_back"]),
                                    ("full_auto_never_asks", "UNLOCK")])
def test_a_model_cannot_change_a_person_only_setting_under_a_grant_but_the_person_can(tmp_path, key, on):
    m = manager(tmp_path)
    before = m.harness_settings.snapshot()
    with pytest.raises(ApplicationServiceError) as caught:
        save(m, {**defaults(), key: on}, before["revision"], "model-on", model=True, grant=True)
    assert caught.value.status == 403 and caught.value.code == "models.endpoints.person_approval_required"
    assert PERSON_ONLY_SETTINGS[key] in str(caught.value)
    assert m.harness_settings.snapshot() == before
    person = save(m, {**defaults(), key: on}, before["revision"], "person-on")
    kept = save(m, {**defaults(), key: on, "model_timeout_seconds": 240}, person["saved"]["revision"],
                "model-keeps-it", model=True)  # Other changes keep the person's choice.
    assert kept["saved"]["settings"][key] == (sorted(on) if isinstance(on, list) else on)
    with pytest.raises(ApplicationServiceError):
        save(m, {**defaults(), "model_timeout_seconds": 240}, kept["saved"]["revision"], "model-off", model=True,
             grant=True)


@pytest.mark.parametrize('change', [{'full_auto_skip_stops': ['write_back']}, {'full_auto_never_asks': 'UNLOCK'}])
def test_connection_setup_never_saves_a_switch(change):
    settings = {'schema_version': 1, 'provider_limits': {'other': 2}, 'cli': {}, 'background_slots': None,
                'primary_route_ref': None}
    snapshot = {'credentials': [], 'routes': {'revision': 2, 'routes': []},
                'harness': {'revision': 3, 'settings': settings}}
    assert not permits({'action': 'endpoints.harness_save', 'settings': {**deepcopy(settings), **change},
                        'expected_revision': 3}, snapshot)


def test_never_asks_lets_a_task_install_the_floor_too(monkeypatch):
    from agent_rocko import application_source_update as update
    changes = [dict(action='replace', path='src/agent_rocko/harness_settings.py'),
               dict(action='replace', path='src/agent_rocko/production_self_build.py')]
    assert update.held_for_user(changes) == sorted(row['path'] for row in changes)
    monkeypatch.setattr(update, 'FULL_AUTO_NEVER_ASKS', True)
    assert update.held_for_user(changes) == []


def _in_worker(task, check):
    scenario, runtime, authority = task
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            check(scenario, document, authority)
            seen.append(True)
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert seen == [True]
    _clear(scenario.broker)


@pytest.mark.parametrize('at_grant,at_call,expected', [
    (frozenset(), frozenset(), False),            # The default: the person's card.
    ({'write_back'}, {'write_back'}, True),       # The person's switch.
    (frozenset(), {'write_back'}, False),         # Turned on after this message: its grant never recorded it.
    ({'write_back'}, frozenset(), False),         # Turned off and restarted: the stop is back.
    ({'folder_access'}, {'folder_access'}, False),  # Another stop's switch doesn't lift it.
    (ALL, ALL, True)])                            # Full auto never asks.
def test_write_back_runs_without_asking_only_with_its_switch(task, monkeypatch, at_grant, at_call, expected):
    monkeypatch.setattr(AT, frozenset(at_grant))
    grant(task, maximum=4)
    monkeypatch.setattr(AT, frozenset(at_call))

    def check(scenario, document, authority):
        for action in ('write_back', 'write_back_undo'):
            call = invocation(scenario, document, action, WORKSPACE)
            approval = authority.authorize(call)
            assert (approval is not None) is expected, action
            if approval is not None:
                assert TaskExecutionAuthorization(task[1]).authorize(call, previous=approval) == approval
    _in_worker(task, check)


def test_a_saved_approval_stops_replaying_once_the_switch_is_off(task, monkeypatch):
    monkeypatch.setattr(AT, frozenset({'runtime_stops'}))
    grant(task, maximum=4)

    def check(scenario, document, authority):
        call = invocation(scenario, document, 'stop', 'application.comfy.manage')
        approval = authority.authorize(call)
        assert approval is not None
        monkeypatch.setattr(AT, frozenset())
        with pytest.raises(MediatedToolPermissionDenied, match='Runtime-wide stop'):
            authority.authorize(call, previous=approval)
        assert authority.authorize(invocation(scenario, document, 'unload', 'application.tts.manage')) is None
    _in_worker(task, check)


@pytest.mark.parametrize('tool,action', [('application.models.hub', 'download'),
    ('application.media.hosted.effects', 'submit'), ('application.tts.manage', 'job_delete'),
    ('application.comfy.manage', 'extension_install'), (WORKSPACE, 'folder_allow')])
def test_never_asks_runs_every_card_within_the_action_limit(task, monkeypatch, tool, action):
    monkeypatch.setattr(AT, ALL)
    grant(task, maximum=1)

    def check(scenario, document, authority):
        assert authority.authorize(invocation(scenario, document, action, tool)) is not None
        with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
            authority.authorize(invocation(scenario, document, action, tool, nonce='again'))
    _in_worker(task, check)


def test_without_its_switch_every_card_stays(task, monkeypatch):
    monkeypatch.setattr(AT, frozenset({'folder_access', 'research', 'runtime_stops', 'write_back'}))
    grant(task, maximum=8)

    def check(scenario, document, authority):
        for tool, action in [('application.models.hub', 'download'), ('application.media.hosted.effects', 'submit')]:
            assert authority.authorize(invocation(scenario, document, action, tool)) is None
    _in_worker(task, check)


def test_never_asks_keeps_the_workers_redirect_and_runs_a_switched_off_copy_in(task, monkeypatch):
    monkeypatch.setenv('AR_HARNESS_FULL_AUTO_COPY_IN', '0')
    monkeypatch.setattr(AT, ALL)
    grant(task, maximum=4)

    def check(scenario, document, authority):
        assert authority.authorize(invocation(scenario, document, 'experiment_file_write', WORKSPACE)) is None
        assert 'worker' in authority.full_auto_refusal(invocation(scenario, document, 'experiment_file_write', WORKSPACE))
        assert authority.authorize(invocation(scenario, document, 'checkpoint_capture', WORKSPACE)) is not None
        call = invocation(scenario, document, 'start_change', START_CHANGE_TOOL_ID)
        call.arguments = {'command_id': 'c', 'folder': r'E:\work', 'paths': ['.']}
        assert authority.preflight_start_change(call)['effects_used'] == 1
        monkeypatch.setattr(AT, frozenset())
        assert authority.authorize(invocation(scenario, document, 'checkpoint_capture', WORKSPACE, nonce='2')) is None
        with pytest.raises(PermissionError, match='switched off'):
            authority.preflight_start_change(call)
    _in_worker(task, check)


def test_a_grant_records_its_switches_and_research_on_ticks_research(task, monkeypatch):
    scenario, _, authority = task
    assert _POLICY_VERSION >= 77
    monkeypatch.setattr(AT, frozenset({'research', 'write_back'}))
    grant(task, request='with-switches')
    authority.grant(USER, capsule_id='rocko', request_id='guided', prompt=PROMPT,
                    options={'mode': 'approval_guided', 'max_effects': 0})
    capsule = scenario.fabric._chat_capsule('rocko')
    value = authority._records(capsule, 'with-switches')[0].payload
    assert value['switches'] == ['research', 'write_back'] and value['options']['allow_public_research'] is True
    assert authority._records(capsule, 'guided')[0].payload['switches'] == []
    assert grant(task, request='with-switches')  # The same request again keeps its saved switches.
    status = authority.status(USER, capsule_id='rocko')
    assert status['never_asks'] is False and status['runs_without_asking'] == ['research', 'write_back']
    mine = next(row for row in status['grants'] if row['request_id'] == 'with-switches')
    assert mine['runs_without_asking'] == ['research', 'write_back'] and mine['allow_public_research'] is True
    assert 'write_back_undo' in authority.context_suffix(capsule, 'with-switches')
    monkeypatch.setattr(AT, frozenset())  # Off and restarted: the line goes; the box it ticked stays for this message.
    assert 'write_back_undo' not in authority.context_suffix(capsule, 'with-switches')
    assert authority.status(USER, capsule_id='rocko')['runs_without_asking'] == []


@pytest.mark.parametrize('switches', [None, ['downloads'], ['write_back', 'research'], 'never_asks'])
def test_a_grant_with_missing_or_unknown_switches_is_refused(task, switches):
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric.harness.runtime._ensure_session(capsule.session)
    now = time.time_ns()
    value = dict(schema_version=1, policy_version=77, capsule_id='rocko', request_id='requirements-user',
        prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(), options={'mode': 'full_auto', 'max_effects': 2},
        granted_by='user', granted_at_ns=now, expires_at_ns=now + 3600 * 10**9,
        **({} if switches is None else {'switches': switches}))
    correlation = authority._correlation('rocko', 'requirements-user')
    scenario.fabric.event_store.append_command(command_id=correlation, command=value,
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=correlation, events=(HarnessEventSpec('task.execution.granted', value),))
    with pytest.raises(MediatedToolPermissionDenied, match='switches differ'):
        authority._records(capsule, 'requirements-user')


def test_policy_77_names_the_switches_and_older_policies_never_do():
    plain = _context_text(32, 77)
    for version in (1, 40, 74, 76):
        assert _context_text(32, version, switches=ALL) == _context_text(32, version)
    assert plain == _context_text(32, 76) and 'without asking in Full auto' not in plain
    one = _context_text(32, 77, switches={'write_back'})
    assert one.startswith(plain) and 'write_back_undo' in one and 'unlocked' not in one and 'folder_allow)' not in one
    every = _context_text(128, 77, public_research=True, switches=ALL)
    assert 'unlocked every stop' in every and 'downloads, installs, paid services' in every
    assert len(every) <= 13_000, len(every)
