from __future__ import annotations

import importlib.util
import json
import sqlite3
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker, GlobalResourceBrokerConflict
from agent_rocko.global_resource_contracts import GlobalResourceRequest
from agent_rocko.resource_contracts import AdmissionClass, ResourceVector
from agent_rocko.product_resource_policy import ProductHostCapacity


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging/linux/configure_resources.py"


@pytest.fixture(autouse=True)
def _isolate_host_observation(monkeypatch):
    def unavailable(**_):
        raise OSError("host observation is outside these tests")

    monkeypatch.setattr(
        "agent_rocko.product_resource_policy.observe_host_capacity_strictly", unavailable
    )


def _module():
    specification = importlib.util.spec_from_file_location(
        "agent_rocko_test_configure_resources", SCRIPT
    )
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def _server_slots(selected):
    from agent_rocko.global_resource_configuration import DEFAULT_PROVIDER_SLOTS, SERVER_MODEL_PROVIDERS
    return {**dict.fromkeys(SERVER_MODEL_PROVIDERS, DEFAULT_PROVIDER_SLOTS), **selected}


@pytest.mark.parametrize('active', [False, True])
def test_old_generated_concurrency_upgrade_obeys_idle_database_boundary(tmp_path, active):
    from agent_rocko.product_resource_policy import _default_configuration
    module = _module()
    capacity = ProductHostCapacity(8000, 16*1024**3, 128)
    output, database = tmp_path/'config.json', tmp_path/'resources.sqlite3'
    old = _default_configuration(capacity, concurrent_chats=1).with_phase_provider_routes(
        {'chat':'deepseek','worker':'claude','reviewer':'grok'}, upgrade_generated_defaults=False)
    output.write_bytes(old.to_json())
    broker = GlobalResourceBroker(database, old.budget, broker_id=old.broker_id)
    if active:
        assert broker.admit(_request('held-old-budget'), now_ns=time.time_ns()).admitted
    before = output.read_bytes()
    with patch('agent_rocko.product_resource_policy.observe_product_host_capacity', return_value=capacity):
        if active:
            with pytest.raises(RuntimeError, match='ownership remains active'):
                module.configure(output, database=database,
                    phase_provider_ids={'chat':'deepseek','worker':'claude','reviewer':'grok'})
            assert output.read_bytes() == before
            return
        status, upgraded = module.configure(output, database=database,
            phase_provider_ids={'chat':'deepseek','worker':'claude','reviewer':'grok'})
    assert status == 'reconciled'
    assert upgraded.budget.interactive_reserve.process_slots == 2
    assert upgraded.budget.total == old.budget.total
    with sqlite3.connect(database) as connection:
        saved = json.loads(connection.execute('SELECT budget_json FROM global_resource_meta').fetchone()[0])
    assert saved == upgraded.budget.as_dict()


def test_first_start_resource_configuration_is_atomic_validated_and_reused(
    tmp_path: Path,
):
    module = _module()
    output = tmp_path / "state/resources/config.json"
    capacity = ProductHostCapacity(4_000, 8 * 1024**3, 64)

    with patch.object(module, "observe_product_host_capacity", return_value=capacity):
        status, created = module.configure(output)
    assert status == "created"
    assert output.is_file()
    assert created.budget.total.cpu_millicores == 3_600
    original = output.read_bytes()

    with patch.object(
        module,
        "observe_product_host_capacity",
        side_effect=AssertionError("reused config must not re-observe the host"),
    ):
        status, reused = module.configure(output)
    assert status == "reused"
    assert reused == created
    assert output.read_bytes() == original
    assert list(output.parent.glob("*.tmp")) == []


