"""Local byte identities are not installation or immutable-generation proof."""

import copy
import errno
import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko import rootfs_dependency_identity as identity
from agent_rocko import source_tree_identity


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def source(tmp_path):
    catalog = load_optional_component_catalog()
    components = {row['id']: copy.deepcopy(row) for row in catalog['components']}
    groups = {row['id']: copy.deepcopy(row) for row in catalog['shared_dependency_groups']}
    root = tmp_path / 'source'
    root.mkdir()
    core = components['tts.core']
    tree = root / core['target']['source']
    tree.mkdir(parents=True)
    # Small source fixture copied from the actual bundled service.
    actual_tree = ROOT / core['target']['source']
    source_file = next(path for path in sorted(actual_tree.glob('*.py')) if path.stat().st_size)
    (tree / 'service.py').write_bytes(source_file.read_bytes())
    for row in (components['tts.whisper'], groups['system.media-core']):
        relative = row['target']['source']
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((ROOT / relative).read_bytes())
    return root, components, groups, tree


def _collect(source, components=None, native=None):
    root, records, groups, _tree = source
    return identity.collect_dependency_identities(
        root,
        [records['tts.whisper'], records['inference.vllm'], records['tts.core']] if components is None else components,
        [groups['system.media-core']] if native is None else native,
    )


def _core_digest(source):
    return _collect(source, [source[1]['tts.core']], [])[0]['sha256']


def _rewrite(root, record, mutate, *, native=False):
    path = root / record['target']['source']
    value = json.loads(path.read_bytes())
    mutate(value)
    data = json.dumps(value).encode()
    path.write_bytes(data)
    if native:
        record['target']['ref'] = 'sha256:' + hashlib.sha256(data).hexdigest()


