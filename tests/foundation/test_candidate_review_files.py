"""Candidate reviews inspect exact text, with bounded pages and no ambient paths."""
import hashlib
from pathlib import Path

import pytest

from agent_rocko.self_build_workspace import SelfBuildWorkspaceIntegrityError
from .test_production_behavioral_gate import authority as authority
from .test_self_build_workspace import _plan, _sbom


@pytest.fixture
def candidate(authority):
    owner, _ = authority
    # The tiny proposal fixture has empty policy roots; an assembled tree must
    # contain each declared source root, as the real production tree does.
    for relative in ('config/fixture.json', 'contracts/fixture.json', 'engines/fixture.txt',
                     'native/windows_guardian/src/fixture.rs'):
        (owner.source_root / relative).write_text('{}\n')
    root = owner.source_root / 'src/app'
    root.mkdir()
    (root / 'main.py').write_bytes(b"VALUE = 'old'\n")
    (root / 'remove.py').write_bytes(b'REMOVE = True\n')
    after = '# caf\u00e9\r\nVALUE = "\U0001f680"\r\n'
    plan, replacement, added, lock = _plan(owner.assembler, replacement=after.encode())
    build = owner.assembler.assemble_and_seal(plan,
        content_by_path={'src/app/main.py': replacement, 'src/app/feature.py': added},
        sbom=_sbom(lock), sealed_at_ns=2_000_000_000)
    owner._write_journal(dict(candidate_id=build.candidate_id, prepared={'candidate_plan': plan.as_dict()}))
    return owner, build, after


def test_candidate_review_pages_preserve_unicode_and_exact_before_and_after(candidate):
    owner, build, expected = candidate
    parts, offset = [], 0
    while True:
        page = owner.candidate_file(build.candidate_id, path='src/app/main.py', offset=offset, limit=5)
        assert page['sha256'] == hashlib.sha256(expected.encode()).hexdigest()
        assert page['exists'] and page['total_characters'] == len(expected)
        parts.append(page['content'])
        if page['complete']:
            assert page['next_offset'] is None
            break
        assert page['next_offset'] > offset
        offset = page['next_offset']
    assert ''.join(parts) == expected
    before = owner.candidate_file(build.candidate_id, path='src/app/main.py', side='before')
    assert before['content'] == "VALUE = 'old'\n"
    for path, absent_side in [('src/app/feature.py', 'before'), ('src/app/remove.py', 'after')]:
        absent = owner.candidate_file(build.candidate_id, path=path, side=absent_side)
        assert not absent['exists'] and absent['sha256'] is None and absent['content'] == ''


def test_a_candidate_sealed_before_the_source_boundary_grew_says_to_prepare_a_new_one(candidate):
    # Source150, from P135N: Rocko retried P135M's candidate three times; the refusal said only that a path was missing.
    from dataclasses import replace
    owner, build, _ = candidate
    owner.assembler.verify_build(build)  # Sealed under the current boundary, it verifies.
    policy = owner.assembler.policy
    owner.assembler.policy = replace(policy, source_paths=policy.source_paths + ('native/windows_guardian/later.rs',))
    with pytest.raises(SelfBuildWorkspaceIntegrityError, match=r'^this candidate was sealed before the self-build '
                       r'source boundary included native/windows_guardian/later\.rs, so it can never install\. '
                       r'Prepare a new candidate with the same changes'):
        owner.assembler.verify_build(build)


def test_a_path_outside_the_candidate_names_the_files_that_are_in_it(candidate):
    # G7 (Source148): P135L's reviewer asked three times for a path the candidate did not hold.
    owner, build, _ = candidate
    with pytest.raises(ValueError, match=r'outside the sealed candidate manifest; files with that name in it: '
                                         r'src/app/main\.py$'):
        owner.candidate_file(build.candidate_id, path='app/main.py')
    with pytest.raises(ValueError, match=r'outside the sealed candidate manifest; paths are repository-relative'):
        owner.candidate_file(build.candidate_id, path='src/app/unknown_name.py')


@pytest.mark.parametrize('arguments', [
    {'path': '../outside.py'}, {'path': 'src/app/unlisted.py'}, {'path': 'src/app/main.py', 'side': 'both'},
    {'path': 'src/app/main.py', 'offset': -1}, {'path': 'src/app/main.py', 'offset': True},
    {'path': 'src/app/main.py', 'offset': 10**9}, {'path': 'src/app/main.py', 'limit': 0},
    {'path': 'src/app/main.py', 'limit': 16385}, {'path': 'src/app/main.py', 'limit': True},
])
def test_candidate_file_rejects_unlisted_paths_and_invalid_pages(candidate, arguments):
    owner, build, _ = candidate
    with pytest.raises(ValueError):
        owner.candidate_file(build.candidate_id, **arguments)


