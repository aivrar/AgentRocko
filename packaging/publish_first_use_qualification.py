"""Add a genuine final-image proof sidecar to an already qualified portable folder.

Run with the qualified source's src directory on PYTHONPATH. The image and its
artifact manifest remain unchanged; the resulting sibling JSON must travel
with that exact portable folder for a fresh component-state installation.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
import time

from portable_inventory import publish_copy_inventory

from agent_rocko.first_use_qualification import publish_first_use_qualification
from agent_rocko.bounded_json import loads_bounded_json, read_bounded_bytes
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.product_source import resolve_product_source_root
from agent_rocko.rootfs_component_lifecycle import (
    MAX_ROOTFS_LIFECYCLE_JSON_BYTES, RootfsComponentLifecycleAuthority,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph


def read(path: Path) -> dict:
    if not path.is_absolute() or any(parent.is_symlink() for parent in (path, *path.parents)) or not path.is_file():
        raise RuntimeError("publication input must be a real absolute file")
    return loads_bounded_json(read_bounded_bytes(path, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES),
                              max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-generation", type=Path, required=True)
    parser.add_argument("--qualification-evidence", type=Path, required=True)
    args = parser.parse_args()
    candidate = args.candidate_generation.absolute()
    request = read(candidate / "rootfs-component-build-request.json")
    receipt = read(candidate / "rootfs-component-build-receipt.json")
    evidence = read(args.qualification_evidence.absolute())
    with tempfile.TemporaryDirectory(prefix="ar-first-use-publication-") as temporary:
        # This temporary authority only validates the catalog, exact envelope
        # and independent qualification. It observes or mutates no installation.
        authority = RootfsComponentLifecycleAuthority(
            OptionalComponentStateAuthority(Path(temporary) / "state"),
            shared_python_graph=SharedPythonGraph(), replacement_authority=None,
            active_build_id_provider=lambda: receipt["candidate_build_id"],
            installed_build_id_provider=lambda: receipt["candidate_build_id"],
            journal_root=Path(temporary) / "journal", repository_root=resolve_product_source_root(),
        )
        sidecar = authority.create_first_use_qualification(
            request, receipt, evidence, published_at_ns=time.time_ns(), local_candidate_root=candidate,
        )
        path = publish_first_use_qualification(candidate, sidecar)
    try:
        inventory = publish_copy_inventory(candidate, sidecar)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    print(json.dumps({"copy_inventory": str(inventory) if inventory else None, "sidecar": str(path), "sidecar_sha256": sidecar["sidecar_sha256"],
                      "candidate_build_id": receipt["candidate_build_id"], "image_modified": False,
                      "component_state_projected": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
