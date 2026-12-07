"""Review canonical observations without rerunning a worker or exposing other data."""
from dataclasses import replace
import hashlib
import json
import time

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus, ApplicationServiceDefinition, ApplicationServiceRegistry,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workflow_observation_evidence import observation_evidence, _gpu, _hardware_arguments
from agent_rocko.mediated_application_services import MAX_APPLICATION_SERVICE_TOOL_DEADLINE_SECONDS
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear


def scenario_with_observation(tmp_path, monkeypatch, *, context_version=None, action='hardware', extra_gpu_field=False, deadline_seconds=None):
    scenario = _Scenario(tmp_path, mode='approved', create_capsules=False)
    scenario.workloads = [row for row in scenario.workloads if row['workload_id'] in {'wa', 'ra'}]
    scenario.workloads[1]['routing_phase'] = 'operation.application-service.worker'
    calls = []
    services = ApplicationServiceRegistry()
    services.declare(ApplicationServiceDefinition('resources.read', 'Read capacity.',
                                                 required_scopes=('resources:read',)))
    gpu = dict(state='available', source='nvidia-smi', scope='visible_nvidia_devices',
               observed_at_ns=123456789, reason=None, devices=[
                   dict(id='GPU-12345678', name='Test GPU', vram_free_bytes=3 * 2**30,
                        vram_total_bytes=8 * 2**30)])
    if extra_gpu_field:
        gpu['devices'][0]['future_field'] = 'PRIVATE-EXTRA-DATA'
    def read(context, payload):
        calls.append(dict(payload))
        return dict(gpu=gpu, private_process_data='SECRET-MUST-NOT-REACH-REVIEWER')
    services.bind('resources.read', read, lambda: ApplicationCapabilityStatus(
        'resources.read', 'available', 'ready', 'verified', True,
        observed_at_unix_ns=time.time_ns()))
    services.freeze()
    scenario.fabric.reconcile_capabilities(services, refresh_source=False)
    for row in scenario.workloads:
        scenario.fabric.create_capsule(capsule_id=row['capsule_id'], parent_capsule_id='rocko',
            capsule_kind=row['role'], origin='delegated', name=row['capsule_id'],
            objective='Review saved observations.' if row['role'] == 'reviewer' else 'Read GPU capacity.',
            isolation_level='logical', project_ids=(),
            capability_ids=('resources.read',) if row['role'] == 'worker' else (),
            can_create_children=False, max_descendant_depth=0,
            command_id='create-'+row['capsule_id'], model_route_ref='model-route:'+row['role'])
    with monkeypatch.context() as patch:
        if context_version is not None:
            patch.setattr('agent_rocko.orchestration_workflow.CURRENT_WORKFLOW_CONTEXT_VERSION', context_version)
        scenario.create(max_repair_rounds=0)
    original = scenario.worker.execute
    requests = []
    def execute(request, **kwargs):
        requests.append(request)
        result = original(request, **kwargs)
        if len(requests) == 1:
            return replace(result, content='', finish_reason='tool_calls', tool_calls=(
                ModelToolCall('hardware-once', 'application_resources_read', {
                    'payload': {'action': action},
                    **({'deadline_seconds': deadline_seconds} if deadline_seconds is not None else {}),
                }),))
        return result
    scenario.worker.execute = execute
    return scenario, calls, requests


@pytest.mark.parametrize('context_version', [16, 18, 19])
@pytest.mark.parametrize('deadline_seconds', [None, 300])
def test_review_receives_exact_bound_observation_once_and_reconstructs_citation(tmp_path, monkeypatch, context_version, deadline_seconds):
    scenario, calls, requests = scenario_with_observation(
        tmp_path, monkeypatch, context_version=context_version, deadline_seconds=deadline_seconds)
    result = scenario.run()
    assert result['status'] == 'accepted', result
    dep, = scenario.reviewer.payloads[0]['dependencies']
    assert len(requests) == 2 and calls == [{'action': 'hardware'}]
    assert 'SECRET-MUST-NOT-REACH-REVIEWER' not in json.dumps(scenario.reviewer.payloads)
    receipt = result['outputs']['wa']
    if context_version < 17:
        assert 'host_observations' not in dep
        assert dep['artifact_sha256'] == receipt['artifact']['sha256']
    else:
        options = {'include_execution_deadline': context_version >= 19}
        digest, bundle = observation_evidence(scenario.fabric, receipt, **options)
        assert digest == dep['artifact_sha256'] and bundle == dep['host_observations']
        assert bundle['output_artifact_sha256'] == receipt['artifact']['sha256']
        assert bundle['instruction_authority'] is False
        if context_version < 19 and deadline_seconds is not None:
            # Old journals retain the original unpublished projection and hash.
            assert bundle['observations'] == [] and bundle['unpublished_tool_receipt_count'] == 1
            snapshot = scenario.controller._journal(scenario.workflow_id).snapshot()
            entry, = snapshot['rounds']
            saved = scenario.fabric.operation(entry['operation_id'])
            assert scenario.controller._suggestions(snapshot['config'], [(entry, saved)], strict=True)
            _clear(scenario.broker)
            return
        observation, = bundle['observations']
        assert observation['gpu']['devices'][0]['vram_free_bytes'] == 3 * 2**30
        assert bundle['tool_receipt_count'] == 1 and bundle['unpublished_tool_receipt_count'] == 0
        assert bundle['final_model_request_interval']['basis'] == 'host_observed_final_model_request_only'
        assert hashlib.sha256(json.dumps(bundle, ensure_ascii=False, sort_keys=True,
            separators=(',', ':'), allow_nan=False).encode()).hexdigest() == digest
        # The controller reconstructs review citations for suggestions and replay.
        snapshot = scenario.controller._journal(scenario.workflow_id).snapshot()
        entry, = snapshot['rounds']
        saved = scenario.fabric.operation(entry['operation_id'])
        assert scenario.controller._suggestions(snapshot['config'], [(entry, saved)], strict=True)
        with pytest.raises(ValueError, match='receipt_differs'):
            observation_evidence(scenario.fabric, {**receipt, 'attempt': receipt['attempt'] + 1}, **options)
        read = scenario.fabric.artifact_store.read
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric.artifact_store, 'read', lambda ref:
                          b'{}' if ref.sha256 == observation['result_artifact_sha256'] else read(ref))
            with pytest.raises(ValueError, match='failed verification'):
                observation_evidence(scenario.fabric, receipt, **options)
    assert scenario.run()['status'] == 'accepted' and len(calls) == 1
    _clear(scenario.broker)


