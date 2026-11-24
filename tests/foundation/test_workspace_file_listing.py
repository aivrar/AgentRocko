"""Current-copy discovery stays bounded, read-only and inside its existing grant."""
from contextlib import contextmanager
import json
import os

import pytest

from agent_rocko import workspace_file_listing as listing
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.workspace_commands import _execution
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_mediated_discovery_versions import _context
from .test_workspace_commands import fixture


def environment(tmp_path, monkeypatch):
    fabric, native, services, context = fixture(tmp_path, monkeypatch)
    root = fabric.capsule_workspace_root('branch')
    (root / 'nested').mkdir()
    (root / 'nested/data.bin').write_bytes(b'\x00\xff')
    (root / 'nested/worker.py').write_text('print(1)\n', encoding='utf-8')
    return fabric, native, services, context, root


def invoke(services, context, **options):
    return services.invoke('workspaces.read', context,
                           {'action': 'experiment_files', 'experiment_id': 'project-copy', **options})


def test_current_files_include_additions_and_deletions_without_content_or_snapshot_claim(tmp_path, monkeypatch):
    fabric, native, services, context, root = environment(tmp_path, monkeypatch)
    (root / '.git').mkdir()
    (root / '.git/private').write_bytes(b'not part of the copy read surface')
    first = invoke(services, context).as_dict()['result']
    assert [f['path'] for f in first['files']] == ['nested/data.bin', 'nested/worker.py', 'pyproject.toml']
    assert all(set(row) == {'path', 'size_bytes'} for row in first['files'])
    assert first['coverage'] == 'current_copy_regular_files' and first['content_hashed'] is False
    assert first['has_more'] is False and first['next_after_path'] is None
    (root / 'pyproject.toml').unlink()
    (root / 'new.txt').write_text('new', encoding='utf-8')
    current = invoke(services, context).as_dict()['result']
    assert [f['path'] for f in current['files']] == ['nested/data.bin', 'nested/worker.py', 'new.txt']
    assert (fabric.source_root / 'pyproject.toml').is_file()
    assert not native.calls


def test_pages_are_ordered_complete_and_bounded_by_bytes_and_count(tmp_path, monkeypatch):
    _, _, services, context, root = environment(tmp_path, monkeypatch)
    for i in range(20):
        (root / f'{i:02}-file.txt').write_text('x', encoding='utf-8')
    monkeypatch.setattr(listing, 'MAX_LIST_BYTES', 500)
    paths = []
    options = {'limit': 50}
    for _ in range(30):
        response = invoke(services, context, **options)
        assert response.ok, response.as_dict()
        page = response.as_dict()['result']
        assert len(json.dumps(page, ensure_ascii=True, separators=(',', ':')).encode()) <= 500
        assert page['files']
        paths.extend(row['path'] for row in page['files'])
        if not page['has_more']:
            assert page['next_after_path'] is None
            break
        assert page['next_after_path'] == paths[-1]
        options['after_path'] = page['next_after_path']
    else:
        pytest.fail('Pagination must finish, not emit an empty continuation')
    assert len(paths) == 23 and paths == sorted(set(paths))
    narrow = invoke(services, context, directory='nested', limit='1').as_dict()['result']
    assert [r['path'] for r in narrow['files']] == ['nested/data.bin']
    assert narrow['has_more']
    assert invoke(services, context, directory='nested', after_path='new.txt').status == 400


@pytest.mark.parametrize('options', [
    {'directory': '../escape'}, {'directory': '/absolute'}, {'directory': 'C:/host'},
    {'directory': '.git'}, {'directory': 'nested/../escape'}, {'directory': None},
    {'directory': '/'}, {'directory': '//'}, {'directory': '../'},
    {'directory': '.git/'}, {'directory': 'nested//'}, {'directory': '/nested/'},
    {'directory': 'nested/../'}, {'directory': 'nested/./'},
    {'directory': 'nested' + '/' * 4096},
    {'after_path': '../escape'}, {'after_path': ''}, {'limit': 0}, {'limit': 51}, {'limit': True},
    {'extra': 'ignored'},
])
def test_invalid_requests_are_refused(tmp_path, monkeypatch, options):
    _, native, services, context, _ = environment(tmp_path, monkeypatch)
    assert invoke(services, context, **options).status == 400
    assert not native.calls


def test_empty_missing_and_non_directory_targets_are_explicit(tmp_path, monkeypatch):
    _, _, services, context, root = environment(tmp_path, monkeypatch)
    (root / 'empty').mkdir()
    empty = invoke(services, context, directory='empty').as_dict()['result']
    assert empty['files'] == [] and not empty['has_more']
    assert invoke(services, context, directory='missing').status == 404
    assert invoke(services, context, directory='pyproject.toml').status == 400


@pytest.mark.parametrize('bound', ['MAX_WORKSPACE_SCAN_ENTRIES', 'MAX_WORKSPACE_SCAN_DIRECTORIES', 'MAX_WORKSPACE_SNAPSHOT_FILES'])
def test_scan_bound_fails_explicitly_without_a_partial_success(tmp_path, monkeypatch, bound):
    _, _, services, context, _ = environment(tmp_path, monkeypatch)
    monkeypatch.setattr(listing, bound, 1)
    result = invoke(services, context)
    assert result.status == 400 and 'bound' in str(result.as_dict())


