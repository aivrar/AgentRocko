"""Giving disk space back to Windows (disk_shrink): the guardian's report read tolerantly, the figures, the request
lines, the storage actions and the offer after a delete. The guardian here is a stand-in folder: nothing in Windows is
touched, and no disk is measured (the measure is a stand-in too)."""
import itertools
import json
import time
from pathlib import Path

import pytest

from agent_rocko import disk_shrink
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    load_application_service_catalog,
)
from agent_rocko.storage_application_services import StorageService, build_storage_application_service_binding

GIB = 1024 ** 3
OWNER = "first-party-ui:owner-" + "a" * 32
NEW = {"schema_version": 2, "automatic": "off", "bytes_per_second": GIB, "pending_once": None,
       "disks": [{"disk": "app", "file_bytes": 100 * GIB, "baseline": 2 * GIB, "outcome": "shrunk", "reason": None,
                  "text": "Gave back 3.0 GB.", "size_before": 103 * GIB, "size_after": 100 * GIB, "seconds": 61,
                  "at_ns": 1_700_000_000_000_000_000, "shrunk_once": True},
                 {"disk": "models", "file_bytes": 410 * GIB, "baseline": GIB, "outcome": None, "reason": None,
                  "text": None, "size_before": None, "size_after": None, "seconds": None, "at_ns": None,
                  "shrunk_once": False},
                 {"disk": "runtimes", "file_bytes": 20 * GIB, "baseline": GIB}],
       "in_progress": False, "safety_copy": "made", "written_at_ns": "1700000000000000001"}
# The older guardian: no file_bytes, baseline, bytes_per_second or pending_once.
OLD = {"schema_version": 1, "disks": [{"disk": "app", "outcome": "shrunk", "text": "Gave back 3.0 GB.",
                                       "size_before": 103 * GIB, "size_after": 100 * GIB, "seconds": 61}],
       "written_at_ns": 1_700_000_000_000_000_000}
USED = {"app": 70 * GIB, "models": 388 * GIB, "runtimes": int(18.5 * GIB)}
MEASURED = []  # The disks each stand-in measure was asked for.


@pytest.fixture
def shared(tmp_path, monkeypatch):
    folder = tmp_path / "application-source"
    folder.mkdir()
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", str(folder))
    MEASURED.clear()

    def measure(_root, disks):
        MEASURED.append(tuple(disks))
        return {disk: USED[disk] for disk in disks}
    monkeypatch.setattr(disk_shrink, "measure_used", measure)
    return folder


def _report(folder, value):
    (folder / disk_shrink.STATUS).write_text(json.dumps(value) if isinstance(value, dict) else value, encoding="utf-8")


def _rows(value):
    return {row["disk"]: row for row in value["disks"]}


# --- what the guardian reported ----------------------------------------------------------------------------------------

def test_without_the_guardians_folder_nothing_is_offered(monkeypatch):
    monkeypatch.delenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", raising=False)
    value = disk_shrink.status()
    assert value["available"] is False and "not available" in value["reason"] and value["facts"] == disk_shrink.FACTS
    with pytest.raises(ValueError, match="not available"):
        disk_shrink.request(disks=["app"])
    assert disk_shrink.delete_note("app") is None


@pytest.mark.parametrize("content", [None, "{not json", "[]", json.dumps({"disks": "app"})])
def test_a_missing_or_unreadable_report_reads_as_not_known_yet(shared, content):
    if content is not None:
        _report(shared, content)
    value = disk_shrink.status()
    assert value["available"] is True and value["takes_requests"] is False and value["disks"] == []
    assert "not known yet" in value["note"] and value["automatic"] is None and value["pending_once"] is None
    with pytest.raises(ValueError, match="not reported shrink figures yet"):
        disk_shrink.request(automatic="on")
    assert not (shared / disk_shrink.REQUEST).exists()


def test_the_older_guardians_report_still_shows_the_last_result_and_no_invented_figures(shared):
    _report(shared, OLD)
    value = disk_shrink.status()
    app = _rows(value)["app"]
    assert value["takes_requests"] is False and value["bytes_per_second"] is None
    assert app["file_bytes"] is None and app["can_come_back_bytes"] is None and app["minutes"] is None
    assert app["choosable"] is False and app["last_text"] == "Gave back 3.0 GB."
    assert app["words"] == ("How much can come back is not known yet. How long it takes is not known yet. "
                            "Last time: Gave back 3.0 GB.")
    assert value["written_at_ns"] == "1700000000000000000"
    assert disk_shrink.delete_note("app") is None
    with pytest.raises(ValueError, match="not reported shrink figures yet"):
        disk_shrink.request(disks=["app"])


