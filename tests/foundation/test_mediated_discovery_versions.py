"""Discovery correctness, scoped visibility and exact legacy replay contracts."""
from dataclasses import replace
import time

import pytest

from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolContext, MediatedToolPermissionDenied
from agent_rocko.mediated_tool_registry import MediatedToolRegistry, provider_tool_name
from .test_mediated_application_services import _chat_binding, _status
from .test_mediated_tool_execution import _environment, _executor


def _services():
    services = ApplicationServiceRegistry()
    for capability in ("artifacts.read", "canvases.read", "contracts.read", "history.read") + tuple(
        f"fixture.item{index:02d}" for index in range(48)
    ):
        services.declare(ApplicationServiceDefinition(capability, "Inspect bounded records for the telescope."))
        services.bind(capability, lambda _context, payload: {"echo": dict(payload)},
                      lambda capability=capability: _status(capability))
    services.freeze()
    return services


def _registry(version, *, allowed=None):
    return default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            _services(), principal_id="capsule/rocko", allowed_capability_ids=allowed,
            discovery_version=version,
        ), include_model_discovery=True, discovery_version=version,
    )


def _context(tmp_path, binding=None):
    return MediatedToolContext(
        workspace_root=tmp_path, operation_id="op", workload_id="work", invocation_id="call",
        lease_id="lease", fencing_token=1, started_at_ns=time.time_ns(),
        routing_binding=_chat_binding() if binding is None else binding,
    )


@pytest.mark.parametrize("recursive", [False, True])
def test_current_discovery_compiles_every_declared_capability(recursive):
    """Compile the real current projections, including capabilities absent from the paging fixture."""
    from agent_rocko.application_services import load_application_service_catalog
    from .test_mediated_application_services import _specialist_service
    version = tool_discovery_version_for_binding(_chat_binding())
    checked = []
    for definition in load_application_service_catalog():
        capability = definition.capability_id
        try:
            registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
                _specialist_service(capability, []), principal_id='capsule/rocko', discovery_version=version,
                recursive_coordination=recursive),
                discovery_version=version)
            assert registry.catalog_sha256
        except Exception as error:
            pytest.fail(f'Current discovery{version} cannot compile {capability}: {error}')
        checked.append(capability)
    assert 'orchestrators.manage' in checked and 'history.read' in checked


def _page(registry, version, context, **arguments):
    entry = registry.resolve("tool.catalog_page", "1.0.0" if version == 1 else "1.1.0")
    return entry.handler(context, entry.definition.validate_arguments(arguments))


def test_exact_suffix_search_avoids_shared_help_and_retains_legacy_pages(tmp_path):
    legacy, current = _registry(1), _registry(2)
    # Independently compared against installed-source280 in discovery-delta283.json.
    # All33 affected v1–11 catalogs agree; candidate11 expectations were stale.
    # PORT19-24/26 (2026-09-25): canvases.read became observational (READ_ONLY_APPLICATION_SERVICE_
    # CAPABILITIES; manifest preview moved onto it). A per-tool diff against the pre-takeover source
    # shows application.canvases.read is the only changed definition in both catalogs.
    # C066: exact per-tool installed comparison saved in legacy-catalog-delta.json;
    # only intentional C049 Canvas read guidance changed, no schema/permission drift.
    assert legacy.catalog_sha256 == "62a439119e341869a3c2b02cbf507368c2f09dd1c2b768bd62cfbf954042e29b"
    assert current.catalog_sha256 == "0893bccdae6d8e58bad8a1ae4219f0404bf2005ded697ace74238d4d5fecc763"
    context = _context(tmp_path)
    old = _page(legacy, 1, context, query="contracts.read", limit=2)
    assert old["match_count"] == 52
    assert [r["tool_id"] for r in old["tools"]] == ["application.artifacts.read", "application.canvases.read"]
    assert old["next_offset"] == 2
    assert _page(legacy, 1, context, query="contracts.read", offset=2, limit=2)["tools"][0]["tool_id"] == "application.contracts.read"
    for query in ("contracts.read", "application.contracts.read", "  CONTRACTS.READ  "):
        page = _page(current, 2, context, query=query, limit=2)
        assert page["match_count"] == 1 and page["next_offset"] is None
        assert page["tools"][0]["tool_id"] == "application.contracts.read"
    # Versioned behavior has a different identity; old saved pages remain stable.
    assert legacy.catalog_sha256 != current.catalog_sha256
    assert _page(legacy, 1, context, query="contracts.read", limit=2) == old


