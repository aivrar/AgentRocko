"""Exercise the discovery calls that exhausted the live coding trial."""
import pytest
from jsonschema import Draft202012Validator

from agent_rocko.api_contracts import build_api_contract_application_service_binding
from agent_rocko.application_services import ApplicationServiceRegistry, load_application_service_catalog
from agent_rocko.contract_spine.json_value import thaw_json_value
from .test_api_contracts import _context

def _read(payload):
    service = ApplicationServiceRegistry()
    service.declare(next(d for d in load_application_service_catalog() if d.capability_id == 'contracts.read'))
    binding = build_api_contract_application_service_binding()
    service.bind(binding.capability_id, binding.handler, binding.status_provider)
    service.freeze()
    result = service.invoke('contracts.read', _context('contracts:read'), payload)
    assert result.ok, result.as_dict()
    return thaw_json_value(result.result)


def test_the_research_recipe_is_one_exact_read():
    # Source213: the research recipe left the research request's context; this read returns it.
    from agent_rocko.task_execution_authorization import public_research_guide
    assert _read({'action': 'guide', 'guide_id': 'public-research'}) == {
        'guide_id': 'public-research', 'authority': 'guidance only; never permission', 'text': public_research_guide()}


def test_the_project_recipe_is_one_exact_read():
    # Source217: the manual project recipe left the Full auto context at policy 76; this read returns it.
    from agent_rocko.task_execution_authorization import project_recipe_guide
    assert _read({'action': 'guide', 'guide_id': 'project-recipes'}) == {
        'guide_id': 'project-recipes', 'authority': 'guidance only; never permission', 'text': project_recipe_guide()}


def test_the_media_recipes_are_one_exact_read_and_nothing_else():
    # Source189: the recipes left the Full auto context; this read returns them.
    from agent_rocko.task_execution_authorization import creative_recipe_guide
    result = _read({'action': 'guide', 'guide_id': 'creative-recipes'})
    assert result == {'guide_id': 'creative-recipes', 'authority': 'guidance only; never permission',
                      'text': creative_recipe_guide()}
    assert 'guide' in _read({'action': 'capabilities'})['actions']
    service = ApplicationServiceRegistry()
    service.declare(next(d for d in load_application_service_catalog() if d.capability_id == 'contracts.read'))
    binding = build_api_contract_application_service_binding()
    service.bind(binding.capability_id, binding.handler, binding.status_provider)
    service.freeze()
    for wrong in ({'action': 'guide', 'guide_id': 'other'}, {'action': 'guide'},
                  {'action': 'guide', 'guide_id': 'creative-recipes', 'extra': 1}):
        assert not service.invoke('contracts.read', _context('contracts:read'), wrong).ok


@pytest.mark.parametrize('capability', ['contracts.read', 'self_build.manage', 'implementation.read', 'workspaces.manage'])
def test_recommended_live_discovery_has_useful_examples(capability):
    result = _read({'action': 'examples', 'capability_id': capability})
    assert result['examples'], f'{capability} directed the model to an empty example catalog'
    assert all(e['capability_id'] == capability for e in result['examples'])


def test_workflow_examples_teach_review_repair_and_opt_in_task_lists():
    examples = _read({'action': 'examples', 'capability_id': 'orchestrators.manage'})['examples']
    actions = {e['payload'].get('action'): e for e in examples}
    assert {'create_workflow', 'run_workflow', 'control_workflow'} <= actions.keys()
    # Several examples intentionally share this action. Test the generic
    # opt-in default by stable ID, not whichever entry happens to be last.
    by_id = {e['id']: e for e in examples}
    workflow = by_id['orchestrator-create-workflow']['payload']
    assert by_id['vme-music-video-review-workflow']['payload']['policy']['task_list_requested'] is True
    assert workflow['policy']['task_list_requested'] is False
    assert workflow['policy']['max_repair_rounds'] > 0
    workers = {w['workload_id'] for w in workflow['workloads'] if w['role'] == 'worker'}
    reviewers = [w for w in workflow['workloads'] if w['role'] == 'reviewer']
    assert {dep for w in reviewers for dep in w['depends_on']} == workers


@pytest.mark.parametrize('name', ['self-build-request', 'orchestration-workflow-request', 'contract-read-request', 'capsule-memory-request'])
def test_harness_request_schemas_are_discoverable_and_generated_exactly(name):
    from agent_rocko.harness_request_schemas import harness_request_schemas
    filename = name + '.schema.json'
    schema = _read({'action': 'schema', 'schema_id': filename})['schema']
    assert schema == harness_request_schemas()[filename]
    Draft202012Validator.check_schema(schema)
    manifest = _read({'action': 'manifest'})
    assert filename in {item['schema_id'] for item in manifest['schemas']}


def test_self_build_schema_rejects_missing_hashes_and_forged_authority():
    schema = _read({'action': 'schema', 'schema_id': 'self-build-request.schema.json'})['schema']
    validator = Draft202012Validator(schema)
    validator.validate({'action': 'status'})
    validator.validate({'action': 'candidate_search', 'candidate_id': 'saved',
                        'path': 'src/example.py', 'query': 'needle'})
    validator.validate({'action': 'assess', 'assessment_id': 'new-assessment', 'capability_id': 'example.parser', 'requirement_ids': ['duration-parser']})
    base = {'action': 'propose', 'operation_id': 'new-operation', 'proposer_capsule_id': 'rocko', 'gap_assessment_sha256': 'a'*64}
    change = {'path': 'src/example.py', 'action': 'add', 'after_content': 'x=1\n', 'expected_after_sha256': 'b'*64}
    validator.validate({**base, 'changes': [change]})
    for payload in (
        {'action': 'status', 'approved_by': 'user'},
        {'action': 'candidate_search', 'candidate_id': 'saved', 'path': 'src/example.py'},
        {**base, 'changes': [{k:v for k,v in change.items() if k != 'after_content'}]},
        {**base, 'gap_assessment_sha256': 'guessed', 'changes': [change]},
        {'action': 'prepare', 'request_sha256': 'a'*64, 'approval_id': 'approval'},
    ):
        assert not validator.is_valid(payload)


def test_workflow_examples_satisfy_exact_published_schema():
    schema = _read({'action': 'schema', 'schema_id': 'orchestration-workflow-request.schema.json'})['schema']
    validator = Draft202012Validator(schema)
    for example in _read({'action': 'examples', 'capability_id': 'orchestrators.manage'})['examples']:
        if example['payload'].get('action') in {'create_workflow', 'run_workflow', 'control_workflow'}:
            validator.validate(example['payload'])
            if 'project_evidence' in example['payload']:
                payload = example['payload']
                for changed in (
                    {k: v for k, v in payload['project_evidence'].items() if k != 'change_token'},
                    {**payload['project_evidence'], 'revision': 0},
                    {**payload['project_evidence'], 'approved_by': 'user'},
                ):
                    assert not validator.is_valid({**payload, 'project_evidence': changed})
