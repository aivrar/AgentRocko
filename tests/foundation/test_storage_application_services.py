"""storage-engine part 2: the storage.manage capability, its model tools and who may apply a plan.

The service runs over the real cleanup engine on a state root under the test's temp folder (test leftovers only; no
artifact store), so nothing touches a live root. On Windows the engine removes nothing on disk (removal_unsupported);
the flow and the refusals are the same."""
import json
import threading

import pytest

from agent_rocko import storage_cleanup as cleanup
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    load_application_service_catalog,
)
from agent_rocko.storage_application_services import (
    StorageService, build_storage_application_service_binding, build_storage_application_service_bindings,
    card_words, choice_words, plan_view,
)

OWNER = "first-party-ui:owner-" + "a" * 32


class _Engine:
    """The real engine with the mount table pointed at nothing (no live /proc reads)."""

    def __init__(self, root, gate=None):
        self.mountinfo, self.gate = root.parent / "no-mountinfo", gate

    def inventory(self, root, **options):
        return cleanup.inventory(root, mountinfo=self.mountinfo, **options)

    def folder_size(self, root, category, **options):
        return cleanup.folder_size(root, category, mountinfo=self.mountinfo, **options)

    def plan(self, root, categories, limits, **options):
        if self.gate is not None:
            self.gate.wait(10)
        return cleanup.plan(root, categories, limits, mountinfo=self.mountinfo, **options)

    def apply(self, root, value, review, **options):
        if getattr(self, "fail_after_first", False):
            options["totals"].update({"test-leftovers": {"deleted": 1, "freed_bytes": 10, "kept": {}, "failed": {},
                                                         "not_done": 0}})
            raise RuntimeError("the disk went away")
        return cleanup.apply(root, value, review, mountinfo=self.mountinfo, **options)

    read_keep_settings = staticmethod(cleanup.read_keep_settings)
    freed_since_shrink = staticmethod(cleanup.freed_since_shrink)


def _definitions():  # The registry binds capabilities.discover itself.
    return tuple(item for item in load_application_service_catalog()
                 if item.capability_id in ("storage.manage", "capabilities.discover"))


def _registry(service):
    definitions = _definitions()
    return build_application_service_registry((build_storage_application_service_binding(service),),
                                              definitions=definitions)


def _page():
    return ApplicationServiceContext("req-page", ApplicationPrincipal(OWNER, "http", ("storage:manage",), True, False))


def _remote():
    return ApplicationServiceContext("req-remote", ApplicationPrincipal("client-1", "http", ("storage:manage",), True,
                                                                        True))


def _cli():
    return ApplicationServiceContext("req-cli", ApplicationPrincipal("operator", "cli", ("storage:manage",), True,
                                                                     False))


def _model(*, grant=False):
    return ApplicationServiceContext(
        "tool/inv-1", ApplicationPrincipal.internal("capsule/rocko", ("storage:manage",)), operation_id="op-1",
        mediated_workload_id="wl-1", mediated_lease_id="lease-1", mediated_fencing_token=1, mediated_tool_call=True,
        task_grant={"stream_id": "s-1", "event_id": "e-1", "event_hash": "b" * 64} if grant else None)


def _setup(tmp_path, gate=None):
    root = tmp_path / "state"
    (root / "qa").mkdir(parents=True)
    (root / "qa" / "out.log").write_text("old test output")
    service = StorageService(root, None, None, engine=_Engine(root, gate))
    return root, service, _registry(service)


def _plan(registry, context=None, **payload):
    result = registry.invoke("storage.manage", context or _page(),
                             {"action": "plan", "categories": ["test-leftovers"], "limits": {"older_than_days": 0},
                              "wait_seconds": 30, **payload})
    assert result.ok, result.error_message
    return result.result["result"]


