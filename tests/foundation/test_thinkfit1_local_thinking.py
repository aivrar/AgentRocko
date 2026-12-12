"""thinkfit1: a local model's thinking, learned from what its own server reports. A stand-in engine in its own process
speaks the OpenAI chat API (streamed and whole) and plays the model: it thinks unless a given thinking switch is in the
body (or ignores every switch), reports its thinking tokens (or none), thinks forever, goes quiet mid-reply, or never
sends a first event. What is a stand-in, and only that: the engine. The probe, the watch, the adapter, the lifecycle,
the turn runner and the settings are AR's own."""
import dataclasses
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import model_call_watch, model_provider, model_thinking
from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS, _hash, defaults, normalize_settings
from agent_rocko.inference_model_worker import _TOOLS_PROBE_BODY, InferenceModelWorkerSupervisor, InferencePrivateClient
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter
from agent_rocko.inference_model_fleet import InferenceModelFleetManager
from agent_rocko.model_context_budget import CountedRequestBudget
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.model_reply_budget import reply_budget_warning
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.model_thinking import (facts_key, form_for, forms_from_verdict, honours, probe_thinking, strip_thinking,
                                        text_tags_from_verdict)
from agent_rocko.route_call_line import RouteCallLine
from agent_rocko.route_tools import lmstudio_tools_key, local_tools_key, thinking_verdict
from .test_ctxfit1_local_windows import _Log, _Management, _lifecycle, _snapshot, limits_root  # noqa: F401
from .test_mediated_context_rollover import _registry
from .test_mediated_tool_execution import _environment, _turn_runner

TAGS = ("<|th|>", "</|th|>")

SERVER = r'''
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
mode, seen = sys.argv[1], sys.argv[2]
TAGS = ("<|th|>", "</|th|>")
CALLS = [0]


def off(body):
    if mode == "run_low":
        return body.get("reasoning_effort") == "low"
    if mode in ("template", "run_template", "field_template", "field_off_no_answer", "block_template", "field_moves",
                "field_cut", "field_cut_base", "field_cut_small", "field_refusal"):
        return (body.get("chat_template_kwargs") or {}).get("enable_thinking") is False
    if mode in ("prefill", "prefill_breaks_tools"):
        last = body["messages"][-1]
        return last["role"] == "assistant" and last.get("content") == TAGS[0] + TAGS[1]
    return False


def plan(body):
    """(thinking tokens or None when unreported, text, tool name)"""
    limit = body.get("max_tokens") or body.get("max_completion_tokens") or 256
    tools = [t["function"]["name"] for t in body.get("tools") or []]
    if mode == "in_text":
        return 40, "<think>pondering</think>ready", None
    if mode == "in_text_unclosed":
        return 40, "<think>pondering and never stopping", None
    if mode == "deep":
        thinks = min(limit, 600)
        return (thinks, "ready", None) if limit > 602 else (thinks, "", None)
    if mode == "tiny":
        return 2, "391", None  # thinks a token or two whatever it is sent
    if mode == "in_text_unreported":
        return None, "<think>pondering</think>ready", None
    if mode.startswith("field_"):  # probefit1: no token count; the thinking shows in reasoning_content
        thinks = {"field_small": 20, "field_ignored": 200}.get(mode, 0 if off(body) else 200)
        if mode == "field_moves" and off(body):  # Codex 2: the switch only moves the thinking into the text
            return 0, "<think>" + "t" * 200 + "</think>ready", None
        if mode in ("field_cut_base", "field_cut_small") and not off(body):
            # Codex 1: the request as it is runs out of room, its reply filled with thinking (or with too little)
            return (200 if mode == "field_cut_base" else 20), "rea", None
        return thinks, ("   " if mode == "field_off_no_answer" and off(body) else  # a normal stop, no answer
                        "rea" if mode == "field_cut" and off(body) else "ready"), None
    if mode == "cut_base_none":  # Codex 1: runs out of room showing no thinking at all
        return None, "rea", None
    if mode == "block_template":  # probefit1: no token count; the thinking shows as a leading block by TAGS
        return None, ("ready" if off(body) else TAGS[0] + "t" * 200 + TAGS[1] + "ready"), None
    if mode.startswith("run_"):
        if mode == "run_calls":
            return 0, "", "fixture_operation"
        return (0, "done", None) if off(body) else (limit, "", None)  # the whole reply goes on thinking
    thinks = 0 if off(body) else min(limit, 40)
    if mode == "unreported":
        thinks = None
    if "report_ready" in tools:
        if mode == "prefill_breaks_tools" and off(body):
            return thinks, "ready", None
        return thinks, "", "report_ready"
    return thinks, "ready", None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def head(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()

    def chunk(self, model, delta, finish=None):
        self.wfile.write(b"data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}).encode() + b"\n\n")
        self.wfile.flush()

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        body = json.loads(raw)
        with open(seen, "a", encoding="utf-8") as out:
            out.write(json.dumps({"max_tokens": body.get("max_tokens") or body.get("max_completion_tokens"),
                                  "reasoning_effort": body.get("reasoning_effort"), "reasoning": body.get("reasoning"),
                                  "template": body.get("chat_template_kwargs"), "last": body["messages"][-1],
                                  "tools": [t["function"]["name"] for t in body.get("tools") or []]}) + "\n")
        model = body["model"]
        if mode == "silent":
            time.sleep(3600)
        if mode in ("forever", "quiet"):
            self.head()
            if mode == "forever":
                while True:
                    self.chunk(model, {"role": "assistant", "reasoning_content": "t"})
                    time.sleep(0.005)
            for _ in range(3):
                self.chunk(model, {"role": "assistant", "content": "a"})
                time.sleep(0.01)
            time.sleep(3600)
        thinks, text, tool = plan(body)
        finish = "tool_calls" if tool else ("stop" if text else "length")
        if text == "rea":
            finish = "length"  # Codex 1: some text, then out of room
        usage = {"prompt_tokens": 10, "completion_tokens": (thinks or 0) + (2 if text or tool else 0)}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        if thinks is not None and not mode.startswith("field_"):
            usage["completion_tokens_details"] = {"reasoning_tokens": thinks}
        CALLS[0] += 1
        call = None if tool is None else {"id": "c" + str(CALLS[0]), "type": "function", "function": {
            "name": tool, "arguments": json.dumps({"status": "ready"} if tool == "report_ready" else
                                                  {"value": 1, "note": "n" * 2500})}}
        separate = thinks and not mode.startswith("in_text")
        if not body.get("stream"):
            message = {"role": "assistant", "content": text or None}
            if call:
                message["tool_calls"] = [call]
            if separate:
                message["reasoning_content"] = "t" * thinks
            if mode == "field_refusal" and off(body):
                message["refusal"] = "I can't help with that."  # Codex 1: an in-message refusal, finish "stop"
            data = json.dumps({"id": "x", "object": "chat.completion", "model": model, "usage": usage,
                               "choices": [{"index": 0, "message": message, "finish_reason": finish}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.head()
        for _ in range(thinks if separate else 0):
            self.chunk(model, {"role": "assistant", "reasoning_content": "t"})
        if text:
            self.chunk(model, {"role": "assistant", "content": text})
        if call:
            self.chunk(model, {"role": "assistant", "tool_calls": [{"index": 0, **call}]})
        self.chunk(model, {}, finish)
        if (body.get("stream_options") or {}).get("include_usage"):
            self.wfile.write(b"data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "model": model,
                                                     "choices": [], "usage": usage}).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
print(server.server_address[1], flush=True)
server.serve_forever()
'''


