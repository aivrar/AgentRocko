"""Baby step 8 (W6): every launch site hands its argv to python_environment_use.launch_argv.

A real assembled environment and real child processes through the wrapper are proven in
test_python_environment_use_w6.py. These tests prove only that each site routes its argv through launch_argv with the
exact argv: with no selection the argv the site passes to Popen / runner.run / run is today's (written out here from the
original code, element by element); with a selection it is the wrapper form; after the selection is cleared
(selected.json removed) it is today's again.

The selection is the real selected.json under a private components folder (python_environment_use.component_root is the
only thing redirected); group_launch.check is a no-op, so no environment folder is built and no child is started.
Where a site cannot be run honestly without heavy authorities, the smallest real function that builds its argv is called
and a comment says so.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import os
import socket
import subprocess
import sys
import sysconfig
from pathlib import Path
from types import SimpleNamespace

import pytest

import agent_rocko.python_environment_use as use
from agent_rocko import group_launch

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the launch sites run in the AR Linux distro")

ENVIRONMENT = "ab" * 16
IMAGE_PYTHON = "/usr/local/bin/python3.14"
VLLM_MODULE = "vllm.entrypoints.cli.main"
GIB = 1024**3
GPU_UUID = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class SpawnStopped(OSError):
    pass


class Selection:
    def __init__(self, root):
        self.record = root / ".python-env" / "selected.json"
        self.folder = root / ".python-env" / ENVIRONMENT
        self.checked = []
        self.foreign = False  # F15: the site's interpreter is not the image's own.
        self.judged = []

    def select(self):
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(json.dumps({"environment": ENVIRONMENT}), encoding="utf-8")

    def clear(self):
        self.record.unlink()

    def wrap(self, argv, module=None):
        argv = [str(part) for part in argv]
        head = [IMAGE_PYTHON if module else argv[0], "-I", "-S", str(Path(group_launch.__file__).resolve()), str(self.folder)]
        return head + (["-m", module, *argv[1:]] if module else argv[1:])


@pytest.fixture(params=["image", "foreign"])
def selection(tmp_path_factory, monkeypatch, request):
    """Each site twice (F15): its interpreter judged the image's own, and judged foreign (an isolated runtime's)."""
    root = tmp_path_factory.mktemp("components")
    chosen = Selection(root)
    chosen.foreign = request.param == "foreign"
    judge = lambda executable: chosen.judged.append(str(executable)) or not chosen.foreign  # noqa: E731
    monkeypatch.setattr(use, "image_interpreter", judge)
    monkeypatch.setattr(use, "image_console_script", judge)
    monkeypatch.setattr(use, "component_root", lambda environ=None: root)
    # These fixtures exercise wrapper routing independent of the base's installed wheels.
    monkeypatch.setattr(use, "_use_image_packages", lambda folder, packages: False)
    monkeypatch.setattr(group_launch, "check", lambda folder, use_record=True: chosen.checked.append(Path(folder)) or {})
    return chosen


def three_phases(selection, run, module=None):
    """run() -> [(argv the site handed over, argv it handed over before this change), ...], one pair per child."""
    def phase(wrapped):
        pairs = run()
        assert pairs, "the site launched nothing"
        for seen, plain in pairs:
            expected = type(plain)(selection.wrap(plain, module)) if wrapped else plain
            assert seen == expected and type(seen) is type(plain)

    assert not selection.record.exists()
    phase(False)
    assert selection.checked == [], "with no selection the environment is never consulted"
    selection.select()
    phase(not selection.foreign)  # F15: a foreign interpreter runs as given, selection or not.
    if selection.foreign:
        assert selection.judged and selection.checked == [], "a foreign interpreter never consults the environment"
        selection.clear()
        phase(False)
        return
    assert selection.checked and all(folder == selection.folder for folder in selection.checked)
    consulted = len(selection.checked)
    selection.clear()
    phase(False)
    assert len(selection.checked) == consulted, "after the selection is cleared the environment is not consulted again"


def stop_at_spawn(monkeypatch, module, is_child):
    """module.subprocess.Popen: the child that is_child(argv) names is recorded and not started; others run for real."""
    seen, real = [], subprocess.Popen

    def popen(argv, *args, **kwargs):
        if not is_child(argv):
            return real(argv, *args, **kwargs)
        seen.append(argv)
        raise SpawnStopped("test stops the start at the spawn")

    monkeypatch.setattr(module.subprocess, "Popen", popen)
    return seen


def passthrough_bounded(monkeypatch, module):
    """The CPU-affinity prefix of bounded_native_cpu_launch is its own concern: the site's argv is seen as built."""
    monkeypatch.setattr(module, "bounded_native_cpu_launch",
                        lambda arguments, environment, **kwargs: (tuple(arguments), dict(environment)))


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def authorities(base, instance_id):
    from agent_rocko.distro_containment import DistroProcessContainment
    from agent_rocko.private_worker_lifecycle import PrivateWorkerLifecycleAuthority
    containment = DistroProcessContainment(base / "containment.sqlite3", distro_instance_id=instance_id)
    lifecycle = PrivateWorkerLifecycleAuthority(base / "private-workers.sqlite3", containment=containment,
                                                build_id="build-test", instance_id=instance_id)
    return containment, lifecycle


