"""Native ownership, load admission and portable model-view boundaries."""

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import urllib.error

import pytest


@pytest.fixture
def launcher():
    path = (
        Path(__file__).resolve().parents[2]
        / "packaging/linux/native-inference-launcher.py"
    )
    spec = importlib.util.spec_from_file_location("native_launcher_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def configuration(tmp_path):
    source = tmp_path / "model-volume/weights/model.gguf"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"GGUF-fixture")
    state = tmp_path / "app-volume/state/one"
    state.mkdir(parents=True)
    return argparse.Namespace(
        model=str(source),
        state=str(state),
        model_id="hf:Test/Qwen/model.gguf",
        repository="Test/Qwen",
        revision="1" * 40,
        filename="model.gguf",
        model_view_root=str(tmp_path / "model-volume/views/one"),
        gpu="GPU-1234",
        port=23010,
        context=16384,
        capacity=2,
        vram_budget_mib=4096,
        load_timeout=30,
    )


@pytest.mark.parametrize(
    "lost_response,over_budget", [(False, False), (True, False), (False, True)]
)
@pytest.mark.parametrize("host_domain", [False, True])
def test_magnitude_posts_plan_admits_once_and_cleans_only_owned_model_view(
    tmp_path,
    monkeypatch,
    launcher,
    lost_response,
    over_budget,
    host_domain,
):
    args = configuration(tmp_path)
    requests = []
    model_view = (
        Path(args.model_view_root)
        / "hub/models--Test--Qwen/snapshots"
        / args.revision
        / args.filename
    )
    unrelated = Path(args.model).parent / "keep.gguf"
    unrelated.write_bytes(b"keep")

    class Child:
        finished = False

        def poll(self):
            return 0 if self.finished else None

        def wait(self, timeout=None):
            self.finished = True
            return 0

        def terminate(self):
            self.finished = True

        def kill(self):
            self.finished = True

    child = Child()

    def popen(argv, **kwargs):
        assert model_view.samefile(args.model)
        assert argv[argv.index("--hf-cache") + 1] == str(
            Path(args.model_view_root) / "hub"
        )
        assert kwargs["env"]["HOME"] == args.state
        return child

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, limit):
            return json.dumps(self.payload).encode()

    class Opener:
        def open(self, request, timeout):
            path = request.full_url.split(str(args.port), 1)[1]
            body = None if request.data is None else json.loads(request.data)
            requests.append((request.get_method(), path, body))
            if path.endswith("/load-plan"):
                assert request.get_method() == "POST" and body == {}
                return Response(
                    {
                        "device": {"id": "cuda:1234"},
                        "requiredMemoryBytes": (args.vram_budget_mib + int(over_budget))
                        * 1024**2,
                        "contextWindowTokens": 32768,
                    }
                )
            if path.endswith("/discovery/models"):
                return Response(
                    {"models": [{"id": args.model_id, "state": {"_tag": "Ready"}}]}
                )
            if path.endswith("/instances"):
                if request.get_method() == "POST":
                    if lost_response:
                        raise urllib.error.URLError("response lost after admission")
                    return Response({})
                return Response(
                    {
                        "instances": [
                            {
                                "id": "instance-ar-one-1",
                                "modelId": args.model_id,
                                "lifecycle": {
                                    "_tag": "Ready",
                                    "allocation": {
                                        "contextWindowTokens": 32768,
                                        "memoryDomains": [
                                            {
                                                "memoryDomainId": "cuda:1234",
                                                "modelBytes": 1024,
                                                "contextBytes": 2048,
                                                "computeBytes": 512,
                                                "auxiliaryBytes": 0,
                                            }
                                        ] + ([{"memoryDomainId": "system", "modelBytes": 1024,
                                               "contextBytes": 0, "computeBytes": 0, "auxiliaryBytes": 0}]
                                             if host_domain else [])
                                    },
                                },
                            }
                        ]
                    }
                )
            raise AssertionError(path)

    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher.urllib.request, "build_opener", lambda *args: Opener())
    monkeypatch.setattr(launcher.signal, "signal", lambda *args: None)
    if over_budget:
        with pytest.raises(RuntimeError, match="VRAM allocation"):
            launcher.launch_magnitude(args, tmp_path / "component", {})
    else:
        assert launcher.launch_magnitude(args, tmp_path / "component", {"AR_HOST_RAM_BUDGET_BYTES": "8192"}) == 0
    assert len([r for r in requests if r[:2] == ("POST", "/api/v1/instances")]) == int(
        not over_budget
    )
    assert not model_view.exists() and Path(args.model).read_bytes() == b"GGUF-fixture"
    assert unrelated.read_bytes() == b"keep" and child.finished