def test_reads_need_no_page_and_a_plan_shows_numbers_never_names(tmp_path):
    _root, _service, registry = _setup(tmp_path)
    for context in (_page(), _remote(), _cli(), _model(), _model(grant=True)):
        status = registry.invoke("storage.manage", context, {"action": "status"})
        assert status.ok and status.result["running"] is None
    inventory = registry.invoke("storage.manage", _remote(), {"action": "inventory", "wait_seconds": 30})
    assert inventory.ok and inventory.result["running"] is False
    rows = {row["id"]: row for row in inventory.result["result"]["categories"]}
    assert rows["test-leftovers"]["count"] == 1 and rows["cli-jobs"]["why_not_cleaned"]
    assert rows["cli-job-copies"]["about"] == cleanup.ABOUT["cli-job-copies"] and "about" not in rows["test-leftovers"]
    listed = {row["id"]: row for row in status.result["categories"]}
    assert listed["cli-job-copies"]["title"] == "Working copies of ended CLI jobs"
    assert "files the project ignores" in listed["cli-job-copies"]["about"]
    renders = listed["vme-render-temporaries"]
    assert renders["title"] == "Kept files of ended video renders" and renders["cleanable"] is True
    assert "can still be recovered keeps its file" in renders["about"]
    assert rows["vme-render-temporaries"]["about"] == renders["about"]
    # Rework item 3: the page starts what the person chooses unticked, by this flag.
    assert {row["id"] for row in status.result["categories"] if row["chosen_only"]} == {
        "media.imported", "cli-job-copies", "vme-render-temporaries"}
    plan = _plan(registry, _remote())
    assert plan["summary"]["test-leftovers"]["count"] == 1 and len(plan["review_sha256"]) == 64
    assert plan["plan_id"].startswith("storage-plan-") and plan["includes_imported"] is False
    from agent_rocko.contract_spine.json_value import thaw_json_value
    shown = json.dumps(thaw_json_value(plan))
    assert "items" not in plan and '"qa"' not in shown and "out.log" not in shown
    assert plan["card_words"].startswith("Remove 1 item (") and "uploaded" not in plan["card_words"]
    status = registry.invoke("storage.manage", _page(), {"action": "status", "plan_id": plan["plan_id"]})
    assert status.result["plan"]["review_sha256"] == plan["review_sha256"]


def test_apply_runs_only_from_the_page_or_the_cards_model_call(tmp_path):
    root, _service, registry = _setup(tmp_path)
    plan = _plan(registry)
    request = {"action": "apply", "plan_id": plan["plan_id"], "review_sha256": plan["review_sha256"],
               "wait_seconds": 30}
    for context in (_remote(), _cli(), _model(grant=True)):
        refused = registry.invoke("storage.manage", context, request)
        assert refused.error_code == "storage.apply_not_allowed" and refused.status == 403
    assert (root / "qa" / "out.log").exists()
    done = registry.invoke("storage.manage", _page(), request)
    assert done.ok and done.result["running"] is False, done.error_message
    total = done.result["result"]["categories"]["test-leftovers"]
    if cleanup.FD_REMOVAL:
        assert total["deleted"] == 1 and not (root / "qa").exists()
    else:
        assert total["kept"] == {"removal_unsupported": 1} and (root / "qa" / "out.log").exists()
    assert "freed_by_cleanups" in done.result["result"] and "results" not in done.result["result"]
    again = registry.invoke("storage.manage", _page(), request)
    assert again.error_code == "storage.plan_unknown"  # One plan runs once.
    by_model = _plan(registry)
    model = registry.invoke("storage.manage", _model(), {**request, "plan_id": by_model["plan_id"],
                                                         "review_sha256": by_model["review_sha256"]})
    assert model.ok, model.error_message


def test_wrong_hash_unknown_and_expired_plans_are_refused(tmp_path):
    _root, service, registry = _setup(tmp_path)
    plan = _plan(registry)

    def apply(**fields):
        return registry.invoke("storage.manage", _page(), {"action": "apply", "plan_id": plan["plan_id"],
                                                           "review_sha256": plan["review_sha256"], **fields})
    assert apply(review_sha256="0" * 64).error_code == "storage.plan_changed"
    assert apply(plan_id="storage-plan-" + "f" * 32).error_code == "storage.plan_unknown"
    assert apply(plan_id="not-a-plan").error_code == "storage.invalid_request"
    service._plans[plan["plan_id"]]["basis"]["created_at_ns"] -= cleanup.PLAN_MAX_AGE_NS + 1
    assert apply().error_code == "storage.plan_expired"
    missing = registry.invoke("storage.manage", _page(), {"action": "apply", "plan_id": plan["plan_id"]})
    assert missing.error_code == "storage.invalid_request"


