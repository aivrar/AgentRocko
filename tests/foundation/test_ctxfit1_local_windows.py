"""ctxfit1: a local model's window, read at run time and kept to on the call path. A stand-in engine in its own process
speaks the OpenAI chat API (streamed, as AR sends it) and plays the model: it calls a tool whose result is far larger
than a small window, then reads the archived result back page by page to its end. Windows of 4K and 8K per sequence,
a 2-sequence split read from llama.cpp's /props, the plain-words refusal before any call, the LM Studio tools check,
and the load refusal's words."""
import dataclasses
import json
import subprocess
import sys
import textwrap
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import model_call_watch, model_request_context
from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor, InferencePrivateClient
from agent_rocko.lm_studio_lifecycle import lmstudio_tools_probe
from agent_rocko.mediated_context_rollover import READ_TOOL_NAME
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter
from agent_rocko.route_tools import lmstudio_tools_key, tools_verdict
from .test_mediated_context_rollover import _registry
from .test_mediated_tool_execution import _environment, _turn_runner

SERVER = textwrap.dedent('''
    import json, re, sys
    from http.server import BaseHTTPRequestHandler, HTTPServer
    mode, seen = sys.argv[1], sys.argv[2]

    count = [0]
    reading = [None]

    def call(name, arguments):
        count[0] += 1
        return {"role": "assistant", "content": None, "tool_calls": [{"id": "call" + str(count[0]),
                "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    def act(body):
        if mode == "probe":
            return call("report_ready", {"status": "ready"})
        if mode == "plain":
            return {"role": "assistant", "content": "ready"}
        # Plays a careful model: one fixture call, then the archived result read page by page to its end. It reads
        # the newest tool message wherever it sits (AR may add a note after it), and the archive's result number
        # from whatever receipt carries it.
        tools = [m for m in body["messages"] if m["role"] == "tool"]
        if not tools:
            return call("fixture_operation", {"value": 1})
        try:
            payload = json.loads(tools[-1]["content"])
        except ValueError:
            payload = {}
        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, dict) and "total_characters" in result:
            if result.get("complete"):
                return {"role": "assistant", "content": "read to the end at " + str(result["offset"] + len(result["text"]))}
            return call("''' + READ_TOOL_NAME + '''", {"result": reading[0], "offset": result["next_offset"], "limit": 8192})
        if reading[0] is None:
            numbers = [int(n) for n in re.findall(r'"archived_result":\\s*\\{\\s*"result":\\s*(\\d+)', json.dumps(body["messages"]))]
            numbers += [int(n) for n in re.findall(r'\\\\"archived_result\\\\":\\s*\\{\\\\"result\\\\":\\s*(\\d+)', json.dumps(body["messages"]))]
            if numbers:
                reading[0] = numbers[-1]
                return call("''' + READ_TOOL_NAME + '''", {"result": reading[0], "offset": 0, "limit": 8192})
        return {"role": "assistant", "content": "the whole result came inline"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            body = json.loads(raw)
            message = act(body)
            with open(seen, "a", encoding="utf-8") as out:
                out.write(json.dumps({"bytes": len(raw), "max_tokens": body.get("max_tokens") or body.get("max_completion_tokens"),
                                      "tools": [t["function"]["name"] for t in body.get("tools", [])],
                                      "reply": message.get("content") or message["tool_calls"][0]["function"]["name"],
                                      "args": None if message.get("content") else message["tool_calls"][0]["function"]["arguments"],
                                      "messages": len(body["messages"])}) + chr(10))
            finish = "tool_calls" if message.get("tool_calls") else "stop"
            if not body.get("stream"):
                data = json.dumps({"id": "x", "object": "chat.completion", "model": body["model"],
                                   "choices": [{"index": 0, "message": message, "finish_reason": finish}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            delta = {"role": "assistant"}
            if message.get("tool_calls"):
                delta["tool_calls"] = [{"index": 0, **message["tool_calls"][0]}]
            else:
                delta["content"] = message["content"]
            chunks = [{"id": "x", "object": "chat.completion.chunk", "model": body["model"],
                       "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                      {"id": "x", "object": "chat.completion.chunk", "model": body["model"],
                       "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for chunk in chunks:
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\\n\\n")
            self.wfile.write(b"data: [DONE]\\n\\n")
            self.wfile.flush()
            self.close_connection = True

    server = HTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_address[1], flush=True)
    server.serve_forever()
''')


