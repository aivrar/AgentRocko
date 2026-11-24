"""Retain an independently qualified Windows replacement proof on Linux.

Run after normal app shutdown and Windows plan preparation, before guardian
arming. The host supplies the exact prepared record file hash. Linux validates
the complete candidate and old state and owns its journal locking and fsync.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from agent_rocko.bounded_json import loads_bounded_json, read_bounded_bytes
from agent_rocko.installed_product_replacement import load_native_active_build_id
from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from agent_rocko.rootfs_component_lifecycle import MAX_ROOTFS_LIFECYCLE_JSON_BYTES, RootfsComponentLifecycleAuthority
from agent_rocko.shared_dependency_graph import SharedPythonGraph


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True, type=Path)
    parser.add_argument("--record-file-sha256", required=True)
    parser.add_argument("--candidate-root", required=True, type=Path)
    parser.add_argument("--install-root", required=True, type=Path)
    parser.add_argument("--repository-root", required=True, type=Path)
    parser.add_argument("--state-root", type=Path, default=Path("/var/lib/agent-rocko"))
    args = parser.parse_args()
    if sys.platform != "linux" or sys.executable != "/usr/local/bin/python3.14" or sys.prefix != sys.base_prefix:
        raise RuntimeError("proof registration requires direct Linux AR Python")
    if args.record.is_symlink() or not args.record.is_file():
        raise ValueError("handoff record must be a regular file")
    payload = read_bounded_bytes(args.record, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES)
    if hashlib.sha256(payload).hexdigest() != args.record_file_sha256:
        raise ValueError("handoff record bytes differ from the host hash")
    record = loads_bounded_json(payload, max_bytes=MAX_ROOTFS_LIFECYCLE_JSON_BYTES)
    identity = Path("/etc/agent-rocko-build-id")
    if identity.is_symlink() or not identity.is_file():
        raise ValueError("installed build identity must be a regular file")
    catalog = load_optional_component_catalog(args.repository_root / "config/product/optional-components.json")
    graph_value = json.loads((args.repository_root / "config/product/shared-python-graph.json").read_bytes())
    authority = RootfsComponentLifecycleAuthority(
        OptionalComponentStateAuthority(args.state_root, catalog=catalog),
        shared_python_graph=SharedPythonGraph(graph_value), replacement_authority=None,
        active_build_id_provider=lambda: load_native_active_build_id(args.install_root / "guardian-state/active.guard"),
        installed_build_id_provider=lambda: read_bounded_bytes(identity, max_bytes=257).decode("ascii").strip(),
        journal_root=args.state_root / "rootfs-lifecycle", repository_root=args.repository_root,
    )
    result = authority.register_retained_handoff(
        record, expected_record_sha256=record["record_sha256"], local_candidate_root=args.candidate_root,
    )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
