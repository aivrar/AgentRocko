"""read-bounds: the model tools' read answers that grow with the installation fit a model's 64 KiB tool result on
any installation: a bounded default (short rows, every row when they fit), pages by offset, one whole row by id and
the unbounded answer on request. Pages and API callers that send none of these fields get the answer unchanged."""
from __future__ import annotations

import copy
import json
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.mediated_application_services import _bounded_tool_result
from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_RESULT_BYTES
from agent_rocko.model_read_bounds import MODEL_READ_BOUNDS, READ_ANSWER_BYTES, bounded_read
from agent_rocko.optional_components import OptionalComponentStateAuthority

from .test_component_application_services import _catalog, _context


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _envelope(result):
    return {"request_id": "request-components", "capability_id": "models.fleet", "ok": True, "status": 200,
            "result": result}


def _route(i, pad=60):
    return {"route_ref": f"endpoint:route-{i:04d}", "provider_id": "openrouter", "model": f"vendor/model-{i:04d}",
            "privacy": "remote_allowed", "transport": "openai_compatible", "supported_roles": ["coder", "worker"],
            "capacity": 2, "context_tokens": 131072, "usage_policy": "metered", "display_name": "d" * pad,
            "endpoint": "https://example.test/v1", "timeout_seconds": 120, "credential_ref": f"cred-{i}"}


def _status(i):
    return {"route_ref": f"endpoint:route-{i:04d}", "state": "ready", "status_kind": "endpoint_pool",
            "published": True, "active_health": None, "capacity": 2, "capacity_state": "available",
            "available_capacity": 2, "active_invocation_count": 0, "queued_invocation_count": 0,
            "resource_admission": {"limit": 2, "notes": "n" * 200}}


def _preset(i):
    return {"preset_id": f"preset-{i:04d}", "version": "1.0.0", "preset_ref": f"preset-{i:04d}@1.0.0",
            "launch": {"preset_ref": f"preset-{i:04d}", "engine": "llama_cpp", "runtime_build": "cuda"},
            "display_name": f"Preset {i}", "description": "x" * 400, "component_ids": ["c1", "c2"],
            "supported_roles": ["coder"], "selection_capabilities": ["tools"], "model_binding": "caller_supplied",
            "selection_priority": i, "components": [{"component_id": "c1", "display_name": "y" * 100}] * 4,
            "shared_dependency_groups": [], "qualification_state": "qualified", "qualification_blockers": [],
            "installation_state": "installed", "request_ready": False, "request_readiness_reason": "r" * 80}


def _team(i):
    return {"team_spec_id": f"team-{i:04d}", "version": "1.0.0", "team_spec_ref": f"team-{i:04d}@1.0.0",
            "display_name": f"Team {i}", "description": "t" * 300,
            "roles": [{"role_id": f"role-{r}", "role_kind": "worker", "preferred_preset_ids": ["preset-0001"],
                       "compatible_preset_candidates": [{"preset_ref": "preset-0001@1.0.0"}] * 3,
                       "qualified_engine_candidate_available": True} for r in range(4)],
            "qualification_state": "qualified_structure", "request_ready": False}


def _load_preset(i):
    return {"name": f"setup-{i:03d}", "configuration_sha256": f"{i:064x}", "updated_at_ns": i + 1,
            "configuration": {"preset_ref": "local.llama-cpp-stock-next", "engine": "llama_cpp",
                              "served_model_id": f"model-{i}", "supported_roles": ["coder"], "context_tokens": 32768,
                              "capacity": 1, "engine_options": {"flags": ["--x"] * 300}}}


def _setup(i):
    return {"route_ref": f"ondemand:setup-{i:04d}", "name": f"setup {i}",
            "recipe": {"backend": "local", "idle_seconds": 600, "configuration": {"big": "c" * 600}}}


# Synthetic installations far past any real one: hundreds of each.
ANSWERS = {
    "presets": {"schema_version": 1, "catalog_fingerprint": "f" * 64, "preset_count": 400,
                "presets": [_preset(i) for i in range(400)], "mutates_state": False},
    "routes": {"schema_version": 1, "view": "short", "routes": [_route(i, 20) for i in range(500)],
               "configuration_error": None, "guidance": "g" * 600},
    "routes.planning": {"schema_version": 1, "view": "planning", "configured_routes": [_route(i) for i in range(500)],
                        "route_statuses": [_status(i) for i in range(500)], "omitted_unconfigured_status_count": 0,
                        "guidance": "g" * 300},
    "routes.full": {"schema_version": 1, "routes": [_status(i) for i in range(300)],
                    "configured_routes": [_route(i) for i in range(300)],
                    "lmstudio_routes": [_status(i) for i in range(300, 340)]},
    "team_catalog": {"schema_version": 1, "team_spec_count": 300, "team_specs": [_team(i) for i in range(300)],
                     "configured_model_routes": [_route(i) for i in range(128)], "configured_model_route_count": 128},
    "team_status": {"schema_version": 1, "adoption_id": "adoption-1", "state": "active",
                    "capsules": [{"capsule_id": f"capsule/{i:04d}", "role_id": "r", "route_ref": "x", "state": "ok",
                                  "harness_routing": {"policy": "p" * 400}, "drift": []} for i in range(300)],
                    "routes": [{"route_ref": f"endpoint:route-{i:04d}", "drift": []} for i in range(300)],
                    "capabilities": [{"capability_id": f"cap.{i:04d}", "drift": []} for i in range(300)],
                    "request_readiness_state": "configured_unverified"},
    "load_presets": {"schema_version": 1, "presets": [_load_preset(i) for i in range(64)], "max_presets": 64},
    "on_demand.list": {"schema_version": 1, "revision": 3, "setups": [_setup(i) for i in range(400)],
                       "runtime": {f"ondemand:setup-{i:04d}": {"state": "idle", "detail": "z" * 100}
                                   for i in range(400)}},
    "endpoints.status": {"schema_version": 1, "available": True,
                         "saved": {"revision": 9, "routes": [_route(i) for i in range(300)], "routes_sha256": "s"},
                         "harness": {"saved": {"settings": {"cli": {"worker": {"transport": "codex"}}}, "revision": 4}},
                         "credentials": [{"credential_ref": f"cred-{i}", "provider": "openrouter",
                                          "nickname": "k" * 40, "version": 1} for i in range(400)],
                         "running_routes": [_status(i) for i in range(300)],
                         "cli_model_catalogs": {"codex": ["m" * 50] * 800}, "provider_limits": {"openrouter": 4}},
    "models.catalog": {"schema_version": 1, "models": [
        {"id": f"route-{i:04d}", "object": "model", "created": 0, "owned_by": "agent-rocko",
         "route_kind": "configured", "route_ref": f"route-{i:04d}", "served_model": "s" * 60,
         "display_name": f"Route {i}", "provider_id": "p", "context_tokens": 8192, "capacity": 1,
         "supported_roles": ["coder"]} for i in range(1024)]},
}
KEYS = {name: ("models.catalog", None) if name == "models.catalog" else ("models.fleet", name) for name in ANSWERS}