@pytest.fixture
def engine(tmp_path):
    children = []

    def start(mode):
        script = tmp_path / "engine.py"
        script.write_text(SERVER, encoding="utf-8")
        seen = tmp_path / f"seen-{mode}-{len(children)}.jsonl"
        child = subprocess.Popen([sys.executable, "-I", str(script), mode, str(seen)], stdout=subprocess.PIPE, text=True)
        children.append(child)
        return int(child.stdout.readline()), seen

    yield start
    for child in children:
        child.kill()
        child.wait(timeout=10)


@pytest.fixture
def limits_root(tmp_path):
    saved = list(model_request_context._LIMITS_ROOT)
    model_request_context.use_limits_root(tmp_path / "state")
    yield tmp_path / "state"
    model_request_context._LIMITS_ROOT[:] = saved


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def _sent(seen):
    return [json.loads(line) for line in seen.read_text(encoding="utf-8").splitlines()] if seen.exists() else []


def _local_runner(tmp_path, port, window, handler):
    environment = _environment(tmp_path)
    route = ModelRoute(environment.binding.route.provider_id, f"http://127.0.0.1:{port}/v1",
                       environment.binding.route.model, "local_only")
    environment = dataclasses.replace(environment, binding=dataclasses.replace(environment.binding, route=route))
    provider = OpenAICompatibleModelAdapter(environment.binding.route, context_tokens=window, timeout_seconds=60)
    runner, _ = _turn_runner(environment, provider, _registry(handler), max_turns=40)
    runner.debug_log = _Log()
    return runner


@pytest.mark.parametrize("window", [4096, 8192])
def test_b_an_oversized_result_is_archived_and_read_back_to_its_end_inside_the_window(tmp_path, engine, window):
    port, seen = engine("agent")
    text = "".join(f"line {index:05d} " + "x" * 40 + "\n" for index in range(1200))  # about 60 KB, far over the window
    runner = _local_runner(tmp_path, port, window, lambda _context, args: {"value": args["value"], "text": text})
    request = ModelRequest("ctxfit1-read-" + str(window), (
        ModelMessage("system", "Read the fixture result and report how far you read."),
        ModelMessage("user", "Call the fixture tool once, then read its whole result."),
    ), max_output_tokens=512, stream=False)
    try:
        result = runner.run(request)
    except Exception as error:
        pytest.fail(f"{error!r}; calls sent: {_sent(seen)}")
    sent = _sent(seen)
    reads = [row for row in sent if row["reply"] == READ_TOOL_NAME]
    # The pages cover the whole archived tool message (its JSON framing too), so the end is past the text's own end.
    end = int(result.final_result.content.removeprefix("read to the end at "))
    assert end >= len(text) and len(reads) >= 2
    assert all(row["bytes"] <= window * 3 for row in sent)  # every request within the window at AR's byte rate
    rows = [row for row in runner.debug_log.rows if row["event_type"] == "harness.model_tools.context.fresh_result_archived"]
    assert rows and rows[0]["durable"] is True, sorted({row["event_type"] for row in runner.debug_log.rows})
    details = rows[0]["details"]
    assert details["window_tokens"] == window and details["results"] == 1 and details["result_bytes"] > window * 3
    assert "line 0" not in json.dumps(rows[0])


