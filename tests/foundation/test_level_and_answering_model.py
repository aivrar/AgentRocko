"""Source315a (TRIAL17B): the Grok worker ran at level "high" because nothing told the lead what a level costs or
which to take, and a label named the route's own value ("account default", "sonnet") until an answer was in.

Part 1: start_change tells the lead to take a medium connection; every CLI route says the level it really sends.
Part 2: the last model each login's CLI named is kept and shown before a call or job has named one."""
import json
import os
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.chat_activity import model_activity_identity
from agent_rocko.gateway_cli_routes import GatewayCliRoutes
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
from agent_rocko.native_cli_provider import GrokCliModelAdapter
from agent_rocko.route_limits import limits_key, record_model, reported_limits, seen_model

from .test_grok_reasoning import _fake_grok


# ---- Part 1 ---------------------------------------------------------------------------------------------------------
def test_start_change_tells_the_lead_to_take_a_medium_connection_from_generation_119():
    from agent_rocko.start_change import (ROUTE_LEVEL_GUIDANCE, START_CHANGE_SCHEMA_V9, START_CHANGE_SCHEMA_V10,
                                          START_CHANGE_TOOL_ID)
    from .test_start_change import _registry
    assert 'Take a connection at medium unless the task is hard or the person asked for more.' in ROUTE_LEVEL_GUIDANCE
    assert 'reasoning_effort' in ROUTE_LEVEL_GUIDANCE and 'think much longer' in ROUTE_LEVEL_GUIDANCE
    assert not any(character.isdigit() for character in ROUTE_LEVEL_GUIDANCE), 'no numbers: they go stale'
    old, new = json.loads(json.dumps(START_CHANGE_SCHEMA_V9)), json.loads(json.dumps(START_CHANGE_SCHEMA_V10))
    for name in ('worker_route', 'reviewer_routes'):  # The lead names workers and reviewers by the same kind of field.
        before, after = old['properties'][name].pop('description'), new['properties'][name].pop('description')
        assert after == before + ROUTE_LEVEL_GUIDANCE and ROUTE_LEVEL_GUIDANCE not in before
    assert old == new, 'only those two descriptions differ'
    definition = lambda version: _registry([], discovery=version)._entries[  # noqa: E731
        START_CHANGE_TOOL_ID].definition.as_dict()
    assert definition(119)['version'] == '1.9.0' and definition(118)['version'] == '1.8.0'
    shown = lambda version: definition(version)['argument_schema']['properties']  # noqa: E731
    assert shown(119)['worker_route']['description'].endswith(ROUTE_LEVEL_GUIDANCE)
    assert shown(119)['reviewer_routes']['description'].endswith(ROUTE_LEVEL_GUIDANCE)
    assert ROUTE_LEVEL_GUIDANCE not in shown(118)['worker_route']['description']
    assert ROUTE_LEVEL_GUIDANCE not in shown(118)['reviewer_routes']['description']


def test_generation_119_is_policy_2_144_and_118_still_resolves():
    from dataclasses import replace
    from agent_rocko.harness_routing import default_harness_routing_policy
    from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
    from agent_rocko.mediated_tool_contracts import TOOL_DISCOVERY_SCHEMA_VERSIONS
    policy = default_harness_routing_policy()
    # 2.144.0 still resolves to 119.
    assert policy.version == '2.170.0' and TOOL_DISCOVERY_SCHEMA_VERSIONS[119] == TOOL_DISCOVERY_SCHEMA_VERSIONS[118]
    binding = policy.bind('operation.repository-author.worker', ModelRoute('test', 'http://127.0.0.1:8000/v1', 'model'),
                          core_system_prompt='core')
    assert tool_discovery_version_for_binding(binding) == 145  # Scoped creative-effect delegation and discovery 145.
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.169.0")) == 144
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.168.0")) == 143
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.158.0")) == 133
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.150.0')) == 125
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.148.0')) == 123
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.147.0')) == 122
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.146.0')) == 121
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.145.0')) == 120
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.144.0')) == 119
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.143.0')) == 118


def test_every_cli_route_says_the_level_it_really_sends(tmp_path):
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True)
    shown = {ref: row['reasoning_effort'] for ref, row in owner.model_route_display_metadata().items()}
    # No level is set on the four default routes; each sends the one default (Source314a) and now says so.
    assert shown == {'model-route:cli/codex': 'medium', 'model-route:cli/grok': 'medium',
                     'model-route:cli/claude': 'medium', 'model-route:cli/antigravity': 'medium'}
    with owner._lock:
        owner._rows[1]['reasoning_effort'] = 'high'
    shown = {ref: row['reasoning_effort'] for ref, row in owner.model_route_display_metadata().items()}
    assert shown['model-route:cli/grok'] == 'high' and shown['model-route:cli/codex'] == 'medium'
    names = {ref: row['display_name'] for ref, row in owner.model_route_display_metadata().items()}
    assert names['model-route:cli/grok'] == 'Grok · default model', 'the shown name is unchanged'


