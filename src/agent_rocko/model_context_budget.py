"""Shared context bounds and provenance; configuration is not model discovery."""
from __future__ import annotations

from typing import NamedTuple

from .model_request_context import (
    HTTP_CONTEXT_OVERHEAD_TOKENS, HTTP_STREAM_ALLOWANCE_BYTES, bytes_for, learned_window, route_bytes_per_token,
)


def qualified_local_counter(executor):
    """Only host-qualified local counters may replace the conservative estimate."""
    return (getattr(getattr(executor, 'route', None), 'privacy', None) == 'local_only'
            and context_limit(executor) is not None
            and getattr(executor, 'supports_prompt_token_count', False) is True
            and callable(getattr(executor, 'measure_prompt_tokens', None)))


class ContextCountReplayError(ValueError):
    """Recorded preparation cannot be reconstructed without changing its inputs."""


class CountedRequestBudget:
    """One turn's bounded memo of exact request counts, not an execution owner.

    Counts are keyed by the complete encoded request. The model adapter still
    owns identity checks and final admission. No discovery, load or inference
    occurs here, and unavailable counting retains the original byte estimate.
    """
    def __init__(self, executor, cancellation=None, *, replay_counts=None, replay_overflow=False, limits=None,
                 wire_allowance=HTTP_STREAM_ALLOWANCE_BYTES):
        self.executor = executor
        self.route = executor.route
        # Source273: one snapshot for the turn. limit is what packing fills (fits); ceiling is what the route accepts
        # (admits). A report arriving mid-turn changes neither and applies from the next turn.
        self.limits = context_limits(executor) if limits is None else limits
        self._wire_allowance = wire_allowance
        self.limit, self.ceiling, self._configured = self.limits.limit, self.limits.ceiling, self.limits.configured
        if self.limit is None:
            raise ValueError('A counted request budget requires a known context limit')
        self.cancellation = cancellation
        self._counts = {}
        self.live_counter_call_count = 0
        self._counter_unavailable = False
        self._counter_identity = getattr(executor, 'prompt_counter_identity', None)
        self._count_tape = []
        self._replay_counts = replay_counts
        if type(replay_overflow) is not bool or replay_counts is None and replay_overflow:
            raise ContextCountReplayError('Recorded context overflow flag is invalid')
        self._overflow = replay_overflow
        self._recorded_by_hash = {}
        if replay_counts is not None:
            if (type(replay_counts) is not list or len(replay_counts) > 256
                    or (replay_overflow and len(replay_counts) != 256)
                    or any(type(row) is not list or len(row) != 2
                        or type(row[0]) is not str or len(row[0]) != 64
                        or any(c not in '0123456789abcdef' for c in row[0])
                        or row[1] is not None and (type(row[1]) is not int or not 0 <= row[1] <= 2_097_152)
                        for row in replay_counts)):
                raise ContextCountReplayError('Recorded context counts are invalid')
            for key,count in replay_counts:
                if key in self._recorded_by_hash and self._recorded_by_hash[key] != count:
                    raise ContextCountReplayError('Recorded context counts disagree for the same request')
                self._recorded_by_hash[key] = count

    @property
    def recorded_counts(self):
        # Saved projection/reply decisions can skip probes on replay. Preserve
        # their original complete tape; only a new candidate is a divergence.
        return [list(row) for row in (self._replay_counts if self._replay_counts is not None else self._count_tape)]

    @property
    def recorded_overflow(self):
        return self._overflow

    @property
    def replaying(self):
        return self._replay_counts is not None

    def count(self, request):
        import hashlib
        from .model_provider import ModelExecutionCancelled, ModelProviderError
        from .model_request_context import encode_http_model_request
        if self.cancellation is not None and self.cancellation.is_set():
            raise ModelExecutionCancelled()
        if self._configuration_changed():
            raise ModelProviderError('model_configuration_changed', 'Context counter route changed during preparation')
        if getattr(self.executor, 'prompt_counter_identity', None) != self._counter_identity:
            raise ModelProviderError('model_configuration_changed', 'Context counter model changed during preparation')
        key = hashlib.sha256(encode_http_model_request(self.route, request)).hexdigest()
        if self._replay_counts is not None:
            if key not in self._recorded_by_hash:
                if self._overflow:
                    return None
                raise ContextCountReplayError('Prepared turn inputs differ from the recorded counts; cancel and resend')
            count = self._recorded_by_hash[key]
        else:
            if key in self._recorded_by_hash:
                # An unavailable optional counter must not erase a measurement
                # already made for this exact candidate in the same turn.
                return self._recorded_by_hash[key]
            if len(self._count_tape) >= 256:
                self._overflow = True
                return None
            else:
                count = self._live_count(request)
                self._count_tape.append([key, count])
                self._recorded_by_hash[key] = count
        return count

    def _live_count(self, request):
        import hashlib
        from .model_provider import ModelProviderError, ModelExecutionCancelled, MAX_MODEL_REQUEST_BYTES
        from .model_request_context import encode_http_model_request
        if self.cancellation is not None and self.cancellation.is_set():
            raise ModelExecutionCancelled()
        if self._configuration_changed():
            raise ModelProviderError('model_configuration_changed', 'Context counter route changed during preparation')
        if getattr(self.executor, 'prompt_counter_identity', None) != self._counter_identity:
            raise ModelProviderError('model_configuration_changed', 'Context counter model changed during preparation')
        if not qualified_local_counter(self.executor):
            return None
        if self._counter_unavailable:
            return None
        if any(message.image_artifact_ids for message in request.messages):
            return None
        raw = encode_http_model_request(self.route, request)
        if len(raw) > MAX_MODEL_REQUEST_BYTES:
            return None
        key = hashlib.sha256(raw).digest()
        if key not in self._counts:
            self.live_counter_call_count += 1
            count = self.executor.measure_prompt_tokens(request, cancellation=self.cancellation, timeout_seconds=5)
            if getattr(self.executor, 'prompt_counter_identity', None) != self._counter_identity:
                raise ModelProviderError('model_configuration_changed', 'Context counter model changed during measurement')
            if count is not None and (type(count) is not int or not 0 <= count <= 2_097_152):
                raise ModelProviderError('invalid_token_count', 'Provider prompt count is invalid')
            # Different packing candidates must not each spend another timeout
            # on the same unavailable optional tokenizer during this turn.
            if count is None:
                self._counter_unavailable = True
            if len(self._counts) >= 64:
                self._counts.pop(next(iter(self._counts)))
            self._counts[key] = count
        return self._counts[key]

    def fits(self, request):
        """Whether a packing candidate stays within the working target."""
        return self._within(request, self.limit)

    def admits(self, request):
        """Source273: whether the route accepts this request at all (its ceiling). Fit and overflow checks only."""
        return self._within(request, self.ceiling)

    def _within(self, request, limit):
        from .model_provider import MAX_MODEL_REQUEST_BYTES
        from .model_request_context import estimate_http_context_tokens, packing_http_body
        raw = packing_http_body(self.route, request, wire_allowance=self._wire_allowance)
        if len(raw) > MAX_MODEL_REQUEST_BYTES:
            return False
        count = self.count(request)
        if count is None:
            return estimate_http_context_tokens(raw, request.max_output_tokens,
                                                bytes_per_token=self.limits.bytes_per_token) <= limit
        from .model_request_context import counted_overhead_tokens
        return count + request.max_output_tokens + counted_overhead_tokens(limit) <= limit

    def _configuration_changed(self):
        """Source273: another route, or a configured limit or ceiling narrower than this turn froze. A limit that only
        grows (a changed report forgetting a refusal, a larger typed value, a first report above the typed size)
        leaves the frozen, smaller numbers safe; a smaller typed value, a new refusal or a narrower report stops it."""
        live = context_limits(self.executor)
        return (self.executor.route != self.route or _narrowed(self._configured, live.configured)
                or _narrowed(self.ceiling, live.ceiling))


