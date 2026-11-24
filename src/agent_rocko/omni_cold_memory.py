"""Metadata-only cold RAM estimate for standalone transformer model content.

Check fresh cold-load headroom for checkpoint pages, selected-dtype tensors
and workspace. This estimate is not a reservation or a hard RAM/peak limit.
No tensor deserialization, remote code, hashing of weights, or cache eviction.
"""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path

from .bounded_json import read_bounded_json
from .log_failure_note import note_failure

_MIB = 1024**2



def qwen_gptq_publication_qualified(*, path: Path, state_root: Path,
                                    source_root: Path, worker_script=None,
                                    lora_asset=None) -> bool:
    """C886/C888 qualification, from installer-owned metadata, without weight IO.

    A different publication, loader or adapter keeps full staging until qualified.
    This is not a revalidation of checkpoint bytes or a physical-memory limit.
    """
    if worker_script is not None or lora_asset is not None:
        return False
    view = state_root / "component-pack-views" / "components" / "omni.qwen-omni-7b"
    expected = view / "qwen-omni-7b-gptq-int4"
    worker = source_root / "engines" / "omni" / "server" / "omni_worker.py"
    manifest_path = view / "pack-manifest.json"
    try:
        if (path != expected or path.resolve(strict=True) != expected.absolute()
                or worker.resolve(strict=True) != worker.absolute()
                or manifest_path.is_symlink()):
            return False
        with worker.open("rb") as stream:
            worker_bytes = stream.read(_MIB + 1)
        if (len(worker_bytes) > _MIB or hashlib.sha256(worker_bytes).hexdigest()
                != "96d0096aec78b7e6a03d46f6df693825d85b66dccbcba39c6f6364c5599c2bb4"):
            return False
        manifest = read_bounded_json(manifest_path, max_bytes=_MIB)
        if (not isinstance(manifest, dict) or manifest.get("schema_version") not in (1, 2)
                or (manifest.get("schema_version") == 2 and manifest.get("cas") != "pack")
                or manifest.get("entry_id") != "omni.qwen-omni-7b"
                or manifest.get("lock_sha256") != "b55ba4e15901c006c565eb82bdece418197ac5285629b58959f2cf76fd94bff8"
                or manifest.get("qualification_evidence_sha256") != "64009eaa0eb65f4ef50f7c9d609484fa37772037441ae5eb8f732f308d026396"):
            return False
        files = manifest.get("files")
        if not isinstance(files, list) or len(files) != 21:
            return False
        rows = sorted((row["relative_path"], row["sha256"], row["size_bytes"]) for row in files)
        digest = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
        return digest == "1429c88567d84970cff57e2c304f491b84ee4a5f4d5ff43080e172a72be8b2a8"
    except (OSError, ValueError, TypeError, KeyError) as error:
        if not isinstance(error, FileNotFoundError):  # The optional model is not there: the ordinary answer.
            note_failure("omni.gptq_qualification_unreadable",
                         "The Qwen GPTQ model's publication metadata could not be read or checked, so it is planned "
                         "with full host staging.",
                         component="omni_cold_memory", error=error, code="omni.gptq_metadata_unreadable")
        return False


