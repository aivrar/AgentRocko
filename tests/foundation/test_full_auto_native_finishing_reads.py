"""Native renderer/finisher reads keep old grants and bounded local authority."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.mediated_application_services import _VME_RENDER_READ_ACTIONS, _MEDIA_FINISH_READ_ACTIONS
from .test_task_execution_authorization import PROMPT, USER, grant, invocation, task  # noqa: F401
from .test_workflow_task_requirements import create_from_user
from .test_orchestration_workflow_runtime import _clear

READS=[('application.vme.render', action) for action in ('analyze', 'operation', 'events', 'capabilities')]
READS += [('application.media.finish', action) for action in ('analyze', 'status', 'events', 'capabilities')]


@pytest.mark.parametrize('version',[21,22])
@pytest.mark.parametrize('tool,action',READS)
def test_native_read_is_prospective_exact_bounded_and_revocable(task,monkeypatch,version,tool,action):  # noqa: F811
    scenario,runtime,authority=task
    monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION',version)
    grant(task,maximum=1)
    create_from_user(scenario,runtime,PROMPT)
    reply=scenario.worker.reply
    def worker(document):
        if document['assignment']['workload_id']=='wa':
            call=invocation(scenario,document,action=action,tool=tool)
            approval=authority.authorize(call)
            if version==21:
                assert approval is None
                assert authority.status(USER,capsule_id='rocko')['grants'][0]['effects_used']==0
            else:
                assert approval is not None
                assert authority.authorize(call,previous=approval)==approval
                assert authority.status(USER,capsule_id='rocko')['grants'][0]['effects_used']==1
                with pytest.raises(MediatedToolPermissionDenied,match='limit reached'):
                    authority.authorize(invocation(scenario,document,action=action,tool=tool,nonce='second-read'))
                authority.revoke(USER,capsule_id='rocko',request_id='requirements-user')
                with pytest.raises(MediatedToolPermissionDenied,match='revoked'):
                    authority.authorize(call,previous=approval)
        return reply(document)
    scenario.worker.reply=worker
    assert scenario.run()['status']=='accepted'
    _clear(scenario.broker)


def test_versioned_addition_is_exactly_existing_read_projections():
    from agent_rocko.task_execution_authorization import _ACTIONS_V20, _ACTIONS_V22
    assert _ACTIONS_V22['application.vme.render']-_ACTIONS_V20['application.vme.render']==_VME_RENDER_READ_ACTIONS
    assert _ACTIONS_V22['application.media.finish']-_ACTIONS_V20['application.media.finish']==_MEDIA_FINISH_READ_ACTIONS
    for tool,actions in _ACTIONS_V20.items():
        if tool not in {'application.vme.render','application.media.finish'}:
            assert _ACTIONS_V22[tool]==actions
    assert 'probe_encoders' not in _ACTIONS_V22['application.vme.render']
    assert 'forget' not in _ACTIONS_V22['application.media.finish']
