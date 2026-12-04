"""Track 4 hardening of permission levels: PL1 (Read only beats an approved card), LP4/LP5 (the catalog words name the
permission level and tell the two Full auto switches apart), LP6 (turning a Full auto stop off is a tightening)."""
import hashlib
import json
import sqlite3

import pytest

from agent_rocko import orchestrator_levels as levels
from agent_rocko.execution_archive_sources import ExecutionSourceReader
from agent_rocko.harness_settings import HarnessSettingsStore
from agent_rocko.mediated_model_tools import _permanent_refusal
from agent_rocko.mediated_tool_contracts import (
    MAX_MEDIATED_TOOL_TEXT_CHARS, READ_ONLY_REFUSAL_CODE, TOOL_DISCOVERY_SCHEMA_VERSIONS,
    MediatedToolApproval, MediatedToolApprovalRequired, MediatedToolExecutionError,
)
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
from .test_mediated_tool_execution import _environment, _fixture_registry
from .test_orchestrator_levels import _grant, _level_save, _run_worker, _save
from .test_task_execution_authorization import task  # noqa: F401 - the fixture


class _Levels:
    """Every call needs the person's card; level_refusal answers with the Read only words once the level drops."""

    def __init__(self, state_root):
        self.words = None
        self.settings = HarnessSettingsStore(state_root)

    def guard_effect_preparation(self):
        return self.settings.guard_effect_preparation()

    def authorize(self, invocation, *, previous=None):
        return None

    def full_auto_refusal(self, invocation):
        return None

    def level_refusal(self, invocation):
        return self.words


@pytest.mark.parametrize("drop_at", ["before_approval", "before_lease", "approval_at_lease", "before_prepare"])
def test_read_only_refuses_a_call_the_person_already_approved(tmp_path, monkeypatch, drop_at):
    env = _environment(tmp_path)
    calls = []
    registry = _fixture_registry(lambda _context, arguments: calls.append(arguments) or {"ok": True},
                                 effect="external_effect")
    authority = _Levels(env.root)
    executor = MediatedToolExecutor(registry, env.graph, env.broker, workspace_root=env.root,
                                    task_approval_authority=authority)
    call = env.invocation("pl1-call", tool_id="fixture.operation", arguments={"value": 3})
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)  # The card.

    def drop():
        authority.words = levels.read_only_words("rocko")

    approval = MediatedToolApproval("card-1", call.invocation_sha256, "first-party-ui:user",
                                    env.now_ns, env.now_ns + 10**12)
    if drop_at in {"before_approval", "approval_at_lease"}:
        drop()
    if drop_at != "approval_at_lease":
        executor.approve(call, env.binding, approval)

    if drop_at in {"before_lease", "approval_at_lease"}:
        store = env.event_store
        acquire = store.acquire_execution_lease

        def at_lease(key):
            monkeypatch.setattr(store, "acquire_execution_lease", acquire)
            if drop_at == "approval_at_lease":
                executor.approve(call, env.binding, approval)
            else:
                drop()
            return acquire(key)

        monkeypatch.setattr(store, "acquire_execution_lease", at_lease)
    elif drop_at == "before_prepare":
        approval_id = executor._approval_id

        def checked_approval(*args):
            result = approval_id(*args)
            drop()
            return result

        monkeypatch.setattr(executor, "_approval_id", checked_approval)

    log = []
    monkeypatch.setattr(executor, "_emit", lambda _, **entry: log.append(entry))
    with pytest.raises(MediatedToolExecutionError) as refused:
        executor.execute(call, env.binding)
    receipt = refused.value.receipt
    assert (receipt.decision, receipt.status, receipt.error_code) == ("deny", "failed", READ_ONLY_REFUSAL_CODE)
    assert receipt.approval_id is None and receipt.prepared_event_hash is None
    assert _permanent_refusal(refused.value, conflicted=True)
    detail = json.dumps(refused.value.failure_detail)
    assert "is on Read only" in detail and "approved earlier but not run" in detail
    assert calls == []  # The approved effect never ran.
    events = executor.events_for_invocation(call.invocation_id)
    types = [event.event_type for event in events]
    assert types == ["mediated_tool.approval_required", "mediated_tool.approved", "mediated_tool.failed"]
    assert [row["message"] for row in log if row["event_type"] == "harness.tool.rejected"] == [
        "Tool refused before execution"]
    reader = ExecutionSourceReader(env.event_store, env.artifact_store)
    record = reader.resolve(events[-1].stream_id, events[-1].sequence)
    assert record.metadata["selector"] == "receipt"
    assert record.metadata["status"] == "failed"
    page = reader.recall(record, readable_capsule_ids=("capsule-tool-worker",))
    archived = json.loads(page["content"])
    assert archived["error_code"] == READ_ONLY_REFUSAL_CODE
    assert archived["failure_detail"] == refused.value.failure_detail
    # The same call again answers from its saved refusal, even once the level is raised again.
    authority.words = None
    with pytest.raises(MediatedToolExecutionError) as again:
        executor.execute(call, env.binding)
    assert again.value.receipt.replayed and calls == []
    assert again.value.receipt.terminal_event_hash == receipt.terminal_event_hash
    assert executor.events_for_invocation(call.invocation_id) == events


