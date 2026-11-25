import json
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from unittest.mock import Mock

import pytest

from agent_rocko import product_resource_policy as policy
from agent_rocko.global_resource_broker import GlobalResourceBroker
from tests.packaging.test_configure_resources import _module, _request


GIB = 1024**3
SMALL = policy.ProductHostCapacity(4_000, 8 * GIB, 128)
LARGE = policy.ProductHostCapacity(32_000, 64 * GIB, 256, {"GPU-a": 24 * GIB})
ROUTES = {
    "phase_provider_ids": {
        "chat": "openai.codex-cli",
        "worker": "openai.codex-cli",
        "reviewer": "xai.grok-cli",
    },
    "pool_provider_slots": {"pool.example": 3},
}


@pytest.fixture
def startup(tmp_path, monkeypatch):
    module = _module()
    output, database = tmp_path / "config.json", tmp_path / "global.sqlite3"
    observation = Mock()
    monkeypatch.setattr(module, "observe_product_host_capacity", observation)
    monkeypatch.setattr(policy, "observe_host_capacity_strictly", observation)

    def first_start(capacity, **routes):
        observation.return_value = capacity
        status, first = module.configure(output, database=database, **routes)
        assert status == "created"
        broker = GlobalResourceBroker(database, first.budget, broker_id=first.broker_id)
        return first, broker

    return module, output, database, observation, first_start


@pytest.mark.parametrize(
    "first, second, routes",
    [
        (SMALL, LARGE, ROUTES),
        (LARGE, SMALL, ROUTES),
        (SMALL, replace(SMALL, cpu_millicores=8_000), {}),
        (SMALL, replace(SMALL, ram_bytes=16 * GIB), {}),
        (LARGE, replace(LARGE, vram_bytes_by_device={"GPU-a": 32 * GIB}), ROUTES),
        (LARGE, replace(LARGE, vram_bytes_by_device={"GPU-a": 24 * GIB, "GPU-b": 8 * GIB}), ROUTES),
    ],
    ids=["larger-host", "smaller-host", "cpu", "memory", "gpu-memory", "another-gpu"],
)
def test_idle_start_updates_hardware_budget_and_same_host_keeps_exact_bytes(startup, first, second, routes, capsys):
    module, output, database, observation, first_start = startup
    initial, _ = first_start(first, **routes)
    observation.return_value = second
    status, followed = module.configure(output, database=database, **routes)
    assert status == "reconciled"
    assert followed.host_capacity == second
    log, = capsys.readouterr().err.splitlines()
    assert "recomputed for a changed machine" in log
    assert json.dumps(first.as_dict(), sort_keys=True) in log
    assert json.dumps(second.as_dict(), sort_keys=True) in log
    assert followed.budget.total.ram_bytes == second.ram_bytes * 3 // 4
    assert followed.budget.total.cpu_millicores == second.cpu_millicores * 9 // 10
    assert followed.budget.total.vram_bytes_by_device == {
        gpu: size - policy.PRODUCT_GPU_SAFETY_RESERVE_BYTES
        for gpu, size in second.vram_bytes_by_device.items()
    }
    assert followed.budget.total.provider_slots_by_provider == initial.budget.total.provider_slots_by_provider
    with closing(sqlite3.connect(database)) as connection:
        saved = json.loads(connection.execute("SELECT budget_json FROM global_resource_meta").fetchone()[0])
    assert saved == followed.budget.as_dict()
    GlobalResourceBroker(database, followed.budget, broker_id=followed.broker_id)

    before = output.read_bytes(), output.stat().st_mtime_ns, database.read_bytes()
    assert module.configure(output, database=database, **routes) == ("reused", followed)
    assert (output.read_bytes(), output.stat().st_mtime_ns, database.read_bytes()) == before


