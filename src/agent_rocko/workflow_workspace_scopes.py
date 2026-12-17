"""Exact per-assignment subsets of an existing user workspace grant."""
import re


MAX_SCOPE_PATHS = 64  # The same bound as a project's editable_paths.


def normalize_scopes(value):
    if type(value) is not dict or not 1 <= len(value) <= 64:
        raise ValueError('file_scopes requires 1..64 worker assignments')
    result = {}
    for worker, paths in value.items():
        if (type(worker) is not str or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', worker) is None
                or type(paths) is not list or not 1 <= len(paths) <= MAX_SCOPE_PATHS
                or len(set(p for p in paths if type(p) is str)) != len(paths)
                or any(type(p) is not str or not p or len(p.encode()) > 4096
                    or any(c in p for c in ('\\', ':', '\x00', '\n', '\r'))
                    or any(part in {'', '.', '..', '.git', '.recovery', '__pycache__'}
                           for part in p.split('/')) for p in paths)):
            raise ValueError(f'file_scopes takes 1 to {MAX_SCOPE_PATHS} unique exact copy-relative files '
                             'per worker, not directories or globs')
        result[worker] = list(paths)
    return result


def review_scope_ids(config, spec):
    specs = {s['workload_id']: s for s in config['original_workloads']}
    pending = list(specs.get(spec['workload_id'], spec)['depends_on'])
    seen = set()
    while pending:
        current = pending.pop()
        if current not in seen:
            seen.add(current)
            pending.extend(specs[current]['depends_on'])
    return seen.intersection(config['policy'].get('file_scopes', {}))


def validate_assignments(fabric, config):
    scopes = config['policy'].get('file_scopes')
    if scopes is None and config.get('original_request') is None:
        # Historical/manual workflows with no task origin retain their contract.
        # A fresh autonomous coding job must prove its original task authority.
        return
    specs = {s['workload_id']: s for s in config['original_workloads']}
    writers = {wid for wid, s in specs.items()
               if s['role'] == 'worker' and s['routing_phase'] == 'operation.workspace-edit.worker'
               and 'test_command' not in s}
    authority = fabric.task_workspace_authority
    if scopes is None:
        if not writers:
            return
        for wid in sorted(writers):
            grant = None if authority is None else authority.assignment_context(
                specs[wid]['capsule_id'], config['original_request'])
            if grant is None or grant['state'] != 'active':
                raise ValueError(f'Editing worker {wid} has no active workspace permission for this project; '
                    'create it as a worker under the project lead or supply the exact approved task grant. '
                    'orchestrators.read action project_agents lists a project\'s lead and agents. '
                    'Omitting file_scopes does not grant workspace access')
        import json
        wid = sorted(writers)[0]
        grant = authority.assignment_context(specs[wid]['capsule_id'], config['original_request'])
        if not grant['options'].get('editable_paths') and not grant.get('open'):  # Source219: open lists none.
            # Source191: a tests-only grant has no file to scope, and the example below would be {"edit":[]}, which
            # the scope check then refuses (1 to 64 files). Say what works instead.
            raise ValueError('The approved task grant allows no file edits (tests only), so no worker here may edit '
                'files. Give that work a test worker with test_command, or ask the user for a grant that names the '
                'files to edit')
        example = json.dumps({'file_scopes':{wid:list(grant['options']['editable_paths'])
                                              or ['<each file it edits>']}},separators=(',',':'))
        hint = example if len(example.encode()) <= 3072 else 'Read workspace_tasks for the exact editable paths.'
        raise ValueError('Fresh task-origin editing workflows require explicit file_scopes so independent '
            'review verifies those sources. Supply scopes for every editing worker. ' + hint)
    if set(scopes) != writers:
        from .workflow_test_stage import merged_stage_refusal
        tests = sorted(wid for wid in scopes if 'test_command' in specs.get(wid, {}))
        raise ValueError('file_scopes must cover every editing worker and no other assignment. '
            f'Editing workers: {sorted(writers)}. Scoped: {sorted(scopes)}.'
            + (' ' + merged_stage_refusal(tests[0]) if tests else ''))
    if authority is None or config.get('original_request') is None:
        raise ValueError('file_scopes requires the original user workspace grant')
    roots = {}
    for wid, paths in scopes.items():
        grant = authority.assignment_context(specs[wid]['capsule_id'], config['original_request'])
        if grant is None or grant['state'] != 'active':
            raise ValueError(f'Editing worker {wid} has no active workspace permission for this project; '
                "create it with parent_capsule_id set to the project lead's agent ID, not the project ID, "
                "or supply the exact approved task grant. orchestrators.read action project_agents lists a "
                "project's lead and agents")
        from .task_new_projects import path_granted
        outside = sorted(path for path in paths if not path_granted(grant, path))
        if outside:
            raise ValueError('file_scopes must stay within each worker\'s active original workspace grant. '
                             f'Outside it: {outside}. Allowed: {grant["options"]["editable_paths"]}')
        roots[wid] = fabric.capsule_workspace_root(specs[wid]['capsule_id'])
    scoped = {path for paths in scopes.values() for path in paths}
    for spec in specs.values():  # Source258: keep paths are the host's, inside the stage's grant.
        keep = spec.get('generate', {}).get('keep_paths', ())
        if not keep:
            continue
        owned = sorted(scoped.intersection(keep))
        if owned:
            raise ValueError("keep_paths are written only by the host's generate step, so no editing worker's "
                             f'file_scopes may list them: {owned}')
        from .task_new_projects import path_granted
        grant = authority.assignment_context(spec['capsule_id'], config['original_request'])
        outside = sorted(path for path in keep
                         if grant is None or grant['state'] != 'active' or not path_granted(grant, path))
        if outside:
            raise ValueError("keep_paths must stay within the stage's active original workspace grant. "
                             f'Outside it: {outside}')
    for spec in specs.values():
        required = review_scope_ids({**config, 'policy':{**config['policy'], 'file_scopes':scopes}}, spec) if spec['role'] == 'reviewer' else set()
        if not required:
            continue
        grant = authority.assignment_context(spec['capsule_id'], config['original_request'])
        if grant is None or grant['state'] != 'active' or 'workspaces.read' not in fabric._retained_capsule(spec['capsule_id']).capability_ids:
            raise ValueError('scoped coding review requires source-read access to the same copy')
        if any(fabric.capsule_workspace_root(spec['capsule_id']) != roots[wid]
               for wid in required):
            raise ValueError('scoped coding review must use the worker copy')
    # merge1: concurrent editors may share a file. Each job's change is merged into the copy when it is taken
    # (cli_job_fabric._take_file; AR's own edit tools compare-and-swap), and a clash goes to that step's repair round.