def test_c_a_step_that_cannot_fit_is_refused_before_any_call_in_plain_words(tmp_path, engine):
    port, seen = engine("agent")
    runner = _local_runner(tmp_path, port, 4096, lambda _context, args: {"value": 1})
    request = ModelRequest("ctxfit1-too-big", (
        ModelMessage("system", "Rules. " + "Keep every rule. " * 1200),
        ModelMessage("user", "Do the step."),
    ), max_output_tokens=512, stream=False)
    with pytest.raises(ModelProviderError) as refused:
        runner.run(request)
    # The same code recovery, cooling and the person's words key on; plain words and whole numbers added.
    assert refused.value.code == "context_budget_exhausted"
    message = str(refused.value)
    assert "this model's window is 4096 tokens per sequence; this step needs about " in message
    needed = int(message.split("needs about ")[1].split(".")[0])
    assert needed > 4096 and "fewer sequences" in message
    rows = [row for row in runner.debug_log.rows
            if row["event_type"] == "harness.model_tools.context.local_window_too_small"]
    assert len(rows) == 1 and rows[0]["durable"] is True
    # C4: AR's own planning refused before any call, so this row is the one counted row of the refusal, with its
    # real code and fixed words, and the error raised carries its mark (failure_mark) for the rows above.
    from agent_rocko import failure_mark
    from agent_rocko.log_failure import failure_of
    from agent_rocko.mediated_model_tools import _WINDOW_WORDS
    assert rows[0]["details"] == {"window_tokens_per_sequence": 4096, "needed_tokens": needed, "failure": {
        "kind": "resource", "code": "context_budget_exhausted", "facts": {}, "words": _WINDOW_WORDS["first"]}}
    counted = [row["event_type"] for row in runner.debug_log.rows if failure_of(row)]
    assert counted == ["harness.model_tools.context.local_window_too_small"], counted
    assert failure_mark.mark_of(refused.value) == ("context_budget_exhausted", "resource")
    assert _sent(seen) == []  # nothing was sent


def test_c4_a_refusal_row_that_could_not_be_written_leaves_no_mark(tmp_path, engine):
    """C4: the mark is set only after the row's write returned; with no row the refusal stays unmarked (in doubt the
    rows above count it). What is raised is the same refusal."""
    from agent_rocko import failure_mark
    from agent_rocko.operation_debug_log import OperationDebugLogError
    port, _seen = engine("agent")
    runner = _local_runner(tmp_path, port, 4096, lambda _context, args: {"value": 1})
    real = runner.debug_log.emit

    def emit(**row):
        if row.get("event_type") == "harness.model_tools.context.local_window_too_small":
            raise OperationDebugLogError("the log cannot write")
        return real(**row)
    runner.debug_log.emit = emit
    request = ModelRequest("c4-unwritten", (
        ModelMessage("system", "Rules. " + "Keep every rule. " * 1200),
        ModelMessage("user", "Do the step."),
    ), max_output_tokens=512, stream=False)
    with pytest.raises(ModelProviderError) as refused:
        runner.run(request)
    assert refused.value.code == "context_budget_exhausted" and "this step needs about " in str(refused.value)
    assert failure_mark.mark_of(refused.value) is None


