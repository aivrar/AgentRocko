from __future__ import annotations

import io
import os
from pathlib import Path
import tarfile
import time
import zipfile

import pytest

from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko import isolated_python_runtime as runtime
from agent_rocko.isolated_python_runtime_worker import expansion_preflight


def test_oversize_manifest_and_tree_refuse_before_opening(tmp_path, monkeypatch):
    root = tmp_path / "runtime"
    root.mkdir()
    (root / "runtime-manifest.json").write_bytes(b"{}too large")
    monkeypatch.setattr(runtime, "MAX_MANIFEST_BYTES", 4)
    def forbidden(*args, **kwargs):
        pytest.fail("oversize file was opened")
    monkeypatch.setattr(runtime.os, "open", forbidden)
    with pytest.raises(ComponentDriverError, match="reviewed bound"):
        runtime.verify_runtime(tmp_path, {"isolated_runtime": {"timeout_seconds": 5}})
    (root / "payload").write_bytes(b"12345")
    with pytest.raises(ComponentDriverError, match="reviewed bounds"):
        runtime.tree_manifest(root, {"max_expanded_bytes": 4, "max_expanded_files": 5,
                                     "timeout_seconds": 5})


def test_digest_detects_file_growth_without_reading_growth_to_eof(tmp_path):
    path = tmp_path / "data"
    path.write_bytes(b"x" * (1024**2 + 10))
    chunks = runtime._file_chunks(path, max_bytes=2*1024**2,
        cancellation_requested=lambda: False, deadline=time.monotonic()+5)
    assert len(next(chunks)) == 1024**2
    with path.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(ComponentDriverError, match="grew"):
        list(chunks)


@pytest.mark.parametrize("cancelled", [True, False])
def test_verification_stops_for_cancel_or_deadline_before_open(tmp_path, monkeypatch, cancelled):
    path = tmp_path / "data"
    path.write_bytes(b"data")
    monkeypatch.setattr(runtime.os, "open", lambda *a, **k: pytest.fail("opened after cancellation"))
    with pytest.raises(ComponentDriverError, match="cancelled or timed out"):
        runtime._digest_file(path, cancellation_requested=lambda: cancelled,
                             deadline=time.monotonic() + (60 if cancelled else -1))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO is a Linux filesystem case")
def test_special_manifest_is_refused_without_opening_fifo(tmp_path, monkeypatch):
    root = tmp_path / "runtime"
    root.mkdir()
    os.mkfifo(root / "runtime-manifest.json")
    monkeypatch.setattr(runtime.os, "open", lambda *a, **k: pytest.fail("opened FIFO"))
    with pytest.raises(ComponentDriverError, match="not regular"):
        runtime.verify_runtime(tmp_path, {"isolated_runtime": {"timeout_seconds": 5}})


def _archive(path: Path, name: str, payload: bytes):
    with tarfile.open(path, "w:gz") as archive:
        member = tarfile.TarInfo(name)
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))


def test_interpreter_support_and_wheels_share_one_expansion_budget(tmp_path):
    _archive(tmp_path / "python.tgz", "python/binary", b"x"*40)
    _archive(tmp_path / "support.tgz", "support/compiler", b"x"*40)
    (tmp_path / "wheels").mkdir()
    with zipfile.ZipFile(tmp_path / "wheels/pkg.whl", "w") as wheel:
        wheel.writestr("pkg/module.py", b"x"*40)
    spec = dict(interpreter_archive="python.tgz", support_archive="support.tgz",
                wheel_directory="wheels", max_expanded_bytes=100, max_expanded_files=5)
    with pytest.raises(RuntimeError, match="combined runtime expansion"):
        expansion_preflight(tmp_path, spec)
    spec["max_expanded_bytes"] = 150
    result = expansion_preflight(tmp_path, spec)
    assert result["input_expanded_bytes"] == 120
    assert result["assembly_disk_allowance"] > 2*120
    assert not (tmp_path / "runtime").exists()


def test_missing_python_assembler_is_not_advertised_as_installable(tmp_path):
    from .test_isolated_python_runtime import runtime_fixture
    from agent_rocko.component_application_services import _component_installability_projection
    manager, authority, _, _ = runtime_fixture(tmp_path)
    manager.python_assembler = None
    view = _component_installability_projection(authority.catalog, authority.load(),
        qualified_native_ids=frozenset(), qualified_pack_ids=frozenset(manager.qualified_pack_ids),
        shared_python_group_ids=frozenset(), native_driver_composed=False, pack_driver_composed=True,
        isolated_python_driver_composed=manager.isolated_python_available)
    assert view["inference.vllm"]["lifecycle"] == "component_pack"
    assert not view["inference.vllm"]["driver_available"]
    assert any(b["code"] == "lifecycle_driver_unavailable" for b in view["inference.vllm"]["blockers"])
