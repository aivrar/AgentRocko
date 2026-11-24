"""Small, read-only UI projection of currently owned workflow work."""

import time

from .log_failure_note import note_failure


def read_workflow_activity(runtime, capsule_id, *, clock=time.monotonic):
    # Bounds include pending execution and delivery queues. They do not grow
    # with archive size. Never infer a completed workflow from an empty list.
    available, owned = runtime.owned_workflows()
    complete = available and len(owned) <= 80
    rows = []
    deadline = clock() + 2.0
    for workflow_id in sorted(owned)[:80]:
        if clock() >= deadline:
            complete = False
            break
        try:
            identity = runtime.controller._journal(workflow_id).activity_identity()
        except (KeyError, ValueError, TypeError, OSError, RuntimeError) as noted:
            note_failure("workflow.activity_row_unreadable",
                         "One workflow's activity could not be read; it is left out and the activity state shows as unconfirmed.",
                         component="workflow_activity", error=noted, code="activity_row_unreadable",
                         correlation={"workflow_id": workflow_id})
            complete = False
            continue
        if identity['owner_capsule_id'] != capsule_id:
            continue
        state = owned[workflow_id]
        if state == 'returning' and identity['terminal_status'] is None:
            # The delivery scanner also visits unfinished workflow reservations.
            continue
        if identity['terminal_status'] is not None:
            # Old terminal run intents are encountered by the dispatcher too.
            # Keep real cleanup/delivery ownership visible, not stale queue items.
            if state == 'queued':
                continue
            if state == 'working':
                state = 'finishing'
        if len(rows) == 16:
            complete = False
            break
        rows.append({'workflow_id': workflow_id, 'state': state})
    return {'state': 'available' if complete else 'unconfirmed', 'workflows': rows}
