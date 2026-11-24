"""Comfy's public install selection must describe its actual bundled runtime."""
from pathlib import Path

import pytest

from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from agent_rocko.rootfs_component_replacement import RootfsComponentReplacementAuthority, RootfsComponentReplacementError
from agent_rocko.shared_dependency_graph import SharedPythonGraph

ROOT = Path(__file__).resolve().parents[2]


def _authority(tmp_path, catalog):
    return RootfsComponentReplacementAuthority(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog),
        shared_python_graph=SharedPythonGraph(), repository_root=ROOT,
        active_build_id_provider=lambda: "build-current", journal_root=tmp_path / "journal",
    )


def _review(authority):
    return authority.review_dependencies(
        ["omni.comfyui"], expected_active_build_id="build-current", operation_id="comfy-runtime",
        confirmed=True, created_at_ns=10,
    )


def test_comfy_selection_uses_existing_bundle_without_a_checkout_or_model_pack(tmp_path):
    catalog = load_optional_component_catalog()
    authority = _authority(tmp_path, catalog)
    review = _review(authority)
    assert review["selection_ready"]
    entry = next(row for row in review["components"] if row["id"] == "omni.comfyui")
    assert entry["install_method"] == "python_bundle"
    assert entry["runtime_root_group_id"] == "python.comfy-stack"
    assert entry["runtime_root_requirement"] is None
    assert entry["target"]["version"] == "0.20.1"
    assert not (tmp_path / "journal").exists()
    assert not (tmp_path / "state").exists()


def test_comfy_selection_rejects_a_mismatched_library_lock(tmp_path):
    catalog = load_optional_component_catalog()
    entry = next(row for row in catalog["components"] if row["id"] == "omni.comfyui")
    entry["target"]["ref"] = "sha256:" + "0" * 64
    with pytest.raises(RootfsComponentReplacementError, match="bundle target differs"):
        _review(_authority(tmp_path, catalog))
