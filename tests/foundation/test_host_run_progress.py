"""Source306 (item 5 part 2, auditor letter 110500): the host test or generate step is watched live in the real
bubblewrap sandbox, as JobWatch watches a CLI's tools: output bytes and the CPU time and I/O of every process in its
cgroup. A run where nothing moves stops then, not at its own timeout; a silent run that is working, or a quiet one
that prints, keeps going. The run's result records what was seen."""
import os
import sys
import time
from pathlib import Path

import pytest

from agent_rocko import self_build_behavioral_qualification as sandbox

# The real run makes its own cgroup under /sys/fs/cgroup: root, as AR's distro service is (a hosted CI runner is not).
pytestmark = pytest.mark.skipif(sys.platform != 'linux' or not Path('/usr/bin/bwrap').exists()
                                or os.geteuid() != 0, reason='needs Linux bubblewrap and root')


def _run(tmp_path, monkeypatch, name, script, runtime='bash'):
    monkeypatch.setattr(sandbox, 'PROGRESS_QUIET_SECONDS', 3.0)
    monkeypatch.setattr(sandbox, 'PROGRESS_SAMPLE_SECONDS', 0.5)
    project = tmp_path / name
    project.mkdir()
    (project / ('run.sh' if runtime == 'bash' else 'run.py')).write_text(script, encoding='utf-8')
    started = time.monotonic()
    result = sandbox.qualify(project, workspace_command=[runtime, 'run.sh' if runtime == 'bash' else 'run.py'],
                             workspace_timeout_seconds=30)
    return result, time.monotonic() - started


def test_a_run_where_nothing_moves_stops_at_the_quiet_limit_not_its_timeout(tmp_path, monkeypatch):
    result, seconds = _run(tmp_path, monkeypatch, 'hung', 'sleep 25\n')
    assert result['outcome'] == 'failed' and result['reason'].startswith('sandbox made no progress for 3 seconds')
    assert result['progress']['stopped_quiet'] is True and seconds < 15, (result, seconds)


def test_a_silent_busy_run_and_a_quiet_printing_run_keep_going(tmp_path, monkeypatch):
    # No output for about 6 seconds, but CPU all the time.
    busy, _ = _run(tmp_path, monkeypatch, 'busy', 'import time\nend = time.time() + 6\nwhile time.time() < end:\n'
                   '    pass\n', runtime='python')
    assert busy['outcome'] == 'completed' and busy['returncode'] == 0, busy
    assert busy['progress']['cpu_seconds'] >= 3 and busy['progress']['stopped_quiet'] is False
    # Almost no CPU, one line every 2 seconds for 8 seconds: the output is the progress.
    printing, _ = _run(tmp_path, monkeypatch, 'printing', 'import time\nfor i in range(4):\n'
                       '    print(i, flush=True)\n    time.sleep(2)\n', runtime='python')
    assert printing['outcome'] == 'completed' and printing['progress']['output_bytes'] > 0, printing
