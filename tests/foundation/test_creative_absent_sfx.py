"""An absent SFX weight pack refuses before any model imports or download."""
import builtins
import sys

import pytest

from .test_moss_source_pack import ROOT, _install, source_pack  # noqa: F401
from agent_rocko.component_packs import load_component_pack_lock


def test_missing_sfx_weights_are_not_generated_downloaded_or_replaced(source_pack, monkeypatch):  # noqa: F811
    fixture = source_pack
    _install(fixture)
    monkeypatch.setattr(sys, "path", list(sys.path))
    original = builtins.__import__
    def guarded(name, *args, **kwargs):
        if name in {"torch", "moss_soundeffect_v2"}:
            pytest.fail("Missing SFX content reached a model import")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    with pytest.raises(FileNotFoundError, match="MOSS-SoundEffect weights are missing or incomplete"):
        fixture.loader.load_moss_sfx("cuda:0")
    assert not (fixture.state_root / "models").exists()
    assert not (fixture.tmp_path / "out").exists()
    lock = load_component_pack_lock(ROOT / "config/product/component-packs/omni.moss-sfx.json")
    assert sum(row["size_bytes"] for row in lock["files"]) > 0
    assert fixture.authority.load()["components"].get("omni.moss-sfx", {}).get("status", "absent") == "absent"
