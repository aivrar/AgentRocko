"""New content is host-hashed before exact approval; preimages remain mandatory."""
from copy import deepcopy
import hashlib

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.harness_request_schemas import harness_request_schemas
from .test_production_behavioral_gate import authority as authority, change, propose


def _changes(content):
    return [change('src/agent_rocko/value.py', content),
            change('src/agent_rocko/self_build_tests/test_value.py',
                   'def test_value():\n    assert 1 + 1 == 2\n')]


@pytest.mark.parametrize('content', ['VALUE = 1\n', '# caf\u00e9\r\nVALUE = "\U0001f680"\r\n'])
def test_host_hash_matches_explicit_proposal_without_mutating_input(authority, content):
    explicit = _changes(content)
    expected = propose(authority, explicit)
    implicit = [{k: v for k, v in item.items() if k != 'expected_after_sha256'} for item in explicit]
    before = deepcopy(implicit)
    observed = propose(authority, implicit)
    assert observed == expected
    assert implicit == before
    assert observed['approval_required'] is True
    owner, _ = authority
    assert not (owner.source_root / implicit[0]['path']).exists()
    for item in observed['proposal']['arguments']['changes']:
        assert item['expected_after_sha256'] == hashlib.sha256(item['after_content'].encode('utf-8')).hexdigest()


@pytest.mark.parametrize('digest', ['0' * 64, 'invented', None])
def test_supplied_after_hash_is_never_replaced(authority, digest):
    changes = _changes('VALUE = 1\n')
    changes[0]['expected_after_sha256'] = digest
    with pytest.raises((ValueError, TypeError)):
        propose(authority, changes)


@pytest.mark.parametrize('before_hash', [None, '0' * 64])
def test_host_hash_does_not_relax_replacement_preimage(authority, before_hash):
    owner, _ = authority
    changes = _changes('VALUE = 2\n')
    (owner.source_root / changes[0]['path']).write_text('VALUE = 1\n', encoding='utf-8')
    changes[0].update(action='replace')
    changes[0].pop('expected_after_sha256')
    if before_hash is not None:
        changes[0]['expected_before_sha256'] = before_hash
    with pytest.raises(ValueError):
        propose(authority, changes)
    assert (owner.source_root / changes[0]['path']).read_text() == 'VALUE = 1\n'


def test_host_hashed_replace_and_exact_approval_still_bind_content(authority):
    owner, _ = authority
    changes = _changes('VALUE = 2\n')
    path = owner.source_root / changes[0]['path']
    path.write_bytes(b'VALUE = 1\n')
    changes[0].update(action='replace', expected_before_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    changes[0].pop('expected_after_sha256')
    observed = propose(authority, changes)
    class NoAdmission:
        def admit(self, *args, **kwargs):
            raise AssertionError('Changed proposal reached resource admission')
    owner.resource_broker = NoAdmission()
    altered = deepcopy(observed['proposal'])
    altered['arguments']['changes'][0]['after_content'] = 'VALUE = 3\n'
    with pytest.raises(ValueError, match='approval hash differs'):
        owner.prepare(altered, expected_request_sha256=observed['request_sha256'],
                      approval_id='proposal-hash-check', approved_by='test-reviewer')
    assert path.read_bytes() == b'VALUE = 1\n'


def test_proposal_rejects_add_over_existing_file_before_approval(authority):
    owner, _ = authority
    changes = _changes('VALUE = 2\n')
    target = owner.source_root / changes[0]['path']
    target.write_bytes(b'VALUE = 1\n')
    with pytest.raises(ValueError, match='add target already exists'):
        propose(authority, changes)
    assert target.read_bytes() == b'VALUE = 1\n'


def test_propose_schema_allows_derivation_but_prepare_requires_sealed_hash(authority):
    changes = _changes('VALUE = 1\n')
    for item in changes:
        item.pop('expected_after_sha256')
    owner, assessment = authority
    request = {'action': 'propose', 'operation_id': 'operation-fixture',
               'proposer_capsule_id': 'rocko', 'gap_assessment_sha256': assessment, 'changes': changes}
    validator = Draft202012Validator(harness_request_schemas()['self-build-request.schema.json'])
    validator.validate(request)
    observed = propose(authority, changes)
    prepare = {'action': 'prepare', 'proposal': observed['proposal'],
               'expected_request_sha256': observed['request_sha256'], 'approval_id': 'hash-approval'}
    validator.validate(prepare)
    prepare['proposal']['arguments']['changes'][0].pop('expected_after_sha256')
    assert not validator.is_valid(prepare)


@pytest.mark.parametrize('mutation', ['missing_content', 'unknown_field', 'byte_budget'])
def test_proposal_validation_stays_bounded_and_closed(authority, mutation):
    changes = _changes('VALUE = 1\n')
    changes[0].pop('expected_after_sha256')
    if mutation == 'missing_content':
        changes[0].pop('after_content')
    elif mutation == 'unknown_field':
        changes[0]['approved_by'] = 'invented'
    else:
        changes[0]['after_content'] = '#' + '\U0001f680' * 9000
    with pytest.raises((ValueError, TypeError)):
        propose(authority, changes)
