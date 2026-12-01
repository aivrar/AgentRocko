"""A project run gets a real box. Qualification keeps its own numbers exactly."""
from dataclasses import replace
import os
from pathlib import Path
import sys
from threading import Event, Thread, Timer
import time
from types import SimpleNamespace

import pytest

from agent_rocko import self_build_behavioral_qualification as gate
from agent_rocko import workspace_commands as commands
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.mediated_model_tools import _TaskBudget
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    NativeProcessAdmissionRejected, ResourceGovernedNativeProcessRunner,
)
from agent_rocko.runtime_limits import _native_cpu_assignment
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from .test_global_resource_broker import _request
from .test_workspace_commands import fixture, run

MIB = 1024 ** 2
real = pytest.mark.skipif(not sys.platform.startswith('linux') or not Path('/usr/bin/bwrap').exists()
                          or os.geteuid() != 0 if hasattr(os, 'geteuid') else True, reason='needs the Linux sandbox')


def test_qualification_numbers_are_unchanged():
    # Source130 raised pids from 16; Burst3 raised aggregate bounds for 4-way sharded regression qualification.
    assert gate.AGGREGATE_LIMITS == {'memory_bytes': 1024 * MIB, 'pids': 128, 'cpu_quota_us': 400000, 'cpu_period_us': 100000}
    assert gate._AggregateContainment().limits == gate.AGGREGATE_LIMITS
    assert not gate._AggregateContainment().workspace


def test_the_cleanup_bound_follows_the_run_and_stays_for_qualification(tmp_path):
    (tmp_path / 'cgroup.procs').write_text(chr(10).join(str(n) for n in range(1, 201)), encoding='ascii')
    run_box = gate._AggregateContainment(gate.workspace_limits())
    run_box.leaves = [tmp_path]
    assert len(run_box._members()) == 200
    qualification = gate._AggregateContainment()
    qualification.leaves = [tmp_path]
    with pytest.raises(RuntimeError, match='cleanup bound'):
        qualification._members()


def test_the_time_limit_agrees_in_both_owners():
    assert gate.MAX_WORKSPACE_SECONDS == commands.MAX_RUN_SECONDS


def free(cpu, ram=16 * 1024 * MIB, **other):
    return SimpleNamespace(batch_room=lambda: (cpu, ram), **other)


def test_sizes_come_from_what_is_free_largest_first():
    sizes = commands._run_sizes(SimpleNamespace(broker=free(7560, 32 * 1024 * MIB)))
    assert sizes[0] == (3000, 8 * 1024 * MIB)
    assert sizes[-1] == commands.SMALLEST_RUN
    assert sizes == sorted(sizes, reverse=True)
    assert all(cpu % 1000 == 0 for cpu, _ in sizes[:-1])
    assert commands._run_sizes(SimpleNamespace(broker=free(1000))) == [commands.SMALLEST_RUN]
    assert commands._run_sizes(SimpleNamespace()) == [commands.SMALLEST_RUN]


def test_every_size_is_a_whole_number_of_pages():
    sizes = commands._run_sizes(SimpleNamespace(broker=free(7560, 33 * 1024 * MIB + 12345)))
    assert len(sizes) > 1
    assert all(memory % 4096 == 0 for _cpu, memory in sizes)


def real_broker(tmp_path):
    reserve = ResourceVector(1080, 4 * 1024 * MIB, 1, 0, 0, {})
    return GlobalResourceBroker(tmp_path / 'broker.sqlite3', ResourceBudget(
        ResourceVector(10800, 41 * 1024 * MIB, 256, 0, 0, {}), ResourceVector(2160, 4 * 1024 * MIB, 2, 0, 0, {}), reserve))


def admit(broker, name, size):
    now = time.time_ns()
    return broker.admit(_request(name, resources=ResourceVector(size[0], size[1], 1, 0, 0, {}),
                                 submitted_at_ns=now, duration_ns=10 ** 12), now_ns=now)


