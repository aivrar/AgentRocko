"""An explicit, granted workspace test is host work, not model-authored output."""
import hashlib
import json
import re
import time

from .log_failure_note import note_failure


KIND = 'workspace_test'
INVOCATION_PREFIX = 'workflow-host-test-'
CHECK_ID = 'workspace-test-recorded'
FAILED_REASON = 'host_test_failed'
NOT_RUNNABLE_REASON = 'host_test_not_runnable'
# Source303 (auditor, gap C): a generate step that ran and exited 0 but did not write a keep path can't be fixed by the
# editor: the stage's own command is wrong (3-ter: `--stdout` prints the page instead of writing it). It goes back to
# the lead with the host's message instead of into a repair round. The text is the sandbox entry's own refusal
# (workspace_run_command._kept), as the host records it (self_build_behavioral_qualification._kept_reply).
CONFIG_FAILED_REASON = 'host_test_config_failed'
_KEEP_PATH_NOT_WRITTEN = 'kept output refused: the generate step did not write '
# What a shell returns when it couldn't start the command at all.
_NOT_RUNNABLE_CODES = frozenset({126, 127})
_FAILURE_LINE = re.compile(r'^(?:FAIL|ERROR|FAILED)\b.*$|^\w*(?:Error|Exception)\b.*$|^Ran \d+ tests?\b.*$', re.M)
_TOTALS = re.compile(r'^(?:Ran \d+ tests?\b|FAILED \(|FAILED$)')
_TEST = re.compile(r'^(FAIL|ERROR): \S+ \((\S+)\)$')
# Source258: a host test stage's optional generate step, whose keep_paths the host writes from its output.
GENERATE_PREFIX = 'workflow-generate-'
MAX_KEEP_PATHS = 16
MAX_KEEP_PATH_BYTES = 512
GENERATED_NOTE = ("Host-generated: after the edits the host ran this stage's generate command and wrote these files "
                  "from its output. Nobody hand-wrote them; judge them as that command's result.")
GENERATE_FIELDS = ('runtime', 'arguments', 'timeout_seconds')


def merged_stage_refusal(workload_id):
    return (f'Workload {workload_id} has test_command, so it is a host test step: no model runs and it edits '
            'nothing. Use two workloads: an editing worker with the prompt, budget and file_scopes and no '
            'test_command, then a test step with test_command only, depending on that worker.')


def is_test_stage(spec):
    return 'test_command' in spec


def has_dependent_host_test(spec, workloads):
    """Read immutable dependency edges; this does not grant or reserve a test."""
    if spec['role'] != 'worker' or is_test_stage(spec):
        return False
    by_id = {row['workload_id']: row for row in workloads}
    pending = [dependency for row in by_id.values() if is_test_stage(row)
               for dependency in row['depends_on']]
    seen = set()
    while pending:
        current = pending.pop()
        if current == spec['workload_id']:
            return True
        if current not in seen:
            seen.add(current)
            pending.extend(by_id[current]['depends_on'])
    return False


def edit_workers(workload_id, workloads):
    """The editing workers behind a test stage: who a failed test goes back to."""
    by_id = {row['workload_id']: row for row in workloads}
    found, seen, pending = set(), set(), list(by_id[workload_id]['depends_on'])
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        row = by_id[current]
        pending.extend(row['depends_on'])
        if (row['role'] == 'worker' and row['routing_phase'] == 'operation.workspace-edit.worker'
                and not is_test_stage(row)):
            found.add(current)
    return sorted(found)


def has_repair_worker(plan, workload_id):
    """A repair round's plan is trimmed, so this reads the original assignments."""
    original = (plan.get('workflow_context') or {}).get('original_workloads', plan['workloads'])
    return bool(edit_workers(workload_id, original))


def stage_config_failed(shown):
    """Source303: the generate step itself ran and exited 0, but did not write a path it promised to keep."""
    return (shown.get('host_step') == 'generate' and shown.get('returncode') == 0
            and str(shown.get('reason') or '').startswith(_KEEP_PATH_NOT_WRITTEN))


def config_failure_reason(fabric, workload_id, receipt):
    """Source303: the workflow's stop reason for a stage-config failure, with the host's own message for the lead."""
    try:
        message = str(verified_result(fabric, receipt).get('reason') or '')
    except (ValueError, KeyError, TypeError, StopIteration) as noted:
        note_failure("workflow_test_stage.config_failure_message_unreadable",
                     "The host's own record of a stage-config failure could not be read; the workflow's stop reason says the code without the host's message.",
                     component="workflow_test_stage", error=noted, code="stage_record_unreadable",
                     correlation={"workload_id": workload_id})
        message = ''
    text = f'test_stage_config_failed:{workload_id}' + (f': {message}' if message else '')
    return text.encode('utf-8')[:500].decode('utf-8', 'ignore')


def failure_detail(workload_id, result):
    """A repair finding: the run's totals, each distinct error line, then each failing test, all once. From the whole
    log's failure lines when the sandbox saved them, else from the tail; the log's end if it has none."""
    log = result.get('log_tail') or result.get('reason') or ''
    saved = result.get('failure_lines')
    found = ([line for line in saved if isinstance(line, str)] if isinstance(saved, list)
             else _FAILURE_LINE.findall(log))
    lines = []
    for line in found:
        line = line.strip()[:160]
        if line and line not in lines:
            lines.append(line)
    if lines:
        totals = [line for line in lines if _TOTALS.match(line)]
        tests = [line for line in lines if _TEST.match(line)]
        errors = [line for line in lines if line not in totals and line not in tests]
        # The cause survives a cut better than the list of names, so errors come before tests.
        lines = totals + errors + [_TEST.sub(lambda m: f'{m.group(1)}: {m.group(2)}', line) for line in tests]
    else:
        lines = log.strip().splitlines()[-10:]
    if result.get('host_step') == 'generate':  # Source258: the generate step failed, so no test ran.
        head = (f"Host generate step of {workload_id} ended {result['state']}, return code {result.get('returncode')}. "
                + (str(result['reason'])[:300] + ' | ' if result.get('reason') else ''))
    else:
        head = f"Host test {workload_id} ended {result['state']}, return code {result.get('returncode')}. "
    text = head + ' | '.join(lines)
    return text.encode('utf-8')[:1024].decode('utf-8', 'ignore')


