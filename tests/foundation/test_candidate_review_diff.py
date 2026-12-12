"""Exact review deltas preserve sealed identity without unbounded line matching."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from agent_rocko.self_build_workspace import SelfBuildWorkspaceIntegrityError
from .test_candidate_review_files import candidate as candidate
from .test_production_behavioral_gate import authority as authority
from .test_self_build_workspace import _plan, _sbom


@pytest.mark.parametrize('after', ['# plain source\n' * 2000, '\U0001f680' * 17000, '\x00' * 17000])
def test_large_review_pages_preserve_every_character_within_tool_byte_limit(authority, after):
    from agent_rocko.mediated_application_services import _bounded_tool_result
    owner, _ = authority
    for relative in ('config/fixture.json', 'contracts/fixture.json', 'engines/fixture.txt',
                     'native/windows_guardian/src/fixture.rs'):
        (owner.source_root / relative).write_text('{}\n')
    root = owner.source_root / 'src/app'
    root.mkdir()
    (root / 'main.py').write_bytes(b"VALUE = 'old'\n")
    (root / 'remove.py').write_bytes(b'REMOVE = True\n')
    plan, replacement, added, lock = _plan(owner.assembler, replacement=after.encode())
    build = owner.assembler.assemble_and_seal(plan,
        content_by_path={'src/app/main.py': replacement, 'src/app/feature.py': added},
        sbom=_sbom(lock), sealed_at_ns=2_000_000_000)
    owner._write_journal(dict(candidate_id=build.candidate_id, prepared={'candidate_plan': plan.as_dict()}))
    for action in ('candidate_file', 'candidate_diff'):
        read = getattr(owner, action)
        default = read(build.candidate_id, path='src/app/main.py')
        assert len(default['content']) == 2048
        parts, offset = [], 0
        while True:
            page = read(build.candidate_id, path='src/app/main.py', offset=offset, limit=16384)
            assert len(json.dumps(page['content'], ensure_ascii=False).encode()) <= 32 * 1024
            envelope = dict(ok=True, status=200, result=page)
            assert _bounded_tool_result(envelope) == envelope
            assert 0 < len(page['content']) <= 16384
            if offset == 0 and after.startswith('# plain'):
                assert len(page['content']) == 16384
            parts.append(page['content'])
            if page['complete']:
                assert page['next_offset'] is None
                break
            assert page['next_offset'] == offset + len(page['content'])
            offset = page['next_offset']
        text = ''.join(parts)
        assert len(text) == page['total_characters']
        if action == 'candidate_file':
            assert text == after
            assert hashlib.sha256(text.encode()).hexdigest() == page['sha256']
        else:
            assert hashlib.sha256(text.encode()).hexdigest() == page['diff_sha256']


def test_diff_pages_preserve_unicode_line_endings_and_hashes(candidate):
    owner, build, after = candidate
    parts, offset = [], 0
    while True:
        page = owner.candidate_diff(build.candidate_id, path='src/app/main.py', offset=offset, limit=7)
        assert page['plan_sha256'] == build.plan_sha256
        assert page['before_sha256'] == hashlib.sha256(b"VALUE = 'old'\n").hexdigest()
        assert page['after_sha256'] == hashlib.sha256(after.encode()).hexdigest()
        assert page['format'] == 'unified-diff-v1'
        parts.append(page['content'])
        if page['complete']:
            assert page['next_offset'] is None
            break
        assert page['next_offset'] > offset
        offset = page['next_offset']
    text = ''.join(parts)
    assert text == ('--- a/src/app/main.py\n+++ b/src/app/main.py\n@@ -1 +1,2 @@\n'
                    "-VALUE = 'old'\n+# caf\u00e9\r\n+VALUE = \"\U0001f680\"\r\n")
    assert hashlib.sha256(text.encode()).hexdigest() == page['diff_sha256']


@pytest.mark.parametrize('path,action,absent,expected', [
    ('src/app/feature.py', 'add', 'before_sha256', "+FEATURE = 'bounded'\n"),
    ('src/app/remove.py', 'delete', 'after_sha256', '-REMOVE = True\n'),
])
def test_diff_covers_add_and_delete(candidate, path, action, absent, expected):
    owner, build, _ = candidate
    page = owner.candidate_diff(build.candidate_id, path=path)
    assert page['action'] == action and page[absent] is None
    assert '/dev/null\n' in page['content'] and expected in page['content']
    assert page['complete']


@pytest.mark.parametrize('arguments', [
    {'path': '../outside.py'}, {'path': 'pyproject.toml'},
    {'path': 'src/app/main.py', 'offset': -1}, {'path': 'src/app/main.py', 'offset': True},
    {'path': 'src/app/main.py', 'offset': 10**9}, {'path': 'src/app/main.py', 'limit': 0},
    {'path': 'src/app/main.py', 'limit': 16385}, {'path': 'src/app/main.py', 'limit': True},
])
def test_diff_rejects_unlisted_paths_and_invalid_pages(candidate, arguments):
    owner, build, _ = candidate
    with pytest.raises(ValueError):
        owner.candidate_diff(build.candidate_id, **arguments)


@pytest.mark.parametrize('side', ['before', 'after'])
def test_diff_rejects_changed_source_or_sealed_file(candidate, side):
    owner, build, _ = candidate
    root = owner.source_root if side == 'before' else Path(build.immutable_path)
    target = root / 'src/app/main.py'
    if side == 'after':
        target.chmod(0o600)
    target.write_bytes(b'not the reviewed file\n')
    with pytest.raises(SelfBuildWorkspaceIntegrityError):
        owner.candidate_diff(build.candidate_id, path='src/app/main.py')


@pytest.mark.parametrize('bound', ['MAX_CANDIDATE_DIFF_FILE_BYTES', 'MAX_CANDIDATE_DIFF_FILE_LINES'])
def test_diff_refuses_oversized_comparison_before_line_matching(candidate, monkeypatch, bound):
    import agent_rocko.production_self_build as module
    owner, build, _ = candidate
    monkeypatch.setattr(module, bound, 1)
    def unexpected(*args, **kwargs):
        raise AssertionError('Oversized inputs reached diff matching')
    monkeypatch.setattr(module.difflib, 'unified_diff', unexpected)
    with pytest.raises(ValueError, match='use candidate_file pages'):
        owner.candidate_diff(build.candidate_id, path='src/app/main.py')
    assert owner.candidate_file(build.candidate_id, path='src/app/main.py')['exists']


def test_diff_keeps_disjoint_changes_and_missing_final_newline(authority):
    owner, _ = authority
    for relative in ('config/fixture.json', 'contracts/fixture.json', 'engines/fixture.txt',
                     'native/windows_guardian/src/fixture.rs'):
        (owner.source_root / relative).write_text('{}\n')
    root = owner.source_root / 'src/app'
    root.mkdir()
    before = ''.join(f'line_{n} = {n}\n' for n in range(100)).encode()
    after = before.replace(b'line_5 = 5', b'line_5 = 500').rstrip(b'\n')
    (root / 'main.py').write_bytes(before)
    (root / 'remove.py').write_bytes(b'REMOVE = True\n')
    plan, replacement, added, lock = _plan(owner.assembler, replacement=after)
    changes = tuple(replace(row, before_sha256=hashlib.sha256(before).hexdigest())
                    if row.path == 'src/app/main.py' else row for row in plan.changes)
    plan = replace(plan, changes=changes)
    build = owner.assembler.assemble_and_seal(plan,
        content_by_path={'src/app/main.py': replacement, 'src/app/feature.py': added},
        sbom=_sbom(lock), sealed_at_ns=2_000_000_000)
    owner._write_journal(dict(candidate_id=build.candidate_id, prepared={'candidate_plan': plan.as_dict()}))
    page = owner.candidate_diff(build.candidate_id, path='src/app/main.py', limit=4096)
    assert page['complete']
    assert '-line_5 = 5\n+line_5 = 500\n' in page['content']
    assert '-line_99 = 99\n+line_99 = 99\n\\ No newline at end of file\n' in page['content']
    assert 'line_50' not in page['content']
    assert page['total_characters'] < len(before + after) // 2


def test_ui_sized_source_returns_only_exact_changed_regions(authority):
    owner, _ = authority
    for relative in ('config/fixture.json', 'contracts/fixture.json', 'engines/fixture.txt',
                     'native/windows_guardian/src/fixture.rs'):
        (owner.source_root / relative).write_text('{}\n', encoding='utf-8')
    root = owner.source_root / 'src/app'
    root.mkdir()
    before = ''.join(f'const item_{n:05d} = "stable source row";\n' for n in range(11000)).encode()
    after = before.replace(b'item_02500 = "stable source row"', b'item_02500 = "updated source row"')
    after = after.replace(b'item_09000 = "stable source row"', b'item_09000 = "another update"')
    assert 128 * 1024 < len(before) < 512 * 1024
    (root / 'main.py').write_bytes(before)
    (root / 'remove.py').write_bytes(b'REMOVE = True\n')
    plan, replacement, added, lock = _plan(owner.assembler, replacement=after)
    plan = replace(plan, changes=tuple(
        replace(row, before_sha256=hashlib.sha256(before).hexdigest())
        if row.path == 'src/app/main.py' else row for row in plan.changes))
    build = owner.assembler.assemble_and_seal(plan,
        content_by_path={'src/app/main.py': replacement, 'src/app/feature.py': added},
        sbom=_sbom(lock), sealed_at_ns=2_000_000_000)
    owner._write_journal(dict(candidate_id=build.candidate_id, prepared={'candidate_plan': plan.as_dict()}))
    page = owner.candidate_diff(build.candidate_id, path='src/app/main.py', limit=16384)
    assert page['complete'] and page['next_offset'] is None
    assert page['total_characters'] < 2048
    assert '-const item_02500 = "stable source row";\n+const item_02500 = "updated source row";' in page['content']
    assert '-const item_09000 = "stable source row";\n+const item_09000 = "another update";' in page['content']
    assert 'item_05000' not in page['content']
    assert page['before_sha256'] == hashlib.sha256(before).hexdigest()
    assert page['after_sha256'] == hashlib.sha256(after).hexdigest()
    assert page['diff_sha256'] == hashlib.sha256(page['content'].encode()).hexdigest()
    assert (root / 'main.py').read_bytes() == before
