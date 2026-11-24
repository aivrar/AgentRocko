"""Known incomplete shutdowns remain failures with useful, bounded public feedback."""
import time

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.distro_containment import DistroProcessContainment, DistroShutdownCoordinator
from agent_rocko.product_application_services import build_core_product_application_services


def context(scopes=("system:shutdown",)):
    return ApplicationServiceContext(
        "shutdown-feedback-test",
        ApplicationPrincipal("operator", "http", scopes, True, True),
    )


def test_incomplete_shutdown_reports_conflict_and_preserves_failed_receipt(tmp_path):
    class Participant:
        participant_id = "activity-orchestration-workflows"
        calls = 0

        def stop(self):
            self.calls += 1
            raise RuntimeError("cleanup unconfirmed token=must-not-expose")

    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3", distro_instance_id="shutdown-feedback"
    )
    participant = Participant()
    coordinator = DistroShutdownCoordinator(containment, (participant,))
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        shutdown_provider=lambda: coordinator.shutdown(
            "shutdown-feedback", started_at_ns=time.time_ns()
        ).as_dict(),
    )
    denied = registry.invoke(
        "system.shutdown", context(("system:read",)),
        {"confirmation": "shutdown-agent-rocko"},
    )
    assert not denied.ok and participant.calls == 0
    unconfirmed = registry.invoke("system.shutdown", context(), {})
    assert not unconfirmed.ok and participant.calls == 0
    result = registry.invoke(
        "system.shutdown", context(), {"confirmation": "shutdown-agent-rocko"}
    )
    assert not result.ok and result.status == 409
    assert result.error_code == "system.shutdown.incomplete"
    message = result.as_dict()["error"]["message"]
    assert "could not confirm a clean shutdown" in message
    assert "before retrying" in message and "must-not-expose" not in message
    receipt = coordinator.load_shutdown_receipt("shutdown-feedback")
    assert receipt is not None and not receipt.clean
    assert participant.calls == 1
    assert not containment.active()


@pytest.mark.parametrize("failure", [RuntimeError, ValueError, TypeError])
def test_unexpected_shutdown_errors_remain_internal_and_redacted(failure):
    calls = []

    def shutdown():
        calls.append(True)
        raise failure("token=must-not-expose")

    registry = build_core_product_application_services(
        lambda: {"status": "ready"}, shutdown_provider=shutdown
    )
    result = registry.invoke(
        "system.shutdown", context(), {"confirmation": "shutdown-agent-rocko"}
    )
    assert not result.ok and result.status == 500
    assert result.error_code == "capability.internal_error"
    assert "must-not-expose" not in result.as_dict()["error"]["message"]
    assert calls == [True]
