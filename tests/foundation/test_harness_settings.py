"""Saved startup settings retain CAS, launch precedence and broker accounting."""
import copy
import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.harness_settings import HarnessSettingsStore, STATUS_ENV, defaults, normalize_settings, startup_environment, resource_inputs
from agent_rocko.job_document_store import JobDocumentConflict
from .test_endpoint_configuration_service import manager, context


def settings():
    role = {"transport": "codex_cli", "model": "configured-default", "reasoning_effort": "medium", "context_tokens": 8192, "capacity": 2}
    return {**defaults(), "cli": {"worker": role, "reviewer": {**role, "transport": "grok_cli", "model": "grok-4.6", "reasoning_effort": "xhigh"}},
            "provider_limits": {"openrouter": 2, "lmstudio": 1}, "background_slots": 2}


def test_reopen_exact_retry_and_stale_settings(tmp_path):
    store = HarnessSettingsStore(tmp_path)
    assert store.snapshot()["revision"] == 0
    saved = store.save(settings(), expected_revision=0, command_id="first", actor_id="operator")
    reopened = HarnessSettingsStore(tmp_path)
    assert reopened.snapshot() == saved
    assert reopened.save(settings(), expected_revision=0, command_id="first", actor_id="operator") == saved
    with pytest.raises(JobDocumentConflict):
        reopened.save(defaults(), expected_revision=0, command_id="first", actor_id="operator")
    with pytest.raises(JobDocumentConflict):
        reopened.save(defaults(), expected_revision=0, command_id="second", actor_id="operator")
    reset = reopened.save(defaults(), expected_revision=1, command_id="reset", actor_id="operator")
    assert reset["revision"] == 2
    assert reopened.save(settings(), expected_revision=0, command_id="first", actor_id="operator") == saved
    assert reopened.snapshot() == reset


def test_cancel_before_commit_rolls_back_create_and_save(tmp_path):
    store = HarnessSettingsStore(tmp_path)
    for revision in (0, 1):
        checks = []
        def cancel():
            checks.append(1)
            raise RuntimeError("cancelled at commit")
        with pytest.raises(RuntimeError, match="cancelled at commit"):
            store.save(settings(), expected_revision=revision, command_id=f"cancel-{revision}", actor_id="operator", before_commit=cancel)
        assert len(checks) == 1
        assert store.snapshot()["revision"] == revision
        store.save(defaults(), expected_revision=revision, command_id=f"save-{revision}", actor_id="operator")


@pytest.mark.parametrize("change", [
    lambda v: v.update(secret="must-not-be-stored"),
    lambda v: v["provider_limits"].update(openrouter=True),
    lambda v: v["provider_limits"].update(openrouter=65),
    lambda v: v["provider_limits"].update({"bad provider": 2}),
    lambda v: v["cli"]["worker"].update(executable="unsafe"),
    lambda v: v["cli"]["worker"].update(model="model\nexport BAD=1"),
    lambda v: v["cli"]["worker"].update(context_tokens=511),
    lambda v: v["cli"]["reviewer"].update(reasoning_effort="invented"),
    lambda v: v.update(background_slots=64),
])
def test_invalid_settings_rejected_before_persistence(tmp_path, change):
    value = copy.deepcopy(settings())
    change(value)
    with pytest.raises((ValueError, TypeError)):
        normalize_settings(value)


