"""Durable next-request route selection and exact in-flight request pins.

This stores selections, not models or SDKs. Resolution and admission remain with
the existing route owners. A future selection never retargets a paused tool.
"""
from dataclasses import replace
import hashlib
import json
import re
import time
from .chat_activity import model_activity_identity
from .harness_event_store import HarnessEventSpec, session_stream_id
from .log_failure_note import note_failure
from .model_request_context import freeze_route_bytes_per_token, route_bytes_per_token
from .model_route_cooling import cooling_telemetry
from .route_limits import DEFAULT_BYTES_PER_TOKEN, valid_bytes_per_token

PIN_EVENT = 'chat.model_route.selected'
_TERMINAL = {'model.execution.completed', 'model.execution.failed', 'model.execution.cancelled',
             'chat.notification.cancelled'}


def _events(fabric, capsule, request_id):
    return fabric.event_store.read_correlation(session_stream_id(capsule.session), request_id)


def request_finished(fabric, capsule_id, request_id):
    capsule = fabric._retained_capsule(capsule_id)
    return any(e.event_type in _TERMINAL for e in _events(fabric, capsule, request_id))


def _token(capsule_id, request_id):
    return hashlib.sha256(json.dumps([capsule_id,request_id],separators=(',',':')).encode()).hexdigest()


def read_pin(fabric, capsule, request_id):
    # Route metadata has its own command correlation. It must not make an
    # unstarted chat request look like an interrupted/indeterminate model run.
    events = _events(fabric,capsule,'chat-model-route/'+_token(capsule.capsule_id,request_id))
    values = [e.payload for e in events if e.event_type == PIN_EVENT]
    if not values:
        return None
    if len(values) != 1:
        raise ValueError('The request has conflicting model-route pins')
    value = values[0]
    fields = {'schema_version','capsule_id','request_id','model_route_ref','executor'}
    if value.get('schema_version') == 2:
        fields.add('cli_route')
        record = value.get('cli_route')
        if not isinstance(record, dict) or set(record) != {'row', 'capacity_group'}:
            raise ValueError('The saved CLI route pin is invalid')
    if (set(value) != fields
            or type(value['schema_version']) is not int or value['schema_version'] not in (1, 2)
            or value['capsule_id'] != capsule.capsule_id or value['request_id'] != request_id):
        raise ValueError('The saved request model-route pin is invalid')
    return value


def request_capsule(fabric, capsule, request_id):
    """Keep current permissions/lifecycle, but use this request's saved route."""
    saved = read_pin(fabric,capsule,request_id)
    return replace(capsule, model_route_ref=saved['model_route_ref']) if saved else capsule


def saved_bytes_per_token(pin):
    rate = pin['executor'].get('bytes_per_token', DEFAULT_BYTES_PER_TOKEN)
    if not valid_bytes_per_token(rate):
        raise ValueError('The saved request bytes-per-token is invalid')
    return rate


def chat_context_rate(fabric, capsule, request_id, executor):
    """Bind the same ratio for projection, reply fitting, and dispatch."""
    pin = read_pin(fabric, capsule, request_id)
    scope = getattr(executor, 'limits_scope', None)
    if pin is not None:
        rate = saved_bytes_per_token(pin)
    else:
        rate = route_bytes_per_token(executor.route, scope)
        if rate != DEFAULT_BYTES_PER_TOKEN and any(
                event.event_type in {'model.execution.routing-bound', 'model.execution.started'}
                for event in _events(fabric, capsule, request_id)):
            rate = DEFAULT_BYTES_PER_TOKEN
    return freeze_route_bytes_per_token(executor.route, rate, scope=scope)


def _executor_identity(executor):
    from .model_context_budget import context_limits
    route = executor.route
    limits = context_limits(executor)  # Source273: one read for both numbers.
    # Do not write endpoint credentials or adapter environment to the journal.
    return {'provider_id':route.provider_id, 'endpoint_origin':route.endpoint_origin,
            'endpoint_sha256':hashlib.sha256(route.endpoint.encode()).hexdigest(),
            'model':route.model, 'model_key':route.model_key, 'privacy':route.privacy,
            'context_tokens':limits.configured, 'context_ceiling':limits.ceiling,
            **({'bytes_per_token': limits.bytes_per_token} if limits.bytes_per_token != DEFAULT_BYTES_PER_TOKEN else {})}


