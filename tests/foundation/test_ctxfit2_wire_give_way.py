"""ctxfit2: the last check before a send. Try 66 (wf2 turn 6, wf3 turn 5): AR fitted a local step to the last token of
its 16,384-token window as a call that doesn't stream; the adapter sent it streaming for AR's own watch (Source306),
13 tokens more, and its own check refused it. (0) The request is now estimated exactly as the adapter sends it
(model_provider.send_shape, the one body both use) and checked as the adapter's own check will; the reply gives way
before the send only where the send would refuse it, never under the reply floor, saved so a resume sends the same.
(d) A refusal from the provider on a local route says so in plain words with whole numbers. Real child engine, real
adapter, real runner."""
import dataclasses
import json
import subprocess
import sys

import pytest

from agent_rocko import mediated_model_tools
from agent_rocko.mediated_model_tools import MIN_FRESH_RESULT_REPLY_TOKENS
from agent_rocko.model_provider import (
    ModelMessage, ModelProviderError, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter, send_shape,
)
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_ctxfit1_local_windows import SERVER, _Log, _sent, limits_root  # noqa: F401
from .test_mediated_context_rollover import _registry
from .test_mediated_tool_execution import _environment, _turn_runner

WINDOW = 16384
# ctxfit1's engine, ending a streamed answer with its usage chunk as llama.cpp does (try 66's engine did): a stream
# without one teaches AR to send that route's calls as asked (Source306), which would hide the 13 tokens. Mode "json"
# answers a JSON object.
_DONE = r'self.wfile.write(b"data: [DONE]\n\n")'
_PLAIN = 'if mode == "plain":'
assert SERVER.count(_DONE) == 1 and SERVER.count(_PLAIN) == 1
USAGE_SERVER = SERVER.replace(_DONE, r'self.wfile.write(b"data: " + json.dumps({"id": "x", "object": '
    r'"chat.completion.chunk", "model": body["model"], "choices": [], "usage": {"prompt_tokens": 100, '
    r'"completion_tokens": 2, "total_tokens": 102}}).encode() + b"\n\n")' + "\n        " + _DONE).replace(
    _PLAIN, "if mode == \"json\":\n        return {\"role\": \"assistant\", \"content\": '{\"ready\": true}'}\n"
            "    " + _PLAIN)
assert compile(USAGE_SERVER, "engine.py", "exec")


@pytest.fixture
def engine(tmp_path):
    children = []

    def start(mode):
        script = tmp_path / "engine.py"
        script.write_text(USAGE_SERVER, encoding="utf-8")
        seen = tmp_path / f"seen-{mode}-{len(children)}.jsonl"
        child = subprocess.Popen([sys.executable, "-I", str(script), mode, str(seen)], stdout=subprocess.PIPE, text=True)
        children.append(child)
        return int(child.stdout.readline()), seen

    yield start
    for child in children:
        child.kill()
        child.wait(timeout=10)


def _runner(path, port, kind="local", window=WINDOW):
    """A real runner on a real adapter. kind: "local" (a local route), "final" (its one turn is the final answer's),
    "json" (a JSON-object step on a local route), "hosted" (a hosted route, no counted budget)."""
    path.mkdir(parents=True, exist_ok=True)
    environment = _environment(path)
    hosted = kind == "hosted"
    route = ModelRoute("hosted.test" if hosted else environment.binding.route.provider_id,
                       f"http://127.0.0.1:{port}/v1", environment.binding.route.model,
                       "remote_allowed" if hosted else "local_only")
    environment = dataclasses.replace(environment, binding=dataclasses.replace(environment.binding, route=route))
    provider = OpenAICompatibleModelAdapter(environment.binding.route, context_tokens=window, timeout_seconds=60)
    runner, _ = _turn_runner(environment, provider, _registry(lambda _context, args: {"value": 1}),
                             max_turns=1 if kind == "final" else 40)
    runner.debug_log = _Log()
    return runner


def _recording(runner):
    sent = []
    original = runner.provider.execute

    def execute(request, **kwargs):
        sent.append(request)
        return original(request, **kwargs)

    runner.provider.execute = execute
    return sent


def _request(name, padding, reply, kind="local"):
    return ModelRequest(name, (
        ModelMessage("system", "Rules. " + "x" * padding),
        ModelMessage("user", "Answer ready." if kind != "json" else "Answer the JSON object {\"ready\": true}."),
    ), max_output_tokens=reply, stream=False, require_json_object=kind == "json")


