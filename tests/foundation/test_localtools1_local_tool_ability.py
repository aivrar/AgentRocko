"""localtools1: what AR knows of a model's tool calling. AR's own start options give a firm "no"; else one small tools
check after a local model's start, through a real loopback server in its own process, run after the lifecycle lock
within what is left of the start's budget. Only "yes" or a server's refusal of the tools field itself is kept, in its
own file (gateway/route-tools.json); anything else is "unknown". An endpoint's model list flags go in the same file,
keyed by the full endpoint, and a withdrawn flag is removed. Routes carry the answer; only a firm "no" is refused; a
picture step takes a local route only on a kept "yes". Tests named F1..F8 catch the fault of that review finding."""
import json
import subprocess
import sys
import textwrap
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import model_request_context
from agent_rocko.cli_job_fabric import mediated_image_routes
from agent_rocko.endpoint_model_discovery import _keep_tool_flags
from agent_rocko.endpoint_model_pool import _endpoint_route_tools
from agent_rocko.inference_model_fleet import local_route_tools
from agent_rocko.inference_model_worker import (
    TOOLS_PROBE_MARGIN_SECONDS, InferenceModelWorkerSupervisor, InferencePrivateClient, local_tool_gate,
)
from agent_rocko.inference_team_specs import normalize_inference_model_routes
from agent_rocko.model_provider import ModelRoute
from agent_rocko.model_route_selection import AgentToolsUnsupported, require_agent_tool_support
from agent_rocko.route_limits import learned_key, learned_limits, record_learned
from agent_rocko.route_tools import (
    MAX_TOOLS_ENTRIES, TOOLS_REASONS, endpoint_tools_key, local_tools_key, record_tools, tools_verdict,
)

SERVER = textwrap.dedent('''
    import json, sys, time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    mode, seen = sys.argv[1], sys.argv[2]

    def reply(message, finish="stop"):
        return {"choices": [{"index": 0, "message": message, "finish_reason": finish}]}

    CALL = {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function",
            "function": {"name": "report_ready", "arguments": json.dumps({"status": "ready"})}}]}
    BAD = {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function",
           "function": {"name": "report_ready", "arguments": "status=ready"}}]}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            with open(seen, "a", encoding="utf-8") as out:
                out.write(json.dumps({"path": self.path, "body": json.loads(body)}) + chr(10))
            if mode == "slow":
                time.sleep(5)
            if mode == "drip":  # headers at once, then one byte each half second, well past 15 seconds
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "100")
                self.end_headers()
                for _ in range(100):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.5)
                return
            status, payload = {
                "call": (200, reply(CALL)),
                "plain": (200, reply({"role": "assistant", "content": "ready"})),
                "bad": (200, reply(BAD)),
                "cut": (200, reply({"role": "assistant", "content": ""}, finish="length")),
                "small": (400, {"error": {"message": "This model's maximum context length is 256 tokens.",
                                          "type": "BadRequestError", "param": None, "code": 400}}),
                "refuse_tools": (400, {"error": {"message": "tools are not supported by this model",
                                                 "type": "invalid_request_error", "param": "tools"}}),
                "refuse_words": (400, {"error": "tools are not supported"}),
                "broken": (500, {"error": "server error"}),
                "slow": (200, reply(CALL)),
            }[mode]
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_address[1], flush=True)
    server.serve_forever()
''')


@pytest.fixture
def engine(tmp_path):
    """A stand-in engine: a real child process serving /v1/chat/completions on loopback."""
    children = []

    def start(mode):
        script = tmp_path / "engine.py"
        script.write_text(SERVER, encoding="utf-8")
        seen = tmp_path / f"seen-{mode}-{len(children)}.jsonl"
        child = subprocess.Popen([sys.executable, "-I", str(script), mode, str(seen)], stdout=subprocess.PIPE, text=True)
        children.append(child)
        port = int(child.stdout.readline())
        return InferencePrivateClient(port=port, served_model_id="local-model"), seen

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


def _configuration(engine="vllm", sha="a" * 64, **options):
    return SimpleNamespace(engine=engine, engine_options=SimpleNamespace(**options), semantic_sha256=sha)


