"""Transactional optional-component execution and recovery contracts."""

from __future__ import annotations

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jsonschema
import pytest

from agent_rocko.component_transaction import (
    ComponentDriverError,
    ComponentPlanRejectedError,
    ComponentTransactionError,
    ComponentTransactionExecutor,
    ManagedTreeInstallDriver,
    validate_component_transaction,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
    OptionalComponentStateError,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)


ROOT = Path(__file__).resolve().parents[2]
TRANSACTION_SCHEMA_PATH = (
    ROOT / "contracts/product/optional-component-transaction.schema.json"
)


def _catalog_with_qualified(*entry_ids: str) -> dict:
    catalog = copy.deepcopy(load_optional_component_catalog())
    selected = set(entry_ids)
    for entry in [
        *catalog["shared_dependency_groups"],
        *catalog["components"],
    ]:
        if entry["id"] not in selected:
            continue
        target = entry["target"]
        target["qualification_status"] = "qualified"
        if target["version"] is None and target["ref"] is None:
            target["version"] = f"qualified-{entry['id']}"
    return validate_optional_component_catalog(catalog)


def _entry(catalog: dict, entry_id: str) -> dict:
    for collection in ("shared_dependency_groups", "components"):
        for item in catalog[collection]:
            if item["id"] == entry_id:
                return item
    raise KeyError(entry_id)


def _source(tmp_path: Path, name: str, content: str = "new") -> Path:
    source = tmp_path / "sources" / name
    source.mkdir(parents=True)
    (source / "payload.txt").write_text(content, encoding="utf-8")
    return source


def _runtime(
    tmp_path: Path,
    catalog: dict,
    drivers: dict,
) -> tuple[
    OptionalComponentStateAuthority, OperationDebugLog, ComponentTransactionExecutor
]:
    operation_log = OperationDebugLog(tmp_path / "logs")
    authority = OptionalComponentStateAuthority(
        tmp_path / "state", catalog=catalog, operation_log=operation_log
    )
    executor = ComponentTransactionExecutor(
        state_authority=authority,
        operation_log=operation_log,
        drivers=drivers,
    )
    return authority, operation_log, executor


def test_plan_digest_is_deterministic_and_binds_every_reviewed_field():
    catalog = _catalog_with_qualified("cli.codex")
    planner = OptionalComponentPlanner(catalog)
    first = planner.plan(["cli.codex"])
    second = planner.plan(["cli.codex"])
    assert first["plan_digest"] == second["plan_digest"]
    assert first["plan_digest"].startswith("sha256:")

    tampered = copy.deepcopy(first)
    tampered["components"][0]["target"]["version"] = "unreviewed"
    with pytest.raises(ComponentPlanRejectedError, match="digest"):
        ComponentTransactionExecutor._verified_plan_digest(tampered)


