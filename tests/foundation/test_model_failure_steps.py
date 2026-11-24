"""After a failed call: one table, the next route before a repeat, and a worker's own edits don't stop recovery."""
from types import SimpleNamespace

import pytest

from agent_rocko.model_failure_steps import chat_may_retry, next_step, try_next_route_first
from agent_rocko.model_provider import ModelProviderError
from .test_workflow_failure_recovery import _policy, _scenario


@pytest.mark.parametrize("code,status,step", [
    ("timeout", None, "retry"), ("transport_error", None, "retry"), ("task_timeout", None, "fallback"),
    ("provider_rate_limited", None, "fallback"), ("upstream_status", 429, "retry"), ("upstream_status", 422, "fallback"),
    ("upstream_status", 418, "fallback"), ("provider_failed", None, "fallback"), ("provider_cancelled", None, "fallback"),
    ("a_code_nobody_named", None, "fallback"), ("cancelled", None, None), ("privacy_violation", None, None),
    ("unauthorized_tool_call", None, None), ("workflow_timeout", None, None), ("stale_resource_lease", None, None),
    ("resource_not_admitted", None, None), ("provider_quota_settlement_failed", None, None),
    ("context_budget_exhausted", None, "fallback"), ("context_budget_exhausted", 400, "retry"),
    ("context_budget_exhausted", 413, "retry"), ("context_budget_exhausted", 500, "fallback")])
def test_the_table(code, status, step):
    assert next_step(code, status) == step


@pytest.mark.parametrize("code,policy,first", [("timeout", None, True), ("timeout", "metered", True), ("transport_error", "free_tier", True),
                                               ("transport_error", "metered", False), ("transport_error", None, False),
                                               ("transport_error", "trial", True)])
def test_what_tries_the_next_route_first(code, policy, first):
    assert try_next_route_first(code, policy) is first


def stopped(code, reason=None, status=None):
    error = ModelProviderError(code, "x", status_code=status)
    if reason:
        error.watch_reason = reason
    return error


@pytest.mark.parametrize("error,allowed", [
    (stopped("provider_cancelled"), True), (stopped("timeout", "no_start"), True), (stopped("timeout", "gone_quiet"), True),
    (stopped("timeout"), False), (stopped("timeout", "thinking_too_long"), False), (stopped("upstream_status", status=503), True),
    (stopped("upstream_status", status=429), False), (stopped("provider_failed"), False)])
def test_what_a_chat_repeats(error, allowed):
    assert chat_may_retry(error) is allowed


def test_a_spent_task_budget_moves_to_the_backup(tmp_path):
    scenario = _scenario(tmp_path, code="task_timeout", backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={"wa": ["backup"]}))
    result = scenario.run()
    assert result["status"] == "accepted", result
    assert result["rounds"][1]["recovery"]["decisions"][0]["to_capsule_id"] == "backup"


def test_a_timed_out_call_goes_to_the_backup_before_a_repeat(tmp_path):
    scenario = _scenario(tmp_path, code="timeout", backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={"wa": ["backup"]}))
    result = scenario.run()
    assert result["status"] == "accepted", result
    decision = result["rounds"][1]["recovery"]["decisions"][0]
    assert decision["action"] == "fallback" and decision["to_capsule_id"] == "backup" and scenario.counts()["wa"] == 1


def test_with_no_backup_a_timed_out_call_still_gets_its_repeat(tmp_path):
    scenario = _scenario(tmp_path, code="timeout")
    scenario.create(failure_recovery=_policy())
    result = scenario.run()
    assert result["rounds"][1]["recovery"]["decisions"][0]["action"] == "retry"


def _edit(entry, spec, state, *, tool, settled=True, prepared=True, receipt="mediated_tool.succeeded"):
    invocation = {"workload_id": spec["workload_id"], "operation_id": entry["operation_id"], "workload_attempt": state["attempt"],
                  "invocation_id": "edit", "tool_id": tool, "tool_version": "1.0.0", "lease_id": "l", "fencing_token": 1}
    common = {"invocation_sha256": "i", "definition_sha256": "test", "catalog_sha256": "c", "routing_receipt_sha256": "r"}
    rows = [SimpleNamespace(event_type="mediated_tool.approval_required", event_hash="asked", payload={**common, "invocation": invocation})]
    if prepared:
        rows.append(SimpleNamespace(event_type="mediated_tool.prepared", event_hash="prep", payload={**common, "invocation": invocation}))
    if prepared and settled:
        rows.append(SimpleNamespace(event_type=receipt, event_hash="done", payload={
            **common, "prepared_event_hash": "prep", "lease_id": "l", "fencing_token": 1, "workload_id": spec["workload_id"],
            "operation_id": entry["operation_id"], "workload_attempt": state["attempt"]}))
    return rows