def context_limit(executor):
    """Respect a configured cap and an independently supplied model maximum.

    A maximum is optional host metadata, never guessed from a model name. Local
    adapters already expose their loaded per-request/sequence limit as the cap.
    """
    return context_limits(executor)[0]


class ContextLimits(NamedTuple):
    """Source273: see context_limits."""
    limit: int | None
    ceiling: int | None
    configured: int | None
    reported: bool
    bytes_per_token: float


def context_limits(executor):
    """Source273: take one snapshot of the limits and the route's bytes-per-token estimate.

    - working target (context_limit): what packing fills: min(typed, reported, learned).
    - ceiling (context_ceiling): what the route accepts: the reported maximum lowered by a learned window; without a
      report the typed value is still the ceiling, as before. Fit and overflow checks only. Never below the target.
    - configured (configured_limit): min(typed, learned), without the report. The route pin keeps it (pins written
      before Source273 never had a maximum, so they hold exactly this).

    Not one atomic read. The learned window is read before the report, and a changed report is stored before it
    forgets its login's learned window (claude_sdk_provider). A report landing between the two reads can therefore
    pair the old learned window with the new report, which is never wider than the new state, but never a forgotten
    window with the old report, which could be wider than both."""
    # B2 (Source154): a hosted refusal named a smaller window than the route's settings. Source273: per login, and
    # read before the report (see above).
    route = getattr(executor, 'route', None)
    scope = getattr(executor, 'limits_scope', None)
    learned = learned_window(route, scope)
    bytes_per_token = route_bytes_per_token(route, scope)
    cap = getattr(executor, 'context_tokens', None)
    maximum = getattr(executor, 'model_context_tokens', None)
    cap = cap if type(cap) is int and cap >= 512 else None
    maximum = maximum if type(maximum) is int and maximum >= 512 else None
    limits = [value for value in (cap, maximum, learned) if value is not None]
    limit = min(limits) if limits else None
    configured = [value for value in (cap, learned) if value is not None]
    configured = min(configured) if configured else None
    if maximum is None:
        return ContextLimits(limit, limit, configured, False, bytes_per_token)
    ceiling = maximum if learned is None else min(maximum, learned)
    if ceiling < limit:  # Never, by construction: a later edit that breaks it fails here, not in a model call.
        raise AssertionError('a route ceiling below its working target')
    return ContextLimits(limit, ceiling, configured, True, bytes_per_token)