def test_successful_multi_step_install_commits_state_once_and_finishes_journal(
    tmp_path,
):
    catalog = _catalog_with_qualified(
        "inference.vllm",
        "python.accelerated-inference",
        "python.vllm-runtime",
    )
    install_root = tmp_path / "installed"
    accelerated_source = _source(tmp_path, "accelerated", "shared")
    runtime_source = _source(tmp_path, "vllm-runtime", "vllm-root")
    component_source = _source(tmp_path, "vllm", "engine")
    accelerated_driver = ManagedTreeInstallDriver(
        driver_key="dependency_group:python.accelerated-inference",
        install_root=install_root,
        sources={"python.accelerated-inference": accelerated_source},
    )
    runtime_driver = ManagedTreeInstallDriver(
        driver_key="dependency_group:python.vllm-runtime",
        install_root=install_root,
        sources={"python.vllm-runtime": runtime_source},
    )
    component_driver = ManagedTreeInstallDriver(
        driver_key="component:inference.vllm",
        install_root=install_root,
        sources={"inference.vllm": component_source},
    )
    authority, operation_log, executor = _runtime(
        tmp_path,
        catalog,
        {
            accelerated_driver.driver_key: accelerated_driver,
            runtime_driver.driver_key: runtime_driver,
            component_driver.driver_key: component_driver,
        },
    )
    plan = OptionalComponentPlanner(catalog).plan(
        ["inference.vllm"], expensive_work_confirmed=True
    )
    result = executor.execute(plan, operation_id="op-install-vllm")

    assert result["status"] == "installed"
    assert result["state_revision"] == 1
    assert result["installed_components"] == ["inference.vllm"]
    assert result["installed_dependency_groups"] == [
        "python.accelerated-inference",
        "python.vllm-runtime",
    ]
    assert (install_root / "components/inference.vllm/payload.txt").read_text(
        encoding="utf-8"
    ) == "engine"
    assert (
        install_root / "dependency-groups/python.accelerated-inference/payload.txt"
    ).read_text(encoding="utf-8") == "shared"
    assert (
        install_root / "dependency-groups/python.vllm-runtime/payload.txt"
    ).read_text(encoding="utf-8") == "vllm-root"

    state = authority.load()
    assert state["revision"] == 1
    assert state["components"]["inference.vllm"]["installed_version"] == _entry(catalog, "inference.vllm")["target"]["version"]
    assert (
        state["shared_dependency_groups"]["python.accelerated-inference"]["status"]
        == "installed"
    )
    assert state["shared_dependency_groups"]["python.vllm-runtime"]["status"] == (
        "installed"
    )
    journal = executor.journals.load(result["transaction_id"])
    assert journal["phase"] == "completed"
    assert journal["recovery_outcome"] == "committed"
    assert all(step["status"] == "cleaned" for step in journal["steps"])
    jsonschema.Draft202012Validator(
        json.loads(TRANSACTION_SCHEMA_PATH.read_text(encoding="utf-8"))
    ).validate(journal)
    assert validate_component_transaction(journal) == journal

    event_types = {item["event_type"] for item in operation_log.tail(limit=30)}
    assert "components.transaction.execute.started" in event_types
    assert "components.transaction.step.prepared" in event_types
    assert "components.transaction.step.committed" in event_types
    assert "components.state.transaction.completed" in event_types
    assert "components.transaction.execute.completed" in event_types
    assert not (
        install_root / ".component-transactions" / result["transaction_id"]
    ).exists()
    assert not (tmp_path / "state" / ".venv").exists()


def test_stale_plan_is_rejected_before_a_second_driver_call(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    source = _source(tmp_path, "codex")
    driver = ManagedTreeInstallDriver(
        driver_key="component:cli.codex",
        install_root=tmp_path / "installed",
        sources={"cli.codex": source},
    )
    authority, _log, executor = _runtime(tmp_path, catalog, {driver.driver_key: driver})
    planner = OptionalComponentPlanner(catalog)
    stale = planner.plan(["cli.codex"])
    executor.execute(stale, operation_id="op-codex-first")

    with pytest.raises(ComponentPlanRejectedError, match="stale"):
        executor.execute(stale, operation_id="op-codex-stale")
    assert authority.load()["revision"] == 1

    current = planner.plan(["cli.codex"], state=authority.load())
    no_change = executor.execute(current, operation_id="op-codex-no-change")
    assert no_change["status"] == "no_changes"
    assert no_change["state_revision"] == 1


def test_unqualified_and_unconfirmed_plans_are_refused_without_a_journal(tmp_path):
    real_catalog = load_optional_component_catalog()
    _entry(real_catalog, 'inference.llama-cpp.stock')['target']['qualification_status'] = 'pending_ar_qualification'
    source = _source(tmp_path, "llama-cpp-stock")
    driver = ManagedTreeInstallDriver(
        driver_key="component:inference.llama-cpp.stock",
        install_root=tmp_path / "installed",
        sources={"inference.llama-cpp.stock": source},
    )
    authority, _log, executor = _runtime(
        tmp_path, real_catalog, {driver.driver_key: driver}
    )
    blocked = OptionalComponentPlanner(real_catalog).plan(
        ["inference.llama-cpp.stock"], expensive_work_confirmed=True
    )
    with pytest.raises(ComponentPlanRejectedError, match="blocked"):
        executor.execute(blocked, operation_id="op-blocked-vllm")
    assert authority.load()["revision"] == 0
    assert executor.journals.list() == []

    catalog = _catalog_with_qualified(
        "inference.vllm",
        "python.accelerated-inference",
        "python.vllm-runtime",
    )
    authority = OptionalComponentStateAuthority(tmp_path / "state-2", catalog=catalog)
    operation_log = OperationDebugLog(tmp_path / "logs-2")
    executor = ComponentTransactionExecutor(
        state_authority=authority,
        operation_log=operation_log,
        drivers={},
    )
    unconfirmed = OptionalComponentPlanner(catalog).plan(["inference.vllm"])
    with pytest.raises(ComponentPlanRejectedError, match="blocked"):
        executor.execute(unconfirmed, operation_id="op-unconfirmed-vllm")
    assert executor.journals.list() == []


class _FailCommittedVerificationDriver(ManagedTreeInstallDriver):
    def verify_committed(self, receipt):
        super().verify_committed(receipt)
        raise ComponentDriverError(
            "post-commit verification failed token=private-value"
        )


def test_post_commit_failure_restores_previous_tree_and_leaves_state_unchanged(
    tmp_path,
):
    catalog = _catalog_with_qualified("cli.codex")
    source = _source(tmp_path, "codex", "new")
    install_root = tmp_path / "installed"
    previous = install_root / "components/cli.codex"
    previous.mkdir(parents=True)
    (previous / "payload.txt").write_text("old", encoding="utf-8")
    driver = _FailCommittedVerificationDriver(
        driver_key="component:cli.codex",
        install_root=install_root,
        sources={"cli.codex": source},
    )
    authority, operation_log, executor = _runtime(
        tmp_path, catalog, {driver.driver_key: driver}
    )
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])

    with pytest.raises(ComponentTransactionError, match="rolled back"):
        executor.execute(plan, operation_id="op-codex-rollback")
    assert (previous / "payload.txt").read_text(encoding="utf-8") == "old"
    assert authority.load()["revision"] == 0
    journals = executor.journals.list()
    assert len(journals) == 1
    assert journals[0]["phase"] == "rolled_back"
    assert "private-value" not in json.dumps(journals[0])
    assert "[REDACTED]" in journals[0]["error"]
    assert "private-value" not in operation_log.path.read_text(encoding="utf-8")


