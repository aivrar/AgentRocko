"""Finite task-local messages; content never carries authorization."""


def permits(fabric, context, payload, origin, root):
    if root is None or root['origin'] != origin:
        return False
    if not context.principal.principal_id.startswith('capsule/'):
        return False
    caller = context.principal.principal_id.removeprefix('capsule/')
    target = payload.get('recipient_capsule_id')
    if not isinstance(target, str) or not isinstance(payload.get('message_type'), str):
        return False
    members = {origin['capsule_id'], *root['capsules']}
    if (payload.get('sender_capsule_id') != caller or caller not in members
            or target not in members or payload.get('message_type') not in {
                'assignment', 'question', 'status', 'artifact', 'evidence',
                'blocker', 'proposal', 'completion'}):
        return False
    sender = fabric._retained_capsule(caller)
    recipient = fabric._retained_capsule(target)
    if (sender.capsule_kind not in {'master_orchestrator', 'sub_orchestrator'}
            or sender.status not in {'active', 'waiting', 'paused'}
            or recipient.status not in {'active', 'waiting', 'paused'}
            or (sender.parent_capsule_id is not None
                and 'orchestrators.manage' not in sender.capability_ids)):
        return False
    fabric.require_capsule_permission(principal_id=context.principal.principal_id,
        capsule_id=target, permission='send_messages')
    return True
