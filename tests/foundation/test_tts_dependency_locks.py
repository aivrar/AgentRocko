"""Static TTS dependency-lock inventory, shared graph, and ledger truth."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.component_packs import load_component_pack_locks
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.shared_dependency_graph import SharedPythonGraph
from agent_rocko.tts_dependency_locks import (
    TtsDependencyLockError,
    load_tts_engine_lock_status,
    plan_tts_dependency_locks,
    validate_tts_engine_lock_status,
)
from agent_rocko.tts_static_planning import TTS_STATIC_MODELS
from agent_rocko.tts_engine_registry import ENGINE_IDS, asr_backend_ids


ROOT = Path(__file__).resolve().parents[2]
STATUS_PATH = ROOT / "config/product/tts-engine-lock-status.json"
SCHEMA_PATH = ROOT / "contracts/product/tts-engine-lock-status.schema.json"
FOUNDATION_LOCK = ROOT / "packaging/linux/requirements/qualified-foundation-cp314.lock"


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _requirements(path: Path) -> set[str]:
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def test_status_is_schema_valid_complete_and_qualifies_accepted_speech_engines():
    value = _json(STATUS_PATH)
    schema = _json(SCHEMA_PATH)
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(value)

    status = load_tts_engine_lock_status()
    synthesis = {row["engine_id"] for row in status["entries"] if row["role"] == "synthesis_engine"}
    auxiliary = {
        row["engine_id"]
        for row in status["entries"]
        if row["role"] == "auxiliary_transcription"
    }
    assert synthesis == set(TTS_STATIC_MODELS)
    assert auxiliary == {"whisper", *asr_backend_ids()}
    assert len(status["entries"]) == len(ENGINE_IDS)
    installable = {row["engine_id"] for row in status["entries"] if row["installable"]}
    # Every engine is installable except VITS, whose donor runtime was never qualified.
    assert installable == set(ENGINE_IDS) - {"vits"}
    assert all(
        row["component_pack_lock"] is None
        and "component_pack_lock_missing" in row["blockers"]
        for row in status["entries"]
        if not row["installable"]
    )
    whisper = next(row for row in status["entries"] if row["engine_id"] == "whisper")
    assert whisper["component_pack_lock"] == (
        "config/product/component-packs/tts.whisper.json"
    )
    assert whisper["blockers"] == []
    actual_tts_packs = set(load_component_pack_locks()) & {
        row["optional_component_id"] for row in status["entries"]
    }
    # Every local engine has an exact pack; Edge is a network service and VITS is blocked.
    assert actual_tts_packs == {f"tts.{engine}" for engine in ENGINE_IDS} - {"tts.edge", "tts.vits"}
    # SpeechT5 qualified native managed installation and weighted synthesis on449.
    speecht5 = next(row for row in status["entries"] if row["engine_id"] == "speecht5")
    assert speecht5["installable"] is True
    assert speecht5["component_pack_lock"] == "config/product/component-packs/tts.speecht5.json"
    assert not speecht5["blockers"]


def test_full_commit_refs_preserve_donor_or_qualified_native_asset_identity():
    status = load_tts_engine_lock_status()
    installer = (
        ROOT / status["policy"]["retained_installer"]
    ).read_text(encoding="utf-8")
    refs = {
        source["ref"]
        for entry in status["entries"]
        if entry["engine_id"] not in {"higgs", "speecht5", "kokoro", "f5", "chatterbox", "bark", "xtts"}
        # Engines added after the donor transfer pin their refs in AR qualification records.
        and any(item.startswith("config/product/donor-source/") for item in entry["donor_evidence"])
        for source in entry["sources"]
        if source["ref"] is not None
    }
    assert all(len(ref) == 40 and ref in installer for ref in refs)
    # The donor installed Bark/XTTS from unpinned heads; AR pinned one exact
    # commit at survey time and its qualification record says so.
    for engine in ("bark", "xtts"):
        entry = next(item for item in status["entries"] if item["engine_id"] == engine)
        pack = json.loads((ROOT / entry["component_pack_lock"]).read_text(encoding="utf-8"))
        evidence = json.loads(
            (ROOT / f"docs/qualification/2026-09-25-tts.{engine}-content.json").read_text(encoding="utf-8")
        )
        pinned = {row["revision"] for row in evidence["sources"]}
        assert all(row["revision_pinned_by"] == "resolved_head_at_survey" for row in evidence["sources"])
        assert {source["ref"] for source in entry["sources"] if source["ref"]} == pinned
        assert pack["ref"] in pinned
    assert not any("sha256" in ref for ref in refs)
    higgs = next(entry for entry in status["entries"] if entry["engine_id"] == "higgs")
    assert {(source["locator"], source["ref"]) for source in higgs["sources"]} == {
        ("bosonai/higgs-tts-2-3b-base", "d80c511612b3040ff2877ce3d408747df1739f11"),
        ("bosonai/higgs-audio-v2-tokenizer", "403fbacf2f60caaa102f893fdfabb694619b2417"),
    }
    # Qualified content revisions supersede the donor installer's floating refs.
    speech = next(entry for entry in status["entries"] if entry["engine_id"] == "speecht5")
    pack = _json(ROOT / speech["component_pack_lock"])
    for source in speech["sources"][:2]:
        for filename in source["file_selectors"]:
            uri = f"https://huggingface.co/{source['locator']}/resolve/{source['ref']}/{filename}"
            assert any(item["source_uri"] == uri for item in pack["files"])
    rows = plan_tts_dependency_locks(["speecht5", "kokoro"])["engines"]
    assert rows[1]["installable"] and not rows[1]["blockers"]
    assert rows[0]["installable"] and not rows[0]["blockers"]
    constraints = SharedPythonGraph().constraints
    assert all(constraints[name.replace("_", "-")] == version
               for name, version in (pin.split("==", 1) for pin in higgs["exact_dependency_pins"]))
    assert all(
        "exact_file_hashes_missing" in entry["blockers"]
        for entry in status["entries"]
        if not entry["installable"]
    )


def test_shared_roots_are_exact_qualified_constraints_and_hash_bound():
    status = load_tts_engine_lock_status()
    graph = SharedPythonGraph()
    constraints = _requirements(FOUNDATION_LOCK)
    proof = _json(ROOT / "docs/qualification/2026-08-27-shared-audio-cp314.json")
    proven = {f"{name}=={version}" for name, version in proof["packages"].items()}
    addition = _json(ROOT / "docs/qualification/2026-10-26-speech-transcription-constriction-cp314.json")
    proven |= {f"{name}=={version}" for name, version in addition["packages"].items()}
    converter = _json(ROOT / "docs/qualification/2026-10-26-speech-transcription-opencc-cp314.json")
    assert converter["python"] == "3.14.7" and converter["checks"] == 3
    proven |= {f"{name}=={version}" for name, version in converter["packages"].items()}

    for row in status["shared_base"]:
        lock = ROOT / row["roots_lock"]
        assert hashlib.sha256(lock.read_bytes()).hexdigest() == row["roots_lock_sha256"]
        assert graph.groups[row["group_id"]]["roots_lock_sha256"] == row["roots_lock_sha256"]
        assert _requirements(lock) <= constraints

    service = _requirements(
        ROOT / "packaging/linux/requirements/qualified-service-core-cp314.lock"
    )
    speech = _requirements(
        ROOT / "packaging/linux/requirements/qualified-speech-transcription-cp314.lock"
    )
    assert service <= proven
    assert speech <= proven
    assert {"audioop-lts==0.2.2", "pyrubberband==0.4.0"} <= proven


def test_optional_catalog_maps_shared_service_acceleration_and_whisper_without_venvs():
    catalog = load_optional_component_catalog()
    components = {row["id"]: row for row in catalog["components"]}
    assert "python.service-core" in components["tts.core"]["shared_dependency_groups"]
    assert "python.service-core" in components["omni.core"]["shared_dependency_groups"]
    assert "python.service-core" not in components["omni.comfyui"]["shared_dependency_groups"]

    for engine_id in TTS_STATIC_MODELS - {"edge"}:
        assert "python.accelerated-inference" in components[
            f"tts.{engine_id}"
        ]["shared_dependency_groups"]
    assert components["tts.edge"]["shared_dependency_groups"] == [
        "python.media-core", "python.edge-speech",
    ]
    assert components["tts.whisper"]["shared_dependency_groups"] == [
        "python.media-core",
        "python.accelerated-inference",
        "python.speech-transcription",
    ]
    assert all(
        row["compatibility"]["environment"] == "shared_python"
        for row in components.values()
        if row["id"].startswith("tts.") and row["id"] != "tts.audiocpp"
    )
    assert components['tts.audiocpp']['compatibility']['environment'] == 'native_executable'
    assert components['tts.audiocpp']['shared_dependency_groups'] == ['python.accelerated-inference']


def test_plan_composes_existing_authorities_deterministically_without_effects():
    selected = sorted(TTS_STATIC_MODELS | {"whisper"})
    first = plan_tts_dependency_locks(selected)
    second = plan_tts_dependency_locks(tuple(reversed(selected)))

    assert first["plan_digest"] == second["plan_digest"]
    assert first["selected_engine_ids"] == selected
    assert first["optional_component_plan"]["blocked"] is True
    assert first["shared_python_plan"]["execution_ready"] is True
    graph = SharedPythonGraph()
    expected_roots = set().union(*(
        _requirements(ROOT / graph.groups[row["id"]]["roots_lock"])
        for row in first["shared_python_plan"]["selected_groups"]
    ))
    assert set(first["shared_python_plan"]["requirements"]) == expected_roots
    assert first["shared_python_plan"]["unique_root_count"] == len(expected_roots)
    assert {row["id"] for row in first["shared_python_plan"]["selected_groups"]} == {
        "python.accelerated-inference",
        "python.media-core",
        "python.service-core",
        "python.speech-transcription",
        "python.creative-libraries",
        "python.vllm-runtime",
        "python.voxtral-runtime",
        "python.edge-speech",
    }
    assert first["component_pack_lock_count"] == sum(
        row["component_pack_lock"] is not None
        for row in load_tts_engine_lock_status()["entries"]
        if row["engine_id"] in selected
    )
    whisper = next(row for row in first["engines"] if row["engine_id"] == "whisper")
    assert whisper["installable"] is True
    assert whisper["blockers"] == []
    assert first["execution_ready"] is False
    assert all(
        first[field] is False
        for field in (
            "executes_commands",
            "downloads_dependencies",
            "loads_models",
            "uses_gpu",
            "spawns_processes",
            "live_python_mutation",
            "virtual_environment",
        )
    )
    assert first["activation"] == "immutable_candidate_rootfs_replacement"


def test_status_rejects_installability_path_ref_and_nonexact_pin_spoofing():
    value = load_tts_engine_lock_status()
    installable = copy.deepcopy(value)
    pending = next(i for i, entry in enumerate(value["entries"]) if not entry["installable"])
    installable["entries"][pending]["installable"] = True
    with pytest.raises(TtsDependencyLockError, match="component_pack_lock"):
        validate_tts_engine_lock_status(installable)

    traversal = copy.deepcopy(value)
    traversal["shared_base"][0]["roots_lock"] = "../outside.lock"
    with pytest.raises(TtsDependencyLockError, match="safe repository path"):
        validate_tts_engine_lock_status(traversal)

    short_ref = copy.deepcopy(value)
    entry_index, source_index = next(
        (i, j) for i, entry in enumerate(value["entries"])
        for j, source in enumerate(entry["sources"]) if source["ref"] is not None
    )
    short_ref["entries"][entry_index]["sources"][source_index]["ref"] = "deadbeef"
    with pytest.raises(TtsDependencyLockError, match="full commit"):
        validate_tts_engine_lock_status(short_ref)

    range_as_pin = copy.deepcopy(value)
    range_as_pin["entries"][0]["exact_dependency_pins"].append("torch>=2")
    with pytest.raises(TtsDependencyLockError, match="non-exact"):
        validate_tts_engine_lock_status(range_as_pin)


def test_network_speech_selects_only_its_client_and_shared_cpu_service(tmp_path):
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from agent_rocko.rootfs_component_replacement import RootfsComponentReplacementAuthority

    plan = plan_tts_dependency_locks(["edge"], component_pack_locks={})
    row = plan["engines"][0]
    assert row["installable"] and row["blockers"] == []
    assert row["component_pack_lock_present"] is False
    assert plan["optional_component_plan"]["blocked"] is False
    assert {g["id"] for g in plan["shared_python_plan"]["selected_groups"]} == {
        "python.media-core", "python.service-core", "python.edge-speech",
    }
    assert "edge-tts==7.2.8" in plan["shared_python_plan"]["requirements"]
    authority = RootfsComponentReplacementAuthority(
        OptionalComponentStateAuthority(tmp_path / "state"),
        shared_python_graph=SharedPythonGraph(), repository_root=ROOT,
        active_build_id_provider=lambda: "build-current", journal_root=tmp_path / "journal",
    )
    review = authority.review_dependencies(
        ["tts.edge"], expected_active_build_id="build-current", operation_id="edge-library",
        confirmed=True, created_at_ns=10,
    )
    assert review["selection_ready"]
    component = next(c for c in review["components"] if c["id"] == "tts.edge")
    assert component["runtime_root_requirement"] == "edge-tts==7.2.8"
    assert component["runtime_root_group_id"] == "python.edge-speech"
    assert not (tmp_path / "journal").exists()


@pytest.mark.parametrize("mismatch", [
    "pending_target", "missing_client_group", "wrong_pin", "wrong_target_version", "wrong_target_ref",
])
def test_network_speech_lock_plan_rejects_unqualified_or_mismatched_client(mismatch):
    catalog = load_optional_component_catalog()
    status = load_tts_engine_lock_status()
    component = next(c for c in catalog["components"] if c["id"] == "tts.edge")
    entry = next(e for e in status["entries"] if e["engine_id"] == "edge")
    if mismatch == "pending_target":
        component["target"]["qualification_status"] = "pending_ar_qualification"
    elif mismatch == "missing_client_group":
        component["shared_dependency_groups"].remove("python.edge-speech")
    elif mismatch == "wrong_target_version":
        component["target"]["version"] = "0.0.1"
    elif mismatch == "wrong_target_ref":
        component["target"]["ref"] = "sha256:" + "0" * 64
    else:
        entry["exact_dependency_pins"] = ["edge-tts==0.0.1"]
    row = plan_tts_dependency_locks(["edge"], optional_catalog=catalog, lock_status=status)["engines"][0]
    assert row["installable"] is False
    assert "network_client_library_unqualified" in row["blockers"]


def test_network_speech_does_not_accept_a_fabricated_model_pack():
    status = load_tts_engine_lock_status()
    entry = next(e for e in status["entries"] if e["engine_id"] == "edge")
    entry["component_pack_lock"] = "config/product/component-packs/tts.edge.json"
    with pytest.raises(TtsDependencyLockError, match="no model component pack"):
        validate_tts_engine_lock_status(status)


def test_foundation_and_transfer_ledgers_record_the_exact_noninstallable_boundary():
    foundation = (ROOT / "docs/foundation/lean-optional-components.md").read_text(
        encoding="utf-8"
    )
    ledger = (
        ROOT / "docs/foundation/creative-donor-feature-disposition-ledger-2026-08-30.md"
    ).read_text(encoding="utf-8")
    for text in (foundation, ledger):
        assert "19 synthesis engines" in text
        assert "tts-engine-lock-status.json" in text
        assert "python.service-core" in text
        assert "python.speech-transcription" in text
        assert "no TTS engine component pack" in text
