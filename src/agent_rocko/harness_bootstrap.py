"""Environment bootstrap for the optional unified model harness."""

from __future__ import annotations

import math
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable, Mapping
from typing import Any

from .global_resource_broker import GlobalResourceBroker
from .distro_containment import DistroProcessContainment
from .global_resource_configuration import GlobalResourceConfiguration
from .harness_event_store import HarnessEventStore
from .agent_skill_packages import AgentSkillPackageAuthority
from .learned_artifact_authority import LearnedArtifactAuthority
from .harness_routing import default_harness_routing_policy
from .model_harness_runtime import ModelHarnessRuntime
from .model_provider import ModelRoute, OpenAICompatibleModelAdapter
from .native_cli_provider import (
    AntigravityCliModelAdapter,
    CONFIGURED_DEFAULT_MODEL,
    CodexCliModelAdapter,
    GrokCliModelAdapter,
    _grok_mcp_config_bytes,
    _resolve_executable,
)
from .claude_sdk_provider import ClaudeSdkModelAdapter
from .operation_debug_log import OperationDebugLog
from .provider_credentials import ProviderCredentialAuthority, provider_credential_root
from .production_learning import ProductionLearningTrajectoryRecorder
from .published_skill_routing import (
    PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
    PublishedSkillRouteAuthority,
    PublishedSkillRouteManifest,
    compose_published_skill_routing_policy,
    load_published_skill_route_manifest,
)
from .product_source import resolve_product_source_root
from .resource_governed_execution import HarnessResourceGovernor


MODEL_HARNESS_ENABLE_ENV = "AR_ENABLE_MODEL_HARNESS"
GLOBAL_RESOURCE_BROKER_ENABLE_ENV = "AR_ENABLE_GLOBAL_RESOURCE_BROKER"
DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG = Path(
    "/var/lib/agent-rocko/resources/config.json"
)
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


@dataclass
class HarnessBootstrap:
    runtime: ModelHarnessRuntime
    repository_root: Path
    resource_broker: GlobalResourceBroker | None = None
    worker_capacity: int = 1
    reviewer_capacity: int = 1
    skill_route_authority: PublishedSkillRouteAuthority | None = None
    learning_recorder: ProductionLearningTrajectoryRecorder | None = None

    def fixed_route_statuses(self) -> tuple[Mapping[str, Any], ...]:
        """Project exact fixed-route occupancy without exposing endpoints."""

        statuses: list[Mapping[str, Any]] = []
        for role in ("worker", "reviewer"):
            executor = getattr(self.runtime, role)
            if executor is None:
                continue
            capacity = getattr(self, f"{role}_capacity")
            if (
                isinstance(capacity, bool)
                or not isinstance(capacity, int)
                or not 1 <= capacity <= 64
            ):
                raise ValueError(f"{role}_capacity must be between 1 and 64")
            activity = self.runtime.route_activity(executor.route)
            active = activity["active_invocation_count"]
            call_details = {}
            if "active_calls" in activity:
                calls = [call for call in activity["active_calls"] if call["route_ref"] == f"model-route:{role}"]
                active = len(calls)
                call_details["active_calls"] = calls[:64]
            accepting = activity["accepting"]
            if isinstance(active, bool) or not isinstance(active, int) or active < 0:
                raise RuntimeError(f"fixed {role} route occupancy is invalid")
            # Only the broker limits a fixed route, so more calls than declared are real, not a fault.
            capacity = max(capacity, active)
            available = capacity - active if accepting else 0
            from .local_primary import LocalPrimaryExecutor
            local_status = executor.primary_status() if isinstance(executor, LocalPrimaryExecutor) else None
            local_projection = {}
            if local_status is not None:
                # A fixed caller and its shared native pool have different slot
                # populations. Keep both counts rather than forcing native
                # active calls into the caller's declared capacity.
                native = {
                    "capacity": executor.configuration.capacity,
                    "active_invocation_count": local_status["active_invocation_count"],
                    "available_capacity": local_status["available_capacity"],
                    "resource_admission": local_status.get("resource_admission"),
                }
                published = accepting and local_status["published"]
                effective = min(available, native["available_capacity"])
                if native["resource_admission"] is not None:
                    effective = min(effective, native["resource_admission"]["available"])
                local_projection = {
                    **{key: local_status[key] for key in (
                        "state", "active_health", "worker_generation")},
                    "published": published,
                    "available_capacity": available if published else 0,
                    "capacity_state": ("not_accepting" if not published else
                                       "saturated" if available == 0 else "available"),
                    "request_context_tokens": executor.configuration.request_context_tokens,
                    "local_model_admission": native,
                    "effective_available_capacity": effective if published else 0,
                }
            statuses.append(
                {
                    "route_ref": f"model-route:{role}",
                    "status_kind": "managed_private_worker" if local_status is not None else "fixed_harness",
                    "state": "ready" if accepting else "stopping",
                    "published": accepting,
                    "active_health": None,
                    "worker_generation": None,
                    "capacity": capacity,
                    "active_invocation_count": active,
                    **call_details,
                    "available_capacity": available,
                    "queued_invocation_count": activity.get("queued_invocation_count", 0),
                    "queueing_enabled": True,
                    "capacity_state": (
                        "not_accepting"
                        if not accepting
                        else "saturated"
                        if available == 0
                        else "available"
                    ),
                    **local_projection,
                }
            )
        return tuple(statuses)