def test_room_matches_what_the_broker_really_admits(tmp_path):
    broker = real_broker(tmp_path)
    assert broker.batch_room() == (7560, 33 * 1024 * MIB)
    assert admit(broker, 'first', (7000, MIB)).admitted
    assert broker.batch_room() == (560, 33 * 1024 * MIB - MIB)
    assert not admit(broker, 'over', (561, MIB)).admitted
    assert admit(broker, 'exact', (560, MIB)).admitted
    assert broker.batch_room()[0] == 0


def test_chat_work_does_not_count_against_batch_room(tmp_path):
    broker = real_broker(tmp_path)
    request = _request('chat', resources=ResourceVector(1000, MIB, 1, 0, 0, {}), admission_class='interactive',
                       duration_ns=10 ** 12)
    assert broker.admit(request, now_ns=100).admitted
    assert broker.batch_room() == (7560, 33 * 1024 * MIB)


def test_each_run_leaves_room_for_the_next_and_the_rest_get_in_line(tmp_path):
    broker = real_broker(tmp_path)
    runner = SimpleNamespace(broker=broker)
    admitted = 0
    while broker.batch_room()[0] >= commands.SMALLEST_RUN[0]:
        size = commands._run_sizes(runner)[0]
        assert admit(broker, f'run-{admitted}', size).admitted
        admitted += 1
    assert admitted == 6
    assert commands._run_sizes(runner) == [commands.SMALLEST_RUN]
    refused = admit(broker, 'in-line', commands.SMALLEST_RUN)
    assert not refused.admitted and refused.reason.startswith('insufficient_resources')


