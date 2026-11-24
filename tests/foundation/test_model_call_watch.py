"""The watcher: a stuck call ends soon, a working call isn't cut off, and Grok's stream reads like its old document."""
import json
import sys
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace

import pytest

from agent_rocko.model_call_watch import CLI_LIMITS, HOSTED_LIMITS, LOCAL_LIMITS, CallWatch, WatchLimits
from agent_rocko.model_http_control import HTTPExecutionControl, HTTPExecutionStopped
from agent_rocko.model_provider import ModelProviderError, OpenAICompatibleModelAdapter
from agent_rocko import native_cli_provider as native
from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter, _grok_result, _grok_stream_document
from .test_model_provider import RunningServer, _request, _route
from .test_native_cli_provider import _request as _cli_request


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


LIMITS = WatchLimits(first_event=30, quiet=120, thinking=200)


def watch(limits=LIMITS, **kwargs):
    clock = Clock()
    return CallWatch(limits, clock=clock, **kwargs), clock


def code(item):
    with pytest.raises(ModelProviderError) as stopped:
        item.check()
    return stopped.value.code if stopped.value.code != "timeout" else stopped.value.watch_reason


def test_a_call_with_no_sign_of_life_ends_at_the_first_limit():
    item, clock = watch()
    clock.now += 29.9
    item.check()
    clock.now += 0.1
    assert code(item) == "no_start"


def test_thinking_and_writing_each_count_as_life_and_quiet_ends_either():
    for report in ("thinking", "writing"):
        item, clock = watch()
        clock.now += 20
        getattr(item, report)()
        clock.now += 119.9
        item.check()
        getattr(item, report)()
        clock.now += 119.9
        item.check()
        clock.now += 0.1
        assert code(item) == "gone_quiet"


def test_a_keep_alive_passes_the_start_but_cannot_hold_a_stuck_call_open():
    item, clock = watch()
    clock.now += 10
    item.alive()
    clock.now += 100
    item.alive()
    item.check()
    clock.now += 19.9
    item.alive()
    item.check()
    clock.now += 0.2
    assert code(item) == "gone_quiet"


def test_a_local_route_may_say_nothing_for_minutes_until_it_starts():
    item, clock = watch(LOCAL_LIMITS)
    item.alive()
    clock.now += 900
    item.check()
    item.writing()
    clock.now += LOCAL_LIMITS.quiet
    assert code(item) == "gone_quiet"


def test_long_thinking_is_recorded_and_stops_only_when_switched_on():
    for stop in (False, True):
        item, clock = watch(WatchLimits(30, 1000, 200, stop_thinking=stop))
        item.thinking()
        clock.now += 200
        if stop:
            assert code(item) == "thinking_too_long"
        else:
            item.check()


def test_once_writing_the_thinking_limit_no_longer_applies():
    item, clock = watch(WatchLimits(30, 1000, 200, stop_thinking=True))
    item.writing()
    clock.now += 500
    item.check()


def test_the_state_is_reported_once_per_change_and_thinking_never_follows_writing():
    seen = []
    item, clock = watch(on_state=seen.append)
    item.thinking()
    item.thinking()
    item.writing()
    item.thinking()
    item.writing()
    assert seen == ["thinking", "writing"] and item.state == "writing" and item.has_text


def test_the_summary_holds_what_tunes_the_limits():
    item, clock = watch()
    clock.now += 2.5
    item.thinking()
    clock.now += 35
    item.thinking()
    clock.now += 4
    item.writing()
    clock.now += 1
    assert item.summary() == {"state": "writing", "seconds": 42.5, "first_event_seconds": 2.5,
                              "first_text_seconds": 41.5, "longest_gap_seconds": 35.0}


def test_a_call_that_waited_in_line_says_how_long():
    import threading
    from agent_rocko.model_provider import ModelRouteBusy
    from agent_rocko.route_call_line import RouteCallLine
    line, free, seen = RouteCallLine(), time.monotonic() + 0.3, []
    def call(entered):
        if time.monotonic() < free:
            raise ModelRouteBusy("full")
        entered()
        seen.append(CallWatch(CLI_LIMITS).summary())
        return "done"
    assert line.attempt("k", call=call, busy=ModelRouteBusy, cancellation=threading.Event()) == "done"
    assert 0.3 <= seen[0]["queue_seconds"] < 5
    assert line.attempt("k", call=call, busy=ModelRouteBusy) == "done" and seen[1]["queue_seconds"] < 0.1
    assert "queue_seconds" not in CallWatch(CLI_LIMITS).summary()  # Outside a line's call: no field.


