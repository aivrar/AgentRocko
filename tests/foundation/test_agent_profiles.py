from copy import deepcopy
from dataclasses import replace

import pytest

from agent_rocko.agent_profiles import AgentProfiles, JobDocumentConflict
from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.contract_spine.json_value import thaw_json_value
from .test_conversation_branches import setup, request


def profile():
    return {"profile_id": "research", "description": "A concise evidence reviewer", "template": {
        "name": "Research lead", "objective": "Read the supplied evidence and report uncertainties.",
        "capsule_kind": "sub_orchestrator", "project_ids": [], "capability_ids": ["history.read"],
        "can_create_children": False, "max_descendant_depth": 0, "model_route_ref": None}}


def test_profiles_are_private_durable_versioned_and_do_not_execute(tmp_path):
    path = tmp_path / 'profiles.sqlite3'
    profiles = AgentProfiles(path)
    one = profile()
    saved = profiles.save('first-party-ui:one', profiles=[one], default_profile_id='research',
        expected_revision=0, command_id='save-one')
    assert saved['revision'] == 1
    assert AgentProfiles(path).read('first-party-ui:two') == saved
    assert AgentProfiles(path).read('capsule/rocko')['profiles'] == []
    assert profiles.save('user', profiles=[one], default_profile_id='research',
        expected_revision=0, command_id='save-one') == saved
    changed = deepcopy(one)
    changed['template']['objective'] = 'Different objective'
    with pytest.raises(JobDocumentConflict):
        profiles.save('user', profiles=[changed], default_profile_id=None, expected_revision=0, command_id='stale')
    profiles.save('user', profiles=[], default_profile_id=None, expected_revision=1, command_id='remove')
    assert profiles.read('user')['revision'] == 2
    assert profiles.read('user')['profiles'] == []
    # Owner-scoped command IDs cannot replay the user's earlier command.
    other = profiles.save('capsule/rocko', profiles=[], default_profile_id=None, expected_revision=0, command_id='save-one')
    assert other['profiles'] == []


def test_master_can_use_operator_profiles_without_merging_other_agents_private_profiles(tmp_path):
    AgentProfiles(tmp_path/'profiles').save('capsule/my-master', profiles=[profile()], default_profile_id=None, expected_revision=0, command_id='old-private')
    profiles = AgentProfiles(tmp_path/'profiles', operator_capsule_id='my-master')
    saved = profiles.save('first-party-ui:one', profiles=[profile()], default_profile_id='research', expected_revision=0, command_id='user-save')
    assert profiles.read('capsule/my-master')['profiles'] == saved['profiles']
    assert profiles.read('capsule/my-master')['legacy_private_profiles'] == [profile()]
    assert profiles.read('capsule/worker')['profiles'] == []
    assert profiles.read('capsule/rocko')['profiles'] == []
    updated = profiles.save('capsule/my-master', profiles=[], default_profile_id=None, expected_revision=1, command_id='master-save')
    assert profiles.read('user') == updated


@pytest.mark.parametrize('mutate', [
    lambda p: p['template'].update(bypass_permissions=True),
    lambda p: p['template'].update(capsule_kind='master_orchestrator'),
    lambda p: p['template'].update(can_create_children=True, capsule_kind='worker'),
    lambda p: p['template'].update(max_descendant_depth=True),
    lambda p: p['template'].update(objective='x'*16385),
])
def test_unsupported_or_unsafe_profile_controls_are_rejected(tmp_path, mutate):
    profiles = AgentProfiles(tmp_path/'profiles.sqlite3')
    one = profile()
    mutate(one)
    with pytest.raises(ValueError):
        profiles.save('user', profiles=[one], default_profile_id=None, expected_revision=0, command_id='invalid')
    assert profiles.read('user')['revision'] == 0


def test_api_profile_fields_feed_actual_creation_and_prompt_without_implicit_effect(tmp_path):
    fabric, executor, registry, context = setup(tmp_path)
    before = fabric.agent_graph.snapshot()
    payload = dict(action='profiles_save', profiles=[profile()], default_profile_id='research',
                   expected_revision=0, command_id='save-profile')
    saved = registry.invoke('orchestrators.manage', context, payload)
    assert saved.ok, saved.error_message
    assert fabric.agent_graph.snapshot() == before and executor.requests == []
    reply = registry.invoke('orchestrators.read', context, {'action': 'profiles'})
    assert reply.ok
    values = thaw_json_value(reply.result)['profiles'][0]['template']
    creation = request('fresh', child='profile-child')
    creation.update(values)
    created = registry.invoke('orchestrators.manage', context, creation)
    assert created.ok, created.error_message
    capsule = created.result['capsule']
    assert capsule['objective'] == profile()['template']['objective']
    assert tuple(capsule['capability_ids']) == ('history.read',)
    fabric.chat(capsule_id='profile-child', request_id='profile-chat', prompt='Summarize the task')
    assert any(profile()['template']['objective'] in m.content for m in executor.requests[-1].messages)
    other = replace(context, principal=ApplicationPrincipal.internal('another-user', ('orchestrators:read',)))
    assert registry.invoke('orchestrators.read', other, {'action': 'profiles'}).result['profiles'] == ()


def test_additive_agent_saves_preserve_profiles_and_exact_replays(tmp_path):
    store=AgentProfiles(tmp_path/'preserved.sqlite3')
    original=profile()
    store.save('user',profiles=[original],default_profile_id='research',expected_revision=0,command_id='initial')
    added=deepcopy(original);added['profile_id']='coding'
    with pytest.raises(ValueError,match='cannot remove existing profiles'):
        store.save('user',profiles=[added],default_profile_id=None,expected_revision=1,
            command_id='missing-existing',preserve_existing=True)
    assert store.read('user')['profiles']==[original] and store.read('user')['revision']==1
    args=dict(profiles=[original,added],default_profile_id='research',expected_revision=1,
        command_id='add-coding',preserve_existing=True)
    saved=store.save('user',**args)
    third=deepcopy(original);third['profile_id']='review'
    store.save('user',profiles=[original,added,third],default_profile_id='research',expected_revision=2,
        command_id='add-review',preserve_existing=True)
    assert store.save('user',**args)==saved
    assert store.read('user')['revision']==3 and len(store.read('user')['profiles'])==3
    with pytest.raises(JobDocumentConflict):
        store.save('user',profiles=[added],default_profile_id=None,expected_revision=1,
            command_id='new-stale-command',preserve_existing=True)