def test_stable_sorted_exact_detached_identities(source):
    root, components, groups, tree = source
    original = copy.deepcopy((components, groups))
    result = _collect(source)
    assert [row['entry_id'] for row in result] == ['system.media-core', 'tts.core', 'tts.whisper']
    assert [row['kind'] for row in result] == ['native_lock', 'bundled_source', 'managed_content_lock']
    for row in result:
        assert set(row) == {'entry_id', 'kind', 'source', 'sha256'}
        if row['kind'] != 'bundled_source':
            assert row['sha256'] == hashlib.sha256((root / row['source']).read_bytes()).hexdigest()
    data = (tree / 'service.py').read_bytes()
    manifest = [{'path': 'service.py', 'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}]
    canonical = json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    assert result[1]['sha256'] == hashlib.sha256(canonical).hexdigest()
    assert _collect(source, list(reversed([components['tts.core'], components['tts.whisper'], components['inference.vllm']]))) == result
    expected = copy.deepcopy(result)
    result[0]['source'] = 'detached'
    assert _collect(source) == expected
    assert (components, groups) == original


def test_tree_content_add_remove_and_cache_rules(source):
    tree = source[3]
    baseline = _core_digest(source)
    cache = tree / '__pycache__'
    cache.mkdir()
    (cache / 'ignored.py').write_text('cache')
    (tree / 'ignored.pyc').write_bytes(b'cache')
    (tree / 'ignored.pyo').write_bytes(b'cache')
    assert _core_digest(source) == baseline
    path = tree / 'service.py'
    original = path.read_bytes()
    path.write_bytes(original + b'\n# changed\n')
    assert _core_digest(source) != baseline
    path.write_bytes(original)
    for name in ('build', 'dist', 'user'):
        directory = tree / name
        directory.mkdir()
        added = directory / 'source.py'
        added.write_text('value = 1\n')
        assert _core_digest(source) != baseline
        added.unlink()
        assert _core_digest(source) == baseline


@pytest.mark.parametrize('bad', ['', '/absolute', '../escape', 'a/../b', './a', 'a//b', 'a\\b', 'C:drive', 'a/', 'a/./b', 'a\x00b', 'a\x7fb', 'a\ud800b', 'a' * 4097])
def test_invalid_source_paths(source, bad):
    core = copy.deepcopy(source[1]['tts.core'])
    core['target']['source'] = bad
    with pytest.raises(ValueError):
        _collect(source, [core], [])


@pytest.mark.parametrize('case', ['missing', 'empty', 'file', 'missing_root', 'file_root', 'root_parent'])
def test_root_and_directory_requirements(source, case):
    root, components, _groups, tree = source
    core = copy.deepcopy(components['tts.core'])
    if case == 'missing':
        core['target']['source'] = 'missing'
    elif case == 'empty':
        (root / 'empty').mkdir()
        core['target']['source'] = 'empty'
    elif case == 'file':
        core['target']['source'] += '/service.py'
    elif case == 'missing_root':
        root = root / 'missing'
    elif case == 'file_root':
        root = tree / 'service.py'
    else:
        root = root / '..' / root.name
    with pytest.raises((ValueError, OSError)):
        identity.collect_dependency_identities(root, [core], [])


def _symlink(link, target, directory):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        if getattr(error, 'winerror', None) == 1314 or error.errno in {errno.ENOSYS, errno.ENOTSUP}:
            pytest.skip('symlink creation unsupported or Windows privilege unavailable')
        raise


@pytest.mark.parametrize('location', ['root', 'ancestor', 'source', 'file', 'cache', 'pyc'])
def test_outside_symlinks_rejected_before_exclusions(source, tmp_path, location):
    root, components, _groups, tree = source
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'source.py').write_text('outside = True\n')
    core = copy.deepcopy(components['tts.core'])
    if location in {'root', 'ancestor'}:
        link = tmp_path / 'linked-root'
        _symlink(link, root, True)
        if location == 'root':
            root = link
        else:
            root = link / 'engines'
            core['target']['source'] = 'tts_server/server'
    elif location == 'source':
        _symlink(root / 'linked-source', outside, True)
        core['target']['source'] = 'linked-source'
    else:
        name = {'file': 'linked.py', 'cache': '__pycache__', 'pyc': 'ignored.pyc'}[location]
        _symlink(tree / name, outside if location == 'cache' else outside / 'source.py', location == 'cache')
    with pytest.raises(ValueError, match='links and reparse'):
        identity.collect_dependency_identities(root, [core], [])


@pytest.mark.parametrize('constant,reason', [
    ('MAX_SOURCE_FILE_BYTES', 'byte bound'),
    ('MAX_TREE_BYTES', 'total byte bound'),
    ('MAX_TREE_FILES', 'file bound'),
    ('MAX_TREE_ENTRIES', 'entry bound'),
    ('MAX_TREE_DEPTH', 'depth bound'),
])
def test_tree_bounds_use_real_files(source, monkeypatch, constant, reason):
    tree = source[3]
    (tree / 'service.py').write_bytes(b'ab')
    if constant in {'MAX_TREE_FILES', 'MAX_TREE_ENTRIES'}:
        (tree / 'second.py').write_bytes(b'x')
    if constant == 'MAX_TREE_DEPTH':
        nested = tree / 'one' / 'two'
        nested.mkdir(parents=True)
        (nested / 'deep.py').write_bytes(b'x')
    monkeypatch.setattr(source_tree_identity, constant, 1)
    with pytest.raises(ValueError, match=reason):
        _core_digest(source)


def test_lock_byte_bound(source, monkeypatch):
    monkeypatch.setattr(identity, 'MAX_LOCK_BYTES', 1)
    with pytest.raises(ValueError, match='byte bound'):
        _collect(source, [source[1]['tts.whisper']], [])


@pytest.mark.parametrize('case', ['ref', 'kind', 'id', 'directory', 'path', 'version', 'schema', 'fields', 'duplicate', 'size', 'sha', 'version_line', 'evidence'])
def test_native_rejections(source, case):
    root, _components, groups, _tree = source
    native = copy.deepcopy(groups['system.media-core'])
    if case == 'ref':
        native['target']['ref'] = 'sha256:' + '0' * 64
    elif case == 'kind':
        native['kind'] = 'python'
    elif case == 'id':
        native['id'] = 'system.unsupported'
    elif case == 'directory':
        native['target']['source'] = 'config/product'
    else:
        def mutate(value):
            if case == 'path':
                value['executables'][0]['path'] = '/tmp/ffmpeg'
            elif case == 'version':
                value['package']['version'] = '0:wrong'
            elif case == 'schema':
                value['schema_version'] = True
            elif case == 'fields':
                value['extra'] = True
            elif case == 'duplicate':
                value['executables'][1] = copy.deepcopy(value['executables'][0])
            elif case == 'size':
                value['executables'][0]['size_bytes'] = True
            elif case == 'sha':
                value['executables'][0]['sha256'] = 'A' * 64
            elif case == 'version_line':
                value['executables'][0]['version_line'] = ''
            else:
                value['qualification_evidence'] = '../outside'
        _rewrite(root, native, mutate, native=True)
    with pytest.raises(ValueError):
        _collect(source, [], [native])


@pytest.mark.parametrize('case', ['version', 'ref', 'entry', 'category', 'activation', 'duplicate_json', 'malformed', 'directory'])
def test_managed_content_rejections(source, case):
    root, components, _groups, _tree = source
    whisper = copy.deepcopy(components['tts.whisper'])
    path = root / whisper['target']['source']
    if case in {'version', 'ref'}:
        whisper['target'][case] = 'wrong'
    elif case == 'directory':
        whisper['target']['source'] = 'config/product'
    elif case == 'duplicate_json':
        path.write_bytes(b'{"schema_version":1,"schema_version":1}')
    elif case == 'malformed':
        path.write_bytes(b'{')
    else:
        field = {'entry': 'entry_id', 'category': 'entry_category', 'activation': 'activation'}[case]
        _rewrite(root, whisper, lambda value: value.update({field: 'wrong'}))
    with pytest.raises(ValueError):
        _collect(source, [whisper], [])


@pytest.mark.parametrize('case', ['duplicate', 'duplicate_python', 'cross_duplicate', 'source', 'native_archive', 'git_checkout', 'source_build', 'unqualified', 'unqualified_python', 'unqualified_native'])
def test_duplicate_unsupported_and_unqualified_records(source, case):
    records = source[1]
    components = [copy.deepcopy(records['tts.core'])]
    native = []
    if case == 'duplicate':
        components *= 2
    elif case == 'duplicate_python':
        components = [records['inference.vllm']] * 2
    elif case == 'cross_duplicate':
        native = [copy.deepcopy(source[2]['system.media-core'])]
        native[0]['id'] = components[0]['id']
    elif case == 'source':
        other = copy.deepcopy(components[0])
        other['id'] = 'another.component'
        components.append(other)
    elif case == 'unqualified_native':
        native = [copy.deepcopy(source[2]['system.media-core'])]
        native[0]['target']['qualification_status'] = 'pending_ar_qualification'
    elif case in {'unqualified', 'unqualified_python'}:
        if case == 'unqualified_python':
            components = [copy.deepcopy(records['inference.vllm'])]
        components[0]['target']['qualification_status'] = 'pending_ar_qualification'
    else:
        components[0]['install_method'] = case
    with pytest.raises(ValueError):
        _collect(source, components, native)


@pytest.mark.parametrize('constant', ['MAX_COMPONENT_INPUTS', 'MAX_NATIVE_INPUTS', 'MAX_OUTPUT_IDENTITIES'])
def test_input_and_output_bounds(source, monkeypatch, constant):
    monkeypatch.setattr(identity, constant, 0)
    with pytest.raises(ValueError, match='bound'):
        _collect(source)


@pytest.mark.parametrize('change', ['none', 'descriptor_ctime', 'path_ctime'])
def test_read_preserves_same_api_ctime_checks(tmp_path, monkeypatch, change):
    from types import SimpleNamespace

    path = tmp_path / 'edited.py'
    path.write_bytes(b'original')
    payload = b'updated source\n'
    path.write_bytes(payload)
    real_fstat = source_tree_identity.os.fstat
    real_chain = source_tree_identity._chain
    baseline_ctime = real_chain(path).st_ctime_ns
    calls = {'descriptor': 0, 'path': 0}

    def with_ctime(observed, ctime):
        return SimpleNamespace(
            st_dev=observed.st_dev,
            st_ino=observed.st_ino,
            st_mode=observed.st_mode,
            st_size=observed.st_size,
            st_mtime_ns=observed.st_mtime_ns,
            st_ctime_ns=ctime,
        )

    def descriptor_stat(descriptor):
        observed = real_fstat(descriptor)
        calls['descriptor'] += 1
        ctime = baseline_ctime + 10
        if change == 'descriptor_ctime' and calls['descriptor'] == 2:
            ctime += 1
        return with_ctime(observed, ctime)

    def path_stat(target):
        observed = real_chain(target)
        assert target == path
        calls['path'] += 1
        ctime = observed.st_ctime_ns
        if change == 'path_ctime' and calls['path'] == 2:
            ctime += 1
        return with_ctime(observed, ctime)

    with monkeypatch.context() as patch:
        patch.setattr(source_tree_identity.os, 'fstat', descriptor_stat)
        patch.setattr(source_tree_identity, '_chain', path_stat)
        if change == 'none':
            assert identity._read(path, len(payload)) == payload
        else:
            with pytest.raises(ValueError, match='file changed during read'):
                identity._read(path, len(payload))

    assert calls['descriptor'] == 2
    # Descriptor mutation rejects before the final path check is evaluated.
    assert calls['path'] == (1 if change == 'descriptor_ctime' else 2)