@pytest.mark.parametrize('side', ['before', 'after'])
def test_candidate_file_rejects_changed_bytes(candidate, side):
    owner, build, _ = candidate
    root = owner.source_root if side == 'before' else Path(build.immutable_path)
    target = root / 'src/app/main.py'
    if side == 'after':
        target.chmod(0o600)
    target.write_bytes(b'# changed after candidate preparation\n')
    with pytest.raises(SelfBuildWorkspaceIntegrityError):
        owner.candidate_file(build.candidate_id, path='src/app/main.py', side=side)


def test_review_reads_unchanged_context_from_sealed_tree_after_live_source_changes(candidate):
    owner, build, _ = candidate
    path = 'config/fixture.json'
    (owner.source_root / path).write_text('live workspace changed\n')
    page = owner.candidate_file(build.candidate_id, path=path, limit=2)
    assert page['content'] == '{}'
    assert page['sha256'] == hashlib.sha256(b'{}\n').hexdigest()
    assert page['next_offset'] == 2 and page['exists']
    last = owner.candidate_file(build.candidate_id, path=path, offset=page['next_offset'])
    assert last['content'] == '\n' and last['complete']
    with pytest.raises(ValueError, match='side=after'):
        owner.candidate_file(build.candidate_id, path=path, side='before')


def test_review_search_is_literal_bounded_and_sealed(candidate):
    owner, build, expected = candidate
    first = owner.candidate_search(build.candidate_id, path='src/app/main.py',
                                   query='\r\n', limit=1)
    assert first['sha256'] == hashlib.sha256(expected.encode()).hexdigest()
    assert [row['offset'] for row in first['matches']] == [6]
    assert first['next_offset'] == 7 and not first['complete']
    second = owner.candidate_search(build.candidate_id, path='src/app/main.py',
                                    query='\r\n', offset=first['next_offset'], limit=1)
    assert len(second['matches']) == 1 and second['complete'] and second['next_offset'] is None
    assert owner.candidate_search(build.candidate_id, path='src/app/main.py',
                                  query='value')['matches'] == []

    path = 'config/fixture.json'
    (owner.source_root / path).write_text('changed outside the sealed candidate\n')
    context = owner.candidate_search(build.candidate_id, path=path, query='{}')
    assert context['matches'][0]['excerpt'] == '{}\n'
    assert context['sha256'] == hashlib.sha256(b'{}\n').hexdigest()
    with pytest.raises(ValueError, match='side=after'):
        owner.candidate_search(build.candidate_id, path=path, query='{}', side='before')


@pytest.mark.parametrize('arguments', [
    {'query': ''}, {'query': '\x00'}, {'query': 'x' * 257},
    {'query': 'x', 'offset': True}, {'query': 'x', 'limit': 21},
    {'query': 'x', 'path': 'src/app/unlisted.py'},
])
def test_review_search_rejects_invalid_or_unmanifested_input(candidate, arguments):
    owner, build, _ = candidate
    request = {'path': 'src/app/main.py', **arguments}
    with pytest.raises(ValueError):
        owner.candidate_search(build.candidate_id, **request)


@pytest.mark.parametrize('mutation', ['bytes', 'symlink', 'unlisted'])
def test_review_context_rejects_tampered_or_unmanifested_files(candidate, mutation):
    owner, build, _ = candidate
    path = 'config/fixture.json'
    target = Path(build.immutable_path) / path
    if mutation == 'bytes':
        target.chmod(0o600)
        target.write_text('tampered\n')
    elif mutation == 'symlink':
        target.parent.chmod(0o700)
        target.unlink()
        target.symlink_to(owner.source_root / path)
    else:
        path = 'config/unlisted.json'
        (Path(build.immutable_path) / 'config').chmod(0o700)
        (Path(build.immutable_path) / path).write_text('{}\n')
    with pytest.raises((SelfBuildWorkspaceIntegrityError, ValueError)):
        owner.candidate_file(build.candidate_id, path=path)


def test_oversized_candidate_journal_is_rejected_without_an_unbounded_read(authority, monkeypatch):
    owner, _ = authority
    path = owner._journal_path('oversized-candidate')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b' ' * 1024)
    monkeypatch.setattr('agent_rocko.production_self_build.MAX_PRODUCTION_SELF_BUILD_JOURNAL_BYTES', 128)
    def unbounded(_path):
        raise AssertionError('Candidate journal used an unbounded read')
    monkeypatch.setattr(Path, 'read_bytes', unbounded)
    with pytest.raises(ValueError, match='max_bytes'):
        owner._read_journal('oversized-candidate')