@dataclass(frozen=True)
class GlobalResourceBootstrap:
    broker: GlobalResourceBroker
    configuration: GlobalResourceConfiguration
    state_root: Path
    log_root: Path


def model_harness_enabled() -> bool:
    return os.environ.get(MODEL_HARNESS_ENABLE_ENV, "").strip().lower() in _TRUE_VALUES


def global_resource_broker_enabled() -> bool:
    configured = os.environ.get(GLOBAL_RESOURCE_BROKER_ENABLE_ENV)
    if configured is not None:
        return configured.strip().lower() in _TRUE_VALUES
    return (
        os.name == "posix"
        and Path("/etc/agent-rocko-release").is_file()
        and DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG.is_file()
    )


def _required_environment(name: str, environ=os.environ) -> str:
    value = environ.get(name)
    if value is None or not value.strip():
        raise ValueError(f"{name} is required when the model harness is enabled")
    return value.strip()


def _declared_capacity(name: str) -> int:
    raw = os.environ.get(name, "1").strip()
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if not 1 <= value <= 64:
        raise ValueError(f"{name} must be between 1 and 64")
    return value


def _context_tokens(prefix: str, environ=os.environ) -> int:
    raw = environ.get(f"{prefix}_CONTEXT_TOKENS", "32768").strip()
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{prefix}_CONTEXT_TOKENS must be an integer") from error
    if not 512 <= value <= 2_097_152:
        raise ValueError(
            f"{prefix}_CONTEXT_TOKENS must be between 512 and 2097152"
        )
    return value


def _api_key(prefix: str, state_root: Path, route: ModelRoute, environ=os.environ) -> str | None:
    variable_name = environ.get(f"{prefix}_API_KEY_ENV", "").strip()
    credential_ref = environ.get(f"{prefix}_CREDENTIAL_REF", "").strip()
    if variable_name and credential_ref:
        raise ValueError(
            f"{prefix} must use either API_KEY_ENV or CREDENTIAL_REF, not both"
        )
    if credential_ref:
        credential_root = provider_credential_root(state_root)
        value = ProviderCredentialAuthority(credential_root).get_for_endpoint(
            credential_ref, provider=route.provider_id, base_url=route.endpoint
        )
        if value is None:
            raise ValueError(
                f"configured provider credential is unavailable: {credential_ref}"
            )
        return value
    if not variable_name:
        return None
    value = environ.get(variable_name)
    if value is None or not value:
        raise ValueError(
            f"configured API-key environment variable is unavailable: {variable_name}"
        )
    return value


