"""Create the exact optional-rootfs receipt for the fixed portable builder."""

from __future__ import annotations

import argparse
import base64
import json
import os
import stat
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from agent_rocko.rootfs_component_lifecycle import (
    MAX_ROOTFS_LIFECYCLE_JSON_BYTES,
    create_portable_rootfs_build_receipt,
    validate_portable_rootfs_build_request,
)


def _load(path: Path) -> Mapping[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("rootfs build request must be a real file")
    if not 1 <= path.stat().st_size <= MAX_ROOTFS_LIFECYCLE_JSON_BYTES:
        raise RuntimeError("rootfs build request exceeds its byte bound")
    payload = path.read_bytes()
    value = json.loads(payload)
    return validate_portable_rootfs_build_request(value)


def _write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise RuntimeError("build receipt parent must be a real directory")
    if path.exists() or path.is_symlink():
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise RuntimeError("build receipt target must be a regular file")
    payload = (
        json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hash one completed fixed Agent Rocko portable candidate"
    )
    parser.add_argument("--build-request", required=True, type=Path)
    parser.add_argument("--candidate-root", required=True, type=Path)
    parser.add_argument("--receipt-candidate-root-base64", required=True)
    parser.add_argument("--receipt", required=True, type=Path)
    args = parser.parse_args(argv)
    request = _load(args.build_request)
    try:
        receipt_candidate_root = base64.b64decode(
            args.receipt_candidate_root_base64, validate=True
        ).decode("utf-8")
    except (UnicodeError, ValueError) as error:
        raise RuntimeError("receipt candidate root encoding is invalid") from error
    receipt = create_portable_rootfs_build_receipt(
        request,
        candidate_root=args.candidate_root,
        receipt_candidate_root=receipt_candidate_root,
        built_at_ns=time.time_ns(),
    )
    _write(args.receipt, receipt)
    print(json.dumps(receipt, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
