"""Notification promises are read-only and bound to the actual owner task."""
from dataclasses import replace

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from .test_production_stage_delivery import scenario, USER  # noqa: F401
from .test_workflow_completion_delivery import _execution_context


def test_active_owner_gets_read_only_promise_only_with_live_grant_service_and_room(scenario, monkeypatch):  # noqa: F811
    s = scenario
    monkeypatch.setattr(s.workflow.delivery, '_loop', lambda: s.workflow.delivery._stop.wait())
    s.workflow.delivery.start()
    observed = []
    execute = s.worker.execute

    def inspect(request, **kwargs):
        context = replace(_execution_context(s, request), principal=ApplicationPrincipal.internal(
            'capsule/rocko', ('media:read',)))
        old = s.producer._load('stage-story', 'capsule/rocko')
        # A different user turn cannot take over the old notification lineage.
        old = s.producer._save(old, state='running', stage='speech')
        s.producer._active = 'stage-story'
        try:
            assert s.delivery.wait_evidence(context, old) is None
            intent = s.delivery.enroll(context, dict(old.document))
            current = s.producer._save(old, stage_delivery=intent)
            root = s.delivery.journal.validate_production(s.delivery.identity(current.document), intent)
            expected = dict(action='await_notification', production_id='stage-story', root_id=root['root_id'])
            assert s.delivery.wait_evidence(context, current) == expected
            result = s.producer.binding(fabric=s.fabric).handler(context,
                dict(action='status', production_id='stage-story', summary=True))
            assert result['follow_up'] == expected
            assert s.producer._load('stage-story', 'capsule/rocko') == current
            assert s.delivery.journal.root(root['root_id']) == root

            # Neither delegated human reads nor a forged live lease can acquire the promise.
            human = replace(context, principal=ApplicationPrincipal.internal('user', ('media:read',)))
            assert s.delivery.wait_evidence(human, current) is None
            assert s.delivery.wait_evidence(replace(context,
                mediated_fencing_token=context.mediated_fencing_token + 1), current) is None
            s.delivery._stop.set()
            assert s.delivery.wait_evidence(context, current) is None
            s.delivery._stop.clear()
            with monkeypatch.context() as m:
                m.setattr(s.workflow.delivery, 'snapshot', lambda: dict(running=False))
                assert s.delivery.wait_evidence(context, current) is None
            with monkeypatch.context() as m:
                m.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: root['expires_at_ns'])
                assert s.delivery.wait_evidence(context, current) is None
            stopped = s.producer._save(current, stage_auto_stopped=True)
            assert s.delivery.wait_evidence(context, stopped) is None
            current = s.producer._save(stopped, stage_auto_stopped=False)
            checkpoint = s.producer._save(current, state='awaiting_review')
            assert s.delivery.wait_evidence(context, checkpoint) is None
            current = s.producer._save(checkpoint, state='running')
            for n in range(root['limits']['max_automatic_turns']):
                s.delivery.journal.reserve_production_turn(s.delivery.identity(current.document), intent,
                    f'wait-room-{n}', f'wait-room-request-{n}')
            assert s.delivery.wait_evidence(context, current) is None
            observed.append(True)
        finally:
            s.producer._active = None
        return execute(request, **kwargs)

    s.worker.execute = inspect
    s.worker.responses.append(('The check did not start or stop work.', ()))
    result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('wait-send', USER),
        dict(action='send', capsule_id='rocko', request_id='wait-evidence-task',
            prompt='Continue my production.', stream=False,
            execution_policy=dict(mode='full_auto', max_effects=8)))
    assert result.ok and observed == [True], result
    s.workflow.delivery.stop(5)