_PIN_LIMITS = ('context_tokens', 'context_ceiling')


def _not_narrowed(before, after):
    """Both ints and no smaller, or both unknown. An int becoming missing, None or another type is a narrowing."""
    return (type(before) is int and type(after) is int and after >= before) or (before is None and after is None)


def _same_executor(saved, live):
    """Source273: the same route, and neither its configured limit nor its ceiling narrowed. As for a turn's
    budget, only a narrowing is a configuration change: a changed report forgetting a refusal, or a larger typed
    value, keeps the pin; a smaller typed value, a new refusal or a smaller reported or loaded window stops the
    resume. Fields are compared with their types, so a saved True never equals a live 1.

    A pin written before Source273 has no context_ceiling. Its context_tokens held the effective limit then, so the
    route must still accept at least that much."""
    fields = set(live) - {'bytes_per_token'}
    if type(saved) is not dict or set(saved) - {'bytes_per_token'} not in (fields, fields - {'context_ceiling'}):
        return False
    if not valid_bytes_per_token(saved.get('bytes_per_token', DEFAULT_BYTES_PER_TOKEN)):
        return False
    if any(type(saved[name]) is not type(live[name]) or saved[name] != live[name]
           for name in fields if name not in _PIN_LIMITS):
        return False
    if not _not_narrowed(saved['context_tokens'], live['context_tokens']):
        return False
    return _not_narrowed(saved.get('context_ceiling', saved['context_tokens']), live['context_ceiling'])


def verify_request_executor(fabric, capsule, request_id, executor):
    saved = read_pin(fabric,capsule,request_id)
    if saved and (saved['model_route_ref'] != capsule.model_route_ref
                  or not _same_executor(saved['executor'], _executor_identity(executor))):
        raise ValueError('The original request model changed or is unavailable. Restore its connection or cancel this turn; no pending tool was moved to another model.')


def pin_request_executor(fabric, capsule, request_id, executor):
    """Call under the existing session execution lease, before model admission."""
    prior = _events(fabric, capsule, request_id)
    saved = read_pin(fabric,capsule,request_id)
    if saved:
        verify_request_executor(fabric, capsule, request_id, executor)
        return
    identity = _executor_identity(executor)
    started = next((e.payload for e in reversed(prior) if e.event_type == 'model.execution.started'), None)
    if started and any(started.get(key) != identity[field] for key,field in
                       [('provider_id','provider_id'), ('endpoint_origin','endpoint_origin'),
                        ('requested_model','model'), ('privacy','privacy')]):
        raise ValueError('A legacy request belongs to another model; restore it or cancel before resuming')
    payload = {'schema_version':1, 'capsule_id':capsule.capsule_id, 'request_id':request_id,
               'model_route_ref':capsule.model_route_ref, 'executor':identity}
    from .gateway_cli_routes import _CliExecutor
    cli = isinstance(executor, _CliExecutor) and not executor.primary
    if cli:
        payload.update(schema_version=2, cli_route=executor.pin_record())
    token = _token(capsule.capsule_id,request_id)
    harness = getattr(fabric, 'harness', None)
    if harness is not None:
        # A first turn must establish system/routing records before any other
        # session event; callers already hold the runtime's execution lease.
        harness.runtime._ensure_session(capsule.session, policy_only=True)
    fabric.event_store.append_command(command_id='chat-model-route-'+token, command=payload,
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id='chat-model-route/'+token, events=(HarnessEventSpec(PIN_EVENT,payload),))
    if cli:
        executor.pinned = True


def _unfinished(fabric, capsule):
    stream = session_stream_id(capsule.session)
    latest = [event for kind in ('chat.user.message','chat.notification.message')
              for event in fabric.event_store.read_stream_events_by_type(stream,kind,newest=True,limit=1)]
    results = []
    for event in latest:
        prior = _events(fabric,capsule,event.correlation_id)
        if any(e.event_type in _TERMINAL for e in prior):
            continue
        pin = read_pin(fabric,capsule,event.correlation_id)
        results.append({'request_id':event.correlation_id,
                        'pinned':pin is not None,
                        'started':any(e.event_type == 'model.execution.started' for e in prior),
                        'model_route_ref':None if pin is None else pin['model_route_ref'],
                        'model':None if pin is None else pin['executor']['model']})
    return results


PROMPT_CALIBRATION_FIELDS = ('learned_bytes_per_token', 'prompt_calibration_observations')


