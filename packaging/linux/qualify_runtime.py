#!/usr/bin/env python3
"""Execute real qualification probes inside the AR-owned Linux interpreter."""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from io import BytesIO
from typing import Any


EXPECTED_EXECUTABLE = Path("/usr/local/bin/python3.14")
EXPECTED_SITE_PACKAGES = Path("/usr/local/lib/python3.14/site-packages")
EXPECTED_VERSION = (3, 14, 7)


def _base_report(group: str) -> dict[str, Any]:
    executable = Path(sys.executable).resolve()
    assert sys.version_info[:3] == EXPECTED_VERSION, sys.version
    assert executable == EXPECTED_EXECUTABLE, executable
    assert sys.prefix == sys.base_prefix, (sys.prefix, sys.base_prefix)
    assert os.environ.get("VIRTUAL_ENV") is None, os.environ.get("VIRTUAL_ENV")
    return {
        "schema_version": "1.0.0",
        "group": group,
        "python": sys.version,
        "executable": str(executable),
        "direct_install": True,
        "packages": {},
        "probes": {},
    }


def _record_distribution(report: dict[str, Any], distribution: str) -> None:
    report["packages"][distribution] = importlib.metadata.version(distribution)


def _import_owned_module(module_name: str):
    module = importlib.import_module(module_name)
    module_file = getattr(module, "__file__", None)
    if module_file is not None:
        resolved = Path(module_file).resolve()
        assert EXPECTED_SITE_PACKAGES in resolved.parents, resolved
    return module