def test_what_can_come_back_and_the_minutes(shared):
    _report(shared, NEW)
    value = disk_shrink.status(state_root="unused")
    rows = _rows(value)
    assert [row["disk"] for row in value["disks"]] == ["app", "runtimes", "models"]
    assert value["takes_requests"] is True and value["automatic"] == "off" and value["bytes_per_second"] == GIB
    # 100 GiB file - 70 GiB used - 2 GiB that never comes back, read at 1 GiB per second.
    assert rows["app"]["can_come_back_bytes"] == 28 * GIB and rows["app"]["minutes"] == 2
    assert rows["app"]["choosable"] is True and rows["app"]["shrunk_once"] is True
    assert rows["app"]["words"] == ("Disk file 107 GB. About 30 GB can come back. Expected time is about 2 minutes "
                                    "and it can take longer. Last time: Gave back 3.0 GB.")
    assert rows["models"]["can_come_back_bytes"] == 21 * GIB and rows["models"]["minutes"] == 7
    # Less than 1 GB: nothing to give back, and it cannot be chosen.
    assert rows["runtimes"]["can_come_back_bytes"] == GIB // 2 and rows["runtimes"]["choosable"] is False
    assert "Nothing to give back." in rows["runtimes"]["words"]
    assert rows["runtimes"]["name"] == "Runtime disk" and rows["app"]["name"] == "Main disk"
    assert value["safety_copy"] == "made" and value["in_progress"] is False
    # Never below zero.
    _report(shared, {**NEW, "disks": [{"disk": "app", "file_bytes": 60 * GIB, "baseline": 2 * GIB}]})
    assert _rows(disk_shrink.status())["app"]["can_come_back_bytes"] == 0


def test_displayed_sizes_round_decimal_gb_half_up():
    assert disk_shrink.gb_words(10_500_000_000) == "11 GB"
    assert disk_shrink.gb_words(1_050_000_000) == "1.1 GB"


def test_schema_three_uses_the_disks_own_speed_and_counts_the_copy(shared, monkeypatch):
    file_bytes = 84_660_000_000
    app = {**NEW["disks"][0], "file_bytes": file_bytes, "shrunk_once": False,
           "bytes_per_second": 31_000_000, "needs_safety_copy": True}
    models = {**NEW["disks"][1], "bytes_per_second": None, "needs_safety_copy": False}
    runtimes = {**NEW["disks"][2], "bytes_per_second": True, "needs_safety_copy": False}
    report = {**NEW, "schema_version": 3, "bytes_per_second": 25_000_000, "copy_bytes_per_second": 20_000_000,
              "disks": [app, models, runtimes]}
    monkeypatch.setitem(USED, "app", 60_000_000_000)
    _report(shared, report)
    rows = _rows(disk_shrink.status())
    assert rows["app"]["minutes"] == 117 and rows["app"]["needs_safety_copy"] is True
    assert "Disk file 85 GB. About 23 GB can come back." in rows["app"]["words"]
    estimate = "about 117 minutes, including a one-time safety copy of the main disk, and it can take longer"
    assert estimate in rows["app"]["words"]
    assert estimate in disk_shrink.delete_note("app")["words"]
    assert rows["models"]["minutes"] == 294  # No measured speed for this disk.
    assert rows["runtimes"]["minutes"] == 15  # A bool is not a speed.

    for invalid in (None, 0, "false"):
        _report(shared, {**report, "disks": [{**app, "needs_safety_copy": invalid}]})
        row = _rows(disk_shrink.status())["app"]
        assert row["minutes"] == 117 and row["needs_safety_copy"] is True

    _report(shared, {**report, "disks": [{**app, "needs_safety_copy": False}]})
    row = _rows(disk_shrink.status())["app"]
    assert row["minutes"] == 46 and row["needs_safety_copy"] is False
    assert "safety copy" not in row["words"]
    _report(shared, {**report, "copy_bytes_per_second": 0})
    assert _rows(disk_shrink.status())["app"]["minutes"] is None


def test_schema_two_adds_the_legacy_copy_speed_for_an_unshrunk_main_disk(shared):
    app = {**NEW["disks"][0], "file_bytes": 84_660_000_000, "shrunk_once": False}
    _report(shared, {**NEW, "bytes_per_second": 31_000_000, "disks": [app, NEW["disks"][1]]})
    rows = _rows(disk_shrink.status())
    assert rows["app"]["minutes"] == 124 and rows["app"]["needs_safety_copy"] is True
    assert rows["models"]["minutes"] == 237 and rows["models"]["needs_safety_copy"] is False