def _ids(page_rows, id_field):
    return [row[id_field] for row in page_rows]


@pytest.mark.parametrize("name", sorted(ANSWERS))
def test_the_default_fits_and_pages_cover_every_row_exactly_once(name):
    bound, answer = MODEL_READ_BOUNDS[KEYS[name]], ANSWERS[name]
    first = bounded_read(bound, answer, {}, model_read=True)
    assert _size(first) <= READ_ANSWER_BYTES and _size(_envelope(first)) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    assert "offset" in first["how"] and "item" in first["how"]
    for item in bound.lists:
        rows = answer
        for key in item.path:
            rows = rows[key]
        page, seen = first["pages"][item.name], []
        assert page["total"] == len(rows)
        while True:
            seen += _ids(page["items"], item.id_field)
            if page["next_offset"] is None:
                break
            assert page["next_offset"] > page["offset"]
            nxt = bounded_read(bound, answer, {"offset": page["next_offset"], "list": item.name}, model_read=True)
            assert _size(nxt) <= READ_ANSWER_BYTES and list(nxt["pages"]) == [item.name]
            page = nxt["pages"][item.name]
        assert seen == [row[item.id_field] for row in rows]  # Every row, once, in order.


@pytest.mark.parametrize("name", sorted(ANSWERS))
def test_one_row_by_id_and_a_page_or_api_caller_gets_the_answer_unchanged(name):
    bound, answer = MODEL_READ_BOUNDS[KEYS[name]], ANSWERS[name]
    item = bound.lists[-1]
    rows = answer
    for key in item.path:
        rows = rows[key]
    row = rows[len(rows) // 2]
    one = bounded_read(bound, answer, {"item": row[item.id_field], "list": item.name}, model_read=True)
    expected = {**row, **(item.extra(row, answer) if item.extra else {})}
    assert one["items"] == [expected] and _size(one) <= READ_ANSWER_BYTES
    assert bounded_read(bound, answer, {}, model_read=False) is answer
    assert bounded_read(bound, answer, {"whole": True}, model_read=True) is answer
    with pytest.raises(LookupError):
        bounded_read(bound, answer, {"item": "no-such-row"}, model_read=True)
    with pytest.raises(ValueError):
        bounded_read(bound, answer, {"offset": -1, "list": bound.lists[0].name}, model_read=True)


@pytest.mark.parametrize("name", sorted(ANSWERS))
def test_one_huge_row_is_bounded_and_says_what_was_cut(name):
    bound, answer = MODEL_READ_BOUNDS[KEYS[name]], copy.deepcopy(ANSWERS[name])
    item = bound.lists[0]
    rows = answer
    for key in item.path:
        rows = rows[key]
    rows[0] = {**rows[0], "huge": {f"k{i:06d}": "v" * 20 for i in range(20_000)}}
    one = bounded_read(bound, answer, {"item": rows[0][item.id_field]}, model_read=True)
    assert _size(one) <= READ_ANSWER_BYTES and "huge" in one["items"][0]["omitted"]
    assert one["items"][0][item.id_field] == rows[0][item.id_field]
    default = bounded_read(bound, answer, {}, model_read=True)
    assert _size(default) <= READ_ANSWER_BYTES


def test_the_answer_s_own_huge_field_is_cut_and_named_and_the_harness_settings_stay():
    answer = copy.deepcopy(ANSWERS["endpoints.status"])
    answer["cli_model_catalogs"] = {"codex": ["m" * 50] * 5000}
    bounded = bounded_read(MODEL_READ_BOUNDS[("models.fleet", "endpoints.status")], answer, {}, model_read=True)
    assert _size(bounded) <= READ_ANSWER_BYTES and "cli_model_catalogs" in bounded["omitted"]
    assert bounded["harness"] == answer["harness"]  # What harness_save sends back whole.


# Through the real handlers: the wiring, the default for a model, and the unchanged answer for a page.

def _model(context):
    return replace(context, operation_id="model-operation", mediated_workload_id="model-workload",
                   mediated_lease_id="model-lease", mediated_fencing_token=1)


class _Fleet:
    """A model fleet manager stand-in with 64 large saved setups (its own most)."""
    def __getattr__(self, name):
        if name in ("plan_load", "load", "status", "release"):
            return lambda *a, **k: {}
        raise AttributeError(name)

    def list_status(self):
        return []

    def configured_model_routes(self):
        return []

    def load_presets(self, *, principal_id):
        return copy.deepcopy(ANSWERS["load_presets"])


class _OnDemand:
    _lock = threading.Lock()

    def snapshot(self):
        answer = copy.deepcopy(ANSWERS["on_demand.list"])
        answer.pop("runtime")
        return answer

    def runtime_status(self, row):
        return {"state": "idle", "detail": "z" * 100}


class _Endpoints:
    _mutation_lock = threading.Lock()

    def status(self):
        return copy.deepcopy(ANSWERS["endpoints.status"])


@pytest.fixture
def fleet(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    resolver = SimpleNamespace(on_demand=_OnDemand(), configured_model_routes=lambda: [],
                               model_route_statuses=lambda: [], endpoint_pool_error=None)
    return {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=_Fleet(), endpoint_configuration_manager=_Endpoints(),
        model_route_resolver=resolver)}["models.fleet"]


@pytest.mark.parametrize("action", ["presets", "team_catalog", "load_presets", "on_demand.list", "endpoints.status"])
def test_through_the_handler_a_model_gets_the_bound_and_a_page_the_answer_as_before(fleet, action):
    page = fleet.handler(_context("models:manage"), {"action": action})
    assert "pages" not in page and "how" not in page
    model = fleet.handler(_model(_context("models:manage")), {"action": action})
    assert _size(model) <= READ_ANSWER_BYTES and model["view"] == "bounded" and model["pages"]
    whole = fleet.handler(_model(_context("models:manage")), {"action": action, "whole": True})
    assert json.dumps(whole, sort_keys=True, default=str) == json.dumps(page, sort_keys=True, default=str)
    if action in ("load_presets", "on_demand.list", "endpoints.status"):
        assert _size(page) > MAX_MEDIATED_TOOL_RESULT_BYTES  # The stand-ins are past the limit, as live ones can be.
    with pytest.raises(ApplicationServiceError) as caught:
        fleet.handler(_model(_context("models:manage")), {"action": action, "item": "no-such-row"})
    assert caught.value.status == 404


def test_through_the_handler_a_model_s_presets_show_every_shipped_choice(fleet):
    model = fleet.handler(_model(_context("models:manage")), {"action": "presets"})
    page = model["pages"]["presets"]
    assert page["next_offset"] is None and page["total"] == len(page["items"]) > 0
    assert {"preset_id", "display_name", "supported_roles", "qualification_state", "installation_state"} <= set(
        page["items"][0])


def test_lm_studio_status_for_a_model_is_its_compact_view(fleet):
    answer = fleet.handler(_model(_context("models:manage")), {"action": "lmstudio.status"})
    assert answer["view"] == "compact"
    assert "instances" in fleet.handler(_context("models:manage"), {"action": "lmstudio.status"})


def test_the_413_words_name_the_request_that_fits_for_each_action():
    for capability_id, action in MODEL_READ_BOUNDS:
        if "." in (action or "") and action.startswith("routes."):
            continue
        refused = _bounded_tool_result({"ok": True, "pad": "x" * MAX_MEDIATED_TOOL_RESULT_BYTES},
                                       capability_id=capability_id, action=action)
        assert refused["status"] == 413 and '"offset"' in refused["error"]["message"], (capability_id, action)
    for action, words in (("status", '"view":"detail"'), ("lmstudio.status", '"view":"compact"'),
                          (None, '"offset"'), ("routes", '"offset"')):
        refused = _bounded_tool_result({"ok": True, "pad": "x" * MAX_MEDIATED_TOOL_RESULT_BYTES},
                                       capability_id="models.fleet", action=action)
        assert words in refused["error"]["message"], action


def test_models_catalog_through_its_handler(tmp_path):
    from agent_rocko.harness_application_services import build_harness_application_service_bindings
    routes = [{"route_ref": f"route-{i:04d}", "provider_id": "p", "model": "s" * 60, "supported_roles": ["coder"],
               "context_tokens": 8192, "capacity": 1} for i in range(1000)]
    manager = SimpleNamespace(infer=lambda *a, **k: None, list_status=lambda: [],
                              configured_model_routes=lambda: routes)
    catalog = {item.capability_id: item for item in build_harness_application_service_bindings(
        None, build_id="b", instance_id="i", model_fleet_manager=manager)}["models.catalog"]
    page = catalog.handler(_context("models:read"), {})
    assert len(page["models"]) == 1000 and "pages" not in page
    model = catalog.handler(_model(_context("models:read")), {})
    assert _size(model) <= READ_ANSWER_BYTES and model["pages"]["models"]["total"] == 1000
    one = catalog.handler(_model(_context("models:read")), {"item": "route-0500"})
    assert one["items"][0]["route_ref"] == "route-0500"


# Rework (second review): exact content where an action needs it back, identifying fields, view-true 413 words, and
# bound fields of the wrong type.

def _near_limit_configuration():
    # A saved load setup's configuration near 64 KiB, with characters that escape longer in JSON.
    return {"preset_ref": "local.llama-cpp-stock-next", "engine": "llama_cpp", "served_model_id": "big",
            "engine_options": {"flags": [f'--opt-{i}="q\u00e9\n"' for i in range(2400)], "note": "\u00e9\u4e2d" * 900}}


def test_a_field_too_big_for_one_answer_reads_back_exactly_in_parts():
    bound = MODEL_READ_BOUNDS[("models.fleet", "load_presets")]
    answer = copy.deepcopy(ANSWERS["load_presets"])
    answer["presets"][5]["configuration"] = configuration = _near_limit_configuration()
    assert 56 * 1024 < _size(configuration) < 72 * 1024
    one = bounded_read(bound, answer, {"item": "setup-005"}, model_read=True)
    assert "configuration" in one["items"][0]["omitted"]
    assert "configuration" in one["shortened"]["omitted"] and '"field"' in one["shortened"]["words"]
    parts, offset = [], 0
    while offset is not None:
        request = {"item": "setup-005", "field": "configuration", **({"offset": offset} if offset else {})}
        part = bounded_read(bound, answer, request, model_read=True)
        assert _size(_envelope(part)) <= MAX_MEDIATED_TOOL_RESULT_BYTES and part["offset"] == offset
        parts.append(part["value_json_part"])
        offset = part["next_offset"]
    assert len(parts) > 1 and json.loads("".join(parts)) == configuration  # The exact value, round trip.
    small = bounded_read(bound, answer, {"item": "setup-006", "field": "configuration"}, model_read=True)
    assert small["value"] == answer["presets"][6]["configuration"]
    with pytest.raises(LookupError):
        bounded_read(bound, answer, {"item": "setup-006", "field": "no_such_field"}, model_read=True)
    with pytest.raises(ValueError):
        bounded_read(bound, answer, {"item": "setup-005", "field": "configuration", "offset": 10 ** 9},
                     model_read=True)


def test_a_field_read_through_the_handler(fleet):
    small = fleet.handler(_model(_context("models:manage")),
                          {"action": "load_presets", "item": "setup-003", "field": "configuration"})
    assert small["value"] == ANSWERS["load_presets"]["presets"][3]["configuration"]


def test_only_lists_whose_content_an_action_needs_offer_the_field_read():
    content = {(key, item.name) for key, bound in MODEL_READ_BOUNDS.items() for item in bound.lists
               if item.content_read}
    assert content == {(("models.fleet", "load_presets"), "presets"), (("models.fleet", "on_demand.list"), "setups"),
                       (("models.fleet", "endpoints.status"), "saved_routes")}
    bound = MODEL_READ_BOUNDS[("models.fleet", "presets")]
    with pytest.raises(ValueError):
        bounded_read(bound, ANSWERS["presets"], {"item": "preset-0001", "field": "launch"}, model_read=True)
    answer = copy.deepcopy(ANSWERS["presets"])
    answer["presets"][0]["huge"] = {f"k{i:06d}": "v" * 20 for i in range(20_000)}
    one = bounded_read(bound, answer, {"item": "preset-0000"}, model_read=True)
    assert "huge" in one["shortened"]["omitted"] and "preset_id is enough" in one["shortened"]["words"]
    assert "shortened" not in bounded_read(bound, answer, {"item": "preset-0001"}, model_read=True)


def test_short_rows_carry_the_name_a_thing_is_known_by():
    catalog = bounded_read(MODEL_READ_BOUNDS[("models.catalog", None)], ANSWERS["models.catalog"], {},
                           model_read=True)
    assert catalog["pages"]["models"]["items"][0]["served_model"] == "s" * 60
    answer = copy.deepcopy(ANSWERS["on_demand.list"])
    answer["setups"][0]["recipe"]["configuration"]["served_model_id"] = "qwen-local"
    setups = bounded_read(MODEL_READ_BOUNDS[("models.fleet", "on_demand.list")], answer, {}, model_read=True)
    assert setups["pages"]["setups"]["items"][0]["recipe"]["served_model_id"] == "qwen-local"


@pytest.mark.parametrize("request_payload, principal_id, lists, not_lists", [
    ({"action": "routes"}, "capsule/worker-1", ("routes",), ("configured_routes", "route_statuses")),
    ({"action": "routes", "view": "planning"}, "capsule/worker-1", ("configured_routes", "route_statuses"),
     ("lmstudio_routes",)),
    ({"action": "routes", "view": "full"}, "capsule/worker-1", ("configured_routes", "lmstudio_routes"),
     ("route_statuses",)),
    ({"action": "routes"}, "first-party-ui:owner-1", ("configured_routes", "lmstudio_routes"), ("route_statuses",)),
])
def test_the_routes_413_words_name_lists_of_the_view_asked_for(request_payload, principal_id, lists, not_lists):
    refused = _bounded_tool_result({"ok": True, "pad": "x" * MAX_MEDIATED_TOOL_RESULT_BYTES},
                                   capability_id="models.fleet", action="routes", request=request_payload,
                                   principal_id=principal_id)
    words = refused["error"]["message"]
    assert all(f"{name}" in words for name in lists) and not any(name in words for name in not_lists), words
    selection = _bounded_tool_result({"ok": True, "pad": "x" * MAX_MEDIATED_TOOL_RESULT_BYTES},
                                     capability_id="models.fleet", action="routes",
                                     request={"action": "routes", "selection": {}}, principal_id=principal_id)
    assert '"offset"' not in selection["error"]["message"]


BAD_REQUESTS = [
    {"item": "x", "list": []},
    {"item": 5},
    {"item": ""},
    {"offset": -1, "list": "presets"},
    {"offset": 1.5, "list": "presets"},
    {"offset": "2", "list": "presets"},
    {"offset": True, "list": "presets"},
    {"whole": "yes"},
    {"whole": 1},
    {"list": {"a": 1}, "offset": 0},
    {"item": "setup-001", "field": ["configuration"]},
    {"field": "configuration"},
]


@pytest.mark.parametrize("request_payload", BAD_REQUESTS)
def test_a_bound_field_of_the_wrong_type_is_an_invalid_request(fleet, request_payload):
    with pytest.raises(ValueError):
        bounded_read(MODEL_READ_BOUNDS[("models.fleet", "load_presets")], ANSWERS["load_presets"], request_payload,
                     model_read=True)
    with pytest.raises(ApplicationServiceError) as caught:
        fleet.handler(_model(_context("models:manage")), {"action": "load_presets", **request_payload})
    assert caught.value.status == 400 and caught.value.code == "models.fleet.invalid_request"


def test_capsule_read_compacts_oversized_mailbox_and_preserves_small_inline_mailbox():
    capsule = {"capsule_id": "rocko", "capsule_kind": "master_orchestrator", "status": "active", "name": "Rocko"}
    small = {
        "ok": True,
        "status": 200,
        "result": {
            "capsule": capsule,
            "mailbox": {
                "owner_agent_id": "rocko",
                "messages": [{"sequence": 1, "payload": {"note": "hello"}}],
            },
        },
    }
    small_out = _bounded_tool_result(small, capability_id="orchestrators.read", action="capsule", effect="read_only")
    assert small_out == small

    big_messages = [{"sequence": i, "payload": {"body": "x" * 2048}} for i in range(1, 50)]
    oversized = {
        "ok": True,
        "status": 200,
        "result": {
            "capsule": capsule,
            "mailbox": {
                "owner_agent_id": "rocko",
                "next_sequence": 50,
                "messages": big_messages,
            },
        },
    }
    assert _size(oversized) > MAX_MEDIATED_TOOL_RESULT_BYTES
    compact = _bounded_tool_result(oversized, capability_id="orchestrators.read", action="capsule", effect="read_only")
    assert compact["ok"] is True and compact["status"] == 200
    assert _size(compact) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    assert compact["result"]["capsule"] == capsule
    mb = compact["result"]["mailbox"]
    assert mb["owner_agent_id"] == "rocko" and mb["next_sequence"] == 50
    assert mb["messages"] == [] and mb["message_count"] == 49 and mb["messages_omitted"] is True
    assert mb["inbox_request"] == {"action": "inbox", "capsule_id": "rocko", "limit": 20}


def test_mediated_capabilities_discover_reflects_capsule_grants_without_widening_scopes(tmp_path):
    from agent_rocko.application_services import (
        ApplicationCapabilityStatus,
        ApplicationServiceBinding,
        build_application_service_registry,
    )
    from agent_rocko.mediated_application_services import MediatedApplicationServiceCatalog
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from agent_rocko.mediated_tool_registry import MediatedToolRegistry

    def _ready(cap_id: str):
        return lambda: ApplicationCapabilityStatus(cap_id, "available", "ready", "verified", True)

    registry = build_application_service_registry((
        ApplicationServiceBinding("artifacts.read", lambda _c, _p: {}, _ready("artifacts.read")),
        ApplicationServiceBinding("settings.read", lambda _c, _p: {}, _ready("settings.read")),
        ApplicationServiceBinding("logs.read", lambda _c, _p: {}, _ready("logs.read")),
    ))
    catalog = MediatedApplicationServiceCatalog(
        registry=registry,
        principal_id="capsule/rocko",
        allowed_capability_ids=("artifacts.read", "capabilities.discover", "settings.read"),
    )
    mediated = MediatedToolRegistry()
    catalog.register_into(mediated)
    mediated.seal()
    discover_handler = mediated._entries["application.capabilities.discover"].handler
    ctx = MediatedToolContext(
        invocation_id="inv-discover-1",
        operation_id="op-discover-1",
        workload_id="wl-discover-1",
        lease_id="lease-1",
        fencing_token=1,
        workspace_root=tmp_path,
        started_at_ns=1,
    )
    listed = discover_handler(ctx, {"payload_json": '{"include_unavailable": false}'})
    assert listed["ok"] is True
    by_id = {row["capability_id"]: row for row in listed["result"]["pages"]["capabilities"]["items"]}
    assert by_id["capabilities.discover"]["authorized"] is True
    assert by_id["artifacts.read"]["authorized"] is True
    assert by_id["settings.read"]["authorized"] is True
    assert by_id["logs.read"]["authorized"] is False

    single = discover_handler(ctx, {"payload_json": '{"include_unavailable": false, "item": "artifacts.read"}'})
    assert single["ok"] is True and single["result"]["view"] == "item"
    assert single["result"]["items"][0]["capability_id"] == "artifacts.read"
    assert single["result"]["items"][0]["authorized"] is True

    denied_single = discover_handler(ctx, {"payload_json": '{"include_unavailable": false, "item": "logs.read"}'})
    assert denied_single["ok"] is True
    assert denied_single["result"]["items"][0]["authorized"] is False


def test_vme_render_observe_capabilities_filters_out_effectful_actions(tmp_path):
    from agent_rocko.application_services import (
        ApplicationCapabilityStatus,
        ApplicationServiceBinding,
        build_application_service_registry,
    )
    from agent_rocko.mediated_application_services import MediatedApplicationServiceCatalog
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from agent_rocko.mediated_tool_registry import MediatedToolRegistry

    full_caps = {
        "actions": ["capabilities", "probe_encoders", "analyze", "submit", "operation", "events", "cancel", "recover"],
        "asynchronous_submit": True,
        "supports_cancellation": True,
        "poll_action": "operation",
    }
    registry = build_application_service_registry((
        ApplicationServiceBinding(
            "vme.render",
            lambda _c, _p: dict(full_caps),
            lambda: ApplicationCapabilityStatus("vme.render", "available", "ready", "verified", True),
        ),
    ))
    catalog = MediatedApplicationServiceCatalog(
        registry=registry,
        principal_id="capsule/rocko",
        allowed_capability_ids=("vme.render",),
    )
    mediated = MediatedToolRegistry()
    catalog.register_into(mediated)
    mediated.seal()
    observe_handler = mediated._entries["application.vme.render.observe"].handler
    ctx = MediatedToolContext(
        invocation_id="inv-vme-1",
        operation_id="op-vme-1",
        workload_id="wl-vme-1",
        lease_id="lease-1",
        fencing_token=1,
        workspace_root=tmp_path,
        started_at_ns=1,
    )
    res = observe_handler(ctx, {"payload_json": '{"action": "capabilities"}'})
    assert res["ok"] is True
    assert res["result"]["actions"] == ["capabilities", "analyze", "operation", "events"]
    assert res["result"]["asynchronous_submit"] is True
    assert res["result"]["poll_action"] == "operation"


def test_self_build_manage_read_tool_filters_actions_to_read_only_allowlist(tmp_path):
    """application.self_build.manage must only advertise read-only actions it permits."""
    from agent_rocko.application_services import (
        ApplicationCapabilityStatus,
        ApplicationServiceBinding,
        build_application_service_registry,
    )
    from agent_rocko.mediated_application_services import MediatedApplicationServiceCatalog
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from agent_rocko.mediated_tool_registry import MediatedToolRegistry

    full_status = {
        "available": True,
        "candidate_only": True,
        "actions": [
            "assess",
            "candidate",
            "candidate_file",
            "candidate_search",
            "candidate_diff",
            "candidate_provenance",
            "qualification_log",
            "baseline",
            "review_summary",
            "capabilities",
            "prepare",
            "prepare_saved",
            "promotion_handoff",
            "promotion_readiness",
            "propose",
            "qualify",
            "review",
            "status",
        ],
    }
    registry = build_application_service_registry((
        ApplicationServiceBinding(
            "self_build.manage",
            lambda _c, _p: dict(full_status),
            lambda: ApplicationCapabilityStatus("self_build.manage", "available", "ready", "verified", True),
        ),
    ))
    catalog = MediatedApplicationServiceCatalog(
        registry=registry,
        principal_id="capsule/rocko",
        allowed_capability_ids=("self_build.manage",),
    )
    mediated = MediatedToolRegistry()
    catalog.register_into(mediated)
    mediated.seal()
    read_handler = mediated._entries["application.self_build.manage"].handler
    ctx = MediatedToolContext(
        invocation_id="inv-sb-1",
        operation_id="op-sb-1",
        workload_id="wl-sb-1",
        lease_id="lease-1",
        fencing_token=1,
        workspace_root=tmp_path,
        started_at_ns=1,
    )
    expected = [
        "candidate",
        "candidate_file",
        "candidate_search",
        "candidate_diff",
        "candidate_provenance",
        "qualification_log",
        "baseline",
        "review_summary",
        "capabilities",
        "promotion_readiness",
        "status",
    ]
    for payload_json in ('{"action": "capabilities"}', '{"action": "status"}', '{}'):
        res = read_handler(ctx, {"payload_json": payload_json})
        assert res["ok"] is True
        assert res["result"]["actions"] == expected
        assert "propose" not in res["result"]["actions"]
        assert "qualify" not in res["result"]["actions"]
        assert "prepare" not in res["result"]["actions"]
        assert "review_summary" in res["result"]["actions"]
        assert "candidate_provenance" in res["result"]["actions"]
        assert "baseline" in res["result"]["actions"]


def test_apps_read_bounds_large_app_catalog_for_mediated_models_only(tmp_path):
    from agent_rocko.rocko_apps_application_services import build_rocko_apps_application_service_bindings

    big_schema = {
        "type": "object",
        "properties": {f"param_{j}": {"type": "string", "description": "d" * 180} for j in range(12)},
    }
    apps = [
        {
            "app_id": f"rocko-app-{i:02d}",
            "name": f"Rocko App {i:02d}",
            "title": f"Rocko App {i:02d}",
            "version": "0.1.0",
            "description": f"Official app {i:02d}",
            "tier": "tier2",
            "status": "ready",
            "enabled": True,
            "missing_components": [],
            "launch_url": f"/apps/rocko-app-{i:02d}/",
            "ui_entrypoint": "ui/index.html",
            "state_revision": 1,
            "tools": [
                {"name": f"tool_{t}", "description": "t" * 120, "input_schema": big_schema}
                for t in range(4)
            ],
        }
        for i in range(16)
    ]

    class _FakeAppsHost:
        def list_apps(self):
            return {"apps_root": str(tmp_path / "apps"), "apps": copy.deepcopy(apps), "bundled_apps": [], "next_cursor": None}

        def get_app(self, app_id, *, since_revision=None):
            return next(a for a in apps if a["app_id"] == app_id)

    apps_read = {
        b.capability_id: b for b in build_rocko_apps_application_service_bindings(_FakeAppsHost())
    }["apps.read"]

    ui_full = apps_read.handler(_context("apps:read"), {})
    assert _size(ui_full) > MAX_MEDIATED_TOOL_RESULT_BYTES
    assert "pages" not in ui_full and len(ui_full["apps"]) == 16

    model_bounded = apps_read.handler(_model(_context("apps:read")), {})
    assert _size(model_bounded) <= READ_ANSWER_BYTES
    assert _size(_envelope(model_bounded)) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    assert model_bounded["view"] == "bounded"
    page = model_bounded["pages"]["apps"]
    assert page["total"] == 16 and len(page["items"]) == 16 and page["next_offset"] is None
    assert page["items"][0]["app_id"] == "rocko-app-00"
    assert page["items"][0]["tool_names"] == ["tool_0", "tool_1", "tool_2", "tool_3"]
    assert "tools" not in page["items"][0]

    one_item = apps_read.handler(_model(_context("apps:read")), {"item": "rocko-app-07"})
    assert one_item["view"] == "item"
    assert one_item["items"][0]["app_id"] == "rocko-app-07"
    assert len(one_item["items"][0]["tools"]) == 4

    by_id = apps_read.handler(_model(_context("apps:read")), {"app_id": "rocko-app-07"})
    assert by_id["app_id"] == "rocko-app-07" and len(by_id["tools"]) == 4


def test_orchestrator_model_selection_is_bounded_for_mediated_models_with_many_routes():
    hold = dict(cooldown_seconds=30.25, cooldown_until=1800000000.25, cooldown_state="cooling",
                cooldown_scope="this_login", cooldown_reason="rate_limited", cooldown_note="Wait", held_note="Until 12:00",
                active_invocation_count=0, shared_login_active_count=1, capacity_group="cli-" + "a" * 24)
    routes = [
        {
            "route_ref": f"model-route:cli/route-{i:03d}",
            "display_name": f"Route {i:03d}",
            "provider_id": "openai.codex-cli",
            "model": f"gpt-6.3-astra-{i:03d}",
            "privacy": "remote_allowed",
            "supported_roles": ["orchestrator", "worker", "reviewer"],
            "context_tokens": 272000,
            "capacity": 4,
            "usage_policy": "included",
            "reasoning_effort": "medium",
            "capacity_state": "saturated",
            "available_capacity": 0,
            **hold,
            "recommended": i == 0,
            "list_note": "extra verbose UI description " * 25,
            "last_call": {"at_ns": 123456, "detail": "x" * 200},
        }
        for i in range(120)
    ]
    raw = {
        "schema_version": 1,
        "capsule_id": "sub-orq-test",
        "graph_revision": 42,
        "capsule_revision": 3,
        "observed_at_ns": "1798546000000000000",
        "selected_route_ref": "model-route:cli/route-000",
        "default_available": True,
        "default_route_ref": "model-route:cli/route-000",
        "default_model": "gpt-6.3-astra-000",
        "default_display_model": "gpt-6.3-astra-000",
        "default_provider_id": "openai.codex-cli",
        "routes": routes,
        "existing_requests": [],
        "applies_to": "future_requests",
        "restart_required": False,
        "model_load_started": False,
        "switch": {"tool_id": "application.orchestrators.manage", "payload": {"action": "model_select"}},
    }
    assert _size(raw) > MAX_MEDIATED_TOOL_RESULT_BYTES
    bound = MODEL_READ_BOUNDS[("orchestrators.read", "model_selection")]
    assert bounded_read(bound, raw, {}, model_read=False) is raw
    bounded = bounded_read(bound, raw, {}, model_read=True)
    assert _size(bounded) <= READ_ANSWER_BYTES
    assert _size(_envelope(bounded)) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    assert bounded["graph_revision"] == 42 and bounded["capsule_revision"] == 3
    assert bounded["switch"]["tool_id"] == "application.orchestrators.manage"
    assert bounded["pages"]["routes"]["total"] == 120
    assert bounded["pages"]["routes"]["next_offset"] is not None
    assert hold.items() <= bounded["pages"]["routes"]["items"][0].items()
    assert "list_note" not in bounded["pages"]["routes"]["items"][0]
    one = bounded_read(bound, raw, {"item": "model-route:cli/route-055"}, model_read=True)
    assert one["items"][0]["route_ref"] == "model-route:cli/route-055"
    assert "list_note" in one["items"][0]


def test_available_routes_typed_projection_skips_raw_model_selection_bound_and_paginates(tmp_path):
    from agent_rocko.mediated_application_services import _available_routes_page
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext

    routes = [
        {
            "route_ref": f"model-route:cli/route-{i:03d}",
            "display_name": f"Route {i:03d}",
            "provider_id": "openai.codex-cli",
            "model": f"gpt-6.3-astra-{i:03d}",
            "privacy": "remote_allowed",
            "transport": "codex_cli",
            "supported_roles": ["orchestrator", "worker", "reviewer"],
            "context_tokens": 272000,
            "context_budget_source": "configured",
            "capacity": 4,
            "usage_policy": "included",
            "reasoning_effort": "medium",
            "list_note": "verbose ui description " * 25,
        }
        for i in range(120)
    ]
    raw = {
        "schema_version": 1,
        "capsule_id": "sub-orq-test",
        "graph_revision": 42,
        "capsule_revision": 3,
        "observed_at_ns": "1798546000000000000",
        "selected_route_ref": "model-route:cli/route-000",
        "default_available": True,
        "default_route_ref": "model-route:cli/route-000",
        "default_model": "gpt-6.3-astra-000",
        "default_display_model": "gpt-6.3-astra-000",
        "default_provider_id": "openai.codex-cli",
        "routes": routes,
        "existing_requests": [],
        "applies_to": "future_requests",
        "restart_required": False,
        "model_load_started": False,
        "switch": {"tool_id": "application.orchestrators.manage", "payload": {"action": "model_select"}},
    }
    from agent_rocko.contract_spine import SessionIdentity
    from agent_rocko.orchestrator_fabric import OrchestratorFabric
    sess = SessionIdentity(schema_version=1, service_id="agent_rocko", build_id="test-build", instance_id="inst-1", session_id="sess-1")
    class _StubFabric(OrchestratorFabric):
        master_capsule_id = "rocko"

    fabric = _StubFabric.__new__(_StubFabric)
    fabric.state_root = tmp_path
    fabric.operation_log = None
    fabric.event_store = None
    fabric.chat_backups = None
    fabric.self_build = SimpleNamespace(state_root=tmp_path)
    fabric.require_capsule_permission = lambda **kw: None
    fabric.model_selection_status = lambda **kw: raw
    fabric._operation_authority = lambda op_id: SimpleNamespace(session=sess)
    fabric.agent_graph = SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=(), revision=1))
    read_binding = next(
        b for b in build_orchestrator_application_service_bindings(
            fabric,
            workflow_runtime=SimpleNamespace(
                controller=SimpleNamespace(fabric=fabric),
                delivery=SimpleNamespace(journal=SimpleNamespace()),
            ),
        )
        if b.capability_id == "orchestrators.read"
    )
    # 1. Typed available_routes passes tool_argument_names={"after_route_ref"} and must receive raw['routes'].
    avail_ctx = ApplicationServiceContext(
        request_id="req-avail",
        operation_id="op-1",
        principal=ApplicationPrincipal.internal("capsule/sub-orq-test", ("orchestrators:read",)),
        mediated_workload_id="wl-1",
        mediated_lease_id="lease-1",
        mediated_fencing_token=1,
        tool_argument_names=frozenset({"after_route_ref"}),
    )
    unbounded_for_pager = read_binding.handler(avail_ctx, {"action": "model_selection", "capsule_id": "sub-orq-test"})
    assert isinstance(unbounded_for_pager.get("routes"), list) and len(unbounded_for_pager["routes"]) == 120
    page = _available_routes_page(unbounded_for_pager, "", capacity_snapshot=True)
    assert page["has_more"] is True and len(page["routes"]) > 0
    assert page["routes"][0]["route_ref"] == "model-route:cli/route-000"

    # 2. Generic mediated orchestrators.read(action="model_selection") stays bounded <= READ_ANSWER_BYTES.
    generic_ctx = ApplicationServiceContext(
        request_id="req-generic",
        operation_id="op-1",
        principal=ApplicationPrincipal.internal("capsule/sub-orq-test", ("orchestrators:read",)),
        mediated_workload_id="wl-1",
        mediated_lease_id="lease-1",
        mediated_fencing_token=1,
        tool_argument_names=None,
    )
    bounded = read_binding.handler(generic_ctx, {"action": "model_selection", "capsule_id": "sub-orq-test"})
    assert _size(bounded) <= READ_ANSWER_BYTES
    assert bounded["pages"]["routes"]["total"] == 120