def test_selection_fixture_makes_launch_argv_wrap_and_clearing_restores_plain(selection):
    argv = ["/opt/python", "tool.py", "--x", "1"]
    served = ["/img/bin/vllm", "serve", "model"]
    assert use.launch_argv(argv) == argv
    selection.select()
    if selection.foreign:  # F15
        assert use.launch_argv(argv) == argv and use.launch_argv(served, module=VLLM_MODULE) == served
        selection.clear()
        return
    assert use.launch_argv(argv) == selection.wrap(argv) == [
        "/opt/python", "-I", "-S", str(Path(group_launch.__file__).resolve()), str(selection.folder), "tool.py", "--x", "1"]
    assert use.launch_argv(served, module=VLLM_MODULE) == [
        IMAGE_PYTHON, "-I", "-S", str(Path(group_launch.__file__).resolve()), str(selection.folder), "-m", VLLM_MODULE,
        "serve", "model"]
    selection.clear()
    assert use.launch_argv(argv) == argv


# 1. TTS gateway. Construction copied from test_runtime_supervisor_lifecycle.py:71-97 (real supervisor, containment and
# lifecycle on tmp sqlite files, _validate_runtime off); the spawn is stopped as in :120-133.
def test_tts_gateway_popen_argv_plain_without_selection_wrapped_with_one_plain_after_clear(tmp_path, monkeypatch, selection):
    import agent_rocko.runtime_supervisor as module
    from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
    seen = stop_at_spawn(monkeypatch, module, lambda argv: any(str(part).endswith("tts_api_server.py") for part in argv))
    counter = itertools.count()

    def run():
        base = tmp_path / f"tts{next(counter)}"
        server = base / "source" / "engines" / "tts_server" / "server"
        server.mkdir(parents=True)
        (server / "tts_api_server.py").write_text("# fixture\n", encoding="utf-8")
        containment, lifecycle = authorities(base / "state", "distro-launch-sites-tts")
        runtime = AgentRockoRuntimeSupervisor(
            source_root=base / "source", python_executable=sys.executable, state_root=base / "state",
            cache_root=base / "cache", run_root=base / "run", log_root=base / "logs", public_port=free_port(),
            tts_port=free_port(), minimax_port=free_port(), startup_timeout=10, containment=containment,
            worker_lifecycle=lifecycle)
        monkeypatch.setattr(runtime, "_validate_runtime", lambda: None)
        with pytest.raises(SpawnStopped):
            runtime.start()
        plain = [str(runtime.python_executable), str(runtime.engine_script), "--host", "127.0.0.1", "--port",
                 str(runtime.tts_port)]
        return [(seen[-1], plain)]

    three_phases(selection, run)


# 2. Music3 worker. The real MiniMaxMusic3Supervisor, built as in test_omni_private_resource_lifecycle.py:25-34 (no
# authorities); _validate and the port probe are answered, the spawn is stopped. It reaches bounded_native_cpu_launch
# (passed through) and then Popen.
def test_minimax_music3_popen_argv_plain_without_selection_wrapped_with_one_plain_after_clear(tmp_path, monkeypatch, selection):
    import agent_rocko.omni_runtime_supervisor as module
    passthrough_bounded(monkeypatch, module)
    seen = stop_at_spawn(monkeypatch, module, lambda argv: any(str(part).endswith("minimax_music3_worker.py") for part in argv))
    counter = itertools.count()

    def run():
        base = tmp_path / f"music{next(counter)}"
        base.mkdir()
        worker = module.MiniMaxMusic3Supervisor(
            source_root=base, placement_plan={}, state_root=base / "state", cache_root=base / "cache",
            run_root=base / "run", log_root=base / "logs", port=18291)
        monkeypatch.setattr(worker, "_validate", lambda: "GPU-fixture")
        monkeypatch.setattr(worker, "_port_available", lambda: True)
        with pytest.raises(SpawnStopped):
            worker.start()
        plain = (str(worker.python_executable), str(worker.worker_script), "--host", "127.0.0.1", "--port", "18291",
                 "--device", "cuda:0", "--model-path", str(worker.model_path), "--output-root", str(worker.output_root))
        return [(seen[-1], plain)]

    three_phases(selection, run)