def generated_by(fabric, operation_id, path):
    """Source258: the host stage whose generate step writes this path, if any."""
    plan = fabric._operation_plan(operation_id)
    rows = (plan.get('workflow_context') or {}).get('original_workloads', plan['workloads'])
    return next((row['workload_id'] for row in rows if path in row.get('generate', {}).get('keep_paths', ())), None)


def generated_refusal(stage, path):
    return (f"{path} is written by the host's generate step in {stage}: after your edits the host runs that command "
            "and writes this file from its output, so you can't write it. Change the generator or its inputs instead.")


def operation_scope(fabric, operation_id, workload_id):
    plan = fabric._operation_plan(operation_id)
    spec = next((row for row in plan['workloads'] if row['workload_id'] == workload_id), None)
    if spec is not None and 'test_command' in spec and 'generate' in spec:
        return tuple(spec['generate']['keep_paths'])  # Source258: a generate step writes its keep paths, nothing else.
    context = plan.get('workflow_context')
    if context is None:
        return None
    controller = fabric.task_workspace_authority.runtime.controller
    config = controller._journal(context['workflow_id']).snapshot()['config']
    scopes = config['policy'].get('file_scopes')
    if scopes is None:
        return None
    # A scoped workflow can never fall back to its broader user grant merely
    # because a repaired/fallback assignment was omitted from the map.
    if workload_id not in scopes:
        raise PermissionError('editing assignment has no file scope')
    return tuple(scopes[workload_id])


def narrow_assignment(task, paths):
    if task is None or paths is None:
        return task
    if not task.get('open') and not set(paths) <= set(task['options']['editable_paths']):
        raise PermissionError('assignment scope exceeds original workspace permission')
    return {**task, 'options': {**task['options'], 'editable_paths': list(paths)}}


def read_scope_file_metadata(fabric, experiment_id, path, *, principal_id):
    from .workspace_file_edits import MAX_EDIT_BYTES, read_file

    # A page past EOF returns the hash and line count without selecting source text.
    return read_file(fabric.workspace_experiments, fabric, experiment_id, path,
        principal_id=principal_id, start_line=MAX_EDIT_BYTES + 1, line_count=1)


def sizing_preview(fabric, config, spec):
    """Read bounded source metadata through the worker's existing permission."""
    paths = config['policy'].get('file_scopes', {}).get(spec['workload_id'])
    if paths is None:
        return None
    task = fabric.task_workspace_authority.assignment_context(
        spec['capsule_id'], config.get('original_request'))
    files = []
    for path in paths:
        value = read_scope_file_metadata(fabric, task['options']['experiment_id'], path,
            principal_id='capsule/' + spec['capsule_id'])
        files.append({key: value[key] for key in
                      ('path', 'exists', 'size_bytes', 'sha256', 'total_lines')
                      if key in value})
    return {'files': files, 'source_bytes': sum(f['size_bytes'] for f in files),
            'read_pages_at_200_lines': sum((f.get('total_lines', 0) + 199) // 200 for f in files),
            'guidance': 'Source size is current, not a promise of task difficulty. Pages may share a model round. '
                        'Leave room for schemas, receipts, edits and the final answer. Split large assignments '
                        'into independent file scopes where you can; a file two editors share is merged when each '
                        "job's work is taken. Use an explicitly authorized distinct backup after a bounded failure."}
