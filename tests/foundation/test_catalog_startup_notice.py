"""Exercise startup notices and retained source status on the first-party ingress."""
import json

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.history_pages import encoded_size
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.served_ui import _retained_source_notice, make_server_from_checkpoint

from .test_implementation_graph_self_index import ask, fabric_service, installed, put  # noqa: F401
from .test_mediated_discovery_versions import _context
from .test_served_ui import RunningServer, _driver, _open_ui_session, _ui_headers


RETAINED_PATH = "config/product/harness-library/recursive-phase-dispositions.json"
REFUSAL = "Running the installed version. Merge cli.py with the installed source."
CONFLICT = (
    "1 file in your Agent Rocko folder differs from the installed app and was not applied. "
    "Details: guardian-state/application-source/retained-differences.json and retained-details.json. "
    "1 large optional file was not checked. "
    "Exact installed copies for merging are in retained-installed-source.zip in that folder."
)
OVERLAY = "Added 3 optional engine choices. No engines or models were installed."
NOTE = "The installed app stays as it is until a full app update. No action is needed."


@pytest.mark.parametrize("case,notice", [
    ("retained", None), ("refusal", REFUSAL), ("conflict", CONFLICT),
    ("overlay", OVERLAY), ("active-overlay", OVERLAY), ("unchecked", None),
])
def test_first_party_notice_is_present_on_the_actual_native_response_path(
    tmp_path, monkeypatch, installed, case, notice,
):
    state = tmp_path / "state"
    host = tmp_path / "host"
    host.mkdir()
    monkeypatch.setenv("AR_STATE_ROOT", str(state))
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", str(host))
    row = {"path": RETAINED_PATH, "reason": "retained installed configuration; requires its own qualified delivery"}
    optional = {"path": "config/product/large.bin", "reason": "not compared: optional payload larger than 16 MiB"}
    summary = dict(retained_differences=[row], retained_total=1, uncompared_total=1,
                   checkout_conflict=case == "conflict", truncated=False)
    if case == "refusal":
        summary["startup_refusal"] = REFUSAL
    elif case == "conflict":
        summary["installed_copy_archive"] = "retained-installed-source.zip"
    elif case == "unchecked":
        summary = {"retained_differences": []}
    (host / "retained-differences.json").write_text(json.dumps(summary), encoding="utf-8")
    (host / "retained-details.json").write_text(json.dumps({
        "retained_differences": [optional] if case == "unchecked" else [optional, row],
    }), encoding="utf-8")

    additions = ["inference.magnitude", "inference.strata", "inference.tqllm"]
    active = state / "application-updates/active.json"
    active.parent.mkdir(parents=True)
    active.write_text(json.dumps(dict(base_build_id="base", source_revision="a" * 64,
        catalog_additions=additions if case in {"active-overlay", "refusal"} else [])), encoding="utf-8")
    if case == "overlay":
        overlay = state / "components/catalog-overlay.json"
        overlay.parent.mkdir()
        overlay.write_text(json.dumps(dict(schema=1, base_catalog_fingerprint="b" * 64,
            target_catalog_fingerprint="c" * 64, source_revision="a" * 64,
            added_component_ids=additions, added_preset_ids=[], added_pack_ids=[])), encoding="utf-8")

    assert _retained_source_notice(summary) == (notice if case in {"refusal", "conflict"} else None)
    _driver(tmp_path)
    fabric, registry = fabric_service(tmp_path, installed)
    fabric.implementation_graph.ensure_open()
    server = make_server_from_checkpoint(tmp_path / "repository-slice.json", port=0,
        application_services=registry, build_id="base", instance_id="notice-instance")
    with RunningServer(server) as running:
        _, session, cookie, _ = _open_ui_session(running)
        status, body, headers = running.request_with_headers("GET", "/api/ui/v1/implementation?action=self_model",
            headers=_ui_headers(running, "source-status", cookie=cookie, csrf=session["csrf_token"]))
        assert status == 200, body
        assert headers.get("x-agent-rocko-startup-notice") == notice
        durable = json.loads(body)["result"]["durable_state"]
        source_status = durable["implementation"].get("retained_source_note")
        assert "retained_source_note" not in durable["implementation_refresh"]["last_verified"]
        if case in {"retained", "overlay", "active-overlay"}:
            assert "1 file in your Agent Rocko folder differs from the installed app" in source_status
            assert NOTE in source_status
            assert RETAINED_PATH in source_status
            assert optional["path"] not in source_status
        else:
            assert source_status is None

    if case == "retained":
        catalog = application_service_tool_catalog(registry, principal_id="capsule/rocko",
            allowed_capability_ids=("implementation.read",), discovery_version=134)
        tools = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=134)
        tool = tools.resolve("application.implementation.read", "1.1.0")
        result = tool.handler(_context(tmp_path), {"payload": {"action": "map"}})
        assert result["ok"], result
        assert RETAINED_PATH in result["result"]["retained_source_note"]


@pytest.mark.parametrize("count", [1, 200])
def test_service_root_map_reserves_space_for_the_note_and_retries_failed_reads(tmp_path, installed, monkeypatch, count):
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", str(tmp_path))
    report = tmp_path / "retained-differences.json"
    report.write_text("{", encoding="utf-8")
    module = ('"""' + 'Source overview ' * 13 + '"""\n').encode()
    for index in range(35):
        put(installed, f"area_{index:02d}/__init__.py", module)
    fabric, registry = fabric_service(tmp_path, installed)
    fabric.refresh_implementation()
    before = ask(registry, "map")
    assert before["next_cursor"] and "retained_source_note" not in before

    paths = [RETAINED_PATH, *(f"src/{'source_' * 9}{index:03d}.py" for index in range(count - 1))]
    report.write_text(json.dumps(dict(retained_total=count, truncated=count > 128,
        retained_differences=[{"path": path} for path in paths[:128]])), encoding="utf-8")
    principal = ApplicationPrincipal.internal("user", ("implementation:read",))
    response = registry.invoke("implementation.read", ApplicationServiceContext("map-size", principal), {"action": "map"})
    assert response.ok, response
    answer = response.as_dict()
    result = answer["result"]
    note = result["retained_source_note"]
    message, *lines = note.splitlines()
    assert message.endswith(NOTE)
    assert encoded_size(note) <= 600 and encoded_size(answer) <= 8192
    assert encoded_size(result["entries"]) + encoded_size({"retained_source_note": note}) <= 7102
    assert result["next_cursor"]
    if count > 1:
        *names, remainder = lines
        assert 0 < len(names) <= 5 and names == paths[:len(names)]
        assert remainder.startswith(f"and {count - len(names)} more.")
        assert "guardian-state/application-source/retained-details.json" in remainder
    else:
        assert lines == paths
    print(f"{count} differing files: {len(note.encode('utf-8'))} note bytes, {encoded_size(answer)} service bytes")
    for action, args in [("map", {"prefix": "src"}), ("map", {"cursor": result["next_cursor"]}),
                         ("status", {}), ("inventory", {})]:
        assert "retained_source_note" not in ask(registry, action, **args)
    assert "retained_source_note" not in ask(registry, "self_model")["durable_state"]["implementation"]