def test_startup_uses_saved_roles_as_units_and_explicit_launch_wins(tmp_path):
    store = HarnessSettingsStore(tmp_path)
    snapshot = store.save(settings(), expected_revision=0, command_id="first", actor_id="operator")
    changes = startup_environment(snapshot, {})
    assert changes["AR_HARNESS_WORKER_REASONING_EFFORT"] == "medium"
    assert changes["AR_HARNESS_REVIEWER_MODEL"] == "grok-4.6"
    assert changes["AR_ENABLE_MODEL_HARNESS"] == "1"
    assert resource_inputs(changes) == {"phase_provider_ids": {"chat": "openai.codex-cli", "worker": "openai.codex-cli", "reviewer": "xai.grok-cli"},
        "background_slots": 2, "pool_provider_slots": {"lmstudio": 1, "openrouter": 2}}
    explicit = {"AR_HARNESS_WORKER_ENDPOINT": "https://api.example/v1", "AR_HARNESS_POOL_PROVIDER_SLOTS": "openrouter=3"}
    changes = startup_environment(snapshot, explicit)
    assert not any(k.startswith("AR_HARNESS_WORKER_") for k in changes)
    assert "AR_HARNESS_POOL_PROVIDER_SLOTS" not in changes
    assert json.loads(changes[STATUS_ENV])["overridden"] == ["cli.worker", "provider_limits"]
    assert explicit == {"AR_HARNESS_WORKER_ENDPOINT": "https://api.example/v1", "AR_HARNESS_POOL_PROVIDER_SLOTS": "openrouter=3"}


@pytest.mark.parametrize("role,fields", [
    ("worker", {"service_tier":"priority"}), ("reviewer", {"service_tier":"fast"}),
    ("worker", {"max_turns":3}), ("reviewer", {"max_turns":True}),
    ("reviewer", {"max_turns":201}), ("reviewer", {"reasoning_effort":"ultra"}),
    ("worker", {"timeout_seconds":0}), ("worker", {"timeout_seconds":3601}),
])
def test_cli_optional_controls_reject_provider_mismatch_and_invalid_bounds(role, fields):
    value = settings()
    value["cli"][role].update(fields)
    with pytest.raises(ValueError):
        normalize_settings(value)


def test_cli_controls_survive_saved_startup_into_real_adapters(tmp_path, monkeypatch):
    import sys
    from agent_rocko.harness_bootstrap import _adapter
    from .test_native_cli_provider import _request
    value = settings()
    assert normalize_settings(value) == value  # no migration or added defaults
    value["cli"]["worker"].update(service_tier="fast", reasoning_effort="ultra", timeout_seconds=90)
    value["cli"]["reviewer"].update(max_turns=8, timeout_seconds=600)
    store = HarnessSettingsStore(tmp_path)
    saved = store.save(value, expected_revision=0, command_id="options", actor_id="operator")
    assert HarnessSettingsStore(tmp_path).snapshot() == saved
    for key, val in startup_environment(saved, {}).items():
        monkeypatch.setenv(key, val)
    monkeypatch.setenv("AR_HARNESS_WORKER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_HARNESS_REVIEWER_EXECUTABLE", sys.executable)
    worker = _adapter("AR_HARNESS_WORKER", timeout_seconds=300, state_root=tmp_path)
    reviewer = _adapter("AR_HARNESS_REVIEWER", timeout_seconds=300, state_root=tmp_path)
    assert worker.timeout_seconds == 90
    assert reviewer.timeout_seconds == 300  # per-role limit cannot extend task budget
    codex = worker._command(_request(), None)
    grok = reviewer._command(_request(), tmp_path/"prompt.json")
    assert 'service_tier="fast"' in codex and 'model_reasoning_effort="ultra"' in codex
    assert 'features.multi_agent=false' in codex and 'web_search="disabled"' in codex
    assert grok[grok.index("--max-turns")+1] == "8"
    assert "--disable-web-search" in grok and "--no-subagents" in grok
    assert codex[codex.index("--sandbox")+1] == grok[grok.index("--sandbox")+1] == "read-only"


