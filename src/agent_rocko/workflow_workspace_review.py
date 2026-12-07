"""Verify scoped coding approvals against actual, complete source-read receipts."""
import hashlib
import json
import re

from .execution_archive_sources import ExecutionSourceReader
from .harness_artifacts import ImmutableHarnessArtifact
from .log_failure_note import note_failure
from .mediated_model_tools import MediatedModelToolTurnOutcome


def required_paths(config, spec):
    from .workflow_workspace_scopes import review_scope_ids
    scopes = config['policy'].get('file_scopes', {})
    return sorted({path for wid in review_scope_ids(config, spec) for path in scopes[wid]})


def generated_paths(config, spec):
    """Source258: the files a host generate step before this reviewer writes."""
    specs = {s['workload_id']: s for s in config['original_workloads']}
    pending, seen = list(specs.get(spec['workload_id'], spec)['depends_on']), set()
    while pending:
        current = pending.pop()
        if current not in seen:
            seen.add(current)
            pending.extend(specs[current]['depends_on'])
    return sorted({path for wid in seen for path in specs[wid].get('generate', {}).get('keep_paths', ())})


def guidance(config, spec):
    paths = required_paths(config, spec) if spec['role'] == 'reviewer' else []
    if not paths:
        return ''
    generated = generated_paths(config, spec)
    generation = ('Host-generated files: ' + json.dumps(generated, ensure_ascii=False) + " were written by the host's "
                  "generate step from its command's output after the edits, not by hand; each file's sha256 is in "
                  "that stage's output. Judge them as that command's result.\n" if generated else '')
    remove = sorted(set(paths) & set(config['policy'].get('remove_paths', ())))  # Source232
    removal = ('\nHost removal requirement: this task must delete ' + json.dumps(remove, ensure_ascii=False)
               + '. Approve only when each reads exists=false; a file emptied or replaced by a comment is not deleted.'
               if remove else '')
    return removal + ('\nHost source-review requirement: before approving, read the complete current contents '
        'of these exact copy-relative files with application.workspaces.file. Pages must cover '
        'every line with one consistent whole-file hash. For an authorized deletion, read '
        'the deleted path and verify the saved result explicitly reports exists=false. '
        'Inspect removed baseline content with baseline_file or the deleted entry in changes; '
        'the host also requires a successful scoped worker deletion receipt. '
        'Targeted snippets or worker claims '
        'are insufficient. Inspect relevant saved test/browser evidence too. Missing source '
        'evidence blocks approval; do not claim checks you did not perform. Files: '
        + json.dumps(paths, ensure_ascii=False) + '\n') + generation


def removals_left(fabric, config):
    """Source232: the workflow's remove_paths that still exist in its copy. Unknown counts as still there."""
    from .workspace_file_edits import read_file
    remove = set(config['policy'].get('remove_paths', ()))
    specs = {spec['workload_id']: spec for spec in config['original_workloads']}
    left = set()
    for workload_id, paths in config['policy'].get('file_scopes', {}).items():
        for path in sorted(remove.intersection(paths)):
            capsule_id = specs[workload_id]['capsule_id']
            try:
                task = fabric.task_workspace_authority.assignment_context(capsule_id, config.get('original_request'))
                if task is None or task['state'] != 'active':
                    raise ValueError('the original workspace grant is not active')
                exists = read_file(fabric.workspace_experiments, fabric, task['options']['experiment_id'], path,
                                   principal_id='capsule/' + capsule_id, start_line=1, line_count=1)['exists']
            except (OSError, ValueError, KeyError, LookupError, PermissionError) as noted:
                if isinstance(noted, OSError) and not isinstance(noted, PermissionError):
                    note_failure("workflow.removal_check_unreadable",
                                 "A file the workflow should have removed could not be read; it was counted as still there.",
                                 component="workflow_workspace_review", error=noted, code="removal_check_unreadable",
                                 correlation={"workload_id": workload_id})
                exists = True
            if exists:
                left.add(path)
    return sorted(left)


