"""ctx1: a context refusal wrapped by AR's local-window words records the inner refusal's closed reason."""
import ast
import json
from pathlib import Path

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_harness_runtime import _LOCAL_WINDOW_REFUSAL, _context_failure_reason
from agent_rocko.model_provider import ModelProviderError
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric

ROOT = Path(__file__).resolve().parents[2] / 'src' / 'agent_rocko'
# The two wrap texts as mediated_model_tools.py raises them (ctxfit2 at the send, ctxfit1 before the first call).
AFTER = (" After 2 turns: this model's window is 8192 tokens per sequence; the request as sent needs about 9000, of "
         "which 2048 are its reply reserve. Use a route with a larger window or fewer sequences, or split the task.")
BEFORE = (" Before the first model call: this model's window is 8192 tokens per sequence; this step needs about 9000. "
          "Use a route with a larger window or fewer sequences.")


def test_every_wrapping_refusal_is_raised_from_the_refusal_it_wraps():
    """The reason is read from the wrapped refusal itself (its __cause__), so each refusal whose text starts with
    another error's text must be raised `from` that error."""
    def _is_wrapping_call(expr):
        return (isinstance(expr, ast.Call)
                and isinstance(expr.func, ast.Name) and expr.func.id == 'ModelProviderError'
                and len(expr.args) >= 2 and isinstance(expr.args[0], ast.Constant)
                and expr.args[0].value == 'context_budget_exhausted'
                and isinstance(expr.args[1], ast.JoinedStr))

    wrappers = 0
    seen = set()
    for name in ('mediated_model_tools', 'model_harness_runtime', 'model_provider', 'mediated_context_rollover'):
        tree = ast.parse((ROOT / (name + '.py')).read_bytes())
        for scope in ast.walk(tree):
            if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            assigned = {}
            for node in ast.walk(scope):
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    if _is_wrapping_call(node.value):
                        assigned.setdefault(node.targets[0].id, []).append(node.value)
            for node in ast.walk(scope):
                if not isinstance(node, ast.Raise) or (name, node.lineno) in seen:
                    continue
                calls = [node.exc] if _is_wrapping_call(node.exc) else (
                    assigned.get(node.exc.id, []) if isinstance(node.exc, ast.Name) else []
                )
                if not calls:
                    continue
                seen.add((name, node.lineno))
                for call in calls:
                    first = call.args[1].values[0]
                    if isinstance(first, ast.FormattedValue) and isinstance(first.value, ast.Name):
                        wrappers += 1
                        assert isinstance(node.cause, ast.Name) and node.cause.id == first.value.id, f'{name}:{node.lineno}'
                        # Its own sentence, numbers as digits, is the one the runtime recognises (_LOCAL_WINDOW_REFUSAL).
                        text = 'inner words' + ''.join(part.value if isinstance(part, ast.Constant) else '8192'
                                                       for part in call.args[1].values[1:])
                        assert _LOCAL_WINDOW_REFUSAL.search(text), f'{name}:{node.lineno}'
    assert wrappers == 3


@pytest.mark.parametrize('inner,reason', [
    ("Request, tool schemas and answer reserve exceed this route's estimated context budget", 'estimated_request_capacity'),
    ('required context overhead exhausts this route', 'required_overhead_capacity'),
    ('required instructions, exact tool calls and receipts exceed context capacity', 'required_exchange_capacity'),
    ('This route cannot fit required instructions, tools and answer reserve; choose a larger loaded context or a '
     'narrower role. Budget: context=8192 tokens', 'required_route_capacity'),
    ('PRIVATE engine words about its own window', 'local_window_capacity'),
], ids=['estimated', 'overhead', 'exchange', 'route-with-budget', 'unknown-inner'])
@pytest.mark.parametrize('wrap', [AFTER, BEFORE], ids=['after', 'before'])
def test_a_wrapped_refusal_records_the_inner_reason(tmp_path, inner, reason, wrap):
    class Failing(_ToolExecutor):
        def execute(self, request, **options):
            error = ModelProviderError('context_budget_exhausted', inner)
            raise ModelProviderError('context_budget_exhausted', f'{error}{wrap}') from error
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, Failing(()))
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='wrapped-reason', prompt='Check existing media.')
    capsule = fabric._chat_capsule('rocko')
    events = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'wrapped-reason')
    failure = next(event for event in events if event.event_type == 'model.execution.failed')
    assert failure.payload['context_failure_reason'] == reason
    assert 'PRIVATE' not in json.dumps(dict(failure.payload))
    assert broker.snapshot()['active_count'] == 0


def _failed_chat(tmp_path, error):
    class Failing(_ToolExecutor):
        def execute(self, request, **options):
            raise error()
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, Failing(()))
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='walk-reason', prompt='Check existing media.')
    capsule = fabric._chat_capsule('rocko')
    events = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'walk-reason')
    assert broker.snapshot()['active_count'] == 0
    return events


@pytest.mark.parametrize('chained', [True, False], ids=['from-known', 'no-from'])
def test_the_reason_follows_the_cause_not_the_outer_words(tmp_path, chained):
    """The outer text does not start with the inner one: only the explicit cause can give the inner reason."""
    def error():
        inner = ModelProviderError('context_budget_exhausted', 'required context overhead exhausts this route')
        outer = ModelProviderError('context_budget_exhausted', 'PRIVATE the step stopped here')
        if chained:
            outer.__cause__ = inner
        return outer
    events = _failed_chat(tmp_path, error)
    failure = next(event for event in events if event.event_type == 'model.execution.failed')
    assert failure.payload['context_failure_reason'] == ('required_overhead_capacity' if chained else 'unspecified')
    assert 'PRIVATE' not in json.dumps(dict(failure.payload))


def test_a_cause_that_cannot_be_read_gives_unspecified_and_never_raises():
    """The reason is read while the failure rows are built, so it never raises: a cause whose text raises gives
    "unspecified" (called directly: the chat's own activity log already stringifies such a cause before this)."""
    class Unreadable(Exception):
        def __str__(self):
            raise RuntimeError('this cause cannot be read')
    outer = ModelProviderError('context_budget_exhausted', 'PRIVATE words the table does not know')
    outer.__cause__ = Unreadable()
    assert _context_failure_reason(outer) == 'unspecified'


def test_other_words_that_echo_the_window_fragments_are_not_ar_s_refusal(tmp_path):
    """Only AR's own whole sentence names local_window_capacity: an engine's text holding its fragments does not."""
    def error():
        return ModelProviderError('context_budget_exhausted', "PRIVATE engine: this model's window is 4096 tokens "
                                  "per sequence; earlier refusal echoed")
    events = _failed_chat(tmp_path, error)
    failure = next(event for event in events if event.event_type == 'model.execution.failed')
    assert failure.payload['context_failure_reason'] == 'unspecified'
