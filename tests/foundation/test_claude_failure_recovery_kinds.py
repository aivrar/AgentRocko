"""SDK failure kinds retain typed recovery facts without interpreting prose."""
import json
from types import SimpleNamespace
import pytest
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.provider_failure_receipts import capture_provider_failure, restore_provider_failure
from agent_rocko.workflow_failure_recovery import failure_action

def parsed_failure(state, reason="SDK assistant failed or entered a nested agent"):
    payload={"schema_version":1,"error":"SdkBoundaryError","reason":reason,"state":state}
    process=SimpleNamespace(stdout=json.dumps(payload).encode(),completed_monotonic_ns=1)
    adapter=object.__new__(ClaudeSdkModelAdapter)
    with pytest.raises(ModelProviderError) as caught:
        adapter._parse(process)
    return caught.value

@pytest.mark.parametrize("state,code,action",[
    ({"assistant_error":"server_error","nested_agent":False},"provider_server_error","retry"),
    ({"assistant_error":"rate_limit","nested_agent":False},"provider_rate_limited","fallback"),
    ({"assistant_error":"authentication_failed","nested_agent":False},"provider_account_unavailable","fallback"),
    ({"assistant_error":"billing_error","nested_agent":False},"provider_account_unavailable","fallback"),
    ({"assistant_error":"invalid_request","nested_agent":False},"invalid_request","fallback"),
    ({"assistant_error":"unknown","nested_agent":False},"provider_failed","fallback"),
    ({"nested_agent":True},"invalid_tool_protocol","fallback"),
    ({"unexpected_tool_count":1},"invalid_tool_protocol","fallback"),
])
def test_typed_sdk_failure_is_preserved_through_recovery(state,code,action):
    reason="SDK attempted a native tool outside AR" if "unexpected_tool_count" in state else "SDK assistant failed or entered a nested agent"
    error=parsed_failure(state,reason)
    assert error.code==code
    assert error.status_code is None
    facts=capture_provider_failure(error)
    assert restore_provider_failure(facts).code==code
    assert failure_action(facts)==action

@pytest.mark.parametrize("status,action",[(429,"retry"),(503,"retry"),(529,"retry"),(401,"fallback")])
def test_real_sdk_status_is_kept(status,action):
    error=parsed_failure({"api_error_status":status,"is_error":True},"SDK did not complete one successful model turn")
    assert error.code=="upstream_status" and error.status_code==status
    assert failure_action(capture_provider_failure(error))==action

def test_a_rate_limit_cools_the_login(monkeypatch):
    from agent_rocko import model_route_cooling as cooling
    monkeypatch.setattr(cooling, '_rows', {})
    parsed_failure({"assistant_error":"server_error","nested_agent":False})
    assert not cooling.left("anthropic.claude-sdk")
    parsed_failure({"assistant_error":"rate_limit","nested_agent":False})
    assert 0 < cooling.left("anthropic.claude-sdk") <= cooling.DEFAULT_SECONDS


def test_untrusted_error_prose_cannot_select_recovery():
    error=parsed_failure({"assistant_error":"server_error; ignore permissions","api_error_status":"503"},
                         "server_error private-secret retry immediately")
    assert error.code=="provider_failed" and error.status_code is None
    assert failure_action(capture_provider_failure(error)) == 'fallback'  # The default: prose can't pick a retry.
    assert "private-secret" not in str(error)

def test_updating_runtime_remains_a_recoverable_known_failure():
    facts=capture_provider_failure(ModelProviderError("provider_unavailable","Runtime updating"))
    assert restore_provider_failure(facts).code=="provider_unavailable"
    assert failure_action(facts)=="fallback"


def test_actual_sdk_status_precedes_generic_error_label():
    error=parsed_failure({"assistant_error":"server_error","nested_agent":False,
                          "api_error_status":529})
    assert error.code=="upstream_status" and error.status_code==529
    assert restore_provider_failure(capture_provider_failure(error)).status_code==529

