# Guest side of the guardian's backend check. Read only: it opens AR's run files, the two guest logs it already
# samples during a start, /proc cmdlines and (only when asked) the model-volume verify that start.sh runs.
# Prints one line of key=value tokens; any value it cannot read is reported as such, never guessed.
import os
import subprocess
import sys
import time

RUN = '/run/agent-rocko'
LOG = '/var/log/agent-rocko/operations.jsonl'
SVC = '/tmp/linux_template/svc_app.log'
TAIL = 1 << 20
NEEDLES = (('start', b'packaging/linux/start.sh'), ('stop', b'packaging/linux/stop.sh'),
           ('serve', b'packaging/linux/run_service.py'))
# This probe's own command line carries its source (python -c), NEEDLES included, so `procs` always names start, stop
# and serve. `others` skips any process carrying this marker (the probe itself) and adds the host's setup step.
PROBE = b"Guest side of the guardian's backend check"
OTHERS = NEEDLES + (('setup', b'packaging/linux/setup.sh'),)


def stat(path):
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return 'missing'
    except OSError:
        return 'unreadable'
    return f'{info.st_size}:{int(info.st_mtime)}'


def small(path):
    try:
        with open(path, 'rb') as stream:
            text = stream.read(256).decode('ascii').strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        return 'invalid'
    return text if text and len(text) <= 128 and all(c.isalnum() or c in '._-' for c in text) else 'invalid'


def server(pid):
    if pid is None:
        return 'none'
    if not pid.isdigit() or int(pid) <= 1:
        return 'invalid'
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return 'dead'
    except PermissionError:
        return 'alive'
    return 'alive'


def processes(needles=NEEDLES, skip_probe=False):
    found = set()
    for entry in os.listdir('/proc'):
        if not entry.isdigit():
            continue
        try:
            with open(f'/proc/{entry}/cmdline', 'rb') as stream:
                line = stream.read(4096)
        except OSError:
            continue
        if skip_probe and PROBE in line:
            continue
        found.update(name for name, needle in needles if needle in line)
    return ','.join(sorted(found)) or 'none'


def tail(now):
    """Age of the last distro.shutdown.started row, and how far back the bounded tail reaches."""
    import json
    try:
        with open(LOG, 'rb') as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - TAIL))
            data = stream.read(TAIL)
    except FileNotFoundError:
        # No log, no rows: no shutdown row, and nothing older can hide.
        return 'none', 'all'
    except OSError:
        return 'unreadable', 'unreadable'
    lines = data.split(b'\n')
    if size > TAIL:
        lines = lines[1:]
    first = last = None
    for line in lines:
        if b'"occurred_at_ns"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        stamp = row.get('occurred_at_ns')
        if not isinstance(stamp, int):
            continue
        first = stamp if first is None else first
        if row.get('event_type') == 'distro.shutdown.started':
            last = stamp
    span = 'all' if size <= TAIL else ('unreadable' if first is None else str(max(0, now - first) // 1_000_000))
    age = 'none' if last is None else str(max(0, now - last) // 1_000_000)
    return age, span


def binds():
    script = '/usr/local/share/agent-rocko/source/packaging/linux/model_volume.py'
    try:
        done = subprocess.run([sys.executable, '-I', '-B', script, 'verify'], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8, check=False)
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
    return 'ok' if done.returncode == 0 else 'missing'


now = time.time_ns()
age, span = tail(now)
values = {'instance': small(f'{RUN}/distro-instance-id') or 'none',
          'pid': server(small(f'{RUN}/supervisor.pid')), 'procs': processes(),
          'others': processes(OTHERS, skip_probe=True),
          'svc': stat(SVC), 'oplog': stat(LOG), 'shutdown_age_ms': age, 'tail_span_ms': span,
          'binds': binds() if sys.argv[1:] == ['binds'] else 'unasked'}
print(' '.join(f'{key}={value}' for key, value in values.items()))