def test_multi_step_failure_rolls_back_every_already_committed_tree(tmp_path):
    catalog = _catalog_with_qualified(
        "inference.vllm",
        "python.accelerated-inference",
        "python.vllm-runtime",
    )
    install_root = tmp_path / "installed"
    prior_group = install_root / "dependency-groups/python.accelerated-inference"
    prior_runtime = install_root / "dependency-groups/python.vllm-runtime"
    prior_component = install_root / "components/inference.vllm"
    prior_group.mkdir(parents=True)
    prior_runtime.mkdir(parents=True)
    prior_component.mkdir(parents=True)
    (prior_group / "payload.txt").write_text("old-group", encoding="utf-8")
    (prior_runtime / "payload.txt").write_text("old-runtime", encoding="utf-8")
    (prior_component / "payload.txt").write_text("old-component", encoding="utf-8")
    group_source = _source(tmp_path, "accelerated", "new-group")
    runtime_source = _source(tmp_path, "vllm-runtime", "new-runtime")
    component_source = _source(tmp_path, "vllm", "new-component")
    group_driver = ManagedTreeInstallDriver(
        driver_key="dependency_group:python.accelerated-inference",
        install_root=install_root,
        sources={"python.accelerated-inference": group_source},
    )
    runtime_driver = ManagedTreeInstallDriver(
        driver_key="dependency_group:python.vllm-runtime",
        install_root=install_root,
        sources={"python.vllm-runtime": runtime_source},
    )
    component_driver = _FailCommittedVerificationDriver(
        driver_key="component:inference.vllm",
        install_root=install_root,
        sources={"inference.vllm": component_source},
    )
    authority, _log, executor = _runtime(
        tmp_path,
        catalog,
        {
            group_driver.driver_key: group_driver,
            runtime_driver.driver_key: runtime_driver,
            component_driver.driver_key: component_driver,
        },
    )
    plan = OptionalComponentPlanner(catalog).plan(
        ["inference.vllm"], expensive_work_confirmed=True
    )
    with pytest.raises(ComponentTransactionError, match="rolled back"):
        executor.execute(plan, operation_id="op-multi-step-rollback")

    assert (prior_group / "payload.txt").read_text(encoding="utf-8") == "old-group"
    assert (prior_runtime / "payload.txt").read_text(encoding="utf-8") == (
        "old-runtime"
    )
    assert (prior_component / "payload.txt").read_text(
        encoding="utf-8"
    ) == "old-component"
    assert authority.load()["revision"] == 0
    assert executor.journals.list()[0]["phase"] == "rolled_back"


class _FailBeforePrepareDriver(ManagedTreeInstallDriver):
    def prepare(self, receipt):
        raise ComponentDriverError("prepare refused")


