"""Bounded requests for native guardian-owned installed-product replacement.

The replaceable product may describe and stage an exact portable envelope, but
only the independent native Windows guardian may stop the host runtime, switch
the installed files, verify readiness, roll back, or enter safe mode.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .operation_debug_log import OperationDebugLog


INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION = 1
MAX_INSTALLED_PRODUCT_FILE_BYTES = 64 * 1024 * 1024 * 1024
MAX_INSTALLED_PRODUCT_HANDOFF_BYTES = 64 * 1024
MAX_INSTALLED_PRODUCT_PLAN_BYTES = 128 * 1024
MAX_INSTALLED_PRODUCT_REQUEST_BYTES = 256 * 1024
INSTALLED_PRODUCT_ENVELOPE_PATHS = (
    "AgentRockoRuntime.exe",
    "app.json",
    "artifact-manifest.json",
    "linux/rootfs.setup_hash",
    "linux/rootfs.tar.gz",
    "webview.dll",
)

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_ACTIVE_HEADER = "AGENT_ROCKO_GUARDIAN_ACTIVE\t1"
_PLAN_HEADER = "AGENT_ROCKO_GUARDIAN_PLAN\t1"


class InstalledProductReplacementError(RuntimeError):
    """The installed product replacement request could not be proven safe."""


class InstalledProductReplacementConflict(InstalledProductReplacementError):
    """A durable identity already belongs to different immutable input."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _sha256(value: Any, field: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError(f"{field} must be lowercase SHA-256")
    return value


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds its bound")
    return value


def _bounded_text(value: Any, field: str, *, maximum: int = 4096) -> str:
    if (
        not isinstance(value, str)
        or not value
        or "\0" in value
        or len(value.encode("utf-8")) > maximum
    ):
        raise ValueError(f"{field} must be bounded nonempty UTF-8 text")
    return value


def _canonical_json(value: Any, *, maximum: int) -> bytes:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(payload) > maximum:
        raise ValueError("installed-product JSON exceeds its byte limit")
    return payload


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise InstalledProductReplacementError(
            "installed-product state path cannot be a symlink"
        )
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


def _hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_INSTALLED_PRODUCT_FILE_BYTES:
                raise InstalledProductReplacementError(
                    "installed-product file exceeds its byte limit"
                )
            digest.update(chunk)
    return size, digest.hexdigest()


def _strict_fields(
    value: Mapping[str, Any], expected: set[str], field: str
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != expected:
        raise ValueError(f"{field} has an invalid shape")
    return value


@dataclass(frozen=True)
class InstalledProductFileIdentity:
    relative_path: str
    bytes: int
    sha256: str

    def __post_init__(self) -> None:
        if self.relative_path not in INSTALLED_PRODUCT_ENVELOPE_PATHS:
            raise ValueError("relative_path is not a replaceable envelope path")
        _positive(self.bytes, "bytes", maximum=MAX_INSTALLED_PRODUCT_FILE_BYTES)
        _sha256(self.sha256, "sha256")

    def as_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "bytes": self.bytes,
            "sha256": self.sha256,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> InstalledProductFileIdentity:
        fields = _strict_fields(
            value, {"relative_path", "bytes", "sha256"}, "file identity"
        )
        return cls(fields["relative_path"], fields["bytes"], fields["sha256"])


@dataclass(frozen=True)
class InstalledProductManifest:
    schema_version: int
    build_id: str
    files: tuple[InstalledProductFileIdentity, ...]

    def __post_init__(self) -> None:
        if self.schema_version != INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.build_id, "build_id")
        if not isinstance(self.files, tuple) or any(
            not isinstance(item, InstalledProductFileIdentity) for item in self.files
        ):
            raise TypeError("files must contain InstalledProductFileIdentity values")
        ordered = tuple(sorted(self.files, key=lambda item: item.relative_path))
        if tuple(item.relative_path for item in ordered) != INSTALLED_PRODUCT_ENVELOPE_PATHS:
            raise ValueError("manifest must contain each replaceable envelope file once")
        object.__setattr__(self, "files", ordered)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "build_id": self.build_id,
            "files": [item.as_dict() for item in self.files],
        }

    def sha256(self) -> str:
        return hashlib.sha256(
            _canonical_json(self.as_dict(), maximum=MAX_INSTALLED_PRODUCT_REQUEST_BYTES)
        ).hexdigest()

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> InstalledProductManifest:
        fields = _strict_fields(
            value, {"schema_version", "build_id", "files"}, "product manifest"
        )
        if isinstance(fields["files"], (str, bytes, bytearray)) or not isinstance(
            fields["files"], Sequence
        ):
            raise TypeError("files must be an array")
        return cls(
            fields["schema_version"],
            fields["build_id"],
            tuple(InstalledProductFileIdentity.from_dict(item) for item in fields["files"]),
        )


