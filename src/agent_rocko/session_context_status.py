"""Content-free session health from existing indexed receipts, not log scans."""
from types import SimpleNamespace

from .harness_event_store import session_stream_id, operation_stream_id
from .model_context_budget import context_budget_metadata
from .model_request_context import prompt_calibration_metadata
from .model_route_switching import PROMPT_CALIBRATION_FIELDS, read_pin, selection_status


def _count(value):
    return value if type(value) is int and value >= 0 else None


def session_context_status(fabric, capsule):
    selection = selection_status(fabric, capsule.capsule_id)
    default_role = 'reviewer' if capsule.capsule_kind == 'reviewer' else 'worker'
    ref = capsule.model_route_ref or 'model-route:' + default_role
    selected = next((row for row in selection['routes'] if row['route_ref'] == ref), None)
    if selected is None:
        executor = getattr(getattr(getattr(fabric, "harness", None), "runtime", None), default_role, None)
        selected = {'model': None if executor is None else executor.route.model}
        budget = context_budget_metadata(executor, source='harness_setting')
        budget.update(prompt_calibration_metadata(getattr(executor, 'route', None),
                                                  getattr(executor, 'limits_scope', None)))
    else:
        budget = context_budget_metadata(SimpleNamespace(context_tokens=selected.get('context_tokens')),
            source=selected.get('context_budget_source', 'connection_setting'))
        if selected.get("chat_window_tokens") is not None:
            budget["effective_tokens"] = selected["chat_window_tokens"]
        budget.update({key: selected[key] for key in PROMPT_CALIBRATION_FIELDS if key in selected})
    from .chat_history_budget import saved_history_budget, saved_earlier_tool_results
    budget["chat_earlier_tool_results"] = saved_earlier_tool_results()
    budget["chat_history_budget"] = saved_history_budget()
    stream = session_stream_id(capsule.session)

    def latest(kind):
        rows = fabric.event_store.read_stream_events_by_type(stream, kind, newest=True, limit=1)
        return rows[-1] if rows else None

    routing = latest('model.execution.routing-bound')
    completed = latest('model.execution.completed')
    checkpoint = latest('context.checkpoint.committed')
    accepted = latest('chat.user.message')
    context = {} if routing is None else routing.payload.get('context_receipt', {})
    result = {} if completed is None else completed.payload.get('result', {})
    usage = result.get('usage') or {}
    prompt, cached = _count(usage.get('prompt_tokens')), None
    observation = latest('model.usage.observed')
    if completed is not None:
        if observation is None or observation.correlation_id != completed.correlation_id:
            operation = fabric._model_dispatch_id('chat-tools', capsule.capsule_id, completed.correlation_id)
            rows = fabric.event_store.read_stream_events_by_type(
                operation_stream_id(capsule.session, operation), 'model.usage.observed', newest=True, limit=1)
            observation = rows[-1] if rows else None
        if observation is not None and observation.payload.get('prompt_tokens') == prompt:
            cached = _count(observation.payload.get('cached_prompt_tokens'))
    if prompt is None or cached is None or cached > prompt:
        cached = None
    active = []
    for request in selection['existing_requests']:
        pin = read_pin(fabric, capsule, request['request_id'])
        active.append({**request, 'context_tokens': None if pin is None else pin['executor'].get('context_tokens')})
    budget_at_dispatch = None if routing is None else routing.payload.get('context_budget')
    if routing is not None:
        budget_at_dispatch = {"chat_earlier_tool_results": "off", "tool_references": 0,
                              **(budget_at_dispatch or {})}
        budget_at_dispatch.pop("tool_reference_artifact", None)
    return {
        'schema_version': 1, 'history_authority': 'AR', 'native_conversation_resume': False,
        'next_request': {'route_ref': ref, 'model': selected.get('model'),
                         'reasoning_effort': selected.get('reasoning_effort'), 'context': budget},
        'active_requests': active,
        'last_chat_projection': None if routing is None else {
            'request_id': routing.correlation_id, 'at_ns': str(routing.occurred_at_ns),
            'history_bytes': _count(context.get('projected_bytes')),
            'routed_messages': _count(routing.payload.get('routing_receipt', {}).get('message_count')),
            # Source251: receipts list at most 256 ids each; the counts are the full numbers.
            'selected_events': context.get('selected_event_count', len(context.get('selected_event_ids', []))),
            'omitted_events': (context.get('loss_receipt') or {}).get(
                'omitted_count', len((context.get('loss_receipt') or {}).get('omitted_event_ids', []))),
            'output_reserve_tokens': _count(routing.payload.get('max_output_tokens')),
            'context_budget': budget_at_dispatch},
        'last_chat_result': None if completed is None else {
            'request_id': completed.correlation_id, 'at_ns': str(completed.occurred_at_ns),
            'model': result.get('observed_model') or result.get('requested_model'),
            'prompt_tokens': prompt, 'completion_tokens': _count(usage.get('completion_tokens')),
            'cached_prompt_tokens': cached,
            'cache_fraction': None if cached is None or not prompt else cached / prompt,
            'latency_ms': result.get('latency_ms'),
        },
        'last_checkpoint': None if checkpoint is None else {
            'at_ns': str(checkpoint.occurred_at_ns), 'checkpoint_id': checkpoint.payload.get('checkpoint_id')},
        'recall_captured': bool(accepted is not None and accepted.payload.get('memory_context')),
        'measurements_scope': 'last_chat_call; workflow task results remain in Execution history',
        'full_archive_in_prompt': False,
    }
