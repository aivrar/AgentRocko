"""Failed tests retain useful diagnostics without becoming successful qualification."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

import pytest

from agent_rocko import self_build_behavioral_qualification as gate
from agent_rocko.self_build_baseline import execution_summary, MAX_FAILURE_EXCERPT_BYTES


def _counts(tests=1, failures=0):
    return dict(tests=tests, failures=failures, errors=0, skipped=0,
                unexpected_successes=0, expected_failures=0)


def _record(failed=False):
    return dict(schema_version=1, host=_counts(6), candidate=_counts(5, 3 if failed else 0), alone=[],
                alone_seconds_used=0.0, outcome='failed' if failed else 'passed')


@pytest.mark.parametrize('failed', [False, True])
def test_both_valid_outcomes_retain_exact_counts(failed):
    record = _record(failed)
    assert gate._completion('ordinary test output\n' + gate.PREFIX + json.dumps(record)) == record


@pytest.mark.parametrize('change', [
    lambda row: row.update(outcome='passed'),
    lambda row: row.update(schema_version=True),
    lambda row: row['host'].update(tests=5),
    lambda row: row['candidate'].update(failures=True),
    lambda row: row['candidate'].update(errors=-1),
    lambda row: row['candidate'].update(extra=0),
    lambda row: row.pop('host'),
    lambda row: row.pop('alone'),  # Source166: a regression record names its alone runs, even when there are none.
])
def test_malformed_or_contradictory_completion_is_not_reported(change):
    record = _record(True)
    change(record)
    assert gate._completion(gate.PREFIX + json.dumps(record)) is None


def test_duplicate_and_oversized_completion_records_are_rejected():
    record = gate.PREFIX + json.dumps(_record())
    assert gate._completion(record + '\n' + record) is None
    assert gate._completion(record + ' ' * 8192) is None


@pytest.mark.parametrize('outcome,failures,errors', [
    ('regression_reproduced', 2, 0), ('not_reproduced', 0, 0), ('invalid', 0, 1),
])
def test_baseline_completion_semantics_are_preserved(outcome, failures, errors):
    counts = _counts(2, failures)
    counts['errors'] = errors
    record = dict(schema_version=1, baseline=counts, outcome=outcome)
    assert gate._completion('ROCKO_BASELINE_RESULT=' + json.dumps(record), baseline=True) == record


@pytest.mark.parametrize('failed', [False, True])
def test_verified_summary_bounds_failure_text_and_keeps_exact_counts(tmp_path, failed):
    root = tmp_path / 'self-build/native-logs'
    root.mkdir(parents=True)
    path = root / 'execution.log'
    value = dict(schema_version=1, outcome='failed' if failed else 'passed',
                 completion=_record(failed), log_tail='untrusted test output: ' + '\U0001f642' * 3000 + '\nFAIL: numeric assertion')
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    receipt = dict(log_path=str(path), log_bytes=len(raw), log_truncated=False,
                   log_sha256=hashlib.sha256(raw).hexdigest())
    result = execution_summary(SimpleNamespace(state_root=tmp_path), receipt)
    assert result['completion']['candidate'] == value['completion']['candidate']
    if failed:
        assert len(result['failure_log_tail'].encode()) <= MAX_FAILURE_EXCERPT_BYTES
        assert result['failure_log_tail'].endswith('FAIL: numeric assertion')
    else:
        assert 'failure_log_tail' not in result
    path.write_bytes(raw.replace(b'numeric', b'changed'))
    with pytest.raises(ValueError, match='digest'):
        execution_summary(SimpleNamespace(state_root=tmp_path), receipt)


# The real run makes its own cgroup under /sys/fs/cgroup and starts bubblewrap: root on Linux with /usr/bin/bwrap,
# as in AR's distro (and test_workspace_run_box). A hosted CI runner is neither, so the run there is skipped.
@pytest.mark.skipif(sys.platform != 'linux' or not Path('/usr/bin/bwrap').exists() or os.geteuid() != 0,
                    reason='actual contained candidate execution needs root and bubblewrap on Linux')
def test_real_failed_candidate_is_rejected_with_counts_and_clean_containment(tmp_path):
    source = Path(__file__).resolve().parents[2] / 'src'
    def ignore(path, names):
        if Path(path).name == 'self_build_tests':
            return [name for name in names if name != '__init__.py']
        return [name for name in names if name in {'__pycache__', '.pytest_cache'}]
    shutil.copytree(source, tmp_path / 'src', ignore=ignore)
    test = tmp_path / 'src/agent_rocko/self_build_tests/test_expected_failure.py'
    test.write_text('import unittest\nclass Regression(unittest.TestCase):\n'
                    '    def test_failure(self):\n        self.fail("specific fixture failure")\n')
    result = gate.qualify(tmp_path)
    assert result['outcome'] == 'failed' and result['returncode'] == 1
    assert result['completion']['host'] == _counts(6)
    assert result['completion']['candidate'] == _counts(1, 1)
    assert result['reason'] == 'host or candidate regression tests failed'
    assert result['aggregate_containment']['enforced']
    assert result['aggregate_containment']['cleanup']['complete']
    assert 'specific fixture failure' in result['log_tail']
