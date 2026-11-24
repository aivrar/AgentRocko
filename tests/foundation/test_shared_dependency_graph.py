from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.shared_dependency_graph import (
    SharedPythonGraph,
    SharedPythonGraphError,
    load_shared_python_graph,
)
from agent_rocko.component_application_services import build_component_application_service_bindings


ROOT = Path(__file__).resolve().parents[2]


def test_vllm_support_group_is_required_for_partial_builds_and_catalog_consumers():
    graph = SharedPythonGraph()
    with pytest.raises(SharedPythonGraphError, match='requires python.accelerated-inference'):
        graph.plan(['python.vllm-runtime'])
    catalog = json.loads((ROOT / 'config/product/optional-components.json').read_bytes())
    for component in catalog['components']:
        if 'python.vllm-runtime' in component['shared_dependency_groups']:
            assert 'python.accelerated-inference' in component['shared_dependency_groups'], component['id']


def test_shared_graph_is_schema_valid_and_exactly_hash_bound():
    value = load_shared_python_graph()
    schema = json.loads(
        (ROOT / "contracts/product/shared-python-graph.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(value)

    graph = SharedPythonGraph(value)
    assert graph.constraints_path.name == "qualified-foundation-cp314.lock"
    assert set(graph.roots) == {
        "python.accelerated-inference",
        "python.media-core",
        "python.service-core",
        "python.speech-transcription",
        "python.vllm-runtime",
        "python.voxtral-runtime",
        "python.vme-midi",
        "python.creative-libraries",
        "python.comfy-stack",
        "python.browser-control",
        "python.edge-speech",
        "python.qwen-gptq-runtime",
    }


def test_vllm_runtime_root_is_exact_narrow_opt_in_and_singly_owned():
    value = load_shared_python_graph()
    graph = SharedPythonGraph(value)
    runtime_group = graph.groups["python.vllm-runtime"]
    runtime_lock = ROOT / runtime_group["roots_lock"]
    catalog = json.loads(
        (ROOT / "config/product/optional-components.json").read_text(encoding="utf-8")
    )
    catalog_groups = {item["id"]: item for item in catalog["shared_dependency_groups"]}
    components = {item["id"]: item for item in catalog["components"]}

    roots = graph.roots["python.vllm-runtime"]
    assert roots == {"vllm": "0.31.0"}
    support = graph.roots["python.accelerated-inference"]
    assert support["flashinfer-python"] == "0.7.0.post1"
    assert support["xgrammar"] == "0.2.7"
    assert support["setuptools"] == "80.9.0"
    assert runtime_group["roots_lock_sha256"] == hashlib.sha256(runtime_lock.read_bytes()).hexdigest()
    assert all(graph.constraints[name] == version for name, version in roots.items())
    assert runtime_group["owners"] == ["inference.vllm"]

    catalog_group = catalog_groups["python.vllm-runtime"]
    assert catalog_group["target"]["source"] == runtime_group["roots_lock"]
    assert catalog_group["target"]["ref"] == (
        f"sha256:{runtime_group['roots_lock_sha256']}"
    )
    vllm = components["inference.vllm"]
    assert vllm["default_installed"] is False
    assert vllm["target"]["source"] == runtime_group["roots_lock"]
    assert vllm["shared_dependency_groups"] == [
        "python.accelerated-inference",
        "python.vllm-runtime",
    ]
    assert all(
        "python.vllm-runtime" not in component["shared_dependency_groups"]
        for component_id, component in components.items()
        if component_id not in {"inference.vllm", "tts.voxtral", "creative.libraries"}
    )

    plan = graph.plan(vllm["shared_dependency_groups"])
    assert plan["execution_ready"] is True
    assert "vllm==0.31.0" in plan["requirements"]
    assert not {"vllm-omni", "cache-dit", "kernels"} & {
        item.split("==")[0] for item in plan["requirements"]
    }
    assert plan["executes_commands"] is False
    assert plan["downloads_dependencies"] is False


def test_qualified_groups_form_one_exact_union_and_pending_groups_fail_closed():
    graph = SharedPythonGraph()
    plan = graph.plan(["python.media-core", "python.accelerated-inference"])
    assert plan["execution_ready"] is True
    assert plan["unique_root_count"] == 37
    assert len(plan["requirements"]) == len(set(plan["requirements"]))
    assert plan["requirements"] == sorted(plan["requirements"], key=lambda row: row.split("==")[0])
    assert plan["executes_commands"] is False
    assert plan["downloads_dependencies"] is False
    assert plan["live_runtime_mutation"] is False
    assert plan["activation"] == "immutable_candidate_rootfs_replacement"

    pending = copy.deepcopy(graph.config)
    pending_group = next(item for item in pending["groups"] if item["id"] == "python.comfy-stack")
    pending_group.update(qualification_status="pending_ar_qualification", roots_lock=None, roots_lock_sha256=None)
    blocked = SharedPythonGraph(pending).plan(["python.comfy-stack"])
    assert blocked["execution_ready"] is False
    assert blocked["requirements"] == []
    assert blocked["blockers"][0]["code"] == "pending_ar_qualification"

    midi = graph.plan(["python.vme-midi"])
    assert midi["execution_ready"] is True
    assert midi["requirements"] == ["mido==1.3.3", "pyfluidsynth==1.3.4"]
    assert midi["blockers"] == []


def test_graph_rejects_a_lock_fingerprint_change_before_planning():
    value = copy.deepcopy(load_shared_python_graph())
    value["groups"][0]["roots_lock_sha256"] = "0" * 64
    with pytest.raises(SharedPythonGraphError, match="hash differs"):
        SharedPythonGraph(value)


def test_environment_observation_loads_no_optional_engine_or_model_modules():
    graph = SharedPythonGraph()
    before = set(sys.modules)
    observed = graph.observe(["python.media-core"])
    loaded = set(sys.modules) - before
    assert "torch" not in loaded
    assert "transformers" not in loaded
    assert observed["imports_or_models_loaded"] is False
    assert observed["target_python"] == "3.14.7"
    assert observed["virtual_environment_active"] is False
    assert {item["package"] for item in observed["packages"]} == {
        "audioop-lts",
        "librosa",
        "noisereduce",
        "numpy",
        "opencv-python-headless",
        "pillow",
        "pydub",
        "pyloudnorm",
        "pyrubberband",
        "scipy",
        "soundfile",
        "soxr",
    }


def test_component_read_plane_reports_build_graph_without_effects(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    binding = {
        item.capability_id: item
        for item in build_component_application_service_bindings(authority)
    }["components.read"]
    context = ApplicationServiceContext(
        "shared-graph-request",
        ApplicationPrincipal.internal("shared-graph-reader", ("components:read",)),
    )
    result = binding.handler(
        context,
        {
            "action": "dependency_graph",
            "group_ids": ["python.media-core"],
            "include_environment": False,
        },
    )
    assert result["plan"]["execution_ready"] is True
    assert result["plan"]["executes_commands"] is False
    assert result["environment"] is None
    assert result["build_only_assembly"] is True
    assert result["live_runtime_mutation"] is False


def test_linux_assembler_dry_run_is_no_effect_and_live_install_is_build_gated():
    script = ROOT / "packaging/linux/assemble_shared_python_graph.py"
    completed = subprocess.run(
        [
            sys.executable,
            str(script),
            "--groups",
            "python.media-core,python.accelerated-inference",
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    result = json.loads(completed.stdout)
    assert result["mode"] == "plan"
    assert result["executed"] is False
    assert result["plan"]["execution_ready"] is True

    source = script.read_text(encoding="utf-8")
    assert 'os.environ.get("AR_IMAGE_BUILD") != "1"' in source
    assert "subprocess.run(install_command, check=True, shell=False)" in source
    assert "virtual environments" in source
    setup = (ROOT / "packaging/linux/setup.sh").read_text(encoding="utf-8")
    assert 'AR_PYTHON_GROUPS="${AR_PYTHON_GROUPS:-}"' in setup
    assert "assemble_shared_python_graph.py" in setup
    assert "AR_IMAGE_BUILD=1" in setup
