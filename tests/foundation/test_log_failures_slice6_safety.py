"""Slice 6 (2): the safety-file places. A plain "no" (a permit refused, a revoked grant, an unknown capsule, a malformed
payload, a Stop) writes no row; a row is written only when the check or read itself could not be done. Real
functions, fakes only for what they read."""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from agent_rocko import log_failure_note, model_call_watch
from agent_rocko.operation_debug_log import OperationDebugLog


def _rows(log, event_type):
    if not log.path.exists():
        return []
    rows = [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["event_type"] == event_type]


@pytest.fixture
def app_log(tmp_path, monkeypatch):
    log = OperationDebugLog(tmp_path / "app-log")
    monkeypatch.setattr(model_call_watch, "_log", log)
    monkeypatch.setattr(log_failure_note, "_places", {})
    monkeypatch.setattr(log_failure_note, "_codes", {})
    monkeypatch.setattr(log_failure_note, "_evicted", [0])
    return log


def _fresh():
    log_failure_note._places.clear()
    log_failure_note._codes.clear()


@pytest.mark.parametrize("error, noted", [
    (RuntimeError("store invalid"), True), (OSError("disk error"), True), (PermissionError("not allowed"), False),
    (KeyError("unknown capsule"), False), (ValueError("malformed"), False)])
def test_a_permit_that_says_no_is_silent_and_one_that_could_not_be_checked_is_noted(error, noted):
    """210-214: the one rule every permit place uses."""
    from agent_rocko.task_execution_authorization import _check_not_done
    assert _check_not_done(error) is noted


def test_an_unreadable_follow_up_setting_says_why_and_the_last_value_stands(app_log):
    """208."""
    from agent_rocko import task_execution_authorization as tea

    class Unreadable:
        @property
        def workspace_experiments(self):
            raise OSError("settings store at /home/x")

    allowed = tea.follow_ups_allowed(Unreadable())
    assert allowed in (True, False)
    row, = _rows(app_log, "task_authorization.follow_up_setting_unreadable")
    assert row["failure"]["code"] == "follow_up_setting_unreadable" and "/home/x" not in json.dumps(row)


def test_a_settings_save_with_no_snapshot_goes_to_the_card_silently_and_an_unreadable_one_says_why(app_log):
    """209: both leave the change to the person's card (True)."""
    from agent_rocko.task_execution_authorization import TaskExecutionAuthorization

    def unreadable():
        raise OSError("disk error")

    authority = object.__new__(TaskExecutionAuthorization)
    invocation = NS(tool_id="application.models.fleet.effects")
    payload = {"action": "endpoints.harness_save", "settings": {}}
    authority.fabric = NS(connection_setup_snapshot=None)  # No snapshot reader: the card's plain case.
    assert authority._changes_person_only(invocation, payload) is True
    assert _rows(app_log, "task_authorization.person_only_check_unreadable") == []
    authority.fabric = NS(connection_setup_snapshot=unreadable)
    assert authority._changes_person_only(invocation, payload) is True
    row, = _rows(app_log, "task_authorization.person_only_check_unreadable")
    assert row["failure"]["code"] == "person_only_check_unreadable"


def test_a_removal_check_is_silent_for_a_revoked_grant_and_says_why_for_an_unreadable_file(app_log, monkeypatch):
    """224: both count the file as still there."""
    from agent_rocko import workflow_workspace_review, workspace_file_edits

    config = {"policy": {"remove_paths": ["old.txt"], "file_scopes": {"w1": ["old.txt"]}},
              "original_workloads": [{"workload_id": "w1", "capsule_id": "c1"}], "original_request": None}
    task = {"state": "active", "options": {"experiment_id": "exp-1"}}
    fabric = NS(task_workspace_authority=NS(assignment_context=lambda *_a: task), workspace_experiments=None)
    for error, rows in ((PermissionError("grant revoked"), 0), (OSError("disk error"), 1)):
        def read_file(*_args, error=error, **_kwargs):
            raise error

        monkeypatch.setattr(workspace_file_edits, "read_file", read_file)
        _fresh()
        assert workflow_workspace_review.removals_left(fabric, config) == ["old.txt"]
        assert len(_rows(app_log, "workflow.removal_check_unreadable")) == rows
    assert _rows(app_log, "workflow.removal_check_unreadable")[0]["correlation"]["workload_id"] == "w1"


def test_an_unreadable_stage_record_says_why_and_the_stop_reason_keeps_its_code(app_log, monkeypatch):
    """204."""
    from agent_rocko import workflow_test_stage

    def unreadable(_fabric, _receipt):
        raise KeyError("workloads")

    monkeypatch.setattr(workflow_test_stage, "verified_result", unreadable)
    assert workflow_test_stage.config_failure_reason(None, "w1", {}) == "test_stage_config_failed:w1"
    row, = _rows(app_log, "workflow_test_stage.config_failure_message_unreadable")
    assert row["failure"]["code"] == "stage_record_unreadable" and row["correlation"]["workload_id"] == "w1"


def test_a_lost_host_command_return_says_why_unless_it_was_a_stop(app_log):
    """205: the record shows the command ran, so its result is used either way."""
    from agent_rocko.model_provider import ModelExecutionCancelled
    from agent_rocko.workflow_test_stage import _run_once

    for error, rows in ((ModelExecutionCancelled(), 0), (OSError("connection lost"), 1)):
        def execute(*_args, error=error, **_kwargs):
            raise error

        answers = iter([None, {"state": "completed"}, {"state": "completed"}])
        _fresh()
        result = _run_once(NS(execute=execute), NS(invocation_id="inv-1"), None, None, lambda: next(answers))
        assert result == {"state": "completed"}
        assert len(_rows(app_log, "workflow_test_stage.host_command_return_lost")) == rows
