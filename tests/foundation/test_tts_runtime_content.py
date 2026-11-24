from __future__ import annotations

import ast
import builtins
import copy
import logging
import re
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.optional_components import (
    OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION,
    load_optional_component_catalog,
    optional_component_catalog_fingerprint,
)


SERVER_ROOT = Path("engines/tts_server/server")


def test_missing_whisper_cannot_report_successful_audio_verification() -> None:
    # Execute the actual gateway function without importing its server or models.
    tree = ast.parse((SERVER_ROOT / "tts_api_server.py").read_text(encoding="utf-8"))
    definitions = [node for node in tree.body
                   if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in {
                       "SpeechVerificationUnavailable", "_verify_whisper_via_worker"}]
    checked = []
    imported = []

    def unavailable(name, *args, **kwargs):
        if name == "whisper":
            imported.append(name)
            raise AssertionError("gateway must not import or load Whisper")
        return builtins.__import__(name, *args, **kwargs)

    namespace = {
        "__builtins__": {**vars(builtins), "__import__": unavailable},
        "require_observed_runtime_content": checked.append,
        "registry": SimpleNamespace(get_ready_workers=lambda _: []),
        "logger": logging.getLogger(__name__),
    }
    exec(compile(ast.Module(body=definitions, type_ignores=[]), "tts-verification", "exec"), namespace)
    with pytest.raises(RuntimeError, match="Whisper verification is unavailable") as failure:
        namespace["_verify_whisper_via_worker"]("audio.wav", "expected speech", "en", 90, "base")
    assert checked == ["whisper"]
    assert failure.value.__cause__ is None
    assert imported == []


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_whisper_lazy_weights_honor_worker_placement_and_reuse_cache(monkeypatch, device):
    import sys
    import threading
    import time

    tree = ast.parse((SERVER_ROOT / "tts_worker.py").read_text(encoding="utf-8"))
    # transcribe() delegates model selection to _get_whisper_model(), which the
    # donor audit split out for the per-size load/unload endpoints (F022/F106).
    functions = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef)
                 and node.name in {"_get_whisper_model", "transcribe"}]
    assert len(functions) == 2
    loads, transcriptions, checked = [], [], []

    def transcribe(path, **options):
        transcriptions.append((path, options))
        return {"text": "Agent Rocko is ready", "language": "en"}

    def load(path, **options):
        loads.append((path, options))
        return SimpleNamespace(transcribe=transcribe)

    # Precision conversion is independently exercised by test_speech_precision;
    # this test owns authorization, placement forwarding and cache reuse.
    monkeypatch.setattr("agent_rocko.speech_precision.load_local_whisper",
                        lambda path, device: load(path, device=device))
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(
        load_model=load, available_models=lambda: ["tiny", "base", "small"]))
    namespace = {"_model_name": "whisper", "_device": device, "_model_obj": {}, "_loaded": True,
                 "_resources": None, "_serialized_worker": lambda f: f,
                 "_load_whisper_with_resources": lambda size, loader: loader(),
                 "_whisper_access_times": {}, "_load_lock": threading.RLock(),
                 "require_observed_runtime_content": checked.append,
                 "whisper_model_path": lambda size: Path("managed") / f"{size}.pt",
                 "logger": logging.getLogger(__name__), "time": time,
                 "get_asr_backend": lambda size: None}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "tts-transcribe", "exec"), namespace)
    for path in ("first.wav", "second.wav"):
        result = namespace["transcribe"](path, size="base", language="en")
        assert result == {"text": "Agent Rocko is ready", "language": "en"}
    assert loads == [(str(Path("managed") / "base.pt"), {"device": device})]
    assert [path for path, _ in transcriptions] == ["first.wav", "second.wav"]
    assert checked == ["whisper", "whisper"]


@pytest.fixture()
def content_module(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(SERVER_ROOT.resolve()))
    import model_content

    return model_content