def test_a_a_two_sequence_split_is_read_from_props_and_logged_once(tmp_path):
    import http.server
    props = {"default_generation_settings": {"n_ctx": 4096}, "total_slots": 2}

    class Props(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            data = json.dumps(props).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = http.server.HTTPServer(("127.0.0.1", 0), Props)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        rows = []
        fake = SimpleNamespace(
            configuration=SimpleNamespace(engine="llama_cpp", capacity=2, request_context_tokens=8192,
                                          projector_binding=None, semantic_sha256="a" * 64),
            _client=InferencePrivateClient(port=server.server_address[1], served_model_id="m"),
            _context_row_generation=None, _emit=lambda **row: rows.append(row))
        fake._context_row = lambda *args: InferenceModelWorkerSupervisor._context_row(fake, *args)
        InferenceModelWorkerSupervisor._read_context(fake, 3)
        InferenceModelWorkerSupervisor._read_context(fake, 3)  # a second readback of the same generation: no row
        assert fake._context_readback["request_context_tokens"] == 4096  # the server's per-sequence number, not 8192
        assert len(rows) == 1 and rows[0]["event_type"] == "inference.worker.context_read" and rows[0]["durable"]
        assert rows[0]["details"] == {"engine": "llama_cpp", "source": "props", "server_window": 4096,
                                      "server_window_is": "per_sequence", "sequences": 2,
                                      "request_context_tokens": 4096, "generation": 3,
                                      "configuration_sha256": "a" * 64}
        fake.configuration.engine = "vllm"
        InferenceModelWorkerSupervisor._read_context(fake, 4)
        assert rows[-1]["details"]["source"] == "configured" and rows[-1]["details"]["server_window"] is None
        assert rows[-1]["details"]["request_context_tokens"] == 8192
    finally:
        server.shutdown()


def _snapshot(context=8192, parallel=2, unified=True):
    return {"modelKey": "lab-model", "instanceReference": "ref-1", "context_length": context,
            "displayName": "Lab", "load_config": {"maxParallelPredictions": parallel, "useUnifiedKvCache": unified}}


class _Management:
    def __init__(self, port, snapshot):
        self.endpoint = f"http://127.0.0.1:{port}"
        self.api_endpoint = self.endpoint
        self.snapshot = snapshot
        self.transport = None

    def inspect(self, instance_id, cancellation=None):
        return dict(self.snapshot)


def _lifecycle(tmp_path, management, capacity=1):
    from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle
    life = LMStudioLifecycle(tmp_path / "state", management, None, "test-owner")
    life._external["inst-1"] = {"instance_id": "inst-1", "state": "ready", "snapshot": dict(management.snapshot),
                                "inference_capacity": capacity}
    return life


@pytest.mark.parametrize("mode, expected", [("probe", ("probe_called_tool", "called_tool")),
                                             ("plain", (None, "plain_text"))])
def test_d_lm_studio_routes_get_the_same_tools_check_through_their_own_endpoint(engine, mode, expected, tmp_path):
    port, seen = engine(mode)
    life = _lifecycle(tmp_path, _Management(port, _snapshot()))
    assert lmstudio_tools_probe(life.executor("inst-1"), life._stop) == expected
    sent = _sent(seen)
    assert len(sent) == 1 and sent[0]["tools"] == ["report_ready"]


def test_d_the_probe_holds_a_slot_like_any_request_and_waits_in_line(engine, tmp_path):
    """Codex finding 2: counted in the load's slots (an unload is refused while it runs) and in the route's line."""
    import threading
    port, seen = engine("probe")
    life = _lifecycle(tmp_path, _Management(port, _snapshot()))
    held = threading.Event()
    real = life.executor("inst-1")
    during = {}
    original = real.adapter.execute

    def slow(request, **kwargs):
        during["active"] = life._active.get("inst-1")
        return original(request, **kwargs)
    probe_executor = life.executor("inst-1")
    probe_executor.adapter.execute = slow
    assert lmstudio_tools_probe(probe_executor, life._stop)[0] == "probe_called_tool"
    assert during["active"] == 1 and life._active.get("inst-1") is None  # counted while it ran, released after
    # A single-slot load already serving a real request: the probe waits its turn, then runs.
    life._active["inst-1"] = 1
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("r", lmstudio_tools_probe(
        life.executor("inst-1"), life._stop)))
    thread.start()
    thread.join(1.0)
    assert thread.is_alive() and life.route_line.waiting("inst-1") == 1 and len(_sent(seen)) == 1
    life._active.pop("inst-1")
    life.route_line.released()
    thread.join(10)
    assert result["r"][0] == "probe_called_tool" and len(_sent(seen)) == 2


def test_d_an_answer_from_a_load_replaced_during_the_check_is_not_kept(engine, limits_root, tmp_path):
    """Codex finding 2: the identity is checked again before keeping; a replaced load discards the answer."""
    from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle
    port, seen = engine("probe")
    management = _Management(port, _snapshot())
    life = _lifecycle(tmp_path, management)
    original = LMStudioLifecycle.executor

    def replaced_while_running(self, instance_id, **kwargs):
        executor = original(self, instance_id, **kwargs)
        inner = executor.adapter.execute

        def run(request, **kw):
            answer = inner(request, **kw)
            self._external["inst-1"]["snapshot"] = dict(_snapshot(), instanceReference="ref-2")
            return answer
        executor.adapter.execute = run
        return executor
    log = _Log()
    model_call_watch.use_log(log)
    try:
        life.executor = replaced_while_running.__get__(life)
        life._learn_tools("inst-1", _snapshot())
        assert len(_sent(seen)) == 1
        assert tools_verdict(limits_root, lmstudio_tools_key(_snapshot(), management.endpoint)[0]) is None
        row = [r for r in log.rows if r["event_type"] == "inference.worker.tools_probed"][0]
        assert row["details"]["verdict"] == "unknown" and row["details"]["seen"] == "load_changed"
    finally:
        model_call_watch.use_log(None)


