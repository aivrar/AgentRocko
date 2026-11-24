"""c2fix (2026-11-17): a project copy with a host test run in its history is retired and removed in one pass. The
remove needs the host test runner, which owns the run's log, as AR's own remove action has it; the pass gets it from
cli.py. Before, the pass had none: the remove failed ("Run log ownership is unavailable") on every pass and the copy
stayed on disk (vme-linekit-30, C2).
Real: the fabric and its stores in temp folders, a real resource broker and the real native runner, one real host test
run through AR's own workspace service (the Linux box, as AR runs it), the real cleanup review and remove. The workflow
runtime is the stand-in test_copy_retirement_a1 names."""
from __future__ import annotations

import errno
import time
from pathlib import Path

import pytest

from agent_rocko import workspace_copy_retirement as retire
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from agent_rocko.workspace_experiment_application_services import (
    build_workspace_experiment_application_service_bindings,
)
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from .test_copy_retirement_a1 import _copy_there, _event_rows, _later, _no_paths, _plain_settings, _project  # noqa: F401
from .test_workspace_run_box import MIB, real


def _broker(tmp_path):
    """As test_workspace_run_box.real_broker, with disk room: a project test run asks for 16 MiB/s each way."""
    io = 512 * MIB
    return GlobalResourceBroker(tmp_path / 'broker.sqlite3', ResourceBudget(
        ResourceVector(10800, 41 * 1024 * MIB, 256, io, io, {}), ResourceVector(2160, 4 * 1024 * MIB, 2, 0, 0, {}),
        ResourceVector(1080, 4 * 1024 * MIB, 1, 0, 0, {})))


TEST_FILE = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_one(self):\n        self.assertTrue(True)\n"


def _with_a_test_run(tmp_path):
    """A copy whose history holds one real host test run and its log, as a workflow's test stage leaves it."""
    fabric, _, _, rows = _project(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(_broker(tmp_path), tmp_path / 'logs', max_log_bytes=64 * 1024)
    services = build_application_service_registry(build_workspace_experiment_application_service_bindings(
        fabric.workspace_experiments, fabric=fabric, native_runner=runner))
    caller = ApplicationServiceContext('c2fix', ApplicationPrincipal.internal(
        'user', ('workspaces:read', 'workspaces:manage')))
    (fabric.capsule_workspace_root('branch') / 'test_one.py').write_text(TEST_FILE, encoding='utf-8')
    ran = services.invoke('workspaces.manage', caller, {
        'action': 'experiment_run', 'experiment_id': 'project-copy', 'run_id': 'c2fix-run', 'runtime': 'python',
        'arguments': ['-m', 'unittest', 'discover'], 'timeout_seconds': 60})
    assert ran.ok and ran.result['state'] == 'completed' and ran.result['returncode'] == 0, dict(ran.result)
    names = _run_logs(fabric)
    assert len(names) == 1 and names[0]
    log = Path(runner.log_root) / names[0]
    assert log.is_file() and log.stat().st_size > 0
    return fabric, rows, runner, log


def _run_logs(fabric):
    connection = fabric.workspace_experiments._connect()
    try:
        return [row['log_name'] for row in connection.execute(
            'SELECT log_name FROM workspace_command_runs WHERE experiment_id=?', ('project-copy',))]
    finally:
        connection.close()


@real
def test_a_copy_with_a_host_test_run_is_retired_and_removed_in_one_pass(tmp_path):
    fabric, rows, runner, log = _with_a_test_run(tmp_path)
    size = log.stat().st_size
    result = retire.retire_idle_copies(fabric, now_ns=_later(), native_runner=runner)
    assert result['retired'] == 1 and result['failed'] == 0, result
    assert result['freed_bytes'] >= size
    retired = _event_rows(rows, 'retired')
    assert len(retired) == 1 and retired[0]['details']['removed'] is True
    assert retired[0]['details']['freed_bytes'] == result['freed_bytes']
    assert retired[0]['details']['patch_kept'] is True  # test_one.py: made in the copy, kept as the patch.
    assert not _copy_there(fabric) and not log.exists() and _run_logs(fabric) == []
    assert _event_rows(rows, 'remove_failed') == []
    _no_paths(rows, tmp_path, 'test_one')


@real
def test_without_the_runner_the_remove_fails_with_a_code_and_the_started_pass_with_it_finishes(tmp_path):
    """The old wiring, then the next start's: what the live copy goes through when c2fix is placed."""
    fabric, rows, runner, log = _with_a_test_run(tmp_path)
    result = retire.retire_idle_copies(fabric, now_ns=_later())
    assert result['retired'] == 1 and result['failed'] == 1, result
    assert _event_rows(rows, 'retired')[0]['details']['removed'] is False
    failed = _event_rows(rows, 'remove_failed')
    assert len(failed) == 1 and failed[0]['details'] == {
        'capsule_id': 'branch', 'experiment_id': 'project-copy', 'error': 'WorkspaceExperimentConflict',
        'reason': 'run_log_owner_unknown'}
    assert _copy_there(fabric) and log.is_file()
    participant = retire.start_copy_retirement(fabric, native_runner=runner)  # As cli.py starts it now.
    deadline = time.monotonic() + 60
    while not _event_rows(rows, 'pass')[1:]:
        assert time.monotonic() < deadline, rows
        time.sleep(0.05)
    assert participant.stop() == {'project_copy_retirement_stopped': True}
    assert _event_rows(rows, 'pass')[1]['details']['finished'] == 1
    assert not _copy_there(fabric) and not log.exists() and _run_logs(fabric) == []
    assert len(_event_rows(rows, 'remove_failed')) == 1
    _no_paths(rows, tmp_path, 'test_one')


def test_each_listed_refusal_is_still_raised_and_no_words_reach_the_row():
    source = (Path(retire.__file__).parent / 'workspace_materialization.py').read_text(encoding='utf-8')
    for start, _ in retire.REMOVE_REFUSALS:
        assert ('"' + start) in source or ("'" + start) in source, start
    assert len({code for _, code in retire.REMOVE_REFUSALS}) == len(retire.REMOVE_REFUSALS)
    held = WorkspaceExperimentConflict(
        'Experiment is retained by session capsule-secret-1; its workspace owner must release it first')
    assert retire.remove_refusal(held) == 'held_by_a_session'
    assert retire.remove_refusal(PermissionError(errno.EACCES, 'Permission denied', '/var/lib/x/y')) == 'os_eacces'
    assert retire.remove_refusal(ValueError('/some/path said something new')) == 'other'