@pytest.fixture
def stand_in(tmp_path):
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


@pytest.fixture(autouse=True)
def fresh_facts():
    model_thinking._FACTS.clear()
    model_thinking._WRITTEN.clear()
    model_provider._THINKING_IN_TEXT.clear()
    yield
    model_thinking._FACTS.clear()
    model_thinking._WRITTEN.clear()


@pytest.fixture
def log():
    rows = _Log()
    model_call_watch.use_log(rows)
    yield rows
    model_call_watch.use_log(None)


def _sent(seen):
    return [json.loads(line) for line in seen.read_text(encoding="utf-8").splitlines()] if seen.exists() else []


def _rows(log, event_type):
    return [row for row in log.rows if row["event_type"] == event_type]


def _adapter(port, provider="lmstudio", timeout=30, **attributes):
    adapter = OpenAICompatibleModelAdapter(ModelRoute(provider, f"http://127.0.0.1:{port}/v1", "lab-model", "local_only"),
                                           timeout_seconds=timeout, context_tokens=8192)
    for name, value in attributes.items():
        setattr(adapter, name, value)
    return adapter


def _ask(text="Say ready.", stream=True, **fields):
    return ModelRequest("thinkfit1-" + str(time.monotonic_ns()), (ModelMessage("user", text),), stream=stream,
                        **{"max_output_tokens": 4096, **fields})


# ---- F3: the probe ---------------------------------------------------------------------------------------------------

def test_f3_the_engine_probe_finds_the_one_form_its_server_honours_from_reported_tokens(stand_in):
    port, seen = stand_in("template")
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, finished = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    assert finished == "finished"
    assert verdict == {"state": "off", "off_form": "template_off", "low_form": None, "baseline_tokens": 40,
                       "seen": {"effort_none": 40, "effort_low": 40, "reasoning_none": 40, "template_off": 0},
                       "text_tags": None, "measure": "tokens"}
    assert forms_from_verdict(verdict) == {"none": "template_off"}
    sent = _sent(seen)
    # The request as it is, then each form in turn, all with the same small reply limit; no prefill without tags.
    assert [row["max_tokens"] for row in sent] == [256] * 5
    assert [row["reasoning_effort"] for row in sent] == [None, "none", "low", None, None]
    assert sent[3]["reasoning"] == {"effort": "none"} and sent[4]["template"] == {"enable_thinking": False}


@pytest.mark.parametrize("mode, state", [("ignores", "none_honoured"), ("unreported", "unreported")])
def test_f3_a_server_that_ignores_every_switch_or_reports_no_thinking_honours_none(stand_in, mode, state):
    port, _seen = stand_in(mode)
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, _ = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    assert verdict["state"] == state and verdict["off_form"] is None and forms_from_verdict(verdict) == {}
    assert verdict["measure"] == ("tokens" if mode == "ignores" else None)  # unreported: no thinking shown at all


# ---- probefit1: no token count, but the reply shows its thinking ---------------------------------------------------------

def test_probefit1_a_reasoning_field_without_a_token_count_decides_by_its_characters(stand_in):
    port, seen = stand_in("field_template")
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, finished = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    assert finished == "finished"
    assert verdict == {"state": "off", "off_form": "template_off", "low_form": None, "baseline_tokens": 200,
                       "seen": {"effort_none": 200, "effort_low": 200, "reasoning_none": 200, "template_off": 0},
                       "text_tags": None, "measure": "characters"}
    assert forms_from_verdict(verdict) == {"none": "template_off"}
    assert all("completion_tokens_details" not in row for row in _sent(seen))  # the stand-in reported no count


@pytest.mark.parametrize("mode, expected", [
    ("field_ignored", ("none_honoured", None)),        # shows its thinking, honours no switch
    ("field_off_no_answer", ("none_honoured", None)),  # the switch empties the field but leaves no answer: not "off"
    ("field_small", None),                             # 20 characters can't tell a form's effect
])
def test_probefit1_the_same_rules_hold_in_characters(stand_in, mode, expected):
    port, _seen = stand_in(mode)
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, finished = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    if expected is None:
        assert (verdict, finished) == (None, "baseline_too_small")
    else:
        assert (verdict["state"], verdict["off_form"]) == expected and verdict["measure"] == "characters"
        assert verdict["low_form"] is None and forms_from_verdict(verdict) == {}


def test_probefit1_a_leading_block_by_the_declared_tags_is_measured_the_same_way(stand_in):
    port, _seen = stand_in("block_template")
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, _ = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10, tags=TAGS))
    assert verdict["state"] == "off" and verdict["off_form"] == "template_off" and verdict["measure"] == "characters"
    assert verdict["baseline_tokens"] == 200 and verdict["text_tags"] == list(TAGS)
    # Without the load's declared tags and with no count, a block in the text is not looked for: nothing shown.
    assert probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))[0]["state"] == "unreported"


@pytest.mark.parametrize("mode", ["field_cut", "field_refusal"])
def test_codex1_a_form_cut_short_or_refused_is_not_honoured(stand_in, mode):
    port, _seen = stand_in(mode)
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, _ = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    assert verdict["state"] == "none_honoured" and verdict["off_form"] is None
    assert verdict["seen"]["template_off"] == "cut" and model_thinking.valid_verdict(verdict)


@pytest.mark.parametrize("mode", ["cut_base_none", "field_cut_small"])
def test_codex1_a_request_as_it_is_cut_short_showing_no_thinking_or_too_little_keeps_nothing(stand_in, mode):
    port, _seen = stand_in(mode)
    client = InferencePrivateClient(port=port, served_model_id="m")
    assert probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10)) == (None, "baseline_cut")


