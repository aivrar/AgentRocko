"""Closed candidate-only command/test tools under H1, H2, H3, and H4."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .global_resource_broker import GlobalResourceBrokerError
from .mediated_tool_contracts import (
    MAX_MEDIATED_TOOL_RESULT_BYTES,
    MediatedToolContext,
    MediatedToolDefinition,
)
from .operation_debug_log import OperationDebugLog
from .resource_contracts import ResourceVector
from .resource_governed_native_process import (
    ResourceGovernedNativeProcessResult,
    ResourceGovernedNativeProcessRunner,
)
from .self_build_qualification import SelfBuildQualificationSpec
from .self_build_workspace import (
    SelfBuildWorkspaceAssembler,
    SelfBuildWorkspaceIntegrityError,
)


REVIEWED_CANDIDATE_COMMAND_SCHEMA_VERSION = 1
MAX_REVIEWED_CANDIDATE_COMMANDS = 64
MAX_REVIEWED_COMMAND_CATALOG_BYTES = 32 * 1024
MAX_REVIEWED_COMMAND_DESCRIPTION_CHARS = 1024
MAX_REVIEWED_COMMAND_OUTPUT_PREVIEW_BYTES = 16 * 1024

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_VERSION = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z._+-]{0,63}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_SCALAR_RESOURCE_FIELDS = (
    "cpu_millicores",
    "ram_bytes",
    "process_slots",
    "io_read_bytes_per_second",
    "io_write_bytes_per_second",
    "network_receive_bytes_per_second",
    "network_send_bytes_per_second",
)


class MediatedCandidateCommandError(RuntimeError):
    """A reviewed candidate command failed its closed execution boundary."""


def _canonical_json(value: Any) -> bytes:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return encoded


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{field} is invalid")
    return value


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _required_resources_fit(required: ResourceVector, available: ResourceVector) -> bool:
    if any(
        getattr(required, field) > getattr(available, field)
        for field in _SCALAR_RESOURCE_FIELDS
    ):
        return False
    if any(
        amount > available.vram_bytes_by_device.get(device, 0)
        for device, amount in required.vram_bytes_by_device.items()
    ):
        return False
    return not any(
        amount > available.provider_slots_by_provider.get(provider, 0)
        for provider, amount in required.provider_slots_by_provider.items()
    )


def _safe_output_preview(payload: bytes, maximum: int) -> str:
    text = payload[:maximum].decode("utf-8", errors="replace")
    return "".join(
        character
        if character in {"\n", "\r", "\t"} or ord(character) >= 32
        else "\ufffd"
        for character in text
    )


@dataclass(frozen=True)
class ReviewedCandidateCommand:
    """One exact host-reviewed candidate command and its resource floor."""

    schema_version: int
    command_id: str
    version: str
    description: str
    spec: SelfBuildQualificationSpec
    required_resources: ResourceVector
    output_preview_bytes: int = MAX_REVIEWED_COMMAND_OUTPUT_PREVIEW_BYTES

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != REVIEWED_CANDIDATE_COMMAND_SCHEMA_VERSION:
            raise ValueError("schema_version is unsupported")
        _identifier(self.command_id, "command_id")
        if not isinstance(self.version, str) or _VERSION.fullmatch(self.version) is None:
            raise ValueError("version is invalid")
        if (
            not isinstance(self.description, str)
            or not self.description
            or len(self.description) > MAX_REVIEWED_COMMAND_DESCRIPTION_CHARS
        ):
            raise ValueError("description is outside its bound")
        if not isinstance(self.spec, SelfBuildQualificationSpec):
            raise TypeError("spec must be a SelfBuildQualificationSpec")
        if self.spec.check_id != self.command_id:
            raise ValueError("command_id must equal the reviewed check_id")
        if not isinstance(self.required_resources, ResourceVector):
            raise TypeError("required_resources must be a ResourceVector")
        if self.required_resources.process_slots < 1:
            raise ValueError("reviewed command requires at least one process slot")
        if (
            isinstance(self.output_preview_bytes, bool)
            or not isinstance(self.output_preview_bytes, int)
            or not 1 <= self.output_preview_bytes <= MAX_REVIEWED_COMMAND_OUTPUT_PREVIEW_BYTES
        ):
            raise ValueError("output_preview_bytes is outside its bound")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "version": self.version,
            "description": self.description,
            "spec": self.spec.as_dict(),
            "required_resources": self.required_resources.as_dict(),
            "output_preview_bytes": self.output_preview_bytes,
        }

    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True)
class ReviewedExecutableIdentity:
    executable_id: str
    path: str
    size_bytes: int
    sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "executable_id": self.executable_id,
            "path": self.path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
        }


class ReviewedCandidateCommandCatalog:
    """Immutable content-addressed set of closed command identities."""

    def __init__(self, commands: Sequence[ReviewedCandidateCommand]) -> None:
        if isinstance(commands, (str, bytes, bytearray)) or not isinstance(
            commands, Sequence
        ):
            raise TypeError("commands must be a sequence")
        normalized = tuple(sorted(commands, key=lambda item: item.command_id))
        if not 1 <= len(normalized) <= MAX_REVIEWED_CANDIDATE_COMMANDS:
            raise ValueError("reviewed command count is outside its bound")
        if any(not isinstance(item, ReviewedCandidateCommand) for item in normalized):
            raise TypeError("commands contains an invalid entry")
        if len({item.command_id for item in normalized}) != len(normalized):
            raise ValueError("reviewed command IDs must be unique")
        manifest = {
            "schema_version": REVIEWED_CANDIDATE_COMMAND_SCHEMA_VERSION,
            "commands": [item.as_dict() for item in normalized],
        }
        encoded = _canonical_json(manifest)
        if len(encoded) > MAX_REVIEWED_COMMAND_CATALOG_BYTES:
            raise ValueError("reviewed command catalog exceeds its byte bound")
        self._commands = normalized
        self._by_id = MappingProxyType({item.command_id: item for item in normalized})
        self._catalog_sha256 = hashlib.sha256(encoded).hexdigest()

    @property
    def commands(self) -> tuple[ReviewedCandidateCommand, ...]:
        return self._commands

    @property
    def catalog_sha256(self) -> str:
        return self._catalog_sha256

    def resolve(self, command_id: str) -> ReviewedCandidateCommand:
        _identifier(command_id, "command_id")
        try:
            return self._by_id[command_id]
        except KeyError as error:
            raise KeyError(f"unknown reviewed command: {command_id}") from error

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REVIEWED_CANDIDATE_COMMAND_SCHEMA_VERSION,
            "catalog_sha256": self.catalog_sha256,
            "commands": [item.as_dict() for item in self.commands],
        }


class MediatedCandidateCommandRunner:
    """Execute only reviewed checks against exact sealed H4 candidates."""

    def __init__(
        self,
        assembler: SelfBuildWorkspaceAssembler,
        native_runner: ResourceGovernedNativeProcessRunner,
        catalog: ReviewedCandidateCommandCatalog,
        *,
        executable_paths: Mapping[str, str | Path],
        operation_log: OperationDebugLog | None = None,
    ) -> None:
        if not isinstance(assembler, SelfBuildWorkspaceAssembler):
            raise TypeError("assembler must be a SelfBuildWorkspaceAssembler")
        if not isinstance(native_runner, ResourceGovernedNativeProcessRunner):
            raise TypeError("native_runner must be a ResourceGovernedNativeProcessRunner")
        if not isinstance(catalog, ReviewedCandidateCommandCatalog):
            raise TypeError("catalog must be a ReviewedCandidateCommandCatalog")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        expected_executable_ids = {item.spec.executable_id for item in catalog.commands}
        if set(executable_paths) != expected_executable_ids:
            raise ValueError("executable paths must cover exactly the reviewed catalog")
        identities: dict[str, ReviewedExecutableIdentity] = {}
        paths: dict[str, Path] = {}
        for executable_id, raw_path in executable_paths.items():
            _identifier(executable_id, "executable_id")
            supplied = Path(os.path.abspath(os.fspath(raw_path)))
            mode = supplied.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ValueError(f"reviewed executable is unavailable: {executable_id}")
            path = supplied.resolve(strict=True)
            identity = ReviewedExecutableIdentity(
                executable_id,
                str(path),
                path.stat().st_size,
                _file_sha256(path),
            )
            paths[executable_id] = path
            identities[executable_id] = identity
        runtime_manifest = {
            "catalog": catalog.as_dict(),
            "executables": [identities[key].as_dict() for key in sorted(identities)],
        }
        self.assembler = assembler
        self.native_runner = native_runner
        self.catalog = catalog
        self.executable_paths = MappingProxyType(paths)
        self.executable_identities = MappingProxyType(identities)
        self.runtime_catalog_sha256 = hashlib.sha256(
            _canonical_json(runtime_manifest)
        ).hexdigest()
        self.operation_log = operation_log

    def _verify_executable(self, executable_id: str) -> ReviewedExecutableIdentity:
        identity = self.executable_identities[executable_id]
        path = self.executable_paths[executable_id]
        mode = path.lstat().st_mode
        if (
            stat.S_ISLNK(mode)
            or not stat.S_ISREG(mode)
            or path.stat().st_size != identity.size_bytes
            or _file_sha256(path) != identity.sha256
        ):
            raise MediatedCandidateCommandError(
                "reviewed executable identity changed after catalog sealing"
            )
        return identity

    def _emit(
        self,
        context: MediatedToolContext,
        *,
        event_type: str,
        message: str,
        details: Mapping[str, Any],
        outcome: str,
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="mediated_candidate_command",
            message=message,
            correlation={
                "operation_id": context.operation_id,
                "workload_id": context.workload_id,
                "invocation_id": context.invocation_id,
                "lease_id": context.lease_id,
            },
            details=details,
            outcome=outcome,
            durable=True,
        )

    def catalog_status(
        self,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        del context
        if arguments:
            raise ValueError("candidate command catalog takes no arguments")
        return {
            "schema_version": REVIEWED_CANDIDATE_COMMAND_SCHEMA_VERSION,
            "runtime_catalog_sha256": self.runtime_catalog_sha256,
            "catalog": self.catalog.as_dict(),
            "executables": [
                self.executable_identities[key].as_dict()
                for key in sorted(self.executable_identities)
            ],
            "candidate_only": True,
            "generic_shell_available": False,
            "authoritative_qualification_performed": False,
            "review_performed": False,
            "promotion_performed": False,
        }

    def execute(
        self,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if set(arguments) != {"candidate_id", "expected_build_sha256", "command_id"}:
            raise ValueError("candidate command arguments have an invalid shape")
        candidate_id = _identifier(arguments["candidate_id"], "candidate_id")
        command_id = _identifier(arguments["command_id"], "command_id")
        expected_build_sha256 = arguments["expected_build_sha256"]
        if not isinstance(expected_build_sha256, str) or _SHA256.fullmatch(
            expected_build_sha256
        ) is None:
            raise ValueError("expected_build_sha256 must be lowercase SHA-256")
        command = self.catalog.resolve(command_id)
        build = self.assembler.load_candidate(candidate_id)
        if build.sha256() != expected_build_sha256:
            raise MediatedCandidateCommandError("sealed candidate build hash differs")
        if command_id not in build.required_check_ids:
            raise MediatedCandidateCommandError(
                "reviewed command is not required by the sealed candidate"
            )
        if command.spec.executable_id not in self.assembler.policy.allowed_executable_ids:
            raise MediatedCandidateCommandError(
                "candidate effect policy denies the reviewed executable"
            )
        if "candidate.process" not in self.assembler.policy.allowed_effects:
            raise MediatedCandidateCommandError(
                "candidate effect policy denies process execution"
            )
        source_before = self.assembler.inspect_base()
        before = self.assembler.verify_build(build)
        executable = self._verify_executable(command.spec.executable_id)
        try:
            lease = self.native_runner.broker.lease_view(context.lease_id)
        except GlobalResourceBrokerError as error:
            raise MediatedCandidateCommandError("parent H2 lease is unavailable") from error
        receipt = lease.receipt
        if (
            lease.status != "active"
            or receipt.fencing_token != context.fencing_token
            or receipt.request.operation_id != context.operation_id
            or receipt.request.workload_id != context.workload_id
        ):
            raise MediatedCandidateCommandError("parent H2 lease identity differs")
        if not _required_resources_fit(
            command.required_resources,
            receipt.request.requested,
        ):
            raise MediatedCandidateCommandError(
                "parent H2 resource envelope is below the reviewed command floor"
            )
        required_remaining_ns = int(command.spec.timeout_seconds * 1_000_000_000) + (
            5 * 1_000_000_000
        )
        if receipt.expires_at_ns - self.native_runner.clock_ns() < required_remaining_ns:
            raise MediatedCandidateCommandError(
                "parent H2 lease cannot cover the reviewed command timeout"
            )
        build_root = Path(build.immutable_path).resolve(strict=True)
        cwd = (
            build_root
            if command.spec.cwd_relative is None
            else (build_root / command.spec.cwd_relative).resolve(strict=True)
        )
        if cwd != build_root and build_root not in cwd.parents:
            raise MediatedCandidateCommandError("reviewed command cwd escaped candidate")
        self._emit(
            context,
            event_type="harness.candidate_command.started",
            message="Started an exact reviewed command against a sealed candidate.",
            details={
                "candidate_id": candidate_id,
                "build_sha256": expected_build_sha256,
                "command_id": command_id,
                "command_sha256": command.sha256(),
                "runtime_catalog_sha256": self.runtime_catalog_sha256,
            },
            outcome="started",
        )
        native: ResourceGovernedNativeProcessResult = self.native_runner.run_borrowed(
            receipt,
            (str(self.executable_paths[command.spec.executable_id]), *command.spec.arguments),
            execution_id=context.invocation_id,
            cwd=cwd,
            timeout_seconds=command.spec.timeout_seconds,
            cancellation=context.cancellation,
            environment_overrides={
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "AR_SELF_BUILD_CANDIDATE_ID": candidate_id,
                "AR_REVIEWED_COMMAND_ID": command_id,
            },
        )
        try:
            after = self.assembler.verify_build(build)
        except SelfBuildWorkspaceIntegrityError as error:
            self._emit(
                context,
                event_type="harness.candidate_command.candidate_mutated",
                message="Reviewed command changed its sealed candidate and failed closed.",
                details={"candidate_id": candidate_id, "command_id": command_id},
                outcome="rejected",
                level="ERROR",
            )
            raise MediatedCandidateCommandError(
                "reviewed command mutated the sealed candidate"
            ) from error
        if after != before:
            raise MediatedCandidateCommandError(
                "reviewed command changed the sealed candidate snapshot"
            )
        if self.assembler.inspect_base() != source_before:
            self._emit(
                context,
                event_type="harness.candidate_command.source_mutated",
                message="Reviewed command changed the source repository and failed closed.",
                details={"candidate_id": candidate_id, "command_id": command_id},
                outcome="rejected",
                level="ERROR",
            )
            raise MediatedCandidateCommandError(
                "reviewed command mutated the source repository"
            )
        self._verify_executable(command.spec.executable_id)
        log_path = Path(native.log_path)
        if log_path.is_symlink() or not log_path.is_file():
            raise MediatedCandidateCommandError("native command log is unavailable")
        log_payload = log_path.read_bytes()
        if (
            len(log_payload) != native.log_bytes
            or hashlib.sha256(log_payload).hexdigest() != native.log_sha256
        ):
            raise MediatedCandidateCommandError("native command log identity differs")
        preview_bytes = min(len(log_payload), command.output_preview_bytes)
        result = {
            "schema_version": REVIEWED_CANDIDATE_COMMAND_SCHEMA_VERSION,
            "candidate_id": candidate_id,
            "build_id": build.build_id,
            "build_sha256": build.sha256(),
            "candidate_tree_sha256": build.tree.tree_sha256,
            "command_id": command_id,
            "command_version": command.version,
            "command_sha256": command.sha256(),
            "runtime_catalog_sha256": self.runtime_catalog_sha256,
            "executable_id": executable.executable_id,
            "executable_sha256": executable.sha256,
            "execution_status": native.status,
            "check_passed": native.status == "completed",
            "native_result": native.as_dict(),
            "output_preview_utf8": _safe_output_preview(
                log_payload,
                command.output_preview_bytes,
            ),
            "output_preview_bytes": preview_bytes,
            "output_preview_truncated": len(log_payload) > preview_bytes,
            "candidate_unchanged": True,
            "source_repository_unchanged": True,
            "generic_shell_used": False,
            "authoritative_qualification_performed": False,
            "review_performed": False,
            "promotion_performed": False,
        }
        encoded = _canonical_json(result)
        if len(encoded) > MAX_MEDIATED_TOOL_RESULT_BYTES:
            raise MediatedCandidateCommandError(
                "reviewed command result exceeds the mediated result bound"
            )
        self._emit(
            context,
            event_type="harness.candidate_command.completed",
            message="Completed an exact reviewed candidate command.",
            details={
                "candidate_id": candidate_id,
                "command_id": command_id,
                "execution_status": native.status,
                "check_passed": result["check_passed"],
                "native_result_sha256": hashlib.sha256(native.to_json()).hexdigest(),
            },
            outcome="passed" if result["check_passed"] else native.status,
            level="INFO" if result["check_passed"] else "WARNING",
        )
        return result


def mediated_candidate_command_catalog_definition(
    runner: MediatedCandidateCommandRunner,
) -> MediatedToolDefinition:
    if not isinstance(runner, MediatedCandidateCommandRunner):
        raise TypeError("runner must be a MediatedCandidateCommandRunner")
    return MediatedToolDefinition(
        tool_id="repository.candidate_check_catalog",
        version="1.0.0",
        description=(
            "Inspect the exact host-reviewed candidate-only command catalog. "
            f"Runtime catalog SHA-256: {runner.runtime_catalog_sha256}."
        ),
        category="repository",
        effect="read_only",
        required_authorities=("repository.candidate.execute", "repository.read", "tool.invoke"),
        required_skill_ids=("repository.command-test",),
        argument_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {},
            "required": [],
        },
        approval_required=False,
        max_result_bytes=MAX_MEDIATED_TOOL_RESULT_BYTES,
    )


def mediated_candidate_command_definition(
    runner: MediatedCandidateCommandRunner,
) -> MediatedToolDefinition:
    if not isinstance(runner, MediatedCandidateCommandRunner):
        raise TypeError("runner must be a MediatedCandidateCommandRunner")
    command_ids = [item.command_id for item in runner.catalog.commands]
    return MediatedToolDefinition(
        tool_id="repository.run_candidate_check",
        version="1.0.0",
        description=(
            "Run one exact host-reviewed check against one sealed H4 candidate. "
            "The command, argv, cwd, timeout, resources, and executable are fixed by "
            "the host catalog; this is preflight evidence and never qualifies, reviews, "
            "or promotes a candidate."
        ),
        category="repository",
        effect="external_effect",
        required_authorities=("repository.candidate.execute", "repository.read", "tool.invoke"),
        required_skill_ids=("repository.command-test",),
        argument_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "candidate_id": {
                    "type": "string",
                    "description": "Exact sealed H4 candidate identity.",
                    "minLength": 1,
                    "maxLength": 192,
                },
                "expected_build_sha256": {
                    "type": "string",
                    "description": "Exact sealed candidate build receipt SHA-256.",
                    "minLength": 64,
                    "maxLength": 64,
                },
                "command_id": {
                    "type": "string",
                    "description": "One reviewed candidate check identity.",
                    "enum": command_ids,
                },
            },
            "required": ["candidate_id", "expected_build_sha256", "command_id"],
        },
        approval_required=True,
        max_result_bytes=MAX_MEDIATED_TOOL_RESULT_BYTES,
    )


__all__ = [
    "MAX_REVIEWED_CANDIDATE_COMMANDS",
    "MAX_REVIEWED_COMMAND_CATALOG_BYTES",
    "MAX_REVIEWED_COMMAND_DESCRIPTION_CHARS",
    "MAX_REVIEWED_COMMAND_OUTPUT_PREVIEW_BYTES",
    "REVIEWED_CANDIDATE_COMMAND_SCHEMA_VERSION",
    "MediatedCandidateCommandError",
    "MediatedCandidateCommandRunner",
    "ReviewedCandidateCommand",
    "ReviewedCandidateCommandCatalog",
    "ReviewedExecutableIdentity",
    "mediated_candidate_command_catalog_definition",
    "mediated_candidate_command_definition",
]
