"""Encrypted, AR-owned credentials for external model providers.

The generic Settings authority intentionally rejects secret values.  Provider
credentials live in this separate authority and are addressed only by the
bounded ``provider:nickname`` references used by model routes.  Public callers
may receive metadata, but this module never serializes a credential value into
that metadata.
"""

from __future__ import annotations

import base64
import json
import os
import re
import stat
import threading
import time
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


PROVIDER_CREDENTIAL_SCHEMA_VERSION = 1
MAX_PROVIDER_CREDENTIALS = 128
MAX_PROVIDER_SECRET_BYTES = 16 * 1024
MAX_PROVIDER_VAULT_BYTES = 4 * 1024 * 1024

_PROVIDER = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_NICKNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ASSOCIATED_DATA = b"agent-rocko-provider-vault-v1"
_THREAD_LOCK = threading.RLock()
_UNCONDITIONAL = object()


def provider_credential_root(state_root: str | Path) -> Path:
    """Use one path policy for Settings, hosted inference and model downloads."""
    configured = os.environ.get("AR_PROVIDER_CREDENTIAL_ROOT")
    return Path(configured or Path(state_root) / "credentials").expanduser().resolve(strict=False)


class ProviderCredentialError(RuntimeError):
    """Base failure for provider credential persistence."""


class ProviderCredentialIntegrityError(ProviderCredentialError):
    """The encrypted credential store is malformed or cannot be decrypted."""


class ProviderCredentialConflict(ProviderCredentialError):
    """The saved credential changed since the caller read its metadata."""


def _entry_version(entry):
    return None if entry is None else entry.get('version', str(entry['updated_at_unix_ns']))


def _check_expected_entry(entry, expected_version):
    if expected_version is _UNCONDITIONAL:
        return
    if expected_version is not None and (
        not isinstance(expected_version, str) or re.fullmatch(r'(?:[0-9a-f]{32}|[1-9][0-9]{0,19})', expected_version) is None
    ):
        raise ValueError("Expected key version must be null or a saved version token")
    if _entry_version(entry) != expected_version:
        raise ProviderCredentialConflict("Saved key changed; refresh before replacing or removing it")


def normalize_provider(value: Any) -> str:
    if not isinstance(value, str) or _PROVIDER.fullmatch(value) is None:
        raise ValueError("provider must be a bounded lowercase identifier")
    return value


def normalize_nickname(value: Any) -> str:
    if not isinstance(value, str) or _NICKNAME.fullmatch(value) is None:
        raise ValueError("nickname must be a bounded identifier")
    return value


def parse_credential_ref(value: Any) -> tuple[str, str]:
    if not isinstance(value, str) or value.count(":") != 1:
        raise ValueError("credential reference must be provider:nickname")
    provider, nickname = value.split(":", 1)
    return normalize_provider(provider), normalize_nickname(nickname)