def test_codex1_a_request_as_it_is_that_fills_its_reply_with_thinking_is_measured(stand_in):
    port, _seen = stand_in("field_cut_base")
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, _ = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    assert verdict["state"] == "off" and verdict["off_form"] == "template_off" and verdict["baseline_tokens"] == 200
    assert verdict["seen"]["baseline"] == "cut" and verdict["seen"]["template_off"] == 0
    assert model_thinking.valid_verdict(verdict)


def test_codex2_thinking_moved_into_the_text_is_still_thinking(stand_in):
    port, _seen = stand_in("field_moves")
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, _ = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    assert verdict["measure"] == "characters" and verdict["off_form"] is None
    assert verdict["seen"]["template_off"] == 200  # the block in its text, by the standard pair


def test_codex4_only_the_text_between_the_tags_counts():
    reply = model_thinking.probe_reply("  " + TAGS[0] + "abc" + TAGS[1] + "     ready", None, None, declared=TAGS)
    assert reply.thinking_chars == 3 and reply.seen_chars == 3 and reply.answered


def test_codex3_an_lm_studio_reprobe_sees_the_reply_unstripped_and_keeps_what_was_known(
        stand_in, limits_root, tmp_path, log):
    from agent_rocko.route_tools import record_thinking
    old = {"state": "unreported", "off_form": None, "low_form": None, "baseline_tokens": None, "seen": {},
           "text_tags": list(TAGS)}
    snapshot = _snapshot()
    snapshot["load_config"]["reasoningParsing"] = {"enabled": True, "startString": TAGS[0], "endString": TAGS[1]}
    port, _seen = stand_in("block_template")
    management = _Management(port, snapshot)
    life = _lifecycle(tmp_path, management)
    keys = lmstudio_tools_key(management.snapshot, management.endpoint)
    record_thinking(limits_root, keys[0], old, keys[1])
    life._learn_thinking("inst-1", dict(snapshot))
    kept = thinking_verdict(limits_root, keys[0])
    assert kept["measure"] == "characters" and kept["off_form"] == "template_off" and kept["text_tags"] == list(TAGS)


def test_codex3_a_reprobe_that_learns_nothing_new_keeps_the_old_text_tags(stand_in, limits_root):
    from agent_rocko.route_tools import record_thinking
    old = {"state": "unreported", "off_form": None, "low_form": None, "baseline_tokens": None, "seen": {},
           "text_tags": ["<think>", "</think>"]}
    record_thinking(limits_root, local_tools_key("e" * 64), old, "e" * 64)
    port, _seen = stand_in("unreported")
    engine = SimpleNamespace(configuration=SimpleNamespace(semantic_sha256="e" * 64),
                             _client=InferencePrivateClient(port=port, served_model_id="m"),
                             _worker_snapshot=SimpleNamespace(generation=1),
                             _startup_stop_requested=threading.Event(), _emit=lambda **row: None)
    InferenceModelWorkerSupervisor._learn_thinking(engine, 1)
    kept = thinking_verdict(limits_root, local_tools_key("e" * 64))
    assert kept["measure"] is None and kept["text_tags"] == ["<think>", "</think>"]


def test_probefit1_an_unclosed_leading_block_is_no_answer():
    reply = model_thinking.probe_reply(TAGS[0] + "still thinking", None, None, declared=TAGS)
    assert reply.answered is False and reply.thinking_chars == len("still thinking")


def test_probefit1_an_unreported_kept_before_is_asked_again_once_and_the_old_shape_stays_valid(stand_in, limits_root):
    from agent_rocko.route_tools import record_thinking
    old = {"state": "unreported", "off_form": None, "low_form": None, "baseline_tokens": None, "seen": {},
           "text_tags": None}
    assert model_thinking.valid_verdict(old) and model_thinking.needs_probe(old)
    assert model_thinking.valid_verdict({**old, "measure": None}) and not model_thinking.needs_probe({**old, "measure": None})
    assert not model_thinking.valid_verdict({**old, "measure": "bytes"})
    kept_off = {"state": "off", "off_form": "template_off", "low_form": None, "baseline_tokens": 40,
                "seen": {"template_off": 0}, "text_tags": None}
    assert model_thinking.valid_verdict(kept_off) and not model_thinking.needs_probe(kept_off)
    port, seen = stand_in("field_template")
    rows = []
    record_thinking(limits_root, local_tools_key("d" * 64), old, "d" * 64)
    engine = SimpleNamespace(configuration=SimpleNamespace(semantic_sha256="d" * 64),
                             _client=InferencePrivateClient(port=port, served_model_id="m"),
                             _worker_snapshot=SimpleNamespace(generation=1),
                             _startup_stop_requested=threading.Event(), _emit=lambda **row: rows.append(row))
    InferenceModelWorkerSupervisor._learn_thinking(engine, 1)
    kept = thinking_verdict(limits_root, local_tools_key("d" * 64))
    assert kept["measure"] == "characters" and kept["off_form"] == "template_off"
    assert rows[0]["details"]["measure"] == "characters" and rows[0]["details"]["state"] == "off"
    calls = len(_sent(seen))
    InferenceModelWorkerSupervisor._learn_thinking(engine, 1)  # the new verdict is kept: not asked again
    assert len(_sent(seen)) == calls and len(rows) == 1


def test_probefit1_an_lm_studio_load_with_a_reasoning_field_and_no_count_is_decided_too(
        stand_in, limits_root, tmp_path, log):
    port, _seen = stand_in("field_template")
    management = _Management(port, _snapshot())
    life = _lifecycle(tmp_path, management)
    life._learn_thinking("inst-1", dict(management.snapshot))
    key = lmstudio_tools_key(management.snapshot, management.endpoint)[0]
    kept = thinking_verdict(limits_root, key)
    assert kept["off_form"] == "template_off" and kept["measure"] == "characters"
    row = _rows(log, "inference.worker.thinking_probed")
    assert len(row) == 1 and row[0]["details"]["measure"] == "characters"


def test_f3_an_unfinished_probe_keeps_nothing(stand_in):
    port, _seen = stand_in("silent")
    client = InferencePrivateClient(port=port, served_model_id="m")
    assert probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=1)) == (None, "baseline_time_up")


