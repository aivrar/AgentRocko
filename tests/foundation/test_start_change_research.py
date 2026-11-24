"""Source263 (PR5I): start_change runs the public research a change needs before the editor, from discovery 110."""
import pytest

from agent_rocko.orchestration_workflow_plan import _plan
from agent_rocko.start_change import RESEARCH_DISCOVERY, plan
from .test_start_change import ARGS, SEED, _registry, _run

QUESTION = 'How does GitHub render Markdown task lists? Read GitHub\'s official docs and cite them.'
WITH_RESEARCH = {**ARGS, 'research': QUESTION, 'reviewer_routes': ['model-route:cli/claude']}


def _workflow(steps):
    return next(arguments for name, _, arguments in steps if name == 'workflow')


def test_every_step_of_a_change_with_research_is_a_call_the_real_tool_accepts():
    registry = _registry([], discovery=RESEARCH_DISCOVERY)
    steps = plan(WITH_RESEARCH, SEED)
    registry._entries['application.orchestrators.start_change'].validate_arguments(WITH_RESEARCH)
    for name, tool_id, arguments in steps:
        registry._entries[tool_id].validate_arguments(arguments)
    _plan(_workflow(steps)['workloads'])  # The workflow's own plan rules: dependencies on workers, no cycles.


def test_research_runs_first_and_the_editor_and_reviewers_depend_on_it():
    steps = plan(WITH_RESEARCH, SEED)
    researcher = next(arguments for name, _, arguments in steps if name == 'researcher')
    assert 'model_route_ref' not in researcher  # No route asked for: the login spread picks one.
    assert researcher['parent_capsule_id'] == ARGS['project'] + '-owner' and researcher['capsule_kind'] == 'worker'
    work = {w['workload_id']: w for w in _workflow(steps)['workloads']}
    assert work['research']['routing_phase'] == 'operation.public-research.worker'
    assert work['research']['prompt'] == QUESTION and work['research']['depends_on'] == []
    assert work['edit']['depends_on'] == ['research'] and work['test']['depends_on'] == ['edit']
    assert work['review1']['depends_on'] == ['research', 'edit', 'test']
    assert list(work) == ['research', 'edit', 'test', 'review1']


def test_a_change_without_research_plans_exactly_what_it_did_before():
    steps = plan(ARGS, SEED)
    assert [name for name, _, _ in steps] == ['owner', 'worker', 'workflow', 'run']
    work = {w['workload_id']: w for w in _workflow(steps)['workloads']}
    assert work['edit']['depends_on'] == [] and 'research' not in work


def test_the_files_field_says_the_host_makes_the_patch_from_110():
    def described(discovery):
        entry = _registry([], discovery=discovery)._entries['application.orchestrators.start_change']
        return entry.definition.as_dict()['argument_schema']['properties']['editable_paths']['description']
    assert 'changes.patch' in described(RESEARCH_DISCOVERY) and 'changes.patch' not in described(RESEARCH_DISCOVERY - 1)


def test_research_is_offered_only_from_110():
    from agent_rocko.mediated_application_services import _typed_request  # noqa: F401  (catalog import path)
    for discovery, offered, version in ((RESEARCH_DISCOVERY, True, '1.4.0'), (RESEARCH_DISCOVERY - 1, False, '1.3.0')):
        entry = _registry([], discovery=discovery)._entries['application.orchestrators.start_change']
        assert ('research' in entry.definition.as_dict()['argument_schema']['properties']) is offered
        assert entry.definition.version == version
    with pytest.raises(Exception, match='research'):
        _registry([], discovery=RESEARCH_DISCOVERY - 1)._entries[
            'application.orchestrators.start_change'].validate_arguments(WITH_RESEARCH)


def test_every_reviewer_is_told_the_host_makes_the_patch_and_to_check_the_research():
    from agent_rocko.start_change import REVIEW_HOST_NOTE, REVIEW_RESEARCH_NOTE
    for arguments, researched in ((WITH_RESEARCH, True), ({**ARGS, 'reviewer_routes': ['a', 'b']}, False)):
        reviews = [w for w in _workflow(plan(arguments, SEED))['workloads'] if w['role'] == 'reviewer']
        assert reviews and all(REVIEW_HOST_NOTE in w['prompt'] and w['prompt'].endswith('Goal: ' + arguments['goal'])
                               for w in reviews)
        assert all((REVIEW_RESEARCH_NOTE in w['prompt']) is researched for w in reviews)
    assert 'judge the project files' in REVIEW_HOST_NOTE and 'patch' in REVIEW_HOST_NOTE