def test_d_two_lm_studio_servers_do_not_share_an_answer():
    """Codex finding 3: the server is in the key (hashed; no address is written)."""
    one = lmstudio_tools_key(_snapshot(), "http://127.0.0.1:1234")
    two = lmstudio_tools_key(_snapshot(), "http://10.0.0.2:1234")
    assert one[0] != two[0] and "1234" not in one[0] + one[1]
    assert lmstudio_tools_key(_snapshot(), "") is None


def test_d_the_answer_is_kept_per_load_and_asked_again_when_its_options_change(engine, limits_root, tmp_path):
    from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle
    port, seen = engine("probe")
    log = _Log()
    model_call_watch.use_log(log)
    try:
        management = _Management(port, _snapshot())
        life = _lifecycle(tmp_path, management)
        life._learn_tools("inst-1", _snapshot())
        key = lmstudio_tools_key(_snapshot(), management.endpoint)[0]
        assert tools_verdict(limits_root, key)["agent_tools"] == "yes"
        life._learn_tools("inst-1", _snapshot())  # the same load: no second check
        assert len(_sent(seen)) == 1
        changed = _snapshot(context=16384)
        assert lmstudio_tools_key(changed, management.endpoint)[0] != key
        management.snapshot = changed
        life._external["inst-1"]["snapshot"] = dict(changed)
        life._learn_tools("inst-1", changed)
        assert len(_sent(seen)) == 2
        probes = [row for row in log.rows if row["event_type"] == "inference.worker.tools_probed"]
        assert [row["details"]["verdict"] for row in probes] == ["yes", "yes"]
        assert "127.0.0.1" not in json.dumps(probes) and "lab-model" not in json.dumps(probes)
        text = (limits_root / "gateway" / "route-tools.json").read_text(encoding="utf-8")
        assert "lab-model" not in text
    finally:
        model_call_watch.use_log(None)


def test_d_the_lm_studio_context_row_says_what_lm_studio_reported_and_what_ar_uses():
    from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle
    log = _Log()
    model_call_watch.use_log(log)
    try:
        fake = SimpleNamespace(_learn_tools=lambda *args: None, management=SimpleNamespace(endpoint="http://h:1"))
        LMStudioLifecycle._observe_load(fake, "inst-1", _snapshot(context=32768, parallel=2), "load")
        row = log.rows[0]
        assert row["event_type"] == "inference.worker.context_read" and row["durable"] is True
        details = row["details"]
        assert (details["server_window"], details["server_window_is"], details["sequences"],
                details["request_context_tokens"], details["source"]) == (
            32768, "shared_by_sequences", 2, 16384, "lm_studio_sdk")
    finally:
        model_call_watch.use_log(None)


def test_the_load_refusal_says_how_to_get_a_reviewed_plan():
    from agent_rocko.component_application_services import ApplicationServiceError, _fleet_sha256, _LOAD_PLAN_HINT
    with pytest.raises(ApplicationServiceError) as refused:
        _fleet_sha256(None, "reviewed_plan_sha256", hint=_LOAD_PLAN_HINT)
    assert str(refused.value) == ("reviewed_plan_sha256 must be bounded text; call load_plan first and pass its "
                                  "plan_sha256 here")
    with pytest.raises(ApplicationServiceError) as other:
        _fleet_sha256("x", "other_sha256")
    assert str(other.value) == "other_sha256 must be lowercase SHA-256"


def _history():
    from agent_rocko.mediated_context_rollover import READ_TOOL_NAME as READ
    rows = [{"role": "system", "content": "rules"}, {"role": "user", "content": "task"}]

    def group(call_id, name, arguments, result):
        rows.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]})
        rows.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(
            {"receipt": {"id": call_id}, "status": "succeeded", "result": result})})

    group("c1", "fixture_operation", {"value": 1}, {"text": "big " * 50})
    for n, start in enumerate((0, 100, 200)):
        group(f"r{n}", READ, {"result": 1, "offset": start, "limit": 100},
              {"offset": start, "text": "y" * 100, "next_offset": start + 100, "total_characters": 400, "complete": False})
    group("c2", "fixture_operation", {"value": 2}, {"text": "other"})
    group("r9", READ, {"result": 1, "offset": 300, "limit": 100},
          {"offset": 300, "text": "y" * 100, "next_offset": None, "total_characters": 400, "complete": True})
    return rows


