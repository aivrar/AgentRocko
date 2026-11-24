from types import SimpleNamespace

import pytest

from agent_rocko import optional_native_installation as installation


@pytest.mark.parametrize(('already_prepared', 'requested', 'lease_seconds', 'installation_budget'), [
    (True, 900, 3600, 900),
    (True, 7200, 3600, 1800),
    (False, 7200, 3600, 1800),
    (True, 7200, 1800, 1795),
    (False, 7200, 300, 295),
    (False, 7200, 5, None),
])
def test_build_budget_and_bounded_installation_are_separate(
        tmp_path, monkeypatch, already_prepared, requested, lease_seconds, installation_budget):
    component = 'inference.llama-cpp.buun'
    scope = 'c' * 64
    observed = {}
    source = {'version': 'test', 'revision': 'b' * 40}
    preparation = {'recipe': 'llama-cmake', 'release': source}
    review = {'preparation': preparation, 'selection_revision': 0}

    def install(component_id, plan, **kwargs):
        # Exercise the actual native installer's stage contract. The previous
        # code forwarded7200 here and failed after completing compilation.
        assert 1 <= kwargs['timeout_seconds'] <= 1800
        assert kwargs['timeout_seconds'] + 5 <= lease_seconds
        assert component_id == component and plan == {'ready': True}
        observed['install_budget'] = kwargs['timeout_seconds']
        return SimpleNamespace(as_dict=lambda: {'status': 'installed'})

    scoped = SimpleNamespace(plan=lambda *_args, **_kwargs: {'ready': True}, install=install)
    scopes = SimpleNamespace(
        native_manager=lambda *_args, **_kwargs: scoped,
        prepare=lambda *_args: scope,
        retain_native_artifact=lambda *_args: None,
        selected=lambda *_args: None,
        activate=lambda *_args, **_kwargs: None,
    )
    releases = SimpleNamespace(
        validate_bundle=lambda *_args, **_kwargs: review,
        prepared=lambda *_args, **_kwargs: scope if already_prepared else None,
        retain_prepared=lambda *_args, **_kwargs: None,
    )

    def prepare(_review, _directory, **kwargs):
        assert not already_prepared, 'a retained compiled release must not rebuild'
        observed['build_budget'] = kwargs['timeout_seconds']
        return {'lock': {}, 'artifact_path': tmp_path / 'prepared.tar.gz'}

    monkeypatch.setattr(installation, 'OptionalReleaseScopes', lambda *_args, **_kwargs: scopes)
    monkeypatch.setattr(installation, 'OptionalNativeReleases', lambda **_kwargs: releases)
    monkeypatch.setattr(installation, 'DurableJobDocumentStore', lambda *_args: None)
    monkeypatch.setattr(installation, 'load_optional_component_catalog', lambda: {})
    monkeypatch.setattr(installation, 'ParentOwnedPreparationRunner', lambda *_args: None)
    monkeypatch.setattr(installation, 'NativeReleasePreparer', lambda **_kwargs: SimpleNamespace(prepare=prepare))
    monkeypatch.setattr(installation, 'write_document', lambda *_args: None)
    monkeypatch.setattr(installation, 'remove_managed_directory', lambda *_args: None)
    manager = SimpleNamespace(state_root=tmp_path / 'state', install_root=tmp_path / 'runtime',
        cache_root=tmp_path / 'cache', log_root=tmp_path / 'logs')
    value = {'operation_id': 'inline-budget-test', 'component_id': component, 'timeout_seconds': requested,
        'reviewed_bundle': {'upstream_review': {'review_reference': 'review', 'preparation': preparation}}}
    receipt = SimpleNamespace(request=SimpleNamespace(requested=SimpleNamespace(cpu_millicores=4000)))
    resource = SimpleNamespace(configuration=SimpleNamespace(lease_duration_seconds=lease_seconds))
    if installation_budget is None:
        with pytest.raises(ValueError, match='five seconds reserved'):
            installation.install_current_native(value, manager=manager, resource=resource,
                parent_receipt=receipt, parent_probe=None, jobs_root=tmp_path / 'jobs')
        assert observed == {}, 'impossible installation lease must fail before compilation'
        return
    result = installation.install_current_native(value, manager=manager, resource=resource,
        parent_receipt=receipt, parent_probe=None, jobs_root=tmp_path / 'jobs')
    assert observed['install_budget'] == installation_budget
    assert observed.get('build_budget') == (None if already_prepared else requested)
    assert result['selected_release']['activated'] is True
    assert result['components'] == [{'component_id': component, 'update_phase': 'updated'}]