def test_one_run_at_a_time_and_a_second_is_told_busy(tmp_path):
    gate = threading.Event()
    _root, _service, registry = _setup(tmp_path, gate)
    started = registry.invoke("storage.manage", _page(), {"action": "plan", "categories": ["test-leftovers"],
                                                          "limits": {"older_than_days": 0}})
    assert started.ok and started.result["running"] is True and "status" in started.result["note"]
    busy = registry.invoke("storage.manage", _page(), {"action": "inventory"})
    assert busy.error_code == "storage.busy" and busy.status == 409 and "plan" in busy.error_message
    status = registry.invoke("storage.manage", _page(), {"action": "status"}).result
    assert status["running"]["action"] == "plan"
    gate.set()
    for _ in range(200):
        status = registry.invoke("storage.manage", _page(), {"action": "status"}).result
        if status["running"] is None:
            break
        threading.Event().wait(0.05)
    assert status["last_plan"]["summary"]["test-leftovers"]["count"] == 1


def test_bad_requests_and_imported_media_rules(tmp_path):
    _root, _service, registry = _setup(tmp_path)

    def ask(payload):
        return registry.invoke("storage.manage", _page(), payload)
    assert ask({"action": "delete"}).error_code == "storage.action_unsupported"
    assert ask({"action": "status", "path": "/"}).error_code == "storage.invalid_request"
    assert ask({"action": "plan", "categories": ["media.imported"], "limits": None}).error_code == (
        "storage.invalid_request")
    assert ask({"action": "plan", "categories": ["nowhere"]}).error_code == "storage.invalid_request"
    assert ask({"action": "inventory", "wait_seconds": 99}).error_code == "storage.invalid_request"
    words = card_words({"media.imported": {"count": 2, "bytes": 3 * 1024 ** 2}}, 2, 3 * 1024 ** 2, True)
    assert words == ("Remove 2 items (3.0 MB): Your uploads and imports (removed only when you ask): 2 items, "
                     "3.0 MB. This includes your own uploaded files.")
    # Round 4 (A4): one item is one item, in the total and in each category.
    words = card_words({"test-leftovers": {"count": 1, "bytes": 8192}, "media.image": {"count": 0, "bytes": 0}}, 1,
                       8192, False)
    assert words == f"Remove 1 item (8.0 KB): {cleanup.TITLES['test-leftovers']}: 1 item, 8.0 KB."
    # The job-copies title is short; the card still says which copies go and that ignored files go with them.
    words = card_words({"cli-job-copies": {"count": 1, "bytes": 8192}}, 1, 8192, False)
    assert words == ("Remove 1 item (8.0 KB): Working copies of ended CLI jobs: 1 item, 8.0 KB (Only copies whose work "
                     "is in the project or a saved patch. Their patches and records stay; files the project ignores, "
                     "which no patch holds, go with the copy).")
    # The plan Rocko and the page read carries the note too, so the page's final confirm can say it.
    plan = plan_view("storage-plan-" + "a" * 32, {
        "basis": {"created_at_ns": 10 ** 18, "categories": ["cli-job-copies"], "limits": None},
        "summary": {"cli-job-copies": {"count": 1, "bytes": 8192}}, "review_sha256": "b" * 64, "total_count": 1,
        "total_bytes": 8192, "truncated": False, "rows": [], "not_cleanable": {}, "settings_unreadable": False})
    assert plan["summary"]["cli-job-copies"]["about"] == cleanup.ABOUT["cli-job-copies"]
    assert "ignores, which no patch holds, go with the copy" in plan["card_words"]
    # F10: the kept render files' card says which go and that the render's record stays.
    words = card_words({"vme-render-temporaries": {"count": 1, "bytes": 8192}}, 1, 8192, False)
    assert words.startswith("Remove 1 item (8.0 KB): Kept files of ended video renders: 1 item, 8.0 KB (Only "
                            "unfinished video files of renders that ended or whose Recover was refused")
    assert "The render's record stays" in words


def test_a_service_that_cannot_be_built_says_unavailable_and_why(tmp_path):
    (binding,), service = build_storage_application_service_bindings(
        tmp_path / "missing", artifact_store=object(), operation_directory=object(), hosted_media=None)
    assert service is None
    status = binding.status_provider()
    assert status.accepts_requests is False and "could not be prepared" in status.reason
    definitions = _definitions()
    registry = build_application_service_registry((binding,), definitions=definitions)
    answer = registry.invoke("storage.manage", _page(), {"action": "status"})
    assert answer.error_code == "capability.unavailable" and "could not be prepared" in answer.error_message


