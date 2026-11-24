"""Saved execution grants keep their exact original instructions."""
import hashlib

import pytest

from agent_rocko.task_execution_authorization import _context_text


@pytest.mark.parametrize('version, expected', [(1, 'a4b3cd81ce5682e6dc6982e1b94b75bf44135e9c275d2efddb0fe21d3fad3053'), (2, '048c3ab23817bbda8fa23ee9b7d84f63e4ba25d51ae16138778e61f11350514a'), (3, 'efe3870f0562b33472ebecda83e53bf12f1a3d879c43b570f87a31bf6d411dee'), (4, '647caa0f452bd804188318293f784dfb9f69ed865aa68b72e7591f1547477785'), (5, '9c7871182ce6b672de2ebeecd5835cb3df11506a20b62023af00a5ce20ab83af'), (6, 'dfd0dafa4adca64038ed660717476817dbef37ae5018c13a45a818e52dc9e06d'), (7, 'cb60c73d8a3265e9aa0fce7e3f2d3062f418a0d98f69d9e9855adae05d99e81c'), (8, '9f545b8889ffe05d2080047b7c85e933ebcfd724c0d2c4f686d8cc2167eda042'), (9, 'c4a024746df6a0120d11bca608e2c961865057a3281d7be0b975bd137f95a230'), (10, '3cfc4918d28c9e7a2153f8571d81ba122397ccb4eaa322e2e2a2a08bc0f6b5bf'), (11, '09e66594143b9382e1a3e8560978e67ec1be29ed36cbae43b17eb84a4df964da'), (12, '0c621bb1eec438ba2010c6b0906aa83be6aec2ac9eaca7969ca5112d42a45ce7'), (13, '95621193236a5f2d289ad3823f480b7d2378b53a60070ebc96a6abbf6f4b4c20'), (14, '95621193236a5f2d289ad3823f480b7d2378b53a60070ebc96a6abbf6f4b4c20'), (15, 'c6245629b2a3e8f0ec136c0560cafa4d27e233c88a5d4581bda8bf7b1f2629c0'), (16, '0ece7181eb1802323b7692812eda1c7639cbf5c3514c1b8b7129de6869d659dc'), (17, '0ece7181eb1802323b7692812eda1c7639cbf5c3514c1b8b7129de6869d659dc'), (18, '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3'), (19, '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3'), (20, '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3'), (21, '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3'), (22, '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3'), (23, '0d2de1d04a872ceed4bf1f706b931566abaa3a54a22542ec09363a97235516c3'), (24, 'c7f2dabca740beb4a4c67774bd4630aa62938253f0577ad4e208a06d988c0b6f'), (25, '5f58507eaf888a5a3893f15dcc5113498d00bf27eed72981667f39b3516d845c'), (26, '5f58507eaf888a5a3893f15dcc5113498d00bf27eed72981667f39b3516d845c'), (27, '1ebe908e9122de20d71696a0c0a2dc2aeb32570aab9020b52a1425498eca4f0f'), (28, '1ebe908e9122de20d71696a0c0a2dc2aeb32570aab9020b52a1425498eca4f0f'), (29, 'f3e1066891463f8b07c117a058c8efa169911f05005da23de82194f5e092d451'), (30, 'f3e1066891463f8b07c117a058c8efa169911f05005da23de82194f5e092d451'), (31, 'f3e1066891463f8b07c117a058c8efa169911f05005da23de82194f5e092d451')])
def test_saved_recipe_context_is_byte_exact(version, expected):
    assert hashlib.sha256(_context_text(32, version).encode()).hexdigest() == expected


def test_new_recipe_is_compact_and_reports_its_continuation_limits():
    text = _context_text(32, 13)
    assert len(text.encode()) < len(_context_text(32, 12).encode())
    assert 'wait_seconds' in text and 'after_artifact_id' in text
    assert 'only a final admitted render has an automatic media notice' in text
    assert 'an awaiting-review checkpoint is not a promised model continuation' in text
