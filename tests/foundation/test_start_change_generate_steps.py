"""Source259 (PR5H): a start_change with generate is a chain of calls the real tools accept, from discovery 109."""
import pytest

from agent_rocko.mediated_application_services import _typed_request
from agent_rocko.start_change import WORKFLOW_GENERATE_DISCOVERY, plan
from .test_start_change import ARGS, SEED, TEST, _registry, _run

GENERATE = {'runtime': 'python', 'arguments': ['tools/make_page.py'], 'timeout_seconds': 60,
            'keep_paths': ['docs/PAGE.md']}
WITH_GENERATE = {**ARGS, 'editable_paths': ['src/wordcount.py', 'docs/PAGE.md'], 'generate': GENERATE}


def test_every_step_of_a_change_with_generate_is_a_call_the_real_tool_accepts():
    registry = _registry([], discovery=WORKFLOW_GENERATE_DISCOVERY)
    steps = plan(WITH_GENERATE, SEED)
    for name, tool_id, arguments in steps:
        registry._entries[tool_id].validate_arguments(arguments)
    workflow = next(arguments for name, _, arguments in steps if name == 'workflow')
    assert next(w for w in workflow['workloads'] if w['workload_id'] == 'test')['generate'] == GENERATE


def test_at_108_the_workflow_step_was_refused_which_is_why_109_takes_generate():
    registry = _registry([], discovery=WORKFLOW_GENERATE_DISCOVERY - 1)
    workflow = next(arguments for name, _, arguments in plan(WITH_GENERATE, SEED) if name == 'workflow')
    with pytest.raises(Exception, match='generate'):
        registry._entries['application.orchestrators.create_workflow'].validate_arguments(workflow)


def test_the_whole_chain_runs_with_generate(tmp_path):
    calls = []
    _, _, outcome = _run(tmp_path, calls, arguments=WITH_GENERATE, discovery=WORKFLOW_GENERATE_DISCOVERY)
    assert outcome.result['status'] == 'started', outcome.result
    sent = next(call for call in calls if call.get('action') == 'create_workflow')
    assert next(w for w in sent['workloads'] if w['workload_id'] == 'test')['generate'] == GENERATE


def test_create_workflow_takes_generate_only_from_109():
    def workload(discovery):
        request = _typed_request('application.orchestrators.create_workflow', 'capsule/rocko', discovery_version=discovery)
        return request['schema']['properties']['workloads']['items']['properties']
    assert 'generate' in workload(109) and workload(108) == workload(107)
    assert set(workload(109)['generate']['required']) == {'runtime', 'arguments', 'timeout_seconds', 'keep_paths'}
