from __future__ import annotations

from agent_rocko.application_readiness import project_application_readiness
from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
)


def _definition(capability_id: str) -> ApplicationServiceDefinition:
    return ApplicationServiceDefinition(capability_id, f"{capability_id} test")


def _status(
    capability_id: str,
    availability: str,
    lifecycle_state: str,
    accepts_requests: bool,
) -> ApplicationCapabilityStatus:
    return ApplicationCapabilityStatus(
        capability_id,
        availability,
        lifecycle_state,
        "qualified_with_limits",
        accepts_requests,
    )


def test_readiness_separates_live_listener_from_partial_optional_capabilities():
    health_handler_calls = []
    registry = ApplicationServiceRegistry()
    for capability_id in (
        "system.health",
        "core.read",
        "optional.limited",
        "optional.disabled",
    ):
        registry.declare(_definition(capability_id))
    registry.bind(
        "system.health",
        lambda _context, _payload: health_handler_calls.append(True) or {},
        lambda: _status("system.health", "available", "ready", True),
    )
    registry.bind(
        "core.read",
        lambda _context, _payload: {},
        lambda: _status("core.read", "available", "ready", True),
    )
    registry.bind(
        "optional.limited",
        lambda _context, _payload: {},
        lambda: _status("optional.limited", "degraded", "degraded", True),
    )
    registry.freeze()

    result = project_application_readiness(
        registry,
        listener_ready=True,
        service_id="agent_rocko",
        build_id="build-one",
        instance_id="instance-one",
        subsystems={"optional-models": "not_installed"},
    )

    assert result["status"] == "ready"
    assert result["core_listener"] == {
        "state": "ready",
        "accepts_requests": True,
    }
    assert result["capability_completeness"] == {
        "state": "partial",
        "complete": False,
        "total_count": 4,
        "available_count": 2,
        "degraded_count": 1,
        "unavailable_count": 1,
        "request_accepting_count": 3,
        "non_request_accepting_count": 1,
        "degraded_request_accepting_count": 1,
        "degraded_non_request_accepting_count": 0,
        "not_installed_count": 1,
    }
    assert result["subsystems"] == {"optional-models": "not_installed"}
    assert health_handler_calls == []


def test_readiness_counts_degraded_non_accepting_and_listener_failure_exactly():
    registry = ApplicationServiceRegistry()
    registry.declare(_definition("system.health"))
    registry.declare(_definition("blocked.control"))
    registry.bind(
        "system.health",
        lambda _context, _payload: {},
        lambda: _status("system.health", "available", "ready", True),
    )
    registry.bind(
        "blocked.control",
        lambda _context, _payload: {},
        lambda: _status("blocked.control", "degraded", "blocked", False),
    )
    registry.freeze()

    result = project_application_readiness(
        registry,
        listener_ready=False,
        service_id="agent_rocko",
    )

    assert result["status"] == "not_ready"
    assert result["core_listener"]["accepts_requests"] is False
    counts = result["capability_completeness"]
    assert counts["available_count"] == 1
    assert counts["degraded_count"] == 1
    assert counts["unavailable_count"] == 0
    assert counts["request_accepting_count"] == 1
    assert counts["non_request_accepting_count"] == 1
    assert counts["degraded_non_request_accepting_count"] == 1


def test_readiness_rejects_mutable_registry_instead_of_racing_composition():
    registry = ApplicationServiceRegistry()
    registry.declare(_definition("system.health"))

    try:
        project_application_readiness(
            registry,
            listener_ready=True,
            service_id="agent_rocko",
        )
    except RuntimeError as error:
        assert "frozen" in str(error)
    else:
        raise AssertionError("mutable registry was accepted")
