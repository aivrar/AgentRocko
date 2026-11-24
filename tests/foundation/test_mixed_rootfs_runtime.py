"""Independent mixed requirements and simulated fixed-path native observation."""

import copy
import hashlib
import json
import runpy
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import mixed_rootfs_runtime as runtime
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    optional_component_catalog_fingerprint,
)
from agent_rocko.rootfs_component_replacement import (
    RootfsComponentReplacementApproval,
    RootfsComponentReplacementAuthority,
    validate_rootfs_component_replacement_request,
)
from agent_rocko.shared_dependency_graph import SharedPythonGraph


ROOT = Path(__file__).resolve().parents[2]


def test_current_engine_source_receipt_is_observed_without_weakening_image_qualification(simulated_native, tmp_path, monkeypatch):
    from agent_rocko.engine_source_updates import engine_source_overrides, load_engine_source_update_context
    from agent_rocko.source_tree_identity import _tree_digest

    bundle = simulated_native
    repository = tmp_path / 'repository'
    shutil.copytree(bundle.repository, repository)
    engine = next(row for row in bundle.request['dependency_identities'] if row['entry_id'] == 'tts.core')
    source = repository / engine['source']
    changed = next(source.rglob('*.py'))
    changed.write_bytes(changed.read_bytes() + b'\n# Approved source revision fixture\n')
    prefix, state = tmp_path / 'prefix', tmp_path / 'state'
    record = prefix / 'lib/python3.14/site-packages/agent_rocko-0.1.0.dist-info/RECORD'
    record.parent.mkdir(parents=True)
    record.write_bytes(b'fixture package ownership record\n')
    metadata = prefix / 'share/agent-rocko/rootfs-component-build-request.json'
    metadata.parent.mkdir(parents=True)
    metadata.write_text(json.dumps({'component_request': bundle.request}), encoding='utf-8')
    request_sha = hashlib.sha256(metadata.read_bytes()).hexdigest()
    build = 'build-' + 'd' * 64
    receipt = {'schema': 1, 'base_build_id': build, 'source_revision': 'e' * 64,
        'record_sha256': hashlib.sha256(record.read_bytes()).hexdigest(),
        'immutable_request_file_sha256': request_sha, 'dependency_install_performed': False,
        'rootfs_export_performed': False,
        'bundled_source_overrides': engine_source_overrides(bundle.request, {'tts.core': _tree_digest(source)})}
    active = state / 'application-updates/active.json'
    active.parent.mkdir(parents=True)
    active.write_text(json.dumps(receipt), encoding='utf-8')
    context = load_engine_source_update_context(state, prefix, build, request_sha)
    monkeypatch.setattr(runtime, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(runtime, 'platform', SimpleNamespace(machine=lambda: 'x86_64'))
    original_read = runtime._read

    def native_read(path, maximum):
        path = Path(path)
        if path.parent == Path('/usr/bin'):
            return bundle.payloads[path.name]
        return original_read(path, maximum)

    monkeypatch.setattr(runtime, '_read', native_read)
    with pytest.raises(ValueError, match='dependency byte identities'):
        runtime.verify_mixed_dependency_requirements(bundle.request, catalog=bundle.catalog,
            graph=bundle.graph, repository_root=repository)
    observed = runtime.observe_mixed_runtime_dependencies(bundle.request, catalog=bundle.catalog,
        graph=bundle.graph, repository_root=repository, source_update_context=context)
    assert observed == bundle.report
    changed.write_bytes(changed.read_bytes() + b'# Unapproved edit\n')
    with pytest.raises(ValueError, match='Engine source update'):
        runtime.observe_mixed_runtime_dependencies(bundle.request, catalog=bundle.catalog,
            graph=bundle.graph, repository_root=repository, source_update_context=context)


def _request(root, selected, *, repository=ROOT, catalog=None, legacy=False):
    state = OptionalComponentStateAuthority(root / 'state', catalog=catalog)
    graph = SharedPythonGraph()
    authority = RootfsComponentReplacementAuthority(
        state,
        shared_python_graph=graph,
        active_build_id_provider=lambda: 'build-current',
        journal_root=root / 'requests',
        repository_root=repository,
    )
    method = authority.review if legacy else authority.review_dependencies
    review = method(
        selected, expected_active_build_id='build-current', operation_id='fixture',
        confirmed=True, created_at_ns=10,
    )
    approval = RootfsComponentReplacementApproval(
        'approval', review['review_sha256'], 'user', 11, 100,
    )
    request = authority.prepare(review, approval, observed_at_ns=12)['request']
    return SimpleNamespace(
        request=request, catalog=state.catalog, graph=graph,
        repository=repository, state=state, root=root,
    )


def _verify(bundle, request=None):
    return runtime.verify_mixed_dependency_requirements(
        bundle.request if request is None else request,
        catalog=bundle.catalog, graph=bundle.graph,
        repository_root=bundle.repository,
    )


def _snapshot(root):
    return {
        str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob('*'))
    }


