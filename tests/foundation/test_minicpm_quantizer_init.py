"""Keep the small legacy quantizer concrete without materializing its parent."""
import ast
import contextlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("failure", [None, "constructor", "loader", "meta", "shape"])
def test_quantizer_context_is_narrow_and_restored(monkeypatch, failure):
    worker = Path(__file__).resolve().parents[2] / "engines/omni/server/omni_worker.py"
    tree = ast.parse(worker.read_text(encoding="utf-8"))
    ns = {"contextmanager": contextlib.contextmanager}
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef)
                                 and n.name == "_minicpm_quantizer_cpu_init"], type_ignores=[]), str(worker), "exec"), ns)
    device = ["meta"]
    @contextlib.contextmanager
    def selected(value):
        device.append(value)
        try:
            yield
        finally:
            device.pop()
    class Buffer:
        is_meta = False
        shape = (2,)
        def __init__(self, values):
            self.values = tuple(values)
        def detach(self):
            return self
        def clone(self):
            return Buffer(self.values)
        def copy_(self, other):
            self.values = other.values
    class Quantizer:
        _non_persistent_buffers_set = {"constant"}
        def modules(self):
            return [self]
        def get_buffer(self, name):
            assert name == "constant"
            return self.constant
        def __init__(self):
            assert device[-1] == "cpu"
            self.constant = Buffer((1, 2))
            self.learned_weight = object()
            if failure == "constructor":
                raise RuntimeError("constructor failed")
    original = Quantizer.__init__
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(device=selected, no_grad=contextlib.nullcontext))
    monkeypatch.setitem(sys.modules, "vector_quantize_pytorch", SimpleNamespace(GroupedResidualFSQ=Quantizer))
    message = "materialized" if failure in {"meta", "shape"} else "failed"
    expectation = pytest.raises(RuntimeError, match=message) if failure else contextlib.nullcontext()
    with expectation:
        with ns["_minicpm_quantizer_cpu_init"]():
            assert device == ["meta"]
            quantizer = Quantizer()
            learned = quantizer.learned_weight
            # Real Transformers 5 loading replaces nonpersistent buffers.
            quantizer.constant = Buffer((99, 100))
            if failure == "meta":
                quantizer.constant.is_meta = True
            if failure == "shape":
                quantizer.constant.shape = (3,)
            assert device == ["meta"]
            if failure == "loader":
                raise RuntimeError("loader failed")
    if failure is None:
        assert quantizer.constant.values == (1, 2)
        assert quantizer.learned_weight is learned
    elif failure == "loader":
        assert quantizer.constant.values == (99, 100)
    assert Quantizer.__init__ is original
    assert device == ["meta"]
