"""Use spare preview bytes without losing peer results or reading ungranted data."""
import json

import pytest

from .test_orchestration_workflow import _Scenario


def encoded(page):
    return len(json.dumps(page, ensure_ascii=False).encode('utf-8'))


def fixture(tmp_path, monkeypatch, texts):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    operation = scenario.run()['current_operation_id']
    fabric = scenario.fabric
    outputs = {name: {'artifact': fabric.artifact_store.put_text(text).as_dict()}
               for name, text in texts.items()}
    monkeypatch.setattr(fabric, '_outputs_from_events', lambda _events: outputs)
    return fabric, operation, outputs


def test_short_research_and_review_tails_fit_in_one_observation(tmp_path, monkeypatch):
    texts = {'research': 'a' * 2847, 'review': 'b' * 1707}
    fabric, operation, outputs = fixture(tmp_path, monkeypatch, texts)
    reads = []
    original = fabric.artifact_store.read
    hashes = {v['artifact']['sha256'] for v in outputs.values()}

    def read(artifact):
        if artifact.sha256 in hashes:
            reads.append(artifact.sha256)
        return original(artifact)

    monkeypatch.setattr(fabric.artifact_store, 'read', read)
    result = fabric.operation_with_output_pages(operation, principal_id='capsule/rocko')
    assert set(result['output_pages']) == set(texts)
    for name, page in result['output_pages'].items():
        assert page['content'] == texts[name] and page['complete']
        assert page['next_read'] is page['next_offset'] is None
        assert page['artifact'] == outputs[name]['artifact']
    assert sum(map(encoded, result['output_pages'].values())) <= 16000
    assert sorted(reads) == sorted(hashes), 'Extension must reuse the verified bytes'


@pytest.mark.parametrize('unit', ['a', '\U0001f680e\u0301', '\n"\\\x01'])
def test_extension_keeps_initial_peers_and_exact_unicode_continuation(tmp_path, monkeypatch, unit):
    texts = {f'task-{i:02}': unit * 9000 for i in range(12)}
    fabric, operation, outputs = fixture(tmp_path, monkeypatch, texts)
    initial = {}
    available = 16000
    for name in sorted(outputs)[:8]:
        page = fabric._operation_output_page(operation, name, outputs, offset=0, limit=2000)
        if encoded(page) > available:
            break
        initial[name] = page
        available -= encoded(page)
    result = fabric.operation_with_output_pages(operation, principal_id='capsule/rocko')
    pages = result['output_pages']
    assert list(pages) == list(initial) and result['output_pages_omitted'] == 12 - len(initial)
    assert sum(map(encoded, pages.values())) <= 16000
    assert sum(len(page['content']) for page in pages.values()) > sum(len(page['content']) for page in initial.values())
    for name, page in pages.items():
        assert page['content'].startswith(initial[name]['content'])
        assert page['artifact'] == initial[name]['artifact'] and not page['complete']
        next_read = page['next_read']['request']
        assert page['next_offset'] == len(page['content']) == next_read['offset']
        tail = fabric.operation_output(operation, name, principal_id='capsule/rocko',
                                       offset=next_read['offset'], limit=next_read['limit'])
        joined = page['content'] + tail['content']
        assert joined == texts[name][:len(joined)]


def test_permission_loss_during_verified_read_does_not_return_extended_output(tmp_path, monkeypatch):
    fabric, operation, outputs = fixture(tmp_path, monkeypatch, {'research': 'private' * 500})
    original = fabric.artifact_store.read
    read_hashes = []

    def revoked(**_kwargs):
        raise PermissionError('grant revoked')

    def read(artifact):
        value = original(artifact)
        if artifact.sha256 == outputs['research']['artifact']['sha256']:
            read_hashes.append(artifact.sha256)
            monkeypatch.setattr(fabric, 'require_capsule_permission', revoked)
        return value

    monkeypatch.setattr(fabric.artifact_store, 'read', read)
    denied = fabric.operation_with_output_pages(operation, principal_id='ungranted-reader')
    assert 'output_pages' not in denied and not read_hashes
    with pytest.raises(PermissionError, match='grant revoked'):
        fabric.operation_with_output_pages(operation, principal_id='capsule/rocko')
    assert len(read_hashes) == 1


def test_exact_byte_limit_can_complete_even_when_penultimate_slice_cannot(tmp_path, monkeypatch):
    fabric, operation, outputs = fixture(tmp_path, monkeypatch, {'research': 'a' * 15000})
    full = fabric._operation_output_page(operation, 'research', outputs, offset=0, limit=16000)
    length = 15000 + 16000 - encoded(full)
    outputs['research']['artifact'] = fabric.artifact_store.put_text('a' * length).as_dict()
    complete = fabric._operation_output_page(operation, 'research', outputs, offset=0, limit=16000)
    incomplete = fabric._operation_output_page(operation, 'research', outputs, offset=0, limit=length - 1)
    assert encoded(complete) == 16000 and encoded(incomplete) > 16000
    result = fabric.operation_with_output_pages(operation, principal_id='capsule/rocko')
    assert result['output_pages']['research'] == complete
