"""Bundled Comfy source and its real upstream persistent-path configuration."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
import pytest

from .test_comfy_private_supervisor import _supervisor


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "engines/comfy/upstream"


def test_bundled_comfy_tree_preserves_exact_upstream_files_and_empty_initializers():
    manifest = json.loads((ROOT / "config/product/comfy-source-transfer.json").read_bytes())
    assert manifest["source_modified"] is False
    assert manifest["bundled_root"] == SOURCE.relative_to(ROOT).as_posix()
    expected = {row["path"]: row for row in manifest["files"]}
    sbom = json.loads((ROOT / "config/product/comfy-source-sbom.cdx.json").read_bytes())
    assert sbom["bomFormat"] == "CycloneDX"
    component = sbom["metadata"]["component"]
    assert component["bom-ref"] == "ComfyUI@" + manifest["source_commit"]
    assert component["licenses"] == [{"license": {"id": manifest["license"]}}]
    source_files = sbom["components"]
    assert len(source_files) == len(expected)
    assert {row["name"]: row["hashes"] for row in source_files} == {
        path: [{"alg": "SHA-256", "content": row["sha256"]}] for path, row in expected.items()
    }
    assert sbom["dependencies"] == [{"ref": component["bom-ref"], "dependsOn": [row["bom-ref"] for row in source_files]}]
    provenance = {row["name"]: row["value"] for row in component["properties"]}
    assert provenance["agent-rocko:source-manifest-sha256"] == hashlib.sha256((ROOT / "config/product/comfy-source-transfer.json").read_bytes()).hexdigest()
    observed = {path.relative_to(SOURCE).as_posix() for path in SOURCE.rglob("*") if path.is_file()}
    assert observed == set(expected)
    assert "GNU GENERAL PUBLIC LICENSE" in (SOURCE / "LICENSE").read_text()
    assert any(row["bytes"] == 0 and row["path"].endswith("__init__.py") for row in expected.values())
    for relative, row in expected.items():
        path = SOURCE / relative
        assert not path.is_symlink()
        content = path.read_bytes()
        assert len(content) == row["bytes"]
        assert hashlib.sha256(content).hexdigest() == row["sha256"]


@pytest.mark.parametrize("bundled", [False, True])
def test_upstream_resolves_persistent_models_and_retains_bundled_custom_nodes(tmp_path, monkeypatch, bundled):
    monkeypatch.setenv("AR_SOURCE_ROOT", str(ROOT))
    supervisor, _containment, _lifecycle = _supervisor(tmp_path)
    if bundled:
        supervisor.source_root = SOURCE
    supervisor._prepare_roots()
    (supervisor.source_root / "custom_nodes").mkdir(exist_ok=True)
    before = {path.relative_to(supervisor.source_root): path.read_bytes()
              for path in supervisor.source_root.rglob("*") if path.is_file()}
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
sys.argv = sys.argv[2:]
import comfy.options
comfy.options.enable_args_parsing()
from comfy.cli_args import args
import folder_paths
from utils.extra_config import load_extra_path_config
for paths in args.extra_model_paths_config:
    for path in paths:
        load_extra_path_config(path)
print(json.dumps({'models': folder_paths.models_dir,
                  'custom_nodes': folder_paths.get_folder_paths('custom_nodes'),
                  'user': args.user_directory,
                  'database': args.database_url,
                  'input': args.input_directory, 'output': args.output_directory}))
"""
    command = supervisor._command()
    assert "--offline" in command
    upstream_args = [arg for arg in command[1:] if arg != "--offline"]
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(SOURCE), *upstream_args],
        env=supervisor._environment(), capture_output=True, text=True, timeout=15, check=True,
    )
    paths = json.loads(result.stdout)
    assert Path(paths["models"]) == supervisor.data_root.parent / "models"
    assert supervisor.source_root / "custom_nodes" in map(Path, paths["custom_nodes"])
    assert (str(ROOT / "engines/comfy/preserved") in paths["custom_nodes"]) == bundled
    assert supervisor._environment()["PYTHONDONTWRITEBYTECODE"] == "1"
    assert all(Path(path).is_dir() for path in paths["custom_nodes"])
    assert Path(paths["user"]) == supervisor.data_root / "user"
    assert paths["database"] == f"sqlite:///{supervisor.database_path.as_posix()}"
    assert supervisor.database_path.parent == supervisor.user_root
    assert Path(paths["input"]) == supervisor.input_root
    assert Path(paths["output"]) == supervisor.output_root
    assert supervisor.user_root.is_dir()
    assert before == {path.relative_to(supervisor.source_root): path.read_bytes()
                      for path in supervisor.source_root.rglob("*") if path.is_file()}