def test_fold_changes_only_the_consecutive_reads_of_one_result_at_any_window():
    from agent_rocko.mediated_context_rollover import _exchange_projection, eligible_indexes
    rows = _history()
    indexes = [i for i in eligible_indexes(rows, 2) if i < len(rows) - 2]  # every finished group but the newest
    old, old_archived = _exchange_projection(rows, 2, indexes, 43)
    new, new_archived = _exchange_projection(rows, 2, indexes, 44)
    assert old_archived.keys() == new_archived.keys()  # every exchange still archived under its own number
    folded = [r for r in new if "folded_context_reads" in r["content"]]
    assert len(folded) == 1 and len(new) == len(old) - 2  # three read rows became one; nothing else
    fold = json.loads(folded[0]["content"])["folded_context_reads"]
    assert (fold["result"], fold["view"], fold["reads"], fold["ranges"], fold["characters_read"],
            fold["next_offset"]) == (1, "auto", 3, [[0, 300]], 300, 300)
    assert "yyy" not in folded[0]["content"]  # no page text
    i = new.index(folded[0])
    assert new[:i] == old[:i] and new[i + 1:] == old[i + 3:]  # every other row is byte-identical


def _reads(groups):
    from agent_rocko.mediated_context_rollover import READ_TOOL_NAME as READ
    rows = [{"role": "system", "content": "rules"}, {"role": "user", "content": "task"}]
    for n, (arguments, start) in enumerate(groups):
        rows.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"r{n}", "type": "function", "function": {"name": READ, "arguments": json.dumps(arguments)}}]})
        rows.append({"role": "tool", "tool_call_id": f"r{n}", "content": json.dumps({
            "receipt": {"id": f"r{n}"}, "status": "succeeded", "result": {
                "offset": start, "text": "y" * 100, "next_offset": start + 100, "total_characters": 400,
                "complete": False}})})
    rows.append({"role": "assistant", "content": "", "tool_calls": [
        {"id": "z", "type": "function", "function": {"name": "fixture_operation", "arguments": "{}"}}]})
    rows.append({"role": "tool", "tool_call_id": "z", "content": json.dumps({"receipt": {"id": "z"}, "status": "succeeded",
                                                                              "result": {"text": "newest"}})})
    return rows


@pytest.mark.parametrize("second", [{"view": "task_source"}, {"view": "exchange"}])
def test_fold_never_merges_reads_of_another_namespace_or_view(second):
    """Codex finding 1: the same number in the task-source namespace, or another view of the same result, is another
    text: it is never merged, and each fold row names its view in the reader's own words."""
    from agent_rocko.mediated_context_rollover import _exchange_projection, eligible_indexes
    rows = _reads([({"result": 1, "offset": 0, "limit": 100}, 0),
                   ({"result": 1, "offset": 100, "limit": 100}, 100),
                   ({"result": 1, "offset": 200, "limit": 100, **second}, 200)])
    indexes = [i for i in eligible_indexes(rows, 2) if i < len(rows) - 2]  # every finished group but the newest
    projected, _ = _exchange_projection(rows, 2, indexes, 44)
    folds = [json.loads(r["content"])["folded_context_reads"] for r in projected
             if "folded_context_reads" in r["content"]]
    assert [(f["result"], f["view"], f["ranges"]) for f in folds] == [
        (1, "auto", [[0, 200]]), (1, second["view"], [[200, 300]])]


def _catalog_page(context, **arguments):
    from .test_compact_tool_discovery import catalog, page
    return page(catalog(43), context, **arguments)


def _page_bytes(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode())


