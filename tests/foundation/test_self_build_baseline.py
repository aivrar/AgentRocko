"""Baseline evidence uses original code, exact new tests and governed execution."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import sys
import threading
import time

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.self_build_baseline import _comparison_tree, execution_summary
from agent_rocko.self_build_workspace import SelfBuildCandidatePlan, SelfBuildFileChange
from .test_production_behavioral_gate import authority as authority

BEFORE = b'def accepts(value):\n    return value == 1\n'
AFTER = b'def accepts(value):\n    return not isinstance(value, bool) and value == 1\n'
TEST = ('import unittest\nfrom agent_rocko.validation import accepts\n'
        'class Regression(unittest.TestCase):\n'
        '    def test_boolean(self):\n        self.assertFalse(accepts(True))\n'
        '    def test_version(self):\n        self.assertTrue(accepts(1.0))\n')


@pytest.fixture
def candidate(authority, request):
    owner, _ = authority
    for relative in ('config/fixture.json', 'contracts/fixture.json', 'engines/fixture.txt',
                     'native/windows_guardian/src/fixture.rs'):
        (owner.source_root / relative).write_text('{}\n')
    (owner.source_root / 'src/agent_rocko/__init__.py').write_bytes(b'')
    (owner.source_root / 'src/agent_rocko/validation.py').write_bytes(BEFORE)
    test = getattr(request, 'param', TEST).encode()
    path = 'src/agent_rocko/self_build_tests/test_validation.py'
    changes = (SelfBuildFileChange('replace', 'src/agent_rocko/validation.py',
                   hashlib.sha256(BEFORE).hexdigest(), hashlib.sha256(AFTER).hexdigest(), len(AFTER)),
               SelfBuildFileChange('add', path, None, hashlib.sha256(test).hexdigest(), len(test)))
    plan = SelfBuildCandidatePlan(1, 'baseline-candidate', 'baseline-operation', 'author', 'build-fixture',
        owner.assembler.inspect_base().tree_sha256, owner.policy.sha256(), 'a' * 64,
        owner.dependency_lock_sha256, changes, ('check-harness-behavior',), time.time_ns())
    build = owner.assembler.assemble_and_seal(plan,
        content_by_path={'src/agent_rocko/validation.py': AFTER, path: test},
        sbom=owner.sbom, sealed_at_ns=time.time_ns())
    owner._write_journal(dict(candidate_id=build.candidate_id, operation_id=plan.operation_id,
        candidate_qualification=None, qualification_outcome=None,
        prepared=dict(candidate_plan=plan.as_dict(), plan_sha256=plan.sha256(),
                      candidate_manifest_sha256=build.tree.manifest_sha256,
                      candidate_tree_sha256=build.tree.tree_sha256)))
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    owner.qualification_resources = ResourceVector(250, 256 * 1024 * 1024, 1, 0, 0, {})
    owner.resource_broker = GlobalResourceBroker(owner.state_root / 'baseline-resources.sqlite3',
        ResourceBudget(ResourceVector(1000, 512 * 1024 * 1024, 4, 0, 0, {}), zero, zero))
    return owner, plan, build


def _clear(owner):
    counts = owner.resource_broker.snapshot()
    assert all(counts[k] == 0 for k in ('active_count', 'active_activity_count',
        'active_process_count', 'cleanup_required_count'))


# The real baseline makes its own cgroup under /sys/fs/cgroup and starts bubblewrap: root on Linux with
# /usr/bin/bwrap, as AR's distro service is (a hosted CI runner is not).
real_sandbox = pytest.mark.skipif(sys.platform != 'linux' or not Path('/usr/bin/bwrap').exists() or os.geteuid() != 0,
                                  reason='production bubblewrap boundary needs root')


@real_sandbox
@pytest.mark.parametrize('candidate,expected', [
    (TEST, 'regression_reproduced'),
    (TEST.replace('self.assertFalse(accepts(True))', 'self.assertTrue(accepts(1))'), 'not_reproduced'),
    (TEST.replace('self.assertFalse(accepts(True))', 'raise RuntimeError("test error")'), 'invalid'),
], indirect=['candidate'])
def test_real_baseline_records_failures_without_confusing_errors_or_success(candidate, expected, monkeypatch):
    owner, plan, build = candidate
    base = owner.assembler.inspect_base()
    result = owner.baseline(build.candidate_id)
    assert result['state'] == 'completed', result
    assert result['summary']['completion']['outcome'] == expected
    assert result['regression_reproduced'] is (expected == 'regression_reproduced')
    assert result['summary']['completion']['baseline']['tests'] == 2
    test_change = next(change for change in plan.changes if change.path.endswith('test_validation.py'))
    assert result['tests'][0]['sha256'] == test_change.after_sha256
    assert result['base_tree_sha256'] == plan.base_tree_sha256
    assert not result['qualification_performed'] and not result['review_performed']
    assert owner.assembler.inspect_base() == base
    owner.assembler.verify_build(build)
    _clear(owner)
    monkeypatch.setattr('agent_rocko.self_build_baseline.ResourceGovernedNativeProcessRunner.run_admitted',
        lambda *a, **k: pytest.fail('Saved baseline must not reexecute'))
    assert owner.baseline(build.candidate_id) == {**result, 'replayed': True}
    digest = result['native_result']['log_sha256']
    assert owner.qualification_log(build.candidate_id, log_sha256=digest)['complete']
    review = owner.review_summary(build.candidate_id)
    assert review['baseline_result']['regression_reproduced'] == result['regression_reproduced']
    assert not list(owner.journal_root.glob('baseline-*'))


def test_qualification_replay_returns_verified_counts_without_another_execution(candidate, monkeypatch):
    from agent_rocko.self_build_task_tools import qualification_summary_projection
    owner, _, build = candidate
    root = owner.state_root / 'self-build/native-logs'
    root.mkdir(parents=True, exist_ok=True)
    counts = dict(tests=8, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)
    raw = json.dumps({'outcome': 'passed', 'completion': {'candidate': counts}}).encode()
    path = root / 'qualification.log'
    path.write_bytes(raw)
    receipt = dict(log_path=str(path), log_bytes=len(raw), log_sha256=hashlib.sha256(raw).hexdigest(),
                   log_truncated=False, status='completed', returncode=0)
    journal = owner._read_journal(build.candidate_id)
    journal.update(qualification_outcome=dict(accepted=True, check_results=[], native_results=[receipt]),
                   candidate_qualification={'status': 'evaluating'})
    owner._write_journal(journal)
    monkeypatch.setattr('agent_rocko.production_self_build.SelfBuildQualificationExecutor.run',
        lambda *a, **k: pytest.fail('Saved qualification must not execute again'))
    response = qualification_summary_projection(owner.qualify(build.candidate_id))
    assert response['replayed'] and response['accepted']
    assert response['check_summaries'][0]['summary']['completion']['candidate'] == counts
    assert response['check_summaries'][0]['log_sha256'] == receipt['log_sha256']
    path.write_bytes(raw.replace(b'"tests": 8', b'"tests": 9'))
    with pytest.raises(ValueError, match='saved digest'):
        owner.qualify(build.candidate_id)


def test_drifted_original_code_is_rejected_before_execution_and_replayed(candidate, monkeypatch):
    owner, _, build = candidate
    (owner.source_root / 'src/agent_rocko/validation.py').write_bytes(b'# changed\n')
    monkeypatch.setattr('agent_rocko.self_build_baseline.ResourceGovernedNativeProcessRunner.run_admitted',
        lambda *a, **k: pytest.fail('Drifted baseline must never execute'))
    result = owner.baseline(build.candidate_id)
    assert result['state'] == 'failed' and not result['regression_reproduced']
    assert result['native_result'] is None
    assert owner.baseline(build.candidate_id)['replayed']
    _clear(owner)


def test_precancellation_and_unfinished_record_never_dispatch(candidate, monkeypatch):
    owner, _, build = candidate
    stop = threading.Event(); stop.set()
    with pytest.raises(RuntimeError, match='cancelled before'):
        owner.baseline(build.candidate_id, cancellation=stop)
    assert 'baseline_result' not in owner.candidate(build.candidate_id)
    journal = owner.candidate(build.candidate_id)
    journal['baseline_result'] = {'state': 'running'}
    owner._write_journal(journal)
    with pytest.raises(RuntimeError, match='already started'):
        owner.baseline(build.candidate_id)
    _clear(owner)


def test_original_tree_reconstruction_checks_full_base_identity(candidate, tmp_path):
    owner, plan, build = candidate
    target = tmp_path / 'comparison'; target.mkdir()
    identities, snapshot = _comparison_tree(owner, plan, build, target)
    assert (target / 'src/agent_rocko/validation.py').read_bytes() == BEFORE
    assert (target / identities[0]['path']).read_text() == TEST
    assert snapshot != build.tree
    bad = tmp_path / 'bad-comparison'; bad.mkdir()
    with pytest.raises(ValueError, match='sealed base identity'):
        _comparison_tree(owner, plan, replace(build, base_tree_sha256='f' * 64), bad)


def test_summary_verifies_log_hash_and_preserves_test_counts(candidate):
    owner, _, _ = candidate
    root = owner.state_root / 'self-build/native-logs'; root.mkdir()
    path = root / 'saved.log'
    raw = json.dumps({'outcome': 'passed', 'completion': {'host': dict(tests=6, failures=0,
        errors=0, skipped=0, unexpected_successes=0, expected_failures=0), 'outcome': 'passed'}}).encode()
    path.write_bytes(raw)
    receipt = dict(log_path=str(path), log_bytes=len(raw), log_sha256=hashlib.sha256(raw).hexdigest(), log_truncated=False)
    assert execution_summary(owner, receipt)['completion']['host']['tests'] == 6
    path.write_bytes(raw.replace(b'"tests": 6', b'"tests": 9'))
    with pytest.raises(ValueError, match='saved digest'):
        execution_summary(owner, receipt)
    with pytest.raises(ValueError, match='owned directory'):
        execution_summary(owner, dict(receipt, log_path=str(owner.source_root / 'other.log')))


@pytest.mark.parametrize('outcome,expected_excerpt', [
    ('invalid', True), ('regression_reproduced', True), ('failed', True),
    ('not_reproduced', False), ('passed', False), (None, False), ({'invalid': True}, False),
])
def test_completed_baseline_diagnostics_are_bounded_and_not_a_verdict(candidate, outcome, expected_excerpt):
    owner, _, build = candidate
    root = owner.state_root / 'self-build/native-logs'; root.mkdir()
    path = root / 'completed-baseline.log'
    tail = 'old output\n' * 500 + 'Failure detail: \U0001f680 boundary\n'
    raw = json.dumps(dict(outcome='completed', completion={'outcome': outcome}, log_tail=tail)).encode()
    path.write_bytes(raw)
    receipt = dict(log_path=str(path), log_bytes=len(raw), log_sha256=hashlib.sha256(raw).hexdigest(),
                   log_truncated=False, status='completed', returncode=0)
    journal = owner._read_journal(build.candidate_id)
    journal['baseline_result'] = dict(state='completed', regression_reproduced=False,
        native_result=receipt, summary={'completion': {'outcome': outcome}},
        execution={'internal': 'not part of public review'})
    owner._write_journal(journal)
    before = owner._journal_path(build.candidate_id).read_bytes()
    view = owner.review_summary(build.candidate_id)
    baseline = view['baseline_result']
    assert baseline['summary']['completion']['outcome'] == outcome
    assert ('failure_log_tail' in baseline['summary']) is expected_excerpt
    if expected_excerpt:
        excerpt = baseline['summary']['failure_log_tail']
        assert len(excerpt.encode('utf-8')) <= 4096
        assert tail.endswith(excerpt) and excerpt.endswith('Failure detail: \U0001f680 boundary\n')
    assert baseline['regression_reproduced'] is False
    assert view['candidate_qualification'] is None and view['qualification_outcome'] is None
    assert 'execution' not in baseline and 'log_path' not in baseline['native_result']
    assert owner._journal_path(build.candidate_id).read_bytes() == before
    # Existing saved summaries must not conceal subsequently altered log bytes.
    path.write_bytes(raw.replace(b'Failure detail', b'Changed detail'))
    with pytest.raises(ValueError, match='saved digest'):
        owner.review_summary(build.candidate_id)
    assert owner._journal_path(build.candidate_id).read_bytes() == before


@real_sandbox
@pytest.mark.parametrize('candidate', [TEST.replace('self.assertFalse(accepts(True))',
    'import time; time.sleep(30)')], indirect=True)
def test_running_baseline_cancellation_cleans_its_sandbox(candidate):
    from agent_rocko.self_build_behavioral_qualification import _cgroup_mounts
    owner, _, build = candidate
    mounts = tuple(_cgroup_mounts())
    def leaves():
        return {path for root in mounts for path in root.glob('rocko-qualification-*')}
    before = leaves()
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(owner.baseline, build.candidate_id, cancellation=stop)
        try:
            deadline = time.monotonic() + 8
            while not any((path / 'cgroup.procs').read_text().strip() for path in leaves() - before):
                assert not task.done(), 'baseline exited before starting sandbox'
                assert time.monotonic() < deadline, 'baseline sandbox did not start'
                stop.wait(.025)
            stop.set()
            result = task.result(timeout=10)
        finally:
            stop.set()
    assert result['state'] == 'failed' and not result['regression_reproduced']
    assert result['native_result']['status'] == 'cancelled'
    _clear(owner)
    remaining = leaves() - before
    # Remove only this test's empty controller leaves after recording the leak.
    # Never touch preexisting groups or any group with a remaining process.
    for path in remaining:
        assert path.parent in mounts and path.resolve().parent == path.parent
        assert not (path / 'cgroup.procs').read_text().strip()
        path.rmdir()
    assert not remaining, 'cancelled sandbox left its owned cgroup directories'
