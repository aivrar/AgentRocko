"""Validated completion turns should offer their reader before remembered setup tools."""
from agent_rocko.application_services import ApplicationServiceRegistry
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from .test_fabric_workflow_notification import _notify
from .test_notification_mediated_admission import make_host
from .test_mediated_application_services import _specialist_service, _status


def test_completion_reader_is_visible_on_first_call_and_saved_replay_stays_exact(make_host, monkeypatch):
    host, broker, _ = make_host()
    services=ApplicationServiceRegistry()
    calls=[]
    for cap in ('orchestrators.read','orchestrators.manage','models.fleet','workspaces.read'):
        services.declare(_specialist_service(cap,[]).definition(cap))
        services.bind(cap,lambda _ctx,payload: calls.append(dict(payload)) or {'observed':dict(payload)},
                      lambda cap=cap:_status(cap))
    services.freeze()
    host.fabric.reconcile_capabilities(services, refresh_source=False)
    host.worker.context_tokens=131072
    monkeypatch.setattr(host.fabric,'_recent_chat_tool_ids',lambda *_:(
        'application.orchestrators.run_workflow','application.orchestrators.create_workflow',
        'application.orchestrators.create','application.workspaces.file','application.models.fleet'))
    host.worker.responses=[('Ready to inspect the saved completion.',())]
    result=_notify(host)
    assert result['status']=='completed' and len(host.worker.requests)==1
    assert 'application_orchestrators_read' in {t.name for t in host.worker.requests[0].tools}
    policy=host.fabric.event_store.read_stream_events_by_type(host.authority().stream_id,POLICY_EVENT)
    assert len(policy)==1
    preferred=policy[0].payload['preferred_tool_ids']
    assert preferred[0]=='application.orchestrators.read' and 'application.orchestrators.read' in preferred
    assert calls==[]  # Offering a schema performs no operation or effect.
    assert host.validations and broker.snapshot()['active_count']==0
    before=(host.prior(),list(host.worker.requests),list(calls))
    assert _notify(host)['replayed'] is True
    assert (host.prior(),host.worker.requests,calls)==before


def test_completion_preference_cannot_expose_reader_outside_current_catalog(make_host):
    host,_,calls=make_host()
    _notify(host)
    assert all('application_orchestrators_read' not in {t.name for t in r.tools} for r in host.worker.requests)
    policy=host.fabric.event_store.read_stream_events_by_type(host.authority().stream_id,POLICY_EVENT)
    assert policy[0].payload['preferred_tool_ids']==[]
    assert len(calls)==1