@pytest.mark.parametrize('index,level', [(0, ''), (0, 'high'), (1, ''), (1, 'low'), (2, ''), (2, 'high')])
def test_the_level_in_the_list_is_the_level_the_adapter_built_from_that_row_puts_on_its_command(
        tmp_path, monkeypatch, index, level):
    import agent_rocko.harness_bootstrap as harness_bootstrap
    from agent_rocko.gateway_cli_routes import default_routes, portable_adapter
    monkeypatch.setattr(harness_bootstrap, '_cli_environment', lambda *args, **kwargs: {})
    monkeypatch.setattr(harness_bootstrap, '_native_mcp_executable', lambda: None)
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True)
    with owner._lock:
        owner._rows[index]['reasoning_effort'] = level
        row = dict(owner._rows[index])
    listed = owner.model_route_display_metadata()['model-route:cli/' + row['id']]['reasoning_effort']
    adapter = portable_adapter(tmp_path, row)
    assert listed == adapter.effort_sent == (level or 'medium')


# ---- Part 2 ---------------------------------------------------------------------------------------------------------
def test_the_last_answering_model_is_kept_per_login_and_sent_model_and_written_only_when_it_changes(tmp_path):
    state = tmp_path / 'state'
    key = limits_key('grok_cli', tmp_path / 'login-a', 'configured-default')
    other = limits_key('grok_cli', tmp_path / 'login-b', 'configured-default')
    assert seen_model(state, key) is None and seen_model(None, key) is None
    assert record_model(state, key, 'grok-4.7-build') is True and seen_model(state, key) == 'grok-4.7-build'
    path = state / 'gateway' / 'route-models.json'
    before = path.stat().st_mtime_ns, path.read_bytes()
    assert record_model(state, key, 'grok-4.7-build') is False, 'the same model again writes nothing'
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before
    assert record_model(state, key, 'grok-4.6-build') is True and seen_model(state, key) == 'grok-4.6-build'
    assert seen_model(state, other) is None, 'another login learns apart'
    assert record_model(state, key, '') is False and record_model(state, key, 'x' * 257) is False
    assert record_model(state, key, 'two words') is False
    assert record_model(state, key, None) is False and seen_model(state, key) == 'grok-4.6-build'
    assert record_model(state, key, 'older', observed_at_ns=1) is False, 'an older report never replaces a newer'
    # The windows store is another file: a model entry is never read as a window.
    assert reported_limits(state, key) is None and not (state / 'gateway' / 'route-limits.json').exists()
    path.write_text('not json')
    os.utime(path, ns=(1, 1))
    assert seen_model(state, key) is None, 'an unreadable store is an empty one'


@pytest.mark.parametrize('name', ['grok 4.7', 'grok-4.7\nbuild', 'a\tb', '<b>x</b>', 'x' * 129, '', 'm\u00f6del', 'a;b',
                                  'a"b', "a'b", 'a\\b'])
def test_only_plain_model_names_are_kept_and_shown(tmp_path, name):
    # Review fix 4: a label outlives the call, so a garbled or hostile CLI line is neither stored nor read.
    state = tmp_path / 'state'
    key = limits_key('grok_cli', tmp_path / 'login-a', 'configured-default')
    assert record_model(state, key, name) is False and seen_model(state, key) is None
    assert not (state / 'gateway' / 'route-models.json').exists()
    for plain in ('grok-4.7-build', 'claude-sonnet-5-5', 'gpt-6.1-terra', 'org/model:tag@v1_2.x', 'x' * 128):
        assert record_model(state, key, plain) is True and seen_model(state, key) == plain
    # A store edited by hand (or by an older build) with such a name is read as holding nothing for that key.
    path = state / 'gateway' / 'route-models.json'
    path.write_text(json.dumps({'schema_version': 1, 'entries': {key: {'observed_model': name or ' ',
                                                                      'observed_at_ns': 5}}}))
    os.utime(path, ns=(7, 7))
    assert seen_model(state, key) is None


def _labelled(tmp_path, monkeypatch, login='login-a'):
    from agent_rocko import native_cli_provider as native
    monkeypatch.delenv('AR_HARNESS_CLI_CACHE_SESSIONS', raising=False)
    adapter, _state, calls = _fake_grok(tmp_path)
    (tmp_path / login).mkdir(exist_ok=True)
    adapter.environment = {**adapter.environment, 'GROK_HOME': str(tmp_path / login)}
    adapter.managed_sdk_state_root = tmp_path / 'state'  # Where this test's adapter keeps what it learned.
    return adapter, calls


