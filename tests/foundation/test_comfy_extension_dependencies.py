from email.message import Message
from importlib import metadata
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_extension_dependencies import inspect_dependencies
from agent_rocko.comfy_extensions import ComfyExtensionError


def distribution(version='1.0', requires=None, extras=(), python=None):
    meta = Message()
    for extra in extras:
        meta['Provides-Extra'] = extra
    if python:
        meta['Requires-Python'] = python
    return SimpleNamespace(version=version, requires=requires or [], metadata=meta)


def lookup(values):
    def find(name):
        if name not in values:
            raise metadata.PackageNotFoundError(name)
        return values[name]
    return find


def test_declared_extras_transitive_dependencies_and_markers_do_not_import_code(tmp_path):
    (tmp_path/'__init__.py').write_text('raise RuntimeError("never import me")')
    (tmp_path/'requirements.txt').write_text('main[fast]>=1\nabsent; python_version < "1.0"\n')
    graph = {'main': distribution(requires=['base>=1', 'accelerator; extra == "fast"', 'unused; extra == "unused"'], extras=['fast', 'unused']),
             'base': distribution(requires=['main>=1']), 'accelerator': distribution()}
    report = inspect_dependencies(tmp_path, lookup=lookup(graph))
    assert report['declared_requirements_satisfied']
    assert not report['execution_qualified']
    assert set(report['distributions']) == {'main', 'base', 'accelerator'}
    assert any(row['status'] == 'not_applicable' for row in report['requirements'])
    assert report['effects'] == {'installs_packages': False, 'runs_extension_code': False}


def test_nested_includes_constraints_and_changed_environment_change_review(tmp_path):
    (tmp_path/'requirements.txt').write_text('-r requirements/common.txt\n-c constraints.txt\n')
    (tmp_path/'requirements').mkdir()
    (tmp_path/'requirements/common.txt').write_text('some_package >=1 # readable comment\n')
    (tmp_path/'constraints.txt').write_text('some-package<2\n')
    first = inspect_dependencies(tmp_path, lookup=lookup({'some-package': distribution('1.5')}))
    assert first['declared_requirements_satisfied'] and len(first['declarations']) == 3
    newer = inspect_dependencies(tmp_path, lookup=lookup({'some-package': distribution('2.5')}))
    assert not newer['declared_requirements_satisfied']
    assert any(row['code'] == 'constraint_conflict' for row in newer['blockers'])
    assert first['review_sha256'] != newer['review_sha256']


def test_project_optional_groups_are_explicit_and_unknown_groups_fail(tmp_path):
    (tmp_path/'pyproject.toml').write_text('[project]\nrequires-python = ">=3.11"\ndependencies = ["base"]\n[project.optional-dependencies]\nvideo = ["codec>=2"]\n')
    graph = lookup({'base': distribution(), 'codec': distribution('2.1')})
    base = inspect_dependencies(tmp_path, lookup=graph)
    assert 'codec' not in base['distributions']
    assert base['available_extras'] == {'video': 1}
    selected = inspect_dependencies(tmp_path, extras=['video'], lookup=graph)
    assert selected['declared_requirements_satisfied'] and 'codec' in selected['distributions']
    unknown = inspect_dependencies(tmp_path, extras=['missing'], lookup=graph)
    assert any(row['code'] == 'unknown_extra' for row in unknown['blockers'])


def test_missing_conflicting_python_extra_and_direct_sources_are_not_ready(tmp_path):
    (tmp_path/'requirements.txt').write_text('missing\nold>=2\nfuture\nplain[missing]\nexternal @ https://example.com/code.zip\n--extra-index-url https://example.com\n')
    graph = lookup({'old': distribution(), 'future': distribution(python='>=99'), 'plain': distribution()})
    report = inspect_dependencies(tmp_path, lookup=graph)
    codes = {row['code'] for row in report['blockers']}
    assert {'missing', 'version_conflict', 'python_version_conflict', 'unknown_package_extra', 'direct_source', 'unsupported_pip_option'} <= codes
    assert not report['declared_requirements_satisfied']


def test_installation_hooks_and_dynamic_metadata_are_not_executed_or_ignored(tmp_path):
    (tmp_path/'install.py').write_text('raise RuntimeError("must not execute")')
    (tmp_path/'pyproject.toml').write_text('[project]\ndynamic = ["dependencies"]\n')
    report = inspect_dependencies(tmp_path, lookup=lookup({}))
    assert {row['code'] for row in report['blockers']} == {'installation_hook', 'dynamic_dependencies'}
    assert report['warnings']


def test_declaration_paths_cycles_limits_and_cancel_are_bounded(tmp_path, monkeypatch):
    (tmp_path/'requirements.txt').write_text('-r ../outside.txt\n')
    with pytest.raises(ComfyExtensionError, match='inside'):
        inspect_dependencies(tmp_path)
    (tmp_path/'requirements.txt').write_text('-r requirements.txt\n')
    with pytest.raises(ComfyExtensionError, match='cycle'):
        inspect_dependencies(tmp_path)
    (tmp_path/'requirements.txt').write_text('large\n')
    with monkeypatch.context() as patch:
        patch.setattr('agent_rocko.comfy_extension_dependencies.MAX_DECLARATION_BYTES', 2)
        with pytest.raises(ComfyExtensionError, match='bounded'):
            inspect_dependencies(tmp_path)
    def cancel():
        raise RuntimeError('cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        inspect_dependencies(tmp_path, check_active=cancel)


def test_linked_declarations_are_refused(tmp_path):
    (tmp_path/'outside.txt').write_text('pkg')
    root = tmp_path/'extension'
    root.mkdir()
    try:
        (root/'requirements.txt').symlink_to(tmp_path/'outside.txt')
    except OSError:
        pytest.skip('Symlinks unavailable')
    with pytest.raises(ComfyExtensionError, match='links'):
        inspect_dependencies(root)


def test_invalid_transitive_metadata_does_not_claim_satisfied(tmp_path):
    (tmp_path/'requirements.txt').write_text('main\n')
    report = inspect_dependencies(tmp_path, lookup=lookup({'main': distribution(requires=['not a requirement !!!'])}))
    assert not report['declared_requirements_satisfied']
    assert report['blockers'][0]['code'] == 'invalid_metadata_requirement'


def test_inspection_service_scopes_and_directory_identity(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_extensions import ComfyExtensionInventory
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from .test_comfy_extensions import _directory

    inventory = ComfyExtensionInventory(tmp_path/'state', tmp_path/'source')
    node = inventory.root/'Example'
    node.mkdir(parents=True)
    (node/'requirements.txt').write_text('packaging>=20\n')
    directory, lifecycle = _directory(tmp_path, inventory)
    runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'), ProductArtifactStore(tmp_path/'artifacts'), PrivateWorkerComfyInstanceProvider(lifecycle))
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, supervisors=directory))
    payload = {'action': 'extension_dependencies', 'name': 'Example'}
    context = ApplicationServiceContext('dependency-check', ApplicationPrincipal.internal('tester', ()))
    assert not registry.invoke('comfy.manage', context, payload).ok
    context = ApplicationServiceContext('dependency-check', ApplicationPrincipal.internal('tester', ('comfy:manage',)))
    result = registry.invoke('comfy.manage', context, payload)
    assert result.ok and result.result['name'] == 'Example'
    assert result.result['declared_requirements_satisfied']
    assert not registry.invoke('comfy.manage', context, {**payload, 'name': '../Example'}).ok