def test_a_disk_that_is_not_mounted_here_or_odd_fields_read_as_unknown(shared, monkeypatch):
    monkeypatch.setattr(disk_shrink, "measure_used", lambda _root, disks: {"app": USED["app"]})
    _report(shared, {**NEW, "bytes_per_second": "fast", "automatic": "maybe", "pending_once": {"disks": ["x"]},
                     "disks": [*NEW["disks"], {"disk": "elsewhere", "file_bytes": 1}, "text",
                               {"disk": "app", "file_bytes": 1}]})
    value = disk_shrink.status()
    rows = _rows(value)
    assert set(rows) == {"app", "runtimes", "models"} and rows["app"]["file_bytes"] == 100 * GIB  # the first app row
    assert rows["models"]["used_bytes"] is None and rows["models"]["can_come_back_bytes"] is None
    assert rows["models"]["choosable"] is False and rows["app"]["minutes"] is None
    assert value["automatic"] is None and value["pending_once"] is None


@pytest.mark.parametrize("bad", [10 ** 400, 1 << 63, -1, True, 61.0, 61.5])
def test_damaged_numbers_do_not_break_a_status_read_or_request(shared, bad):
    _report(shared, {**NEW, "bytes_per_second": bad, "written_at_ns": bad,
                     "disks": [{**NEW["disks"][0], "seconds": bad, "at_ns": bad}]})
    value = disk_shrink.status()
    app = _rows(value)["app"]
    assert value["bytes_per_second"] is None and value["written_at_ns"] is None
    assert app["minutes"] is None and app["seconds"] is None and app["at_ns"] is None
    assert disk_shrink.request(disks=["app"])["pending_once"]["disks"] == ["app"]


def test_the_mount_points_come_from_the_existing_storage_layout(tmp_path, monkeypatch):
    state = tmp_path / "state"
    (state / "models").mkdir(parents=True)
    volume = "0123456789abcdef0123456789abcdef"
    (state / "runtime-storage.json").write_text(json.dumps({"volume_id": volume}), encoding="utf-8")
    monkeypatch.setattr(disk_shrink, "RUNTIME_MOUNTS", tmp_path / "wsl")
    assert disk_shrink.mount_points(state) == {"app": disk_shrink.Path("/"), "runtimes": None, "models": None}
    mounted = {str(state / "models"), str(tmp_path / "wsl" / f"agent-rocko-runtimes-{volume}")}
    monkeypatch.setattr(disk_shrink.os.path, "ismount", lambda path: str(path) in mounted)
    points = disk_shrink.mount_points(state)
    assert points["models"] == state / "models"
    assert points["runtimes"] == tmp_path / "wsl" / f"agent-rocko-runtimes-{volume}"
    assert disk_shrink.mount_points(None)["models"] is None


# --- the request lines ---------------------------------------------------------------------------------------------

def _accepted():
    lines = ["automatic on\n", "automatic off\n", "once none\n"]
    for count in (1, 2, 3):
        for disks in itertools.permutations(disk_shrink.DISKS, count):
            lines += [f"once {','.join(disks)}\n", f"once {','.join(disks)} restart\n"]
    return lines


def test_every_line_the_guardian_takes_is_accepted():
    assert len(_accepted()) == 33
    assert all(disk_shrink.valid_line(line) for line in _accepted())


@pytest.mark.parametrize("line", [
    "", "once\n", "once app", "once app\n\n", "once app,app\n", "once app,models,app\n", "once app models\n",
    "once app, models\n", "once  app\n", "ONCE app\n", "once none restart\n", "once app restart now\n",
    "automatic maybe\n", "automatic on\r\n", "automatic\n", "once disk\n", " once app\n", "once app,\n", None, 7])
def test_every_other_line_is_refused(line):
    assert disk_shrink.valid_line(line) is False