def _worker(client, configuration, rows, generation=1):
    return SimpleNamespace(_tools_checked_generation=None, configuration=configuration, _client=client,
                           _emit=lambda **row: rows.append(row), _worker_snapshot=SimpleNamespace(generation=generation),
                           _startup_stop_requested=threading.Event())


def _learn(worker, budget=None):
    InferenceModelWorkerSupervisor._learn_tools(worker, budget_seconds=budget)


def _sent(seen):
    return [json.loads(line) for line in seen.read_text(encoding="utf-8").splitlines()] if seen.exists() else []


@pytest.mark.parametrize("engine_name, options, expected", [
    ("vllm", {"tool_parser": None}, "started_without_tool_parser"),
    ("sglang", {"tool_parser": None}, "started_without_tool_parser"),
    ("llama_cpp", {"tool_template": False}, "started_without_tool_template"),
    ("vllm", {"tool_parser": "hermes"}, None),
    ("sglang", {"tool_parser": "qwen25"}, None),
    ("llama_cpp", {"tool_template": True}, None),
    ("exllamav3", {}, None),  # no tool option in AR: the check decides
])
def test_start_options_give_a_firm_no_without_a_check(engine_name, options, expected):
    assert local_tool_gate(_configuration(engine_name, **options)) == expected


@pytest.mark.parametrize("mode, expected", [
    ("call", ("probe_called_tool", "called_tool")),
    ("refuse_tools", ("probe_refused_tools", "refused_tools")),
    ("plain", (None, "plain_text")), ("bad", (None, "bad_call")), ("cut", (None, "cut_off")),
    ("small", (None, "http_4xx")), ("refuse_words", (None, "http_4xx")), ("broken", (None, "http_other")),
])
def test_the_tools_check_reads_a_real_servers_reply(engine, mode, expected):
    client, seen = engine(mode)
    assert client.tools_probe(timeout_seconds=10) == expected
    sent = _sent(seen)
    assert len(sent) == 1 and sent[0]["path"] == "/v1/chat/completions"
    body = sent[0]["body"]
    assert body["model"] == "local-model" and body["stream"] is False and body["tool_choice"] == "auto"
    assert [tool["function"]["name"] for tool in body["tools"]] == ["report_ready"]


def test_f1_little_start_time_left_skips_the_check_and_the_start_stands(engine, limits_root):
    client, seen = engine("call")
    rows = []
    _learn(_worker(client, _configuration(tool_parser="hermes"), rows), budget=TOOLS_PROBE_MARGIN_SECONDS + 1)
    assert _sent(seen) == [] and tools_verdict(limits_root, local_tools_key("a" * 64)) is None
    assert (rows[0]["details"]["verdict"], rows[0]["details"]["seen"]) == ("unknown", "skipped_no_time")


def test_f1_the_check_never_takes_more_than_the_start_has_left(limits_root):
    asked = []

    class Client:
        def tools_probe(self, *, timeout_seconds):
            asked.append(timeout_seconds)
            return None, "time_up"

    _learn(_worker(Client(), _configuration(tool_parser="hermes"), []), budget=12)
    assert asked == [12 - TOOLS_PROBE_MARGIN_SECONDS]


def test_f2_start_runs_the_check_after_the_lifecycle_lock_is_released():
    lock = threading.Lock()
    seen = []

    def start_held(**_):
        with lock:
            fake._startup_deadline = time.monotonic() + 100
            return {"state": "ready"}

    fake = SimpleNamespace(_startup_deadline=None, _start_held=start_held,
                           _learn_tools=lambda *, budget_seconds: seen.append((lock.locked(), budget_seconds)),
                           _start_thinking_check=lambda: seen.append(("thinking", lock.locked())))
    assert InferenceModelWorkerSupervisor.start(fake) == {"state": "ready"}
    assert len(seen) == 2 and seen[0][0] is False and 90 < seen[0][1] <= 100
    assert seen[1] == ("thinking", False)  # thinkfit1: the thinking check starts after the tools check, lock released
    seen.clear()
    assert InferenceModelWorkerSupervisor.start(fake, cancellation_requested=lambda: True) == {"state": "ready"}
    assert seen == []  # a cancelled start sends no check
    adopted = SimpleNamespace(_adopt_held=lambda: (lock.locked(), "adopted"),
                              _learn_tools=lambda: seen.append(lock.locked()),
                              _start_thinking_check=lambda: seen.append(("thinking", lock.locked())))
    assert InferenceModelWorkerSupervisor.adopt_existing(adopted) == (False, "adopted")
    assert seen == [False, ("thinking", False)]