def normalize_base_url(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 2_048:
        raise ValueError("base_url must be a bounded URL")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.hostname is None:
        raise ValueError("provider base_url must use HTTPS")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("provider base_url must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("provider base_url must not contain query or fragment")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("provider base_url port is invalid") from exc
    return value.rstrip("/")


def _bounded_secret(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("credential value must be nonempty text")
    if len(value.encode("utf-8")) > MAX_PROVIDER_SECRET_BYTES:
        raise ValueError("credential value exceeds its byte limit")
    if "\x00" in value:
        raise ValueError("credential value contains a null byte")
    return value


def _credential_key(provider: str, nickname: str) -> str:
    return f"{provider}:{nickname}"


def _harden(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError as exc:
        raise ProviderCredentialError(
            f"could not restrict provider credential path: {path.name}"
        ) from exc


def _regular_file(path: Path, *, maximum: int, label: str) -> bytes:
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ProviderCredentialIntegrityError(f"{label} must be a regular file")
    if not 0 < info.st_size <= maximum:
        raise ProviderCredentialIntegrityError(f"{label} has an invalid size")
    try:
        value = path.read_bytes()
    except OSError as exc:
        raise ProviderCredentialIntegrityError(f"{label} cannot be read") from exc
    if len(value) != info.st_size:
        raise ProviderCredentialIntegrityError(f"{label} changed while reading")
    return value


class ProviderCredentialAuthority:
    """One bounded encrypted provider vault rooted in AR durable state."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve(strict=False)
        self.key_path = self.root / "provider-vault.key"
        self.vault_path = self.root / "provider-vault.enc"
        self.lock_path = self.root / "provider-vault.lock"

    @contextmanager
    def _locked(self):
        with _THREAD_LOCK:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            _harden(self.root, 0o700)
            lock_fd = os.open(
                self.lock_path,
                os.O_RDWR | os.O_CREAT,
                0o600,
            )
            fcntl = None
            locked = False
            try:
                _harden(self.lock_path, 0o600)
                try:
                    import fcntl as _fcntl
                except ImportError:  # pragma: no cover - Windows source tests
                    _fcntl = None
                fcntl = _fcntl
                if fcntl is not None:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX)
                    locked = True
                yield
            finally:
                try:
                    if locked and fcntl is not None:
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
                finally:
                    os.close(lock_fd)

    def _key(self, *, create: bool) -> bytes | None:
        try:
            value = _regular_file(
                self.key_path,
                maximum=32,
                label="provider credential key",
            )
        except FileNotFoundError:
            if not create:
                return None
            value = os.urandom(32)
            temporary = self.root / f".provider-vault.key.{uuid.uuid4().hex}.tmp"
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            try:
                with os.fdopen(fd, "wb", closefd=True) as stream:
                    stream.write(value)
                    stream.flush()
                    os.fsync(stream.fileno())
                _harden(temporary, 0o600)
                try:
                    os.link(temporary, self.key_path)
                except FileExistsError:
                    return self._key(create=False)
                _harden(self.key_path, 0o600)
                if hasattr(os, "O_DIRECTORY"):
                    try:
                        dir_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(dir_fd)
                        finally:
                            os.close(dir_fd)
                    except OSError:
                        pass
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
        if len(value) != 32:
            raise ProviderCredentialIntegrityError(
                "provider credential key has an invalid size"
            )
        return value

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"schema_version": PROVIDER_CREDENTIAL_SCHEMA_VERSION, "entries": {}}

    def _load(self) -> dict[str, Any]:
        try:
            encrypted = _regular_file(
                self.vault_path,
                maximum=MAX_PROVIDER_VAULT_BYTES,
                label="provider credential vault",
            )
        except FileNotFoundError:
            return self._empty()
        key = self._key(create=False)
        if key is None:
            raise ProviderCredentialIntegrityError(
                "provider credential key is missing"
            )
        try:
            envelope = json.loads(encrypted.decode("utf-8"))
            if not isinstance(envelope, Mapping) or set(envelope) != {
                "schema_version",
                "nonce",
                "ciphertext",
            }:
                raise ValueError
            if envelope["schema_version"] != PROVIDER_CREDENTIAL_SCHEMA_VERSION:
                raise ValueError
            nonce = base64.b64decode(envelope["nonce"], validate=True)
            ciphertext = base64.b64decode(envelope["ciphertext"], validate=True)
            plain = AESGCM(key).decrypt(nonce, ciphertext, _ASSOCIATED_DATA)
            state = json.loads(plain.decode("utf-8"))
        except (InvalidTag, KeyError, TypeError, ValueError, UnicodeError) as exc:
            raise ProviderCredentialIntegrityError(
                "provider credential vault is malformed or cannot be decrypted"
            ) from exc
        if not isinstance(state, dict) or set(state) != {"schema_version", "entries"}:
            raise ProviderCredentialIntegrityError(
                "provider credential vault state is malformed"
            )
        if state["schema_version"] != PROVIDER_CREDENTIAL_SCHEMA_VERSION:
            raise ProviderCredentialIntegrityError(
                "provider credential vault schema is unsupported"
            )
        entries = state["entries"]
        if not isinstance(entries, dict) or len(entries) > MAX_PROVIDER_CREDENTIALS:
            raise ProviderCredentialIntegrityError(
                "provider credential vault entries are malformed"
            )
        normalized: dict[str, dict[str, Any]] = {}
        for reference, raw in entries.items():
            provider, nickname = parse_credential_ref(reference)
            if not isinstance(raw, dict) or set(raw) - {"version"} != {
                "base_url",
                "created_at_unix_ns",
                "secret",
                "updated_at_unix_ns",
            }:
                raise ProviderCredentialIntegrityError(
                    "provider credential entry is malformed"
                )
            if 'version' in raw and (not isinstance(raw['version'], str)
                    or re.fullmatch(r'[0-9a-f]{32}', raw['version']) is None):
                raise ProviderCredentialIntegrityError("provider credential entry version is malformed")
            secret = _bounded_secret(raw["secret"])
            base_url = normalize_base_url(raw["base_url"])
            created = raw["created_at_unix_ns"]
            updated = raw["updated_at_unix_ns"]
            if (
                isinstance(created, bool)
                or not isinstance(created, int)
                or created < 1
                or isinstance(updated, bool)
                or not isinstance(updated, int)
                or updated < created
            ):
                raise ProviderCredentialIntegrityError(
                    "provider credential entry timestamps are malformed"
                )
            normalized[_credential_key(provider, nickname)] = {
                "base_url": base_url,
                "created_at_unix_ns": created,
                "secret": secret,
                "updated_at_unix_ns": updated,
                **({'version': raw['version']} if 'version' in raw else {}),
            }
        return {
            "schema_version": PROVIDER_CREDENTIAL_SCHEMA_VERSION,
            "entries": normalized,
        }

    def _save(self, state: Mapping[str, Any]) -> None:
        key = self._key(create=True)
        if key is None:  # pragma: no cover - create=True is total or raises
            raise ProviderCredentialError("provider credential key was not created")
        plain = json.dumps(
            state,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        nonce = os.urandom(12)
        ciphertext = AESGCM(key).encrypt(nonce, plain, _ASSOCIATED_DATA)
        envelope = json.dumps(
            {
                "schema_version": PROVIDER_CREDENTIAL_SCHEMA_VERSION,
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(envelope) > MAX_PROVIDER_VAULT_BYTES:
            raise ProviderCredentialError("provider credential vault exceeds its bound")
        temporary = self.root / f".{self.vault_path.name}.{os.getpid()}.tmp"
        try:
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(fd, "wb", closefd=True) as stream:
                stream.write(envelope)
                stream.flush()
                os.fsync(stream.fileno())
            _harden(temporary, 0o600)
            os.replace(temporary, self.vault_path)
            # POSIX can fsync a directory to make the rename durable. Windows
            # rejects opening directories this way; the replaced file itself
            # was already flushed above.
            if os.name != "nt":
                directory_fd = os.open(self.root, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _metadata(reference: str, entry: Mapping[str, Any]) -> dict[str, Any]:
        provider, nickname = parse_credential_ref(reference)
        return {
            "credential_ref": reference,
            "provider": provider,
            "nickname": nickname,
            "base_url": entry["base_url"],
            "configured": True,
            "created_at_unix_ns": entry["created_at_unix_ns"],
            "updated_at_unix_ns": entry["updated_at_unix_ns"],
            "version": _entry_version(entry),
        }

    def save(
        self,
        provider: str,
        nickname: str,
        secret: str,
        *,
        base_url: str,
        expected_version: Any = _UNCONDITIONAL,
        before_commit=None,
    ) -> Mapping[str, Any]:
        provider = normalize_provider(provider)
        nickname = normalize_nickname(nickname)
        secret = _bounded_secret(secret)
        base_url = normalize_base_url(base_url)
        reference = _credential_key(provider, nickname)
        with self._locked():
            state = self._load()
            entries = dict(state["entries"])
            if reference not in entries and len(entries) >= MAX_PROVIDER_CREDENTIALS:
                raise ProviderCredentialError(
                    "provider credential vault reached its entry limit"
                )
            observed = max(time.time_ns(), 1)
            existing = entries.get(reference)
            _check_expected_entry(existing, expected_version)
            observed = max(observed, existing['updated_at_unix_ns'] + 1 if existing else 1)
            entries[reference] = {
                "base_url": base_url,
                "created_at_unix_ns": (
                    observed if existing is None else existing["created_at_unix_ns"]
                ),
                "secret": secret,
                "updated_at_unix_ns": observed,
                "version": uuid.uuid4().hex,
            }
            state = {
                "schema_version": PROVIDER_CREDENTIAL_SCHEMA_VERSION,
                "entries": entries,
            }
            if before_commit is not None:
                before_commit()
            self._save(state)
            return self._metadata(reference, entries[reference])

    def get(self, credential_ref: str) -> str | None:
        provider, nickname = parse_credential_ref(credential_ref)
        reference = _credential_key(provider, nickname)
        with self._locked():
            entry = self._load()["entries"].get(reference)
            return None if entry is None else entry["secret"]

    def get_for_endpoint(
        self, credential_ref: str, *, provider: str, base_url: str
    ) -> str | None:
        """Read a secret only for its saved provider and exact HTTPS base URL.

        Validate and read within one vault transaction so a concurrent key edit
        cannot change the binding between a metadata check and secret retrieval.
        The ordinary get method remains available for fixed-destination clients.
        """
        saved_provider, nickname = parse_credential_ref(credential_ref)
        if saved_provider != normalize_provider(provider):
            raise ValueError("Saved credential provider does not match the endpoint route")
        base_url = normalize_base_url(base_url)
        reference = _credential_key(saved_provider, nickname)
        with self._locked():
            entry = self._load()["entries"].get(reference)
            if entry is None:
                return None
            if entry["base_url"] != base_url:
                raise ValueError("Saved credential base URL does not match the endpoint route")
            return entry["secret"]

    def list(self, *, provider: str | None = None) -> tuple[Mapping[str, Any], ...]:
        if provider is not None:
            provider = normalize_provider(provider)
        with self._locked():
            entries = self._load()["entries"]
            return tuple(
                self._metadata(reference, entry)
                for reference, entry in sorted(entries.items())
                if provider is None or reference.startswith(provider + ":")
            )

    def delete(self, credential_ref: str, *, expected_version: Any = _UNCONDITIONAL, before_commit=None) -> bool:
        provider, nickname = parse_credential_ref(credential_ref)
        reference = _credential_key(provider, nickname)
        with self._locked():
            state = self._load()
            entries = dict(state["entries"])
            _check_expected_entry(entries.get(reference), expected_version)
            if reference not in entries:
                return False
            del entries[reference]
            if before_commit is not None:
                before_commit()
            self._save(
                {
                    "schema_version": PROVIDER_CREDENTIAL_SCHEMA_VERSION,
                    "entries": entries,
                }
            )
            return True


__all__ = [
    "MAX_PROVIDER_CREDENTIALS",
    "MAX_PROVIDER_SECRET_BYTES",
    "MAX_PROVIDER_VAULT_BYTES",
    "PROVIDER_CREDENTIAL_SCHEMA_VERSION",
    "ProviderCredentialAuthority",
    "ProviderCredentialError",
    "ProviderCredentialIntegrityError",
    "normalize_base_url",
    "normalize_nickname",
    "normalize_provider",
    "parse_credential_ref",
]
