"""Installed-product composition for exact optional native components."""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from sysconfig import get_path
from typing import Any, Mapping
from urllib.parse import urlsplit

from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from .harness_bootstrap import global_resource_broker_from_environment
from .native_artifact_acquisition import (
    CacheOnlyNativeArtifactDownloader,
    HttpsNativeArtifactDownloader,
    QualifiedNativeArtifactAcquirer,
)
from .native_component_installation import (
    NativeComponentInstallationReceipt,
    QualifiedNativeComponentInstaller,
)
from .native_component_release import (
    NativeComponentReleaseReceipt,
    NativeComponentReleaser,
    validate_native_component_release_plan,
)
from .operation_debug_log import OperationDebugLog
from .optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from .qualified_native_component import (
    BUNDLED_NATIVE_ARTIFACT_ORIGIN,
    QualifiedNativeComponentError,
    QualifiedNativeComponentLock,
    ResourceGovernedNativeComponentProbe,
    resolve_qualified_native_component_lock,
)
from .resource_governed_native_process import ResourceGovernedNativeProcessRunner
from .resource_governed_execution import GlobalResourceLeaseGuard


QUALIFIED_GITHUB_ARTIFACT_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
QUALIFIED_XAI_ARTIFACT_HOSTS = frozenset({"x.ai"})
NATIVE_COMPONENT_REVIEW_BUNDLE_SCHEMA_VERSION = 1
_REVIEW_BUNDLE_FIELDS = frozenset(
    {
        "schema_version",
        "component_id",
        "qualified_lock_sha256",
        "artifact",
        "reviewed_plan",
        "executes_commands",
    }
)
_REVIEW_ARTIFACT_FIELDS = frozenset({"file_name", "bytes", "sha256", "source_origin"})
_OPERATION_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")


class NativeComponentProductError(RuntimeError):
    """The installed product lacks an exact native-component prerequisite."""


def _artifact_projection(lock: QualifiedNativeComponentLock) -> dict[str, Any]:
    return {
        "file_name": lock.artifact_file_name,
        "bytes": lock.artifact_bytes,
        "sha256": lock.artifact_sha256,
        "source_origin": (BUNDLED_NATIVE_ARTIFACT_ORIGIN
            if lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN
            else f"https://{urlsplit(lock.artifact_url).hostname}"),
    }


def validate_native_component_review_bundle(
    value: Mapping[str, Any],
    lock: QualifiedNativeComponentLock,
) -> dict[str, Any]:
    """Validate one saved review bundle against its exact qualified lock."""

    if not isinstance(value, Mapping):
        raise TypeError("native component review bundle must be a mapping")
    if not isinstance(lock, QualifiedNativeComponentLock):
        raise TypeError("lock must be QualifiedNativeComponentLock")
    if set(value) != _REVIEW_BUNDLE_FIELDS:
        raise NativeComponentProductError(
            "reviewed component bundle has incorrect fields"
        )
    schema_version = value["schema_version"]
    if (
        isinstance(schema_version, bool)
        or schema_version != (2 if lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN else NATIVE_COMPONENT_REVIEW_BUNDLE_SCHEMA_VERSION)
    ):
        raise NativeComponentProductError(
            "reviewed component bundle schema is unsupported"
        )
    if (
        value["component_id"] != lock.component_id
        or value["qualified_lock_sha256"] != lock.lock_sha256
        or value["executes_commands"] is not False
    ):
        raise NativeComponentProductError(
            "reviewed component bundle differs from the current catalog lock"
        )
    artifact = value["artifact"]
    if (
        not isinstance(artifact, Mapping)
        or set(artifact) != _REVIEW_ARTIFACT_FIELDS
        or dict(artifact) != _artifact_projection(lock)
    ):
        raise NativeComponentProductError(
            "reviewed component artifact projection differs from the qualified lock"
        )
    reviewed_plan = value["reviewed_plan"]
    if not isinstance(reviewed_plan, Mapping):
        raise NativeComponentProductError(
            "reviewed component bundle has no exact component plan"
        )
    return {
        "schema_version": 2 if lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN else NATIVE_COMPONENT_REVIEW_BUNDLE_SCHEMA_VERSION,
        "component_id": lock.component_id,
        "qualified_lock_sha256": lock.lock_sha256,
        "artifact": dict(artifact),
        "reviewed_plan": dict(reviewed_plan),
        "executes_commands": False,
    }


