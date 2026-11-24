"""Additive actions on the existing components read/manage permissions."""
from .application_services import ApplicationServiceError
from .contract_spine.json_value import thaw_json_value
from .runtime_update_jobs import RuntimeUpdateBusy

READ_ACTIONS = {'runtime_updates', 'runtime_update_status', 'runtime_update_check'}
MANAGE_ACTIONS = {'runtime_update_check', 'runtime_cli_update', 'runtime_cli_switch_back', 'runtime_native_install', 'runtime_update_cancel', 'runtime_update_remove'}


def handle_runtime_update(context, payload, jobs):
    if jobs is None:
        raise ApplicationServiceError('components.updates_unavailable', 'Runtime update management is unavailable', status=503)
    action = payload.get('action')
    fields = {
        'runtime_updates': {'action'},
        'runtime_update_status': {'action', 'job_id'},
        'runtime_update_check': {'action', 'operation_id'},
        'runtime_cli_update': {'action', 'operation_id', 'component_ids', 'confirmed'},
        'runtime_cli_switch_back': {'action', 'operation_id', 'component_ids', 'confirmed'},
        'runtime_native_install': {'action', 'operation_id', 'component_id', 'reviewed_bundle', 'timeout_seconds', 'confirmed'},
        'runtime_update_cancel': {'action', 'job_id'},
        'runtime_update_remove': {'action', 'job_id', 'revision'},
    }
    if action == 'runtime_native_install' and ('prepared_review_sha256' in payload or 'accepted_license_sha256' in payload):
        fields[action] |= {'prepared_review_sha256', 'accepted_license_sha256'}
    if action not in fields or set(payload) != fields[action]:
        raise ValueError('Runtime update action has incorrect fields')
    principal = context.principal
    owner = 'user' if principal.principal_id.startswith('first-party-ui:') else principal.principal_id

    def public(row):
        return {key: value for key, value in row.items() if key not in {'chat_delivery_origin', 'chat_delivery_receipt'}}

    if action == 'runtime_updates':
        return {**jobs.inventory.observe(), 'jobs': jobs.list(), 'cli_releases': jobs.cli_releases()}
    if action == 'runtime_update_status':
        try:
            return public(jobs.status(payload['job_id']))
        except KeyError as error:
            raise ApplicationServiceError('components.update_not_found', 'Runtime update request was not found', status=404) from error
    if context.cancelled() or context.deadline_expired():
        raise ApplicationServiceError('components.cancelled', 'Update request expired before admission', status=409)
    if action in {'runtime_update_check', 'runtime_cli_update', 'runtime_cli_switch_back', 'runtime_native_install'}:
        origin = jobs.delivery.origin(context) if jobs.delivery is not None else None
        try:
            row = jobs.submit({'runtime_update_check': 'check', 'runtime_cli_update': 'cli_update',
                               'runtime_cli_switch_back': 'cli_switch_back',
                               'runtime_native_install': 'native_install'}[action],
                             owner_id=owner, operation_id=payload['operation_id'],
                             component_ids=thaw_json_value(payload.get('component_ids', ())),
                             confirmed=payload.get('confirmed', False), origin=origin,
                             component_id=payload.get('component_id'),
                             reviewed_bundle=thaw_json_value(payload.get('reviewed_bundle')),
                             timeout_seconds=payload.get('timeout_seconds', 300),
                             prepared_review_sha256=payload.get('prepared_review_sha256'),
                             accepted_license_sha256=thaw_json_value(payload.get('accepted_license_sha256')))
        except RuntimeUpdateBusy as error:
            raise ApplicationServiceError('components.update_busy', str(error), status=409) from error
        return {**public(row), 'completion_notice_expected': row.get('chat_delivery_origin') is not None}
    if action == 'runtime_update_cancel':
        return public(jobs.cancel(payload['job_id'], owner_id=owner))
    return jobs.remove(payload['job_id'], owner_id=owner, revision=payload['revision'])
