"""Settings saves under task grants, the permission-level rule and the person's card.
Mixed saves keep their existing protections. The card names what the save changes."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import time

import pytest

from agent_rocko.application_services import (ApplicationServiceDefinition, ApplicationServiceError,
                                              ApplicationServiceRegistry)
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS, defaults, person_only_changes
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolError
from agent_rocko.mediated_tool_control import MediatedToolControlAuthority
from agent_rocko.mediated_tool_execution import (MediatedToolApproval, MediatedToolApprovalRequired,
                                                 MediatedToolDefinition, MediatedToolExecutionError,
                                                 MediatedToolRegistry)
from .test_full_auto_stop_switches import ALL, AT, _in_worker
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _environment, _executor
from .test_model_settings_path_guard import context, manager, save
from .test_task_build_authorization import _invocation
from .test_task_execution_authorization import grant, task  # noqa: F401 - task is a fixture

UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"
GRANT = {"stream_id": "session-rocko", "event_id": "user-message-1", "event_hash": "a" * 64}
PYTHON = {"endpoint": "http://127.0.0.1:1234", "windows_python": "/mnt/c/Python/python.exe"}
CARD = [("safety_self_install", {"safety_self_install": True}),
        ("full_auto_skip_stops", {"full_auto_skip_stops": ["write_back"]}),
        ("full_auto_never_asks", {"full_auto_never_asks": "UNLOCK"}),
        ("unrestricted_browser", {"unrestricted_browser": True}),
        ("windows_python", {"lm_studio": PYTHON}),
        ("payload_folder", {"payload_folder": "E:\\AR-payload"}),
        ("payload_address", {"payload_address": "https://files.example.org/ar"})]
ORDINARY = [{"cli_job_internet": False}, {"cli_own_hosts": {"codex": ["chatgpt.com"]}}, {"cli_worker_tools": "own"},
            {"cli_worker_tools_routes": {"codex": "own"}}, {"cli_reviewer_tools": "own"},
            {"full_auto_follow_ups": False}]


def granted(m, value, revision, command):
    """A model's save that a Full auto grant approved: the host names the grant (task_grant)."""
    return handle_endpoint_configuration(m, replace(context(model=True), task_grant=GRANT), {
        "action": "endpoints.harness_save", "settings": value, "expected_revision": revision, "command_id": command})


def test_the_card_group_is_six_settings_and_the_rest_are_ordinary():
    assert list(PERSON_ONLY_SETTINGS) == [key for key, _ in CARD]
    assert not any(set(change) & set(PERSON_ONLY_SETTINGS) for change in ORDINARY)
    for key, change in CARD:
        assert person_only_changes(defaults(), {**defaults(), **change}) == [key]
        assert "only with your own approval" in PERSON_ONLY_SETTINGS[key] and "approve the card" in PERSON_ONLY_SETTINGS[key]
    for change in ORDINARY:
        assert person_only_changes(defaults(), {**defaults(), **change}) == []
    # An explicit off means the same as leaving it out.
    assert person_only_changes(defaults(), {**defaults(), "safety_self_install": False, "lm_studio": None}) == []


@pytest.mark.parametrize("key,change", CARD)
def test_a_card_group_setting_changes_on_the_persons_card_and_never_under_a_grant(tmp_path, key, change):
    m = manager(tmp_path)
    before = m.harness_settings.snapshot()
    with pytest.raises(ApplicationServiceError) as caught:
        granted(m, {**defaults(), **change}, before["revision"], "granted-on")
    assert caught.value.status == 403 and caught.value.code == "models.endpoints.person_approval_required"
    assert str(caught.value.message) == PERSON_ONLY_SETTINGS[key] and m.harness_settings.snapshot() == before
    carded = save(m, {**defaults(), **change, "model_timeout_seconds": 120}, before["revision"], "card-on",
                  model=True)  # A mixed save keeps the ordinary card.
    assert person_only_changes(defaults(), carded["saved"]["settings"]) == [key]
    kept = granted(m, {**carded["saved"]["settings"], "model_timeout_seconds": 240}, carded["saved"]["revision"],
                   "granted-keeps-it")  # Other changes under a grant keep the person's choice.
    with pytest.raises(ApplicationServiceError, match="only with your own approval"):
        granted(m, {**defaults(), "model_timeout_seconds": 240}, kept["saved"]["revision"], "granted-off")
    page = manager(tmp_path / "page")  # The person's own page save is unchanged.
    assert person_only_changes(defaults(), save(m=page, value={**defaults(), **change}, revision=0,
                                                command="page-on")["saved"]["settings"]) == [key]