def _with_edit(scenario, monkeypatch, *, effect="workspace_write", **options):
    real = scenario.controller.failure_recovery._safe_failure

    def inspect(entry, spec, state, events):
        definition = SimpleNamespace(effect=effect, definition_sha256="test")
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric, "_recursive_tool_manifest",
                          lambda *a: (SimpleNamespace(resolve=lambda *a: SimpleNamespace(definition=definition)), None))
            return real(entry, spec, state, [*events, *_edit(entry, spec, state, **options)])

    monkeypatch.setattr(scenario.controller.failure_recovery, "_safe_failure", inspect)


def test_a_worker_that_edited_its_own_copy_can_still_recover(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path, code="transport_error")
    scenario.create(failure_recovery=_policy())
    _with_edit(scenario, monkeypatch, tool="application.workspaces.replace_text")
    assert scenario.run()["status"] == "accepted"


@pytest.mark.parametrize("options,reason", [
    (dict(tool="application.workspaces.replace_text", settled=False), "prior_tool_outcome_uncertain"),
    (dict(tool="application.workspaces.replace_text", prepared=False), "prior_tool_outcome_uncertain"),
    (dict(tool="application.orchestrators.manage"), "prior_tool_outcome_uncertain"),
    (dict(tool="application.orchestrators.manage", effect="write"), "prior_tool_outcome_uncertain")])
def test_anything_else_still_stops_recovery(tmp_path, monkeypatch, options, reason):
    scenario = _scenario(tmp_path, code="transport_error")
    scenario.create(failure_recovery=_policy())
    _with_edit(scenario, monkeypatch, **options)
    result = scenario.run()
    assert result["status"] == "blocked" and reason in result["reason"] and scenario.counts()["wa"] == 1


@pytest.mark.parametrize("settled", [True, False])
def test_a_read_that_asked_first_and_got_a_404_still_lets_a_timed_out_step_go_to_its_backup(tmp_path, monkeypatch,
                                                                                         settled):
    # Source297 (auditor 090500 A; run PR5T2): a researcher's web read asked first, then failed 404, then the step's
    # budget ran out. Its own failed receipt settles that read, so the step goes to its backup; an approval that no
    # receipt settles still stops recovery.
    scenario = _scenario(tmp_path, code="task_timeout", backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={"wa": ["backup"]}))
    _with_edit(scenario, monkeypatch, effect="read_only", tool="application.web.fetch", settled=settled,
               receipt="mediated_tool.failed")
    result = scenario.run()
    if settled:
        assert result["status"] == "accepted", result
        assert result["rounds"][1]["recovery"]["decisions"][0]["to_capsule_id"] == "backup"
    else:
        assert result["status"] == "blocked" and "prior_tool_outcome_uncertain" in result["reason"]


def test_an_indeterminate_call_stops_recovery_on_its_own(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path, code="transport_error")
    scenario.create(failure_recovery=_policy())
    real = scenario.controller.failure_recovery._safe_failure

    def inspect(entry, spec, state, events):
        invocation = {"workload_id": spec["workload_id"], "operation_id": entry["operation_id"], "workload_attempt": state["attempt"],
                      "invocation_id": "edit", "tool_id": "application.workspaces.replace_text", "tool_version": "1.0.0"}
        row = SimpleNamespace(event_type="mediated_tool.indeterminate", event_hash="odd", payload={"invocation": invocation})
        return real(entry, spec, state, [*events, row])

    monkeypatch.setattr(scenario.controller.failure_recovery, "_safe_failure", inspect)
    result = scenario.run()
    assert result["status"] == "blocked" and "prior_tool_outcome_uncertain" in result["reason"]


def test_a_write_outside_the_copy_is_refused_at_its_prepared_receipt(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path, code="transport_error")
    scenario.create(failure_recovery=_policy())
    real = scenario.controller.failure_recovery._safe_failure

    def inspect(entry, spec, state, events):
        definition = SimpleNamespace(effect="write", definition_sha256="test")
        rows = _edit(entry, spec, state, tool="application.orchestrators.manage")[1:]
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric, "_recursive_tool_manifest",
                          lambda *a: (SimpleNamespace(resolve=lambda *a: SimpleNamespace(definition=definition)), None))
            return real(entry, spec, state, [*events, *rows])

    monkeypatch.setattr(scenario.controller.failure_recovery, "_safe_failure", inspect)
    result = scenario.run()
    assert result["status"] == "blocked" and "prior_tool_effect_prevents_replay" in result["reason"]