def _chat_fit(fabric, capsule, row=None, default=None, *, configured=..., isolation=None, system_context=...):
    from .chat_history_budget import catalog_chat_route, chat_window_status
    if capsule.capsule_kind not in {"master_orchestrator", "sub_orchestrator"}:
        return {}
    if row is None:
        return (chat_window_status(default, fabric=fabric, capsule=replace(capsule, model_route_ref=None),
                                   configured=configured, isolation=isolation, system_context=system_context)
                if default is not None else {})
    resolver = fabric.model_route_execution_resolver
    preview = getattr(resolver, "chat_window_executor", None)
    executor = preview(row, capsule.capsule_id) if preview is not None else None
    if executor is None:
        executor = catalog_chat_route(row.get("context_tokens"))
    return chat_window_status(executor, fabric=fabric, capsule=replace(capsule, model_route_ref=row["route_ref"]),
                              configured=configured, isolation=isolation, system_context=system_context)


def _selection_routes(resolver, capsule):
    if resolver is None:
        return []
    if capsule.capsule_kind in {"master_orchestrator", "sub_orchestrator"} and hasattr(resolver, "master_model_routes"):
        routes = resolver.master_model_routes()
    else:
        routes = resolver.configured_model_routes()
    # Keep a saved legacy or harness reference selected in the form when its catalog model now owns the row.
    selected = capsule.model_route_ref
    alias = resolver.selection_alias(selected) if selected and hasattr(resolver, "selection_alias") else None
    if alias and alias != selected:
        return [dict(r, route_ref=selected, catalog_ref=alias) if r["route_ref"] == alias else r for r in routes]
    return routes