def _cli_environment(
    prefix: str,
    *,
    transport: str,
    cli_root: Path,
    scratch_root: Path,
    create: bool = True,
    environ=os.environ,
) -> dict[str, str]:
    home_root = cli_root / "home"
    if create:
        for path in (home_root, home_root / ".config", home_root / ".cache", home_root / ".local/share"):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = {
        "HOME": str(home_root),
        "TMPDIR": str(scratch_root),
        "TMP": str(scratch_root),
        "TEMP": str(scratch_root),
        "XDG_CONFIG_HOME": str(home_root / ".config"),
        "XDG_CACHE_HOME": str(home_root / ".cache"),
        "XDG_DATA_HOME": str(home_root / ".local" / "share"),
    }
    if transport == "codex_cli":
        codex_home = home_root / ".codex"
        if create:
            codex_home.mkdir(parents=True, exist_ok=True, mode=0o700)
        result["CODEX_HOME"] = str(codex_home)
    elif transport == "grok_cli":
        grok_home = home_root / ".grok"
        if create:
            (grok_home / "logs").mkdir(parents=True, exist_ok=True, mode=0o700)
        result.update(
            {
                "GROK_HOME": str(grok_home),
                "GROK_LOG_FILE": str(grok_home / "logs" / "agent-rocko.jsonl"),
                "GROK_NO_AUTO_UPDATE": "1",
                "GROK_DISABLE_AUTOUPDATER": "1",
                "GROK_MEMORY": "0",
            }
        )
    elif transport == "antigravity_cli":
        agy_home = home_root / ".gemini" / "antigravity-cli"
        if create:
            agy_home.mkdir(parents=True, exist_ok=True, mode=0o700)
            (home_root / ".gemini" / "config").mkdir(parents=True, exist_ok=True, mode=0o700)
        result.update(
            {
                "AGY_CLI_DISABLE_AUTO_UPDATE": "1",
                "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1",
            }
        )
    variable_name = environ.get(f"{prefix}_CREDENTIAL_ENV", "").strip()
    if not variable_name:
        return result
    value = environ.get(variable_name)
    if value is None or not value:
        raise ValueError(
            "configured CLI credential environment variable is unavailable: "
            f"{variable_name}"
        )
    if variable_name in result:
        raise ValueError("CLI credential variable cannot replace an AR runtime path")
    result[variable_name] = value
    return result


def _native_cli_executable(prefix: str, transport: str, state_root: Path, environ=os.environ) -> str:
    configured = environ.get(f"{prefix}_EXECUTABLE", "").strip()
    if configured:
        return configured
    component_id, executable_name = {
        "codex_cli": ("cli.codex", "codex"),
        "grok_cli": ("cli.grok", "grok"),
        "antigravity_cli": ("cli.antigravity", "agy"),
    }[transport]
    component_root = Path(
        environ.get(
            "AR_COMPONENT_ROOT",
            str(state_root / "components" / "runtime"),
        )
    ).resolve(strict=False)
    candidate = component_root / "components" / component_id / "bin" / executable_name
    # The user may not have installed this CLI yet. Keep the
    # fallback app-owned; never dispatch an unrelated PATH/Windows CLI meanwhile.
    return str(candidate)


def _native_mcp_executable() -> str | None:
    configured = os.environ.get("AR_NATIVE_MCP_EXECUTABLE", "").strip()
    return configured or shutil.which("agent-rocko-mcp")