def test_f5_no_room_is_todays_page_and_room_never_raises_the_16k_bound(tmp_path):
    from .test_mediated_discovery_versions import _context
    context = _context(tmp_path)
    today = _catalog_page(context, limit=64)
    assert 0 < len(today["tools"]) < today["match_count"] and _page_bytes(today) <= 16 * 1024  # 16 KiB cut it
    huge = _catalog_page(dataclasses.replace(context, result_page_bytes=10 ** 9), limit=64)
    assert huge == today  # a larger room never lifts the bound


def test_f5_a_small_room_gives_fewer_whole_rows_and_never_an_empty_page(tmp_path):
    from .test_mediated_discovery_versions import _context
    context = _context(tmp_path)
    today = _catalog_page(context, limit=64)
    small = _catalog_page(dataclasses.replace(context, result_page_bytes=3000), limit=64)
    assert 1 <= len(small["tools"]) < len(today["tools"])
    assert small["tools"] == today["tools"][:len(small["tools"])]  # whole rows, same order
    assert small["next_offset"] == len(small["tools"])  # paging goes on from there
    one = _catalog_page(dataclasses.replace(context, result_page_bytes=1), limit=64)
    assert len(one["tools"]) == 1 and one["next_offset"] == 1  # floor: one row while rows remain


def test_f5_the_room_is_never_read_from_arguments(tmp_path):
    from .test_compact_tool_discovery import catalog
    from .test_mediated_discovery_versions import _context
    context = _context(tmp_path)
    registry = catalog(43)
    row = next(r for r in registry.manifest(context.routing_binding)["tools"] if r["tool_id"] == "tool.catalog_page")
    entry = registry.resolve(row["tool_id"], row["version"])
    # The schema refuses the field; and a handler handed it anyway still ignores it.
    with pytest.raises(Exception):
        entry.definition.validate_arguments({"limit": 64, "result_page_bytes": 1})
    assert entry.handler(context, {"limit": 64, "result_page_bytes": 1}) == _catalog_page(context, limit=64)
    carried = dataclasses.replace(context, result_page_bytes=3000)
    assert (entry.handler(carried, {"limit": 64, "result_page_bytes": 10 ** 9})
            == entry.handler(carried, {"limit": 64}))  # only the host's room counts


def test_f5_the_runner_derives_the_room_from_the_window_for_catalog_pages_only():
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner
    from agent_rocko.model_request_context import HTTP_CONTEXT_OVERHEAD_TOKENS, encode_http_model_request
    route = ModelRoute("lab", "http://127.0.0.1:9/v1", "m", "local_only")
    request = ModelRequest("r", (ModelMessage("system", "s" * 3000), ModelMessage("user", "u")), max_output_tokens=1024)
    messages = [*request.messages, ModelMessage("assistant", "calling")]
    fake = SimpleNamespace(context_tokens=8192, provider=SimpleNamespace(route=route))
    room = MediatedModelToolTurnRunner._discovery_page_bytes(fake, "tool.catalog_page", request, messages, 44)
    expected = ((8192 - 1024 - HTTP_CONTEXT_OVERHEAD_TOKENS) * 3 - len(encode_http_model_request(route, request))
                - len(json.dumps([{"role": "assistant", "content": "calling"}], ensure_ascii=False,
                                 separators=(",", ":")).encode()))
    assert abs(room - expected) <= 64  # the envelope's own framing only
    assert MediatedModelToolTurnRunner._discovery_page_bytes(fake, "tool.schema", request, messages, 44) is None
    # Codex finding 4: a run saved before v44 keeps today's bound when it resumes.
    assert MediatedModelToolTurnRunner._discovery_page_bytes(fake, "tool.catalog_page", request, messages, 43) is None
    fake.context_tokens = None
    assert MediatedModelToolTurnRunner._discovery_page_bytes(fake, "tool.catalog_page", request, messages, 44) is None
    fake.context_tokens = 2048  # a window already full: the floor, one row
    assert MediatedModelToolTurnRunner._discovery_page_bytes(fake, "tool.catalog_page", request, messages, 44) == 1


def test_the_lifecycle_refusal_says_how_to_confirm():
    import inspect
    from agent_rocko import lm_studio_application_service
    assert 'pass "confirmed": true with the same request' in inspect.getsource(lm_studio_application_service)
