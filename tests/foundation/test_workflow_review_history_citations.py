"""Current citations win over historical references; saved v5 stays reproducible."""
import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko.nested_workflow_evidence import receipt_binding
from agent_rocko.orchestration_review import parse_workflow_review
from agent_rocko.orchestration_workflow_plan import canonical_bytes, evidence_prompt, make_context
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_plan import finding, plan, receipt
from .test_workflow_review_history import _legacy_inputs, _prior, _ref


def test_saved_v5_optional_contexts_remain_byte_identical():
    rows = []
    for label, kwargs, bodies in _legacy_inputs():
        context = make_context('flow', 1, plan(), {'a': _prior(), 'b': _prior('b', 'frozen')},
                               [finding()], context_version=5, **kwargs)

        def read(ref):
            return ref['ref'] if 'ref' in ref else bodies[ref['sha256']]

        for spec in (plan()[0], plan()[2]):
            prompt, hashes = evidence_prompt(spec, {'a': receipt('new')}, context, read_artifact=read)
            rows.append(dict(case=label, role=spec['role'], context_sha256=context['plan_sha256'],
                             prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(), citations=hashes))
    assert rows == json.loads(Path(__file__).with_name('workflow_review_history_v5.json').read_bytes())


@pytest.mark.parametrize('version', [6, 8])
@pytest.mark.parametrize('case', ['partial', 'steering', 'same_hash', 'cross_dependency', 'project', 'lifecycle'])
def test_history_never_conflicts_with_any_required_current_citation(case, version):
    prior = {'a': _prior(), 'b': _prior('b', 'frozen')}
    current = {'a': receipt('new')}
    findings = [finding()]
    kwargs, bodies = {}, {}
    if case == 'steering':
        current, findings = {}, []
    elif case == 'same_hash':
        current = {'a': receipt('old')}
    elif case == 'cross_dependency':
        current = {'a': receipt('new'), 'b': receipt('old')}
    elif case == 'project':
        _, options, bodies = list(_legacy_inputs())[1]
        kwargs = {'project_evidence': options['project_evidence']}
        prior['a'] = _prior(body=bodies[kwargs['project_evidence']['artifact']['sha256']])
    elif case == 'lifecycle':
        # Use a real bound canonical lifecycle artifact, not a patched reader.
        nested = dict(suspension_evidence_sha256='c' * 64, child_completion={},
                      continuation_completed={}, continuation_operation_id='continued')
        output = dict(_prior(body='new'), routing_phase='default', nested_return=nested)
        value = dict(schema_version=1, instruction_authority=False, binding=receipt_binding(output),
                     first_segment={}, wait={}, child_workflow={}, continuation={}, coverage='fixture')
        raw = canonical_bytes(value).decode()
        artifact = _ref(raw, 'application/json')
        output['nested_return']['evidence'] = artifact
        bodies[artifact['sha256']] = raw
        current = {'a': output}
        prior['b'] = _prior('b', raw)
    context = make_context('flow', 1, plan(), prior, findings, context_version=version, **kwargs)
    reads = []

    def read(ref):
        reads.append(ref['sha256'])
        return ref['ref'] if 'ref' in ref else bodies[ref['sha256']]

    prompt, hashes = evidence_prompt(plan()[2], current, context, read_artifact=read)
    payload = json.loads(prompt.splitlines()[-1])
    history = payload.get('repair_history')
    if case == 'steering':
        assert history is None
    else:
        assert history['blocking_findings'] == findings
        refs = history['prior_output_references']
        assert not set(hashes) & {ref['artifact_sha256'] for ref in refs}
        assert 'Cite every required current dependency/native-project hash exactly once' in prompt
        # Historical-only output bodies are not fetched to show the reference.
        assert not {ref['artifact_sha256'] for ref in refs} & set(reads)
    expected = [row['artifact_sha256'] for row in payload['dependencies']]
    if kwargs:
        expected.append(kwargs['project_evidence']['artifact']['sha256'])
    assert hashes == list(dict.fromkeys(expected))
    verdict = dict(schema_version=2, plan_sha256=context['plan_sha256'], verdict='approved',
                   summary='Current record checked.', evidence_sha256=hashes, blocking_findings=[], suggested_tasks=[])
    assert parse_workflow_review(json.dumps(verdict), hashes, plan_sha256=context['plan_sha256'],
                                 worker_ids=['a', 'b'])['verdict'] == 'approved'
    verdict['evidence_sha256'] = hashes[:-1]
    with pytest.raises(ValueError):
        parse_workflow_review(json.dumps(verdict), hashes, plan_sha256=context['plan_sha256'], worker_ids=['a', 'b'])


def test_saved_v5_durable_workflow_keeps_version_on_replay_and_repair(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path)
    journal = scenario.controller._journal(scenario.workflow_id)
    create = journal.create

    def v5_create(config, **kwargs):
        return create({**config, 'context_version': 5}, **kwargs)

    monkeypatch.setattr(journal, 'create', v5_create)
    lookup = scenario.controller._journal
    monkeypatch.setattr(scenario.controller, '_journal',
                        lambda wid: journal if wid == scenario.workflow_id else lookup(wid))
    scenario.create()
    original = journal.snapshot()['config']
    monkeypatch.setattr(journal, 'create', create)
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    assert journal.snapshot()['config'] == original
    assert all(row['context']['schema_version'] == 5 for row in journal.snapshot()['rounds'])