def test_saved_lm_studio_and_task_timeout_survive_restart_without_mixing_launch_overrides(tmp_path):
    store = HarnessSettingsStore(tmp_path)
    legacy = store.save(settings(), expected_revision=0, command_id="legacy", actor_id="operator")
    assert "lm_studio" not in legacy["settings"]
    connection = {"endpoint": "http://127.0.0.1:1234", "windows_python": "/mnt/c/Python/python.exe"}
    snapshot = store.save({**legacy["settings"], "lm_studio": connection, "model_timeout_seconds": 300},
                          expected_revision=1, command_id="connection", actor_id="operator")
    restarted = HarnessSettingsStore(tmp_path).snapshot()
    assert restarted == snapshot
    environment = startup_environment(restarted, {})
    assert environment["AR_LM_STUDIO_ENDPOINT"] == connection["endpoint"]
    assert environment["AR_LM_STUDIO_WINDOWS_PYTHON"] == connection["windows_python"]
    assert environment["AR_HARNESS_MODEL_TIMEOUT_SECONDS"] == "300"
    for override in ({"AR_LM_STUDIO_ENDPOINT": "http://another-host:1234"},
                     {"AR_LM_STUDIO_WINDOWS_PYTHON": ""}):
        overridden = startup_environment(restarted, {**override, "AR_HARNESS_MODEL_TIMEOUT_SECONDS": "90"})
        assert not any(k.startswith("AR_LM_STUDIO_") for k in overridden)
        assert "AR_HARNESS_MODEL_TIMEOUT_SECONDS" not in overridden
        assert json.loads(overridden[STATUS_ENV])["overridden"] == ["model_timeout_seconds", "lm_studio"]
    # Disabling saved management does not retain an old executable export.
    disabled = {**restarted, "settings": {**snapshot["settings"], "lm_studio": None, "model_timeout_seconds": None}}
    assert not any(k.startswith("AR_LM_STUDIO_") for k in startup_environment(disabled, {}))


@pytest.mark.parametrize("connection", [
    {"endpoint":"http://user:secret@localhost:1234", "windows_python":""},
    {"endpoint":"http://localhost:1234/v1", "windows_python":""},
    {"endpoint":"http://localhost:1234?key=secret", "windows_python":""},
    {"endpoint":"http://localhost:1234\n", "windows_python":""},
    {"endpoint":"http://localhost:70000", "windows_python":""},
    {"endpoint":"http://remote-host:1234", "windows_python":"/mnt/c/Python/python.exe"},
    {"endpoint":"http://localhost:1234", "windows_python":"python.exe"},
    {"endpoint":"http://localhost:1234", "windows_python":"/mnt/c/../python.exe"},
    {"endpoint":"http://localhost:1234", "windows_python":"/mnt/c/python.exe\n"},
    {"endpoint":"http://localhost:1234", "windows_python":"/mnt/c/run.bat"},
])
def test_saved_lm_studio_rejects_credentials_and_ambiguous_bridge_paths(connection):
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "lm_studio":connection})


@pytest.mark.parametrize("timeout", [0, 3601, True, 1.5, "300"])
def test_task_timeout_is_bounded_integer(timeout):
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "model_timeout_seconds":timeout})


def test_service_save_changes_future_limit_only_and_records_restart(tmp_path):
    m = manager(tmp_path)
    m.load_pool()
    value = {**defaults(), "provider_limits": {"example": 3}}
    payload = {"action": "endpoints.harness_save", "settings": value, "expected_revision": 0, "command_id": "save"}
    result = handle_endpoint_configuration(m, context(), payload)
    status = m.status()
    assert result["saved"]["revision"] == 1
    assert status["provider_limits"] == {"example": 3}
    assert status["running_provider_limits"] == {"example": 2}
    assert status["harness"]["restart_required"]
    assert handle_endpoint_configuration(m, context(), payload) == result
    with pytest.raises(ApplicationServiceError) as stale:
        handle_endpoint_configuration(m, context(), {**payload, "command_id": "different"})
    assert stale.value.status == 409


def test_manager_does_not_mistake_previous_saved_values_for_launch_overrides(tmp_path, monkeypatch):
    store = HarnessSettingsStore(tmp_path)
    old = store.save(settings(), expected_revision=0, command_id="first", actor_id="operator")
    for key, value in startup_environment(old, {}).items():
        monkeypatch.setenv(key, value)
    m = manager(tmp_path)
    assert not m.status()["harness"]["restart_required"]
    value = settings()
    value["provider_limits"]["example"] = 4
    newer = store.save(value, expected_revision=1, command_id="second", actor_id="operator")
    assert m.settings_preview(newer)[0]["example"] == 4
    assert m.settings_preview(newer)[1] == []
    assert m.status()["harness"]["restart_required"]