def test_f2_a_dripping_server_is_stopped_at_the_whole_requests_deadline(engine):
    client, _ = engine("drip")
    started = time.monotonic()
    assert client.tools_probe(timeout_seconds=2) == (None, "time_up")
    assert time.monotonic() - started < 3.5  # one deadline over all reads, not 2 s per byte


def test_f2_a_slow_server_is_unknown_within_its_limit(engine):
    client, _ = engine("slow")
    started = time.monotonic()
    assert client.tools_probe(timeout_seconds=1) == (None, "time_up")
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("change", ["new_generation", "stopped"])
def test_f2_a_restart_or_stop_during_the_check_discards_its_answer(limits_root, change):
    rows = []

    class Client:
        def tools_probe(self, **_):
            if change == "new_generation":
                worker._worker_snapshot = SimpleNamespace(generation=2)
            else:
                worker._startup_stop_requested.set()
            return "probe_called_tool", "called_tool"

    worker = _worker(Client(), _configuration(tool_parser="hermes"), rows)
    _learn(worker)
    assert tools_verdict(limits_root, local_tools_key("a" * 64)) is None
    assert (rows[0]["details"]["verdict"], rows[0]["details"]["seen"]) == ("unknown", "discarded_restarted")


def test_f3_only_a_refusal_of_the_tools_field_is_a_firm_no(engine, limits_root):
    for mode, sha in (("small", "a" * 64), ("refuse_words", "b" * 64)):
        client, _ = engine(mode)
        _learn(_worker(client, _configuration(sha=sha, tool_parser="hermes"), []))
        assert tools_verdict(limits_root, local_tools_key(sha)) is None
    client, _ = engine("refuse_tools")
    _learn(_worker(client, _configuration(sha="c" * 64, tool_parser="hermes"), []))
    kept = tools_verdict(limits_root, local_tools_key("c" * 64))
    assert (kept["agent_tools"], kept["reason"]) == ("no", "probe_refused_tools")


@pytest.mark.parametrize("mode", ["plain", "bad", "cut"])
def test_f4_no_tool_call_is_unknown_kept_for_nothing_and_asked_again(engine, limits_root, mode):
    client, seen = engine(mode)
    rows = []
    worker = _worker(client, _configuration(tool_parser="hermes"), rows)
    _learn(worker)
    _learn(worker)  # the same generation: not asked twice
    assert tools_verdict(limits_root, local_tools_key("a" * 64)) is None and len(_sent(seen)) == 1
    assert (rows[0]["details"]["verdict"], rows[0]["outcome"]) == ("unknown", "unknown")
    worker._worker_snapshot = SimpleNamespace(generation=2)
    _learn(worker)
    assert len(_sent(seen)) == 2
    prompt = _sent(seen)[0]["body"]["messages"][0]["content"]
    assert "Call the report_ready tool" in prompt and "only call the tool" in prompt


def test_a_yes_is_kept_per_configuration_and_never_asked_again(engine, limits_root):
    client, seen = engine("call")
    rows = []
    worker = _worker(client, _configuration(tool_parser="hermes"), rows)
    _learn(worker)
    kept = tools_verdict(limits_root, local_tools_key("a" * 64))
    assert (kept["agent_tools"], kept["reason"]) == ("yes", "probe_called_tool")
    assert len(rows) == 1 and rows[0]["event_type"] == "inference.worker.tools_probed" and rows[0]["durable"] is True
    details = rows[0]["details"]
    assert set(details) == {"verdict", "seen", "seconds", "generation", "configuration_sha256"}
    assert (details["verdict"], details["seen"], details["generation"]) == ("yes", "called_tool", 1)
    assert "127.0.0.1" not in json.dumps(rows[0]) and "report_ready" not in json.dumps(rows[0])
    worker._worker_snapshot = SimpleNamespace(generation=2)  # a restart of the same model and options
    _learn(worker)
    assert len(_sent(seen)) == 1 and len(rows) == 1
    worker.configuration = _configuration(sha="b" * 64, tool_parser="hermes")  # a changed model or start option
    worker._worker_snapshot = SimpleNamespace(generation=3)
    _learn(worker)
    assert len(_sent(seen)) == 2 and tools_verdict(limits_root, local_tools_key("b" * 64))["agent_tools"] == "yes"