def test_model_routes_are_reconciled_into_h2_without_manual_config_edit(
    tmp_path: Path,
):
    module = _module()
    output = tmp_path / "state/resources/config.json"
    capacity = ProductHostCapacity(8_000, 16 * 1024**3, 128)

    with patch.object(module, "observe_product_host_capacity", return_value=capacity):
        status, created = module.configure(
            output,
            phase_provider_ids={
                "chat": "openai.codex-cli",
                "worker": "openai.codex-cli",
                "reviewer": "xai.grok-cli",
            },
        )
    assert status == "created"
    assert created.budget.total.provider_slots_by_provider == _server_slots({})
    assert created.budget.interactive_reserve.provider_slots_by_provider == {
        "openai.codex-cli": 1,
    }
    assert created.phase_resources["reviewer"].provider_slots_by_provider == {
        "xai.grok-cli": 1,
    }

    with patch.object(
        module,
        "observe_product_host_capacity",
        side_effect=AssertionError("route reconciliation must retain host capacity"),
    ):
        status, reconciled = module.configure(
            output,
            phase_provider_ids={
                "chat": "local.worker",
                "worker": "local.worker",
                "reviewer": "local.reviewer",
            },
        )
    assert status == "reconciled"
    assert reconciled.budget.total.provider_slots_by_provider == _server_slots({
        "local.reviewer": 8,
        "local.worker": 8,
    })
    assert all(
        "openai.codex-cli" not in vector.provider_slots_by_provider
        for vector in reconciled.phase_resources.values()
    )
    assert output.read_bytes().rstrip() == reconciled.to_json()
    assert list(output.parent.glob("*.tmp")) == []


def test_server_routes_do_not_require_a_chat_worker_or_allocate_more_host_memory(tmp_path):
    module = _module()
    output = tmp_path / "server.json"
    with patch.object(module, "observe_product_host_capacity", return_value=ProductHostCapacity(4000, 8 * 1024**3, 64)):
        _, baseline = module.configure(output)
    _, standalone = module.configure(output, pool_provider_slots={"free.example": 2})
    assert standalone.budget.total.provider_slots_by_provider == {
        **baseline.budget.total.provider_slots_by_provider, "free.example": 2}
    for dimension in ("cpu_millicores", "ram_bytes", "process_slots", "vram_bytes_by_device"):
        assert getattr(standalone.budget.total, dimension) == getattr(baseline.budget.total, dimension)
    assert standalone.budget.interactive_reserve == baseline.budget.interactive_reserve


def test_parallel_background_calls_keep_an_interactive_slot_and_host_limits(tmp_path):
    module = _module()
    output = tmp_path / "resources/config.json"
    routes = {"chat": "remote.worker", "worker": "remote.worker", "reviewer": "remote.reviewer"}
    with patch.object(module, "observe_product_host_capacity", return_value=ProductHostCapacity(8_000, 16 * 1024**3, 128)):
        _, initial = module.configure(output, phase_provider_ids=routes)
    _, parallel = module.configure(output, phase_provider_ids=routes, background_slots=2)
    assert parallel.budget.total.provider_slots_by_provider == _server_slots({"remote.worker": 3, "remote.reviewer": 8})
    assert parallel.budget.interactive_reserve.provider_slots_by_provider == {"remote.worker": 1}
    assert parallel.phase_resources == initial.phase_resources
    for name in ("cpu_millicores", "ram_bytes", "process_slots", "vram_bytes_by_device"):
        assert getattr(parallel.budget.total, name) == getattr(initial.budget.total, name)
    before = output.read_bytes()
    for invalid in (True, 0, 64, 1.5):
        with pytest.raises(ValueError, match="background_slots"):
            module.configure(output, phase_provider_ids=routes, background_slots=invalid)
        assert output.read_bytes() == before


def test_pool_providers_share_real_limits_without_changing_host_capacity(tmp_path):
    module = _module()
    output = tmp_path / "resources/config.json"
    routes = {"chat": "codex", "worker": "codex", "reviewer": "grok"}
    with patch.object(module, "observe_product_host_capacity", return_value=ProductHostCapacity(8_000, 16 * 1024**3, 128)):
        _, baseline = module.configure(output, phase_provider_ids=routes)
    _, pooled = module.configure(output, phase_provider_ids=routes,
                                 pool_provider_slots={"openrouter": 2, "lmstudio": 1, "codex": 3})
    assert dict(pooled.budget.total.provider_slots_by_provider) == _server_slots({
        "codex": 3, "grok": 8, "openrouter": 2, "lmstudio": 1})
    assert pooled.phase_resources == baseline.phase_resources
    assert pooled.budget.total.vram_bytes_by_device == baseline.budget.total.vram_bytes_by_device
    assert pooled.budget.interactive_reserve == baseline.budget.interactive_reserve
    before = output.read_bytes()
    for invalid in ({"openrouter": True}, {"openrouter": 0}, {"openrouter": 65}, {"codex": 1}):
        with pytest.raises(ValueError):
            module.configure(output, phase_provider_ids=routes, pool_provider_slots=invalid)
        assert output.read_bytes() == before