def test_the_first_limits_sit_above_what_was_measured():
    for limits in (CLI_LIMITS, HOSTED_LIMITS):
        assert limits.first_event > 2.5 and limits.quiet > 35.0 and limits.thinking > 166.1
    assert LOCAL_LIMITS.first_event is None
    assert not any(limits.stop_thinking for limits in (CLI_LIMITS, HOSTED_LIMITS, LOCAL_LIMITS))


def test_the_http_deadline_is_a_backstop_for_a_call_with_no_text():
    still = HTTPExecutionControl(0.01, None, CallWatch(LIMITS))
    time.sleep(0.02)
    with pytest.raises(HTTPExecutionStopped):
        still.check()
    writing = CallWatch(LIMITS)
    writing.writing()
    moving = HTTPExecutionControl(0.01, None, writing)
    time.sleep(0.02)
    moving.check()
    assert moving.remaining() > 0


def test_a_watch_failure_reaches_the_caller_through_the_http_control():
    item, clock = watch()
    control = HTTPExecutionControl(60, None, item)
    clock.now += 31
    with pytest.raises(ModelProviderError) as stopped:
        control.check()
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "no_start"


def test_a_thought_after_text_still_counts_as_life():
    item, clock = watch()
    item.writing()
    clock.now += 100
    item.thinking()
    clock.now += 100
    item.check()
    assert item.state == "writing"


def test_a_visible_thinker_gets_the_thinking_limit_past_a_short_saved_limit():
    clock = Clock()
    item = CallWatch(WatchLimits(30, 1000, 200), clock=clock)
    item.thinking()
    clock.now += 150
    assert not item.past_backstop(item.started_at + 120)
    clock.now += 50
    assert item.past_backstop(item.started_at + 120)
    quiet = CallWatch(WatchLimits(30, 1000, 200), clock=clock)
    clock.now += 120
    assert quiet.past_backstop(quiet.started_at + 120)


def test_past_the_backstop_with_text_arriving_the_poll_stays_at_20_ms():
    writing = CallWatch(LIMITS)
    writing.writing()
    moving = HTTPExecutionControl(0.01, None, writing)
    time.sleep(0.02)
    assert moving.remaining() >= 0.02


def test_a_stop_is_a_timeout_and_says_which_limit():
    item, clock = watch()
    clock.now += 31
    with pytest.raises(ModelProviderError) as stopped:
        item.check()
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "no_start"


def _hosted(chunks, *, delay=0.0, stream=True):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(delay)
            body = b"".join(chunks)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


THOUGHT = b'data: {"model":"m","choices":[{"delta":{"reasoning_content":"hm"},"finish_reason":null}]}\n\n'
WORD = b'data: {"model":"m","choices":[{"delta":{"content":"hi"},"finish_reason":"stop"}],"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}\n\n'
DONE = b"data: [DONE]\n\n"
WHOLE = json.dumps({"model": "m", "choices": [{"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()


def test_a_chat_on_a_hosted_route_keeps_its_stream_in_order_and_says_what_it_is_doing():
    seen = []

    def strict(event):  # The rule `emit_stream_event` holds a chat to.
        assert event.sequence == len(seen) + 1
        seen.append(event)

    with RunningServer(_hosted((THOUGHT, THOUGHT, WORD, DONE))) as server:
        result = OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request(), on_stream_event=strict)
    assert result.content == "hi"
    assert [event.activity["label"] for event in seen if event.activity] == ["Thinking", "Writing"]


def test_a_route_with_no_reasoning_adds_nothing_to_its_stream():
    seen = []
    with RunningServer(_hosted((WORD, DONE))) as server:
        OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request(), on_stream_event=seen.append)
    assert not any(event.activity for event in seen)


def test_a_call_that_does_not_stream_gets_only_the_saved_limit(monkeypatch):
    monkeypatch.setattr("agent_rocko.model_call_watch.LOCAL_LIMITS", WatchLimits(0.05, 0.05, 0.05))
    from agent_rocko.model_request_context import learn_no_stream
    with RunningServer(_hosted((WHOLE,), delay=0.3, stream=False)) as server:
        route = _route(server)
        learn_no_stream(route)  # Source306: other calls are sent streaming; this route doesn't stream.
        result = OpenAICompatibleModelAdapter(route, api_key="k").execute(replace(_request(), stream=False))
    assert result.content == "hi"


def test_a_silent_streaming_call_ends_at_the_start_limit_not_the_saved_one(monkeypatch):
    monkeypatch.setattr("agent_rocko.model_call_watch.LOCAL_LIMITS", WatchLimits(0.05, 0.05, 0.05))
    started = time.monotonic()
    with RunningServer(_hosted((WORD, DONE), delay=1.0)) as server:
        with pytest.raises(ModelProviderError) as stopped:
            OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request())
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "no_start"
    assert time.monotonic() - started < 2


def test_a_reply_with_no_event_yet_passes_the_start_limit(monkeypatch):
    monkeypatch.setattr("agent_rocko.model_call_watch.LOCAL_LIMITS", WatchLimits(0.2, 5, 200))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.flush()
            time.sleep(0.5)
            self.wfile.write(WORD + DONE)

    with RunningServer(Handler) as server:
        assert OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request()).content == "hi"


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def test_a_finished_hosted_call_leaves_one_row(monkeypatch):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    with RunningServer(_hosted((THOUGHT, WORD, DONE))) as server:
        adapter = OpenAICompatibleModelAdapter(_route(server), api_key="k")
        adapter.execute(_request())
    assert len(log.rows) == 1
    assert log.rows[0]["correlation"]["model"] == adapter.route.model  # Source149: limits are checked per model.
    row = log.rows[0]
    assert row["durable"] is False and row["outcome"] == "completed" and row["correlation"]["provider_id"]
    assert row["details"]["stopped_by"] is None and row["details"]["first_text_seconds"] is not None