@pytest.mark.parametrize("change", ORDINARY)
def test_an_ordinary_setting_changes_under_a_grant_too(tmp_path, change):
    m = manager(tmp_path)
    saved = granted(m, {**defaults(), **change}, 0, "granted-ordinary")["saved"]["settings"]
    assert all(saved[name] == value for name, value in change.items())


def _save_call(scenario, document, settings):
    call = _invocation(scenario, document, {"action": "endpoints.harness_save", "settings": settings,
                                            "expected_revision": 0, "command_id": "c-" + json.dumps(settings)[-40:]})
    call.tool_id = "application.models.fleet.effects"
    return call


def _snapshot():
    return {"credentials": [], "routes": {"revision": 0, "routes": []},
            "harness": {"revision": 0, "settings": defaults()}}


@pytest.mark.parametrize("switches,reader,card_group,ordinary", [
    (ALL, _snapshot, None, True),          # "Never asks": an ordinary save runs; a card-group save gets the card.
    (ALL, None, None, None),               # No saved settings to compare: every save gets the card.
    (frozenset(), _snapshot, None, None)])  # Without "never asks": the card, as before.
def test_never_asks_leaves_a_card_group_save_to_the_card(task, monkeypatch, switches, reader, card_group, ordinary):
    monkeypatch.setattr(AT, switches)
    task[0].fabric.connection_setup_snapshot = reader
    grant(task, maximum=8)

    def check(scenario, document, authority):
        for _key, change in CARD:
            mixed = {**defaults(), **change, "model_timeout_seconds": 120}
            assert authority.authorize(_save_call(scenario, document, mixed)) is card_group
        approval = authority.authorize(_save_call(scenario, document, {**defaults(), **ORDINARY[0]}))
        assert (approval is not None) is bool(ordinary)
        if approval is not None:
            assert approval.task_grant is not None  # So the service can tell a grant from the person's card.
    _in_worker(task, check)


def _fleet_effects(m):
    """The real models.fleet effects tool, bound to the real settings service, under a fixture tool id the test
    routing binding allows: the executor's path to the service is the one a model's call takes."""
    definition = ApplicationServiceDefinition("models.fleet", "Inspect and manage the inference fleet.",
                                              required_scopes=("models:manage",))
    services = ApplicationServiceRegistry()
    services.declare(definition)
    services.bind(definition.capability_id, lambda c, p: handle_endpoint_configuration(m, c, p),
                  lambda: _status(definition.capability_id))
    services.freeze()
    catalog = application_service_tool_catalog(services, principal_id="capsule-rocko", discovery_version=46)
    tools = default_mediated_tool_registry(application_tool_catalog=catalog)
    for version in ("1.0.0", "1.1.0", "1.2.0", "1.3.0", "2.0.0"):  # The projection's version for this discovery.
        try:
            effects = tools.resolve("application.models.fleet.effects", version)
            break
        except MediatedToolError:
            continue
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id="fixture.operation", version="1.0.0", description="Save harness settings through models.fleet.",
        category="fixture", effect="external_effect", required_authorities=("repository.read", "tool.invoke"),
        required_skill_ids=("repository.tool-inspect",),
        argument_schema={"type": "object", "additionalProperties": False,
                         "properties": {"payload_json": {"type": "string", "maxLength": 65536}},
                         "required": ["payload_json"]},
        approval_required=True, max_result_bytes=65536), effects.handler)
    registry.seal()
    return registry


def test_the_persons_card_reaches_the_service_without_a_grant_and_a_grant_does_not_pass(tmp_path):
    m = manager(tmp_path / "settings")
    payload = json.dumps({"action": "endpoints.harness_save", "settings": {**defaults(), "full_auto_never_asks": "UNLOCK",
                                                                          "model_timeout_seconds": 120},
                          "expected_revision": 0, "command_id": "never-asks-on"})
    environment = _environment(tmp_path / "card")
    executor = _executor(environment, _fleet_effects(m))
    control = MediatedToolControlAuthority(executor, environment.binding)
    call = environment.invocation("tool-call-card", tool_id="fixture.operation", arguments={"payload_json": payload})
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, environment.binding)
    control.approve(call.invocation_id, expected_invocation_sha256=call.invocation_sha256,
                    approval_id="approval-card", approved_by="operator-test", expires_at_ns=time.time_ns() + 10**10)
    assert executor.execute(call, environment.binding).receipt.status == "succeeded"
    assert m.harness_settings.snapshot()["settings"]["full_auto_never_asks"] == "UNLOCK"

    class Grant:  # A Full auto grant's approval, as every task authority makes one: it names its grant.
        def authorize(self, invocation, previous=None):
            now = time.time_ns()
            return MediatedToolApproval("approval-grant", invocation.invocation_sha256, "grant-test", now - 10**6,
                                        now + 10**10, task_grant=GRANT)

    m = manager(tmp_path / "settings-granted")
    environment = _environment(tmp_path / "grant")
    executor = _executor(environment, _fleet_effects(m))
    executor.task_approval_authority = Grant()
    call = environment.invocation("tool-call-grant", tool_id="fixture.operation", arguments={"payload_json": payload})
    try:
        assert executor.execute(call, environment.binding).receipt.status != "succeeded"
    except MediatedToolExecutionError as refused:
        assert "only with your own approval" in str(refused) or refused.__cause__ is not None
    assert m.harness_settings.snapshot()["settings"].get("full_auto_never_asks") is None


