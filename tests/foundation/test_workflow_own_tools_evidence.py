"""An own-tools job saves only its two startup markers; reviewers read that honestly, nothing else passes."""
import hashlib
from types import SimpleNamespace

import pytest

from agent_rocko import nested_workflow_evidence, workflow_observation_evidence, workflow_public_source_evidence
from agent_rocko.orchestration_workflow_plan import evidence_prompt
from agent_rocko.recorded_model_identity import recorded_output_model_identity
from agent_rocko.workflow_evidence_verification import (
    OWN_TOOLS_UNATTESTED, STARTUP_MARKERS, WorkflowEvidenceUnverifiable, mediated_turn,
)
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_observation_evidence import scenario_with_observation

MARKERS = sorted(STARTUP_MARKERS)
UNEXPECTED = [
    MARKERS + ['harness.task_timeout'],
    MARKERS + ['mediated_model_turn.context_policy'],
    ['mediated_tool.completed'],
    MARKERS + ['mediated_model_turn.completed', 'mediated_model_turn.completed'],
]


def _rows(kinds):
    return [SimpleNamespace(event_type=kind, sequence=index) for index, kind in enumerate(kinds, 1)]


def _fabric(kinds):
    return SimpleNamespace(
        _operation_authority=lambda operation_id: SimpleNamespace(stream_id='operation/test'),
        event_store=SimpleNamespace(read_correlation=lambda stream, correlation, limit: _rows(kinds)),
        artifact_store=SimpleNamespace(put_bytes=lambda raw, media_type: SimpleNamespace(
            sha256=hashlib.sha256(raw).hexdigest())),
    )


def _receipt(phase):
    return {'role': 'worker', 'routing_phase': phase, 'operation_id': 'op', 'workload_id': 'wa',
            'capsule_id': 'cap', 'attempt': 1, 'model_result_sha256': '1' * 64, 'artifact': {'sha256': '2' * 64}}


def _observation(monkeypatch, kinds):
    monkeypatch.setattr(workflow_observation_evidence, '_output_record', lambda fabric, receipt, **_: (
        None, {'request_id': 'req-1', 'started_at_ns': 1, 'completed_at_ns': 2}, SimpleNamespace(event_hash='h')))
    return workflow_observation_evidence.observation_evidence(
        _fabric(kinds), _receipt('operation.application-service.worker'))[1]


def _public(monkeypatch, kinds):
    monkeypatch.setattr(workflow_public_source_evidence, '_output_record',
                        lambda fabric, receipt: (None, {'request_id': 'req-1'}, None))
    return workflow_public_source_evidence.public_source_evidence(
        _fabric(kinds), _receipt('operation.public-research.worker'))[1]


def _nested(monkeypatch, kinds):
    return nested_workflow_evidence._model_trace(_fabric(kinds), 'op', 'wa', 1, 'req-1', None)


READERS = [_observation, _public, _nested]


@pytest.mark.parametrize('read', READERS)
def test_startup_markers_without_a_final_are_reported_as_unattested_own_tools_work(monkeypatch, read):
    value = read(monkeypatch, MARKERS)
    assert value['coverage'] == OWN_TOOLS_UNATTESTED
    assert value.get('observations', value.get('sources', value.get('calls'))) == []
    assert read(monkeypatch, [])['coverage'] == 'no_ar_mediated_outcome'


@pytest.mark.parametrize('read', READERS)
@pytest.mark.parametrize('kinds', UNEXPECTED)
def test_any_other_shape_still_fails_closed_with_a_typed_error(monkeypatch, read, kinds):
    with pytest.raises(WorkflowEvidenceUnverifiable) as raised:
        read(monkeypatch, kinds)
    # The public cause is the class name alone (executor_error:WorkflowEvidenceUnverifiable).
    assert isinstance(raised.value, ValueError) and type(raised.value).__name__ == 'WorkflowEvidenceUnverifiable'


def test_shared_rule_returns_the_one_final_unchanged():
    final, coverage = mediated_turn(_rows(MARKERS + ['mediated_model_turn.completed']), 'x')
    assert final.event_type == 'mediated_model_turn.completed' and coverage is None


def test_reviewer_prompt_builds_for_an_own_tools_dependency(tmp_path, monkeypatch):
    scenario, _, _ = scenario_with_observation(tmp_path, monkeypatch)
    result = scenario.run()
    assert result['status'] == 'accepted', result
    entry, = scenario.controller._journal(scenario.workflow_id).snapshot()['rounds']
    receipt = result['outputs']['wa']
    reviewer = next(row for row in entry['context']['original_workloads'] if row['role'] == 'reviewer')
    read = scenario.fabric.event_store.read_correlation
    shape = {'kinds': MARKERS}

    def own_tools(*args, **options):
        # As saved for an own-tools CLI job: the composition's two markers, no completed turn.
        correlation = args[1] if len(args) > 1 else next(
            (value for value in options.values() if isinstance(value, str) and value.startswith('model-tools/')), '')
        if correlation.startswith('model-tools/'):
            return _rows(shape['kinds'])
        return read(*args, **options)

    monkeypatch.setattr(scenario.fabric.event_store, 'read_correlation', own_tools)
    controller = scenario.controller

    def build():
        return evidence_prompt(reviewer, {'wa': receipt}, entry['context'], read_artifact=controller._text_artifact,
                               read_public_sources=controller._public_source_evidence,
                               read_observations=controller._observation_evidence)

    prompt, hashes = build()
    digest, bundle = controller._observation_evidence(receipt, include_execution_deadline=True)
    assert bundle['coverage'] == OWN_TOOLS_UNATTESTED and bundle['tool_receipt_count'] == 0
    assert digest in hashes
    assert 'own_tools_job_unattested means that worker ran its own CLI tools' in str(prompt)
    shape['kinds'] = MARKERS + ['harness.task_timeout']
    with pytest.raises(WorkflowEvidenceUnverifiable):
        build()
    _clear(scenario.broker)


@pytest.mark.parametrize('requested, observed, model, basis', [
    ('gpt-6.1-terra', None, 'gpt-6.1-terra', 'requested'),
    ('gpt-6.1-terra', 'gpt-6.1-terra-0423', 'gpt-6.1-terra-0423', 'observed'),
    ('configured-default', None, None, None),
    ('', None, None, None),
])
def test_recorded_model_names_the_requested_model_only_as_requested(monkeypatch, requested, observed, model, basis):
    import agent_rocko.recorded_model_identity as recorded
    route = SimpleNamespace(provider_id='cli.codex', model=requested, model_key=None)
    monkeypatch.setattr(recorded, '_output_record', lambda fabric, receipt, **_: (
        route, {'observed_model': observed}, None))
    monkeypatch.setattr(recorded, '_reference', lambda event: {'event_hash': 'h'})
    identity = recorded_output_model_identity(None, {'model_result_sha256': '1' * 64}, observed_outputs={})
    assert identity['status'] == 'recorded'
    assert identity['observed_model'] == observed and identity['requested_model'] == requested
    assert (identity['model'], identity['model_basis']) == (model, basis)
