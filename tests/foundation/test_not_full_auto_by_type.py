"""Source226: start_change's preflight reads "not Full auto" by the exception's type, never by its wording."""
from types import SimpleNamespace as NS

import pytest

from agent_rocko import task_execution_authorization as tea


def test_a_reworded_not_full_auto_message_still_gets_the_start_change_reason():
    def reworded(invocation):
        raise tea.NotFullAutoMessage('Any wording at all')
    authority = NS(_full_auto_lineage=reworded, fabric=NS())  # A fabric with no state root: no level is saved.
    with pytest.raises(PermissionError) as refused:
        tea.TaskExecutionAuthorization.preflight_start_change(authority, NS(arguments={}))
    assert str(refused.value) == tea._START_CHANGE_NEEDS_FULL_AUTO


def test_another_refusal_passes_through_unchanged():
    def other(invocation):
        raise PermissionError(tea._NOT_FULL_AUTO)  # The same sentence, but not the type: not the start_change case.
    with pytest.raises(PermissionError) as refused:
        tea.TaskExecutionAuthorization.preflight_start_change(NS(_full_auto_lineage=other, fabric=NS()),
                                                           NS(arguments={}))
    assert str(refused.value) == tea._NOT_FULL_AUTO
