"""Opt-in load recipes; existing fleet/LM Studio owners still own every model.

Reading a recipe never loads it. Saving explicitly authorizes later cold loads
of the reviewed configuration. Routes survive restart without loading at boot.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace

from .contract_spine.json_value import thaw_json_value
from .inference_model_contracts import InferenceModelLaunchConfiguration
from .inference_model_fleet import InferenceModelFleetBusy, LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS
from .job_document_store import DurableJobDocumentStore
from .lm_studio import validate_load_config
from .lm_studio_load_options import has_engine_overrides, request_context_tokens
from .lm_studio_lifecycle import LMStudioLifecycleBusy
from .model_provider import ModelExecutionCancelled, ModelExecutionResult, ModelProviderError, ModelRoute, ModelRouteBusy
from .resource_contracts import ResourceVector
from .route_call_line import RouteCallLine
from .settings_store_home import settings_store_path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def owner(principal, operator_capsule_id=None):
    operator = operator_capsule_id is not None and principal == 'capsule/' + operator_capsule_id
    return 'user' if principal.startswith('first-party-ui:') or operator else principal


@dataclass
class OnDemandExecutor:
    manager: object
    record: dict
    capsule_id: str
    dispatch_id: str
    native_tool_owner = False
    context_budget_source = 'on_demand_setup'

    @property
    def host_only_exchange(self):
        return getattr(self.manager, 'host_only_exchange', None) is True

    @property
    def route(self):
        return self.manager.route(self.record)

    @property
    def context_tokens(self):
        return self.manager.spec(self.record)[0]

    def execute(self, request, **kwargs):
        lmstudio = self.manager.lmstudio
        local = lmstudio is None or self.record['recipe']['backend'] == 'local'  # execute refuses a missing owner
        return self.manager.route_line.attempt(
            self.record['route_ref'], cancellation=kwargs.get('cancellation'), stop=self.manager._stop, busy=ModelRouteBusy,
            call_timeout_seconds=(LOCAL_MODEL_INFERENCE_TIMEOUT_SECONDS if local
                                  else lmstudio.request_timeout_seconds),
            call=lambda entered: self.manager.execute(self.record, self.capsule_id, self.dispatch_id, request,
                                                      _entered=entered, **kwargs))

    def ensure_model_loaded(self, *, cancellation=None, on_stream_event=None):
        """An admitted user task may load its reviewed recipe before packing."""
        return self.manager.execute(self.record, self.capsule_id, self.dispatch_id, None,
            _method='ensure_model_loaded', cancellation=cancellation, on_stream_event=on_stream_event)

    @property
    def supports_prompt_token_count(self):
        return self.manager.can_count(self.record)

    @property
    def prompt_counter_identity(self):
        return self.manager.counter_identity(self.record)

    def measure_prompt_tokens(self, request, **kwargs):
        return self.manager.execute(self.record, self.capsule_id, self.dispatch_id,
                                    request, _method='measure_prompt_tokens', **kwargs)


class OnDemandModels:
    participant_id = 'on-demand-model-setups'
    # Only owned local fleet or LM Studio HTTP executors are dispatched below.
    host_only_exchange = True

    def __init__(self, state_root, *, fleet=None, lmstudio=None, operation_log=None, operator_capsule_id=None):
        self.store = DurableJobDocumentStore(
            settings_store_path(state_root, 'on-demand.sqlite3', saved_table='job_document_changes'))
        self.fleet, self.lmstudio = fleet, lmstudio
        self.operation_log = operation_log
        self.operator_capsule_id = operator_capsule_id
        self._lock = threading.RLock()
        self._routes = {}
        self.route_line = RouteCallLine()
        self._stop = threading.Event()
        self._thread = None

    def _owner(self, principal):
        return owner(principal, self.operator_capsule_id)

    def snapshot(self):
        try:
            saved = self.store.load('on-demand-models')
        except KeyError:
            return {'schema_version': 1, 'revision': 0, 'setups': [], 'starts_models': False}
        return {**thaw_json_value(saved.document), 'revision': saved.revision}

    def _event(self, record, phase, *, error=None, instance_id=None):
        if self.operation_log is not None:
            self.operation_log.emit(level='ERROR' if error else 'INFO', event_type='models.on_demand.'+phase,
                component='models.on_demand', message='On-demand model setup ' + phase,
                details={'route_ref': record['route_ref'], 'setup': record['name'], 'backend': record['recipe']['backend'],
                         **({'instance_id': instance_id} if instance_id is not None else {}),
                         **({'error': str(error)[:512]} if error else {})}, outcome='failed' if error else phase, durable=bool(error))

    def plan(self, name, recipe):
        if not isinstance(name, str) or not name.strip() or len(name.encode()) > 64:
            raise ValueError('Choose a setup name of at most 64 bytes')
        if not isinstance(recipe, dict) or recipe.get('backend') not in {'local', 'lmstudio'}:
            raise ValueError('Choose a local engine or LM Studio recipe')
        recipe = json.loads(json.dumps(recipe, allow_nan=False))
        if len(json.dumps(recipe).encode()) > 65536:
            raise ValueError('Setup exceeds 64 KiB')
        ttl = recipe.get('idle_seconds', 600)
        if type(ttl) is not int or (ttl != 0 and not 60 <= ttl <= 604800):
            raise ValueError('Idle unload must be 0 (keep loaded) or 60..604800 seconds')
        recipe['idle_seconds'] = ttl
        if recipe['backend'] == 'local':
            if set(recipe) != {'backend', 'configuration', 'idle_seconds'} or self.fleet is None:
                raise ValueError('Local load owner or configuration is unavailable')
            config = InferenceModelLaunchConfiguration.from_dict(recipe['configuration'])
            proof = self.fleet.plan_load(config)['plan_sha256']
            recipe['configuration'] = config.as_dict()
        else:
            if set(recipe) != {'backend', 'model_key', 'config', 'resources', 'idle_seconds'} or self.lmstudio is None:
                raise ValueError('LM Studio load owner or configuration is unavailable')
            key = recipe['model_key']
            if not isinstance(key, str) or not 1 <= len(key) <= 512:
                raise ValueError('Choose an exact downloaded LM Studio model')
            config = validate_load_config(recipe['config'], full_sdk=True)
            if not config.get('contextLength') or config.get('autoFit') is True or has_engine_overrides(config):
                raise ValueError('On-demand loading requires explicit context and no raw engine overrides')
            resources = ResourceVector.from_dict(recipe['resources'])
            if resources.ram_bytes < 1024**2 or resources.provider_slots_by_provider:
                raise ValueError('Provide residency RAM and GPU estimates, without inference provider slots')
            if config.get('gpu', {}).get('ratio') != 'off' and not resources.vram_bytes_by_device:
                raise ValueError('GPU loading needs per-device VRAM reservations')
            recipe.update(config=config, resources=resources.as_dict())
            proof = digest({'endpoint': self.lmstudio.management.endpoint, 'recipe': recipe})
        reviewed = {'name': name.strip(), 'recipe': recipe, 'owner_proof': proof}
        self.spec({'recipe': recipe})
        return {**reviewed, 'reviewed_sha256': digest(reviewed), 'starts_models': False,
                'notice': 'Enabling authorizes loading this exact setup when a message needs it, including after restart. '
                    + ('The model stays loaded until manual unload or shutdown. ' if ttl == 0 else 'Idle models are unloaded. ')
                    + 'Resource checks still apply; no other models are evicted.'}

    def save(self, *, principal, name, recipe, reviewed_sha256, expected_revision, command_id, confirmed):
        if confirmed is not True:
            raise ValueError('Confirm on-demand loading before enabling it')
        plan = self.plan(name, recipe)
        if plan['reviewed_sha256'] != reviewed_sha256:
            raise ValueError('Setup changed since review; review it again')
        with self._lock:
            saved = self.snapshot()
            principal = self._owner(principal)
            ref = 'model-route:on-demand/' + digest([principal, plan['name']])[:32]
            records = saved['setups']
            matching = [r for r in records if r['name'] == plan['name'] and self._owner(r['principal']) == principal]
            if len(matching) > 1:
                raise ValueError('Multiple saved setups have this name; remove the unwanted copy before editing')
            old = matching[0] if matching else None
            if old is not None:
                ref = old['route_ref']  # Retain a legacy master's already-pinned route.
            if old and old['reviewed_sha256'] == reviewed_sha256:
                return {**saved, 'route_ref': ref}
            runtime = self._routes.get(ref)
            with self._editing(runtime):
                if not old and len(records) >= 32:
                    raise ValueError('Keep at most 32 on-demand setups')
                record = {k: plan[k] for k in ('name', 'recipe', 'owner_proof', 'reviewed_sha256')}
                record.update(route_ref=ref, principal=principal)
                doc = {'schema_version': 1, 'starts_models': False, 'setups': [r for r in records if r['route_ref'] != ref] + [record]}
                self._write(doc, expected_revision, principal, command_id)
                self._routes.pop(ref, None)
            return {**self.snapshot(), 'route_ref': ref}

    @contextmanager
    def _editing(self, state):
        if state is None:
            yield
            return
        if not state['lock'].acquire(blocking=False):
            raise ValueError('This setup is loading; wait before changing it')
        try:
            resident = False
            if state.get('instance'):
                if state['record']['recipe']['backend'] == 'local':
                    resident = self.fleet.status(state['instance'], probe_health=False)['state'] != 'stopped'
                else:
                    rows = self.lmstudio.status(state['instance'])
                    resident = bool(rows and rows[0]['state'] not in {'released', 'rejected'})
            if state['active'] or resident:
                raise ValueError('Unload this setup before changing its settings, or save it with a new name')
            yield
        finally:
            state['lock'].release()

    def _write(self, doc, revision, principal, command_id):
        command = digest([principal, command_id])
        if type(revision) is not int or revision < 0 or not isinstance(command_id, str) or not 1 <= len(command_id) <= 256:
            raise ValueError('A saved revision and bounded command ID are required')
        if revision == 0:
            self.store.create('on-demand-models', doc, document_schema='models.on-demand', document_schema_version=1, command_id=command)
        else:
            self.store.save('on-demand-models', doc, expected_revision=revision, command_id=command)

    def remove(self, *, principal, route_ref, expected_revision, command_id, confirmed):
        if confirmed is not True:
            raise ValueError('Confirm removing this on-demand setup')
        with self._lock:
            saved = self.snapshot()
            record = next((r for r in saved['setups'] if r['route_ref'] == route_ref), None)
            if record is None:
                return saved
            if self._owner(principal) not in {'user', self._owner(record['principal'])}:
                raise PermissionError('Only its creator or the local operator may remove this setup')
            runtime = self._routes.get(route_ref)
            if runtime and not runtime['lock'].acquire(blocking=False):
                raise ValueError('This setup is loading; wait before removing it')
            try:
                if runtime and runtime['active']:
                    raise ValueError('This setup is serving a request; wait before removing it')
                doc = {k: v for k, v in saved.items() if k != 'revision'}
                doc['setups'] = [r for r in saved['setups'] if r['route_ref'] != route_ref]
                self._write(doc, expected_revision, self._owner(principal), command_id)
                # Existing model ownership is retained until its idle timeout/shutdown.
                return self.snapshot()
            finally:
                if runtime:
                    runtime['lock'].release()

    def spec(self, record):
        recipe = record['recipe']
        if recipe['backend'] == 'local':
            config = InferenceModelLaunchConfiguration.from_dict(recipe['configuration'])
            return config.request_context_tokens, config.capacity, config.served_model_id, 'agent-rocko-local'
        config = recipe['config']
        context = request_context_tokens({'context_length': config['contextLength'], 'load_config': config})
        return context, config.get('maxParallelPredictions', 1), recipe['model_key'], 'lmstudio'

    def route(self, record):
        _, _, model, provider = self.spec(record)
        recipe = record['recipe']
        endpoint = (f"http://127.0.0.1:{recipe['configuration']['port']}/v1" if recipe['backend'] == 'local'
                    else (self.lmstudio.management.endpoint.rstrip('/') if self.lmstudio is not None else 'http://127.0.0.1') + '/v1')
        return ModelRoute(provider, endpoint, model, 'local_only')

    def configured_model_routes(self):
        from .endpoint_model_pool import POOL_ROLES
        return [dict(route_ref=r['route_ref'], provider_id=self.spec(r)[3], model=self.spec(r)[2],
                     privacy='local_only', transport='on_demand', supported_roles=(list(r['recipe']['configuration']['supported_roles']) if r['recipe']['backend']=='local' else list(POOL_ROLES)),
                     capacity=self.spec(r)[1], context_tokens=self.spec(r)[0]) for r in self.snapshot()['setups']]

    def model_route_display_metadata(self):
        return {r['route_ref']: {'display_name': r['name'] + ' · Loads when needed', 'context_budget_source': 'on_demand_setup'}
                for r in self.snapshot()['setups']}

    def runtime_status(self, record):
        """Read existing owner records only. Never load or probe SDK/network health."""
        state = self._routes.get(record['route_ref'])
        status = {'state': 'standby', 'active_requests': 0, 'error': None, 'instance_id': None,
                  'accepting': not self._stop.is_set(), 'retry_after_seconds': 0}
        if state is None:
            return status
        status.update(active_requests=state['active'], error=state.get('error'), instance_id=state.get('instance'))
        if not state['lock'].acquire(blocking=False):
            status.update(state='loading' if not state.get('executor') else 'ready')
            return status
        try:
            if state.get('executor'):
                try:
                    if record['recipe']['backend'] == 'local':
                        backing = self.fleet.status(state['instance'], probe_health=False)
                        terminal = backing['state'] == 'stopped'
                        active = backing.get('active_invocation_count', 0)
                    else:
                        rows = self.lmstudio.status(state['instance'])
                        backing = rows[0] if rows else {'state': 'released'}
                        terminal = backing['state'] in {'released', 'rejected'}
                        active = backing.get('active_requests', 0)
                    status['active_requests'] = max(status['active_requests'], active)
                    if terminal:
                        state['executor'] = None
                    elif backing['state'] != 'ready':
                        status.update(state='stopping' if backing['state'] in {'stopping', 'unloading'} else 'unavailable',
                                      accepting=False, error='The backing model is '+backing['state']+'. Check Models.')
                        return status
                    else:
                        status['state'] = 'ready'
                except Exception as error:
                    status.update(state='unavailable', accepting=False,
                                  error='Backing model status is unavailable ('+type(error).__name__+'). Check Models.')
                    return status
            retry = max(0, state.get('retry_after', 0)-time.monotonic())
            if retry or state.get('error_code') == 'model_configuration_changed':
                status.update(state='unavailable' if state.get('error_code') == 'model_configuration_changed' else 'backoff',
                              accepting=False, retry_after_seconds=int(retry)+bool(retry))
            return status
        finally:
            state['lock'].release()

    def can_count(self, record):
        # Looking at capability metadata does not turn a cold recipe into a load.
        with self._lock:
            state = self._routes.get(record['route_ref'])
            executor = None if state is None else state.get('executor')
            return (not self._stop.is_set()
                    and bool(getattr(executor, 'supports_prompt_token_count', False)))

    def counter_identity(self, record):
        with self._lock:
            state = self._routes.get(record['route_ref'])
            executor = None if state is None else state.get('executor')
            return None if executor is None else (state.get('instance'),
                getattr(executor, 'prompt_counter_identity', None))

    def _instance_ready(self, record, state):
        """Whether an LM Studio executor still has a ready instance behind it.

        execute() clears a released executor before reuse; counting must never be the call that
        trusts a stale one, and must not clear it (that stays execute's job). Optional counting
        reports unavailable on any doubt, including an unreadable status. Fleet-backed setups are
        unchanged: their executor proves generation and supervisor identity around each count.
        """
        if record['recipe']['backend'] != 'lmstudio':
            return True
        try:
            rows = self.lmstudio.status(state.get('instance'))
            return bool(rows) and rows[0]['state'] == 'ready'
        except Exception:
            return False

    def _measure_prompt_tokens(self, record, request, **kwargs):
        cancellation = kwargs.get('cancellation')
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        # Never wait behind a cold load, create state, claim a prediction slot,
        # or refresh idle activity just to inspect a prompt.
        with self._lock:
            state = self._routes.get(record['route_ref'])
        if not any(r == record for r in self.snapshot()['setups']):
            return None
        if state is None or not state['lock'].acquire(blocking=False):
            return None
        try:
            executor = state.get('executor')
            if (self._stop.is_set() or state.get('record') != record
                    or getattr(executor, 'supports_prompt_token_count', False) is not True
                    or not self._instance_ready(record, state)):
                return None
            identity = self.counter_identity(record)
        finally:
            state['lock'].release()
        count = executor.measure_prompt_tokens(request, **kwargs)
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        return count if self.counter_identity(record) == identity and not self._stop.is_set() else None

    def route_statuses(self):
        from .model_request_context import prompt_calibration_metadata
        with self._lock:
            rows = []
            for record in self.snapshot()['setups']:
                status = self.runtime_status(record)
                context, capacity, _, _ = self.spec(record)
                active = min(capacity, status['active_requests'])
                accepting = status['accepting']
                rows.append(dict(route_ref=record['route_ref'], display_name=record['name'], status_kind='on_demand',
                    state=status['state'], published=accepting, active_health=None, worker_generation=None,
                    capacity=capacity, active_invocation_count=active, request_context_tokens=context, context_tokens=context,
                    available_capacity=max(0, capacity-active) if accepting else 0,
                    queued_invocation_count=self.route_line.waiting(record['route_ref']), queueing_enabled=True,
                    capacity_state='not_accepting' if not accepting else 'saturated' if active>=capacity else 'available',
                    **prompt_calibration_metadata(self.route(record))))
            return rows

    def executor(self, ref, capsule_id, dispatch_id):
        record = next((r for r in self.snapshot()['setups'] if r['route_ref'] == ref), None)
        if record is None:
            raise ModelProviderError('route_missing', 'On-demand setup was removed')
        return OnDemandExecutor(self, record, capsule_id, dispatch_id)

    @contextmanager
    def _request_lock(self, state, cancellation):
        # A slow cold load is normal. Only a call that nothing can stop gets a limit.
        deadline = None if cancellation is not None else time.monotonic() + 120
        while not state['lock'].acquire(timeout=0.1):
            if self._stop.is_set() or (cancellation is not None and cancellation.is_set()):
                raise ModelExecutionCancelled()
            if deadline is not None and time.monotonic() > deadline:
                raise ModelRouteBusy('Another request is still loading this setup; check model status')
        try:
            yield
        finally:
            state['lock'].release()

    def execute(self, record, capsule, dispatch, request, *, _method='execute', _entered=None, **kwargs):
        from .model_route_execution import _FleetModelExecutor
        if _method not in {'execute', 'measure_prompt_tokens', 'ensure_model_loaded'}:
            raise ValueError('Unsupported model operation')
        if _method == 'measure_prompt_tokens':
            return self._measure_prompt_tokens(record, request, **kwargs)
        ref, recipe = record['route_ref'], record['recipe']
        stream = kwargs.get('on_stream_event')
        stage_events = 0
        def load_stage(status):
            nonlocal stage_events
            if stream is None:
                return
            from .chat_activity import activity_event
            stage_events += 1
            stream(replace(activity_event('on-demand-load','system',status,
                'Loading '+record['name'] if status=='running' else 'Model loaded',
                details={'stage':'model_load','route_ref':ref}),sequence=stage_events))
        with self._lock:
            if ref not in self._routes and (self._stop.is_set() or not any(
                    saved == record for saved in self.snapshot()['setups'])):
                raise ModelProviderError('route_missing', 'On-demand setup stopped or changed; refresh the selection')
            state = self._routes.setdefault(ref, {'lock': threading.RLock(), 'active': 0, 'last': time.monotonic(), 'record': record})
        with self._request_lock(state, kwargs.get('cancellation')):
            if self._stop.is_set() or not any(r == record for r in self.snapshot()['setups']):
                raise ModelProviderError('route_missing', 'On-demand setup stopped or changed; refresh the selection')
            cancellation = kwargs.get('cancellation')
            if cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled()
            if _method == 'execute' and state['active'] >= self.spec(record)[1]:
                raise ModelRouteBusy('All requests for this on-demand setup are busy')
            if time.monotonic() < state.get('retry_after', 0):
                raise ModelProviderError('route_unhealthy', 'A recent load failed; inspect Models before retrying: ' + state.get('error', 'unknown failure'))
            executor = state.get('executor')
            if executor is not None:
                if recipe['backend'] == 'lmstudio':
                    rows = self.lmstudio.status(state['instance'])
                    if not rows or rows[0]['state'] in {'released', 'rejected'}:
                        executor = state['executor'] = None
                else:
                    status = self.fleet.status(state['instance'], probe_health=False)
                    if status['state'] == 'stopped':
                        executor = state['executor'] = None
            if executor is None:
                try:
                    self._event(record, 'loading')
                    load_stage('running')
                    if recipe['backend'] == 'local':
                        if self.fleet is None:
                            raise ModelProviderError('route_missing', 'Local model loading is unavailable')
                        config = InferenceModelLaunchConfiguration.from_dict(recipe['configuration'])
                        plan = self.fleet.plan_load(config)
                        if plan['plan_sha256'] != record['owner_proof']:
                            raise ModelProviderError('model_configuration_changed', 'Engine or model changed; review the on-demand setup again')
                        self.fleet.load(config, reviewed_plan_sha256=record['owner_proof'],
                            idempotency_key='on-demand-' + uuid.uuid4().hex, principal_id=record['principal'],
                            operation_id='on-demand-' + uuid.uuid4().hex, confirmed=True,
                            cancellation_requested=(None if cancellation is None else cancellation.is_set))
                        binding = self.fleet.execution_binding(config.route_ref)
                        executor = _FleetModelExecutor(self.fleet, binding, capsule, dispatch)
                        state['instance'] = config.instance_id
                    else:
                        if self.lmstudio is None:
                            raise ModelProviderError('route_missing', 'LM Studio is unavailable; check its saved connection')
                        if digest({'endpoint': self.lmstudio.management.endpoint, 'recipe': recipe}) != record['owner_proof']:
                            raise ModelProviderError('model_configuration_changed', 'LM Studio host changed; review the setup again')
                        prefix = 'on-demand-' + ref.rsplit('/', 1)[1] + '-'
                        existing = [r for r in self.lmstudio.status() if r['command_key'].startswith(prefix) and r['state'] not in {'released', 'rejected'}]
                        if len(existing) > 1:
                            raise ModelProviderError('route_unhealthy', 'Multiple owned loads need review in Models > LM Studio')
                        result = self.lmstudio.load(command_key=(existing[0]['command_key'] if existing else prefix + uuid.uuid4().hex), model_key=recipe['model_key'],
                            config=recipe['config'], resources=recipe['resources'], ttl_seconds=recipe['idle_seconds'])
                        if result['state'] != 'ready':
                            raise ModelProviderError('route_unhealthy', 'Model did not become ready: ' + str(result.get('error') or result['state']))
                        state['instance'] = result['instance_id']
                        executor = self.lmstudio.executor(result['instance_id'])
                    if executor.context_tokens != self.spec(record)[0]:
                        raise ModelProviderError('model_configuration_changed', 'Loaded context differs from the on-demand setup; inspect the load before retrying')
                    state.update(executor=executor, error=None, error_code=None, retry_after=0)
                    self._event(record, 'loaded', instance_id=state['instance'])
                    load_stage('completed')
                except ModelExecutionCancelled:
                    raise
                except Exception as error:
                    state.update(error=str(error)[:512], error_code=getattr(error, 'code', None), retry_after=time.monotonic()+30)
                    self._event(record, 'load_failed', error=error)
                    raise
            if _method == 'ensure_model_loaded':
                state['last'] = time.monotonic()
                return None  # Load only: no fabricated inference or tool effect.
            state['active'] += 1
            if _entered is not None:
                _entered()
            if recipe['backend'] == 'local':
                executor = replace(executor, capsule_id=capsule, dispatch_id=dispatch)
        try:
            if stage_events:
                kwargs = {**kwargs, 'on_stream_event':lambda event:stream(replace(event,sequence=event.sequence+stage_events))}
            result = getattr(executor, _method)(request, **kwargs)
            if _method == 'execute' and recipe['backend'] == 'lmstudio' and isinstance(result, ModelExecutionResult):
                # The SDK instance is an internal handle. The owner has verified
                # its model key; retain the handle in the lifecycle/log receipt.
                observed = result.observed_model
                if observed is None or observed == state['instance']:
                    observed = recipe['model_key']
                result = replace(result, requested_model=recipe['model_key'], observed_model=observed)
            return result
        finally:
            with state['lock']:
                state['active'] -= 1
                state['last'] = time.monotonic()
            self.route_line.released()

    def start(self):
        if self._thread is not None:
            return
        def maintain():
            while not self._stop.wait(15):
                with self._lock:
                    states = list(self._routes.values())
                for state in states:
                    if not state['lock'].acquire(blocking=False):
                        continue
                    try:
                        if state['active'] or not state.get('executor') or not state['record']['recipe']['idle_seconds'] or time.monotonic()-state['last'] < state['record']['recipe']['idle_seconds']:
                            continue
                        if state['record']['recipe']['backend'] == 'local':
                            status = self.fleet.status(state['instance'], probe_health=False)
                            if status.get('active_invocation_count', 0):
                                state['last'] = time.monotonic()
                                continue
                            self.fleet.release(instance_id=state['instance'], idempotency_key='on-demand-idle-'+uuid.uuid4().hex,
                                               operation_id='on-demand-idle', confirmed=True, idle_only=True, idle_seconds=state['record']['recipe']['idle_seconds'])
                        else:
                            self.lmstudio.unload(state['instance'], idle_seconds=state['record']['recipe']['idle_seconds'])
                        state['executor'] = None
                        self._event(state['record'], 'idle_unloaded')
                    except (InferenceModelFleetBusy, LMStudioLifecycleBusy):
                        state['last'] = time.monotonic()
                        continue
                    except Exception as error:
                        # The existing owner retains uncertain cleanup; never drop it.
                        message = 'Idle cleanup needs attention: ' + str(error)[:400]
                        if state.get('error') != message:
                            self._event(state['record'], 'cleanup_failed', error=error)
                        state['error'] = message
                        continue
                    finally:
                        state['lock'].release()
        self._thread = threading.Thread(target=maintain, name='on-demand-models', daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def stop(self):
        self.close()
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError('On-demand model cleanup is still stopping')
        return {'stopped': True}


def open_on_demand_models(state_root, *, operation_log=None, **kwargs):
    """The serve start's on-demand owner, or None when its saved store cannot be opened.

    None is what the route resolver and handle_on_demand already read as "on-demand setups are
    unavailable"; the reason goes to the app's failure log and the rest of AR starts.
    """
    try:
        return OnDemandModels(state_root, operation_log=operation_log, **kwargs)
    except Exception as exc:
        from .log_failure_note import note_failure
        note_failure('models.on_demand.store_unavailable',
                     'The saved on-demand model setups could not be opened at start; on-demand setups are '
                     'unavailable until the store is repaired or removed.',
                     component='models.on_demand', error=exc, code='models.on_demand.store_unavailable',
                     outcome='degraded', log=operation_log)
        return None


def handle_on_demand(manager, context, payload):
    from .application_services import ApplicationServiceError
    from .job_document_store import JobDocumentConflict
    try:
        action = payload['action']
        fields = {'on_demand.list': {'action'}, 'on_demand.plan': {'action', 'name', 'recipe'},
                  'on_demand.save': {'action', 'name', 'recipe', 'reviewed_sha256', 'expected_revision', 'command_id', 'confirmed'},
                  'on_demand.remove': {'action', 'route_ref', 'expected_revision', 'command_id', 'confirmed'}}
        if action not in fields or set(payload) != fields[action]:
            raise ValueError('Unsupported on-demand action or fields')
        if manager is None:
            raise ValueError('On-demand model loading is unavailable')
        if action == 'on_demand.list':
            with manager._lock:
                snapshot = manager.snapshot()
                return {**snapshot, 'runtime': {r['route_ref']: manager.runtime_status(r) for r in snapshot['setups']}}
        if context.cancelled() or context.deadline_expired():
            raise ValueError('On-demand setup request cancelled or expired')
        arguments = {k: v for k, v in payload.items() if k != 'action'}
        if action == 'on_demand.plan':
            return manager.plan(**arguments)
        method = manager.save if action == 'on_demand.save' else manager.remove
        return method(principal=context.principal.principal_id, **arguments)
    except (ValueError, TypeError, JobDocumentConflict) as exc:
        raise ApplicationServiceError('models.on_demand.invalid_request', str(exc), status=409) from None
