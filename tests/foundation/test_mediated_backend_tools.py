from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

import pytest

from agent_rocko.harness_routing import (
    HarnessPhaseRoute,
    HarnessRoutingPolicy,
    default_harness_routing_policy,
)
from agent_rocko.mediated_backend_tools import (
    BACKEND_FAMILIES,
    MediatedBackendToolBinding,
    MediatedBackendToolCatalog,
    MediatedBackendToolError,
)
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolContext,
    MediatedToolDefinition,
)
from agent_rocko.model_provider import ModelRoute


FAMILY_PHASES = {
    "web": "operation.web-research.worker",
    "browser": "operation.browser-control.worker",
    "computer": "operation.computer-control.worker",
    "creator": "operation.creator.worker",
    "publication": "operation.publication.worker",
}
FAMILY_ROLES = {
    "web": "worker.web-research",
    "browser": "worker.browser-control",
    "computer": "worker.computer-control",
    "creator": "worker.creator",
    "publication": "worker.publication",
}


def _definition(family: str, suffix: str = "observe") -> MediatedToolDefinition:
    _, authority, skill_id = BACKEND_FAMILIES[family]
    configuration_sha256 = (family.encode().hex() * 64)[:64]
    return MediatedToolDefinition(
        tool_id=f"{family}.{suffix}",
        version="1.0.0",
        description=f"Perform one exact bounded {family} operation.",
        category=family,
        effect="external_effect",
        required_authorities=(authority, "tool.invoke"),
        required_skill_ids=(skill_id,),
        argument_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "value": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64,
                }
            },
            "required": ["value"],
        },
        approval_required=True,
        max_result_bytes=8 * 1024,
        implementation_sha256=configuration_sha256,
    )


def _binding(family: str, suffix: str = "observe") -> MediatedBackendToolBinding:
    return MediatedBackendToolBinding(
        backend_id=f"backend.{family}.{suffix}",
        backend_family=family,
        backend_version="1.0.0",
        backend_configuration_sha256=(family.encode().hex() * 64)[:64],
        definition=_definition(family, suffix),
        handler=lambda _context, arguments: {"echo": arguments["value"]},
    )


def _changed_definition(
    definition: MediatedToolDefinition,
    **changes,
) -> MediatedToolDefinition:
    values = definition.as_dict()
    values.update(changes)
    values["required_authorities"] = tuple(values["required_authorities"])
    values["required_skill_ids"] = tuple(values["required_skill_ids"])
    return MediatedToolDefinition(**values)


def _context(cancellation=None) -> MediatedToolContext:
    return MediatedToolContext(
        workspace_root=Path("."),
        operation_id="operation-backend-1",
        workload_id="workload-backend-1",
        invocation_id="invocation-backend-1",
        lease_id="lease-backend-1",
        fencing_token=1,
        started_at_ns=1,
        cancellation=cancellation,
    )


def _route() -> ModelRoute:
    return ModelRoute("worker.test", "http://127.0.0.1:18001/v1", "model")


def _backend_contract_test_policy() -> HarnessRoutingPolicy:
    """Re-enable dormant effect vocab only for low-level binding contract tests."""

    production = default_harness_routing_policy()
    roles = production.roles
    enabled_skills = {BACKEND_FAMILIES[name][2] for name in FAMILY_PHASES}
    skills = tuple(
        replace(skill, enabled=True) if skill.skill_id in enabled_skills else skill
        for skill in production.skills
    )
    phases = tuple(
        HarnessPhaseRoute(
            FAMILY_PHASES[name],
            FAMILY_ROLES[name],
            (BACKEND_FAMILIES[name][2],),
        )
        for name in FAMILY_PHASES
    )
    return HarnessRoutingPolicy(
        "test.backend-contracts",
        "1.0.0",
        roles,
        skills,
        phases,
    )


def test_backend_catalog_is_stable_wrapped_and_has_no_ambient_discovery():
    first = MediatedBackendToolCatalog((_binding("web"), _binding("browser")))
    second = MediatedBackendToolCatalog((_binding("browser"), _binding("web")))

    assert first.catalog_sha256 == second.catalog_sha256
    assert first.as_dict()["ambient_discovery"] is False
    assert first.as_dict()["generic_shell_available"] is False

    registry = default_mediated_tool_registry(backend_tool_catalog=first)
    binding = _backend_contract_test_policy().bind(
        FAMILY_PHASES["web"],
        _route(),
        core_system_prompt="Immutable core",
    )
    entry = registry.resolve("web.observe", "1.0.0")
    result = entry.handler(_context(), {"value": "bounded"})

    assert result["backend"]["backend_id"] == "backend.web.observe"
    assert result["backend"]["catalog_sha256"] == first.catalog_sha256
    assert result["result"] == {"echo": "bounded"}
    assert result["host_injected_backend"] is True
    assert result["provider_defined_backend"] is False
    assert result["generic_shell_used"] is False
    assert [tool["tool_id"] for tool in registry.manifest(binding)["tools"]] == [
        "web.observe"
    ]


