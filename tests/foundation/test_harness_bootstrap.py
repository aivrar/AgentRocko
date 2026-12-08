import json
import sys
from pathlib import Path

import pytest

from agent_rocko.harness_bootstrap import (
    global_resource_broker_from_environment,
    model_harness_enabled,
    model_harness_from_environment,
)
from agent_rocko.native_cli_provider import (
    CodexCliModelAdapter,
    GrokCliModelAdapter,
)
from agent_rocko.provider_credentials import ProviderCredentialAuthority


def _configure(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "false")
    monkeypatch.delenv("AR_GLOBAL_RESOURCE_CONFIG", raising=False)
    monkeypatch.delenv("AR_GLOBAL_RESOURCE_DATABASE", raising=False)
    monkeypatch.setattr(
        "agent_rocko.harness_bootstrap.DEFAULT_INSTALLED_GLOBAL_RESOURCE_CONFIG",
        tmp_path / "not-installed-resource-config.json",
    )
    monkeypatch.setenv("AR_ENABLE_MODEL_HARNESS", "true")
    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "logs"))
    monkeypatch.setenv("AR_HARNESS_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("AR_HARNESS_WORKER_ENDPOINT", "http://127.0.0.1:18001/v1")
    monkeypatch.setenv("AR_HARNESS_WORKER_MODEL", "worker-model")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_ENDPOINT", "http://127.0.0.1:18002/v1")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_MODEL", "reviewer-model")


def _resource_config(tmp_path: Path) -> Path:
    vector = {
        "cpu_millicores": 100,
        "ram_bytes": 1_000,
        "process_slots": 1,
        "io_read_bytes_per_second": 10,
        "io_write_bytes_per_second": 10,
        "vram_bytes_by_device": {},
        "network_receive_bytes_per_second": 0,
        "network_send_bytes_per_second": 0,
        "provider_slots_by_provider": {},
    }
    path = tmp_path / "resource-config.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "broker_id": "agent-rocko.test-broker/1",
                "owner_instance_id": "instance-1",
                "lease_duration_seconds": 180,
                "budget": {
                    "total": {
                        **vector,
                        "cpu_millicores": 1_000,
                        "ram_bytes": 10_000,
                        "process_slots": 10,
                        "io_read_bytes_per_second": 100,
                        "io_write_bytes_per_second": 100,
                        "network_receive_bytes_per_second": 1_000,
                        "provider_slots_by_provider": {
                            "worker": 2,
                            "reviewer": 1,
                        },
                    },
                    "interactive_reserve": {
                        **vector,
                        "provider_slots_by_provider": {"worker": 1},
                    },
                    "recovery_reserve": vector,
                },
                "phase_resources": {
                    "chat": {
                        **vector,
                        "provider_slots_by_provider": {"worker": 1},
                    },
                    "worker": {
                        **vector,
                        "provider_slots_by_provider": {"worker": 1},
                    },
                    "reviewer": {
                        **vector,
                        "provider_slots_by_provider": {"reviewer": 1},
                    },
                },
                "activity_resources": {
                    "component_download": {
                        **vector,
                        "network_receive_bytes_per_second": 100,
                    },
                    "component_probe": vector,
                    "component_release": {
                        **vector,
                        "io_write_bytes_per_second": 10,
                    },
                },
                "provider_quota_limits": {
                    provider_id: {
                        "schema_version": 1,
                        "provider_id": provider_id,
                        "window_duration_ns": 60_000_000_000,
                        "token_limit": 100_000,
                        "cost_limit_microunits": 100_000,
                    }
                    for provider_id in ("worker", "reviewer")
                },
                "provider_cost_microunits_per_token": {
                    "worker": 1,
                    "reviewer": 1,
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_model_harness_is_optional_and_requires_explicit_enable(monkeypatch):
    monkeypatch.delenv("AR_ENABLE_MODEL_HARNESS", raising=False)
    assert model_harness_enabled() is False
    with pytest.raises(ValueError, match="not enabled"):
        model_harness_from_environment()


def test_environment_bootstrap_uses_one_state_tree_and_distinct_routes(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS", "4096")
    monkeypatch.setenv("AR_HARNESS_WORKER_API_KEY_ENV", "TEST_WORKER_KEY")
    monkeypatch.setenv("TEST_WORKER_KEY", "secret-not-for-durable-state")

    def observation_sink(_event):
        return None

    bootstrap = model_harness_from_environment(model_observation_sink=observation_sink)

    assert bootstrap.repository_root == tmp_path.resolve()
    assert (
        bootstrap.runtime.store.database_path
        == (tmp_path / "state" / "harness" / "events.sqlite3").resolve()
    )
    assert (
        bootstrap.runtime.artifacts.root
        == (tmp_path / "state" / "harness" / "artifacts").resolve()
    )
    assert (
        bootstrap.runtime.debug_log.log_root
        == (tmp_path / "logs" / "harness").resolve()
    )
    assert bootstrap.runtime.worker.route.model == "worker-model"
    assert bootstrap.runtime.reviewer.route.model == "reviewer-model"
    assert bootstrap.skill_route_authority is not None
    assert (
        bootstrap.skill_route_authority.database_path
        == tmp_path / "state" / "harness" / "published-skill-routes.sqlite3"
    )
    assert bootstrap.skill_route_authority.effective_manifest().assignments == ()
    assert bootstrap.resource_broker is None
    assert bootstrap.runtime.resource_governor is None
    assert bootstrap.runtime.model_observation_sink is observation_sink
    assert bootstrap.runtime.chat_max_output_tokens == 4096
    assert bootstrap.fixed_route_statuses() == (
        {
            "route_ref": "model-route:worker",
            "status_kind": "fixed_harness",
            "state": "ready",
            "published": True,
            "active_health": None,
            "worker_generation": None,
            "capacity": 1,
            "active_invocation_count": 0,
            "active_calls": [],
            "available_capacity": 1,
            "queued_invocation_count": 0,
            "queueing_enabled": True,
            "capacity_state": "available",
        },
        {
            "route_ref": "model-route:reviewer",
            "status_kind": "fixed_harness",
            "state": "ready",
            "published": True,
            "active_health": None,
            "worker_generation": None,
            "capacity": 1,
            "active_invocation_count": 0,
            "active_calls": [],
            "available_capacity": 1,
            "queued_invocation_count": 0,
            "queueing_enabled": True,
            "capacity_state": "available",
        },
    )


def test_environment_bootstrap_defaults_to_installed_source_outside_caller_cwd(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    repository = Path(__file__).resolve().parents[2]
    caller_cwd = tmp_path / "unrelated-caller-directory"
    caller_cwd.mkdir()
    monkeypatch.chdir(caller_cwd)
    monkeypatch.delenv("AR_HARNESS_REPOSITORY_ROOT")
    monkeypatch.delenv("AR_SOURCE_ROOT", raising=False)
    monkeypatch.setenv("AR_INSTALLED_SOURCE", str(repository))

    bootstrap = model_harness_from_environment()

    assert bootstrap.repository_root == repository.resolve()


def test_environment_bootstrap_enables_one_explicit_global_resource_broker(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    config = _resource_config(tmp_path)
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "true")
    monkeypatch.setenv("AR_GLOBAL_RESOURCE_CONFIG", str(config))

    bootstrap = model_harness_from_environment()

    assert bootstrap.resource_broker is not None
    assert bootstrap.runtime.resource_governor is not None
    assert bootstrap.runtime.resource_governor.broker is bootstrap.resource_broker
    assert (
        bootstrap.resource_broker.database_path
        == (tmp_path / "state" / "resources" / "global.sqlite3").resolve()
    )
    assert (
        bootstrap.resource_broker.debug_log.log_root
        == (tmp_path / "logs" / "resources").resolve()
    )
    assert (
        bootstrap.resource_broker.snapshot()["budget"]["total"]["cpu_millicores"]
        == 1_000
    )
    assert bootstrap.runtime.resource_governor.phase_resources[
        "chat"
    ].cpu_millicores == (100)
    assert set(bootstrap.resource_broker.provider_quota_limits) == {
        "worker",
        "reviewer",
    }
    assert bootstrap.runtime.resource_governor.provider_cost_microunits_per_token == {
        "worker": 1,
        "reviewer": 1,
    }


def test_any_product_consumer_opens_the_same_configured_h2_database(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    config = _resource_config(tmp_path)
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "true")
    monkeypatch.setenv("AR_GLOBAL_RESOURCE_CONFIG", str(config))

    first = global_resource_broker_from_environment()
    second = global_resource_broker_from_environment()

    assert first.broker.database_path == second.broker.database_path
    assert first.broker.broker_id == second.broker.broker_id
    assert first.configuration == second.configuration
    assert set(first.configuration.activity_resources) == {
        "component_download",
        "component_probe",
        "component_release",
    }


def test_environment_bootstrap_fails_closed_for_missing_or_malformed_resource_config(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "true")
    monkeypatch.delenv("AR_GLOBAL_RESOURCE_CONFIG", raising=False)
    with pytest.raises(ValueError, match="AR_GLOBAL_RESOURCE_CONFIG"):
        model_harness_from_environment()

    malformed = tmp_path / "malformed-resource.json"
    malformed.write_text('{"schema_version":1,"unexpected":true}', encoding="utf-8")
    monkeypatch.setenv("AR_GLOBAL_RESOURCE_CONFIG", str(malformed))
    with pytest.raises(ValueError, match="incorrect fields"):
        model_harness_from_environment()


def test_environment_bootstrap_requires_resource_lease_beyond_model_timeout(
    monkeypatch,
    tmp_path: Path,
):
    _configure(monkeypatch, tmp_path)
    config = _resource_config(tmp_path)
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "true")
    monkeypatch.setenv("AR_GLOBAL_RESOURCE_CONFIG", str(config))
    monkeypatch.setenv("AR_HARNESS_MODEL_TIMEOUT_SECONDS", "180")

    with pytest.raises(ValueError, match="exceed model timeout"):
        model_harness_from_environment()


def test_environment_bootstrap_rejects_same_worker_and_reviewer_route(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_REVIEWER_ENDPOINT", "http://127.0.0.1:18001/v1")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_MODEL", "worker-model")

    with pytest.raises(ValueError, match="independently identified routes"):
        model_harness_from_environment()


def test_environment_bootstrap_rejects_routes_sharing_one_activity_identity(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_PROVIDER_ID", "shared.test")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_PROVIDER_ID", "shared.test")
    monkeypatch.setenv(
        "AR_HARNESS_REVIEWER_ENDPOINT", "http://127.0.0.1:18001/reviewer/v1"
    )
    monkeypatch.setenv("AR_HARNESS_REVIEWER_MODEL", "worker-model")

    with pytest.raises(ValueError, match="independently identified routes"):
        model_harness_from_environment()


def test_environment_bootstrap_fails_closed_for_missing_named_secret(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_API_KEY_ENV", "MISSING_WORKER_KEY")
    monkeypatch.delenv("MISSING_WORKER_KEY", raising=False)

    with pytest.raises(ValueError, match="MISSING_WORKER_KEY"):
        model_harness_from_environment()


def test_environment_bootstrap_resolves_ar_owned_provider_credential(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_CREDENTIAL_REF", "openrouter:main")
    monkeypatch.setenv("AR_HARNESS_WORKER_PROVIDER_ID", "openrouter")
    monkeypatch.setenv("AR_HARNESS_WORKER_ENDPOINT", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("AR_HARNESS_WORKER_PRIVACY", "remote_allowed")
    ProviderCredentialAuthority(tmp_path / "state" / "credentials").save(
        "openrouter",
        "main",
        "secret-from-ar-vault",
        base_url="https://openrouter.ai/api/v1",
    )

    bootstrap = model_harness_from_environment()

    assert bootstrap.runtime.worker._api_key == "secret-from-ar-vault"


@pytest.mark.parametrize("provider,endpoint", [
    ("worker", "http://127.0.0.1:18001/v1"),
    ("openrouter", "https://other.example/v1"),
    ("openrouter", "https://openrouter.ai/other-api"),
])
def test_environment_bootstrap_rejects_credential_binding_mismatch(
    monkeypatch, tmp_path, provider, endpoint
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_CREDENTIAL_REF", "openrouter:main")
    monkeypatch.setenv("AR_HARNESS_WORKER_PROVIDER_ID", provider)
    monkeypatch.setenv("AR_HARNESS_WORKER_ENDPOINT", endpoint)
    monkeypatch.setenv("AR_HARNESS_WORKER_PRIVACY", "remote_allowed")
    ProviderCredentialAuthority(tmp_path / "state" / "credentials").save(
        "openrouter", "main", "synthetic-secret",
        base_url="https://openrouter.ai/api/v1",
    )
    with pytest.raises(ValueError, match="does not match") as rejected:
        model_harness_from_environment()
    assert "synthetic-secret" not in str(rejected.value)


def test_environment_bootstrap_rejects_ambiguous_provider_credential_sources(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_API_KEY_ENV", "TEST_WORKER_KEY")
    monkeypatch.setenv("TEST_WORKER_KEY", "environment-secret")
    monkeypatch.setenv("AR_HARNESS_WORKER_CREDENTIAL_REF", "openrouter:main")

    with pytest.raises(ValueError, match="either API_KEY_ENV or CREDENTIAL_REF"):
        model_harness_from_environment()


def test_environment_bootstrap_selects_optional_codex_and_grok_cli_routes(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_TRANSPORT", "codex_cli")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_TRANSPORT", "grok_cli")
    monkeypatch.setenv("AR_HARNESS_WORKER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_HARNESS_REVIEWER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_HARNESS_WORKER_CONTEXT_TOKENS", "262144")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_CONTEXT_TOKENS", "131072")
    monkeypatch.delenv("AR_HARNESS_WORKER_ENDPOINT")
    monkeypatch.delenv("AR_HARNESS_REVIEWER_ENDPOINT")

    bootstrap = model_harness_from_environment()

    assert isinstance(bootstrap.runtime.worker, CodexCliModelAdapter)
    assert isinstance(bootstrap.runtime.reviewer, GrokCliModelAdapter)
    assert bootstrap.runtime.worker.context_tokens == 262144
    assert bootstrap.runtime.reviewer.context_tokens == 131072
    assert bootstrap.runtime.worker.route.model == "worker-model"
    assert bootstrap.runtime.reviewer.route.model == "reviewer-model"
    assert (
        bootstrap.runtime.worker.workspace_root
        == (
            tmp_path / "state" / "harness" / "native-cli" / "worker" / "workspace"
        ).resolve()
    )
    assert (
        bootstrap.runtime.reviewer.scratch_root
        == (
            tmp_path / "state" / "harness" / "native-cli" / "reviewer" / "scratch"
        ).resolve()
    )
    assert bootstrap.runtime.worker.environment["HOME"].startswith(
        str(tmp_path / "state" / "harness" / "native-cli" / "worker")
    )
    assert bootstrap.runtime.reviewer.environment["GROK_NO_AUTO_UPDATE"] == "1"
    assert bootstrap.runtime.reviewer.environment["GROK_DISABLE_AUTOUPDATER"] == "1"


def test_native_cli_bootstrap_prefers_app_local_binaries_and_registers_ar_mcp(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_TRANSPORT", "codex_cli")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_TRANSPORT", "grok_cli")
    monkeypatch.delenv("AR_HARNESS_WORKER_EXECUTABLE", raising=False)
    monkeypatch.delenv("AR_HARNESS_REVIEWER_EXECUTABLE", raising=False)
    component_root = tmp_path / "components"
    codex = component_root / "components" / "cli.codex" / "bin" / "codex"
    grok = component_root / "components" / "cli.grok" / "bin" / "grok"
    for executable in (codex, grok):
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b"fixture")
    monkeypatch.setenv("AR_COMPONENT_ROOT", str(component_root))
    monkeypatch.setenv("AR_NATIVE_MCP_EXECUTABLE", sys.executable)

    bootstrap = model_harness_from_environment()

    assert bootstrap.runtime.worker.executable == str(codex.resolve())
    assert bootstrap.runtime.reviewer.executable == str(grok.resolve())
    assert bootstrap.runtime.worker.mcp_executable == str(Path(sys.executable).resolve())
    grok_config = bootstrap.runtime.reviewer.workspace_root / ".grok" / "config.toml"
    assert grok_config.read_text(encoding="utf-8") == (
        "[mcp_servers.agent_rocko]\n"
        f"command = {json.dumps(str(Path(sys.executable).resolve()))}\n"
        "args = []\n"
        "enabled = true\n"
    )
    mediated_root = bootstrap.runtime.reviewer.mediated_workspace_root
    assert mediated_root != bootstrap.runtime.reviewer.workspace_root
    assert (mediated_root / ".grok/config.toml").read_bytes() == grok_config.read_bytes().replace(
        b"enabled = true", b"enabled = false"
    )


def test_environment_bootstrap_rejects_unknown_model_transport(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_TRANSPORT", "mystery")

    with pytest.raises(ValueError, match="openai_compatible, codex_cli, grok_cli, claude_agent_sdk, or antigravity_cli"):
        model_harness_from_environment()


def test_environment_bootstrap_passes_only_explicitly_named_cli_credential(
    monkeypatch, tmp_path: Path
):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_TRANSPORT", "codex_cli")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_TRANSPORT", "grok_cli")
    monkeypatch.setenv("AR_HARNESS_WORKER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_HARNESS_REVIEWER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_HARNESS_WORKER_CREDENTIAL_ENV", "TEST_CLI_TOKEN")
    monkeypatch.setenv("TEST_CLI_TOKEN", "secret-not-for-routing-receipts")
    monkeypatch.setenv("UNRELATED_SECRET_FOR_TEST", "must-not-reach-cli")

    bootstrap = model_harness_from_environment()

    environment = bootstrap.runtime.worker.environment
    assert environment["TEST_CLI_TOKEN"] == "secret-not-for-routing-receipts"
    assert "UNRELATED_SECRET_FOR_TEST" not in environment
