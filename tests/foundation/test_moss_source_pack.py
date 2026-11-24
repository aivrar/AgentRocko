"""Real offline pack installation and source integrity before MOSS imports."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from agent_rocko.component_packs import (
    QualifiedComponentPackManager,
    QualifiedPackCacheProvider,
    component_pack_lock_sha256,
    load_component_pack_lock,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.product_artifacts import ProductArtifactStore


ROOT = Path(__file__).resolve().parents[2]
COMPONENT = "omni.moss-source"


@pytest.fixture
def source_pack(tmp_path, monkeypatch):
    state_root = tmp_path / "state"
    target = state_root / "component-pack-views/components" / COMPONENT
    lock = load_component_pack_lock(ROOT / f"config/product/component-packs/{COMPONENT}.json")
    authority = OptionalComponentStateAuthority(state_root)
    manager = QualifiedComponentPackManager(
        state_authority=authority,
        artifact_store=ProductArtifactStore(tmp_path / "artifacts"),
        install_root=state_root / "component-pack-views", locks={COMPONENT: lock},
        artifact_provider=QualifiedPackCacheProvider(tmp_path / "cache", bundled_roots=(ROOT,)),
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    configuration = SimpleNamespace(
        MODELS_DIR=state_root / "models", MOSS_SOURCE_PACK_DIR=target,
        MOSS_REPO_DIR=target / "source", MOSS_TTS_CODEC_WEIGHTS_DIR="codec",
        MOSS_TTS_WEIGHTS_DIR="tts", MOSS_SFX_WEIGHTS_DIR="sfx", OUTPUT_DIR=tmp_path / "out",
        MOSS_TTS_MODEL_ID="moss_tts", MOSS_SFX_MODEL_ID="moss_sfx",
        omni_weights_path=lambda _model_id, name: state_root / "models" / "omni" / name,
    )
    monkeypatch.setitem(sys.modules, "config", configuration)
    spec = importlib.util.spec_from_file_location("ar_moss_pack_test", ROOT / "engines/omni/server/moss_tts_loaders.py")
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    return SimpleNamespace(**locals())


def _install(fixture):
    review = fixture.manager.review([COMPONENT], confirm_expensive=False)
    assert review["execution_ready"], review["blockers"]
    result = fixture.manager.install(review, accepted_license_sha256=review["required_license_acceptances"],
                                     confirmed=True, operation_id="moss-source-install")
    assert result["status"] == "installed"
    return result


def test_offline_source_install_load_preflight_verify_and_release(source_pack):
    fixture = source_pack
    with pytest.raises(FileNotFoundError, match="Install MOSS inference source"):
        fixture.loader._require_source("MOSS-TTS")
    result = _install(fixture)
    assert result["live_python_mutation"] is False
    assert fixture.manager.verify(COMPONENT)["verified_files"] == 38
    fixture.loader._require_source("MOSS-TTS")
    fixture.loader._require_source("MOSS-SoundEffect")
    assert not (fixture.tmp_path / "cache").exists()
    catalog = {row["id"]: row for row in fixture.authority.catalog["components"]}
    for name in ("omni.moss-tts", "omni.moss-sfx"):
        assert COMPONENT in catalog[name]["depends_on"]
        assert "python.creative-libraries" in catalog[name]["shared_dependency_groups"]
        # The exact weight packs are now separate qualified managed content.
        assert catalog[name]["target"]["qualification_status"] == "qualified"
        assert catalog[name]["install_method"] == "managed_content"
    fixture.manager.release(COMPONENT, confirmation=f"remove:{COMPONENT}:{component_pack_lock_sha256(fixture.lock)}",
                            operation_id="moss-source-release")
    assert not fixture.target.exists()
    assert fixture.authority.load()["components"][COMPONENT]["status"] == "absent"
    with pytest.raises(FileNotFoundError):
        fixture.loader._require_source("MOSS-TTS")


@pytest.mark.parametrize("defect", ["changed-source", "extra-code", "missing-source", "manifest-lock", "linked-source"])
def test_loader_refuses_changed_missing_or_unreviewed_source_before_import(source_pack, defect):
    fixture = source_pack
    _install(fixture)
    path = fixture.target / "source/moss_tts_local_v1.5/streaming.py"
    if defect == "changed-source":
        original = path.read_bytes()
        path.unlink()  # Do not change the canonical shared projection via its hardlink.
        changed = bytes([original[0] ^ 1]) + original[1:]
        assert changed != original and len(changed) == len(original)
        path.write_bytes(changed)
    elif defect == "extra-code":
        (fixture.target / "source/torch.py").write_text("raise AssertionError('must never import')")
    elif defect == "missing-source":
        path.unlink()
    elif defect == "manifest-lock":
        manifest_path = fixture.target / "pack-manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["lock_sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        held = fixture.tmp_path / "held-source.py"
        held.write_bytes(path.read_bytes())
        path.unlink()
        try:
            path.symlink_to(held)
        except OSError:
            pytest.skip("OS cannot create test symlink")
    with pytest.raises(RuntimeError, match="MOSS"):
        fixture.loader._require_source("MOSS-TTS")


def test_pack_payload_is_shipped_and_matches_the_locked_license_and_source():
    import tomllib

    from agent_rocko.payload_home import PayloadFile

    lock = load_component_pack_lock(ROOT / f"config/product/component-packs/{COMPONENT}.json")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    globs = project["tool"]["setuptools"]["data-files"]["agent_rocko_config/product/component-pack-assets"]
    # Baby step 8: every pack file ships in this installation's config/product (the payload home's folder); only its
    # *.json metadata is also in the wheel's data.
    in_wheel = {path for pattern in globs for path in ROOT.glob(pattern)}
    shipped = set((ROOT / "config/product/component-pack-assets").iterdir())
    assert in_wheel <= shipped and all(path.suffix == ".json" for path in in_wheel)
    provider = QualifiedPackCacheProvider(ROOT / "unused-cache", bundled_roots=(ROOT,))
    for row in lock["files"]:
        path = provider.resolve(row)
        assert path in shipped
        assert PayloadFile.from_product_path(path.relative_to(ROOT).as_posix(), row["sha256"], row["size_bytes"])
        assert path.stat().st_size == row["size_bytes"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]
    assert {row["spdx_expression"] for row in lock["licenses"]} == {"Apache-2.0"}