def test_database_with_owned_work_defers_the_host_change(startup, capsys):
    module, output, database, observation, first_start = startup
    initial, broker = first_start(SMALL, **ROUTES)
    assert broker.admit(_request("left-by-a-crash"), now_ns=time.time_ns()).admitted
    before = output.read_bytes(), database.read_bytes()
    observation.return_value = LARGE
    assert module.configure(output, database=database, **ROUTES) == ("reused", initial)
    assert (output.read_bytes(), database.read_bytes()) == before
    assert "deferred while the resource database owns work" in capsys.readouterr().err


@pytest.mark.parametrize("has_record", [False, True], ids=["legacy-file", "recorded-host"])
@pytest.mark.parametrize("cap", ["process_slots", "vram_bytes_by_device"])
def test_hand_edited_cap_survives_on_the_same_host(startup, has_record, cap):
    module, output, database, observation, first_start = startup
    host = replace(LARGE, process_slots=128)
    initial, _ = first_start(host, **ROUTES)
    value = initial.as_dict()
    value["budget"]["total"][cap] = 64 if cap == "process_slots" else {"GPU-a": 12 * GIB}
    if not has_record:
        del value["host_capacity"]
    before = json.dumps(value).encode()
    output.write_bytes(before)
    observation.reset_mock()
    status, kept = module.configure(output, database=database, **ROUTES)
    assert status == ("reused" if has_record else "reconciled")
    assert kept.host_capacity == host
    saved = json.loads(output.read_bytes())
    assert saved.pop("host_capacity") == {**host.as_dict(), "budget_computed": has_record}
    assert saved == {name: item for name, item in value.items() if name != "host_capacity"}
    if has_record:
        assert output.read_bytes() == before
    first_saved = output.read_bytes()
    assert module.configure(output, database=database, **ROUTES) == ("reused", kept)
    assert output.read_bytes() == first_saved


def test_migrating_a_moved_legacy_file_records_only_the_new_observation(startup):
    module, output, database, observation, first_start = startup
    initial, _ = first_start(SMALL)
    legacy = initial.as_dict()
    del legacy["host_capacity"]
    output.write_text(json.dumps(legacy), encoding="utf-8")
    observation.return_value = LARGE
    before_db = database.read_bytes()
    status, seeded = module.configure(output, database=database)
    assert status == "reconciled"
    assert seeded.host_capacity == LARGE
    assert not seeded.host_budget_computed
    saved = json.loads(output.read_bytes())
    del saved["host_capacity"]
    assert saved == legacy
    assert database.read_bytes() == before_db

    observation.return_value = replace(LARGE, ram_bytes=80 * GIB)
    status, followed = module.configure(output, database=database)
    assert status == "reconciled"
    assert followed.budget.total.process_slots == LARGE.process_slots
    assert followed.budget.total.ram_bytes == 60 * GIB


def test_changed_host_keeps_lower_caps_with_a_computed_baseline(startup):
    module, output, database, observation, first_start = startup
    initial, _ = first_start(LARGE, **ROUTES)
    edited = initial.as_dict()
    edited["budget"]["total"]["ram_bytes"] = 20 * GIB
    edited["budget"]["total"]["process_slots"] = 64
    edited["budget"]["total"]["vram_bytes_by_device"]["GPU-a"] = 12 * GIB
    edited["phase_resources"]["worker"]["cpu_millicores"] = 400
    output.write_text(json.dumps(edited), encoding="utf-8")
    observation.return_value = replace(LARGE, ram_bytes=256 * GIB, vram_bytes_by_device={"GPU-a": 32 * GIB})
    status, followed = module.configure(output, database=database, **ROUTES)
    assert status == "reconciled"
    assert followed.budget.total.ram_bytes == 20 * GIB
    assert followed.budget.total.process_slots == 64
    assert followed.budget.total.vram_bytes_by_device == {"GPU-a": 12 * GIB}
    assert followed.phase_resources["worker"].cpu_millicores == 400


