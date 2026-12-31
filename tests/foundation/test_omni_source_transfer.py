from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from agent_rocko.omni_engine_catalog import load_omni_engine_catalog


ROOT = Path(__file__).resolve().parents[2]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _worker_routes(tree: ast.Module) -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and isinstance(decorator.func.value, ast.Name)
                and decorator.func.value.id == "app"
                and decorator.func.attr in {"get", "post", "put", "patch", "delete"}
                and decorator.args
                and isinstance(decorator.args[0], ast.Constant)
                and isinstance(decorator.args[0].value, str)
            ):
                routes.add((decorator.func.attr.upper(), decorator.args[0].value))
    return routes


def test_omni_transfer_manifest_matches_source_and_schema():
    manifest_path = ROOT / "config/product/omni-source-transfer.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    schema = json.loads(
        (ROOT / "contracts/product/omni-source-transfer.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(manifest)
    for item in manifest["files"]:
        assert _sha256(ROOT / item["path"]) == item["ar_sha256"]
    assert manifest["model_loads_run"] is False
    assert manifest["gpu_used"] is False
    assert manifest["control_plane_probe"] == {
        "authenticated_loopback_health": True,
        "idle_worker_started": True,
        "model_load_attempted": False,
        "port_closed_after_stop": True,
        "process_survived_stop": False,
    }


def test_transferred_worker_preserves_12_engines_and_51_private_routes():
    worker_path = ROOT / "engines/omni/server/omni_worker.py"
    tree = ast.parse(worker_path.read_text(encoding="utf-8-sig"))
    loaders = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_LOADERS" for target in node.targets)
    )
    assert isinstance(loaders.value, ast.Dict)
    engine_ids = {
        key.value
        for key in loaders.value.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }
    manifest = json.loads(
        (ROOT / "config/product/omni-source-transfer.json").read_text(encoding="utf-8")
    )
    assert engine_ids == set(manifest["engine_ids"])
    routes = _worker_routes(tree)
    assert len(routes) == manifest["worker_route_count"] == 52
    assert ("POST", "/infer/ace_simple") in routes
    assert ("POST", "/infer/ace_generate") in routes
    assert ("POST", "/infer/ace_train_lora") in routes
    assert ("POST", "/infer/audio_inpaint") in routes
    assert ("POST", "/infer/tts") in routes


def test_worker_adaptation_is_direct_offline_authenticated_and_nonvoodoo():
    worker = (ROOT / "engines/omni/server/omni_worker.py").read_text(
        encoding="utf-8"
    )
    config = (ROOT / "engines/omni/server/config.py").read_text(encoding="utf-8")
    worker_tree = ast.parse(worker)
    injection = next(
        node
        for node in worker_tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_inject_venv"
    )
    assert "sys.path.insert" not in ast.unparse(injection)
    assert "sys.prefix != sys.base_prefix" in ast.unparse(injection)
    assert 'os.environ.get("OMNI_TRUST_REMOTE_CODE", "0")' in worker
    assert "AR_OMNI_WORKER_TOKEN" in worker
    assert "hmac.compare_digest" in worker
    assert "uvicorn.run(app, host=\"127.0.0.1\"" in worker
    assert "MODEL_OVERRIDE_MAP = {}" in config
    assert "PYTHON_PATH = Path(sys.executable).resolve()" in config
    assert 'os.environ.setdefault("HF_HUB_OFFLINE", "1")' in config


def test_catalog_reports_source_transfer_without_claiming_runtime_readiness():
    catalog = load_omni_engine_catalog()
    transferred = [
        engine for engine in catalog.list() if engine.engine_id != "minimax_music3"
    ]
    assert len(transferred) == 13  # the 11 donor engines plus YuE2 (omni.yue2) and GroovaMusic (omni.groova-music)
    assert {engine.transfer_state for engine in transferred} == {"source_transferred"}
    assert {engine.confidence for engine in transferred} == {"deferred"}
    assert catalog.require("minimax_music3").transfer_state == "verified"
