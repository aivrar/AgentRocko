"""Task browser autonomy is finite and cannot reach another origin or task."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.browser_control import BrowserNavigationPolicy, BrowserNavigationRejected
from agent_rocko.task_execution_authorization import validate_execution_policy
from . import test_task_execution_authorization as support
from .test_workflow_task_requirements import create_from_user
from .test_browser_control import _runtime, _FakeFactory, _context
from agent_rocko.browser_control import build_browser_control_application_service_binding

task = support.task
ORIGIN = 'http://127.0.0.1:10190'


@pytest.mark.parametrize('target', ['https://example.com/', 'http://127.0.0.1:10191/',
                                   'ws://127.0.0.1:10190/socket'])
def test_preview_denies_other_origins_and_websockets(target):
    policy = BrowserNavigationPolicy((ORIGIN,)).for_preview([ORIGIN])
    with pytest.raises(BrowserNavigationRejected):
        policy.validate(target, policy='private_exact')
    assert policy.validate(ORIGIN + '/game', policy='private_exact').origin == ORIGIN
    for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        with pytest.raises(BrowserNavigationRejected):
            policy.validate_request_method(method)
    policy.validate_request_method('GET')
    # Ordinary explicitly approved browsing keeps its previous method policy.
    BrowserNavigationPolicy((ORIGIN,)).validate_request_method('POST')


def test_preview_network_interceptors_block_mutations_and_socket_tunnels():
    from agent_rocko.browser_control import _PlaywrightSessionDriver
    driver = _PlaywrightSessionDriver.__new__(_PlaywrightSessionDriver)
    driver._policy = BrowserNavigationPolicy((ORIGIN,)).for_preview([ORIGIN])
    driver._active_policy = 'private_exact'
    driver._route_blocks = []
    driver._record = lambda item: None
    actions = []
    route = SimpleNamespace(continue_=lambda: actions.append('allowed'),
                            abort=lambda *args: actions.append('blocked'))
    driver._route_request(route, SimpleNamespace(url=ORIGIN + '/game.js', method='GET'))
    driver._route_request(route, SimpleNamespace(url=ORIGIN + '/delete', method='POST'))
    socket = SimpleNamespace(url='ws://127.0.0.1:10190/tunnel',
        connect_to_server=lambda: actions.append('socket-connected'),
        close=lambda **kwargs: actions.append('socket-blocked'))
    driver._route_web_socket(socket)
    assert actions == ['allowed', 'blocked', 'socket-blocked']


@pytest.mark.parametrize('origins', [[], ['https://example.com'], ['http://localhost:8080'],
    [ORIGIN, ORIGIN], [ORIGIN + '/admin'], ['http://192.168.1.2:8080']])
def test_invalid_browser_grant_does_not_add_authority(origins):
    with pytest.raises(ValueError):
        validate_execution_policy({'mode': 'full_auto', 'max_effects': 4, 'browser_origins': origins})


def test_preview_cannot_expand_startup_allowlist_and_publishes_birth_identity(tmp_path):
    runtime = _runtime(tmp_path, _FakeFactory())
    handler = build_browser_control_application_service_binding(runtime).handler
    try:
        with pytest.raises(Exception, match='configured private'):
            handler(_context(), {'action': 'session.open', 'preview_origins': ['http://127.0.0.1:10191']})
        assert not runtime.list_sessions(_context())['sessions']
        session = handler(_context(), {'action': 'session.open', 'preview_origins': [ORIGIN]})
        assert session['preview_origins'] == [ORIGIN]
        assert session['created_request_id'] == _context().request_id
        with pytest.raises(Exception, match='outside this local preview'):
            handler(_context(), {'action': 'navigate', 'session_id': session['session_id'],
                'url': 'http://127.0.0.1:10191/', 'navigation_policy': 'private_exact', 'confirm_private': True})
    finally:
        assert runtime.stop_all()['clean']


@pytest.mark.parametrize('failure', ['limit', 'expired', 'revoked', 'no_opt_in', 'other_origin'])
def test_local_browser_shares_original_action_limit_expiry_and_revocation(task, monkeypatch, failure):
    scenario, runtime, authority = task
    options = {'mode': 'full_auto', 'max_effects': 1}
    if failure != 'no_opt_in':
        options['browser_origins'] = [ORIGIN]
    authority.grant(support.USER, capsule_id='rocko', request_id='requirements-user',
                    prompt=support.PROMPT, options=options)
    create_from_user(scenario, runtime, support.PROMPT)
    original, checked = scenario.worker.reply, []
    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            inv = support.invocation(scenario, document, action='session.open',
                tool='application.browser.control.effects')
            inv.arguments = {'payload_json': json.dumps({'action': 'session.open',
                'preview_origins': [ORIGIN if failure != 'other_origin' else 'http://127.0.0.1:10191']})}
            approval = authority.authorize(inv)
            if failure in {'no_opt_in', 'other_origin'}:
                assert approval is None
            else:
                assert approval is not None
                assert authority.authorize(inv, previous=approval) == approval
                if failure == 'revoked':
                    authority.revoke(support.USER, capsule_id='rocko', request_id='requirements-user')
                if failure == 'expired':
                    monkeypatch.setattr('agent_rocko.task_execution_authorization.time',
                        SimpleNamespace(time_ns=lambda: approval.expires_at_ns))
                with pytest.raises(support.MediatedToolPermissionDenied):
                    authority.authorize(support.invocation(scenario, document, nonce='another'))
            checked.append(True)
        return original(document)
    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted' and checked == [True]
    support._clear(scenario.broker)


def test_real_chat_uses_recorded_session_birth_and_cannot_borrow_another_task(tmp_path):
    from agent_rocko.application_services import (
        ApplicationServiceBinding, ApplicationServiceContext, ApplicationPrincipal,
        build_application_service_registry)
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.task_browser_permissions import permits
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    worker = _ToolExecutor([])
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    browser = _runtime(tmp_path / 'browser', _FakeFactory())
    binding = build_browser_control_application_service_binding(browser)
    opened, ownership_checks, probe_ids = [], [], []
    def handler(context, payload):
        result = binding.handler(context, payload)
        if payload['action'] == 'session.open':
            opened.append(result)
        elif payload['action'] == 'session.list':
            probe_ids.append(context.request_id)
        return result
    services = build_application_service_registry((
        *build_orchestrator_application_service_bindings(fabric),
        ApplicationServiceBinding(binding.capability_id, handler, binding.status_provider)))
    fabric.reconcile_capabilities(services, refresh_source=False)
    original = worker.execute
    def execute(request, **kwargs):
        index = len(worker.requests)
        if index == 0:
            response = ('', (ModelToolCall('schema', 'tool_schema',
                {'tool_id': 'application.browser.control.effects'}),))
        elif index == 1:
            response = ('', (ModelToolCall('open', 'application_browser_control_effects',
                {'payload': {'action': 'session.open', 'preview_origins': [ORIGIN]}}),))
        elif index in (2, 3):
            session = opened[0]
            context = ApplicationServiceContext('ownership-check',
                ApplicationPrincipal.internal('capsule/rocko', ('browser:control',)))
            # Same agent + same origins, but no reservation from this other
            # task: the real canonical open receipt cannot establish authority.
            assert not permits(fabric, context, {'action': 'snapshot',
                'session_id': session['session_id']}, {'browser_origins': [ORIGIN]}, set())
            ownership_checks.append(True)
            response = ('', (ModelToolCall('action-' + str(index), 'application_browser_control_effects',
                {'payload': {'action': 'snapshot' if index == 2 else 'session.close',
                             'session_id': session['session_id']}}),))
        else:
            response = ('Local preview checked and closed.', ())
        worker.responses.append(response)
        return original(request, **kwargs)
    worker.execute = execute
    try:
        result = services.invoke('orchestrators.chat', ApplicationServiceContext('send', support.USER),
            {'action': 'send', 'capsule_id': 'rocko', 'request_id': 'preview-task',
             'prompt': 'Check the isolated local app preview.', 'stream': False,
             'execution_policy': {'mode': 'full_auto', 'max_effects': 4, 'browser_origins': [ORIGIN]}})
        assert result.ok, result.as_dict()
        assert ownership_checks == [True, True], result.as_dict()
        assert not browser.list_sessions(_context('capsule/rocko'))['sessions']
        status = fabric.task_execution_authority.status(support.USER, capsule_id='rocko')
        assert status['grants'][0]['effects_used'] == 3
        assert len(worker.requests) == 5
        assert len(probe_ids) >= 4 and len(set(probe_ids)) == len(probe_ids)
    finally:
        # A failed assertion can leave an exact pending approval in this fixture.
        fabric.cancel_chat(capsule_id='rocko', request_id='preview-task')
        assert browser.stop_all()['clean']
        support._clear(broker)
