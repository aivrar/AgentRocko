"""Chat formatting and its trained stop token reach both native inference paths."""
import ast
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import sys
import threading

import pytest

WORKER = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"


def run(monkeypatch, variant, streaming, *, token=32003, changed=None, api="legacy", repeated=False):
    requests = []
    calls = []
    registrations = []
    weight_loads = []

    class Inputs(dict):
        def to(self, device):
            assert device == "cuda:0"
            return self

    class Tokenizer:
        unk_token_id = 0
        eos_token_id = 2

        registered = False

        def __len__(self):
            return 53520 + int(changed == "vocabulary" and self.registered)

        def add_special_tokens(self, values, replace_additional_special_tokens=True):
            assert values == {"additional_special_tokens": ["<eos>"]}
            assert replace_additional_special_tokens is False
            self.registered = True
            registrations.append(self)
            return 0

        def get_added_vocab(self):
            return {"<soim>": 40196, "<\U0001f4401>": 32005, "<sosp>": 41222,
                    "<\U0001f5e3\ufe0f1>": 40199, "<somu>": 49416, "<\U0001f3b61>": 41225,
                    "<soau>": 53514, "<\U0001f4421>": 49419, "<eos>": 32003,
                    "[Human]": 32000, "hello": 100}

        def convert_tokens_to_ids(self, text):
            assert text == "<eos>"
            return token + int(changed == "identity" and self.registered)

        def __call__(self, text, **kwargs):
            requests.append(text)
            return Inputs(input_ids=SimpleNamespace(shape=(1, 3)))

        def decode(self, ids, **kwargs):
            assert ids == [4, 5]
            return "Correct text."

    def generate(**kwargs):
        calls.append(kwargs)
        return [[1, 2, 3, 4, 5]]

    model = SimpleNamespace(generate=generate, eval=lambda:None)
    tokenizer = Tokenizer()
    if api == "current":
        legacy = tokenizer.add_special_tokens
        def current(values, replace_extra_special_tokens=True):
            return legacy(values, replace_additional_special_tokens=replace_extra_special_tokens)
        tokenizer.add_special_tokens = current
    elif api == "unknown":
        def unsupported(values):
            raise AssertionError("Unknown registration API must not be called")
        tokenizer.add_special_tokens = unsupported

    def stream(model_arg, processor, inputs, kwargs, abort):
        assert model_arg is model and processor is tokenizer and not abort.is_set()
        calls.append(kwargs)
        yield {"text": "Correct text."}

    names = {"_prepare_anygpt_text_generation", "_anygpt_text_request", "_load_anygpt",
             "_infer_anygpt", "_infer_anygpt_stream"}
    tree = ast.parse(WORKER.read_text(encoding="utf-8-sig"))
    module = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names], type_ignores=[])
    namespace = dict(_variant_weights_dir=variant, _device="cuda:0", threading=threading,
                     _get_loaded_model_obj=lambda: loaded,
                     _model_input_device=lambda *args: "cuda:0", _hf_stream_generate=stream,
                     _precision="bf16", _TRUST_REMOTE_CODE=False,
                     _resolve_precision=lambda *args:"bf16", _hf_load_kwargs=lambda *args:{},
                     omni_weights_path=lambda *args:WORKER.parent, logger=SimpleNamespace(info=lambda *args:None))
    def load_weights(*args, **kwargs):
        if variant != "anygpt-base":
            assert registrations == [tokenizer], "Preparation must precede any weight allocation"
        weight_loads.append(1)
        return model
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoTokenizer=SimpleNamespace(from_pretrained=lambda *args, **kwargs:tokenizer),
        AutoModelForCausalLM=SimpleNamespace(from_pretrained=load_weights)))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(no_grad=nullcontext))
    exec(compile(module, str(WORKER), "exec"), namespace)
    loaded = namespace["_load_anygpt"]("cuda:0")
    params = {"text": "Give a friendly greeting.", "max_new_tokens": 20, "temperature": 0}
    if streaming:
        result = list(namespace["_infer_anygpt_stream"](params, threading.Event()))
        assert result == [{"text": "Correct text."}]
    else:
        assert namespace["_infer_anygpt"](params) == {"text": "Correct text."}
    assert calls[0]["max_new_tokens"] == 20 and calls[0]["do_sample"] is False
    if repeated:
        saved = loaded["text_generation_options"].copy()
        calls[0]["suppress_tokens"].append(999999)
        namespace["_infer_anygpt"](params)
        list(namespace["_infer_anygpt_stream"](params, threading.Event()))
        assert all(999999 not in call["suppress_tokens"] for call in calls[1:])
        assert loaded["text_generation_options"] == saved
        assert registrations == [tokenizer] and weight_loads == [1]
        registrations.clear()
        loaded = namespace["_load_anygpt"]("cuda:0")
        assert registrations == [tokenizer] and weight_loads == [1, 1]
    return requests[0], calls[0]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("variant", [None, "anygpt", "anygpt-base"])
def test_checkpoint_protocol_and_stop_are_applied_to_actual_model_call(monkeypatch, streaming, variant):
    prompt, kwargs = run(monkeypatch, variant, streaming)
    if variant == "anygpt-base":
        assert prompt == "Give a friendly greeting."
        assert "eos_token_id" not in kwargs
    else:
        assert prompt == (
            "You are an AI assistant named MMGPT who can understand and generate "
            "multimodal content, including text, speech, images and audio.\n"
            "[Human]: Give a friendly greeting. Please interpret the user's text input, "
            "create a textual response.<eoh>\n[MMGPT]:"
        )
        assert kwargs["eos_token_id"] == [32003, 2]
        assert kwargs["suppress_tokens"] == [32005, 40196, 40199, 41222, 41225, 49416, 49419, 53514]


@pytest.mark.parametrize("streaming", [False, True])
def test_missing_chat_stop_token_refuses_before_generation(monkeypatch, streaming):
    with pytest.raises(ValueError, match="trained end-of-turn token"):
        run(monkeypatch, "anygpt", streaming, token=0)


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("changed", ["vocabulary", "identity"])
def test_changed_token_registration_refuses_before_generation(monkeypatch, streaming, changed):
    with pytest.raises(ValueError, match="changed the vocabulary"):
        run(monkeypatch, "anygpt", streaming, changed=changed)


@pytest.mark.parametrize("streaming", [False, True])
def test_current_transformers_registration_api(monkeypatch, streaming):
    _, options = run(monkeypatch, "anygpt", streaming, api="current")
    assert options["eos_token_id"] == [32003, 2]


def test_unknown_registration_api_refuses_before_mutation(monkeypatch):
    with pytest.raises(ValueError, match="supported additive"):
        run(monkeypatch, "anygpt", False, api="unknown")


def test_plain_and_stream_reuse_preparation_and_copy_options(monkeypatch):
    run(monkeypatch, "anygpt", False, api="current", repeated=True)
