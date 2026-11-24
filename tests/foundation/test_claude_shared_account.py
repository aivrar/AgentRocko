"""One portable Claude account, separate role execution and explicit overrides."""
import os
from pathlib import Path
import shutil
import sys

import pytest

from agent_rocko.harness_bootstrap import _adapter


@pytest.fixture
def roles(monkeypatch):
    prefixes = ('AR_HARNESS_WORKER', 'AR_HARNESS_REVIEWER')
    for key in tuple(os.environ):
        if any(key.startswith(prefix + '_') for prefix in prefixes):
            monkeypatch.delenv(key)
    for prefix in prefixes:
        monkeypatch.setenv(prefix + '_TRANSPORT', 'claude_agent_sdk')
    # Ambient account settings must not choose a different identity.
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', '/unrelated-ambient-account')
    return prefixes


def adapters(root, roles):
    return [_adapter(prefix, timeout_seconds=60, state_root=root) for prefix in roles]


@pytest.mark.parametrize('explicit_python', [False, True])
def test_default_roles_share_existing_account_without_sharing_work_or_copying_it(tmp_path, roles, monkeypatch, explicit_python):
    if explicit_python:
        for prefix in roles:
            monkeypatch.setenv(prefix + '_EXECUTABLE', sys.executable)
    primary = tmp_path / 'harness/native-cli/worker/home/.claude'
    previous_review = tmp_path / 'harness/native-cli/reviewer/home/.claude'
    for path, content in ((primary, b'primary-fixture'), (previous_review, b'old-review-fixture')):
        path.mkdir(parents=True)
        (path / 'marker').write_bytes(content)
    worker, reviewer = adapters(tmp_path, roles)
    assert worker.environment['CLAUDE_CONFIG_DIR'] == reviewer.environment['CLAUDE_CONFIG_DIR'] == str(primary)
    assert worker.workspace_root != reviewer.workspace_root
    assert worker.scratch_root != reviewer.scratch_root
    assert worker.environment['HOME'] != reviewer.environment['HOME']
    assert (primary / 'marker').read_bytes() == b'primary-fixture'
    assert (previous_review / 'marker').read_bytes() == b'old-review-fixture'
    assert list(primary.iterdir()) == [primary / 'marker']
    assert list(previous_review.iterdir()) == [previous_review / 'marker']
    assert all(not key.startswith('ANTHROPIC_') for adapter in (worker, reviewer) for key in adapter.environment)


def test_explicit_role_root_preserves_separate_account(tmp_path, roles, monkeypatch):
    alternate = tmp_path / 'chosen-review-profile'
    monkeypatch.setenv(roles[1] + '_CLI_ROOT', str(alternate))
    worker, reviewer = adapters(tmp_path / 'state', roles)
    assert reviewer.environment['CLAUDE_CONFIG_DIR'] == str(alternate / 'home/.claude')
    assert worker.environment['CLAUDE_CONFIG_DIR'] != reviewer.environment['CLAUDE_CONFIG_DIR']


def test_shared_account_rebases_with_portable_state(tmp_path, roles):
    original = tmp_path / 'original'
    primary = original / 'harness/native-cli/worker/home/.claude'
    primary.mkdir(parents=True)
    (primary / 'marker').write_bytes(b'portable-fixture')
    adapters(original, roles)
    moved = tmp_path / 'relocated'
    shutil.copytree(original, moved)
    worker, reviewer = adapters(moved, roles)
    actual = Path(worker.environment['CLAUDE_CONFIG_DIR'])
    assert str(actual) == reviewer.environment['CLAUDE_CONFIG_DIR']
    assert actual.is_relative_to(moved) and not actual.is_relative_to(original)
    assert (actual / 'marker').read_bytes() == b'portable-fixture'
