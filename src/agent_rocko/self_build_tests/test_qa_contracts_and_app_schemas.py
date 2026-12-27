"""Regression coverage for contract discovery and app tool schemas."""

import json

from agent_rocko import api_contracts as contracts
from agent_rocko.application_service_http import APPLICATION_SERVICE_QUERY_PARAMETER_TYPES
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_application_services import specialist_read_projection_inventory
from agent_rocko.rocko_apps_contracts import RockoAppError, validate_manifest_dict


def test_openapi_views_preserve_full_document():
    handler = contracts.build_api_contract_application_service_binding().handler

    def read(**filters):
        return handler(None, {"action": "openapi", **filters})

    full = contracts._load_generated_document(contracts.OPENAPI_FILENAME)
    assert read() == full
    services = {item.capability_id: item for item in contracts.load_application_service_catalog()}
    summary = read(summary_only=True)
    assert summary["summary_only"] is True
    assert summary["path_count"] == len(full["paths"])
    assert summary["paths"] == {path: sorted(ops) for path, ops in full["paths"].items()}
    assert summary["available_capability_ids"] == sorted(services)
    assert len(json.dumps(summary).encode()) < 16 * 1024

    apps = read(capability_id="apps.actions")
    assert apps["filtered"] is True
    assert len(json.dumps(apps).encode()) < 32 * 1024
    expected = {(r.path, r.method.lower()) for r in services["apps.actions"].routes}
    assert expected
    assert {(p, m) for p, ops in apps["paths"].items() for m in ops} == expected
    for path, method in expected:
        assert apps["paths"][path][method] == full["paths"][path][method]
    prefix = "/api/v1/apps"
    assert read(path_prefix=prefix)["paths"] == {
        p: ops for p, ops in full["paths"].items() if p.startswith(prefix)
    }
    assert read(capability_id="apps.actions", path_prefix="/unrelated")["paths"] == {}
    assert read(capability_id="apps.actions", summary_only=True)["paths"] == {
        p: sorted(ops) for p, ops in apps["paths"].items()
    }
    item = next(row for row in specialist_read_projection_inventory()
                if row["tool_id"].endswith(".observe"))
    for alias in (item["tool_id"], item["tool_id"].removeprefix("application.")):
        assert read(capability_id=alias) == read(capability_id=item["capability_id"])
    assert read() == read(summary_only=False) == full


def test_openapi_invalid_filters():
    handler = contracts.build_api_contract_application_service_binding().handler
    for filters in (
        {"capability_id": "missing.service"}, {"capability_id": ""}, {"capability_id": None},
        {"capability_id": "a" * 129}, {"path_prefix": "apps"}, {"path_prefix": None},
        {"path_prefix": "/" * 193}, {"summary_only": 1}, {"limit": 1},
    ):
        try:
            handler(None, {"action": "openapi", **filters})
        except ApplicationServiceError as error:
            assert error.status == 400
            if filters.get("capability_id") == "missing.service":
                assert error.code == "contracts.unknown_capability"
            else:
                assert error.code == "contracts.invalid_request"
            if "limit" in filters:
                assert all(k in error.message for k in ("capability_id", "path_prefix", "summary_only"))
        else:
            raise AssertionError(filters)


def test_openapi_schema_closure_handles_cycles():
    first = {"$ref": "#/components/schemas/First"}
    second = {"$ref": "#/components/schemas/Second"}
    schemas = {"First": {"oneOf": [second]}, "Second": first, "Unused": {}}
    result = contracts._openapi_components({"schemas": schemas}, {"/sample": {"get": first}})
    assert set(result["schemas"]) == {"First", "Second"}
    assert "Unused" in schemas


def _manifest():
    closed = {"type": "object", "properties": {}, "additionalProperties": False}
    return {
        "schema_version": 1, "app_id": "qa-schema", "name": "QA Schema", "version": "1.0.0",
        "tier": 0, "uses_rocko_components": [], "isolate_from_shared": False,
        "ui": {"entrypoint": "ui/index.html"}, "source": {"kind": "local"},
        "permissions": ["data.read"],
        "tools": [{
            "name": "inspect", "description": "Read state", "handler": "state.get",
            "permissions": ["data.read"],
            **{
                field: {
                    **closed,
                    "properties": {"parts": {"type": "array", "items": dict(closed)}},
                }
                for field in ("input_schema", "output_schema")
            },
        }],
    }


def test_open_output_objects_and_closed_inputs():
    manifest = _manifest()
    validate_manifest_dict(manifest)
    output = manifest["tools"][0]["output_schema"]
    output["properties"]["parts"]["items"]["additionalProperties"] = True
    validate_manifest_dict(manifest)
    output["additionalProperties"] = True
    validate_manifest_dict(manifest)

    for field in ("input_schema", "output_schema"):
        for nested in (False, True):
            for value in (None, 0, 1, "true", {}, True):
                if field == "output_schema" and value is True:
                    continue
                manifest = _manifest()
                obj = manifest["tools"][0][field]
                if nested:
                    obj = obj["properties"]["parts"]["items"]
                if value is None:
                    del obj["additionalProperties"]
                else:
                    obj["additionalProperties"] = value
                try:
                    validate_manifest_dict(manifest)
                except RockoAppError as error:
                    assert "additionalProperties" in str(error)
                else:
                    raise AssertionError((field, nested, value))


def test_openapi_http_query_summary_only_coercion():
    assert APPLICATION_SERVICE_QUERY_PARAMETER_TYPES[("contracts.read", "summary_only")] == "boolean"

