"""Native JSON refusal composed with durable independent-review recovery."""
import json
from dataclasses import replace

import pytest

from agent_rocko.native_cli_provider import _ParsedCliResult, _normalized_native_tool_response
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from .test_orchestration_workflow import _Adapter
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_failure_recovery import _policy, _scenario


@pytest.mark.parametrize("malformed", ["Here is my review: {}", '{"verdict":"approved","verdict":"rejected"}'])
@pytest.mark.parametrize("backup_kind", ["none", "independent", "author"])
def test_native_malformed_review_uses_only_authorized_independent_backup(
    tmp_path, malformed, backup_kind,
):
    scenario = _scenario(tmp_path)
    scenario.workloads = [s for s in scenario.workloads if s["workload_id"] in {"wa", "ra"}]
    scenario.worker.reply = lambda doc: json.dumps({"worker": "wa", "ok": True})
    valid_review = scenario.reviewer.reply

    def malformed_review(document):
        request = scenario.reviewer.requests[-1]
        assert request.require_json_object and not request.tools
        return _normalized_native_tool_response(
            _ParsedCliResult(malformed, "fixture-reviewer", "stop", None, 1), request,
        )[0]

    scenario.reviewer.reply = malformed_review
    backups = {}
    backup = _Adapter("reviewer", valid_review)
    backup.native_tool_owner = False
    backup.context_tokens = 32768
    backup.route = (scenario.worker.route if backup_kind == "author" else
                    replace(backup.route, model="independent-backup-reviewer"))
    if backup_kind != "none":
        scenario.resolver.executors["model-route:review-backup"] = backup
        _create_route_bound_capsule(
            scenario.fabric, capsule_id="review-backup", capsule_kind="reviewer",
            model_route_ref="model-route:review-backup",
        )
        backups = {"ra": ["review-backup"]}
    scenario.create(max_repair_rounds=1, failure_recovery=_policy(
        retry_once=False, fallback_capsules=backups,
    ))
    outcome = scenario.run()
    assert scenario.counts() == {"wa": 1, "ra": 1}
    assert outcome["resource_status"] == "clear"
    first = scenario.fabric.operation(outcome["rounds"][0]["operation_id"])
    saved_work = first["outputs"]["wa"]
    assert "ra" not in first["outputs"]
    events = scenario.fabric.event_store.read_stream(scenario.fabric.agent_graph.stream_id)
    assert not any(malformed in json.dumps(e.payload) for e in events)
    if backup_kind == "independent":
        assert outcome["status"] == "accepted", outcome["reason"]
        assert len(backup.payloads) == 1
        assert outcome["outputs"]["wa"] == saved_work
        decision = outcome["rounds"][1]["recovery"]["decisions"][0]
        assert decision["workload_id"] == "ra" and decision["action"] == "fallback"
        assert decision["to_capsule_id"] == "review-backup"
    else:
        assert outcome["status"] == "blocked", outcome
        assert not backup.payloads
        assert len(outcome["rounds"]) == 1
        assert ("recovery_reviewer_not_independent" if backup_kind == "author"
                else "recovery_candidates_exhausted") in outcome["reason"]
    counts = scenario.counts().copy()
    replay = scenario.run(OrchestrationWorkflowController(scenario.fabric))
    assert replay["status"] == outcome["status"]
    assert scenario.counts() == counts
    assert len(backup.payloads) == (1 if backup_kind == "independent" else 0)
