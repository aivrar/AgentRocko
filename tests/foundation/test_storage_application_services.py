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
    card_words,
)

OWNER = "first-party-ui:owner-" + "a" * 32


class _Engine:
    """The real engine with the mount table pointed at nothing (no live /proc reads)."""

    def __init__(self, root, gate=None):
        self.mountinfo, self.gate = root.parent / "no-mountinfo", gate

    def inventory(self, root, **options):
        return cleanup.inventory(root, mountinfo=self.mountinfo, **options)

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
    plan = _plan(registry, _remote())
    assert plan["summary"]["test-leftovers"]["count"] == 1 and len(plan["review_sha256"]) == 64
    assert plan["plan_id"].startswith("storage-plan-") and plan["includes_imported"] is False
    from agent_rocko.contract_spine.json_value import thaw_json_value
    shown = json.dumps(thaw_json_value(plan))
    assert "items" not in plan and '"qa"' not in shown and "out.log" not in shown
    assert plan["card_words"].startswith("Remove 1 items") and "uploaded" not in plan["card_words"]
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
    assert "freed_since_shrink" in done.result["result"] and "results" not in done.result["result"]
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
    from agent_rocko.mediated_application_services import _all_tool_projections
    from agent_rocko.task_execution_authorization import _lifting_switch
    (definition,) = (item for item in load_application_service_catalog() if item.capability_id == "storage.manage")
    tools = {tool.tool_id: (tool, actions, default)
             for tool, actions, default in _all_tool_projections(definition, discovery_version=129)}
    read, read_actions, default = tools["application.storage.manage"]
    assert read.approval_required is False and read_actions == {"inventory", "plan", "status"} and default == "status"
    effect, effect_actions, _ = tools["application.storage.manage.effects"]
    assert effect.approval_required is True and effect_actions == {"apply"}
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