def failed_test_findings(fabric, original, saved):
    """One finding per editing worker behind each failed test. Empty when no test failed this way."""
    findings = []
    for row in saved['operation']['workloads']:
        if row.get('failure_reason') == FAILED_REASON:
            result = verified_result(fabric, saved['outputs'][row['workload_id']])
            findings.extend(dict(workload_id=worker, kind='repairable',
                                 detail=failure_detail(row['workload_id'], result))
                            for worker in edit_workers(row['workload_id'], original))
    return findings


def validate_test_stage(spec):
    """Validate only the opt-in extension; old seven-field plans are unchanged."""
    if not is_test_stage(spec):
        return
    if spec.get('role') != 'worker' or spec.get('routing_phase') != 'operation.workspace-edit.worker':
        raise ValueError('test_command requires the workspace-edit worker role')
    from .task_workspace_authorization import validate_workspace_task
    command = spec['test_command']
    options = validate_workspace_task(dict(experiment_id='validation', editable_paths=[],
        commands=[command], max_writes=0, max_runs=1))
    if options['commands'] != [command]:
        raise ValueError('test_command must be an exact canonical granted command')
    if 'generate' in spec:
        _validate_generate(spec)


def generate_command(spec):
    return {key: spec['generate'][key] for key in GENERATE_FIELDS}


def generate_identity(operation_id, workload_id):
    raw = json.dumps([operation_id, workload_id, 'generate'], separators=(',', ':')).encode()
    return GENERATE_PREFIX + hashlib.sha256(raw).hexdigest()


def _validate_generate(spec):
    """Source258: the generate step runs before the test; the host writes its keep_paths into the copy."""
    generate = spec['generate']
    if type(generate) is not dict or set(generate) != {*GENERATE_FIELDS, 'keep_paths'}:
        raise ValueError('generate takes runtime, arguments, timeout_seconds and keep_paths')
    keep = generate['keep_paths']
    if (type(keep) is not list or not 1 <= len(keep) <= MAX_KEEP_PATHS
            or any(type(path) is not str or len(path.encode()) > MAX_KEEP_PATH_BYTES for path in keep)
            or len(set(keep)) != len(keep)):
        raise ValueError(f'keep_paths takes 1 to {MAX_KEEP_PATHS} unique copy-relative files of at most '
                         f'{MAX_KEEP_PATH_BYTES} bytes each')
    from .task_workspace_authorization import validate_workspace_task
    command = generate_command(spec)
    options = validate_workspace_task(dict(experiment_id='validation', editable_paths=list(keep),
        commands=[command], max_writes=len(keep), max_runs=1))
    if options['commands'] != [command] or options['editable_paths'] != keep:
        raise ValueError('generate must be an exact canonical command and keep_paths exact canonical files')
    check_stage_timeouts(command['timeout_seconds'], spec['test_command']['timeout_seconds'])
    check_keep_paths(spec['test_command'], command, keep)


def check_stage_timeouts(generate_seconds, test_seconds):
    """Source329a (fix 2): generate and the test run in one host test stage, so their timeouts share its time
    (stage_run_seconds). A refusal names the value that would be accepted: before, it named only the total, and the
    lead's first change was refused in every run (test 1800 and generate 120 asked; both fields said "at most 1800")."""
    limit = stage_run_seconds()
    if generate_seconds + test_seconds <= limit:
        return
    if generate_seconds < limit:
        accepted = (f'with generate at {generate_seconds}, test_command timeout_seconds may be at most '
                    f'{limit - generate_seconds}')
    elif test_seconds < limit:
        accepted = f'with test_command at {test_seconds}, generate timeout_seconds may be at most {limit - test_seconds}'
    else:
        accepted = f'lower them so the two add up to at most {limit}'
    raise ValueError(f'generate and test_command timeouts together must fit in {limit} seconds: {accepted}')


def check_keep_paths(test_command, command, keep):
    """Source258's rule, held to what it says (Source329a, fix 2): a keep path is a file the generate command creates,
    so it cannot be the test (runs_kept_test, the Source196 floor) or the file the generate command's runtime runs
    (generate_programs). Before, any word of either command equal to a keep path was refused, also the file the
    generate command writes ("... > docs/LINEKIT.txt"), which the lead's first change named in two runs; the refusal
    came after its agents were made."""
    runs = generate_programs(command)
    for path in keep:
        if path in runs or runs_kept_test(test_command, {path}):
            raise ValueError(f'keep path {path} is a file the test or generate command runs. The generate command '
                             'itself creates each keep path after the edits, so a keep path cannot be the test or '
                             'the generator itself. Name it in the generate command only where the command writes '
                             f'it (such as "> {path}" in a bash command, or an output argument of its script)')


