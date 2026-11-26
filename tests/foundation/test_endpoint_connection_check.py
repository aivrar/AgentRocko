import hashlib
import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.endpoint_model_discovery import EndpointModelDiscoveryError
from agent_rocko.model_provider import ModelExecutionResult, ModelProviderError, OpenAICompatibleModelAdapter
from .test_endpoint_model_discovery import manager, context
from .test_hosted_calls_stream import _server
from .test_model_provider import RunningServer
from .test_model_provider_deadlines import trusted_tls

SECRET = 'synthetic-connection-check-key'


def payload(**changes):
    return {'action': 'endpoints.check', 'provider_id': 'example',
            'endpoint': 'https://example.test/v1', 'credential_ref': 'example:check',
            'privacy': 'remote_allowed', 'model_ids': [], **changes}


def setup(tmp_path, monkeypatch, *, outputs=(), inventory=None, discovery_error=None, after=None):
    m = manager(tmp_path)
    m.credentials.save('example', 'check', SECRET, base_url='https://example.test/v1')
    seen = {'calls': [], 'discoveries': 0}
    inventory = inventory if inventory is not None else [{'id': 'current', 'context_tokens': 32768}]

    def discovery(credentials, ctx, **fields):
        seen['discoveries'] += 1
        if discovery_error:
            raise discovery_error
        return {'models': inventory, 'count': len(inventory), 'truncated': False}

    remaining = list(outputs)

    class Adapter:
        def __init__(self, route, **options):
            self.route = route
            self.options = options
            self.rate_limit_observation = {'source': 'response_headers', 'balance': None}

        def execute(self, request, **kwargs):
            seen['calls'].append((self.route, request, self.options))
            output = remaining.pop(0) if remaining else None
            if isinstance(output, BaseException):
                raise output
            text = request.messages[0].content.rsplit(' ', 1)[-1] if output is None else output
            if after:
                after()
            return ModelExecutionResult(request_id=request.request_id, provider_id=self.route.provider_id,
                endpoint_origin=self.route.endpoint_origin, requested_model=self.route.model,
                observed_model=self.route.model, privacy=self.route.privacy, content=text,
                finish_reason='stop', usage=None, started_at_ns=1, completed_at_ns=2,
                latency_ms=1, time_to_first_token_ms=0.5, stream_event_count=1,
                response_sha256=hashlib.sha256(text.encode()).hexdigest())

    monkeypatch.setattr('agent_rocko.endpoint_connection_check.discover_endpoint_models', discovery)
    monkeypatch.setattr('agent_rocko.endpoint_connection_check.OpenAICompatibleModelAdapter', Adapter)
    return m, seen


def test_unavailable_model_moves_to_advertised_alternative_without_saving_or_changing_primary(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch, outputs=[ModelProviderError('upstream_status', SECRET, status_code=410), None],
                    inventory=[{'id': 'retired', 'context_tokens': 32768}, {'id': 'current', 'context_tokens': 8192, 'max_output_tokens': 2048}])
    before = m.store.snapshot(), m.harness_settings.snapshot(), m.credentials.list()
    result = handle_endpoint_configuration(m, context(), payload(model_ids=['retired'], endpoint='https://example.test/v1/chat/completions'))
    assert result['verified'] and result['model'] == 'current'
    assert result['endpoint'] == 'https://example.test/v1' and result['advertised_context_tokens'] == 8192
    assert result['advertised_max_output_tokens'] == 2048
    assert result['minimum_chat_tokens'] > 8192 and result['chat_window_message'] in result['next_step']
    assert [row['diagnosis'] for row in result['attempts'] if row['status'] == 'failed'] == ['model_or_path_unavailable']
    assert len(seen['calls']) == 2 and all(row[0].endpoint == 'https://example.test/v1' for row in seen['calls'])
    assert all(row[1].max_output_tokens == 512 and row[2]['max_rate_limit_retries'] == 0 for row in seen['calls'])
    assert all(row[2]['timeout_seconds'] <= 15 for row in seen['calls'])
    assert (m.store.snapshot(), m.harness_settings.snapshot(), m.credentials.list()) == before
    assert SECRET not in json.dumps(result) and result['verification'] == 'small_inference'