@dataclass(frozen=True)
class InstalledProductRecoveryHandoff:
    schema_version: int
    handoff_id: str
    operation_id: str
    checkpoint_id: str
    reason: str
    expected_build_id: str
    rollback_build_id: str
    nonce: str
    created_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in (
            "handoff_id",
            "operation_id",
            "checkpoint_id",
            "expected_build_id",
            "rollback_build_id",
            "nonce",
        ):
            _identifier(getattr(self, field), field)
        _bounded_text(self.reason, "reason", maximum=4096)
        _positive(self.created_at_ns, "created_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "handoff_id": self.handoff_id,
            "operation_id": self.operation_id,
            "checkpoint_id": self.checkpoint_id,
            "reason": self.reason,
            "expected_build_id": self.expected_build_id,
            "rollback_build_id": self.rollback_build_id,
            "nonce": self.nonce,
            "created_at_ns": self.created_at_ns,
        }

    def content(self) -> bytes:
        return _canonical_json(
            self.as_dict(), maximum=MAX_INSTALLED_PRODUCT_HANDOFF_BYTES
        )

    @classmethod
    def from_dict(
        cls, value: Mapping[str, Any]
    ) -> InstalledProductRecoveryHandoff:
        fields = _strict_fields(
            value,
            {
                "schema_version",
                "handoff_id",
                "operation_id",
                "checkpoint_id",
                "reason",
                "expected_build_id",
                "rollback_build_id",
                "nonce",
                "created_at_ns",
            },
            "recovery handoff",
        )
        return cls(**fields)


@dataclass(frozen=True)
class InstalledProductReplacementRequest:
    schema_version: int
    transaction_id: str
    guardian_id: str
    expected_active_build_id: str
    candidate_root: str
    candidate: InstalledProductManifest
    handoff: InstalledProductRecoveryHandoff
    health_host: str
    health_port: int
    health_timeout_ms: int
    max_restart_attempts: int
    requested_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        for field in (
            "transaction_id",
            "guardian_id",
            "expected_active_build_id",
        ):
            _identifier(getattr(self, field), field)
        if not isinstance(self.candidate, InstalledProductManifest):
            raise TypeError("candidate must be an InstalledProductManifest")
        if not isinstance(self.handoff, InstalledProductRecoveryHandoff):
            raise TypeError("handoff must be an InstalledProductRecoveryHandoff")
        if self.candidate.build_id != self.handoff.expected_build_id:
            raise ValueError("handoff expected build differs from candidate")
        if self.expected_active_build_id != self.handoff.rollback_build_id:
            raise ValueError("handoff rollback build differs from expected active build")
        candidate = Path(_bounded_text(self.candidate_root, "candidate_root"))
        if not candidate.is_absolute():
            raise ValueError("candidate_root must be absolute")
        if self.health_host != "127.0.0.1":
            raise ValueError("guardian health endpoint must be loopback")
        _positive(self.health_port, "health_port", maximum=65535)
        _positive(self.health_timeout_ms, "health_timeout_ms", maximum=900_000)
        _positive(self.max_restart_attempts, "max_restart_attempts", maximum=5)
        _positive(self.requested_at_ns, "requested_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "transaction_id": self.transaction_id,
            "guardian_id": self.guardian_id,
            "expected_active_build_id": self.expected_active_build_id,
            "candidate_root": self.candidate_root,
            "candidate": self.candidate.as_dict(),
            "handoff": self.handoff.as_dict(),
            "health_host": self.health_host,
            "health_port": self.health_port,
            "health_timeout_ms": self.health_timeout_ms,
            "max_restart_attempts": self.max_restart_attempts,
            "requested_at_ns": self.requested_at_ns,
        }

    def sha256(self) -> str:
        return hashlib.sha256(
            _canonical_json(self.as_dict(), maximum=MAX_INSTALLED_PRODUCT_REQUEST_BYTES)
        ).hexdigest()