def test_prepare_failure_never_deletes_an_existing_unmodified_target(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    source = _source(tmp_path, "codex", "new")
    install_root = tmp_path / "installed"
    previous = install_root / "components/cli.codex"
    previous.mkdir(parents=True)
    (previous / "payload.txt").write_text("old", encoding="utf-8")
    driver = _FailBeforePrepareDriver(
        driver_key="component:cli.codex",
        install_root=install_root,
        sources={"cli.codex": source},
    )
    authority, _log, executor = _runtime(tmp_path, catalog, {driver.driver_key: driver})
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])
    with pytest.raises(ComponentTransactionError, match="rolled back"):
        executor.execute(plan, operation_id="op-prepare-failure")
    assert (previous / "payload.txt").read_text(encoding="utf-8") == "old"
    assert authority.load()["revision"] == 0


class _StateRaceDriver(ManagedTreeInstallDriver):
    def __init__(self, *, authority, **kwargs):
        super().__init__(**kwargs)
        self.authority = authority
        self.injected = False

    def verify_committed(self, receipt):
        super().verify_committed(receipt)
        if not self.injected:
            self.injected = True
            self.authority.record_component_state(
                "cli.grok",
                status="installing",
                expected_revision=0,
                operation_id="op-racing-state",
            )


def test_state_cas_race_after_file_commit_forces_filesystem_rollback(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog)
    operation_log = OperationDebugLog(tmp_path / "logs")
    source = _source(tmp_path, "codex")
    install_root = tmp_path / "installed"
    driver = _StateRaceDriver(
        authority=authority,
        driver_key="component:cli.codex",
        install_root=install_root,
        sources={"cli.codex": source},
    )
    executor = ComponentTransactionExecutor(
        state_authority=authority,
        operation_log=operation_log,
        drivers={driver.driver_key: driver},
    )
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])

    with pytest.raises(ComponentTransactionError, match="rolled back"):
        executor.execute(plan, operation_id="op-codex-cas-race")
    assert not (install_root / "components/cli.codex").exists()
    state = authority.load()
    assert state["revision"] == 1
    assert state["components"]["cli.grok"]["status"] == "installing"
    assert "cli.codex" not in state["components"]


class _InterruptAfterCommitDriver(ManagedTreeInstallDriver):
    def commit(self, receipt):
        super().commit(receipt)
        raise KeyboardInterrupt("simulated process termination")


def test_restart_recovery_rolls_back_interruption_before_state_commit(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    source = _source(tmp_path, "codex")
    install_root = tmp_path / "installed"
    crashing = _InterruptAfterCommitDriver(
        driver_key="component:cli.codex",
        install_root=install_root,
        sources={"cli.codex": source},
    )
    authority, operation_log, executor = _runtime(
        tmp_path, catalog, {crashing.driver_key: crashing}
    )
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])
    with pytest.raises(KeyboardInterrupt):
        executor.execute(plan, operation_id="op-codex-interrupted")

    assert (install_root / "components/cli.codex/payload.txt").is_file()
    assert authority.load()["revision"] == 0
    assert executor.journals.list()[0]["phase"] == "committing"

    recovery_driver = ManagedTreeInstallDriver(
        driver_key="component:cli.codex",
        install_root=install_root,
        sources={"cli.codex": source},
    )
    restarted = ComponentTransactionExecutor(
        state_authority=authority,
        operation_log=operation_log,
        drivers={recovery_driver.driver_key: recovery_driver},
    )
    outcomes = restarted.recover_incomplete()
    assert outcomes[0]["outcome"] == "rolled_back_after_restart"
    assert not (install_root / "components/cli.codex").exists()
    assert restarted.journals.list()[0]["phase"] == "rolled_back"


class _InterruptDuringCleanupDriver(ManagedTreeInstallDriver):
    def cleanup(self, receipt):
        raise KeyboardInterrupt("simulated termination after state commit")


def test_restart_recovery_finishes_cleanup_after_atomic_state_commit(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    source = _source(tmp_path, "codex")
    install_root = tmp_path / "installed"
    crashing = _InterruptDuringCleanupDriver(
        driver_key="component:cli.codex",
        install_root=install_root,
        sources={"cli.codex": source},
    )
    authority, operation_log, executor = _runtime(
        tmp_path, catalog, {crashing.driver_key: crashing}
    )
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])
    with pytest.raises(KeyboardInterrupt):
        executor.execute(plan, operation_id="op-codex-post-state")

    state = authority.load()
    assert state["revision"] == 1
    assert state["components"]["cli.codex"]["status"] == "installed"
    assert executor.journals.list()[0]["phase"] == "state_committed"

    recovery_driver = ManagedTreeInstallDriver(
        driver_key="component:cli.codex",
        install_root=install_root,
        sources={"cli.codex": source},
    )
    restarted = ComponentTransactionExecutor(
        state_authority=authority,
        operation_log=operation_log,
        drivers={recovery_driver.driver_key: recovery_driver},
    )
    outcomes = restarted.recover_incomplete()
    assert outcomes[0]["outcome"] == "committed_after_restart"
    assert restarted.journals.list()[0]["phase"] == "completed"
    assert (install_root / "components/cli.codex/payload.txt").is_file()


