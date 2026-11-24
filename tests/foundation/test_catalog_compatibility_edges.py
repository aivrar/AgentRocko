"""Catalog rollback keeps read views usable and refuses unavailable base packs."""
import json
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.component_packs import QualifiedPackCacheProvider
from agent_rocko.optional_components import OptionalComponentStateAuthority
from .test_component_packs import _runtime
from .test_optional_release_scopes import release_fixture, install_scope
from agent_rocko.optional_release_scopes import OptionalReleaseScopes


def test_missing_bundled_pack_is_not_an_install_offer(tmp_path):
    manager, state, artifacts, lock, payload, sbom = _runtime(tmp_path)
    for row in lock['files']:
        row['source_uri'] = 'ar-bundled://product/' + row['relative_path']
    manager.locks['cli.codex'] = lock
    manager.artifact_provider = QualifiedPackCacheProvider(tmp_path/'cache', bundled_roots=[tmp_path/'bundle'])
    assert manager.qualified_pack_ids == ()
    assert manager.unavailable_bundled_pack_ids == ('cli.codex',)
    for row in lock['files']:
        p = tmp_path/'bundle'/row['relative_path']; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(payload if row['role']=='content' else sbom)
    assert manager.qualified_pack_ids == ('cli.codex',)


def test_selection_outside_old_catalog_is_retained_and_does_not_break_views(tmp_path, caplog):
    state = OptionalComponentStateAuthority(tmp_path/'base')
    scopes = OptionalReleaseScopes(tmp_path/'state', tmp_path/'runtime', catalog=state.catalog)
    release = release_fixture()
    scope = install_scope(tmp_path/'install', scopes, *release)
    scopes.activate(scope, expected_revision=0)
    before = scopes.selected(release[0]['component_id'])
    old_catalog = {**state.catalog, 'components':[r for r in state.catalog['components']
        if r['id'] != release[0]['component_id']]}
    old_state = OptionalComponentStateAuthority(tmp_path/'old-base', catalog=old_catalog)
    # No selected() call for an unknown row; its durable record is not modified.
    catalog, view = scopes.read_view(old_state)
    assert catalog == old_catalog
    assert 'Retaining optional release selection' in caplog.text
    assert scopes.selected(release[0]['component_id']) == before


def test_strata_probes_use_the_preparation_helper_environment(tmp_path):
    from agent_rocko.strata_release_preparation import probe_installed_components
    calls = []
    def run(phase, command, **options):
        calls.append((command, options['environment_overrides']))
        return SimpleNamespace(status='completed', returncode=0, as_dict=lambda: {'status':'completed'})
    probe_installed_components(tmp_path, SimpleNamespace(run=run), timeout_seconds=120)
    assert len(calls) == 4
    for command, env in calls:
        assert env['STRATA_GGUF_PY'] == str(tmp_path/'strata/source/third_party/llama.cpp/gguf-py')
        assert env['CUDA_VISIBLE_DEVICES'] == ''


def test_strata_low_disk_refuses_before_downloading_or_creating_stage(tmp_path, monkeypatch):
    import threading
    from agent_rocko import python_release_preparation as module
    from agent_rocko.strata_release_preparation import component_review
    from .test_strata_release_preparation import publisher
    release, metadata = publisher()
    review = component_review(release, architecture='x86_64',
        fetcher=SimpleNamespace(fetch=lambda *a, **k:json.dumps(metadata).encode()))
    monkeypatch.setattr(module.shutil, 'disk_usage', lambda p: SimpleNamespace(free=1024))
    calls = []
    preparer = module.PythonReleasePreparer(runner=None, request_factory=None,
        downloader=lambda *a, **k:calls.append(a))
    import pytest
    with pytest.raises(RuntimeError, match='no component was downloaded'):
        preparer.prepare(review, tmp_path/'stage', architecture='x86_64', cancellation=threading.Event())
    assert calls == [] and not (tmp_path/'stage').exists()


def test_contained_runner_only_allows_the_exact_strata_help_environment(tmp_path, monkeypatch):
    from agent_rocko.optional_native_installation import ParentOwnedPreparationRunner
    from agent_rocko import optional_native_installation as module
    import pytest
    runner = object.__new__(ParentOwnedPreparationRunner)
    runner.root = tmp_path
    overrides = dict(CUDA_VISIBLE_DEVICES='',
        STRATA_GGUF_PY=str(tmp_path/'strata/source/third_party/llama.cpp/gguf-py'))
    commands = [str(tmp_path/'python/bin/python3.12'), '-I','-B','helper.py','--help']
    class Admitted(Exception): pass
    def launch(args, **options):
        assert options['env']['STRATA_GGUF_PY'] == overrides['STRATA_GGUF_PY']
        assert options['env']['CUDA_VISIBLE_DEVICES'] == ''
        raise Admitted()
    monkeypatch.setattr(module.subprocess,'Popen',launch)
    with pytest.raises(Admitted):
        runner.run('help-probe',commands,cwd=tmp_path,timeout_seconds=5,environment_overrides=overrides)
    for env, phase, args in [
        ({**overrides,'HTTP_PROXY':'http://elsewhere'}, 'help-probe',commands),
        ({**overrides,'STRATA_GGUF_PY':str(tmp_path/'wrong')}, 'help-probe',commands),
        ({**overrides,'CUDA_VISIBLE_DEVICES':'0'}, 'help-probe',commands),
        (overrides,'python-resolve',commands),
        (overrides,'help-probe',[*commands[:-1],'--serve']),
    ]:
        with pytest.raises(ValueError, match='arbitrary process environment'):
            runner.run(phase,args,cwd=tmp_path,timeout_seconds=5,environment_overrides=env)