@pytest.mark.parametrize(
    "total,budget,minimum,expected",
    [(24576, 22528, 2048, 2048), (81920, 22528, 2048, 59392)],
)
def test_tqllm_respects_admitted_budget_on_different_gpu_sizes(
    tmp_path, monkeypatch, launcher, total, budget, minimum, expected
):
    args = configuration(tmp_path)
    vars(args).update(
        vram_budget_mib=budget,
        gpu_reserve_mib=minimum,
        kv="q8",
        prefill_chunk=256,
        gemm_rows=2048,
        graph_cache=32,
        prompt_cache="off",
        max_output_tokens=4096,
        reasoning="off",
        reasoning_budget=512,
        draft=None,
    )
    monkeypatch.setattr(
        launcher.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, str(total)),
    )
    commands = []
    monkeypatch.setattr(
        launcher.os, "execve", lambda path, argv, env: commands.append(argv)
    )
    launcher.launch_tqllm(args, tmp_path, {})
    assert commands[0][commands[0].index("-fitt") + 1] == str(expected)
    assert commands[0][commands[0].index("-fitl") + 1] == "off"


@pytest.mark.parametrize("mode", ["sidecar", "legacy_polluted"])
def test_magnitude_v2_uses_sidecar_and_sanitizes_polluted_installation_manifest(
    tmp_path, monkeypatch, launcher, mode
):
    args = configuration(tmp_path)
    root = tmp_path / "component"
    runtime_dir = root / "runtime"
    runtime_dir.mkdir(parents=True)
    if mode == "sidecar":
        (runtime_dir / "ar-runtime-meta.json").write_text(
            json.dumps({"apiVersion": 2}), encoding="utf-8"
        )
        (runtime_dir / "installation.json").write_text(
            json.dumps({"schemaVersion": 1, "nativeBuild": "0.1.0+src.v2"}),
            encoding="utf-8",
        )
    else:
        (runtime_dir / "installation.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "nativeBuild": "0.1.0+src.v2",
                    "apiVersion": 2,
                }
            ),
            encoding="utf-8",
        )

    class Child:
        finished = False

        def poll(self):
            return 0 if self.finished else None

        def wait(self, timeout=None):
            self.finished = True
            return 0

        def terminate(self):
            self.finished = True

        def kill(self):
            self.finished = True

    child = Child()
    seen_argv = []

    def popen(argv, **kwargs):
        seen_argv.append(list(argv))
        return child

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self, limit):
            return json.dumps(self.payload).encode()

    class Opener:
        def open(self, request, timeout):
            path = request.full_url.split(str(args.port), 1)[1]
            if path.endswith("/discovery/models"):
                raise urllib.error.HTTPError(
                    request.full_url, 404, "Not Found", {}, None
                )
            if path.endswith("/local-models"):
                return Response({"models": [{"id": args.model_id}]})
            if path.endswith("/load-plan"):
                return Response(
                    {
                        "device": {"id": "cuda:1234"},
                        "requiredMemoryBytes": 1024 * 1024,
                        "contextWindowTokens": 32768,
                    }
                )
            if path.endswith("/instances"):
                if request.get_method() == "POST":
                    return Response({})
                return Response(
                    {
                        "instances": [
                            {
                                "id": "instance-ar-one-1",
                                "modelId": args.model_id,
                                "lifecycle": {
                                    "_tag": "Ready",
                                    "allocation": {
                                        "contextWindowTokens": 32768,
                                        "memoryDomains": [
                                            {
                                                "memoryDomainId": "cuda:1234",
                                                "modelBytes": 1024,
                                                "contextBytes": 2048,
                                                "computeBytes": 512,
                                                "auxiliaryBytes": 0,
                                            }
                                        ],
                                    },
                                },
                            }
                        ]
                    }
                )
            raise AssertionError(path)

    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher.urllib.request, "build_opener", lambda *a: Opener())
    monkeypatch.setattr(launcher.signal, "signal", lambda *a: None)

    assert launcher.launch_magnitude(args, root, {}) == 0
    argv = seen_argv[0]
    assert "--hf-cache" not in argv
    assert argv[argv.index("--model-store") + 1] == args.model_view_root
    install_flag = Path(argv[argv.index("--installation") + 1])
    if mode == "sidecar":
        assert install_flag == runtime_dir / "installation.json"
        assert not (Path(args.state) / "installation.json").exists()
    else:
        assert install_flag == Path(args.state) / "installation.json"
        assert json.loads(install_flag.read_text(encoding="utf-8")) == {
            "schemaVersion": 1,
            "nativeBuild": "0.1.0+src.v2",
        }
