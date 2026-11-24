"""Managed payload state remains independent of immutable Python rootfs state."""

import json
from pathlib import Path

import jsonschema
import pytest

from agent_rocko.optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
    OptionalComponentStateError,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)


ROOT = Path(__file__).resolve().parents[2]
WHISPER_REF = '31243bad24cc746f07d4c8bfdd2d974872cb1803'
WHISPER_GROUPS = [
    'python.media-core',
    'python.accelerated-inference',
    'python.speech-transcription',
]
ROOTFS_GROUPS = ['python.accelerated-inference', 'python.vllm-runtime']


def _json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _entry_bytes(entry):
    return json.dumps(entry, sort_keys=True, separators=(',', ':')).encode('utf-8')


def test_actual_catalog_preserves_exact_whisper_content_contract():
    catalog = load_optional_component_catalog()
    assert catalog == validate_optional_component_catalog(
        _json(ROOT / 'config/product/optional-components.json')
    )
    schema = _json(ROOT / 'contracts/product/optional-component-catalog.schema.json')
    jsonschema.Draft202012Validator(schema).validate(catalog)
    whisper = next(item for item in catalog['components'] if item['id'] == 'tts.whisper')
    assert whisper['install_method'] == 'managed_content'
    assert whisper['default_installed'] is False
    assert whisper['expensive'] is True
    assert whisper['requires_build'] is False
    assert whisper['depends_on'] == ['tts.core']
    assert whisper['shared_dependency_groups'] == WHISPER_GROUPS
    assert whisper['target'] == {
        'version': '20250625+base',
        'ref': WHISPER_REF,
        'source': 'config/product/component-packs/tts.whisper.json',
        'qualification_status': 'qualified',
        'update_policy': 'explicit_check',
    }
    assert whisper['estimate'] == {
        'download_bytes': 145263870,
        'install_seconds': None,
        'build_seconds': 0,
    }
    lock = _json(ROOT / whisper['target']['source'])
    assert lock['entry_id'] == 'tts.whisper'
    assert lock['activation'] == 'managed_content_view'
    assert lock['version'] == whisper['target']['version']
    assert lock['ref'] == whisper['target']['ref']
    assert {item['relative_path'] for item in lock['files']} == {
        'whisper/base.pt', 'LICENSE', 'sbom/cyclonedx.json',
    }
    assert lock['licenses'][0]['acceptance_required'] is True


def test_actual_whisper_plans_preserve_dependencies_and_confirmation():
    catalog = load_optional_component_catalog()
    planner = OptionalComponentPlanner(catalog)
    schema = _json(ROOT / 'contracts/product/optional-component-plan.schema.json')
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    components = {item['id']: item for item in catalog['components']}
    groups = {item['id']: item for item in catalog['shared_dependency_groups']}
    plans = []
    for confirmed in (False, True):
        plan = planner.plan(['tts.whisper'], expensive_work_confirmed=confirmed)
        validator.validate(plan)
        assert plan['selected_components'] == ['tts.whisper']
        assert {'tts.whisper', 'tts.core'} <= set(plan['resolved_components'])
        rows = {item['id']: item for item in plan['components']}
        assert set(rows) == set(plan['resolved_components'])
        assert rows['tts.whisper']['install_method'] == 'managed_content'
        assert rows['tts.core']['install_method'] == 'built_in'
        assert rows['tts.whisper']['target'] == components['tts.whisper']['target']
        expected_groups = {
            group_id
            for component_id in plan['resolved_components']
            for group_id in components[component_id]['shared_dependency_groups']
        }
        group_ids = [item['id'] for item in plan['shared_dependency_groups']]
        assert len(group_ids) == len(set(group_ids))
        assert set(group_ids) == expected_groups
        assert set(WHISPER_GROUPS) <= set(group_ids)
        assert 'system.media-core' in group_ids
        assert len([group_id for group_id in group_ids if groups[group_id]['kind'] == 'python']) == 4
        assert plan['confirmation']['confirmed'] is confirmed
        assert plan['confirmation']['required'] is (not confirmed)
        assert 'tts.whisper' in plan['confirmation']['expensive_components']
        assert plan['executes_commands'] is False
        if not confirmed:
            assert plan['execution_ready'] is False
        plans.append(plan)
    assert plans[0]['plan_digest'] != plans[1]['plan_digest']
    assert plans[0]['components'] == plans[1]['components']
    assert plans[0]['shared_dependency_groups'] == plans[1]['shared_dependency_groups']
    assert plans[0]['confirmation']['expensive_components'] == plans[1]['confirmation']['expensive_components']