@dataclass(frozen=True)
class InstalledProductReplacementApproval:
    approval_id: str
    request_sha256: str
    approved_by: str
    granted_at_ns: int
    expires_at_ns: int

    def __post_init__(self) -> None:
        _identifier(self.approval_id, "approval_id")
        _sha256(self.request_sha256, "request_sha256")
        _identifier(self.approved_by, "approved_by")
        _positive(self.granted_at_ns, "granted_at_ns")
        _positive(self.expires_at_ns, "expires_at_ns")
        if self.expires_at_ns <= self.granted_at_ns:
            raise ValueError("approval expiry must follow grant time")


@dataclass(frozen=True)
class PreparedInstalledProductReplacement:
    transaction_id: str
    request_sha256: str
    plan_sha256: str
    request_path: str
    plan_path: str
    handoff_path: str
    promotion_performed: bool = False

    def __post_init__(self) -> None:
        _identifier(self.transaction_id, "transaction_id")
        _sha256(self.request_sha256, "request_sha256")
        _sha256(self.plan_sha256, "plan_sha256")
        for field in ("request_path", "plan_path", "handoff_path"):
            if not Path(_bounded_text(getattr(self, field), field)).is_absolute():
                raise ValueError(f"{field} must be absolute")
        if self.promotion_performed is not False:
            raise ValueError("request preparation cannot perform promotion")

    def as_dict(self) -> dict[str, Any]:
        return {
            "transaction_id": self.transaction_id,
            "request_sha256": self.request_sha256,
            "plan_sha256": self.plan_sha256,
            "request_path": self.request_path,
            "plan_path": self.plan_path,
            "handoff_path": self.handoff_path,
            "promotion_performed": self.promotion_performed,
        }


def inspect_installed_product_manifest(
    root: str | Path, *, build_id: str
) -> InstalledProductManifest:
    """Hash the exact replaceable portable envelope without following links."""

    build_id = _identifier(build_id, "build_id")
    product_root = Path(os.path.abspath(os.fspath(root)))
    if product_root.is_symlink() or not product_root.is_dir():
        raise InstalledProductReplacementError("product root must be a real directory")
    resolved_root = product_root.resolve(strict=True)
    files = []
    for relative_path in INSTALLED_PRODUCT_ENVELOPE_PATHS:
        target = product_root / Path(relative_path)
        if target.is_symlink() or not target.is_file():
            raise InstalledProductReplacementError(
                f"product envelope file is missing or unsafe: {relative_path}"
            )
        resolved = target.resolve(strict=True)
        if resolved_root not in resolved.parents:
            raise InstalledProductReplacementError("product envelope escaped its root")
        size, digest = _hash_file(target)
        files.append(InstalledProductFileIdentity(relative_path, size, digest))
    return InstalledProductManifest(
        INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION, build_id, tuple(files)
    )