def test_primary_cli_does_not_require_a_reviewer(tmp_path):
    value = settings()
    del value["cli"]["reviewer"]
    exported = startup_environment({"revision": 1, "settings": value, "sha256": "a" * 64}, {})
    assert exported["AR_ENABLE_MODEL_HARNESS"] == "1"
    assert not any(key.startswith("AR_HARNESS_REVIEWER_") for key in exported)


def test_settings_validate_phase_limits_and_normal_idle_reconciliation(tmp_path, monkeypatch):
    from tests.packaging.test_configure_resources import _module
    from agent_rocko.product_resource_policy import ProductHostCapacity
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    module = _module()
    monkeypatch.setattr(module, "observe_product_host_capacity", lambda: ProductHostCapacity(8000, 16 * 1024**3, 128))
    config_path = tmp_path / "resources/config.json"
    database = tmp_path / "resources/global.sqlite3"
    environment = {"AR_HARNESS_WORKER_TRANSPORT": "codex_cli", "AR_HARNESS_REVIEWER_TRANSPORT": "grok_cli"}
    _, initial = module.configure(config_path, **resource_inputs(environment))
    broker = GlobalResourceBroker(database, initial.budget, broker_id=initial.broker_id)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AR_GLOBAL_RESOURCE_CONFIG", str(config_path))
    m = manager(tmp_path)
    invalid = {**defaults(), "provider_limits": {"openai.codex-cli": 1}}
    payload = {"action": "endpoints.harness_save", "settings": invalid, "expected_revision": 0, "command_id": "limits"}
    with pytest.raises(ApplicationServiceError) as rejected:
        handle_endpoint_configuration(m, context(), payload)
    assert rejected.value.status == 400
    assert m.harness_settings.snapshot()["revision"] == 0
    assert broker.budget == initial.budget
    payload["settings"] = {**defaults(), "provider_limits": {"openai.codex-cli": 4, "openrouter": 2}}
    saved = handle_endpoint_configuration(m, context(), payload)["saved"]
    assert m.status()["provider_limits"]["openai.codex-cli"] == 4
    effective = {**environment, **startup_environment(saved, environment)}
    _, next_config = module.configure(config_path, database=database, **resource_inputs(effective))
    updated = GlobalResourceBroker(database, next_config.budget, broker_id=initial.broker_id)
    assert updated.budget.total.provider_slots_by_provider["openai.codex-cli"] == 4


@pytest.mark.parametrize("effort", ["", "low", "medium", "high", "xhigh", "max"])
def test_claude_settings_roundtrip_and_resource_identity(tmp_path, effort):
    value = settings()
    for role in ("worker", "reviewer"):
        value["cli"][role].update(transport="claude_agent_sdk", model="sonnet", reasoning_effort=effort)
    saved = HarnessSettingsStore(tmp_path).save(value, expected_revision=0,
        command_id="claude", actor_id="operator")
    reopened = HarnessSettingsStore(tmp_path).snapshot()
    assert reopened == saved
    environment = startup_environment(reopened, {})
    assert environment["AR_HARNESS_WORKER_TRANSPORT"] == "claude_agent_sdk"
    assert environment["AR_HARNESS_REVIEWER_REASONING_EFFORT"] == effort
    assert environment["AR_HARNESS_WORKER_MODEL"] == "sonnet"
    assert resource_inputs(environment)["phase_provider_ids"] == {
        "chat": "anthropic.claude-sdk", "worker": "anthropic.claude-sdk", "reviewer": "anthropic.claude-sdk"}


@pytest.mark.parametrize("fields", [
    {"reasoning_effort": "minimal"}, {"reasoning_effort": "ultra"},
    {"service_tier": "fast"}, {"max_turns": 8},
])
def test_claude_settings_reject_other_cli_controls(fields):
    value = settings()
    value["cli"]["worker"].update(transport="claude_agent_sdk", **fields)
    with pytest.raises(ValueError):
        normalize_settings(value)