# 3. Generic Omni worker. Too heavy to start honestly (containment, lifecycle and broker authorities,
# test_omni_private_worker.py:876-894); start() passes self._command() unchanged to bounded_native_cpu_launch (:1802),
# so the real _command() is called on a stand-in that holds only the attributes it reads (unbound-method pattern of
# test_source_engine_imports.py:27-36).
@pytest.mark.parametrize("engine_id, precision, weights", [("qwen_omni_3b", "auto", None), ("yue2", "bf16", "/w/dir")])
def test_omni_private_worker_command_plain_without_selection_wrapped_with_one_plain_after_clear(
        selection, engine_id, precision, weights):
    from agent_rocko.omni_private_worker import OmniPrivateWorkerSupervisor
    configuration = SimpleNamespace(
        engine_id=engine_id, port=18401, worker_device="cpu", variant_id="base", precision=precision, lora_asset=None,
        runtime_definition=SimpleNamespace(variant_weights_dirs={"base": weights} if weights else {}))
    worker = SimpleNamespace(configuration=configuration, python_executable=Path("/opt/ar/python-fixture"),
                             worker_script=Path("/opt/ar/omni_worker.py"), state_root=Path("/var/lib/fixture"))

    def run():
        plain = [str(worker.python_executable), *(["-P"] if engine_id == "yue2" else []), str(worker.worker_script),
                 "--model", engine_id, "--port", "18401", "--device", "cpu", "--variant", "base",
                 *(["--precision", precision] if precision != "auto" else []),
                 *(["--variant-weights-dir", weights] if weights else [])]
        return [(OmniPrivateWorkerSupervisor._command(worker), plain)]

    three_phases(selection, run)


# 4. Private ComfyUI. Real supervisor from test_comfy_private_supervisor.py:78-118 (cpu mode, no GPU, no start); the
# real _command() is called, as test_comfy_cpu_text_precision.py:12 does.
def test_comfy_private_supervisor_command_plain_without_selection_wrapped_with_one_plain_after_clear(tmp_path, selection):
    from agent_rocko.comfy_private_supervisor import COMFY_DEFAULT_PORT_MIN, ComfyLaunchConfiguration, ComfyPrivateSupervisor
    from agent_rocko.comfy_start_options import startup_args
    (tmp_path / "comfy-source").mkdir()
    (tmp_path / "comfy-source" / "main.py").write_text("# fixture\n", encoding="utf-8")
    containment, lifecycle = authorities(tmp_path, "comfy-launch-sites-test")
    config = ComfyLaunchConfiguration(instance_id="fixture", port=COMFY_DEFAULT_PORT_MIN, gpu_uuids=(),
                                      vram_budget_mb_by_gpu={}, cpu_memory_mb=1024, vram_mode="cpu", preview_method="none")
    supervisor = ComfyPrivateSupervisor(
        config, source_root=tmp_path / "comfy-source", data_root=tmp_path / "state" / "comfy",
        cache_root=tmp_path / "cache" / "comfy", log_root=tmp_path / "logs" / "comfy", containment=containment,
        lifecycle=lifecycle, python_executable=sys.executable, startup_timeout_seconds=10, require_linux=False)

    def run():
        plain = [str(supervisor.python_executable), str(supervisor.main_script), "--listen", "127.0.0.1", "--port",
                 str(config.port), "--base-directory", str(supervisor.data_root.parent), "--user-directory",
                 str(supervisor.user_root), "--database-url", f"sqlite:///{supervisor.database_path.as_posix()}",
                 "--extra-model-paths-config", str(supervisor.source_paths_config), "--output-directory",
                 str(supervisor.output_root), "--input-directory", str(supervisor.input_root), "--temp-directory",
                 str(supervisor.temp_root), "--preview-method", "none", "--cpu",
                 *startup_args(config.startup_options, config.precision), "--disable-api-nodes", "--disable-manager-ui"]
        return [(supervisor._command(), plain)]

    three_phases(selection, run)