def test_options_that_rule_tools_out_send_no_check(engine, limits_root):
    client, seen = engine("call")
    rows = []
    _learn(_worker(client, _configuration(tool_parser=None), rows))
    assert _sent(seen) == [] and rows == []


def test_a_failing_check_never_stops_a_start(limits_root):
    class Broken:
        def tools_probe(self, **_):
            raise RuntimeError("boom")

    rows = []
    _learn(_worker(Broken(), _configuration(tool_parser="x"), rows))
    assert rows == []


def test_f5_f6_tools_answers_live_in_their_own_file_and_never_touch_learned_limits(limits_root):
    learned = [learned_key("p", "https://x.example", f"m{index}", None) for index in range(64)]
    for key in learned:
        assert record_learned(limits_root, key, context_window=4096) is True
    limits_file = limits_root / "gateway" / "route-limits.json"
    before = limits_file.read_bytes()
    for index in range(MAX_TOOLS_ENTRIES + 10):
        assert record_tools(limits_root, local_tools_key(f"{index:064x}"), "probe_called_tool", f"{index:064x}")
    assert limits_file.read_bytes() == before  # not one learned limit evicted or rewritten
    assert all(learned_limits(limits_root, key)["context_window"] == 4096 for key in learned)
    entries = json.loads((limits_root / "gateway" / "route-tools.json").read_text(encoding="utf-8"))["entries"]
    assert len(entries) == MAX_TOOLS_ENTRIES and local_tools_key(f"{0:064x}") not in entries  # oldest out first
    assert tools_verdict(limits_root, learned[0]) is None


def test_the_store_keeps_only_whole_answers(limits_root):
    key, group = local_tools_key("c" * 64), "c" * 64
    assert record_tools(limits_root, key, "started_without_tool_parser", group) is False  # never kept
    assert record_tools(limits_root, key, "probe_plain_text", group) is False  # not a kept kind
    assert record_tools(limits_root, key, "probe_called_tool", "not-a-hash") is False
    assert record_tools(limits_root, key, "probe_refused_tools", group) is True
    assert record_tools(limits_root, key, "probe_refused_tools", group) is False  # unchanged: no write
    assert tools_verdict(limits_root, key)["agent_tools"] == "no"


def test_local_route_rows_carry_what_is_known(limits_root):
    assert local_route_tools(_configuration(tool_parser=None)) == {
        "agent_tools": "no", "agent_tools_reason": "started_without_tool_parser"}
    assert local_route_tools(_configuration(tool_parser="hermes")) == {}
    record_tools(limits_root, local_tools_key("a" * 64), "probe_refused_tools", "a" * 64)
    assert local_route_tools(_configuration(tool_parser="hermes")) == {
        "agent_tools": "no", "agent_tools_reason": "probe_refused_tools"}


def test_f7_endpoints_on_one_host_keep_their_own_answers_and_no_address_is_written(limits_root):
    one, two = "http://127.0.0.1:1234/svc-a/v1", "http://127.0.0.1:1234/svc-b/v1"
    _keep_tool_flags(ModelRoute("lab.local", one, "model-discovery", "local_only"),
                     {"models": [{"id": "m1", "tool_calling": True}], "truncated": False})
    _keep_tool_flags(ModelRoute("lab.local", two, "model-discovery", "local_only"),
                     {"models": [{"id": "m1", "tool_calling": False}], "truncated": False})
    config = {"provider_id": "lab.local", "privacy": "local_only", "model": "m1"}
    assert _endpoint_route_tools({**config, "endpoint": one}) == {"agent_tools": "yes",
                                                                  "agent_tools_reason": "advertised_yes"}
    assert _endpoint_route_tools({**config, "endpoint": two}) == {"agent_tools": "no",
                                                                  "agent_tools_reason": "advertised_no"}
    assert tools_verdict(limits_root, endpoint_tools_key("lab.local", one, "m1"))["agent_tools"] == "yes"
    text = (limits_root / "gateway" / "route-tools.json").read_text(encoding="utf-8")
    assert "127.0.0.1" not in text and "svc-a" not in text and "lab.local" not in text and "m1" not in text


