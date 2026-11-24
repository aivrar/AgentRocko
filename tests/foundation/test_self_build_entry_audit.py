"""Entry audit: workflow approval must agree with exact saved candidate review."""
import json
import sys

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from .test_staged_self_build import scenario
from .test_orchestrator_fabric import _ToolExecutor
from .test_orchestration_workflow import _payload
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.skipif(sys.platform != 'linux', reason='real contained candidate qualification')
def test_staged_workflow_cannot_approve_without_saved_candidate_review(tmp_path):
    env = scenario(tmp_path)
    def approve_without_candidate_review(request, **kwargs):
        document = _payload(request)
        env.reviewer.responses.append((json.dumps(dict(schema_version=2,
            plan_sha256=document['plan_sha256'], verdict='approved', summary='Claimed approval.',
            evidence_sha256=list(dict.fromkeys(d['artifact_sha256'] for d in document['dependencies'])),
            blocking_findings=[], suggested_tasks=[])), ()))
        return _ToolExecutor.execute(env.reviewer, request, **kwargs)
    env.reviewer.execute = approve_without_candidate_review
    prompt = 'Prepare and qualify one candidate, then record independent review.'
    env.fabric.task_build_authority.grant(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
        capsule_id='rocko', request_id='requirements-user', prompt=prompt, options={'max_candidates': 1})
    create_from_user(env, env.runtime, prompt)
    result = env.controller.run(workflow_id=env.workflow_id, run_id='missing-review')
    journal = env.fabric.self_build.candidate(env.author.candidate_id)
    assert journal['qualification_outcome']['accepted'] is True
    assert journal['candidate_qualification']['review'] is None
    _clear(env.broker)
    assert result['status'] == 'blocked', 'Workflow approval must not substitute for the saved candidate review'
    assert result['reason'] == 'workload_execution_failed:review'