def _exact(provider, request):
    """The adapter's own estimate of the request as it sends it."""
    return estimate_http_context_tokens(send_shape(provider, request)[1], request.max_output_tokens)


def _fitted(route, request):
    """What AR's fit saw before ctxfit2: the request as built (not streamed)."""
    return estimate_http_context_tokens(encode_http_model_request(route, request), request.max_output_tokens)


def _run(runner, request):
    try:
        return runner.run(request)
    except ModelProviderError:
        return None


def _padding_at(tmp_path, port, reply, target, kind="local"):
    """The padding at which a step's first request, as the adapter sends it, needs exactly `target` tokens (try 66's
    turns came to 16,397 against 16,384). Found by running the real runner and reading what it sent."""
    padding = 1000
    for attempt in range(8):
        runner = _runner(tmp_path / f"probe-{kind}-{reply}-{target}-{attempt}", port, kind)
        sent = _recording(runner)
        _run(runner, _request("ctxfit2-probe", padding, reply, kind))
        exact = _exact(runner.provider, dataclasses.replace(sent[0], max_output_tokens=reply))
        if exact == target:
            return padding
        padding += (target - exact) * 3
    pytest.fail("the step's first request never came to the target size")


def test_try66_turn_over_by_13_as_sent_gives_way_by_exactly_13(tmp_path, engine, limits_root):
    port, seen = engine("plain")
    padding = _padding_at(tmp_path, port, 4292, WINDOW + 13)
    runner = _runner(tmp_path / "edge", port)
    sent = _recording(runner)
    before = len(_sent(seen))
    result = runner.run(_request("ctxfit2-edge", padding, 4292))
    assert result.final_result.content == "ready"
    asked = dataclasses.replace(sent[0], max_output_tokens=4292)
    # Try 66's numbers: AR's old fit is at the window exactly (it passed); as sent, 13 more.
    assert _fitted(runner.provider.route, asked) == WINDOW and _exact(runner.provider, asked) == WINDOW + 13
    assert sent[0].max_output_tokens == 4279
    rows = _sent(seen)[before:]
    assert len(rows) == 1 and rows[0]["max_tokens"] == 4279
    # Codex 5: the turn's row says what was sent, and what was planned before the give-way.
    details = [row for row in runner.debug_log.rows
               if row["event_type"] == "harness.model_tools.catalog.selected"][-1]["details"]
    assert details["reply_lowered_tokens"] == 13 and details["reply_before_give_way_tokens"] == 4292
    assert details["final_answer_reserve_tokens"] == 4279
    # Today's request, the reply not lowered, is what the adapter's own check refused in try 66, nothing sent.
    with pytest.raises(ModelProviderError) as refused:
        runner.provider.execute(asked)
    assert refused.value.code == "context_budget_exhausted"
    assert "exceed this route's estimated context budget" in str(refused.value)
    assert len(_sent(seen)) == before + 1


@pytest.mark.parametrize("kind", ["final", "json", "hosted"])
def test_codex1_every_turn_kind_that_fits_is_sent_as_today_and_one_over_gives_way(tmp_path, engine, limits_root,
                                                                                 kind):
    port, seen = engine("json" if kind == "json" else "plain")
    # Fits to the last token as sent: byte for byte what is sent with no give-way at all.
    padding = _padding_at(tmp_path, port, 4292, WINDOW, kind)
    bodies = []
    for give_way in (True, False):
        runner = _runner(tmp_path / f"fits-{give_way}", port, kind)
        if not give_way:
            runner._wire_give_way = lambda run_id, base, turn, request, *args, **kwargs: (request, 0)
        before = len(_sent(seen))
        _run(runner, _request("ctxfit2-fits", padding, 4292, kind))
        bodies.append(_sent(seen)[before])
    assert bodies[0] == bodies[1] and bodies[0]["max_tokens"] == 4292
    # Over by 13 as sent: lowered by exactly that, never under its floor, and sent.
    padding = _padding_at(tmp_path, port, 4292, WINDOW + 13, kind)
    runner = _runner(tmp_path / "over", port, kind)
    before = len(_sent(seen))
    _run(runner, _request("ctxfit2-over", padding, 4292, kind))
    first = _sent(seen)[before]
    assert first["max_tokens"] == 4279 >= MIN_FRESH_RESULT_REPLY_TOKENS


