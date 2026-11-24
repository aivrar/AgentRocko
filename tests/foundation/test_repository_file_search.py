"""File-target search, bounded reads, and exact pre-upgrade replay identities."""
from dataclasses import replace
from pathlib import Path
import os
import threading

import pytest

import agent_rocko.mediated_tool_builtin as builtin
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from .test_mediated_discovery_versions import _context
from .test_mediated_tool_execution import _environment, _executor


def _entry(version=5):
    return builtin.default_mediated_tool_registry(
        include_model_discovery=True, discovery_version=version,
    ).resolve('repository.search', '1.2.0' if version == 5 else '1.1.0')


def _search(context, *, version=5, **arguments):
    entry = _entry(version)
    supplied = {'query': 'Rocko', 'max_results': 8, **arguments}
    return entry.handler(context, entry.definition.validate_arguments(supplied))


@pytest.mark.parametrize('version,identity', [
    (1, '71039ee490b6e52a89bde80b002f591b424c36c2beab1bcccf6fc0ccf41abe55'),
    (2, '742e45dc3b2f9b256c21a2ba62ee8dceb4e1d1577f2cfbe498f70b24db86b548'),
    (3, '1109e92a432f9ffcb5abd035c8aa6748b8f94df764917eb07c84b24079e75c61'),
    (4, '1109e92a432f9ffcb5abd035c8aa6748b8f94df764917eb07c84b24079e75c61'),
])
def test_legacy_catalogs_and_directory_contract_remain_exact(tmp_path, version, identity):
    # These hashes were captured from qualified source142 before this change.
    legacy = builtin.default_mediated_tool_registry(
        include_model_discovery=True, discovery_version=version)
    assert legacy.catalog_sha256 == identity
    (tmp_path / 'one.txt').write_text('Rocko\n', encoding='utf-8')
    context = _context(tmp_path)
    with pytest.raises(ValueError, match='real directory'):
        _search(context, version=version, path='one.txt')
    assert _search(context, version=version) == _search(context)


@pytest.mark.parametrize('mode', ['literal', 'safe_regex_v1'])
def test_explicit_file_search_never_enumerates_neighbors_and_replays_saved_result(tmp_path, monkeypatch, mode):
    env = _environment(tmp_path)
    (env.root / 'neighbor.txt').write_text('Agent Rocko\n', encoding='utf-8')
    registry = builtin.default_mediated_tool_registry(include_model_discovery=True, discovery_version=5)
    assert registry.catalog_sha256 != builtin.default_mediated_tool_registry(
        include_model_discovery=True, discovery_version=4).catalog_sha256
    definition = registry.schema('repository.search', env.binding)
    assert 'file or directory' in definition['argument_schema']['properties']['path']['description']
    executor = _executor(env, registry)
    invocation = env.invocation('file-search', tool_id='repository.search', tool_version='1.2.0',
        arguments={'path': 'sample.txt', 'query': 'rocko', 'mode': mode,
                   'case_sensitive': False, 'max_results': 8})

    def no_directory_scan(*_args, **_kwargs):
        pytest.fail('Explicit file search must not scan neighboring directories')

    # No directory scan during the handler; executor/artifact setup uses real IO.
    with monkeypatch.context() as patch:
        patch.setattr(builtin.os, 'scandir', no_directory_scan)
        first = executor.execute(invocation, env.binding)
    assert first.result['path'] == 'sample.txt'
    assert first.result['scanned_files'] == 1
    assert first.result['scanned_bytes'] == len(b'Agent Rocko\n')
    assert [(r['path'], r['line'], r['preview']) for r in first.result['matches']] == [
        ('sample.txt', 1, 'Agent Rocko')]
    (env.root / 'sample.txt').write_text('changed after recorded search\n', encoding='utf-8')
    replay = executor.execute(invocation, env.binding)
    assert replay.receipt.replayed and replay.result == first.result


@pytest.mark.parametrize('kind', ['traversal', 'absolute', 'symlink', 'linked_parent', 'hardlink', 'fifo'])
def test_file_targets_refuse_unsafe_paths_before_open(tmp_path, monkeypatch, kind):
    root = tmp_path / 'workspace'
    root.mkdir()
    target = root / 'target.txt'
    target.write_text('Rocko\n', encoding='utf-8')
    path = 'target.txt'
    if kind == 'traversal':
        path = '../outside.txt'
    elif kind == 'absolute':
        path = str(target)
    elif kind == 'symlink':
        (root / 'alias.txt').symlink_to(target)
        path = 'alias.txt'
    elif kind == 'linked_parent':
        (root / 'alias').symlink_to(root, target_is_directory=True)
        path = 'alias/target.txt'
    elif kind == 'hardlink':
        os.link(target, root / 'alias.txt')
    elif kind == 'fifo':
        if not hasattr(os, 'mkfifo'):
            pytest.skip('FIFO is a POSIX boundary')
        os.mkfifo(root / 'pipe')
        path = 'pipe'

    def no_open(*_args, **_kwargs):
        pytest.fail('An unsafe search target must never be opened')

    monkeypatch.setattr(Path, 'open', no_open)
    with pytest.raises(ValueError):
        _search(_context(root), path=path)


def test_file_target_keeps_size_and_binary_limits(tmp_path, monkeypatch):
    target = tmp_path / 'sample.txt'
    monkeypatch.setattr(builtin, 'MAX_MEDIATED_TOOL_FILE_BYTES', 32)
    target.write_bytes(b'Rocko' * 10)
    result = _search(_context(tmp_path), path='sample.txt')
    assert result['skipped_oversize'] == 1 and result['scanned_files'] == 0
    target.write_bytes(b'Rocko\x00')
    result = _search(_context(tmp_path), path='sample.txt')
    assert result['skipped_binary_or_non_utf8'] == 1 and not result['matches']


def test_explicit_hidden_file_is_readable_but_directory_scan_still_excludes_it(tmp_path):
    (tmp_path / '.hidden.txt').write_text('Rocko\n', encoding='utf-8')
    assert _search(_context(tmp_path), path='.hidden.txt')['match_count'] == 1
    result = _search(_context(tmp_path))
    assert not result['matches'] and result['skipped_hidden'] == 1


def test_file_target_detects_change_during_read(tmp_path, monkeypatch):
    target = tmp_path / 'sample.txt'
    target.write_text('Rocko\n', encoding='utf-8')
    original_open = Path.open

    def changed_open(path, *args, **kwargs):
        if path == target and args == ('rb',):
            with original_open(target, 'wb') as stream:
                stream.write(b'changed Rocko\n')
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', changed_open)
    with pytest.raises(RuntimeError, match='changed during inspection'):
        _search(_context(tmp_path), path='sample.txt')


def test_file_target_honors_cancellation_and_restricted_regex(tmp_path):
    (tmp_path / 'sample.txt').write_text('Rocko\n', encoding='utf-8')
    cancellation = threading.Event()
    cancellation.set()
    context = replace(_context(tmp_path), cancellation=cancellation)
    with pytest.raises(RuntimeError, match='cancel'):
        _search(context, path='sample.txt')
    with pytest.raises(ValueError):
        _search(_context(tmp_path), path='sample.txt', mode='safe_regex_v1', query='R.*')


def test_new_search_does_not_expand_role_authority(tmp_path):
    env = _environment(tmp_path)
    denied = replace(env.binding, role=replace(env.binding.role, authorities=('tool.invoke',)))
    registry = builtin.default_mediated_tool_registry(include_model_discovery=True, discovery_version=5)
    with pytest.raises(MediatedToolPermissionDenied):
        registry.schema('repository.search', denied)