def test_primary_reply_ceiling_preserves_legacy_shape_and_hash(tmp_path):
    legacy = defaults()
    assert normalize_settings(legacy) == {
        "schema_version": 1, "provider_limits": {}, "cli": {}, "background_slots": None,
    }
    store = HarnessSettingsStore(tmp_path)
    original = store.snapshot()
    saved = store.save(legacy, expected_revision=0, command_id="legacy", actor_id="operator")
    assert saved["sha256"] == original["sha256"]
    assert saved["sha256"] == "87cc1e282a9f7305605412927018ed49c6e99ffa153d1f64c121ecea60bdd0ee"
    assert "chat_max_output_tokens" not in saved["settings"]
    assert "AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS" not in startup_environment(saved, {})


@pytest.mark.parametrize("ceiling", [0, 32769, True, False, 1.5, "8192"])
def test_primary_reply_ceiling_rejected_before_persistence(tmp_path, ceiling):
    store = HarnessSettingsStore(tmp_path)
    before = store.snapshot()
    with pytest.raises(ValueError, match="Primary chat reply limit"):
        store.save({**defaults(), "chat_max_output_tokens": ceiling},
                   expected_revision=0, command_id="invalid", actor_id="operator")
    assert store.snapshot() == before


@pytest.mark.parametrize("ceiling", [1, 8192, 32768])
def test_primary_reply_ceiling_save_reload_clear_and_launch_precedence(tmp_path, ceiling):
    store = HarnessSettingsStore(tmp_path)
    saved = store.save({**defaults(), "chat_max_output_tokens": ceiling},
                       expected_revision=0, command_id="save", actor_id="operator")
    assert HarnessSettingsStore(tmp_path).snapshot() == saved
    exported = startup_environment(saved, {})
    key = "AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS"
    assert exported[key] == str(ceiling)
    assert key in json.loads(exported[STATUS_ENV])["applied_keys"]
    for explicit in ("4096", ""):
        environment = {key: explicit}
        overridden = startup_environment(saved, environment)
        assert key not in overridden
        assert json.loads(overridden[STATUS_ENV])["overridden"] == ["chat_max_output_tokens"]
        assert environment == {key: explicit}
    cleared = store.save({**saved["settings"], "chat_max_output_tokens": None},
                         expected_revision=1, command_id="clear", actor_id="operator")
    assert HarnessSettingsStore(tmp_path).snapshot() == cleared
    assert cleared["settings"]["chat_max_output_tokens"] is None
    assert key not in startup_environment(cleared, {})
    assert key not in startup_environment(cleared, {key: "4096"})


@pytest.mark.parametrize("saved_ceiling,launch_ceiling,expected", [
    (None, None, None), (8192, None, 8192), (8192, "4096", 4096),
])
def test_saved_primary_reply_ceiling_reaches_bootstrap_after_restart(
        tmp_path, monkeypatch, saved_ceiling, launch_ceiling, expected):
    import os
    from agent_rocko.harness_bootstrap import model_harness_from_environment
    from .test_harness_bootstrap import _configure
    for key in list(os.environ):
        if key.startswith("AR_HARNESS_") or key == STATUS_ENV:
            monkeypatch.delenv(key)
    _configure(monkeypatch, tmp_path)
    m = manager(tmp_path)
    payload = {"action": "endpoints.harness_save", "expected_revision": 0,
               "command_id": "reply-ceiling",
               "settings": {**defaults(), "chat_max_output_tokens": saved_ceiling}}
    saved = handle_endpoint_configuration(m, context(), payload)["saved"]
    assert m.status()["harness"]["restart_required"]
    key = "AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS"
    if launch_ceiling is not None:
        monkeypatch.setenv(key, launch_ceiling)
    for name, value in startup_environment(saved, dict(os.environ)).items():
        monkeypatch.setenv(name, value)
    restarted = manager(tmp_path)
    assert not restarted.status()["harness"]["restart_required"]
    runtime = model_harness_from_environment().runtime
    assert runtime.chat_max_output_tokens == expected
    # Saving again never mutates the runtime's start value (a resumed old turn keeps it). The new value is read once
    # per new turn (harness_settings_live; test_settings_live covers that), so the save needs no restart.
    answer = handle_endpoint_configuration(restarted, context(), {
        **payload, "expected_revision": 1, "command_id": "future-ceiling",
        "settings": {**defaults(), "chat_max_output_tokens": 16384},
    })
    assert "chat_max_output_tokens" not in answer["restart_fields"]
    status = restarted.status()["harness"]
    assert not status["restart_required"] and "chat_max_output_tokens" not in status["restart_fields"]
    assert runtime.chat_max_output_tokens == expected


