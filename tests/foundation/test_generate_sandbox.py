"""Source258: a real bubblewrap run keeps exactly the declared files, refuses past a bound, and leaves nothing running."""
import base64
import os
import sys
import time
from pathlib import Path

import pytest

from agent_rocko.self_build_behavioral_qualification import qualify

# The real run makes its own cgroup under /sys/fs/cgroup: root, as AR's distro service is (a hosted CI runner is not).
needs_sandbox = pytest.mark.skipif(sys.platform != 'linux' or not Path('/usr/bin/bwrap').exists()
                                   or os.geteuid() != 0, reason='needs Linux bubblewrap and root')


def project(tmp_path, script):
    root = tmp_path / 'project'
    (root / 'docs').mkdir(parents=True)
    (root / 'gen.sh').write_text(script, encoding='utf-8')
    return root


@needs_sandbox
def test_a_generate_run_keeps_the_page_and_the_host_project_is_untouched(tmp_path):
    root = project(tmp_path, 'printf "hello\\n" > docs/page.md\necho other > docs/other.md\n')
    result = qualify(root, workspace_command=['bash', 'gen.sh'], workspace_keep=['docs/page.md'])
    assert result['outcome'] == 'completed' and result['returncode'] == 0, result
    assert result['kept_files'] == {'docs/page.md': base64.b64encode(b'hello\n').decode()}
    assert sorted(p.name for p in (root / 'docs').iterdir()) == []


@needs_sandbox
def test_an_oversized_or_missing_kept_file_is_refused_by_name_never_cut(tmp_path):
    root = project(tmp_path, 'head -c 40000 /dev/zero | tr "\\0" a > docs/page.md\n')
    result = qualify(root, workspace_command=['bash', 'gen.sh'], workspace_keep=['docs/page.md'])
    assert result['outcome'] == 'failed' and result['kept_files'] is None, result
    assert 'kept file docs/page.md is 40000 bytes; each kept file is at most 32768 bytes' in result['reason']
    result = qualify(root, workspace_command=['bash', 'gen.sh'], workspace_keep=['docs/missing.md'])
    assert 'did not write docs/missing.md' in result['reason'], result


@needs_sandbox
def test_a_background_process_left_running_does_not_hold_the_run(tmp_path):
    root = project(tmp_path, '(sleep 60; echo late > docs/page.md) &\necho early > docs/page.md\n')
    started = time.monotonic()
    result = qualify(root, workspace_command=['bash', 'gen.sh'], workspace_keep=['docs/page.md'],
                     workspace_timeout_seconds=30)
    assert result['outcome'] == 'completed' and time.monotonic() - started < 20, result
    assert result['kept_files'] == {'docs/page.md': base64.b64encode(b'early\n').decode()}


@needs_sandbox
def test_a_timeout_kills_the_generator_and_its_children_and_keeps_nothing(tmp_path):
    root = project(tmp_path, 'echo partial > docs/page.md\n(sleep 120) &\nsleep 120\n')
    started = time.monotonic()
    result = qualify(root, workspace_command=['bash', 'gen.sh'], workspace_keep=['docs/page.md'],
                     workspace_timeout_seconds=2)
    assert time.monotonic() - started < 30
    # The deadline's reason stands only when the sandbox's cleanup confirmed every process gone.
    assert result['reason'] == 'sandbox deadline exceeded' and result['kept_files'] is None, result