def test_each_backend_family_is_visible_only_to_its_exact_role_and_skill():
    catalog = MediatedBackendToolCatalog(
        tuple(_binding(name) for name in BACKEND_FAMILIES)
    )
    registry = default_mediated_tool_registry(backend_tool_catalog=catalog)
    policy = _backend_contract_test_policy()

    for family, phase in FAMILY_PHASES.items():
        binding = policy.bind(phase, _route(), core_system_prompt="Immutable core")
        visible = [tool["tool_id"] for tool in registry.manifest(binding)["tools"]]
        assert visible == [f"{family}.observe"]

    repository = default_harness_routing_policy().bind(
        "operation.repository-tool.worker",
        _route(),
        core_system_prompt="Immutable core",
    )
    assert all(
        tool["category"] == "repository"
        for tool in registry.manifest(repository)["tools"]
    )


def test_backend_bindings_reject_family_authority_skill_and_generic_shell_drift():
    web = _binding("web")

    with pytest.raises(ValueError, match="family"):
        replace(web, backend_family="browser")
    with pytest.raises(ValueError, match="authorities"):
        replace(
            web,
            definition=_changed_definition(
                web.definition,
                required_authorities=("browser.control", "tool.invoke"),
            ),
        )
    with pytest.raises(ValueError, match="skill"):
        replace(
            web,
            definition=_changed_definition(
                web.definition,
                required_skill_ids=("browser.control",),
            ),
        )
    with pytest.raises(ValueError, match="generic command or shell"):
        _binding("computer", "shell")


def test_backend_catalog_refuses_duplicates_bad_types_and_late_registration():
    web = _binding("web")
    with pytest.raises(ValueError, match="duplicate"):
        MediatedBackendToolCatalog((web, web))
    with pytest.raises(TypeError, match="MediatedBackendToolCatalog"):
        default_mediated_tool_registry(backend_tool_catalog=object())

    catalog = MediatedBackendToolCatalog((web,))
    registry = default_mediated_tool_registry(backend_tool_catalog=catalog)
    with pytest.raises(MediatedBackendToolError, match="sealed"):
        catalog.register_into(registry)


def test_pre_cancelled_backend_never_calls_the_host_handler():
    called = False

    def handler(_context, _arguments):
        nonlocal called
        called = True
        return {"ok": True}

    binding = replace(_binding("web"), handler=handler)
    catalog = MediatedBackendToolCatalog((binding,))
    registry = default_mediated_tool_registry(backend_tool_catalog=catalog)
    cancellation = threading.Event()
    cancellation.set()

    with pytest.raises(MediatedBackendToolError, match="cancelled before start"):
        registry.resolve("web.observe", "1.0.0").handler(
            _context(cancellation),
            {"value": "bounded"},
        )
    assert called is False


def test_backend_keeps_completed_effect_when_cancelled_after_handler_returns():
    cancellation = threading.Event()

    def cancelled_handler(_context, _arguments):
        cancellation.set()
        return {"ok": True}

    cancelled = replace(_binding("web"), handler=cancelled_handler)
    cancelled_catalog = MediatedBackendToolCatalog((cancelled,))
    cancelled_registry = default_mediated_tool_registry(
        backend_tool_catalog=cancelled_catalog
    )
    completed = cancelled_registry.resolve("web.observe", "1.0.0").handler(
        _context(cancellation), {"value": "x"}
    )

    assert cancellation.is_set()
    assert completed["result"] == {"ok": True}


def test_backend_rejects_non_json_completion():

    non_json = replace(
        _binding("web"),
        handler=lambda _context, _arguments: {"invalid": float("nan")},
    )
    non_json_catalog = MediatedBackendToolCatalog((non_json,))
    registry = default_mediated_tool_registry(backend_tool_catalog=non_json_catalog)
    with pytest.raises(ValueError, match="Out of range float values"):
        registry.resolve("web.observe", "1.0.0").handler(
            _context(), {"value": "x"}
        )