def _request(name):
    return GlobalResourceRequest(
        1, name, "workflow-history", name, "system", "test-owner",
        AdmissionClass("batch"), ResourceVector(25, 1024, 0, 0, 0, {}),
        time.time_ns(), 60 * 10**9, 100, False,
    )


def test_resource_cli_reports_monotonic_stage_timings(tmp_path, monkeypatch, capsys):
    module = _module()
    output = tmp_path / "resources/config.json"
    database = tmp_path / "resources/global.sqlite3"
    with patch.object(module, "observe_product_host_capacity",
                      return_value=ProductHostCapacity(8_000, 16 * 1024**3, 128)):
        _, configuration = module.configure(output)
    GlobalResourceBroker(database, configuration.budget,
                         broker_id=configuration.broker_id,
                         provider_quota_limits=configuration.provider_quota_limits)
    monkeypatch.setattr("sys.argv", [str(SCRIPT), "--output", str(output), "--database", str(database)])
    assert module.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "reused"
    assert result["startup_main_at_ns"] > 0
    stages = result["startup_elapsed_ms"]
    assert set(stages) == {"imports_ready", "configuration_loaded", "database_opened",
                           "integrity_checked", "configuration_verified", "configuration_ready"}
    values = [stages[name] for name in ("imports_ready", "configuration_loaded", "database_opened",
                                      "integrity_checked", "configuration_verified", "configuration_ready")]
    assert 0 <= values[0] <= values[-1] and values == sorted(values)


@pytest.mark.parametrize("change_routes", [False, True])
@pytest.mark.parametrize("table,column", [
    ("global_resource_meta", "budget_sha256"),
    ("global_provider_quota_configuration", "configuration_sha256"),
])
def test_configuration_rejects_corrupt_binding_before_reuse_or_reconciliation(
    tmp_path, change_routes, table, column,
):
    module = _module()
    output = tmp_path / "resources/config.json"
    database = tmp_path / "resources/global.sqlite3"
    with patch.object(module, "observe_product_host_capacity",
                      return_value=ProductHostCapacity(8_000, 16 * 1024**3, 128)):
        _, configuration = module.configure(output)
    GlobalResourceBroker(database, configuration.budget,
                         broker_id=configuration.broker_id,
                         provider_quota_limits=configuration.provider_quota_limits)
    with sqlite3.connect(database) as connection:
        connection.execute(f"UPDATE {table} SET {column}=? WHERE singleton=1", ("0" * 64,))
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    original_file = output.read_bytes()
    original_database = database.read_bytes()
    options = {"phase_provider_ids": {
        "chat": "openai.codex-cli", "worker": "openai.codex-cli",
        "reviewer": "xai.grok-cli",
    }} if change_routes else {}
    with pytest.raises(RuntimeError, match="resource configuration hash mismatch"):
        module.configure(output, database=database, **options)
    assert output.read_bytes() == original_file
    assert database.read_bytes() == original_database
    assert not list(output.parent.glob("*.tmp"))


