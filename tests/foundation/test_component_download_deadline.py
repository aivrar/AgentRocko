"""Downloads respect a delayed request deadline and custom operator ceilings."""
import json
import time
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.component_pack_acquisition import ComponentPackAcquisitionError, ComponentPackResourceRequestFactory
from agent_rocko.first_party_ui import FirstPartyUiLimits
from tests.foundation.test_component_pack_acquisition import _runtime, _vector
from tests.foundation.test_first_party_ui import _composition, _open_session, _service_headers, _request


@pytest.mark.parametrize("left,requested,expected", [(20, 300, 15), (100, 30, 30), (5, 300, None)])
def test_pack_effect_uses_remaining_deadline_and_keeps_return_margin(tmp_path, monkeypatch, left, requested, expected):
    manager, _, broker, _, factory, _, _, _ = _runtime(tmp_path)
    bindings = {item.capability_id: item for item in build_component_application_service_bindings(
        manager.state_authority, pack_manager=manager)}
    now = time.monotonic_ns()
    context = ApplicationServiceContext("delayed-download", ApplicationPrincipal.internal(
        "pack-tester", ("components:manage",)), deadline_monotonic_ns=now + left * 10**9)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    payload = {"action": "pack_acquire", "reviewed_bundle": review,
               "accepted_license_sha256": review["required_license_acceptances"], "confirmed": True,
               "operation_id": "delayed-pack", "timeout_seconds": requested}
    monkeypatch.setattr("agent_rocko.component_application_services.time.monotonic_ns", lambda: now)
    calls = []
    def acquire(*args, **kwargs):
        calls.append(kwargs)
        assert kwargs["cancellation_requested"]() is False
        return {"observed_timeout": kwargs["timeout_seconds"]}
    monkeypatch.setattr(manager, "acquire", acquire)
    if expected is None:
        with pytest.raises(ApplicationServiceError, match="Too little request time"):
            bindings["components.manage"].handler(context, payload)
        assert calls == []
    else:
        assert bindings["components.manage"].handler(context, payload)["observed_timeout"] == expected
    assert factory.download_calls == [] and broker.snapshot()["active_count"] == 0


def test_omitted_ui_timeout_uses_smaller_configured_pack_limit():
    adapter, _, observed = _composition(limits=FirstPartyUiLimits(component_download_timeout_ms=5000))
    _, session, token = _open_session(adapter)
    before = time.monotonic_ns()
    response = adapter.handle(_request("POST", "/api/ui/v1/components/actions",
        headers=_service_headers(token, session["csrf_token"], "small-pack-default", mutation=True),
        body=json.dumps({"action": "pack_acquire"}).encode()))
    after = time.monotonic_ns()
    assert response.status == 200
    deadline = observed[0][0].deadline_monotonic_ns
    assert before + 5 * 10**9 <= deadline <= after + 5 * 10**9


def test_shorter_download_lease_refuses_with_actionable_maximum_before_io(tmp_path):
    factory = ComponentPackResourceRequestFactory(owner_instance_id="custom-owner",
        requested=_vector(network_receive=100), lease_duration_ns=900 * 10**9)
    with pytest.raises(ComponentPackAcquisitionError, match="at most 895"):
        factory("a" * 64, "long-download", 1, 1795)
    request = factory("a" * 64, "short-download", 1, 895)
    assert request.lease_duration_ns == 900 * 10**9
    _, acquirer, broker, _, downloads, lock, _, _ = _runtime(tmp_path)
    with pytest.raises(ComponentPackAcquisitionError, match="at most 895"):
        acquirer.acquire([lock], request=replace(request, operation_id="reject-long"),
                         reviewed_bundle_sha256="a" * 64, confirmed=True, timeout_seconds=1795)
    assert downloads.download_calls == [] and broker.snapshot()["active_count"] == 0
