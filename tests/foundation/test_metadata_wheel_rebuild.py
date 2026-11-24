"""Metadata derivations preserve code, enforce source/output hashes and reproduce."""
import hashlib
import importlib.util
import json
from pathlib import Path
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
loader = importlib.util.spec_from_file_location("metadata_rebuild", ROOT / "packaging/linux/rebuild_metadata_wheel.py")
builder = importlib.util.module_from_spec(loader)
loader.loader.exec_module(builder)


def fixture(tmp_path):
    base = tmp_path / "sample-1-py3-none-any.whl"
    with zipfile.ZipFile(base, "w") as wheel:
        wheel.writestr("sample/__init__.py", 'raise RuntimeError("must not execute package code")\n')
        wheel.writestr("sample-1.dist-info/METADATA", "Metadata-Version: 2.1\nName: sample\nVersion: 1\nRequires-Dist: dependency==1\n\nDescription\n")
        wheel.writestr("sample-1.dist-info/RECORD", "old record")
    spec = {"base_wheel": {"sha256": hashlib.sha256(base.read_bytes()).hexdigest()},
            "old_dist_info": "sample-1.dist-info", "new_dist_info": "sample-2.dist-info",
            "record": {"changes": {"Version: 1": "Version: 2", "Requires-Dist: dependency==1": "Requires-Dist: dependency==2"}},
            "result": {"filename": "sample-2-py3-none-any.whl"}}
    return base, spec


@pytest.mark.parametrize("headers", [[], ["Provides-Extra: cosmos3"]])
def test_metadata_only_derivation_is_reproducible_and_headers_are_explicit(tmp_path, headers):
    base, spec = fixture(tmp_path)
    spec["metadata_header_insertions"] = headers
    first = builder.build_metadata_wheel(spec, base, tmp_path / "first")
    spec["result"]["sha256"] = hashlib.sha256(first.read_bytes()).hexdigest()
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    second = builder.rebuild(path, base, tmp_path / "second")
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(base) as original, zipfile.ZipFile(second) as derived:
        assert original.read("sample/__init__.py") == derived.read("sample/__init__.py")
        metadata = derived.read("sample-2.dist-info/METADATA").decode()
        assert "Version: 2\n" in metadata and "Requires-Dist: dependency==2\n" in metadata
        assert ("Provides-Extra: cosmos3\n" in metadata) == bool(headers)


@pytest.mark.parametrize("defect", ["base_hash", "output_hash", "source_change", "header_injection"])
def test_invalid_metadata_derivation_never_qualifies(tmp_path, defect):
    base, spec = fixture(tmp_path)
    spec["result"]["sha256"] = "0" * 64
    if defect == "base_hash":
        spec["base_wheel"]["sha256"] = "0" * 64
    elif defect == "source_change":
        spec["record"]["changes"] = {"Name: sample": "Name: other"}
    elif defect == "header_injection":
        spec["metadata_header_insertions"] = ["Provides-Extra: cosmos3\nName: other"]
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    with pytest.raises(ValueError):
        builder.rebuild(path, base, tmp_path / "output")