# 5. ComfyUI extension preparation. ComfyExtensionJobs with a recording runner, as test_comfy_extension_jobs.py:15-46
# (the runner returns "cancelled" at once, so no worker output is needed).
def test_comfy_extension_runner_argv_plain_without_selection_wrapped_with_one_plain_after_clear(tmp_path, selection):
    from agent_rocko.comfy_extension_jobs import ComfyExtensionJobs

    class Runner:
        def __init__(self):
            self.calls = []
            self.broker = SimpleNamespace(process_bindings=lambda **_: ())

        def run(self, resources, arguments, *, cwd, cancellation, **kwargs):
            self.calls.append(arguments)
            return SimpleNamespace(status="cancelled")

    runner = Runner()
    jobs = ComfyExtensionJobs(tmp_path / "jobs", process_runner=runner, owner_instance_id="test-runtime")
    counter = itertools.count()

    def run():
        before = len(runner.calls)
        done = jobs.submit("https://github.com/example/nodes", ref="a" * 40, idempotency_key=f"launch-{next(counter)}",
                           owner_id="test")
        active = jobs._active.get(done["operation_id"])
        if active:
            active[1].join(10)
            assert not active[1].is_alive()
        assert len(runner.calls) == before + 1
        plain = (str(Path(sys.executable).resolve(strict=True)), "-m", "agent_rocko.comfy_extension_worker", "--job-root",
                 str(jobs._folder(done["operation_id"])))
        return [(runner.calls[-1], plain)]

    try:
        three_phases(selection, run)
    finally:
        assert jobs.close()


# 6. Hosted media. HostedMediaRuntime with a recording runner, as test_hosted_media_runtime.py:18-56 (request from
# test_hosted_media_protocol.py:17). The disk-space precondition of the job is answered so a small test disk cannot
# stop the job before the runner is called.
def test_hosted_media_runner_argv_plain_without_selection_wrapped_with_one_plain_after_clear(tmp_path, monkeypatch, selection):
    import agent_rocko.hosted_media_runtime as module
    from agent_rocko.hosted_media_runtime import HostedMediaRuntime
    from agent_rocko.product_artifacts import ProductArtifactStore
    from agent_rocko.provider_credentials import ProviderCredentialAuthority

    class Runner:
        def __init__(self):
            self.calls = []
            self.broker = SimpleNamespace(process_bindings=lambda **_: ())

        def run(self, resource, arguments, *, cwd, cancellation, **kwargs):
            self.calls.append(arguments)
            return SimpleNamespace(status="cancelled")

    monkeypatch.setattr(module.shutil, "disk_usage", lambda path: SimpleNamespace(total=1 << 50, used=0, free=1 << 50))
    vault = ProviderCredentialAuthority(tmp_path / "vault")
    vault.save("xai", "test", "private-api-key", base_url="https://api.x.ai/v1")
    runner = Runner()
    service = HostedMediaRuntime(tmp_path / "hosted", ProductArtifactStore(tmp_path / "artifacts"), vault,
                                 process_runner=runner, owner_instance_id="runtime-test")
    request = {"provider": "xai", "kind": "image", "mode": "generate", "prompt": "A blue shape",
               "credential_ref": "xai:test", "billing_confirmed": True}
    counter = itertools.count()

    def run():
        before = len(runner.calls)
        job = service.submit(dict(request), idempotency_key=f"launch-{next(counter)}", owner_id="user")
        active = service._active.get(job["operation_id"])
        if active:
            active[1].join(10)
            assert not active[1].is_alive()
        assert len(runner.calls) == before + 1
        plain = (str(Path(sys.executable).resolve(strict=True)), "-m", "agent_rocko.hosted_media_worker", "--job-root",
                 str(service._folder(job["operation_id"]) / "attempt-1"))
        return [(runner.calls[-1], plain)]

    try:
        three_phases(selection, run)
    finally:
        assert service.close()


