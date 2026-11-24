"""Versioned skill-candidate labels without changing saved discovery catalogs."""
from dataclasses import replace

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.model_provider import ModelRoute
from .test_mediated_application_services import _specialist_service

TOOL_ID = "application.orchestrators.capture_skill_candidate"


def _definitions(version):
    services = _specialist_service("orchestrators.manage", [])
    catalog = application_service_tool_catalog(
        services, principal_id="system", discovery_version=version,
    )
    registry = MediatedToolRegistry()
    catalog.register_into(registry)
    registry.seal()
    return {tool_id: entry.definition for tool_id, entry in registry._entries.items()}


def test_new_candidate_label_preserves_actual_review_status_and_authority():
    old = _definitions(50)
    new = _definitions(51)
    before, after = old[TOOL_ID], new[TOOL_ID]
    assert before.version == "1.0.0"
    assert after.version == "1.1.0"
    assert "sources stay labelled unreviewed" in before.description
    assert "unreviewed" not in after.description
    assert "actual status and reviewer verdicts" in after.description
    assert "neither workflow acceptance nor procedure qualification is implied" in after.description
    assert before.argument_schema == after.argument_schema
    assert after.effect == before.effect == "external_effect"
    assert after.approval_required == before.approval_required is True
    assert after.required_authorities == before.required_authorities
    assert after.implementation_sha256 != before.implementation_sha256
    assert set(old) == set(new)
    for tool_id in old.keys() - {TOOL_ID}:
        assert old[tool_id].as_dict() == new[tool_id].as_dict()
    # New projection must not mutate the legacy request used on a later lookup.
    assert _definitions(50)[TOOL_ID].as_dict() == before.as_dict()


def test_new_candidate_name_validation_is_versioned_and_preapproval():
    import json
    import pytest
    from agent_rocko.workflow_skill_candidates import validate_candidate_name
    services = _specialist_service("orchestrators.manage", [])
    registries = {}
    for version in (50, 83, 84):
        registry = MediatedToolRegistry()
        application_service_tool_catalog(services,principal_id="system",discovery_version=version).register_into(registry)
        registry.seal()
        registries[version] = registry
    valid = {"capsule_id":"rocko", "workflow_id":"saved-guide", "expected_revision":4,
             "workload_id":"guide", "expected_output_sha256":"a"*64,
             "name":"source-backed-read-only-user-guide", "description":"A source-backed guide.",
             "procedure":"Read exact source and saved tests; do not invent browser observations."}
    for version, registry in registries.items():
        typed = registry._entries[TOOL_ID]
        assert typed.validate_arguments(valid) == valid
        assert typed.definition.approval_required is True
        for name in ("Source-backed read-only user guide", "nul", "com1"):
            bad = {**valid, "name":name}
            with pytest.raises(ValueError):
                validate_candidate_name(name)
            if version < 84:
                assert typed.validate_arguments(bad) == bad, "historical catalogs retain their exact validation contract"
            else:
                with pytest.raises(ValueError):
                    typed.validate_arguments(bad)
                with pytest.raises(ValueError):
                    registry._entries["application.orchestrators.manage"].validate_arguments(
                        {"payload": {"action":"capture_skill_candidate", **bad}})
    before, after = _definitions(83), _definitions(84)
    assert after[TOOL_ID].implementation_sha256 != before[TOOL_ID].implementation_sha256
    assert after["application.orchestrators.manage"].implementation_sha256 != before["application.orchestrators.manage"].implementation_sha256
    for key in before.keys() - {TOOL_ID, "application.orchestrators.manage"}:
        assert before[key].as_dict() == after[key].as_dict()
    binding = default_harness_routing_policy().bind("chat", ModelRoute("worker.test","http://127.0.0.1:18001/v1","model"), core_system_prompt="Core")
    assert tool_discovery_version_for_binding(binding) >= 84  # Source151: new enough for the contract; not a pin.
    assert tool_discovery_version_for_binding(replace(binding,policy_version="2.108.0")) == 83


def test_only_new_policy_enrolls_candidate_label_correction():
    binding = default_harness_routing_policy().bind(
        "chat", ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "model"),
        core_system_prompt="Core",
    )
    binding = replace(binding, policy_version="2.70.0")
    assert binding.policy_version == "2.70.0"
    assert tool_discovery_version_for_binding(binding) == 52
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.69.0")) == 51
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.68.0")) == 50