def standalone_cold_memory_estimate(path: Path, *, precision: str, device: str,
                                    minimum_cpu_memory_mb: int, direct_gpu: bool = False,
                                    qwen_gptq_eager: bool = False) -> dict:
    if precision not in {"auto", "fp32", "fp16", "bf16"}:
        raise ValueError("Standalone cold-load precision is unsupported")
    if type(minimum_cpu_memory_mb) is not int or not 1 <= minimum_cpu_memory_mb <= 1048576:
        raise ValueError("Standalone CPU memory budget is invalid")
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Standalone model content must be a real directory")
    root = path.resolve(strict=True)
    entries = 0
    inventory = {}
    def failed_walk(error):
        raise ValueError("Standalone model inventory cannot be read") from error
    for current, dirs, names in os.walk(root, followlinks=False, onerror=failed_walk):
        entries += len(dirs) + len(names)
        if entries > 512 or any((Path(current) / name).is_symlink() for name in dirs + names):
            raise ValueError("Standalone model inventory is linked or exceeds its bound")
        for name in names:
            file = Path(current) / name
            if not file.is_file():
                raise ValueError("Standalone model inventory contains a non-file")
            inventory[file.relative_to(root).as_posix()] = file
    config = read_bounded_json(root / "config.json", max_bytes=2 * _MIB)
    if not isinstance(config, dict):
        raise ValueError("Standalone model config is invalid")
    if type(direct_gpu) is not bool or (direct_gpu and not device.startswith("cuda:")):
        raise ValueError("Direct GPU cold planning requires a CUDA target")
    # Config dtype is a declaration, not an inventory of actual stored tensors.
    # Without tensor headers, use at least one byte per stored element and do
    # not claim a smaller conversion footprint from that declaration.
    source_width = 1
    target_width = 4 if precision == "fp32" or (precision == "auto" and device == "cpu") else 2
    if type(qwen_gptq_eager) is not bool:
        raise ValueError("Qualified GPTQ planning selector must be boolean")
    quantization = config.get("quantization_config")
    qualified_gptq = (qwen_gptq_eager and precision == "fp16"
        and config.get("model_type") == "qwen2_5_omni" and isinstance(quantization, dict)
        and all(quantization.get(key) == value for key, value in {
            "quant_method": "gptq", "bits": 4, "group_size": 128,
            "desc_act": True, "sym": True, "checkpoint_format": "gptq"}.items()))
    if qualified_gptq:
        # C886 measured this exact eager-Torch/Thinker-only direct CUDA loader.
        # Unknown dependency updates retain the full host-staging estimate.
        try:
            qualified_gptq = all(importlib.metadata.version(name) == version for name, version in {
                "gptqmodel": "4.2.5+agentrocko.1", "optimum": "2.0.0+agentrocko.1",
                "torch": "2.13.0", "transformers": "5.15.1", "accelerate": "1.14.0"}.items())
        except importlib.metadata.PackageNotFoundError:
            qualified_gptq = False
    direct_gpu = (direct_gpu and (not quantization or qualified_gptq) and not config.get("auto_map")
                  and config.get("model_type") in {"llama", "qwen2_5_omni", "qwen3_omni_moe"})
    # Match the pinned Transformers local checkpoint resolver, not every file
    # with a weight extension. Auxiliary adapters or nested weights are ignored.
    explicit = config.get("transformers_weights")
    candidates = ("model.safetensors", "model.safetensors.index.json",
                  "pytorch_model.bin", "pytorch_model.bin.index.json")
    if explicit is not None:
        if (not isinstance(explicit, str) or not 1 <= len(explicit) <= 255
                or any(c in explicit for c in ("/", "\\", ":"))
                or any(ord(c) < 32 for c in explicit)
                or not (explicit.endswith((".safetensors", ".safetensors.index.json"))
                        or explicit == "adapter_model.bin")):
            raise ValueError("Standalone explicit checkpoint must be a supported root filename")
        candidates = (explicit,)
    selected = next((name for name in candidates if name in inventory), None)
    if selected is None:
        raise ValueError("Standalone model needs its loader checkpoint or complete weight index")
    mapping = None
    if selected.endswith(".index.json"):
        index = read_bounded_json(inventory[selected], max_bytes=2 * _MIB)
        mapping = index.get("weight_map") if isinstance(index, dict) else None
        if not isinstance(mapping, dict) or not 1 <= len(mapping) <= 65536:
            raise ValueError("Standalone model weight index is invalid")
        suffix = ".safetensors" if selected.endswith(".safetensors.index.json") else ".bin"
        expected = set()
        for key, value in mapping.items():
            if (not isinstance(key, str) or not key
                    or not isinstance(value, str) or not value.endswith(suffix) or len(value) > 255
                    or any(c in value for c in ("/", "\\", ":"))
                    or any(ord(c) < 32 for c in value)):
                raise ValueError("Standalone model shard reference is invalid")
            expected.add(value)
        if not 1 <= len(expected) <= 64 or not expected.issubset(inventory):
            raise ValueError("Standalone model shard inventory is incomplete or exceeds its bound")
        weights = {name: inventory[name] for name in expected}
    else:
        weights = {selected: inventory[selected]}
    if quantization and not selected.endswith((".safetensors", ".safetensors.index.json")):
        direct_gpu = False
    rows = []
    for name, file in sorted(weights.items()):
        info = file.stat()
        if not 1 <= info.st_size <= 1024**4:
            raise ValueError("Standalone weight size is outside the planning bound")
        rows.append({"name": name, "bytes": info.st_size, "mtime_ns": info.st_mtime_ns,
                     "inode": info.st_ino})
    source_bytes = sum(row["bytes"] for row in rows)
    if source_bytes > 1024**4:
        raise ValueError("Standalone model inventory exceeds the planning bound")
    tensor_bytes = (source_bytes * target_width + source_width - 1) // source_width
    runtime_bytes = 2048 * _MIB
    workspace_bytes = (tensor_bytes * 15 + 99) // 100 + runtime_bytes
    # For the verified built-in single-GPU route, tensor.to(device, dtype)
    # places converted tensors directly on CUDA. Keep every checkpoint page,
    # the explicit CPU floor and conversion workspace; do not book a second
    # complete converted model on CPU. CPU/offload/unknown paths retain it.
    host_tensor_bytes = 0 if direct_gpu else tensor_bytes
    host_bytes = source_bytes + max(minimum_cpu_memory_mb * _MIB,
                                   host_tensor_bytes + workspace_bytes)
    cpu_memory_mb = (host_bytes + _MIB - 1) // _MIB
    if cpu_memory_mb > 1048576:
        raise ValueError("Standalone cold memory estimate exceeds its planning bound")
    identity = hashlib.sha256(json.dumps({"config": config, "checkpoint": selected, "weight_map": mapping, "weights": rows},
        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"cpu_memory_mb": cpu_memory_mb, "checkpoint_bytes": source_bytes,
            "selected_dtype_bytes_estimate": tensor_bytes, "weight_files": len(rows),
            "inventory_sha256": identity, "precision": precision,
            "direct_gpu": bool(direct_gpu), "host_tensor_bytes_estimate": host_tensor_bytes,
            "workspace_bytes_estimate": workspace_bytes,
            "method": "checkpoint_pages_plus_placement_workspace_and_runtime"}
