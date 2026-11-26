"""Provider usage calibrates only comparable prompt bytes."""
import io
import json
import queue
import subprocess
import threading
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import model_request_context as context, route_limits
from agent_rocko.model_context_budget import CountedRequestBudget, context_limits, history_room_bytes
from agent_rocko.model_http_control import HTTPExecutionControl
from agent_rocko.model_provider import (
    ModelMessage, ModelProviderError, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter, remember_prompt_count,
)
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.model_route_switching import selection_status
from agent_rocko.session_context_status import session_context_status


ROUTE = ModelRoute("test.hosted", "https://hosted.invalid/v1", "model-a", "remote_allowed")


@pytest.fixture(autouse=True)
def isolated_calibration(monkeypatch):
    monkeypatch.setattr(context, "_PROMPT_CALIBRATION", {})
    monkeypatch.setattr(context, "_PENDING_PROMPT_SAVES", {})
    monkeypatch.setattr(context, "_LEARNED_WINDOWS", {})
    monkeypatch.setattr(context, "_STREAM_REFUSED_ROUTES", set())
    monkeypatch.setattr(context, "_NO_STREAM", set())
    monkeypatch.setattr(context, "_LIMITS_ROOT", [])
    monkeypatch.setattr(context, "streams", lambda route: False)
    yield
    wait_for_saves()


def wait_for_saves():
    thread = context._PROMPT_SAVE_THREAD
    if thread is not None:
        thread.join(5)
        assert not thread.is_alive()


def request(size=12_000):
    return ModelRequest("calibration", (ModelMessage("user", "x" * size),), max_output_tokens=512, stream=False)


def teach(ratio, *, route=ROUTE, scope=None, cached=False):
    context.observe_prompt_usage(route, 12_000, round(12_000 / ratio), scope=scope, cached=cached)


@pytest.mark.parametrize("dense_first", [False, True])
def test_sparse_and_dense_history_is_conservative(dense_first):
    if dense_first:
        teach(2)
        assert context.route_bytes_per_token(ROUTE) == pytest.approx(1.8)
    for count in range(1, 4):
        teach(5)
        expected = 1.8 if dense_first else 3 if count < 3 else 3.6
        assert context.route_bytes_per_token(ROUTE) == pytest.approx(expected)
    if not dense_first:
        teach(2)
    for _ in range(10):
        teach(5)
    assert context.prompt_calibration_metadata(ROUTE) == {
        "learned_bytes_per_token": pytest.approx(1.8), "prompt_calibration_observations": 14}
    for _ in range(32):
        teach(4)
    assert context.route_bytes_per_token(ROUTE) == 3.6


@pytest.mark.parametrize("refusal,kind", [
    ("Maximum context length is 8192", "context_window"),
    ("The prompt is too long", "context_window_bound"),
])
@pytest.mark.parametrize("cold", [False, True])
def test_refusal_prevents_upward_recalibration_until_forgotten(refusal, kind, cold):
    if not cold:
        for _ in range(3):
            teach(4)
        assert context.route_bytes_per_token(ROUTE) == 3.6
    assert context.learn_refusal(ROUTE, request(10), 400, refusal, prompt_tokens=9000) == kind
    assert context.route_bytes_per_token(ROUTE) == 3
    for _ in range(40):
        teach(5)
    assert context.route_bytes_per_token(ROUTE) == 3
    assert context.forget_learned(ROUTE)
    for _ in range(3):
        teach(4)
    assert context.route_bytes_per_token(ROUTE) == 3.6


def test_implausible_samples_do_not_count_and_cached_samples_only_tighten():
    for ratio in (0.5, 9):
        teach(ratio)
    assert context.prompt_calibration_metadata(ROUTE) == {}
    for _ in range(3):
        teach(4, cached=True)
    assert context.route_bytes_per_token(ROUTE) == 3
    teach(1, cached=True)
    assert context.route_bytes_per_token(ROUTE) == 1.5
    for _ in range(32):
        teach(4, cached=True)
    assert context.route_bytes_per_token(ROUTE) == 1.5
    for _ in range(2):
        teach(4)
    assert context.route_bytes_per_token(ROUTE) == 3
    teach(4)
    assert context.route_bytes_per_token(ROUTE) == 3.6


