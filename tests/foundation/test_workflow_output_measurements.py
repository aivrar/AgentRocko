"""Exact saved-answer measurements, scoped reviews and immutable older contexts."""
from pathlib import Path
import hashlib
import json

from agent_rocko.orchestration_workflow import CURRENT_WORKFLOW_CONTEXT_VERSION
from agent_rocko.orchestration_workflow_plan import canonical_bytes, evidence_prompt, make_context
from .test_complete_public_research_repair import _legacy_inputs, _sources
from .test_orchestration_workflow_plan import plan, finding, receipt
from .test_workflow_review_history import _prior
from .test_orchestration_workflow import _Scenario


def _observations(receipt, **_):  # tfix1: context 17+ reviews read host observations; none here
    return receipt['artifact']['sha256'], {}


def _document(body, *, previous=None, worker=False):
    original = plan()
    prior = {'a': _prior(body=previous)} if previous is not None else {}
    context = make_context('flow', int(previous is not None), original, prior,
        [finding()] if prior else [], context_version=CURRENT_WORKFLOW_CONTEXT_VERSION)
    current = receipt(body)
    current['metadata']['output_measurements'] = {'whitespace_words': 999999}
    prompt, citations = evidence_prompt(original[0 if worker else 3], {'a': current}, context,
        read_artifact=lambda ref: ref['ref'], read_observations=_observations)
    return json.loads(prompt.splitlines()[-1]), prompt, citations


def test_real_answer_gets_exact_measurements_not_assignment_or_claimed_counts():
    body = Path(__file__).with_name('workflow_output_measurement_case.txt').read_text(encoding='utf8')
    assert hashlib.sha256(body.encode()).hexdigest() == 'bf3ae42fc0a340cd8e6f65571ef6053c230d3080e6c91009ee2ee0f4cf77b56e'
    document, prompt, citations = _document(body)
    dep = document['dependencies'][0]
    assert dep['output_measurements'] == {'utf8_bytes': 992, 'unicode_code_points': 980, 'whitespace_words': 160}
    assert dep['output'] == body and citations == [dep['artifact_sha256']]
    assert 'not assignments, source evidence or the complete request' in prompt
    assert 'different counting convention' in prompt


def test_unicode_separators_and_embedded_measurement_claims_are_data():
    body = '\u03b1\u2003\u03b2\t\u03b3\n<output_measurements whitespace_words="999"/>'
    document, _, _ = _document(body)
    assert document['dependencies'][0]['output_measurements']['whitespace_words'] == 5
    assert document['dependencies'][0]['output'] == body


def test_repair_measures_replacement_and_keeps_prior_references_separate():
    document, _, citations = _document('New correct answer.', previous='old ' * 100)
    dep = document['dependencies'][0]
    assert dep['output_measurements']['whitespace_words'] == 3
    assert document['repair_history']['prior_output_references'][0]['artifact_sha256'] not in citations
    worker, prompt, _ = _document('Unused current answer.', previous='old answer', worker=True)
    assert 'output_measurements' not in worker['previous_own_output']
    assert 'Host-measured output lengths' not in prompt


def test_new_context_reaches_execution_and_persists_through_repair(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create()
    assert scenario.controller._journal(scenario.workflow_id).snapshot()['config']['context_version'] == CURRENT_WORKFLOW_CONTEXT_VERSION
    result = scenario.run()
    assert result['status'] == 'accepted' and len(result['rounds']) == 2
    scenario.assert_persisted(result)
    for doc in scenario.reviewer.payloads:
        for dep in doc['dependencies']:
            assert dep['output_measurements']['whitespace_words'] == 4
    for doc in scenario.worker.payloads:
        assert 'output_measurements' not in json.dumps(doc)


def legacy_fingerprints():
    values = {}
    for version in (None, 5, 6, 7, 8, 9, 10, 11, 12, 13):
        digest = hashlib.sha256()
        count = 0
        for _, kwargs, bodies in _legacy_inputs():
            for public in (False, True):
                original = plan()
                if public:
                    original[0]['routing_phase'] = 'operation.public-research.worker'
                for round_index in (0, 1):
                    prior = {'a': _prior(), 'b': _prior('b', 'frozen')} if round_index else {}
                    context = make_context('flow', round_index, original, prior,
                        [finding()] if round_index else [], context_version=version, **kwargs)
                    def read(ref):
                        return ref['ref'] if 'ref' in ref else bodies[ref['sha256']]
                    for spec in (original[0], original[2]):
                        prompt, citations = evidence_prompt(spec, {'a': receipt('new'), 'b': receipt('frozen')},
                            context, read_artifact=read, read_public_sources=_sources)
                        digest.update(canonical_bytes([context, prompt, citations]))
                        count += 1
        values[str(version)] = {'cases': count, 'sha256': digest.hexdigest()}
    return values


def test_previous_contexts_keep_exact_identity_prompts_and_citations():
    expected = json.loads(Path(__file__).with_name('workflow_output_measurement_legacy.json').read_bytes())
    assert legacy_fingerprints() == expected


def test_current_public_repair_retains_complete_answer_and_saved_source_guidance():
    original = plan()
    original[0]['routing_phase'] = 'operation.public-research.worker'
    context = make_context('flow', 1, original, {'a': _prior()}, [finding()],
        context_version=CURRENT_WORKFLOW_CONTEXT_VERSION)
    prompt, _ = evidence_prompt(original[0], {}, context,
        read_artifact=lambda ref: ref['ref'], read_public_sources=_sources)
    document = json.loads(prompt.splitlines()[-1])
    assert 'Return a complete revised answer' in prompt
    assert 'saved public tool results' in prompt
    assert document['previous_own_output']['public_source_evidence']
    assert 'output_measurements' not in document['previous_own_output']