@pytest.mark.parametrize('deadline_seconds', [None, 300])
def test_other_resource_action_is_not_published(tmp_path, monkeypatch, deadline_seconds):
    scenario, calls, _ = scenario_with_observation(
        tmp_path, monkeypatch, action='snapshot', deadline_seconds=deadline_seconds)
    result = scenario.run()
    assert result['status'] == 'accepted', result
    bundle = scenario.reviewer.payloads[0]['dependencies'][0]['host_observations']
    assert bundle['observations'] == [] and bundle['unpublished_tool_receipt_count'] == 1
    assert 'SECRET-MUST-NOT-REACH-REVIEWER' not in json.dumps(bundle)
    _clear(scenario.broker)


def test_gpu_projection_handles_many_devices_and_unavailable_without_private_reason():
    value = dict(state='available', source='nvidia-smi', scope='visible_nvidia_devices', reason=None,
        observed_at_ns=1, devices=[dict(id='GPU-'+str(i), name='GPU '+str(i),
            vram_free_bytes=i, vram_total_bytes=2**40) for i in range(48)])
    assert len(_gpu(value)['devices']) == 48
    with pytest.raises(ValueError):
        _gpu({**value, 'devices': value['devices'] * 2})
    assert _gpu(dict(state='unavailable', source='nvidia-smi', scope='visible_nvidia_devices',
        observed_at_ns=None, devices=[], reason='SECRET')) == dict(state='unavailable',
        source='nvidia-smi', scope='visible_nvidia_devices', observed_at_ns=None, devices=[])


def test_future_gpu_shape_is_reported_without_blocking_review_or_leaking_new_fields(tmp_path, monkeypatch):
    scenario, calls, _ = scenario_with_observation(tmp_path, monkeypatch, extra_gpu_field=True)
    result = scenario.run()
    assert result['status'] == 'accepted', result
    bundle = scenario.reviewer.payloads[0]['dependencies'][0]['host_observations']
    observation, = bundle['observations']
    assert observation['projection'] == 'unsupported_shape' and 'gpu' not in observation
    assert len(observation['result_artifact_sha256']) == 64
    assert 'PRIVATE-EXTRA-DATA' not in json.dumps(bundle)
    assert observation_evidence(scenario.fabric, result['outputs']['wa'])[1] == bundle
    assert calls == [{'action': 'hardware'}]
    _clear(scenario.broker)


@pytest.mark.parametrize('arguments', [
    {'payload': {'action': 'hardware'}, 'extra': True},
    {'payload_json': '{"action":"hardware"}'},
    {'payload': {'action': 'hardware', 'extra': True}},
    *[{'payload': {'action': 'hardware'}, 'deadline_seconds': value}
      for value in [True, 0, MAX_APPLICATION_SERVICE_TOOL_DEADLINE_SECONDS + 1, 1.5, None]],
])
def test_projection_rejects_unrecognized_envelopes_even_after_receipt_verification(arguments):
    assert not _hardware_arguments(arguments)


def test_observation_evidence_handles_more_than_16_mediated_tool_receipts_without_budget_exhaustion(tmp_path, monkeypatch):
    # Sub-orchestrator turns allow >16 mediated tool calls; 18 receipts * 8 reserved events = 144 > 128.
    monkeypatch.setattr('agent_rocko.orchestrator_fabric.mediated_model_turn_limit', lambda _binding: 24)
    scenario, calls, requests = scenario_with_observation(tmp_path, monkeypatch, action='snapshot')
    base_execute = scenario.worker.execute
    turn = 0

    def many_calls(request, **kwargs):
        nonlocal turn
        turn += 1
        result = base_execute(request, **kwargs)
        if turn <= 18:
            return replace(
                result, content='', finish_reason='tool_calls',
                tool_calls=(ModelToolCall(f'call-{turn}', 'application_resources_read',
                                          {'payload': {'action': 'snapshot'}}),),
            )
        return result

    scenario.worker.execute = many_calls
    result = scenario.run()
    assert result['status'] == 'accepted', result
    bundle = scenario.reviewer.payloads[0]['dependencies'][0]['host_observations']
    assert bundle['tool_receipt_count'] == 18
    assert bundle['unpublished_tool_receipt_count'] == 18
    assert len(calls) == 18
    _clear(scenario.broker)