def test_a_choice_becomes_exactly_one_line():
    assert disk_shrink.request_line(disks=["models", "app"]) == "once app,models\n"
    assert disk_shrink.request_line(disks=["runtimes"], restart=True) == "once runtimes restart\n"
    assert disk_shrink.request_line(cancel=True) == "once none\n"
    assert disk_shrink.request_line(automatic="off") == "automatic off\n"
    for wrong in ({}, {"disks": ["app"], "cancel": True}, {"disks": ["app"], "automatic": "on"}, {"disks": []},
                  {"disks": ["app", "app"]}, {"disks": ["c:"]}, {"disks": "app"}, {"cancel": True, "restart": True},
                  {"disks": ["app"], "restart": "yes"}, {"cancel": "yes"}, {"automatic": True},
                  {"automatic": "maybe"}, {"restart": True}):
        with pytest.raises(ValueError):
            disk_shrink.request_line(**wrong)


def test_a_request_is_left_whole_shown_pending_and_withdrawn(shared):
    _report(shared, NEW)
    value = disk_shrink.request(disks=["models", "app"], restart=True)
    assert (shared / disk_shrink.REQUEST).read_bytes() == b"once app,models restart\n"
    assert value["pending_once"] == {"disks": ["app", "models"], "restart": True, "taken": False}
    assert _rows(value)["models"]["pending"] is True and "requested for the next close" in _rows(value)["models"]["words"]
    assert [path.name for path in shared.iterdir() if path.name.endswith(".tmp")] == []
    # The same kind replaces it; the other kind waits until the guardian has taken it, so no wish is lost.
    with pytest.raises(ValueError, match="still waiting"):
        disk_shrink.request(automatic="on")
    assert (shared / disk_shrink.REQUEST).read_bytes() == b"once app,models restart\n"
    value = disk_shrink.request(cancel=True)
    assert (shared / disk_shrink.REQUEST).read_bytes() == b"once none\n" and value["pending_once"] is None
    (shared / disk_shrink.REQUEST).unlink()  # The guardian took it.
    value = disk_shrink.request(automatic="on")
    assert (shared / disk_shrink.REQUEST).read_bytes() == b"automatic on\n"
    assert value["automatic"] == "off" and value["automatic_requested"] == "on"  # Shown as asked, not as confirmed.


def test_another_kind_can_be_requested_if_the_guardian_takes_the_waiting_one(shared, monkeypatch):
    path = shared / disk_shrink.REQUEST
    path.write_bytes(b"automatic on\n")

    def guardian_takes_request(_delay):
        path.unlink()

    monkeypatch.setattr(disk_shrink.time, "sleep", guardian_takes_request)
    disk_shrink.write_request("once app\n")
    assert path.read_bytes() == b"once app\n"


@pytest.mark.parametrize("failed_read", [1, 2])
def test_an_unreadable_waiting_request_is_never_overwritten(shared, monkeypatch, failed_read):
    path = shared / disk_shrink.REQUEST
    path.write_bytes(b"automatic on\n")
    read_text = Path.read_text
    reads = 0

    def read_request(self, *args, **kwargs):
        nonlocal reads
        if self == path:
            reads += 1
            if reads == failed_read:
                raise PermissionError("request is unreadable")
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_request)
    monkeypatch.setattr(disk_shrink.time, "sleep", lambda _delay: None)
    with pytest.raises(ValueError, match="request file could not be read"):
        disk_shrink.write_request("once app\n")
    assert path.read_bytes() == b"automatic on\n"


def test_a_disk_with_nothing_to_give_back_or_not_reported_is_refused(shared):
    _report(shared, {**NEW, "disks": NEW["disks"][:1] + NEW["disks"][2:]})
    with pytest.raises(ValueError, match="nothing to give back"):
        disk_shrink.request(disks=["runtimes"])
    with pytest.raises(ValueError, match="reports no model disk"):
        disk_shrink.request(disks=["app", "models"])
    assert not (shared / disk_shrink.REQUEST).exists()


def test_a_request_the_guardian_took_is_shown_as_taken(shared):
    _report(shared, {**NEW, "pending_once": {"disks": ["models"], "restart": False}})
    value = disk_shrink.status()
    assert value["pending_once"] == {"disks": ["models"], "restart": False, "taken": True}
    assert _rows(value)["models"]["pending"] is True and _rows(value)["app"]["pending"] is False


# --- the offer after a delete --------------------------------------------------------------------------------------