def test_connection_check_verifies_an_endpoint_that_refuses_streaming(tmp_path, monkeypatch, trusted_tls):
    from agent_rocko.model_provider import ModelRoute
    from agent_rocko.model_request_context import wire_request
    from .test_model_provider import _request
    m, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setattr('agent_rocko.endpoint_connection_check.OpenAICompatibleModelAdapter', OpenAICompatibleModelAdapter)
    seen = []

    def reply(sent):
        challenge = sent['messages'][0]['content'].rsplit(' ', 1)[-1]
        return json.dumps({'model': sent['model'], 'choices': [
            {'message': {'content': challenge}, 'finish_reason': 'stop'}]}).encode()

    runner = RunningServer(_server(seen, refusal=b'{"error":"streaming is not supported"}', whole_body=reply))
    runner.server.socket = trusted_tls.wrap_socket(runner.server.socket, server_side=True)
    with runner as server:
        endpoint = f'https://127.0.0.1:{server.server_address[1]}/v1'
        result = handle_endpoint_configuration(m, context(), payload(endpoint=endpoint, credential_ref=None))

    assert result['verified'] and result['model'] == 'current' and len(result['attempts']) == 1
    assert seen == [(True, None), (False, None)]
    assert wire_request(ModelRoute('example', endpoint, 'current', 'remote_allowed'), _request()).stream


@pytest.mark.parametrize(('status', 'diagnosis'), [(401, 'account_access'), (403, 'account_access'),
                                                   (429, 'rate_limited'), (503, 'service_unavailable')])
def test_account_and_transient_failures_stop_without_trying_other_models(tmp_path, monkeypatch, status, diagnosis):
    m, seen = setup(tmp_path, monkeypatch, outputs=[ModelProviderError('upstream_status', SECRET, status_code=status)])
    result = handle_endpoint_configuration(m, context(), payload(model_ids=['first', 'second', 'third']))
    assert not result['verified'] and result['diagnosis'] == diagnosis
    assert len(seen['calls']) == 1 and result['balance'] is None and SECRET not in json.dumps(result)
    if status == 429:
        assert 'demand or account allowance' in result['next_step']


def test_constant_ok_is_not_a_matching_model_completion(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch, outputs=['OK'])
    result = handle_endpoint_configuration(m, context(), payload())
    assert not result['verified'] and result['diagnosis'] == 'model_check_answer'
    assert len(seen['calls']) == 1 and result['attempts'][0]['code'] == 'unexpected_answer'


def test_thinking_model_that_exhausts_the_small_probe_uses_a_different_candidate(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch, outputs=[ModelProviderError('output_budget_exhausted', 'no answer'), None])
    result = handle_endpoint_configuration(m, context(), payload(model_ids=['thinking', 'other']))
    assert result['verified'] and result['model'] == 'other' and len(seen['calls']) == 2
    assert result['attempts'][0]['diagnosis'] == 'model_check_budget'


def test_automatic_choices_prefer_advertised_tool_context_and_skip_tiny_specialist_windows(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch, inventory=[
        {'id': 'small-specialist', 'context_tokens': 512},
        {'id': 'other-specialist', 'context_tokens': 4000},
        {'id': 'vendor/safeguard-20b', 'context_tokens': 131072},
        {'id': 'larger-general', 'context_tokens': 131072},
        {'id': 'tool-capable', 'context_tokens': 16384, 'tool_calling': True},
    ])
    result = handle_endpoint_configuration(m, context(), payload())
    assert result['verified'] and result['model'] == 'tool-capable' and len(seen['calls']) == 1


def test_named_safety_classifier_is_not_an_automatic_general_model_but_can_be_explicit(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch, inventory=[
        {'id': 'vendor/safeguard-20b', 'context_tokens': 131072},
        {'id': 'vendor/general-20b', 'context_tokens': 131072},
    ])
    result = handle_endpoint_configuration(m, context(), payload())
    assert result['verified'] and result['model'] == 'vendor/general-20b'
    result = handle_endpoint_configuration(m, context(), payload(model_ids=['vendor/safeguard-20b']))
    assert result['verified'] and result['model'] == 'vendor/safeguard-20b'


