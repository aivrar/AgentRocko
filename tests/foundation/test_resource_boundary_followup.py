"""The existing booked authority must reach effects; no second reservation."""
import ast
import logging
import sqlite3
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import uuid

import pytest

from agent_rocko import native_cli_provider as native, runtime_limits
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.creative_resource_leases import creative_activity_id, creative_resource_request
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import GlobalResourceRequest, GLOBAL_RESOURCE_SCHEMA_VERSION
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector, AdmissionClass
from agent_rocko.speech_postprocessing import speech_postprocessing_scope, SpeechPostprocessingUnavailable
from .test_native_cli_cpu_admission import _model_request
from .test_tts_application_services import _Runtime, _resource_registry, _context, tts_server  # noqa: F401


@pytest.mark.parametrize('adapter_type', [native.CodexCliModelAdapter, native.GrokCliModelAdapter, ClaudeSdkModelAdapter])
@pytest.mark.parametrize('cancelled', [False, True])
def test_mediated_native_launch_uses_exact_receipt_and_settles_activity(tmp_path, monkeypatch, adapter_type, cancelled):
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(tmp_path/'broker.sqlite3',
        ResourceBudget(ResourceVector(6000, 0, 0, 0, 0, {}), zero, zero))
    request = GlobalResourceRequest(GLOBAL_RESOURCE_SCHEMA_VERSION, 'request', 'operation',
        'workload', 'model', 'owner', AdmissionClass('batch'),
        ResourceVector(2100, 0, 0, 0, 0, {}), 100, 10000, 100, False)
    receipt = broker.admit(request, now_ns=100).receipt
    assert receipt is not None
    adapter = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    runner = SimpleNamespace(provider=adapter, workload=SimpleNamespace(
        lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
        operation_id=request.operation_id, workload_id=request.workload_id),
        tool_executor=SimpleNamespace(resource_broker=broker, clock_ns=lambda: 101),
        _limits_narrowed=lambda: False,  # Source273's per-request check; narrowing has its own tests
        _calls_sent=0)  # Source337a R1: the runner's count of calls it sent in this process
    monkeypatch.setattr(native.NativeCliModelAdapter, 'process_group_recovery_supported', property(lambda _: True))
    seen = []
    real_bound = runtime_limits.bounded_native_cpu_launch
    def bound(command, env, *, cpu_millicores, operation_id):
        assert broker.lease_view(receipt.lease_id).status == 'active'
        seen.append((cpu_millicores, operation_id))
        return real_bound(command, env, cpu_millicores=cpu_millicores, operation_id=operation_id)
    monkeypatch.setattr(native, 'bounded_native_cpu_launch', bound)
    cancel = threading.Event()
    def stop_at_launch(command, **kwargs):
        assert kwargs['process_observer'].receipt == receipt
        assert kwargs['contain_process_tree']
        assert int(kwargs['environment']['OMP_THREAD_LIMIT']) <= 2
        assert len(broker.activity_bindings(active_only=True)) == 1
        if cancelled:
            cancel.set()
        raise ModelProviderError('fixture-stop', 'No provider process needed')
    monkeypatch.setattr(native, '_run_bounded_process', stop_at_launch)
    with pytest.raises(ModelProviderError, match='No provider process needed'):
        MediatedModelToolTurnRunner._execute_provider_activity(runner, _model_request(),
            cancellation=cancel, on_stream_event=None)
    assert seen == [(2100, 'operation')]
    assert not broker.activity_bindings(active_only=True)
    assert broker.lease_view(receipt.lease_id).status == 'active'  # workload still owns it


@pytest.mark.parametrize('old_cpu', [200, 500])
def test_old_speech_booking_cannot_start_new_effect_or_lose_live_ownership(tmp_path, tts_server, old_cpu):  # noqa: F811
    registry, _, operations, authority, broker = _resource_registry(tmp_path, _Runtime(tts_server.server_port))
    now = time.time_ns()
    request = creative_resource_request(capability_id='tts.synthesize', operation_id='legacy-cpu',
        workload_kind='tts', owner_instance_id=authority.owner_instance_id,
        requested=ResourceVector(old_cpu, 0, 0, 0, 0, {}), submitted_at_ns=now)
    authority.admit(request, capability_id='tts.synthesize', activity_kind='tts_job',
        activity_id=creative_activity_id('tts.synthesize', 'legacy-cpu'), now_ns=now)
    authority.attach_external_job('legacy-cpu', 'job-1', now_ns=now+1)
    before = authority.get('legacy-cpu')
    result = registry.invoke('tts.synthesize', _context(), dict(action='submit', model='speecht5',
        operation_id='legacy-cpu', idempotency_key='legacy-attempt', request={'text':'hello'}))
    assert not result.ok and result.error_code == 'tts.resource_reservation_too_small'
    assert tts_server.submit_count == 0
    assert authority.get('legacy-cpu') == before
    assert broker.lease_view(before.receipt.lease_id).status == 'active'
    assert operations.load('tts:legacy-cpu').document['state'] == 'rejected'


