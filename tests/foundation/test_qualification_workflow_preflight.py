"""Catch operator setup failures offline without inventing a second runtime gate."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[2] / "scripts/qualification_workflow_preflight.py"
SPEC = importlib.util.spec_from_file_location("qualification_preflight", PATH)
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)


def request():
    return {"action": "create_workflow", "policy": {"max_workers": 1}, "workloads": [
        {"workload_id": "author", "capsule_id": "author", "role": "worker",
         "routing_phase": "operation.reasoning.worker", "prompt": "Explain supplied source.",
         "depends_on": [], "max_output_tokens": 2048},
        {"workload_id": "review", "capsule_id": "review", "role": "reviewer",
         "routing_phase": "operation.repository-analysis.reviewer", "prompt": "Review exact evidence.",
         "depends_on": ["author"], "max_output_tokens": 2048},
    ]}


def test_valid_plan_is_not_runtime_authorization():
    value = request()
    before = copy.deepcopy(value)
    result = preflight.check_workflow(value)
    assert value == before
    assert result["status"] == "static_checks_passed"
    assert result["ready_to_run"] is False
    assert "capability/backend bindings" in result["remaining_checks"][0]
    assert len(result["plan_sha256"]) == len(result["routing_policy_sha256"]) == 64


def test_rejects_c1190_invented_phase_before_loading():
    value = request()
    value["workloads"][0]["routing_phase"] = "operation.analysis.worker"
    with pytest.raises(ValueError, match="unsupported routing_phase for author"):
        preflight.check_workflow(value)


@pytest.mark.parametrize("change", ["coverage", "dependency", "budget", "policy"])
def test_uses_runtime_validators_for_invalid_setup(change):
    value = request()
    if change == "coverage":
        value["workloads"][1]["depends_on"] = []
    elif change == "dependency":
        value["workloads"][0]["depends_on"] = ["review"]
    elif change == "budget":
        value["workloads"][0]["max_output_tokens"] = True
    else:
        value["policy"]["max_workers"] = True
    with pytest.raises(ValueError):
        preflight.check_workflow(value)


def test_application_phase_does_not_claim_backend_available():
    value = request()
    value["workloads"][0]["routing_phase"] = "operation.application-service.worker"
    result = preflight.check_workflow(value)
    assert "application.services" in result["workloads"][0]["selected_skills"]
    assert result["ready_to_run"] is False


def test_cli_refuses_duplicate_keys_and_is_read_only(tmp_path, capsys):
    target = tmp_path / "request.json"
    raw = b'{"action":"create_workflow","action":"ignored"}'
    target.write_bytes(raw)
    assert preflight.main([str(target)]) == 2
    result = json.loads(capsys.readouterr().out)
    assert "duplicate JSON key" in result["error"]
    assert target.read_bytes() == raw
    assert list(tmp_path.iterdir()) == [target]
