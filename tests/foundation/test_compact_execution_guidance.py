"""New guidance uses existing recipes; saved authority and prompt bytes stay fixed."""
import hashlib
import re

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.task_execution_authorization import _context_text, _POLICY_VERSION
from .test_full_auto_owner_chat_budget import user_input
from .test_task_execution_authorization import USER, grant, task  # noqa: F401

LEGACY_HASHES = {'1': 'a4b3cd81ce5682e6dc6982e1b94b75bf44135e9c275d2efddb0fe21d3fad3053', '2': '048c3ab23817bbda8fa23ee9b7d84f63e4ba25d51ae16138778e61f11350514a', '3': 'efe3870f0562b33472ebecda83e53bf12f1a3d879c43b570f87a31bf6d411dee', '4': '647caa0f452bd804188318293f784dfb9f69ed865aa68b72e7591f1547477785', '5': '9c7871182ce6b672de2ebeecd5835cb3df11506a20b62023af00a5ce20ab83af', '6': 'dfd0dafa4adca64038ed660717476817dbef37ae5018c13a45a818e52dc9e06d', '7': 'cb60c73d8a3265e9aa0fce7e3f2d3062f418a0d98f69d9e9855adae05d99e81c', '8': '9f545b8889ffe05d2080047b7c85e933ebcfd724c0d2c4f686d8cc2167eda042', '9': 'c4a024746df6a0120d11bca608e2c961865057a3281d7be0b975bd137f95a230', '10': '3cfc4918d28c9e7a2153f8571d81ba122397ccb4eaa322e2e2a2a08bc0f6b5bf', '11': '09e66594143b9382e1a3e8560978e67ec1be29ed36cbae43b17eb84a4df964da', '12': '0c621bb1eec438ba2010c6b0906aa83be6aec2ac9eaca7969ca5112d42a45ce7', '13': '95621193236a5f2d289ad3823f480b7d2378b53a60070ebc96a6abbf6f4b4c20', '14': '95621193236a5f2d289ad3823f480b7d2378b53a60070ebc96a6abbf6f4b4c20', '15': 'c6245629b2a3e8f0ec136c0560cafa4d27e233c88a5d4581bda8bf7b1f2629c0', '16': '0ece7181eb1802323b7692812eda1c7639cbf5c3514c1b8b7129de6869d659dc', '17': '0ece7181eb1802323b7692812eda1c7639cbf5c3514c1b8b7129de6869d659dc', '18': '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3', '19': '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3', '20': '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3', '21': '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3', '22': '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3', '23': '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3', '24': 'c7f2dabca740beb4a4c67774bd4630aa62938253f0577ad4e208a06d988c0b6f', '25': '5f58507eaf888a5a3893f15dcc5113498d00bf27eed72981667f39b3516d845c', '26': '5f58507eaf888a5a3893f15dcc5113498d00bf27eed72981667f39b3516d845c', '27': '1ebe908e9122de20d71696a0c0a2dc2aeb32570aab9020b52a1425498eca4f0f', '28': '1ebe908e9122de20d71696a0c0a2dc2aeb32570aab9020b52a1425498eca4f0f', '29': 'f3e1066891463f8b07c117a058c8efa169911f05005da23de82194f5e092d451', '30': 'f3e1066891463f8b07c117a058c8efa169911f05005da23de82194f5e092d451', '31': 'f3e1066891463f8b07c117a058c8efa169911f05005da23de82194f5e092d451', '32': '1f9914225ad85bbfbe13792b4b38d5e425e7cef76c55223804fc6e069fc7baf1'}


def test_coding_work_gets_a_breaker_and_a_last_check_and_saved_grants_keep_their_wording():
    current, saved = _context_text(2, 62), _context_text(2, 61)
    assert 'add a breaker before review' in current and 'add a breaker before review' not in saved
    assert 'go through each thing the user asked for' in current and 'go through each thing' not in saved
    assert 'operation.workspace-edit.worker) depending on the first edit' in current
    assert len(current.encode()) - len(saved.encode()) < 1200


