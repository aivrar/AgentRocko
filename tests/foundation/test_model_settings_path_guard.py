"""setparity1: a model's settings save selects a host executable only on the person's own card, never under a
Full auto grant."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError,
)
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.harness_settings import defaults
from .test_endpoint_configuration_service import manager


FIRST = "/mnt/c/Python/python.exe"
SECOND = "/mnt/d/Python/python.exe"


GRANT = {"stream_id": "session-rocko", "event_id": "user-message-1", "event_hash": "a" * 64}


def context(*, model=False, grant=False):
    """model: a model's mediated call the person approved on its card; grant: one a Full auto grant approved."""
    local = ApplicationServiceContext("settings", ApplicationPrincipal.internal("operator", ()))
    if not model:
        return local
    value = replace(local, operation_id="settings-operation", mediated_workload_id="model-task",
                    mediated_lease_id="model-lease", mediated_fencing_token=1)
    return replace(value, task_grant=GRANT) if grant else value


def settings(path=""):
    return {**defaults(), "lm_studio": {"endpoint": "http://127.0.0.1:1234", "windows_python": path}}


def save(m, value, revision, command, *, model=False, grant=False):
    return handle_endpoint_configuration(m, context(model=model, grant=grant), {
        "action": "endpoints.harness_save", "settings": value,
        "expected_revision": revision, "command_id": command,
    })


@pytest.mark.parametrize("old,new", [
    (None, settings(FIRST)), (settings(FIRST), settings(SECOND)),
    (settings(FIRST), settings()), (settings(FIRST), defaults()),
    (settings(FIRST), {**defaults(), "lm_studio": None}),
])
def test_model_cannot_add_replace_or_clear_executable_under_a_grant_but_can_on_the_card(tmp_path, old, new):
    m = manager(tmp_path)
    if old is not None:
        save(m, old, 0, "local-path")
    before = m.harness_settings.snapshot()
    with pytest.raises(ApplicationServiceError) as caught:
        save(m, new, before["revision"], "model-path", model=True, grant=True)
    assert caught.value.status == 403
    assert caught.value.code == "models.endpoints.person_approval_required"
    assert "Windows Python executable" in str(caught.value)
    assert m.harness_settings.snapshot() == before
    carded = save(m, new, before["revision"], "card-path", model=True)  # setparity1: the person's own card.
    python = lambda value: ((value or {}).get("lm_studio") or {}).get("windows_python", "")  # noqa: E731
    assert python(carded["saved"]["settings"]) == python(new)


def test_model_can_keep_user_path_and_exact_replay_does_not_reset_later_path(tmp_path):
    m = manager(tmp_path)
    initial = save(m, settings(FIRST), 0, "local-path")
    changed = {**settings(FIRST), "model_timeout_seconds": 240}
    saved = save(m, changed, initial["saved"]["revision"], "model-limits", model=True)
    assert saved["saved"]["settings"] == changed
    assert saved["apply_mode"] == "restart_required"
    later = save(m, settings(SECOND), saved["saved"]["revision"], "local-new-path")
    assert save(m, changed, initial["saved"]["revision"], "model-limits", model=True) == saved
    assert m.harness_settings.snapshot() == later["saved"]
    with pytest.raises(ApplicationServiceError) as caught:
        save(m, settings(FIRST), initial["saved"]["revision"], "stale-model-write", model=True)
    assert caught.value.status == 409
    assert m.harness_settings.snapshot() == later["saved"]


def test_model_cannot_turn_safety_self_install_on_or_off_under_a_grant_but_the_user_can(tmp_path):
    # G1 (Source161), setparity1: under a grant Rocko's own request can't let its next safety self-build install itself.
    m = manager(tmp_path)
    before = m.harness_settings.snapshot()
    with pytest.raises(ApplicationServiceError) as caught:
        save(m, {**defaults(), "safety_self_install": True}, before["revision"], "model-safety-on", model=True,
             grant=True)
    assert caught.value.status == 403 and caught.value.code == "models.endpoints.person_approval_required"
    assert "Self-builds that change safety checks" in str(caught.value)
    assert m.harness_settings.snapshot() == before
    on = save(m, {**defaults(), "safety_self_install": True}, before["revision"], "user-safety-on")
    kept = {**defaults(), "safety_self_install": True, "model_timeout_seconds": 240}
    saved = save(m, kept, on["saved"]["revision"], "model-keeps-it", model=True)  # Other changes keep the user's choice.
    assert saved["saved"]["settings"]["safety_self_install"] is True
    with pytest.raises(ApplicationServiceError):
        save(m, {**defaults(), "model_timeout_seconds": 240}, saved["saved"]["revision"], "model-safety-off", model=True,
             grant=True)


def test_model_can_configure_lmstudio_without_selecting_an_executable(tmp_path):
    m = manager(tmp_path)
    saved = save(m, settings(), 0, "model-endpoint", model=True)
    assert saved["saved"]["settings"] == settings()
    assert m.harness_settings.snapshot() == saved["saved"]


def test_executable_guard_rechecks_after_another_writer_commits(tmp_path, monkeypatch):
    m = manager(tmp_path)
    other = manager(tmp_path)
    commit = m.harness_settings.store.save

    def concurrent_save(*args, **kwargs):
        # The request first saw revision zero, but another writer creates the
        # expected revision before this save takes the database writer lock.
        save(other, settings(FIRST), 0, "local-concurrent-path")
        return commit(*args, **kwargs)

    monkeypatch.setattr(m.harness_settings.store, "save", concurrent_save)
    with pytest.raises(ApplicationServiceError) as caught:
        save(m, settings(SECOND), 1, "model-future-revision", model=True, grant=True)
    assert caught.value.status == 403
    current = m.harness_settings.snapshot()
    assert current["revision"] == 1
    assert current["settings"] == settings(FIRST)