def test_missing_inventory_allows_an_explicit_model_and_auth_discovery_does_not(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch, discovery_error=EndpointModelDiscoveryError('http_error', 'no catalog', upstream_status=404))
    result = handle_endpoint_configuration(m, context(), payload(model_ids=['documented-model']))
    assert result['verified'] and result['advertised_context_tokens'] is None and len(seen['calls']) == 1
    m, seen = setup(tmp_path/'other', monkeypatch, discovery_error=EndpointModelDiscoveryError('http_error', SECRET, upstream_status=401))
    result = handle_endpoint_configuration(m, context(), payload(model_ids=['documented-model']))
    assert result['diagnosis'] == 'account_access' and not seen['calls'] and SECRET not in json.dumps(result)


def test_failed_models_and_discovered_alternatives_are_capped_at_three(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch,
        outputs=[ModelProviderError('upstream_status', 'gone', status_code=404)]*3,
        inventory=[{'id': 'model-'+str(n), 'context_tokens': 16384} for n in range(30)])
    result = handle_endpoint_configuration(m, context(), payload())
    assert not result['verified'] and len(seen['calls']) == len(result['attempts']) == 3
    assert len({row[0].model for row in seen['calls']}) == 3 and result['max_seconds'] == 45


def test_bad_credentials_or_inputs_never_dispatch_and_busy_checks_do_not_queue(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch)
    for changes in ({'endpoint': 'https://other.test/v1'}, {'model_ids': ['a']*4},
                    {'model_ids': ['a', 'a']}, {'privacy': 'local_only'}, {'model_ids': [SECRET]}):
        with pytest.raises(ApplicationServiceError):
            handle_endpoint_configuration(m, context(), payload(**changes))
    assert not seen['calls'] and not seen['discoveries']
    assert m._connection_check_lock.acquire(blocking=False)
    try:
        with pytest.raises(ApplicationServiceError, match='Another connection check'):
            handle_endpoint_configuration(m, context(), payload())
    finally:
        m._connection_check_lock.release()


def test_cancellation_after_a_real_result_cannot_report_verified_and_releases_check_lock(tmp_path, monkeypatch):
    cancelled = [False]
    m, seen = setup(tmp_path, monkeypatch, after=lambda: cancelled.__setitem__(0, True))
    ctx = context()
    ctx.cancelled = lambda: cancelled[0]
    with pytest.raises(ApplicationServiceError, match='cancelled'):
        handle_endpoint_configuration(m, ctx, payload())
    assert len(seen['calls']) == 1 and m._connection_check_lock.acquire(blocking=False)
    m._connection_check_lock.release()


def test_credential_rotation_during_check_cannot_verify_an_old_key(tmp_path, monkeypatch):
    def rotate():
        version = m.credentials.list()[0]['version']
        m.credentials.save('example', 'check', SECRET+'-new', base_url='https://example.test/v1', expected_version=version)
    m, seen = setup(tmp_path, monkeypatch, after=rotate)
    result = handle_endpoint_configuration(m, context(), payload())
    assert not result['verified'] and result['diagnosis'] == 'credential_changed' and len(seen['calls']) == 1
    assert SECRET not in json.dumps(result)


@pytest.mark.parametrize('configured_provider', [True, False])
def test_setup_probe_uses_global_resources_and_existing_provider_limits_without_installing_pool(tmp_path, monkeypatch, configured_provider):
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    m, seen = setup(tmp_path, monkeypatch)
    empty = ResourceVector(0, 0, 0, 0, 0, {})
    total = ResourceVector(1000, 256*1024*1024, 4, 0, 0, {},
                           provider_slots_by_provider={'example': 1} if configured_provider else {})
    m.resource_broker = GlobalResourceBroker(tmp_path/'resources.sqlite3', ResourceBudget(total, empty, empty))
    result = handle_endpoint_configuration(m, context(), payload())
    assert result['verified'] and len(seen['calls']) == 1 and m.loaded_pool is None
    import sqlite3
    with sqlite3.connect(tmp_path/'resources.sqlite3') as database:
        assert database.execute("SELECT COUNT(*) FROM global_resource_workloads WHERE status='active'").fetchone()[0] == 0
        request = json.loads(database.execute('SELECT request_json FROM global_resource_workloads').fetchone()[0])
        assert request['requested']['provider_slots_by_provider'] == ({'example': 1} if configured_provider else {})
        assert request['workload_kind'] == 'verification'


