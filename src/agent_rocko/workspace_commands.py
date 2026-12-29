"""Owned, bounded offline run/debug for conversation-bound workspace copies."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import contextvars
import hashlib
import json
import math
import os
import re
from pathlib import Path
import sys
import tempfile
import time

from .group_launch import base_interpreter
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from .harness_event_store import HarnessExecutionLeaseUnavailable
from .resource_contracts import AdmissionClass, ResourceVector
from .resource_governed_native_process import NativeProcessAdmissionRejected
from .workspace_experiments import (
    WorkspaceExperimentConflict,
    WorkspaceExperimentCancellationError,
    _canonical_bytes,
    _identifier,
    _EXCLUDED_DIRECTORY_NAMES,
)
from .workspace_session_bindings import bound_workspace_root


MAX_RETAINED_RUNS = 128
MAX_MATCHING_TEST_RECEIPTS = 8
MAX_READ_LEASE_WAIT_SECONDS = 1.0
MAX_RUN_SECONDS = 1800
SMALLEST_RUN = (500, 384 * 1024**2)
RUN_MEMORY_STEP = 1024 ** 2  # The kernel rounds a memory limit to whole pages, and booked must equal enforced.
RUN_LINE_POLL_SECONDS = 1.0
RUN_LINE_WAIT_SECONDS = MAX_RUN_SECONDS
RUN_PRESSURE_WAIT_SECONDS = 120
# A smaller box helps only these. A busy CPU or an unreadable host is the same at every size.
RUN_SIZE_HELPS = ("insufficient_resources", "host_pressure_ram", "host_pressure_loading", "host_pressure_commit")
# A run in line keeps the project's start until its copy is done: one wait at a larger size, one at the smallest.
RUN_START_WAIT_SECONDS = 2 * RUN_PRESSURE_WAIT_SECONDS + 60
RUN_LEASE_MARGIN_SECONDS = 60


def baseline_file(authority, fabric, experiment_id, relative, *, principal_id,
                  start_line=1, line_count=200, cancel_check=None):
    """Read immutable pre-edit text; never substitute the current workspace file."""
    from .workspace_experiments import _relative_path, WorkspaceExperimentIntegrityError
    from .workspace_materialization import read_experiment
    _binding(authority, fabric, experiment_id, principal_id)
    if _relative_path(relative) != relative:
        raise ValueError('Use the exact relative checkpoint path')
    if type(start_line) is not int or start_line < 1 or type(line_count) is not int or not 1 <= line_count <= 200:
        raise ValueError('Use a positive start line and 1-200 lines')
    receipt = read_experiment(authority, experiment_id)
    checkpoint = authority.get_snapshot(receipt['checkpoint_id'])
    row = next((r for r in checkpoint['files'] if r['path'] == relative), None)
    if row is None:
        return {'experiment_id':experiment_id, 'checkpoint_id':receipt['checkpoint_id'],
                'path':relative, 'exists':False, 'sha256':None, 'content':'', 'full_content':True,
                'size_bytes':0, 'start_line':start_line, 'total_lines':0}
    if row['size_bytes'] > 512 * 1024:
        raise ValueError('Baseline text exceeds the 512 KiB file review limit')
    raw = b''
    if row['size_bytes']:
        artifact = authority.artifact_store.verify(row['artifact_id'], cancel_check=cancel_check)
        if artifact.sha256 != row['sha256'] or artifact.size_bytes != row['size_bytes']:
            raise WorkspaceExperimentIntegrityError('Baseline artifact identity differs')
        raw = b''.join(authority.artifact_store.iter_verified_range(artifact, cancel_check=cancel_check))
    if len(raw) != row['size_bytes'] or hashlib.sha256(raw).hexdigest() != row['sha256']:
        raise WorkspaceExperimentIntegrityError('Baseline content differs from checkpoint')
    # Match source/traceback lines; Unicode separators stay in the line.
    lines = re.findall(r'[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$', raw.decode('utf-8'))
    content = ''.join(lines[start_line-1:start_line-1+line_count])
    if len(content.encode('utf-8')) > 32 * 1024:
        raise ValueError('Selected baseline lines exceed 32 KiB; request fewer lines')
    return {'experiment_id':experiment_id, 'checkpoint_id':receipt['checkpoint_id'],
            'path':relative, 'exists':True, 'sha256':row['sha256'], 'content':content,
            'full_content':start_line == 1 and line_count >= len(lines),
            'size_bytes':row['size_bytes'], 'start_line':start_line, 'total_lines':len(lines)}


def compare_changes(authority, fabric, experiment_id, *, principal_id, cancel_check=None):
    """Review all paths in the copy, including additions outside selected paths."""
    binding = _binding(authority, fabric, experiment_id, principal_id)
    with _read_execution(fabric, experiment_id, cancel_check=cancel_check):
        from .workspace_materialization import read_experiment
        from .workspace_experiments import WorkspaceExperimentAuthority
        root = bound_workspace_root(authority, binding)
        receipt = read_experiment(authority, experiment_id)
        branch = WorkspaceExperimentAuthority(authority.database_path, workspace_root=root,
                                               artifact_store=authority.artifact_store)
        checkpoint = authority.get_snapshot(receipt['checkpoint_id'])
        if receipt.get('file_modes') != 'owner_read_write_preserve_execute':
            raise WorkspaceExperimentConflict('Workspace baseline permission policy is unsupported')
        # Materialization intentionally restricts source permissions. Compare
        # against that declared copy baseline, not Windows/host source modes.
        # Windows chmod exposes read/write attributes, not Unix execute bits.
        checkpoint = {**checkpoint, 'files': [{**row, 'mode':
            0o666 if os.name == 'nt' else 0o600 | (row['mode'] & 0o111)} for row in checkpoint['files']]}
        # delfix1: a copy whose files were all deleted compares as all deleted; a checkpoint that never held a file
        # keeps the refusal.
        files, total_bytes = branch._scan(('.',), store_artifacts=False, owner_id=None, cancel_check=cancel_check,
                                          compare=bool(checkpoint['files']))
        branch.require_deleted_means_gone(checkpoint['files'], files)  # delfix1 (Codex 1)
        comparison = branch._comparison(checkpoint, files, observed_snapshot_id=None)
        changed = set().union(*(comparison[key] for key in ('added', 'deleted', 'modified', 'mode_changed')))
        if len(changed) > 128:
            raise ValueError('Copy has more than128 changed paths; bounded review cannot report complete coverage')
        before = {row['path']:row for row in checkpoint['files']}
        after = {row['path']:row for row in files}
        return {'experiment_id':experiment_id, 'coverage':'owned_copy_regular_files',
            'excluded_directory_names':sorted(_EXCLUDED_DIRECTORY_NAMES),
            'baseline_mode_policy':receipt['file_modes'], 'comparison':comparison,
            'baseline_file_count':len(before), 'observed_file_count':len(after),
            'test_evidence': _current_test_evidence(authority, experiment_id, files, total_bytes, cancel_check),
            'changes':[{'path':path, 'before':before.get(path), 'after':after.get(path)} for path in sorted(changed)]}


def _current_test_evidence(authority, experiment_id, files, total_bytes, cancel_check):
    """Project retained receipts against the caller's existing locked scan."""
    source_sha256 = hashlib.sha256(_canonical_bytes(files)).hexdigest()
    connection = authority._connect()
    matches = []
    retained_count = match_count = 0
    try:
        rows = connection.execute(
            "SELECT * FROM workspace_command_runs WHERE experiment_id=? "
            "ORDER BY rowid DESC LIMIT ?", (experiment_id, MAX_RETAINED_RUNS + 1)
        )
        for row in rows:
            retained_count += 1
            if retained_count > MAX_RETAINED_RUNS:
                raise WorkspaceExperimentConflict("Workspace test evidence exceeds its retained-run bound")
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError("Workspace test evidence cancelled")
            result = None if row["result_json"] is None else json.loads(row["result_json"])
            if (not isinstance(result, dict) or result.get("source_sha256") != source_sha256
                    or result.get("source_modified") is not False):
                continue
            match_count += 1
            if len(matches) < MAX_MATCHING_TEST_RECEIPTS:
                matches.append({"run_id": row["run_id"], "record_sha256": _record_sha(row),
                                "state": result["state"], "returncode": result.get("returncode")})
    finally:
        connection.close()
    return {
        "source_sha256": source_sha256, "source_bytes": total_bytes,
        "retained_run_count": retained_count, "matching_run_count": match_count,
        "matching_runs": matches,
        "limit": MAX_MATCHING_TEST_RECEIPTS,
        "scope": "Retained receipts matching the owned copy scan now, including file modes. "
                 "Not a guarantee about later edits or test coverage. Failed runs can match too.",
        "guidance": "Open a matching run with test_result to check its exact command, state and output. "
                    "If none covers the repaired source, use a new run ID within the existing grant. "
                    "Never claim a new test from a historical receipt.",
    }


