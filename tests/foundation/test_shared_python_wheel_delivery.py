"""Exact local wheel identity and reviewed-plan rejection before pip execution."""
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest
from jsonschema import Draft202012Validator

import agent_rocko.shared_dependency_graph as module
from agent_rocko.shared_dependency_graph import SharedPythonGraph, SharedPythonGraphError


ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ar_shared_assembler", ROOT / "packaging/linux/assemble_shared_python_graph.py")
assembler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assembler)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _wheel(path, *, name="fixture-compat", version="1.0+ar.1", duplicate=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("fixture_compat-1.0+ar.1.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        if duplicate:
            archive.writestr("other.dist-info/METADATA", "Name: unrelated\nVersion: 9\n")


@pytest.fixture
def wheel_graph(tmp_path, monkeypatch):
    relative = "config/product/python-wheels/fixture_compat-1.0+ar.1-py3-none-any.whl"
    wheel = tmp_path / relative
    _wheel(wheel)
    lock = tmp_path / "roots.lock"
    lock.write_text("fixture-compat==1.0+ar.1\n")
    value = {
        "schema_version": "1.1.0", "product_id": "agent-rocko",
        "python": {"version": "3.14.7", "installation_mode": "direct",
                   "virtual_environment_policy": "forbidden_for_qualified_groups"},
        "assembly": {"activation": "immutable_candidate_rootfs_replacement",
                     "live_runtime_mutation": False, "automatic_download": False,
                     "constraints": "fixture.lock", "constraints_sha256": _sha(lock)},
        "groups": [{"id": "python.fixture", "display_name": "Fixture", "qualification_status": "qualified",
                    "roots_lock": "fixture.lock", "roots_lock_sha256": _sha(lock), "owners": [], "limitations": [],
                    "wheel_inputs": [{"package": "fixture-compat", "version": "1.0+ar.1",
                                      "relative_path": relative, "bytes": wheel.stat().st_size, "sha256": _sha(wheel)}]}],
    }
    monkeypatch.setattr(module, "_SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(module, "_lock_path", lambda relative: lock)
    monkeypatch.setattr(module, "get_path", lambda kind: str(tmp_path / "installed"))
    graph = SharedPythonGraph(value)
    calls = []
    monkeypatch.setattr(assembler, "os", SimpleNamespace(name="posix", geteuid=lambda: 0,
        environ={"AR_IMAGE_BUILD": "1"}, fspath=os.fspath))
    monkeypatch.setattr(assembler, "sys", SimpleNamespace(platform="linux", version="3.14.7",
        executable="/owned/python3.14", prefix="/owned", base_prefix="/owned"))
    monkeypatch.setattr(assembler, "subprocess", SimpleNamespace(run=lambda command, **kw: calls.append((command, kw))))
    monkeypatch.setattr(graph, "observe", lambda groups: {"environment_ready": True})
    return SimpleNamespace(**locals())


def test_exact_wheel_replaces_only_its_pin_in_one_constrained_image_install(wheel_graph):
    system = wheel_graph
    plan = system.graph.plan(["python.fixture"])
    assembler._execute(system.graph, plan)
    assert len(system.calls) == 2
    command, options = system.calls[0]
    assert command[-1] == str(system.wheel.resolve())
    assert command[command.index("--constraint") + 1] == str(system.lock)
    assert "fixture-compat==1.0+ar.1" not in command
    assert options == {"check": True, "shell": False}
    assert system.calls[1][0][-1] == "check"


@pytest.mark.parametrize("owns_root_metadata", [True, False])
def test_vendored_metadata_is_not_the_wheel_distribution_identity(wheel_graph, owns_root_metadata):
    system = wheel_graph
    with zipfile.ZipFile(system.wheel, "a" if owns_root_metadata else "w") as archive:
        archive.writestr("fixture_compat/_vendor/dependency-2.dist-info/METADATA",
                         "Name: dependency\nVersion: 2\n")
    row = system.graph.config["groups"][0]["wheel_inputs"][0]
    row.update(bytes=system.wheel.stat().st_size, sha256=_sha(system.wheel))
    # Rebuild from the reviewed graph so its derived wheel-input index agrees.
    graph = SharedPythonGraph(system.graph.config)
    if not owns_root_metadata:
        with pytest.raises(SharedPythonGraphError, match="metadata.*fixture-compat"):
            graph.verified_wheel_paths(graph.plan(["python.fixture"]))
        return
    assert graph.verified_wheel_paths(graph.plan(["python.fixture"])) == {
        "fixture-compat": system.wheel.resolve()
    }


@pytest.mark.parametrize("defect", ["missing", "changed-bytes", "wrong-name", "wrong-version", "duplicate-metadata", "link"])
def test_invalid_wheel_never_reaches_pip(wheel_graph, defect):
    system = wheel_graph
    if defect == "missing":
        system.wheel.unlink()
    elif defect == "changed-bytes":
        system.wheel.write_bytes(b"changed wheel bytes")
    elif defect == "link":
        target = system.wheel.with_suffix(".held")
        system.wheel.rename(target)
        try:
            system.wheel.symlink_to(target)
        except OSError:
            pytest.skip("OS cannot create test symlink")
    else:
        _wheel(system.wheel, name="wrong-name" if defect == "wrong-name" else "fixture-compat",
               version="2.0" if defect == "wrong-version" else "1.0+ar.1", duplicate=defect == "duplicate-metadata")
        # Even an archive whose bytes are bound must identify the promised package.
        row = system.graph.wheel_inputs["fixture-compat"]
        row.update(bytes=system.wheel.stat().st_size, sha256=_sha(system.wheel))
    with pytest.raises(SharedPythonGraphError):
        assembler._execute(system.graph, system.graph.plan(["python.fixture"]))
    assert system.calls == []


def test_changed_reviewed_wheel_identity_invalidates_plan_before_pip(wheel_graph):
    system = wheel_graph
    reviewed = system.graph.plan(["python.fixture"])
    system.graph.wheel_inputs["fixture-compat"]["sha256"] = "e" * 64
    assert system.graph.plan(["python.fixture"])["plan_digest"] != reviewed["plan_digest"]
    with pytest.raises(SharedPythonGraphError, match="plan differs"):
        assembler._execute(system.graph, reviewed)
    assert system.calls == []


@pytest.mark.parametrize("relative", [
    "../fixture_compat-1.0+ar.1-py3-none-any.whl",
    "config/product/python-wheels/sub/fixture_compat-1.0+ar.1-py3-none-any.whl",
    "config/product/python-wheels/wrong_name-1.0+ar.1-py3-none-any.whl",
    "config/product/python-wheels/fixture_compat-2.0-py3-none-any.whl",
    "https://example.test/fixture_compat-1.0+ar.1-py3-none-any.whl",
])
def test_wheel_manifest_cannot_escape_or_substitute_another_pin(wheel_graph, relative):
    value = deepcopy(wheel_graph.value)
    value["groups"][0]["wheel_inputs"][0]["relative_path"] = relative
    with pytest.raises(SharedPythonGraphError):
        SharedPythonGraph(value)


def test_legacy_graph_and_plan_remain_wheel_free(wheel_graph):
    value = deepcopy(wheel_graph.value)
    value["schema_version"] = "1.0.0"
    with pytest.raises(SharedPythonGraphError, match="unknown field"):
        SharedPythonGraph(value)
    del value["groups"][0]["wheel_inputs"]
    graph = SharedPythonGraph(value)
    plan = graph.plan(["python.fixture"])
    assert "wheel_inputs" not in plan
    assert graph.verified_wheel_paths(plan) == {}
    schema = json.loads((ROOT / "contracts/product/shared-python-graph.schema.json").read_text())
    Draft202012Validator(schema).validate(value)


@pytest.mark.parametrize("tag", ["cp314-cp314-linux_x86_64", "cp38-abi3-manylinux_2_28_x86_64",
                                  "cp313-cp313-linux_x86_64", "cp38-cp38-manylinux_2_28_x86_64",
                                  "cp38-abi3-manylinux_2_28_aarch64",
                                  "cp314-cp314-win_amd64", "cp314-cp314-linux_aarch64"])
def test_native_wheel_delivery_is_limited_to_the_product_interpreter_and_platform(wheel_graph, tag):
    system = wheel_graph
    value = deepcopy(system.value)
    row = value["groups"][0]["wheel_inputs"][0]
    filename = f"fixture_compat-1.0+ar.1-{tag}.whl"
    row["relative_path"] = "config/product/python-wheels/" + filename
    schema = json.loads((ROOT / "contracts/product/shared-python-graph.schema.json").read_text())
    validator = Draft202012Validator(schema)
    if tag not in {"cp314-cp314-linux_x86_64", "cp38-abi3-manylinux_2_28_x86_64"}:
        assert list(validator.iter_errors(value))
        with pytest.raises(SharedPythonGraphError, match="artifact"):
            SharedPythonGraph(value)
        return
    target = system.wheel.with_name(filename)
    target.write_bytes(system.wheel.read_bytes())
    graph = SharedPythonGraph(value)
    validator.validate(value)
    plan = graph.plan(["python.fixture"])
    def observe(groups):
        return {"environment_ready": True}

    graph.observe = observe
    assembler._execute(graph, plan)
    assert system.calls[0][0][-1] == str(target.resolve())


def test_actual_creative_batch_has_only_the_verified_compatibility_wheels():
    graph = SharedPythonGraph()
    plan = graph.plan(["python.creative-libraries", "python.comfy-stack"])
    paths = graph.verified_wheel_paths(plan)
    assert set(paths) == {"coqui-tts", "chatterbox-tts", "f5-tts", "cached-path", "datasets",
                          "parler-tts", "descript-audiotools", "stable-audio-tools", "voxcpm",
                          "mojimoji", "spacy-pkuseg", "outetts", "nari-tts", "fish-speech",
                          "kokoro", "misaki", "jieba", "vibevoice", "moshi", "ace-step", "nano-vllm",
                          "resemble-perth", "qwen-tts", "breeze-tts", "zipvoice", "linacodec",
                          "hume-tada", "audex-ar", "piper-phonemize"}
    assert sum(path.stat().st_size for path in paths.values()) == 81_931_643
    assert not {"moss-tts", "gradio"} & {line.split("==")[0] for line in plan["requirements"]}
    assert graph.constraints["orjson"] == "3.12.0"
    assert graph.constraints["googleapis-common-protos"] == "1.75.2"
    assert graph.constraints["ninja"] == "1.13.0"


def test_voxtral_reuses_the_exact_native_runtime_without_duplicate_opencv_ownership():
    graph = SharedPythonGraph()
    plan = graph.plan(["python.accelerated-inference", "python.vllm-runtime",
                       "python.voxtral-runtime", "python.media-core"])
    paths = graph.verified_wheel_paths(plan)
    assert set(paths) == {
        "vllm", "vllm-omni", "flashinfer-python", "huggingface-hub", "humming-kernels",
        "id", "instanttensor", "kernels", "nccl-extensions", "nvidia-cudnn-frontend",
        "nvidia-cutlass-dsl", "nvidia-cutlass-dsl-libs-base", "nvidia-cutlass-dsl-libs-core",
        "nvidia-cutlass-dsl-libs-cu12", "nvidia-cutlass-dsl-libs-cu13", "oss-harmony",
        "quack-kernels", "rfc3161-client", "rfc8785", "securesystemslib", "setuptools",
        "sigstore", "sigstore-models", "sigstore-rekor-types", "tuf", "xgrammar",
    }
    assert sum(path.stat().st_size for path in paths.values()) == 590_812_438
    assert "vllm==0.31.0" in plan["requirements"]
    assert "vllm-omni==0.31.0rc1+agentrocko.1" in plan["requirements"]
    assert "mistral-common==1.11.7" in plan["requirements"]
    assert graph.constraints["opencv-python-headless"] == "5.0.0.93"
    assert not {"opencv-python", "cosmos-guardrail", "retinaface-py"} & graph.constraints.keys()
    with zipfile.ZipFile(paths["vllm-omni"]) as archive:
        metadata = archive.read("vllm_omni-0.31.0rc1+agentrocko.1.dist-info/METADATA").decode()
    assert 'Requires-Dist: cosmos-guardrail>=0.3.1; extra == "cosmos3"' in metadata
