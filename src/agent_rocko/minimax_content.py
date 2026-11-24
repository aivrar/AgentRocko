"""MiniMax installation readiness, shared by host and native worker.

Pack publication is the managed install marker. These inexpensive shape/size
checks do not replace the installer's content verification.
"""
from pathlib import Path

from .bounded_json import read_bounded_json


REQUIRED_MINIMAX_FILES = (
    "modular_model_index.json",
    "language_model/model.safetensors.index.json",
    "transformer/diffusion_pytorch_model.safetensors.index.json",
    "rvq_depth_decoder/diffusion_pytorch_model.safetensors",
    "vocoder/diffusion_pytorch_model.safetensors",
)


def minimax_content_ready(path: Path) -> bool:
    try:
        if not all((path / name).is_file() for name in REQUIRED_MINIMAX_FILES):
            return False
        if (path / ".install_complete").is_file():
            return True
        view = path.parent.parent
        if path != view / "models" / "official-diffusers" or view.name != "omni.minimax-music3":
            return False
        manifest = read_bounded_json(view / "pack-manifest.json", max_bytes=524_288)
        if not isinstance(manifest, dict) or manifest.get("entry_id") != "omni.minimax-music3":
            return False
        files = manifest.get("files")
        if not isinstance(files, list) or len(files) > 512 or not all(isinstance(row, dict) for row in files):
            return False
        for name in REQUIRED_MINIMAX_FILES:
            matches = [row for row in files if row.get("relative_path") == "models/official-diffusers/" + name]
            if len(matches) != 1 or type(matches[0].get("size_bytes")) is not int:
                return False
            if (path / name).stat().st_size != matches[0]["size_bytes"]:
                return False
        return True
    except (OSError, ValueError):
        return False
