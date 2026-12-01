"""SE1 + SE2: thinking left in a local reply's text is removed only where it is a thinking preamble, and a probed
load is sent only the thinking level its probe found it honours. Offline: the only server is a stub on 127.0.0.1."""
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

from agent_rocko import model_request_context, model_thinking
from agent_rocko.model_provider import (
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelRoute,
    OpenAICompatibleModelAdapter,
    lmstudio_level,
    sent_body,
)

TAGS = model_thinking.STANDARD_TAGS
JSON_MENTION = '{"patch": "strip </think> preamble", "ok": true}'
PROSE = ("To fix it, drop the text before </think> and keep the rest.\nThen </think> is gone.",
         "The model ends its thinking with </think> on most loads.",
         "first line\nsecond line mentions </think> here\nthird line",
         "one\n</think>\ntwo\n</think>\nthree")
VERDICT = {"state": "none_honoured", "off_form": None, "low_form": None, "baseline_tokens": 64, "seen": {},
           "text_tags": None}


def _adapter(probed, provider_id="lmstudio", privacy="local_only"):
    adapter = object.__new__(OpenAICompatibleModelAdapter)
    adapter.route = SimpleNamespace(privacy=privacy, provider_id=provider_id, endpoint="http://127.0.0.1:9", model="m")
    if probed:
        adapter.text_thinking_tags = TAGS
    return adapter


def _reply(content, **more):
    return {"content": content, "content_seen": True, "finish_reason": "stop", "tool_calls": [], **more}


def _executor(forms, provider_id="lmstudio", privacy="local_only"):
    return SimpleNamespace(route=SimpleNamespace(provider_id=provider_id, privacy=privacy), thinking_forms=forms)


# ---- SE1: the reply text ---------------------------------------------------------------------------------------

def test_json_mentioning_end_tag_is_unchanged():
    for probed in (False, True):
        reply = _reply(JSON_MENTION)
        assert _adapter(probed)._strip_thinking_text(reply) == reply, probed
    assert model_thinking.strip_thinking(JSON_MENTION, TAGS) == (JSON_MENTION, 0, False)


def test_prose_mentioning_end_tag_mid_line_is_unchanged():
    for probed in (False, True):
        for text in PROSE:
            reply = _reply(text)
            assert _adapter(probed)._strip_thinking_text(reply) == reply, text


def test_thinking_only_stray_close_ends_by_length():
    text = "reasoning\n</think>"
    for probed in (False, True):
        out = _adapter(probed)._strip_thinking_text(_reply(text))
        assert out["finish_reason"] == "length"
        assert out["content"] == "" and out["content_seen"] is False
        assert out["reasoning"] == {"chars": len(text), "fields": ("text_block",)}


def test_thinking_only_with_tool_calls_is_not_a_length_end():
    calls = [{"id": "1"}]
    out = _adapter(True)._strip_thinking_text(_reply("reasoning\n</think>", tool_calls=calls))
    assert out["finish_reason"] == "stop" and out["tool_calls"] == calls and out["content"] == ""


def test_stray_close_alone_on_its_line_is_a_preamble():
    for probed in (False, True):
        out = _adapter(probed)._strip_thinking_text(_reply("steps\n</think>\nThe answer is 4."))
        assert out["content"] == "The answer is 4." and out["finish_reason"] == "stop" and out["content_seen"] is True
    out = _adapter(False)._strip_thinking_text(_reply("steps\n  </think>  \n\n" + JSON_MENTION.replace("</think> ", "")))
    assert json.loads(out["content"]) == {"patch": "strip preamble", "ok": True}


def test_leading_block_on_probed_load():
    out = _adapter(True)._strip_thinking_text(_reply("<think>a</think>\nB"))
    assert out["content"] == "B" and out["finish_reason"] == "stop"
    only = _adapter(True)._strip_thinking_text(_reply("<think>a</think>\n"))
    assert only["content"] == "" and only["finish_reason"] == "length"
    assert only["reasoning"]["fields"] == ("text_block",)
    unprobed = _reply("<think>a</think>\nB")  # As before: a load never probed keeps a leading block.
    assert _adapter(False)._strip_thinking_text(unprobed) == unprobed


def test_other_replies_are_unchanged():
    for reply in (_reply("plain answer"), _reply(""), _reply("steps\n</think>\nanswer", reasoning={"chars": 3}),
                  _reply("a <think>b</think> c")):
        assert _adapter(True)._strip_thinking_text(reply) == reply
    hosted = _reply("steps\n</think>\nanswer")
    assert _adapter(True, privacy="remote_allowed")._strip_thinking_text(hosted) == hosted


# ---- SE2: the level a probed load is sent ------------------------------------------------------------------------

def test_forms_from_verdict_tells_probed_none_from_unprobed():
    assert model_thinking.valid_verdict(VERDICT)
    assert model_thinking.forms_from_verdict(VERDICT) == {}
    assert model_thinking.forms_from_verdict(None) is None
    assert model_thinking.forms_from_verdict({"state": "off"}) is None
    low = {**VERDICT, "state": "lower", "low_form": "effort_low"}
    assert model_thinking.forms_from_verdict(low) == {"low": "effort_low"}


def test_forms_from_verdict_refuses_an_unhashable_form():
    for form in ([], {}):
        try:
            result = model_thinking.forms_from_verdict({**VERDICT, "off_form": form})
        except TypeError as error:
            raise AssertionError("gap: an unhashable saved off_form raised %r" % error) from error
        assert result is None