def selection_status(fabric, capsule_id):
    capsule = fabric._retained_capsule(capsule_id)
    resolver = fabric.model_route_execution_resolver
    routes = _selection_routes(resolver, capsule)
    display_reader = getattr(resolver, 'model_route_display_metadata', None)
    display = display_reader() if callable(display_reader) else {}
    status_reader = getattr(resolver, 'route_statuses', None)
    try:
        observations = status_reader() if callable(status_reader) else []
    except (OSError, RuntimeError, ValueError) as noted:
        note_failure("model_route_switching.route_status_read_failed",
                     "The routes' status could not be read for the model-selection view; "
                     "the routes are shown with no availability or capacity.",
                     component="model_route_switching", error=noted, code="route_statuses_unreadable")
        observations = []  # Unknown is never represented as available.
    statuses = {row['route_ref']: row for row in observations
                if isinstance(row, dict) and isinstance(row.get('route_ref'), str)}
    for row in routes:
        if alias := row.get("catalog_ref"):
            ref = row["route_ref"]
            display = {**display, ref: {**display.get(alias, {}), **display.get(ref, {})}}
            statuses[ref] = statuses.get(alias, {})
    runtime = getattr(getattr(fabric,'harness',None),'runtime',None)
    default_role = 'reviewer' if capsule.capsule_kind == 'reviewer' else 'worker'
    default = getattr(runtime, default_role, None)
    default_identity = model_activity_identity(default) if default is not None else {}
    from .chat_history_budget import saved_chat_ceiling
    from .session_isolation import isolation_status
    # Only bounded, non-secret metadata from the existing configured owners.
    fields = ('route_ref','provider_id','model','privacy','transport','supported_roles','context_tokens',
              'reasoning_effort', 'context_budget_source', 'capacity', 'usage_policy')
    configured_ceiling = (runtime._saved_chat_ceiling() if hasattr(runtime, '_saved_chat_ceiling')
                          else saved_chat_ceiling())
    cached_isolation = (isolation_status(fabric, capsule.capsule_id)
                        if capsule.capsule_kind in {'master_orchestrator', 'sub_orchestrator'}
                        and hasattr(fabric, 'state_root') else None)
    cached_system_context = (
        (fabric._capsule_system_context(capsule, isolation=cached_isolation)
         if cached_isolation is not None else fabric._capsule_system_context(capsule))
        if capsule.capsule_kind in {'master_orchestrator', 'sub_orchestrator'}
        and hasattr(fabric, '_capsule_system_context')
        else ...
    )
    default_fit = _chat_fit(fabric, capsule, default=default,
                            configured=configured_ceiling, isolation=cached_isolation,
                            system_context=cached_system_context)
    default_ref = 'model-route:' + default_role
    if hasattr(resolver, 'selection_alias'):
        alias = resolver.selection_alias(default_ref)
        if alias:
            default_ref = alias
    graph_revision = fabric.agent_graph.snapshot().revision
    observed_at_ns = str(max(time.time_ns(), capsule.updated_at_ns))
    return {'schema_version':1,'capsule_id':capsule_id,
        'graph_revision':graph_revision, 'capsule_revision':capsule.revision,
        'observed_at_ns':observed_at_ns,
        'selected_route_ref':capsule.model_route_ref,
        'default_available':default is not None and not default_fit.get('chat_window_message'),
        'default_chat_window':default_fit,
        'default_route_ref':default_ref,
        'default_model':None if default is None else default.route.model,
        'default_display_model':default_identity.get('model'),
        'default_provider_id':default_identity.get('provider_id'),
        'default_reasoning_effort':default_identity.get('reasoning_effort'),
        'default_reasoning_source':default_identity.get('reasoning_source'),
        'routes':[{**_chat_fit(fabric, capsule,
                               {**r, 'context_tokens':display.get(r['route_ref'], {}).get('context_tokens', r.get('context_tokens'))},
                               configured=configured_ceiling, isolation=cached_isolation,
                               system_context=cached_system_context),
                   **{k:v for k,v in r.items() if k in fields},
                   **{k:v for k,v in display.get(r['route_ref'], {}).items()
                      if k in {'reasoning_effort', 'context_tokens', 'context_budget_source', 'display_name', 'resolved_model', 'capacity_group',
                               'shared_sign_in', 'recommended', 'account_access', 'list_note', 'last_call', 'built_in_default'}
                      and (k != 'capacity_group' or (isinstance(v, str) and re.fullmatch(r'cli-[0-9a-f]{24}', v)))} ,
                   **{k:v for k,v in statuses.get(r['route_ref'], {}).items() if k in PROMPT_CALIBRATION_FIELDS
                      or k in {'active_invocation_count', 'shared_login_active_count', 'active_calls', 'account_access_at_ns'}},
                   **cooling_telemetry(statuses.get(r['route_ref'], {})),
                   **({k:statuses[r['route_ref']][k] for k in ('available_capacity','capacity_state')
                       if k in statuses[r['route_ref']] and
                       ((k == 'available_capacity' and type(statuses[r['route_ref']][k]) is int and statuses[r['route_ref']][k] >= 0) or
                        (k == 'capacity_state' and statuses[r['route_ref']][k] in {'available','saturated','not_accepting'}))}
                      if r['route_ref'] in statuses else {})}
                  for r in routes],
        'existing_requests':_unfinished(fabric,capsule),
        'applies_to':'future_requests', 'restart_required':False,
        'model_load_started':False,
        # Source227: the typed next step. Choosing a route is this one call; it applies from the next request.
        'switch':{'tool_id':'application.orchestrators.manage',
                  'payload':{'action':'model_select','capsule_id':capsule_id,
                             'model_route_ref':'<a route_ref from routes, or null for the default>',
                             'expected_graph_revision':graph_revision,
                             'expected_capsule_revision':capsule.revision,
                             'observed_at_ns':observed_at_ns,
                             'command_id':'<a new id>'},
                  'applies_to':'the next request; no restart'}}