def _executor(adapter):
    return SimpleNamespace(route=adapter.route, reasoning_effort='medium',
                           last_answering_model=adapter.last_answering_model)


def test_a_real_grok_call_teaches_the_label_the_model_that_answered(tmp_path, monkeypatch):
    # A real child process through the whole call (the fake CLI names its model "grok-test").
    adapter, calls = _labelled(tmp_path, monkeypatch)
    assert adapter.route.model == 'configured-default' and adapter.last_answering_model is None
    before = model_activity_identity(_executor(adapter))
    assert before['model'] == 'configured-default', 'nothing seen yet: the route\'s own value, shown as account default'
    result = adapter.execute(ModelRequest('label-1', (ModelMessage('user', 'Say ok'),), stream=False))
    assert result.observed_model == 'grok-test' and len([row for row in calls() if '--prompt-file' in row['argv']]) == 1
    assert adapter.last_answering_model == 'grok-test'
    live = model_activity_identity(_executor(adapter))
    assert live['model'] == 'grok-test' and live['reasoning_effort'] == 'medium' and live['provider_id'] == 'xai.grok-cli'
    # The model this call names always wins over the one last seen.
    assert model_activity_identity(_executor(adapter), observed_model='grok-next',
                                   observed_provider='xai.grok-cli')['model'] == 'grok-next'
    # Another login of the same CLI has seen nothing.
    (tmp_path / 'login-b').mkdir()
    adapter.environment = {**adapter.environment, 'GROK_HOME': str(tmp_path / 'login-b')}
    assert adapter.last_answering_model is None


def test_what_ar_sent_is_not_kept_as_an_answer_and_a_broken_store_never_fails_a_call(tmp_path, monkeypatch):
    adapter, _calls = _labelled(tmp_path, monkeypatch)
    for nothing in (None, '', 'configured-default', adapter.route.model, 17):
        adapter.note_answering_model(nothing)
    assert adapter.last_answering_model is None and not (tmp_path / 'state').exists()
    (tmp_path / 'state').write_text('a file where the state folder should be')
    adapter.note_answering_model('grok-test')  # Cannot be written: the call goes on.
    assert adapter.last_answering_model is None
    result = adapter.execute(ModelRequest('label-2', (ModelMessage('user', 'Say ok'),), stream=False))
    assert result.observed_model == 'grok-test'


def test_a_codex_call_names_no_model_so_its_route_keeps_nothing_and_shows_its_own_value(tmp_path, monkeypatch):
    # Review fix 2. The events are the real ones AR received from Codex (test_cli_reported_model.CODEX, text removed):
    # no event names a model, so the parsed result carries what AR sent, and that is not an answer.
    from agent_rocko.native_cli_provider import _codex_result
    from .test_cli_reported_model import CODEX, _lines, _process
    adapter, _calls = _labelled(tmp_path, monkeypatch)
    for sent in ('configured-default', 'gpt-6.1-terra'):
        adapter.route = ModelRoute('openai.codex-cli', 'http://127.0.0.1:1/v1', sent)
        parsed = _codex_result(_process(_lines(*CODEX)), sent)
        assert parsed.observed_model == sent
        adapter.note_answering_model(parsed.observed_model)
        assert adapter.last_answering_model is None and not (tmp_path / 'state').exists()
        identity = model_activity_identity(_executor(adapter), observed_model=parsed.observed_model,
                                           observed_provider='openai.codex-cli')
        assert identity['model'] == sent, 'a Codex label shows the route\'s own value'


def test_a_finished_call_that_named_nothing_does_not_hide_a_name_that_is_known(tmp_path, monkeypatch):
    # Review fix 3: a model equal to what AR sent is not an answer in the label either.
    adapter, _calls = _labelled(tmp_path, monkeypatch)
    adapter.note_answering_model('grok-4.7-build')
    sent = adapter.route.model
    shown = lambda observed: model_activity_identity(  # noqa: E731
        _executor(adapter), observed_model=observed, observed_provider='xai.grok-cli')
    assert shown(sent)['model'] == 'grok-4.7-build', 'the sent value came back: the name last seen shows'
    assert shown(None)['model'] == 'grok-4.7-build'
    assert shown('grok-4.8-build')['model'] == 'grok-4.8-build', 'a name this call gave always wins'
    assert shown(sent)['reasoning_effort'] == 'medium' and shown(sent)['reasoning_source'] == 'configured'


