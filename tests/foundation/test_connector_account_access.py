"""Connected-account access: frozen service payloads, and the in-chat, card-only account_access change."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import MappingProxyType

import pytest

from agent_rocko import task_execution_authorization as authorization
from agent_rocko import mediated_application_services as mediated
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    _freeze_json_mapping,
    load_application_service_catalog,
)
from agent_rocko.connector_application_services import (
    CONNECTOR_EFFECT_ACTIONS,
    CONNECTOR_READ_ACTIONS,
    build_connector_invoke_binding,
    build_connector_manage_binding,
    build_connector_manager,
)
from agent_rocko.connectors.core import ConnectorError
from agent_rocko.chat_tool_catalog_snapshot import ExpiredTurnCatalogChanged, verify_chat_catalog
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import _validate_connector_account_access
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

from .test_connector_application_services import TOKEN, INGRESS, FakeGitHub, FakeGmail, _ui
from .test_harness_routing import _route
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric

CATALOG = Path(__file__).resolve().parents[2] / "config" / "product" / "application-services.json"
ROCKO = "capsule/rocko"
EFFECT_TOOL = "application.connectors.invoke.effects"


def _agent(principal=ROCKO, *, mediated=True, transport="internal", remote=False):
    principal_obj = (ApplicationPrincipal.internal(principal, ("connectors:invoke",)) if transport == "internal"
                     else ApplicationPrincipal(principal, transport, ("connectors:invoke",), True, remote))
    return ApplicationServiceContext(
        "connectors-agent", principal_obj, operation_id="operation-1" if mediated else None,
        mediated_workload_id="workload-1" if mediated else None,
        mediated_lease_id="lease-1" if mediated else None, mediated_fencing_token=1 if mediated else None)


@pytest.fixture
def world(tmp_path):
    manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)
    manager.adapters = {**manager.adapters, "github": FakeGitHub(), "gmail": FakeGmail()}
    manage, invoke = build_connector_manage_binding(manager), build_connector_invoke_binding(manager)
    registry = ApplicationServiceRegistry()
    definitions = {item.capability_id: item for item in load_application_service_catalog(CATALOG)}
    for binding in (manage, invoke):
        registry.register(definitions[binding.capability_id], binding.handler, binding.status_provider)
    registry.freeze()
    return manager, manage, invoke, registry


def _connect(manage):
    return manage.handler(_ui(), {"action": "connect_token", "provider": "github", "token": TOKEN})


def _call(invoke, context, payload):
    # What ApplicationServiceRegistry hands every handler: tuples and MappingProxyType.
    return invoke.handler(context, _freeze_json_mapping(payload))


def test_frozen_registry_payloads_reach_set_policy_begin_and_connect_token(world):
    manager, _manage, _invoke, registry = world
    connected = registry.invoke("connectors.manage", _ui("connect"), {
        "action": "connect_token", "provider": "github", "token": TOKEN, "scopes": []})
    assert connected.ok, connected.as_dict()
    gmail_connected = registry.invoke("connectors.manage", _ui("connect-gmail"), {
        "action": "connect_token", "provider": "gmail", "token": "gmail-token-value",
        "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]})
    assert gmail_connected.ok, gmail_connected.as_dict()
    unsupported = registry.invoke("connectors.manage", _ui("connect-bad-scope"), {
        "action": "connect_token", "provider": "github", "token": TOKEN, "scopes": ["repo", "read:user"]})
    assert not unsupported.ok and unsupported.error_code == "connectors.failed"
    connection = connected.as_dict()["result"]
    saved = registry.invoke("connectors.manage", _ui("policy"), {
        "action": "set_policy", "connection_id": connection["id"],
        "expected_policy_sha256": connection["policy_sha256"],
        "policy": {"allow_read": True, "allow_write": False, "allowed_tools": [],
                   "agent_access": {"principals": [ROCKO], "github_repositories": ["aivrar/my-repo"]}}})
    assert saved.ok and saved.status == 200, saved.as_dict()
    policy = manager._connection(connection["id"])["policy"]
    assert policy["allowed_tools"] == [] and policy["agent_access"]["principals"] == [ROCKO]
    assert policy["agent_access"]["github_repositories"] == ["aivrar/my-repo"]
    configured = registry.invoke("connectors.manage", _ui("configure"), {
        "action": "configure", "provider": "gmail", "client_id": "client.apps.example",
        "client_secret": "gmail-client-secret-value", "config": {}})
    assert configured.ok, configured.as_dict()
    begun = registry.invoke("connectors.manage", _ui("begin"), {
        "action": "begin", "provider": "gmail", "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]})
    assert begun.ok, begun.as_dict()
    assert begun.as_dict()["result"]["authorization_url"].startswith("https://")
    for bad in ("repo", {"repo": True}, [1]):
        refused = registry.invoke("connectors.manage", _ui("bad"), {
            "action": "connect_token", "provider": "github", "token": TOKEN, "scopes": bad})
        assert refused.error_code == "connectors.invalid_request"


def test_accounts_offer_ungranted_accounts_without_secrets_or_other_agents(world):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.set_policy(connection["id"], {"agent_access": {"principals": ["capsule/other"]}})
    summary = _call(invoke, _agent(), {"action": "accounts", "provider": "github"})
    assert summary["connections"] == [] and summary["ready_count"] == 0
    [offer] = summary["available_without_access"]
    current = manager._connection(connection["id"])
    assert offer == {"id": connection["id"], "provider": "github", "account_label": "octo", "status": "ready",
                     "policy_sha256": current["policy_sha256"],
                     "policy": {"allow_read": True, "allow_write": False, "allow_destructive": False,
                                "agent_access_enabled": False}}
    text = json.dumps(summary)
    for secret in (TOKEN, "capsule/other", "external_subject", "granted_scopes", "access_ref"):
        assert secret not in text
    assert "account_access" in summary["action_required"] and "expected_policy_sha256" in summary["action_required"]
    assert "available_without_access" not in _call(invoke, _ui(), {"action": "accounts"})
    for caller in (_agent(mediated=False), _agent("api-token:remote", mediated=False, transport="http", remote=True)):
        assert "available_without_access" not in _call(invoke, caller, {"action": "accounts"})


def test_ungranted_account_label_is_masked_and_change_result_only_includes_self(world):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.store.update_connection(connection["id"], account_label="Mail User <user@domain.com>")
    saved = manager.set_policy(connection["id"], {"agent_access": {
        "principals": ["capsule/other", ROCKO], "task_ids": ["restricted-task"],
        "email_recipients": ["private@example.com"], "discord_channels": ["123"],
    }})
    result = _call(invoke, _agent(), {"action": "account_access", "connection_id": connection["id"],
                                     "expected_policy_sha256": saved["policy_sha256"], "enable_for_self": False})
    [offer] = _call(invoke, _agent(), {"action": "accounts"})["available_without_access"]
    assert result["policy"]["agent_access"] == {"principals": []}
    assert offer["account_label"] == result["account_label"] == "Mail User <u***@domain.com>"
    for secret in ("user@domain.com", "private@example.com", "restricted-task", "capsule/other", "external_subject"):
        assert secret not in json.dumps([result, offer])


def test_account_access_adds_only_the_calling_agent_with_cas_and_safe_result(world):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.set_policy(connection["id"], {"allow_write": True, "allow_destructive": True, "allowed_tools": ["github_list_issues"],
                                          "agent_access": {"principals": ["capsule/other"], "task_ids": ["t-1"]}})
    stale = connection["policy_sha256"]
    with pytest.raises(ApplicationServiceError) as changed:
        _call(invoke, _agent(), {"action": "account_access", "connection_id": connection["id"],
                                 "expected_policy_sha256": stale})
    assert changed.value.code == "connectors.failed"
    current = manager._connection(connection["id"])["policy_sha256"]
    result = _call(invoke, _agent(), {
        "action": "account_access", "connection_id": connection["id"], "expected_policy_sha256": current,
        "allow_write": False, "github_repositories": ["aivrar/my-repo"]})
    saved = manager._connection(connection["id"])["policy"]
    assert saved["agent_access"]["principals"] == ["capsule/other", ROCKO]
    assert saved["agent_access"]["task_ids"] == ["t-1"] and saved["allowed_tools"] == ["github_list_issues"]
    assert saved["allow_write"] is False and saved["allow_destructive"] is False
    assert saved["agent_access"]["github_repositories"] == ["aivrar/my-repo"]
    assert result["policy"]["agent_access"]["principals"] == [ROCKO]
    assert result["policy"]["agent_access_enabled"] is True and "capsule/other" not in json.dumps(result)
    assert TOKEN not in json.dumps(result) and "access_ref" not in result
    assert result["policy_sha256"] == manager._connection(connection["id"])["policy_sha256"]
    assert _call(invoke, _agent(), {"action": "accounts"})["ready_count"] == 0, "task_ids still bind this agent"


def test_account_access_disable_removes_only_the_calling_agent(world):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    manager.set_policy(connection["id"], {"agent_access": {"principals": ["capsule/other", ROCKO]}})
    current = manager._connection(connection["id"])["policy_sha256"]
    result = _call(invoke, _agent(), {"action": "account_access", "connection_id": connection["id"],
                                      "expected_policy_sha256": current, "enable_for_self": False})
    assert manager._connection(connection["id"])["policy"]["agent_access"]["principals"] == ["capsule/other"]
    assert result["policy"]["agent_access"]["principals"] == [] and result["policy"]["agent_access_enabled"] is False


def test_policy_transaction_rejects_database_change_between_read_and_update(world, tmp_path):
    manager, manage, _invoke, _registry = world
    connection = _connect(manage)
    other_manager = build_connector_manager(tmp_path / "state", ingress_origin=INGRESS)

    def concurrent_change(current):
        other_manager.set_policy(connection["id"], {"allow_read": False, "allow_write": True})
        return {**current, "agent_access": {"principals": [ROCKO]}}

    with pytest.raises(ConnectorError, match="Account permissions changed"):
        manager.update_policy(connection["id"], concurrent_change, expected_policy_sha256=connection["policy_sha256"])
    current = manager._connection(connection["id"])["policy"]
    assert current["allow_read"] is False and current["allow_write"] is True
    assert current["agent_access"]["principals"] == []


def test_settings_normalize_destructive_permission_before_storing(world):
    manager, manage, _invoke, registry = world
    connection = _connect(manage)
    saved = registry.invoke("connectors.manage", _ui(), {"action": "set_policy", "connection_id": connection["id"],
        "policy": {"allow_write": False, "allow_destructive": True}})
    assert saved.ok and saved.result["policy"]["allow_destructive"] is False
    with manager.store._connect() as db:
        raw = db.execute("SELECT policy_json FROM connector_connections WHERE id=?", (connection["id"],)).fetchone()[0]
    assert json.loads(raw)["allow_destructive"] is False


@pytest.mark.parametrize("bad_config", [{"region": ["one"]}, {"region": float("inf")}])
def test_configure_validates_config_before_replacing_or_clearing_secret(world, bad_config):
    manager, _manage, _invoke, _registry = world
    manager.configure_provider("gmail", "old-client", client_secret="original-secret")
    ref = manager.store.registration_secret_ref("gmail")
    for secret in ("", "replacement-secret"):
        with pytest.raises(ConnectorError, match="JSON scalars"):
            manager.configure_provider("gmail", "new-client", clear_secret=True, client_secret=secret, config=bad_config)
        assert manager._get_secret(ref) == "original-secret"
        assert manager.store.get_registration("gmail")["client_id"] == "old-client"


def test_account_access_refuses_remote_api_and_unmediated_callers_and_bad_requests(world):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    request = {"action": "account_access", "connection_id": connection["id"],
               "expected_policy_sha256": connection["policy_sha256"]}
    # A mediated identity is internal-only by construction (ApplicationServiceContext refuses the rest).
    for context in (_agent(mediated=False), _agent("api-token:x", mediated=False, transport="http"),
                    _agent("api-token:x", mediated=False, transport="http", remote=True)):
        with pytest.raises(ApplicationServiceError) as refused:
            _call(invoke, context, request)
        assert refused.value.status == 403
    for bad in ({"expected_policy_sha256": None}, {"expected_policy_sha256": "A" * 64}, {"connection_id": ""},
                {"enable_for_self": "yes"}, {"allow_write": 1}, {"github_repositories": "aivrar/x"},
                {"github_repositories": ["not a repo"]}, {"principals": ["capsule/other"]}, {"task_ids": []},
                {"allowed_tools": "github_list_issues"}, {"allowed_tools": ["github.list_issues"]},
                {"allow_public_posts": 0}, {"expires_at": "tomorrow"}):
        payload = {**request, **bad}
        with pytest.raises(ValueError):
            _validate_connector_account_access({"payload_json": json.dumps(payload)})
        with pytest.raises(ApplicationServiceError) as invalid:
            _call(invoke, _agent(), payload)
        assert invalid.value.code == "connectors.invalid_request"
    _validate_connector_account_access({"payload_json": json.dumps(request)})
    assert manager._connection(connection["id"])["policy"]["agent_access"]["principals"] == []


def test_depth_bounded_connector_payloads_are_rejected_cleanly(world):
    _manager, manage, invoke, _registry = world
    deep = "tool"
    for _ in range(40):
        deep = [deep]
    payload = {"action": "account_access", "connection_id": "conn", "expected_policy_sha256": "a" * 64,
               "allowed_tools": deep}
    with pytest.raises(ValueError, match="nested too deeply"):
        _validate_connector_account_access({"payload_json": json.dumps(payload)})
    for binding, context, request in (
        (invoke, _agent(), payload),
        (manage, _ui(), {"action": "configure", "provider": "gmail", "client_id": "client", "config": {"nested": deep}}),
    ):
        with pytest.raises(ApplicationServiceError, match="nested too deeply") as error:
            _call(binding, context, request)
        assert error.value.code == "connectors.invalid_request"


@pytest.mark.parametrize("action", ["account_access", "github.delete_repository"])
def test_full_auto_connector_card_needs_local_chat_approval(world, tmp_path, monkeypatch, action):
    manager, manage, invoke, _registry = world
    connection = _connect(manage)
    payload = {"action": action, "connection_id": connection["id"]}
    invalid_calls = ()
    if action == "account_access":
        payload.update(expected_policy_sha256=connection["policy_sha256"], allowed_tools=["github_list_issues"])
        invalid_calls = (("", (ModelToolCall("invalid", "application_connectors_invoke_effects",
                                            {"payload": {**payload, "allowed_tools": ["invalid.tool"]}}),)),)
        prompt = "Enable this account with the issue-listing tool."
    else:
        manager.set_policy(connection["id"], {"allow_write": True, "allow_destructive": True,
                                             "agent_access": {"principals": [ROCKO], "allow_all_repositories": True}})
        payload["arguments"] = {"owner": "octo", "repo": "retired", "confirm_repository": "octo/retired"}
        prompt = "Delete the retired repository."
    worker = _ToolExecutor((
        ("", (ModelToolCall("schema", "tool_schema", {"tool_id": EFFECT_TOOL}),)),
        *invalid_calls,
        ("", (ModelToolCall("connector-action", "application_connectors_invoke_effects", {"payload": payload}),)),
        ("Saved.", ()),
    ))
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path / "chat", worker)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1_800_000_000_000
    chat = next(binding for binding in build_orchestrator_application_service_bindings(fabric)
                if binding.capability_id == "orchestrators.chat")
    registry = ApplicationServiceRegistry()
    definitions = {item.capability_id: item for item in load_application_service_catalog(CATALOG)}
    for binding in (chat, invoke):
        registry.register(definitions[binding.capability_id], binding.handler, binding.status_provider,
                          stream_handler=binding.stream_handler)
    registry.freeze()
    fabric.reconcile_capabilities(registry, refresh_source=False)

    monkeypatch.setenv(authorization.FULL_AUTO_NEVER_ASKS_ENV, "1")
    monkeypatch.setattr(authorization, "FULL_AUTO_SWITCHES_AT_START", authorization._switches_at_start(os.environ))
    # Even a later grant table that lists this exact action cannot enable automatic approval.
    for name in ("_ACTIONS_V1", "_ACTIONS_V82"):
        monkeypatch.setattr(authorization, name, {**getattr(authorization, name), EFFECT_TOOL: {action}})

    def context(principal_id, *, remote=False):
        return ApplicationServiceContext("chat-account-access", ApplicationPrincipal(
            principal_id, "http", ("orchestrators:chat",), True, remote))

    local = context("first-party-ui:browser")
    remote = context("api-token:remote", remote=True)
    fabric.grant_visibility(grant_id="remote-chat", subject_capsule_id="rocko", grantee_kind="user",
        grantee_id=remote.principal.principal_id, scope_kind="capsule", scope_id="rocko",
        permissions=("read_content", "publish_content"), expires_at_ns=None, command_id="grant-remote-chat")
    request_id = "connector-full-auto"
    fabric.task_execution_authority.grant(local.principal, capsule_id="rocko", request_id=request_id, prompt=prompt,
        options={"mode": "full_auto", "max_effects": 3})
    turn = fabric.chat(capsule_id="rocko", request_id=request_id, prompt=prompt)
    assert turn["status"] == "waiting_approval"
    assert len(worker.requests) == 2 + len(invalid_calls)
    assert manager.adapters["github"].calls == []
    if action == "account_access":
        assert manager._connection(connection["id"])["policy"]["agent_access"]["principals"] == []

    capability = registry.capability_for_route("POST", "/api/v1/orchestrators/chat")
    pending_request = {"action": "pending", "capsule_id": "rocko", "request_id": request_id}
    visible = registry.invoke(capability, remote, pending_request)
    assert visible.ok, visible.as_dict()
    [pending] = visible.as_dict()["result"]["pending"]
    approval = {**pending_request, "action": "approve", "invocation_id": pending["invocation"]["invocation_id"],
                "expected_invocation_sha256": pending["invocation_sha256"], "approval_id": "allow-connector",
                "expires_at_ns": time.time_ns() + 60_000_000_000}
    refused = registry.invoke(capability, remote, approval)
    assert (refused.status, refused.error_code) == (403, "connectors.local_ui_required")
    assert manager.adapters["github"].calls == []
    assert registry.invoke(capability, local, pending_request).as_dict()["result"]["pending"] == [pending]
    approved = registry.invoke(capability, local, approval)
    assert approved.ok, approved.as_dict()
    assert fabric.chat(capsule_id="rocko", request_id=request_id, prompt=prompt)["status"] == "completed"
    if action == "account_access":
        saved = manager._connection(connection["id"])["policy"]
        assert saved["agent_access"]["principals"] == [ROCKO] and saved["allowed_tools"] == ["github_list_issues"]
    else:
        assert manager.adapters["github"].calls == [("delete_repository", payload["arguments"])]
    assert broker.snapshot()["active_count"] == 0


@pytest.mark.parametrize("action", ["account_access", "github.delete_repository"])
def test_connector_action_is_a_card_only_effect_even_in_full_auto(action):
    assert action in CONNECTOR_EFFECT_ACTIONS
    assert CONNECTOR_READ_ACTIONS.isdisjoint(CONNECTOR_EFFECT_ACTIONS)
    for tool in ("application.connectors.invoke", "application.connectors.invoke.effects"):
        assert authorization._lifting_switch(tool, {"action": action}) is None
        assert authorization._lifting_switch(tool, MappingProxyType({"action": action})) is None
        assert authorization._lifting_switch(tool, None) is None, "an unreadable payload cannot skip the card"
    assert authorization._lifting_switch("application.connectors.invoke.effects",
                                         {"action": "github.create_issue"}) == "never_asks"
    for name, table in vars(authorization).items():
        if name.startswith("_ACTIONS_V"):
            assert not any("connectors" in tool for tool in table), name


def test_connector_action_changes_catalog_hash_without_rebinding_discovery(world, monkeypatch):
    _manager, _manage, _invoke, services = world
    snapshot = services.catalog()

    def registry_for_discovery_138():
        catalog = mediated.application_service_tool_catalog(
            services, principal_id=ROCKO, discovery_version=138, catalog_snapshot=snapshot)
        return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=138)

    mixed = mediated.MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES
    connector_actions = mixed["connectors.invoke"]
    with monkeypatch.context() as old:
        old.setitem(mixed, "connectors.invoke", {**connector_actions,
                    "external_effect": connector_actions["external_effect"] - {"account_access"}})
        frozen_before_account_access = {"catalog_sha256": registry_for_discovery_138().catalog_sha256}

    current = registry_for_discovery_138()
    with pytest.raises(ExpiredTurnCatalogChanged, match="tools changed"):
        verify_chat_catalog(current, frozen_before_account_access)
    verify_chat_catalog(current, {"catalog_sha256": registry_for_discovery_138().catalog_sha256})


def test_connector_discovery_points_to_writes_and_surfaces_both_tools(world, tmp_path):
    _manager, _manage, _invoke, services = world
    read_tool = "application.connectors.invoke"
    binding = default_harness_routing_policy().bind("chat", _route(), core_system_prompt="Discover tools")
    context = MediatedToolContext(tmp_path, "operation", "workload", "invocation", "lease", 1, 1,
                                  routing_binding=binding, result_page_bytes=1)

    for version in (138, 139):
        catalog = mediated.application_service_tool_catalog(services, principal_id=ROCKO, discovery_version=version)
        registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version,
                                                 include_model_discovery=True)
        describe = registry.resolve("tool.schema", registry.schema("tool.schema", binding)["version"]).handler
        search = registry.resolve("tool.catalog_page", registry.schema("tool.catalog_page", binding)["version"]).handler
        description = describe(context, {"tool_id": read_tool})["tool"]["description"]
        if version == 138:
            assert registry.catalog_sha256 == "cebe6f186290330ba568f344c4442e90afa4a78d08d5b669c262c23e5fce0db1"
            assert EFFECT_TOOL not in description
            assert [row["tool_id"] for row in search(context, {"query": "connectors.invoke"})["tools"]] == [read_tool]
        else:
            assert f"use {EFFECT_TOOL}" in description and "For writes" in description
            for query in ("github", "github connectors", "connectors.invoke"):
                assert [row["tool_id"] for row in search(context, {"query": query})["tools"]] == [read_tool, EFFECT_TOOL]