def test_f3_an_engine_keeps_its_verdict_once_with_one_durable_row_and_a_restart_discards_it(stand_in, limits_root):
    port, seen = stand_in("template")
    rows = []

    def engine(sha, generation):
        return SimpleNamespace(configuration=SimpleNamespace(semantic_sha256=sha),
                               _client=InferencePrivateClient(port=port, served_model_id="m"),
                               _worker_snapshot=SimpleNamespace(generation=generation),
                               _startup_stop_requested=threading.Event(), _emit=lambda **row: rows.append(row))
    InferenceModelWorkerSupervisor._learn_thinking(engine("b" * 64, 3), 3)
    kept = thinking_verdict(limits_root, local_tools_key("b" * 64))
    assert kept["off_form"] == "template_off"
    assert len(rows) == 1 and rows[0]["durable"] is True and rows[0]["event_type"] == "inference.worker.thinking_probed"
    assert rows[0]["details"]["state"] == "off" and "enable_thinking false" in rows[0]["message"]
    calls = len(_sent(seen))
    InferenceModelWorkerSupervisor._learn_thinking(engine("b" * 64, 3), 3)  # kept: not asked again
    assert len(_sent(seen)) == calls and len(rows) == 1
    InferenceModelWorkerSupervisor._learn_thinking(engine("c" * 64, 4), 3)  # restarted meanwhile: nothing kept
    assert thinking_verdict(limits_root, local_tools_key("c" * 64)) is None
    assert rows[-1]["outcome"] == "unknown" and rows[-1]["details"]["seen"] == "discarded_restarted"


def test_f3_an_lm_studio_load_is_probed_through_its_own_executor_and_its_executors_carry_the_form(
        stand_in, limits_root, tmp_path, log):
    port, seen = stand_in("template")
    management = _Management(port, _snapshot())
    life = _lifecycle(tmp_path, management)
    life._learn_thinking("inst-1", dict(management.snapshot))
    key = lmstudio_tools_key(management.snapshot, management.endpoint)[0]
    assert thinking_verdict(limits_root, key)["off_form"] == "template_off"
    assert life.executor("inst-1").thinking_forms == {"none": "template_off"}
    assert {row["max_tokens"] for row in _sent(seen)} == {256}
    row = _rows(log, "inference.worker.thinking_probed")
    assert len(row) == 1 and row[0]["durable"] is True and row[0]["details"]["prefill_way"] is False


@pytest.mark.parametrize("mode", ["prefill", "prefill_breaks_tools"])
def test_f3_the_prefill_way_is_last_needs_the_loads_tags_and_counts_only_if_tools_still_work(
        stand_in, limits_root, tmp_path, log, mode):
    port, seen = stand_in(mode)
    snapshot = _snapshot()
    snapshot["load_config"]["reasoningParsing"] = {"enabled": True, "startString": TAGS[0], "endString": TAGS[1]}
    management = _Management(port, snapshot)
    life = _lifecycle(tmp_path, management)
    life._learn_thinking("inst-1", dict(snapshot))
    verdict = thinking_verdict(limits_root, lmstudio_tools_key(snapshot, management.endpoint)[0])
    prefilled = [row for row in _sent(seen) if row["last"] == {"role": "assistant", "content": TAGS[0] + TAGS[1]}]
    assert len(prefilled) == 2 and prefilled[1]["tools"] == ["report_ready"]  # the tools check repeated with it
    details = _rows(log, "inference.worker.thinking_probed")[0]["details"]
    if mode == "prefill":
        assert verdict["off_form"] == "prefill_empty" and details["prefill_way"] is True
        assert "prefill way" in _rows(log, "inference.worker.thinking_probed")[0]["message"]
    else:
        assert verdict["state"] == "none_honoured" and verdict["seen"]["prefill_empty_tools"] == "broke_tool_calls"


# ---- The adapter: forms on the wire, the lifted field ------------------------------------------------------------------

def test_a_loads_honoured_forms_carry_the_requests_level_and_the_field_is_left_out(stand_in):
    port, seen = stand_in("template")
    adapter = _adapter(port, thinking_forms={"none": "template_off", "low": "effort_low"})
    assert adapter.execute(_ask(reasoning_effort="none")).content == "ready"
    adapter.execute(_ask(reasoning_effort="low"))
    adapter.execute(_ask(reasoning_effort="high"))
    sent = _sent(seen)
    assert sent[0]["template"] == {"enable_thinking": False} and sent[0]["reasoning_effort"] is None
    assert sent[1]["reasoning_effort"] == "low" and sent[1]["template"] is None
    assert sent[2]["reasoning_effort"] is None and sent[2]["template"] is None


def test_on_another_local_route_the_field_is_left_out_of_the_body_and_ar_engines_keep_it():
    from agent_rocko.model_request_context import encode_http_model_request
    asked = ModelRequest("thinkfit1-field", (ModelMessage("user", "x"),), reasoning_effort="none", stream=False)
    plain = dataclasses.replace(asked, reasoning_effort=None)
    lm = ModelRoute("lmstudio", "http://127.0.0.1:1234/v1", "m", "local_only")
    assert encode_http_model_request(lm, asked) == encode_http_model_request(lm, plain)
    own = ModelRoute("agent-rocko-local", "http://127.0.0.1:1/v1", "m", "local_only")
    assert json.loads(encode_http_model_request(own, asked))["reasoning_effort"] == "none"


def test_honours_is_ar_engines_or_a_probed_form():
    lm = ModelRoute("lmstudio", "http://127.0.0.1:1234/v1", "m", "local_only")
    assert honours(SimpleNamespace(route=lm, thinking_forms={"none": "template_off"}), "none")
    assert not honours(SimpleNamespace(route=lm, thinking_forms={"none": "template_off"}), "low")
    assert not honours(SimpleNamespace(route=lm, thinking_forms={}), "none")
    assert not honours(SimpleNamespace(route=lm, thinking_forms=None), "high")
    assert honours(SimpleNamespace(route=ModelRoute("agent-rocko-local", "http://127.0.0.1:1/v1", "m", "local_only")), "low")


# ---- (a) (b) (c): the live watch on a local call ------------------------------------------------------------------------

def test_a_a_call_thinking_past_the_room_its_reply_leaves_ends_at_once_as_out_of_room(stand_in, log):
    port, _seen = stand_in("forever")
    adapter = _adapter(port)
    # The smallest answer on this route has been 4046 tokens, so a 4096-token reply leaves 50 for thinking.
    model_thinking._FACTS[facts_key(adapter.route)] = {"rate": None, "thinking": [50], "first": [], "gaps": [],
                                                       "answer": [4046]}
    started = time.monotonic()
    result = adapter.execute(_ask())
    assert time.monotonic() - started < 20
    assert result.finish_reason == "length" and result.content == "" and result.reasoning_chars > 50
    stopped = _rows(log, "model_call.local_stopped")
    assert len(stopped) == 1 and stopped[0]["durable"] is True
    details = stopped[0]["details"]
    assert details["stopped_by"] == "thinking_used_reply" and details["limit"] == 50
    assert details["limit_unit"] == "thinking_tokens" and details["thinking_tokens"] > 50
    assert "thought for" in stopped[0]["message"] and "past the 50 its reply had for thinking" in stopped[0]["message"]
    assert "less room than the smallest answer this model has written" in stopped[0]["message"]