def _qualified_runtime_state(model: str, component_ids: dict[str, str]):
    catalog = copy.deepcopy(load_optional_component_catalog())
    components = {item["id"]: item for item in catalog["components"]}
    groups = {item["id"]: item for item in catalog["shared_dependency_groups"]}
    resolved: list[str] = []
    visited: set[str] = set()

    def visit(component_id: str) -> None:
        if component_id in visited:
            return
        for dependency_id in components[component_id]["depends_on"]:
            visit(dependency_id)
        visited.add(component_id)
        resolved.append(component_id)

    visit(component_ids[model])
    required_groups: list[str] = []
    for component_id in resolved:
        target = components[component_id]["target"]
        target["qualification_status"] = "qualified"
        if target["version"] is None and target["ref"] is None:
            target["version"] = "test-qualified-1"
        for group_id in components[component_id]["shared_dependency_groups"]:
            if group_id not in required_groups:
                required_groups.append(group_id)
    for group_id in required_groups:
        target = groups[group_id]["target"]
        target["qualification_status"] = "qualified"
        if target["version"] is None and target["ref"] is None:
            target["version"] = "test-qualified-1"

    timestamp = "2026-08-31T00:00:00Z"
    state = {
        "schema_version": OPTIONAL_COMPONENT_STATE_SCHEMA_VERSION,
        "product_id": "agent-rocko",
        "revision": 1,
        "updated_at": timestamp,
        "catalog_fingerprint": optional_component_catalog_fingerprint(catalog),
        "components": {},
        "shared_dependency_groups": {},
    }
    for component_id in resolved:
        component = components[component_id]
        target = component["target"]
        state["components"][component_id] = {
            "status": "installed",
            "installed_version": target["version"],
            "installed_ref": target["ref"],
            "shared_dependency_groups": list(
                component["shared_dependency_groups"]
            ),
            "last_operation_id": "test-runtime-content",
            "failure_summary": None,
            "updated_at": timestamp,
        }
    for group_id in required_groups:
        target = groups[group_id]["target"]
        state["shared_dependency_groups"][group_id] = {
            "status": "installed",
            "installed_version": target["version"],
            "installed_ref": target["ref"],
            "shared_dependency_groups": [],
            "last_operation_id": "test-runtime-content",
            "failure_summary": None,
            "updated_at": timestamp,
        }
    return catalog, state


def _write_required_files(root: Path, relative_paths: tuple[str, ...]) -> None:
    for relative in relative_paths:
        path = root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"qualified-test-content")


def test_policy_covers_every_tts_model_and_only_edge_is_network_backed(
    content_module,
) -> None:
    catalog_ids = {
        item["id"] for item in load_optional_component_catalog()["components"]
    }
    from agent_rocko.tts_engine_registry import ENGINE_IDS
    from agent_rocko.asr_choices import WHISPER_CHOICES, recognizer_component_model

    assert set(content_module.MODEL_COMPONENT_IDS) == set(ENGINE_IDS) | {
        recognizer_component_model(size) for size in WHISPER_CHOICES
    }
    assert set(content_module.MODEL_COMPONENT_IDS.values()) <= catalog_ids
    assert content_module.NETWORK_BACKED_MODELS == frozenset({"edge"})
    for model in content_module.MODEL_COMPONENT_IDS:
        files = content_module.required_model_files(model)
        assert (files == ()) is (model == "edge")


def test_optional_state_authorizes_before_regular_file_readiness(
    content_module, tmp_path: Path
) -> None:
    catalog, state = _qualified_runtime_state(
        "chatterbox", content_module.MODEL_COMPONENT_IDS
    )
    required = content_module.required_model_files("chatterbox")
    _write_required_files(tmp_path / "models", required)
    ready = content_module.assess_runtime_content(
        "chatterbox",
        catalog=catalog,
        state=state,
        models_root=tmp_path / "models",
        source_root=tmp_path / "source",
    )
    assert ready["ready"] is True
    assert ready["blockers"] == []

    state["components"]["tts.chatterbox"]["status"] = "disabled"
    blocked = content_module.assess_runtime_content(
        "chatterbox",
        catalog=catalog,
        state=state,
        models_root=tmp_path / "models",
        source_root=tmp_path / "source",
    )
    assert blocked["ready"] is False
    assert "optional target 'tts.chatterbox' is not installed" in blocked["blockers"]