def _qualify_idle_omni_worker() -> dict[str, Any]:
    """Start the transferred worker without loading weights or using a GPU."""

    worker = Path(
        "/usr/local/share/agent-rocko/source/engines/omni/server/omni_worker.py"
    )
    assert worker.is_file(), worker
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    token = "portable-source-qualification-token"
    with tempfile.TemporaryDirectory(prefix="ar-omni-worker-") as directory:
        root = Path(directory)
        environment = dict(os.environ)
        environment.pop("VIRTUAL_ENV", None)
        environment.pop("PYTHONPATH", None)
        environment.update(
            {
                "AR_OMNI_WORKER_TOKEN": token,
                "AR_STATE_ROOT": str(root / "state"),
                "AR_CACHE_ROOT": str(root / "cache"),
                "AR_RUN_ROOT": str(root / "run"),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        process = subprocess.Popen(
            [
                str(EXPECTED_EXECUTABLE),
                str(worker),
                "--model",
                "qwen_omni_3b",
                "--variant",
                "base",
                "--port",
                str(port),
                "--device",
                "cpu",
            ],
            cwd=worker.parent,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 20
            health: dict[str, Any] | None = None
            while time.monotonic() < deadline:
                assert process.poll() is None, process.returncode
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/health",
                    headers={"X-AR-Worker-Token": token},
                )
                try:
                    with urllib.request.urlopen(request, timeout=1) as response:
                        health = json.loads(response.read().decode("utf-8"))
                    break
                except (OSError, TimeoutError, urllib.error.URLError):
                    time.sleep(0.05)
            assert health is not None, "Omni worker did not become healthy"
            assert health["status"] == "idle", health
            assert health["model"] == "qwen_omni_3b", health
            assert health["loaded"] is False, health
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/health", timeout=1
                )
            except urllib.error.HTTPError as error:
                assert error.code == 401, error.code
            else:
                raise AssertionError("Omni worker accepted an unauthenticated request")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            assert probe.connect_ex(("127.0.0.1", port)) != 0
    return {
        "authenticated_loopback_health": True,
        "engine": "qwen_omni_3b",
        "gpu_used": False,
        "loaded": False,
        "model_load_attempted": False,
        "port_closed_after_stop": True,
        "process_survived_stop": False,
    }


def qualify_tq_core() -> dict[str, Any]:
    report = _base_report("tq-core")
    distributions = (
        "cryptography",
        "huggingface-hub",
        "keyring",
        "lmstudio",
        "openai-codex",
        "openai-codex-cli-bin",
        "pydantic",
        "PyYAML",
        "urllib3",
    )
    for distribution in distributions:
        _record_distribution(report, distribution)

    cryptography = _import_owned_module("cryptography")
    aead = _import_owned_module("cryptography.hazmat.primitives.ciphers.aead")
    huggingface_hub = _import_owned_module("huggingface_hub")
    keyring = _import_owned_module("keyring")
    lmstudio = _import_owned_module("lmstudio")
    openai_codex = _import_owned_module("openai_codex")
    codex_cli_bin = _import_owned_module("codex_cli_bin")
    pydantic = _import_owned_module("pydantic")
    yaml = _import_owned_module("yaml")
    urllib3 = _import_owned_module("urllib3")

    class QualificationRecord(pydantic.BaseModel):
        service_id: str
        ingress_port: int

    model = QualificationRecord(service_id="agent_rocko", ingress_port=10190)
    assert model.model_dump() == {
        "service_id": "agent_rocko",
        "ingress_port": 10190,
    }
    assert yaml.safe_load("service: agent_rocko\nport: 10190\n")["port"] == 10190
    key = aead.AESGCM.generate_key(bit_length=128)
    cipher = aead.AESGCM(key)
    ciphertext = cipher.encrypt(b"0123456789ab", b"agent-rocko", None)
    assert cipher.decrypt(b"0123456789ab", ciphertext, None) == b"agent-rocko"

    codex_path = Path(codex_cli_bin.bundled_codex_path()).resolve()
    assert EXPECTED_SITE_PACKAGES in codex_path.parents, codex_path
    codex = subprocess.run(
        [codex_path, "--version"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    codex_version = (codex.stdout or codex.stderr).strip()
    assert "codex" in codex_version.lower(), codex_version

    report["probes"] = {
        "cryptography_import": cryptography.__version__,
        "cryptography_aesgcm_round_trip": True,
        "huggingface_hub_import": huggingface_hub.__version__,
        "keyring_backend": type(keyring.get_keyring()).__name__,
        "lmstudio_import": str(
            getattr(lmstudio, "__version__", report["packages"]["lmstudio"])
        ),
        "openai_codex_import": openai_codex.__version__,
        "codex_binary": str(codex_path),
        "pydantic_validation": model.model_dump(),
        "pyyaml_safe_load": True,
        "urllib3_import": urllib3.__version__,
        "codex_cli": codex_version,
    }
    return report


def qualify_tq_capabilities() -> dict[str, Any]:
    report = _base_report("tq-capabilities")
    distributions = (
        "browserforge",
        "camoufox",
        "playwright",
        "psutil",
        "duckdb",
        "pypdf",
        "grpcio",
        "protobuf",
        "safetensors",
        "mcp",
        "numpy",
        "onnxruntime",
        "tokenizers",
    )
    for distribution in distributions:
        _record_distribution(report, distribution)

    _import_owned_module("browserforge")
    _import_owned_module("camoufox")
    _import_owned_module("playwright")
    psutil = _import_owned_module("psutil")
    duckdb = _import_owned_module("duckdb")
    pypdf = _import_owned_module("pypdf")
    grpc = _import_owned_module("grpc")
    protobuf_struct = _import_owned_module("google.protobuf.struct_pb2")
    safetensors_numpy = _import_owned_module("safetensors.numpy")
    _import_owned_module("mcp")
    numpy = _import_owned_module("numpy")
    onnxruntime = _import_owned_module("onnxruntime")
    tokenizers = _import_owned_module("tokenizers")

    connection = duckdb.connect(":memory:")
    try:
        result = connection.execute(
            "select sum(value) from (values (10), (20), (30)) as t(value)"
        ).fetchone()
        assert result == (60,), result
    finally:
        connection.close()

    pdf_buffer = BytesIO()
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(pdf_buffer)
    pdf_buffer.seek(0)
    assert len(pypdf.PdfReader(pdf_buffer).pages) == 1

    channel = grpc.insecure_channel("127.0.0.1:9")
    channel.close()
    structure = protobuf_struct.Struct()
    structure.update({"service": "agent_rocko", "port": 10190})
    assert structure["service"] == "agent_rocko"

    tensor_payload = {"values": numpy.asarray([1.0, 2.0, 3.0], dtype="float32")}
    encoded_tensors = safetensors_numpy.save(tensor_payload)
    decoded_tensors = safetensors_numpy.load(encoded_tensors)
    assert numpy.array_equal(decoded_tensors["values"], tensor_payload["values"])
    matrix_value = numpy.asarray([[1, 2]]) @ numpy.asarray([[3], [4]])
    assert matrix_value.tolist() == [[11]]

    tokenizer = tokenizers.Tokenizer(
        tokenizers.models.WordLevel({"[UNK]": 0, "agent": 1}, unk_token="[UNK]")
    )
    tokenizer.pre_tokenizer = tokenizers.pre_tokenizers.Whitespace()
    assert tokenizer.encode("agent rocko").ids == [1, 0]

    session_options = onnxruntime.SessionOptions()
    session_options.intra_op_num_threads = 1
    providers = onnxruntime.get_available_providers()
    assert "CPUExecutionProvider" in providers, providers

    playwright_cli = subprocess.run(
        [sys.executable, "-m", "playwright", "--version"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()
    assert "1.60.0" in playwright_cli, playwright_cli

    report["probes"] = {
        "browser_python_imports": True,
        "browser_engine_download_and_launch": "pending",
        "duckdb_in_memory_query": 60,
        "grpc_channel_create_close": True,
        "numpy_matrix_result": 11,
        "onnxruntime_providers": providers,
        "onnxruntime_session_options": True,
        "playwright_cli": playwright_cli,
        "protobuf_struct_round_trip": True,
        "psutil_current_pid": psutil.Process().pid,
        "pypdf_memory_round_trip_pages": 1,
        "safetensors_numpy_round_trip": True,
        "tokenizers_rust_encode": [1, 0],
    }
    return report


def qualify_shared_ml() -> dict[str, Any]:
    """Exercise the one shared Torch/Transformers/vLLM runtime."""
    report = _base_report("shared-ml")
    distributions = (
        "torch",
        "torchaudio",
        "torchvision",
        "torchcodec",
        "transformers",
        "tokenizers",
        "huggingface-hub",
        "safetensors",
        "vllm",
        "triton",
        "numpy",
        "protobuf",
    )
    for distribution in distributions:
        _record_distribution(report, distribution)

    # Keep heterogeneous GPU ordering deterministic before Torch or vLLM inspect it.
    os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    torch = _import_owned_module("torch")
    torchaudio = _import_owned_module("torchaudio")
    torchvision = _import_owned_module("torchvision")
    torchcodec = _import_owned_module("torchcodec")
    transformers = _import_owned_module("transformers")
    _import_owned_module("tokenizers")
    _import_owned_module("huggingface_hub")
    _import_owned_module("safetensors")
    vllm = _import_owned_module("vllm")
    triton = _import_owned_module("triton")

    left = torch.tensor([[1.0, 2.0]], dtype=torch.float32)
    right = torch.tensor([[3.0], [4.0]], dtype=torch.float32)
    cpu_result = left @ right
    assert cpu_result.item() == 11.0, cpu_result

    torch_buffer = BytesIO()
    torch.save({"value": cpu_result}, torch_buffer)
    torch_buffer.seek(0)
    restored = torch.load(torch_buffer, map_location="cpu", weights_only=True)
    assert restored["value"].item() == 11.0, restored

    waveform = torch.linspace(-1.0, 1.0, 160, dtype=torch.float32).unsqueeze(0)
    resampled = torchaudio.functional.resample(
        waveform,
        orig_freq=16_000,
        new_freq=8_000,
    )
    assert tuple(resampled.shape) == (1, 80), resampled.shape

    image = torch.arange(4, dtype=torch.float32).reshape(1, 2, 2)
    resized = torchvision.transforms.functional.resize(image, [4, 4])
    assert tuple(resized.shape) == (1, 4, 4), resized.shape

    config = transformers.BertConfig(
        hidden_size=16,
        intermediate_size=32,
        num_attention_heads=2,
        num_hidden_layers=1,
        vocab_size=32,
    )
    model = transformers.BertModel(config).eval()
    with torch.no_grad():
        model_output = model(input_ids=torch.tensor([[1, 2, 3]], dtype=torch.long))
    assert tuple(model_output.last_hidden_state.shape) == (1, 3, 16)

    cuda_available = torch.cuda.is_available()
    cuda_devices: list[dict[str, Any]] = []
    cuda_matrix_result: float | None = None
    if cuda_available:
        for index in range(torch.cuda.device_count()):
            properties = torch.cuda.get_device_properties(index)
            cuda_devices.append(
                {
                    "index": index,
                    "name": properties.name,
                    "compute_capability": [properties.major, properties.minor],
                    "total_memory_bytes": properties.total_memory,
                }
            )
        cuda_result = left.to("cuda:0") @ right.to("cuda:0")
        torch.cuda.synchronize(0)
        cuda_matrix_result = cuda_result.cpu().item()
        assert cuda_matrix_result == 11.0, cuda_matrix_result

    vllm_platforms = _import_owned_module("vllm.platforms")
    current_platform = vllm_platforms.current_platform
    platform_device_type = current_platform.device_type
    assert platform_device_type in {"cuda", "cpu", "rocm", "xpu", "tpu"}, (
        platform_device_type
    )

    report["probes"] = {
        "torch_cpu_matrix_result": cpu_result.item(),
        "torch_serialization_round_trip": True,
        "torch_cuda_build": torch.version.cuda,
        "torch_cuda_available": cuda_available,
        "torch_cuda_devices": cuda_devices,
        "torch_cuda_matrix_result": cuda_matrix_result,
        "torchaudio_resample_shape": list(resampled.shape),
        "torchvision_resize_shape": list(resized.shape),
        "torchcodec_import": str(
            getattr(torchcodec, "__version__", report["packages"]["torchcodec"])
        ),
        "torchcodec_media_decode": "pending-fixture",
        "transformers_bert_forward_shape": list(model_output.last_hidden_state.shape),
        "triton_import": str(
            getattr(triton, "__version__", report["packages"]["triton"])
        ),
        "vllm_import": str(getattr(vllm, "__version__", report["packages"]["vllm"])),
        "vllm_platform_class": type(current_platform).__name__,
        "vllm_platform_device_type": platform_device_type,
        "vllm_engine_model_execution": "pending-managed-small-model",
    }
    return report


def qualify_shared_audio() -> dict[str, Any]:
    """Exercise the common audio/TTS substrate on the shared interpreter."""
    report = _base_report("shared-audio")
    distributions = (
        "accelerate",
        "scipy",
        "numpy",
        "librosa",
        "soundfile",
        "hf-xet",
        "httpx",
        "fastapi",
        "uvicorn",
        "python-multipart",
        "pydantic",
        "requests",
        "tqdm",
        "noisereduce",
        "pyloudnorm",
        "pydub",
        "audioop-lts",
        "pyrubberband",
        "tiktoken",
        "more-itertools",
        "regex",
        "numba",
        "openai-whisper",
    )
    for distribution in distributions:
        _record_distribution(report, distribution)

    accelerate = _import_owned_module("accelerate")
    scipy_signal = _import_owned_module("scipy.signal")
    numpy = _import_owned_module("numpy")
    librosa = _import_owned_module("librosa")
    soundfile = _import_owned_module("soundfile")
    tts_audio_core = _import_owned_module("tts_audio_core")
    _import_owned_module("hf_xet")
    _import_owned_module("httpx")
    fastapi = _import_owned_module("fastapi")
    _import_owned_module("uvicorn")
    _import_owned_module("python_multipart")
    _import_owned_module("pydantic")
    _import_owned_module("requests")
    _import_owned_module("tqdm")
    noisereduce = _import_owned_module("noisereduce")
    pyloudnorm = _import_owned_module("pyloudnorm")
    pydub = _import_owned_module("pydub")
    _import_owned_module("audioop")
    pyrubberband = _import_owned_module("pyrubberband")
    tiktoken = _import_owned_module("tiktoken")
    _import_owned_module("more_itertools")
    _import_owned_module("regex")
    numba = _import_owned_module("numba")
    whisper = _import_owned_module("whisper")

    sample_rate = 16_000
    time_axis = numpy.arange(sample_rate, dtype=numpy.float32) / sample_rate
    waveform = (0.1 * numpy.sin(2 * numpy.pi * 440 * time_axis)).astype(numpy.float32)

    wav_buffer = BytesIO()
    soundfile.write(wav_buffer, waveform, sample_rate, format="WAV")
    wav_bytes = wav_buffer.getvalue()
    decoded, decoded_rate = soundfile.read(BytesIO(wav_bytes), dtype="float32")
    assert decoded_rate == sample_rate, decoded_rate
    assert decoded.shape == waveform.shape, decoded.shape

    with tempfile.TemporaryDirectory(prefix="ar-audio-qualification-") as directory:
        source_path = Path(directory) / "source.wav"
        output_path = Path(directory) / "edited.wav"
        soundfile.write(source_path, waveform, sample_rate, format="WAV")
        editor_metrics = tts_audio_core.render_to_file(
            source_path,
            output_path,
            [
                {"type": "gain", "params": {"db": -3.0}},
                {
                    "type": "fade_out",
                    "params": {"start_sec": 0.8, "end_sec": 1.0},
                },
                {"type": "normalize_peak", "params": {"target": 0.8}},
            ],
            "wav",
            strict=True,
        )
        edited, edited_rate = soundfile.read(output_path, dtype="float32")
        editor_peaks = tts_audio_core.extract_peaks(output_path, buckets=64)
        assert edited_rate == sample_rate, edited_rate
        assert edited.shape == waveform.shape, edited.shape
        assert editor_metrics["samples"] == sample_rate, editor_metrics
        assert editor_peaks["buckets"] == 64, editor_peaks
    editor_capabilities = tts_audio_core.effect_capabilities()
    assert len(editor_capabilities) == 21, editor_capabilities
    unavailable_editor_effects = sorted(
        name
        for name, capability in editor_capabilities.items()
        if not capability["available"]
    )
    assert unavailable_editor_effects == [], unavailable_editor_effects

    librosa_resampled = librosa.resample(
        decoded,
        orig_sr=sample_rate,
        target_sr=8_000,
    )
    assert librosa_resampled.shape == (8_000,), librosa_resampled.shape
    scipy_resampled = scipy_signal.resample_poly(decoded, up=1, down=2)
    assert scipy_resampled.shape == (8_000,), scipy_resampled.shape

    reduced = noisereduce.reduce_noise(
        y=decoded,
        sr=sample_rate,
        stationary=True,
        use_tqdm=False,
    )
    assert reduced.shape == decoded.shape, reduced.shape

    meter = pyloudnorm.Meter(sample_rate)
    integrated_loudness = float(meter.integrated_loudness(decoded))
    assert numpy.isfinite(integrated_loudness), integrated_loudness

    audio_segment = pydub.AudioSegment.from_file(BytesIO(wav_bytes), format="wav")
    assert 990 <= len(audio_segment) <= 1_010, len(audio_segment)

    stretched = pyrubberband.time_stretch(decoded, sample_rate, rate=1.1)
    assert 14_000 <= stretched.shape[0] <= 15_000, stretched.shape

    mel = whisper.audio.log_mel_spectrogram(decoded)
    assert mel.ndim == 2 and mel.shape[0] == 80, mel.shape
    dimensions = whisper.model.ModelDimensions(
        n_mels=80,
        n_audio_ctx=16,
        n_audio_state=8,
        n_audio_head=2,
        n_audio_layer=1,
        n_vocab=32,
        n_text_ctx=16,
        n_text_state=8,
        n_text_head=2,
        n_text_layer=1,
    )
    whisper_model = whisper.model.Whisper(dimensions)
    whisper_parameter_count = sum(
        parameter.numel() for parameter in whisper_model.parameters()
    )
    assert whisper_parameter_count > 0

    @numba.njit(cache=False)
    def sum_squares(values):
        return (values * values).sum()

    numba_result = float(sum_squares(numpy.asarray([1.0, 2.0, 3.0])))
    assert numba_result == 14.0, numba_result

    accelerator = accelerate.Accelerator(cpu=True)
    assert accelerator.device.type == "cpu", accelerator.device
    app = fastapi.FastAPI()

    @app.get("/qualification")
    def qualification_route():
        return {"service": "agent_rocko"}

    assert any(route.path == "/qualification" for route in app.routes)
    assert "cl100k_base" in tiktoken.list_encoding_names()

    ffmpeg = subprocess.run(
        ["/usr/bin/ffmpeg", "-version"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.splitlines()[0]
    rubberband = subprocess.run(
        ["/usr/bin/rubberband", "--version"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    rubberband_version = (rubberband.stdout or rubberband.stderr).strip()

    report["probes"] = {
        "accelerate_cpu_device": accelerator.device.type,
        "audioop_lts_import": True,
        "fastapi_route_construction": True,
        "ffmpeg": ffmpeg,
        "librosa_resample_samples": int(librosa_resampled.shape[0]),
        "noisereduce_output_samples": int(reduced.shape[0]),
        "numba_jit_sum_squares": numba_result,
        "pydub_wav_duration_ms": len(audio_segment),
        "pyloudnorm_integrated_lufs": integrated_loudness,
        "pyrubberband_output_samples": int(stretched.shape[0]),
        "rubberband_cli": rubberband_version,
        "scipy_resample_samples": int(scipy_resampled.shape[0]),
        "soundfile_wav_round_trip_samples": int(decoded.shape[0]),
        "tts_audio_editor": {
            "donor_sha256": tts_audio_core.DONOR_SHA256,
            "effects_available": len(editor_capabilities),
            "strict_render_samples": editor_metrics["samples"],
            "waveform_buckets": editor_peaks["buckets"],
        },
        "omni_generic_worker": _qualify_idle_omni_worker(),
        "tiktoken_registry": "cl100k_base",
        "whisper_log_mel_shape": list(mel.shape),
        "whisper_model_construction_parameters": whisper_parameter_count,
        "whisper_pretrained_model_execution": "pending-managed-small-model",
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--group",
        required=True,
        choices=("tq-core", "tq-capabilities", "shared-ml", "shared-audio"),
    )
    args = parser.parse_args()
    if args.group == "tq-core":
        report = qualify_tq_core()
    elif args.group == "tq-capabilities":
        report = qualify_tq_capabilities()
    elif args.group == "shared-ml":
        report = qualify_shared_ml()
    elif args.group == "shared-audio":
        report = qualify_shared_audio()
    else:  # pragma: no cover - argparse owns this boundary.
        raise AssertionError(args.group)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
