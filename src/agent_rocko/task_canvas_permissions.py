"""Full auto Canvas delivery only for the current AR-created project task."""
import time
from .canvas_preview import preview_manifest
from .task_new_projects import assignment, path_granted
from .workspace_commands import _binding

ACTIONS = {
    'application.canvases.create_current': 'create_current',
    'application.canvases.attach_workspace_file': 'attach',
    'application.canvases.preview_publish': 'preview.publish',
    'application.canvases.preview_open': 'preview.open',
    'application.canvases.preview_interact': 'preview.interact',
    'application.canvases.preview_close': 'preview.close',
}


def permits(fabric, context, payload, origin):
    runtime = getattr(fabric, 'canvas_preview_runtime', None)
    if runtime is None:
        return False
    if payload['action'] == 'create_current':
        caller = context.principal.principal_id
        if caller != 'capsule/' + origin['capsule_id']:
            return False
        fabric.require_capsule_permission(principal_id=caller,
            capsule_id=origin['capsule_id'], permission='publish_content')
        return True
    canvas = runtime.canvas.read(payload['canvas_id'], principal_id=context.principal.principal_id)
    runtime.canvas._authorize(context.principal.principal_id, 'publish_content',
        canvas.owner_capsule_id, canvas.session_id, canvas.operation_id, canvas.project_id)
    if canvas.lifecycle != 'active':
        return False
    if payload['action'] == 'attach':
        experiment, paths = payload['experiment_id'], {payload['workspace_path']}
    elif payload['action'] == 'preview.publish':
        manifest = preview_manifest(payload)
        experiment, paths = manifest['experiment_id'], {e['path'] for e in manifest['files']}
    else:
        manifest = runtime._authorize(context, payload['canvas_id'], payload['artifact_id'], write=True)
        manifest = runtime._manifest(manifest)
        experiment, paths = manifest['experiment_id'], {e['path'] for e in manifest['files']}
        with runtime._lock:
            existing = next((p for p in runtime._sessions.values() if
                (p.canvas_id, p.artifact_id) == (payload['canvas_id'], payload['artifact_id'])
                and p.expires > time.monotonic()), None)
        if payload['action'] != 'preview.open' and (
                existing is None or existing.preview_id != payload.get('preview_id')):
            return False
        if existing is not None and existing.origin != origin:
            return False  # Never auto-control or close another request's browser.
    binding = _binding(fabric.workspace_experiments, fabric, experiment,
                       context.principal.principal_id)
    selected = assignment(fabric, binding['capsule_id'], origin)
    return (selected is not None and selected['options']['experiment_id'] == experiment
            and bool(paths) and all(path_granted(selected, path) for path in paths))