def test_missing_and_empty_model_files_fail_closed(
    content_module, tmp_path: Path
) -> None:
    catalog, state = _qualified_runtime_state(
        "chatterbox", content_module.MODEL_COMPONENT_IDS
    )
    required = content_module.required_model_files("chatterbox")
    _write_required_files(tmp_path / "models", required[:-1])
    missing = content_module.assess_runtime_content(
        "chatterbox",
        catalog=catalog,
        state=state,
        models_root=tmp_path / "models",
        source_root=tmp_path / "source",
    )
    assert missing["ready"] is False
    assert any("required content file is missing" in item for item in missing["blockers"])
    assert str(tmp_path) not in " ".join(missing["blockers"])
    assert re.search(r"[A-Za-z]:[\\/]", " ".join(missing["blockers"])) is None

    empty = tmp_path / "models" / Path(required[-1])
    empty.parent.mkdir(parents=True, exist_ok=True)
    empty.touch()
    incomplete = content_module.assess_runtime_content(
        "chatterbox",
        catalog=catalog,
        state=state,
        models_root=tmp_path / "models",
        source_root=tmp_path / "source",
    )
    assert incomplete["ready"] is False
    assert any("required content file is empty" in item for item in incomplete["blockers"])
    assert str(tmp_path) not in " ".join(incomplete["blockers"])


def test_edge_needs_installed_state_but_no_local_model_or_network_probe(
    content_module, tmp_path: Path
) -> None:
    catalog, state = _qualified_runtime_state(
        "edge", content_module.MODEL_COMPONENT_IDS
    )
    assessment = content_module.assess_runtime_content(
        "edge",
        catalog=catalog,
        state=state,
        models_root=tmp_path / "missing-model-root",
        source_root=tmp_path / "missing-source-root",
    )
    assert assessment["ready"] is True
    assert assessment["required_model_files"] == []
    assert assessment["network_required"] is True
    assert assessment["network_reachability"] == "not_probed"

    state["components"]["tts.edge"]["status"] = "disabled"
    blocked = content_module.assess_runtime_content(
        "edge", catalog=catalog, state=state
    )
    assert blocked["ready"] is False


@pytest.mark.parametrize("model", ["fish", "outetts", "vibevoice"])
def test_wheel_backed_engines_require_managed_weights_and_group_not_old_source(
    content_module, tmp_path: Path, model: str
) -> None:
    catalog, state = _qualified_runtime_state(model, content_module.MODEL_COMPONENT_IDS)
    required = content_module.required_model_files(model)
    _write_required_files(tmp_path / "models", required)
    kwargs = dict(catalog=catalog, state=state, models_root=tmp_path / "models",
                  source_root=tmp_path / "absent-old-source")
    assert content_module.required_source_files(model) == ()
    assert content_module.assess_runtime_content(model, **kwargs)["ready"] is True
    state["shared_dependency_groups"]["python.creative-libraries"]["status"] = "disabled"
    assert content_module.assess_runtime_content(model, **kwargs)["ready"] is False


def test_whisper_uses_size_specific_nonempty_regular_file(
    content_module, tmp_path: Path
) -> None:
    checkpoint = tmp_path / "models" / "whisper" / "large-v3.pt"
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(b"qualified-whisper")
    assert content_module.whisper_model_path(
        "large", models_root=tmp_path / "models"
    ) == checkpoint.resolve()
    with pytest.raises(content_module.TtsRuntimeContentError, match="missing"):
        content_module.whisper_model_path("turbo", models_root=tmp_path / "models")
    with pytest.raises(content_module.TtsRuntimeContentError, match="unsupported"):
        content_module.whisper_model_path("invented", models_root=tmp_path / "models")


