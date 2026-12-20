"""Hash-verified, fail-closed staging for preserved Comfy custom nodes.

The donor payload is product source, not an installed component.  It may be
inspected in every build, but it cannot be staged into a Comfy checkout until
the manifest explicitly records that the checkout, shared Python graph, and
AR ingress adaptation have been qualified together.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any


COMFY_CUSTOM_NODE_PAYLOAD_SCHEMA_VERSION = 1
COMFY_CUSTOM_NODE_PAYLOAD_MANIFEST = Path(
    "config/product/comfy-custom-node-payload.json"
)
_ACTIVATABLE_STATUS = "qualified"
_MAX_MANIFEST_BYTES = 1024 * 1024
_MAX_PAYLOAD_FILES = 256
_MAX_PAYLOAD_BYTES = 16 * 1024 * 1024
_QUALIFICATION_FILES = (
    "config/product/comfy-source-transfer.json",
    "packaging/linux/requirements/qualified-comfy-stack-cp314.lock",
)


class ComfyCustomNodePayloadError(RuntimeError):
    """The preserved custom-node payload failed a bounded staging check."""


class ComfyCustomNodePayloadNotQualified(ComfyCustomNodePayloadError):
    """The preserved payload is intentionally not activatable yet."""


def _safe_relative(value: Any, field: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ComfyCustomNodePayloadError(f"{field} is invalid")
    pure = PurePosixPath(value)
    if (
        pure.is_absolute()
        or not pure.parts
        or any(part in {"", ".", ".."} or ":" in part for part in pure.parts)
    ):
        raise ComfyCustomNodePayloadError(f"{field} is unsafe")
    return pure


def _repository_root() -> Path:
    source_tree = Path(__file__).resolve().parents[2]
    configured = os.environ.get("AR_INSTALLED_SOURCE")
    candidates = (
        *((Path(configured),) if configured else ()),
        source_tree,
        Path("/usr/local/share/agent-rocko/source"),
    )
    for candidate in candidates:
        if candidate.is_symlink():
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except FileNotFoundError:
            continue
        if (
            stat.S_ISDIR(resolved.lstat().st_mode)
            and (resolved / COMFY_CUSTOM_NODE_PAYLOAD_MANIFEST).is_file()
            and (resolved / "engines/comfy/preserved/omni_bridge").is_dir()
        ):
            return resolved
    return source_tree


def _manifest_path(path: str | Path | None) -> Path:
    candidate = (
        _repository_root() / COMFY_CUSTOM_NODE_PAYLOAD_MANIFEST
        if path is None
        else Path(path)
    )
    if candidate.is_symlink():
        raise ComfyCustomNodePayloadError("payload manifest must not be a symlink")
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ComfyCustomNodePayloadError("payload manifest is missing") from exc
    if not stat.S_ISREG(resolved.lstat().st_mode):
        raise ComfyCustomNodePayloadError("payload manifest must be a regular file")
    if resolved.stat().st_size > _MAX_MANIFEST_BYTES:
        raise ComfyCustomNodePayloadError("payload manifest exceeds its byte limit")
    return resolved


def _load_manifest(path: str | Path | None = None) -> dict[str, Any]:
    manifest_path = _manifest_path(path)
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError, OSError) as exc:
        raise ComfyCustomNodePayloadError("payload manifest is invalid JSON") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ComfyCustomNodePayloadError("payload manifest schema is unsupported")
    if value.get("payload_id") != "comfy.custom_nodes.omni_bridge":
        raise ComfyCustomNodePayloadError("payload identity is unsupported")
    _safe_relative(value.get("preserved_root"), "preserved_root")
    _safe_relative(value.get("target_relative_path"), "target_relative_path")
    if value.get("preserved_root") != "engines/comfy/preserved/omni_bridge":
        raise ComfyCustomNodePayloadError("preserved payload root is unsupported")
    if value.get("target_relative_path") != "custom_nodes/omni_bridge":
        raise ComfyCustomNodePayloadError("payload target is unsupported")
    files = value.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= _MAX_PAYLOAD_FILES:
        raise ComfyCustomNodePayloadError("payload file inventory is invalid")
    seen: set[str] = set()
    total = 0
    for row in files:
        if not isinstance(row, Mapping):
            raise ComfyCustomNodePayloadError("payload file record is invalid")
        relative = row.get("path")
        size = row.get("bytes")
        digest = row.get("sha256")
        _safe_relative(relative, "payload path")
        if relative in seen:
            raise ComfyCustomNodePayloadError("payload path is unsafe or duplicated")
        if isinstance(size, bool) or not isinstance(size, int) or size < 1:
            raise ComfyCustomNodePayloadError("payload byte count is invalid")
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise ComfyCustomNodePayloadError("payload digest is invalid")
        total += size
        seen.add(relative)
    if total > _MAX_PAYLOAD_BYTES:
        raise ComfyCustomNodePayloadError("payload exceeds its aggregate byte limit")
    blockers = value.get("activation_blockers")
    if not isinstance(blockers, list) or any(
        not isinstance(item, str) or not item for item in blockers
    ):
        raise ComfyCustomNodePayloadError("activation blockers are invalid")
    if value.get("activation_status") not in {"preserved-unbound", _ACTIVATABLE_STATUS}:
        raise ComfyCustomNodePayloadError("activation status is unsupported")
    if value["activation_status"] == _ACTIVATABLE_STATUS:
        if blockers:
            raise ComfyCustomNodePayloadError("qualified payload still has activation blockers")
        basis = value.get("qualification_basis")
        if not isinstance(basis, dict) or set(basis) != set(_QUALIFICATION_FILES):
            raise ComfyCustomNodePayloadError("payload qualification basis is incomplete")
        for digest in basis.values():
            if not isinstance(digest, str) or len(digest) != 64 or any(
                character not in "0123456789abcdef" for character in digest
            ):
                raise ComfyCustomNodePayloadError("payload qualification digest is invalid")
    return value


def _payload_root(manifest: Mapping[str, Any], source_root: str | Path | None) -> Path:
    root = _repository_root() if source_root is None else Path(source_root)
    if root.is_symlink():
        raise ComfyCustomNodePayloadError("payload source root must not be a symlink")
    try:
        root = root.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ComfyCustomNodePayloadError("payload source root is missing") from exc
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ComfyCustomNodePayloadError("payload source root must be a directory")
    preserved = manifest.get("preserved_root")
    candidate = root.joinpath(*_safe_relative(preserved, "preserved_root").parts)
    if candidate.is_symlink():
        raise ComfyCustomNodePayloadError("preserved payload root must not be a symlink")
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ComfyCustomNodePayloadError("preserved payload root is missing") from exc
    if not resolved.is_relative_to(root) or not stat.S_ISDIR(resolved.lstat().st_mode):
        raise ComfyCustomNodePayloadError("preserved payload root must be a directory")
    return resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_comfy_custom_node_payload(
    *,
    manifest_path: str | Path | None = None,
    source_root: str | Path | None = None,
) -> dict[str, Any]:
    """Verify every preserved file and return content-safe inventory evidence."""

    manifest = _load_manifest(manifest_path)
    root = _payload_root(manifest, source_root)
    if manifest["activation_status"] == _ACTIVATABLE_STATUS:
        product_root = root.parents[3]
        for relative, digest in manifest["qualification_basis"].items():
            candidate = product_root / relative
            if (candidate.is_symlink() or not candidate.is_file()
                    or not candidate.resolve().is_relative_to(product_root)
                    or _sha256(candidate) != digest):
                raise ComfyCustomNodePayloadError(
                    f"payload qualification basis differs: {relative}"
                )
    expected = {str(row["path"]): row for row in manifest["files"]}
    observed: set[str] = set()
    total = 0
    for relative, row in expected.items():
        candidate = root.joinpath(*PurePosixPath(relative).parts)
        if candidate.is_symlink():
            raise ComfyCustomNodePayloadError(f"payload file is a symlink: {relative}")
        try:
            resolved = candidate.resolve(strict=True)
        except FileNotFoundError as exc:
            raise ComfyCustomNodePayloadError(
                f"payload file is missing: {relative}"
            ) from exc
        if not resolved.is_relative_to(root) or not stat.S_ISREG(resolved.lstat().st_mode):
            raise ComfyCustomNodePayloadError(f"payload file escaped its root: {relative}")
        size = resolved.stat().st_size
        if size != row["bytes"] or _sha256(resolved) != row["sha256"]:
            raise ComfyCustomNodePayloadError(f"payload file differs from lock: {relative}")
        observed.add(relative)
        total += size
    for candidate in root.rglob("*"):
        if candidate.is_symlink():
            raise ComfyCustomNodePayloadError("payload tree contains a symlink")
        if candidate.is_file():
            relative = candidate.relative_to(root).as_posix()
            if relative not in expected:
                raise ComfyCustomNodePayloadError(
                    f"payload tree contains an unlocked file: {relative}"
                )
    return {
        "schema_version": 1,
        "payload_id": manifest["payload_id"],
        "activation_status": manifest["activation_status"],
        "activation_blockers": list(manifest["activation_blockers"]),
        "file_count": len(observed),
        "payload_bytes": total,
        "verified": True,
        "activatable": manifest["activation_status"] == _ACTIVATABLE_STATUS,
        "shell_used": False,
        "network_used": False,
    }


def qualified_comfy_custom_node_directory(
    comfy_root: str | Path,
    *,
    source_root: str | Path,
    allow_managed_runtime: bool = False,
) -> Path | None:
    """Expose qualified bundled nodes without changing the upstream checkout.

    An external Comfy checkout keeps its own node set. Compatibility evidence
    for the bundled checkout must never activate nodes in an arbitrary override,
    while AR's own verified isolated ``omni.comfyui`` runtime explicitly opts in.
    """
    try:
        product_root = Path(source_root).resolve(strict=True)
    except FileNotFoundError as exc:
        raise ComfyCustomNodePayloadError(
            f"Comfy source root is missing: {source_root}"
        ) from exc
    if not allow_managed_runtime:
        try:
            resolved_comfy = Path(comfy_root).resolve(strict=True)
        except FileNotFoundError as exc:
            raise ComfyCustomNodePayloadError(
                f"Comfy checkout root is missing: {comfy_root}"
            ) from exc
        if resolved_comfy != product_root / "engines/comfy/upstream":
            return None
    evidence = verify_comfy_custom_node_payload(
        manifest_path=product_root / COMFY_CUSTOM_NODE_PAYLOAD_MANIFEST,
        source_root=product_root,
    )
    if not evidence["activatable"]:
        return None
    return product_root / "engines/comfy/preserved"


def plan_comfy_custom_node_payload(
    *,
    comfy_root: str | Path | None = None,
    manifest_path: str | Path | None = None,
    source_root: str | Path | None = None,
) -> dict[str, Any]:
    """Report preservation and activation truth without changing a checkout."""

    verified = verify_comfy_custom_node_payload(
        manifest_path=manifest_path, source_root=source_root
    )
    manifest = _load_manifest(manifest_path)
    target = None
    target_exists = False
    if comfy_root is not None:
        target = Path(comfy_root).joinpath(
            *_safe_relative(
                manifest["target_relative_path"], "target_relative_path"
            ).parts
        )
        target_exists = target.exists() or target.is_symlink()
    return {
        **verified,
        "target_present": target_exists,
        "target_relative_path": manifest["target_relative_path"],
        "would_mutate": False,
    }


def stage_comfy_custom_node_payload(
    comfy_root: str | Path,
    *,
    manifest_path: str | Path | None = None,
    source_root: str | Path | None = None,
) -> dict[str, Any]:
    """Atomically stage a qualified payload into one exact Comfy checkout.

    Unqualified manifests fail here. Activation requires a reviewed compatibility
    qualification with no remaining activation blockers.
    """

    evidence = verify_comfy_custom_node_payload(
        manifest_path=manifest_path, source_root=source_root
    )
    manifest = _load_manifest(manifest_path)
    if manifest["activation_status"] != _ACTIVATABLE_STATUS:
        raise ComfyCustomNodePayloadNotQualified(
            "Comfy custom-node payload is preserved but not qualified: "
            + ", ".join(manifest["activation_blockers"])
        )
    checkout = Path(comfy_root)
    if checkout.is_symlink():
        raise ComfyCustomNodePayloadError("Comfy checkout must not be a symlink")
    try:
        checkout = checkout.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ComfyCustomNodePayloadError("Comfy checkout is missing") from exc
    main_script = checkout / "main.py"
    if (
        not stat.S_ISDIR(checkout.lstat().st_mode)
        or main_script.is_symlink()
        or not main_script.is_file()
    ):
        raise ComfyCustomNodePayloadError("target is not a ComfyUI checkout")
    custom_nodes = checkout / "custom_nodes"
    custom_nodes.mkdir(mode=0o755, exist_ok=True)
    if custom_nodes.is_symlink() or not stat.S_ISDIR(custom_nodes.lstat().st_mode):
        raise ComfyCustomNodePayloadError("Comfy custom_nodes must be a real directory")
    source = _payload_root(manifest, source_root)
    target = custom_nodes / "omni_bridge"
    if target.exists() or target.is_symlink():
        raise ComfyCustomNodePayloadError(
            "Comfy target already exists; replacement requires a separate reviewed update"
        )
    temporary = Path(
        tempfile.mkdtemp(prefix=".agent-rocko-omni-bridge-", dir=custom_nodes)
    )
    try:
        for row in manifest["files"]:
            relative = PurePosixPath(row["path"])
            source_file = source.joinpath(*relative.parts)
            target_file = temporary.joinpath(*relative.parts)
            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_file, target_file, follow_symlinks=False)
            os.chmod(target_file, 0o644)
        receipt = {
            "schema_version": 1,
            "payload_id": manifest["payload_id"],
            "file_count": evidence["file_count"],
            "payload_bytes": evidence["payload_bytes"],
            "activation_status": manifest["activation_status"],
        }
        receipt_path = temporary / ".agent-rocko-payload.json"
        receipt_path.write_text(
            json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        os.chmod(receipt_path, 0o644)
        os.replace(temporary, target)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return {**evidence, "staged": True, "target_relative_path": "custom_nodes/omni_bridge"}


__all__ = [
    "COMFY_CUSTOM_NODE_PAYLOAD_MANIFEST",
    "COMFY_CUSTOM_NODE_PAYLOAD_SCHEMA_VERSION",
    "ComfyCustomNodePayloadError",
    "ComfyCustomNodePayloadNotQualified",
    "plan_comfy_custom_node_payload",
    "qualified_comfy_custom_node_directory",
    "stage_comfy_custom_node_payload",
    "verify_comfy_custom_node_payload",
]
