"""Production composition stays gated and acquires only exact bundled assets."""

import json
from pathlib import Path
from types import SimpleNamespace
import tomllib

import pytest

from agent_rocko.cli import _build_vme_fluidsynth_renderer
from agent_rocko.component_packs import QualifiedComponentPackManager
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.native_artifact_acquisition import (
    CacheOnlyNativeArtifactDownloader, NativeArtifactAcquisitionError,
    QualifiedNativeArtifactAcquirer,
)
from agent_rocko.qualified_native_component import load_qualified_native_component_lock
from agent_rocko.vme_fluidsynth import VmeFluidSynthError

from .test_native_artifact_acquisition import _broker, _request


ROOT = Path(__file__).resolve().parents[2]
SOURCE = "config/product/component-locks/vme.audio.fluidsynth-linux-x86_64.json"


def test_product_bundled_native_artifact_is_exact_without_copy_download_or_lease(tmp_path):
    lock = load_qualified_native_component_lock(ROOT / SOURCE)
    packaged = ROOT / "config/product/native-artifacts"
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text())
    # Baby step 8: native artifacts ship in this installation's config/product (the payload home's folder), not in
    # the wheel.
    assert "agent_rocko_config/product/native-artifacts" not in configuration["tool"]["setuptools"]["data-files"]
    assert (packaged / lock.artifact_file_name).is_file()
    broker = _broker(tmp_path)
    acquirer = QualifiedNativeArtifactAcquirer(cache_root=tmp_path / "cache", broker=broker,
        downloader=CacheOnlyNativeArtifactDownloader(), bundled_roots=(packaged,))
    receipt = acquirer.acquire(lock, _request(), confirmed=True)
    assert Path(receipt.artifact_path) == packaged / lock.artifact_file_name
    assert receipt.artifact_sha256 == lock.artifact_sha256
    assert receipt.cache_hit and receipt.lease_id is None
    assert receipt.source_origin == "ar-bundled://product"
    assert not (acquirer.cache_root / "sha256" / lock.artifact_sha256).exists()
    assert broker.activity_bindings(active_only=True) == ()


@pytest.mark.parametrize("failure", ["missing", "tampered", "linked"])
def test_bundled_artifact_cannot_fall_back_to_network_or_publish_bad_bytes(tmp_path, failure):
    lock = load_qualified_native_component_lock(ROOT / SOURCE)
    packaged = tmp_path / "product"
    packaged.mkdir()
    archive = packaged / lock.artifact_file_name
    if failure == "tampered":
        archive.write_bytes(b"different archive")
    elif failure == "linked":
        try:
            archive.symlink_to(ROOT / "config/product/native-artifacts" / lock.artifact_file_name)
        except OSError:
            pytest.skip("OS does not permit test symlinks")
    broker = _broker(tmp_path)
    acquirer = QualifiedNativeArtifactAcquirer(cache_root=tmp_path / "cache", broker=broker,
        downloader=CacheOnlyNativeArtifactDownloader(), bundled_roots=(packaged,))
    with pytest.raises(NativeArtifactAcquisitionError):
        acquirer.acquire(lock, _request(), confirmed=True)
    assert not list(acquirer.cache_root.rglob("*.tar.gz"))
    assert broker.activity_bindings(active_only=True) == ()


def _composition(tmp_path):
    lock = json.loads((ROOT / SOURCE).read_text())
    entry = {"id": lock["component_id"], "install_method": "native_archive",
             "target": {**lock["target"], "qualification_status": "qualified", "source": SOURCE}}
    composition = SimpleNamespace(resource_broker=_broker(tmp_path), log_root=tmp_path / "logs",
        containment=object.__new__(DistroProcessContainment))
    service = SimpleNamespace(catalog={"components": [entry]}, install_root=tmp_path / "managed")
    packs = object.__new__(QualifiedComponentPackManager)
    return composition, service, packs


def test_composition_binds_installer_paths_and_containment_without_activating(tmp_path, monkeypatch):
    composition, service, packs = _composition(tmp_path)
    renderer = _build_vme_fluidsynth_renderer(composition, service, packs)
    assert renderer.process_runner.broker is composition.resource_broker
    assert renderer.process_runner.containment is composition.containment
    assert renderer.soundfont_manager is packs
    assert renderer.native_root == service.install_root / "components/vme.audio.fluidsynth"
    assert not service.install_root.exists()
    monkeypatch.setattr("agent_rocko.vme_fluidsynth.importlib.util.find_spec", lambda name: object())
    with pytest.raises(VmeFluidSynthError, match="not installed"):
        renderer.verify_inputs()


@pytest.mark.parametrize("missing", ["h2", "containment", "qualification", "catalog"])
def test_composition_leaves_unavailable_route_disabled(tmp_path, missing):
    composition, service, packs = _composition(tmp_path)
    if missing == "h2":
        composition.resource_broker = None
    elif missing == "containment":
        composition.containment = None
    elif missing == "qualification":
        service.catalog["components"][0]["target"]["qualification_status"] = "unqualified"
    else:
        service.catalog["components"] = []
    assert _build_vme_fluidsynth_renderer(composition, service, packs) is None
    assert not service.install_root.exists()


def test_composition_rejects_stale_native_catalog_before_exposing_renderer(tmp_path):
    composition, service, packs = _composition(tmp_path)
    service.catalog["components"][0]["target"]["version"] = "old-version"
    with pytest.raises(ValueError, match="catalog identity"):
        _build_vme_fluidsynth_renderer(composition, service, packs)