def test_a_one_big_answer_does_not_shrink_the_room_for_thinking(stand_in):
    port, _seen = stand_in("template")
    adapter = _adapter(port)
    key, request = facts_key(adapter.route), _ask()
    model_thinking._FACTS[key] = {"rate": None, "thinking": [], "first": [], "gaps": [], "answer": [4046, 30, 0]}
    # The cut keeps room only for the smallest answer this route wrote (30), not its one big file write (4046).
    assert adapter._local_limits(request, model_call_watch.LOCAL_LIMITS).thinking_tokens == 4096 - 30
    model_thinking._FACTS[key] = {"rate": None, "thinking": [], "first": [], "gaps": [], "answer": [0, 0]}
    assert adapter._local_limits(request, model_call_watch.LOCAL_LIMITS).thinking_tokens is None  # nothing written


def test_b_a_call_gone_quiet_mid_reply_ends_at_the_limit_its_routes_pauses_set(stand_in, log, monkeypatch):
    monkeypatch.setattr(model_thinking, "FLOOR_SECONDS", 1.0)
    port, _seen = stand_in("quiet")
    adapter = _adapter(port)
    model_thinking._FACTS[facts_key(adapter.route)] = {"rate": 50_000, "thinking": [], "first": [],
                                                       "gaps": [0.01, 0.02], "answer": []}
    started = time.monotonic()
    with pytest.raises(ModelProviderError) as ended:
        adapter.execute(_ask())
    assert time.monotonic() - started < 15 and ended.value.watch_reason == "gone_quiet"
    details = _rows(log, "model_call.local_stopped")[0]["details"]
    assert details["stopped_by"] == "gone_quiet" and details["limit"] == 1 and details["limit_unit"] == "seconds"


@pytest.mark.parametrize("ready", [True, False])
def test_b_not_started_is_its_own_ending_only_for_a_model_known_ready(stand_in, log, monkeypatch, ready):
    monkeypatch.setattr(model_thinking, "FLOOR_SECONDS", 1.0)
    port, _seen = stand_in("silent")
    adapter = _adapter(port, timeout=4, ready_known=ready)
    model_thinking._FACTS[facts_key(adapter.route)] = {"rate": None, "thinking": [], "first": [[100_000, 0.1]],
                                                       "gaps": [], "answer": []}
    with pytest.raises(ModelProviderError) as ended:
        adapter.execute(_ask())
    stopped = _rows(log, "model_call.local_stopped")
    if ready:
        assert ended.value.watch_reason == "no_start" and stopped[0]["details"]["stopped_by"] == "no_start"
        assert stopped[0]["message"] == "The local model was loaded and ready but sent nothing in 1 seconds."
    else:  # a model that may still be loading waits for its saved limit
        assert getattr(ended.value, "watch_reason", None) != "no_start"
        assert [row["details"]["stopped_by"] for row in stopped] in ([], ["saved_limit"])


def test_b_each_ended_call_teaches_its_route_and_an_answered_one_its_thinking(stand_in):
    port, _seen = stand_in("template")
    adapter = _adapter(port)
    adapter.execute(_ask())
    facts = model_thinking.route_facts(facts_key(adapter.route))
    assert facts["thinking"] == [40] and len(facts["first"]) == 1
    assert facts["answer"] == []  # a stream with no usage report shows no answer size
    adapter.execute(_ask(stream=False))
    facts = model_thinking.route_facts(facts_key(adapter.route))
    assert facts["answer"] == [2]  # what it wrote after its thinking: completion 42 less reasoning 40


# ---- The auditor's (A): the cut is "thinking used the reply", and nothing shrinks by itself -------------------------------

def test_a_the_cut_never_shrinks_a_route_whose_recent_calls_thought_less_still_answers_a_deeper_one(stand_in, log):
    port, _seen = stand_in("deep")
    adapter = _adapter(port)
    # The 900-thinking call has aged out; eight of 300 remain. A 600-thinking call is not cut at 300.
    model_thinking._FACTS[facts_key(adapter.route)] = {"rate": None, "thinking": [300] * 8, "first": [], "gaps": [],
                                                       "answer": [20] * 8}
    result = adapter.execute(_ask())
    assert result.content == "ready" and result.reasoning_chars == 600
    assert _rows(log, "model_call.local_stopped") == []


def test_a_the_room_retry_has_more_room_before_its_cut_and_no_answer_size_means_no_cut(stand_in, log):
    port, _seen = stand_in("deep")
    adapter = _adapter(port)
    key = facts_key(adapter.route)
    model_thinking._FACTS[key] = {"rate": None, "thinking": [300] * 8, "first": [], "gaps": [], "answer": [20] * 8}
    small, more = _ask(max_output_tokens=400), _ask(max_output_tokens=700)
    assert adapter._local_limits(small, model_call_watch.LOCAL_LIMITS).thinking_tokens == 380
    assert adapter._local_limits(more, model_call_watch.LOCAL_LIMITS).thinking_tokens == 680
    cut = adapter.execute(small)
    assert cut.finish_reason == "length" and cut.content == ""
    assert [row["details"]["limit"] for row in _rows(log, "model_call.local_stopped")] == [380]
    assert adapter.execute(more).content == "ready"  # the retry with more room is not cut at the first call's point
    assert len(_rows(log, "model_call.local_stopped")) == 1
    model_thinking._FACTS[key] = {"rate": None, "thinking": [300] * 8, "first": [], "gaps": [], "answer": []}
    assert adapter._local_limits(small, model_call_watch.LOCAL_LIMITS).thinking_tokens is None
    adapter.execute(small)  # its own length ends it; the watch does not
    assert len(_rows(log, "model_call.local_stopped")) == 1


# ---- The auditor's (B): the learned quiet limit leaves room for a reply written unseen ------------------------------------