# Source329a (R2): the options of the runtimes that take the next word as their value (python -W, -X and
# --check-hash-based-pycs; bash -o, -O, +o, +O, --rcfile and --init-file; node -r, -C and value options),
# so that word is not read as the script.
_VALUE_FLAGS = {'python': 'WX', 'bash': 'oO', 'node': 'rC'}
_VALUE_OPTIONS = {
    'python': frozenset({'--check-hash-based-pycs'}),
    'bash': frozenset({'--rcfile', '--init-file'}),
    'node': frozenset({
        '--require', '--import', '--conditions', '--loader', '--env-file', '--input-type',
        '--test-name-pattern', '--test-reporter', '--test-reporter-destination',
        '--test-concurrency', '--test-shard', '--max-old-space-size',
    }),
}


def generate_programs(command, *, include_modules=True):
    """Source329a (fix 2, R2): the copy-relative file the generate command's runtime is handed to run: python's
    script or -m module, bash's script, or node's script. Only what is certain: nothing inside a -c/-e/-p text is read
    (a reader of a bash text took a here-document's line for a program and refused a good command), and a file the
    command only reads or writes is not in it."""
    runtime = command['runtime']
    words = iter([word for word in command.get('arguments', ()) if isinstance(word, str)])
    for word in words:
        if word == '--':
            script = next(words, None)
            return set() if script is None else {_copy_path(script)}
        if word.startswith('--'):
            if runtime == 'node' and word in ('--eval', '--print'):
                return set()
            if word in _VALUE_OPTIONS.get(runtime, ()):
                next(words, None)
            continue
        if len(word) > 1 and word[0] in ('-+' if runtime == 'bash' else '-'):
            flags = word[1:]
            for at, flag in enumerate(flags):
                if flag == 'c' or (runtime == 'bash' and flag == 's') or (runtime == 'node' and flag in ('e', 'p')):
                    return set()  # Inline code (-c/-e/-p) or bash stdin: no file is handed to the runtime.
                if runtime == 'python' and flag == 'm':
                    if not include_modules:
                        return set()
                    module = (flags[at + 1:] or next(words, '')).replace('.', '/')
                    return {module + '.py', module + '/__main__.py'} if module else set()
                if flag in _VALUE_FLAGS.get(runtime, ''):
                    if not flags[at + 1:]:
                        next(words, None)
                    break
            continue
        return set() if word == '-' else {_copy_path(word)}
    return set()


def _copy_path(word):
    return word.replace('\\', '/').removeprefix('./').rstrip('/')


def generate_ok(result, spec):
    files = result.get('kept_files')
    return (result['state'] == 'completed' and result.get('returncode') == 0 and isinstance(files, list)
            and [item.get('path') for item in files] == sorted(spec['generate']['keep_paths']))


def generate_failure(result):
    """What a failed generate step shows: its own record, marked, never a passing state."""
    return {**result, 'host_step': 'generate', 'state': 'failed' if result['state'] == 'completed' else result['state']}


def generated_evidence(result, applied):
    """Source258: the stage body's record of its generate step; files only once they were written into the copy."""
    files = [{key: item[key] for key in ('path', 'sha256', 'size_bytes')} for item in result.get('kept_files') or ()]
    return dict(note=GENERATED_NOTE, run=result, files=files if applied else [])


def run_identity(operation_id, workload_id):
    raw = json.dumps([operation_id, workload_id], separators=(',', ':')).encode()
    return 'workflow-test-' + hashlib.sha256(raw).hexdigest()


def execution_origin(fabric, context, request):
    """Bind only host invocations to their immutable plan, never user arguments."""
    if not context.request_id.startswith('tool/' + INVOCATION_PREFIX):
        return None
    if not context.operation_id or not context.mediated_workload_id:
        raise PermissionError('host test requires a mediated workflow stage')
    plan = fabric._operation_plan(context.operation_id)
    spec = next((s for s in plan['workloads'] if s['workload_id'] == context.mediated_workload_id), None)
    if spec is None or not is_test_stage(spec):
        raise PermissionError('host test differs from its immutable stage')
    validate_test_stage(spec)
    if context.principal.principal_id != 'capsule/' + spec['capsule_id']:
        raise PermissionError('host test actor differs from its immutable stage')
    original = (plan.get('workflow_context') or {}).get('original_request')
    preflight(fabric, spec, original)
    task = fabric.task_workspace_authority.assignment_context(spec['capsule_id'], original)
    # Source258: the stage's generate run has its own id, command and keep paths, all from the immutable plan.
    generating = 'generate' in spec and request['run_id'] == generate_identity(context.operation_id, spec['workload_id'])
    command = generate_command(spec) if generating else spec['test_command']
    if ((not generating and request['run_id'] != run_identity(context.operation_id, spec['workload_id']))
            or request['experiment_id'] != task['options']['experiment_id']
            or {k: request[k] for k in command} != command):
        raise PermissionError('host test command or copy differs from its immutable stage')
    return dict(schema_version=1, operation_id=context.operation_id, workload_id=spec['workload_id'],
                **(dict(step='generate', keep_paths=list(spec['generate']['keep_paths'])) if generating else {}))


def preflight(fabric, spec, original_request, *, preview=False):
    validate_test_stage(spec)
    authority = fabric.task_workspace_authority
    if original_request is None or authority is None:
        if preview:
            return {'state': 'original_request_required'}
        raise PermissionError('host test requires the original user workspace test grant')
    task = authority.assignment_context(spec['capsule_id'], original_request)
    if task is None or task['state'] != 'active':
        raise PermissionError('host test command is outside the active original workspace grant: '
                              'this agent has no active grant for the project')
    from .task_new_projects import command_granted
    if not command_granted(task, spec['test_command']):
        raise PermissionError('host test command is outside the active original workspace grant. Allowed: '
                              + json.dumps(task['options']['commands']))
    if task['options']['max_runs'] < 1:
        raise PermissionError('host test command is outside the active original workspace grant: it allows no test runs')
    if 'generate' in spec:  # Source258
        if not command_granted(task, generate_command(spec)):
            raise PermissionError('host generate command is outside the active original workspace grant. Allowed: '
                                  + json.dumps(task['options']['commands']))
        if task['options']['max_runs'] < 2:
            raise PermissionError('host generate command is outside the active original workspace grant: it allows '
                                  'fewer than the two runs a generate step and its test need')
    return {'state': 'available_at_preview', 'command': spec['test_command'],
            'remaining_attempts_checked_at_execution': True}