def test_f8_a_withdrawn_or_unlisted_flag_is_removed(limits_root):
    endpoint = "http://127.0.0.1:1234/v1"
    route = ModelRoute("lab.local", endpoint, "model-discovery", "local_only")
    config = {"provider_id": "lab.local", "privacy": "local_only", "endpoint": endpoint}
    _keep_tool_flags(route, {"models": [{"id": "m1", "tool_calling": True}, {"id": "m2", "tool_calling": False},
                                        {"id": "m3", "tool_calling": True}], "truncated": False})
    assert _endpoint_route_tools({**config, "model": "m3"})["agent_tools"] == "yes"
    _keep_tool_flags(route, {"models": [{"id": "m1"}, {"id": "m4", "tool_calling": True}], "truncated": True})
    assert _endpoint_route_tools({**config, "model": "m1"}) == {}  # listed without the flag: withdrawn
    assert _endpoint_route_tools({**config, "model": "m2"})["agent_tools"] == "no"  # a cut list says nothing of m2
    _keep_tool_flags(route, {"models": [{"id": "m4", "tool_calling": True}], "truncated": False})
    assert _endpoint_route_tools({**config, "model": "m2"}) == {} and _endpoint_route_tools({**config, "model": "m3"}) == {}
    assert _endpoint_route_tools({**config, "model": "m4"})["agent_tools"] == "yes"


def test_only_a_firm_no_is_refused_in_plain_words():
    route = {"provider_id": "agent-rocko-local", "privacy": "local"}
    require_agent_tool_support(route, ("tool.x",))  # not known: passes as before
    require_agent_tool_support({**route, "agent_tools": "yes"}, ("tool.x",))
    require_agent_tool_support({**route, "agent_tools": "no"}, ())  # no tools asked
    with pytest.raises(AgentToolsUnsupported) as refused:
        require_agent_tool_support({**route, "agent_tools": "no", "agent_tools_reason": "started_without_tool_parser"},
                                   ("tool.x",))
    assert TOOLS_REASONS["started_without_tool_parser"] in str(refused.value)
    assert refused.value.blocker == "this route's model does not take tool calls"
    with pytest.raises(AgentToolsUnsupported) as deepseek:
        require_agent_tool_support({"provider_id": "deepseek", "reasoning_effort": "high"}, ("tool.x",))
    assert deepseek.value.blocker == "DeepSeek agent tools require reasoning Off"


class _Comfy:
    def installed(self):
        return True


def test_a_picture_step_takes_a_local_route_only_on_a_kept_yes():
    worker = ["worker"]
    rows = [
        {"route_ref": "local-yes", "privacy": "local", "supported_roles": worker, "agent_tools": "yes"},
        {"route_ref": "local-no", "privacy": "local", "supported_roles": worker, "agent_tools": "no"},
        {"route_ref": "local-unknown", "privacy": "local", "supported_roles": worker},
        {"route_ref": "endpoint-local-yes", "privacy": "local_only", "supported_roles": worker, "agent_tools": "yes"},
        {"route_ref": "local-yes-no-worker", "privacy": "local", "supported_roles": ["reviewer"], "agent_tools": "yes"},
        {"route_ref": "remote", "privacy": "remote_allowed", "supported_roles": worker, "provider_id": "other"},
        {"route_ref": "remote-no", "privacy": "remote_allowed", "supported_roles": worker, "provider_id": "other",
         "agent_tools": "no"},
        {"route_ref": "odd", "privacy": "elsewhere", "supported_roles": worker, "agent_tools": "yes"},
    ]
    assert mediated_image_routes(rows, _Comfy()) == {"local-yes", "endpoint-local-yes", "remote"}


def test_team_plans_accept_the_route_fields():
    rows = normalize_inference_model_routes([{
        "route_ref": "local-yes", "provider_id": "agent-rocko-local", "model": "m", "privacy": "local",
        "transport": "OpenAICompatiblePrivateWorker", "supported_roles": ["worker"], "capacity": 1,
        "agent_tools": "yes", "agent_tools_reason": "probe_called_tool"}])
    assert "agent_tools" not in rows[0]  # selection metadata, not part of a team's topology binding