def select_route(fabric, *, capsule_id, model_route_ref, expected_graph_revision,
                 expected_capsule_revision, command_id, observed_at_ns):
    def check(replayed):
        if replayed:
            return
        capsule = fabric._retained_capsule(capsule_id)
        if any(request['started'] and not request['pinned'] for request in _unfinished(fabric,capsule)):
            raise ValueError('Finish or cancel the existing legacy request before changing its model selection. New requests support switching while work continues.')
        if model_route_ref is None:
            runtime = getattr(getattr(fabric,'harness',None),'runtime',None)
            default = getattr(runtime,'reviewer' if capsule.capsule_kind == 'reviewer' else 'worker',None)
            if default is None:
                raise ValueError('No inherited model is configured. Select an available connection instead.')
            fit = _chat_fit(fabric, capsule, default=default)
        else:
            resolver = fabric.model_route_execution_resolver
            routes = _selection_routes(resolver, capsule)
            route = next((r for r in routes if r['route_ref'] == model_route_ref),None)
            if route is None:
                raise ValueError('The selected connection is not currently configured. Refresh models; load a local model separately if needed.')
            from .model_route_selection import require_agent_tool_support
            require_agent_tool_support(route, getattr(capsule, 'capability_ids', ()))
            role = ('reviewer' if capsule.capsule_kind == 'reviewer' else
                    'orchestrator' if capsule.capsule_kind in {'master_orchestrator','sub_orchestrator'} else 'worker')
            if role not in route.get('supported_roles', ()):
                raise ValueError('The selected connection does not permit this agent role')
            display_reader = getattr(resolver, 'model_route_display_metadata', None)
            display = display_reader().get(model_route_ref, {}) if callable(display_reader) else {}
            fit = _chat_fit(fabric, capsule, {**route, 'context_tokens':display.get('context_tokens', route.get('context_tokens'))})
        if fit.get('chat_window_message'):
            raise ValueError(fit['chat_window_message'])
    result = fabric.agent_graph.select_capsule_model_route(capsule_id,model_route_ref,
        expected_graph_revision=expected_graph_revision, expected_capsule_revision=expected_capsule_revision,
        observed_at_ns=observed_at_ns, command_id=command_id, _before_publish=check)
    cli_pool = getattr(fabric.model_route_execution_resolver, "cli_routes", None)
    if hasattr(cli_pool, "sync_selections"):
        cli_pool.sync_selections()
    current = next(c for c in result.snapshot.capsules if c.capsule_id == capsule_id)
    return {'schema_version':1,'capsule_id':capsule_id,'requested_route_ref':model_route_ref,
        'selected_route_ref':current.model_route_ref, 'graph_revision':result.snapshot.revision,
        'capsule_revision':current.revision, 'applies_to':'future_requests',
        'restart_required':False,'model_load_started':False}


def leads_agent(fabric, caller, capsule_id):
    """True when this agent sits below the caller in the graph."""
    capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    cursor, seen = capsules.get(capsule_id), set()
    while cursor is not None and cursor.parent_capsule_id is not None and cursor.capsule_id not in seen:
        seen.add(cursor.capsule_id)
        if cursor.parent_capsule_id == caller:
            return True
        cursor = capsules.get(cursor.parent_capsule_id)
    return False


def _route(fabric, route_ref):
    resolver = fabric.model_route_execution_resolver
    routes = [] if resolver is None else resolver.configured_model_routes()
    return next((row for row in routes if row['route_ref'] == route_ref), None)


def _costs_nothing(route):
    """A hosted route must be declared free. The label is optional, so no label may mean a bill."""
    return not route['route_ref'].startswith('endpoint:') or route.get('usage_policy') in ('free_tier', 'trial')


def may_move_team_member(fabric, caller, capsule_id, route_ref):
    """A lead may move its agent to a route that keeps the agent's work as close to the host as it is now."""
    target = _route(fabric, route_ref)
    if target is None or not leads_agent(fabric, caller, capsule_id):
        return False
    capsule = fabric._retained_capsule(capsule_id)
    role = 'reviewer' if capsule.capsule_kind == 'reviewer' else 'worker'
    current_ref = capsule.model_route_ref or 'model-route:' + role
    current = _route(fabric, current_ref)
    if current is None:
        alias = getattr(fabric.model_route_execution_resolver, 'selection_alias', None)
        aliased = alias(current_ref) if callable(alias) else None
        if aliased:
            current = _route(fabric, aliased)
    return current is not None and (current.get('privacy') != 'local_only' or target.get('privacy') == 'local_only')


def permits_task_selection(fabric, context, payload, origin):
    """New finite grants may change their caller's future selection, or a team member's to a route that costs nothing."""
    fields={'action','capsule_id','model_route_ref','expected_graph_revision',
            'expected_capsule_revision','observed_at_ns','command_id'}
    if set(payload) != fields or payload['action'] != 'model_select':
        return False
    # The ordinary handler still validates route availability/roles and exact
    # revisions, and performs only this graph update (no load/unload/budget).
    from .workflow_delivery_origin import permits_own_capsule_management
    if permits_own_capsule_management(fabric, context, payload['capsule_id'], origin):
        return True
    caller = context.principal.principal_id.removeprefix('capsule/')
    if caller != origin['capsule_id'] and not leads_agent(fabric, origin['capsule_id'], caller):
        return False
    return (may_move_team_member(fabric, caller, payload['capsule_id'], payload['model_route_ref'])
            and _costs_nothing(_route(fabric, payload['model_route_ref'])))
