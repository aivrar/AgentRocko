"""Public query metadata and actual HTTP ingress agree on global work discovery."""

import json
from urllib.parse import urlencode

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.api_contracts import generate_openapi_document
from agent_rocko.application_service_http import ApplicationServiceHttpAdapter, ApplicationServiceHttpRequest
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy

from .test_application_service_http import _headers
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry


@pytest.mark.parametrize("values", [
    {"action": "workflow_directory", "mode": "newest", "limit": 16,
     "cursor": "n1:2000000000000000000:operation/one"},
    {"action": "workflow_directory", "mode": "active", "limit": 32, "cursor": "a1:workflow-one"},
    {"action": "capsule", "capsule_id": "rocko", "view": "identity"},
])
def test_public_schemas_accept_real_directory_and_identity_queries(values):
    route = generate_openapi_document()["paths"]["/api/v1/orchestrators"]["get"]
    parameters = {item["name"]: item["schema"] for item in route["parameters"] if item.get("in") == "query"}
    for key, value in values.items():
        assert key in parameters
        Draft202012Validator(parameters[key]).validate(value)
    assert "workflow_directory" in parameters["limit"]["description"]
    for key, value in [("action", "invented"), ("mode", "recent_activity"),
                       ("view", "private"), ("cursor", "x" * 257), ("limit", True)]:
        assert not Draft202012Validator(parameters[key]).is_valid(value)


def test_http_directory_queries_identity_and_rejections_use_the_real_service(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    ingress = RemoteIngressAuthority(tmp_path / "directory-ingress.sqlite3")
    credential = ingress.issue_credential("directory-ui", "user", ("orchestrators:read",))
    adapter = ApplicationServiceHttpAdapter(registry, ingress, RemoteIngressBindPolicy())
    count = 0

    def get(**query):
        nonlocal count
        count += 1
        response = adapter.handle(ApplicationServiceHttpRequest(
            method="GET", path="/api/v1/orchestrators", query=urlencode(query),
            headers=_headers(credential.bearer_token, request_id=f"directory-{count}"),
            body=b"", peer_host="127.0.0.1"))
        return response.status, json.loads(response.body)

    status, body = get(action="workflow_directory", mode="newest", limit="1")
    assert status == 200
    assert body["result"]["workflows"][0]["workflow_id"] == scenario.workflow_id
    status, body = get(action="workflow_directory", mode="active", limit="16")
    assert status == 200 and body["result"]["available"] is False
    status, body = get(action="capsule", capsule_id="rocko", view="identity")
    assert status == 200 and body["result"]["capsule"]["capsule_id"] == "rocko"
    for query in [
        {"action": "workflow_directory", "mode": "recent_activity"},
        {"action": "workflow_directory", "mode": "newest", "cursor": "a1:wrong-mode"},
        {"action": "workflow_directory", "limit": "33"},
        {"action": "workflow_directory", "limit": "true"},
        {"action": "capsule", "capsule_id": "rocko", "view": "unsupported"},
    ]:
        assert get(**query)[0] == 400
