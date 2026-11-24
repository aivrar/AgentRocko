"""A public search is authorized by the original user's finite opt-in only."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization, validate_execution_policy
from . import test_task_execution_authorization as support
from .test_workflow_task_requirements import create_from_user

task = support.task


def search_invocation(scenario, document, query='public reference'):
    value = support.invocation(scenario, document)
    value.tool_id = 'web.search'
    value.arguments = {'query': query}
    # The existing fixture computes a digest from the operation and arguments.
    value.invocation_sha256 = __import__('hashlib').sha256(json.dumps(
        [value.invocation_sha256, query], sort_keys=True).encode()).hexdigest()
    return value


@pytest.mark.parametrize('failure', ['limit', 'revoked', 'expired', 'wrong_origin'])
def test_public_search_uses_original_grant_and_shared_attempt_limit(task, monkeypatch, failure):
    scenario, runtime, authority = task
    authority.grant(support.USER, capsule_id='rocko', request_id='requirements-user',
        prompt=support.PROMPT, options={'mode':'full_auto', 'max_effects':1, 'allow_public_research':True})
    create_from_user(scenario, runtime, support.PROMPT if failure != 'wrong_origin' else 'Changed request')
    original=scenario.worker.reply
    checked=[]
    def worker(document):
        if document['assignment']['workload_id']=='wa':
            invocation=search_invocation(scenario,document)
            if failure=='wrong_origin':
                with pytest.raises(MediatedToolPermissionDenied,match='original request'):
                    authority.authorize(invocation)
            else:
                approval=authority.authorize(invocation)
                assert approval is not None
                assert TaskExecutionAuthorization(runtime).authorize(invocation,previous=approval)==approval
                assert authority.status(support.USER,capsule_id='rocko')['grants'][0]['effects_used']==1
                assert authority.status(support.USER,capsule_id='rocko')['grants'][0]['allow_public_research'] is True
                if failure=='limit':
                    # Search and creative effects consume the SAME finite count.
                    with pytest.raises(MediatedToolPermissionDenied,match='limit reached'):
                        authority.authorize(support.invocation(scenario,document,nonce='creative'))
                elif failure=='revoked':
                    authority.revoke(support.USER,capsule_id='rocko',request_id='requirements-user')
                    with pytest.raises(MediatedToolPermissionDenied,match='revoked'):
                        authority.authorize(invocation,previous=approval)
                else:
                    monkeypatch.setattr('agent_rocko.task_execution_authorization.time',
                        SimpleNamespace(time_ns=lambda:approval.expires_at_ns))
                    with pytest.raises(MediatedToolPermissionDenied,match='expired'):
                        authority.authorize(invocation,previous=approval)
            checked.append(True)
        return original(document)
    scenario.worker.reply=worker
    assert scenario.run()['status']=='accepted' and checked==[True]
    support._clear(scenario.broker)


@pytest.mark.parametrize('options', [None, {'mode':'full_auto','max_effects':2},
    {'mode':'full_auto','max_effects':2,'allow_public_research':False}])
def test_search_without_explicit_opt_in_is_not_automatically_approved(task, options):
    scenario,runtime,authority=task
    if options is not None:
        authority.grant(support.USER,capsule_id='rocko',request_id='requirements-user',
            prompt=support.PROMPT,options=options)
    create_from_user(scenario,runtime,support.PROMPT)
    original=scenario.worker.reply
    checked=[]
    def worker(document):
        if document['assignment']['workload_id']=='wa':
            assert authority.authorize(search_invocation(scenario,document)) is None
            checked.append(True)
        return original(document)
    scenario.worker.reply=worker
    assert scenario.run()['status']=='accepted' and checked==[True]
    if options is not None:
        assert authority.status(support.USER,capsule_id='rocko')['grants'][0]['effects_used']==0
    support._clear(scenario.broker)


def test_research_permission_never_allows_guided_or_untyped_opt_in():
    for options in ({'mode':'approval_guided','max_effects':0,'allow_public_research':True},
                    {'mode':'full_auto','max_effects':1,'allow_public_research':'yes'}):
        with pytest.raises(ValueError): validate_execution_policy(options)
    old={'mode':'full_auto','max_effects':1}
    assert validate_execution_policy(old)==old


def test_public_research_does_not_auto_approve_arbitrary_fetch_or_browser_effect(task):
    authority=task[2]
    for tool in ('web.fetch','application.browser.control.effects'):
        assert authority.authorize(SimpleNamespace(tool_id=tool,
            arguments={'payload_json':json.dumps({'action':'navigate','url':'https://example.test/'})})) is None