def test_integer_conversions_round_toward_fit():
    counts = [*range(0, 20_000), *range(20_000, route_limits.MAX_WINDOW_TOKENS, 997),
              route_limits.MAX_WINDOW_TOKENS]
    for ticks in range(route_limits.MIN_RATE_TICKS, route_limits.MAX_RATE_TICKS + 1):
        rate = ticks / route_limits.RATE_SCALE
        for count in counts:
            available = context.bytes_for(count, rate)
            assert context.tokens_for(available, rate) <= count
            assert context.tokens_for(available + 1, rate) > count
            if rate == 3:
                assert available == count * 3
                assert context.tokens_for(count, rate) == (count + 2) // 3


def test_saved_calibration_survives_a_fresh_process_and_forgets_only_the_endpoint(tmp_path, monkeypatch):
    if sys.platform == "win32":
        monkeypatch.setitem(sys.modules, "fcntl", SimpleNamespace(
            LOCK_EX=1, LOCK_UN=2, flock=lambda *args: None))
    context.use_limits_root(tmp_path)
    other = replace(ROUTE, endpoint="https://hosted.invalid/v2")
    cli = replace(ROUTE, native_cli=True)
    context.learn_window(ROUTE, request(10), 8192)
    teach(2)
    teach(5, route=other)
    teach(1, route=cli, scope="login-a")
    wait_for_saves()
    assert context.route_bytes_per_token(cli, "login-a") == 1.5
    assert context.route_bytes_per_token(cli, "login-b") == 3
    assert context.route_bytes_per_token(replace(ROUTE, model="model-b")) == 3
    child = """
import json, sys
from agent_rocko.model_provider import ModelRoute
from agent_rocko.model_request_context import learned_window, prompt_calibration_metadata, use_limits_root
use_limits_root(sys.argv[1])
route = ModelRoute("test.hosted", "https://hosted.invalid/v1", "model-a", "remote_allowed")
print(json.dumps([learned_window(route), prompt_calibration_metadata(route)]))
"""
    outcome = subprocess.run([sys.executable, "-c", child, str(tmp_path)], check=True,
                             capture_output=True, text=True, timeout=20)
    assert json.loads(outcome.stdout) == [8192, {
        "learned_bytes_per_token": pytest.approx(1.8), "prompt_calibration_observations": 1}]
    assert context.forget_learned(ROUTE)
    route_limits._CACHE.clear()
    assert context.learned_window(ROUTE) is None
    assert context.prompt_calibration_metadata(ROUTE) == {}
    assert context.prompt_calibration_metadata(other)["prompt_calibration_observations"] == 1
    assert context.route_bytes_per_token(cli, "login-a") == 1.5


def test_a_frozen_snapshot_keeps_packing_and_fit_in_agreement():
    executor = SimpleNamespace(route=ROUTE, context_tokens=6400)
    limits = context_limits(executor)
    budget = CountedRequestBudget(executor, limits=limits)
    body = context.encode_http_model_request(ROUTE, request())
    assert context.estimate_http_context_tokens(body, 512) == (len(body) + 2) // 3 + 1024
    room = dict(output_tokens=512, instruction_bytes=123, tool_bytes=456)
    assert history_room_bytes(executor, **room) == (6400 - 1024) * 3 - 579
    assert budget.fits(request()) and budget.admits(request())
    teach(1.5)
    assert history_room_bytes(executor, **room, limits=limits) == (6400 - 1024) * 3 - 579
    assert budget.fits(request()) and budget.admits(request())
    assert history_room_bytes(executor, **room) < 8000
    assert not CountedRequestBudget(executor).admits(request())


def fake_http(monkeypatch, usage, *, streamed=False):
    sent = []
    if streamed:
        choices = [{"delta": {"content": "done"}, "finish_reason": "stop"}]
        data = b"".join(b"data: " + json.dumps(chunk).encode() + b"\n\n" for chunk in (
            {"choices": choices}, {"choices": [], "usage": usage})) + b"data: [DONE]\n\n"
    else:
        data = json.dumps({"choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
                           "usage": usage}).encode()

    class Response(io.BytesIO):
        status = 200

        def getheader(self, name, default=None):
            return {"Content-Length": str(len(data)),
                    "Content-Type": "text/event-stream" if streamed else "application/json"}.get(name, default)

    class Connection:
        def request(self, method, path, body, headers):
            sent.append(body)

        def getresponse(self):
            return Response(data)

        def close(self):
            pass

    monkeypatch.setattr(HTTPExecutionControl, "connection", lambda *args, **kwargs: Connection())
    return sent


