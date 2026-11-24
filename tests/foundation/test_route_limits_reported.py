"""Source273: a route's reported window is kept per login and sent model and becomes its ceiling: what fits, never
what a call fills. The typed value stays the working size. Only the answering model's usage row is kept. Only a
changed report replaces that login's refusal-learned window. Fit checks use the ceiling; packing does not. The
ceiling is read once per turn, and the route pin never holds a report."""
import sys
import threading
from types import SimpleNamespace

import pytest

from agent_rocko import model_request_context
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.model_context_budget import (CountedRequestBudget, configured_limit, context_ceiling, context_limit,
                                              history_room_bytes)
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_request_context import learn_window, learned_window
from agent_rocko.model_route_switching import _executor_identity
from agent_rocko.route_limits import limits_key, record_report, reported_limits

SONNET = 'claude-sonnet-5-5'
BIG = 262_000  # Tokens; at the host's 3 bytes a token this request is about 786 KB, under the 1 MiB request bound.


@pytest.fixture(autouse=True)
def _fresh_windows(monkeypatch):
    monkeypatch.setattr(model_request_context, '_LEARNED_WINDOWS', {})


def _shape(model=SONNET, window=1_000_000, output=128_000):
    return {'fields': ['model_usage'], 'model_usage': [
        {'model': model, 'keys': ['contextWindow', 'maxOutputTokens'],
         'numbers': {'contextWindow': window, 'maxOutputTokens': output}}]}


def _adapter(tmp_path, login='login-a', typed=32768):
    for name in ('w', 's'):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path / 'w', scratch_root=tmp_path / 's',
                                    managed_sdk_state_root=tmp_path / 'state', claude_config_dir=tmp_path / login)
    adapter.context_tokens = typed
    return adapter


def _messages(chars):
    """One request's text in messages under the per-message bound."""
    return tuple(ModelMessage('user', 'x' * min(200_000, chars - start)) for start in range(0, chars, 200_000))


def _request(tokens=1, output=1024):
    return ModelRequest(request_id='r', messages=_messages(max(1, tokens * 3)), max_output_tokens=output)


def test_a_report_is_kept_per_login_and_sent_model(tmp_path):
    first, second = _adapter(tmp_path, 'login-a'), _adapter(tmp_path, 'login-b')
    assert first.model_context_tokens is None
    first._record_reported_limits(_shape(), SONNET)
    assert first.model_context_tokens == 1_000_000 and second.model_context_tokens is None
    kept = reported_limits(tmp_path / 'state', limits_key('claude_agent_sdk', tmp_path / 'login-a', 'sonnet'))
    assert kept['observed_model'] == SONNET and kept['max_output_tokens'] == 128_000 and kept['source'] == 'reported'
    second._record_reported_limits(_shape(window=200_000), SONNET)
    assert first.model_context_tokens == 1_000_000 and second.model_context_tokens == 200_000
    assert first.limits_scope != second.limits_scope and first.limits_scope.endswith('login-a')


def test_only_the_answering_models_row_is_kept(tmp_path):
    adapter = _adapter(tmp_path)
    adapter._record_reported_limits(_shape(model='claude-haiku-5-5'), SONNET)  # Another model's row.
    adapter._record_reported_limits({'fields': [], 'model_usage': []}, SONNET)
    adapter._record_reported_limits('invalid', SONNET)
    adapter._record_reported_limits(_shape(window=10), SONNET)  # Not a window.
    assert adapter.model_context_tokens is None and not (tmp_path / 'state' / 'gateway' / 'route-limits.json').exists()


def test_the_typed_value_is_the_working_size_and_the_report_the_ceiling(tmp_path):
    adapter = _adapter(tmp_path, typed=32768)
    assert context_limit(adapter) == context_ceiling(adapter) == configured_limit(adapter) == 32768  # No report yet.
    adapter._record_reported_limits(_shape(), SONNET)
    assert context_limit(adapter) == 32768 and context_ceiling(adapter) == 1_000_000
    assert configured_limit(adapter) == 32768
    room = history_room_bytes(adapter, output_tokens=1024, instruction_bytes=0, tool_bytes=0)
    assert room == (32768 - 1024 - model_request_context.HTTP_CONTEXT_OVERHEAD_TOKENS) * 3  # Packing is unchanged.
    adapter.context_tokens = 300_000  # Typed above a (newer, changed) 200k report: both stop at the report.
    adapter._record_reported_limits(_shape(window=200_000), SONNET)
    assert context_limit(adapter) == context_ceiling(adapter) == 200_000 and configured_limit(adapter) == 300_000


