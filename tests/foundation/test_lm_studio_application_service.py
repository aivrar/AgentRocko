from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.lm_studio_application_service import handle_lm_studio


def context(cancelled=False):
    return SimpleNamespace(cancelled=lambda: cancelled, deadline_expired=lambda: False)


def test_status_and_options_explain_unconfigured_service_without_network():
    assert handle_lm_studio(None, context(), {"action": "lmstudio.status"})["available"] is False
    options = handle_lm_studio(None, context(), {"action": "lmstudio.options"})
    assert options["config_schema"]["additionalProperties"] is False
    assert "contextLength" in options["config_schema"]["properties"]


@pytest.mark.parametrize("payload", [
    {"action": "lmstudio.load", "confirmed": False},
    {"action": "lmstudio.load", "confirmed": 1},
    {"action": "lmstudio.unload", "confirmed": True, "instance_id": ""},
    {"action": "lmstudio.inventory", "endpoint": "http://arbitrary-host"},
])
def test_invalid_management_requests_do_not_call_the_backend(payload):
    with pytest.raises(ApplicationServiceError) as failure:
        handle_lm_studio(object(), context(), payload)
    assert failure.value.status == 400


def test_cancelled_effect_does_not_contact_lm_studio():
    with pytest.raises(ApplicationServiceError) as failure:
        handle_lm_studio(object(), context(True), {"action": "lmstudio.inventory"})
    assert failure.value.code == "models.lmstudio.cancelled"


@pytest.mark.parametrize("principal,mediated", [
    (None, None), ("capsule/worker", "work"), ("remote-user", None),
    ("first-party-ui:test", "work"),
])
def test_model_and_non_ui_callers_cannot_attest_remote_stop(principal, mediated):
    ctx = context()
    ctx.principal = None if principal is None else SimpleNamespace(
        principal_id=principal, authenticated=True, remote=False, transport="http")
    ctx.mediated_workload_id = mediated
    with pytest.raises(ApplicationServiceError) as failure:
        handle_lm_studio(object(), ctx, {"action": "lmstudio.release_interrupted"})
    assert failure.value.status == 403


def test_local_operator_identity_is_host_supplied_and_cannot_be_spoofed():
    ctx = context()
    ctx.principal = SimpleNamespace(principal_id="first-party-ui:test", authenticated=True,
                                    remote=False, transport="http")
    calls = []
    manager = SimpleNamespace(release_interrupted=lambda instance, **fields: calls.append((instance, fields)) or {"state": "released"})
    payload = {"action": "lmstudio.release_interrupted", "instance_id": "owned",
               "expected_command_key": "load-1", "confirmed_remote_stop": True, "reason": "Restarted LM Studio"}
    assert handle_lm_studio(manager, ctx, payload)["instance"]["state"] == "released"
    assert calls[0][1]["operator_id"] == "first-party-ui:test"
    with pytest.raises(ApplicationServiceError):
        handle_lm_studio(manager, ctx, payload | {"operator_id": "spoofed"})
    assert len(calls) == 1