def test_the_offer_comes_at_five_gb_and_reads_one_disk(shared, monkeypatch):
    disk = {"disk": "app", "file_bytes": 100 * GIB, "baseline": 0}
    _report(shared, {**NEW, "disks": [disk, NEW["disks"][1]]})
    monkeypatch.setitem(USED, "app", 100 * GIB - disk_shrink.OFFER_MIN_BYTES)
    note = disk_shrink.delete_note("app")
    assert note["can_come_back_bytes"] == disk_shrink.OFFER_MIN_BYTES and note["minutes"] == 2
    assert note["words"] == ("About 5.4 GB can now be given back to Windows from the main disk. Expected time is "
                             "about 2 minutes and it can take longer. Agent Rocko is closed meanwhile.")
    assert "do not start it unasked" in note["for_the_assistant"] and '"disks":["app"]' in note["for_the_assistant"]
    assert MEASURED[-1] == ("app",)  # one disk measured, nothing scanned
    monkeypatch.setitem(USED, "app", 95 * GIB + 1)
    assert disk_shrink.delete_note("app") is None
    monkeypatch.setitem(USED, "app", 10 * GIB)
    disk_shrink.request(disks=["app"])
    assert disk_shrink.delete_note("app") is None  # already requested


def test_the_offer_never_breaks_a_delete(shared, monkeypatch):
    _report(shared, NEW)

    def broken(_root, _disks):
        raise OSError("gone")
    monkeypatch.setattr(disk_shrink, "measure_used", broken)
    assert disk_shrink.delete_note("app") is None
    monkeypatch.setattr(disk_shrink, "status", lambda *a, **k: 1 / 0)
    assert disk_shrink.delete_note("app") is None


# --- the storage actions (page and Rocko) --------------------------------------------------------------------------

class _Engine:
    """Plans one item and frees 10 bytes; nothing on disk is touched."""

    def plan(self, root, categories, limits, **options):
        return {"basis": {"created_at_ns": time.time_ns(), "categories": list(categories), "limits": limits},
                "summary": {"test-leftovers": {"count": 1, "bytes": 10}}, "review_sha256": "c" * 64,
                "total_count": 1, "total_bytes": 10, "truncated": False, "rows": [], "not_cleanable": {},
                "settings_unreadable": False}

    def apply(self, root, value, review, **options):
        options["totals"]["test-leftovers"] = {"deleted": 1, "freed_bytes": 10, "kept": {}, "failed": {},
                                               "not_done": 0}
        return {"categories": dict(options["totals"]), "review_sha256": review, "freed_bytes": 10,
                "freed_since_shrink": {"readable": True, "freed_bytes": 10}, "counter_problem": None, "seconds": 0}


