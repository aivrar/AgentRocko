"""Prospective, receipt-based guard against repeated permanent refusals."""
import json
from collections import Counter

from .operation_debug_log import activity_detail

_DISCOVERY = frozenset({'tool.catalog_page', 'tool.schema', 'context.read_tool_result'})
_PERMANENT = frozenset({'authorization', 'invalid_request', 'not_found'})


def service_failure_detail(error):
    """Retain safe typed service facts without changing the receipt contract."""
    from .application_services import ApplicationServiceError
    from .typed_failure_facts import MAX_FAILURE_DETAIL_BYTES, _dumps, _wrapped, with_typed_facts
    detail = activity_detail(error)
    if not isinstance(error, ApplicationServiceError):
        return with_typed_facts(detail, error)  # Source243: a pre-execution refusal's next step, if it names one.
    service_facts = {
        "service_code": error.code,
        "service_status": error.status,
        "failure_class": {400: 'invalid_request', 403: 'authorization', 404: 'not_found',
            409: 'conflict', 422: 'invalid_request', 503: 'unavailable'}.get(error.status, 'other'),
    }
    try:
        value = json.loads(detail)
    except (TypeError, ValueError):
        value = None
    if isinstance(value, dict):
        enriched = _dumps({**value, **service_facts})
        if len(enriched.encode("utf-8")) <= MAX_FAILURE_DETAIL_BYTES:
            return with_typed_facts(enriched, error)
        return with_typed_facts(_wrapped(detail, value, service_facts), error)
    return with_typed_facts(_wrapped(detail, {}, service_facts), error)


FINAL_REPORT_NS = 180 * 1_000_000_000


def time_is_nearly_up(cancellation, receipts):
    """From saved times only, so a replay reaches the same answer. The last call needs time to finish."""
    left = cancellation.deadline_ns - max(receipt.completed_at_ns for receipt in receipts)
    return left < min(FINAL_REPORT_NS, (cancellation.deadline_ns - cancellation.feedback_started_ns) // 5)


class FailureProgress:
    """No wall-clock guesses, text matching, permission changes or extra retries."""
    def __init__(self):
        self.turns = self.refused_turns = 0
        self.classes = Counter()
        self.out_of_time = False

    def observe(self, receipts, failures, tool_ids):
        if any(r.status == 'succeeded' and tool_ids[r.invocation_sha256] not in _DISCOVERY for r in receipts):
            self.turns = self.refused_turns = 0
            self.classes.clear()
            return
        self.turns += 1
        refused = False
        for receipt in receipts:
            if receipt.status != 'failed':
                continue
            try:
                detail = json.loads(failures.get(receipt.invocation_sha256, ''))
            except (ValueError, TypeError):
                continue
            if not isinstance(detail, dict):
                continue
            kind = detail.get('failure_class')
            if kind in _PERMANENT:
                self.classes[kind] += 1
                refused = True
        self.refused_turns += int(refused)

    def projected(self, receipts, failures, tool_ids):
        projected = FailureProgress()
        projected.turns, projected.refused_turns = self.turns, self.refused_turns
        projected.classes = self.classes.copy()
        projected.out_of_time = self.out_of_time
        projected.observe(receipts, failures, tool_ids)
        return projected

    def host_note(self, note):
        guidance = self.guidance()
        if not guidance:
            return note
        from .model_provider import ModelMessage
        return ModelMessage(note.role if note else "system",
            (note.content + "\n" if note else "") + guidance)

    @property
    def warn(self):
        return self.turns >= 2 and sum(self.classes.values()) >= 3

    @property
    def stop(self):
        return self.out_of_time or (self.turns >= 3 and self.refused_turns >= 2 and sum(self.classes.values()) >= 3)

    def snapshot(self):
        return {'nonproductive_turns': self.turns, 'refused_turns': self.refused_turns,
                'permanent_refusals': dict(sorted(self.classes.items())),
                **({'out_of_time': True} if self.out_of_time else {})}

    def guidance(self):
        if self.out_of_time:
            return ('Host time check: this request is nearly out of time, so tool attempts have ended. Tell the user what '
                'is finished, what is not, what stopped it, and what to do next. Do not claim unfinished work completed.')
        if not self.warn:
            return ''
        status = 'Host progress check: ' + json.dumps(self.snapshot(), sort_keys=True) + '. '
        if self.stop:
            return status + ('Tool attempts have ended for this request after repeated permanent refusals. '
                'Return a concise blocked-work report using saved results. Do not claim unfinished work completed.')
        return status + ('No non-discovery call succeeded in these turns. Do not repeat refused actions '
            'with the same identity. Use an already authorized alternative or report the exact blocker. '
            'Retries do not expand permissions.')