def configured_limit(executor):
    """Source273: the typed cap and any refusal-learned window, without a reported maximum (see context_limits)."""
    return context_limits(executor)[2]


def context_ceiling(executor):
    """Source273: the largest request this route accepts (see context_limits). Fit and overflow checks only."""
    return context_limits(executor)[1]


def _narrowed(before, after):
    """Source273: whether a configured limit shrank. A frozen turn budget stays safe when the limit only grows (a
    changed report forgetting a refusal, a larger typed value): it keeps the smaller numbers it froze. A smaller typed
    value or a new refusal must stop the turn, as before."""
    return after is not None and (before is None or after < before)


def history_room_bytes(executor, *, output_tokens, instruction_bytes, tool_bytes, limits=None):
    limits = context_limits(executor) if limits is None else limits
    if limits.limit is None:
        return None
    room_tokens = limits.limit - output_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS
    return bytes_for(room_tokens, limits.bytes_per_token) - instruction_bytes - tool_bytes


def context_budget_metadata(executor, *, source=None, limits=None):
    """Small non-secret explanation. Unknown maxima stay unknown."""
    cap = getattr(executor, 'context_tokens', None)
    maximum = getattr(executor, 'model_context_tokens', None)
    return {
        'configured_tokens': cap if type(cap) is int and cap >= 512 else None,
        'model_maximum_tokens': maximum if type(maximum) is int and maximum >= 512 else None,
        'effective_tokens': context_limit(executor) if limits is None else limits.limit,
        'source': source or getattr(executor, 'context_budget_source', 'connection_setting'),
        # This is the selection policy, not a claim that a particular request was counted.
        'input_count_basis': 'local_counter_when_eligible_else_byte_estimate',
        'framing_reserve_tokens': HTTP_CONTEXT_OVERHEAD_TOKENS,
    }


def usage_observation(result):
    """Optional cache measurement; never change the core saved-result schema."""
    cached = getattr(result, 'cached_prompt_tokens', None)
    usage = result.usage
    if type(cached) is not int or usage is None or not 0 <= cached <= usage.prompt_tokens:
        return None
    return {'schema_version': 1, 'scope': 'one_model_call', 'request_id': result.request_id,
            'provider_id': result.provider_id, 'model': result.observed_model or result.requested_model,
            'prompt_tokens': usage.prompt_tokens, 'cached_prompt_tokens': cached,
            'completion_tokens': usage.completion_tokens, 'total_tokens': usage.total_tokens}