def _registry(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    service = StorageService(root, None, None, engine=_Engine())
    definitions = tuple(item for item in load_application_service_catalog()
                        if item.capability_id in ("storage.manage", "capabilities.discover"))
    return build_application_service_registry((build_storage_application_service_binding(service),),
                                              definitions=definitions)


def _page():
    return ApplicationServiceContext("req-page", ApplicationPrincipal(OWNER, "http", ("storage:manage",), True, False))


def _model(*, grant=False):
    return ApplicationServiceContext(
        "tool/inv-1", ApplicationPrincipal.internal("capsule/rocko", ("storage:manage",)), operation_id="op-1",
        mediated_workload_id="wl-1", mediated_lease_id="lease-1", mediated_fencing_token=1, mediated_tool_call=True,
        task_grant={"stream_id": "s-1", "event_id": "e-1", "event_hash": "b" * 64} if grant else None)


def test_shrink_status_reads_anywhere_and_a_request_comes_from_the_page_or_the_card(shared, tmp_path):
    _report(shared, NEW)
    registry = _registry(tmp_path)
    remote = ApplicationServiceContext("req-remote", ApplicationPrincipal("client-1", "http", ("storage:manage",),
                                                                          True, True))
    cli = ApplicationServiceContext("req-cli", ApplicationPrincipal("operator", "cli", ("storage:manage",), True,
                                                                    False))
    for context in (_page(), remote, cli, _model(), _model(grant=True)):
        read = registry.invoke("storage.manage", context, {"action": "shrink_status"})
        assert read.ok and _rows(read.result)["app"]["can_come_back_bytes"] == 28 * GIB, read.error_message
    for context in (remote, cli, _model(grant=True)):
        refused = registry.invoke("storage.manage", context, {"action": "shrink", "disks": ["app"]})
        assert refused.error_code == "storage.shrink_not_allowed" and refused.status == 403
    assert not (shared / disk_shrink.REQUEST).exists()
    asked = registry.invoke("storage.manage", _page(), {"action": "shrink", "disks": ["app"], "restart": True})
    assert asked.ok and list(asked.result["pending_once"]["disks"]) == ["app"], asked.error_message
    assert (shared / disk_shrink.REQUEST).read_bytes() == b"once app restart\n"
    by_card = registry.invoke("storage.manage", _model(), {"action": "shrink", "cancel": True})
    assert by_card.ok and (shared / disk_shrink.REQUEST).read_bytes() == b"once none\n"
    for wrong in ({"action": "shrink"}, {"action": "shrink", "disks": ["c:"]}, {"action": "shrink", "path": "/"},
                  {"action": "shrink_status", "disks": ["app"]}):
        assert registry.invoke("storage.manage", _page(), wrong).error_code == "storage.invalid_request"


def test_a_cleanup_that_frees_space_carries_the_offer_only_when_worth_it(shared, tmp_path, monkeypatch):
    registry = _registry(tmp_path)

    def clean():
        plan = registry.invoke("storage.manage", _page(), {"action": "plan", "categories": ["test-leftovers"],
                                                           "limits": {"older_than_days": 0}, "wait_seconds": 30})
        plan = plan.result["result"]
        done = registry.invoke("storage.manage", _page(), {"action": "apply", "plan_id": plan["plan_id"],
                                                           "review_sha256": plan["review_sha256"], "wait_seconds": 30})
        assert done.ok and done.result["running"] is False, done.error_message
        return done.result["result"]
    assert "give_back" not in clean()  # no guardian report yet
    _report(shared, NEW)
    note = clean()["give_back"]
    assert note["disk"] == "app" and note["can_come_back_bytes"] == 28 * GIB
    assert note["words"].startswith("About 30 GB can now be given back to Windows from the main disk.")
    monkeypatch.setitem(USED, "app", 97 * GIB)
    assert "give_back" not in clean()  # 1 GB: not worth an offer


def test_the_tools_offer_the_shrink_and_keep_it_behind_the_card():
    from agent_rocko.mediated_application_services import STORAGE_SHRINK_DISCOVERY, _all_tool_projections
    from agent_rocko.task_execution_authorization import _lifting_switch
    (definition,) = (item for item in load_application_service_catalog() if item.capability_id == "storage.manage")
    def projections(version):
        return {tool.tool_id: (tool, actions) for tool, actions, _d in
                _all_tool_projections(definition, discovery_version=version)}

    old = projections(STORAGE_SHRINK_DISCOVERY - 1)
    tools = projections(STORAGE_SHRINK_DISCOVERY)
    read, read_actions = tools["application.storage.manage"]
    effect, effect_actions = tools["application.storage.manage.effects"]
    assert old["application.storage.manage"][1] == {"inventory", "plan", "status"}
    assert old["application.storage.manage.effects"][1] == {"apply"}
    for tool, _actions in old.values():
        assert "AR cannot do that today" in tool.description
        assert "shrink_status" not in tool.description and "give_back" not in tool.description
    assert "give_back" in effect.description and "shrink_status" in effect.description
    assert "shrink_status" in read_actions and "shrink" in effect_actions and effect.approval_required is True
    assert "give_back" in read.description and "shrink_status" in read.description
    assert _lifting_switch("application.storage.manage.effects", {"action": "shrink"}) is None
    for words in ("never ask for one unasked", "application.storage.manage.effects", "restart true",
                  "\"automatic\":\"on\"", "does not close Agent Rocko"):
        assert words in disk_shrink.FOR_THE_ASSISTANT
    for words in ("reads the whole disk file", "how much space comes back", "from minutes to hours",
                  "cannot be started until it ends",
                  "cannot be stopped halfway", "unplug the drive", "shut down Windows", "safety copy"):
        assert words in disk_shrink.FACTS


def test_the_media_pages_bulk_delete_carries_the_offer(shared, tmp_path):
    from agent_rocko.product_application_services import build_core_product_application_services
    from agent_rocko.product_artifacts import ProductArtifactStore

    from .test_product_application_services import _context
    store = ProductArtifactStore(tmp_path / "artifacts")
    registry = build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store)

    def delete_one():
        image = store.put_bytes(f"image {time.time_ns()}".encode(), media_type="image/png", producer="test")
        answer = registry.invoke("artifacts.manage", _context("archive-test", "artifacts:manage"),
                                 {"action": "retention_apply", "artifact_ids": [image.artifact_id]})
        assert answer.ok and answer.result["deleted_count"] == 1, answer.error_message
        return answer.result
    assert "give_back" not in delete_one()  # no guardian report yet
    _report(shared, NEW)
    assert delete_one()["give_back"]["can_come_back_bytes"] == 28 * GIB
