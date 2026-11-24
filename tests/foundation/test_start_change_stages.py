"""Source217 (auditor 020437 F4): start_change takes the one-editor stage plan for any work, and policy 76."""
import json

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.start_change import (START_CHANGE_DISCOVERY, START_CHANGE_TOOL_ID, START_CHANGE_V2_DISCOVERY,
                                      START_CHANGE_V2_VERSION, plan)
from agent_rocko.task_execution_authorization import (_POLICY_VERSION, _context_text, project_recipe_guide)
from .test_start_change import ARGS, SEED, _run, _registry
from .test_task_execution_authorization import task, grant, invocation, PROMPT  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear

SOURCE = {'workflow_id': 'research-v1', 'revision': 4, 'rationale': 'Write the report from the accepted research.',
          'accepted_suggestions': [],
          'source_outputs': [{'workload_id': 'research', 'artifact_sha256': 'b' * 64, 'target_workload_ids': ['edit']}]}
REPORT = {'command_id': 'report-217', 'project': 'llm-report', 'editable_paths': ['report.md'],
          'goal': 'Write report.md from the research carried in.', 'default_reviewer': True,
          'revision_source': SOURCE, 'max_output_tokens': 12000, 'task_budget_seconds': 600,
          'test_command': {'runtime': 'python', 'arguments': ['-c', 'import pathlib; assert pathlib.Path("report.md").stat().st_size > 2000'],
                           'timeout_seconds': 60}}


def test_the_stage_plan_is_offered_from_105_and_older_catalogs_keep_theirs():
    for discovery in (START_CHANGE_DISCOVERY, START_CHANGE_V2_DISCOVERY - 1):
        old = _registry([], discovery=discovery)._entries[START_CHANGE_TOOL_ID].definition
        assert old.version == '1.0.0' and 'folder' in old.argument_schema['required']
    new = _registry([], discovery=START_CHANGE_V2_DISCOVERY)._entries[START_CHANGE_TOOL_ID].definition
    assert new.version == START_CHANGE_V2_VERSION == '1.1.0'
    assert set(new.argument_schema['required']) == {'command_id', 'project', 'editable_paths', 'goal'}
    assert old.implementation_sha256 != new.implementation_sha256


def test_a_blank_report_with_earlier_outputs_plans_calls_the_real_tools_accept():
    # PR2E's shape (letter ff §4): a blank project, earlier research in, default connections, a long reply.
    registry = _registry([], discovery=START_CHANGE_V2_DISCOVERY)
    steps = plan(REPORT, None)
    for name, tool_id, arguments in steps:
        registry._entries[tool_id].validate_arguments(arguments)
    assert [name for name, _, _ in steps] == ['owner', 'worker', 'reviewer1', 'workflow', 'run']
    owner, worker, reviewer = (steps[index][2] for index in range(3))
    assert 'seed_checkpoint_id' not in owner['conversation']  # Blank: nothing copied in.
    assert 'model_route_ref' not in worker and 'model_route_ref' not in reviewer  # The default connections.
    workflow = steps[3][2]
    assert workflow['revision_source'] == SOURCE
    edit = workflow['workloads'][0]
    assert edit['workload_id'] == 'edit' and edit['max_output_tokens'] == 12000 and edit['task_budget_seconds'] == 600
    assert [w['workload_id'] for w in workflow['workloads']] == ['edit', 'test', 'review1']


def test_a_copy_in_change_plans_exactly_as_before():
    assert plan(ARGS, SEED) == plan({**ARGS}, SEED)
    owner = plan(ARGS, SEED)[0][2]
    assert owner['conversation']['seed_checkpoint_id'] == SEED
    assert plan(ARGS, SEED)[1][2]['model_route_ref'] == ARGS['worker_route']
    assert 'revision_source' not in plan(ARGS, SEED)[-2][2]


def test_a_blank_project_runs_without_a_capture_step(tmp_path):
    calls = []
    _, _, outcome = _run(tmp_path, calls, arguments=REPORT, discovery=START_CHANGE_V2_DISCOVERY)
    result = outcome.result
    assert result['status'] == 'started', result
    assert [s['step'] for s in result['steps_done']] == ['owner', 'worker', 'reviewer1', 'workflow', 'run']
    assert [c['action'] for c in calls] == ['create', 'create', 'create', 'create_workflow', 'run_workflow']
    assert calls[3]['revision_source'] == SOURCE


@pytest.mark.parametrize('bad', [
    {'folder': r'E:\scratch-repo'},  # A folder without paths.
    {'paths': ['.']},
    {'reviewer_routes': ['model-route:cli/codex']},  # With default_reviewer.
    {'revision_source': {**SOURCE, 'source_outputs': [{**SOURCE['source_outputs'][0],
                                                       'target_workload_ids': ['write']}]}},
    {'revision_source': {**SOURCE, 'accepted_suggestions': [{'suggestion_id': 'c' * 64, 'workload_id': 'write'}]}},
])
def test_a_knowable_mistake_in_the_stage_plan_is_refused_before_any_step(tmp_path, bad):
    calls = []
    with pytest.raises(MediatedToolExecutionError):
        _run(tmp_path, calls, arguments={**REPORT, **bad}, discovery=START_CHANGE_V2_DISCOVERY)
    assert calls == []


@pytest.mark.parametrize('arguments,refused', [({'folder': r'E:\work', 'paths': ['.']}, True), ({}, False)])
def test_the_copy_in_switch_stops_only_a_start_change_that_copies_in(task, monkeypatch, arguments, refused):  # noqa: F811
    # The real preflight (Source206 tested only a stand-in): Full auto message, switch, an action left.
    scenario, runtime, authority = task
    monkeypatch.setenv('AR_HARNESS_FULL_AUTO_COPY_IN', '0')
    grant(task)
    create_from_user(scenario, runtime, PROMPT)
    original, seen = scenario.worker.reply, []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, 'start_change', START_CHANGE_TOOL_ID)
            call.arguments = {'command_id': 'c', **arguments}
            try:
                seen.append(authority.preflight_start_change(call))
            except PermissionError as error:
                seen.append(str(error))
        return original(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    if refused:
        assert seen == [seen[0]] and 'switched off' in seen[0]
    else:
        assert seen[0]['effects_used'] == 0 and seen[0]['max_effects'] == 2
    _clear(scenario.broker)


def test_policy_76_reads_the_manual_recipe_as_a_guide_and_saved_grants_keep_it():
    assert _POLICY_VERSION >= 76  # It checks policy 76's own text.
    current, saved = _context_text(128, 76), _context_text(128, 75)
    assert 'stay the coordinator yourself' in saved and 'stay the coordinator yourself' not in current
    assert '"guide_id":"project-recipes"' in current and 'application.orchestrators.start_change' in current
    assert 'or blank (leave both out)' in current and 'revision_source' in current
    for kept in ('Project effects share this request action cap and expiry', 'No installs',
                 'Return files and actual test receipts', '"action":"folder_allow"', 'still asks the user',
                 'skip the reviewer unless asked'):
        assert kept in current, kept
    start = saved.index(' New coding projects: for one project')
    end = saved.index('Return files and actual test receipts.', start) + len('Return files and actual test receipts.')
    guide = project_recipe_guide()
    assert guide.startswith(saved[start + 1:end])  # The read returns exactly what saved grants carry, then the copy-in.
    assert 'checkpoint_capture' in guide and 'seed_checkpoint_id' in guide
    assert len(current) < len(saved) and len(_context_text(128, 76, public_research=True)) <= 13_000