def test_a_hosted_call_the_watch_stopped_says_which_limit(monkeypatch):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    monkeypatch.setattr("agent_rocko.model_call_watch.LOCAL_LIMITS", WatchLimits(0.05, 0.05, 0.05))
    with RunningServer(_hosted((WORD, DONE), delay=1.0)) as server:
        with pytest.raises(ModelProviderError):
            OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request())
    watched = [row for row in log.rows if row["event_type"] == "model_call.watched"]
    assert [row["details"]["stopped_by"] for row in watched] == ["no_start"]
    assert watched[0]["outcome"] == "timeout"
    # thinkfit1 (c): this loopback route is local, so the stop also has its one durable row in plain words.
    stopped = [row for row in log.rows if row["event_type"] == "model_call.local_stopped"]
    assert len(stopped) == 1 and stopped[0]["durable"] is True and stopped[0]["details"]["stopped_by"] == "no_start"


def test_a_call_that_ran_out_its_saved_limit_says_so(monkeypatch):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    monkeypatch.setattr("agent_rocko.model_call_watch.LOCAL_LIMITS", WatchLimits(None, 100, 200))
    with RunningServer(_hosted((WORD, DONE), delay=2.0)) as server:
        with pytest.raises(ModelProviderError):
            OpenAICompatibleModelAdapter(_route(server), api_key="k", timeout_seconds=1).execute(_request())
    watched = [row for row in log.rows if row["event_type"] == "model_call.watched"]
    assert [row["details"]["stopped_by"] for row in watched] == ["saved_limit"]
    stopped = [row for row in log.rows if row["event_type"] == "model_call.local_stopped"]  # thinkfit1 (c)
    assert len(stopped) == 1 and stopped[0]["details"] == {
        "stopped_by": "saved_limit", "limit": 1, "limit_unit": "seconds", "seconds": stopped[0]["details"]["seconds"],
        "thinking_tokens": 0, "first_event_seconds": None,
        # STEP1-G review H10: the watched row of this call counted the stop; this readable row passes it on.
        "failure_passed_on": True, "passed_on_code": "timeout", "passed_on_kind": "clock"}
    assert stopped[0]["message"] == "The local model's call reached its time limit of 1 seconds."


def test_a_broken_log_cannot_fail_a_call(monkeypatch):
    class Broken:
        def emit(self, **_):
            raise OSError("disk full")

    monkeypatch.setattr("agent_rocko.model_call_watch._log", Broken())
    with RunningServer(_hosted((WORD, DONE))) as server:
        assert OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request()).content == "hi"


def lines(*rows):
    return "\n".join(json.dumps(row) for row in rows).encode() + b"\n"


STREAM = lines({"type": "available_commands", "tools": []}, {"type": "thought", "data": "I need"},
               {"type": "text", "data": '{"ty'}, {"type": "text", "data": 'pe":"assistant"}'},
               {"type": "usage", "usage": {"input_tokens": 9, "output_tokens": 7, "reasoning_tokens": 5}},
               {"type": "end", "stopReason": "end_turn", "structuredOutput": {"type": "assistant", "content": "", "calls": []},
                "usage": {"input_tokens": 9, "output_tokens": 7, "reasoning_tokens": 5}})