def stage_run_seconds():
    """Source329a (fix 2): the time one host test stage has for its commands, the test alone or generate and the test
    together: workspace_commands.MAX_RUN_SECONDS. The one number the stage's checks, its lease and the tools' words
    about it come from."""
    from .workspace_commands import MAX_RUN_SECONDS
    return MAX_RUN_SECONDS


def stage_lease_seconds():
    """Source328a (item j): a host test stage's resource lease. The start rules accept command timeouts up to
    MAX_RUN_SECONDS (a test alone, or generate and test together), and a run must end RUN_LEASE_MARGIN_SECONDS
    before its step's lease does (workspace_commands._require_lease_time), while the lease is already running when
    the step gets to that check. So the lease holds the largest accepted timeout, that margin, and the same margin
    once more for the step's own start. Before, the lease was 1800 seconds, the same as the largest timeout: the top
    of the accepted range could never run and failed only at the test step, after the worker's whole job
    (Run 6B: 1800 seconds asked, "at most 1738 seconds")."""
    from .workspace_commands import RUN_LEASE_MARGIN_SECONDS
    return stage_run_seconds() + 2 * RUN_LEASE_MARGIN_SECONDS


def resource_request(operation_id, spec, submitted_at_ns):
    from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
    from .resource_contracts import AdmissionClass, ResourceVector
    # The normal command service separately admits and owns the sandbox.
    # This small coordinator reservation consumes no model/provider/GPU slot.
    return GlobalResourceRequest(GLOBAL_RESOURCE_SCHEMA_VERSION,
        run_identity(operation_id, spec['workload_id']), operation_id, spec['workload_id'],
        'tool', spec['capsule_id'], AdmissionClass('batch'),
        ResourceVector(500, 256 * 1024**2, 1, 16 * 1024**2, 16 * 1024**2, {}),
        submitted_at_ns, stage_lease_seconds() * 10**9, 500, True)


def canonical_run_request(experiment_id, run_id, command, actor, origin):
    return dict(experiment_id=experiment_id, run_id=run_id, **command,
                actor=actor, host_test_origin=origin)


def recorded_run(fabric, experiment_id, run_id, command, actor, origin):
    """Read an exact owned run, including interrupted/failed runs, without effects."""
    from .workspace_commands import _binding, _canonical_bytes, _row_result
    authority = fabric.workspace_experiments
    _binding(authority, fabric, experiment_id, actor)
    connection = authority._connect()
    try:
        row = connection.execute('SELECT * FROM workspace_command_runs WHERE run_id=?', (run_id,)).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    expected = canonical_run_request(experiment_id, run_id, command, actor, origin)
    if row['request_json'] != _canonical_bytes(expected):
        raise PermissionError('host test run ID belongs to another command, actor or stage')
    return _row_result(fabric, row)


def current_source(fabric, capsule_id, experiment_id, *, cancellation=None):
    from .workspace_commands import compare_changes
    value = compare_changes(fabric.workspace_experiments, fabric, experiment_id,
        principal_id='capsule/' + capsule_id,
        cancel_check=None if cancellation is None else cancellation.is_set)
    return value['test_evidence']


def policy_binding(fabric, capsule, spec):
    # The existing tool authority binding requires route metadata. This reserved
    # non-routable descriptor is ONLY a policy binding, never a provider, request,
    # model identity, model observation or resource reservation.
    from .model_provider import ModelRoute
    return fabric._recursive_routing_binding(capsule, spec['routing_phase'], 'worker',
        route=ModelRoute('agent-rocko.host-test', 'http://127.0.0.1:1', 'no-model'))


def _intent(fabric, operation_id, workload_id):
    authority = fabric._operation_authority(operation_id)
    events = authority.event_store.read_correlation(authority.stream_id,
        'host-test/' + workload_id)
    matches = [event for event in events if event.event_type == 'workflow.host_test.prepared']
    if len(matches) > 1:
        raise ValueError('ambiguous host test intent')
    return None if not matches else dict(matches[0].payload)


