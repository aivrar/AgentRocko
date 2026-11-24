"""Actor authority, known-prompt reconciliation and no-submit lifetime fences."""
from dataclasses import replace
import copy
import threading

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_symbolic_compiler import compile_comfy_symbolic_plan
from .test_comfy_api import WORKFLOW, _server
from .test_comfy_symbolic_submission import SCHEMAS, _request
from .test_comfy_workflow_runtime import _runtime
from .test_orchestrator_fabric import _fabric


def actor(name='operator-one', event=None):
    return ApplicationServiceContext('job-control', ApplicationPrincipal.internal(name, ('comfy:invoke',)), cancel_event=event)


@pytest.mark.parametrize('action', ['cancel', 'status', 'cancel_batch', 'clear_pending', 'forget_history', 'queue', 'events'])
def test_other_principal_cannot_mutate_or_observe_job(tmp_path, action):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id='owner-job', owner_id='operator-one', idempotency_key='owner-job')
        state.running = []
        state.pending = ['prompt-runtime', 'sibling-prompt']
        if action == 'forget_history':
            state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
                '2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]}}}
            runtime.refresh('owner-job')
        before = (list(state.pending), dict(state.history))
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        payload = {'action': action}
        payload['operation_ids' if action in {'cancel_batch', 'clear_pending', 'forget_history', 'queue'} else 'operation_id'] = (
            ['owner-job'] if action in {'cancel_batch', 'clear_pending', 'forget_history', 'queue'} else 'owner-job')
        result = registry.invoke('comfy.workflows', actor('operator-two'), payload)
        assert result.status == 404, result.as_dict()
        assert state.pending == before[0] and state.history == before[1]
        assert state.prompt_count == 1 and state.interrupt_count == 0


def test_mixed_owner_batch_refuses_before_first_effect(tmp_path):
    with _server() as (state, port):
        state.prompt_ids = ['first-prompt', 'other-prompt']
        runtime, _ = _runtime(tmp_path, port)
        for name in ('operator-one', 'operator-two'):
            runtime.submit(WORKFLOW, operation_id=name, owner_id=name, idempotency_key=name)
        before = list(state.pending)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        result = registry.invoke('comfy.workflows', actor(), {'action': 'cancel_batch',
            'operation_ids': ['operator-one', 'operator-two']})
        assert result.status == 404
        assert state.pending == before and state.interrupt_count == 0


def test_human_control_requires_explicit_capsule_grant(tmp_path):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id='capsule-job', owner_id='capsule/rocko', idempotency_key='capsule-job')
        state.running = []
        state.pending = ['prompt-runtime']
        fabric = _fabric(tmp_path / 'fabric')
        fabric.grant_visibility(grant_id='human-read', subject_capsule_id='rocko', grantee_kind='user',
            grantee_id='human-operator', scope_kind='capsule', scope_id='rocko', permissions=['read_content'],
            expires_at_ns=None, command_id='human-read')
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, fabric=fabric))
        human = replace(actor(), principal=ApplicationPrincipal('human-operator', 'http', ('comfy:invoke',), True, False))
        assert registry.invoke('comfy.workflows', human, {'action': 'status', 'operation_id': 'capsule-job', 'refresh': False}).ok
        assert registry.invoke('comfy.workflows', human, {'action': 'cancel', 'operation_id': 'capsule-job'}).status == 404
        fabric.grant_visibility(grant_id='human-control', subject_capsule_id='rocko', grantee_kind='user',
            grantee_id='human-operator', scope_kind='capsule', scope_id='rocko', permissions=['control_lifecycle'],
            expires_at_ns=None, command_id='human-control')
        assert registry.invoke('comfy.workflows', human, {'action': 'cancel', 'operation_id': 'capsule-job'}).ok
        assert state.pending == [] and state.interrupt_count == 0


@pytest.mark.parametrize('symbolic', [False, True])
def test_cancel_during_runtime_preflight_never_submits(tmp_path, monkeypatch, symbolic):
    stopped = threading.Event()
    if symbolic:
        monkeypatch.setattr(ComfyPrivateApiClient, 'object_info', lambda _self: SCHEMAS)
    original = ComfyPrivateApiClient.system_stats

    def stats_then_cancel(client):
        value = original(client)
        stopped.set()
        return value

    monkeypatch.setattr(ComfyPrivateApiClient, 'system_stats', stats_then_cancel)
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        request = _request() if symbolic else {'action': 'submit', 'workflow': WORKFLOW,
            'operation_id': 'cancel-before-submit', 'idempotency_key': 'cancel-before-submit'}
        result = registry.invoke('comfy.workflows', actor(event=stopped), request)
        assert result.status == 409 and result.error_code == 'comfy.cancelled', result.as_dict()
        assert state.prompt_count == 0
        assert runtime.operation_store.enumerate_current() == ()


def test_known_prompt_recovers_one_output_after_transient_missing_observation(tmp_path):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id='transient-job', owner_id='operator-one', idempotency_key='transient-job')
        state.job = {}
        state.running = []
        state.pending = []
        assert runtime.refresh('transient-job').state == 'indeterminate'
        state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
            '2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]}}}
        waiting = runtime.wait('transient-job', owner_id='operator-one')
        assert waiting['observation']['state'] == 'completed' and waiting['refresh_required']
        completed = runtime.refresh('transient-job').as_dict()
        assert completed['state'] == 'completed' and len(completed['jobs'][0]['output_artifact_ids']) == 1
        assert runtime.refresh('transient-job').as_dict() == completed
        assert state.prompt_count == 1


def test_generation_change_cannot_recover_old_prompt_output(tmp_path):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id='old-generation', owner_id='operator-one', idempotency_key='old-generation')
        state.job = {}
        state.running = []
        state.pending = []
        assert runtime.refresh('old-generation').state == 'indeterminate'
        runtime.instances.instance = replace(runtime.instances.instance, generation=8)
        state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {}}
        final = runtime.refresh('old-generation')
        assert final.state == 'failed' and not final.as_dict()['jobs'][0]['output_artifact_ids']
        assert state.prompt_count == 1


def test_exact_symbolic_replay_does_not_require_stopped_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(ComfyPrivateApiClient, 'object_info', lambda _self: SCHEMAS)
    with _server() as (state, port):
        state.expected_prompt = compile_comfy_symbolic_plan(_request()['plan'], SCHEMAS)['workflow']
        runtime, _ = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        request = _request()
        first = registry.invoke('comfy.workflows', actor(), request)
        assert first.ok, first.as_dict()
        monkeypatch.setattr(runtime.instances, 'resolve', lambda *_args: pytest.fail('Replay must not resolve a stopped worker'))
        replay = registry.invoke('comfy.workflows', actor(), request)
        assert replay.ok and replay.result == first.result
        changed = copy.deepcopy(request)
        changed['plan']['nodes'][0]['params']['color'] += 1
        assert registry.invoke('comfy.workflows', actor(), changed).status == 409
        assert registry.invoke('comfy.workflows', actor('operator-two'), request).status == 409
        assert registry.invoke('comfy.workflows', actor(), dict(request, idempotency_key='changed')).status == 409
        assert state.prompt_count == 1