def test_model_tools_read_without_card_and_apply_always_behind_it():
    from agent_rocko.mediated_application_services import STORAGE_SHRINK_DISCOVERY, _all_tool_projections
    from agent_rocko.task_execution_authorization import _lifting_switch
    (definition,) = (item for item in load_application_service_catalog() if item.capability_id == "storage.manage")
    tools = {tool.tool_id: (tool, actions, default) for tool, actions, default in
             _all_tool_projections(definition, discovery_version=STORAGE_SHRINK_DISCOVERY)}
    read, read_actions, default = tools["application.storage.manage"]
    assert read.approval_required is False and read_actions == {"inventory", "plan", "status", "shrink_status"}
    assert default == "status"
    effect, effect_actions, _ = tools["application.storage.manage.effects"]
    assert effect.approval_required is True and effect_actions == {"apply", "shrink"}  # shrink: test_disk_shrink
    for words in ("plan_id", "review_sha256", "media.imported", "approval card every time", "storage.busy"):
        assert words in read.description
    # Full auto: no switch lifts the cleanup's card, not even "never asks"; another unlisted call still has one.
    assert _lifting_switch("application.storage.manage.effects", None) is None
    assert _lifting_switch("application.storage.manage.effects", {"action": "apply"}) is None
    assert _lifting_switch("application.media.hosted.effects", None) == "never_asks"


# --- rework 3 (finding 3): shutdown, the freed counter as items go, and the durable account -------------------------

def test_a_stop_during_a_cleanup_ends_it_between_items_and_leaves_its_account(tmp_path, monkeypatch):
    from agent_rocko.harness_retention_preview import LOOSE
    from agent_rocko.storage_application_services import LAST_RUN
    root, service, registry = _setup(tmp_path)
    (root / "output").mkdir()
    (root / "output" / "run.log").write_text("more old output")
    plan = _plan(registry)
    assert plan["summary"]["test-leftovers"]["count"] == 2
    real, seen = cleanup._apply_leftover, []

    def stop_arrives_during_the_first_item(*args, **kwargs):
        seen.append(1)
        service._stopping.set()  # What stop() sets; the item in hand still finishes.
        return real(*args, **kwargs)
    monkeypatch.setattr(cleanup, "_apply_leftover", stop_arrives_during_the_first_item)
    done = registry.invoke("storage.manage", _page(), {"action": "apply", "plan_id": plan["plan_id"],
                                                       "review_sha256": plan["review_sha256"], "wait_seconds": 30})
    assert done.ok and done.result["result"]["stopped"] is True
    total = done.result["result"]["categories"]["test-leftovers"]
    assert len(seen) == 1 and total["not_done"] == 1  # never started the second, never cut the first
    assert service.stop() == {"storage_cleanup_stopped": True}
    refused = registry.invoke("storage.manage", _page(), {"action": "inventory"})
    assert refused.error_code == "storage.stopping"
    assert LAST_RUN in LOOSE
    after_restart = StorageService(root, None, None, engine=_Engine(root))  # What status reads after a restart.
    record = after_restart.status()["last_run"]
    assert record["readable"] and record["state"] == "ended" and record["requested_by"] == "page"
    assert record["cut_short"] is True and record["cut_reason"] == "ar_stopping"
    assert record["categories"] == ["test-leftovers"] and record["by_category"]["test-leftovers"]["not_done"] == 1
    assert "qa" not in json.dumps(record) and "output" not in json.dumps(record)
    assert after_restart.status(plan["plan_id"])["plan"] is None  # single-use: the person makes a new plan