def test_the_breaker_wording_fits_a_fixed_project_and_saved_grants_keep_theirs():
    current, saved = _context_text(2, 63), _context_text(2, 62)
    assert 'that is in editable_paths' in saved and 'that is in editable_paths' not in current
    assert 'on a project with an exact list, one of the listed paths' in current
    assert 'Keep max_repair_rounds at 2 or more' in current and 'neither the worker\'s nor a free route' in current
    assert 'Test what the user promised' in current and 'go through each thing the user asked for' in current


def test_new_work_has_no_breaker_and_keeps_the_last_check_and_saved_grants_keep_their_wording():
    current, saved = _context_text(2, 65), _context_text(2, 64)
    assert 'add a breaker' in saved and 'strong model' in saved
    assert 'breaker' not in current and 'strong model' not in current
    assert 'Set max_repair_rounds to 4' in current and 'its own test step' in current
    assert 'go through each thing the user asked for' in current
    assert len(saved.encode()) - len(current.encode()) > 1000


def test_a_bad_breaker_test_goes_and_a_requested_check_gets_its_own_step():
    current, saved = _context_text(2, 64), _context_text(2, 63)
    assert 'the breaker deletes that test in its one repair' in current and 'deletes that test' not in saved
    assert 'goes in the plan as its own test step' in current and 'its own test step' not in saved


def test_any_version_up_to_the_current_one_is_a_valid_grant_version(task):  # noqa: F811
    from agent_rocko.task_execution_authorization import _POLICY_VERSION
    scenario, _, authority = task
    grant(task)
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority._records(capsule, 'requirements-user')[0].payload['policy_version'] == _POLICY_VERSION


def test_all_saved_guidance_versions_remain_byte_exact_and_new_card_is_bounded():
    assert hashlib.sha256(_context_text(32, 33).encode()).hexdigest() == 'ae3c483ef8de411ba9f334b2bc9df32b3cf6b5885878d79560b88e72ef3b16cd'
    assert len(_context_text(32, 34).encode()) < .65 * len(_context_text(32, 32).encode())
    assert {str(v): hashlib.sha256(_context_text(32, v).encode()).hexdigest()
            for v in range(1, 33)} == LEGACY_HASHES
    assert len(_context_text(32, 33).encode()) < .6 * len(_context_text(32, 32).encode())


def test_every_recipe_in_the_new_index_is_a_real_exact_example():
    from agent_rocko.task_execution_authorization import _CREATIVE_RECIPE_INDEX_V33
    ids = set(re.findall(r'\b(?:creator|vme|comfy|omni|tts|media)-[a-z0-9-]+', _CREATIVE_RECIPE_INDEX_V33))
    examples = {e['id'] for e in load_api_examples()['examples']}
    assert len(ids) >= 15
    assert ids <= examples, ids-examples


def test_saved_grant_keeps_its_old_card_and_new_one_keeps_limits_and_revocation(task, monkeypatch):  # noqa: F811
    scenario, _, authority = task
    capsule = scenario.fabric._chat_capsule('rocko')
    with monkeypatch.context() as old:
        old.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', 32)
        receipt = grant(task)
        saved = authority.context_suffix(capsule, 'requirements-user')
    assert grant(task) == receipt
    assert authority.context_suffix(capsule, 'requirements-user') == saved
    grant(task, request='compact-request')
    user_input(authority, capsule, request_id='compact-request')
    assert authority.context_suffix(capsule, 'compact-request') == _context_text(2, _POLICY_VERSION)
    assert authority.owner_chat_limits(capsule, 'compact-request') == {
        'max_turns': 48, 'max_total_tool_calls': 128, 'task_budget_seconds': 1740}
    authority.revoke(USER, capsule_id='rocko', request_id='compact-request')
    status = authority.status(USER, capsule_id='rocko')['grants']
    current = next(g for g in status if g['request_id'] == 'compact-request')
    assert current['state'] == 'revoked' and current['effects_used'] == 0
    assert authority.context_suffix(capsule, 'compact-request') == _context_text(2, _POLICY_VERSION)