# 7. vLLM. Real InferenceModelWorkerSupervisor from test_inference_model_worker.py:35-159 and the spawn stopped as in
# test_inference_launch_cleanup.py:78-110. launch.argv[0] is the executable the supervisor was given; whether it counts as
# the image's console script is answered (the real test of that is the last test of this site).
def vllm_supervisor(base):
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.inference_model_contracts import (
        HuggingFaceSnapshotBinding, InferenceModelLaunchConfiguration, InferenceResolvedModel, InferenceResolvedRuntime,
        VllmEngineOptions)
    from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor
    from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

    def vector(cpu, ram, processes, vram, io_read=128 * 1024**2, io_write=64 * 1024**2):
        return ResourceVector(cpu_millicores=cpu, ram_bytes=ram, process_slots=processes,
                              io_read_bytes_per_second=io_read, io_write_bytes_per_second=io_write,
                              vram_bytes_by_device={GPU_UUID: vram})

    port = next(candidate for candidate in range(18_500, 18_564) if _bindable(candidate))
    configuration = InferenceModelLaunchConfiguration(
        instance_id="integration-model", preset_ref="local.vllm-throughput", engine="vllm", runtime_build="vllm", port=port,
        served_model_id="test/model", model_binding=HuggingFaceSnapshotBinding(repository_id="Test/Model", revision="1" * 40),
        supported_roles=("worker", "coder"), capacity=4, context_tokens=4_096,
        resource_request=vector(1_000, 4 * GIB, 1, 4 * GIB), gpu_uuids=(GPU_UUID,),
        engine_options=VllmEngineOptions(gpu_memory_utilization_basis_points=8_000))
    base.mkdir()
    (base / "model snapshot").mkdir()
    runtime = InferenceResolvedRuntime(
        component_id=configuration.required_component_id, engine="vllm", runtime_build="vllm",
        executable=Path(sys.executable), version_ref="0.28.0", runtime_identity_sha256="2" * 64, working_directory=base)
    model = InferenceResolvedModel(binding=configuration.model_binding, private_path=base / "model snapshot", size_bytes=1,
                                   content_identity_sha256="3" * 64)
    containment, lifecycle = authorities(base, "distro-launch-sites-vllm")
    budget = ResourceBudget(total=vector(8_000, 64 * GIB, 32, 24 * GIB, 512 * 1024**2, 256 * 1024**2),
                            interactive_reserve=vector(500, 2 * GIB, 1, GIB), recovery_reserve=vector(500, 2 * GIB, 1, GIB))
    return InferenceModelWorkerSupervisor(
        configuration, runtime=runtime, model=model, cache_root=base / "cache", run_root=base / "run",
        log_root=base / "logs", containment=containment, worker_lifecycle=lifecycle,
        resource_broker=GlobalResourceBroker(base / "resources.sqlite3", budget),
        resource_owner_instance_id="distro-launch-sites-vllm", startup_timeout_seconds=10, require_linux=False)


def _bindable(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def test_vllm_popen_argv_plain_without_selection_wrapped_with_one_plain_after_clear(tmp_path, monkeypatch, selection):
    import agent_rocko.inference_model_worker as module
    monkeypatch.setattr(use, "image_console_script",
                        lambda executable: selection.judged.append(str(executable)) or not selection.foreign)
    passthrough_bounded(monkeypatch, module)
    seen = stop_at_spawn(monkeypatch, module, lambda argv: "serve" in argv)
    counter = itertools.count()

    def run():
        supervisor = vllm_supervisor(tmp_path / f"vllm{next(counter)}")
        with pytest.raises(SpawnStopped):
            supervisor.start()
        launch = supervisor._prepare_runtime()
        assert launch.argv[:2] == (str(supervisor.runtime.executable), "serve")
        return [(seen[-1], tuple(launch.argv))]

    three_phases(selection, run, module=VLLM_MODULE)


def test_vllm_argv_unchanged_with_selection_when_the_executable_is_not_the_image_console_script(tmp_path, monkeypatch, selection):
    import agent_rocko.inference_model_worker as module
    monkeypatch.setattr(use, "image_console_script", lambda executable: False)
    passthrough_bounded(monkeypatch, module)
    seen = stop_at_spawn(monkeypatch, module, lambda argv: "serve" in argv)
    selection.select()
    supervisor = vllm_supervisor(tmp_path / "isolated")
    with pytest.raises(SpawnStopped):
        supervisor.start()
    assert seen[-1] == tuple(supervisor._prepare_runtime().argv)
    assert selection.checked == [], "an isolated runtime's executable never consults the image environment"


def test_image_console_script_is_true_only_for_a_file_in_this_interpreters_scripts_folder(tmp_path):
    _image_console_script = use.image_console_script
    assert _image_console_script(str(Path(sysconfig.get_path("scripts")) / "ar-test-console-script")) is True
    assert _image_console_script(str(tmp_path / "ar-test-console-script")) is False
    assert _image_console_script(str(tmp_path / "runtime" / "python" / "bin" / "vllm")) is False