def _publish(fabric, spec, context, intent, result, generated=None):
    """result is the test's record; None when the generate step failed and no test ran (Source258)."""
    from .harness_event_store import HarnessEventSpec
    from .recursive_operation_supervisor import SupervisedAcceptanceEvidence, SupervisedWorkloadOutcome
    from .orchestrator_fabric import AGENT_ROCKO_MASTER_CAPSULE_ID
    from .harness_event_store import operation_stream_id
    body = dict(schema_version=1, execution_kind=KIND,
        operation_id=context.operation_id, workload_id=spec['workload_id'],
        actor=intent['actor'], experiment_id=intent['arguments']['experiment_id'],
        run_id=intent['arguments']['run_id'], test_result=result)
    if 'generate' in spec:
        body['generated'] = generated_evidence(generated, result is not None)
    shown = result if result is not None else generate_failure(generated)
    artifact = fabric.artifact_store.put_text(json.dumps(body, sort_keys=True,
        ensure_ascii=False, allow_nan=False, separators=(',', ':')), media_type='application/json')
    master = fabric._retained_capsule(AGENT_ROCKO_MASTER_CAPSULE_ID)
    payload = dict(operation_id=context.operation_id, workload_id=spec['workload_id'],
        capsule_id=spec['capsule_id'], role=spec['role'], routing_phase=spec['routing_phase'],
        attempt=context.attempt, artifact=artifact.as_dict(), execution_kind=KIND,
        host_test_record_sha256=shown['record_sha256'],
        steering=intent['steering'])
    fabric.event_store.append_command(
        command_id=f"record-output-{context.operation_id}-{spec['workload_id']}-{context.attempt}",
        command=dict(operation_id=context.operation_id, workload_id=spec['workload_id'],
                     attempt=context.attempt, artifact_sha256=artifact.sha256),
        stream_id=operation_stream_id(master.session, context.operation_id), stream_kind='operation',
        session=master.session, operation_id=context.operation_id, correlation_id=spec['workload_id'],
        events=(HarnessEventSpec('orchestrator.workload.output_recorded', payload),))
    # A failed test can't be approved, so with someone to repair it no review starts: this stage
    # fails, its dependents don't run, and the workflow sends the saved log to the editing workers.
    if result is None and stage_config_failed(shown):
        return SupervisedWorkloadOutcome('failed', failure_reason=CONFIG_FAILED_REASON)
    if shown['state'] != 'completed' and shown.get('returncode') in _NOT_RUNNABLE_CODES:
        return SupervisedWorkloadOutcome('failed', failure_reason=NOT_RUNNABLE_REASON)
    if shown['state'] != 'completed' and has_repair_worker(fabric._operation_plan(context.operation_id), spec['workload_id']):
        return SupervisedWorkloadOutcome('failed', failure_reason=FAILED_REASON)
    # With nobody to repair it, a failed test is recorded NEGATIVE evidence for
    # the reviewer; the acceptance gate below cannot accept a failed test.
    return SupervisedWorkloadOutcome('succeeded',
        (SupervisedAcceptanceEvidence(CHECK_ID, 'passed', artifact.sha256),))


def execute(fabric, spec, context, workspace_task, cancellation):
    from .harness_event_store import HarnessEventSpec
    from .mediated_tool_execution import MediatedToolExecutor
    from .mediated_tool_builtin import mediated_tool_invocation_for_binding
    from .task_workspace_authorization import TaskApprovalRouter
    from .model_provider import ModelExecutionCancelled
    plan = fabric._operation_plan(context.operation_id)
    original = (plan.get('workflow_context') or {}).get('original_request')
    preflight(fabric, spec, original)
    capsule = fabric._retained_capsule(spec['capsule_id'])
    binding = policy_binding(fabric, capsule, spec)
    registry, manifest = fabric._recursive_tool_manifest(capsule, binding, workspace_task=workspace_task)
    tool = next(row for row in manifest['tools'] if row['tool_id'] == 'application.workspaces.run_tests')
    run_id = run_identity(context.operation_id, spec['workload_id'])
    args = dict(experiment_id=workspace_task['options']['experiment_id'], run_id=run_id, **spec['test_command'])
    invocation = mediated_tool_invocation_for_binding(
        invocation_id=INVOCATION_PREFIX + run_id.removeprefix('workflow-test-'),
        operation_id=context.operation_id, workload_id=spec['workload_id'], workload_attempt=context.attempt,
        tool_id=tool['tool_id'], tool_version=tool['version'], arguments=args, binding=binding,
        lease_id=context.receipt.lease_id, fencing_token=context.receipt.fencing_token,
        created_at_ns=context.receipt.admitted_at_ns)
    generate = spec.get('generate')
    if generate is not None:  # Source258: the generate run, through the same tool and fence as the test.
        generate_args = dict(experiment_id=args['experiment_id'],
                             run_id=generate_identity(context.operation_id, spec['workload_id']), **generate_command(spec))
        generate_invocation = mediated_tool_invocation_for_binding(
            invocation_id=INVOCATION_PREFIX + generate_args['run_id'].removeprefix(GENERATE_PREFIX),
            operation_id=context.operation_id, workload_id=spec['workload_id'], workload_attempt=context.attempt,
            tool_id=tool['tool_id'], tool_version=tool['version'], arguments=generate_args, binding=binding,
            lease_id=context.receipt.lease_id, fencing_token=context.receipt.fencing_token,
            created_at_ns=context.receipt.admitted_at_ns)
    mediator = MediatedToolExecutor(registry, fabric._operation_authority(context.operation_id),
        fabric.resource_broker, workspace_root=fabric.capsule_workspace_root(capsule.capsule_id),
        debug_log=fabric.operation_log, task_approval_authority=TaskApprovalRouter(
            fabric.task_build_authority, fabric.task_workspace_authority, fabric.task_execution_authority))
    mediator.validate_invocation_authority(invocation, binding)
    if generate is not None:
        mediator.validate_invocation_authority(generate_invocation, binding)
    mediator._validate_active_workload(invocation, now_ns=time.time_ns())
    if cancellation is not None and cancellation.is_set():
        raise ModelExecutionCancelled()
    origin = dict(schema_version=1, operation_id=context.operation_id, workload_id=spec['workload_id'])
    intended = dict(schema_version=1, actor='capsule/' + capsule.capsule_id,
        arguments=args, origin=origin, invocation=invocation.as_dict(),
        steering=[dict(steering_id=item.steering_id, instruction_sha256=item.instruction_sha256)
                  for item in context.steering],
        **({} if generate is None else dict(generate_arguments=generate_args,
            generate_invocation=generate_invocation.as_dict(),
            generate_origin=dict(origin, step='generate', keep_paths=list(generate['keep_paths'])))))
    intent = _intent(fabric, context.operation_id, spec['workload_id'])
    if intent is not None and intent != intended:
        raise PermissionError('host test intent or execution fence changed; no test repeated')
    if intent is None:
        authority = fabric._operation_authority(context.operation_id)
        fabric.event_store.append_command(command_id=invocation.invocation_id, command=intended,
            stream_id=authority.stream_id, stream_kind='operation', session=authority.session,
            operation_id=context.operation_id, correlation_id='host-test/' + spec['workload_id'],
            events=(HarnessEventSpec('workflow.host_test.prepared', intended),))
        intent = intended
    def saved():
        return recorded_run(fabric, args['experiment_id'], run_id, spec['test_command'], intent['actor'], origin)
    generated = None
    if generate is not None:
        generated = _run_once(mediator, generate_invocation, binding, cancellation, lambda: recorded_run(
            fabric, args['experiment_id'], generate_args['run_id'], generate_command(spec), intent['actor'],
            intent['generate_origin']))
        if not isinstance(generated, dict):
            return generated
        if not generate_ok(generated, spec):
            mediator._validate_active_workload(invocation, now_ns=time.time_ns())
            if cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled()
            return _publish(fabric, spec, context, intent, None, generated)
        stopped = _write_kept(fabric, spec, context, binding, manifest, mediator, generated, cancellation)
        if stopped is not None:
            return stopped
    result = _run_once(mediator, invocation, binding, cancellation, saved)
    if not isinstance(result, dict):
        return result
    mediator._validate_active_workload(invocation, now_ns=time.time_ns())
    if cancellation is not None and cancellation.is_set():
        raise ModelExecutionCancelled()
    return _publish(fabric, spec, context, intent, result, generated)