def test_unknown_driver_is_rejected_before_journal_or_install_root(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    authority, _log, executor = _runtime(tmp_path, catalog, {})
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])
    with pytest.raises(ComponentPlanRejectedError, match="no reviewed install driver"):
        executor.execute(plan, operation_id="op-no-driver")
    assert authority.load()["revision"] == 0
    assert executor.journals.list() == []


def test_concurrent_execution_of_one_reviewed_revision_commits_once(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    source = _source(tmp_path, "codex")
    driver = ManagedTreeInstallDriver(
        driver_key="component:cli.codex",
        install_root=tmp_path / "installed",
        sources={"cli.codex": source},
    )
    authority, _log, executor = _runtime(tmp_path, catalog, {driver.driver_key: driver})
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])

    def execute(index: int):
        try:
            return executor.execute(plan, operation_id=f"op-concurrent-{index}")
        except ComponentPlanRejectedError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(execute, (1, 2)))
    assert sum(isinstance(item, ComponentPlanRejectedError) for item in results) == 1
    assert (
        sum(
            isinstance(item, dict) and item["status"] == "installed" for item in results
        )
        == 1
    )
    assert authority.load()["revision"] == 1


def test_operation_id_cannot_be_reused_for_another_transaction(tmp_path):
    catalog = _catalog_with_qualified("cli.codex")
    source = _source(tmp_path, "codex")
    driver = ManagedTreeInstallDriver(
        driver_key="component:cli.codex",
        install_root=tmp_path / "installed",
        sources={"cli.codex": source},
    )
    authority, _log, executor = _runtime(tmp_path, catalog, {driver.driver_key: driver})
    first = OptionalComponentPlanner(catalog).plan(["cli.codex"])
    executor.execute(first, operation_id="op-one-identity")
    current = OptionalComponentPlanner(catalog).plan(
        ["cli.codex"], state=authority.load()
    )
    with pytest.raises(ComponentPlanRejectedError, match="operation_id"):
        executor.execute(current, operation_id="op-one-identity")


def test_managed_tree_driver_rejects_symlink_sources_when_supported(tmp_path):
    source = _source(tmp_path, "codex")
    link = source / "link.txt"
    try:
        link.symlink_to(source / "payload.txt")
    except OSError:
        pytest.skip("symlink creation is unavailable")
    catalog = _catalog_with_qualified("cli.codex")
    driver = ManagedTreeInstallDriver(
        driver_key="component:cli.codex",
        install_root=tmp_path / "installed",
        sources={"cli.codex": source},
    )
    authority, _log, executor = _runtime(tmp_path, catalog, {driver.driver_key: driver})
    plan = OptionalComponentPlanner(catalog).plan(["cli.codex"])
    with pytest.raises(ComponentTransactionError, match="rolled back"):
        executor.execute(plan, operation_id="op-symlink-source")
    assert authority.load()["revision"] == 0
    assert executor.journals.list()[0]["phase"] == "rolled_back"


def test_batch_state_commit_rejects_unqualified_or_wrong_targets(tmp_path):
    catalog = load_optional_component_catalog()
    _entry(catalog, 'cli.grok')['target']['qualification_status'] = 'pending_ar_qualification'
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog)
    with pytest.raises(OptionalComponentStateError, match="not qualified"):
        authority.apply_install_transaction(
            expected_revision=0,
            operation_id="op-unqualified",
            component_updates={
                "cli.grok": {
                    "installed_version": None,
                    "installed_ref": None,
                    "shared_dependency_groups": [],
                }
            },
            dependency_group_updates={},
        )

    catalog = _catalog_with_qualified("cli.codex")
    authority = OptionalComponentStateAuthority(tmp_path / "state-2", catalog=catalog)
    with pytest.raises(OptionalComponentStateError, match="differs from the catalog"):
        authority.apply_install_transaction(
            expected_revision=0,
            operation_id="op-wrong-target",
            component_updates={
                "cli.codex": {
                    "installed_version": "wrong",
                    "installed_ref": None,
                    "shared_dependency_groups": [],
                }
            },
            dependency_group_updates={},
        )