@pytest.fixture(scope='module')
def actual(tmp_path_factory):
    root = tmp_path_factory.mktemp('mixed-runtime')
    bundle = _request(root, ['tts.whisper'])
    bundle.report = _verify(bundle)
    return bundle


def test_actual_whisper_report_is_detached_and_read_only(actual):
    request = copy.deepcopy(actual.request)
    initial_state = copy.deepcopy(actual.state.observe())
    before = _snapshot(actual.root)
    report = _verify(actual)
    assert report['dependency_identities'] == request['dependency_identities']
    rows = report['native_executables']
    assert [(row['entry_id'], row['name'], row['path']) for row in rows] == [
        ('system.media-core', 'ffmpeg', '/usr/bin/ffmpeg'),
        ('system.media-core', 'ffprobe', '/usr/bin/ffprobe'),
    ]
    native = next(row for row in request['dependency_identities'] if row['kind'] == 'native_lock')
    lock = json.loads((ROOT / native['source']).read_bytes())
    assert rows == sorted(
        [
            {
                'entry_id': 'system.media-core',
                'name': row['name'],
                'path': row['path'],
                'size_bytes': row['size_bytes'],
                'sha256': row['sha256'],
            }
            for row in lock['executables']
        ],
        key=lambda row: (row['entry_id'], row['name']),
    )
    report['dependency_identities'][0]['sha256'] = '0' * 64
    report['native_executables'][0]['size_bytes'] = 1
    assert actual.request == request
    assert _verify(actual) == actual.report
    assert actual.state.observe() == initial_state
    assert not actual.state.path.exists()
    assert _snapshot(actual.root) == before


def test_source_refresh_preflight_rejects_changed_immutable_engine_before_mutation(actual, tmp_path):
    verify = runpy.run_path(str(ROOT / 'packaging/linux/verify_source_refresh.py'))['verify_dependencies']
    installed = tmp_path / 'installed'
    config = installed / 'source/config/product'
    config.mkdir(parents=True)
    for name in ('optional-components.json', 'shared-python-graph.json'):
        shutil.copyfile(ROOT / 'config/product' / name, config / name)
    request = copy.deepcopy(actual.request)
    path = installed / 'rootfs-component-build-request.json'
    path.write_text(json.dumps({'component_request': request}), encoding='utf-8')
    before = _snapshot(installed)
    verify(ROOT, installed)
    assert _snapshot(installed) == before
    # Model the saved approval for different engine bytes without changing the
    # real repository or any installed file under test.
    next(row for row in request['dependency_identities'] if row['kind'] == 'bundled_source')['sha256'] = '0' * 64
    path.write_text(json.dumps({'component_request': request}), encoding='utf-8')
    before = _snapshot(installed)
    with pytest.raises(ValueError, match='dependency byte identities differ'):
        verify(ROOT, installed)
    assert _snapshot(installed) == before


@pytest.mark.parametrize('selected,rootfs,count', [
    (['tts.whisper', 'inference.vllm'], ['inference.vllm'], 5),
    ([], [], 0),
])
def test_mixed_and_lean_subsets(tmp_path, selected, rootfs, count):
    bundle = _request(tmp_path, selected)
    before = _snapshot(tmp_path)
    report = _verify(bundle)
    assert bundle.request['rootfs_component_ids'] == rootfs
    assert len(bundle.request['shared_python_group_ids']) == count
    assert report['dependency_identities'] == bundle.request['dependency_identities']
    if not selected:
        assert bundle.request['resolved_component_ids'] == []
        assert len(bundle.request['exact_lock_hashes']) == 1
        assert report == {'dependency_identities': [], 'native_executables': []}
    else:
        assert {row['entry_id'] for row in report['dependency_identities']} == {
            'tts.core', 'tts.whisper', 'system.media-core',
        }
        assert len(report['native_executables']) == 2
    assert _snapshot(tmp_path) == before
    assert not bundle.state.path.exists()


def test_v1_is_not_a_mixed_request(tmp_path):
    bundle = _request(tmp_path, [], legacy=True)
    assert validate_rootfs_component_replacement_request(bundle.request) == bundle.request
    with pytest.raises(ValueError, match='schema version 2'):
        _verify(bundle)


