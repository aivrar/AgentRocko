"""A receipt must cover the complete portable native source, not old entries only."""
import hashlib
from pathlib import Path
import runpy

import pytest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[2] /
                           "packaging/linux/verify_source_coherence.py"))
verify = MODULE["verify_native_source"]
CoherenceError = MODULE["SourceCoherenceError"]


def fixture(tmp_path):
    root = tmp_path / "portable/native/windows_host"
    root.mkdir(parents=True)
    (root / "main.c").write_bytes(b"accepted")
    return root, {"schema_version": 1, "tests_passed": True,
                  "source": "Z:/old-build-machine/not-used",
                  "source_files": [{"path": "main.c", "sha256": hashlib.sha256(b"accepted").hexdigest()}]}


def test_relocated_source_is_verified_without_build_machine_paths(tmp_path):
    root, receipt = fixture(tmp_path)
    result = verify(root.parents[1], receipt)
    assert result["native_source_files"] == 1 and result["source_coherent"]
    assert result["native_host_self_build_supported"] is False


@pytest.mark.parametrize("change", ["add", "remove", "edit"])
def test_added_removed_and_stale_sources_all_fail(tmp_path, change):
    root, receipt = fixture(tmp_path)
    if change == "add":
        (root / "unrecorded.c").write_bytes(b"new")
    elif change == "remove":
        (root / "main.c").unlink()
    else:
        (root / "main.c").write_bytes(b"stale")
    with pytest.raises(CoherenceError, match="differs"):
        verify(root.parents[1], receipt)


def test_receipt_cannot_escape_source_or_repeat_paths(tmp_path):
    root, receipt = fixture(tmp_path)
    receipt["source_files"] *= 2
    with pytest.raises(CoherenceError, match="invalid entry"):
        verify(root.parents[1], receipt)
    receipt["source_files"] = [{"path": "../escape", "sha256": "a" * 64}]
    with pytest.raises(CoherenceError, match="invalid entry"):
        verify(root.parents[1], receipt)