def test_unreadable_host_warns_and_keeps_the_saved_budget(startup, capsys):
    module, output, database, observation, first_start = startup
    initial, _ = first_start(LARGE, **ROUTES)
    before = output.read_bytes(), database.read_bytes()
    observation.side_effect = OSError("probe failed")
    assert module.configure(output, database=database, **ROUTES) == ("reused", initial)
    assert (output.read_bytes(), database.read_bytes()) == before
    log = capsys.readouterr().err
    assert "Host capacity could not be determined" in log
    assert "Keeping the saved resource budget" in log


@pytest.mark.parametrize(
    "record, budget",
    [(None, LARGE), (LARGE, replace(LARGE, vram_bytes_by_device={})), (LARGE, LARGE)],
    ids=["legacy-gpu-budget", "gpu-in-record-only", "gpu-in-both"],
)
@pytest.mark.parametrize("failure", [FileNotFoundError, RuntimeError], ids=["tool-missing", "driver-failed"])
def test_unavailable_nvidia_inventory_never_persists_zero_gpus(
    tmp_path, monkeypatch, capsys, record, budget, failure,
):
    module = _module()
    output, database = tmp_path / "config.json", tmp_path / "global.sqlite3"
    saved = replace(
        policy.build_default_product_resource_configuration(budget).with_server_provider_routes(),
        host_capacity=record,
        host_budget_computed=record is not None,
    )
    output.write_bytes(saved.to_json())
    GlobalResourceBroker(database, saved.budget, broker_id=saved.broker_id)
    before = output.read_bytes(), database.read_bytes()
    observe = policy.observe_product_host_capacity
    monkeypatch.setattr(policy, "observe_product_host_capacity", lambda **kw: observe(cgroup_root=tmp_path, **kw))
    monkeypatch.setattr(policy.os, "sched_getaffinity", lambda _: range(32), raising=False)
    monkeypatch.setattr(
        policy.os, "sysconf", lambda name: 4096 if name == "SC_PAGE_SIZE" else 64 * GIB // 4096,
        raising=False,
    )
    probe = Mock(side_effect=failure("GPU query unavailable"))
    monkeypatch.setattr(policy, "observe_nvidia_devices", probe)
    assert module.configure(output, database=database, pool_provider_slots={"pending-route": 3}) == ("reused", saved)
    assert (output.read_bytes(), database.read_bytes()) == before
    probe.assert_called_once_with()
    assert "Keeping the saved resource budget" in capsys.readouterr().err

    if record is not None:
        probe.side_effect = None
        probe.return_value = []
        status, removed = module.configure(output, database=database)
        assert status == "reconciled"
        assert removed.budget.total.vram_bytes_by_device == {}
        assert removed.host_capacity.vram_bytes_by_device == {}


def test_first_start_builds_from_observed_capacity(startup):
    _, _, _, observation, first_start = startup
    created, _ = first_start(LARGE)
    assert created.budget.total.ram_bytes == LARGE.ram_bytes * 3 // 4
    assert set(created.budget.total.vram_bytes_by_device) == set(LARGE.vram_bytes_by_device)
    observation.assert_called_once_with()


def test_saved_configuration_follows_the_host_before_the_database_exists(startup):
    module, output, database, observation, _ = startup
    observation.return_value = SMALL
    module.configure(output, database=database)
    observation.return_value = LARGE
    status, followed = module.configure(output, database=database)
    assert status == "reconciled"
    assert followed.budget.total.ram_bytes == LARGE.ram_bytes * 3 // 4
    assert not database.exists()


def test_strict_observation_refuses_an_unreadable_memory_limit(tmp_path, monkeypatch):
    (tmp_path / "memory.max").mkdir()
    monkeypatch.setattr(policy.os, "sysconf", lambda _: 4096, raising=False)
    with pytest.raises(OSError):
        policy.observe_product_host_capacity(cgroup_root=tmp_path, strict_limits=True)