def _binding(authority, fabric, experiment_id, principal_id, *, live=False):
    if fabric is None or fabric.workspace_experiments is not authority:
        raise WorkspaceExperimentConflict(
            "Workspace execution requires its composed session owner"
        )
    connection = authority._connect()
    try:
        row = connection.execute(
            "SELECT * FROM workspace_session_bindings WHERE experiment_id=?",
            (_identifier(experiment_id, "experiment_id"),),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        if principal_id.startswith('capsule/'):
            raise WorkspaceExperimentConflict(
                "No conversation is bound to the supplied experiment_id. "
                "Use the workspace-copy experiment_id from your assigned task, "
                "not a workflow_id or capsule_id. An agent with orchestrators.read can find a project's owner and "
                'agents with {"action":"project_agents","experiment_id":"<project ID>"}. Otherwise, '
                "report the missing workspace binding instead of guessing an ID. This tool does not create or bind copies."
            )
        raise WorkspaceExperimentConflict(
            "Create a conversation bound to this copy before running it"
        )
    binding = dict(row)
    # Delegated capsules already inherit this exact copy as their repository.
    # Permit its file/test reads without granting access to the parent's chat.
    inherited = (principal_id.startswith('capsule/') and
        fabric.capsule_workspace_root(principal_id.removeprefix('capsule/')) ==
        bound_workspace_root(authority, binding))
    if not inherited:
        fabric.require_capsule_permission(
            principal_id=principal_id,
            capsule_id=binding["capsule_id"],
            permission="read_content",
        )
    if live:
        capsule = fabric._retained_capsule(binding["capsule_id"])
        if capsule.status not in {"active", "waiting", "paused"}:
            raise WorkspaceExperimentConflict("Workspace conversation is not live")
        bound_workspace_root(authority, binding)
    return binding


@contextmanager
def _execution(fabric, experiment_id, run_id=None):
    try:
        with fabric.event_store.acquire_execution_lease(
            ("workspace-experiment:" if run_id is None else "workspace-command:")
            + hashlib.sha256(
                (experiment_id if run_id is None else run_id).encode()
            ).hexdigest()
        ):
            yield
    except HarnessExecutionLeaseUnavailable as exc:
        raise WorkspaceExperimentConflict(
            "This workspace already has active execution or maintenance"
        ) from exc


@contextmanager
def _read_execution(fabric, experiment_id, *, cancel_check=None):
    """Wait briefly for the same exclusive copy lease; never replay its body."""
    deadline = time.monotonic() + MAX_READ_LEASE_WAIT_SECONDS
    with ExitStack() as ownership:
        while True:
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError("Workspace read cancelled")
            try:
                ownership.enter_context(_execution(fabric, experiment_id))
                break
            except WorkspaceExperimentConflict as exc:
                if not isinstance(exc.__cause__, HarnessExecutionLeaseUnavailable):
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(0.01, remaining))
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError("Workspace read cancelled")
        yield