def _run_once(mediator, invocation, binding, cancellation, saved):
    """One host command, read from its canonical record when it already ran; never repeated when uncertain."""
    result = saved()
    if result is None:
        try:
            mediator.execute(invocation, binding, cancellation=cancellation)
        except Exception as error:
            # The exact command may have committed before its outer tool return
            # was lost. Only that canonical record can close this gap.
            if saved() is None:
                from .task_workspace_authorization import WorkspaceTaskAttemptLimitReached
                if (isinstance(error, WorkspaceTaskAttemptLimitReached)
                        and error.code == 'workspace_task_run_limit_reached'
                        and mediator._prepared_event(mediator._events(invocation.invocation_id)) is None):
                    from .recursive_operation_supervisor import SupervisedWorkloadOutcome
                    return SupervisedWorkloadOutcome('failed',
                        failure_reason='host_test_original_run_allowance_exhausted')
                raise
            from .model_provider import ModelExecutionCancelled  # As the line above: imported only on this path.
            if not isinstance(error, ModelExecutionCancelled):  # A Stop after the command ran is no failure.
                note_failure("workflow_test_stage.host_command_return_lost",
                             "A host command's call ended with an error, but its record shows it ran; the record's result was used.",
                             component="workflow_test_stage", error=error, code="host_command_return_lost",
                             correlation={"invocation_id": getattr(invocation, "invocation_id", None)})
        result = saved()
    if result is None or result['state'] in {'running', 'interrupted'}:
        raise RuntimeError('host test outcome is uncertain; no automatic repeat')
    return result


def _write_kept(fabric, spec, context, binding, manifest, mediator, generated, cancellation):
    """Source258: each kept file goes into the copy as this stage's own write_file or create_file call. Its scope is exactly
    its keep_paths, so the grant, CAS and the shared write limit apply. A file that already holds the kept bytes (a
    resumed stage) is left alone."""
    from .harness_artifacts import ImmutableHarnessArtifact
    from .mediated_tool_builtin import mediated_tool_invocation_for_binding
    from .model_provider import ModelExecutionCancelled
    from .task_workspace_authorization import WorkspaceTaskAttemptLimitReached
    from .workspace_file_edits import read_file
    tools = {row['tool_id']: row for row in manifest['tools']}
    principal = 'capsule/' + spec['capsule_id']
    for item in generated['kept_files']:
        data = fabric.artifact_store.read(ImmutableHarnessArtifact(**item['artifact']))
        if hashlib.sha256(data).hexdigest() != item['sha256']:
            raise ValueError('kept file content differs from its run record')
        now = read_file(fabric.workspace_experiments, fabric, generated['experiment_id'], item['path'],
                        principal_id=principal)
        if now['sha256'] == item['sha256']:
            continue
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        # An existing file is replaced against its current hash; a new one is created, as an editor would.
        tool = tools['application.workspaces.write_file' if now['exists'] else 'application.workspaces.create_file']
        arguments = dict(experiment_id=generated['experiment_id'], path=item['path'], content=data.decode('utf-8'),
                         **({'expected_sha256': now['sha256']} if now['exists'] else {}))
        identity = hashlib.sha256(json.dumps([context.operation_id, spec['workload_id'], context.attempt,
            context.receipt.lease_id, item['path'], item['sha256'], now['sha256']],
            separators=(',', ':')).encode()).hexdigest()
        invocation = mediated_tool_invocation_for_binding(invocation_id='workflow-host-generated-' + identity,
            operation_id=context.operation_id, workload_id=spec['workload_id'], workload_attempt=context.attempt,
            tool_id=tool['tool_id'], tool_version=tool['version'], arguments=arguments, binding=binding,
            lease_id=context.receipt.lease_id, fencing_token=context.receipt.fencing_token,
            created_at_ns=context.receipt.admitted_at_ns)
        mediator.validate_invocation_authority(invocation, binding)
        try:
            mediator.execute(invocation, binding, cancellation=cancellation)
        except WorkspaceTaskAttemptLimitReached:
            from .recursive_operation_supervisor import SupervisedWorkloadOutcome
            return SupervisedWorkloadOutcome('failed', failure_reason='host_generate_write_allowance_exhausted')
        after = read_file(fabric.workspace_experiments, fabric, generated['experiment_id'], item['path'],
                          principal_id=principal)
        if after['sha256'] != item['sha256']:
            raise RuntimeError('a kept file did not reach the copy; no automatic repeat')
    return None


