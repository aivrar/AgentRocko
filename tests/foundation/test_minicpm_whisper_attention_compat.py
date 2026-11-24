"""MiniCPM-o's legacy Whisper attention call contract on current Transformers."""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest


WORKER = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"


def _shim():
    tree = ast.parse(WORKER.read_text(encoding="utf-8"))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name == "_ensure_minicpm_whisper_attention_registry"]
    namespace = {}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(WORKER), "exec"), namespace)
    return namespace["_ensure_minicpm_whisper_attention_registry"]


class _CurrentWhisperAttention:
    """Stand-in with the current upstream signature: plural cache, 2-tuple result."""

    def __init__(self, **kwargs):
        self.init_kwargs = kwargs

    def forward(self, hidden_states, key_value_states=None, past_key_values=None,
                attention_mask=None, output_attentions=False, **kwargs):
        assert "past_key_value" not in kwargs and "layer_head_mask" not in kwargs
        if past_key_values is not None:
            past_key_values.append(hidden_states)
        return f"out:{hidden_states}", "weights"


def _registry():
    module = SimpleNamespace(WhisperAttention=_CurrentWhisperAttention)
    assert _shim()(module) is True
    assert _shim()(module) is False, "An existing registry is never replaced"
    return module.WHISPER_ATTENTION_CLASSES


def test_every_backend_maps_to_one_adapter_and_constructor_is_unchanged():
    registry = _registry()
    assert {"eager", "sdpa", "flash_attention_2"} <= set(registry)
    assert len(set(registry.values())) == 1
    layer = registry["sdpa"](embed_dim=8, num_heads=2, dropout=0.0, config=None, layer_idx=3)
    assert layer.init_kwargs["layer_idx"] == 3


def test_singular_streaming_cache_is_forwarded_updated_and_returned():
    layer = _registry()["sdpa"](embed_dim=8, num_heads=2)
    cache = []
    out, weights, returned = layer.forward(
        hidden_states="chunk-1", attention_mask=None, layer_head_mask=None,
        output_attentions=False, past_key_value=cache,
    )
    assert (out, weights) == ("out:chunk-1", "weights")
    assert returned is cache and cache == ["chunk-1"], "Encoder keys/values must be appended"
    layer.forward(hidden_states="chunk-2", past_key_value=cache)
    assert cache == ["chunk-1", "chunk-2"]


def test_no_cache_returns_none_and_real_head_mask_fails_closed():
    layer = _registry()["eager"](embed_dim=8, num_heads=2)
    assert layer.forward(hidden_states="x", past_key_value=None)[2] is None
    with pytest.raises(NotImplementedError):
        layer.forward(hidden_states="x", layer_head_mask=[1.0, 0.0])
    with pytest.raises(TypeError):
        layer.forward(hidden_states="x", past_key_value=[], past_key_values=[])