@pytest.mark.parametrize("ceiling,worker_limit,reviewer_limit,expected_worker,expected_reviewer", [
    (None, 360, 240, 120, 120),
    (360, 360, 240, 360, 240),
    (360, 90, None, 90, 360),
])
def test_saved_cli_timeout_limits_follow_shared_call_ceiling_after_restart(
    tmp_path, monkeypatch, ceiling, worker_limit, reviewer_limit, expected_worker, expected_reviewer
):
    import sys
    from agent_rocko.harness_bootstrap import model_harness_from_environment

    for key in list(__import__("os").environ):
        if key.startswith(("AR_HARNESS_", "AR_ENABLE_", "AGENT_ROCKO_")):
            monkeypatch.delenv(key, raising=False)
    value = settings()
    value["model_timeout_seconds"] = ceiling
    value["cli"]["worker"]["timeout_seconds"] = worker_limit
    if reviewer_limit is not None:
        value["cli"]["reviewer"]["timeout_seconds"] = reviewer_limit
    store = HarnessSettingsStore(tmp_path)
    store.save(value, expected_revision=0, command_id="timeout-limits", actor_id="operator")
    saved = HarnessSettingsStore(tmp_path).snapshot()
    for key, val in startup_environment(saved, {}).items():
        monkeypatch.setenv(key, val)
    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path))
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "logs"))
    monkeypatch.setenv("AR_HARNESS_REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("AR_HARNESS_WORKER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_HARNESS_REVIEWER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "0")
    monkeypatch.setenv("AR_NATIVE_MCP_EXECUTABLE", "")
    monkeypatch.setattr("agent_rocko.harness_bootstrap._native_mcp_executable", lambda: None)
    composed = model_harness_from_environment()
    assert composed.runtime.worker.timeout_seconds == expected_worker
    assert composed.runtime.reviewer.timeout_seconds == expected_reviewer
    assert saved["settings"]["cli"]["worker"]["timeout_seconds"] == worker_limit


def test_paid_reviewer_backups_is_a_saved_switch_that_is_on_by_default():
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_PAID_REVIEWER_BACKUPS" not in startup_environment(snapshot(defaults()), {})
    on = normalize_settings({**defaults(), "paid_reviewer_backups": True})
    assert "AR_HARNESS_PAID_REVIEWER_BACKUPS" not in startup_environment(snapshot(on), {})
    off = normalize_settings({**defaults(), "paid_reviewer_backups": False})
    assert startup_environment(snapshot(off), {})["AR_HARNESS_PAID_REVIEWER_BACKUPS"] == "0"
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "paid_reviewer_backups": "yes"})


def test_safety_self_install_is_a_saved_switch_that_waits_for_the_user_by_default():
    # G1 (Source161): only an explicit on is exported; the gate reads it once at start.
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_SAFETY_SELF_INSTALL" not in startup_environment(snapshot(defaults()), {})
    off = normalize_settings({**defaults(), "safety_self_install": False})
    assert "AR_HARNESS_SAFETY_SELF_INSTALL" not in startup_environment(snapshot(off), {})
    on = normalize_settings({**defaults(), "safety_self_install": True})
    assert startup_environment(snapshot(on), {})["AR_HARNESS_SAFETY_SELF_INSTALL"] == "1"
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "safety_self_install": 1})


@pytest.mark.parametrize("folder,ok", [
    ("E:\\work\\repo", True), ("e:\\My Projects\\game", True), ("D:\\Users\\user\\code\\app", True),
    ("E:\\", False), ("C:\\Users", False), ("C:\\Users\\user", False),
    ("C:\\Users\\user\\AppData\\Local\\x", False), ("C:\\Windows\\Temp", False),
    ("C:\\Program Files\\App", False), ("E:\\work\\.ssh", False), ("E:\\repo\\.git", False),
    ("E:\\a\\..\\b", False), ("work\\repo", False), ("/mnt/e/work", False), ("E:/work/repo", False),
    ("E:\\work\\repo\\", False), ("E:\\work\\name.", False)])