def test_selection_status_caches_capsule_system_context_across_many_routes():
    from agent_rocko.model_route_switching import selection_status

    context_calls = 0

    def _ctx(capsule, *, isolation=None):
        nonlocal context_calls
        context_calls += 1
        return "cached system context"

    routes = [
        {
            "route_ref": f"model-route:cli/route-{i:02d}",
            "provider_id": "openai.codex-cli",
            "model": f"gpt-6.3-astra-{i:02d}",
            "privacy": "remote_allowed",
            "transport": "codex_cli",
            "supported_roles": ["orchestrator", "worker"],
            "context_tokens": 131072,
            "capacity": 4,
            "usage_policy": "included",
        }
        for i in range(25)
    ]
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class _CapsuleStub:
        capsule_id: str
        capsule_kind: str
        model_route_ref: str
        revision: int
        updated_at_ns: int
        session: object

    from agent_rocko.contract_spine import SessionIdentity

    capsule = _CapsuleStub(
        capsule_id="sub-orq-cache",
        capsule_kind="sub_orchestrator",
        model_route_ref="model-route:cli/route-00",
        revision=1,
        updated_at_ns=100,
        session=SessionIdentity(
            schema_version=1,
            service_id="agent_rocko",
            build_id="test-build",
            instance_id="inst-1",
            session_id="sess-1",
        ),
    )
    resolver = SimpleNamespace(
        master_model_routes=lambda: routes,
        configured_model_routes=lambda: routes,
        model_route_display_metadata=lambda: {},
        route_statuses=lambda: [],
    )
    fabric = SimpleNamespace(
        _retained_capsule=lambda cid: capsule,
        model_route_execution_resolver=resolver,
        _capsule_system_context=_ctx,
        agent_graph=SimpleNamespace(snapshot=lambda: SimpleNamespace(revision=7)),
        event_store=SimpleNamespace(read_stream_events_by_type=lambda *a, **kw: []),
        harness=None,
    )
    status = selection_status(fabric, "sub-orq-cache")
    assert len(status["routes"]) == 25
    assert context_calls == 1