def load_native_active_build_id(path: str | Path) -> str:
    """Read only the strict native active-state build identity."""

    payload = read_bounded_bytes(path, max_bytes=MAX_INSTALLED_PRODUCT_PLAN_BYTES)
    try:
        lines = payload.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise InstalledProductReplacementError(
            "native active state must be UTF-8"
        ) from error
    if not lines or lines[0] != _ACTIVE_HEADER:
        raise InstalledProductReplacementError("native active state header is invalid")
    values: dict[str, str] = {}
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) == 2 and parts[0] in {
            "build_id",
            "activated_at_ns",
            "health_host",
            "health_port",
            "health_timeout_ms",
            "max_restart_attempts",
        }:
            if parts[0] in values:
                raise InstalledProductReplacementError(
                    "native active state contains a duplicate field"
                )
            values[parts[0]] = parts[1]
        elif len(parts) == 4 and parts[0] == "file":
            continue
        else:
            raise InstalledProductReplacementError(
                "native active state contains an invalid record"
            )
    if set(values) != {
        "build_id",
        "activated_at_ns",
        "health_host",
        "health_port",
        "health_timeout_ms",
        "max_restart_attempts",
    }:
        raise InstalledProductReplacementError("native active state is incomplete")
    _positive(int(values["activated_at_ns"]), "activated_at_ns")
    if values["health_host"] != "127.0.0.1":
        raise InstalledProductReplacementError("native active health host is invalid")
    _positive(int(values["health_port"]), "health_port", maximum=65535)
    _positive(
        int(values["health_timeout_ms"]),
        "health_timeout_ms",
        maximum=900_000,
    )
    _positive(
        int(values["max_restart_attempts"]),
        "max_restart_attempts",
        maximum=5,
    )
    return _identifier(values["build_id"], "active build_id")


