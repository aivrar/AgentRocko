"""Download and verify the pinned managed-content set for SpeechT5.

Model content is intentionally outside the immutable AR base image. This
script writes only beneath the caller-selected AR model root and records exact
upstream revisions for repeatable repair or migration.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pyarrow.parquet as parquet
from huggingface_hub import hf_hub_download, snapshot_download


SPEECHT5_REVISION = "30fcde30f19b87502b8435427b5f5068e401d5f6"
HIFIGAN_REVISION = "bb6f429406e86a9992357a972c0698b22043307d"
# Immutable commit behind the dataset's official refs/convert/parquet branch.
# The normal main branch contains the source dataset script, not this file.
XVECTOR_REVISION = "36e87b347a6a70f0420445b02ec40c55556f9ed7"
XVECTOR_FILE = "default/validation/0000.parquet"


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
    model_root.mkdir(parents=True, exist_ok=True)

    targets = {
        "model": model_root / "speecht5",
        "vocoder": model_root / "speecht5-hifigan",
        "xvectors": model_root / "speecht5-xvectors",
    }
    if not all(_within(path, model_root) for path in targets.values()):
        raise ValueError("managed SpeechT5 target escapes the model root")

    snapshot_download(
        "microsoft/speecht5_tts",
        revision=SPEECHT5_REVISION,
        local_dir=targets["model"],
    )
    snapshot_download(
        "microsoft/speecht5_hifigan",
        revision=HIFIGAN_REVISION,
        local_dir=targets["vocoder"],
    )
    xvector_path = Path(
        hf_hub_download(
            repo_id="Matthijs/cmu-arctic-xvectors",
            repo_type="dataset",
            revision=XVECTOR_REVISION,
            filename=XVECTOR_FILE,
            local_dir=targets["xvectors"],
        )
    )

    required = (
        targets["model"] / "config.json",
        targets["vocoder"] / "config.json",
        xvector_path,
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError(f"managed SpeechT5 content is incomplete: {missing}")
    xvectors = parquet.read_table(
        xvector_path, columns=["xvector"], memory_map=True
    ).column("xvector")
    if len(xvectors) <= 7306 or len(xvectors[7306].as_py()) != 512:
        raise RuntimeError("SpeechT5 xvector fixture has an unexpected shape")

    manifest = {
        "schema_version": "1.0.0",
        "owner": "agent-rocko",
        "content": "speecht5",
        "repositories": {
            "microsoft/speecht5_tts": SPEECHT5_REVISION,
            "microsoft/speecht5_hifigan": HIFIGAN_REVISION,
            "Matthijs/cmu-arctic-xvectors": XVECTOR_REVISION,
        },
        "xvector_file": XVECTOR_FILE,
        "xvector_rows": len(xvectors),
        "xvector_width": len(xvectors[7306].as_py()),
    }
    manifest_path = model_root / "speecht5.managed-content.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