def test_a_route_with_no_login_or_no_state_root_has_no_last_model(tmp_path, monkeypatch):
    adapter, _calls = _labelled(tmp_path, monkeypatch)
    adapter.managed_sdk_state_root = None
    adapter.note_answering_model('grok-test')
    assert adapter.last_answering_model is None
    assert model_activity_identity(SimpleNamespace(route=adapter.route))['model'] == 'configured-default'


@pytest.mark.parametrize('reported', ['grok-4.7-build', None])
def test_a_saved_job_result_holds_only_what_the_job_itself_named(monkeypatch, reported):
    # Review fix 1: the model last seen on a login is for labels. It is never written into a result as observed.
    from agent_rocko import cli_job_fabric
    route = ModelRoute('openai.codex-cli', 'http://127.0.0.1:1/v1', 'configured-default')
    executor = SimpleNamespace(route=route, last_answering_model='gpt-seen', adapter=SimpleNamespace(
        last_answering_model='gpt-seen'))
    outcome = SimpleNamespace(context={'model': reported, 'usage': {}})
    result = cli_job_fabric._result(executor, ModelRequest('job-1', (ModelMessage('user', 'x'),)), 'done', 1, outcome, 3)
    assert result.observed_model == reported and result.requested_model == 'configured-default'


def test_a_finished_job_keeps_the_model_its_cli_named(tmp_path, monkeypatch):
    from agent_rocko import cli_job_runner
    adapter, _calls = _labelled(tmp_path, monkeypatch)
    noted = []
    monkeypatch.setattr('agent_rocko.model_call_record.note_job', lambda **row: noted.append(row))
    outcome = SimpleNamespace(context={'model': 'grok-4.7-build'}, ok=True)
    cli_job_runner._note_job(adapter, outcome)
    assert adapter.last_answering_model == 'grok-4.7-build' and len(noted) == 1
    cli_job_runner._note_job(adapter, SimpleNamespace(context=None, ok=False))  # Nothing named: what is known stays.
    assert adapter.last_answering_model == 'grok-4.7-build'


def test_a_claude_result_teaches_the_label_its_dated_model_under_the_key_its_window_uses(tmp_path):
    # AR sends "sonnet"; the result names the dated model. The live label then shows that, not "sonnet".
    from .test_claude_sdk_provider import _captured, messages, worker
    from .test_route_limits_reported import _adapter
    adapter = _adapter(tmp_path)
    assert adapter.route.model == 'sonnet' and adapter.last_answering_model is None
    assert model_activity_identity(_executor(adapter))['model'] == 'sonnet'
    value, _ = worker(messages())
    parsed = adapter._parse(_captured(json.dumps(value).encode()))
    assert parsed.observed_model == value['model'] != 'sonnet'
    assert adapter.last_answering_model == value['model']
    assert model_activity_identity(_executor(adapter))['model'] == value['model']
    key = limits_key('claude_agent_sdk', tmp_path / 'login-a', 'sonnet')
    assert seen_model(tmp_path / 'state', key) == value['model']
    assert reported_limits(tmp_path / 'state', key) is None, 'no window was reported, so none is kept'


def test_each_cli_keeps_its_last_model_under_its_own_transport_name():
    from agent_rocko.native_cli_provider import ANSWERING_MODEL_TRANSPORTS, CodexCliModelAdapter
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    from agent_rocko.gateway_cli_routes import TRANSPORTS
    names = {cls.provider_name: ANSWERING_MODEL_TRANSPORTS[cls.provider_name]
             for cls in (CodexCliModelAdapter, GrokCliModelAdapter, ClaudeSdkModelAdapter)}
    assert names == {'codex': 'codex_cli', 'grok': 'grok_cli', 'claude-sdk': 'claude_agent_sdk'}
    assert set(names.values()) <= set(TRANSPORTS) | {'claude_agent_sdk'}, 'the names a saved route row uses'


def test_the_route_executor_passes_the_last_model_to_the_label_through_the_real_identity(tmp_path, monkeypatch):
    # executor_passes: the label reads the route executor, which reads its adapter.
    from agent_rocko.gateway_cli_routes import _CliExecutor
    adapter, _calls = _labelled(tmp_path, monkeypatch)
    executor = _CliExecutor(None, {'id': 'grok'}, adapter, ('grok_cli', 'login'))
    assert executor.last_answering_model is None
    assert model_activity_identity(executor)['model'] == 'configured-default'
    adapter.note_answering_model('grok-4.7-build')
    assert executor.last_answering_model == 'grok-4.7-build'
    identity = model_activity_identity(executor)
    assert identity['model'] == 'grok-4.7-build' and identity['reasoning_effort'] == 'medium'
    assert identity['reasoning_source'] == 'configured'