def test_kokoro_requires_offline_english_data_before_model_loading(content_module, tmp_path):
    catalog, state = _qualified_runtime_state("kokoro", content_module.MODEL_COMPONENT_IDS)
    required = content_module.required_model_files("kokoro")
    missing = "kokoro-en/tok2vec/model"
    assert missing in required
    _write_required_files(tmp_path, tuple(path for path in required if path != missing))
    kwargs = dict(catalog=catalog, state=state, models_root=tmp_path,
                  source_root=tmp_path / "unused-source")
    assert content_module.assess_runtime_content("kokoro", **kwargs)["ready"] is False
    _write_required_files(tmp_path, (missing,))
    assert content_module.assess_runtime_content("kokoro", **kwargs)["ready"] is True


def test_kokoro_voice_ids_resolve_only_to_owned_local_pt_files(
    content_module, tmp_path: Path
) -> None:
    voice = tmp_path / "models" / "kokoro" / "voices" / "af_heart.pt"
    voice.parent.mkdir(parents=True)
    voice.write_bytes(b"qualified-kokoro-voice")
    assert content_module.kokoro_voice_path(
        "af_heart", models_root=tmp_path / "models"
    ) == voice.resolve()

    for identifier in (
        "",
        ".",
        "..",
        "af_heart.pt",
        "../af_heart",
        r"C:\voices\af_heart",
        r"\\server\voices\af_heart",
        "$VOICE",
        "voice with spaces",
    ):
        with pytest.raises(content_module.TtsRuntimeContentError, match="voice"):
            content_module.kokoro_voice_path(
                identifier, models_root=tmp_path / "models"
            )


@pytest.mark.parametrize("missing", ["f5-vocos/config.yaml", "f5-vocos/pytorch_model.bin"])
def test_f5_requires_both_local_vocoder_files_before_model_loading(
    content_module, tmp_path: Path, missing: str
) -> None:
    catalog, state = _qualified_runtime_state(
        "f5", content_module.MODEL_COMPONENT_IDS
    )
    required = content_module.required_model_files("f5")
    assert missing in required
    _write_required_files(tmp_path / "models", tuple(path for path in required if path != missing))
    kwargs = dict(
        catalog=catalog,
        state=state,
        models_root=tmp_path / "models",
        source_root=tmp_path / "source",
    )
    assessment = content_module.assess_runtime_content("f5", **kwargs)
    assert assessment["ready"] is False
    assert assessment["required_model_files"] == list(required)
    assert any(missing in blocker for blocker in assessment["blockers"])
    _write_required_files(tmp_path / "models", (missing,))
    assert content_module.assess_runtime_content("f5", **kwargs)["ready"] is True


@pytest.mark.parametrize("missing", [
    "parler-tts/tokenizer_config.json", "parler-tts/special_tokens_map.json",
    "parler-tts/generation_config.json", "parler-desc-tokenizer/special_tokens_map.json",
])
def test_parler_rejects_missing_tokenizer_or_generation_metadata(content_module, tmp_path, missing):
    catalog, state = _qualified_runtime_state("parler", content_module.MODEL_COMPONENT_IDS)
    required = content_module.required_model_files("parler")
    assert missing in required
    _write_required_files(tmp_path, tuple(path for path in required if path != missing))
    kwargs = dict(catalog=catalog, state=state, models_root=tmp_path, source_root=tmp_path)
    result = content_module.assess_runtime_content("parler", **kwargs)
    assert not result["ready"] and any(missing in message for message in result["blockers"])
    _write_required_files(tmp_path, (missing,))
    assert content_module.assess_runtime_content("parler", **kwargs)["ready"]


def test_owned_file_guard_rejects_symlink_root_parent_and_leaf(
    content_module, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "models"
    checkpoint = root / "whisper" / "base.pt"
    checkpoint.parent.mkdir(parents=True)
    checkpoint.write_bytes(b"qualified-whisper")
    real_lstat = Path.lstat
    substituted: list[Path] = [root]

    def symlink_lstat(path: Path):
        result = real_lstat(path)
        if path.absolute() == substituted[0].absolute():
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_size=1)
        return result

    monkeypatch.setattr(Path, "lstat", symlink_lstat)
    for target, message in (
        (root, "real directory"),
        (root / "whisper", "real directory"),
        (checkpoint, "regular file"),
    ):
        substituted[0] = target
        with pytest.raises(
            content_module.TtsRuntimeContentError, match=message
        ) as exc_info:
            content_module.whisper_model_path("base", models_root=root)
        error = str(exc_info.value)
        assert str(tmp_path) not in error
        assert re.search(r"[A-Za-z]:[\\/]", error) is None


