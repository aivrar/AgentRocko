"""Keep the pinned TTS cache format at its own decoder boundary."""
import ast
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


def _helper():
    path = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    ns = {}
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                 and n.name == "_ensure_minicpm_tts_cache_compat"],
                            type_ignores=[]), str(path), "exec"), ns)
    return ns["_ensure_minicpm_tts_cache_compat"]


def _runtime(monkeypatch, *, old=False, wrong_result=False):
    class Cache:
        def __init__(self, ddp_cache_data, config):
            self.layers = [SimpleNamespace(keys=k, values=v) for k, v in ddp_cache_data]

    if old:
        Cache.from_legacy_cache = lambda data: data
    monkeypatch.setitem(sys.modules, "transformers.cache_utils", SimpleNamespace(DynamicCache=Cache))
    calls = []

    def forward(*args, **kwargs):
        calls.append((args, kwargs))
        past = kwargs.get("past_key_values")
        return SimpleNamespace(past_key_values=object() if wrong_result else past)

    decoder = SimpleNamespace(config=SimpleNamespace(num_hidden_layers=2), forward=forward)
    model = {"model": SimpleNamespace(tts=SimpleNamespace(model=decoder))}
    return model, decoder, forward, calls


def test_current_decoder_uses_native_cache_and_returns_identical_tensors(monkeypatch):
    model, decoder, original, calls = _runtime(monkeypatch)
    helper = _helper()
    assert helper(model)
    assert not helper(model)
    pairs = [(object(), object()), (object(), object())]
    mask, positions = object(), object()
    result = decoder.forward("embeddings", past_key_values=pairs, attention_mask=mask,
                             position_ids=positions, use_cache=True)
    assert calls[0][0] == ("embeddings",)
    passed = calls[0][1]
    assert passed["attention_mask"] is mask and passed["position_ids"] is positions
    assert passed["past_key_values"] is not pairs
    assert all(a is c and b is d for (a, b), (c, d) in zip(pairs, result.past_key_values))
    # A genuine native cache must pass unchanged; no global class is patched.
    cache = passed["past_key_values"]
    assert decoder.forward(past_key_values=cache).past_key_values is cache
    assert original(past_key_values=pairs).past_key_values is pairs


def test_older_cache_contract_is_untouched(monkeypatch):
    model, decoder, original, calls = _runtime(monkeypatch, old=True)
    assert not _helper()(model)
    assert decoder.forward is original and not calls


@pytest.mark.parametrize("pairs", [[], [(1, 2)], [(1, 2), (3,)]])
def test_bad_cache_is_refused_before_decoder(monkeypatch, pairs):
    model, decoder, original, calls = _runtime(monkeypatch)
    assert _helper()(model)
    with pytest.raises(RuntimeError, match="invalid legacy KV"):
        decoder.forward(past_key_values=pairs)
    assert not calls


def test_unexpected_native_cache_is_not_silently_accepted(monkeypatch):
    model, decoder, original, calls = _runtime(monkeypatch, wrong_result=True)
    assert _helper()(model)
    with pytest.raises(RuntimeError, match="unexpected KV"):
        decoder.forward(past_key_values=[(1, 2), (3, 4)])
    assert len(calls) == 1


def test_successive_tts_steps_reuse_native_cache_and_release_consumed_view(monkeypatch):
    import gc
    import weakref

    model, decoder, original, calls = _runtime(monkeypatch)
    assert _helper()(model)
    first = decoder.forward(past_key_values=[(object(), object()), (object(), object())])
    cache = calls[-1][1]["past_key_values"]
    reference = weakref.ref(cache)
    prior = first.past_key_values
    second = decoder.forward(past_key_values=prior)
    assert calls[-1][1]["past_key_values"] is cache
    # An old retained legacy view must not retain the advancing native cache.
    calls.clear()
    del cache, first, second
    gc.collect()
    assert reference() is None
    assert len(prior) == 2


@pytest.mark.parametrize("change", ["replace", "stale", "other_decoder", "config"])
def test_cache_view_rebuilds_after_identity_changes(monkeypatch, change):
    model, decoder, original, calls = _runtime(monkeypatch)
    assert _helper()(model)
    view = decoder.forward(past_key_values=[(object(), object()), (object(), object())]).past_key_values
    old_cache = calls[-1][1]["past_key_values"]
    if change == "replace":
        view[0] = (object(), view[0][1])
    elif change == "stale":
        old_cache.layers[0].keys = object()
    elif change == "other_decoder":
        model, decoder, original, calls = _runtime(monkeypatch)
        assert _helper()(model)
    else:
        decoder.config = SimpleNamespace(num_hidden_layers=2)
    result = decoder.forward(past_key_values=view)
    assert calls[-1][1]["past_key_values"] is not old_cache
    assert all(k is a and v is b for (k, v), (a, b) in zip(view, result.past_key_values))


def test_cache_forward_failure_is_not_replayed_or_retained(monkeypatch):
    import gc
    import weakref

    model, decoder, original, calls = _runtime(monkeypatch)
    fail = False

    def controlled(*args, **kwargs):
        if fail:
            calls.append((args, kwargs))
            raise ValueError("native forward failure")
        return original(*args, **kwargs)

    decoder.forward = controlled
    assert _helper()(model)
    view = decoder.forward(past_key_values=[(object(), object()), (object(), object())]).past_key_values
    ref = weakref.ref(calls[-1][1]["past_key_values"])
    fail = True
    with pytest.raises(ValueError, match="native forward failure"):
        decoder.forward(past_key_values=view)
    assert len(calls) == 2
    calls.clear()
    gc.collect()
    assert ref() is None