def test_the_ceiling_is_never_below_the_working_size(tmp_path):
    adapter = _adapter(tmp_path, typed=500_000)
    adapter._record_reported_limits(_shape(), SONNET)
    assert learn_window(adapter.route, _request(), 150_000, adapter.limits_scope)
    assert context_limit(adapter) == context_ceiling(adapter) == 150_000
    forged = SimpleNamespace(route=adapter.route, limits_scope=adapter.limits_scope, context_tokens=None,
                             model_context_tokens=100_000)
    assert context_ceiling(forged) == context_limit(forged) == 100_000


def test_a_changed_report_replaces_a_refusal_learned_window_on_its_own_login_only(tmp_path):
    first, second = _adapter(tmp_path, 'login-a', typed=2_000_000), _adapter(tmp_path, 'login-b', typed=2_000_000)
    for adapter in (first, second):
        assert learn_window(adapter.route, _request(), 150_000, adapter.limits_scope)
    assert learned_window(first.route) is None  # The unscoped (HTTP) key is a different window.
    first._record_reported_limits(_shape(), SONNET)
    assert learned_window(first.route, first.limits_scope) is None and context_ceiling(first) == 1_000_000
    assert context_ceiling(second) == 150_000  # Another login's report never clears this login's refusal.
    assert learn_window(first.route, _request(), 150_000, first.limits_scope)  # A refusal after the report narrows...
    first._record_reported_limits(_shape(), SONNET)  # ...and the same report again is no news, so it keeps it.
    assert context_ceiling(first) == 150_000