def test_b_the_learned_quiet_limit_is_never_under_the_time_the_reply_takes_to_write_unseen():
    facts = {"rate": 10.0, "thinking": [], "first": [], "gaps": [0.5, 0.6], "answer": []}
    base = model_call_watch.LOCAL_LIMITS

    def quiet(rate, reply):
        return model_thinking.local_limits(base, {**facts, "rate": rate}, request_bytes=100, thinking_on=False,
                                           ready_known=True, max_output_tokens=reply).quiet
    assert quiet(10.0, 400) == 40.0       # 400 tokens at 10 a second, held back until complete
    assert quiet(10.0, 100) == 30.0       # the floor, above ten times its longest pause (6 s)
    assert quiet(10.0, 4096) == base.quiet  # never over today's limit
    assert quiet(None, 400) == base.quiet   # no rate learned: today's limit


# ---- Thinking that came back in the reply text (Codex 6) ---------------------------------------------------------------

@pytest.mark.parametrize("mode, text_tags, declared, expected", [
    # No probe record: the reply is left exactly as it came, thinking tokens reported and the tags declared or not.
    ("in_text", None, None, "<think>pondering</think>ready"),
    ("in_text_unreported", None, ("<think>", "</think>"), "<think>pondering</think>ready"),
    # The load's probe found its thinking left in the text: one leading closed block goes.
    ("in_text", ("<think>", "</think>"), None, "ready"),
])
def test_thinking_in_the_text_is_removed_only_on_a_load_whose_probe_found_it(stand_in, log, mode, text_tags, declared,
                                                                               expected):
    port, _seen = stand_in(mode)
    adapter = _adapter(port, text_thinking_tags=text_tags, thinking_tags=declared)
    assert adapter.execute(_ask(stream=False)).content == expected  # sent whole: AR asks for the usage report
    adapter.execute(_ask(stream=False))
    assert len(_rows(log, "model_call.thinking_in_text")) == (1 if expected == "ready" else 0)


def test_the_strip_takes_one_leading_closed_block_and_never_answer_text():
    tags = ("<think>", "</think>")
    assert strip_thinking("<think>a</think>ready <think>b</think>", tags)[0] == "ready <think>b</think>"
    assert strip_thinking("Use <think>x</think> tags like this.", tags) == ("Use <think>x</think> tags like this.", 0,
                                                                           False)
    assert strip_thinking("<think> is the tag name", tags) == ("<think> is the tag name", 0, True)


def test_an_unclosed_block_on_such_a_load_is_thinking_only_and_takes_the_thinking_used_the_reply_path(stand_in):
    port, _seen = stand_in("in_text_unclosed")
    plain = _adapter(port).execute(_ask(stream=False))
    assert plain.content == "<think>pondering and never stopping" and plain.finish_reason == "stop"  # no record
    request = _ask(stream=False)
    result = _adapter(port, text_thinking_tags=("<think>", "</think>")).execute(request)
    assert result.content == "" and result.finish_reason == "length" and result.reasoning_fields == ("text_block",)
    assert result.reasoning_chars == len("<think>pondering and never stopping")
    assert reply_budget_warning(request, result)["output_limit_stage"] == "reasoning"


def test_the_probe_records_thinking_left_in_the_text_and_executors_carry_only_that(stand_in):
    port, _seen = stand_in("in_text")
    client = InferencePrivateClient(port=port, served_model_id="m")
    verdict, _ = probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))
    assert verdict["text_tags"] == ["<think>", "</think>"] and verdict["state"] == "none_honoured"
    assert text_tags_from_verdict(verdict) == ("<think>", "</think>")
    port, _seen = stand_in("template")
    client = InferencePrivateClient(port=port, served_model_id="m")
    assert text_tags_from_verdict(probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10))[0]) is None


# ---- Codex 3: a form counts only if it improves on a baseline big enough to tell ---------------------------------------

def test_a_baseline_too_small_to_tell_is_inconclusive_and_keeps_nothing(stand_in):
    port, seen = stand_in("tiny")
    client = InferencePrivateClient(port=port, served_model_id="m")
    assert probe_thinking(lambda form: client.thinking_send(form, timeout_seconds=10)) == (None, "baseline_too_small")
    assert len(_sent(seen)) == 1  # nothing more is asked of a load that can't tell
    assert "17 multiplied by 23" in _sent(seen)[0]["last"]["content"]  # a prompt a thinking model thinks about


# ---- Codex 2: "off" is only an off form; "low" is sent and said as low, its reserve watch on ------------------------------

def test_a_route_that_only_lowers_thinking_is_never_sent_as_off(tmp_path, stand_in, limits_root):
    lowered = {"state": "lower", "off_form": None, "low_form": "effort_low", "baseline_tokens": 40,
               "seen": {"effort_low": 10}, "text_tags": None}
    assert form_for(lowered, "off") is None and forms_from_verdict(lowered) == {"low": "effort_low"}
    port, seen = stand_in("run_low")
    runner = _local_runner(tmp_path, port, thinking_forms={"low": "effort_low"})
    model_thinking._FACTS[facts_key(runner.provider.route)] = {"rate": None, "thinking": [50], "first": [], "gaps": [],
                                                               "answer": [14]}  # 64-token reply: 50 for thinking
    request = _step("only-low")
    assert runner.provider._local_limits(dataclasses.replace(request, reasoning_effort="low"),
                                         model_call_watch.LOCAL_LIMITS).thinking_tokens == 50  # the watch stays on
    assert runner.provider._local_limits(dataclasses.replace(request, reasoning_effort="none"),
                                         model_call_watch.LOCAL_LIMITS).thinking_tokens == 50
    tooled = dataclasses.replace(request, tools=(_TOOL,))
    planned = runner._thinking_turn_request(request.request_id, "a" * 64, 1, tooled, None)
    assert planned.reasoning_effort == "low"
    saved = _events(runner, request.request_id, "mediated_model_turn.thinking_planned")
    assert saved[0].payload["why"][0] == "setting_off_sent_low"


def test_f2_where_only_low_works_the_one_retry_says_low(tmp_path, stand_in, limits_root, monkeypatch):
    monkeypatch.setattr(model_thinking, "setting_level", lambda: "model_default")
    port, seen = stand_in("run_low")
    runner = _local_runner(tmp_path, port, thinking_forms={"low": "effort_low"})
    assert runner.run(_step("retry-low")).final_result.content == "done"
    sent = _sent(seen)
    assert [row["reasoning_effort"] for row in sent] == [None, "low"]
    rows = [row for row in runner.debug_log.rows if row["event_type"] == "harness.model_tools.thinking_used_reply"]
    assert rows[0]["details"]["retry"] == "low" and "thinking low" in rows[0]["message"]


# ---- Codex 4: the grown room is capped by the measured prompt and passes the fit check ----------------------------------