def test_a_cleanup_that_fails_or_was_killed_still_says_what_it_did(tmp_path):
    from agent_rocko.storage_application_services import LAST_RUN
    root, service, registry = _setup(tmp_path)
    plan = _plan(registry)
    service.engine.fail_after_first = True
    failed = registry.invoke("storage.manage", _model(), {"action": "apply", "plan_id": plan["plan_id"],
                                                          "review_sha256": plan["review_sha256"], "wait_seconds": 30})
    assert failed.ok and failed.result["error"]["code"] == "storage.failed"
    record = service.last_run()
    assert record["requested_by"] == "assistant" and record["cut_reason"] == "error:RuntimeError"
    assert record["freed_bytes"] == 10 and record["by_category"]["test-leftovers"]["deleted"] == 1
    # A run AR could not finish writing (killed mid-run) reads as cut short after the restart.
    (root / LAST_RUN).write_text(json.dumps({"schema_version": 1, "state": "running", "requested_by": "page",
                                             "plan_id": plan["plan_id"], "started_at_ms": 1,
                                             "categories": ["test-leftovers"]}))
    record = StorageService(root, None, None, engine=_Engine(root)).last_run()
    assert record["cut_short"] is True and record["cut_reason"] == "ar_stopped"



# --- round 4: the live check's points ---------------------------------------------------------------------------------

def _wait_for(check, seconds=10):
    for _ in range(int(seconds / 0.02)):
        if check():
            return True
        threading.Event().wait(0.02)
    return check()


def test_check_storage_answers_without_walking_the_measured_only_folders(tmp_path, monkeypatch):
    """A1: the check measures the cleanable categories only; the measured-only folders show their last measured size
    and time and are measured in a thread of their own, each in its budget, when old or asked."""
    from agent_rocko.harness_retention_preview import LOOSE
    from agent_rocko.storage_application_services import FOLDER_SIZES
    root, service, registry = _setup(tmp_path)
    (root / "self-build" / "c").mkdir(parents=True)
    (root / "self-build" / "c" / "f.txt").write_text("x" * 5000)
    gate, walked = threading.Event(), []
    real = cleanup.folder_size

    def held_folder_size(state_root, category, **options):
        walked.append((category, options["deadline_seconds"]))
        gate.wait(10)
        return real(state_root, category, **options)
    monkeypatch.setattr(cleanup, "folder_size", held_folder_size)
    first = registry.invoke("storage.manage", _page(), {"action": "inventory", "wait_seconds": 30})
    assert first.ok and first.result["running"] is False  # answered while the folder walk is still held
    rows = {row["id"]: row for row in first.result["result"]["categories"]}
    assert rows["test-leftovers"]["count"] == 1
    assert rows["self-build"]["size_from"] == "not_measured_yet" and rows["self-build"]["measuring"] is True
    status = registry.invoke("storage.manage", _page(), {"action": "status"}).result
    assert status["folder_sizes"]["measuring"] is True and status["running"] is None  # the runner is free
    preview = _plan(registry)  # a preview runs while the folders are measured
    assert preview["summary"]["test-leftovers"]["count"] == 1
    gate.set()
    assert _wait_for(lambda: not service.folder_sizes()["measuring"])
    assert {category for category, _ in walked} == set(cleanup.INVENTORY_ONLY)
    assert all(budget == service.folder_budget_seconds for _, budget in walked)
    saved = service.folder_sizes()["folders"]
    assert saved["self-build"]["bytes"] >= 5000 and saved["self-build"]["complete"] is True
    assert isinstance(saved["self-build"]["measured_at_ms"], int) and FOLDER_SIZES in LOOSE
    walked.clear()
    again = registry.invoke("storage.manage", _page(), {"action": "inventory", "wait_seconds": 30}).result["result"]
    rows = {row["id"]: row for row in again["categories"]}
    assert rows["self-build"]["size_from"] == "last_measured" and rows["self-build"]["bytes"] >= 5000
    assert rows["self-build"]["measuring"] is False and walked == []  # fresh: not walked again
    asked = registry.invoke("storage.manage", _page(), {"action": "inventory", "refresh_sizes": True,
                                                        "wait_seconds": 30}).result["result"]
    assert {row["id"]: row for row in asked["categories"]}["self-build"]["measuring"] is True
    assert _wait_for(lambda: not service.folder_sizes()["measuring"]) and len(walked) == len(cleanup.INVENTORY_ONLY)
    bad = registry.invoke("storage.manage", _page(), {"action": "inventory", "refresh_sizes": "yes"})
    assert bad.error_code == "storage.invalid_request"


