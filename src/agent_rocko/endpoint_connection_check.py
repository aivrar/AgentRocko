"""Bounded hosted connection diagnosis; never saves a route or follows a redirect."""
from __future__ import annotations

import time
import uuid
import re

from .application_services import ApplicationServiceError
from .endpoint_model_discovery import EndpointModelDiscoveryError, discover_endpoint_models
from .hosted_providers import normalize_hosted_endpoint, hosted_providers
from .log_failure_note import note_failure
from .model_provider import (
    ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest,
    ModelRoute, OpenAICompatibleModelAdapter,
)

MAX_ATTEMPTS = 3
MAX_SECONDS = 45
CALL_SECONDS = 15


class _Scope:
    def __init__(self, context):
        self.context = context
        self.deadline_monotonic_ns = min(
            getattr(context, 'deadline_monotonic_ns', None) or 2**63 - 1,
            time.monotonic_ns() + MAX_SECONDS * 1_000_000_000,
        )

    def cancelled(self):
        return self.context.cancelled()

    def deadline_expired(self):
        return self.context.deadline_expired() or time.monotonic_ns() >= self.deadline_monotonic_ns

    def is_set(self):
        return self.cancelled() or self.deadline_expired()

    def remaining(self):
        return max(0, (self.deadline_monotonic_ns - time.monotonic_ns()) / 1e9)


def _diagnosis(code, status=None):
    if status in (401, 403):
        return 'account_access', 'Check this account/key and model access. Do not retry other models automatically.'
    if status == 429:
        return 'rate_limited', 'The service is throttling this request; demand or account allowance may be responsible. Balance is unknown. Wait or use an explicitly configured backup.'
    if status in (404, 410):
        return 'model_or_path_unavailable', 'This model or API path is unavailable. Try another current advertised model, then check the official API base URL.'
    if status is not None and 500 <= status < 600:
        return 'service_unavailable', 'The service failed temporarily. Retry later rather than changing credentials.'
    if code == 'timeout':
        return 'timeout', 'This model did not answer within the bounded check. Another model may respond; this does not prove an account failure.'
    if code == 'output_budget_exhausted':
        return 'model_check_budget', 'This model exhausted the small check allowance without an answer. Try a different model; this does not establish an API or account failure.'
    if code == 'unexpected_answer':
        return 'model_check_answer', 'The model returned a completion but not the requested answer. Try a different model; do not assume the API or key is broken.'
    if code in ('invalid_response', 'truncated_response'):
        return 'protocol_or_response', 'No valid matching model completion was received. HTTP success alone is insufficient. Check the official compatible API and streaming support.'
    if code in ('resource_not_admitted', 'capacity_exhausted', 'resource_policy'):
        return 'resources_busy', 'The connection check could not obtain its configured resource/quota budget. Check active work or resource settings.'
    return 'request_or_transport', 'Check the API base URL and official compatible request format. Do not guess URLs or send this key to another origin.'


def _credential_version(manager, reference):
    if reference is None:
        return None
    return next((row['version'] for row in manager.credentials.list() if row['credential_ref'] == reference), 'missing')


def check_connection(manager, context, *, provider_id, endpoint, credential_ref, privacy, model_ids):
    if privacy != 'remote_allowed':
        raise ValueError('This check is for hosted HTTPS endpoints; local model setup is unchanged')
    endpoint = normalize_hosted_endpoint(endpoint)
    # Route/key validation happens before discovery, admission, or any inference.
    ModelRoute(provider_id, endpoint, 'connection-check', privacy)
    if not isinstance(model_ids, list) or len(model_ids) > MAX_ATTEMPTS:
        raise ValueError('Choose at most three preferred model IDs, or [] for advertised choices')
    if any(not isinstance(name, str) or not name or len(name.encode()) > 512
           or any(ord(char) < 32 or ord(char) == 127 for char in name) for name in model_ids):
        raise ValueError('Model IDs must be nonempty single-line text up to 512 bytes')
    if len(set(model_ids)) != len(model_ids):
        raise ValueError('Preferred model IDs must be unique')
    credential_version = _credential_version(manager, credential_ref)
    secret = None
    if credential_ref is not None:
        secret = manager.credentials.get_for_endpoint(credential_ref, provider=provider_id, base_url=endpoint)
        if not secret:
            raise ValueError('Select a saved key matching this exact provider and normalized API base URL')
        if any(ord(char) < 32 or ord(char) == 127 for char in secret):
            raise ValueError('The saved key must be single-line HTTP header text')
        if _credential_version(manager, credential_ref) != credential_version:
            raise ApplicationServiceError('models.endpoints.conflict', 'The key changed; refresh before checking it.', status=409)
    if secret and any(secret in name for name in model_ids):
        raise ValueError('Model IDs must not contain a credential')
    scope = _Scope(context)
    if scope.is_set():
        raise ApplicationServiceError('models.endpoints.cancelled', 'Connection check cancelled before dispatch.', status=409)
    if not manager._connection_check_lock.acquire(blocking=False):
        raise ApplicationServiceError('models.endpoints.busy', 'Another connection check is running; wait for its result.', status=409)
    try:
        return _check(manager, scope, provider_id, endpoint, credential_ref, privacy, model_ids, secret, credential_version)
    finally:
        manager._connection_check_lock.release()