def test_idle_budget_change_preserves_receipts_fencing_and_replay_guards(
    tmp_path: Path,
):
    module = _module()
    output = tmp_path / "state/resources/config.json"
    database = tmp_path / "state/resources/global.sqlite3"
    capacity = ProductHostCapacity(8_000, 16 * 1024**3, 128)

    with patch.object(module, "observe_product_host_capacity", return_value=capacity):
        _status, original = module.configure(output)
    old_broker = GlobalResourceBroker(
        database,
        original.budget,
        broker_id=original.broker_id,
        provider_quota_limits=original.provider_quota_limits,
    )
    request = _request("completed-worker")
    receipt = old_broker.admit(request, now_ns=time.time_ns()).receipt
    old_broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                       owner_instance_id="test-owner", operation_id="workflow-history",
                       now_ns=time.time_ns(), reason="test_completed")
    before = old_broker.integrity_check()

    status, reconciled = module.configure(
        output,
        phase_provider_ids={
            "chat": "xai.grok-cli",
            "worker": "xai.grok-cli",
            "reviewer": "xai.grok-cli",
        },
        database=database,
    )
    assert status == "reconciled"
    assert database.exists()
    assert not list(database.parent.glob("global.sqlite3.retired-*"))
    with sqlite3.connect(database) as connection:
        journal, = connection.execute("SELECT receipt_json FROM global_resource_reconfigurations").fetchall()
    assert json.loads(journal[0])["event_type"] == "resources.configuration.reconciled"

    broker = GlobalResourceBroker(
        database,
        reconciled.budget,
        broker_id=reconciled.broker_id,
        provider_quota_limits=reconciled.provider_quota_limits,
    )
    after = broker.integrity_check()
    assert after["active_count"] == 0
    assert after["revision"] == before["revision"]
    assert after["event_count"] == before["event_count"]
    assert broker.lease_view(receipt.lease_id).status == "released"
    assert broker.admit(request, now_ns=time.time_ns()).reason == "request_id_is_terminal"
    with pytest.raises(GlobalResourceBrokerConflict, match="configuration changed"):
        old_broker.admit(_request("stale-budget"), now_ns=time.time_ns())
    new = broker.admit(_request("new-worker"), now_ns=time.time_ns()).receipt
    assert new.fencing_token > receipt.fencing_token


@pytest.mark.parametrize("binding", ["active", "cleanup_required"])
def test_reconfiguration_refuses_live_or_uncertain_ownership(tmp_path, binding):
    module = _module()
    output = tmp_path / "config.json"
    database = tmp_path / "global.sqlite3"
    with patch.object(module, "observe_product_host_capacity", return_value=ProductHostCapacity(8000, 16 * 1024**3, 128)):
        _, config = module.configure(output)
    broker = GlobalResourceBroker(database, config.budget, broker_id=config.broker_id,
                                  provider_quota_limits=config.provider_quota_limits)
    receipt = broker.admit(_request("owned"), now_ns=time.time_ns()).receipt
    broker.bind_activity(receipt, activity_kind="remote_job", activity_id="model-job", now_ns=time.time_ns())
    if binding == "cleanup_required":
        broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
    before = output.read_bytes()
    with pytest.raises(RuntimeError, match="ownership remains active"):
        module.configure(output, database=database,
                         phase_provider_ids={"chat": "new", "worker": "new", "reviewer": "new"})
    assert output.read_bytes() == before
    assert broker.lease_view(receipt.lease_id).status == binding
    assert broker.integrity_check()["active_activity_count"] == 1


def test_configuration_file_write_failure_retries_without_history_loss(tmp_path):
    module = _module()
    output = tmp_path / "config.json"
    database = tmp_path / "global.sqlite3"
    with patch.object(module, "observe_product_host_capacity", return_value=ProductHostCapacity(8000, 16 * 1024**3, 128)):
        _, config = module.configure(output)
    GlobalResourceBroker(database, config.budget, broker_id=config.broker_id,
                         provider_quota_limits=config.provider_quota_limits)
    routes = {"chat": "new", "worker": "new", "reviewer": "new"}
    with patch.object(module, "_write_configuration", side_effect=OSError("interrupted write")):
        with pytest.raises(OSError):
            module.configure(output, database=database, phase_provider_ids=routes)
    _, final = module.configure(output, database=database, phase_provider_ids=routes)
    broker = GlobalResourceBroker(database, final.budget, broker_id=final.broker_id,
                                  provider_quota_limits=final.provider_quota_limits)
    assert broker.integrity_check()["active_count"] == 0
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM global_resource_reconfigurations").fetchone()[0] == 1