def test_a_folder_rocko_may_copy_from_is_a_plain_user_folder(folder, ok):
    # Source179: checked as written on save; resolved and checked again at capture.
    from agent_rocko.harness_settings import copy_folder
    if ok:
        assert copy_folder(folder) == folder[0].upper() + folder[1:]
    else:
        with pytest.raises(ValueError):
            copy_folder(folder)


def test_the_copy_folders_setting_is_a_bounded_list_without_duplicates():
    saved = normalize_settings({**defaults(), "copy_from_folders": ["e:\\work\\b", "E:\\work\\A", "E:\\WORK\\b"]})
    assert saved["copy_from_folders"] == ["E:\\work\\A", "E:\\work\\b"]
    assert "copy_from_folders" not in normalize_settings(defaults())  # Empty by default.
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "copy_from_folders": [f"E:\\w\\{n}" for n in range(17)]})
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "copy_from_folders": "E:\\work"})


def test_full_auto_copy_in_is_a_saved_switch_that_is_on_by_default():
    # Source175: only an explicit off is exported; Full auto reads it when it authorizes a copy-in.
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_FULL_AUTO_COPY_IN" not in startup_environment(snapshot(defaults()), {})
    off = normalize_settings({**defaults(), "full_auto_copy_in": False})
    assert startup_environment(snapshot(off), {})["AR_HARNESS_FULL_AUTO_COPY_IN"] == "0"
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "full_auto_copy_in": "yes"})


def test_the_fast_path_is_a_saved_switch_that_is_on_by_default():
    # Source196: only an explicit off is exported; the workflow reads it when a plan with no reviewer finishes.
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_FAST_PATH" not in startup_environment(snapshot(defaults()), {})
    off = normalize_settings({**defaults(), "fast_path": False})
    assert startup_environment(snapshot(off), {})["AR_HARNESS_FAST_PATH"] == "0"
    on = normalize_settings({**defaults(), "fast_path": True})
    assert "AR_HARNESS_FAST_PATH" not in startup_environment(snapshot(on), {})
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "fast_path": "yes"})


def test_the_cli_startup_read_is_a_saved_switch_that_is_on_by_default():
    # Source202: only an explicit off is exported; startup housekeeping reads it.
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_NATIVE_CLI_PREWARM" not in startup_environment(snapshot(defaults()), {})
    off = normalize_settings({**defaults(), "cli_prewarm": False})
    assert startup_environment(snapshot(off), {})["AR_NATIVE_CLI_PREWARM"] == "0"
    on = normalize_settings({**defaults(), "cli_prewarm": True})
    assert "AR_NATIVE_CLI_PREWARM" not in startup_environment(snapshot(on), {})
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "cli_prewarm": "no"})


def test_quote_memory_timing_is_a_saved_switch_that_is_after_the_reply_by_default():
    # Source208: only an explicit before-the-reply is exported; the runtime reads it per turn.
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY" not in startup_environment(snapshot(defaults()), {})
    before = normalize_settings({**defaults(), "quote_memory_after_reply": False})
    assert startup_environment(snapshot(before), {})["AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY"] == "0"
    after = normalize_settings({**defaults(), "quote_memory_after_reply": True})
    assert "AR_HARNESS_QUOTE_MEMORY_AFTER_REPLY" not in startup_environment(snapshot(after), {})
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "quote_memory_after_reply": "later"})


def test_cli_cache_reuse_is_a_saved_switch_that_is_on_by_default():
    # Source173: only an explicit off is exported; Grok reads it at call time.
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_CLI_CACHE_SESSIONS" not in startup_environment(snapshot(defaults()), {})
    on = normalize_settings({**defaults(), "cli_cache_sessions": True})
    assert "AR_HARNESS_CLI_CACHE_SESSIONS" not in startup_environment(snapshot(on), {})
    off = normalize_settings({**defaults(), "cli_cache_sessions": False})
    assert startup_environment(snapshot(off), {})["AR_HARNESS_CLI_CACHE_SESSIONS"] == "0"
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "cli_cache_sessions": "off"})