def test_authorization_busy_and_cancellation_keep_read_boundary_and_release_lock(tmp_path, monkeypatch):
    fabric, native, services, context, _ = environment(tmp_path, monkeypatch)
    fabric.create_capsule(capsule_id='unrelated', parent_capsule_id='rocko', capsule_kind='worker',
        origin='delegated', name='Unrelated reader', objective='Read another task', isolation_level='logical',
        project_ids=[], capability_ids=['workspaces.read'], can_create_children=False,
        max_descendant_depth=0, command_id='create-unrelated')
    for principal in ('outsider', 'capsule/unrelated'):
        outsider = ApplicationServiceContext('outside', ApplicationPrincipal.internal(principal, ('workspaces:read',)))
        assert invoke(services, outsider).status == 403
    # This fixture deliberately grants its parent visibility of the copy owner.
    parent = ApplicationServiceContext('parent', ApplicationPrincipal.internal('capsule/rocko', ('workspaces:read',)))
    assert invoke(services, parent).ok
    with _execution(fabric, 'project-copy'):
        assert invoke(services, context).status == 409
    with pytest.raises(listing.WorkspaceExperimentCancellationError):
        listing.list_files(fabric.workspace_experiments, fabric, 'project-copy',
                           principal_id='user', cancel_check=lambda: True)
    assert invoke(services, context).ok
    assert not native.calls


def test_directory_mutation_refuses_mixed_listing(tmp_path, monkeypatch):
    _, _, services, context, root = environment(tmp_path, monkeypatch)
    real = listing.os.scandir

    @contextmanager
    def changed(path):
        with real(path) as entries:
            yield entries
        value = path.stat()
        os.utime(path, ns=(value.st_atime_ns, value.st_mtime_ns + 1_000_000_000))

    monkeypatch.setattr(listing.os, 'scandir', changed)
    assert invoke(services, context).status == 409
    assert (root / 'nested/data.bin').read_bytes() == b'\x00\xff'


def test_link_cannot_disclose_an_outside_tree(tmp_path, monkeypatch):
    _, _, services, context, root = environment(tmp_path, monkeypatch)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'secret-name.txt').write_text('private', encoding='utf-8')
    try:
        (root / 'linked').symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f'OS does not permit this symlink fixture: {exc}')
    response = invoke(services, context)
    assert response.status == 400 and 'secret-name' not in str(response.as_dict())
    narrowed = invoke(services, context, directory='linked/')
    assert narrowed.status == 400 and 'secret-name' not in str(narrowed.as_dict())


@pytest.mark.parametrize('version', [35, 36])
def test_previous_discovery_definitions_remain_exact(version):
    catalog = application_service_tool_catalog(_specialist_service('workspaces.read', []),
        principal_id='capsule/reviewer', discovery_version=version)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)
    # Verified against saved C177 source before adding the listing action.
    assert registry.catalog_sha256 == '7c3f807034d9d2d3a004af8246b159a2238040666e36d04c2c6f48810b48aa43'


def test_generic_and_typed_listing_reach_same_service_without_extra_authority(tmp_path, monkeypatch):
    _, native, services, _, _ = environment(tmp_path, monkeypatch)
    catalog = application_service_tool_catalog(services, principal_id='user',
        allowed_capability_ids=('workspaces.read',), discovery_version=37)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=37)
    generic = registry.resolve('application.workspaces.read', '1.0.0')
    typed = registry.resolve('application.workspaces.files', '1.0.0')
    binding = default_harness_routing_policy().bind('operation.application-service.worker',
        _chat_binding().route, core_system_prompt='Read only.')
    context = _context(tmp_path, binding)
    assert '"action":"experiment_files"' in registry.schema('application.workspaces.read', binding)['description']
    with pytest.raises(MediatedToolPermissionDenied):
        registry.schema('application.workspaces.files', binding)
    a = generic.handler(context, {'payload_json': json.dumps({'action': 'experiment_files', 'experiment_id': 'project-copy'})})
    b = typed.handler(context, typed.definition.validate_arguments({'experiment_id': 'project-copy'}))
    assert a == b and a['ok']
    assert typed.definition.effect == 'read_only' and not typed.definition.approval_required
    with pytest.raises(ApplicationServiceError):
        generic.handler(context, {'payload_json': '{"action":"experiment_run","experiment_id":"project-copy"}'})
    assert not native.calls


@pytest.mark.parametrize('directory', ['nested/', 'nested\\'])
def test_directory_suffix_lists_same_owned_files_and_pages(tmp_path, monkeypatch, directory):
    _, native, services, context, root = environment(tmp_path, monkeypatch)
    original = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()}
    canonical = invoke(services, context, directory='nested', limit=1).as_dict()['result']
    response = invoke(services, context, directory=directory, limit=1)
    assert response.ok, response.as_dict()
    assert response.as_dict()['result'] == canonical
    second = invoke(services, context, directory=directory, after_path=canonical['next_after_path']).as_dict()['result']
    assert [x['path'] for x in second['files']] == ['nested/worker.py']
    assert not second['has_more']
    assert not native.calls
    assert original == {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()}
