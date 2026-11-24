"""Static Linux VME dependency composition and fail-closed pack gates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from agent_rocko.application_services import load_application_service_catalog
from agent_rocko.component_packs import load_component_pack_locks
from agent_rocko.optional_components import (
    OptionalComponentPlanner,
    load_optional_component_catalog,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph


ROOT = Path(__file__).resolve().parents[2]
LEDGER_PATH = ROOT / "config/product/vme-optional-dependencies.json"
SCHEMA_PATH = ROOT / "contracts/product/vme-optional-dependency-ledger.schema.json"


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dependency(value: dict, dependency_id: str) -> dict:
    return next(item for item in value["dependencies"] if item["id"] == dependency_id)


def test_vme_dependency_ledger_is_strict_linux_only_and_hash_bound():
    value = _json(LEDGER_PATH)
    schema = _json(SCHEMA_PATH)
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(value)

    assert value["platform"] == "linux"
    assert value["windows_build_imported"] is False
    assert value["python"] == {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment": False,
    }
    assert set(value["effects"].values()) == {False}
    assert len({item["id"] for item in value["dependencies"]}) == len(
        value["dependencies"]
    )

    for dependency in value["dependencies"]:
        for evidence in dependency["evidence"]:
            path = (ROOT / evidence["path"]).resolve()
            assert path.is_relative_to(ROOT.resolve())
            assert path.is_file() and not path.is_symlink()
            assert path.stat().st_size == evidence["bytes"]
            assert _sha256(path) == evidence["sha256"]

    assert value["summary"] == {
        "dependency_count": len(value["dependencies"]),
        "qualified_exact_count": sum(
            item["status"] == "qualified_exact" for item in value["dependencies"]
        ),
        "common_base_tool_count": sum(
            item["classification"] == "common_base_tool"
            for item in value["dependencies"]
        ),
        "pending_non_installable_count": sum(
            item["status"] == "pending_non_installable"
            for item in value["dependencies"]
        ),
    }


def test_ffmpeg_suite_is_a_common_base_tool_not_a_duplicate_optional_pack():
    value = _json(LEDGER_PATH)
    entry = _dependency(value, "vme.host.ffmpeg-suite")
    catalog = load_optional_component_catalog()

    assert entry["classification"] == "common_base_tool"
    assert entry["runtime_scope"] == "base_image"
    assert entry["optional_component_id"] is None
    assert entry["catalog_dependency_group_id"] == "system.media-core"
    assert entry["status"] == "qualified_exact"
    assert entry["production_plan_ready"] is True
    assert entry["optional_pack_installable"] is False
    assert entry["blockers"] == []
    assert not any("ffmpeg" in item["id"] for item in catalog["components"])

    setup = (ROOT / "packaging/linux/setup.sh").read_text(encoding="utf-8")
    render = (ROOT / "src/agent_rocko/vme_render_runtime.py").read_text(
        encoding="utf-8"
    )
    assert "  ffmpeg\n" in setup
    assert 'AR_FFMPEG_PACKAGE_VERSION="7:6.1.1-3ubuntu5"' in setup
    assert (
        'AR_FFMPEG_SHA256="ed16af623947494a72e284b6eb8ff225f2da22b38b5d5069c2fd4b4ba3384e41"'
        in setup
    )
    assert (
        'AR_FFPROBE_SHA256="272f6ebc634a63d9c8b4ca68e964119d980f25154e5aa2c35e5487da48e9a58f"'
        in setup
    )
    runtime_lock = _json(ROOT / "config/product/vme-ffmpeg-runtime-lock.json")
    assert runtime_lock["package"] == {
        "name": "ffmpeg",
        "version": "7:6.1.1-3ubuntu5",
    }
    for executable in runtime_lock["executables"]:
        assert len(executable["sha256"]) == 64
        assert executable["size_bytes"] > 0
    assert 'ffmpeg_executable: str = "ffmpeg"' in render
    assert 'ffprobe_executable: str = "ffprobe"' in render
    assert "_binary_evidence" in render


def test_numpy_audio_reuses_the_exact_qualified_shared_media_graph():
    value = _json(LEDGER_PATH)
    entry = _dependency(value, "vme.audio.numpy-scipy")
    plan = SharedPythonGraph().plan(["python.media-core"])

    assert entry["classification"] == "shared_python_group"
    assert entry["status"] == "qualified_exact"
    assert entry["production_plan_ready"] is True
    assert entry["optional_pack_installable"] is False
    assert entry["blockers"] == []
    assert plan["execution_ready"] is True
    assert plan["requirements"] == sorted(entry["required_items"])
    assert plan["executes_commands"] is False
    assert plan["downloads_dependencies"] is False
    assert plan["live_runtime_mutation"] is False


def test_midi_fluidsynth_and_soundfont_have_exact_qualified_install_paths():
    value = _json(LEDGER_PATH)
    catalog = load_optional_component_catalog()
    components = {item["id"]: item for item in catalog["components"]}
    groups = {item["id"]: item for item in catalog["shared_dependency_groups"]}

    midi = _dependency(value, "vme.audio.midi-python")
    native = _dependency(value, "vme.audio.fluidsynth-native")
    soundfont = _dependency(value, "vme.audio.default-soundfont")
    assert midi["status"] == "qualified_exact"
    assert midi["production_plan_ready"] is True
    assert midi["optional_pack_installable"] is False
    assert midi["blockers"] == []
    assert native["status"] == "qualified_exact"
    assert native["production_plan_ready"] is True
    assert native["optional_pack_installable"] is True
    assert native["blockers"] == []

    assert soundfont["status"] == "qualified_exact"
    assert soundfont["production_plan_ready"] is True
    assert soundfont["optional_pack_installable"] is True
    assert soundfont["blockers"] == []

    assert groups["python.vme-midi"]["target"]["qualification_status"] == "qualified"
    midi_python = SharedPythonGraph().plan(["python.vme-midi"])
    assert midi_python["execution_ready"] is True
    assert midi_python["requirements"] == ["mido==1.3.3", "pyfluidsynth==1.3.4"]
    assert midi_python["blockers"] == []

    assert components["vme.audio.fluidsynth"]["target"]["qualification_status"] == (
        "qualified"
    )
    assert components["vme.audio.fluidsynth"]["depends_on"] == ["vme.audio.soundfont"]
    assert components["vme.audio.soundfont"]["compatibility"]["environment"] == (
        "managed_content"
    )
    assert components["vme.audio.soundfont"]["target"]["qualification_status"] == (
        "qualified"
    )
    pack_path = ROOT / "config/product/component-packs/vme.audio.soundfont.json"
    assert pack_path.is_file()
    pack = load_component_pack_locks()["vme.audio.soundfont"]
    assert pack["activation"] == "managed_content_view"
    assert pack["python"] == {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment": False,
    }
    assert pack["gpu_execution_required"] is False
    assert {item["role"] for item in pack["files"]} == {
        "content",
        "license",
        "sbom",
    }
    assert pack["files"][0]["sha256"] == (
        "2aacd036d7058d40a371846ef2f5dc5f130d648ab3837fe2626591ba49a71254"
    )
    sbom = next(item for item in pack["files"] if item["role"] == "sbom")
    bundled_path = ROOT / sbom["source_uri"].removeprefix("ar-bundled://product/")
    assert bundled_path.is_file()
    assert bundled_path.stat().st_size == sbom["size_bytes"]
    assert _sha256(bundled_path) == sbom["sha256"]
    assert components["vme.audio.soundfont"]["target"]["source"] == (
        "config/product/component-packs/vme.audio.soundfont.json"
    )
    assert components["vme.audio.fluidsynth"]["target"]["source"] == (
        "config/product/component-locks/vme.audio.fluidsynth-linux-x86_64.json"
    )
    assert (
        ROOT / "config/product/component-locks/vme.audio.fluidsynth-linux-x86_64.json"
    ).exists()

    plan = OptionalComponentPlanner().plan(
        ["vme.audio.fluidsynth"], expensive_work_confirmed=True
    )
    assert plan["blocked"] is False
    assert plan["execution_ready"] is True
    assert plan["executes_commands"] is False
    assert {item["id"] for item in plan["components"]} == {
        "vme.audio.soundfont",
        "vme.audio.fluidsynth",
    }
    assert {item["id"] for item in plan["shared_dependency_groups"]} == {
        "python.media-core",
        "python.vme-midi",
    }


def test_vme_transcription_reuses_tts_whisper_and_adds_no_duplicate_graph():
    value = _json(LEDGER_PATH)
    entry = _dependency(value, "vme.transcription.shared-tts")
    catalog = load_optional_component_catalog()
    components = {item["id"]: item for item in catalog["components"]}

    assert entry["classification"] == "reused_product_capability"
    assert entry["status"] == "qualified_exact"
    assert entry["production_plan_ready"] is True
    assert entry["optional_pack_installable"] is True
    assert entry["blockers"] == []
    assert entry["optional_component_id"] is None
    assert entry["shared_python_group_id"] == "python.speech-transcription"
    transcription_plan = SharedPythonGraph().plan(["python.speech-transcription"])
    assert transcription_plan["execution_ready"] is True
    assert {
        "more-itertools==11.1.0",
        "numba==0.65.0",
        "openai-whisper==20250625",
        "regex==2026.7.19",
        "tiktoken==0.14.0",
    } <= set(entry["required_items"])
    assert transcription_plan["requirements"] == sorted(
        item
        for item in entry["required_items"]
        if "==" in item and not item.startswith("Optional component:")
    )
    assert "vme.transcription" not in components
    assert components["tts.whisper"]["target"]["qualification_status"] == (
        "qualified"
    )
    whisper_pack = load_component_pack_locks()["tts.whisper"]
    assert whisper_pack["activation"] == "managed_content_view"
    assert whisper_pack["gpu_execution_required"] is False
    definition = next(
        item
        for item in load_application_service_catalog()
        if item.capability_id == "vme.transcription"
    )
    assert definition.required_scopes == ("tts:invoke", "vme:timeline")
    assert definition.execution_boundaries == ("in_process", "private_worker")
    assert definition.emits_events is True

    plan = OptionalComponentPlanner().plan(
        ["tts.whisper"], expensive_work_confirmed=True
    )
    assert plan["blocked"] is False
    assert plan["execution_ready"] is True
    assert plan["executes_commands"] is False
    assert {item["id"] for item in plan["components"]} == {
        "tts.core",
        "tts.whisper",
    }
    assert {item["id"] for item in plan["shared_dependency_groups"]} == {
        "system.media-core",
        "python.media-core",
        "python.service-core",
        "python.accelerated-inference",
        "python.speech-transcription",
    }