def test_read_only_refuses_before_any_card(tmp_path):
    env = _environment(tmp_path)
    registry = _fixture_registry(lambda *_: pytest.fail("Read only called the handler"), effect="external_effect")
    authority = _Levels(env.root)
    authority.words = levels.read_only_words("rocko")
    executor = MediatedToolExecutor(registry, env.graph, env.broker, workspace_root=env.root,
                                    task_approval_authority=authority)
    call = env.invocation("pl1-fresh", tool_id="fixture.operation", arguments={"value": 3})
    with pytest.raises(MediatedToolExecutionError) as refused:
        executor.execute(call, env.binding)
    assert refused.value.code == READ_ONLY_REFUSAL_CODE
    events = executor.events_for_invocation(call.invocation_id)
    assert [event.event_type for event in events] == ["mediated_tool.failed"]
    record = ExecutionSourceReader(env.event_store, env.artifact_store).resolve(events[0].stream_id, events[0].sequence)
    assert record.metadata["status"] == "failed"


def test_an_approved_call_prepares_under_the_settings_guard(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    calls = []
    registry = _fixture_registry(lambda _context, arguments: calls.append(arguments) or {"ok": True},
                                 effect="external_effect")
    authority = _Levels(env.root)
    executor = MediatedToolExecutor(registry, env.graph, env.broker, workspace_root=env.root,
                                    task_approval_authority=authority)
    append = executor._append

    def check_prepare(invocation, **event):
        if event["event_type"] == "mediated_tool.prepared":
            with sqlite3.connect(authority.settings.store.database_path, timeout=0) as writer:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    writer.execute("BEGIN IMMEDIATE")
        return append(invocation, **event)

    monkeypatch.setattr(executor, "_append", check_prepare)
    call = env.invocation("pl1-lower", tool_id="fixture.operation", arguments={"value": 3})
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    executor.approve(call, env.binding, MediatedToolApproval("card-2", call.invocation_sha256,
                                                             "first-party-ui:user", env.now_ns, env.now_ns + 10**12))
    assert executor.execute(call, env.binding).receipt.status == "succeeded" and calls == [{"value": 3}]


def _fleet_effects_definition(version, *, contracts=True):
    from pathlib import Path
    from agent_rocko.application_services import load_application_service_catalog
    from agent_rocko.mediated_application_services import _all_tool_projections
    root = Path(__file__).resolve().parents[2]
    definitions = load_application_service_catalog(root / "config/product/application-services.json")
    assert len(definitions) == 72
    ids = frozenset(item.capability_id for item in definitions)
    if not contracts:
        ids -= {"contracts.read"}
    fleet = next(item for item in definitions if item.capability_id == "models.fleet")
    projections = _all_tool_projections(fleet, ids, "capsule/rocko", recursive_coordination=True,
                                        discovery_version=version)
    return next(tool for tool, _, _ in projections if tool.tool_id == "application.models.fleet.effects")


@pytest.mark.parametrize("version", [130, 131, 137, max(TOOL_DISCOVERY_SCHEMA_VERSIONS)])
def test_fleet_words_fit_all_capabilities(version):
    tool = _fleet_effects_definition(version)
    assert len(tool.description) <= MAX_MEDIATED_TOOL_TEXT_CHARS == 4096
    if version == 130:
        assert "contracts.read examples: capability_id=models.fleet and exact example_id." in tool.description
        previous = _fleet_effects_definition(version, contracts=False)
        assert hashlib.sha256(previous.description.encode()).hexdigest() == (
            "edb12271256e6cb95c8ad3c45cca44248f6f861973f0b98f252f96ad6806f713")
    elif version in {131, 137}:
        assert tool.definition_sha256 == "bc24a37042e3d76a1488cab579ada3339121e938513238c5c89cea5b3aa78809"


def test_fleet_words_name_the_permission_level_and_tell_the_switches_apart():
    tool = _fleet_effects_definition(max(TOOL_DISCOVERY_SCHEMA_VERSIONS))
    assert tool.version == "1.7.1"
    words = tool.description
    assert "permission level" in words.lower() and "orchestrator_levels" in words  # LP5: found by searching.
    # LP4: the single stops and the master switch are told apart, and how to turn them off.
    assert "full_auto_skip_stops lists single Full auto stops" in words
    assert 'full_auto_never_asks "UNLOCK" is the master switch' in words
    assert "remove the stop or key" in words and "apply at next start" in words
    assert "keep keys on their original origin" in words.lower()
    assert "Use web.search only to find official sources." in words


def test_turning_a_full_auto_stop_off_is_a_tightening():
    before = {"full_auto_skip_stops": ["research", "write_back"], "full_auto_never_asks": "UNLOCK",
              "ask_before_raising_level": True}
    one_off = {**before, "full_auto_skip_stops": ["research"]}
    all_off = {key: value for key, value in before.items() if key != "full_auto_skip_stops"}
    never_off = {key: value for key, value in before.items() if key != "full_auto_never_asks"}
    for after in (one_off, all_off, never_off):
        assert levels.level_only(before, after)
        assert not levels.raises(before, after) and not levels.needs_confirm(before, after)
    one_on = {**before, "full_auto_skip_stops": ["folder_access", "research", "write_back"]}
    assert levels.raises(before, one_on) and levels.needs_confirm(before, one_on)  # Loosening still asks.
    assert levels.turns_confirm_off(before, {**before, "ask_before_raising_level": False})


@pytest.mark.parametrize("caller", ["full_auto", "read_only"])
def test_empty_full_auto_stops_save_as_a_tightening_without_a_card(task, caller):
    scenario, runtime, authority = task
    state = _save(scenario, orchestrator_levels={"rocko": caller}, ask_before_raising_level=True,
                  full_auto_skip_stops=["research"])
    _grant(authority, caller, {"mode": "full_auto", "max_effects": 2})

    def check(document):
        request = _level_save(scenario, document, {"rocko": caller}, full_auto_skip_stops=[])
        assert levels.save_decision(scenario.fabric, request, caller, "rocko", None, state) == "lower"
        assert levels.refusal(scenario.fabric, request) is None
        approval = authority.authorize(request)
        assert approval.approved_by == levels.LEVEL_RULE and approval.task_grant is None

        payload = json.loads(request.arguments["payload_json"])
        store = HarnessSettingsStore(scenario.fabric.state_root)
        saved = store.save(payload["settings"], expected_revision=payload["expected_revision"],
                           command_id=payload["command_id"], actor_id=approval.approved_by)
        assert saved["revision"] == state["revision"] + 1
        assert "full_auto_skip_stops" not in store.snapshot()["settings"]
        return True

    assert _run_worker(scenario, runtime, check) == [True]