def verified_result(fabric, receipt):
    """Typed host provenance is checked against the immutable plan AND command."""
    plan = fabric._operation_plan(receipt['operation_id'])
    spec = next(s for s in plan['workloads'] if s['workload_id'] == receipt['workload_id'])
    if not is_test_stage(spec):
        if 'execution_kind' in receipt:
            raise ValueError('host test receipt does not name a host stage')
        return None
    if (receipt.get('execution_kind') != KIND or 'model_result_sha256' in receipt
            or any(receipt.get(k) != spec[k] for k in ('capsule_id', 'role', 'routing_phase'))
            or fabric._operation_outputs(receipt['operation_id']).get(spec['workload_id']) != receipt):
        raise ValueError('host test output differs from its recorded stage')
    from .harness_artifacts import ImmutableHarnessArtifact
    body = json.loads(fabric.artifact_store.read(ImmutableHarnessArtifact(**receipt['artifact'])))
    intent = _intent(fabric, receipt['operation_id'], spec['workload_id'])
    if intent is None:
        raise ValueError('host test output has no prepared identity')
    args = intent['arguments']
    result = recorded_run(fabric, args['experiment_id'], run_identity(receipt['operation_id'], spec['workload_id']),
        spec['test_command'], 'capsule/' + spec['capsule_id'], intent['origin'])
    expected = dict(schema_version=1, execution_kind=KIND, operation_id=receipt['operation_id'],
        workload_id=spec['workload_id'], actor='capsule/' + spec['capsule_id'],
        experiment_id=args['experiment_id'], run_id=args['run_id'], test_result=result)
    shown, generated = result, None
    if 'generate' in spec:  # Source258
        generated = recorded_run(fabric, args['experiment_id'],
            generate_identity(receipt['operation_id'], spec['workload_id']), generate_command(spec),
            'capsule/' + spec['capsule_id'], intent.get('generate_origin'))
        if generated is None:
            raise ValueError('host test output has no generate record')
        expected['generated'] = generated_evidence(generated, result is not None)
        if result is None and not generate_ok(generated, spec):
            shown = generate_failure(generated)
    if (body != expected or shown is None or shown['state'] in {'running', 'interrupted'}
            or receipt.get('host_test_record_sha256') != shown['record_sha256']):
        raise ValueError('host test result differs from its canonical command record')
    if generated is not None:
        # The editor's tree without the generated files (Source257's no-progress check reads this).
        return {**shown, 'generated_from_sha256': generated.get('source_without_kept_sha256',
                                                                generated['source_sha256'])}
    return shown


FAST_PATH_ENV = 'AR_HARNESS_FAST_PATH'  # The user's setting (Source196): on by default; only an explicit off is exported.
FAST_PATH_ACCEPTED = 'host_test_accepted_unreviewed'
# Past either limit the change is no longer small, so it is planned again with a reviewer.
FAST_PATH_MAX_FILES = 4
FAST_PATH_MAX_BYTES = 64 * 1024


def fast_path_shape(workloads):
    """Source196: one editing worker, host test stages that each check its work, and nothing else. Only this plan may
    run with no reviewer, and only while the person's setting is on."""
    from .harness_settings_live import live_env  # The saved setting now (a start-up override still wins).
    if live_env(FAST_PATH_ENV, 'fast_path') == '0':
        return False
    tests = [row for row in workloads if is_test_stage(row)]
    others = [row for row in workloads if not is_test_stage(row)]
    if (len(others) != 1 or not tests or others[0]['role'] != 'worker'
            or others[0]['routing_phase'] != 'operation.workspace-edit.worker'):
        return False
    return all(edit_workers(row['workload_id'], workloads) == [others[0]['workload_id']] for row in tests)


def fast_path(fabric, original, outputs):
    """Source196: how a workflow with no reviewer finishes. FAST_PATH_ACCEPTED only for the fast path's shape with the
    setting on, when every host test stage passed on exactly the files in the copy now and the change stayed small.
    Anything else is the blocked reason the planning agent reads."""
    if not fast_path_shape(original):
        return 'required_review_coverage_missing'
    tests = [row for row in original if is_test_stage(row)]
    from .workspace_commands import compare_changes
    for row in tests:
        result = verified_result(fabric, outputs[row['workload_id']])
        try:
            now = compare_changes(fabric.workspace_experiments, fabric, result['experiment_id'],
                                  principal_id='capsule/' + row['capsule_id'])
        except ValueError:  # More changed paths than a bounded comparison reports.
            return 'fast_path_grew:more than 128 files; plan it again with a reviewer'
        if (result['state'] != 'completed' or result.get('returncode') != 0
                or result.get('source_modified') is not False
                or result.get('source_sha256') != now['test_evidence']['source_sha256']):
            return 'fast_path_test_stale:' + row['workload_id']
        size = sum((change['after'] or {}).get('size_bytes', 0) for change in now['changes'])
        if len(now['changes']) > FAST_PATH_MAX_FILES or size > FAST_PATH_MAX_BYTES:
            return (f"fast_path_grew:{len(now['changes'])} files, {size} bytes changed, past "
                    f"{FAST_PATH_MAX_FILES} files or {FAST_PATH_MAX_BYTES} bytes; plan it again with a reviewer")
        from .workspace_materialization import read_experiment
        start = fabric.workspace_experiments.get_snapshot(
            read_experiment(fabric.workspace_experiments, result['experiment_id'])['checkpoint_id'])
        kept = {item['path'] for item in start['files']} - {change['path'] for change in now['changes']}
        if not runs_kept_test(row['test_command'], kept):
            return ('fast_path_test_unproven:' + row['workload_id'] + ' runs no test file that was in the starting '
                    'copy and is unchanged; plan it again with a reviewer')
    return FAST_PATH_ACCEPTED


