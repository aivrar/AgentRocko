"""The owner (2026-11-24): "No need to restart AR whenever anything at all is updated in the app". A harness setting
saved in Settings applies in the running process (harness_settings_live), a start-up override still wins, and the
save answer names exactly the saved fields that still wait for a restart."""
import json
from types import SimpleNamespace as NS

import pytest

from agent_rocko import harness_settings_live as live
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.harness_settings import STATUS_ENV, HarnessSettingsStore, defaults, startup_environment
from .test_endpoint_configuration_service import context, manager


class Saved:
    """The saved store of a server that started from it: each save() is a Settings save in this process."""

    def __init__(self, root):
        self.store = HarnessSettingsStore(root)

    def save(self, **fields):
        current = self.store.snapshot()
        return self.store.save({**defaults(), **fields}, expected_revision=current["revision"],
                               command_id=f"save-{current['revision']}", actor_id="operator")


@pytest.fixture
def saved(tmp_path, monkeypatch):
    """A process started from saved settings that exported nothing (applied_keys empty), reading them live."""
    monkeypatch.setenv(STATUS_ENV, json.dumps({"revision": 0, "sha256": "x", "overridden": [], "applied_keys": []}))
    live.use_root(tmp_path)
    try:
        yield Saved(tmp_path)
    finally:
        live.use_root(None)


def started_with(monkeypatch, env_key, value):
    """The start-up export put `value` in `env_key`: it is in the status's applied_keys."""
    monkeypatch.setenv(env_key, value)
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": [], "applied_keys": [env_key]}))


def launch_override(monkeypatch, env_key, value):
    """Set at launch, not by the saved settings: not in applied_keys."""
    monkeypatch.setenv(env_key, value)
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": [], "applied_keys": []}))


# --- The rule -----------------------------------------------------------------------------------------------------------

def test_without_a_root_or_a_start_from_saved_settings_the_environment_applies_as_before(tmp_path, monkeypatch):
    Saved(tmp_path).save(network_wait_seconds=5)
    monkeypatch.setenv("AR_HARNESS_NETWORK_WAIT_SECONDS", "7")
    monkeypatch.delenv(STATUS_ENV, raising=False)
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "7"  # No root.
    live.use_root(tmp_path)
    try:
        assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "7"  # No status.
        monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": []}))  # A status without applied_keys.
        assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "7"
    finally:
        live.use_root(None)


def test_a_save_in_this_process_is_read_at_once_and_a_cached_read_costs_no_store_read(saved, monkeypatch):
    saved.save(network_wait_seconds=5)
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "5"
    reads = []
    real = HarnessSettingsStore.snapshot
    monkeypatch.setattr(HarnessSettingsStore, "snapshot", lambda self: reads.append(1) or real(self))
    for _ in range(50):
        assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "5"
    assert reads == []  # Cached: no store read per call.
    saved.save(network_wait_seconds=9)
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "9"
    saved.save()  # Removed from the saved settings: the reader's default (None), not the start value.
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") is None


def test_a_save_by_another_process_is_seen_within_the_cache_time(saved, monkeypatch):
    saved.save(network_wait_seconds=5)
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "5"
    monkeypatch.setattr(live, "changed", lambda: None)  # Another process's save: this process's cache stays.
    saved.save(network_wait_seconds=6)
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "5"
    generation, _expires, value = live._cached
    live._cached = (generation, 0.0, value)  # CACHE_SECONDS have passed.
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "6"


def test_the_start_up_override_still_wins(saved, monkeypatch):
    saved.save(network_wait_seconds=5)
    launch_override(monkeypatch, "AR_HARNESS_NETWORK_WAIT_SECONDS", "42")
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "42"
    started_with(monkeypatch, "AR_HARNESS_NETWORK_WAIT_SECONDS", "42")  # Exported by the settings: the saved wins.
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "5"
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": ["network_wait_seconds"], "applied_keys": []}))
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "42"


def test_an_unreadable_store_keeps_the_start_value(saved, monkeypatch):
    monkeypatch.setenv("AR_HARNESS_NETWORK_WAIT_SECONDS", "11")
    monkeypatch.setattr(HarnessSettingsStore, "snapshot", lambda self: (_ for _ in ()).throw(OSError("gone")))
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "11"  # Never a good read.


def _expire():
    generation, _expires, value = live._cached
    live._cached = (generation, 0.0, value)  # CACHE_SECONDS have passed.


