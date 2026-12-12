"""Catalog files and metadata share the exact stopped-app rollback boundary."""
import base64
import csv
import hashlib
import io
import json

import pytest

from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from agent_rocko.catalog_overlay import catalog_overlay_base, overlay_fingerprint
from tests.packaging.test_application_source_update import installed, snapshot, update, write


@pytest.fixture
def adoption(installed):
    app, candidate, bundle = installed
    for root in (app.source, candidate):
        write(root/'pyproject.toml', b'[project]\nname="agent-rocko"\nversion="0.1.0"\n')
    target = load_optional_component_catalog()
    additions = {'inference.strata', 'inference.tqllm', 'inference.magnitude'}
    base = {**target, 'components': [r for r in target['components'] if r['id'] not in additions]}
    base_preset = dict(
        preset_id='local.llama-cpp-stock', version='1.0.0', display_name='Local llama.cpp stock',
        description='Fixture base preset for catalog adoption.', component_ids=['inference.llama-cpp.stock'],
        supported_roles=['worker'], selection_capabilities=['inference.llama-cpp'],
        task_hints=['stock'], selection_priority=4, model_binding='caller_supplied',
    )
    strata_preset = dict(
        preset_id='local.strata', version='1.0.0', display_name='Local Strata',
        description='Fixture added preset for catalog adoption.', component_ids=['inference.strata'],
        supported_roles=['worker'], selection_capabilities=['inference.strata'],
        task_hints=['strata'], selection_priority=5, model_binding='caller_supplied',
    )
    presets = dict(schema_version='1.0.0', catalog_id='agent-rocko.inference-fleet-presets/1',
                   product_id='agent-rocko', presets=[base_preset])
    inputs = {'optional-components.json': base, 'inference-fleet-presets.json': presets}
    rows = list(csv.reader(io.StringIO(app.record.read_text())))
    for name, value in inputs.items():
        data = update.encoded(value)
        source = app.source / 'config/product' / name
        dest = app.prefix / 'agent_rocko_config/product' / name
        write(source, data); write(dest, data); write(candidate / 'config/product' / name, data)
        rows.append([__import__('os').path.relpath(dest, app.site).replace('\\','/'),
            'sha256='+base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('='), str(len(data))])
    output = io.StringIO(); csv.writer(output).writerows(rows); app.record.write_bytes(output.getvalue().encode())
    state = OptionalComponentStateAuthority(app.state, catalog=base)
    state.record_component_state('cli.grok', status='absent', expected_revision=0)
    write(state.root/'catalog-recovery.json', b'old journal stays exact')
    write(app.source.parent/'rootfs-component-build-request.json', update.encoded(dict(
        component_request=dict(catalog_fingerprint=overlay_fingerprint(base), resolved_component_ids=[],
            dependency_identities=[]))))
    write(candidate/'config/product/optional-components.json', update.encoded(target))
    write(candidate/'config/product/inference-fleet-presets.json', update.encoded({**presets,
        'presets': [base_preset, strata_preset]}))
    write(candidate/'config/product/native-host-build-receipt.json', b'not application data')
    plan = app.plan(candidate, local_checkout=True)
    revision = app.prepare(candidate, bundle, plan=plan)
    return app, candidate, bundle, state, base, target, plan, revision


def full_snapshot(app):
    return snapshot(app), {str(p.relative_to(app.state)):p.read_bytes()
        for p in (app.state/'components').glob('*.json')}


def test_catalog_adoption_health_rollback_and_repeat_reopen_are_exact(adoption):
    app, candidate, bundle, state, base, target, plan, revision = adoption
    before = full_snapshot(app)
    assert plan['retained_differences'][0]['path'] == 'config/product/native-host-build-receipt.json'
    result = app.apply(bundle, revision)
    receipt = update.read_json(state.root/'catalog-overlay.json')
    assert catalog_overlay_base(target, {'catalog_fingerprint':overlay_fingerprint(base)}, receipt) == base
    updated = update.read_json(state.path)
    assert updated['revision'] == 2 and updated['catalog_fingerprint'] == overlay_fingerprint(target)
    assert result['catalog_additions'] == ['inference.magnitude','inference.strata','inference.tqllm']
    assert app.plan(candidate, local_checkout=True, allow_empty=True)['changes'] == []
    assert (state.root/'catalog-recovery.json').read_bytes() == b'old journal stays exact'
    app.rollback(bundle, revision)
    assert full_snapshot(app) == before

    assert not app.pending.exists()


@pytest.mark.parametrize('stage', ['journal', 'pending', 'catalog', 'record', 'state', 'overlay', 'active', 'complete'])
def test_interruption_restores_all_originals_before_startup(adoption, monkeypatch, stage):
    app, candidate, bundle, state, base, target, plan, revision = adoption
    before = full_snapshot(app)
    original = update.atomic
    class Outage(BaseException): pass
    def interrupted(path, data):
        original(path, data)
        match = {'journal':'journal.json', 'pending':'pending.json', 'catalog':'optional-components.json',
            'record':'RECORD', 'state':'installed-state.json', 'overlay':'catalog-overlay.json',
            'active':'active.json', 'complete':'complete.json'}[stage]
        if path.name == match and 'originals' not in path.parts:
            raise Outage()
    monkeypatch.setattr(update, 'atomic', interrupted)
    with pytest.raises(Outage): app.apply(bundle, revision)
    monkeypatch.setattr(update, 'atomic', original)
    if app.pending.exists():
        app.recover()
    else:
        # Before pending intent there are no application/state mutations.
        assert full_snapshot(app) == before
        app.apply(bundle, revision)
        app.rollback(bundle, revision)
    assert full_snapshot(app) == before


def test_later_component_work_refuses_rollback_before_changing_anything(adoption):
    app, candidate, bundle, state, base, target, plan, revision = adoption
    app.apply(bundle, revision)
    after = OptionalComponentStateAuthority(app.state, catalog=target)
    after.record_component_state('cli.grok', status='absent', expected_revision=after.observe()['revision'])
    before = full_snapshot(app)
    with pytest.raises(ValueError, match='Later component work'):
        app.rollback(bundle, revision)
    assert full_snapshot(app) == before
    assert not app.pending.exists()


def test_strict_agent_candidate_still_cannot_deliver_catalog(adoption):
    app, candidate, *_ = adoption
    with pytest.raises(ValueError, match='Dependency/build input changed'):
        app.plan(candidate)


def test_dangling_preset_is_refused_before_creating_bundle(adoption):
    app, candidate, *_ = adoption
    path = candidate/'config/product/inference-fleet-presets.json'
    data = update.read_json(path)
    data['presets'][-1]['component_ids'] = ['inference.missing']
    write(path, update.encoded(data))
    with pytest.raises(ValueError, match='references unknown component'):
        app.plan(candidate, local_checkout=True)


def test_embedded_helper_has_no_dependency_on_the_installed_product():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    program = (root/'src/agent_rocko/catalog_overlay.py').read_bytes()+b'\n'+(root/'packaging/linux/update_application_source.py').read_bytes()
    namespace = {'__name__':'embedded_updater'}
    exec(compile(program, '<guardian-embedded>', 'exec'), namespace)
    assert namespace['catalog_overlay_base'].__module__ == 'embedded_updater'