@pytest.mark.parametrize('template', [
    'Please add this connection.\nEndpoint: https://api.newcompany.test/v1/chat/completions\nAPI key: ',
    'Add this new hosted endpoint https://api.newcompany.test/v1/chat/completions using API key: ',
])
def test_custom_endpoint_and_key_without_provider_are_vaulted_under_normalized_url(tmp_path, template):
    from agent_rocko.endpoint_key_intake import import_chat_keys
    from .test_hosted_endpoint_fleet import local_context
    m = manager(tmp_path)
    result = import_chat_keys(m, local_context(), template+SECRET)
    assert result['credentials'][0] == {'provider_id': 'api.newcompany.test', 'endpoint': 'https://api.newcompany.test/v1', 'credential_ref': 'api.newcompany.test:chat'}
    assert SECRET not in json.dumps(result) and 'API key:' not in result['prompt']
    assert 'endpoints.check' in result['prompt']


def test_new_provider_setup_does_not_bypass_a_configured_token_quota(tmp_path, monkeypatch):
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.global_resource_contracts import GlobalProviderQuotaLimit
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
    m, seen = setup(tmp_path, monkeypatch)
    empty = ResourceVector(0, 0, 0, 0, 0, {})
    total = ResourceVector(1000, 256*1024*1024, 4, 0, 0, {})
    limit = GlobalProviderQuotaLimit(1, 'example', 60_000_000_000, 32, 0)
    m.resource_broker = GlobalResourceBroker(tmp_path/'quota.sqlite3', ResourceBudget(total, empty, empty),
                                            provider_quota_limits={'example': limit})
    result = handle_endpoint_configuration(m, context(), payload())
    assert not result['verified'] and result['diagnosis'] == 'resources_busy'
    assert not seen['calls']


def test_launch_override_refusal_explains_that_restart_alone_cannot_apply_a_saved_budget(tmp_path, monkeypatch):
    from agent_rocko.endpoint_configuration_service import EndpointConfigurationManager
    from agent_rocko.provider_credentials import ProviderCredentialAuthority
    monkeypatch.setenv('AR_HARNESS_POOL_PROVIDER_SLOTS', '')
    m = EndpointConfigurationManager(tmp_path, ProviderCredentialAuthority(tmp_path/'keys'), provider_limits={})
    m.harness_settings.save({'schema_version': 1, 'provider_limits': {'example': 1}, 'cli': {}, 'background_slots': 1},
        expected_revision=0, command_id='save-budget', actor_id='operator')
    with pytest.raises(ApplicationServiceError, match='restarting alone will not enable'):
        handle_endpoint_configuration(m, context(), {'action': 'endpoints.update', 'expected_revision': 0, 'command_id': 'save-route',
            'route': {'route_ref': 'endpoint:new', 'provider_id': 'example', 'endpoint': 'https://example.test/v1',
                      'model': 'current', 'privacy': 'remote_allowed', 'context_tokens': 8192}})
    assert m.store.snapshot()['revision'] == 0


def test_successful_probe_clamps_oversized_report_for_chat(tmp_path, monkeypatch):
    m, seen = setup(tmp_path, monkeypatch, inventory=[{"id":"current", "context_tokens":4194304}])
    result = handle_endpoint_configuration(m, context(), payload(model_ids=["current"]))
    assert result["verified"] and len(seen["calls"]) == 1
    assert result["advertised_context_tokens"] == 4194304 and result["chat_window_tokens"] == 2097152
    assert result["chat_window_message"] is None