def test_startup_cache_is_connection_local_and_full_integrity_still_fails_closed(tmp_path):
    module = _module()
    output = tmp_path / "config.json"
    database = tmp_path / "global.sqlite3"
    with patch.object(module, "observe_product_host_capacity", return_value=ProductHostCapacity(8000, 16 * 1024**3, 128)):
        _, config = module.configure(output)
    GlobalResourceBroker(database, config.budget, broker_id=config.broker_id,
                         provider_quota_limits=config.provider_quota_limits)
    connect = sqlite3.connect
    queries = []

    def traced_connect(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(queries.append)
        return connection

    before = database.read_bytes()
    with patch.object(module.sqlite3, "connect", side_effect=traced_connect):
        status, _ = module.configure(output, database=database)
    assert status == "reused"
    assert database.read_bytes() == before
    assert "PRAGMA cache_size=-32768" in queries
    # A clean journal with verified configuration hashes skips the page scan;
    # a forced or hot-journal start still runs it (covered below and in Wave 5).
    assert "PRAGMA quick_check(1)" not in queries
    assert "PRAGMA synchronous=FULL" in queries
    with connect(database) as connection:
        assert connection.execute("PRAGMA cache_size").fetchone()[0] != -32768
        # SQLite can write a CHECK violation only with enforcement explicitly
        # disabled. The startup quick_check must still find it.
        connection.execute("CREATE TABLE integrity_fixture (value INTEGER CHECK(value > 0))")
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute("INSERT INTO integrity_fixture VALUES(-1)")
    original = output.read_bytes()
    with pytest.raises(RuntimeError, match="integrity check failed"):
        module.configure(output, database=database, force_integrity_check=True)
    assert output.read_bytes() == original


@pytest.mark.parametrize('invalid_database', [False, True])
def test_startup_progress_survives_failure_without_polluting_result_json(
    tmp_path, monkeypatch, capsys, invalid_database,
):
    module = _module()
    output = tmp_path / 'config.json'
    with patch.object(module, 'observe_product_host_capacity',
                      return_value=ProductHostCapacity(4000, 8 * 1024**3, 64)):
        module.configure(output)
    original = output.read_bytes()
    argv = ['configure_resources.py', '--output', str(output)]
    if invalid_database:
        database = tmp_path / 'invalid.sqlite3'
        connection = sqlite3.connect(database)
        connection.execute('CREATE TABLE unrelated (value TEXT)')
        connection.close()
        argv += ['--database', str(database)]
    monkeypatch.setattr('sys.argv', argv)
    if invalid_database:
        with pytest.raises(sqlite3.OperationalError, match='no such table'):
            module.main()
    else:
        assert module.main() == 0
    captured = capsys.readouterr()
    assert '[agent-rocko-resources] stage=imports_ready' in captured.err
    assert '[agent-rocko-resources] stage=configuration_loaded' in captured.err
    if invalid_database:
        assert 'stage=database_opened' in captured.err
        assert 'stage=integrity_checked' in captured.err
        assert 'stage=configuration_ready' not in captured.err
        assert captured.out == ''
    else:
        assert 'stage=configuration_ready' in captured.err
        assert json.loads(captured.out)['status'] == 'reused'
    assert output.read_bytes() == original


@pytest.mark.parametrize("cap,expected", [(12, 12), (1, 3), (16, 16)])
def test_main_reconciles_legacy_shared_provider(tmp_path, monkeypatch, capsys, cap, expected):
    module = _module()
    provider = "google.antigravity-cli"
    output = tmp_path / "resources/config.json"
    monkeypatch.setattr(module, "observe_product_host_capacity",
                        lambda: ProductHostCapacity(8000, 16 * 1024**3, 128))
    args = [str(SCRIPT), "--output", str(output), "--background-slots", "12",
            "--pool-provider-slot", f"{provider}={cap}", "--pool-provider-slot", "other=2"]
    for phase in ("worker", "chat", "reviewer"):
        args.extend(["--phase-provider", f"{phase}={provider}"])
    monkeypatch.setattr("sys.argv", args)
    for _ in range(2):
        assert module.main() == 0
        result = json.loads(capsys.readouterr().out)
        slots = result["budget"]["total"]["provider_slots_by_provider"]
        assert slots[provider] == expected
        assert slots["other"] == 2
        assert module.GlobalResourceConfiguration.from_file(output).budget.as_dict() == result["budget"]
