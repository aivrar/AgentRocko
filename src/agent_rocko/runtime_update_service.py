"""Additive actions on the existing components read/manage permissions."""
import json

from .application_services import ApplicationServiceError
from .contract_spine.json_value import thaw_json_value
from .runtime_update_jobs import RuntimeUpdateBusy

READ_ACTIONS = {'runtime_updates', 'runtime_update_status', 'runtime_update_check'}
MANAGE_ACTIONS = {'runtime_update_check', 'runtime_cli_update', 'runtime_cli_switch_back', 'runtime_native_install', 'runtime_update_cancel', 'runtime_update_remove'}


def _compact_prepared_pack_review(prepared):
    if not isinstance(prepared, dict):
        return prepared
    out = dict(prepared)
    review = out.get('review')
    if isinstance(review, dict) and isinstance(review.get('packs'), list):
        out['review'] = {
            **review,
            'packs': [
                {key: value for key, value in pack.items() if key != 'files'}
                if isinstance(pack, dict) else pack
                for pack in review['packs']
            ],
            'file_inventory_included': False,
        }
    notices = out.get('notices')
    if isinstance(notices, list):
        compact_notices = []
        for notice in notices:
            if isinstance(notice, dict) and isinstance(notice.get('text'), str) and len(notice['text']) > 2048:
                compact_notices.append({
                    **notice,
                    'text': notice['text'][:2048] + '...',
                    'text_truncated': True,
                    'text_length': len(notice['text']),
                })
            else:
                compact_notices.append(notice)
        out['notices'] = compact_notices
    return out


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
    model_read = (
        bool(getattr(context, 'mediated_tool_call', False))
        or getattr(context, 'mediated_workload_id', None) is not None
        or principal.principal_id.startswith('capsule/')
    )

    def public(row, *, compact_list_result: bool = False):
        out = {key: value for key, value in row.items() if key not in {'chat_delivery_origin', 'chat_delivery_receipt', 'chat_delivery_refusal'}}
        if model_read and isinstance(out.get('result'), dict):
            if 'prepared_pack_review' in out['result']:
                out['result'] = {
                    **out['result'],
                    'prepared_pack_review': _compact_prepared_pack_review(out['result']['prepared_pack_review']),
                }
            elif compact_list_result:
                encoded = json.dumps(out['result'], separators=(',', ':'), sort_keys=True)
                if len(encoded) > 1024:
                    out['result'] = {
                        'omitted_for_size': True,
                        'result_bytes': len(encoded),
                        'status_request': {'action': 'runtime_update_status', 'job_id': out.get('job_id')},
                    }
        if model_read and compact_list_result and isinstance(out.get('request'), dict):
            encoded_req = json.dumps(out['request'], separators=(',', ':'), sort_keys=True)
            if len(encoded_req) > 1024:
                out['request'] = {
                    'omitted_for_size': True,
                    'request_bytes': len(encoded_req),
                    'status_request': {'action': 'runtime_update_status', 'job_id': out.get('job_id')},
                }
        return out

    if action == 'runtime_updates':
        listed = jobs.list()
        if model_read and isinstance(listed, dict) and isinstance(listed.get('jobs'), list):
            raw_jobs = listed['jobs']
            cap = 5
            kept = [public(item, compact_list_result=True) for item in raw_jobs[:cap]]
            listed = {**listed, 'jobs': kept}
            if len(raw_jobs) > cap:
                listed['jobs_omitted'] = len(raw_jobs) - cap
        return {**jobs.inventory.observe(), 'jobs': listed, 'cli_releases': jobs.cli_releases()}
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