class InstalledProductReplacementAuthority:
    """Prepare or arm one exact native plan; it never activates product files."""

    def __init__(
        self,
        install_root: str | Path,
        *,
        guardian_id: str,
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        self.install_root = Path(os.path.abspath(os.fspath(install_root)))
        if self.install_root.is_symlink() or not self.install_root.is_dir():
            raise InstalledProductReplacementError(
                "install_root must be a real directory"
            )
        self.guardian_id = _identifier(guardian_id, "guardian_id")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        self.operation_log = operation_log
        self.state_root = self.install_root / "guardian-state"
        self.request_root = self.state_root / "requests"
        for path in (self.state_root, self.request_root):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.is_symlink() or not path.is_dir():
                raise InstalledProductReplacementError(
                    "guardian state roots must be real directories"
                )

    def _emit(
        self,
        *,
        event_type: str,
        message: str,
        transaction_id: str,
        details: Mapping[str, Any],
        outcome: str,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level="INFO",
            event_type=event_type,
            component="installed_product.replacement",
            message=message,
            correlation={"transaction_id": transaction_id},
            details=details,
            outcome=outcome,
            durable=True,
        )

    def _assert_request(self, request: InstalledProductReplacementRequest) -> Path:
        if not isinstance(request, InstalledProductReplacementRequest):
            raise TypeError("request must be an InstalledProductReplacementRequest")
        if request.guardian_id != self.guardian_id:
            raise InstalledProductReplacementError("request targets another guardian")
        active = load_native_active_build_id(self.state_root / "active.guard")
        if active != request.expected_active_build_id:
            raise InstalledProductReplacementConflict(
                "active installed build changed after request creation"
            )
        candidate_root = Path(request.candidate_root).resolve(strict=True)
        if candidate_root.is_symlink() or not candidate_root.is_dir():
            raise InstalledProductReplacementError(
                "candidate_root must be a real directory"
            )
        observed = inspect_installed_product_manifest(
            candidate_root, build_id=request.candidate.build_id
        )
        if observed != request.candidate:
            raise InstalledProductReplacementConflict(
                "candidate envelope changed after request creation"
            )
        if candidate_root.drive.casefold() != self.install_root.resolve().drive.casefold():
            raise InstalledProductReplacementError(
                "candidate and install roots must share one filesystem volume"
            )
        return candidate_root

    @staticmethod
    def _assert_approval(
        request: InstalledProductReplacementRequest,
        approval: InstalledProductReplacementApproval,
        *,
        observed_at_ns: int,
    ) -> None:
        if not isinstance(approval, InstalledProductReplacementApproval):
            raise TypeError("approval must be an InstalledProductReplacementApproval")
        _positive(observed_at_ns, "observed_at_ns")
        if approval.request_sha256 != request.sha256():
            raise InstalledProductReplacementError(
                "approval does not bind the exact replacement request"
            )
        if not approval.granted_at_ns <= observed_at_ns < approval.expires_at_ns:
            raise InstalledProductReplacementError("replacement approval is not active")

    def _plan_content(
        self,
        request: InstalledProductReplacementRequest,
        *,
        candidate_root: Path,
        handoff_path: Path,
        handoff_content: bytes,
    ) -> bytes:
        rows = [
            _PLAN_HEADER,
            f"transaction_id\t{request.transaction_id}",
            f"guardian_id\t{request.guardian_id}",
            f"request_sha256\t{request.sha256()}",
            f"expected_active_build_id\t{request.expected_active_build_id}",
            f"candidate_build_id\t{request.candidate.build_id}",
            f"candidate_root\t{candidate_root}",
            f"operation_id\t{request.handoff.operation_id}",
            f"checkpoint_id\t{request.handoff.checkpoint_id}",
            f"created_at_ns\t{request.requested_at_ns}",
            f"health_host\t{request.health_host}",
            f"health_port\t{request.health_port}",
            f"health_timeout_ms\t{request.health_timeout_ms}",
            f"max_restart_attempts\t{request.max_restart_attempts}",
            f"handoff_path\t{handoff_path}",
            f"handoff_bytes\t{len(handoff_content)}",
            f"handoff_sha256\t{hashlib.sha256(handoff_content).hexdigest()}",
        ]
        rows.extend(
            f"file\t{item.relative_path}\t{item.bytes}\t{item.sha256}"
            for item in request.candidate.files
        )
        payload = ("\n".join(rows) + "\n").encode("utf-8")
        if len(payload) > MAX_INSTALLED_PRODUCT_PLAN_BYTES:
            raise InstalledProductReplacementError(
                "native guardian plan exceeds its byte limit"
            )
        return payload

    def prepare(
        self,
        request: InstalledProductReplacementRequest,
        approval: InstalledProductReplacementApproval,
        *,
        observed_at_ns: int,
    ) -> PreparedInstalledProductReplacement:
        candidate_root = self._assert_request(request)
        self._assert_approval(request, approval, observed_at_ns=observed_at_ns)
        request_sha256 = request.sha256()
        token = hashlib.sha256(request.transaction_id.encode("utf-8")).hexdigest()
        root = self.request_root / token
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if root.is_symlink() or not root.is_dir():
            raise InstalledProductReplacementError("request root must be real")
        request_path = root / "request.json"
        handoff_path = root / "recovery-handoff.json"
        plan_path = root / "replacement.guard"
        request_content = _canonical_json(
            request.as_dict(), maximum=MAX_INSTALLED_PRODUCT_REQUEST_BYTES
        )
        handoff_content = request.handoff.content()
        plan_content = self._plan_content(
            request,
            candidate_root=candidate_root,
            handoff_path=handoff_path,
            handoff_content=handoff_content,
        )
        expected = {
            request_path: request_content,
            handoff_path: handoff_content,
            plan_path: plan_content,
        }
        for path, content in expected.items():
            if path.exists():
                if (
                    path.is_symlink()
                    or not path.is_file()
                    or path.stat().st_size != len(content)
                    or path.read_bytes() != content
                ):
                    raise InstalledProductReplacementConflict(
                        "transaction identity already belongs to different input"
                    )
            else:
                _atomic_write_bytes(path, content)
        prepared = PreparedInstalledProductReplacement(
            request.transaction_id,
            request_sha256,
            hashlib.sha256(plan_content).hexdigest(),
            str(request_path),
            str(plan_path),
            str(handoff_path),
        )
        self._emit(
            event_type="installed_product.replacement.prepared",
            message="Prepared an exact native-guardian replacement plan.",
            transaction_id=request.transaction_id,
            details={
                "request_sha256": prepared.request_sha256,
                "plan_sha256": prepared.plan_sha256,
                "candidate_build_id": request.candidate.build_id,
                "file_count": len(request.candidate.files),
                "approval_id": approval.approval_id,
                "promotion_performed": False,
            },
            outcome="prepared",
        )
        return prepared

    def arm(self, prepared: PreparedInstalledProductReplacement) -> Path:
        """Atomically publish an already prepared plan for the native guardian."""

        if not isinstance(prepared, PreparedInstalledProductReplacement):
            raise TypeError("prepared must be a PreparedInstalledProductReplacement")
        plan_path = Path(prepared.plan_path).resolve(strict=True)
        request_root = self.request_root.resolve(strict=True)
        if request_root not in plan_path.parents or plan_path.is_symlink():
            raise InstalledProductReplacementError("prepared plan escaped request state")
        content = read_bounded_bytes(
            plan_path, max_bytes=MAX_INSTALLED_PRODUCT_PLAN_BYTES
        )
        if hashlib.sha256(content).hexdigest() != prepared.plan_sha256:
            raise InstalledProductReplacementConflict("prepared native plan changed")
        pending = self.state_root / "pending.guard"
        if pending.exists():
            if pending.is_symlink() or pending.read_bytes() != content:
                raise InstalledProductReplacementConflict(
                    "another replacement plan is already armed"
                )
        else:
            _atomic_write_bytes(pending, content)
        self._emit(
            event_type="installed_product.replacement.armed",
            message="Published an exact plan to the independent native guardian.",
            transaction_id=prepared.transaction_id,
            details={
                "request_sha256": prepared.request_sha256,
                "plan_sha256": prepared.plan_sha256,
                "pending_path": str(pending),
                "promotion_performed": False,
            },
            outcome="armed",
        )
        return pending


def load_installed_product_replacement_request(
    path: str | Path,
) -> InstalledProductReplacementRequest:
    value = loads_bounded_json(
        read_bounded_bytes(path, max_bytes=MAX_INSTALLED_PRODUCT_REQUEST_BYTES),
        max_bytes=MAX_INSTALLED_PRODUCT_REQUEST_BYTES,
    )
    if not isinstance(value, Mapping):
        raise ValueError("replacement request must be an object")
    fields = _strict_fields(
        value,
        {
            "schema_version",
            "transaction_id",
            "guardian_id",
            "expected_active_build_id",
            "candidate_root",
            "candidate",
            "handoff",
            "health_host",
            "health_port",
            "health_timeout_ms",
            "max_restart_attempts",
            "requested_at_ns",
        },
        "replacement request",
    )
    return InstalledProductReplacementRequest(
        schema_version=fields["schema_version"],
        transaction_id=fields["transaction_id"],
        guardian_id=fields["guardian_id"],
        expected_active_build_id=fields["expected_active_build_id"],
        candidate_root=fields["candidate_root"],
        candidate=InstalledProductManifest.from_dict(fields["candidate"]),
        handoff=InstalledProductRecoveryHandoff.from_dict(fields["handoff"]),
        health_host=fields["health_host"],
        health_port=fields["health_port"],
        health_timeout_ms=fields["health_timeout_ms"],
        max_restart_attempts=fields["max_restart_attempts"],
        requested_at_ns=fields["requested_at_ns"],
    )


__all__ = [
    "INSTALLED_PRODUCT_ENVELOPE_PATHS",
    "INSTALLED_PRODUCT_REPLACEMENT_SCHEMA_VERSION",
    "MAX_INSTALLED_PRODUCT_FILE_BYTES",
    "MAX_INSTALLED_PRODUCT_HANDOFF_BYTES",
    "MAX_INSTALLED_PRODUCT_PLAN_BYTES",
    "MAX_INSTALLED_PRODUCT_REQUEST_BYTES",
    "InstalledProductFileIdentity",
    "InstalledProductManifest",
    "InstalledProductRecoveryHandoff",
    "InstalledProductReplacementApproval",
    "InstalledProductReplacementAuthority",
    "InstalledProductReplacementConflict",
    "InstalledProductReplacementError",
    "InstalledProductReplacementRequest",
    "PreparedInstalledProductReplacement",
    "inspect_installed_product_manifest",
    "load_installed_product_replacement_request",
    "load_native_active_build_id",
]
