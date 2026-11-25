"""Read views report the selected runtime without falsifying base authority."""
from types import SimpleNamespace

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.component_application_services import build_component_application_service_bindings
from agent_rocko.optional_components import OptionalComponentStateAuthority, optional_component_catalog_fingerprint
from .test_component_application_services import _NativeManager
from .test_optional_native_releases import service
from .test_optional_release_scopes import install_scope


def test_models_and_presets_report_selected_release_with_genuine_joined_catalog(tmp_path):
    releases, _, values = service(tmp_path)
    state = OptionalComponentStateAuthority(tmp_path / "base-state")
    before = state.observe()
    scope = install_scope(tmp_path / "fixture-install", releases.scopes, *values)
    releases.scopes.activate(scope, expected_revision=0)
    bindings = {row.capability_id: row for row in build_component_application_service_bindings(
        state, native_manager=_NativeManager(), runtime_updates=SimpleNamespace(latest_releases=releases))}
    context = ApplicationServiceContext("selected-view", ApplicationPrincipal.internal("user", ("components:read", "models:read")))
    result = bindings["components.read"].handler(context, {"action": "first_run"})
    offer = next(row for row in result["offers"] if row["id"] == values[0]["component_id"])
    assert offer["installed_status"] == "installed"
    assert offer["target"]["version"] == values[0]["version"]
    assert offer["installability"]["action_required"] is False
    presets = bindings["models.fleet"].handler(context, {"action": "presets"})
    preset = next(row for row in presets["presets"] if row["preset_id"] == "local.llama-cpp-stock")
    assert preset["installation_state"] == "installed" and preset["qualification_state"] == "qualified"
    catalog, projected_state = releases.scopes.read_view(state)
    assert presets["component_catalog_fingerprint"] == optional_component_catalog_fingerprint(catalog)
    assert projected_state["catalog_fingerprint"] != before["catalog_fingerprint"]
    assert state.observe() == before
    assert state.catalog["components"] != catalog["components"]


def test_update_monitor_uses_selected_revision_instead_of_offering_bundled_downgrade(tmp_path, monkeypatch):
    from agent_rocko.runtime_update_inventory import RuntimeUpdateInventory, source_for
    releases, _, values = service(tmp_path)
    state = OptionalComponentStateAuthority(tmp_path / "base-state")
    before = state.observe()
    scope = install_scope(tmp_path / "fixture-install", releases.scopes, *values)
    releases.scopes.activate(scope, expected_revision=0)
    inventory = RuntimeUpdateInventory(tmp_path / "monitor", state, None, optional_releases=releases.scopes)
    component, revision = values[0]["component_id"], values[0]["revision"]
    observed = {"ref": revision, "checked_at_ns": 1, "attempted_at_ns": 1, "error": None}
    monkeypatch.setattr(inventory, "_load", lambda: {source_for(component)[1]: observed})
    row = next(r for r in inventory.observe()["entries"] if r["id"] == component)
    assert row["installed_version"] == row["installed_ref"] == revision
    assert row["selected_release"] == {"scope_id": scope, "version": revision, "ref": revision}
    assert not row["qualified_update_available"] and not row["upstream"]["differs"]
    assert row["offered_ref"] != revision
    observed["ref"] = "e" * 40
    row = next(r for r in inventory.observe()["entries"] if r["id"] == component)
    assert row["upstream"]["differs"] and not row["upstream"]["newer"]
    assert not row["qualified_update_available"]
    assert inventory._background_sources() == {source_for(component)[:2]}
    assert state.observe() == before