def _payload_home(cache_root: Path, operation_log: Any) -> Any:
    """Baby step 8 (W2): the payload home on the native cache's store, or None when AR_PAYLOAD_HOME is 0."""
    from .payload_home import PayloadHome, enabled
    if not enabled():
        return None
    return PayloadHome.from_environment(store_root=Path(cache_root) / "artifacts", operation_log=operation_log)


class NativeComponentProductService:
    """Expose review and install using one catalog, state tree, log, and H2 DB."""

    def __init__(
        self,
        *,
        state_root: str | Path,
        cache_root: str | Path,
        log_root: str | Path,
        install_root: str | Path,
        catalog: Mapping[str, Any] | None = None,
        lock_resolver=resolve_qualified_native_component_lock,
        bundled_roots: tuple[Path, ...] | None = None,
    ) -> None:
        self.state_root = Path(os.path.abspath(os.fspath(state_root)))
        self.cache_root = Path(os.path.abspath(os.fspath(cache_root)))
        self.log_root = Path(os.path.abspath(os.fspath(log_root)))
        self.install_root = Path(os.path.abspath(os.fspath(install_root)))
        self.operation_log = OperationDebugLog(self.log_root / "components")
        self.catalog = (load_optional_component_catalog() if catalog is None
                        else validate_optional_component_catalog(catalog))
        if not callable(lock_resolver):
            raise TypeError("native component lock resolver must be callable")
        self.lock_resolver = lock_resolver
        self.bundled_roots = bundled_roots
        self.state_authority = OptionalComponentStateAuthority(
            self.state_root,
            catalog=self.catalog,
            operation_log=self.operation_log,
        )

    @property
    def qualified_component_ids(self) -> tuple[str, ...]:
        """Return native targets whose immutable lock resolves exactly now."""

        result: list[str] = []
        for component in self.catalog["components"]:
            if (
                component["install_method"] != "native_archive"
                or component["target"]["qualification_status"] != "qualified"
            ):
                continue
            # Resolve every advertised lock here so malformed qualified catalog
            # entries fail composition instead of becoming false install offers.
            self._lock(component["id"])
            result.append(component["id"])
        return tuple(sorted(result))

    def _bundled_roots(self) -> tuple[Path, ...]:
        return self.bundled_roots if self.bundled_roots is not None else (
            Path(__file__).resolve().parents[2] / "config/product/native-artifacts",
            Path(__file__).resolve().parent.parent / "agent_rocko_config/product/native-artifacts",
            Path(get_path("data")) / "agent_rocko_config/product/native-artifacts",
        )

    def payload_states(self) -> dict[str, str]:
        """Baby step 8 (W2a C5): for each qualified native component whose bundled package is in none of the image's
        homes, what the payload home would provide (payload_home.STATE_WORDS). Stat calls only."""
        from .payload_home import PayloadFile
        home = _payload_home(self.cache_root, None)
        if home is None:
            return {}
        states = {}
        for component_id in self.qualified_component_ids:
            lock = self._lock(component_id)
            if lock.artifact_url != BUNDLED_NATIVE_ARTIFACT_ORIGIN:
                continue
            if any((root / lock.artifact_file_name).is_file() for root in self._bundled_roots()):
                continue
            try:
                item = PayloadFile(f"native-artifacts/{lock.artifact_file_name}", lock.artifact_sha256,
                                   lock.artifact_bytes)
            except ValueError:
                continue
            states[component_id] = home.state(item)
        return states

    @classmethod
    def from_environment(cls) -> "NativeComponentProductService":
        default_state = (
            Path("/var/lib/agent-rocko") if os.name == "posix" else Path.cwd() / "state"
        )
        default_cache = (
            Path("/var/cache/agent-rocko")
            if os.name == "posix"
            else Path.cwd() / "cache"
        )
        default_log = (
            Path("/var/log/agent-rocko") if os.name == "posix" else Path.cwd() / "logs"
        )
        state_root = Path(os.environ.get("AR_STATE_ROOT", str(default_state)))
        return cls(
            state_root=state_root,
            cache_root=os.environ.get("AR_CACHE_ROOT", str(default_cache)),
            log_root=os.environ.get("AR_LOG_ROOT", str(default_log)),
            install_root=os.environ.get(
                "AR_COMPONENT_ROOT",
                str(state_root / "components" / "runtime"),
            ),
        )

    def _lock(self, component_id: str) -> QualifiedNativeComponentLock:
        matches = [
            item for item in self.catalog["components"] if item["id"] == component_id
        ]
        if (
            len(matches) != 1
            or matches[0]["install_method"] != "native_archive"
            or matches[0]["target"]["qualification_status"] != "qualified"
        ):
            raise NativeComponentProductError(
                "component is not a qualified native-archive target"
            )
        _path, lock = self.lock_resolver(
            matches[0]["target"]["source"]
        )
        if lock.component_id != component_id:
            raise NativeComponentProductError(
                "catalog lock component identity does not match"
            )
        return lock

    def _installed_lock(self, component_id: str) -> QualifiedNativeComponentLock:
        from .native_installed_authority import NativeInstalledAuthorityStore
        entry = self.state_authority.observe()["components"].get(component_id, {})
        installed = NativeInstalledAuthorityStore(self.install_root).selected(component_id, entry)
        if installed is not None:
            return installed[2]
        # Older account archive installs may predate generation receipts. Their exact packaged
        # lock is valid for reviewing/removing that existing tree only.
        if component_id in {"cli.codex", "cli.grok"} and entry.get("status") == "installed":
            _, legacy = self.lock_resolver(f"config/product/component-locks/{component_id}-linux-x86_64.json")
            if (legacy.component_id == component_id and entry.get("installed_version") == legacy.target_version
                    and entry.get("installed_ref") == legacy.target_ref):
                return legacy
        return self._lock(component_id)

    def generation_bindings(self, component_ids, state):
        """Read exact native identities against the caller's state snapshot."""
        from .native_installed_authority import native_generation_binding
        components = {row["id"]: row for row in self.catalog["components"]}
        return {
            component_id: native_generation_binding(state, self._lock(component_id), self.install_root)
            for component_id in component_ids
            if components[component_id]["install_method"] == "native_archive"
            and components[component_id]["target"]["qualification_status"] == "qualified"
        }

    def _planner(self) -> OptionalComponentPlanner:
        """Build only the read-only planner; no runtime authority is composed."""

        return OptionalComponentPlanner(
            self.catalog,
            operation_log=self.operation_log,
        )

    def plan(
        self,
        component_id: str,
        *,
        confirm_expensive: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(confirm_expensive, bool):
            raise TypeError("confirm_expensive must be a boolean")
        lock = self._lock(component_id)
        from .native_installed_authority import native_generation_binding
        planner = self._planner()
        state = self.state_authority.observe()
        plan = planner.plan(
            [component_id], state=state,
            expensive_work_confirmed=confirm_expensive,
            native_generations={component_id: native_generation_binding(state, lock, self.install_root)},
        )
        return {
            "schema_version": 2 if lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN else NATIVE_COMPONENT_REVIEW_BUNDLE_SCHEMA_VERSION,
            "component_id": component_id,
            "qualified_lock_sha256": lock.lock_sha256,
            "artifact": _artifact_projection(lock),
            "reviewed_plan": plan,
            "executes_commands": False,
        }

    def plan_release(self, component_id: str) -> dict[str, Any]:
        """Return a non-executing release plan bound to current state and disk."""

        lock = self._installed_lock(component_id)
        return NativeComponentReleaser(
            state_authority=self.state_authority,
            operation_log=self.operation_log,
            install_root=self.install_root,
        ).plan(lock)

    @staticmethod
    def _approved_hosts(lock: QualifiedNativeComponentLock) -> frozenset[str]:
        source_host = (urlsplit(lock.artifact_url).hostname or "").lower()
        policies = {
            "github.com": QUALIFIED_GITHUB_ARTIFACT_HOSTS,
            "x.ai": QUALIFIED_XAI_ARTIFACT_HOSTS,
        }
        try:
            return policies[source_host]
        except KeyError as error:
            raise QualifiedNativeComponentError(
                "native artifact source has no qualified redirect-host policy"
            ) from error

    def install(
        self,
        component_id: str,
        reviewed_bundle: Mapping[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
        timeout_seconds: float,
        _parent_probe=None,
    ) -> NativeComponentInstallationReceipt:
        """Log the complete native request boundary, including preflight failures."""

        with self.operation_log.operation(
            event_type="components.native.request",
            component="native-component-product",
            message="Qualified native component request",
            correlation={
                "component_id": str(component_id)[:256],
                "operation_id": str(operation_id)[:256],
            },
            details={
                "confirmed": confirmed,
                "timeout_seconds": timeout_seconds,
            },
        ):
            return self._install(
                component_id,
                reviewed_bundle,
                confirmed=confirmed,
                operation_id=operation_id,
                timeout_seconds=timeout_seconds,
                _parent_probe=_parent_probe,
            )

    def _install(
        self,
        component_id: str,
        reviewed_bundle: Mapping[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
        timeout_seconds: float,
        _parent_probe=None,
    ) -> NativeComponentInstallationReceipt:
        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be a boolean")
        if not confirmed:
            raise NativeComponentProductError(
                "native component installation requires explicit confirmation"
            )
        if (
            not isinstance(operation_id, str)
            or _OPERATION_ID.fullmatch(operation_id) is None
        ):
            raise NativeComponentProductError("operation_id is invalid")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1 <= float(timeout_seconds) <= 1800
        ):
            raise NativeComponentProductError(
                "component download timeout is outside 1..1800 seconds"
            )
        if not sys.platform.startswith("linux"):
            raise NativeComponentProductError(
                "qualified native components install only inside Agent Rocko Linux"
            )
        lock = self._lock(component_id)
        validated_bundle = validate_native_component_review_bundle(
            reviewed_bundle, lock
        )
        resource = global_resource_broker_from_environment(
            state_root=self.state_root,
            log_root=self.log_root,
        )
        activity_resources = resource.configuration.activity_resources
        missing = {
            "component_download",
            "component_probe",
        } - set(activity_resources)
        if missing:
            raise NativeComponentProductError(
                "global resource configuration lacks component activity profiles: "
                + ", ".join(sorted(missing))
            )
        lease_seconds = resource.configuration.lease_duration_seconds
        if timeout_seconds + 5 > lease_seconds:
            raise NativeComponentProductError(
                "component download timeout must leave five seconds for H2 cleanup"
            )
        started_at_ns = max(time.time_ns(), 1)
        lease_duration_ns = lease_seconds * 1_000_000_000
        download_request = GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"component-download/{operation_id}",
            operation_id,
            f"component-download/{component_id}",
            "system",
            resource.configuration.owner_instance_id,
            AdmissionClass("batch"),
            activity_resources["component_download"],
            started_at_ns,
            lease_duration_ns,
            500,
            True,
        )
        probe_sequence = 0

        def probe_request_factory(
            _executable: Path,
            *,
            phase: str,
            timeout_seconds: float,
        ) -> GlobalResourceRequest:
            nonlocal probe_sequence
            probe_sequence += 1
            now_ns = max(time.time_ns(), 1)
            requested_lease_ns = int((timeout_seconds + 5) * 1_000_000_000)
            if requested_lease_ns > lease_duration_ns:
                raise NativeComponentProductError(
                    "component probe timeout exceeds the configured H2 lease"
                )
            return GlobalResourceRequest(
                GLOBAL_RESOURCE_SCHEMA_VERSION,
                f"component-probe/{operation_id}/{phase}/{probe_sequence}",
                operation_id,
                f"component-probe/{component_id}/{phase}/{probe_sequence}",
                "verification",
                resource.configuration.owner_instance_id,
                AdmissionClass("batch"),
                activity_resources["component_probe"],
                now_ns,
                requested_lease_ns,
                750,
                False,
            )

        probe = ResourceGovernedNativeComponentProbe(
            ResourceGovernedNativeProcessRunner(
                resource.broker,
                self.log_root / "components" / "processes",
            ),
            probe_request_factory,
        )
        acquirer = QualifiedNativeArtifactAcquirer(
            cache_root=self.cache_root,
            broker=resource.broker,
            bundled_roots=self._bundled_roots(),
            downloader=(CacheOnlyNativeArtifactDownloader()
                if lock.artifact_url == BUNDLED_NATIVE_ARTIFACT_ORIGIN
                else HttpsNativeArtifactDownloader(allowed_redirect_hosts=self._approved_hosts(lock))),
            operation_log=self.operation_log,
            payload_home=_payload_home(self.cache_root, self.operation_log),
        )
        installer = QualifiedNativeComponentInstaller(
            state_authority=self.state_authority,
            operation_log=self.operation_log,
            acquirer=acquirer,
            install_root=self.install_root,
            probe=probe if _parent_probe is None else _parent_probe,
            lock_resolver=self.lock_resolver,
        )
        return installer.install(
            lock,
            validated_bundle["reviewed_plan"],
            download_request,
            confirmed=confirmed,
            operation_id=operation_id,
            timeout_seconds=timeout_seconds,
        )

    def release(
        self,
        component_id: str,
        reviewed_plan: Mapping[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
    ) -> NativeComponentReleaseReceipt:
        """Log the complete release boundary, including preflight failures."""

        with self.operation_log.operation(
            event_type="components.native.release-request",
            component="native-component-product",
            message="Qualified native component release request",
            correlation={
                "component_id": str(component_id)[:256],
                "operation_id": str(operation_id)[:256],
            },
            details={"confirmed": confirmed},
        ):
            return self._release(
                component_id,
                reviewed_plan,
                confirmed=confirmed,
                operation_id=operation_id,
            )

    def _release(
        self,
        component_id: str,
        reviewed_plan: Mapping[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
    ) -> NativeComponentReleaseReceipt:
        """Release one exact native component under a global H2 resource lease."""

        if not isinstance(confirmed, bool):
            raise TypeError("confirmed must be a boolean")
        if not confirmed:
            raise NativeComponentProductError(
                "native component release requires explicit confirmation"
            )
        if (
            not isinstance(operation_id, str)
            or _OPERATION_ID.fullmatch(operation_id) is None
        ):
            raise NativeComponentProductError("operation_id is invalid")
        if not sys.platform.startswith("linux"):
            raise NativeComponentProductError(
                "qualified native components release only inside Agent Rocko Linux"
            )
        lock = self._installed_lock(component_id)
        validated_plan = validate_native_component_release_plan(reviewed_plan, lock)
        resource = global_resource_broker_from_environment(
            state_root=self.state_root,
            log_root=self.log_root,
        )
        activity_resources = resource.configuration.activity_resources
        if "component_release" not in activity_resources:
            raise NativeComponentProductError(
                "global resource configuration lacks component activity profile: "
                "component_release"
            )
        now_ns = max(time.time_ns(), 1)
        request = GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            f"component-release/{operation_id}",
            operation_id,
            f"component-release/{component_id}",
            "system",
            resource.configuration.owner_instance_id,
            AdmissionClass("batch"),
            activity_resources["component_release"],
            now_ns,
            resource.configuration.lease_duration_seconds * 1_000_000_000,
            900,
            False,
        )
        releaser = NativeComponentReleaser(
            state_authority=self.state_authority,
            operation_log=self.operation_log,
            install_root=self.install_root,
        )
        with GlobalResourceLeaseGuard(resource.broker, request) as lease:
            return releaser.release(
                lock,
                validated_plan,
                confirmed=confirmed,
                operation_id=operation_id,
                h2_lease_id=lease.lease_id,
            )


__all__ = [
    "NATIVE_COMPONENT_REVIEW_BUNDLE_SCHEMA_VERSION",
    "QUALIFIED_GITHUB_ARTIFACT_HOSTS",
    "QUALIFIED_XAI_ARTIFACT_HOSTS",
    "NativeComponentProductError",
    "NativeComponentProductService",
    "validate_native_component_review_bundle",
]
