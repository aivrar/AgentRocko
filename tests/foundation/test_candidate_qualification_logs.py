"""Authors and reviewers can inspect saved failures without ambient file access."""
import hashlib
from pathlib import Path

import pytest

from .test_candidate_review_files import candidate as candidate
from .test_production_behavioral_gate import authority as authority
from .test_task_build_routing import fabric as fabric


@pytest.fixture
def saved_log(candidate):
    owner, build, _ = candidate
    # Split a multibyte code point across the streaming chunk boundary.
    raw = b'x' * 65535 + 'é\nFAILED: expected 🚀\n'.encode() + b'\xff'
    path = owner.state_root / 'self-build/native-logs/fixture.log'
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    receipt = dict(log_path=str(path), log_bytes=len(raw), log_sha256=hashlib.sha256(raw).hexdigest(), log_truncated=False)
    journal = owner.candidate(build.candidate_id)
    journal['qualification_outcome'] = {'native_results': [receipt]}
    owner._write_journal(journal)
    return owner, build.candidate_id, path, receipt, raw.decode('utf-8', errors='replace')


def test_verified_log_tail_and_pages_preserve_text_with_bounded_reads(saved_log, monkeypatch):
    owner, candidate_id, path, receipt, expected = saved_log
    monkeypatch.setattr(Path, 'read_bytes', lambda self: (_ for _ in ()).throw(AssertionError('unbounded read')))
    tail = owner.qualification_log(candidate_id, log_sha256=receipt['log_sha256'], limit=32)
    assert tail['content'] == expected[-32:] and tail['offset'] == len(expected) - 32
    assert tail['complete'] and tail['next_offset'] is None
    assert tail['total_characters'] == len(expected) and not tail['log_truncated']
    first = owner.qualification_log(candidate_id, log_sha256=receipt['log_sha256'], offset=65530, limit=10)
    second = owner.qualification_log(candidate_id, log_sha256=receipt['log_sha256'], offset=first['next_offset'])
    assert first['content'] + second['content'] == expected[65530:]


@pytest.mark.parametrize('change', ['different_hash', 'different_size', 'outside', 'symlink', 'oversized', 'unregistered'])
def test_log_reader_rejects_tampering_and_unowned_files(saved_log, change):
    owner, candidate_id, path, receipt, _ = saved_log
    if change == 'different_hash':
        path.write_bytes(b'z' * receipt['log_bytes'])
    elif change == 'different_size':
        path.write_bytes(b'short')
    elif change in {'outside', 'symlink'}:
        outside = owner.state_root / 'outside.log'
        outside.write_bytes(path.read_bytes())
        if change == 'outside':
            receipt['log_path'] = str(outside)
        else:
            path.unlink()
            path.symlink_to(outside)
    elif change == 'oversized':
        receipt['log_bytes'] = 64 * 1024 * 1024 + 1
    elif change == 'unregistered':
        receipt['log_sha256'] = '0' * 64
    journal = owner.candidate(candidate_id)
    journal['qualification_outcome']['native_results'] = [receipt]
    owner._write_journal(journal)
    digest = hashlib.sha256(path.read_bytes()).hexdigest() if change == 'unregistered' else receipt['log_sha256']
    with pytest.raises((ValueError, OSError)):
        owner.qualification_log(candidate_id, log_sha256=digest)


def test_log_reader_rejects_invalid_pages_and_unqualified_candidates(saved_log):
    owner, candidate_id, _, receipt, _ = saved_log
    for arguments in ({'offset': True}, {'offset': -1}, {'offset': 10**9}, {'limit': True}, {'limit': 0}, {'limit': 4097}):
        with pytest.raises(ValueError):
            owner.qualification_log(candidate_id, log_sha256=receipt['log_sha256'], **arguments)
    journal = owner.candidate(candidate_id)
    journal['qualification_outcome'] = None
    owner._write_journal(journal)
    with pytest.raises(ValueError, match='not registered'):
        owner.qualification_log(candidate_id, log_sha256=receipt['log_sha256'])


def test_log_pages_are_reachable_through_public_service_with_closed_fields(saved_log, fabric):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    owner, candidate_id, _, receipt, expected = saved_log
    fabric.self_build = owner
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext('read-failed-check',
        ApplicationPrincipal.internal('log-reviewer', ('self-build:manage',)))
    payload = dict(action='qualification_log', candidate_id=candidate_id, log_sha256=receipt['log_sha256'], limit=32)
    result = registry.invoke('self_build.manage', context, payload)
    assert result.ok, result.as_dict()
    assert result.result['content'] == expected[-32:]
    invalid = registry.invoke('self_build.manage', context, {**payload, 'path': '/etc/passwd'})
    assert not invalid.ok