SCRIPT = """
  import assert from 'node:assert/strict';
  const { personOnlySettingLines, personOnlySettingValues } = await import(process.argv[1]);
  const saved = { safety_self_install: false, full_auto_skip_stops: [], lm_studio: null, cli_job_internet: true };
  assert.deepEqual(personOnlySettingLines(saved, { ...saved, full_auto_never_asks: 'UNLOCK', safety_self_install: true,
    full_auto_skip_stops: ['write_back', 'research'], lm_studio: { windows_python: 'C:/Python/python.exe' },
    payload_folder: 'E:/AR-payload', payload_address: 'https://files.example.org/ar', cli_job_internet: false }), [
    'Turns on: Self-builds that change safety checks', 'Turns on: Full auto never asks',
    'Changes the Full auto stops that run without asking to research, write_back (now none)',
    'Changes the Windows Python executable to C:/Python/python.exe (now none)',
    'Changes the AR payload folder to E:/AR-payload (now none)',
    'Changes the AR payload address to https://files.example.org/ar (now none)']);
  assert.deepEqual(personOnlySettingLines({ full_auto_never_asks: 'UNLOCK' }, {}), ['Turns off: Full auto never asks']);
  assert.deepEqual(personOnlySettingLines(saved, { ...saved, cli_job_internet: false }), []);
  assert.deepEqual(personOnlySettingLines(undefined, { safety_self_install: true }),
    ['Turns on: Self-builds that change safety checks']);
  // Fix round 1: a save made for another revision shows what each would be after it.
  assert.deepEqual(personOnlySettingValues({ full_auto_never_asks: 'UNLOCK', full_auto_skip_stops: ['write_back'],
    payload_folder: 'E:/AR-payload' }), [
    'Self-builds that change safety checks: off', 'Full auto never asks: on', 'Unrestricted browser mode: off',
    'The Full auto stops that run without asking: write_back', 'The Windows Python executable: none',
    'The AR payload folder: E:/AR-payload', 'The AR payload address: none']);
"""