@pytest.mark.parametrize('failure', ['absent', 'off'])
def test_a_research_refusal_says_to_report_research_that_was_skipped(tmp_path, monkeypatch, failure):
    from .test_public_research_preflight import setup, support, task_origin
    scenario, _runtime, _transport = setup(tmp_path, monkeypatch)
    if failure == 'off':
        scenario.fabric.task_execution_authority.grant(
            support.USER, capsule_id='rocko', request_id='requirements-user', prompt=support.PROMPT,
            options={'mode': 'full_auto', 'max_effects': 2, 'allow_public_research': False})
    with pytest.raises(PermissionError) as refused:
        scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads,
            policy={'max_workers': 2}, _continuation={'origin': task_origin(scenario)})
    assert 'Allow public web research for this message' in str(refused.value)
    assert 'says it was skipped and why' in str(refused.value)
    support._clear(scenario.broker)


def test_research_with_a_test_and_no_reviewer_gets_one_the_workflow_accepts():
    from agent_rocko.orchestrator_fabric import OrchestratorFabric
    arguments = {**ARGS, 'research': QUESTION}
    assert not arguments.get('reviewer_routes') and not arguments.get('default_reviewer') and arguments['test_command']
    steps = plan(arguments, SEED)
    reviewer = next(item for name, _, item in steps if name == 'reviewer1')
    assert 'model_route_ref' not in reviewer  # The default connection, spread like any unrouted agent.
    workloads = _workflow(steps)['workloads']
    assert [w['workload_id'] for w in workloads] == ['research', 'edit', 'test', 'review1']
    OrchestratorFabric._normalize_workload_specs(workloads)  # The real create_workflow rule admits it.
    with pytest.raises(ValueError, match='independent reviewer'):  # Without the reviewer it would be refused there.
        OrchestratorFabric._normalize_workload_specs([w for w in workloads if w['role'] != 'reviewer'])


def test_the_researcher_is_made_before_any_reviewer():
    names = [name for name, _, _ in plan(WITH_RESEARCH, SEED)]
    assert names.index('researcher') < names.index('reviewer1') and names[:3] == ['owner', 'worker', 'researcher']


def test_a_reviewer_avoids_the_editor_and_the_researcher_and_never_inherits_their_login(monkeypatch):
    from agent_rocko import cli_route_spread as spread
    from .test_cli_route_spread import CLAUDE, CODEX, GROK, _capsule, choose
    monkeypatch.setattr(spread, 'cooling_left', lambda provider, model=None: 0)  # Source332a F2: asked per model.
    agents = [_capsule('edit', 'worker', 10, 'model-route:cli/claude', parent='p'),
              _capsule('research', 'worker', 20, 'model-route:cli/grok', parent='p')]
    assert choose(agents, role='reviewer', parent='p') is None  # Neither sibling's login: the default (Codex).
    # The researcher is on the default's login (Codex) and Grok is busy: inheriting Codex would clash, so the reviewer
    # takes a login that would queue (Grok), not the default.
    agents[1] = _capsule('research', 'worker', 20, parent='p')
    assert choose(agents, role='reviewer', parent='p', busy={GROK}) == 'model-route:cli/grok'
    assert choose(agents, role='reviewer', parent='q', busy={GROK}) == 'model-route:cli/claude'  # No sibling: spread.
    # Workers don't avoid reviewers: siblings are every agent ever made under a parent and most stay active, so
    # start_change orders the creates instead. A worker may take a sibling reviewer's login.
    agents.append(_capsule('rev', 'reviewer', 30, 'model-route:cli/grok', parent='p'))
    assert choose(agents, parent='p', busy={CLAUDE}, last={CODEX}) == 'model-route:cli/grok'


def test_what_create_workflow_would_refuse_is_refused_before_anything_is_made():
    from agent_rocko.start_change import _check
    from agent_rocko.workspace_commands import MAX_RUN_SECONDS
    from .test_start_change_generate_steps import WITH_GENERATE
    with pytest.raises(ValueError, match='reviewer assignment would be'):
        _check({**ARGS, 'goal': 'x' * 3900, 'research': QUESTION})
    _check({**ARGS, 'goal': 'x' * 3900})  # No reviewer: the editor's assignment is the goal, which fits.
    _check(WITH_RESEARCH)
    _check(WITH_GENERATE)
    slow = {**WITH_GENERATE, 'test_command': dict(WITH_GENERATE['test_command'], timeout_seconds=MAX_RUN_SECONDS),
            'generate': dict(WITH_GENERATE['generate'], timeout_seconds=60)}
    with pytest.raises(ValueError, match='timeouts together'):
        _check(slow)


def test_the_whole_chain_runs_with_research(tmp_path):
    calls = []
    _, _, outcome = _run(tmp_path, calls, arguments=WITH_RESEARCH, discovery=RESEARCH_DISCOVERY)
    assert outcome.result['status'] == 'started', outcome.result
    assert [s['step'] for s in outcome.result['steps_done']] == [
        'capture', 'owner', 'worker', 'researcher', 'reviewer1', 'workflow', 'run']
    sent = next(call for call in calls if call.get('action') == 'create_workflow')
    assert [w['workload_id'] for w in sent['workloads']] == ['research', 'edit', 'test', 'review1']
