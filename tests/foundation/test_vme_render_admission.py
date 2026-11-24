"""Pre-launch capacity refusals stay distinguishable from encoder failures."""
import json
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.resource_governed_native_process import (
    NativeProcessAdmissionRejected, ResourceGovernedNativeProcessRunner,
)
from tests.foundation.test_resource_governed_native_process import _broker, _request
from tests.foundation.test_vme_render_runtime import _text_render_runtime, _wait_terminal
from tests.foundation.test_vme_render_runtime import _wait_for_operation, _wait_idle
from tests.foundation.test_vme_video_encoders import runtime_fixture


def test_real_runner_refusal_is_typed_and_never_launches(tmp_path, monkeypatch):
    broker = _broker(tmp_path)
    monkeypatch.setattr(broker, 'admit', lambda *a, **k: SimpleNamespace(
        admitted=False, receipt=None, reason='insufficient_resources'))
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path/'logs')
    with pytest.raises(NativeProcessAdmissionRejected) as caught:
        runner.run(_request('denied'), [sys.executable, '-c', 'raise SystemExit(99)'], cwd=tmp_path, timeout_seconds=1)
    assert caught.value.reason_code == 'insufficient_resources'
    assert not list((tmp_path/'logs').iterdir())
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('reason,expected', [
    ('host_pressure_loading: private /path TOKEN', 'host_pressure_loading'),
    ('private /path TOKEN', 'resource_admission_rejected'),
])
def test_render_preserves_safe_admission_cause_without_claiming_encoding(tmp_path, reason, expected):
    runtime, _, saved = _text_render_runtime(tmp_path, owner_instance_id='admission-test')
    original = runtime.process_runner.run
    def run(request, arguments, **kwargs):
        if '-filter_complex_script' in arguments:
            raise NativeProcessAdmissionRejected(reason)
        return original(request, arguments, **kwargs)
    runtime.process_runner.run = run
    try:
        runtime.render({'kind':'named','name':'Title'}, expected_revision=saved['revision'],
            expected_change_token=None, operation_id='denied-render', owner_id='vme-owner',
            idempotency_key='denied-render')
        result = _wait_terminal(runtime, 'denied-render')
        assert result['state'] == 'failed'
        assert result['failure_code'] == 'vme.render.resource_admission_rejected'
        assert result['result']['diagnostic']['reason_code'] == expected
        assert not result['artifact_ids']
        assert not result['plan_descriptor'].get('encoding_attempts')
        assert 'private' not in json.dumps(result) and 'TOKEN' not in json.dumps(result)
        assert len(runtime.process_runner.calls) == 0
    finally:
        assert runtime.shutdown()['clean']


@pytest.mark.parametrize('fallback,expected', [(True,'completed'), (False,'failed')])
def test_gpu_admission_can_use_separate_cpu_admission_only_when_allowed(tmp_path, monkeypatch, fallback, expected):
    runtime, runner, saved = runtime_fixture(tmp_path, monkeypatch)
    original_load, original_run = runtime.project_loader, runner.run
    rejected_ids = []
    def load(selector):
        result = original_load(selector)
        result['project']['output']['cpu_fallback'] = fallback
        return result
    def run(request, arguments, **kwargs):
        if '-filter_complex_script' in arguments and 'h264_nvenc' in arguments:
            rejected_ids.append(request.request_id)
            raise NativeProcessAdmissionRejected('insufficient_resources')
        return original_run(request, arguments, **kwargs)
    runtime.project_loader, runner.run = load, run
    try:
        runtime.probe_encoders()
        runtime.render({'kind':'named','name':'Title'}, expected_revision=saved['revision'],
            expected_change_token=None, operation_id='gpu-denied', owner_id='vme-owner',
            idempotency_key='gpu-denied')
        result = _wait_terminal(runtime, 'gpu-denied')
        assert result['state'] == expected
        assert result['plan_descriptor']['admission_rejections'] == [
            {'encoder':'h264_nvenc','reason_code':'insufficient_resources'}]
        renders=[call for call in runner.calls if '-filter_complex_script' in call]
        assert len(renders) == int(fallback)
        if fallback:
            assert 'libx264' in renders[0]
            assert len(result['plan_descriptor']['encoding_attempts']) == 1
            assert result['plan_descriptor']['encoding']['fallback_reason']
            admitted_cpu = [r for r in runner.requests if r.operation_id == 'gpu-denied' and not r.requested.vram_bytes_by_device]
            assert all(r.request_id not in rejected_ids for r in admitted_cpu)
        else:
            assert result['failure_code'] == 'vme.render.resource_admission_rejected'
    finally:
        assert runtime.shutdown()['clean']


def test_output_probe_refusal_keeps_recovery_fence_and_safe_reason(tmp_path):
    runtime, _, saved = _text_render_runtime(tmp_path, owner_instance_id='probe-admission-test')
    original = runtime.process_runner.run
    def run(request, arguments, **kwargs):
        if '-show_streams' in arguments and 'vme-render-' in arguments[-1]:
            raise NativeProcessAdmissionRejected('host_pressure_loading: private')
        return original(request, arguments, **kwargs)
    runtime.process_runner.run = run
    try:
        runtime.render({'kind':'named','name':'Title'}, expected_revision=saved['revision'],
            expected_change_token=None, operation_id='probe-denied', owner_id='vme-owner',
            idempotency_key='probe-denied')
        _wait_for_operation(runtime, 'probe-denied', lambda r: r['state'] == 'indeterminate')
        _wait_idle(runtime, 'probe-denied')
        result = runtime.operation('probe-denied', 'vme-owner')
        assert result['failure_code'] == 'vme.render.persistence_indeterminate'
        assert result['result']['diagnostic']['reason_code'] == 'host_pressure_loading'
        assert 'Recover this retained output' in result['result']['diagnostic']['guidance']
        assert 'private' not in json.dumps(result)
        assert runtime._temporary_paths('probe-denied')[0].is_file()
        assert not result['artifact_ids']
        runtime.recover('probe-denied', 'vme-owner')
        _wait_for_operation(runtime, 'probe-denied',
            lambda r: r.get('failure_code') == 'vme.render.recovery_indeterminate')
        _wait_idle(runtime, 'probe-denied')
        result = runtime.operation('probe-denied', 'vme-owner')
        assert result['state'] == 'indeterminate'
        assert result['result']['diagnostic']['reason_code'] == 'host_pressure_loading'
        assert 'private' not in json.dumps(result)
        assert runtime._temporary_paths('probe-denied')[0].is_file()
        assert len([call for call in runtime.process_runner.calls if '-filter_complex_script' in call]) == 1
    finally:
        assert runtime.shutdown()['clean']