def _installed_payload_state(authority):
    state = authority.record_component_state(
        'cli.codex',
        status='installed',
        expected_revision=0,
        installed_version='0.150.1',
        installed_ref='rust-v0.150.1',
        operation_id='native-install',
    )
    state = authority.record_component_state(
        'tts.whisper',
        status='installed',
        expected_revision=state['revision'],
        installed_version='20250625+base',
        installed_ref=WHISPER_REF,
        shared_dependency_groups=WHISPER_GROUPS,
        operation_id='managed-whisper-install',
    )
    soundfont = next(
        item for item in authority.catalog['components']
        if item['id'] == 'vme.audio.soundfont'
    )
    assert soundfont['install_method'] == 'donor_transfer'
    assert soundfont['target']['qualification_status'] == 'qualified'
    return authority.record_component_state(
        soundfont['id'],
        status='installed',
        expected_revision=state['revision'],
        installed_version=soundfont['target']['version'],
        installed_ref=soundfont['target']['ref'],
        shared_dependency_groups=soundfont['shared_dependency_groups'],
        operation_id='managed-soundfont-install',
    )


def test_native_and_managed_content_survive_rootfs_activation_lean_and_restart(tmp_path):
    state_root = tmp_path / 'state'
    authority = OptionalComponentStateAuthority(state_root)
    initial = _installed_payload_state(authority)
    preserved = {
        component_id: _entry_bytes(initial['components'][component_id])
        for component_id in ('cli.codex', 'tts.whisper', 'vme.audio.soundfont')
    }

    def assert_preserved(state):
        for component_id, expected in preserved.items():
            # Includes exact installed identity, operation ID, and timestamp.
            assert _entry_bytes(state['components'][component_id]) == expected

    active = authority.reconcile_rootfs_projection(
        expected_revision=initial['revision'],
        operation_id='unrelated-rootfs-activation',
        installed_component_ids=['inference.vllm'],
        installed_dependency_group_ids=ROOTFS_GROUPS,
    )
    assert active['components']['inference.vllm']['status'] == 'installed'
    assert_preserved(active)

    authority = OptionalComponentStateAuthority(state_root)
    restarted = authority.load()
    assert_preserved(restarted)
    replayed = authority.reconcile_rootfs_projection(
        expected_revision=restarted['revision'],
        operation_id='rootfs-activation-replay',
        installed_component_ids=['inference.vllm'],
        installed_dependency_group_ids=ROOTFS_GROUPS,
    )
    assert replayed['revision'] == active['revision']
    assert replayed['components'] == active['components']
    assert replayed['shared_dependency_groups'] == active['shared_dependency_groups']
    assert_preserved(replayed)

    lean = authority.reconcile_rootfs_projection(
        expected_revision=replayed['revision'],
        operation_id='rootfs-lean',
        installed_component_ids=[],
        installed_dependency_group_ids=[],
    )
    assert lean['components']['inference.vllm']['status'] == 'absent'
    assert_preserved(lean)

    authority = OptionalComponentStateAuthority(state_root)
    restarted = authority.load()
    assert_preserved(restarted)
    lean_replay = authority.reconcile_rootfs_projection(
        expected_revision=restarted['revision'],
        operation_id='rootfs-lean-replay',
        installed_component_ids=[],
        installed_dependency_group_ids=[],
    )
    assert lean_replay['revision'] == lean['revision']
    assert lean_replay['components'] == lean['components']
    assert lean_replay['shared_dependency_groups'] == lean['shared_dependency_groups']
    assert_preserved(lean_replay)


@pytest.mark.parametrize('already_installed', [False, True])
def test_rootfs_cannot_claim_whisper_or_advance_state(tmp_path, already_installed):
    state_root = tmp_path / 'state'
    authority = OptionalComponentStateAuthority(state_root)
    if already_installed:
        _installed_payload_state(authority)
    before = authority.load()
    with pytest.raises(OptionalComponentStateError, match='component is not rootfs managed'):
        authority.reconcile_rootfs_projection(
            expected_revision=before['revision'],
            operation_id='invalid-rootfs-content-claim',
            installed_component_ids=['tts.whisper'],
            installed_dependency_group_ids=WHISPER_GROUPS,
        )
    after = OptionalComponentStateAuthority(state_root).load()
    assert after['revision'] == before['revision']
    assert after['components'] == before['components']
    assert after['shared_dependency_groups'] == before['shared_dependency_groups']
    assert after['updated_at'] == before['updated_at']
    assert after['catalog_fingerprint'] == before['catalog_fingerprint']