def test_the_grown_room_is_capped_by_the_measured_count_and_the_plan_passes_the_fit_check(tmp_path, stand_in,
                                                                                           limits_root):
    port, _seen = stand_in("run_template")
    runner = _local_runner(tmp_path, port, _prompt_token_counter=lambda request, **_: 6000,
                           supports_prompt_token_count=True)
    model_thinking._FACTS[facts_key(runner.provider.route)] = {"rate": None, "thinking": [3000], "first": [], "gaps": [],
                                                               "answer": []}
    budget = CountedRequestBudget(runner.provider)
    request = _step("measured")
    assert budget.admits(request) and not budget.admits(dataclasses.replace(request, max_output_tokens=64 + 3000))
    planned = runner._thinking_turn_request(request.request_id, "a" * 64, 1, request, None, budget)
    assert 64 < planned.max_output_tokens < 64 + 3000 and budget.admits(planned)
    # A plan the endpoint measures bigger than its room allowed is refused by the fit check: today's request is sent.
    runner.provider._prompt_token_counter = lambda request, **_: 6000 if request.max_output_tokens <= 64 else 7900
    budget, request = CountedRequestBudget(runner.provider), _step("refit")
    assert runner._thinking_turn_request(request.request_id, "a" * 64, 1, request, None, budget) == request
    assert _events(runner, request.request_id, "mediated_model_turn.thinking_planned") == []


# ---- Codex 5: the retry is a second attempt of the same turn ---------------------------------------------------------------

def test_f2_the_retry_uses_no_turn_of_its_own_and_its_decision_is_saved_once(tmp_path, stand_in, limits_root,
                                                                              monkeypatch):
    monkeypatch.setattr(model_thinking, "setting_level", lambda: "model_default")
    port, seen = stand_in("run_template")
    runner = _local_runner(tmp_path, port, max_turns=1, thinking_forms={"none": "template_off"})
    step = _step("one-turn")
    assert runner.run(step).final_result.content == "done"  # one turn, and still its one retry
    assert len(_sent(seen)) == 2
    decided = _events(runner, step.request_id, "mediated_model_turn.thinking_retry")
    assert [e.payload["retry"] for e in decided] == ["off"]
    # A resumed step reads the saved decision; it never decides again.
    other = _step("resumed")
    assert runner._thinking_retry(other.request_id, "a" * 64, 1, lambda: "room") == "room"
    assert runner._thinking_retry(other.request_id, "a" * 64, 1, lambda: pytest.fail("decided twice")) == "room"


# ---- Codex 1: an AR engine's checks are scheduled like requests ----------------------------------------------------------

def _fleet(generation=3, published=True):
    fleet = SimpleNamespace(
        _lock=threading.RLock(), _releasing_admissions={}, _supervisors={"inst": object()},
        _route_slots={"inst": threading.BoundedSemaphore(1)}, _active_invocations_by_instance={},
        route_line=RouteCallLine(), record={"state": "ready", "worker_generation": generation},
        published=published)
    fleet._get_record = lambda instance_id: fleet.record
    fleet.status = lambda instance_id, probe_health: {"published": fleet.published}
    fleet._route_has_slot = lambda instance_id: InferenceModelFleetManager._route_has_slot(fleet, instance_id)
    return fleet


def test_an_engines_thinking_check_waits_for_a_slot_behind_a_real_request(stand_in, limits_root):
    port, seen = stand_in("template")
    fleet = _fleet()
    slot = fleet._route_slots["inst"]
    assert slot.acquire(blocking=False)  # a real request holds the one slot
    engine = SimpleNamespace(configuration=SimpleNamespace(semantic_sha256="d" * 64),
                             _client=InferencePrivateClient(port=port, served_model_id="m"),
                             _worker_snapshot=SimpleNamespace(generation=3),
                             _startup_stop_requested=threading.Event(), _emit=lambda **row: None,
                             _probe_line=lambda generation, run, **options: InferenceModelFleetManager._probe_in_line(
                                 fleet, "inst", generation, run, **options))
    check = threading.Thread(target=InferenceModelWorkerSupervisor._learn_thinking, args=(engine, 3))
    check.start()
    time.sleep(1.5)
    assert _sent(seen) == []  # nothing reaches the engine while the request has the slot
    slot.release()
    fleet.route_line.released()
    check.join(timeout=60)
    assert thinking_verdict(limits_root, local_tools_key("d" * 64))["off_form"] == "template_off"
    assert len(_sent(seen)) == 5 and fleet._active_invocations_by_instance == {} and slot.acquire(blocking=False)


def test_a_check_is_counted_as_in_use_pinned_to_its_generation_and_waits_for_publishing():
    fleet = _fleet()
    seen = []
    assert InferenceModelFleetManager._probe_in_line(
        fleet, "inst", 3, lambda: seen.append(dict(fleet._active_invocations_by_instance)) or "sent",
        wait=True, stopped=lambda: False) == "sent"
    assert seen == [{"inst": 1}] and fleet._active_invocations_by_instance == {}
    fleet.record = {"state": "ready", "worker_generation": 4}  # restarted meanwhile
    with pytest.raises(ModelExecutionCancelled):
        InferenceModelFleetManager._probe_in_line(fleet, "inst", 3, lambda: pytest.fail(), wait=True,
                                                  stopped=lambda: False)
    fleet = _fleet(published=False)
    fleet.record = {"state": "starting", "worker_generation": None}
    # Inside its own start (wait False) the route is unpublished, so no request can be there: it goes at once.
    assert InferenceModelFleetManager._probe_in_line(fleet, "inst", 3, lambda: "now", wait=False,
                                                     stopped=lambda: False) == "now"
    stop = threading.Event()
    got = []
    waiter = threading.Thread(target=lambda: got.append(InferenceModelFleetManager._probe_in_line(
        fleet, "inst", 3, lambda: "after", wait=True, stopped=stop.is_set)))
    waiter.start()
    time.sleep(0.6)
    assert got == []  # the thinking check waits for the route to be published
    fleet.record, fleet.published = {"state": "ready", "worker_generation": 3}, True
    waiter.join(timeout=10)
    assert got == ["after"]


# ---- The turn runner: the setting, F1, F2 and the later-turn words ------------------------------------------------------

