"""Download the pinned Diffusers-only MiniMax Music 3 managed content."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from huggingface_hub import snapshot_download


REPOSITORY = "MiniMaxAI/MiniMax-Music3"
REVISION = "bd348f9c49ea3c1b39f33ace3436f8fad435f24e"
VARIANT = "official-diffusers"
ALLOW_PATTERNS = (
    "LICENSE",
    "README.md",
    "config.json",
    "modular_model_index.json",
    "tokenizer/*",
    "language_model/*",
    "rvq_depth_decoder/*",
    "condition_encoder/*",
    "transformer/*",
    "scheduler/*",
    "vocoder/*",
)
REQUIRED_FILES = (
    "LICENSE",
    "config.json",
    "modular_model_index.json",
    "language_model/model.safetensors.index.json",
    "transformer/diffusion_pytorch_model.safetensors.index.json",
    "rvq_depth_decoder/diffusion_pytorch_model.safetensors",
    "vocoder/diffusion_pytorch_model.safetensors",
)


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-root", required=True, type=Path)
    args = parser.parse_args()
    model_root = args.model_root.resolve(strict=False)
    if str(model_root) in ("/", "/var", "/var/lib"):
        raise ValueError("model root must be a bounded AR content directory")
    target = model_root / "minimax_music3" / "models" / VARIANT
    if not _within(target, model_root):
        raise ValueError("managed MiniMax Music 3 target escapes the model root")
    target.mkdir(parents=True, exist_ok=True)

    snapshot_download(
        REPOSITORY,
        revision=REVISION,
        local_dir=target,
        allow_patterns=list(ALLOW_PATTERNS),
    )
    missing = [name for name in REQUIRED_FILES if not (target / name).is_file()]
    if missing:
        raise RuntimeError(f"managed MiniMax Music 3 content is incomplete: {missing}")
    modular_index = json.loads(
        (target / "modular_model_index.json").read_text(encoding="utf-8")
    )
    if modular_index.get("_class_name") != "MiniMaxMusic3ModularPipeline":
        raise RuntimeError("unexpected MiniMax Music 3 modular pipeline identity")
    files = [path for path in target.rglob("*") if path.is_file()]
    content_bytes = sum(path.stat().st_size for path in files)
    if content_bytes < 24 * 1024**3:
        raise RuntimeError("managed MiniMax Music 3 content is unexpectedly small")

    complete = target / ".install_complete"
    temporary = target / ".install_complete.tmp"
    temporary.write_text(f"{REPOSITORY}@{REVISION}\n", encoding="utf-8")
    os.replace(temporary, complete)
    manifest = {
        "schema_version": "1.0.0",
        "owner": "agent-rocko",
        "content": "minimax_music3",
        "variant": VARIANT,
        "repository": REPOSITORY,
        "revision": REVISION,
        "allow_patterns": list(ALLOW_PATTERNS),
        "file_count": len(files),
        "content_bytes": content_bytes,
        "license_file": "LICENSE",
        "license": "MiniMax-Music3 Community License",
        "license_must_be_presented_before_use": True,
        "excluded_duplicate_runtime": "sglang_omni checkpoint layout",
    }
    manifest_path = model_root / "minimax_music3.managed-content.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
