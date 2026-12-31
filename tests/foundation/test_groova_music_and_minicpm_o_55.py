"""Foundation tests for GroovaMusic (omni.groova-music) and MiniCPM-o 5.5 + GGUF."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import wave

import pytest

import agent_rocko.omni_engine_catalog as catalog_module
from agent_rocko.catalog_overlay import additive_overlay_receipt, overlay_fingerprint
from agent_rocko.component_packs import (
    QualifiedPackCacheProvider,
    load_component_pack_locks,
    validate_component_pack_lock,
)
from agent_rocko.groova_music_worker import (
    NativeChild,
    REQUIRED_FILES,
    _write_stereo_48k_pcm16_wav,
    model_root,
    receive,
    validate_load_options,
    validate_request,
    verify_model_files,
)
from agent_rocko.omni_generic_generation import (
    generic_omni_public_schema,
    import_generic_omni_result,
    prepare_generic_omni_invocation,
    validate_generic_omni_schema_coverage,
)
from agent_rocko.omni_private_worker import (
    OmniWorkerLaunchConfiguration,
    _ALLOWED_PRIVATE_PATHS,
    _STANDARD_VARIANT_DIRS,
    require_omni_runtime_definition,
    validate_omni_runtime_definitions,
)
from agent_rocko.optional_components import (
    OptionalComponentPlanner,
    load_optional_component_catalog,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.yue2_result_files import receipt as file_receipt, result_path
from tests.foundation.test_omni_engine_catalog import _context, _registry
from tests.foundation.test_omni_private_worker import _manager

ROOT = Path(__file__).resolve().parents[2]


def _make_stereo_48k_wav(path: Path, frames: int = 4800) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(48_000)
        wav.writeframes(struct.pack("<" + "h" * (frames * 2), *([500, -500] * frames)))
    return path.read_bytes()


def test_groova_music_catalog_runtime_schema_and_academic_license_gate(tmp_path):
    validate_omni_runtime_definitions()
    validate_generic_omni_schema_coverage()

    catalog = catalog_module.load_omni_engine_catalog()
    engine = catalog.require("groova_music")
    assert engine.optional_component_id == "omni.groova-music"
    assert engine.runtime_capability_id == "omni.groova_music"
    assert engine.transfer_state == "source_transferred"
    assert engine.confidence == "deferred"
    assert engine.placement_family == "dedicated_single_device"
    assert engine.placement_modes == ("single",)
    assert engine.operation_modes == ("generate",)
    assert engine.supports_cancellation is True
    assert engine.supports_streaming is False
    assert engine.default_variant.variant_id == "producer-48k"
    assert engine.default_variant.estimated_vram_mb == 16384

    runtime = require_omni_runtime_definition("groova_music")
    assert runtime.load_strategy == "native_groova_music"
    assert runtime.abort_strategy == "native_groova_music"
    assert runtime.variant_weights_dirs["producer-48k"] == "groova-music"
    assert {"/infer/groova_music", "/groova_music/cancel", "/groova_music/validate"} <= _ALLOWED_PRIVATE_PATHS

    # Public schema exposes ONLY the exact parameters honored by upstream groova.GroovaMusic.generate().
    schema = generic_omni_public_schema("groova_music", "generate")
    assert schema["required"] == ["prompt"]
    assert set(schema["properties"]) == {"prompt", "lyrics", "cot"}
    assert schema["properties"]["cot"]["default"] is True

    # Academic non-commercial license gate MUST require explicit acceptance.
    locks = load_component_pack_locks()
    lock = validate_component_pack_lock(locks["omni.groova-music"])
    assert len(lock["licenses"]) == 1
    lic = lock["licenses"][0]
    assert lic["id"] == "groovamusic-academic-research"
    assert lic["acceptance_required"] is True
    license_file = next(row for row in lock["files"] if row["relative_path"] == "groova-music/LICENSE.txt")
    assert lic["notice_sha256"] == license_file["sha256"]
    assert license_file["role"] == "license"

    provider = QualifiedPackCacheProvider(tmp_path / "cache", bundled_roots=(ROOT,))
    sbom_row = next(row for row in lock["files"] if row["role"] == "sbom")
    sbom_path = provider.resolve(sbom_row)
    assert sbom_path.is_file() and sbom_path.stat().st_size == sbom_row["size_bytes"]

    comp = next(c for c in load_optional_component_catalog()["components"] if c["id"] == "omni.groova-music")
    assert comp["default_installed"] is False
    assert comp["expensive"] is True
    assert comp["install_method"] == "managed_content"
    assert comp["target"]["source"] == "src/agent_rocko/creator_data/component-packs/omni.groova-music.json"


def test_groova_music_standalone_script_execution_and_upstream_import_contract(tmp_path):
    # Supervisor launches groova_music_worker.py directly with `python -P <script>`:
    # verify no package-relative import breaks standalone execution.
    worker_script = ROOT / "src" / "agent_rocko" / "groova_music_worker.py"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    help_run = subprocess.run(
        [sys.executable, "-P", str(worker_script), "--help"],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert help_run.returncode == 0, help_run.stderr

    # Verify model_root works when executed as a standalone script (__package__ == "").
    view = tmp_path / "state" / "component-pack-views" / "components" / "omni.groova-music"
    (view / "groova-music").mkdir(parents=True)
    (view / "pack-manifest.json").write_text(json.dumps({"entry_id": "omni.groova-music"}), encoding="utf-8")
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import runpy, sys; "
                f"sys.path.insert(0, {str(ROOT / 'src')!r}); "
                f"ns = runpy.run_path({str(worker_script)!r}, run_name='__not_main__'); "
                f"print(ns['model_root']({str(tmp_path / 'state')!r}, 'producer-48k'))"
            ),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert Path(probe.stdout.strip()) == view / "groova-music"

    # Confirm upstream package import matches inclusionAI/GroovaMusic (`from groova import GroovaMusic`).
    source = worker_script.read_text(encoding="utf-8")
    assert "from groova import GroovaMusic" in source
    assert "from groovamusic import" not in source


def test_groova_music_launch_guards_and_request_validation(tmp_path):
    good_plan = {
        "valid": True,
        "blockers": [],
        "model": "groova_music",
        "variant": "producer-48k",
        "placement_family": "dedicated_single_device",
        "mode": "single",
        "gpu_pool": ["0"],
        "gpu_uuids": ["GPU-11111111-2222-3333-4444-555555555555"],
        "budgets_mb": {"0": 16384},
        "worker_device": "cuda:0",
        "allow_cpu": False,
        "primary_device": "cuda:0",
        "cpu_memory_mb": 16384,
    }
    cfg = OmniWorkerLaunchConfiguration(
        instance_id="main",
        engine_id="groova_music",
        variant_id="producer-48k",
        port=18_420,
        placement_plan=good_plan,
    )
    assert cfg.cpu_memory_mb >= 16384

    with pytest.raises(ValueError, match="auto"):
        OmniWorkerLaunchConfiguration(
            instance_id="bad-prec",
            engine_id="groova_music",
            variant_id="producer-48k",
            port=18_421,
            placement_plan=good_plan,
            precision="fp16",
        )

    small_plan = {**good_plan, "budgets_mb": {"0": 12288}}
    with pytest.raises(ValueError, match="16 GiB"):
        OmniWorkerLaunchConfiguration(
            instance_id="small-gpu",
            engine_id="groova_music",
            variant_id="producer-48k",
            port=18_422,
            placement_plan=small_plan,
        )

    assert validate_load_options(None) == {"backend": "native"}
    with pytest.raises(ValueError, match="native"):
        validate_load_options({"backend": "sglang"})
    with pytest.raises(ValueError, match="invalid"):
        validate_load_options({"bf16": True})

    req = validate_request({"prompt": "Upbeat synthwave track at 118 BPM", "lyrics": "[Verse]\nNeon rain", "cot": True})
    assert req == {"prompt": "Upbeat synthwave track at 118 BPM", "lyrics": "[Verse]\nNeon rain", "cot": True}
    # Multilingual UTF-8 character/byte limit parity (4000 CJK chars = 12000 UTF-8 bytes <= 8192 chars & 512 KiB).
    cjk_prompt = "音" * 4000
    assert validate_request({"prompt": cjk_prompt})["prompt"] == cjk_prompt

    with pytest.raises(ValueError, match="reserved model control tokens"):
        validate_request({"prompt": "Rock <|endoftext|> song"})
    with pytest.raises(ValueError, match="unsupported setting"):
        validate_request({"prompt": "Ambient", "seed": 42})

    store = ProductArtifactStore(tmp_path / "artifacts")
    prepared = prepare_generic_omni_invocation(
        engine_id="groova_music",
        mode="generate",
        request={"prompt": cjk_prompt, "lyrics": "歌" * 9000, "cot": False},
        artifact_store=store,
        materialize_artifacts=True,
    )
    assert prepared.worker_payload["prompt"] == cjk_prompt
    assert prepared.worker_payload["cot"] is False


def test_groova_music_owned_wav_import_and_content_verification(tmp_path):
    view = tmp_path / "state" / "component-pack-views" / "components" / "omni.groova-music"
    content = view / "groova-music"
    for rel in REQUIRED_FILES:
        target = content / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fixture")
    (view / "pack-manifest.json").write_text(json.dumps({"entry_id": "omni.groova-music"}), encoding="utf-8")
    resolved = model_root(tmp_path / "state", "producer-48k")
    assert resolved == content
    assert verify_model_files(resolved) is True
    (content / "msvae/model.safetensors").unlink()
    assert verify_model_files(resolved) is False

    result_root = tmp_path / "private-results"
    worker_id = "omni.groova_music.main"
    job_id = "job:gm-1"
    wav_path = result_path(result_root, worker_id, job_id, create=True)
    _make_stereo_48k_wav(wav_path)
    store = ProductArtifactStore(tmp_path / "artifacts")
    imported = import_generic_omni_result(
        artifact_store=store,
        private_result={
            "audio_file_receipt": file_receipt(wav_path),
            "sample_rate_hz": 48_000,
            "channels": 2,
            "variant": "producer-48k",
        },
        operation_id="op-gm-1",
        job_id=job_id,
        engine_id="groova_music",
        worker_id=worker_id,
        mode="generate",
        input_artifact_ids=(),
        created_at_ns=12345,
        managed_result_root=result_root,
    )
    assert len(imported["artifacts"]) == 1
    aid = imported["output"]["audio_artifact_id"]
    facts = imported["artifact_technical_facts"][aid]
    assert facts["sample_rate_hz"] == 48_000
    assert facts["channels"] == 2
    assert facts["technical_validation"] == "owned_file_sha256_and_wave_validated"

    # N1: upstream GroovaMusic / MSVAE returns batched stereo [1, 2, N] float32 waveform.
    import numpy as np

    batched_path = result_path(result_root, worker_id, "job:gm-batched", create=True)
    samples = np.zeros((1, 2, 4800), dtype=np.float32)
    samples[0, 0, :] = 0.25
    samples[0, 1, :] = -0.25
    rec = _write_stereo_48k_pcm16_wav(samples, batched_path)
    assert rec["size_bytes"] == 44 + 4800 * 2 * 2
    with wave.open(str(batched_path), "rb") as wf:
        assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth(), wf.getnframes()) == (48_000, 2, 2, 4800)
    with pytest.raises(ValueError, match="batch dimension"):
        _write_stereo_48k_pcm16_wav(np.zeros((2, 2, 64), dtype=np.float32), result_path(result_root, worker_id, "job:gm-bad-batch", create=True))


def test_groova_music_ipc_rejects_oversized_frame_and_non_object():
    left, right = socket.socketpair()
    try:
        right.sendall(struct.pack("!Q", 1 << 40))
        with pytest.raises(ValueError, match="exceeds"):
            receive(left)
    finally:
        left.close()
        right.close()

    left, right = socket.socketpair()
    try:
        raw = json.dumps(["not-an-object"]).encode()
        right.sendall(struct.pack("!Q", len(raw)) + raw)
        with pytest.raises(ValueError, match="object"):
            receive(left)
    finally:
        left.close()
        right.close()


_FAKE_GROOVA_CHILD = """import json,socket,struct,sys,time
channel=socket.socket(fileno=int(sys.argv[1]))
raw=json.dumps({'ok':True,'loaded':True},separators=(',',':')).encode()
channel.sendall(struct.pack('!Q',len(raw))+raw)
while True: time.sleep(.1)
"""


@pytest.mark.skipif(os.name != "posix", reason="Managed child socketpair tests run on Linux")
@pytest.mark.parametrize("early", [False, True])
def test_groova_music_cancel_reaps_child_and_preserves_early_cancel(monkeypatch, early, tmp_path):
    real_popen = subprocess.Popen
    monkeypatch.setenv("AR_OMNI_RESULT_ROOT", str(tmp_path / "private"))
    monkeypatch.setenv("AR_OMNI_WORKER_ID", "omni.groova_music.test")

    def launch(command, **kwargs):
        fd = command[command.index("--child-fd") + 1]
        return real_popen([sys.executable, "-c", _FAKE_GROOVA_CHILD, fd], **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    child = NativeChild(SimpleNamespace(weights="not-loaded", variant="producer-48k", device="cuda:0"))
    child.load()
    process = child.process
    errors: list[str] = []

    def infer():
        try:
            child.infer({"job_id": "gm-job-1", "prompt": "Cinematic strings"})
        except Exception as err:
            errors.append(str(err))

    thread = None
    try:
        if not early:
            thread = threading.Thread(target=infer)
            thread.start()
            deadline = time.monotonic() + 2
            while child.snapshot()["model_state"] != "running" and time.monotonic() < deadline:
                time.sleep(0.01)
            with pytest.raises(ValueError, match="does not name"):
                child.stop(job="other-job")
            assert process.poll() is None
        res = child.stop(job="gm-job-1")
        assert res["child_exited"] is True
        assert process.poll() is not None
        assert child.snapshot() == {"loaded": False, "model_state": "idle", "native_child_pid": None}
        if early:
            infer()
        else:
            thread.join(timeout=2)
            assert not thread.is_alive()
        assert len(errors) == 1 and "cancelled_model_unloaded" in errors[0]
    finally:
        child.stop()
        if thread is not None:
            thread.join(timeout=2)


def test_minicpm_o_55_variants_packs_apache_license_and_honest_loader_blockers(tmp_path, monkeypatch):
    # 1. Active catalog includes all 4 MiniCPM-o 5.5 variants while preserving 2_6 as default.
    catalog = catalog_module.load_omni_engine_catalog()
    mc = catalog.require("minicpm_o")
    assert mc.default_variant.variant_id == "2_6"
    vids = {v.variant_id: v for v in mc.variants}
    assert {"2_6", "2_6-int4", "4_5", "4_5-int4", "5_5", "5_5-gguf-q4", "5_5-gguf-q3", "5_5-gguf-q8"} <= set(vids)
    assert vids["5_5"].estimated_vram_mb == 73728
    assert vids["5_5-gguf-q4"].estimated_vram_mb == 22528
    assert vids["5_5-gguf-q3"].estimated_vram_mb == 16384
    assert vids["5_5-gguf-q8"].estimated_vram_mb == 38912
    for vid in ("5_5", "5_5-gguf-q4", "5_5-gguf-q3", "5_5-gguf-q8"):
        assert vids[vid].confidence == "deferred"
        assert vids[vid].default is False
        assert vid in _STANDARD_VARIANT_DIRS["minicpm_o"]

    # 2. Older base image without 5_5 variants gains them via source_variant_additions,
    # while explicit-path load remains untouched.
    base = json.loads((ROOT / "config/product/omni-engines.json").read_text(encoding="utf-8"))
    for row in base["engines"]:
        if row["engine_id"] == "minicpm_o":
            row["variants"] = [v for v in row["variants"] if not v["variant_id"].startswith("5_5")]
    old_path = tmp_path / "old-omni-engines.json"
    old_path.write_text(json.dumps(base), encoding="utf-8")
    monkeypatch.setattr(catalog_module, "DEFAULT_OMNI_ENGINE_CATALOG_PATH", old_path)

    upgraded = catalog_module.load_omni_engine_catalog().require("minicpm_o")
    assert {"5_5", "5_5-gguf-q4", "5_5-gguf-q3", "5_5-gguf-q8"} <= {v.variant_id for v in upgraded.variants}
    explicit = catalog_module.load_omni_engine_catalog(old_path).require("minicpm_o")
    assert "5_5-gguf-q4" not in {v.variant_id for v in explicit.variants}

    # 3. ALL FOUR MiniCPM-o 5.5 component packs exist, carry real Apache-2.0 text per §4(a), and valid SBOMs.
    locks = load_component_pack_locks()
    provider = QualifiedPackCacheProvider(tmp_path / "cache", bundled_roots=(ROOT,))
    for pack_id, expected_file in (
        ("omni.minicpm-o-5_5-gguf-q4", "minicpm-o-5_5-gguf-q4/MiniCPM-o-5_5-Q4_K_M.gguf"),
        ("omni.minicpm-o-5_5-gguf-q3", "minicpm-o-5_5-gguf-q3/MiniCPM-o-5_5-mix_q3gud_im.gguf"),
        ("omni.minicpm-o-5_5-gguf-q8", "minicpm-o-5_5-gguf-q8/MiniCPM-o-5_5-Q8_0.gguf"),
        ("omni.minicpm-o-5_5", "minicpm-o-5_5/config.json"),
    ):
        lock = validate_component_pack_lock(locks[pack_id])
        lic = lock["licenses"][0]
        assert lic["spdx_expression"] == "Apache-2.0"
        assert lic["acceptance_required"] is True
        lic_row = next(row for row in lock["files"] if row["role"] == "license")
        assert lic_row["relative_path"].endswith("/LICENSE-APACHE-2.0.txt")
        assert lic_row["sha256"] == lic["notice_sha256"]
        lic_file = provider.resolve(lic_row)
        assert lic_row["sha256"] == "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
        lic_text = lic_file.read_text(encoding="utf-8")
        assert "Apache License" in lic_text and "APPENDIX: How to apply the Apache License" in lic_text

        rel_paths = {row["relative_path"] for row in lock["files"]}
        assert expected_file in rel_paths
        sbom_row = next(row for row in lock["files"] if row["role"] == "sbom")
        sbom_file = provider.resolve(sbom_row)
        assert sbom_file.is_file() and sbom_file.stat().st_size == sbom_row["size_bytes"]

    # 4. Managed content resolution requires complete inventories (N5: rejects sidecar-only & partial shards).
    manager, _, _, _ = _manager(tmp_path / "mgr")
    assert manager.variant_content("minicpm_o", "5_5-gguf-q4")["content_present"] is False
    q4_view = manager.state_root / "component-pack-views" / "components" / "omni.minicpm-o-5_5-gguf-q4"
    q4_dir = q4_view / "minicpm-o-5_5-gguf-q4"
    # Sidecar-only (missing main GGUF) MUST return content_present=False
    (q4_dir / "token2wav-gguf").mkdir(parents=True)
    (q4_dir / "token2wav-gguf" / "encoder.gguf").write_bytes(b"enc")
    (q4_view / "pack-manifest.json").write_text(
        json.dumps(
            {
                "entry_id": "omni.minicpm-o-5_5-gguf-q4",
                "files": [{"relative_path": "minicpm-o-5_5-gguf-q4/token2wav-gguf/encoder.gguf", "size_bytes": 3}],
            }
        ),
        encoding="utf-8",
    )
    assert manager.variant_content("minicpm_o", "5_5-gguf-q4")["content_present"] is False

    # Complete Q4 inventory (main GGUF + all 9 multimodal sidecars) returns content_present=True
    q4_required = (
        "MiniCPM-o-5_5-Q4_K_M.gguf",
        "vision/MiniCPM-o-5_5-vision-F16.gguf",
        "audio/MiniCPM-o-5_5-audio-F16.gguf",
        "tts/MiniCPM-o-5_5-tts-F16.gguf",
        "tts/MiniCPM-o-5_5-projector-F16.gguf",
        "token2wav-gguf/causal_hift.gguf",
        "token2wav-gguf/encoder.gguf",
        "token2wav-gguf/flow_extra.gguf",
        "token2wav-gguf/flow_matching.gguf",
        "token2wav-gguf/prompt_cache.gguf",
    )
    q4_rows = []
    for rel in q4_required:
        p = q4_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"GGUF-test")
        q4_rows.append({"relative_path": f"minicpm-o-5_5-gguf-q4/{rel}", "size_bytes": 9})
    (q4_view / "pack-manifest.json").write_text(
        json.dumps({"entry_id": "omni.minicpm-o-5_5-gguf-q4", "files": q4_rows}),
        encoding="utf-8",
    )
    vc = manager.variant_content("minicpm_o", "5_5-gguf-q4")
    assert vc == {
        "content_present": True,
        "variant_id": "5_5-gguf-q4",
        "loader_format": "gguf",
        "validation": "loader_files_present",
    }

    # Partial BF16 checkpoint (missing shard 2 listed in model.safetensors.index.json) MUST return False
    bf16_view = manager.state_root / "component-pack-views" / "components" / "omni.minicpm-o-5_5"
    bf16_dir = bf16_view / "minicpm-o-5_5"
    bf16_dir.mkdir(parents=True)
    cfg_b = b"{}"
    idx_b = json.dumps({"weight_map": {"a": "model-00001-of-00002.safetensors", "b": "model-00002-of-00002.safetensors"}}).encode()
    (bf16_dir / "config.json").write_bytes(cfg_b)
    (bf16_dir / "model.safetensors.index.json").write_bytes(idx_b)
    (bf16_dir / "model-00001-of-00002.safetensors").write_bytes(b"shard1")
    (bf16_view / "pack-manifest.json").write_text(
        json.dumps(
            {
                "entry_id": "omni.minicpm-o-5_5",
                "files": [
                    {"relative_path": "minicpm-o-5_5/config.json", "size_bytes": len(cfg_b)},
                    {"relative_path": "minicpm-o-5_5/model.safetensors.index.json", "size_bytes": len(idx_b)},
                    {"relative_path": "minicpm-o-5_5/model-00001-of-00002.safetensors", "size_bytes": 6},
                ],
            }
        ),
        encoding="utf-8",
    )
    assert manager.variant_content("minicpm_o", "5_5")["content_present"] is False
    # Completing shard 2 makes BF16 content_present=True
    (bf16_dir / "model-00002-of-00002.safetensors").write_bytes(b"shard2")
    (bf16_view / "pack-manifest.json").write_text(
        json.dumps(
            {
                "entry_id": "omni.minicpm-o-5_5",
                "files": [
                    {"relative_path": "minicpm-o-5_5/config.json", "size_bytes": len(cfg_b)},
                    {"relative_path": "minicpm-o-5_5/model.safetensors.index.json", "size_bytes": len(idx_b)},
                    {"relative_path": "minicpm-o-5_5/model-00001-of-00002.safetensors", "size_bytes": 6},
                    {"relative_path": "minicpm-o-5_5/model-00002-of-00002.safetensors", "size_bytes": 6},
                ],
            }
        ),
        encoding="utf-8",
    )
    assert manager.variant_content("minicpm_o", "5_5")["content_present"] is True

    # Launch config refuses GGUF and deferred BF16 cleanly.
    plan_q4 = {
        "valid": True,
        "blockers": [],
        "model": "minicpm_o",
        "variant": "5_5-gguf-q4",
        "placement_family": "standalone_sharding",
        "mode": "single",
        "gpu_pool": ["0"],
        "gpu_uuids": ["GPU-11111111-2222-3333-4444-555555555555"],
        "budgets_mb": {"0": 24576},
        "worker_device": "cuda:0",
        "allow_cpu": False,
        "primary_device": "cuda:0",
        "cpu_memory_mb": 16384,
    }
    with pytest.raises(ValueError, match="GGUF"):
        OmniWorkerLaunchConfiguration("q4", "minicpm_o", "5_5-gguf-q4", 18430, plan_q4)
    with pytest.raises(ValueError, match="deferred standalone"):
        OmniWorkerLaunchConfiguration("bf16", "minicpm_o", "5_5", 18431, {**plan_q4, "variant": "5_5"})

    # Public omni.manage analyze surfaces exact blockers honestly.
    registry = _registry(tmp_path / "svc")
    analyzed = registry.invoke(
        "omni.manage",
        _context(),
        {
            "action": "analyze",
            "engine_id": "minicpm_o",
            "variant_id": "5_5-gguf-q4",
            "placement": {"mode": "single", "primary_device": "GPU-primary", "reserve_mb": 1024},
        },
    )
    assert analyzed.ok
    assert "omni.loader_unsupported_for_gguf_variant:5_5-gguf-q4" in analyzed.result["worker_start_blockers"]
    assert analyzed.result["worker_start_ready"] is False


def test_optional_components_additions_satisfy_strict_additive_catalog_overlay():
    after = load_optional_component_catalog()
    new_ids = {
        "omni.groova-music",
        "omni.minicpm-o-5_5-gguf-q4",
        "omni.minicpm-o-5_5-gguf-q3",
        "omni.minicpm-o-5_5-gguf-q8",
        "omni.minicpm-o-5_5",
    }
    before = copy.deepcopy(after)
    before["components"] = [c for c in before["components"] if c["id"] not in new_ids]
    req = {
        "catalog_fingerprint": overlay_fingerprint(before),
        "selected_component_ids": ["omni.core", "tts.core"],
        "resolved_component_ids": ["omni.core", "tts.core"],
        "rootfs_component_ids": ["omni.core", "tts.core"],
    }
    receipt = additive_overlay_receipt(before, after, req, source_revision="a" * 64)
    assert receipt["added_component_ids"] == sorted(new_ids)
    plan = OptionalComponentPlanner(after).plan(sorted(new_ids), expensive_work_confirmed=True)
    assert plan["execution_ready"] is True
    assert plan["executes_commands"] is False


def test_donor_omni_worker_sha256_pin_remains_untouched():
    manifest = json.loads((ROOT / "config/product/omni-source-transfer.json").read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        path = ROOT / entry["path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["ar_sha256"]


def test_frontend_omni_client_operation_schema_and_packaging_contracts(tmp_path):
    # N3: operation persistence schema includes groova_music
    from jsonschema import Draft202012Validator

    op_schema = json.loads((ROOT / "contracts/product/omni-application-operation.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(op_schema).validate(
        {
            "schema_version": 1,
            "operation_id": "op-groova-1",
            "owner_id": "owner-1",
            "idempotency_key": "idem-groova-1",
            "capability_id": "omni.generate",
            "action": "generate",
            "engine_id": "groova_music",
            "worker_id": "omni.groova_music.main",
            "mode": "generate",
            "streaming": False,
            "request_sha256": "a" * 64,
            "state": "reserved",
            "job_id": "job-gm-01",
            "result": None,
            "failure_code": None,
            "attempt": 1,
            "artifact_ids": [],
        }
    )

    # N4: pyproject.toml packages *.txt license assets under creator_data/component-pack-assets/
    import tomllib

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_data = pyproject["tool"]["setuptools"]["package-data"]["agent_rocko"]
    assert "creator_data/component-pack-assets/*.txt" in pkg_data

    # N2: Actual Omni frontend JS validateOmniCatalog() accepts live backend catalog with groova_music & minicpm_o 5.5!
    import shutil

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for omni-client.js frontend contract check")
    manager, _, _, _ = _manager(tmp_path / "ui-mgr")
    from agent_rocko.omni_application_services import build_omni_management_application_service_binding
    from tests.foundation.test_omni_engine_catalog import _installed_core_state

    binding = build_omni_management_application_service_binding(
        generic_manager=manager,
        component_state=_installed_core_state(tmp_path / "ui-state"),
    )
    live_catalog = binding.handler(_context(), {"action": "catalog"})
    client_uri = (ROOT / "src/agent_rocko/ui/omni-client.js").as_uri()
    js = (
        "const {validateOmniCatalog} = await import(process.argv[1]);\n"
        "const doc = JSON.parse(process.argv[2]);\n"
        "const out = validateOmniCatalog(doc);\n"
        "console.log('UI_VALIDATED_ENGINES=' + out.engines.length);\n"
    )
    proc = subprocess.run(
        [node, "--input-type=module", "-e", js, client_uri, json.dumps(live_catalog)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "UI_VALIDATED_ENGINES=14" in proc.stdout


def test_build_component_pack_service_defers_uncataloged_source_owned_packs_on_older_image(
    tmp_path, monkeypatch
):
    from agent_rocko.cli import _build_component_pack_service
    from agent_rocko.component_application_services import (
        build_component_application_service_bindings,
    )
    from agent_rocko.component_packs import load_component_pack_locks
    from agent_rocko.operation_debug_log import OperationDebugLog
    from agent_rocko.optional_components import (
        OptionalComponentStateAuthority,
        load_optional_component_catalog,
    )

    new_ids = {
        "omni.groova-music",
        "omni.minicpm-o-5_5",
        "omni.minicpm-o-5_5-gguf-q3",
        "omni.minicpm-o-5_5-gguf-q4",
        "omni.minicpm-o-5_5-gguf-q8",
    }
    full_catalog = load_optional_component_catalog()
    older_catalog = {
        **full_catalog,
        "components": [
            row for row in full_catalog["components"] if row["id"] not in new_ids
        ],
    }
    older_catalog_path = tmp_path / "older-optional-components.json"
    older_catalog_path.write_text(json.dumps(older_catalog), encoding="utf-8")

    # Simulate an older image whose base config/product/component-packs/ lacks the 5 new locks
    older_base_packs = tmp_path / "older-base-packs"
    older_base_packs.mkdir()
    for p in (ROOT / "config/product/component-packs").glob("*.json"):
        if p.stem not in new_ids:
            (older_base_packs / p.name).write_bytes(p.read_bytes())

    real_load = load_component_pack_locks

    def fake_load_from_dir(directory=None):
        if directory is not None and Path(directory).name == "component-packs" and "creator_data" not in str(directory):
            return real_load(older_base_packs)
        return real_load(directory)

    monkeypatch.setattr("agent_rocko.component_packs.load_component_pack_locks", fake_load_from_dir)
    monkeypatch.setenv("AR_CACHE_ROOT", str(tmp_path / "cache"))

    op_log = OperationDebugLog(tmp_path / "logs")
    authority = OptionalComponentStateAuthority(
        tmp_path / "state",
        catalog=older_catalog,
        operation_log=op_log,
    )
    composition = SimpleNamespace(
        instance_id="older-image-test",
        state_root=tmp_path / "state",
        operation_log=op_log,
        resource_broker=None,
        resource_configuration=None,
    )
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    manager = _build_component_pack_service(composition, authority, artifacts)

    assert not (set(manager.qualified_pack_ids) & new_ids)
    # Must compose cleanly with component application services (no unknown identifiers TypeError).
    bindings = build_component_application_service_bindings(authority, pack_manager=manager)
    assert bindings

    # Conversely, on a current image with the updated optional-components.json, all 5 are active!
    current_authority = OptionalComponentStateAuthority(
        tmp_path / "state-current",
        operation_log=op_log,
    )
    current_manager = _build_component_pack_service(composition, current_authority, artifacts)
    assert new_ids <= set(current_manager.qualified_pack_ids)
