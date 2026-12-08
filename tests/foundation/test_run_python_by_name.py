"""Source254: a project run can call python by name, and it is the sandbox's own interpreter."""
import shutil
import os
import sys
from pathlib import Path

import pytest

from agent_rocko.self_build_behavioral_qualification import WORKSPACE_ALIAS_DIR, WORKSPACE_PATH, qualify

# The real run makes its own cgroup under /sys/fs/cgroup: root, as AR's distro service is (a hosted CI runner is not).
needs_sandbox = pytest.mark.skipif(sys.platform != 'linux' or not Path('/usr/bin/bwrap').exists()
                                   or os.geteuid() != 0, reason='needs Linux bubblewrap and root')


def test_the_alias_folder_comes_last_so_a_real_python_wins():
    assert WORKSPACE_PATH.split(':')[-1] == WORKSPACE_ALIAS_DIR
    assert WORKSPACE_PATH.split(':')[:2] == ['/usr/bin', '/usr/local/bin']


@needs_sandbox
def test_python_and_python3_both_run_the_sandbox_interpreter(tmp_path):
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'test.sh').write_text(
        'python -c "import sys; print(\'by-name\', sys.version_info[:2])" && python3 -c "print(\'python3-ok\')"\n',
        encoding='utf-8')
    result = qualify(project, workspace_command=['bash', 'test.sh'])
    assert result['returncode'] == 0, result
    assert f'by-name {tuple(sys.version_info[:2])}' in result['log_tail'] and 'python3-ok' in result['log_tail']


@needs_sandbox
def test_the_alias_does_not_reach_the_project_or_the_host(tmp_path):
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'test.sh').write_text('command -v python', encoding='utf-8')
    result = qualify(project, workspace_command=['bash', 'test.sh'])
    assert result['returncode'] == 0 and WORKSPACE_ALIAS_DIR + '/python' in result['log_tail'], result
    assert sorted(p.name for p in project.iterdir()) == ['test.sh']
    assert not Path(WORKSPACE_ALIAS_DIR).exists() or shutil.which('python', path=WORKSPACE_ALIAS_DIR) is None
