"""Closed AR launch bridge for the pinned Tabby/ExLlamaV3 component.

Runs under the component's owned interpreter and AR's process containment.
No installer, downloaded Python, plugins or arbitrary configuration is loaded.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import runpy
import sys


def configuration(args, *, total_vram_bytes):
    model = Path(args.model).resolve(strict=True)
    if not model.is_dir():
        raise ValueError("ExL3 model must be a verified snapshot directory")
    reserve = max(args.gpu_reserve_mib,
                  (total_vram_bytes + 1024**2 - 1) // 1024**2 - args.vram_budget_mib)
    if reserve * 1024**2 >= total_vram_bytes:
        raise ValueError("ExL3 reservation leaves no GPU memory for the model")
    if args.context <= 0 or args.capacity <= 0:
        raise ValueError("ExL3 context and capacity must be positive integers")
    cache_size = args.context * args.capacity
    if cache_size % 256 != 0:
        raise ValueError("ExL3 cache_size (context * capacity) must be a multiple of 256")
    return {
        "network": {"host": "127.0.0.1", "port": args.port, "disable_auth": True,
                    "allowed_origins": [], "disable_fetch_requests": True},
        "model": {"model_dir": str(model.parent), "model_name": model.name,
                  "backend": "exllamav3", "max_seq_len": args.context,
                  "cache_size": cache_size, "cache_mode": "Q8",
                  "max_batch_size": args.capacity, "chunk_size": args.chunk_size,
                  "autosplit_reserve": [reserve], "vision": False, "tool_format": "auto",
                  "reasoning": True, "warmup": False, "inline_model_loading": False,
                  "use_dummy_models": True, "dummy_model_names": [args.model_id]},
        "logging": {"log_prompt": False, "log_requests": False,
                    "log_generation_params": False, "log_live_status": False},
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--host", choices=["127.0.0.1"], required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--context", type=int, required=True)
    parser.add_argument("--capacity", type=int, required=True)
    parser.add_argument("--cache-dtype", choices=["Q8"], required=True)
    parser.add_argument("--chunk-size", type=int, required=True)
    parser.add_argument("--gpu-reserve-mib", type=int, required=True)
    parser.add_argument("--vram-budget-mib", type=int, required=True)
    parser.add_argument("--state", required=True)
    args = parser.parse_args()
    import torch
    if torch.cuda.device_count() != 1:
        raise ValueError("ExL3 component requires exactly one selected GPU")
    config = configuration(args, total_vram_bytes=torch.cuda.get_device_properties(0).total_memory)
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    # One state directory per owned instance; never a shared user config.
    config_path = state / "tabby-config.json"
    temporary = state / "tabby-config.tmp"
    temporary.write_text(json.dumps(config), encoding="utf-8")
    os.replace(temporary, config_path)
    source = Path(__file__).resolve().parent / "tabby"
    templates = state / "templates"
    if templates.is_symlink():
        if templates.resolve() != (source / "templates").resolve():
            templates.unlink()
    elif templates.exists():
        raise ValueError("ExL3 owned template path is occupied")
    if not templates.exists():
        templates.symlink_to(os.path.relpath(source / "templates", state), target_is_directory=True)
    sys.path.insert(0, str(source))
    os.chdir(state.resolve())
    sys.argv = [str(source / "main.py"), "--config", str(config_path.resolve())]
    runpy.run_path(str(source / "main.py"), run_name="__main__")


if __name__ == "__main__":
    main()
