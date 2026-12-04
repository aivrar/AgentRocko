"""Read actual model authors from immutable admission and completion evidence."""

from .harness_event_store import operation_stream_id, session_stream_id
from .model_provider import ModelRoute


_ROUTE_FIELDS = ('provider_id', 'endpoint_origin', 'requested_model', 'privacy')
_REFERENCE_FIELDS = ('stream_id', 'event_id', 'event_hash')


def _require(condition, prefix, reason):
    if not condition:
        raise ValueError(prefix + reason)


def _route(binding, result, *, routing_phase, prefix, model_key=None):
    route = binding.get('route') if isinstance(binding, dict) else None
    _require(isinstance(binding, dict) and binding.get('phase') == routing_phase
             and isinstance(route, dict) and set(route) == set(_ROUTE_FIELDS)
             and all(type(route[key]) is str and route[key] for key in _ROUTE_FIELDS)
             and isinstance(result, dict)
             and all(result.get(key) == route[key] for key in _ROUTE_FIELDS),
             prefix, 'model_receipt_differs')
    try:
        return ModelRoute(*(route[key] for key in _ROUTE_FIELDS), model_key=model_key)
    except (TypeError, ValueError) as exc:
        raise ValueError(prefix + 'model_receipt_invalid') from exc


def _read_operation_stream(fabric, stream_id, stream_cache):
    """One verified read of an operation stream. A caller's stream_cache (a fresh dict for one pass over outputs
    saved before the pass) keeps each stream to one read; a failed read is not kept, so it is read again."""
    if stream_cache is None:
        return fabric.event_store.read_stream(stream_id)
    events = stream_cache.get(stream_id)
    if events is None:
        events = stream_cache[stream_id] = tuple(fabric.event_store.read_stream(stream_id))
    return events


def _recursive_record(fabric, capsule, *, operation_id, workload_id, attempt,
                      role, routing_phase, prefix, expected_result_sha256=None, stream_cache=None):
    events = _read_operation_stream(fabric, operation_stream_id(capsule.session, operation_id), stream_cache)
    accepted, completed = [], []
    for event in events:
        payload = event.payload
        if (payload.get('workload_id') != workload_id
                or payload.get('attempt') != attempt):
            continue
        if event.event_type == 'recursive.model.accepted':
            accepted.append(payload)
        elif event.event_type == 'recursive.model.completed':
            completed.append(event)
    if not completed:
        return None
    _require(len(accepted) == len(completed) == 1,
             prefix, 'model_receipt_missing_or_ambiguous')
    admission, completion = accepted[0], completed[0]
    result = completion.payload.get('result')
    _require(type(admission.get('attempt')) is int and admission['attempt'] > 0
             and type(completion.payload.get('attempt')) is int
             and admission.get('role') == role
             and admission.get('routing_phase') == routing_phase
             and (expected_result_sha256 is None or isinstance(result, dict)
                  and result.get('response_sha256') == expected_result_sha256),
             prefix, 'model_receipt_differs')
    route = _route(admission.get('routing_receipt'), result,
                   routing_phase=routing_phase, prefix=prefix,
                   model_key=admission.get('model_key'))
    return route, result, completion


def recorded_attempt_route(fabric, capsule, *, operation_id, workload_id, attempt,
                           role, routing_phase):
    """Return the saved author of a completed recursive attempt, if one exists."""
    record = _recursive_record(fabric, capsule, operation_id=operation_id,
                               workload_id=workload_id, attempt=attempt, role=role,
                               routing_phase=routing_phase, prefix='recorded_attempt_')
    return None if record is None else record[0]


def _reference(event):
    return {key: getattr(event, key) for key in _REFERENCE_FIELDS}