def process(stdout):
    return SimpleNamespace(stdout=stdout, stdout_lines=[(stdout, 1)], completed_monotonic_ns=2)


def test_the_stream_becomes_the_one_document_the_parser_reads():
    document = _grok_stream_document(STREAM)
    assert document["text"] == '{"type":"assistant"}' and document["stopReason"] == "end_turn"
    assert document["usage"]["reasoning_tokens"] == 5


def test_a_schema_answer_wins_over_the_text_around_it():
    stream = lines({"type": "text", "data": 'Here it is: {"type":"assistant"}'},
                   {"type": "end", "stopReason": "end_turn", "structuredOutput": {"type": "assistant"}, "usage": {}})
    assert _grok_result(process(stream), "grok-4.7").content == '{"type":"assistant"}'


def test_plain_text_with_no_schema_is_the_answer():
    stream = lines({"type": "text", "data": "Hello "}, {"type": "text", "data": "there"}, {"type": "end", "stopReason": "end_turn"})
    assert _grok_result(process(stream), "grok-4.7").content == "Hello there"


def test_a_stream_with_no_end_line_is_truncated_not_a_silent_empty_answer():
    with pytest.raises(ModelProviderError) as stopped:
        _grok_stream_document(lines({"type": "text", "data": "partial"}))
    assert stopped.value.code == "truncated_response"


def test_a_failed_end_line_keeps_its_old_meaning():
    with pytest.raises(ModelProviderError) as stopped:
        _grok_result(process(lines({"type": "end", "stopReason": "failed"})), "grok-4.7")
    assert stopped.value.code == "provider_failed"


def grok(tmp_path, monkeypatch, program, *, limits, timeout=5):
    """A real child process in the place of the Grok CLI, so the whole loop runs."""
    monkeypatch.setattr(native, "CLI_LIMITS", limits)
    value = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path, timeout_seconds=timeout)
    monkeypatch.setattr(value, "_command", lambda *_: [sys.executable, "-c", "import json,time\n" + program])
    return value


def say(kind, data="x"):
    return f"print(json.dumps({{'type':{kind!r},'data':{data!r}}}),flush=True)\n"


FINISH = "print(json.dumps({'type':'end','stopReason':'end_turn'}),flush=True)\n"


@pytest.mark.parametrize("stream", [True, False])
def test_a_grok_process_that_says_nothing_ends_at_the_start_limit(tmp_path, monkeypatch, stream):
    started = time.monotonic()
    value = grok(tmp_path, monkeypatch, "time.sleep(30)\n", limits=WatchLimits(0.3, 100, 200))
    with pytest.raises(ModelProviderError) as stopped:
        value.execute(_cli_request(stream=stream), on_stream_event=(lambda _: None) if stream else None)
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "no_start"
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("stream", [True, False])
def test_a_grok_process_that_stops_mid_thought_ends_by_going_quiet(tmp_path, monkeypatch, stream):
    started = time.monotonic()
    value = grok(tmp_path, monkeypatch, say("thought") + "time.sleep(30)\n", limits=WatchLimits(30, 0.3, 200))
    with pytest.raises(ModelProviderError) as stopped:
        value.execute(_cli_request(stream=stream), on_stream_event=(lambda _: None) if stream else None)
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "gone_quiet"
    assert time.monotonic() - started < 3


def test_a_grok_process_writing_past_its_saved_limit_is_not_cut_off(tmp_path, monkeypatch):
    body = (say("text", "a") + "time.sleep(0.3)\n") * 6 + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(30, 5, 200), timeout=1)
    assert value.execute(_cli_request(stream=False)).content == "a" * 6


def test_a_grok_process_thinking_past_its_saved_limit_is_not_cut_off(tmp_path, monkeypatch):
    body = (say("thought") + "time.sleep(0.3)\n") * 6 + say("text", "done") + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(30, 5, 10), timeout=1)
    assert value.execute(_cli_request(stream=False)).content == "done"


def test_a_grok_process_that_is_up_but_slow_to_think_is_not_called_dead(tmp_path, monkeypatch):
    started = "print(json.dumps({'type':'available_commands','tools':[]}),flush=True)\n"
    body = started + "time.sleep(0.8)\n" + say("thought") + say("text", "done") + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(0.3, 5, 10))
    assert value.execute(_cli_request(stream=False)).content == "done"