@pytest.mark.parametrize('defect,message', [
    ('closure', 'component closure'),
    ('rootfs', 'rootfs components'),
    ('groups', 'Python groups'),
    ('lock_path', 'ordered Python lock identities'),
    ('lock_hash', 'ordered Python lock identities'),
    ('lock_order', 'ordered Python lock identities'),
    ('plan', 'Python graph'),
    ('catalog', 'catalog fingerprint'),
    ('identity_bytes', 'dependency byte identities'),
    ('missing_native', 'dependency byte identities'),
])
def test_structurally_valid_forgery_fails_independent_rederivation(actual, defect, message):
    request = copy.deepcopy(actual.request)
    if defect == 'closure':
        request['resolved_component_ids'].remove('tts.core')
        request['dependency_identities'] = [
            row for row in request['dependency_identities'] if row['entry_id'] != 'tts.core'
        ]
    elif defect == 'rootfs':
        request['rootfs_component_ids'] = ['tts.whisper']
        request['dependency_identities'] = [
            row for row in request['dependency_identities'] if row['entry_id'] != 'tts.whisper'
        ]
    elif defect == 'groups':
        removed = request['shared_python_group_ids'].pop()
        request['exact_lock_hashes'] = [
            row for row in request['exact_lock_hashes'] if row['owner_id'] != removed
        ]
    elif defect == 'lock_path':
        request['exact_lock_hashes'][0]['relative_path'] = 'config/unapproved.constraints'
    elif defect == 'lock_hash':
        row = request['exact_lock_hashes'][0]
        row['sha256'] = _different_sha(row['sha256'])
    elif defect == 'lock_order':
        request['exact_lock_hashes'].reverse()
    elif defect == 'plan':
        request['shared_python_plan_digest'] = 'sha256:' + _different_sha(
            request['shared_python_plan_digest'].removeprefix('sha256:')
        )
    elif defect == 'catalog':
        request['catalog_fingerprint'] = _different_sha(request['catalog_fingerprint'])
    elif defect == 'identity_bytes':
        row = request['dependency_identities'][0]
        row['sha256'] = _different_sha(row['sha256'])
    else:
        request['dependency_identities'] = [
            row for row in request['dependency_identities'] if row['kind'] != 'native_lock'
        ]
    assert validate_rootfs_component_replacement_request(request) == request
    before = _snapshot(actual.root)
    with pytest.raises(ValueError, match=message):
        _verify(actual, request)
    assert _snapshot(actual.root) == before


def _different_sha(value):
    return ('1' if value[0] != '1' else '2') + value[1:]


def _copy_repository(request, destination):
    for identity in request['dependency_identities']:
        relative = identity['source']
        source = ROOT / relative
        target = destination / relative
        if source.is_dir():
            shutil.copytree(source, target, ignore=shutil.ignore_patterns('__pycache__'))
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    for row in request['exact_lock_hashes']:
        target = destination / row['relative_path']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / row['relative_path'], target)


@pytest.mark.parametrize('kind', ['bundled_source', 'native_lock', 'managed_content_lock', 'python_lock'])
def test_changed_exact_repository_bytes_are_rejected(actual, tmp_path, kind):
    repository = tmp_path / 'repository'
    _copy_repository(actual.request, repository)
    bundle = SimpleNamespace(**{**vars(actual), 'repository': repository})
    assert _verify(bundle) == actual.report
    if kind == 'python_lock':
        target = repository / actual.request['exact_lock_hashes'][-1]['relative_path']
    else:
        identity = next(row for row in actual.request['dependency_identities'] if row['kind'] == kind)
        target = repository / identity['source']
        if kind == 'bundled_source':
            target = next(path for path in sorted(target.rglob('*.py')) if path.is_file())
    target.write_bytes(target.read_bytes() + b'\n')
    before = _snapshot(tmp_path)
    original_state = _snapshot(actual.root)
    with pytest.raises(ValueError):
        _verify(bundle)
    assert _snapshot(tmp_path) == before
    assert _snapshot(actual.root) == original_state


