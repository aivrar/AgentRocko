"""Exercise actual inference adapters with the speech module absent."""
import ast
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import sys
import threading

import pytest

WORKER = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"


@pytest.mark.parametrize("engine", ["qwen_omni_3b", "qwen_omni_7b", "qwen3_omni"])
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("image", [False, True])
def test_text_and_stream_use_qualified_generator_without_speech(monkeypatch, engine, streaming, image):
    calls = []
    moved = []
    messages = []
    abort = threading.Event()

    class Input:
        shape = (1, 3)
        def to(self, device):
            moved.append(device)
            return self

    class Output:
        def __getitem__(self, key):
            assert key == (slice(None), slice(3, None))
            return [[4, 5]]

    def generate(**kwargs):
        calls.append(kwargs)
        return Output()

    thinker = SimpleNamespace(generate=generate, device="cuda:1")
    def broken_wrapper(**kwargs):
        raise AssertionError("Talkerless Qwen2.5 wrapper must never run")
    model = SimpleNamespace(thinker=thinker, generate=broken_wrapper, device="cuda:0")
    if engine == "qwen3_omni":
        # The real composite wrapper defaults the thinker limit separately and
        # lets that value overwrite ordinary max_new_tokens during its merge.
        def composite_generate(thinker_max_new_tokens=1024, **kwargs):
            kwargs["max_new_tokens"] = thinker_max_new_tokens
            return generate(**kwargs)
        model = SimpleNamespace(generate=composite_generate, device="cuda:1")

    def template(value, **kwargs):
        messages.extend(value)
        return {"input_ids": Input(), "attention_mask": Input()}
    def decode(ids, **kwargs):
        assert ids == [[4, 5]] and kwargs["skip_special_tokens"] is True
        return ["A grounded answer."]
    processor = SimpleNamespace(apply_chat_template=template, batch_decode=decode)
    def stream(generator, codec, inputs, options, flag):
        assert generator is (thinker if engine != "qwen3_omni" else model)
        assert codec is processor and flag is abort
        if flag.is_set():
            return
        generator.generate(**inputs, **options)
        yield {"text": "A grounded answer."}
    names = {"_omni_text_generator", "_model_input_device", "_infer_qwen_omni", "_infer_qwen_omni_stream"}
    tree = ast.parse(WORKER.read_text(encoding="utf-8-sig"))
    module = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names], type_ignores=[])
    namespace = dict(_model_name=engine, _device="cuda:0", threading=threading,
        _get_loaded_model_obj=lambda: {"model": model, "processor": processor},
        _reject_unwired_omni_media=lambda params: None,
        _decode_image=lambda encoded: "decoded-image", _hf_stream_generate=stream)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(no_grad=nullcontext))
    exec(compile(module, str(WORKER), "exec"), namespace)
    params = {"text": "Describe briefly.", "max_new_tokens": 32, "temperature": 0, "top_p": .8}
    if image:
        params["image"] = "fixture"
    if streaming:
        result = list(namespace["_infer_qwen_omni_stream"](params, abort))
        assert result == [{"text": "A grounded answer."}]
        abort.set()
        assert list(namespace["_infer_qwen_omni_stream"](params, abort)) == []
    else:
        assert namespace["_infer_qwen_omni"](params) == {"text": "A grounded answer."}
    assert len(calls) == 1
    assert set(moved) == {"cuda:1"}
    assert calls[0]["max_new_tokens"] == 32 and calls[0]["do_sample"] is False
    assert calls[0]["top_p"] == .8
    assert ("return_audio" in calls[0]) == (engine == "qwen3_omni")
    assert messages[0]["content"][-1] == {"type": "text", "text": params["text"]}
    if image:
        assert messages[0]["content"][0] == {"type": "image", "image": "decoded-image"}
