"""Unreadable project removal preserves data and survives an interrupted receipt."""

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.vme_application_services import VmeApplicationAuthority
from agent_rocko.vme_project_store import empty_vme_project

from .test_vme_application_services import _runtime


def _broken(projects):
    projects.save_named(empty_vme_project(), name="Damaged", expected_revision=0)
    path = projects._named_path("Damaged")
    path.write_bytes(b"broken project")
    row = next(r for r in projects.list_projects()["projects"] if r["name"] == "Damaged")
    assert row["state"] == "unavailable"
    return path, {"action": "quarantine", "project": {"kind": "named", "name": "Damaged"},
                  "command_id": "quarantine-one", "idempotency_key": "quarantine-one",
                  "confirm": True, "expected_change_token": row["change_token"]}


@pytest.mark.parametrize("case", ["unconfirmed", "changed", "readable", "backup"])
def test_quarantine_refuses_unconfirmed_stale_or_recoverable_project(tmp_path, case):
    projects, _, _, bindings, context = _runtime(tmp_path)
    path, request = _broken(projects)
    if case == "unconfirmed":
        request["confirm"] = False
    elif case == "changed":
        path.write_bytes(b"different broken project")
    else:
        projects.save_named(empty_vme_project(), name="Valid", expected_revision=0)
        valid = projects._named_path("Valid").read_bytes()
        if case == "readable":
            path.write_bytes(valid)
        else:
            from agent_rocko.vme_project_store import _backup_path
            _backup_path(path, 1).write_bytes(valid)
    with pytest.raises(ApplicationServiceError):
        bindings["vme.projects"].handler(context, request)
    assert path.exists()


def test_quarantine_retry_preserves_files_and_new_namesake_after_receipt_failure(tmp_path, monkeypatch):
    projects, artifacts, authority, _, _ = _runtime(tmp_path)
    path, request = _broken(projects)
    (path.parent / "unknown.sidecar").write_bytes(b"preserve me too")
    complete = authority._complete
    monkeypatch.setattr(authority, "_complete", lambda *a, **k: (_ for _ in ()).throw(OSError("receipt failed")))
    with pytest.raises(OSError, match="receipt failed"):
        authority.quarantine_unreadable(owner_id="vme-owner", payload=request)
    assert not path.exists()
    projects.save_named(empty_vme_project(), name="Damaged", expected_revision=0)
    new_project = path.read_bytes()
    restarted = VmeApplicationAuthority(projects, artifacts, tmp_path / "state/jobs/vme-application.sqlite3")
    result = restarted.quarantine_unreadable(owner_id="vme-owner", payload=request)
    assert result["quarantined"] and result["preserved"]
    retained = projects.root / "quarantined-projects" / result["quarantine_id"]
    assert (retained / "project.json").read_bytes() == b"broken project"
    assert (retained / "unknown.sidecar").read_bytes() == b"preserve me too"
    assert path.read_bytes() == new_project
    assert restarted.quarantine_unreadable(owner_id="vme-owner", payload=request) == result
    with pytest.raises(ApplicationServiceError, match="different input"):
        restarted.quarantine_unreadable(owner_id="other-owner", payload=request)
    monkeypatch.setattr(authority, "_complete", complete)


def test_quarantine_reservation_failure_cannot_move_project(tmp_path, monkeypatch):
    projects, _, authority, _, _ = _runtime(tmp_path)
    path, request = _broken(projects)
    monkeypatch.setattr(authority, "_reserve", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        authority.quarantine_unreadable(owner_id="vme-owner", payload=request)
    assert path.read_bytes() == b"broken project"