def _reads(fabric, *, operation_id, workload_id, attempt, request_id, include_all=False, tools=None):
    stream = fabric._operation_authority(operation_id).stream_id
    from .harness_event_store import HarnessEventStoreIntegrityError
    try:
        events = fabric.event_store.read_correlation(stream, 'model-tools/' + request_id, limit=512)
    except HarnessEventStoreIntegrityError as error:
        raise ValueError('source review event evidence cannot be verified within its read bound') from error
    completed = [e for e in events if e.event_type == 'mediated_model_turn.completed']
    if len(completed) != 1:
        raise ValueError('source review has no complete mediated evidence')
    final = completed[0]
    reference = ImmutableHarnessArtifact(**final.payload['outcome_artifact'])
    if reference.size_bytes > 1024 * 1024:
        raise ValueError('source review evidence exceeds bound')
    raw = fabric.artifact_store.read(reference)
    if hashlib.sha256(raw).hexdigest() != final.payload['outcome_sha256']:
        raise ValueError('source review outcome hash differs')
    outcome = MediatedModelToolTurnOutcome.from_dict(json.loads(raw))
    if outcome.run_id != request_id:
        raise ValueError('source review belongs to another request')
    reads = []
    for receipt in outcome.tool_receipts:
        if receipt.status != 'succeeded':
            continue
        terminal = fabric.event_store.read_event_by_hash(stream, receipt.terminal_event_hash)
        if terminal is None or terminal.sequence >= final.sequence:
            raise ValueError('source read terminal record differs')
        # Bound each invocation lookup independently (at most 8 events), matching
        # nested_workflow_evidence and workflow_public_source_evidence.
        reader = ExecutionSourceReader(fabric.event_store, fabric.artifact_store)
        _, invocation, actual = reader._tool(terminal)
        if (actual is None or {**actual.as_dict(), 'replayed': receipt.replayed} != receipt.as_dict()
                or invocation.operation_id != operation_id or invocation.workload_id != workload_id
                or invocation.workload_attempt != attempt):
            raise ValueError('source read assignment identity differs')
        if tools is not None and invocation.tool_id not in tools:
            continue
        if (invocation.tool_id != 'application.workspaces.file' and
                (not include_all or invocation.tool_id not in {
                    'application.workspaces.baseline_file', 'application.workspaces.changes',
                    'application.workspaces.delete_file'})):
            continue
        artifact = actual.result_artifact
        if artifact is None or artifact.size_bytes > 96 * 1024:
            raise ValueError('source read result is unavailable or oversized')
        body = fabric.artifact_store.read(artifact)
        if hashlib.sha256(body).hexdigest() != artifact.sha256:
            raise ValueError('source read result hash differs')
        result = json.loads(body)
        if result.get('ok') is not True or not isinstance(result.get('result'), dict):
            raise ValueError('source read service result differs')
        if include_all:
            reads.append({'tool_id':invocation.tool_id, 'arguments':dict(invocation.arguments),
                          'result':result['result']})
        elif invocation.tool_id == 'application.workspaces.file':
            reads.append(result['result'])
    return reads