def test_logins_kept_out_of_backups_are_a_saved_switch_that_holds_nothing_by_default():
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_BACKUP_HELD_PROVIDERS" not in startup_environment(snapshot(defaults()), {})
    held = normalize_settings({**defaults(), "backup_held_providers": ["groq", "openai.codex-cli", "groq"]})
    assert held["backup_held_providers"] == ["groq", "openai.codex-cli"]
    changes = startup_environment(snapshot(held), {})
    assert changes["AR_HARNESS_BACKUP_HELD_PROVIDERS"] == "groq openai.codex-cli"
    assert "AR_HARNESS_BACKUP_HELD_PROVIDERS" not in startup_environment(
        snapshot({**defaults(), "backup_held_providers": []}), {})
    for bad in ("openai.codex-cli", ["bad id"], ["p%d" % n for n in range(17)]):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), "backup_held_providers": bad})
    manual = normalize_settings({**defaults(), "manual_routing_updates": True})
    assert startup_environment(snapshot(manual), {})["AR_HARNESS_MANUAL_ROUTING_UPDATES"] == "1"
    assert "AR_HARNESS_MANUAL_ROUTING_UPDATES" not in startup_environment(
        snapshot({**defaults(), "manual_routing_updates": False}), {})
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "manual_routing_updates": "yes"})


def test_background_routing_window_is_a_saved_number_of_days():
    # Source216: unset leaves the 7-day default to the fabric; 0 is a real choice and is exported.
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert "AR_HARNESS_ROUTING_UPDATE_RECENT_DAYS" not in startup_environment(snapshot(defaults()), {})
    for days in (0, 30):
        saved = normalize_settings({**defaults(), "routing_update_recent_days": days})
        assert startup_environment(snapshot(saved), {})["AR_HARNESS_ROUTING_UPDATE_RECENT_DAYS"] == str(days)
    for bad in (-1, 366, "7", True, 1.5):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), "routing_update_recent_days": bad})


def test_store_rejects_shared_provider_shortfall_before_commit(tmp_path):
    provider = "google.antigravity-cli"
    role = {**settings()["cli"]["worker"], "transport": "antigravity_cli"}
    value = {**settings(), "cli": {"worker": role, "reviewer": role},
             "background_slots": 12, "provider_limits": {provider: 12, "other": 1}}
    store = HarnessSettingsStore(tmp_path)
    with pytest.raises(ValueError, match="need 14"):
        store.save(value, expected_revision=0, command_id="shared", actor_id="operator")
    assert store.snapshot()["revision"] == 0
    from agent_rocko.harness_settings import DOCUMENT_ID, DOCUMENT_SCHEMA
    legacy = HarnessSettingsStore(tmp_path / "legacy")
    legacy.store.create(DOCUMENT_ID, value, document_schema=DOCUMENT_SCHEMA,
                        document_schema_version=1, command_id="legacy")
    inputs = resource_inputs(startup_environment(legacy.snapshot(), {}))
    assert inputs["phase_provider_ids"] == dict.fromkeys(("worker", "reviewer", "chat"), provider)
    assert legacy.snapshot()["settings"] == value
    value["provider_limits"][provider] = 14
    saved = store.save(value, expected_revision=0, command_id="shared", actor_id="operator")
    assert HarnessSettingsStore(tmp_path).snapshot() == saved
    assert saved["settings"] == value


def test_preview_checks_inherited_routes_without_resource_file(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_GLOBAL_RESOURCE_CONFIG", raising=False)
    for role in ("WORKER", "REVIEWER"):
        monkeypatch.setenv(f"AR_HARNESS_{role}_TRANSPORT", "antigravity_cli")
    value = {**defaults(), "background_slots": 12, "provider_limits": {"google.antigravity-cli": 12}}
    with pytest.raises(ValueError, match="need 14"):
        manager(tmp_path).settings_preview({"revision": 1, "sha256": "", "settings": value})