def command_result(authority, fabric, experiment_id, run_id, *, principal_id):
    _binding(authority, fabric, experiment_id, principal_id)
    connection = authority._connect()
    try:
        row = connection.execute(
            "SELECT * FROM workspace_command_runs WHERE run_id=? AND experiment_id=?",
            (_identifier(run_id, "run_id"), experiment_id),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        # G7 (Source148): say which run_ids this copy has.
        connection = authority._connect()
        try:
            known = [value for (value,) in connection.execute(
                "SELECT run_id FROM workspace_command_runs WHERE experiment_id=? ORDER BY rowid DESC LIMIT 5",
                (experiment_id,))]
        finally:
            connection.close()
        raise KeyError(f"Workspace run {run_id} was not found for experiment {experiment_id}. Use a run_id this copy "
                       "returned for a test run; " + (f"its newest runs: {', '.join(known)}" if known else
                                                       "it has no runs yet"))
    return _row_result(fabric, row)


def _source_identity(experiment_id):
    """Explain the saved digest without scanning or changing a test receipt."""
    return {
        "source_sha256_kind": "workspace_file_manifest",
        "source_sha256_meaning": (
            "Digest of the complete scanned copy's file manifest, including paths, "
            "file hashes and modes; not a single file's sha256. Different file and "
            "manifest hashes do not mean the source changed."
        ),
        "current_source_check": {
            "capability_id": "workspaces.read",
            "request": {"action": "experiment_changes", "experiment_id": experiment_id},
        },
    }


def _row_result(fabric, row):
    experiment_id, run_id = row["experiment_id"], row["run_id"]
    # The host request is already covered by record_sha256. Project its exact
    # invocation for review, including old records, without rewriting the row.
    request = json.loads(row["request_json"])
    command = {key: request[key] for key in ("runtime", "arguments", "timeout_seconds")}
    if row["result_json"] is not None:
        return {**json.loads(row["result_json"]), "command": command,
                "record_sha256": _record_sha(row),
                "source_evidence": {
                    **_source_identity(experiment_id),
                    "scope": "recorded_execution_only", "current_source_checked": False,
                    "guidance": "This saved result does not verify the current copy. "
                                "Use changes to compare retained receipts with the current source; "
                                "a replay never runs tests again.",
                }}
    try:
        with _execution(fabric, experiment_id, run_id):
            state = "interrupted"
    except WorkspaceExperimentConflict:
        state = "running"
    return {
        "schema_version": 1,
        "run_id": run_id,
        "experiment_id": experiment_id,
        "state": state,
        "command": command,
        "record_sha256": _record_sha(row),
        "message": (
            "This run is still active. Check test_result again with the same run ID."
            if state == "running"
            else "An interrupted run is not repeated automatically; use a new run ID to try again."
        ),
    }


def _record_sha(row):
    return hashlib.sha256(
        _canonical_bytes(
            {
                "request": json.loads(row["request_json"]),
                "result": None
                if row["result_json"] is None
                else json.loads(row["result_json"]),
            }
        )
    ).hexdigest()


def command_history(authority, fabric, experiment_id, *, principal_id):
    _binding(authority, fabric, experiment_id, principal_id)
    connection = authority._connect()
    try:
        rows = connection.execute(
            "SELECT * FROM workspace_command_runs WHERE experiment_id=? "
            "ORDER BY rowid DESC LIMIT ?",
            (experiment_id, MAX_RETAINED_RUNS),
        ).fetchall()
    finally:
        connection.close()
    result = []
    for row in rows:
        request = json.loads(row["request_json"])
        value = _row_result(fabric, row)
        result.append(
            {
                "run_id": row["run_id"],
                "state": value["state"],
                "runtime": request["runtime"],
                "record_sha256": _record_sha(row),
                "arguments_preview": json.dumps(request["arguments"])[:256],
            }
        )
    return {
        "schema_version": 1,
        "experiment_id": experiment_id,
        "runs": result,
        "limit": MAX_RETAINED_RUNS,
    }


def sandbox_available(runner):
    return sys.platform == "linux" and runner is not None


def _run_sizes(runner):
    """Largest first, from what's free now: half the CPU in whole cores and a quarter of the memory.

    Each run leaves room for the next. CPU goes in whole cores because that's what the bounded launch pins.
    """
    room = getattr(getattr(runner, "broker", None), "batch_room", None)
    if room is None:
        return [SMALLEST_RUN]
    free_cpu, free_memory = room()
    sizes, cpu, memory = [], free_cpu // 2000 * 1000, free_memory // 4
    while cpu > SMALLEST_RUN[0] and memory > SMALLEST_RUN[1]:
        sizes.append((cpu, memory // RUN_MEMORY_STEP * RUN_MEMORY_STEP))
        cpu, memory = cpu // 2000 * 1000, memory // 2
    return [*sizes, SMALLEST_RUN]


def _wait_for_room(authority, runner, context, run_id):
    """Get in line for the smallest run, holding no copy and spending no task budget or attempt."""
    room = getattr(getattr(runner, "broker", None), "batch_room", None)
    if room is None:
        return
    connection = authority._connect()
    try:
        if connection.execute("SELECT 1 FROM workspace_command_runs WHERE run_id=?", (run_id,)).fetchone():
            return  # A replay needs no room.
    finally:
        connection.close()
    hold_clock = getattr(context.cancel_signal, "hold_clock", None)
    resume_clock = None
    deadline = time.monotonic() + RUN_LINE_WAIT_SECONDS
    try:
        while time.monotonic() < deadline and not context.cancelled():
            free_cpu, free_memory = room()
            if free_cpu >= SMALLEST_RUN[0] and free_memory >= SMALLEST_RUN[1]:
                return
            if resume_clock is None and hold_clock is not None:
                resume_clock = hold_clock()
            time.sleep(RUN_LINE_POLL_SECONDS)
    finally:
        if resume_clock is not None:
            resume_clock()
    if not context.cancelled():
        raise WorkspaceExperimentConflict(
            f"No room for this run opened in {RUN_LINE_WAIT_SECONDS // 60} minutes; other runs or models hold it. "
            "Nothing ran, so it's safe to try again."
        )


def _enter_start_lease(fabric, experiment_id, context, start):
    """Get in line behind another run's short start; never replay its body."""
    deadline = time.monotonic() + RUN_START_WAIT_SECONDS
    while True:
        try:
            start.enter_context(_execution(fabric, experiment_id))
            return
        except WorkspaceExperimentConflict as exc:
            if (not isinstance(exc.__cause__, HarnessExecutionLeaseUnavailable)
                    or context.cancelled() or time.monotonic() >= deadline):
                raise
            time.sleep(0.05)


def _require_lease_time(runner, context, timeout_seconds):
    """A run must finish inside its step's lease. Lease renewal will lift this."""
    broker = getattr(runner, "broker", None)
    if broker is None or context.mediated_lease_id is None:
        return
    left = (broker.lease_view(context.mediated_lease_id).receipt.expires_at_ns - time.time_ns()) // 10**9
    if timeout_seconds + RUN_LEASE_MARGIN_SECONDS > left:
        raise WorkspaceExperimentConflict(
            f"This step has {left} seconds left on its resource lease. "
            f"Use a timeout of at most {max(1, left - RUN_LEASE_MARGIN_SECONDS)} seconds, or start a new step."
        )


def _run_past_the_copy(runner, start, marker, *args, **kwargs):
    """Free the copy for everyone else once this run has its own, and wait for the run."""
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="workspace-run") as pool:
        future = pool.submit(contextvars.copy_context().run, runner.run, *args, **kwargs)
        while not future.done() and not marker.exists():
            time.sleep(0.02)
        if marker.exists():
            start.close()
        return future.result()


def _disposable_run(connection, experiment_id, source_sha256):
    """The oldest run that may go to make room, or None.

    Only a passing run of this copy, on older source, started by hand. Failed runs and runs matching
    the source now on disk are evidence someone may still read. A workflow's test run is bound to its plan.
    """
    rows = connection.execute(
        "SELECT * FROM workspace_command_runs WHERE experiment_id=? AND result_json IS NOT NULL "
        "ORDER BY rowid LIMIT ?", (experiment_id, MAX_RETAINED_RUNS))
    for row in rows:
        request, result = json.loads(row["request_json"]), json.loads(row["result_json"])
        if (result.get("state") == "completed" and result.get("returncode") == 0
                and result.get("source_sha256") != source_sha256 and "host_test_origin" not in request):
            return row
    return None


def _unlink_owned_log(runner, log_name):
    """Best effort after commit: the row is already gone, and a leftover log is harmless."""
    path = runner.log_root / log_name
    try:
        if (Path(log_name).name == log_name and not path.is_symlink()
                and path.resolve().parent == runner.log_root.resolve()):
            path.unlink(missing_ok=True)
    except OSError:
        pass


def remove_command(
    authority, fabric, runner, experiment_id, run_id, *, principal_id, record_sha256
):
    _binding(authority, fabric, experiment_id, principal_id)
    with ExitStack() as ownership:
        ownership.enter_context(_execution(fabric, experiment_id))
        ownership.enter_context(_execution(fabric, experiment_id, run_id))
        connection = authority._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM workspace_command_runs WHERE run_id=? AND experiment_id=?",
                (_identifier(run_id, "run_id"), experiment_id),
            ).fetchone()
            if row is None or _record_sha(row) != record_sha256:
                raise WorkspaceExperimentConflict(
                    "Run changed or was removed; inspect its result again"
                )
            log_name = row["log_name"]
            if log_name is not None:
                if runner is None or Path(log_name).name != log_name:
                    raise WorkspaceExperimentConflict(
                        "Run log ownership is unavailable"
                    )
                path = runner.log_root / log_name
                if (
                    path.is_symlink()
                    or path.resolve().parent != runner.log_root.resolve()
                ):
                    raise WorkspaceExperimentConflict(
                        "Run log is outside its owned directory"
                    )
            connection.execute(
                "DELETE FROM workspace_command_runs WHERE run_id=?", (run_id,)
            )
            connection.execute("COMMIT")
            if log_name is not None:
                _unlink_owned_log(runner, log_name)
            return {
                "schema_version": 1,
                "experiment_id": experiment_id,
                "run_id": run_id,
                "removed": True,
            }
        finally:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            connection.close()


def _kept_files(fabric, result, keep):
    """Source258: a generate step's kept files go to the artifact store; its run record holds path, hash and size."""
    import base64
    files = result.pop('kept_files', None)
    if result.get('state') != 'completed':
        return result
    if result.get('outcome') != 'completed' or not isinstance(files, dict) or sorted(files) != sorted(keep):
        # The command ran, but its output can't be kept: a typed refusal, never a partial page.
        return {**result, 'state': 'failed', 'reason': result.get('reason') or 'the generate step returned no kept files'}
    kept = []
    for path in sorted(files):
        data = base64.b64decode(files[path], validate=True)
        artifact = fabric.artifact_store.put_text(data.decode('utf-8'))
        kept.append({'path': path, 'sha256': hashlib.sha256(data).hexdigest(), 'size_bytes': len(data),
                     'artifact': artifact.as_dict()})
    return {**result, 'kept_files': kept}


def run_command(
    authority,
    fabric,
    runner,
    context,
    *,
    experiment_id,
    run_id,
    runtime,
    arguments,
    timeout_seconds=15,
):
    run_id = _identifier(run_id, "run_id", maximum=128)
    if (
        runtime not in {"python", "bash", "node"}
        or not isinstance(arguments, (list, tuple))
        or not 1 <= len(arguments) <= 32
        or any(
            not isinstance(arg, str) or "\x00" in arg or len(arg.encode()) > 4096
            for arg in arguments
        )
        or sum(len(arg.encode()) for arg in arguments) > 16384
        or type(timeout_seconds) is not int
        or not 1 <= timeout_seconds <= MAX_RUN_SECONDS
    ):
        raise ValueError(
            f"Use Python, Bash or Node, 1–32 arguments, and a 1–{MAX_RUN_SECONDS} second timeout"
        )
    actor = context.principal.principal_id
    actor = "user" if actor.startswith("first-party-ui:") else actor
    _binding(authority, fabric, experiment_id, context.principal.principal_id)
    request = {
        "experiment_id": experiment_id,
        "run_id": run_id,
        "runtime": runtime,
        "arguments": list(arguments),
        "timeout_seconds": timeout_seconds,
        "actor": actor,
    }
    from .workflow_test_stage import execution_origin
    host_origin = execution_origin(fabric, context, request)
    if host_origin is not None:
        request['host_test_origin'] = host_origin
    keep = None if host_origin is None else host_origin.get('keep_paths')  # Source258: from the immutable plan only.
    encoded = _canonical_bytes(request)
    _wait_for_room(authority, runner, context, run_id)
    with ExitStack() as ownership:
        # Held through scan and copy only. The run then works on its own copy, so reads,
        # edits and other runs here don't wait on it, and source_sha256 stays exact.
        start = ExitStack()
        ownership.enter_context(start)
        _enter_start_lease(fabric, experiment_id, context, start)
        ownership.enter_context(_execution(fabric, experiment_id, run_id))
        connection = authority._connect()
        try:
            previous = connection.execute(
                "SELECT * FROM workspace_command_runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if previous is not None:
                if previous["request_json"] != encoded:
                    raise WorkspaceExperimentConflict(
                        "Run ID already names a different command. Choose a globally unique run_id "
                        "using this experiment_id plus a short command suffix; reuse it only for "
                        "the identical command. No process was started by this refusal."
                    )
                if previous["result_json"] is not None:
                    return {
                        **_row_result(fabric, previous),
                        "replayed": True,
                    }
                return {
                    "schema_version": 1,
                    "experiment_id": experiment_id,
                    "run_id": run_id,
                    "state": "interrupted",
                    "command": {key: request[key] for key in ("runtime", "arguments", "timeout_seconds")},
                    "record_sha256": _record_sha(previous),
                    "message": "Use a new run ID to retry; this run may have executed.",
                }
            if not sandbox_available(runner):
                raise WorkspaceExperimentConflict(
                    "Offline workspace execution requires the managed Linux sandbox"
                )
            binding = _binding(
                authority,
                fabric,
                experiment_id,
                context.principal.principal_id,
                live=True,
            )
            root = bound_workspace_root(authority, binding)
            from .workspace_experiments import WorkspaceExperimentAuthority

            branch = WorkspaceExperimentAuthority(
                authority.database_path,
                workspace_root=root,
                artifact_store=authority.artifact_store,
            )
            files, total_bytes = branch._scan(
                (".",),
                store_artifacts=False,
                owner_id=None,
                cancel_check=context.cancelled,
            )
            source_sha256 = hashlib.sha256(_canonical_bytes(files)).hexdigest()
            if context.cancelled() or context.deadline_expired():
                from .workspace_experiments import WorkspaceExperimentCancellationError

                raise WorkspaceExperimentCancellationError(
                    "Workspace command cancelled before admission"
                )
            _require_lease_time(runner, context, timeout_seconds)
            connection.execute("BEGIN IMMEDIATE")
            replaced = None
            if (
                # Per copy, so one busy project never stops another. MAX_EXPERIMENTS bounds the copies.
                connection.execute(
                    "SELECT count(*) FROM workspace_command_runs WHERE experiment_id=?", (experiment_id,)
                ).fetchone()[0]
                >= MAX_RETAINED_RUNS
            ):
                replaced = _disposable_run(connection, experiment_id, source_sha256)
                if replaced is None:
                    raise WorkspaceExperimentConflict(
                        "This copy's run history is full of runs that must stay; remove retained runs before starting more"
                    )
                # In this transaction, so a refused admission below puts the row back.
                connection.execute("DELETE FROM workspace_command_runs WHERE run_id=?", (replaced["run_id"],))
            # Hold the slot while reserving the task budget and inserting it.
            # The separate durable budget stays spent if this commit fails; never
            # refund an admitted attempt automatically. Unlock before execution.
            if context.admit_workspace_run is not None:
                context.admit_workspace_run()
            connection.execute(
                "INSERT INTO workspace_command_runs VALUES(?,?,?,NULL,NULL)",
                (run_id, experiment_id, encoded),
            )
            connection.execute("COMMIT")
            connection.close()
            connection = None
            if replaced is not None and replaced["log_name"] is not None:
                _unlink_owned_log(runner, replaced["log_name"])
            ident = "workspace-run/" + hashlib.sha256(run_id.encode()).hexdigest()
            worker = Path(__file__).resolve().with_name("workspace_run_worker.py")
            log_root = getattr(runner, "log_root", None)
            scratch_base = (
                Path(log_root).parent
                if isinstance(log_root, (str, Path))
                else authority.database_path.parent
            ) / "run-scratch"
            scratch_base.mkdir(parents=True, exist_ok=True, mode=0o700)
            owned_log = None
            hold_clock = getattr(context.cancel_signal, "hold_clock", None)
            # A long test run isn't the model's thinking time. The workflow deadline and Stop keep running.
            resume_clock = None if hold_clock is None else hold_clock()
            try:
                wait_ends = time.monotonic() + RUN_PRESSURE_WAIT_SECONDS
                for cpu_millicores, memory_bytes in _run_sizes(runner):
                    # The larger sizes share one wait. The smallest keeps its own: it's the end of the
                    # line, and the size a pending model load lets through.
                    smallest = (cpu_millicores, memory_bytes) == SMALLEST_RUN
                    pressure_wait = (RUN_PRESSURE_WAIT_SECONDS if smallest
                                     else max(0, math.ceil(wait_ends - time.monotonic())))
                    request = GlobalResourceRequest(
                        GLOBAL_RESOURCE_SCHEMA_VERSION,
                        ident,
                        ident,
                        ident,
                        "tool",
                        binding["capsule_id"],
                        AdmissionClass("batch"),
                        ResourceVector(cpu_millicores, memory_bytes, 1, 16 * 1024**2, 16 * 1024**2, {}),
                        time.time_ns(),
                        (timeout_seconds + 15 + pressure_wait) * 10**9,
                        300,
                        True,
                    )
                    try:
                        with tempfile.TemporaryDirectory(prefix="ar-run-", dir=scratch_base) as scratch:
                            marker = Path(scratch) / "copied"
                            native = _run_past_the_copy(
                                runner,
                                start,
                                marker,
                                request,
                                [
                                    base_interpreter(),
                                    "-I",
                                    "-B",
                                    str(worker),
                                    "--workspace",
                                    str(root),
                                    "--timeout",
                                    str(timeout_seconds),
                                    "--cpu-millicores",
                                    str(cpu_millicores),
                                    "--memory-bytes",
                                    str(memory_bytes),
                                    "--copied-marker",
                                    str(marker),
                                    "--command",
                                    json.dumps([runtime, *arguments]),
                                    *([] if keep is None else ["--keep", json.dumps(keep)]),
                                ],
                                cwd=worker.parent,
                                timeout_seconds=timeout_seconds + 10 + pressure_wait,
                                cancellation=context.effective_cancellation,
                                pressure_wait_seconds=pressure_wait,
                                wait_for_shortage=smallest,
                                steps_down=() if smallest else RUN_SIZE_HELPS,
                                whole_cpu_set=True,
                            )
                        break
                    except NativeProcessAdmissionRejected as rejected:
                        if smallest or not str(rejected).startswith(("insufficient_resources", "host_pressure_")):
                            raise
                path = Path(native.log_path)
                if (
                    path.is_symlink()
                    or path.resolve().parent != runner.log_root.resolve()
                ):
                    raise ValueError("Workspace command log ownership differs")
                owned_log = path
                with path.open("rb") as stream:
                    raw = stream.read(256 * 1024 + 1)
                if (
                    len(raw) > 256 * 1024
                    or len(raw) != native.log_bytes
                    or hashlib.sha256(raw).hexdigest() != native.log_sha256
                ):
                    raise ValueError("Workspace command log identity differs")
                if native.status in {"cancelled", "timeout", "output_limit"}:
                    try:
                        result = json.loads(raw)
                    except (ValueError, RecursionError):
                        result = None
                    if not isinstance(result, dict) or result.get('schema_version') != 1:
                        result = {"reason": "Workspace execution " + native.status}
                else:
                    result = json.loads(raw)
                    if (
                        not isinstance(result, dict)
                        or result.get("schema_version") != 1
                        or result.get("outcome") not in {"completed", "failed"}
                    ):
                        raise ValueError("Workspace command result is invalid")
                result = {
                    **result,
                    "state": native.status,
                    "native_log_sha256": native.log_sha256,
                    "native_log_bytes": native.log_bytes,
                }
                if native.status == "completed" and result.get("returncode") != 0:
                    result["state"] = "failed"
            except Exception as exc:
                result = {"state": "failed", "reason": str(exc)[:2000]}
                path = owned_log
            finally:
                if resume_clock is not None:
                    resume_clock()
            if keep is not None:
                result = _kept_files(fabric, result, keep)
                # The tree without the files this step writes, so a regenerated page alone is no progress.
                result['source_without_kept_sha256'] = hashlib.sha256(_canonical_bytes(
                    [row for row in files if row['path'] not in keep])).hexdigest()
            result.update(
                schema_version=1,
                experiment_id=experiment_id,
                run_id=run_id,
                source_sha256=source_sha256,
                source_bytes=total_bytes,
                source_modified=False,
            )
            connection = authority._connect()
            connection.execute(
                "UPDATE workspace_command_runs SET result_json=?,log_name=? WHERE run_id=?",
                (_canonical_bytes(result), None if path is None else path.name, run_id),
            )
            row = connection.execute(
                "SELECT * FROM workspace_command_runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                # The copy isn't held during a run, so its history can be cleaned up meanwhile.
                if path is not None:
                    _unlink_owned_log(runner, path.name)
                return {"schema_version": 1, "experiment_id": experiment_id, "run_id": run_id,
                        "state": "interrupted", "message": "This copy's history was removed during the run."}
            return {**_row_result(fabric, row), "replayed": False,
                    **({"replaced_old_run": replaced["run_id"]} if replaced is not None else {}),
                    "source_evidence": {
                        **_source_identity(experiment_id),
                        "scope": "new_run_attempt", "current_source_checked": False,
                        "source_observation": "before_execution_admission",
                        "post_execution_scan": False,
                        "guidance": "Use this returned run receipt and its available fields. A failed or "
                                    "interrupted attempt may have no returncode or log_tail. Reading test_result for the "
                                    "same run does not add confirmation or check the current copy. "
                                    "The source_sha256 was captured before execution admission, not by "
                                    "a post-run scan. Later edits are not covered; use changes to compare "
                                    "this receipt with test_evidence.matching_runs for the current copy. "
                                    "Do not rerun passing tests merely because a file hash differs from "
                                    "the manifest hash.",
                    }}
        finally:
            if connection is not None:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                connection.close()
