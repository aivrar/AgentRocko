from pathlib import Path

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_vme_beat_analysis import _context, _payload, _system


@pytest.mark.parametrize('release_failure', [False, True])
def test_cleanup_log_failure_cannot_skip_activity_or_owner_finalization(tmp_path, monkeypatch, release_failure):
    artifacts, source, runner, operations, _directory, runtime, binding = _system(tmp_path)
    runtime.operation_log = OperationDebugLog(tmp_path / 'diagnostic')
    emit = runtime.operation_log.emit
    unlink = Path.unlink
    release = runtime._release_resource_activity
    releases, diagnostic_failures, remaining = [], [], []
    pcm = runtime._temporary_path('vme-beat-operation-1')

    def refuse_pcm(path, *args, **kwargs):
        if path == pcm and runner.calls:
            remaining.append(path)
            raise PermissionError('owned PCM is locked')
        return unlink(path, *args, **kwargs)

    def refuse_diagnostic(**kwargs):
        if kwargs['event_type'] == 'vme.beats.cleanup_failed':
            diagnostic_failures.append(True)
            raise OSError('diagnostic volume unavailable')
        return emit(**kwargs)

    def release_activity(operation, reason):
        releases.append((operation, reason))
        if release_failure:
            raise OSError('activity store unavailable')
        return release(operation, reason)

    monkeypatch.setattr(Path, 'unlink', refuse_pcm)
    monkeypatch.setattr(runtime.operation_log, 'emit', refuse_diagnostic)
    monkeypatch.setattr(runtime, '_release_resource_activity', release_activity)
    with pytest.raises(ApplicationServiceError):
        binding.handler(_context(), _payload(source.artifact_id))
    assert diagnostic_failures == [True]
    assert len(releases) == 1 and releases[0][0] is not None
    assert runtime._active == {}
    assert len(runner.calls) == 1
    assert remaining == [pcm] and pcm.exists()
    # Persisted accepted output remains exact; cleanup errors never rerun analysis.
    saved = operations.load('vme-beats:vme-beat-operation-1')
    assert saved.document['state'] == 'completed'
    assert saved.document['artifact_ids']
    for identity in saved.document['artifact_ids']:
        assert artifacts.verify(identity).artifact_id == identity
    broker = runtime.resource_authority.broker
    if release_failure:
        assert broker.activity_bindings(active_only=True)
        assert broker.active_leases()
        # Fixture-only settlement of the exact failed release; no analysis replay.
        release(*releases[0])
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.active_leases() == ()
    monkeypatch.setattr(Path, 'unlink', unlink)
    pcm.unlink()
