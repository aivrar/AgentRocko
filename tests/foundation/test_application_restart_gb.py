"""P2 (baby step 7, build GB): AR asks the Windows guardian for a plain restart only when idle, behind the
maintenance boundary, and withdraws the request and reopens admission when the guardian does not take it."""
from __future__ import annotations

import threading
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import application_restart
from agent_rocko.application_restart import ApplicationRestart
from agent_rocko.application_services import ApplicationServiceRegistry
from agent_rocko.operation_debug_log import OperationDebugLog

INSTANCE = "launch-1794730825330547700-4242"
IDLE = dict(active_count=0, active_process_count=0, active_activity_count=0, cleanup_required_count=0)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def owner(tmp_path):
    host = tmp_path / "application-source"
    host.mkdir()
    registry = ApplicationServiceRegistry()
    state = dict(resources=dict(IDLE), workflow=dict(active_count=0, pending_count=0, cleanup_workflows=[]))
    fabric = SimpleNamespace(_application_services=registry, _active_chat_cancellations={},
                             _active_chat_lock=threading.Lock(),
                             resource_broker=SimpleNamespace(snapshot=lambda: dict(state["resources"])),
                             operation_log=OperationDebugLog(tmp_path / "logs"))
    workflow = SimpleNamespace(controller=SimpleNamespace(fabric=fabric), snapshot=lambda: dict(state["workflow"]))
    clock = Clock()
    environ = {"AGENT_ROCKO_SOURCE_UPDATE_ROOT": str(host), "AR_DISTRO_INSTANCE_ID": INSTANCE}
    restart = ApplicationRestart(workflow, environ=environ, clock=clock)
    return SimpleNamespace(restart=restart, host=host, registry=registry, state=state, clock=clock,
                           fabric=fabric, logs=tmp_path / "logs", environ=environ)


def _outcomes(logs: Path) -> list[str]:
    return [json.loads(line)["outcome"] for line in (logs / "operations.jsonl").read_text(encoding="utf-8").splitlines()
            if json.loads(line)["event_type"] == "application.restart.request"]


def _closed(registry) -> bool:
    return bool(getattr(registry, "_application_maintenance", False))