@pytest.mark.parametrize("stream,stopped", [(False, True), (True, False)])
def test_only_a_worker_is_stopped_for_thinking_too_long(tmp_path, monkeypatch, stream, stopped):
    body = (say("thought") + "time.sleep(0.2)\n") * 5 + say("text", "done") + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(30, 5, 0.4), timeout=5)
    callback = (lambda _: None) if stream else None
    if stopped:
        with pytest.raises(ModelProviderError) as caught:
            value.execute(_cli_request(stream=stream), on_stream_event=callback)
        assert caught.value.code == "timeout" and caught.value.watch_reason == "thinking_too_long"
    else:
        assert value.execute(_cli_request(stream=stream), on_stream_event=callback).content == "done"


def test_grok_shows_the_state_only_to_a_caller_that_asked_for_a_stream(tmp_path, monkeypatch):
    seen = []
    body = say("thought") + say("text", "done") + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(30, 5, 10))
    value.execute(_cli_request(stream=True), on_stream_event=seen.append)
    assert [event.activity["label"] for event in seen if event.activity] == ["Thinking", "Writing"]


def codex(tmp_path, monkeypatch, program, *, limits, timeout=5):
    """A real child process in the place of the Codex CLI, so the whole loop runs."""
    monkeypatch.setattr(native, "CLI_LIMITS", limits)
    value = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path, timeout_seconds=timeout)
    monkeypatch.setattr(value, "_command", lambda *_: [sys.executable, "-c", "import json,sys,time\nsys.stdin.read()\n" + program])
    return value


def item(kind, text="x"):
    return f"print(json.dumps({{'type':'item.completed','item':{{'type':{kind!r},'text':{text!r}}}}}),flush=True)\n"


CODEX_END = "print(json.dumps({'type':'turn.completed','usage':{'input_tokens':3,'output_tokens':2}}),flush=True)\n"


def test_a_codex_call_that_keeps_working_is_watched_and_not_cut_off(tmp_path, monkeypatch):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    body = "time.sleep(0.8)\n" + item("reasoning") + "time.sleep(0.8)\n" + item("agent_message", "done") + CODEX_END
    value = codex(tmp_path, monkeypatch, body, limits=WatchLimits(1.5, 1.5, 10))
    assert value.execute(_cli_request(stream=False)).content == "done"
    row, = log.rows
    assert row["outcome"] == "completed" and row["details"]["stopped_by"] is None
    assert row["details"]["state"] == "writing" and row["details"]["first_text_seconds"] >= 1.5
    assert row["details"]["first_event_seconds"] < row["details"]["first_text_seconds"] - 0.5  # The reasoning item.
    assert "would_stop" not in row["details"]  # Source145: the watch stops Codex now, so nothing is only recorded.


@pytest.mark.parametrize("work, limits", [
    # Reasoning keeps arriving past the thinking limit: Codex's answer comes only when its turn ends.
    (("time.sleep(0.25)\n" + item("reasoning")) * 5, WatchLimits(1.5, 0.6, 0.5)),
    # Commands keep arriving past the quiet limit, with no reasoning between them.
    (item("reasoning") + ("time.sleep(0.25)\n" + item("command_execution")) * 5, WatchLimits(1.5, 0.6, 10)),
], ids=["reasoning-past-thinking-limit", "commands-past-quiet-limit"])
def test_a_long_codex_worker_turn_that_keeps_working_is_not_stopped(tmp_path, monkeypatch, work, limits):
    # Source147 (auditor 163553 item 1).
    body = work + "time.sleep(0.25)\n" + item("agent_message", "done") + CODEX_END
    value = codex(tmp_path, monkeypatch, body, limits=limits)
    started = time.monotonic()
    assert value.execute(_cli_request(stream=False)).content == "done"
    assert time.monotonic() - started >= 1.25


def claude(tmp_path, monkeypatch, program, *, limits, timeout=5):
    """A real child process in the place of the Claude worker, so the whole loop runs."""
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    monkeypatch.setattr(native, "CLI_LIMITS", limits)
    value = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                  timeout_seconds=timeout)
    monkeypatch.setattr(value, "_command", lambda *_: [sys.executable, "-c", "import json,sys,time\nsys.stdin.read()\n" + program])
    return value


def claude_result():
    from .test_claude_sdk_provider import messages, worker
    value, _ = worker(messages())
    return f"print({json.dumps(json.dumps(value, separators=(',', ':')))},flush=True)\n"


