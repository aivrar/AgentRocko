"""Offline setup check, before loading models; never substitutes for AR's preview."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.orchestration_workflow_plan import normalize_policy, plan_sha256
from agent_rocko.orchestrator_fabric import OrchestratorFabric


def check_workflow(request):
    """Reuse current source validators; inspect no state, providers or credentials."""
    if type(request) is not dict or request.get("action") != "create_workflow":
        raise ValueError("expected a create_workflow request object")
    specs = OrchestratorFabric._normalize_workload_specs(request["workloads"])
    digest = plan_sha256(list(specs))
    policy = normalize_policy(request["policy"])
    routing = default_harness_routing_policy()
    rows = []
    for spec in specs:
        phase = routing.phase_map.get(spec["routing_phase"])
        if phase is None:
            raise ValueError("unsupported routing_phase for " + spec["workload_id"]
                             + ": " + spec["routing_phase"])
        role = routing.role_map[phase.role_id]
        rows.append({
            "workload_id": spec["workload_id"],
            "routing_phase": phase.phase,
            "role_id": role.role_id,
            "selected_skills": list(phase.skill_ids),
            "role_authority_ceiling": list(role.authorities),
        })
    return {
        "status": "static_checks_passed",
        "ready_to_run": False,
        "plan_sha256": digest,
        "routing_policy_sha256": routing.policy_sha256,
        "policy": policy,
        "workloads": rows,
        "remaining_checks": [
            "Normal AR preview: current session policies, ownership, permissions, "
            "capability/backend bindings, model independence and context capacity.",
            "Actual route readiness and fresh resource admission before Run.",
        ],
    }


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key: " + key)
        result[key] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="Saved create_workflow JSON request")
    args = parser.parse_args(argv)
    try:
        with args.request.open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError("request exceeds 256 KiB")
        request = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        result = check_workflow(request)
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        print(json.dumps({"status": "refused", "ready_to_run": False,
                          "error": str(exc)}, ensure_ascii=True))
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