@pytest.mark.parametrize('defect', [
    'extra_top', 'extra_row', 'missing_row', 'duplicate_row', 'unsorted',
    'unknown_native', 'no_rows', 'no_native', 'unsafe_path', 'wrong_name',
    'bool_size', 'huge_size', 'bad_sha', 'duplicate_identity',
])
def test_report_shape_rejects_invalid_proofs(actual, defect):
    report = copy.deepcopy(actual.report)
    rows = report['native_executables']
    identities = report['dependency_identities']
    if defect == 'extra_top':
        report['installed'] = True
    elif defect == 'extra_row':
        rows[0]['installed'] = True
    elif defect == 'missing_row':
        rows.pop()
    elif defect == 'duplicate_row':
        rows[1] = copy.deepcopy(rows[0])
    elif defect == 'unsorted':
        rows.reverse()
    elif defect == 'unknown_native':
        next(row for row in identities if row['kind'] == 'native_lock')['entry_id'] = 'system.unknown'
    elif defect == 'no_rows':
        rows.clear()
    elif defect == 'no_native':
        report['dependency_identities'] = [row for row in identities if row['kind'] != 'native_lock']
    elif defect == 'unsafe_path':
        rows[0]['path'] = '/tmp/ffmpeg'
    elif defect == 'wrong_name':
        rows[0]['name'] = 'other'
    elif defect == 'bool_size':
        rows[0]['size_bytes'] = True
    elif defect == 'huge_size':
        rows[0]['size_bytes'] = 16 * 1024 * 1024 + 1
    elif defect == 'bad_sha':
        rows[0]['sha256'] = 'g' * 64
    else:
        identities.append(copy.deepcopy(identities[0]))
    with pytest.raises((ValueError, TypeError)):
        runtime.validate_mixed_dependency_observation(report)


@pytest.fixture(scope='module')
def simulated_native(actual, tmp_path_factory):
    root = tmp_path_factory.mktemp('simulated-native')
    repository = root / 'repository'
    _copy_repository(actual.request, repository)
    catalog = copy.deepcopy(load_optional_component_catalog())
    group = next(row for row in catalog['shared_dependency_groups'] if row['id'] == 'system.media-core')
    lock_path = repository / group['target']['source']
    lock = json.loads(lock_path.read_bytes())
    payloads = {'ffmpeg': b'fixture-ffmpeg-bytes', 'ffprobe': b'fixture-ffprobe-bytes'}
    for row in lock['executables']:
        payload = payloads[row['name']]
        row['size_bytes'] = len(payload)
        row['sha256'] = hashlib.sha256(payload).hexdigest()
    data = json.dumps(lock, sort_keys=True, separators=(',', ':')).encode('utf-8')
    lock_path.write_bytes(data)
    group['target']['ref'] = 'sha256:' + hashlib.sha256(data).hexdigest()
    bundle = _request(root / 'authority', ['tts.whisper'], repository=repository, catalog=catalog)
    assert bundle.request['catalog_fingerprint'] == optional_component_catalog_fingerprint(catalog)
    bundle.payloads = payloads
    bundle.report = _verify(bundle)
    return bundle


@pytest.mark.parametrize('case', ['matching', 'same_size', 'truncated', 'missing', 'platform', 'machine'])
def test_observer_checks_only_fixed_bounded_native_bytes(simulated_native, tmp_path, monkeypatch, case):
    bundle = simulated_native
    binaries = {}
    for name, payload in bundle.payloads.items():
        path = tmp_path / name
        path.write_bytes(payload)
        binaries[Path('/usr/bin') / name] = path
    target = binaries[Path('/usr/bin/ffprobe')]
    if case == 'same_size':
        data = target.read_bytes()
        target.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    elif case == 'truncated':
        target.write_bytes(target.read_bytes()[:-1])
    elif case == 'missing':
        target.unlink()
    monkeypatch.setattr(runtime, 'sys', SimpleNamespace(platform='win32' if case == 'platform' else 'linux'))
    monkeypatch.setattr(runtime, 'platform', SimpleNamespace(machine=lambda: 'aarch64' if case == 'machine' else 'x86_64'))
    original_read = runtime._read
    reads = []

    def mapped_read(path, maximum):
        path = Path(path)
        if path in binaries:
            assert maximum == 16 * 1024 * 1024
            reads.append((path, maximum))
            return original_read(binaries[path], maximum)
        assert path.is_relative_to(bundle.repository)
        return original_read(path, maximum)

    monkeypatch.setattr(runtime, '_read', mapped_read)
    before = _snapshot(bundle.root)
    request = copy.deepcopy(bundle.request)

    def observe():
        return runtime.observe_mixed_runtime_dependencies(
            bundle.request, catalog=bundle.catalog, graph=bundle.graph,
            repository_root=bundle.repository,
        )

    if case == 'matching':
        assert observe() == bundle.report
    elif case == 'missing':
        with pytest.raises(OSError, match='native executable could not be read safely'):
            observe()
    elif case in {'platform', 'machine'}:
        with pytest.raises(ValueError, match='Linux x86_64'):
            observe()
    else:
        with pytest.raises(ValueError, match='actual native executable bytes differ'):
            observe()
    expected = [] if case in {'platform', 'machine'} else [
        (Path('/usr/bin/ffmpeg'), 16 * 1024 * 1024),
        (Path('/usr/bin/ffprobe'), 16 * 1024 * 1024),
    ]
    assert reads == expected
    assert bundle.request == request
    assert _snapshot(bundle.root) == before
    assert not bundle.state.path.exists()