def stage(name):
    return f"print(json.dumps({{'type':'progress','stage':{name!r}}},separators=(',',':')),flush=True)\n"


def test_a_claude_call_that_keeps_working_is_watched_and_not_cut_off(tmp_path, monkeypatch):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    body = "time.sleep(0.8)\n" + stage("thinking") + "time.sleep(0.8)\n" + stage("writing") + claude_result()
    value = claude(tmp_path, monkeypatch, body, limits=WatchLimits(1.5, 1.5, 10))
    assert value.execute(_cli_request(stream=False)).content == "Exact answer"
    row, = log.rows
    assert row["correlation"]["provider_id"] == "anthropic.claude-sdk"
    assert row["outcome"] == "completed" and row["details"]["stopped_by"] is None
    assert row["details"]["state"] == "writing" and row["details"]["first_text_seconds"] >= 1.5
    assert row["details"]["first_event_seconds"] < row["details"]["first_text_seconds"] - 0.5  # The thinking line.
    assert "would_stop" not in row["details"]  # Source145: the watch stops Claude now.


@pytest.mark.parametrize("forged", ["{'type':'progress','stage':'done'}", "{'type':'note','text':'x'}"])
def test_a_claude_line_before_the_result_that_is_not_progress_fails_the_call(tmp_path, monkeypatch, forged):
    body = f"print(json.dumps({forged}),flush=True)\n" + claude_result()
    value = claude(tmp_path, monkeypatch, body, limits=WatchLimits(30, 30, 30))
    with pytest.raises(ModelProviderError) as failed:
        value.execute(_cli_request(stream=False))
    assert failed.value.code == "invalid_response"


@pytest.mark.parametrize("route, before, reason", [
    ("codex", "", "no_start"),
    # P135L's stall: Codex printed its start line, then nothing until the saved limit (Source145).
    ("codex", "print(json.dumps({'type':'thread.started','thread_id':'t'}),flush=True)\n", "gone_quiet"),
    ("claude", "", "no_start"),
])
def test_a_stalled_codex_or_claude_process_ends_at_the_watch_limit_not_the_saved_one(tmp_path, monkeypatch, route,
                                                                                     before, reason):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    value = (codex if route == "codex" else claude)(tmp_path, monkeypatch, before + "time.sleep(30)\n",
                                                    limits=WatchLimits(0.4, 0.4, 200), timeout=30)
    started = time.monotonic()
    with pytest.raises(ModelProviderError) as stopped:
        value.execute(_cli_request(stream=False))
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == reason
    assert time.monotonic() - started < 5  # Not the 30 s saved limit.
    row, = log.rows
    assert row["details"]["stopped_by"] == reason


def test_only_a_bound_codex_turn_is_host_only_and_its_command_says_why(tmp_path):
    value = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    assert value.host_only_exchange is False
    bound = value.bind_mediated()
    assert bound.host_only_exchange is True
    command = bound._command(_cli_request(), None)
    assert command[command.index("--sandbox") + 1] == "read-only"
    for flag in ('web_search="disabled"', "features.multi_agent=false", "features.shell_tool=false",
                 "features.apps=false", "features.plugins=false", "features.goals=false"):
        assert flag in command


def test_a_record_only_watch_never_raises_and_keeps_the_first_limit_it_passed():
    value, clock = watch(replace(LIMITS, enforce=False, stop_thinking=True))
    clock.now = 500
    value.check()
    value.check()
    assert value.would_stop == "no_start" and value.summary()["would_stop"] == "no_start"
    assert not value.past_backstop(501) and value.past_backstop(500)
    assert "would_stop" not in watch()[0].summary()  # An enforcing watch's row is unchanged.


def test_a_grok_call_leaves_one_row_whichever_way_it_ends(tmp_path, monkeypatch):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    value = grok(tmp_path, monkeypatch, say("text", "done") + FINISH, limits=WatchLimits(30, 5, 10))
    value.execute(_cli_request(stream=False))
    value = grok(tmp_path, monkeypatch, "time.sleep(30)\n", limits=WatchLimits(0.3, 100, 200))
    with pytest.raises(ModelProviderError):
        value.execute(_cli_request(stream=False))
    assert [row["details"]["stopped_by"] for row in log.rows] == [None, "no_start"]
    assert [row["outcome"] for row in log.rows] == ["completed", "timeout"]
    assert [row["correlation"]["model"] for row in log.rows] == [value.route.model] * 2  # Source149.