def test_an_older_report_never_replaces_a_newer_and_writers_do_not_lose_reports(tmp_path):
    state, key = tmp_path / 'state', limits_key('claude_agent_sdk', tmp_path / 'x', 'sonnet')
    assert record_report(state, key, observed_model=SONNET, context_window=500_000, max_output_tokens=None,
                         observed_at_ns=200)
    assert not record_report(state, key, observed_model=SONNET, context_window=900_000, max_output_tokens=None,
                             observed_at_ns=100)
    assert reported_limits(state, key)['context_window'] == 500_000
    keys = [limits_key('claude_agent_sdk', tmp_path / f'l{index}', 'sonnet') for index in range(8)]
    threads = [threading.Thread(target=record_report, args=(state, name), kwargs=dict(
        observed_model=SONNET, context_window=600_000, max_output_tokens=None)) for name in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(reported_limits(state, name)['context_window'] == 600_000 for name in keys)
    assert (state / 'gateway' / 'route-limits.lock').exists()


def test_the_counted_budget_freezes_its_ceiling_and_only_a_narrowing_mid_turn_stops_it(tmp_path):
    adapter = _adapter(tmp_path, typed=32768)
    budget = CountedRequestBudget(adapter)
    assert budget.limit == budget.ceiling == 32768
    adapter._record_reported_limits(_shape(), SONNET)  # A wider report arrives mid-turn.
    assert budget.count(_request(4)) is None  # No model_configuration_changed.
    assert budget.ceiling == 32768 and context_ceiling(adapter) == 1_000_000  # The next turn sees it.
    budget = CountedRequestBudget(adapter)
    assert (budget.limit, budget.ceiling) == (32768, 1_000_000)
    assert learn_window(adapter.route, _request(), 500_000, adapter.limits_scope)  # Typed 32k, report 1M, learned 500k:
    with pytest.raises(ModelProviderError, match='changed'):  # the ceiling narrowed, so the turn stops.
        budget.count(_request(5))
    budget = CountedRequestBudget(adapter)
    adapter.context_tokens = 16384  # A smaller typed value still stops the turn.
    with pytest.raises(ModelProviderError, match='changed'):
        budget.count(_request(6))
    wide = _adapter(tmp_path, 'login-w', typed=2_000_000)
    budget = CountedRequestBudget(wide)
    assert budget.ceiling == 2_000_000
    wide._record_reported_limits(_shape(), SONNET)  # A report below a typed 2M narrows the ceiling: it stops too.
    with pytest.raises(ModelProviderError, match='changed'):
        budget.count(_request(7))


def test_a_report_after_a_refusal_mid_turn_is_no_configuration_change_but_a_new_refusal_is(tmp_path):
    adapter = _adapter(tmp_path, 'login-r', typed=2_000_000)
    assert learn_window(adapter.route, _request(), 150_000, adapter.limits_scope)
    budget = CountedRequestBudget(adapter)
    assert (budget.limit, budget.ceiling) == (150_000, 150_000)
    adapter._record_reported_limits(_shape(), SONNET)  # Mid-turn: forgets the refusal, so the configured limit grows.
    assert budget.count(_request(4)) is None and (budget.limit, budget.ceiling) == (150_000, 150_000)
    assert context_ceiling(adapter) == 1_000_000  # The next turn sees it.
    assert learn_window(adapter.route, _request(), 120_000, adapter.limits_scope)  # A new, narrower refusal...
    with pytest.raises(ModelProviderError, match='changed'):  # ...still stops the turn.
        budget.count(_request(5))


def test_fits_packs_to_the_working_size_and_admits_to_the_ceiling(tmp_path):
    adapter = _adapter(tmp_path, typed=32768)
    adapter._record_reported_limits(_shape(), SONNET)
    budget = CountedRequestBudget(adapter)
    request = _request(BIG)
    assert not budget.fits(request) and budget.admits(request)
    assert not budget.admits(_request(1_100_000 // 3))  # Past the ceiling (and the byte bound) still fails.


def test_the_cli_gate_admits_to_the_ceiling(tmp_path, monkeypatch):
    class Admitted(Exception):
        pass

    def admitted(_prompt):
        raise Admitted()

    adapter = _adapter(tmp_path, typed=32768)
    monkeypatch.setattr(adapter, '_prompt_file', admitted)
    run = lambda: adapter._run_pinned(_request(BIG), watched={}, cancellation=None, on_stream_event=None,
                                      process_observer=None)
    with pytest.raises(ModelProviderError, match='exceeds its configured context'):
        run()
    adapter._record_reported_limits(_shape(), SONNET)
    with pytest.raises(Admitted):
        run()


def test_the_route_pin_keeps_the_configured_limit_and_a_narrower_ceiling_stops_it(tmp_path):
    from agent_rocko.model_route_switching import _same_executor
    adapter = _adapter(tmp_path, typed=32768)
    before = _executor_identity(adapter)
    assert (before['context_tokens'], before['context_ceiling']) == (32768, 32768)
    adapter._record_reported_limits(_shape(window=16384), SONNET)  # A report below the typed value...
    after = _executor_identity(adapter)
    assert (after['context_tokens'], after['context_ceiling']) == (32768, 16384)
    assert not _same_executor(before, after)  # ...narrows the ceiling, so a pinned resume stops.
    legacy = {k: v for k, v in before.items() if k != 'context_ceiling'}  # Written before Source273.
    assert _same_executor({**legacy, 'context_tokens': 16384}, after)  # The route still accepts what it held...
    assert not _same_executor({**legacy, 'context_tokens': 20000}, after)  # ...or it does not.
    for odd in (True, 32768.0, None, '32768'):  # Typed before compared; an int becoming anything else narrows.
        assert not _same_executor({**before, 'context_tokens': odd}, before)
        assert not _same_executor(before, {**before, 'context_ceiling': odd})
    assert not _same_executor({**before, 'privacy': 1}, {**before, 'privacy': True})


def test_the_route_pin_resumes_after_a_widening_and_stops_on_a_narrowing(tmp_path, monkeypatch):
    from agent_rocko import model_route_switching
    adapter = _adapter(tmp_path, typed=200_000)
    assert learn_window(adapter.route, _request(), 100_000, adapter.limits_scope)  # A refusal...
    pinned = {'model_route_ref': 'route-a', 'executor': _executor_identity(adapter)}  # ...then the pin.
    assert pinned['executor']['context_tokens'] == 100_000
    monkeypatch.setattr(model_route_switching, 'read_pin', lambda *_args: pinned)
    capsule = SimpleNamespace(model_route_ref='route-a')
    adapter._record_reported_limits(_shape(), SONNET)  # The report forgets the refusal: only wider.
    assert configured_limit(adapter) == 200_000
    model_route_switching.verify_request_executor(None, capsule, 'r', adapter)  # The resume succeeds.
    adapter.context_tokens = 65_536  # Narrower than the pin.
    with pytest.raises(ValueError, match='changed'):
        model_route_switching.verify_request_executor(None, capsule, 'r', adapter)
    adapter.context_tokens = 200_000
    pinned['executor'] = {k: v for k, v in pinned['executor'].items() if k != 'context_tokens'}  # Unknown shape.
    with pytest.raises(ValueError, match='changed'):
        model_route_switching.verify_request_executor(None, capsule, 'r', adapter)
    pinned['executor'] = {**_executor_identity(adapter), 'model': 'another'}  # Another model, wider or not.
    with pytest.raises(ValueError, match='changed'):
        model_route_switching.verify_request_executor(None, capsule, 'r', adapter)


def test_the_learned_window_is_read_before_the_report(monkeypatch):
    """A report and its forget landing between the two reads never give a ceiling wider than the newer state."""
    from agent_rocko import model_context_budget
    seen = {'old': True}

    def read(old_value, new_value):
        value = old_value if seen['old'] else new_value
        seen['old'] = False  # The new report and its forget land right after the first read.
        return value

    class Executor:
        route, limits_scope, context_tokens = None, None, 2_000_000

        @property
        def model_context_tokens(self):
            return read(1_000_000, 500_000)
    monkeypatch.setattr(model_context_budget, 'learned_window', lambda route, scope=None: read(100_000, None))
    limits = model_context_budget.context_limits(Executor())
    assert limits.reported and limits.ceiling <= 500_000 and limits.limit <= limits.ceiling


def test_without_fcntl_nothing_is_written_and_it_is_said_once(tmp_path, monkeypatch, caplog):
    from agent_rocko import route_limits
    monkeypatch.setitem(sys.modules, 'fcntl', None)  # import fcntl now raises ImportError.
    monkeypatch.setattr(route_limits, '_UNLOCKED_LOGGED', [])
    key = limits_key('claude_agent_sdk', tmp_path / 'x', 'sonnet')
    with caplog.at_level('WARNING'):
        for _ in range(2):
            assert not record_report(tmp_path / 'state', key, observed_model=SONNET, context_window=600_000,
                                     max_output_tokens=None)
    assert reported_limits(tmp_path / 'state', key) is None and not (tmp_path / 'state' / 'gateway').exists()
    assert sum('fcntl' in record.getMessage() for record in caplog.records) == 1


def test_the_mediated_runner_keeps_two_numbers_and_its_fit_checks_use_the_ceiling(tmp_path):
    """At the current context version: the final-answer check and the required-only page admit to the ceiling, while
    optional schemas are still trimmed to the working size."""
    from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION as V
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider)
    big = ModelRequest('big', _messages(BIG * 3), max_output_tokens=512, stream=False)
    small = ModelRequest('small', (ModelMessage('user', 'x' * 120_000),), max_output_tokens=512, stream=False)
    with pytest.raises(ModelProviderError, match='exceed context capacity'):
        runner._turn_catalog(big, big.messages, set(), context_version=V, final_answer_only=True)
    with pytest.raises(ModelProviderError, match='context'):
        runner._turn_catalog(small, small.messages, set(), context_version=V)
    assert runner.context_ceiling == 32768  # No report: the working size is the ceiling.
    provider.model_context_tokens = 1_000_000  # The route reported its window.
    runner, _ = _turn_runner(env, provider)
    assert runner.context_tokens == 32768 and runner.context_ceiling == 1_000_000  # The init site (:753).
    definitions, _, visibility = runner._turn_catalog(big, big.messages, set(), context_version=V,
                                                      final_answer_only=True)
    assert definitions == () and visibility['context_tokens'] == 32768
    definitions, _, visibility = runner._turn_catalog(small, small.messages, set(), context_version=V)
    assert visibility['schema_budget_bytes'] == 0  # Past the working size: admitted, no optional schemas.
    runner.context_tokens = 8192
    assert runner.context_ceiling == 1_000_000  # A later write never moves a reported ceiling.
    provider.model_context_tokens = 100_000
    runner, _ = _turn_runner(env, provider)
    runner.context_tokens = 200_000  # Written above the report: the ceiling stays there...
    assert runner.context_ceiling == 100_000
    over = ModelRequest('over', _messages(450_000), max_output_tokens=512, stream=False)
    assert runner.context_tokens == 100_000  # The working size reads min(written, ceiling).
    with pytest.raises(ModelProviderError, match='exceed context capacity'):  # ...and a request past it is refused,
        runner._turn_catalog(over, over.messages, set(), context_version=V, final_answer_only=True)
    with pytest.raises(ModelProviderError, match='context'):  # on an ordinary turn too.
        runner._turn_catalog(over, over.messages, set(), context_version=V)
    provider.model_context_tokens = 32768  # A report equal to the working size...
    runner, _ = _turn_runner(env, provider)
    runner.context_tokens = 65536
    assert runner.context_ceiling == 32768  # ...still caps a later write.


@pytest.mark.parametrize('after, sent', [(500_000, 1), (2_000_000, 2)], ids=['narrower', 'wider'])
def test_an_estimated_turn_checks_for_a_narrowing_before_each_request(tmp_path, after, sent):
    """The Claude SDK's turns are estimated, so no counted budget sees a report or refusal between requests."""
    from agent_rocko.model_provider import ModelToolCall
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner

    class Reporting(_ScriptedProvider):
        def execute(self, request, **kwargs):
            result = super().execute(request, **kwargs)
            self.model_context_tokens = after  # A new report lands after the first answer.
            return result
    env = _environment(tmp_path)
    provider = Reporting(env.binding.route, [
        ('', (ModelToolCall('call-1', 'repository_search', {'query': 'Agent Rocko', 'max_results': 5}),)),
        ('done', ())])
    provider.context_tokens, provider.model_context_tokens = 32768, 1_000_000
    runner, _ = _turn_runner(env, provider)
    request = ModelRequest('narrowing', (ModelMessage('user', 'Search for Agent Rocko.'),), max_output_tokens=512,
                           stream=False)
    if sent == 1:
        with pytest.raises(ModelProviderError, match='narrowed') as stopped:
            runner.run(request)
        assert stopped.value.code == 'model_configuration_changed'
    else:
        assert runner.run(request).final_result.content == 'done'
    assert len(provider.requests) == sent  # A narrower ceiling sends nothing more; a wider one carries on.


class _Counted(CountedRequestBudget):
    """A counted budget whose counter is the host's byte rate, so both paths are exercised the same way."""

    def count(self, request):
        from agent_rocko.model_request_context import encode_http_model_request
        return len(encode_http_model_request(self.route, request)) // 3


def _past_working(tmp_path, report):
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    provider.context_tokens = 32768
    provider.model_context_tokens = report
    runner, _ = _turn_runner(env, provider)
    rows, _bindings, _forced = runner._catalog_rows((), set(), context_read=False,
                                                    context_version=__import__(
                                                        'agent_rocko.mediated_context_rollover',
                                                        fromlist=['x']).CURRENT_CONTEXT_VERSION)
    runner.required_tool_ids = (rows[0][0].tool_id,)  # One required tool.
    # About 40k tokens at the host's rate: past the 32k working size, far below a 1M ceiling.
    request = ModelRequest('past', (ModelMessage('user', 'x' * 120_000),), max_output_tokens=512, stream=False)
    return runner, provider, request


@pytest.mark.parametrize('counted', [False, True], ids=['estimated', 'counted'])
def test_required_schemas_use_the_ceiling_and_optional_ones_the_working_size(tmp_path, counted):
    from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION as V
    from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
    runner, provider, request = _past_working(tmp_path / 'wide', 1_000_000)
    _rows, _bindings, forced = runner._catalog_rows(request.messages, set(), context_read=False, context_version=V)
    assert forced == set(runner.required_tool_ids)
    budget = _Counted(provider) if counted else None
    _definitions, _, visibility = runner._turn_catalog(request, request.messages, set(), context_version=V,
                                                       counted_budget=budget)
    assert forced <= set(visibility['advertised_tool_ids'])  # Required schemas cross the working size...
    assert set(visibility['advertised_tool_ids']) == forced  # ...optional ones do not.
    bare = estimate_http_context_tokens(encode_http_model_request(provider.route, request), 512)
    assert visibility['schema_bytes'] > 0
    # The ceiling just above the messages: half the required schema's tokens short.
    runner, provider, request = _past_working(tmp_path / 'tight', bare + visibility['schema_bytes'] // 6)
    with pytest.raises(ModelProviderError, match='exceed'):  # Required schemas past the ceiling still fail.
        runner._turn_catalog(request, request.messages, set(), context_version=V,
                             counted_budget=_Counted(provider) if counted else None)


@pytest.mark.parametrize('counted', [False, True], ids=['estimated', 'counted'])
def test_the_message_budget_never_drops_below_the_smallest_history_the_ceiling_admits(tmp_path, counted):
    from agent_rocko.mediated_context_rollover import (CURRENT_CONTEXT_VERSION as V, encoded as context_encoded,
                                                       minimum_projection_rows)
    runner, provider, request = _past_working(tmp_path / 'none', None)
    smallest = len(context_encoded(minimum_projection_rows(request.messages, 1, version=V)))
    budget = lambda: runner._context_message_budget(request, request.messages, set(), context_version=V,
                                                    counted_budget=_Counted(provider) if counted else None)
    assert budget() < smallest  # No report: the working size decides, as before.
    runner, provider, request = _past_working(tmp_path / 'wide', 1_000_000)
    assert budget() == smallest  # Raised to the smallest history, and no further.
    runner, provider, request = _past_working(tmp_path / 'tight', 36_000)
    assert budget() < smallest  # A ceiling below it decides.


def test_http_admission_and_a_named_refusal_use_the_ceiling():
    from .test_model_provider import RunningServer, _refusing_server, _route
    from agent_rocko.model_failure_steps import next_step
    from agent_rocko.model_provider import OpenAICompatibleModelAdapter
    words = ("This model's maximum context length is 500000 tokens. However, you requested 600000 tokens. "
             "Please reduce the length of the messages or completion.")
    seen = []
    with RunningServer(_refusing_server(400, words, seen)) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server, provider_id="refusing.ceiling"), context_tokens=32768)
        request = ModelRequest('big', _messages(BIG * 3), stream=False)
        with pytest.raises(ModelProviderError) as refused:
            adapter.execute(request)
        assert refused.value.status_code is None and seen == []  # No report: refused before sending, as before.
        adapter.model_context_tokens = 1_000_000  # As if the endpoint reported its window.
        with pytest.raises(ModelProviderError) as failed:
            adapter.execute(request)
        assert len(seen) == 1 and failed.value.status_code == 400  # Admitted to the ceiling and sent.
        assert "it allows 500000 tokens" in str(failed.value)  # The named window lowered the ceiling...
        assert next_step(failed.value.code, failed.value.status_code) == "retry"  # ...so the same route is retried.
        assert context_ceiling(adapter) == 500_000 and context_limit(adapter) == 32768


def test_the_external_wrapper_carries_the_login_scope():
    from agent_rocko.model_route_execution import _ExternalModelExecutor
    wrapped = _ExternalModelExecutor(SimpleNamespace(limits_scope='/logins/a', model_context_tokens=1_000_000,
                                                     context_tokens=32768, route=None))
    assert wrapped.limits_scope == '/logins/a' and wrapped.model_context_tokens == 1_000_000
    assert _ExternalModelExecutor(SimpleNamespace(context_tokens=1, route=None)).limits_scope is None


def test_the_store_keeps_the_newest_64_and_concurrent_writers_lose_nothing(tmp_path):
    state = tmp_path / 'state'
    keys = [limits_key('claude_agent_sdk', tmp_path / f'e{index}', 'sonnet') for index in range(65)]
    for index, key in enumerate(keys):
        assert record_report(state, key, observed_model=SONNET, context_window=600_000, max_output_tokens=None,
                             observed_at_ns=1_000 + index)
    assert reported_limits(state, keys[0]) is None and reported_limits(state, keys[-1]) is not None
    fresh = tmp_path / 'race'
    racing = [limits_key('claude_agent_sdk', tmp_path / f'r{index}', 'sonnet') for index in range(24)]
    barrier = threading.Barrier(len(racing))

    def write(key):
        barrier.wait()
        record_report(fresh, key, observed_model=SONNET, context_window=700_000, max_output_tokens=None)
    threads = [threading.Thread(target=write, args=(key,)) for key in racing]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(reported_limits(fresh, key)['context_window'] == 700_000 for key in racing)