def test_the_folder_budget_cuts_a_big_folder_to_a_lower_bound(tmp_path):
    """A1: the bound each measured-only folder gets (a clock that passes a second per read)."""
    root = tmp_path / "state"
    (root / "cli-jobs" / "j").mkdir(parents=True)
    for index in range(40):
        (root / "cli-jobs" / "j" / f"{index}.log").write_text("x" * 100)
    ticks = iter(range(10 ** 6))
    cut = cleanup.folder_size(root, "cli-jobs", deadline_seconds=5, mountinfo=tmp_path / "none",
                              clock=lambda: float(next(ticks)))
    assert cut["complete"] is False and cut["entries"] < 40
    full = cleanup.folder_size(root, "cli-jobs", deadline_seconds=20, mountinfo=tmp_path / "none")
    assert full["complete"] is True and full["bytes"] >= 4000 and full["entries"] == 41
    with pytest.raises(ValueError):
        cleanup.folder_size(root, "media.image", deadline_seconds=5, mountinfo=tmp_path / "none")
    quick = cleanup.inventory(root, mountinfo=tmp_path / "none", measure_folders=False)
    row = {row["id"]: row for row in quick["categories"]}["cli-jobs"]
    assert row["measured"] is False and row["bytes"] is None


def _keys(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _keys(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _keys(inner)


def test_the_freed_counter_is_named_for_what_it_is(tmp_path):
    """A2: no field Rocko reads names a shrink as if one happened; the counter says what it means."""
    from agent_rocko.contract_spine.json_value import thaw_json_value
    from agent_rocko.mediated_application_services import _all_tool_projections
    _root, _service, registry = _setup(tmp_path)
    plan = _plan(registry)
    done = registry.invoke("storage.manage", _page(), {"action": "apply", "plan_id": plan["plan_id"],
                                                       "review_sha256": plan["review_sha256"], "wait_seconds": 30})
    status = thaw_json_value(registry.invoke("storage.manage", _page(), {"action": "status"}).result)
    inventory = thaw_json_value(registry.invoke("storage.manage", _page(), {"action": "inventory",
                                                                            "wait_seconds": 30}).result)
    for answer in (status, inventory, thaw_json_value(done.result)):
        assert not [key for key in _keys(answer) if "shrink" in key]
    counter = status["freed_by_cleanups"]
    assert counter["readable"] and "has not been made smaller" in counter["meaning"]
    assert "Give disk space back to Windows" in counter["meaning"]
    (definition,) = (item for item in load_application_service_catalog() if item.capability_id == "storage.manage")
    tools = {tool.tool_id: tool for tool, _a, _d in _all_tool_projections(definition, discovery_version=129)}
    description = tools["application.storage.manage"].description
    assert "freed_by_cleanups" in description and "freed_since_shrink" not in description
    assert "do not call this a past shrink" in description


def test_the_plan_and_the_tool_say_the_three_choices(tmp_path):
    """A3: how to ask for each of the page's three choices, and the plan says which one it used."""
    from agent_rocko.mediated_application_services import _all_tool_projections
    _root, _service, registry = _setup(tmp_path)
    by_settings = _plan(registry, limits=None)
    assert by_settings["choice_words"].startswith("By the keep settings")
    everything = _plan(registry, limits={"older_than_days": 0})
    assert everything["choice_words"].startswith("Everything that is not protected")
    older = _plan(registry, limits={"older_than_days": 30})
    assert older["choice_words"].startswith("Older than 30 days")
    assert "50 GB" in choice_words({"older_than_days": None, "max_total_gb": 50})
    (definition,) = (item for item in load_application_service_catalog() if item.capability_id == "storage.manage")
    tools = {tool.tool_id: tool for tool, _a, _d in _all_tool_projections(definition, discovery_version=129)}
    description = tools["application.storage.manage"].description
    for words in ('by the keep settings = "limits":null', 'everything that is not protected = '
                  '"limits":{"older_than_days":0}', 'older than N days = "limits":{"older_than_days":N}',
                  "choice_words"):
        assert words in description


def test_storage_keep_rocko_reads_every_keep_setting_its_default_and_the_switch(tmp_path):
    """storage-keep (owner rule: what the person can do, Rocko can): one status read gives every keep value in use,
    what an unset value means and the automatic cleanup switch; the tool says how to change each and what a cleaned
    file answers."""
    from agent_rocko.harness_settings import HarnessSettingsStore, defaults
    from agent_rocko.mediated_application_services import _all_tool_projections
    root, _service, registry = _setup(tmp_path)
    status = registry.invoke("storage.manage", _model(), {"action": "status"}).result
    assert status["keep_settings"]["keep_media_days"] == 30 and status["automatic_cleanup"] is True
    assert status["keep_defaults"] == {"keep_media_days": 30, "keep_media_gb": None, "keep_work_days": 14,
                                       "keep_update_rollbacks": 2, "min_free_gb": 20}
    store = HarnessSettingsStore(root)
    store.save({**defaults(), "keep_media_days": 0, "storage_keeper": False}, expected_revision=store.snapshot()[
        "revision"], command_id="c1", actor_id="test")
    status = registry.invoke("storage.manage", _model(), {"action": "status"}).result
    assert status["keep_settings"]["keep_media_days"] == 0 and status["automatic_cleanup"] is False
    # Every chosen-only category can be planned when named, as the page's ticks do.
    for category in cleanup.CHOSEN_ONLY:
        limits = {"older_than_days": 0}
        assert registry.invoke("storage.manage", _model(), {"action": "plan", "categories": [category],
                                                             "limits": limits, "wait_seconds": 30}).ok, category
    (definition,) = (item for item in load_application_service_catalog() if item.capability_id == "storage.manage")
    tools = {tool.tool_id: tool for tool, _a, _d in _all_tool_projections(definition, discovery_version=129)}
    description = tools["application.storage.manage"].description
    for words in ("keep_media_days 30", "log_history_days", "log_disk_cap_mb", "old_engine_copies",
                  "endpoints.harness_save", "keep_defaults", "automatic_cleanup", "artifacts.cleaned",
                  "storage_keeper false"):
        assert words in description, words
    assert "with the defaults no generated media" not in description


# --- keeper fixes (review of part 3) -----------------------------------------------------------------------------------

def test_fix5_the_record_files_have_one_writer_and_unique_temporary_names(tmp_path):
    from agent_rocko.storage_application_services import LAST_RUN
    root, service, _registry = _setup(tmp_path)
    problems = []

    def write(who):
        for index in range(40):
            try:
                service._write_last_run({"schema_version": 1, "state": "running", "requested_by": who,
                                         "plan_id": None, "started_at_ms": index, "categories": []})
            except Exception as error:  # noqa: BLE001 - collected for the assertion
                problems.append(error)
    writers = [threading.Thread(target=write, args=(who,)) for who in ("page", "keeper", "assistant")]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(30)
    assert problems == []
    assert json.loads((root / LAST_RUN).read_text())["schema_version"] == 1
    assert [path.name for path in root.iterdir() if path.name.endswith(".tmp")] == []


def test_fix6_a_record_with_wrong_contents_reads_as_none_is_noted_once_and_replaced(tmp_path, monkeypatch):
    from agent_rocko import log_failure_note
    from agent_rocko.storage_application_services import FOLDER_SIZES, KEEPER_LAST_RUN, LAST_RUN
    root, service, registry = _setup(tmp_path)
    noted = []
    monkeypatch.setattr(log_failure_note, "note_failure", lambda event, *args, **kwargs: noted.append(event))
    (root / LAST_RUN).write_text('{"schema_version":1,"state":"ended","by_category":{"x":null}}')
    (root / KEEPER_LAST_RUN).write_text('{"schema_version":1,"state":"ended","requested_by":"keeper"}')
    (root / FOLDER_SIZES).write_text('{"schema_version":1,"folders":{"cli-jobs":{"bytes":"big"}}}')
    for _ in range(3):
        status = registry.invoke("storage.manage", _page(), {"action": "status"}).result
        assert status["last_run"] is None and status["folder_sizes"]["folders"] == {}
        assert service.keeper_last_run() is None
    assert sorted(noted) == ["storage.record_invalid"] * 3  # once per file, not per read
    plan = _plan(registry)
    done = registry.invoke("storage.manage", _page(), {"action": "apply", "plan_id": plan["plan_id"],
                                                       "review_sha256": plan["review_sha256"], "wait_seconds": 30})
    assert done.ok
    record = registry.invoke("storage.manage", _page(), {"action": "status"}).result["last_run"]
    assert record["readable"] is True and record["requested_by"] == "page"  # replaced by the next run
