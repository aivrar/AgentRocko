"""Keep Whisper's numerical contract while avoiding a transient FP32 GPU copy."""

from types import SimpleNamespace
import sys
from unittest.mock import Mock

from agent_rocko.speech_precision import load_local_whisper


def test_whisper_cuda_upload_follows_cpu_half_and_fp32_norms(monkeypatch):
    events = []

    class Norm:
        def float(self):
            events.append("norm_fp32")

    class Dense:
        pass

    class Model:
        def half(self):
            events.append("half_on_cpu")
            return self

        def modules(self):
            return [Norm(), Dense()]

        def to(self, device):
            events.append(("upload", device))
            return self

    model = Model()
    load = Mock(return_value=model)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_model=load))
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(nn=SimpleNamespace(LayerNorm=Norm))
    )
    assert load_local_whisper("/owned/small.pt", "cuda:1") is model
    load.assert_called_once_with("/owned/small.pt", device="cpu")
    assert events == ["half_on_cpu", "norm_fp32", ("upload", "cuda:1")]


def test_whisper_cpu_keeps_original_loader_precision(monkeypatch):
    model = object()
    load = Mock(return_value=model)
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_model=load))
    assert load_local_whisper("/owned/small.pt", "cpu") is model
    load.assert_called_once_with("/owned/small.pt", device="cpu")