def _deleted_change(fabric, config, spec, operation_id, experiment, path, reviewer_evidence, *, cache=None):
    from .workflow_workspace_scopes import review_scope_ids
    from .recorded_model_identity import _output_record
    cache = {} if cache is None else cache
    if 'outputs' not in cache:
        outputs = fabric._operation_outputs(operation_id)
        planner = getattr(fabric, '_operation_plan', None)
        plan = planner(operation_id) if callable(planner) else {}
        context = plan.get('workflow_context') or {}
        current = {row['workload_id'] for row in plan.get('workloads', ())}
        selected = {wid:output for wid,output in context.get('prior_outputs', {}).items()
                    if wid not in current}
        if selected:
            from .workflow_review_history import verify_prior_outputs
            cache['sources'] = verify_prior_outputs(fabric, {'prior_outputs':selected},
                                                    config['owner_capsule_id'])
            for wid, output in selected.items():
                outputs.setdefault(wid, output)
        cache['outputs'] = outputs
    outputs = cache['outputs']
    original = {row['workload_id']:row for row in config['original_workloads']}
    for worker_id in sorted(review_scope_ids(config, spec)):
        if path not in config['policy']['file_scopes'][worker_id]:
            continue
        worker = original[worker_id]
        task = fabric.task_workspace_authority.assignment_context(
            worker['capsule_id'], config.get('original_request'))
        if (task is None or task['state'] != 'active'
                or task['options']['experiment_id'] != experiment
                or (path not in task['options'].get('deletable_paths', ())
                    and task.get('open') is not True)):  # Source223: open deletes within this worker's scope.
            continue
        output = outputs.get(worker_id)
        if output is None:
            continue
        key = (output['operation_id'], worker_id, output['attempt'])
        if key not in cache:
            source = cache.get('sources', {}).get(output['operation_id'])
            _, result, _ = _output_record(fabric, output,
                observed_outputs=(outputs if output['operation_id'] == operation_id
                                  else None if source is None else source['outputs']))
            cache[key] = _reads(fabric, operation_id=output['operation_id'], workload_id=worker_id,
                attempt=output['attempt'], request_id=result['request_id'], include_all=True,
                tools={'application.workspaces.delete_file'})
        evidence = cache[key]
        for row in evidence:
            args, deleted = row['arguments'], row['result']
            digest = args.get('expected_sha256')
            if (row['tool_id'] != 'application.workspaces.delete_file'
                    or args.get('experiment_id') != experiment or args.get('path') != path
                    or not isinstance(digest, str) or re.fullmatch('[0-9a-f]{64}', digest) is None
                    or deleted.get('experiment_id') != experiment or deleted.get('path') != path
                    or deleted.get('deleted') is not True or deleted.get('sha256') is not None
                    or deleted.get('replayed') is not False):
                continue
            # An empty digest identifies all removed bytes without a baseline.
            # Otherwise require a host-backed view of the removed revision.
            if digest == hashlib.sha256(b'').hexdigest():
                return
            for read in reviewer_evidence:
                before = read['result']
                if before.get('experiment_id') != experiment:
                    continue
                if (read['tool_id'] == 'application.workspaces.baseline_file'
                        and before.get('path') == path and before.get('exists') is True
                        and before.get('sha256') == digest and before.get('full_content') is True):
                    return
                if read['tool_id'] == 'application.workspaces.changes':
                    if any(change.get('path') == path and change.get('after') is None
                            and (change.get('before') or {}).get('sha256') == digest
                            for change in before.get('changes', ())):
                        return
    raise ValueError('source review lacks the scoped deletion receipt or removed revision: ' + path)


def validate_approval(fabric, config, spec, *, operation_id, attempt, request_id):
    paths = required_paths(config, spec)
    if not paths:
        return
    task = fabric.task_workspace_authority.assignment_context(
        spec['capsule_id'], config.get('original_request'))
    if task is None or task['state'] != 'active':
        raise ValueError('source review lost its original workspace grant')
    experiment = task['options']['experiment_id']
    reads = _reads(fabric, operation_id=operation_id, workload_id=spec['workload_id'],
                   attempt=attempt, request_id=request_id)
    from .workspace_file_edits import read_file
    reviewer_evidence, worker_cache = None, {}
    for path in paths:
        current = read_file(fabric.workspace_experiments, fabric, experiment, path,
            principal_id='capsule/' + spec['capsule_id'], start_line=1, line_count=1)
        if not current['exists']:
            absent = any(r.get('experiment_id') == experiment and r.get('path') == path
                and r.get('exists') is False and r.get('sha256') is None
                and r.get('content') == '' and r.get('size_bytes') == 0
                and r.get('full_content') is True for r in reads)
            if not absent:
                raise ValueError('source review lacks matching absent-file evidence: ' + path)
            if reviewer_evidence is None:
                reviewer_evidence = _reads(fabric, operation_id=operation_id, workload_id=spec['workload_id'],
                    attempt=attempt, request_id=request_id, include_all=True)
            _deleted_change(fabric, config, spec, operation_id, experiment, path,
                reviewer_evidence, cache=worker_cache)
            continue
        pages = [r for r in reads if r.get('experiment_id') == experiment
                 and r.get('path') == path and r.get('sha256') == current['sha256']
                 and r.get('exists') is True]
        if any(r.get('full_content') is True for r in pages):
            continue
        intervals = sorted((r['start_line'], r['start_line'] + len(
            re.findall(r'[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$', r['content'])) - 1)
            for r in pages if type(r.get('start_line')) is int
            and r.get('total_lines') == current['total_lines'] and isinstance(r.get('content'), str))
        covered = 0
        for start, end in intervals:
            if start > covered + 1:
                break
            covered = max(covered, end)
        if covered < current['total_lines'] or not pages:
            raise ValueError('source review lacks complete matching file evidence: ' + path)
