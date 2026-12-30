"""Exact reviewed Git commit, push, and remote verification under H2."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit, urlunsplit

from .bounded_json import BoundedJsonError, read_bounded_json
from .git_attribution_filter import strip_ai_contributor_trailers
from .global_resource_broker import GlobalResourceBrokerError
from .log_failure_note import note_failure
from .mediated_backend_tools import MediatedBackendToolBinding
from .mediated_tool_contracts import MediatedToolContext, MediatedToolDefinition
from .operation_debug_log import OperationDebugLog
from .resource_contracts import ResourceVector
from .resource_governed_native_process import (
    ResourceGovernedNativeProcessResult,
    ResourceGovernedNativeProcessRunner,
)


MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION = 1
MEDIATED_GIT_PUBLICATION_BACKEND_VERSION = "1.1.0"
MAX_REVIEWED_GIT_PUBLICATIONS = 32
MAX_REVIEWED_GIT_PUBLICATION_FILES = 64
MAX_REVIEWED_GIT_PUBLICATION_BYTES = 16 * 1024 * 1024
MAX_REVIEWED_GIT_COMMIT_TEXT_CHARS = 4096
MAX_REVIEWED_GIT_TIMEOUT_SECONDS = 300.0
MAX_GIT_PUBLICATION_RECEIPT_BYTES = 64 * 1024
_GIT_PUBLICATION_STATE_DIRECTORY = "agent-rocko-mediated-publication"
_GIT_PUBLICATION_LOCK_FILE = "repository.lock"
_GIT_PUBLICATION_COMMIT_RECEIPT_FILE = "commit-receipt.json"

_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_VERSION = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z._+-]{0,63}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_GIT_OBJECT = re.compile(r"\A(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_BRANCH = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._/-]{0,254}\Z")
_REMOTE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_SCALAR_RESOURCE_FIELDS = (
    "cpu_millicores",
    "ram_bytes",
    "process_slots",
    "io_read_bytes_per_second",
    "io_write_bytes_per_second",
    "network_receive_bytes_per_second",
    "network_send_bytes_per_second",
)


class MediatedGitPublicationError(RuntimeError):
    """An exact reviewed Git publication step failed closed."""


def _try_lock_descriptor(descriptor: int) -> bool:
    """Try one cross-process repository lock without waiting."""

    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError) as noted:
        # A busy lock is the normal wait, not a failure: BlockingIOError on Linux; on Windows msvcrt says PermissionError.
        if not isinstance(noted, BlockingIOError) and not (os.name == "nt" and isinstance(noted, PermissionError)):
            note_failure("git_publication.lock_try_failed",
                         "The repository lock could not be tried; it was treated as busy until the wait ran out.",
                         component="mediated_git_publication",
                         error=noted, code="lock_try_error")
        return False
    return True


def _unlock_descriptor(descriptor: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_UN)


def _fsync_directory(directory: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _identifier(value: Any, name: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{name} is invalid")
    return value


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _resources_fit(required: ResourceVector, available: ResourceVector) -> bool:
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


def _relative_path(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 512 or "\x00" in value:
        raise ValueError("publication file path is invalid")
    normalized = value.replace("\\", "/")
    path = Path(normalized)
    if (
        normalized.startswith("/")
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
        or normalized.startswith(".git/")
        or normalized == ".git"
    ):
        raise ValueError(
            "publication file path must be normalized and repository-relative"
        )
    return normalized


def _canonical_remote(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError("publication remote URL is invalid")
    text = value.strip()
    path = Path(text)
    if path.is_absolute():
        resolved = path.resolve(strict=False)
        return os.path.normcase(str(resolved))
    parsed = urlsplit(text)
    if (
        parsed.scheme not in {"https", "ssh"}
        or not parsed.hostname
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "publication remote must be an absolute path, HTTPS, or SSH URL"
        )
    if parsed.scheme == "https" and parsed.username is not None:
        raise ValueError("publication HTTPS remote must not embed credentials")
    hostname = parsed.hostname.casefold()
    port = "" if parsed.port is None else f":{parsed.port}"
    user = "" if parsed.username is None else f"{parsed.username}@"
    normalized = urlunsplit(
        (parsed.scheme, f"{user}{hostname}{port}", parsed.path.rstrip("/"), "", "")
    )
    return normalized.removesuffix(".git").casefold()


def _safe_remote_display(value: str) -> str:
    path = Path(value)
    if path.is_absolute():
        return str(path.resolve(strict=False))
    parsed = urlsplit(value)
    hostname = parsed.hostname or ""
    port = "" if parsed.port is None else f":{parsed.port}"
    return urlunsplit((parsed.scheme, f"{hostname}{port}", parsed.path, "", ""))


@dataclass(frozen=True)
class ReviewedGitPublication:
    """Immutable host-reviewed Git publication plan; tool input supplies only identity."""

    schema_version: int
    publication_id: str
    version: str
    repository_root: str
    base_head: str
    branch: str
    remote: str
    remote_url: str
    files: tuple[str, ...]
    file_sha256: Mapping[str, str]
    commit_subject: str
    commit_body: str
    required_resources: ResourceVector
    timeout_seconds: float

    def __post_init__(self) -> None:
        if self.schema_version != MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION:
            raise ValueError("Git publication schema is unsupported")
        object.__setattr__(
            self,
            "publication_id",
            _identifier(self.publication_id, "publication_id"),
        )
        if (
            not isinstance(self.version, str)
            or _VERSION.fullmatch(self.version) is None
        ):
            raise ValueError("Git publication version is invalid")
        root = Path(os.path.abspath(os.fspath(self.repository_root)))
        if root.is_symlink():
            raise ValueError("publication repository root must be a real directory")
        object.__setattr__(self, "repository_root", str(root.resolve(strict=False)))
        if (
            not isinstance(self.base_head, str)
            or _GIT_OBJECT.fullmatch(self.base_head) is None
        ):
            raise ValueError("base_head must be a lowercase Git object ID")
        if (
            not isinstance(self.branch, str)
            or _BRANCH.fullmatch(self.branch) is None
            or ".." in self.branch
            or self.branch.endswith((".", "/"))
            or self.branch.startswith("-")
            or "@{" in self.branch
        ):
            raise ValueError("publication branch is invalid")
        if not isinstance(self.remote, str) or _REMOTE.fullmatch(self.remote) is None:
            raise ValueError("publication remote name is invalid")
        _canonical_remote(self.remote_url)
        if not isinstance(self.files, tuple):
            raise TypeError("publication files must be a tuple")
        files = tuple(sorted(_relative_path(path) for path in self.files))
        if (
            not files
            or len(files) > MAX_REVIEWED_GIT_PUBLICATION_FILES
            or len(files) != len(set(files))
        ):
            raise ValueError("publication files must be bounded and unique")
        object.__setattr__(self, "files", files)
        if not isinstance(self.file_sha256, Mapping):
            raise TypeError("file_sha256 must be a mapping")
        hashes = {
            _relative_path(path): digest for path, digest in self.file_sha256.items()
        }
        if set(hashes) != set(files) or any(
            not isinstance(digest, str) or _SHA256.fullmatch(digest) is None
            for digest in hashes.values()
        ):
            raise ValueError("file_sha256 must cover the exact publication files")
        object.__setattr__(
            self, "file_sha256", MappingProxyType(dict(sorted(hashes.items())))
        )
        if not isinstance(self.commit_subject, str):
            raise ValueError("commit_subject must be one bounded nonempty line")
        cleaned_subject = strip_ai_contributor_trailers(self.commit_subject)
        if (
            not cleaned_subject.strip()
            or "\n" in cleaned_subject
            or len(cleaned_subject) > 256
        ):
            raise ValueError("commit_subject must be one bounded nonempty line")
        object.__setattr__(self, "commit_subject", cleaned_subject)
        if (
            not isinstance(self.commit_body, str)
            or len(self.commit_body) > MAX_REVIEWED_GIT_COMMIT_TEXT_CHARS
            or "\x00" in self.commit_body
        ):
            raise ValueError("commit_body is invalid")
        object.__setattr__(
            self, "commit_body", strip_ai_contributor_trailers(self.commit_body)
        )
        if not isinstance(self.required_resources, ResourceVector):
            raise TypeError("required_resources must be a ResourceVector")
        if self.required_resources.process_slots < 1:
            raise ValueError("Git publication requires one native process slot")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not 1 <= float(self.timeout_seconds) <= MAX_REVIEWED_GIT_TIMEOUT_SECONDS
        ):
            raise ValueError("Git publication timeout is outside its supported bound")
        object.__setattr__(self, "timeout_seconds", float(self.timeout_seconds))

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "publication_id": self.publication_id,
            "version": self.version,
            "repository_root": self.repository_root,
            "base_head": self.base_head,
            "branch": self.branch,
            "remote": self.remote,
            "remote_url": _safe_remote_display(self.remote_url),
            "files": list(self.files),
            "file_sha256": dict(self.file_sha256),
            "commit_subject": self.commit_subject,
            "commit_body": self.commit_body,
            "required_resources": self.required_resources.as_dict(),
            "timeout_seconds": self.timeout_seconds,
            "force_allowed": False,
            "history_rewrite_allowed": False,
            "broad_staging_allowed": False,
        }

    @property
    def sha256(self) -> str:
        return hashlib.sha256(_canonical_json(self.as_dict())).hexdigest()


class ReviewedGitPublicationCatalog:
    def __init__(self, publications: Sequence[ReviewedGitPublication]) -> None:
        normalized = tuple(publications)
        if not normalized or len(normalized) > MAX_REVIEWED_GIT_PUBLICATIONS:
            raise ValueError("Git publication catalog size is outside its bound")
        if any(not isinstance(item, ReviewedGitPublication) for item in normalized):
            raise TypeError("Git publication catalog contains an invalid plan")
        ids = [item.publication_id for item in normalized]
        if len(ids) != len(set(ids)):
            raise ValueError("Git publication catalog contains duplicate IDs")
        self.publications = tuple(
            sorted(normalized, key=lambda item: item.publication_id)
        )
        self._by_id = MappingProxyType(
            {item.publication_id: item for item in self.publications}
        )
        self.catalog_sha256 = hashlib.sha256(
            _canonical_json(
                {
                    "schema_version": MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
                    "publications": [item.as_dict() for item in self.publications],
                }
            )
        ).hexdigest()

    def resolve(self, publication_id: str) -> ReviewedGitPublication:
        item = self._by_id.get(_identifier(publication_id, "publication_id"))
        if item is None:
            raise MediatedGitPublicationError("Git publication ID is not reviewed")
        return item

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
            "catalog_sha256": self.catalog_sha256,
            "publications": [item.as_dict() for item in self.publications],
            "model_supplied_git_arguments": False,
            "generic_shell_available": False,
        }


@dataclass(frozen=True)
class _GitExecutableIdentity:
    path: str
    size_bytes: int
    sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
        }


class MediatedGitPublicationRunner:
    """Execute exact plan IDs with argv-only Git and post-action revalidation."""

    def __init__(
        self,
        native_runner: ResourceGovernedNativeProcessRunner,
        catalog: ReviewedGitPublicationCatalog,
        git_executable: str | Path,
        *,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        if not isinstance(native_runner, ResourceGovernedNativeProcessRunner):
            raise TypeError(
                "native_runner must be a ResourceGovernedNativeProcessRunner"
            )
        if not isinstance(catalog, ReviewedGitPublicationCatalog):
            raise TypeError("catalog must be a ReviewedGitPublicationCatalog")
        supplied = Path(os.path.abspath(os.fspath(git_executable)))
        mode = supplied.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise ValueError("reviewed Git executable is unavailable")
        git = supplied.resolve(strict=True)
        identity = _GitExecutableIdentity(
            str(git),
            git.stat().st_size,
            _file_sha256(git),
        )
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be an OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        self.native_runner = native_runner
        self.catalog = catalog
        self.git_path = git
        self.git_identity = identity
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self.configuration_sha256 = hashlib.sha256(
            _canonical_json(
                {
                    "schema_version": MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
                    "catalog_sha256": catalog.catalog_sha256,
                    "git_executable": identity.as_dict(),
                    "argv_only": True,
                    "force_allowed": False,
                    "history_rewrite_allowed": False,
                    "broad_staging_allowed": False,
                    "repository_transaction_lock": "os_exclusive_file_v1",
                    "push_requires_durable_commit_receipt": True,
                }
            )
        ).hexdigest()

    def backend_bindings(self) -> tuple[MediatedBackendToolBinding, ...]:
        return tuple(self._binding(action) for action in ("commit", "push", "verify"))

    def _binding(self, action: str) -> MediatedBackendToolBinding:
        definition = MediatedToolDefinition(
            tool_id=f"publication.{action}_reviewed",
            version=MEDIATED_GIT_PUBLICATION_BACKEND_VERSION,
            description=(
                f"{action.title()} one exact host-reviewed Git publication plan; "
                "the model supplies no path, branch, remote, message, or argv."
            ),
            category="publication",
            effect="external_effect",
            required_authorities=("publication.execute", "tool.invoke"),
            required_skill_ids=("publication.execute",),
            argument_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "publication_id": {
                        "type": "string",
                        "enum": [
                            item.publication_id for item in self.catalog.publications
                        ],
                    },
                    "expected_publication_sha256": {
                        "type": "string",
                        "minLength": 64,
                        "maxLength": 64,
                    },
                },
                "required": ["publication_id", "expected_publication_sha256"],
            },
            approval_required=True,
            max_result_bytes=64 * 1024,
            implementation_sha256=self.configuration_sha256,
        )
        return MediatedBackendToolBinding(
            backend_id="backend.publication.reviewed-git",
            backend_family="publication",
            backend_version=MEDIATED_GIT_PUBLICATION_BACKEND_VERSION,
            backend_configuration_sha256=self.configuration_sha256,
            definition=definition,
            handler=lambda context, arguments: self.execute(action, context, arguments),
        )

    def _verify_git(self) -> None:
        mode = self.git_path.lstat().st_mode
        if (
            stat.S_ISLNK(mode)
            or not stat.S_ISREG(mode)
            or self.git_path.stat().st_size != self.git_identity.size_bytes
            or _file_sha256(self.git_path) != self.git_identity.sha256
        ):
            raise MediatedGitPublicationError(
                "reviewed Git executable identity changed after catalog sealing"
            )

    @staticmethod
    def _repository(plan: ReviewedGitPublication, context: MediatedToolContext) -> Path:
        root = Path(plan.repository_root)
        if root.is_symlink() or not root.is_dir():
            raise MediatedGitPublicationError("publication repository is unavailable")
        resolved = root.resolve(strict=True)
        workspace = context.workspace_root.resolve(strict=True)
        if resolved != workspace:
            raise MediatedGitPublicationError(
                "publication repository differs from the assigned workspace"
            )
        git_directory = resolved / ".git"
        if git_directory.is_symlink() or not git_directory.is_dir():
            raise MediatedGitPublicationError(
                "publication workspace must have a real .git directory"
            )
        return resolved

    @staticmethod
    def _publication_state_root(repository: Path) -> Path:
        git_directory = repository / ".git"
        state_root = git_directory / _GIT_PUBLICATION_STATE_DIRECTORY
        try:
            state_root.mkdir(mode=0o700, exist_ok=True)
        except OSError as error:
            raise MediatedGitPublicationError(
                "Git publication state directory is unavailable"
            ) from error
        try:
            mode = state_root.lstat().st_mode
            resolved = state_root.resolve(strict=True)
            git_resolved = git_directory.resolve(strict=True)
        except OSError as error:
            raise MediatedGitPublicationError(
                "Git publication state directory cannot be verified"
            ) from error
        if (
            stat.S_ISLNK(mode)
            or not stat.S_ISDIR(mode)
            or resolved.parent != git_resolved
        ):
            raise MediatedGitPublicationError(
                "Git publication state directory must be repository-owned"
            )
        if os.name != "nt":
            os.chmod(resolved, 0o700)
        return resolved

    @contextmanager
    def _repository_transaction(
        self,
        repository: Path,
        context: MediatedToolContext,
        plan: ReviewedGitPublication,
    ) -> Iterator[Path]:
        """Serialize one complete reviewed transaction for the exact repository."""

        state_root = self._publication_state_root(repository)
        lock_path = state_root / _GIT_PUBLICATION_LOCK_FILE
        if lock_path.exists() or lock_path.is_symlink():
            mode = lock_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise MediatedGitPublicationError(
                    "Git publication repository lock must be a regular file"
                )
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(lock_path, flags, 0o600)
        except OSError as error:
            raise MediatedGitPublicationError(
                "Git publication repository lock is unavailable"
            ) from error
        locked = False
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise MediatedGitPublicationError(
                    "Git publication repository lock must be a regular file"
                )
            deadline = time.monotonic() + plan.timeout_seconds
            while not _try_lock_descriptor(descriptor):
                if context.cancellation is not None and context.cancellation.is_set():
                    raise MediatedGitPublicationError(
                        "Git publication was cancelled while waiting for its repository"
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MediatedGitPublicationError(
                        "Git publication repository lock acquisition timed out"
                    )
                time.sleep(min(0.01, remaining))
            locked = True
            if context.cancellation is not None and context.cancellation.is_set():
                raise MediatedGitPublicationError(
                    "Git publication was cancelled before its repository transaction"
                )
            yield state_root
        finally:
            try:
                if locked:
                    _unlock_descriptor(descriptor)
            finally:
                os.close(descriptor)

    def _commit_receipt(
        self,
        context: MediatedToolContext,
        repository: Path,
        plan: ReviewedGitPublication,
        commit_sha: str,
    ) -> dict[str, Any]:
        core = {
            "schema_version": MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
            "receipt_kind": "reviewed_git_commit",
            "publication_id": plan.publication_id,
            "publication_sha256": plan.sha256,
            "catalog_sha256": self.catalog.catalog_sha256,
            "configuration_sha256": self.configuration_sha256,
            "git_executable_sha256": self.git_identity.sha256,
            "repository_root": str(repository),
            "operation_id": context.operation_id,
            "workload_id": context.workload_id,
            "commit_sha": commit_sha,
            "branch": plan.branch,
            "remote": plan.remote,
            "files": list(plan.files),
            "file_sha256": dict(plan.file_sha256),
        }
        return {
            **core,
            "receipt_sha256": hashlib.sha256(_canonical_json(core)).hexdigest(),
        }

    @staticmethod
    def _write_commit_receipt(
        state_root: Path,
        receipt: Mapping[str, Any],
    ) -> str:
        encoded = _canonical_json(dict(receipt))
        if len(encoded) > MAX_GIT_PUBLICATION_RECEIPT_BYTES:
            raise MediatedGitPublicationError(
                "Git publication commit receipt exceeds its byte bound"
            )
        target = state_root / _GIT_PUBLICATION_COMMIT_RECEIPT_FILE
        if target.exists() or target.is_symlink():
            mode = target.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise MediatedGitPublicationError(
                    "Git publication commit receipt must be a regular file"
                )
        with NamedTemporaryFile(
            mode="wb",
            dir=state_root,
            prefix=f".{_GIT_PUBLICATION_COMMIT_RECEIPT_FILE}.",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            os.replace(temporary, target)
            if os.name != "nt":
                os.chmod(target, 0o600)
            _fsync_directory(state_root)
        except OSError as error:
            raise MediatedGitPublicationError(
                "Git publication commit receipt could not be persisted"
            ) from error
        finally:
            if temporary.exists():
                temporary.unlink()
        value = receipt.get("receipt_sha256")
        if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
            raise MediatedGitPublicationError(
                "Git publication commit receipt hash is invalid"
            )
        return value

    def _require_commit_receipt(
        self,
        state_root: Path,
        context: MediatedToolContext,
        repository: Path,
        plan: ReviewedGitPublication,
    ) -> tuple[str, str]:
        target = state_root / _GIT_PUBLICATION_COMMIT_RECEIPT_FILE
        try:
            observed = read_bounded_json(
                target,
                max_bytes=MAX_GIT_PUBLICATION_RECEIPT_BYTES,
            )
        except (
            BoundedJsonError,
            json.JSONDecodeError,
            OSError,
            UnicodeError,
        ) as error:
            raise MediatedGitPublicationError(
                "push requires a durable reviewed commit receipt"
            ) from error
        if not isinstance(observed, Mapping):
            raise MediatedGitPublicationError(
                "push requires a valid durable reviewed commit receipt"
            )
        commit_sha = observed.get("commit_sha")
        if not isinstance(commit_sha, str) or _GIT_OBJECT.fullmatch(commit_sha) is None:
            raise MediatedGitPublicationError(
                "durable reviewed commit receipt has an invalid commit"
            )
        expected = self._commit_receipt(
            context,
            repository,
            plan,
            commit_sha.casefold(),
        )
        if dict(observed) != expected:
            raise MediatedGitPublicationError(
                "durable reviewed commit receipt differs from this publication"
            )
        return commit_sha.casefold(), str(expected["receipt_sha256"])

    @staticmethod
    def _files(plan: ReviewedGitPublication, repository: Path) -> None:
        total = 0
        for relative in plan.files:
            path = repository / relative
            if path.is_symlink() or not path.is_file():
                raise MediatedGitPublicationError(
                    f"reviewed publication file is unavailable: {relative}"
                )
            resolved = path.resolve(strict=True)
            if repository not in resolved.parents:
                raise MediatedGitPublicationError("publication file escaped repository")
            total += resolved.stat().st_size
            if total > MAX_REVIEWED_GIT_PUBLICATION_BYTES:
                raise MediatedGitPublicationError(
                    "publication files exceed their aggregate byte bound"
                )
            if _file_sha256(resolved) != plan.file_sha256[relative]:
                raise MediatedGitPublicationError(
                    f"reviewed publication file changed: {relative}"
                )

    def _active_receipt(
        self,
        context: MediatedToolContext,
        plan: ReviewedGitPublication,
    ):
        try:
            view = self.native_runner.broker.lease_view(context.lease_id)
        except GlobalResourceBrokerError as error:
            raise MediatedGitPublicationError(
                "parent H2 lease is unavailable"
            ) from error
        receipt = view.receipt
        if (
            view.status != "active"
            or receipt.fencing_token != context.fencing_token
            or receipt.request.operation_id != context.operation_id
            or receipt.request.workload_id != context.workload_id
        ):
            raise MediatedGitPublicationError("parent H2 lease identity differs")
        if not _resources_fit(plan.required_resources, receipt.request.requested):
            raise MediatedGitPublicationError(
                "parent H2 envelope is below the reviewed publication floor"
            )
        remaining = receipt.expires_at_ns - int(self.clock_ns())
        if remaining < int((plan.timeout_seconds + 5) * 1_000_000_000):
            raise MediatedGitPublicationError(
                "parent H2 lease cannot cover the publication timeout"
            )
        return receipt

    def _emit(
        self,
        context: MediatedToolContext,
        plan: ReviewedGitPublication,
        *,
        event_type: str,
        message: str,
        outcome: str,
        details: Mapping[str, Any],
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="mediated_git_publication",
            message=message,
            correlation={
                "operation_id": context.operation_id,
                "workload_id": context.workload_id,
                "invocation_id": context.invocation_id,
                "lease_id": context.lease_id,
                "publication_id": plan.publication_id,
            },
            details={
                "publication_sha256": plan.sha256,
                "catalog_sha256": self.catalog.catalog_sha256,
                "configuration_sha256": self.configuration_sha256,
                **dict(details),
            },
            outcome=outcome,
            durable=True,
        )

    def _git(
        self,
        context: MediatedToolContext,
        receipt,
        repository: Path,
        plan: ReviewedGitPublication,
        step: str,
        *arguments: str,
        check: bool = True,
        ignore_cancellation: bool = False,
    ) -> tuple[bytes, dict[str, Any]]:
        execution_id = (
            "git-"
            + hashlib.sha256(
                (context.invocation_id + ":" + step).encode("utf-8")
            ).hexdigest()[:48]
        )
        result: ResourceGovernedNativeProcessResult = self.native_runner.run_borrowed(
            receipt,
            (
                str(self.git_path),
                "-c",
                "core.hooksPath=/dev/null",
                "-C",
                str(repository),
                *arguments,
            ),
            execution_id=execution_id,
            cwd=repository,
            timeout_seconds=plan.timeout_seconds,
            cancellation=None if ignore_cancellation else context.cancellation,
            environment_overrides={
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_LITERAL_PATHSPECS": "1",
            },
        )
        log_path = Path(result.log_path)
        if log_path.is_symlink() or not log_path.is_file():
            raise MediatedGitPublicationError("Git log evidence is unavailable")
        output = log_path.read_bytes()
        if _file_sha256(log_path) != result.log_sha256:
            raise MediatedGitPublicationError(
                "Git log evidence changed after execution"
            )
        evidence = {
            "step": step,
            "status": result.status,
            "returncode": result.returncode,
            "command_sha256": result.command_sha256,
            "log_sha256": result.log_sha256,
            "log_bytes": result.log_bytes,
        }
        if check and result.status != "completed":
            preview = output[:1000].decode("utf-8", errors="replace").strip()
            raise MediatedGitPublicationError(
                f"reviewed Git step failed: {step}: {preview[:1000]}"
            )
        return output, evidence

    def _text_git(self, *args, **kwargs) -> tuple[str, dict[str, Any]]:
        output, evidence = self._git(*args, **kwargs)
        try:
            return output.decode("utf-8").strip(), evidence
        except UnicodeDecodeError as error:
            raise MediatedGitPublicationError("Git output is not UTF-8") from error

    @staticmethod
    def _zpaths(value: bytes) -> tuple[str, ...]:
        try:
            decoded = value.decode("utf-8")
        except UnicodeDecodeError as error:
            raise MediatedGitPublicationError("Git path output is not UTF-8") from error
        return tuple(
            sorted(item.replace("\\", "/") for item in decoded.split("\x00") if item)
        )

    def _state(
        self,
        context: MediatedToolContext,
        receipt,
        repository: Path,
        plan: ReviewedGitPublication,
        evidence: list[dict[str, Any]],
        prefix: str,
    ) -> tuple[str, str, str]:
        branch, item = self._text_git(
            context,
            receipt,
            repository,
            plan,
            f"{prefix}-branch",
            "branch",
            "--show-current",
        )
        evidence.append(item)
        head, item = self._text_git(
            context, receipt, repository, plan, f"{prefix}-head", "rev-parse", "HEAD"
        )
        evidence.append(item)
        fetch_urls_raw, item = self._text_git(
            context,
            receipt,
            repository,
            plan,
            f"{prefix}-remote",
            "remote",
            "get-url",
            "--all",
            plan.remote,
        )
        evidence.append(item)
        push_urls_raw, item = self._text_git(
            context,
            receipt,
            repository,
            plan,
            f"{prefix}-remote-push",
            "remote",
            "get-url",
            "--push",
            "--all",
            plan.remote,
        )
        evidence.append(item)
        expected_remote = _canonical_remote(plan.remote_url)
        fetch_urls = [line.strip() for line in fetch_urls_raw.splitlines() if line.strip()]
        push_urls = [line.strip() for line in push_urls_raw.splitlines() if line.strip()]
        if not fetch_urls or not push_urls:
            raise MediatedGitPublicationError(
                "configured Git remote differs from the reviewed publication plan"
            )
        for url in (*fetch_urls, *push_urls):
            try:
                canonical = _canonical_remote(url)
            except ValueError as error:
                raise MediatedGitPublicationError(
                    "configured Git remote differs from the reviewed publication plan"
                ) from error
            if canonical != expected_remote:
                raise MediatedGitPublicationError(
                    "configured Git remote differs from the reviewed publication plan"
                )
        remote_url = fetch_urls[0]
        return branch, head.casefold(), remote_url

    def _verify_commit(
        self,
        context: MediatedToolContext,
        receipt,
        repository: Path,
        plan: ReviewedGitPublication,
        commit_sha: str,
        evidence: list[dict[str, Any]],
        prefix: str,
    ) -> None:
        parent, item = self._text_git(
            context,
            receipt,
            repository,
            plan,
            f"{prefix}-parent",
            "rev-parse",
            f"{commit_sha}^",
        )
        evidence.append(item)
        message, item = self._text_git(
            context,
            receipt,
            repository,
            plan,
            f"{prefix}-message",
            "show",
            "-s",
            "--format=%B",
            commit_sha,
        )
        evidence.append(item)
        changed, item = self._git(
            context,
            receipt,
            repository,
            plan,
            f"{prefix}-paths",
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "-r",
            "-z",
            commit_sha,
        )
        evidence.append(item)
        expected_message = plan.commit_subject
        if plan.commit_body:
            expected_message += f"\n\n{plan.commit_body}"
        if (
            parent.casefold() != plan.base_head
            or message.rstrip("\r\n") != expected_message.rstrip("\r\n")
            or self._zpaths(changed) != plan.files
        ):
            raise MediatedGitPublicationError(
                "Git commit identity, message, parent, or paths differ from review"
            )
        for index, relative in enumerate(plan.files):
            worktree_blob, item = self._text_git(
                context,
                receipt,
                repository,
                plan,
                f"{prefix}-worktree-blob-{index}",
                "hash-object",
                "--",
                relative,
            )
            evidence.append(item)
            committed_blob, item = self._text_git(
                context,
                receipt,
                repository,
                plan,
                f"{prefix}-commit-blob-{index}",
                "rev-parse",
                f"{commit_sha}:{relative}",
            )
            evidence.append(item)
            if worktree_blob.casefold() != committed_blob.casefold():
                raise MediatedGitPublicationError(
                    f"committed blob differs from reviewed file: {relative}"
                )

    def _commit(
        self,
        context: MediatedToolContext,
        receipt,
        repository: Path,
        plan: ReviewedGitPublication,
        evidence: list[dict[str, Any]],
    ) -> tuple[str, bool, str]:
        branch, head, remote_url = self._state(
            context, receipt, repository, plan, evidence, "commit-before"
        )
        if branch != plan.branch:
            raise MediatedGitPublicationError(
                "current branch is not the reviewed branch"
            )
        if head != plan.base_head:
            self._verify_commit(
                context,
                receipt,
                repository,
                plan,
                head,
                evidence,
                "commit-reuse",
            )
            return head, True, remote_url
        staged, item = self._git(
            context,
            receipt,
            repository,
            plan,
            "commit-staged-before",
            "diff",
            "--cached",
            "--name-only",
            "-z",
        )
        evidence.append(item)
        if self._zpaths(staged):
            raise MediatedGitPublicationError(
                "Git index contains staged paths before reviewed publication"
            )
        attributes, item = self._git(
            context,
            receipt,
            repository,
            plan,
            "commit-filter-check",
            "check-attr",
            "-z",
            "filter",
            "--",
            *plan.files,
        )
        evidence.append(item)
        attribute_fields = attributes.decode("utf-8").split("\x00")
        attribute_values = tuple(
            attribute_fields[index]
            for index in range(2, len(attribute_fields), 3)
            if attribute_fields[index]
        )
        if any(value != "unspecified" for value in attribute_values):
            raise MediatedGitPublicationError(
                "reviewed publication files must not use Git content filters"
            )
        _, item = self._git(
            context,
            receipt,
            repository,
            plan,
            "commit-worktree-diff-check",
            "-c",
            "core.whitespace=cr-at-eol",
            "diff",
            "--check",
            "--",
            *plan.files,
        )
        evidence.append(item)
        for identity_kind in ("AUTHOR", "COMMITTER"):
            _, item = self._git(
                context,
                receipt,
                repository,
                plan,
                f"commit-{identity_kind.casefold()}-identity",
                "var",
                f"GIT_{identity_kind}_IDENT",
            )
            evidence.append(item)
        staged_by_runner = False
        try:
            _, item = self._git(
                context,
                receipt,
                repository,
                plan,
                "commit-add",
                "add",
                "--",
                *plan.files,
            )
            evidence.append(item)
            staged_by_runner = True
            staged, item = self._git(
                context,
                receipt,
                repository,
                plan,
                "commit-staged-after",
                "diff",
                "--cached",
                "--name-only",
                "-z",
            )
            evidence.append(item)
            if self._zpaths(staged) != plan.files:
                raise MediatedGitPublicationError(
                    "Git index does not contain exactly the reviewed files"
                )
            _, item = self._git(
                context,
                receipt,
                repository,
                plan,
                "commit-diff-check",
                "-c",
                "core.whitespace=cr-at-eol",
                "diff",
                "--cached",
                "--check",
            )
            evidence.append(item)
            arguments = [
                "commit",
                "--no-verify",
                "--cleanup=verbatim",
                "-m",
                plan.commit_subject,
            ]
            if plan.commit_body:
                arguments.extend(("-m", plan.commit_body))
            _, item = self._git(
                context,
                receipt,
                repository,
                plan,
                "commit-create",
                *arguments,
            )
            evidence.append(item)
            staged_by_runner = False
        except Exception as error:
            if staged_by_runner:
                try:
                    _, item = self._git(
                        context,
                        receipt,
                        repository,
                        plan,
                        "commit-index-cleanup",
                        "reset",
                        "--quiet",
                        "HEAD",
                        "--",
                        *plan.files,
                        ignore_cancellation=True,
                    )
                    evidence.append(item)
                except Exception as cleanup_error:
                    note_failure("git_publication.index_cleanup_failed",
                                 "The files staged for the failed commit could not be cleared from the repository index; they stay staged.",
                                 component="mediated_git_publication",
                                 error=cleanup_error, code="index_cleanup_failed")
                    error.add_note(
                        "Exact Git index cleanup also failed: "
                        f"{type(cleanup_error).__name__}: {cleanup_error}"
                    )
            raise
        commit_sha, item = self._text_git(
            context,
            receipt,
            repository,
            plan,
            "commit-head-after",
            "rev-parse",
            "HEAD",
        )
        evidence.append(item)
        self._verify_commit(
            context,
            receipt,
            repository,
            plan,
            commit_sha.casefold(),
            evidence,
            "commit-verify",
        )
        return commit_sha.casefold(), False, remote_url

    def _push_or_verify(
        self,
        action: str,
        context: MediatedToolContext,
        receipt,
        repository: Path,
        plan: ReviewedGitPublication,
        evidence: list[dict[str, Any]],
        *,
        required_commit_sha: str | None = None,
    ) -> tuple[str, str]:
        if (
            plan.required_resources.network_receive_bytes_per_second < 1
            or plan.required_resources.network_send_bytes_per_second < 1
        ):
            raise MediatedGitPublicationError(
                "push and verify require reviewed network receive and send capacity"
            )
        branch, head, remote_url = self._state(
            context, receipt, repository, plan, evidence, f"{action}-before"
        )
        if branch != plan.branch:
            raise MediatedGitPublicationError(
                "current branch is not the reviewed branch"
            )
        if action == "push" and head != required_commit_sha:
            raise MediatedGitPublicationError(
                "local Git head differs from the durable reviewed commit receipt"
            )
        self._verify_commit(
            context,
            receipt,
            repository,
            plan,
            head,
            evidence,
            f"{action}-local",
        )
        remote_ref = f"refs/heads/{plan.branch}"
        if action == "push":
            _, item = self._git(
                context,
                receipt,
                repository,
                plan,
                "push-exact-ref",
                "push",
                "--set-upstream",
                plan.remote,
                f"refs/heads/{plan.branch}:{remote_ref}",
            )
            evidence.append(item)
        remote_output, item = self._text_git(
            context,
            receipt,
            repository,
            plan,
            f"{action}-remote-ref",
            "ls-remote",
            "--heads",
            plan.remote,
            remote_ref,
        )
        evidence.append(item)
        fields = remote_output.split()
        if len(fields) != 2 or fields[0].casefold() != head or fields[1] != remote_ref:
            raise MediatedGitPublicationError(
                "remote branch does not resolve to the reviewed commit"
            )
        return head, remote_url

    def _execute_transaction(
        self,
        action: str,
        context: MediatedToolContext,
        repository: Path,
        plan: ReviewedGitPublication,
        receipt,
        state_root: Path,
    ) -> Mapping[str, Any]:
        required_commit_sha = None
        commit_receipt_sha256 = None
        if action == "push":
            required_commit_sha, commit_receipt_sha256 = self._require_commit_receipt(
                state_root,
                context,
                repository,
                plan,
            )
        self._emit(
            context,
            plan,
            event_type="harness.git_publication.started",
            message="Started one exact reviewed Git publication action.",
            outcome="started",
            details={"action": action},
        )
        evidence: list[dict[str, Any]] = []
        try:
            if action == "commit":
                commit_sha, reused, remote_url = self._commit(
                    context, receipt, repository, plan, evidence
                )
            else:
                commit_sha, remote_url = self._push_or_verify(
                    action,
                    context,
                    receipt,
                    repository,
                    plan,
                    evidence,
                    required_commit_sha=required_commit_sha,
                )
                reused = False
            self._files(plan, repository)
            if action == "commit":
                commit_receipt_sha256 = self._write_commit_receipt(
                    state_root,
                    self._commit_receipt(
                        context,
                        repository,
                        plan,
                        commit_sha,
                    ),
                )
        except Exception as error:
            self._emit(
                context,
                plan,
                event_type="harness.git_publication.failed",
                message="Exact reviewed Git publication action failed.",
                outcome="failed",
                level="ERROR",
                details={
                    "action": action,
                    "exception_type": type(error).__name__,
                    "native_step_count": len(evidence),
                },
            )
            raise
        result = {
            "schema_version": MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION,
            "publication_id": plan.publication_id,
            "publication_sha256": plan.sha256,
            "catalog_sha256": self.catalog.catalog_sha256,
            "configuration_sha256": self.configuration_sha256,
            "action": action,
            "commit_sha": commit_sha,
            "branch": plan.branch,
            "remote": plan.remote,
            "remote_url": _safe_remote_display(remote_url),
            "remote_ref": f"refs/heads/{plan.branch}",
            "files": list(plan.files),
            "reused": reused,
            "native_steps": evidence,
            "generic_shell_used": False,
            "force_used": False,
            "history_rewrite_used": False,
            "broad_staging_used": False,
        }
        self._emit(
            context,
            plan,
            event_type="harness.git_publication.completed",
            message="Completed one exact reviewed Git publication action.",
            outcome="completed",
            details={
                "action": action,
                "commit_sha": commit_sha,
                "reused": reused,
                "commit_receipt_sha256": commit_receipt_sha256,
                "native_step_count": len(evidence),
                "result_sha256": hashlib.sha256(_canonical_json(result)).hexdigest(),
            },
        )
        return result

    def execute(
        self,
        action: str,
        context: MediatedToolContext,
        arguments: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if action not in {"commit", "push", "verify"}:
            raise ValueError("publication action is unsupported")
        if set(arguments) != {"publication_id", "expected_publication_sha256"}:
            raise ValueError("Git publication arguments have an invalid shape")
        plan = self.catalog.resolve(arguments["publication_id"])
        expected = arguments["expected_publication_sha256"]
        if not isinstance(expected, str) or _SHA256.fullmatch(expected) is None:
            raise ValueError("expected_publication_sha256 must be lowercase SHA-256")
        if expected != plan.sha256:
            raise MediatedGitPublicationError("reviewed Git publication hash differs")
        self._verify_git()
        repository = self._repository(plan, context)
        self._files(plan, repository)
        self._active_receipt(context, plan)
        with self._repository_transaction(repository, context, plan) as state_root:
            self._verify_git()
            self._files(plan, repository)
            receipt = self._active_receipt(context, plan)
            return self._execute_transaction(
                action,
                context,
                repository,
                plan,
                receipt,
                state_root,
            )


__all__ = [
    "MAX_REVIEWED_GIT_COMMIT_TEXT_CHARS",
    "MAX_REVIEWED_GIT_PUBLICATION_BYTES",
    "MAX_REVIEWED_GIT_PUBLICATION_FILES",
    "MAX_REVIEWED_GIT_PUBLICATIONS",
    "MAX_REVIEWED_GIT_TIMEOUT_SECONDS",
    "MEDIATED_GIT_PUBLICATION_BACKEND_VERSION",
    "MEDIATED_GIT_PUBLICATION_SCHEMA_VERSION",
    "MediatedGitPublicationError",
    "MediatedGitPublicationRunner",
    "ReviewedGitPublication",
    "ReviewedGitPublicationCatalog",
]
