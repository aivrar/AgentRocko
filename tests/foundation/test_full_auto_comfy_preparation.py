"""Only new finite Full-auto grants cover managed Comfy preparation."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied, MediatedToolActionLimitReached
from .test_task_execution_authorization import PROMPT, USER, task, grant, invocation  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('version', [50, 51])
@pytest.mark.parametrize('tool,action', [('application.comfy.manage','model_bind'),
    ('application.comfy.workflows','compile'), ('application.comfy.workflows','preview')])
def test_comfy_preparation_is_prospective_exact_finite_and_revocable(task, monkeypatch, version, tool, action):  # noqa: F811
    scenario, runtime, authority = task
    # Authorization-only fixture; the real completion/file guard is tested
    # against a real Hub below in test_comfy_cross_device_bindings.py.
    scenario.fabric.comfy_model_binding_preview = lambda body: body.get('action') == 'model_bind'
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', version)
    grant(task, maximum=1)
    create_from_user(scenario, runtime, PROMPT)
    reply = scenario.worker.reply
    def work(document):
        if document['assignment']['workload_id'] == 'wa':
            call = invocation(scenario, document, action=action, tool=tool)
            approval = authority.authorize(call)
            if version == 50:
                assert approval is None
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 0
            else:
                assert approval is not None
                assert authority.authorize(call, previous=approval) == approval
                assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
                with pytest.raises(MediatedToolPermissionDenied, match='limit reached'):
                    authority.authorize(invocation(scenario, document, action=action, tool=tool, nonce='extra'))
                authority.revoke(USER, capsule_id='rocko', request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
                    authority.authorize(call, previous=approval)
        return reply(document)
    scenario.worker.reply = work
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_action_delta_is_only_preparation_not_removal_install_or_stop():
    from agent_rocko.task_execution_authorization import _ACTIONS_V50, _ACTIONS_V51
    expected = {'application.comfy.manage': {'model_bind'},
                'application.comfy.workflows': {'compile','preview'}}
    assert set(_ACTIONS_V50) == set(_ACTIONS_V51)
    for tool, old in _ACTIONS_V50.items():
        assert _ACTIONS_V51[tool] == old | expected.get(tool, set())
    assert 'model_unbind' not in _ACTIONS_V51['application.comfy.manage']
    assert 'stop' not in _ACTIONS_V51['application.comfy.manage']


def test_guided_comfy_preparation_keeps_per_call_approval(task):  # noqa: F811
    scenario, runtime, authority = task
    authority.grant(USER, capsule_id='rocko', request_id='requirements-user', prompt=PROMPT,
                    options={'mode':'approval_guided','max_effects':0})
    create_from_user(scenario, runtime, PROMPT)
    reply = scenario.worker.reply
    def work(document):
        if document['assignment']['workload_id'] == 'wa':
            for tool, action in [('application.comfy.manage','model_bind'),
                                 ('application.comfy.workflows','compile')]:
                assert authority.authorize(invocation(scenario, document, tool=tool, action=action)) is None
        return reply(document)
    scenario.worker.reply = work
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)


def test_real_bind_cap_is_shared_exact_replays_free_and_unavailable_source_not_authorized(task):  # noqa: F811
    scenario, runtime, authority = task
    scenario.fabric.comfy_model_binding_preview = lambda body: body.get('source') == 'fixture-listed'
    grant(task, maximum=8)
    create_from_user(scenario, runtime, PROMPT)
    reply = scenario.worker.reply
    from .test_task_build_authorization import _invocation
    def call(document, index, source='fixture-listed'):
        result = _invocation(scenario, document, {'action':'model_bind', 'dry_run':False,
            'source':source, 'fixture_index':index})
        result.tool_id = 'application.comfy.manage'
        return result
    def work(document):
        if document['assignment']['workload_id'] == 'wa':
            assert authority.authorize(call(document, -1, 'not-listed')) is None
            approvals = []
            for index in (1, 2):
                current = call(document, index)
                approved = authority.authorize(current)
                assert approved is not None
                assert authority.authorize(current, previous=approved) == approved
                approvals.append(approved)
            with pytest.raises(MediatedToolActionLimitReached, match='model binding limit'):
                authority.authorize(call(document, 3))
            rows = authority._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user')
            binds = [row for row in rows if row.payload.get('comfy_model_bind') is True]
            assert len(binds) == 2
            assert authority.status(USER, capsule_id='rocko')['grants'][0]['effects_used'] == 2
        return reply(document)
    scenario.worker.reply = work
    assert scenario.run()['status'] == 'accepted'
    _clear(scenario.broker)
