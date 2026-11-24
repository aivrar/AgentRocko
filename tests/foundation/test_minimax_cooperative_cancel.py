"""Shutdown interrupts native step boundaries without releasing a live worker lease."""
import importlib.util
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest


def runtime_module():
    path = Path(__file__).resolve().parents[2] / "engines/omni/server/minimax_music3_runtime.py"
    spec = importlib.util.spec_from_file_location("minimax_cancel_runtime", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Node:
    def __init__(self):
        self.hooks = []
        self.calls = 0

    def register_forward_pre_hook(self, hook):
        self.hooks.append(hook)
        return SimpleNamespace(remove=lambda: self.hooks.remove(hook))

    def __call__(self):
        for hook in list(self.hooks):
            hook(self, ())
        self.calls += 1


def fixture_runtime(tmp_path, monkeypatch):
    module = runtime_module()
    runtime = module.MiniMaxMusic3Runtime(
        device="cuda:0", model_path=tmp_path / "model", output_root=tmp_path / "outputs"
    )
    runtime.output_root.mkdir()
    sibling = runtime.output_root / "completed.wav"
    sibling.write_bytes(b"preserve completed media")
    monkeypatch.setattr(runtime, "_clear_cuda", lambda: None)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        Generator=lambda: SimpleNamespace(manual_seed=lambda _: "generator")))
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(
        write=lambda path, *_args, **_kw: Path(path).write_bytes(b"generated audio")))
    nodes = {name: Node() for name in (
        "language_model", "rvq_depth_decoder", "condition_encoder", "transformer", "vocoder"
    )}
    nodes["language_model"].model = Node()
    class Pipeline:
        def __init__(self):
            self.__dict__.update(nodes)
            self.work = lambda: [0.0] * 10

        def tokenizer(self, *_args, **_kwargs):
            return {"input_ids": [1, 2]}

        def __call__(self, **_kwargs):
            return [self.work()]

    pipeline = Pipeline()
    runtime._pipeline = pipeline
    request = dict(prompt="music", lyrics="[Instrumental]", duration_s=1, seed=1,
                   job_id="minimax_cancel_test")
    return runtime, pipeline, request, sibling


@pytest.mark.parametrize("stage", ["language_model.model", "transformer", "vocoder"])
def test_stop_interrupts_next_real_native_boundary_and_cleans_only_own_output(tmp_path, monkeypatch, stage):
    runtime, pipeline, request, sibling = fixture_runtime(tmp_path, monkeypatch)
    entered, proceed = threading.Event(), threading.Event()
    node = pipeline
    for part in stage.split("."):
        node = getattr(node, part)
    def work():
        node()
        entered.set()
        assert proceed.wait(3)
        node()  # A root-LM hook alone misses its directly called backbone.
        pytest.fail("Cancellation must stop before another native step")
    pipeline.work = work
    errors = []
    def generate():
        try:
            runtime.generate(request)
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=generate)
    thread.start()
    try:
        assert entered.wait(3)
        runtime.request_stop()  # Must not wait for the generation lock.
    finally:
        proceed.set()
        thread.join(3)
    assert not thread.is_alive()
    assert len(errors) == 1 and "cancel" in str(errors[0]).lower()
    assert node.calls == 1
    assert node.hooks == []
    assert list(runtime.output_root.iterdir()) == [sibling]
    assert sibling.read_bytes() == b"preserve completed media"
    assert runtime._lock.acquire(blocking=False)
    runtime._lock.release()


def test_stop_after_last_native_step_refuses_publication(tmp_path, monkeypatch):
    runtime, pipeline, request, sibling = fixture_runtime(tmp_path, monkeypatch)
    def work():
        pipeline.vocoder()
        runtime.request_stop()
        return [0.0] * 10
    pipeline.work = work
    with pytest.raises(RuntimeError, match="cancel"):
        runtime.generate(request)
    assert list(runtime.output_root.iterdir()) == [sibling]
    assert not pipeline.vocoder.hooks


def test_normal_generation_and_sticky_stop(tmp_path, monkeypatch):
    runtime, pipeline, request, _ = fixture_runtime(tmp_path, monkeypatch)
    result = runtime.generate(request)
    assert Path(result["output_path"]).read_bytes() == b"generated audio"
    assert not pipeline.language_model.model.hooks
    runtime.request_stop()
    request["job_id"] = "minimax_after_stop"
    with pytest.raises(RuntimeError, match="cancel"):
        runtime.generate(request)
    assert not (runtime.output_root / request["job_id"]).exists()


def test_worker_signal_requests_cancellation_before_waiting_to_unload(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2] / "engines/omni/server"
    monkeypatch.syspath_prepend(str(root))
    spec = importlib.util.spec_from_file_location("minimax_cancel_worker", root / "minimax_music3_worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    signals, calls = {}, []
    class Runtime:
        def __init__(self, **_kwargs):
            pass

        def request_stop(self):
            calls.append("stop")

        def unload(self):
            assert calls[0] == "stop"
            calls.append("unload")

    class Server:
        def __init__(self, *_args):
            pass

        def serve_forever(self, **_kwargs):
            signals[worker.signal.SIGTERM](worker.signal.SIGTERM, None)

        def shutdown(self):
            assert calls[0] == "stop"
            calls.append("shutdown")

        def server_close(self):
            calls.append("close")

    monkeypatch.setattr(worker, "MiniMaxMusic3Runtime", Runtime)
    monkeypatch.setattr(worker, "_Server", Server)
    monkeypatch.setattr(worker.signal, "signal", lambda signum, fn: signals.update({signum: fn}))
    monkeypatch.setattr(worker, "raise_nofile_limit", lambda: {})
    monkeypatch.setattr(worker.sys, "prefix", worker.sys.base_prefix)
    monkeypatch.setattr(worker.sys, "argv", ["worker", "--port", "12000", "--model-path",
                        str(tmp_path / "model"), "--output-root", str(tmp_path / "outputs")])
    monkeypatch.setattr(worker.threading, "Thread", lambda *, target, **_kw:
                        SimpleNamespace(start=target))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setenv("AR_OMNI_WORKER_TOKEN", "test-only-" * 4)
    assert worker.main() == 0
    assert calls == ["stop", "shutdown", "unload", "close"]
