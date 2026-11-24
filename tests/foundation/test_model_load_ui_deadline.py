"""Long cold starts use a scoped UI allowance without extending other actions."""
import json
import time

import pytest

from agent_rocko.application_services import (
    ApplicationServiceDefinition, ApplicationServiceRegistry, ApplicationServiceRoute,
)
from agent_rocko.first_party_ui import (
    FIRST_PARTY_UI_INITIAL_SCOPES, FirstPartyUiHttpAdapter, FirstPartyUiSessionAuthority,
)
from .test_first_party_ui import ORIGIN, _open_session, _request, _service_headers, _status


@pytest.mark.parametrize("path,method,action,timeout,csrf,expected", [
    ("/models/fleet", "POST", "load", 1_800_000, True, 200),
    ("/models/fleet", "POST", "load", 1_800_001, True, 400),
    ("/models/fleet", "POST", "release", 1_800_000, True, 400),
    ("/models/fleet", "POST", "load_plan", 1_800_000, True, 200),
    ("/models/fleet", "POST", "load_plan", 1_800_001, True, 400),
    ("/models/fleet", "POST", "load_plan", 1_800_000, False, 403),
    ("/other", "POST", "load", 1_800_000, True, 400),
    ("/models/fleet", "PUT", "load", 1_800_000, True, 400),
    ("/models/fleet", "POST", "load", 1_800_000, False, 403),
])
def test_model_load_ui_deadline_is_exact_action_scoped(path, method, action, timeout, csrf, expected):
    observed = []
    registry = ApplicationServiceRegistry()
    def handle(context, payload):
        observed.append((context, payload))
        return {"accepted": True}
    registry.register(ApplicationServiceDefinition(
        "models.fleet", "Capture authorized load deadlines without starting a model.",
        routes=tuple(ApplicationServiceRoute(m, "/api/v1" + p)
                     for m, p in (("POST", "/models/fleet"), ("PUT", "/models/fleet"), ("POST", "/other"))),
        required_scopes=("models:manage",)), handle, lambda: _status("models.fleet"))
    registry.freeze()
    authority = FirstPartyUiSessionAuthority(FIRST_PARTY_UI_INITIAL_SCOPES)
    adapter = FirstPartyUiHttpAdapter(registry, authority, ORIGIN)
    _response, session, token = _open_session(adapter)
    headers = _service_headers(token, session["csrf_token"] if csrf else None, "long-model-load", mutation=True)
    headers["X-Agent-Rocko-Timeout-Ms"] = str(timeout)
    before = time.monotonic_ns()
    response = adapter.handle(_request(method, "/api/ui/v1" + path,
        headers=headers, body=json.dumps({"action": action}).encode()))
    assert response.status == expected
    assert authority.limits.max_timeout_ms == 900_000
    if expected == 200:
        context, payload = observed[0]
        assert payload == {"action": action}
        assert context.deadline_monotonic_ns >= before + 1_795_000_000_000
        assert context.principal.authenticated and "models:manage" in context.principal.scopes
    else:
        assert observed == []