def test_a_full_machine_waits_holding_nothing_and_spending_nothing(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(commands, 'RUN_LINE_POLL_SECONDS', 0.01)
    seen = []

    def room():
        seen.append(rows_of(fabric))
        if len(seen) < 3:
            with commands._execution(fabric, 'project-copy'):
                pass
            return 0, 0
        return 500, commands.SMALLEST_RUN[1]

    native.broker = SimpleNamespace(batch_room=room)
    assert run(services, context).ok
    assert seen[:3] == [[], [], []]
    assert len(native.calls) == 1


def test_a_replay_does_not_get_in_line(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    assert run(services, context).ok
    original = native.run

    def never():
        raise AssertionError('a replay must not wait for room')

    native.broker = SimpleNamespace(batch_room=never)
    native.run = original
    result = run(services, context)
    assert result.ok and result.result['replayed'] is True


def test_stop_ends_the_wait_in_line(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(commands, 'RUN_LINE_POLL_SECONDS', 0.01)
    monkeypatch.setattr(commands, 'RUN_LINE_WAIT_SECONDS', 12)  # So a stop that's ignored fails here, not hangs.
    stop = Event()
    native.broker = SimpleNamespace(batch_room=lambda: (0, 0))
    Timer(0.1, stop.set).start()
    started = time.monotonic()
    result = run(services, replace(context, cancel_event=stop))
    assert time.monotonic() - started < 10
    assert not result.ok or result.result['state'] != 'completed'


def test_no_room_in_the_whole_wait_says_so_and_spends_no_attempt(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(commands, 'RUN_LINE_POLL_SECONDS', 0.01)
    monkeypatch.setattr(commands, 'RUN_LINE_WAIT_SECONDS', 0.05)
    native.broker = SimpleNamespace(batch_room=lambda: (0, 0))
    refused = run(services, context)
    assert refused.status == 409 and 'Nothing ran' in refused.error_message
    assert not native.calls and not rows_of(fabric)


def test_a_run_asks_for_every_usable_cpu(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    original = native.run
    seen = {}

    def spy(request, argv, **kwargs):
        seen.update(kwargs)
        return original(request, argv, **kwargs)

    native.run = spy
    assert run(services, context).ok
    assert seen['whole_cpu_set'] is True


def test_a_shortage_steps_down_and_booked_equals_enforced(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    original = native.run
    native.broker = free(8000)
    seen = []

    def short(request, argv, **kwargs):
        seen.append(request.requested.cpu_millicores)
        if len(seen) == 1:
            raise NativeProcessAdmissionRejected('insufficient_resources: fixture')
        return original(request, argv, **kwargs)

    native.run = short
    result = run(services, context)
    assert result.ok, result
    assert seen == [4000, 2000]
    request, argv, _ = native.calls[0]
    assert argv[argv.index('--cpu-millicores') + 1] == str(request.requested.cpu_millicores)
    assert argv[argv.index('--memory-bytes') + 1] == str(request.requested.ram_bytes)


def test_a_pending_model_load_lets_the_smallest_size_through_without_stacking_waits(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    original = native.run
    native.broker = free(8000)
    waits = {}
    shortages = {}
    steps = {}

    def loading(request, argv, **kwargs):
        waits[request.requested.cpu_millicores] = kwargs['pressure_wait_seconds']
        shortages[request.requested.cpu_millicores] = kwargs['wait_for_shortage']
        steps[request.requested.cpu_millicores] = kwargs['steps_down']
        if request.requested.cpu_millicores > commands.SMALLEST_RUN[0]:
            raise NativeProcessAdmissionRejected('host_pressure_loading: fixture')
        return original(request, argv, **kwargs)

    native.run = loading
    result = run(services, context)
    assert result.ok and result.result['state'] == 'completed', result
    assert waits[500] == commands.RUN_PRESSURE_WAIT_SECONDS
    assert all(0 < waits[size] <= commands.RUN_PRESSURE_WAIT_SECONDS for size in (4000, 2000, 1000))
    assert shortages == {4000: False, 2000: False, 1000: False, 500: True}
    assert steps == {4000: commands.RUN_SIZE_HELPS, 2000: commands.RUN_SIZE_HELPS, 1000: commands.RUN_SIZE_HELPS, 500: ()}
    request, _, kwargs = native.calls[0]
    assert kwargs['timeout_seconds'] == 5 + 10 + commands.RUN_PRESSURE_WAIT_SECONDS
    assert request.lease_duration_ns >= (kwargs['timeout_seconds'] + 5) * 10 ** 9


@pytest.mark.parametrize('reason', ['host_pressure_cpu: fixture', 'host_pressure_unknown: fixture',
                                    'host_pressure_sampling: fixture', 'host_pressure_stale: fixture'])
def test_a_busy_host_is_waited_out_at_the_largest_size(tmp_path, monkeypatch, reason):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    original = native.run
    native.broker = free(8000)
    seen = []

    def largest(request, argv, **kwargs):
        seen.append((request.requested.cpu_millicores, kwargs['pressure_wait_seconds'], kwargs['steps_down']))
        return original(request, argv, **kwargs)

    native.run = largest
    result = run(services, context)
    assert result.ok and result.result['state'] == 'completed', result
    (size, wait, steps), = seen
    assert size == 4000 and wait == commands.RUN_PRESSURE_WAIT_SECONDS
    assert not reason.startswith(steps)


def test_the_larger_sizes_share_one_wait_then_the_smallest_ends_the_line(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    original = native.run
    monkeypatch.setattr(commands, 'RUN_PRESSURE_WAIT_SECONDS', 1)
    native.broker = free(8000)
    waits = {}

    def busy(request, argv, **kwargs):
        size = request.requested.cpu_millicores
        waits[size] = kwargs['pressure_wait_seconds']
        if size == 4000:
            time.sleep(1.1)
        if size > commands.SMALLEST_RUN[0]:
            raise NativeProcessAdmissionRejected('host_pressure_cpu: fixture')
        return original(request, argv, **kwargs)

    native.run = busy
    result = run(services, context)
    assert result.ok and result.result['state'] == 'completed', result
    assert waits == {4000: 1, 2000: 0, 1000: 0, 500: 1}


def test_a_run_behind_a_waiting_run_outlasts_both_waits():
    assert commands.RUN_START_WAIT_SECONDS > 2 * commands.RUN_PRESSURE_WAIT_SECONDS


def test_pressure_on_the_smallest_size_still_fails_plainly(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)

    def pressed(request, argv, **kwargs):
        raise NativeProcessAdmissionRejected('host_pressure_ram: fixture')

    native.run = pressed
    result = run(services, context)
    assert result.ok and result.result['state'] == 'failed', result
    assert 'host_pressure_ram' in result.result['reason']


def test_a_run_must_finish_inside_its_steps_lease(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    expires = time.time_ns() + 300 * 10 ** 9
    native.broker = free(1000, lease_view=lambda lease: SimpleNamespace(
        receipt=SimpleNamespace(expires_at_ns=expires)))
    leased = replace(context, operation_id='fixture-operation', mediated_workload_id='fixture-workload',
                     mediated_lease_id='step-lease', mediated_fencing_token=1)
    refused = run(services, leased, timeout_seconds=600)
    assert refused.status == 409 and 'seconds left on its resource lease' in refused.error_message
    assert not native.calls and not rows_of(fabric)
    assert run(services, leased, ident='fits', timeout_seconds=30).ok


def rows_of(fabric):
    connection = fabric.workspace_experiments._connect()
    try:
        return [row['run_id'] for row in connection.execute('SELECT run_id FROM workspace_command_runs')]
    finally:
        connection.close()


def _copied_then(native, during):
    original = native.run

    def run_it(request, argv, **kwargs):
        def body():
            Path(argv[argv.index('--copied-marker') + 1]).touch()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    return during()
                except WorkspaceExperimentConflict:
                    time.sleep(0.01)
            raise AssertionError('the copy stayed locked after the run had its own')
        native.before_result = body
        return original(request, argv, **kwargs)

    native.run = run_it


def test_the_copy_is_free_once_the_run_has_its_own(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    seen = []

    def read_the_copy():
        with commands._execution(fabric, 'project-copy'):
            seen.append('read during the run')

    _copied_then(native, read_the_copy)
    assert run(services, context).ok
    assert seen == ['read during the run']


def test_the_copy_stays_locked_until_the_run_has_its_own(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    refused = []

    def before_copy():
        try:
            with commands._execution(fabric, 'project-copy'):
                pass
        except WorkspaceExperimentConflict as error:
            refused.append(str(error))

    native.before_result = before_copy
    assert run(services, context).ok
    assert len(refused) == 1


def test_a_second_run_waits_in_line_behind_a_start(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    entered, leave = Event(), Event()

    def hold():
        with commands._execution(fabric, 'project-copy'):
            entered.set()
            leave.wait(10)

    holder = Thread(target=hold)
    holder.start()
    assert entered.wait(5)
    Timer(0.3, leave.set).start()
    assert run(services, context).ok
    holder.join(5)
    assert len(native.calls) == 1


def test_history_removed_during_a_run_is_reported_not_a_crash(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)

    def removed():
        connection = fabric.workspace_experiments._connect()
        try:
            connection.execute('DELETE FROM workspace_command_runs')
        finally:
            connection.close()

    native.before_result = removed
    result = run(services, context)
    assert result.ok and result.result['state'] == 'interrupted', result
    assert not list(native.log_root.iterdir())


def test_a_run_holds_the_task_budget_and_gives_it_back(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    now = [1_000_000_000]
    budget_signal = _TaskBudget(None, lambda: now[0], deadline_ns=now[0] + 5_000_000_000, observed_wall_ns=now[0],
                                attached_wall_ns=now[0], attached_monotonic_ns=time.monotonic_ns())
    during = []

    def spend():
        now[0] += 10_000_000_000
        during.append(budget_signal.is_set())

    native.before_result = spend
    assert run(services, replace(context, cancel_signal=budget_signal)).ok
    assert during == [False]
    assert budget_signal._holds == 0


def _box(path, source, **kwargs):
    (path / 'project').mkdir()
    (path / 'project' / 'test_it.py').write_text(source, encoding='utf-8')
    return gate.qualify(path / 'project', workspace_command=['python', 'test_it.py'], **kwargs)


@real
def test_a_run_can_write_beside_the_source_and_nothing_stays(tmp_path):
    result = _box(tmp_path, """
from pathlib import Path
Path('dist').mkdir()
Path('dist/out.txt').write_text('built')
Path('test_it.py').open('a').write('#' + ' left behind')
print(Path('dist/out.txt').read_text())
""")
    assert result['outcome'] == 'completed' and result['returncode'] == 0, result
    assert 'built' in result['log_tail']
    assert not (tmp_path / 'project' / 'dist').exists()
    assert '# left behind' not in (tmp_path / 'project' / 'test_it.py').read_text()
    assert result['workspace_changes_retained'] is False


@real
def test_real_tools_fit_what_stopped_them_before(tmp_path):
    result = _box(tmp_path, """
import mmap, os, subprocess, sys
children = [subprocess.Popen(['/usr/bin/sleep', '2']) for _ in range(40)]
files = [open('/proc/self/status') for _ in range(1000)]
reserved = mmap.mmap(-1, 2 * 1024 ** 3)
open('/tmp/big', 'wb').write(b'x' * (100 * 1024 ** 2))
open('large.bin', 'wb').write(b'x' * (3 * 1024 ** 2))
for child in children:
    assert child.wait() == 0
print('fits')
""", workspace_box=gate.workspace_limits(2000, 1024 * MIB))
    assert result['returncode'] == 0, result
    assert 'fits' in result['log_tail']
    assert result['aggregate_containment']['limits']['memory_bytes'] == 1024 * MIB
    assert result['aggregate_containment']['limits']['cpu_quota_us'] == 200000


@real
def test_running_past_memory_fails_the_test_and_says_why(tmp_path):
    result = _box(tmp_path, """
data = []
while True:
    data.append(bytearray(16 * 1024 ** 2))
""", workspace_box=gate.workspace_limits(1000, 256 * MIB))
    assert result['outcome'] == 'completed' and result['returncode'] != 0, result
    assert result['limit_hits'], result


@real
def test_the_box_still_has_no_network_and_cannot_see_app_data(tmp_path):
    result = _box(tmp_path, """
import os, socket
assert not os.path.exists('/var/lib/agent-rocko')
assert os.listdir('/sys/class/net') == ['lo'] if os.path.isdir('/sys/class/net') else True
try:
    socket.create_connection(('1.1.1.1', 80), timeout=2)
except OSError:
    print('offline')
""")
    assert result['returncode'] == 0, result
    assert 'offline' in result['log_tail']


@real
def test_the_runner_waits_on_a_shortage_only_when_asked(tmp_path):
    broker = real_broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / 'logs', max_log_bytes=64 * 1024)
    filler = admit(broker, 'filler', (7560, MIB)).receipt

    def request(name):
        return _request(name, resources=ResourceVector(500, 64 * MIB, 1, 0, 0, {}), workload_kind='tool',
                        submitted_at_ns=time.time_ns(), duration_ns=60 * 10 ** 9)

    started = time.monotonic()
    with pytest.raises(NativeProcessAdmissionRejected, match='insufficient_resources'):
        runner.run(request('no-wait'), ['/usr/bin/true'], cwd=tmp_path, timeout_seconds=20)
    assert time.monotonic() - started < 5

    def release():
        broker.release(lease_id=filler.lease_id, fencing_token=filler.fencing_token,
                       owner_instance_id=filler.request.owner_instance_id, operation_id=filler.request.operation_id,
                       now_ns=time.time_ns(), reason='test')

    Timer(1.0, release).start()
    result = runner.run(request('waits'), ['/usr/bin/true'], cwd=tmp_path, timeout_seconds=20,
                        pressure_wait_seconds=15, wait_for_shortage=True)
    assert result.status == 'completed'


@real
def test_the_runner_can_open_the_whole_cpu_set_for_one_run(tmp_path):
    runner = ResourceGovernedNativeProcessRunner(real_broker(tmp_path), tmp_path / 'logs', max_log_bytes=64 * 1024)
    script = "import os; print('cpus', len(os.sched_getaffinity(0)))"

    def cpus(name, **kwargs):
        request = _request(name, resources=ResourceVector(1000, 64 * MIB, 1, 0, 0, {}), workload_kind='tool',
                           submitted_at_ns=time.time_ns(), duration_ns=60 * 10 ** 9)
        result = runner.run(request, [sys.executable, '-I', '-c', script], cwd=tmp_path, timeout_seconds=20, **kwargs)
        return Path(result.log_path).read_text(encoding='utf-8')

    usable = len(_native_cpu_assignment(1000, 'any', whole_set=True)[1])
    assert 'cpus 1' in cpus('block')
    assert f'cpus {usable}' in cpus('whole', whole_cpu_set=True)


@real
def test_a_run_keeps_every_cpu_it_was_launched_with(tmp_path):
    allowed = len(os.sched_getaffinity(0))
    result = _box(tmp_path, "import os; print('cpus', len(os.sched_getaffinity(0)))")
    assert result['outcome'] == 'completed' and f'cpus {allowed}' in result['log_tail'], result


@real
def test_a_size_from_real_free_memory_starts(tmp_path):
    cpu, memory = commands._run_sizes(SimpleNamespace(broker=free(7560, 33 * 1024 * MIB + 12345)))[0]
    result = _box(tmp_path, "print('ran')", workspace_box=gate.workspace_limits(cpu, memory))
    assert result['outcome'] == 'completed' and 'ran' in result['log_tail'], result
    assert result['aggregate_containment']['limits']['memory_bytes'] == memory


@real
def test_a_run_is_not_niced_a_second_time(tmp_path):
    result = _box(tmp_path, "import os; print('nice', os.nice(0))")
    # red1: the parent's own nice (not always 0), as the exact line: a second nice prints another number.
    assert f'nice {os.nice(0)}' in result['log_tail'].splitlines(), result


@real
def test_git_is_left_out_of_the_copy_like_the_scan(tmp_path):
    (tmp_path / 'project' / '.git').mkdir(parents=True)
    (tmp_path / 'project' / '.git' / 'big').write_bytes(b'x' * (300 * MIB))
    (tmp_path / 'project' / 'test_it.py').write_text("import os; print('git', os.path.exists('.git'))", encoding='utf-8')
    result = gate.qualify(tmp_path / 'project', workspace_command=['python', 'test_it.py'])
    assert result['outcome'] == 'completed' and 'git False' in result['log_tail'], result


@real
def test_a_copy_that_does_not_fit_says_so_and_is_not_a_test_failure(tmp_path):
    (tmp_path / 'project').mkdir()
    (tmp_path / 'project' / 'huge.bin').write_bytes(b'x' * (300 * MIB))
    (tmp_path / 'project' / 'test_it.py').write_text("print('ran')", encoding='utf-8')
    result = gate.qualify(tmp_path / 'project', workspace_command=['python', 'test_it.py'])
    assert result['outcome'] == 'failed' and 'could not be copied' in result['reason'], result
    assert 'ran' not in result['log_tail']


@real
def test_cleanup_handles_more_processes_than_the_old_bound(tmp_path):
    result = _box(tmp_path, """
import subprocess
children = [subprocess.Popen(['/usr/bin/sleep', '60']) for _ in range(120)]
print('left running', len(children))
""", workspace_box=gate.workspace_limits(2000, 1024 * MIB))
    assert result['outcome'] == 'completed' and result['returncode'] == 0, result
    assert result['aggregate_containment']['cleanup']['complete'], result


@real
def test_a_passing_run_that_reads_past_its_memory_limit_stays_passed(tmp_path):
    (tmp_path / 'project' / '.recovery').mkdir(parents=True)
    data = tmp_path / 'project' / '.recovery' / 'data.bin'
    with data.open('wb') as stream:
        stream.write(b'x' * (256 * MIB))
        stream.flush()
        os.fsync(stream.fileno())
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    (tmp_path / 'project' / 'test_it.py').write_text("""
total = 0
with open('/source/.recovery/data.bin', 'rb') as stream:
    while chunk := stream.read(1024 * 1024):
        total += len(chunk)
print('read', total)
""", encoding='utf-8')
    result = gate.qualify(tmp_path / 'project', workspace_command=['python', 'test_it.py'],
                          workspace_box=gate.workspace_limits(1000, 128 * MIB), workspace_timeout_seconds=120)
    assert result['outcome'] == 'completed' and result['returncode'] == 0, result
    assert f'read {256 * MIB}' in result['log_tail']
    assert result['limit_hits'], 'this run should have touched its limit to prove anything'


@real
def test_a_run_past_the_old_30_seconds_finishes(tmp_path):
    started = time.monotonic()
    result = _box(tmp_path, "import time; time.sleep(33); print('finished')", workspace_timeout_seconds=40)
    assert result['returncode'] == 0 and 'finished' in result['log_tail'], result
    assert time.monotonic() - started >= 33