def _write_grok_project_mcp(
    workspace_root: Path, executable: str, *, enabled: bool = True,
) -> None:
    config_root = workspace_root / ".grok"
    config_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if config_root.is_symlink() or not config_root.is_dir():
        raise ValueError("AR-owned Grok MCP configuration root is invalid")
    config = config_root / "config.toml"
    expected = _grok_mcp_config_bytes(executable, enabled=enabled)
    if config.exists():
        if (
            config.is_symlink()
            or not config.is_file()
            or config.stat().st_nlink != 1
            or config.stat().st_size != len(expected)
            or config.read_bytes() != expected
        ):
            raise ValueError(
                "AR-owned Grok MCP configuration differs from its exact content. "
                "Restore the configured MCP executable path or choose a new role CLI_ROOT; "
                "existing configurations are never overwritten. A new CLI home may need sign-in."
            )
        return
    descriptor = os.open(config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(expected)
        stream.flush()
        os.fsync(stream.fileno())


def _adapter(
    prefix: str,
    *,
    timeout_seconds: float,
    state_root: Path,
    operation_log: OperationDebugLog | None = None,
    environ=os.environ,
) -> OpenAICompatibleModelAdapter | CodexCliModelAdapter | GrokCliModelAdapter | ClaudeSdkModelAdapter | AntigravityCliModelAdapter:
    if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
        raise TypeError("operation_log must be an OperationDebugLog or None")
    transport = (
        environ.get(f"{prefix}_TRANSPORT", "openai_compatible").strip().lower()
    )
    if transport in {"codex_cli", "grok_cli", "claude_agent_sdk", "antigravity_cli"}:
        cli_root = Path(
            environ.get(f"{prefix}_CLI_ROOT")
            or state_root / "harness" / "native-cli" / prefix.removeprefix("AR_HARNESS_").lower()
        ).expanduser().resolve(strict=False)
        workspace_root = cli_root / "workspace"
        scratch_root = cli_root / "scratch"
        from .gateway_cli_routes import account_runtime_installed
        pending = not environ.get(f"{prefix}_EXECUTABLE", "").strip() and not account_runtime_installed(state_root, transport)
        mcp_executable = None if transport in {"claude_agent_sdk", "antigravity_cli"} else _native_mcp_executable()
        if mcp_executable is not None:
            mcp_executable = _resolve_executable(mcp_executable)
        mediated_workspace_root = cli_root / "mediated-workspace" if transport == "grok_cli" and mcp_executable else None

        def prepare():
            workspace_root.mkdir(parents=True, exist_ok=True)
            scratch_root.mkdir(parents=True, exist_ok=True)
            if mediated_workspace_root is not None:
                _write_grok_project_mcp(workspace_root, mcp_executable)
                mediated_workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
                if mediated_workspace_root.is_symlink() or not mediated_workspace_root.is_dir():
                    raise ValueError("AR-owned Grok mediated workspace is invalid")
                _write_grok_project_mcp(mediated_workspace_root, mcp_executable, enabled=False)

        if not pending:
            prepare()
        environment = _cli_environment(prefix, transport=transport, cli_root=cli_root,
                                       scratch_root=scratch_root, create=not pending, environ=environ)
        model = environ.get(f"{prefix}_MODEL", CONFIGURED_DEFAULT_MODEL).strip()
        if not model:
            model = CONFIGURED_DEFAULT_MODEL
        context_tokens = _context_tokens(prefix, environ)
        cli_timeout = environ.get(f"{prefix}_TIMEOUT_SECONDS", "").strip()
        if cli_timeout:
            seconds = int(cli_timeout)
            if not 1 <= seconds <= 3600:
                raise ValueError(f"{prefix}_TIMEOUT_SECONDS must be between 1 and 3600")
            timeout_seconds = min(timeout_seconds, seconds)
        native_adapter: CodexCliModelAdapter | GrokCliModelAdapter | ClaudeSdkModelAdapter | AntigravityCliModelAdapter
        if transport == "claude_agent_sdk":
            # Explicit overrides remain supported. Otherwise execution binds the
            # current app-owned SDK release under its shared runtime lease.
            import sys
            configured_sdk = environ.get(f"{prefix}_EXECUTABLE", "").strip()
            executable = configured_sdk or sys.executable
            if environ.get(f"{prefix}_CREDENTIAL_ENV", "").strip():
                raise ValueError("Claude SDK uses its isolated Claude plan login, not API-key credentials")
            native_adapter = ClaudeSdkModelAdapter(
                model="sonnet" if model == CONFIGURED_DEFAULT_MODEL else model,
                reasoning_effort=environ.get(f"{prefix}_REASONING_EFFORT", "medium").strip() or "medium",
                executable=executable, workspace_root=workspace_root, scratch_root=scratch_root,
                managed_sdk_state_root=None if configured_sdk else state_root,
                # Reuse the existing portable primary login; do not copy tokens.
                # An explicit role CLI_ROOT still selects a separate account.
                claude_config_dir=(None if environ.get(f"{prefix}_CLI_ROOT") else
                    state_root / "harness" / "native-cli" / "worker" / "home" / ".claude"),
                timeout_seconds=timeout_seconds, environment=environment, operation_log=operation_log,
            )
        elif transport == "codex_cli":
            from .codex_sdk_provider import CodexSdkModelAdapter
            native_adapter = CodexSdkModelAdapter(
                model=model,
                reasoning_effort=environ.get(f"{prefix}_REASONING_EFFORT", "").strip() or None,
                service_tier=environ.get(f"{prefix}_SERVICE_TIER", "").strip() or None,
                executable=_native_cli_executable(prefix, transport, state_root, environ),
                managed_cli_state_root=None if environ.get(f"{prefix}_EXECUTABLE", "").strip() else state_root,
                workspace_root=workspace_root,
                scratch_root=scratch_root,
                timeout_seconds=timeout_seconds,
                environment=environment,
                mcp_executable=mcp_executable,
                operation_log=operation_log,
            )
        elif transport == "antigravity_cli":
            native_adapter = AntigravityCliModelAdapter(
                model=model,
                reasoning_effort=environ.get(f"{prefix}_REASONING_EFFORT", "").strip() or None,
                executable=_native_cli_executable(prefix, transport, state_root, environ),
                managed_cli_state_root=None if environ.get(f"{prefix}_EXECUTABLE", "").strip() else state_root,
                workspace_root=workspace_root,
                scratch_root=scratch_root,
                timeout_seconds=timeout_seconds,
                environment=environment,
                operation_log=operation_log,
            )
        else:
            native_adapter = GrokCliModelAdapter(
                model=model,
                reasoning_effort=environ.get(f"{prefix}_REASONING_EFFORT", "").strip() or None,
                max_turns=int(environ[f"{prefix}_MAX_TURNS"]) if environ.get(f"{prefix}_MAX_TURNS", "").strip() else None,
                executable=_native_cli_executable(prefix, transport, state_root, environ),
                managed_cli_state_root=None if environ.get(f"{prefix}_EXECUTABLE", "").strip() else state_root,
                workspace_root=workspace_root,
                scratch_root=scratch_root,
                timeout_seconds=timeout_seconds,
                environment=environment,
                mcp_executable=mcp_executable,
                operation_log=operation_log,
                mediated_workspace_root=mediated_workspace_root,
            )
        if pending:
            from threading import Lock
            from .model_provider import ModelProviderError
            lock = Lock()
            def prepare_installed_profile():
                nonlocal pending
                with lock:
                    if not pending:
                        return
                    if not account_runtime_installed(state_root, transport):
                        raise ModelProviderError("provider_unavailable", "Install the account runtime in Runtime updates.")
                    prepare()
                    _cli_environment(prefix, transport=transport, cli_root=cli_root, scratch_root=scratch_root, environ=environ)
                    pending = False
            native_adapter.prepare_profile = prepare_installed_profile
        if not environ.get(f"{prefix}_EXECUTABLE", "").strip():
            native_adapter.software_installed = lambda: account_runtime_installed(state_root, transport)
        native_adapter.harness_profile = prefix.removeprefix('AR_HARNESS_').lower()
        native_adapter.context_tokens = context_tokens
        native_adapter.context_budget_source = 'harness_setting'
        return native_adapter.bind_mediated()
    if transport != "openai_compatible":
        raise ValueError(
            f"{prefix}_TRANSPORT must be openai_compatible, codex_cli, grok_cli, claude_agent_sdk, or antigravity_cli"
        )
    route = ModelRoute(
        provider_id=environ.get(
            f"{prefix}_PROVIDER_ID", prefix.removeprefix("AR_HARNESS_").lower()
        ).strip(),
        endpoint=_required_environment(f"{prefix}_ENDPOINT", environ),
        model=_required_environment(f"{prefix}_MODEL", environ),
        privacy=environ.get(f"{prefix}_PRIVACY", "local_only").strip(),
    )
    role_timeout = environ.get(f"{prefix}_TIMEOUT_SECONDS", "").strip()
    if role_timeout:
        seconds = float(role_timeout)
        if not math.isfinite(seconds) or not 0.1 <= seconds <= 3600:
            raise ValueError(f"{prefix}_TIMEOUT_SECONDS must be between 0.1 and 3600")
        timeout_seconds = min(timeout_seconds, seconds)
    return OpenAICompatibleModelAdapter(
        route,
        api_key=_api_key(prefix, state_root, route, environ),
        timeout_seconds=timeout_seconds,
        context_tokens=_context_tokens(prefix, environ),
    )


def _resource_configuration(
    state_root: Path,
    log_root: Path,
    *,
    containment: DistroProcessContainment | None,
    resource_broker: GlobalResourceBroker | None = None,
) -> tuple[GlobalResourceBroker, HarnessResourceGovernor] | tuple[None, None]:
    if not global_resource_broker_enabled():
        if resource_broker is not None:
            raise ValueError("a resource broker was supplied while H2 is disabled")
        return None, None
    if resource_broker is None:
        bootstrap = global_resource_broker_from_environment(
            state_root=state_root,
            log_root=log_root,
        )
        configuration = bootstrap.configuration
        broker = bootstrap.broker
    else:
        if not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be a GlobalResourceBroker or null")
        configured_path = os.environ.get("AR_GLOBAL_RESOURCE_CONFIG", "").strip()
        if (
            not configured_path
            and not DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG.is_file()
        ):
            raise ValueError(
                "AR_GLOBAL_RESOURCE_CONFIG is required outside an initialized distro"
            )
        path = Path(
            configured_path or DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG
        ).resolve(strict=True)
        if path.is_symlink() or not path.is_file():
            raise ValueError("AR_GLOBAL_RESOURCE_CONFIG must be a real file")
        configuration = GlobalResourceConfiguration.from_file(path)
        broker = resource_broker
        if broker.broker_id != configuration.broker_id:
            raise ValueError(
                "supplied resource broker identity differs from configuration"
            )
        expected_database = Path(
            os.environ.get(
                "AR_GLOBAL_RESOURCE_DATABASE",
                str(state_root / "resources" / "global.sqlite3"),
            )
        ).resolve(strict=False)
        if broker.database_path != expected_database:
            raise ValueError(
                "supplied resource broker database differs from configuration"
            )
    return broker, HarnessResourceGovernor(
        broker,
        owner_instance_id=configuration.owner_instance_id,
        phase_resources=dict(configuration.phase_resources),
        provider_cost_microunits_per_token=dict(
            configuration.provider_cost_microunits_per_token
        ),
        lease_duration_ns=configuration.lease_duration_seconds * 1_000_000_000,
        containment=containment,
    )


def _default_runtime_root(name: str, posix_root: str) -> Path:
    """S1-P2-3: the default state or log root when AR_STATE_ROOT / AR_LOG_ROOT is unset.

    POSIX keeps its fixed system path. Elsewhere the root belongs to this installation (beside its
    source tree), never to whatever directory the caller happened to start in.
    """
    if os.name == "posix":
        return Path(posix_root)
    try:
        installation_root = resolve_product_source_root()
    except ValueError:
        installation_root = Path(__file__).resolve().parents[2]
    return installation_root / name


def global_resource_broker_from_environment(
    *,
    state_root: str | Path | None = None,
    log_root: str | Path | None = None,
) -> GlobalResourceBootstrap:
    """Open the one configured persistent H2 authority for any product consumer."""

    if not global_resource_broker_enabled():
        raise ValueError("global resource broker is not enabled")
    default_state_root = _default_runtime_root("state", "/var/lib/agent-rocko")
    default_log_root = _default_runtime_root("logs", "/var/log/agent-rocko")
    resolved_state_root = Path(
        state_root
        if state_root is not None
        else os.environ.get("AR_STATE_ROOT", str(default_state_root))
    ).resolve(strict=False)
    resolved_log_root = Path(
        log_root
        if log_root is not None
        else os.environ.get("AR_LOG_ROOT", str(default_log_root))
    ).resolve(strict=False)
    configured_path = os.environ.get("AR_GLOBAL_RESOURCE_CONFIG", "").strip()
    if not configured_path and not DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG.is_file():
        raise ValueError(
            "AR_GLOBAL_RESOURCE_CONFIG is required outside an initialized distro"
        )
    path = Path(configured_path or DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG).resolve(
        strict=True
    )
    if path.is_symlink() or not path.is_file():
        raise ValueError("AR_GLOBAL_RESOURCE_CONFIG must be a real file")
    configuration = GlobalResourceConfiguration.from_file(path)
    broker_path = Path(
        os.environ.get(
            "AR_GLOBAL_RESOURCE_DATABASE",
            str(resolved_state_root / "resources" / "global.sqlite3"),
        )
    ).resolve(strict=False)
    from .host_resource_pressure import HostResourcePressureGuard

    broker = GlobalResourceBroker(
        broker_path,
        configuration.budget,
        broker_id=configuration.broker_id,
        provider_quota_limits=configuration.provider_quota_limits,
        debug_log=OperationDebugLog(resolved_log_root / "resources"),
        pressure_guard=HostResourcePressureGuard(),
    )
    return GlobalResourceBootstrap(
        broker,
        configuration,
        resolved_state_root,
        resolved_log_root,
    )


def inference_runtime_from_environment(
    *, state_root: Path, log_root: Path,
    containment: DistroProcessContainment | None = None,
    resource_broker: GlobalResourceBroker | None = None,
    model_observation_sink=None,
) -> ModelHarnessRuntime:
    """Compose the same durable execution spine without a default chat agent."""
    _, governor = _resource_configuration(
        state_root, log_root, containment=containment, resource_broker=resource_broker,
    )
    return ModelHarnessRuntime(
        HarnessEventStore(state_root / "harness" / "events.sqlite3"), None,
        artifact_root=state_root / "harness" / "artifacts",
        debug_log=OperationDebugLog(log_root / "harness"),
        resource_governor=governor, model_observation_sink=model_observation_sink,
    )


def model_harness_from_environment(
    *,
    worker_executor: Any | None = None,
    empty_primary: bool = False,
    containment: DistroProcessContainment | None = None,
    model_observation_sink: Callable[[Mapping[str, Any]], None] | None = None,
    context_observation_sink: Callable[[Mapping[str, Any]], None] | None = None,
    resource_broker: GlobalResourceBroker | None = None,
) -> HarnessBootstrap:
    """Build the primary chat runtime with an optional independent reviewer."""

    if not model_harness_enabled() and not empty_primary:
        raise ValueError("model harness is not enabled")
    try:
        timeout_seconds = float(
            os.environ.get("AR_HARNESS_MODEL_TIMEOUT_SECONDS", "120")
        )
    except ValueError as exc:
        raise ValueError("AR_HARNESS_MODEL_TIMEOUT_SECONDS must be numeric") from exc
    if not math.isfinite(timeout_seconds):
        raise ValueError("AR_HARNESS_MODEL_TIMEOUT_SECONDS must be finite")

    default_state_root = _default_runtime_root("state", "/var/lib/agent-rocko")
    default_log_root = _default_runtime_root("logs", "/var/log/agent-rocko")
    state_root = Path(os.environ.get("AR_STATE_ROOT", str(default_state_root))).resolve(
        strict=False
    )
    log_root = Path(os.environ.get("AR_LOG_ROOT", str(default_log_root))).resolve(
        strict=False
    )
    configured_repository_root = os.environ.get("AR_HARNESS_REPOSITORY_ROOT")
    repository_root = (
        resolve_product_source_root()
        if configured_repository_root is None
        else Path(configured_repository_root).resolve(strict=True)
    )
    if not repository_root.is_dir():
        raise ValueError("AR_HARNESS_REPOSITORY_ROOT must be a directory")

    operation_log = OperationDebugLog(log_root)
    from .model_call_watch import use_log
    use_log(operation_log)
    from .model_route_cooling import use_path
    use_path(state_root / "harness" / "route-state.json")
    from .model_request_context import use_limits_root  # Source332a: learned windows and ceilings are saved.
    use_limits_root(state_root)
    from .account_facts import use_path as use_account_facts  # Source332a: balances and limit facts are saved.
    use_account_facts(state_root / "harness" / "account-facts.json")
    from .person_clock import use_path as use_person_clock  # Source335a X3: the person's zone, from the page.
    use_person_clock(state_root / "harness" / "person-clock.json")
    from .model_call_record import use_record  # Source281 (shadow): what a learned thinking stop will be tuned from.
    use_record(state_root / "harness" / "model-call-record.sqlite3")
    worker = worker_executor if empty_primary or worker_executor is not None else _adapter(
        "AR_HARNESS_WORKER",
        timeout_seconds=timeout_seconds,
        state_root=state_root,
        operation_log=operation_log,
    )
    reviewer = None
    if not empty_primary and any(key.startswith("AR_HARNESS_REVIEWER_") for key in os.environ):
        # Partial explicit configuration is an error, never silently absent.
        reviewer = _adapter(
            "AR_HARNESS_REVIEWER",
            timeout_seconds=timeout_seconds,
            state_root=state_root,
            operation_log=operation_log,
        )
    resource_broker, resource_governor = _resource_configuration(
        state_root,
        log_root,
        containment=containment,
        resource_broker=resource_broker,
    )
    if resource_governor is not None and worker is not None:
        minimum_lease_ns = int(timeout_seconds * 1_000_000_000) + (5 * 1_000_000_000)
        if resource_governor.lease_duration_ns < minimum_lease_ns:
            raise ValueError(
                "global resource lease must exceed model timeout by at least five seconds"
            )
        phase_providers = {
            "chat": worker.route.provider_id,
            "worker": worker.route.provider_id,
        }
        if reviewer is not None:
            phase_providers["reviewer"] = reviewer.route.provider_id
        for phase, provider_id in phase_providers.items():
            if (
                resource_governor.phase_resources[phase].provider_slots_by_provider.get(
                    provider_id, 0
                )
                < 1
            ):
                raise ValueError(
                    f"phase_resources.{phase} must reserve provider slot {provider_id!r}"
                )
    skill_packages = AgentSkillPackageAuthority(
        state_root,
        LearnedArtifactAuthority(state_root),
        operation_log=OperationDebugLog(log_root / "harness" / "skill-packages"),
    )
    base_routing_policy = default_harness_routing_policy()
    static_skill_routes = load_published_skill_route_manifest()
    skill_route_authority = PublishedSkillRouteAuthority(
        state_root,
        skill_packages,
        base_policy=base_routing_policy,
        operation_log=OperationDebugLog(log_root / "harness" / "skill-routes"),
    )
    reviewed_skill_routes = skill_route_authority.effective_manifest()
    effective_skill_routes = PublishedSkillRouteManifest(
        PUBLISHED_SKILL_ROUTE_SCHEMA_VERSION,
        "agent-rocko.effective-published-skill-routes",
        (*static_skill_routes.assignments, *reviewed_skill_routes.assignments),
    )
    routing_policy = compose_published_skill_routing_policy(
        base_routing_policy,
        effective_skill_routes,
        skill_packages,
    )
    learning_recorder = ProductionLearningTrajectoryRecorder(
        state_root / "learning" / "production-trajectories.sqlite3"
    )
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state_root / "harness" / "events.sqlite3"),
        worker,
        reviewer=reviewer,
        artifact_root=state_root / "harness" / "artifacts",
        debug_log=OperationDebugLog(log_root / "harness"),
        resource_governor=resource_governor,
        model_observation_sink=model_observation_sink,
        context_observation_sink=context_observation_sink,
        routing_policy=routing_policy,
        learning_recorder=learning_recorder,
        model_temperature=float(os.environ.get("AR_HARNESS_MODEL_TEMPERATURE", "0.2")),
        chat_max_output_tokens=(int(os.environ["AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS"])
                                if "AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS" in os.environ else None),
    )
    runtime.primary_settings_root = state_root
    return HarnessBootstrap(
        runtime=runtime,
        repository_root=repository_root,
        resource_broker=resource_broker,
        worker_capacity=_declared_capacity("AR_HARNESS_WORKER_DECLARED_CAPACITY"),
        reviewer_capacity=_declared_capacity("AR_HARNESS_REVIEWER_DECLARED_CAPACITY"),
        skill_route_authority=skill_route_authority,
        learning_recorder=learning_recorder,
    )


__all__ = [
    "MODEL_HARNESS_ENABLE_ENV",
    "GLOBAL_RESOURCE_BROKER_ENABLE_ENV",
    "DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG",
    "GlobalResourceBootstrap",
    "HarnessBootstrap",
    "global_resource_broker_from_environment",
    "global_resource_broker_enabled",
    "model_harness_enabled",
    "model_harness_from_environment",
]
