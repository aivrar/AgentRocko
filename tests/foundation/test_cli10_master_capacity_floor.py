"""CLI10: a copied-login CLI (automatic capacity start 1) that the master chat is pinned to runs at an automatic floor
of 2 (never above the provider's global slots), so one background job runs while one slot stays reserved for the
master chat; before, the job waited in MASTER_WAIT forever even with the chat idle. A saved number is never floored,
and the learned value is not changed by the floor."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_rocko.gateway_cli_routes import MASTER_WAIT, PROVIDERS, ModelRouteBusy
from agent_rocko.native_cli_account_catalog import normalize_grok_models
from .test_cap1 import Held, Log, call, owner_at, refuse, status

GROK = "model-route:cli/grok"


@pytest.fixture(autouse=True)
def no_role_roots(monkeypatch):
    for name in ("AR_HARNESS_WORKER_CLI_ROOT", "AR_HARNESS_REVIEWER_CLI_ROOT"):
        monkeypatch.delenv(name, raising=False)


def pin(owner, ref=GROK):
    owner.selection_refs = (lambda: {"rocko": ref}) if ref else (lambda: {})


def test_unpinned_copied_login_starts_at_one(tmp_path):
    owner = owner_at(tmp_path)
    pin(owner, None)
    row = status(owner, "grok")
    assert (row["capacity"], row["automatic_capacity"]) == (1, 1)


def test_pinned_copied_login_floors_at_two_and_a_background_job_runs(tmp_path):
    owner = owner_at(tmp_path, log=Log())
    pin(owner)
    row = status(owner, "grok")
    assert (row["capacity"], row["automatic_capacity"]) == (2, 2)
    held = Held(owner, "grok", 1)  # A background call takes its slot with the master chat idle: no MASTER_WAIT.
    try:
        with pytest.raises(ModelRouteBusy, match="reserved for the master chat"):
            call(owner, "grok")  # A second background call: the other slot stays the master chat's.
        master = owner.executor(GROK, owner="rocko")
        with owner.master_turn(master, "rocko"):
            assert master.execute(lambda: "master answers") == "master answers"
    finally:
        held.end()
    # The floor is not learned: nothing was written for it, and unpinned the login runs at its start again.
    pin(owner, None)
    assert status(owner, "grok")["capacity"] == 1


def test_saved_worker_without_matching_catalog_row_floors_its_login(tmp_path):
    owner = owner_at(tmp_path)
    worker = SimpleNamespace(harness_profile="worker", effort_sent="default", context_tokens=32768, timeout_seconds=180,
                             route=SimpleNamespace(provider_id=PROVIDERS["grok_cli"], model="named-worker"))
    worker.bind_mediated = lambda: worker
    owner.bind_primary(worker)
    pin(owner, "model-route:worker")

    assert status(owner, "grok")["automatic_capacity"] == 2
    assert not any(meta["primary"] for meta in owner._metadata.values())
    executor = owner.primary_executor(worker, owner="rocko")
    assert owner._master_accounts == {executor.key}
    assert owner._capacity_of(executor.row) == 2


def test_saved_legacy_default_without_catalog_alias_floors_its_login(tmp_path, monkeypatch):
    owner = owner_at(tmp_path)
    models = normalize_grok_models("Available models:\n  - grok-named")
    monkeypatch.setattr(owner.catalog, "snapshot", lambda: {"grok_cli": {"status": "available", "models": models}})
    pin(owner)

    rows = owner.route_statuses()
    assert GROK not in {row["route_ref"] for row in rows}
    assert next(row for row in rows if row["model"] == "grok-named")["automatic_capacity"] == 2
    executor = owner.request_executor(GROK, None, owner="rocko")
    assert executor.pinned and executor.row["model"] == "configured-default"
    assert owner._master_accounts == {executor.key}
    assert owner._capacity_of(executor.row) == 2


def test_floor_never_passes_the_provider_s_global_slots(tmp_path):
    broker = SimpleNamespace(budget=SimpleNamespace(total=SimpleNamespace(provider_slots_by_provider={
        "xai.grok-cli": 1, "openai.codex-cli": 2, "anthropic.claude-sdk": 1})))
    owner = owner_at(tmp_path, broker=broker, log=Log())
    pin(owner)
    assert status(owner, "grok")["capacity"] == 1


def test_a_refusal_while_pinned_lowers_the_learned_value_but_not_the_floor(tmp_path):
    owner = owner_at(tmp_path, log=Log())
    pin(owner)
    with pytest.raises(Exception):
        call(owner, "grok", refuse())
    assert status(owner, "grok")["capacity"] == 2
    assert owner._capacity_learned(next(r for r in owner._all if r["id"] == "grok")) == 1
    pin(owner, None)
    assert status(owner, "grok")["capacity"] == 1


def test_a_saved_capacity_of_one_is_never_floored_and_keeps_master_wait(tmp_path):
    owner = owner_at(tmp_path)
    pin(owner)
    owner.configure_setting({"account": "grok_cli", "capacity": 1})
    row = status(owner, "grok")
    assert (row["capacity"], row["automatic_capacity"]) == (1, None)
    with pytest.raises(ModelRouteBusy, match=MASTER_WAIT):
        call(owner, "grok")