def _check(manager, scope, provider_id, endpoint, credential_ref, privacy, model_ids, secret, credential_version):
    directory = next((row for row in hosted_providers() if row['provider_id'] == provider_id), {})
    result = {'schema_version': 1, 'provider_id': provider_id, 'endpoint': endpoint,
              'credential_ref': credential_ref, 'verified': False, 'verification': 'none',
              'credential_version': credential_version,
              'attempts': [], 'model': None, 'advertised_context_tokens': None,
              'balance': None, 'saved': False, 'max_attempts': MAX_ATTEMPTS,
              'max_seconds': MAX_SECONDS, 'documentation_url': directory.get('documentation_url'),
              'qualification_note': 'Checks a small real completion, not full advertised context, tools, task quality or future account allowance.'}
    inventory = []
    try:
        discovered = discover_endpoint_models(manager.credentials, scope, provider_id=provider_id,
            endpoint=endpoint, credential_ref=credential_ref, privacy=privacy)
        inventory = discovered['models']
        result['discovery'] = {'status': 'advertised', 'count': discovered['count'], 'truncated': discovered['truncated']}
    except EndpointModelDiscoveryError as error:
        status = getattr(error, 'upstream_status', None)
        result['discovery'] = {'status': 'unavailable', 'code': error.code, 'http_status': status}
        if scope.cancelled():
            raise ApplicationServiceError('models.endpoints.cancelled', 'Connection check cancelled.', status=409) from None
        if status not in (404, 410) and not scope.deadline_expired():  # No model list there, or the check's deadline: not failures.
            note_failure("endpoint_connection_check.model_list_failed",
                         "The model list could not be fetched during the connection check; the check goes on without it or ends with a diagnosis.",
                         component="endpoint_connection_check",
                         error=error, code=getattr(error, "code", None), http_status=status, provider_id=provider_id)
        if scope.deadline_expired():
            result.update(diagnosis='timeout', next_step='The bounded model-discovery check ended; no inference was verified.')
            return result
        if status in (401, 403, 429) or scope.is_set() or not model_ids:
            category, note = _diagnosis(error.code, status)
            result.update(diagnosis=category, next_step=note)
            return result
    if scope.cancelled():
        raise ApplicationServiceError('models.endpoints.cancelled', 'Connection check cancelled.', status=409)
    from .endpoint_account_balance import observe_account_balance
    result['balance'] = observe_account_balance(scope, provider_id=provider_id,
                                               endpoint=endpoint, secret=secret)
    if _credential_version(manager, credential_ref) != credential_version:
        result.update(balance=None, diagnosis='credential_changed',
                      next_step='The saved key changed; check the current credential before saving.')
        return result
    from .account_facts import note_balance
    note_balance(provider_id, result['balance'])  # Source332a (item 2): saved with its time; None changes nothing.
    candidates = list(model_ids)
    # Favor explicitly advertised tool support, but do not claim it was tested.
    advertised = sorted(inventory, key=lambda row: (
        row.get('tool_calling') is not True, -(row.get('context_tokens') or 0)))
    for row in advertised:
        # Sparse catalogs may mix chat with embeddings, audio and classifiers.
        # Conservative name exclusions affect automatic choices only; an exact
        # user-selected specialist can still be checked explicitly.
        if re.search(r'(?:^|[^a-z0-9])(?:embeddings?|rerank(?:er)?|whisper|tts|moderation|safeguard|guard)(?:$|[^a-z0-9])', row['id'].lower()):
            continue
        if row.get('tool_calling') is False or (row.get('context_tokens') is not None and row['context_tokens'] < 4096):
            continue
        if row['id'] not in candidates:
            candidates.append(row['id'])
        if len(candidates) >= MAX_ATTEMPTS:
            break
    for model in candidates[:MAX_ATTEMPTS]:
        if scope.cancelled():
            raise ApplicationServiceError('models.endpoints.cancelled', 'Connection check cancelled.', status=409)
        if scope.remaining() < 1 or scope.deadline_expired():
            result.update(diagnosis='timeout', next_step='The bounded connection check ended. Inspect the recorded attempts before trying a different model.')
            return result
        if _credential_version(manager, credential_ref) != credential_version:
            result.update(diagnosis='credential_changed', next_step='The saved key changed during the check. Refresh and check the current credential before saving a connection.')
            return result
        challenge = 'AR_CONNECT_' + uuid.uuid4().hex[:16]
        request = ModelRequest('connection-check-' + uuid.uuid4().hex,
            (ModelMessage('user', 'Reply with exactly this text and nothing else: ' + challenge),),
            max_output_tokens=512, temperature=0, stream=True)
        adapter = OpenAICompatibleModelAdapter(ModelRoute(provider_id, endpoint, model, privacy),
            api_key=secret, context_tokens=8192, timeout_seconds=min(CALL_SECONDS, scope.remaining()),
            max_rate_limit_retries=0)
        executor = adapter
        if manager.resource_broker is not None:
            from .resource_contracts import ResourceVector
            from .resource_governed_execution import ResourceGovernedModelExecutor
            slots = manager.resource_broker.budget.total.provider_slots_by_provider
            # New accounts can be checked before production provider slots exist.
            # One manager-wide check runs at once; existing provider slots and
            # durable token/cost quotas still apply whenever configured.
            executor = ResourceGovernedModelExecutor(adapter, manager.resource_broker,
                owner_instance_id=manager.check_owner_id, workload_kind='verification',
                admission_class='batch', lease_duration_ns=60_000_000_000,
                requested=ResourceVector(25, 8*1024*1024, 0, 0, 0, {},
                    provider_slots_by_provider={provider_id: 1} if slots.get(provider_id, 0) else {}))
        started = time.monotonic()
        attempt = {'model': model}
        try:
            from .model_request_context import DEFAULT_BYTES_PER_TOKEN, freeze_route_bytes_per_token
            with freeze_route_bytes_per_token(adapter.route, DEFAULT_BYTES_PER_TOKEN):
                completion = executor.execute(request, cancellation=scope)
            if completion.content.strip() != challenge or completion.tool_calls or completion.finish_reason != 'stop':
                raise ModelProviderError('unexpected_answer', 'The model did not return the requested connection-check answer')
            if scope.is_set():
                raise ModelExecutionCancelled()
            if _credential_version(manager, credential_ref) != credential_version:
                attempt.update(status='failed', code='credential_changed', seconds=round(time.monotonic()-started, 3))
                result['attempts'].append(attempt)
                result.update(diagnosis='credential_changed', next_step='The saved key changed during the check. Refresh and check the current credential before saving a connection.')
                return result
            attempt.update(status='verified', seconds=round(time.monotonic()-started, 3))
            result['attempts'].append(attempt)
            metadata = next((row for row in inventory if row['id'] == model), {})
            from .model_route_cooling import clear
            clear(provider_id)
            try:  # Source332a review F5: a way back up. It can't fail the check.
                from .model_request_context import forget_learned
                forget_learned(adapter.route)
            except Exception as noted:
                note_failure("endpoint_connection_check.forget_learned_failed",
                             "The learned limits for a verified endpoint could not be forgotten; the check still reports verified.",
                             component="endpoint_connection_check",
                             error=noted, code="learned_limits_not_forgotten", provider_id=provider_id)
            fit = manager.chat_window(adapter.route, metadata.get("context_tokens"), metadata.get("max_output_tokens"))
            result.update(fit)
            result.update(verified=True, verification='small_inference', model=model,
                advertised_context_tokens=metadata.get('context_tokens'), diagnosis='verified',
                advertised_max_output_tokens=metadata.get('max_output_tokens'),
                next_step='Save the verified model with its chosen usable context and request budget. Preserve the current primary unless the user asked to change it. Restart after active work ends to apply it.',
                rate_limits=getattr(adapter, 'rate_limit_observation', {}))
            if fit["chat_window_message"]:
                result["next_step"] = fit["chat_window_message"] + " Save this connection for a narrower role."
            return result
        except ModelExecutionCancelled:
            if scope.cancelled():
                raise ApplicationServiceError('models.endpoints.cancelled', 'Connection check cancelled.', status=409) from None
            code, status = 'timeout', None
        except ModelProviderError as error:
            code, status = error.code, error.status_code
            # The bounded check's own outcomes (a call timeout, a model that answered otherwise or used up the small
            # allowance, resources in use, a model or path that is not there) are its findings, not failures.
            if code not in ('timeout', 'unexpected_answer', 'output_budget_exhausted', 'resource_not_admitted',
                            'capacity_exhausted') and status not in (404, 410):
                note_failure("endpoint_connection_check.call_failed",
                             "A connection-check call ended in a provider error; the attempt is recorded with its code and status.",
                             component="endpoint_connection_check",
                             error=error, code=code, http_status=status, provider_id=provider_id,
                             correlation={"attempt": str(len(result['attempts']))})
        except ValueError as value_error:
            note_failure("endpoint_connection_check.call_not_allowed",
                         "A connection-check call was refused by the resource limits or the request check; the attempt is recorded as a resource policy failure.",
                         component="endpoint_connection_check",
                         error=value_error, code="resource_policy", provider_id=provider_id,
                         correlation={"attempt": str(len(result['attempts']))})
            code, status = 'resource_policy', None
        category, note = _diagnosis(code, status)
        attempt.update(status='failed', code=code, http_status=status, diagnosis=category,
                       seconds=round(time.monotonic()-started, 3))
        result['attempts'].append(attempt)
        result.update(diagnosis=category, next_step=note)
        if category not in ('model_or_path_unavailable', 'timeout', 'model_check_budget', 'model_check_answer'):
            return result
    if not result['attempts']:
        result.update(diagnosis='model_required', next_step='No usable advertised model was found. Consult the official provider docs and supply up to three current exact model IDs; do not invent one.')
    return result
