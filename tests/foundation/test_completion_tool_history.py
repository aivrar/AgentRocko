"""Source255: a completion turn shows the owner's own recent tools beside its evidence, and older markers replay."""
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, MediatedModelToolTurnIndeterminate
from .test_completion_tool_page import prepared_host
from .test_fabric_workflow_notification import _notify
from .test_notification_mediated_admission import make_host  # noqa: F401  (fixture)
from .test_ordered_chat_tool_preferences import setup

READ = 'application.orchestrators.read'
STARTED_WITH = 'application.orchestrators.create_workflow'


def owner_used(host, monkeypatch, tools):
    monkeypatch.setattr(host.fabric, '_chat_tool_preferences', lambda capsule, request_id: tuple(tools))


def test_a_completion_offers_the_tool_the_owner_used_and_replays_exactly(make_host, monkeypatch):
    host, _, effects, compositions = prepared_host(make_host, monkeypatch)
    owner_used(host, monkeypatch, [STARTED_WITH, READ])
    assert _notify(host)['status'] == 'completed'
    names = {tool.name for tool in host.worker.requests[0].tools}
    assert {'application_orchestrators_read', 'application_orchestrators_create_workflow'} <= names
    assert effects == []  # Shown, not run or approved.
    runner, base = compositions[0]
    policy = runner._single_event(runner._events(base.request_id), POLICY_EVENT)
    assert policy.payload['completion_tool_history'] == 1
    assert policy.payload['preferred_tool_ids'][:2] == [READ, STARTED_WITH]  # Evidence first, once.
    before = list(host.worker.requests)
    assert runner.run(base).replayed and host.worker.requests == before


def test_with_no_history_the_page_is_unchanged(make_host, monkeypatch):
    host, _, _, _ = prepared_host(make_host, monkeypatch)
    owner_used(host, monkeypatch, [])
    _notify(host)
    assert {tool.name for tool in host.worker.requests[0].tools} == {
        'application_orchestrators_read', 'tool_schema', 'tool_catalog_page'}


def test_a_marker_saved_before_keeps_its_evidence_only_page(make_host, monkeypatch):
    host, _, _, compositions = prepared_host(make_host, monkeypatch)
    owner_used(host, monkeypatch, [STARTED_WITH])
    append = MediatedModelToolTurnRunner._append

    def older(self, *args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('completion_tool_history', None)
        return append(self, *args, **kwargs)
    monkeypatch.setattr(MediatedModelToolTurnRunner, '_append', older)
    _notify(host)
    assert 'application_orchestrators_create_workflow' not in {t.name for t in host.worker.requests[0].tools}
    runner, base = compositions[0]
    before = list(host.worker.requests)
    assert runner.run(base).replayed and host.worker.requests == before


@pytest.mark.parametrize('bad', [True, 2, 'yes'])
def test_an_invalid_or_orphan_history_flag_is_refused(make_host, monkeypatch, bad):
    host, _, _, compositions = prepared_host(make_host, monkeypatch)
    _notify(host)
    runner, base = compositions[0]
    marker = runner._single_event(runner._events(base.request_id), POLICY_EVENT)
    for payload in ({**marker.payload, 'completion_tool_history': bad},
                    {key: value for key, value in marker.payload.items() if key != 'completion_tool_page'}):
        changed = SimpleNamespace(event_type=marker.event_type, payload=payload)
        with pytest.raises(MediatedModelToolTurnIndeterminate):
            runner._context_policy_version([changed], marker.payload['base_request_sha256'])


def test_the_page_keeps_history_only_with_the_flag(tmp_path):
    runner, _, base = setup(tmp_path)
    for history, shown in ((True, True), (False, False)):
        selected, _, _ = runner._turn_catalog(base, base.messages, set(), context_version=35,
            preferred_tool_ids=(READ, 'application.models.fleet'), completion_tool_page=True,
            completion_tool_history=history)
        assert ('application_models_fleet' in {t.name for t in selected}) is shown