def test_a_failed_read_keeps_the_last_good_snapshot_and_is_noted_once_per_change(saved, monkeypatch):
    from agent_rocko.workflow_test_stage import fast_path_shape
    edit = dict(workload_id="a", role="worker", routing_phase="operation.workspace-edit.worker", depends_on=[])
    plan = [edit, {**edit, "workload_id": "t", "depends_on": ["a"], "test_command": ["python", "-m", "pytest"]}]
    notes = []
    monkeypatch.setattr(live, "_listeners", [])  # Only the store's notes: no follower other tests registered.
    monkeypatch.setattr(live, "_note", lambda error, part: notes.append(part))
    saved.save(fast_path=False)  # Started on (nothing exported); the person turned it off.
    assert not fast_path_shape(plan)
    real = HarnessSettingsStore.snapshot
    broken = [True]
    monkeypatch.setattr(HarnessSettingsStore, "snapshot",
                        lambda self: (_ for _ in ()).throw(OSError("gone")) if broken[0] else real(self))
    for _ in range(5):
        _expire()
        assert not fast_path_shape(plan)  # Not back on: the last good read holds.
    assert notes == ["store"]  # Once, on the change from working to failing.
    broken[0] = False
    _expire()
    assert not fast_path_shape(plan)
    broken[0] = True
    _expire()
    assert not fast_path_shape(plan) and notes == ["store", "store"]  # Working, then failing again: noted again.