def test_named_paging_and_description_fallback_are_deterministic(tmp_path):
    registry, context = _registry(2), _context(tmp_path)
    found = []
    offset = 0
    while True:
        page = _page(registry, 2, context, query="fixture.item", offset=offset, limit=7)
        assert page["match_count"] == 48
        found.extend(r["tool_id"] for r in page["tools"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]
    assert found == [f"application.fixture.item{i:02d}" for i in range(48)]
    assert _page(registry, 2, context, query="telescope")["match_count"] == 51
    assert _page(registry, 2, context, query="nonexistent-capability")["match_count"] == 0


def test_scope_is_applied_before_matching_and_exact_schema_cannot_bypass_it(tmp_path):
    registry = _registry(2, allowed=("history.read",))
    context = _context(tmp_path)
    assert _page(registry, 2, context, query="contracts.read")["match_count"] == 0
    schema = registry.resolve("tool.schema", "1.1.0")
    with pytest.raises(MediatedToolPermissionDenied):
        schema.handler(context, {"tool_id": "application.contracts.read"})
    history = schema.handler(context, {"tool_id": "application.history.read"})["tool"]
    assert history["version"] == "1.1.0" and "recall_execution" in history["description"]
    observer = default_harness_routing_policy().bind(
        "operation.context-history.worker", context.routing_binding.route, core_system_prompt="Core"
    )
    visible = _page(registry, 2, _context(tmp_path, observer), query="history.read")["tools"]
    assert [r["tool_id"] for r in visible] == ["application.history.read.context-observe"]
    # Updating generic history guidance grants no new specialist actions.
    specialist = registry.schema(visible[0]["tool_id"], observer)
    assert specialist["version"] == "1.0.0"
    assert "refresh_execution" not in specialist["description"]


def test_only_explicit_new_routing_enrolls_discovery():
    binding = replace(_chat_binding(), policy_version="2.69.0")
    assert tool_discovery_version_for_binding(binding) == 51
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.68.0")) == 50
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.67.0")) == 49
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.66.0")) == 48
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.65.0")) == 47
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.64.0")) == 47
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.63.0")) == 46
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.62.0")) == 46
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.60.0")) == 45
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.61.0")) == 45
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.59.0")) == 44
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.57.0")) == 43
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.58.0")) == 43
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.56.0")) == 42
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.55.0")) == 42
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.54.0")) == 41
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.53.0")) == 40
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.52.0")) == 39
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.51.0")) == 38
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.50.0")) == 37
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.49.0")) == 36
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.47.0")) == 35
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.48.0")) == 35
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.39.0")) == 27
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.36.0")) == 26
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.35.0")) == 25
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.33.0")) == 24
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.24.0")) == 16
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.23.0")) == 15
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.19.0")) == 11
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.18.0")) == 10
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.17.0")) == 9
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.16.0")) == 8
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.8.0")) == 3
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.5.0")) == 2
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.4.0")) == 1
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.6.0")) == 2
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.7.0")) == 2
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.9.0")) == 4
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.10.0")) == 4
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.11.0")) == 5
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.12.0")) == 6
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.13.0")) == 7
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.14.0")) == 7
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.15.0")) == 1
    assert tool_discovery_version_for_binding(replace(binding, policy_id="custom.policy")) == 1


def test_new_catalog_executes_and_replays_exact_saved_page(tmp_path):
    environment = _environment(tmp_path)
    registry = default_mediated_tool_registry(include_model_discovery=True, discovery_version=2)
    invocation = environment.invocation("page-v2", tool_id="tool.catalog_page", tool_version="1.1.0",
                                        arguments={"query": "repository", "limit": 2})
    first = _executor(environment, registry).execute(invocation, environment.binding)
    second = _executor(environment, registry).execute(invocation, environment.binding)
    assert first.result == second.result and second.receipt.replayed
    assert first.result["match_count"] == 5


@pytest.mark.parametrize("version", [True, 0, 999, "3"])
def test_unknown_discovery_versions_fail_closed(version):
    with pytest.raises(ValueError, match="discovery version"):
        default_mediated_tool_registry(discovery_version=version)
    with pytest.raises(ValueError, match="discovery version"):
        application_service_tool_catalog(_services(), principal_id="capsule/rocko", discovery_version=version)


@pytest.mark.parametrize("version", [3, 4, 5])
def test_provider_name_discovery_is_scoped_and_legacy_remains_exact(tmp_path, version):
    context = _context(tmp_path)
    current = _registry(version, allowed=("history.read",))
    schema = current.resolve('tool.schema', '1.2.0')
    by_id = schema.handler(context, {'tool_id': 'application.history.read'})
    by_name = schema.handler(context, {'tool_id': 'application_history_read'})
    assert by_name == by_id
    assert by_name['tool']['tool_id'] == 'application.history.read'
    for name in ('application_contracts_read', 'application.contracts.read'):
        with pytest.raises(MediatedToolPermissionDenied):
            schema.handler(context, {'tool_id': name})
    with pytest.raises(ValueError):
        schema.handler(context, {'tool_id': 'application_HISTORY_read'})
    # The specialist may only discover its own scoped projection.
    observer = default_harness_routing_policy().bind(
        'operation.context-history.worker', context.routing_binding.route, core_system_prompt='Core')
    with pytest.raises(MediatedToolPermissionDenied):
        schema.handler(_context(tmp_path, observer), {'tool_id': 'application_history_read'})
    for version in (1, 2):
        legacy = _registry(version).resolve('tool.schema', '1.0.0' if version == 1 else '1.1.0')
        with pytest.raises(MediatedToolPermissionDenied):
            legacy.handler(context, {'tool_id': 'application_history_read'})


def test_provider_names_use_exact_catalog_hash_and_reject_ambiguous_names(tmp_path):
    definition = _registry(2).resolve('application.history.read', '1.1.0').definition
    registry = MediatedToolRegistry()
    long_id = 'application.' + 'long_component_' * 5 + '.read'
    for tool_id in (long_id, 'fixture.one.two', 'fixture.one_two'):
        registry.register(replace(definition, tool_id=tool_id,
                                  argument_schema=definition.as_dict()['argument_schema']),
                          lambda _c, _a: {})
    registry.seal()
    binding = _context(tmp_path).routing_binding
    name = provider_tool_name(long_id, catalog_sha256=registry.catalog_sha256)
    assert len(name) == 64
    assert registry.model_schema(name, binding) == registry.schema(long_id, binding)
    for unknown in ('fixture_one_two', provider_tool_name(long_id, catalog_sha256='0' * 64)):
        with pytest.raises(MediatedToolPermissionDenied):
            registry.model_schema(unknown, binding)


def test_restricted_regex_guidance_is_versioned_without_weakening_search(tmp_path):
    from agent_rocko.mediated_tool_builtin import repository_search
    old = default_mediated_tool_registry(discovery_version=24).resolve("repository.search", "1.2.0").definition
    new = default_mediated_tool_registry(discovery_version=25).resolve("repository.search", "1.3.0").definition
    assert "alternation" not in old.argument_schema["properties"]["query"]["description"]
    guidance = new.argument_schema["properties"]["query"]["description"]
    assert all(word in guidance for word in ("alternation", "grouping", "repetition", "literal"))
    (tmp_path / "sample.txt").write_text("alpha beta", encoding="utf-8")
    context = _context(tmp_path)
    with pytest.raises(ValueError, match="alternation"):
        repository_search(context, {"query": "alpha|beta", "mode": "safe_regex_v1", "max_results": 5})
    assert repository_search(context, {"query": "alpha", "mode": "literal", "max_results": 5})["match_count"] == 1
