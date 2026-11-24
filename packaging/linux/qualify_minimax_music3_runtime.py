"""Qualify stable MiniMax Music 3 runtime APIs on AR's shared Python."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import accelerate
import diffusers
import torch
import transformers
from diffusers import (
    ComponentsManager,
    FlowMatchEulerDiscreteScheduler,
    MiniMaxMusic3ConditionEncoder,
    MiniMaxMusic3RVQDepthDecoder,
    MiniMaxMusic3Transformer1DModel,
    MiniMaxMusic3Vocoder,
    ModularPipeline,
)
from transformers import AutoTokenizer, Qwen3ForCausalLM


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    if sys.prefix != sys.base_prefix:
        raise RuntimeError("MiniMax Music 3 runtime qualification refuses a venv")
    if diffusers.__version__ != "0.40.0":
        raise RuntimeError(f"unexpected Diffusers version: {diffusers.__version__}")
    if not torch.cuda.is_available():
        raise RuntimeError("MiniMax Music 3 requires CUDA")

    manager = ComponentsManager()
    manager.enable_auto_cpu_offload(device="cuda:0")
    required_types = {
        "ComponentsManager": ComponentsManager,
        "ModularPipeline": ModularPipeline,
        "FlowMatchEulerDiscreteScheduler": FlowMatchEulerDiscreteScheduler,
        "MiniMaxMusic3ConditionEncoder": MiniMaxMusic3ConditionEncoder,
        "MiniMaxMusic3RVQDepthDecoder": MiniMaxMusic3RVQDepthDecoder,
        "MiniMaxMusic3Transformer1DModel": MiniMaxMusic3Transformer1DModel,
        "MiniMaxMusic3Vocoder": MiniMaxMusic3Vocoder,
        "AutoTokenizer": AutoTokenizer,
        "Qwen3ForCausalLM": Qwen3ForCausalLM,
    }
    if not all(isinstance(value, type) for value in required_types.values()):
        raise RuntimeError("a required MiniMax Music 3 runtime API is not a type")

    evidence = {
        "schema_version": "1.0.0",
        "qualification": "minimax-music3-stable-shared-runtime",
        "status": "passed",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "venv": False,
        "torch": torch.__version__,
        "torch_cuda_build": torch.version.cuda,
        "transformers": transformers.__version__,
        "accelerate": accelerate.__version__,
        "diffusers": diffusers.__version__,
        "required_runtime_types": sorted(required_types),
        "stable_replacement_for_donor_override": True,
        "model_weights_loaded": False,
        "model_execution_qualified": False,
        "remaining_gate": (
            "import pinned managed content, then load, generate a bounded WAV, "
            "unload, and prove exact worker cleanup"
        ),
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