def test_a_request_that_cannot_fit_at_the_reply_floor_is_refused_in_plain_words(tmp_path, engine, limits_root, monkeypatch):
    from agent_rocko import model_call_watch
    monkeypatch.setattr(model_call_watch, "_log", None)
    port, seen = engine("plain")
    floor = MIN_FRESH_RESULT_REPLY_TOKENS
    padding = _padding_at(tmp_path, port, floor, WINDOW + 13)
    runner = _runner(tmp_path / "floor", port)
    sent = _recording(runner)
    before = len(_sent(seen))
    with pytest.raises(ModelProviderError) as refused:
        runner.run(_request("ctxfit2-floor", padding, floor))
    assert sent[-1].max_output_tokens == floor  # never under the floor; sent as it was, the provider decided
    assert refused.value.code == "context_budget_exhausted"
    needed = WINDOW + 13
    assert (f"After 0 turns: this model's window is {WINDOW} tokens per sequence; the request as sent needs about "
            f"{needed}, of which {floor} are its reply reserve.") in str(refused.value)
    rows = [row for row in runner.debug_log.rows
            if row["event_type"] == "harness.model_tools.context.local_window_too_small"]
    assert len(rows) == 1 and rows[0]["durable"] is True
    # C4: the provider's own refusal at the send was counted further in (the runner's failed turn row, which marked
    # the error); this row passes it on, and the refusal is counted once.
    from agent_rocko import failure_mark
    from agent_rocko.log_failure import failure_of
    assert rows[0]["details"] == {"window_tokens_per_sequence": WINDOW, "needed_tokens": needed, "reply_tokens": floor,
                                  "turn": 1, "turns_done": 0, "stage": "send", "failure_passed_on": True,
                                  "passed_on_code": "context_budget_exhausted", "passed_on_kind": "resource"}
    counted = [(row["event_type"], failure_of(row)["code"]) for row in runner.debug_log.rows if failure_of(row)]
    assert counted == [("harness.model_tools.provider.failed", "context_budget_exhausted")], counted
    assert failure_mark.mark_of(refused.value) == ("context_budget_exhausted", "resource")
    assert len(_sent(seen)) == before  # nothing reached the engine


def test_a_counted_route_is_left_to_its_measured_check(tmp_path, engine, limits_root):
    port, _seen = engine("plain")
    runner = _runner(tmp_path / "counted", port, window=4096)
    request = _request("ctxfit2-counted", 2000, 3000)  # a little over this window as sent
    assert runner._wire_give_way("counted", "base", 1, request, counted_budget=object()) == (request, 0)
    # The same request on a route with no counted budget gives way, so the counted route's "unchanged" means something.
    lowered, by = runner._wire_give_way("estimated", "base", 1, request)
    assert by > 0 and lowered.max_output_tokens == 3000 - by >= MIN_FRESH_RESULT_REPLY_TOKENS


def test_codex3_the_count_is_of_the_request_as_sent_and_serves_the_send_check_too(tmp_path, engine, limits_root):
    port, seen = engine("plain")
    padding = _padding_at(tmp_path, port, 4292, WINDOW + 13)
    runner = _runner(tmp_path / "count", port)
    counted = []

    def count(request, **_kwargs):
        counted.append(request)
        return 9000  # the endpoint's count: room to spare, though the byte estimate is over

    runner.provider._prompt_token_counter = count
    before = len(_sent(seen))
    runner.run(_request("ctxfit2-count", padding, 4292))
    assert [request.stream for request in counted] == [True]  # once, of the request as sent
    assert _sent(seen)[before]["max_tokens"] == 4292  # the count decided: nothing lowered, and the send admitted it
    # Over by the count: on a 4,096 window, 700 + 3,000 + 512 is 116 over, and the reply goes down by exactly that.
    runner = _runner(tmp_path / "count-over", port, window=4096)
    runner.provider._prompt_token_counter = lambda request, **_kwargs: 700
    lowered, by = runner._wire_give_way("count-over", "base", 1, _request("ctxfit2-count", 2000, 3000))
    assert by == 116 and lowered.max_output_tokens == 3000 - 116