def review_can_wait(config):
    """Source199: round 0 may hold back the reviewers of a plan that is the fast path's shape plus reviewers, while
    the setting is on and a later round is allowed for the review. Campaigns and series run as planned."""
    original = config['original_workloads']
    reviewers = [row for row in original if row['role'] == 'reviewer']
    from .orchestration_workflow_journal import round_limit  # Source305: None has rounds to spare.
    return (bool(reviewers) and round_limit(config['policy']) >= 1
            and 'campaign' not in config and 'repeat' not in config and 'repeat_parent' not in config
            and fast_path_shape([row for row in original if row['role'] != 'reviewer']))


def _command_words(command):
    """A command's argument words, as copy-relative paths would be written."""
    import shlex
    words = []
    for argument in command.get('arguments', ()):
        if isinstance(argument, str):
            try:
                words.extend(shlex.split(argument))
            except ValueError:
                words.extend(argument.split())
    normalized = []
    for word in words:
        cleaned = word.replace('\\', '/')
        if cleaned in ('.', './') or (cleaned.startswith('./') and not cleaned.lstrip('./')):
            normalized.append('.')
            continue
        cleaned = cleaned.removeprefix('./').rstrip('/')
        if cleaned:
            normalized.append(cleaned)
    return normalized


def runs_kept_test(command, kept):
    """Source196 floor (auditor 181807): with no reviewer, the one gate must not be a test the worker wrote or
    rewrote. True when the command names a file in `kept` (there at the start, unchanged now), or a directory ('.' for
    all) holding a kept .py file whose name matches the command's file pattern, or starts with test when it has none."""
    import fnmatch
    # A script passed directly to the runtime is one argument even if its path contains spaces.
    if command.get('runtime') in _VALUE_FLAGS and generate_programs(command, include_modules=False) & kept:
        return True
    words = _command_words(command)
    patterns = [word.rsplit('/', 1)[-1] for word in words if any(mark in word for mark in '*?[')]
    for word in words:
        if not word:
            continue
        if word in kept:
            return True
        prefix = '' if word == '.' else word + '/'
        is_node = command.get('runtime') == 'node'
        for path in kept:
            name = path.rsplit('/', 1)[-1]
            if not path.startswith(prefix):
                continue
            if name.endswith('.py') and (
                    any(fnmatch.fnmatch(name, pattern) for pattern in patterns) if patterns
                    else name.startswith('test')):
                return True
            if is_node and name.endswith(('.js', '.mjs', '.cjs')) and (
                    any(fnmatch.fnmatch(name, pattern) for pattern in patterns) if patterns
                    else (name.startswith('test') or '.test.' in name or '_test.' in name)):
                return True
    return False


class ReviewApprovedFailedTest(ValueError):
    """Its name reaches the workflow's reason, and from there the agent that planned it."""


def validate_approval(fabric, spec, outputs):
    for dependency in spec['depends_on']:
        receipt = outputs[dependency]
        if 'execution_kind' not in receipt:
            continue
        result = verified_result(fabric, receipt)
        if result is None:
            continue
        current = current_source(fabric, receipt['capsule_id'], result['experiment_id'])
        if (result['state'] != 'completed' or result.get('returncode') != 0
                or result.get('source_modified') is not False
                or result.get('source_sha256') != current['source_sha256']):
            raise ReviewApprovedFailedTest('review cannot approve failed or stale host test evidence')


def recover_completed(fabric, specs, context):
    """Reconcile a completed command after outer loss, never execute an effect.

    Called only by the supervisor holding its exclusive operation lease, for
    an abandoned running stage. An incomplete command remains indeterminate.
    """
    spec = next(s for s in specs if s['workload_id'] == context.workload.request.workload_id)
    if not is_test_stage(spec):
        return None
    intent = _intent(fabric, context.operation_id, spec['workload_id'])
    if intent is None:
        return None
    invocation = intent['invocation']
    if (invocation['workload_attempt'] != context.attempt
            or invocation['lease_id'] != context.receipt.lease_id
            or invocation['fencing_token'] != context.receipt.fencing_token
            or intent['actor'] != 'capsule/' + spec['capsule_id']
            or tuple(context.workload.acceptance_check_ids) != (CHECK_ID,)):
        raise ValueError('completed host test has a different execution fence or actor')
    from .workspace_commands import _execution
    args = intent['arguments']
    with _execution(fabric, args['experiment_id']), _execution(fabric, args['experiment_id'], args['run_id']):
        result = recorded_run(fabric, args['experiment_id'], run_identity(context.operation_id, spec['workload_id']),
            spec['test_command'], intent['actor'], intent['origin'])
        generated = None
        if 'generate' in spec:  # Source258: a finished generate record decides only when it failed.
            extra = intent['generate_arguments']
            generated = recorded_run(fabric, extra['experiment_id'], extra['run_id'], generate_command(spec),
                                     intent['actor'], intent['generate_origin'])
            if generated is None or generated['state'] in {'running', 'interrupted'}:
                return None
            if result is None and not generate_ok(generated, spec):
                return _publish(fabric, spec, context, intent, None, generated)
        if result is None or result['state'] in {'running', 'interrupted'}:
            return None
        return _publish(fabric, spec, context, intent, result, generated)