def test_a_read_a_save_overtook_reads_again(saved, monkeypatch):
    # The followers are fixed here: a follower that other tests' imports registered (cli's page-poll rows, the log
    # detail) reads, and so caches, the settings inside each save, and the read below would then not reach the store.
    monkeypatch.setattr(live, "_listeners", [])
    saved.save(network_wait_seconds=5)
    real = live._read
    calls = []
    seen = []  # A follower that reads during the save, as the log-detail and page-poll followers do.
    live.on_change(lambda: seen.append(live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds")))
    monkeypatch.setattr(live, "_cached", None)  # A cold cache: this read goes to the store, and a save overtakes it.

    def read(root):
        first = not calls
        calls.append(1)  # Counted before the save, so the follower's own read inside it does not save again.
        value = real(root)  # The old snapshot...
        if first:
            saved.save(network_wait_seconds=9)  # ...and a save returns before this read does.
        return value
    monkeypatch.setattr(live, "_read", read)
    assert live.live_env("AR_HARNESS_NETWORK_WAIT_SECONDS", "network_wait_seconds") == "9"
    assert seen == ["9"]  # The follower, inside the save, already reads it.
    assert len(calls) == 3  # The overtaken read, the follower's read, and the read again.


# --- Each reader ----------------------------------------------------------------------------------------------------------

def test_route_waits(saved, monkeypatch):
    from agent_rocko.model_route_cooling import setting
    assert setting("rate_wait_first_seconds") == 30
    saved.save(rate_wait_first_seconds=45, unreliable_lost_percent=0)
    assert setting("rate_wait_first_seconds") == 45 and setting("unreliable_lost_percent") == 0
    saved.save(rate_wait_first_seconds=60)
    assert setting("rate_wait_first_seconds") == 60 and setting("unreliable_lost_percent") == 100
    launch_override(monkeypatch, "AR_HARNESS_RATE_WAIT_FIRST_SECONDS", "12")
    assert setting("rate_wait_first_seconds") == 12


def test_network_wait(saved, monkeypatch):
    from agent_rocko.host_network_wait import wait_seconds
    assert wait_seconds() == 180
    saved.save(network_wait_seconds=0)
    assert wait_seconds() == 0
    assert wait_seconds({"AR_HARNESS_NETWORK_WAIT_SECONDS": "30"}) == 30  # A given mapping is read as given.
    launch_override(monkeypatch, "AR_HARNESS_NETWORK_WAIT_SECONDS", "77")
    assert wait_seconds() == 77


def test_manual_routing_updates(saved, monkeypatch):
    from agent_rocko.orchestrator_fabric import _manual_routing_updates
    assert not _manual_routing_updates()
    saved.save(manual_routing_updates=True)
    assert _manual_routing_updates()
    launch_override(monkeypatch, "AR_HARNESS_MANUAL_ROUTING_UPDATES", "0")
    assert not _manual_routing_updates()


def test_spreading_across_cli_logins(saved, monkeypatch):
    from agent_rocko.cli_route_spread import spreading
    assert spreading()
    saved.save(spread_cli_work=False)
    assert not spreading()
    saved.save()
    assert spreading()
    launch_override(monkeypatch, "AR_HARNESS_SPREAD_CLI_WORK", "0")
    assert not spreading()


def test_logins_kept_out_of_backups(saved, monkeypatch):
    from agent_rocko.chat_model_backup import held_providers
    saved.save(backup_held_providers=["groq", "openai.codex-cli"])
    assert held_providers() == {"groq", "openai.codex-cli"}
    saved.save()
    assert held_providers() == frozenset()
    launch_override(monkeypatch, "AR_HARNESS_BACKUP_HELD_PROVIDERS", "groq")
    assert held_providers() == {"groq"}


def test_fast_path(saved, monkeypatch):
    from agent_rocko.workflow_test_stage import fast_path_shape
    edit = dict(workload_id="a", role="worker", routing_phase="operation.workspace-edit.worker", depends_on=[])
    plan = [edit, {**edit, "workload_id": "t", "depends_on": ["a"], "test_command": ["python", "-m", "pytest"]}]
    assert fast_path_shape(plan)
    saved.save(fast_path=False)
    assert not fast_path_shape(plan)
    launch_override(monkeypatch, "AR_HARNESS_FAST_PATH", "1")
    assert fast_path_shape(plan)


def test_host_review_files_over(saved, monkeypatch):
    from agent_rocko.start_change import host_review_files_over
    assert host_review_files_over() == 3
    saved.save(host_review_files_over=1)
    assert host_review_files_over() == 1  # Lower: more host-added reviews, at once.
    saved.save(host_review_files_over=10)
    assert host_review_files_over() == 3  # Higher than AR started with: fewer reviews, at the next start.
    launch_override(monkeypatch, "AR_HARNESS_HOST_REVIEW_FILES_OVER", "1")
    assert host_review_files_over() == 1


def test_cli_cache_sessions_for_grok_and_claude(saved, monkeypatch, tmp_path):
    import sys
    from agent_rocko import native_cli_provider as native
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    monkeypatch.setattr(native, "_grok_sessions_busy", set())
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    request = ModelRequest("live", (ModelMessage("user", "Same start"),))
    assert adapter.prompt_blocks is True
    saved.save(cli_cache_sessions=False)
    assert native._grok_cache_session(request) is None
    assert adapter.prompt_blocks is False  # The same adapter, no restart.
    adapter.prompt_blocks = True  # A value set on the adapter (one call's copy) holds.
    assert adapter.prompt_blocks is True


def test_paid_reviewer_backups_and_quote_memory_ask_the_live_rule(monkeypatch):
    """Deep in a workflow round and a chat turn: these show each asks the one live rule with its own key and field."""
    import inspect
    from agent_rocko import model_harness_runtime, workflow_failure_recovery
    assert "live_env(PAID_REVIEWER_ENV, 'paid_reviewer_backups')" in inspect.getsource(workflow_failure_recovery)
    assert 'live_env(QUOTE_MEMORY_AFTER_REPLY_ENV, "quote_memory_after_reply")' in inspect.getsource(
        model_harness_runtime.ModelHarnessRuntime._quote_memory)


def test_log_history_and_disk_cap_rewrite_the_rules_and_the_index_without_a_restart(saved, tmp_path, monkeypatch):
    from agent_rocko import cli
    monkeypatch.setattr(live, "_listeners", [])  # Only this test's follower.
    from agent_rocko.operation_debug_log import log_disk_cap_bytes, log_history_days, read_retention_rule
    logs = tmp_path / "logs"
    (logs / cli.READ_LOG_FOLDER).mkdir(parents=True)
    rows = []
    log = NS(log_root=logs, emit=lambda **row: rows.append(row))
    index = NS(history_ns=7 * 86400 * 10**9, cap_bytes=log_disk_cap_bytes("index"))
    cli._follow_log_settings(log, log_history_days(), [index])
    saved.save(log_history_days=3, log_disk_cap_mb=1024)
    assert log_history_days() == 3
    assert read_retention_rule(logs) == (3, log_disk_cap_bytes("main"))
    assert read_retention_rule(logs / cli.READ_LOG_FOLDER) == (3, log_disk_cap_bytes("reads"))
    assert index.history_ns == 3 * 86400 * 10**9 and index.cap_bytes == log_disk_cap_bytes("index")
    assert rows[-1]["event_type"] == "operation_log.settings" and rows[-1]["details"]["history_days"] == 3


def test_page_poll_rows_and_log_detail_follow_a_save(saved, monkeypatch):
    from agent_rocko import cli, log_detail
    monkeypatch.setattr(cli, "_PAGE_POLLS", cli._PagePollRows("sampled"))
    monkeypatch.setattr(log_detail, "LEVEL", "full")
    monkeypatch.setattr(log_detail, "FULL", True)
    saved.save(page_poll_rows="off", log_detail="normal")
    assert cli._PAGE_POLLS.mode == "off" and cli._PAGE_POLLS.admit(("ui", "x", "/y")) is None
    assert log_detail.LEVEL == "normal" and log_detail.FULL is False
    saved.save()
    assert cli._PAGE_POLLS.mode == "sampled" and log_detail.FULL is True


def test_without_live_reading_a_save_leaves_the_start_values(tmp_path, monkeypatch):
    from agent_rocko import log_detail
    monkeypatch.delenv(STATUS_ENV, raising=False)
    monkeypatch.setattr(log_detail, "FULL", True)
    Saved(tmp_path).save(log_detail="normal")
    assert log_detail.FULL is True


# --- The save answer ------------------------------------------------------------------------------------------------------

def _save(m, revision, command, **fields):
    return handle_endpoint_configuration(m, context(), {
        "action": "endpoints.harness_save", "settings": {**defaults(), **fields}, "expected_revision": revision,
        "command_id": command})


def test_the_save_answer_names_exactly_the_fields_that_wait_for_a_restart(tmp_path, monkeypatch):
    monkeypatch.delenv(STATUS_ENV, raising=False)
    m = manager(tmp_path)
    m.load_pool()
    only_live = _save(m, 0, "live", network_wait_seconds=30, rate_wait_first_seconds=45, log_detail="normal")
    assert only_live["apply_mode"] == "live" and only_live["restart_fields"] == []  # No restart word, no field.
    assert _save(m, 0, "live", network_wait_seconds=30, rate_wait_first_seconds=45,
                 log_detail="normal") == only_live  # An exact replay answers the same.
    both = _save(m, 1, "both", network_wait_seconds=30, provider_limits={"example": 3}, model_timeout_seconds=90,
                 fast_path=False)
    assert both["apply_mode"] == "restart_required"
    assert both["restart_fields"] == ["model_timeout_seconds", "provider_limits"]
    # Saving a switch's default where it was unset is no change.
    same = _save(m, 2, "same", network_wait_seconds=30, provider_limits={"example": 3}, model_timeout_seconds=90,
                 fast_path=False, cli_prewarm=True, full_auto_copy_in=True)
    assert same["restart_fields"] == [] and same["apply_mode"] == "live"


def test_the_answer_and_status_compare_with_what_the_app_started_with(tmp_path, monkeypatch):
    store = HarnessSettingsStore(tmp_path)
    first = store.save({**defaults(), "provider_limits": {"example": 2}}, expected_revision=0, command_id="first",
                       actor_id="operator")
    for key, value in startup_environment(first, {}).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AR_OLD_ENGINE_COPIES", "3")
    m = manager(tmp_path)
    status = m.status()["harness"]
    assert not status["restart_required"] and status["restart_fields"] == []
    changed = _save(m, 1, "up", provider_limits={"example": 4})
    assert changed["restart_fields"] == ["provider_limits"]
    status = m.status()["harness"]
    assert status["restart_required"] and status["restart_fields"] == ["provider_limits"]
    back = _save(m, 2, "back", provider_limits={"example": 2}, network_wait_seconds=0)
    assert back["restart_fields"] == [] and back["apply_mode"] == "live"  # Back to what the app runs with.
    status = m.status()["harness"]
    assert not status["restart_required"] and status["restart_fields"] == []  # Only a live field differs.
    lower = _save(m, 3, "fewer", provider_limits={"example": 2}, old_engine_copies=1)
    assert lower["restart_fields"] == ["old_engine_copies"]  # Lowering below the start value waits.
    higher = _save(m, 4, "more", provider_limits={"example": 2}, old_engine_copies=5)
    assert higher["restart_fields"] == []  # Raising applies at once.


def test_numbers_and_switches_compare_by_the_value_in_effect_both_ways():
    running = defaults()  # The app started with nothing saved: every reader's default is in effect.
    in_effect = {"routing_update_recent_days": 7, "model_timeout_seconds": 120, "model_temperature": 0.2,
                 "background_slots": 1, "cli_prewarm": True, "full_auto_skip_stops": []}
    assert live.restart_fields(running, {**running, **in_effect}, running) == []  # Saved at the value in effect.
    moved = {"routing_update_recent_days": 8, "model_timeout_seconds": 90, "model_temperature": 0.7,
             "background_slots": 4, "cli_prewarm": False}
    assert live.restart_fields(running, {**running, **moved}, running) == sorted(moved)
    # The other way: the app runs with 8 days; removing the field means the default 7, which is a change, and
    # saving 8 again is none. A field changed by an earlier save still waits while the app runs the old value.
    started = {**defaults(), "routing_update_recent_days": 8}
    assert live.restart_fields(started, defaults(), started) == ["routing_update_recent_days"]
    assert live.restart_fields(started, {**defaults(), "routing_update_recent_days": 8}, started) == []
    pending = {**defaults(), "routing_update_recent_days": 9}
    assert live.restart_fields(pending, {**pending, "network_wait_seconds": 5}, started) == [
        "routing_update_recent_days"]
    assert "chat_max_output_tokens" not in live.RESTART_FIELDS  # Live now: read once per new turn.


def _chat(start_ceiling):
    """The chat runtime's ceiling choice on a runtime built with `start_ceiling` (its start-time copy)."""
    from agent_rocko.model_harness_runtime import ModelHarnessRuntime
    runtime = NS(chat_max_output_tokens=start_ceiling, context_projector=None)
    runtime._saved_chat_ceiling = lambda: ModelHarnessRuntime._saved_chat_ceiling(runtime)

    def ceiling(prior_routing=None, resuming=False):
        return ModelHarnessRuntime._chat_output_ceiling(runtime, None, system_context=None, retained_events=(),
                                                        prior_routing=prior_routing, resuming=resuming)
    return ceiling


def test_a_saved_chat_output_limit_reaches_the_next_turn_not_a_resumed_one(saved, monkeypatch):
    started_with(monkeypatch, "AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS", "8192")
    ceiling = _chat(8192)
    saved.save(chat_max_output_tokens=8192)
    assert ceiling() == 8192
    saved.save(chat_max_output_tokens=2048)
    assert ceiling() == 2048  # The next new turn reads the save once.
    # A turn already started recorded its ceiling in its routing-bound receipt; resuming it keeps that value.
    assert ceiling({"max_output_tokens": 8192}, resuming=True) == 8192
    assert ceiling({}, resuming=True) == 8192  # An old receipt without one keeps the runtime's start value.
    saved.save(chat_max_output_tokens=4096)
    assert ceiling() == 4096
    saved.save(chat_max_output_tokens=16384)
    assert ceiling() == 16384  # Raising applies from the next new turn too.
    assert ceiling({"max_output_tokens": 4096}, resuming=True) == 4096  # A started turn keeps its receipt's limit.
    assert "chat_max_output_tokens" not in live.LOOSENS_AT_RESTART


def test_the_chat_output_limit_keeps_the_start_value_without_live_reading_or_under_an_override(saved, monkeypatch):
    saved.save(chat_max_output_tokens=8192)
    launch_override(monkeypatch, "AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS", "3000")
    assert _chat(3000)() == 3000  # Set at launch: the start value wins.
    live.use_root(None)
    monkeypatch.delenv("AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS")
    assert _chat(1024)() == 1024  # Not reading live (tests, tools): the value the runtime was built with.


def test_storage_reads_project_copy_days_by_the_clearing_pass_rule(saved, monkeypatch, tmp_path):
    from agent_rocko.storage_cleanup import read_keep_settings
    saved.save(project_copy_days=30)
    assert read_keep_settings(tmp_path)["project_copy_days"] == 30
    monkeypatch.setenv("AR_HARNESS_PROJECT_COPY_DAYS", "3")
    monkeypatch.setenv(STATUS_ENV, json.dumps({"overridden": ["project_copy_days"], "applied_keys": []}))
    assert read_keep_settings(tmp_path)["project_copy_days"] == 3  # The start-up override, as copy_days keeps it.


@pytest.mark.parametrize("field, env_key", [("fast_path", "AR_HARNESS_FAST_PATH"),
                                            ("paid_reviewer_backups", "AR_HARNESS_PAID_REVIEWER_BACKUPS")])
def test_turning_off_applies_at_once_and_turning_on_waits_for_a_restart(saved, monkeypatch, field, env_key):
    # Started on (nothing exported): off applies at once, on again is back to the start value.
    saved.save(**{field: False})
    assert live.live_env(env_key, field) == "0"
    saved.save(**{field: True})
    assert live.live_env(env_key, field) is None
    # Started off (exported "0"): turning it on waits, and restart_fields names it; off again is no change.
    started_with(monkeypatch, env_key, "0")
    saved.save(**{field: False})
    assert live.live_env(env_key, field) == "0"
    saved.save(**{field: True})
    assert live.live_env(env_key, field) == "0"  # Still off in this running app.
    off, on = {**defaults(), field: False}, {**defaults(), field: True}
    assert live.restart_fields(off, on, off) == [field] and field in live.LOOSENS_AT_RESTART
    assert live.restart_fields(on, off, on) == []  # Tightening: applies now.
    assert live.restart_fields(off, defaults(), off) == [field]  # Unsaved means on: loosening too.


def test_project_copy_days_set_at_launch_keeps_the_cleanup_and_the_clearing_pass_together(saved, monkeypatch, tmp_path):
    from agent_rocko.storage_cleanup import read_keep_settings
    from agent_rocko.workspace_copy_retirement import copy_days_at
    launch_override(monkeypatch, "AR_HARNESS_PROJECT_COPY_DAYS", "0")  # Never, set at launch; nothing saved.
    assert read_keep_settings(tmp_path)["project_copy_days"] == 0 == copy_days_at(tmp_path)
    saved.save(project_copy_days=30)
    assert read_keep_settings(tmp_path)["project_copy_days"] == 0 == copy_days_at(tmp_path)  # The launch value wins.


def test_a_follower_that_fails_is_named_in_the_save_answer_until_it_applies(tmp_path, monkeypatch):
    monkeypatch.setenv(STATUS_ENV, json.dumps({"revision": 0, "sha256": "x", "overridden": [], "applied_keys": []}))
    monkeypatch.setattr(live, "_listeners", [])
    failing = [True]

    def follower():
        if failing[0]:
            raise live.NotApplied("the holder is busy")
    live.on_change(follower, ("log_detail",))
    live.use_root(tmp_path)
    try:
        m = manager(tmp_path)
        answer = _save(m, 0, "one", log_detail="normal")
        assert answer["apply_mode"] == "restart_required" and answer["restart_fields"] == ["log_detail"]
        assert answer["not_applied"] == {"log_detail": "the holder is busy"}
        failing[0] = False
        answer = _save(m, 1, "two", log_detail="full")
        assert answer["apply_mode"] == "live" and answer["restart_fields"] == [] and "not_applied" not in answer
    finally:
        live.use_root(None)


def test_the_two_log_rule_files_change_together(saved, tmp_path, monkeypatch):
    from agent_rocko import cli
    from agent_rocko.operation_debug_log import log_disk_cap_bytes, read_retention_rule, write_retention_rule
    monkeypatch.setattr(live, "_listeners", [])
    logs = tmp_path / "logs"
    (logs / cli.READ_LOG_FOLDER).mkdir(parents=True)
    write_retention_rule(logs, 7, log_disk_cap_bytes("main"))
    write_retention_rule(logs / cli.READ_LOG_FOLDER, 7, log_disk_cap_bytes("reads"))
    from agent_rocko import operation_debug_log
    real = operation_debug_log.write_retention_rule
    full = [True]

    def write(folder, days, cap):
        if full[0] and days == 3 and str(folder).endswith(cli.READ_LOG_FOLDER):
            raise OSError("disk full")
        return real(folder, days, cap)
    monkeypatch.setattr(operation_debug_log, "write_retention_rule", write)
    cli._follow_log_settings(NS(log_root=logs, emit=lambda **row: None), 7, [])
    saved.save(log_history_days=3)
    assert read_retention_rule(logs) == (7, log_disk_cap_bytes("main"))  # Put back: both keep one rule.
    assert read_retention_rule(logs / cli.READ_LOG_FOLDER) == (7, log_disk_cap_bytes("reads"))
    held = live.not_applied()
    assert set(held) == {"log_history_days", "log_disk_cap_mb"} and "both keep the rule in force" in held[
        "log_history_days"]
    full[0] = False
    saved.save(log_history_days=3, network_wait_seconds=1)
    assert read_retention_rule(logs) == (3, log_disk_cap_bytes("main")) and live.not_applied() == {}


def test_every_field_is_either_live_or_named_as_waiting_for_a_restart():
    from agent_rocko.harness_settings import allowed_fields
    assert set(live.RESTART_FIELDS) <= allowed_fields()