def test_reachable_hf_and_whisper_loaders_are_explicitly_local() -> None:
    worker_path = SERVER_ROOT / "tts_worker.py"
    gateway_path = SERVER_ROOT / "tts_api_server.py"
    worker_source = worker_path.read_text(encoding="utf-8")
    gateway_source = gateway_path.read_text(encoding="utf-8")
    worker_tree = ast.parse(worker_source)

    pretrained_calls = []
    for node in ast.walk(worker_tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "from_pretrained":
            pretrained_calls.append(node)
    assert len(pretrained_calls) == 19
    for call in pretrained_calls:
        local_only = next(
            (item.value for item in call.keywords if item.arg == "local_files_only"),
            None,
        )
        assert isinstance(local_only, ast.Constant) and local_only.value is True

    combined = worker_source + gateway_source
    assert "download_root=" not in combined
    assert ".from_hf_hub(" not in combined
    assert 'local_path = str(whisper_model_path(size))' in worker_source
    assert 'load_local_whisper(local_path, _device)' in worker_source
    precision_source = Path("src/agent_rocko/speech_precision.py").read_text(encoding="utf-8")
    loads = [node for node in ast.walk(ast.parse(precision_source))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and isinstance(node.func.value, ast.Name) and node.func.value.id == 'whisper'
             and node.func.attr == 'load_model']
    assert len(loads) == 2
    assert all(ast.unparse(call.args[0]) == 'str(checkpoint)' for call in loads)
    assert 'whisper.load_model(' not in gateway_source
    assert 'model_path = str(weights_dir)' in worker_source
    assert 'require_observed_runtime_content("edge")' in worker_source
    assert '_require_runtime_content_http("edge")' in gateway_source
    assert "from kokoro import KModel, KPipeline" in worker_source
    assert 'config=str(owned_model_file("kokoro/config.json"))' in worker_source
    assert 'model=str(owned_model_file("kokoro/kokoro-v1_0.pth"))' in worker_source
    assert "model=kokoro_model" in worker_source
    assert "KPipeline(lang_code=\"a\")" not in worker_source
    assert 'str(kokoro_voice_path(voice))' in worker_source
    assert "will auto-transcribe" not in worker_source
    assert 'validate_f5_reference_text(params.get("reference_text"))' in worker_source


def test_gateway_worker_preflight_and_offline_environment_are_wired() -> None:
    manager_source = (SERVER_ROOT / "worker_manager.py").read_text(encoding="utf-8")
    worker_source = (SERVER_ROOT / "tts_worker.py").read_text(encoding="utf-8")
    gateway_source = (SERVER_ROOT / "tts_api_server.py").read_text(encoding="utf-8")
    config_source = (SERVER_ROOT / "config.py").read_text(encoding="utf-8")

    manager_spawn = manager_source.index("async def spawn_worker")
    manager_guard = manager_source.index(
        "require_observed_runtime_content, model", manager_spawn
    )
    manager_capacity = manager_source.index("_ensure_device_capacity", manager_spawn)
    assert manager_guard < manager_capacity

    worker_load = worker_source.index("def load_model()")
    worker_guard = worker_source.index(
        "require_observed_runtime_content(_model_name)", worker_load
    )
    worker_loaded_shortcut = worker_source.index("if _loaded:", worker_load)
    worker_device = worker_source.index("_resolve_device(_device)", worker_load)
    assert worker_guard < worker_loaded_shortcut < worker_device

    worker_main = worker_source.index("def main()")
    main_guard = worker_source.index(
        "require_observed_runtime_content(_model_name)", worker_main
    )
    main_activation = worker_source.index("_activate_ar_runtime(_model_name)", worker_main)
    main_torch = worker_source.index("import torch", worker_main)
    main_uvicorn = worker_source.index("import uvicorn", worker_main)
    assert main_guard < main_activation < main_torch < main_uvicorn

    worker_infer = worker_source.index("def api_infer")
    infer_guard = worker_source.index(
        "require_observed_runtime_content(_model_name)", worker_infer
    )
    infer_load = worker_source.index("if not _loaded:", worker_infer)
    infer_call = worker_source.index("infer(req.text, req.params)", worker_infer)
    assert infer_guard < infer_load < infer_call

    worker_transcribe = worker_source.index("def api_transcribe")
    transcribe_guard = worker_source.index(
        'require_observed_runtime_content("whisper")', worker_transcribe
    )
    transcribe_cache = worker_source.index("if not _loaded:", worker_transcribe)
    transcribe_call = worker_source.index("result = transcribe(", worker_transcribe)
    assert transcribe_guard < transcribe_cache < transcribe_call

    pipeline_handler = gateway_source.index("async def _handle_pipeline_request")
    gateway_guard = gateway_source.index(
        "_require_runtime_content_http(model)", pipeline_handler
    )
    normalize_ref = gateway_source.index("_normalize_reference_inputs(params)", pipeline_handler)
    create_job = gateway_source.index("job_manager.create_job(", pipeline_handler)
    assert gateway_guard < normalize_ref < create_job

    run_pipeline = gateway_source.index("def _run_pipeline(")
    executor_guard = gateway_source.index(
        "require_observed_runtime_content(model)", run_pipeline
    )
    executor_worker = gateway_source.index(
        "_ensure_pipeline_worker_ready_sync(model, params)", run_pipeline
    )
    assert executor_guard < executor_worker

    infer_via_worker = gateway_source.index("def _infer_via_worker(")
    per_chunk_guard = gateway_source.index(
        "require_observed_runtime_content(model)", infer_via_worker
    )
    # Busy workers are waited for through one reservation helper (donor F003).
    worker_pick = gateway_source.index(
        "_reserve_worker(model, job_id, params, tried_workers)", infer_via_worker
    )
    assert per_chunk_guard < worker_pick
    reserve_worker = gateway_source.index("def _reserve_worker(")
    assert gateway_source.index(
        "registry.atomic_pick_and_mark_busy(", reserve_worker
    ) < gateway_source.index("def _reject_active_job(", reserve_worker)

    recovery = gateway_source.index("async def recover_job(")
    recovery_guard = gateway_source.index(
        "_require_runtime_content_http(model)", recovery
    )
    recovery_mutation = gateway_source.index(
        "job_manager.recover_job(job_dir)", recovery
    )
    assert recovery_guard < recovery_mutation

    for name in (
        "HF_HUB_OFFLINE",
        "TRANSFORMERS_OFFLINE",
        "HF_DATASETS_OFFLINE",
        "HF_HUB_DISABLE_TELEMETRY",
        "DO_NOT_TRACK",
    ):
        assert f'"{name}": "1"' in config_source


def test_private_donor_setup_mutation_endpoints_are_disabled() -> None:
    gateway_source = (SERVER_ROOT / "tts_api_server.py").read_text(encoding="utf-8")
    gateway_tree = ast.parse(gateway_source)
    function_nodes = {
        node.name: node
        for node in gateway_tree.body
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
    }
    for name in ("install_model_endpoint", "remove_model"):
        source = ast.get_source_segment(gateway_source, function_nodes[name]) or ""
        assert "raise HTTPException" in source
        assert "qualified product" in source
        assert "shutil.rmtree" not in source
        assert "kill_worker" not in source

    for name in ("_run_install_background", "_run_install_all_background"):
        node = function_nodes[name]
        assert ast.get_docstring(node)
        assert isinstance(node.body[1], ast.Raise)
        source = ast.get_source_segment(gateway_source, node) or ""
        guard = source.index("raise RuntimeError")
        retained_work = min(
            position
            for token in ("import subprocess", "_run_install_background(m)")
            if (position := source.find(token)) >= 0
        )
        assert guard < retained_work