def test_honours_probed_empty_is_not_unprobed():
    for effort in ("none", "low"):
        assert model_thinking.honours(_executor(None), effort) is True
        assert model_thinking.honours(_executor({}), effort) is False
    assert model_thinking.honours(_executor({"low": "effort_low"}), "none") is False
    assert model_thinking.honours(_executor({"low": "effort_low"}), "low") is True
    assert model_thinking.honours(_executor({}, provider_id="agent-rocko-local"), "none") is True


def test_sendable_effort_with_probed_forms():
    assert model_thinking.sendable_effort(_executor({}), "none") == "none"
    assert model_thinking.sendable_effort(_executor(None), "none") == "none"
    assert model_thinking.sendable_effort(_executor({"low": "effort_low"}), "none") == "low"
    assert model_thinking.sendable_effort(_executor({"none": "template_off"}), "none") == "none"


def _request(**more):
    return ModelRequest(request_id="r1", messages=(ModelMessage("user", "hi"),), max_output_tokens=64, stream=False,
                        **more)


def test_sent_body_respects_probed_forms():
    route = ModelRoute("lmstudio", "http://127.0.0.1:1234/v1", "m", privacy="local_only")
    request = _request(reasoning_effort="none")
    probed = json.loads(sent_body(route, request, thinking_forms={}))
    assert "reasoning_effort" not in probed, probed
    unprobed = json.loads(sent_body(route, request, thinking_forms=None))
    assert unprobed.get("reasoning_effort") == "none", unprobed
    assert lmstudio_level(route, request, None, {}) is None
    assert lmstudio_level(route, request, None, None) == "none"
    assert lmstudio_level(route, request, None) == "none"


# ---- A stub server on 127.0.0.1 ----------------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.server.seen_body = json.loads(self.rfile.read(length).decode("utf-8"))
        reply = {"id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": "m",
                 "choices": [{"index": 0, "message": {"role": "assistant", "content": self.server.reply_text},
                              "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}}
        data = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        return


@contextmanager
def _stub(reply_text="ok", *, setting="off", context_tokens=4096):
    """(adapter, server) of a local LM Studio route whose requests reach a stub that answers reply_text."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.reply_text = reply_text
    server.seen_body = None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        route = ModelRoute("lmstudio", "http://127.0.0.1:1234/v1", "m", privacy="local_only")
        model_request_context.learn_no_stream(route)
        transport = SimpleNamespace(endpoint=lambda: "http://127.0.0.1:%d" % server.server_address[1])
        adapter = OpenAICompatibleModelAdapter(route, context_tokens=context_tokens, local_transport=transport)
        adapter.learns_facts = False
        with mock.patch.object(model_request_context, "route_bytes_per_token", return_value=4), \
                mock.patch.object(model_thinking, "setting_level", return_value=setting):
            yield adapter, server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_tight_slot_on_probed_none_honoured_sends_no_effort():
    with _stub() as (adapter, server):
        adapter.thinking_forms = {}
        result = adapter.execute(_request())
        body = server.seen_body
    assert body is not None and "reasoning_effort" not in body, body
    assert result.wire_reasoning_effort is None


def test_tight_slot_on_probed_low_only_sends_low():
    with _stub() as (adapter, server):
        adapter.thinking_forms = {"low": "effort_low"}
        result = adapter.execute(_request())
        body = server.seen_body
    assert body.get("reasoning_effort") == "low", body
    assert result.wire_reasoning_effort == "low"


def test_tight_slot_on_unprobed_load_still_sends_the_setting():
    with _stub() as (adapter, server):
        result = adapter.execute(_request())
        body = server.seen_body
    assert body.get("reasoning_effort") == "none", body
    assert result.wire_reasoning_effort == "none"


def test_required_json_thinking_only_reply_ends_by_length():
    """The reply's thinking is removed before the required JSON is judged: a thinking-only reply is the model's
    output limit reached (finish_reason "length"), not invalid JSON."""
    with _stub("reasoning\n</think>") as (adapter, _server):
        try:
            adapter.execute(_request(require_json_object=True))
        except ModelProviderError as error:
            failure = error
        else:
            raise AssertionError("a thinking-only reply was taken as the required JSON")
    assert failure.code == "output_budget_exhausted", failure.code
    assert failure.response_observation is not None
    assert failure.response_observation.finish_reason == "length"
    assert failure.response_observation.content_chars == 0


def test_required_json_after_a_thinking_preamble_is_accepted():
    with _stub('steps\n</think>\n{"answer": 4}') as (adapter, _server):
        try:
            result = adapter.execute(_request(require_json_object=True))
        except ModelProviderError as error:
            raise AssertionError("gap: required JSON after a thinking preamble was rejected: %s" % error) from error
    assert result.content == '{"answer": 4}'
    assert result.finish_reason == "stop"


def test_required_json_mentioning_end_tag_is_returned_whole():
    with _stub(JSON_MENTION) as (adapter, _server):
        result = adapter.execute(_request(require_json_object=True))
    assert result.content == JSON_MENTION


def test_reply_without_required_json_is_stripped_once():
    with _stub("steps\n</think>\nThe answer is 4.") as (adapter, _server):
        result = adapter.execute(_request())
    assert result.content == "The answer is 4."
    with _stub("reasoning\n</think>") as (adapter, _server):
        result = adapter.execute(_request())
    assert result.content == "" and result.finish_reason == "length"