def test_an_idle_ar_writes_one_request_for_this_launch_and_closes_admission(owner):
    assert owner.restart.scan_page() is False, "no wish, nothing to do"
    assert owner.restart.request(check=True)["state"] == "waiting-for-idle"
    assert owner.restart.scan_page() is True
    assert (owner.host / "restart.request").read_bytes() == f"restart-check {INSTANCE}\n".encode("ascii")
    assert sorted(path.name for path in owner.host.iterdir()) == ["restart.request"]
    assert _closed(owner.registry)
    assert owner.restart.status()["state"] == "requested"
    assert owner.restart.scan_page() is False, "written once"
    assert _outcomes(owner.logs) == ["wanted", "written"]
    rows = [json.loads(line) for line in (owner.logs / "operations.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["correlation"] for row in rows] == [{"distro_instance_id": INSTANCE}] * 2, "followed by launch ID"


@pytest.mark.parametrize("busy", ["chat", "active", "pending", "cleanup", *IDLE])
def test_a_busy_ar_writes_nothing_and_keeps_its_wish(owner, busy):
    if busy == "chat":
        owner.fabric._active_chat_cancellations["turn"] = object()
    elif busy == "active":
        owner.state["workflow"]["active_count"] = 1
    elif busy == "pending":
        owner.state["workflow"]["pending_count"] = 1
    elif busy == "cleanup":
        owner.state["workflow"]["cleanup_workflows"] = ["workflow-1"]
    else:
        owner.state["resources"][busy] = 1
    owner.restart.request()
    assert owner.restart.scan_page() is False
    assert not (owner.host / "restart.request").exists() and not _closed(owner.registry)
    assert owner.restart.status()["state"] == "waiting-for-idle"


def test_admission_that_cannot_close_or_work_found_after_closing_writes_nothing(owner):
    owner.restart.request()
    owner.registry._active_invocations = 1  # A call in flight: the boundary cannot close.
    assert owner.restart.scan_page() is False and not _closed(owner.registry)
    owner.registry._active_invocations = 0
    real = owner.registry.begin_application_maintenance

    def begin_then_busy():
        closed = real()
        owner.state["resources"]["active_process_count"] = 1  # Work that finished its call just now.
        return closed

    owner.registry.begin_application_maintenance = begin_then_busy
    assert owner.restart.scan_page() is False
    assert not (owner.host / "restart.request").exists()
    assert not _closed(owner.registry), "the recheck released the boundary it closed"


@pytest.mark.parametrize("held_by", ["maintenance", "pending.guard", "active.guard"])
def test_a_checked_update_in_progress_is_never_taken_or_ended(owner, held_by):
    if held_by == "maintenance":
        assert owner.registry.begin_application_maintenance()
    else:
        (owner.host / held_by).write_bytes(b"x")
    owner.restart.request()
    assert owner.restart.scan_page() is False
    assert not (owner.host / "restart.request").exists()
    assert _closed(owner.registry) == (held_by == "maintenance"), "the update's boundary stays as it was"


def test_a_request_the_guardian_takes_keeps_admission_closed_until_ar_stops(owner):
    owner.restart.request()
    assert owner.restart.scan_page() is True
    (owner.host / "restart.request").rename(owner.host / "restart.taken")  # The guardian takes it.
    (owner.host / "restart.taken").unlink()
    owner.clock.now += application_restart.HONOUR_SECONDS + 5
    owner.restart.scan_page()
    owner.restart.scan_page()
    assert _closed(owner.registry) and owner.restart.status()["state"] == "taken"
    # Taken, yet AR still runs long after: stop waiting and reopen admission.
    owner.clock.now += application_restart.TAKEN_SECONDS
    owner.restart.scan_page()
    assert not _closed(owner.registry) and owner.restart.status()["state"] == "idle"
    assert _outcomes(owner.logs) == ["wanted", "written", "taken", "not-stopped"]


def test_a_request_not_taken_in_time_is_withdrawn_and_admission_reopens(owner):
    owner.restart.request()
    assert owner.restart.scan_page() is True
    owner.clock.now += application_restart.HONOUR_SECONDS - 1
    owner.restart.scan_page()
    assert (owner.host / "restart.request").exists() and _closed(owner.registry)
    owner.clock.now += 2
    owner.restart.scan_page()
    assert list(owner.host.iterdir()) == [] and not _closed(owner.registry)
    assert owner.restart.status() == {"state": "idle", "last": "withdrawn", "waiting_for": None,
                                      "workload_kind": None}  # restartsay1: the holder fields, empty when idle.
    assert _outcomes(owner.logs) == ["wanted", "written", "withdrawn"]


def test_a_withdrawal_racing_the_guardian_counts_as_taken(owner, monkeypatch):
    owner.restart.request()
    assert owner.restart.scan_page() is True
    owner.clock.now += application_restart.HONOUR_SECONDS + 1
    real = application_restart.os.replace

    def guardian_first(source, target):
        Path(source).unlink()  # The guardian's rename won the moment.
        return real(source, target)

    monkeypatch.setattr(application_restart.os, "replace", guardian_first)
    owner.restart.scan_page()
    assert _closed(owner.registry) and owner.restart.status()["state"] == "taken"


def test_no_folder_no_launch_a_failed_write_or_a_long_wait_drops_the_wish_with_one_row(owner, monkeypatch):
    for changes in ({"AGENT_ROCKO_SOURCE_UPDATE_ROOT": ""}, {"AR_DISTRO_INSTANCE_ID": "../x"}):
        owner.restart._environ = {**owner.environ, **changes}
        owner.restart.request()
        assert owner.restart.scan_page() is False and owner.restart.status()["state"] == "idle"
    owner.restart._environ = owner.environ
    owner.state["workflow"]["active_count"] = 1
    owner.restart.request()
    owner.clock.now += application_restart.WANT_SECONDS + 1
    assert owner.restart.scan_page() is False and owner.restart.status()["state"] == "idle"
    owner.state["workflow"]["active_count"] = 0

    def refuse(*_args):
        raise PermissionError("drive went away")

    monkeypatch.setattr(application_restart.os, "replace", refuse)
    owner.restart.request()
    assert owner.restart.scan_page() is False
    assert list(owner.host.iterdir()) == [] and not _closed(owner.registry)
    # restartsay1: the wish that waited on the workflow names it once ("waiting") before it expires.
    assert _outcomes(owner.logs) == ["wanted", "unavailable", "wanted", "unavailable", "wanted", "waiting", "expired",
                                     "wanted", "failed"]



def test_an_error_after_admission_closes_reopens_it_with_one_row(owner):
    owner.restart.request()
    real = owner.registry.begin_application_maintenance

    def begin_then_broken():
        closed = real()
        owner.fabric.resource_broker = None  # The recheck itself fails.
        return closed

    owner.registry.begin_application_maintenance = begin_then_broken
    assert owner.restart.scan_page() is False
    assert not _closed(owner.registry) and list(owner.host.iterdir()) == []
    assert _outcomes(owner.logs) == ["wanted", "failed"]


def test_a_withdrawal_that_keeps_failing_ends_after_the_taken_wait_with_one_row_each(owner, monkeypatch):
    owner.restart.request()
    assert owner.restart.scan_page() is True
    real = application_restart.os.replace

    def locked(source, target):
        if str(target).endswith(".withdrawn"):
            raise PermissionError("held open")
        return real(source, target)

    monkeypatch.setattr(application_restart.os, "replace", locked)
    owner.clock.now += application_restart.HONOUR_SECONDS + 1
    for _ in range(3):
        owner.restart.scan_page()
    assert _closed(owner.registry) and owner.restart.status()["state"] == "requested"
    owner.clock.now += application_restart.TAKEN_SECONDS
    owner.restart.scan_page()
    assert not _closed(owner.registry) and owner.restart.status()["state"] == "idle"
    assert _outcomes(owner.logs) == ["wanted", "written", "withdraw-failed", "withdraw-abandoned"]


def test_a_check_asked_while_a_request_is_written_is_kept_and_check_wins(owner, monkeypatch):
    owner.restart.request()
    real_begin = owner.registry.begin_application_maintenance

    def begin_while_asked():
        owner.restart.request(check=True)  # Asked between the copy and the write.
        return real_begin()

    owner.registry.begin_application_maintenance = begin_while_asked
    assert owner.restart.scan_page() is True
    assert (owner.host / "restart.request").read_bytes() == f"restart-check {INSTANCE}\n".encode("ascii")
    assert owner.restart.status()["state"] == "requested"
    owner.restart.request()  # Asked once written: not recorded, no row.
    assert _outcomes(owner.logs) == ["wanted", "wanted", "written"]


def test_a_check_asked_during_the_write_waits_for_the_next_request(owner, monkeypatch):
    owner.restart.request()
    real = application_restart.os.replace

    def asked_during_write(source, target):
        if str(target).endswith(application_restart.FILE_NAME):
            owner.restart.request(check=True)
        return real(source, target)

    monkeypatch.setattr(application_restart.os, "replace", asked_during_write)
    assert owner.restart.scan_page() is True
    assert (owner.host / "restart.request").read_bytes() == f"restart {INSTANCE}\n".encode("ascii")
    monkeypatch.setattr(application_restart.os, "replace", real)
    owner.clock.now += application_restart.HONOUR_SECONDS + 1
    owner.restart.scan_page()  # Not taken: withdrawn; the kept check is still wanted.
    assert owner.restart.status()["state"] == "waiting-for-idle"
    assert owner.restart.scan_page() is True
    assert (owner.host / "restart.request").read_bytes() == f"restart-check {INSTANCE}\n".encode("ascii")


def test_the_api_action_restart_asks_once_with_its_check_and_refuses_other_fields(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, \
        build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from .test_orchestrator_fabric import _fabric
    fabric = _fabric(tmp_path)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    assert type(fabric.application_restart).__name__ == "ApplicationRestart", "the services build wires the owner"
    asked = []  # A stand-in owner, set after the build that wires the real one.
    fabric.application_restart = SimpleNamespace(
        request=lambda check=False, asked_by=None: asked.append(check) or {"state": "waiting-for-idle", "last": "wanted"})
    context = ApplicationServiceContext("restart", ApplicationPrincipal.internal("user", ("self-build:manage",)))
    for payload, status in (({"action": "restart"}, 200), ({"action": "restart", "check": True}, 200),
                            ({"action": "restart", "check": "yes"}, 400),
                            ({"action": "restart", "candidate_id": "x"}, 400)):
        result = services.invoke("self_build.application_update", context, payload)
        assert result.status == status, (payload, result)
    assert asked == [False, True]
    assert result.status == 400 and "check" in (result.error_message or "")