def test_the_card_names_each_card_group_setting_a_save_changes():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI client")
    result = subprocess.run([node, "--input-type=module", "--eval", SCRIPT, (UI / "conversation-client.js").as_uri()],
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    page = (UI / "app.js").read_text(encoding="utf-8")
    shown = page.index("// setparity1: a settings save names each setting it changes")
    block = page[shown:page.index("approvalDetails.replaceChildren(", shown) + 200]
    for words in ('decodedPayload.action === "endpoints.harness_save"', 'body: { action: "endpoints.status" }',
                  "personOnlySettingLines(status?.harness?.saved?.settings, decodedPayload.settings)",
                  "if (approvalReview !== review) return;", "...(settingsSave ? [settingsChanges] : [])",
                  "if (savedRevision !== decodedPayload.expected_revision) {",
                  "personOnlySettingValues(decodedPayload.settings)", "After this save these would be:",
                  "so what this save changes is not shown"):
        assert words in block, words


@pytest.mark.parametrize("change,expected", [
    ({"cli_job_internet": False}, "grant"),
    ({"full_auto_never_asks": "UNLOCK", "full_auto_skip_stops": ["research"]}, "rule"),
    ({"full_auto_never_asks": "UNLOCK"}, "confirmed"),
    ({"full_auto_never_asks": "UNLOCK"}, "revoked"),
    ({"full_auto_never_asks": "UNLOCK", "model_timeout_seconds": 120}, "card")])
def test_the_full_settings_save_path_distinguishes_grant_rule_and_card(tmp_path, monkeypatch, change, expected):
    """Fix round 1, point 2. Nothing swapped but the model: Rocko's real chat turn in the real fabric, its real
    executor with the real task authority router and TaskExecutionAuthorization, the real models.fleet effects tool
    and the real settings service; "never asks" on at the grant and at the call. (Workflow workers have no
    service-effect authority, so a model's settings save runs in Rocko's own turn.)"""
    from agent_rocko.application_services import ApplicationServiceBinding, build_application_service_registry
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
    from .test_component_application_services import _catalog
    from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
    from .test_task_execution_authorization import PROMPT, USER

    monkeypatch.setattr(AT, ALL)
    m = manager(tmp_path / "work" / "state")
    binding = next(item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "components", catalog=_catalog()), endpoint_configuration_manager=m)
        if item.capability_id == "models.fleet")
    seen = []

    def fleet(context, payload):
        if payload.get("action") == "endpoints.harness_save":
            seen.append((context.task_grant, context.permission_save_approver))
        return binding.handler(context, payload)

    if expected == "confirmed":
        save(m, {**defaults(), "ask_before_raising_level": True}, 0, "enable-confirm")
    current = m.harness_settings.snapshot()
    save_call = {"action": "endpoints.harness_save", "settings": {**current["settings"], **change},
                 "expected_revision": current["revision"], "command_id": "full-path"}
    model = _ToolExecutor([("", (ModelToolCall("save-settings", "application_models_fleet_effects",
                                               {"payload": save_call}),))] + [("Done.", ())] * 3)
    fabric, broker, _ = _mediated_chat_fabric(tmp_path / "work", model)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9  # Full auto's task allowance.
    fabric.reconcile_capabilities(build_application_service_registry(
        (ApplicationServiceBinding("models.fleet", fleet, lambda: _status("models.fleet")),)), refresh_source=False)
    monkeypatch.setattr(fabric, "_recent_chat_tool_ids", lambda *_: ["application.models.fleet.effects"])
    fabric.connection_setup_snapshot = m.setup_authority_snapshot
    runtime = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    authority.grant(USER, capsule_id="rocko", request_id="settings-save", prompt=PROMPT,
                    options={"mode": "full_auto", "max_effects": 2})
    if expected == "revoked":
        # Revoke after preparation and preview, in the document store's transaction immediately before commit.
        create = m.harness_settings.store.create
        def create_then_revoke(*args, before_commit, **kwargs):
            def revoke_then_validate():
                authority.revoke(USER, capsule_id="rocko", request_id="settings-save")
                before_commit()
            return create(*args, before_commit=revoke_then_validate, **kwargs)
        monkeypatch.setattr(m.harness_settings.store, "create", create_then_revoke)

    try:
        outcome = fabric.chat(capsule_id="rocko", request_id="settings-save", prompt=PROMPT)
    except Exception as stopped:  # A turn left waiting for a card may end the call; the rows below decide.
        outcome = {"stopped": repr(stopped.__cause__ or stopped)}
    if expected == "confirmed":
        assert seen == [] and m.harness_settings.snapshot() == current
        pending = outcome["pause"]["details"]["tool"]["pending"]
        fabric.chat_tool_control(capsule_id="rocko", request_id="settings-save", action="approve",
            invocation_id=pending["invocation"]["invocation_id"], expected_invocation_sha256=pending["invocation_sha256"],
            approval_id="confirm-stop", approved_by="operator-test", expires_at_ns=time.time_ns() + 30 * 10**9)
        outcome = fabric.chat(capsule_id="rocko", request_id="settings-save", prompt=PROMPT)
    saved = m.harness_settings.snapshot()["settings"]
    paused = [row for row in fabric.operation_log.tail(limit=500)
              if row["event_type"] == "harness.tool.approval.paused"]
    if expected == "revoked":
        from agent_rocko.orchestrator_levels import LEVEL_RULE
        assert seen == [(None, LEVEL_RULE)] and paused == []
        assert m.harness_settings.snapshot() == current
        assert authority.status(USER, capsule_id="rocko")["grants"][0]["state"] == "revoked"
    elif expected != "card":
        assert all(saved.get(key) == value for key, value in change.items()), outcome
        assert len(seen) == 1 and len(paused) == int(expected == "confirmed")
        grant, approver = seen[0]
        if expected == "rule":
            from agent_rocko.orchestrator_levels import LEVEL_RULE
            assert grant is None and approver == LEVEL_RULE
        elif expected == "confirmed":
            assert grant is None and approver == "operator-test"
        else:
            assert grant is not None and approver is None
    else:
        assert seen == [] and saved.get("full_auto_never_asks") is None, outcome  # Nothing saved.
        assert [row["details"] for row in paused] == [
            {"tool_id": "application.models.fleet.effects", "action": "endpoints.harness_save", "task_grant": True}]
    assert broker.snapshot()["active_count"] == 0 or expected == "card"