def test_codex3_a_reply_sized_by_the_endpoint_count_is_counted_once_as_sent(tmp_path):
    from agent_rocko.model_request_context import streams
    from .test_endpoint_reply_budget import measured_setup
    # The count of 7,000 sizes the whole requested reply (8,192) though the byte estimate is over: the give-way
    # needs that count, and reuses it instead of asking again.
    _env, _registry, provider, runner, request, _effects, _bodies, counted = measured_setup(tmp_path, 7000)
    runner.run(request)
    # One count, of the request as it is sent; the reply it sized is sent as it is.
    assert len(counted) == 1 and counted[0].stream is streams(provider.route) is True
    assert provider.requests[-1].max_output_tokens == 8192


def test_codex4_the_give_way_reads_no_whole_event_list(tmp_path, engine, limits_root):
    port, _seen = engine("plain")
    reads = []
    for give_way in (True, False):
        runner = _runner(tmp_path / f"reads-{give_way}", port)
        if not give_way:
            runner._wire_give_way = lambda run_id, base, turn, request, *args, **kwargs: (request, 0)
        original, count = runner._events, [0]

        def events(run_id, original=original, count=count):
            count[0] += 1
            return original(run_id)

        runner._events = events
        runner.run(_request("ctxfit2-reads", 3000, 1000))
        reads.append(count[0])
    assert reads[0] == reads[1]


def test_a_resumed_turn_sends_the_saved_lowered_reply(tmp_path, engine, limits_root):
    port, _seen = engine("plain")
    padding = _padding_at(tmp_path, port, 4292, WINDOW + 13)
    runner = _runner(tmp_path / "resume", port)
    sent = _recording(runner)
    runner.run(_request("ctxfit2-resume", padding, 4292))
    saved = [event for event in runner._events("ctxfit2-resume")
             if event.event_type == "mediated_model_turn.reply_gave_way"]
    assert len(saved) == 1 and saved[0].payload["max_output_tokens"] == 4279 and saved[0].payload["lowered_by"] == 13
    asked = dataclasses.replace(sent[0], max_output_tokens=4292)
    # A resume after the route's window changed still sends what was decided (a fresh decision would lower nothing).
    runner.provider.context_tokens = 2 * WINDOW
    base = saved[0].payload["base_request_sha256"]
    assert runner._wire_give_way("ctxfit2-resume", base, 1, asked) == (sent[0], 13)
    with pytest.raises(mediated_model_tools.MediatedModelToolTurnIndeterminate):
        runner._wire_give_way("ctxfit2-resume", base, 1, dataclasses.replace(asked, max_output_tokens=4300))


@pytest.mark.parametrize("form", [None, "template_off"])
def test_codex2_the_adapter_sends_exactly_the_body_the_check_estimates(tmp_path, engine, limits_root, form):
    port, seen = engine("plain")
    runner = _runner(tmp_path / f"shape-{form}", port)
    request = _request("ctxfit2-shape", 3000, 1000)
    if form is not None:
        runner.provider.thinking_forms = {"none": form}
        request = dataclasses.replace(request, reasoning_effort="none")
    _wire, body = send_shape(runner.provider, request)
    runner.provider.execute(request)
    assert _sent(seen)[-1]["bytes"] == len(body)
    payload = json.loads(body)
    assert payload["stream_options"] == {"include_usage": True}
    assert ("chat_template_kwargs" in payload) is (form is not None)


def test_the_shared_count_memo_holds_under_many_threads(monkeypatch):
    import threading
    import time
    from agent_rocko import model_provider
    route = ModelRoute("agent-rocko-local", "http://127.0.0.1:9/v1", "m", "local_only")
    errors, start, largest = [], threading.Barrier(8), [0]

    class Slow(dict):
        """The memo, pausing inside its size check: the moment another thread's write would slip in without the
        lock (two writers both see room, both add) is held open long enough to happen every run."""
        def __len__(self):
            size = dict.__len__(self)
            time.sleep(0.0002)
            return size

        def __setitem__(self, key, value):
            dict.__setitem__(self, key, value)
            largest[0] = max(largest[0], dict.__len__(self))

    monkeypatch.setattr(model_provider, "_PROMPT_COUNTS", Slow())

    def hammer(worker):
        start.wait()
        try:
            for i in range(150):
                request = _request(f"memo-{worker}-{i}", i % 7, 100)
                model_provider.remember_prompt_count(route, request, i)
                if i % 2:
                    model_provider.recall_prompt_count(route, request)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    threads = [threading.Thread(target=hammer, args=(worker,)) for worker in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert errors == [] and largest[0] == 64  # filled, and never over
    # remember never raises into the turn, even for a request it can't key.
    model_provider.remember_prompt_count(route, object(), 1)
