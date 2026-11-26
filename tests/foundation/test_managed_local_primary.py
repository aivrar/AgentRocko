"""Persistent native-primary choice without implicit loads or caller leakage."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.harness_bootstrap import model_harness_from_environment
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.harness_settings import HarnessSettingsStore, defaults, normalize_settings, startup_environment
from agent_rocko.inference_model_fleet import InferenceModelFleetExecutionBinding, InferenceModelFleetGenerationChanged
from agent_rocko.local_primary import LOCAL_PRIMARY_ENV, LocalPrimaryExecutor
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from .test_endpoint_configuration_service import manager, context
from .test_harness_bootstrap import _configure
from .test_inference_model_fleet import _configuration
from .test_model_harness_runtime import FakeExecutor, _session


def settings():
    return {**defaults(), 'provider_limits': {'agent-rocko-local': 2},
            'primary_local_setup': replace(_configuration(18561), context_tokens=16384).as_dict()}


class Fleet:
    def __init__(self, configuration):
        self.config = configuration
        self.binding = None
        self.calls = []
        self.provider = FakeExecutor('agent-rocko-local', configuration.served_model_id,
                                     ['Local answer', 'Other answer'], port=configuration.port)

    def status(self, instance_id, *, probe_health):
        assert instance_id == self.config.instance_id and probe_health is False
        if self.binding is None:
            raise KeyError(instance_id)
        return dict(configuration_sha256=self.binding.configuration_sha256, state='ready',
                    published=True, active_health=True, worker_generation=self.binding.worker_generation,
                    active_invocation_count=0, available_capacity=self.config.capacity)

    def execution_binding(self, reference):
        assert reference == self.config.route_ref
        if self.binding is None:
            raise InferenceModelFleetGenerationChanged('not loaded')
        return self.binding

    def ready(self):
        self.binding = InferenceModelFleetExecutionBinding(self.config.route_ref, self.config.instance_id,
            7, self.config.semantic_sha256, self.provider.route, 3072)

    def infer(self, reference, request, **options):
        assert reference == self.config.route_ref
        if options['expected_worker_generation'] != self.binding.worker_generation:
            raise InferenceModelFleetGenerationChanged('changed before execution')
        assert options['expected_configuration_sha256'] == self.config.semantic_sha256
        self.calls.append(options)
        return SimpleNamespace(result=self.provider.execute(request))


def test_saved_selection_survives_restart_and_does_not_touch_the_fleet(tmp_path):
    m = manager(tmp_path)
    m.load_pool()
    result = handle_endpoint_configuration(m, context(), {'action': 'endpoints.harness_save',
        'settings': settings(), 'expected_revision': 0, 'command_id': 'local-primary'})
    assert result['apply_mode'] == 'restart_required'
    saved = HarnessSettingsStore(tmp_path).snapshot()
    assert saved == result['saved']
    exported = startup_environment(saved, {})
    assert json.loads(exported[LOCAL_PRIMARY_ENV]) == settings()['primary_local_setup']
    assert exported['AR_ENABLE_MODEL_HARNESS'] == '1'
    assert exported['AR_HARNESS_WORKER_CONTEXT_TOKENS'] == '16384'
    assert not any(key.startswith('AR_HARNESS_REVIEWER_') for key in exported)
    assert m.status()['harness']['primary']['configured_local_route_ref'] == 'local.fleet-model'


@pytest.mark.parametrize('other', ['endpoint', 'cli'])
def test_primary_choices_are_mutually_exclusive(other):
    value = settings()
    if other == 'endpoint':
        value['primary_route_ref'] = 'endpoint:example'
    else:
        value['cli']['worker'] = dict(transport='codex_cli', model='configured-default',
            reasoning_effort='', context_tokens=8192, capacity=1)
    with pytest.raises(ValueError, match='either'):
        normalize_settings(value)


@pytest.mark.parametrize('override', [{'AR_HARNESS_WORKER_ENDPOINT': 'https://example.test/v1'},
                                     {LOCAL_PRIMARY_ENV: '{}', 'AR_HARNESS_WORKER_ENDPOINT': 'http://127.0.0.1:18561/v1'}])
def test_explicit_launch_choice_is_not_mixed_with_saved_local_recipe(override):
    saved = dict(revision=1, sha256='a'*64, settings=settings())
    changes = startup_environment(saved, override)
    assert LOCAL_PRIMARY_ENV not in changes
    assert not any(key.startswith('AR_HARNESS_WORKER_') for key in changes)


def test_invalid_recipe_never_commits(tmp_path):
    m = manager(tmp_path)
    value = settings()
    value['primary_local_setup']['port'] = True
    with pytest.raises(ApplicationServiceError):
        handle_endpoint_configuration(m, context(), {'action': 'endpoints.harness_save',
            'settings': value, 'expected_revision': 0, 'command_id': 'bad-local'})
    assert m.harness_settings.snapshot()['revision'] == 0


def test_primary_bootstraps_without_cli_or_loading_and_status_is_honest(tmp_path, monkeypatch):
    _configure(monkeypatch, tmp_path)
    for key in tuple(__import__('os').environ):
        if key.startswith(('AR_HARNESS_WORKER_', 'AR_HARNESS_REVIEWER_')):
            monkeypatch.delenv(key)
    configuration = _configuration(18561)
    fleet = Fleet(configuration)
    primary = LocalPrimaryExecutor(fleet, configuration)
    bootstrap = model_harness_from_environment(worker_executor=primary)
    assert bootstrap.runtime.reviewer is None and fleet.calls == []
    row = bootstrap.fixed_route_statuses()[0]
    assert row['state'] == 'needs_load' and not row['published'] and row['available_capacity'] == 0
    with pytest.raises(ModelRouteExecutionUnavailable):
        primary.bind_caller('rocko')
    fleet.ready()
    assert bootstrap.fixed_route_statuses()[0]['published']
    fleet.binding = replace(fleet.binding, configuration_sha256='0'*64)
    assert bootstrap.fixed_route_statuses()[0]['state'] == 'configuration_changed'
    with pytest.raises(ModelProviderError, match='differs'):
        primary.bind_caller('rocko')
    assert fleet.calls == []


def test_bound_calls_use_real_context_generation_and_distinct_owners(tmp_path):
    configuration = _configuration(18561)
    fleet = Fleet(configuration)
    primary = LocalPrimaryExecutor(fleet, configuration)
    fleet.ready()
    request = ModelRequest('same-request', (ModelMessage('user', 'hello'),), max_output_tokens=128)
    alice, bob = primary.bind_caller('alice'), primary.bind_caller('bob')
    assert alice.host_only_exchange is True and bob.host_only_exchange is True
    assert alice.context_tokens == bob.context_tokens == 3072
    alice.execute(request)
    bob.execute(request)
    assert fleet.calls[0]['idempotency_scope'] != fleet.calls[1]['idempotency_scope']
    with pytest.raises(ModelProviderError, match='Bind'):
        primary.execute(request)
    fleet.binding = replace(fleet.binding, worker_generation=8)
    with pytest.raises(ModelRouteExecutionUnavailable) as refused:
        alice.execute(request)
    assert refused.value.code == 'generation_changed' and len(fleet.calls) == 2


def test_h1_chat_binds_by_session_and_replay_never_reinvokes(tmp_path):
    configuration = replace(_configuration(18561), context_tokens=16384)
    fleet = Fleet(configuration)
    fleet.ready()
    fleet.binding = replace(fleet.binding, context_tokens=12288)
    primary = LocalPrimaryExecutor(fleet, configuration)
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path/'events.sqlite3'), primary, chat_max_output_tokens=128)
    first = runtime.chat(_session('alice'), request_id='hello-alice', prompt='hello')
    second = runtime.chat(_session('bob'), request_id='hello-bob', prompt='hello')
    assert first.result.content != second.result.content
    assert fleet.calls[0]['idempotency_scope'] != fleet.calls[1]['idempotency_scope']
    fleet.binding = None
    assert runtime.chat(_session('alice'), request_id='hello-alice', prompt='hello').replayed
    assert len(fleet.calls) == 2


def test_completed_h1_inference_replays_while_native_primary_is_unloaded(tmp_path):
    configuration = replace(_configuration(18561), context_tokens=16384)
    fleet = Fleet(configuration)
    fleet.ready()
    fleet.binding = replace(fleet.binding, context_tokens=12288)
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path/'events.sqlite3'), LocalPrimaryExecutor(fleet, configuration))
    request = ModelRequest('inference-alice', (ModelMessage('user', 'hello'),), max_output_tokens=128)
    outcome = runtime.infer(_session('alice'), request)
    fleet.binding = None
    assert runtime.infer(_session('alice'), request).replayed
    assert outcome.result.content == 'Local answer' and len(fleet.calls) == 1


def test_completed_recursive_call_replays_without_reloading_local_primary(tmp_path):
    from .test_recursive_operation_request_identity import _governed_runtime, _arguments
    runtime, broker = _governed_runtime(tmp_path)
    config = replace(_configuration(18561), context_tokens=16384)
    fleet = Fleet(config)
    fleet.ready()
    fleet.binding = replace(fleet.binding, context_tokens=12288)
    runtime.worker = LocalPrimaryExecutor(fleet, config)
    args = _arguments('local-recursive')
    request = runtime.recursive_resource_request(**args, owner_capsule_id='worker-one', submitted_at_ns=1000)
    receipt = broker.admit(request, now_ns=1001).receipt
    assert receipt is not None
    try:
        first = runtime.execute_borrowed_role(_session(), **args, receipt=receipt)
        fleet.binding = None
        replay = runtime.execute_borrowed_role(_session(), **args, receipt=receipt)
        assert replay.replayed and replay.result == first.result and len(fleet.calls) == 1
    finally:
        broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id='worker-one', operation_id=args['operation_id'], now_ns=1005, reason='finished')


def test_native_primary_status_validates_loaded_and_unloaded_generation(tmp_path, monkeypatch):
    from agent_rocko.inference_fleet_status import _model_route_statuses
    _configure(monkeypatch, tmp_path)
    configuration = _configuration(18561)
    fleet = Fleet(configuration)
    bootstrap = model_harness_from_environment(worker_executor=LocalPrimaryExecutor(fleet, configuration))
    fleet.ready()
    loaded = _model_route_statuses(bootstrap.fixed_route_statuses())["model-route:worker"]
    assert loaded["status_kind"] == "managed_private_worker"
    assert loaded["worker_generation"] == 7 and loaded["published"]
    stopped = dict(fleet.status(configuration.instance_id, probe_health=False),
                   state="stopped", published=False, active_health=None, available_capacity=0)
    monkeypatch.setattr(fleet, "status", lambda *args, **kwargs: stopped)
    unloaded = _model_route_statuses(bootstrap.fixed_route_statuses())["model-route:worker"]
    assert unloaded["worker_generation"] == 7 and not unloaded["published"]
    assert unloaded["capacity_state"] == "not_accepting" and unloaded["available_capacity"] == 0
