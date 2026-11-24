"""Idle reads and static previews explain recovery without starting work."""
from types import SimpleNamespace

import pytest

from .test_creator_production import production
from .test_tts_application_services import _Runtime, _context, _registry


@pytest.mark.parametrize('action', ['status', 'workers'])
@pytest.mark.parametrize('managed', [False, True])
def test_idle_speech_read_explains_only_available_recovery(tmp_path, action, managed):
    class IdleRuntime(_Runtime):
        gateway_running = False

        def status(self):
            return SimpleNamespace(running=False, ready=False)

    starts = []
    registry, _artifacts, operations = _registry(
        tmp_path, IdleRuntime(1),
        runtime_starter=(lambda context: starts.append(context.request_id)) if managed else None,
    )
    result = registry.invoke('tts.manage', _context(), {'action': action})
    assert result.status == 503 and result.error_code == 'tts.runtime_unavailable'
    assert starts == []
    assert ('action connect' in result.error_message) is managed
    assert ('action load' in result.error_message) is managed
    assert 'gateway_logs' in result.error_message or managed
    # Reads have not reserved an effect or created a model operation.
    assert operations.enumerate_current(limit=1) == ()


def test_existing_production_preview_discloses_unverified_readiness(tmp_path):
    runtime, provider, manager, render, _projects, context, request = production(tmp_path)
    request['plan']['setup'] = {'mode': 'existing'}
    preview = runtime.preview(context, {'plan': request['plan']})
    assert any('does not verify worker readiness' in warning for warning in preview['warnings'])
    assert preview['starts_process'] is False and preview['provider_calls'] is False
    assert not provider.jobs and not render.calls and not manager.calls
    runtime.shutdown()
    runtime.speech.shutdown()
