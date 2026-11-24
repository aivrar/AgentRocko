"""set1: a harness settings save through models.fleet (endpoints.harness_save) leaves one row in the main log naming the
top-level settings it changed and the revisions before and after; never a value, never the caller's command_id. When
the receipt is not the very next revision (another save landed between, or the command was already saved), no keys
are named. Real endpoint manager and settings store, real operation log, the real binding's handler."""
from __future__ import annotations

import json

import pytest

from agent_rocko import component_application_services as services
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.harness_settings import defaults
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import OptionalComponentStateAuthority
from .test_component_application_services import _catalog
from .test_endpoint_configuration_service import manager
from .test_model_settings_path_guard import context

COMMAND = "page-typed-command-one"


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    m = manager(tmp_path / "endpoints")
    bindings = {item.capability_id: item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog()), endpoint_configuration_manager=m)}

    def save(settings, revision, command):
        return bindings["models.fleet"].handler(context(), {
            "action": "endpoints.harness_save", "settings": settings, "expected_revision": revision,
            "command_id": command})

    def rows():
        lines = (tmp_path / "logs" / "operations.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if '"harness.settings.saved"' in line], lines
    return save, rows, m


def test_a_save_names_exactly_the_key_it_changed_and_both_revisions_never_a_value(fleet):
    save, rows, _ = fleet
    changed = {**defaults(), "cli_job_internet": True}
    assert save(changed, 0, COMMAND)["saved"]["revision"] == 1
    found, lines = rows()
    assert len(found) == 1
    details = found[0]["details"]
    assert {key: details[key] for key in ("revision_before", "revision_after", "changed", "keys_named")} == {
        "revision_before": 0, "revision_after": 1, "changed": ["cli_job_internet"], "keys_named": True}
    assert not any(COMMAND in line for line in lines)  # The caller's command_id is never written.
    assert set(details) == {"revision_before", "revision_after", "changed", "keys_named"}


def test_a_save_with_nothing_changed_names_none(fleet):
    save, rows, _ = fleet
    save(defaults(), 0, "first")
    save(defaults(), 1, "second")
    details = rows()[0][-1]["details"]
    assert (details["revision_before"], details["revision_after"], details["changed"]) == (1, 2, [])


def test_a_replayed_command_says_replayed_and_names_no_keys(fleet):
    save, rows, _ = fleet
    changed = {**defaults(), "cli_job_internet": True}
    save(changed, 0, COMMAND)
    assert save(changed, 0, COMMAND)["saved"]["revision"] == 1  # Its earlier receipt, nothing saved again.
    details = rows()[0][-1]["details"]
    assert details["keys_not_named"] == "replayed" and details["keys_named"] is False and "changed" not in details
    assert (details["revision_before"], details["revision_after"]) == (1, 1)


def test_another_save_between_the_read_and_the_save_names_no_keys(fleet, monkeypatch):
    save, rows, m = fleet
    real = services.settings_before

    def another_save_lands_after_the_read(manager_):
        read = real(manager_)  # Revision 0 read; then another caller's real save makes it 1.
        m.harness_settings.save({**defaults(), "cli_job_internet": True},
                                expected_revision=0, command_id="another", actor_id="operator")
        return read
    monkeypatch.setattr(services, "settings_before", another_save_lands_after_the_read)
    save({**defaults(), "full_auto_follow_ups": True}, 1, "mine")
    details = rows()[0][-1]["details"]
    assert (details["revision_before"], details["revision_after"]) == (0, 2)
    assert details["keys_named"] is False and details["keys_not_named"] == "gap" and "changed" not in details


def test_values_are_compared_by_type_and_value(tmp_path, monkeypatch):
    """S4: 1 against 1.0, and True against 1, are changes; an equal nested value is not."""
    from agent_rocko.harness_settings_saved import saved_row
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    saved_row({}, {"revision": 3, "settings": {"a": 1, "b": True, "c": {"x": [1, 2]}, "d": 1}},
              {"revision": 4, "settings": {"a": 1.0, "b": 1, "c": {"x": [1, 2]}, "d": 1}})
    rows = [json.loads(line) for line in (tmp_path / "logs" / "operations.jsonl").read_text(encoding="utf-8")
            .splitlines() if '"harness.settings.saved"' in line]
    assert rows[-1]["details"]["changed"] == ["a", "b"]


def test_a_folder_allowed_through_the_workspace_action_leaves_the_same_row(tmp_path, monkeypatch):
    """S1: the workspace's folder_allow saves harness settings too: the row names copy_from_folders and both
    revisions; the folder itself (a value) is never written in it."""
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.workspace_experiment_application_services import (
        build_workspace_experiment_application_service_bindings)
    from .test_workspace_experiments import _authority, _listed_folders
    log = OperationDebugLog(tmp_path / "logs")
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    authority = _authority(tmp_path)
    _, mount = _listed_folders(tmp_path, monkeypatch, [])
    (mount / "e" / "work" / "repo").mkdir(parents=True)
    bindings = {item.capability_id: item for item in build_workspace_experiment_application_service_bindings(authority)}
    allowed = bindings["workspaces.manage"].handler(
        ApplicationServiceContext("request-allow-1", ApplicationPrincipal.internal("user", ())),
        {"action": "folder_allow", "folder": "e:\\work\\repo"})
    assert allowed["added"] is True
    lines = (tmp_path / "logs" / "operations.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if '"harness.settings.saved"' in line]
    assert len(rows) == 1 and rows[0]["correlation"]["request_id"] == "request-allow-1"
    details = rows[0]["details"]
    assert (details["revision_before"], details["revision_after"], details["changed"]) == (1, 2, ["copy_from_folders"])
    assert not any("repo" in line for line in lines if '"harness.settings.saved"' in line)
