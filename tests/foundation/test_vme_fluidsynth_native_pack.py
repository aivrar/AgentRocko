"""Acceptance of the staged, exact offline native closure; no process launch."""
import hashlib
import json
from pathlib import Path
import tarfile

import jsonschema
import pytest

from agent_rocko.qualified_native_component import (
    QualifiedNativeComponentError,
    load_qualified_native_component_lock,
    verify_qualified_native_component_tree,
)
from agent_rocko.vme_fluidsynth import (
    FLUIDSYNTH_CONFIG, FLUIDSYNTH_EXECUTABLE, FLUIDSYNTH_LOADER,
    FLUIDSYNTH_PROBE_ARGUMENTS,
)


ROOT = Path(__file__).resolve().parents[2]
LOCK_PATH = ROOT / "config/product/component-locks/vme.audio.fluidsynth-linux-x86_64.json"


def test_offline_native_pack_exact_closure_licenses_and_tamper_rejection(tmp_path):
    lock = load_qualified_native_component_lock(LOCK_PATH)
    schema = json.loads((ROOT / "contracts/product/qualified-native-component-lock.schema.json").read_text())
    jsonschema.validate(json.loads(LOCK_PATH.read_text()), schema)
    assert lock.probe_executable == FLUIDSYNTH_LOADER
    assert lock.probe_arguments == FLUIDSYNTH_PROBE_ARGUMENTS
    archive_path = ROOT / "config/product/native-artifacts" / lock.artifact_file_name
    assert archive_path.stat().st_size == lock.artifact_bytes
    assert hashlib.sha256(archive_path.read_bytes()).hexdigest() == lock.artifact_sha256
    with tarfile.open(archive_path) as archive:
        members = archive.getmembers()
        assert all(member.isfile() for member in members)
        assert {member.name for member in members} == {item.archive_path for item in lock.payloads}
        for payload in lock.payloads:
            member = archive.getmember(payload.archive_path)
            data = archive.extractfile(member).read()
            assert len(data) == payload.bytes
            assert hashlib.sha256(data).hexdigest() == payload.sha256
            target = tmp_path / payload.install_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(payload.mode)
    verify_qualified_native_component_tree(lock, tmp_path)
    paths = {item.install_path for item in lock.payloads}
    assert {FLUIDSYNTH_LOADER, FLUIDSYNTH_EXECUTABLE, FLUIDSYNTH_CONFIG} <= paths
    provenance = json.loads((tmp_path / "share/provenance.json").read_text())
    names = {Path(item["install_path"]).name for item in provenance["native_files"]}
    assert all(set(item["needed"]) <= names for item in provenance["native_files"])
    assert not any("pipewire" in name or "SDL" in name or "pulse" in name for name in names)
    assert provenance["source_patch"] is False
    for name in ("pipewire", "sdl2", "pulseaudio", "ladspa", "network"):
        assert name in provenance["disabled_features"]
    assert (tmp_path / "share/licenses/FluidSynth.LICENSE").stat().st_size > 1000
    assert (tmp_path / "share/licenses/THIRD-PARTY-NOTICES.txt").stat().st_size > 1000
    assert (tmp_path / "share/source/fluidsynth-v2.3.4.tar.gz").stat().st_size > 1000
    sbom = json.loads((tmp_path / "share/sbom.cdx.json").read_text())
    assert len(sbom["components"]) == len(provenance["packages"])
    (tmp_path / FLUIDSYNTH_CONFIG).write_text("unreviewed startup command")
    with pytest.raises(QualifiedNativeComponentError, match="differs from lock"):
        verify_qualified_native_component_tree(lock, tmp_path)