USAGE = {"prompt_tokens": 7000, "completion_tokens": 1, "total_tokens": 7001}


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize("cache", [
    {},
    {"prompt_tokens_details": {"cached_tokens": 6500}},
    {"prompt_cache_hit_tokens": 6500, "prompt_cache_miss_tokens": 500},
])
def test_completed_http_body_matches_the_observation(monkeypatch, streamed, cache):
    sent = fake_http(monkeypatch, {**USAGE, **cache}, streamed=streamed)
    adapter = OpenAICompatibleModelAdapter(ROUTE)
    item = replace(request(), stream=streamed)
    result = adapter.execute(item)
    assert result.request_bytes == len(sent[0])
    assert context.route_bytes_per_token(ROUTE) == max(1.5, (18 * len(sent[0]) // result.usage.prompt_tokens) / 20)
    assert context.prompt_calibration_metadata(ROUTE)["prompt_calibration_observations"] == 1
    with pytest.raises(ModelProviderError, match="estimated context budget"):
        OpenAICompatibleModelAdapter(ROUTE, context_tokens=6400).execute(item)
    assert len(sent) == 1


@pytest.mark.parametrize("case", [
    "no_usage", "invalid_cache", "bad_cache_total", "tiny", "image", "memo_count", "memo_count_fits", "qualified", "probe",
])
def test_incomparable_completions_do_not_teach(monkeypatch, case):
    usage = USAGE
    if case == "no_usage":
        usage = None
    elif case == "invalid_cache":
        usage = {**USAGE, "cache_read_input_tokens": -1}
    elif case == "bad_cache_total":
        usage = {**USAGE, "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 6000}
    route = ROUTE
    kwargs = {}
    if case == "qualified":
        route = ModelRoute("agent-rocko-local", "http://127.0.0.1/v1", ROUTE.model)

        def counter(*args, **kwargs):
            pytest.fail("Calibration must not call a tokenizer")

        kwargs["prompt_token_counter"] = counter
    elif case == "image":
        monkeypatch.setattr("agent_rocko.model_images.prepare_model_image", lambda *args, **kwargs: {
            "type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}})
        kwargs["image_artifact_store"] = object()
    if case == "memo_count":
        kwargs["context_tokens"] = 4096
    adapter = OpenAICompatibleModelAdapter(route, **kwargs)
    if case == "probe":
        adapter.learns_facts = False
    sent = fake_http(monkeypatch, usage)
    item = request(10 if case == "tiny" else 12_000)
    if case == "image":
        picture = replace(item.messages[0], image_artifact_ids=("sha256:" + "a" * 64,))
        item = replace(item, messages=(picture,))
    elif case in {"memo_count", "memo_count_fits"}:
        remember_prompt_count(route, item, 2000)
    assert adapter.execute(item).content == "done"
    assert len(sent) == 1
    assert context.prompt_calibration_metadata(route) == {}


@pytest.mark.parametrize("cached", [
    {"prompt_tokens_details": {"cached_tokens": 1000}},
    {"prompt_cache_hit_tokens": 1000, "prompt_cache_miss_tokens": 2000},
    {"cache_read_input_tokens": 1000},
])
def test_http_cache_bearing_usage_does_not_raise_the_rate(monkeypatch, cached):
    fake_http(monkeypatch, {"prompt_tokens": 2400, "completion_tokens": 1, "total_tokens": 2401, **cached})
    adapter = OpenAICompatibleModelAdapter(ROUTE)
    for _ in range(4):
        adapter.execute(request())
    assert context.route_bytes_per_token(ROUTE) == 3
    assert context.prompt_calibration_metadata(ROUTE)["prompt_calibration_observations"] == 4


@pytest.mark.parametrize("reason", ["cancelled", "timeout"])
def test_stop_at_final_http_control_check_is_not_observed(monkeypatch, reason):
    from agent_rocko.model_provider import ModelExecutionCancelled

    signal = threading.Event()
    fake_http(monkeypatch, USAGE)
    exit_control = HTTPExecutionControl.__exit__

    def stop(control, *args):
        if reason == "cancelled":
            signal.set()
        else:
            control.deadline = 0
        return exit_control(control, *args)

    monkeypatch.setattr(HTTPExecutionControl, "__exit__", stop)
    expected = ModelExecutionCancelled if reason == "cancelled" else ModelProviderError
    with pytest.raises(expected) as failure:
        OpenAICompatibleModelAdapter(ROUTE).execute(request(), cancellation=signal)
    if reason == "timeout":
        assert failure.value.code == "timeout"
    assert context.prompt_calibration_metadata(ROUTE) == {}


def test_slow_persistence_runs_after_completion_and_unchanged_rate_does_not_rewrite(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    finished = queue.Queue()
    written = []

    def save(*args, **kwargs):
        written.append(kwargs["prompt_calibration"])
        entered.set()
        assert release.wait(5)

    context.use_limits_root(tmp_path)
    monkeypatch.setattr(route_limits, "record_learned", save)
    fake_http(monkeypatch, USAGE)
    adapter = OpenAICompatibleModelAdapter(ROUTE)

    def complete():
        try:
            finished.put(adapter.execute(request()))
        except Exception as error:
            finished.put(error)

    thread = threading.Thread(target=complete)
    thread.start()
    try:
        assert entered.wait(3)
        assert finished.get(timeout=2).content == "done"
        assert adapter.execute(request()).content == "done"
        assert len(written) == 1
    finally:
        release.set()
        thread.join(5)
        wait_for_saves()


def test_full_limits_store_protects_safety_facts_from_calibration(tmp_path, monkeypatch):
    if sys.platform == "win32":
        monkeypatch.setitem(sys.modules, "fcntl", SimpleNamespace(LOCK_EX=1, LOCK_UN=2, flock=lambda *args: None))
    monkeypatch.setattr(route_limits, "MAX_ENTRIES", 2)
    context.use_limits_root(tmp_path)
    key = route_limits.learned_http_key(ROUTE.provider_id, ROUTE.endpoint, ROUTE.model)
    report = route_limits.limits_key("cli", tmp_path / "test-login", "reported")
    assert route_limits.record_learned(tmp_path, key, context_window=8192, stream_refused=True)
    assert route_limits.record_report(tmp_path, report, observed_model="reported", context_window=8192,
                                     max_output_tokens=None)
    other = replace(ROUTE, model="model-b")
    teach(2, route=other)
    wait_for_saves()
    assert context.route_bytes_per_token(other) == 1.8
    assert route_limits.learned_limits(tmp_path, context._saved_key(other, None)) is None
    assert route_limits.reported_limits(tmp_path, report)["context_window"] == 8192
    assert route_limits.learned_limits(tmp_path, key)["stream_refused"] is True


def test_cli_admission_respects_scoped_calibration(monkeypatch):
    from agent_rocko.native_cli_provider import GrokCliModelAdapter

    route = replace(ROUTE, native_cli=True)
    cli = GrokCliModelAdapter.__new__(GrokCliModelAdapter)
    cli.route, cli.context_tokens = route, 6400
    monkeypatch.setattr(GrokCliModelAdapter, "limits_scope", "login-a")
    teach(1.5, route=route, scope="login-a")
    with pytest.raises(ModelProviderError, match="exceeds its configured context"):
        cli._run_pinned(request(), watched={}, cancellation=None, on_stream_event=None, process_observer=None)


def test_route_and_session_status_show_calibration(tmp_path):
    from .test_model_route_switching import setup

    fabric, executor, _, _ = setup(tmp_path)
    harness = fabric.harness
    harness.fixed_route_statuses = lambda: [{"route_ref": "model-route:worker"}]
    fabric.model_route_execution_resolver = ProductionModelRouteExecutionResolver(harness, None)
    teach(2, route=executor.route)
    expected = context.prompt_calibration_metadata(executor.route)
    assert expected
    select = selection_status(fabric, "rocko")
    worker = next(row for row in select["routes"] if row["route_ref"] == "model-route:worker")
    assert {key: worker[key] for key in expected} == expected
    status = session_context_status(fabric, fabric._retained_capsule("rocko"))["next_request"]["context"]
    assert {key: status[key] for key in expected} == expected


def test_connection_check_bypasses_and_clears_calibration(tmp_path, monkeypatch):
    from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
    from .test_endpoint_connection_check import context as service_context, payload, setup

    route = ModelRoute("example", "https://example.test/v1", "current", "remote_allowed")
    teach(1, route=route)
    seen = []
    manager, _ = setup(tmp_path, monkeypatch, after=lambda: seen.append(context.route_bytes_per_token(route)))
    assert handle_endpoint_configuration(manager, service_context(), payload())["verified"]
    assert seen == [3]
    assert context.prompt_calibration_metadata(route) == {}


def test_resaving_an_identical_endpoint_forgets_only_calibration(tmp_path):
    from agent_rocko.endpoint_configuration import EndpointConfigurationStore
    from .test_endpoint_configuration import save

    store = EndpointConfigurationStore(tmp_path)
    first = save(store)
    row = first["routes"][0]
    route = ModelRoute(row["provider_id"], row["endpoint"], row["model"], row["privacy"])
    context.learn_window(route, request(10), 8192)
    teach(1, route=route)
    assert context.route_bytes_per_token(route) == 1.5
    save(store, revision=1, command="resave")
    assert context.route_bytes_per_token(route) == 3
    assert context.learned_window(route) == 8192


def test_backup_selects_using_each_candidates_rate(tmp_path, monkeypatch):
    from .test_chat_model_backup import Failing, answering, capsule, host

    fabric = host(tmp_path, [
        ("endpoint:first", Failing("provider.first", "grok-4.7"), {}),
        ("endpoint:dense", answering("provider.dense", "dense"), {"context_tokens": 13_000}),
        ("endpoint:default", answering("provider.default", "default"), {"context_tokens": 13_000}),
    ])
    resolver = fabric.model_route_execution_resolver
    statuses = resolver.route_statuses
    monkeypatch.setattr(resolver, "route_statuses", lambda: [
        {**row, **({"learned_bytes_per_token": 2} if row["route_ref"] == "endpoint:dense" else {})}
        for row in statuses()])
    facts = {}
    selected = fabric.chat_backups.next_route(capsule(fabric), failed_ref="endpoint:first",
        tried={"provider.first"}, money=False, request_need=(24_000, 1024), note_bytes=512, facts=facts)
    assert selected["route_ref"] == "endpoint:default"
    assert facts["context_refused"][0]["route_ref"] == "endpoint:dense"
    assert facts["context_refused"][0]["needed_tokens"] > 13_000
    from agent_rocko.provider_failure_receipts import capture_provider_failure, restore_provider_failure
    error = ModelProviderError("context_budget_exhausted", "too long")
    error.request_context_need = (24_000, 1024)
    assert restore_provider_failure(capture_provider_failure(error)).request_context_need == (24_000, 1024)


def test_shape_resend_keeps_first_admission_snapshot(monkeypatch):
    from .test_turn_token_calibration import install_transport

    teach(2.5)
    rate = context.route_bytes_per_token(ROUTE)
    monkeypatch.setattr(context, "streams", lambda route: context._stream_key(route) not in context._NO_STREAM)
    sent = install_transport(monkeypatch, [("done", None)])
    next_connection = HTTPExecutionControl.connection

    class Refusal(io.BytesIO):
        status = 400
        fp = SimpleNamespace(raw=SimpleNamespace(_sock=SimpleNamespace(settimeout=lambda _: None)))

        def getheader(self, name, default=None):
            return default

    class First:
        def request(self, method, path, body, headers):
            assert json.loads(body)["stream"] is True
            teach(1)
            assert context.route_bytes_per_token(ROUTE) == rate

        def getresponse(self):
            return Refusal(b'{"error":"streaming is not supported"}')

        def close(self):
            pass

    attempt = iter((True, False))

    def connection(*args, **kwargs):
        return First() if next(attempt) else next_connection(*args, **kwargs)

    monkeypatch.setattr(HTTPExecutionControl, "connection", connection)
    # The resend fits at 2.25 but would not fit with the 1.5 learned in the first request.
    adapter = OpenAICompatibleModelAdapter(ROUTE, context_tokens=7000)
    assert adapter.execute(request()).content == "done"
    assert len(sent) == 1 and json.loads(sent[0])["stream"] is False
    assert context.route_bytes_per_token(ROUTE) == 1.5