def _nested_record(fabric, capsule, receipt, *, prefix):
    nested = receipt.get('nested_return')
    reference = nested.get('continuation_completed') if isinstance(nested, dict) else None
    stream = session_stream_id(capsule.session)
    _require(isinstance(reference, dict) and set(reference) == set(_REFERENCE_FIELDS)
             and all(type(reference[key]) is str and reference[key] for key in _REFERENCE_FIELDS)
             and reference['stream_id'] == stream,
             prefix, 'continuation_reference_invalid')
    completion = fabric.event_store.read_event(stream, reference['event_id'])
    _require(completion is not None and _reference(completion) == reference
             and completion.event_type == 'model.execution.completed',
             prefix, 'continuation_reference_differs')
    result = completion.payload.get('result')
    _require(isinstance(result, dict)
             and result.get('response_sha256') == receipt['model_result_sha256']
             and type(result.get('request_id')) is str and result['request_id']
             and completion.correlation_id == result['request_id'],
             prefix, 'model_receipt_differs')
    events = fabric.event_store.read_correlation(stream, result['request_id'])
    started = [event for event in events if event.event_type == 'model.execution.started']
    routed = [event for event in events if event.event_type == 'model.execution.routing-bound']
    completed = [event for event in events if event.event_type == 'model.execution.completed']
    _require(len(started) == len(routed) == len(completed) == 1
             and _reference(completed[0]) == reference,
             prefix, 'model_receipt_missing_or_ambiguous')
    admission = started[0].payload
    binding = admission.get('routing_binding')
    routing_receipt = routed[0].payload.get('routing_receipt')
    route = _route(binding, result, routing_phase=receipt['routing_phase'],
                   prefix=prefix, model_key=admission.get('model_key'))
    _require(isinstance(routing_receipt, dict)
             and routing_receipt.get('phase') == receipt['routing_phase']
             and routing_receipt.get('route') == binding['route']
             and all(admission.get(key) == binding['route'][key] for key in _ROUTE_FIELDS)
             and started[0].sequence < routed[0].sequence < completion.sequence,
             prefix, 'model_receipt_differs')
    return route, result, completion


def _output_record(fabric, receipt, *, observed_outputs=None, stream_cache=None):
    prefix = 'recorded_output_'
    fields = ('operation_id', 'workload_id', 'capsule_id', 'role', 'routing_phase',
              'attempt', 'model_result_sha256')
    _require(isinstance(receipt, dict) and all(key in receipt for key in fields)
             and all(type(receipt[key]) is str and receipt[key]
                     for key in fields if key != 'attempt')
             and type(receipt.get('attempt')) is int and receipt['attempt'] > 0,
             prefix, 'receipt_invalid')
    if observed_outputs is None:
        observed_outputs = fabric.operation(receipt['operation_id'])['outputs']
    recorded = observed_outputs.get(receipt['workload_id'])
    _require(recorded == receipt, prefix, 'receipt_differs')
    capsules = {c.capsule_id: c for c in fabric.agent_graph.snapshot().capsules}
    capsule = capsules.get(receipt['capsule_id'])
    _require(capsule is not None, prefix, 'capsule_missing')
    if 'nested_return' in receipt:
        return _nested_record(fabric, capsule, receipt, prefix=prefix)
    record = _recursive_record(fabric, capsule, operation_id=receipt['operation_id'],
                               workload_id=receipt['workload_id'], attempt=receipt['attempt'],
                               role=receipt['role'], routing_phase=receipt['routing_phase'],
                               prefix=prefix, expected_result_sha256=receipt['model_result_sha256'],
                               stream_cache=stream_cache)
    _require(record is not None, prefix, 'model_receipt_missing_or_ambiguous')
    return record


def recorded_output_route(fabric, receipt):
    """Identify a canonical output's actual author without resolving live routes."""
    return _output_record(fabric, receipt)[0]


def recorded_output_model_identity(fabric, receipt, *, observed_outputs, stream_cache=None):
    """Project a verified output's model facts after the caller checks content access.

    Reuse the caller's verified output observation rather than replaying its
    operation journal. Missing legacy evidence stays unknown, never inferred
    from the capsule's current route. No prompts or model response bodies escape.
    stream_cache: optional dict local to one pass over outputs (see _read_operation_stream).
    """
    try:
        route, result, completion = _output_record(
            fabric, receipt, observed_outputs=observed_outputs, stream_cache=stream_cache,
        )
        observed = result.get('observed_model')
        _require(observed is None or type(observed) is str and 0 < len(observed) <= 512,
                 'recorded_output_', 'observed_model_invalid')
        # A provider that names no answering model (Codex's SDK stream) leaves
        # observed_model empty. model then names the requested one, and
        # model_basis says which it is; observed_model is never filled in.
        requested = route.model if (type(route.model) is str
                                    and route.model not in ('', 'configured-default')) else None
        return {
            'status': 'recorded', 'provider_id': route.provider_id,
            'requested_model': route.model, 'observed_model': observed,
            'model': observed or requested,
            'model_basis': 'observed' if observed else ('requested' if requested else None),
            'model_key': route.model_key,
            'source': _reference(completion),
            'model_result_sha256': receipt['model_result_sha256'],
        }
    except (KeyError, ValueError):
        return {'status': 'unavailable', 'reason': 'saved_model_evidence_unavailable'}