def _local_runner(tmp_path, port, window=8192, max_turns=8, **attributes):
    environment = _environment(tmp_path)
    route = ModelRoute(environment.binding.route.provider_id, f"http://127.0.0.1:{port}/v1",
                       environment.binding.route.model, "local_only")
    environment = dataclasses.replace(environment, binding=dataclasses.replace(environment.binding, route=route))
    provider = OpenAICompatibleModelAdapter(environment.binding.route, context_tokens=window, timeout_seconds=60)
    for name, value in attributes.items():
        setattr(provider, name, value)
    runner, _ = _turn_runner(environment, provider, _registry(lambda _context, args: {"value": args["value"]}),
                             max_turns=max_turns)
    runner.debug_log = _Log()
    return runner


def _step(name, max_output=64):
    return ModelRequest("thinkfit1-" + name, (ModelMessage("system", "Do the step."),
                                              ModelMessage("user", "Answer done.")),
                        max_output_tokens=max_output, stream=False)


_TOOL = ModelToolDefinition(**{key: _TOOLS_PROBE_BODY["tools"][0]["function"][key]
                                for key in ("name", "description", "parameters")})


def _events(runner, run_id, event_type):
    return [e for e in runner._events(run_id) if e.event_type == event_type]


def test_setting_unset_is_off_on_a_tool_turn_where_the_load_honours_it(tmp_path, stand_in, limits_root):
    port, seen = stand_in("run_template")
    runner = _local_runner(tmp_path, port, thinking_forms={"none": "template_off"})
    result = runner.run(_step("setting-off"))
    assert result.final_result.content == "done"
    sent = _sent(seen)
    assert len(sent) == 1 and sent[0]["template"] == {"enable_thinking": False}


def test_f2_a_reply_spent_on_thinking_gets_one_retry_with_thinking_off(tmp_path, stand_in, limits_root, monkeypatch):
    monkeypatch.setattr(model_thinking, "setting_level", lambda: "model_default")
    port, seen = stand_in("run_template")
    runner = _local_runner(tmp_path, port, thinking_forms={"none": "template_off"})
    result = runner.run(_step("retry-off"))
    assert result.final_result.content == "done"
    sent = _sent(seen)
    assert len(sent) == 2 and sent[0]["template"] is None and sent[1]["template"] == {"enable_thinking": False}
    rows = [row for row in runner.debug_log.rows if row["event_type"] == "harness.model_tools.thinking_used_reply"]
    assert len(rows) == 1 and rows[0]["durable"] is True and rows[0]["outcome"] == "retrying"
    assert rows[0]["details"]["retry"] == "off" and rows[0]["details"]["reply_tokens"] == 64


def test_f2_where_no_switch_works_it_retries_once_with_more_room_then_says_so(tmp_path, stand_in, limits_root):
    port, seen = stand_in("run_ignores")
    runner = _local_runner(tmp_path, port)
    with pytest.raises(ModelProviderError) as failed:
        runner.run(_step("retry-room"))
    assert failed.value.code == "output_budget_exhausted", str(failed.value)
    assert "The model used its whole reply on thinking" in str(failed.value) and "after one retry" in str(failed.value)
    sent = _sent(seen)
    assert len(sent) == 2 and sent[0]["max_tokens"] == 64 and sent[1]["max_tokens"] > 64
    outcomes = [row["outcome"] for row in runner.debug_log.rows
                if row["event_type"] == "harness.model_tools.thinking_used_reply"]
    assert outcomes == ["retrying", "failed"]


def test_f1_while_thinking_is_on_the_reply_room_grows_by_the_routes_learned_reserve(tmp_path, stand_in, limits_root,
                                                                                     monkeypatch):
    monkeypatch.setattr(model_thinking, "setting_level", lambda: "model_default")
    port, seen = stand_in("run_template")
    runner = _local_runner(tmp_path, port, thinking_forms={"none": "template_off"})
    model_thinking._FACTS[facts_key(runner.provider.route)] = {"rate": None, "thinking": [300, 900], "first": [],
                                                               "gaps": [], "answer": []}
    runner.run(_step("reserve"))
    assert _sent(seen)[0]["max_tokens"] == 64 + 900
    planned = _events(runner, _step("reserve").request_id, "mediated_model_turn.thinking_planned")
    assert planned and planned[0].payload["why"] == ["thinking_reserve"]


def test_the_saved_plan_is_what_a_resumed_turn_sends(tmp_path, stand_in, limits_root):
    """A turn's plan is saved before inference; a resumed process (which no longer knows it was a retry) sends the
    saved plan, not a new one; a plan saved for another request is refused."""
    port, _seen = stand_in("run_template")
    runner = _local_runner(tmp_path, port, thinking_forms={"none": "template_off"})
    request = _step("resume")
    first = runner._thinking_turn_request(request.request_id, "a" * 64, 1, request, "off")
    assert first.reasoning_effort == "none"
    resumed = runner._thinking_turn_request(request.request_id, "a" * 64, 1, request, None)
    assert resumed == first
    from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
    with pytest.raises(MediatedModelToolTurnIndeterminate):
        runner._thinking_turn_request(request.request_id, "a" * 64, 1, dataclasses.replace(request, max_output_tokens=65),
                                      None)


def test_c_a_later_turn_that_cannot_fit_says_so_in_plain_words_with_whole_numbers(tmp_path, stand_in, limits_root):
    port, seen = stand_in("run_calls")
    runner = _local_runner(tmp_path, port, window=4096, max_turns=12)
    with pytest.raises(ModelProviderError) as refused:
        runner.run(_step("later", max_output=256))
    assert refused.value.code == "context_budget_exhausted"
    message = str(refused.value)
    turns = len(_sent(seen))
    assert f"After {turns} turns: this model's window is 4096 tokens per sequence; the next turn needs about " in message
    rows = [row for row in runner.debug_log.rows
            if row["event_type"] == "harness.model_tools.context.local_window_too_small"]
    assert len(rows) == 1 and rows[0]["durable"] is True
    details = rows[0]["details"]
    assert details["turn"] == turns + 1 and details["turns_done"] == turns and details["needed_tokens"] > 4096
    assert f"needs about {details['needed_tokens']}, of which the step's history needs about " in message


# ---- The setting -------------------------------------------------------------------------------------------------------

def test_the_setting_is_one_ordinary_validated_choice_and_unset_keeps_the_documents_hash():
    for value in ("off", "low", "model_default"):
        assert normalize_settings({**defaults(), "local_worker_thinking": value})["local_worker_thinking"] == value
    with pytest.raises(ValueError, match="Local worker thinking must be off, low or model default"):
        normalize_settings({**defaults(), "local_worker_thinking": "high"})
    assert "local_worker_thinking" not in PERSON_ONLY_SETTINGS
    older = normalize_settings(defaults())
    assert "local_worker_thinking" not in older and _hash(older) == _hash(normalize_settings(dict(older)))