def test_affinity_restore_failure_stops_chunk_before_verification_or_retry(tmp_path, monkeypatch):
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'engines/tts_server/server/tts_api_server.py').read_bytes())
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))
             and n.name in {'_process_single_chunk', 'SpeechVerificationUnavailable'}]
    calls = []
    def set_affinity(pid, cpus):
        calls.append(set(cpus))
        if len(calls) == 2:
            raise OSError('restore refused')
    monkeypatch.setattr(runtime_limits, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(runtime_limits, 'os', SimpleNamespace(
        sched_getaffinity=lambda _: set(range(8)), sched_setaffinity=set_affinity))
    inferences = []
    def infer(*a, **k):
        inferences.append(1)
        return [0.1]*20, 20
    import sys
    sf_stub = SimpleNamespace(write=lambda name,*a,**k:Path(name).write_bytes(b'audio'),
                              read=lambda _:pytest.fail('published chunk after restore failure'))
    monkeypatch.setitem(sys.modules, 'audio_processing', SimpleNamespace(post_process=lambda *a, **k: None))
    monkeypatch.setitem(sys.modules, 'soundfile', sf_stub)
    namespace = dict(Path=Path, httpx=SimpleNamespace(Client=object), uuid=uuid, time=time,
        logger=logging.getLogger(__name__), _ts=lambda:'test', OUTPUT_DIR=tmp_path,
        _infer_via_worker=infer, post_process=lambda *a:None,
        speech_postprocessing_scope=speech_postprocessing_scope,
        SpeechPostprocessingUnavailable=SpeechPostprocessingUnavailable,
        _verify_generated_chunk=lambda *a:pytest.fail('verification after restore failure'),
        job_manager=SimpleNamespace(is_cancelled=lambda _:False, update_chunk=lambda *a,**k:None),
        sf=sf_stub)
    exec(compile(ast.Module(nodes, []), 'actual-speech-chunk', 'exec'), namespace)
    result = namespace['_process_single_chunk']('kokoro', 'job', 0, 'hello', {}, {}, tmp_path,
        20, 1., 0., 0., 90, True, False, 3, object())
    assert result['error'] == 'postprocessing_unavailable' and 'restore refused' in result['reason']
    assert inferences == [1] and len(calls) == 2 and not list(tmp_path.iterdir())


@pytest.mark.parametrize('owner', ['mediated', 'recursive'])
@pytest.mark.parametrize('committed', [False, True])
def test_model_owners_retry_only_transient_stop_receipt_without_reexecuting(tmp_path, monkeypatch, owner, committed):
    if owner == 'mediated':
        from .test_mediated_tool_execution import _environment, _ScriptedProvider
        from .test_mediated_task_budget import _compose, _request
        env = _environment(tmp_path)
        broker = env.broker
        provider = _ScriptedProvider(env.binding.route, [('Saved answer', ())])
        runner = _compose(env, provider).runner
        run = lambda: runner.run(_request())
        prefix = 'mediated-provider-'
    else:
        from .test_orchestration_workflow import _Scenario
        scenario = _Scenario(tmp_path, mode='approved')
        scenario.create(max_workers=1)
        broker = scenario.broker
        run = scenario.run
        prefix = 'recursive-dispatch-'
    original = broker.confirm_activity_stopped
    calls = []
    def busy_once(**kwargs):
        if kwargs['activity_id'].startswith(prefix):
            calls.append(kwargs)
            if len(calls) == 1:
                if committed:
                    original(**kwargs)
                error = sqlite3.OperationalError('private cleanup')
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error
        return original(**kwargs)
    monkeypatch.setattr(broker, 'confirm_activity_stopped', busy_once)
    result = run()
    assert len(calls) >= 2 and calls[0] == calls[1]
    assert not broker.activity_bindings(active_only=True)
    if owner == 'mediated':
        assert result.final_result.content == 'Saved answer' and len(provider.requests) == 1
    else:
        assert result['status'] == 'accepted'
        assert len(scenario.worker.requests) == len(scenario.reviewer.requests) == 2
        assert not broker.active_leases()



def test_recursive_cleanup_preserves_timeout_and_blocks_replay_until_ownership_clear(tmp_path, monkeypatch):
    from .test_orchestration_workflow import _Scenario
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create(max_workers=1)
    def timeout(_document):
        raise ModelProviderError('timeout', 'private provider diagnostic')
    scenario.worker.reply = timeout
    stop = scenario.broker.confirm_activity_stopped
    def never_confirm(**kwargs):
        if kwargs['activity_id'].startswith('recursive-dispatch-'):
            error = sqlite3.OperationalError('private cleanup diagnostic')
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error
        return stop(**kwargs)
    monkeypatch.setattr(scenario.broker, 'confirm_activity_stopped', never_confirm)
    result = scenario.run()
    assert result['status'] == 'cleanup_required'
    state = scenario.controller._journal(scenario.workflow_id).snapshot()
    operation = scenario.fabric._operation_authority(state['rounds'][0]['operation_id']).snapshot()
    assert any(item.failure_reason == 'executor_error:timeout' for item in operation.workloads)
    assert scenario.broker.activity_bindings(active_only=True), 'unconfirmed activity must retain capacity'
    calls = len(scenario.worker.requests)
    assert calls > 0
    assert scenario.run()['status'] == 'cleanup_required'
    assert len(scenario.worker.requests) == calls, 'preserving timeout must not authorize replay'
