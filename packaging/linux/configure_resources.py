"""Create or reconcile the portable distro's resource configuration."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from agent_rocko.global_resource_configuration import GlobalResourceConfiguration, phase_slot_requirements
from agent_rocko.product_resource_policy import (
    build_default_product_resource_configuration,
    follow_host_capacity,
    has_saved_gpu_capacity,
    observe_product_host_capacity,
)

try:  # an older installed package may not yet carry the IO default upgrade
    from agent_rocko.product_resource_policy import upgrade_generated_io_budget
except ImportError:  # pragma: no cover - exercised only by mixed-version installs
    def upgrade_generated_io_budget(configuration):
        return configuration


# Full integrity verification revisits table and index pages. The default 2 MiB
# cache churns on retained resource history, particularly on portable disks.
# This connection exists only during startup; its bounded cache is released on
# close, and neither the database nor other connections inherit the setting.
STARTUP_DATABASE_CACHE_KIB = 32 * 1024
# Set to 1 to force the page-by-page startup quick_check on every boot.
FORCE_INTEGRITY_CHECK_ENV = "AGENT_ROCKO_RESOURCE_STARTUP_QUICK_CHECK"


def _journal_is_clean(database: Path) -> bool:
    try:
        from agent_rocko.startup_database_prefetch import database_journal_is_clean
    except ImportError:  # an older installed package: keep the full check
        return False
    return database_journal_is_clean(database)


def _force_integrity_check_requested() -> bool:
    return os.environ.get(FORCE_INTEGRITY_CHECK_ENV, "").strip().lower() in {
        "1", "true", "yes", "on",
    }


class _ResourceOwnershipActive(RuntimeError):
    """A budget change was refused because the database still owns work."""


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":  # permits source-tree contract tests; distro path is Linux
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_configuration(
    output: Path,
    configuration: GlobalResourceConfiguration,
) -> None:
    payload = configuration.to_json() + b"\n"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".global-resource-config.", suffix=".tmp", dir=output.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(stat.S_IRUSR | stat.S_IWUSR)
        os.replace(temporary, output)
        _fsync_directory(output.parent)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _startup_log(message: str) -> None:
    print(f"[agent-rocko-resources] {message}", file=sys.stderr, flush=True)


def _reconcile_resource_database(
    database: Path,
    configuration: GlobalResourceConfiguration,
    *,
    host_configuration: GlobalResourceConfiguration | None = None,
    observe_stage: Callable[[str], None] | None = None,
    force_integrity_check: bool | None = None,
) -> GlobalResourceConfiguration:
    """Atomically change an idle budget while preserving all resource history.

    Retained workflows and replay guards still depend on terminal lease receipts.
    Reconfiguration must preserve those receipts, quota usage and fencing counters.
    A write transaction excludes concurrent admission; a stale broker is rejected
    by its admission-time configuration check. The audit and configuration update
    commit together, including when startup retries after a configuration-file error.
    A host change may defer to the existing binding while it still owns work.

    The page-by-page quick_check runs when the rollback journal is hot, when it
    is forced, or when the configuration binding cannot be verified. After a
    clean shutdown the SHA-256 bound configuration rows are the startup proof;
    the broker's on-demand integrity_check() still runs the full PRAGMA.
    """

    desired = host_configuration if host_configuration is not None else configuration
    database = database.resolve(strict=False)
    database.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if database.parent.is_symlink() or not database.parent.is_dir():
        raise RuntimeError("resource database parent must be a real directory")
    if not database.exists() and not database.is_symlink():
        return desired
    if database.is_symlink() or not database.is_file():
        raise RuntimeError("resource database must be a real file")

    desired_budget = _canonical_json(desired.budget.as_dict())
    desired_quota = _canonical_json(
        {
            "limits": [
                limit.as_dict()
                for limit in configuration.provider_quota_limits.values()
            ]
        }
    )
    # Decide before opening: the first read of a hot journal rolls it back.
    if force_integrity_check is None:
        force_integrity_check = _force_integrity_check_requested()
    full_check = bool(force_integrity_check) or not _journal_is_clean(database)
    connection = sqlite3.connect(
        f"{database.as_uri()}?mode=rw",
        uri=True,
        timeout=5,
    )
    connection.row_factory = sqlite3.Row
    try:
        connection.execute(f"PRAGMA cache_size=-{STARTUP_DATABASE_CACHE_KIB}")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        if connection.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            raise RuntimeError("resource database must use DELETE journal mode")
        connection.execute("BEGIN IMMEDIATE")
        if observe_stage is not None:
            observe_stage("database_opened")

        def quick_check() -> None:
            # quick_check verifies every page, cell, overflow chain and
            # CHECK/NOT NULL constraint without the random-seek index
            # cross-check that took minutes on USB disks.
            if connection.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise RuntimeError("resource database integrity check failed")

        if full_check:
            quick_check()
        # Otherwise a clean journal: the verified configuration binding below is
        # the startup proof. Stage names and stderr lines stay unchanged.
        if observe_stage is not None:
            observe_stage("integrity_checked")
        try:
            meta = connection.execute(
                "SELECT broker_id,budget_json,budget_sha256 "
                "FROM global_resource_meta WHERE singleton=1"
            ).fetchone()
            quota = connection.execute(
                "SELECT configuration_json,configuration_sha256 "
                "FROM global_provider_quota_configuration WHERE singleton=1"
            ).fetchone()
            if meta is None or quota is None:
                raise RuntimeError("resource database configuration binding is absent")
            if meta["broker_id"] != configuration.broker_id:
                raise RuntimeError("resource database belongs to another broker")
            current_budget = bytes(meta["budget_json"])
            current_quota = bytes(quota["configuration_json"])
            if (hashlib.sha256(current_budget).hexdigest() != meta["budget_sha256"]
                    or hashlib.sha256(current_quota).hexdigest() != quota["configuration_sha256"]):
                raise RuntimeError("resource configuration hash mismatch")
        except (RuntimeError, sqlite3.DatabaseError):
            if not full_check:
                # The skipped page scan is the fallback whenever the cheap proof fails.
                quick_check()
            raise
        if observe_stage is not None:
            observe_stage("configuration_verified")
        if current_budget == desired_budget and current_quota == desired_quota:
            return desired
        active_workloads = int(
            connection.execute(
                "SELECT COUNT(*) FROM global_resource_workloads "
                "WHERE status IN ('active','cleanup_required')"
            ).fetchone()[0]
        )
        active_processes = int(
            connection.execute(
                "SELECT COUNT(*) FROM global_resource_processes WHERE status='active'"
            ).fetchone()[0]
        )
        active_activities = int(
            connection.execute(
                "SELECT COUNT(*) FROM global_resource_activities WHERE status='active'"
            ).fetchone()[0]
        )
        reserved_provider_quotas = int(
            connection.execute(
                "SELECT COUNT(*) FROM global_provider_quota_reservations "
                "WHERE status='reserved'"
            ).fetchone()[0]
        )
        if any(
            (
                active_workloads,
                active_processes,
                active_activities,
                reserved_provider_quotas,
            )
        ):
            # Defer the automatic host change while the existing binding owns work.
            if (host_configuration is not None and current_quota == desired_quota
                    and current_budget == _canonical_json(configuration.budget.as_dict())):
                _startup_log("Host budget update deferred while the resource database owns work.")
                return configuration
            raise _ResourceOwnershipActive(
                "resource budget changed while durable resource ownership remains active"
            )
        # Changing quota windows would change how already-settled usage is counted.
        # Route slot changes do not require quota policy changes; keep that separate.
        if current_quota != desired_quota:
            raise RuntimeError("provider quota policy changes require a separate migration")
        receipt = {
            "schema_version": 1,
            "event_type": "resources.configuration.reconciled",
            "observed_at_ns": time.time_ns(),
            "broker_id": configuration.broker_id,
            "prior_budget": json.loads(current_budget),
            "next_budget": json.loads(desired_budget),
            "prior_budget_sha256": meta["budget_sha256"],
            "next_budget_sha256": hashlib.sha256(desired_budget).hexdigest(),
            "provider_quota_sha256": quota["configuration_sha256"],
            "active_workloads": 0, "active_processes": 0,
            "active_activities": 0, "reserved_provider_quotas": 0,
        }
        connection.execute(
            "CREATE TABLE IF NOT EXISTS global_resource_reconfigurations ("
            "sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
            "receipt_json BLOB NOT NULL, receipt_sha256 TEXT NOT NULL)"
        )
        encoded = _canonical_json(receipt)
        connection.execute(
            "INSERT INTO global_resource_reconfigurations(receipt_json,receipt_sha256) VALUES(?,?)",
            (encoded, hashlib.sha256(encoded).hexdigest()),
        )
        connection.execute(
            "UPDATE global_resource_meta SET budget_json=?,budget_sha256=? WHERE singleton=1",
            (desired_budget, receipt["next_budget_sha256"]),
        )
        connection.commit()
        return desired
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def configure(
    output: Path,
    *,
    phase_provider_ids: Mapping[str, str] | None = None,
    background_slots: int = 1,
    pool_provider_slots: Mapping[str, int] | None = None,
    database: Path | None = None,
    observe_stage: Callable[[str], None] | None = None,
    force_integrity_check: bool | None = None,
) -> tuple[str, GlobalResourceConfiguration]:
    output = output.resolve(strict=False)
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if output.parent.is_symlink() or not output.parent.is_dir():
        raise RuntimeError("resource configuration parent must be a real directory")
    if output.exists() or output.is_symlink():
        if output.is_symlink() or not output.is_file():
            raise RuntimeError("resource configuration must be a real file")
        configuration = GlobalResourceConfiguration.from_file(output)
        status = "reused"
    else:
        observed = observe_product_host_capacity()
        configuration = replace(
            build_default_product_resource_configuration(observed),
            host_capacity=observed,
            host_budget_computed=True,
        )
        status = "created"
    if observe_stage is not None:
        observe_stage("configuration_loaded")
    # Raise an old generated IO default first so the later generated-default
    # upgrades still recognise the file. Custom IO caps are left unchanged.
    upgraded = upgrade_generated_io_budget(configuration) if status == "reused" else configuration
    try:
        return _configure_loaded(
            output, configuration, upgraded, status,
            phase_provider_ids=phase_provider_ids, background_slots=background_slots,
            pool_provider_slots=pool_provider_slots, database=database,
            observe_stage=observe_stage, force_integrity_check=force_integrity_check,
        )
    except _ResourceOwnershipActive:
        if upgraded is configuration:
            raise
        _startup_log("IO budget upgrade deferred while the resource database owns work.")
        return _configure_loaded(
            output, configuration, configuration, status,
            phase_provider_ids=phase_provider_ids, background_slots=background_slots,
            pool_provider_slots=pool_provider_slots, database=database,
            observe_stage=observe_stage, force_integrity_check=force_integrity_check,
        )


def _configure_loaded(
    output: Path,
    configuration: GlobalResourceConfiguration,
    upgraded: GlobalResourceConfiguration,
    status: str,
    *,
    phase_provider_ids: Mapping[str, str] | None,
    background_slots: int,
    pool_provider_slots: Mapping[str, int] | None,
    database: Path | None,
    observe_stage: Callable[[str], None] | None,
    force_integrity_check: bool | None,
) -> tuple[str, GlobalResourceConfiguration]:
    previous_host = configuration.host_capacity
    if phase_provider_ids is not None:
        # Older saves validated the worker count and provider cap separately.
        # Fit optional workers inside the cap before reconciling the broker.
        if (isinstance(pool_provider_slots, Mapping) and isinstance(phase_provider_ids, Mapping)
                and "worker" in phase_provider_ids and all(isinstance(v, str) for v in phase_provider_ids.values())):
            worker = phase_provider_ids["worker"]
            cap = pool_provider_slots.get(worker)
            required = phase_slot_requirements(phase_provider_ids, background_slots)[worker]
            if type(cap) is int and 1 <= cap < required and background_slots > 1:
                reduced = max(1, background_slots - (required - cap))
                _startup_log(f"Reducing background slots from {background_slots} to {reduced} for {worker}")
                background_slots = reduced
        reconciled = upgraded.with_phase_provider_routes(
            phase_provider_ids, background_slots=background_slots,
            pool_provider_slots=pool_provider_slots,
        )
    else:
        reconciled = upgraded.with_server_provider_routes(pool_provider_slots)
    if database is not None:
        host_configuration = None
        if status == "reused":
            unobserved = False

            def warn_unobserved(message: str) -> None:
                nonlocal unobserved
                unobserved = True
                _startup_log(message)

            # A legacy file's first observation only records the host.
            baseline = upgraded if previous_host is None else reconciled
            followed = follow_host_capacity(baseline, on_unobserved=warn_unobserved)
            if followed is not baseline:
                host_configuration = followed
            elif unobserved and has_saved_gpu_capacity(configuration):
                reconciled = upgraded
        reconciled = _reconcile_resource_database(
            database, reconciled, host_configuration=host_configuration, observe_stage=observe_stage,
            force_integrity_check=force_integrity_check,
        )
    if reconciled.to_json() != configuration.to_json():
        configuration = reconciled
        status = "created" if status == "created" else "reconciled"
    if status != "reused":
        _write_configuration(output, configuration)
        current_host = configuration.host_capacity
        if previous_host is not None and current_host is not None and previous_host != current_host:
            _startup_log(
                "Resource budget recomputed for a changed machine "
                f"from {json.dumps(previous_host.as_dict(), sort_keys=True)} "
                f"to {json.dumps(current_host.as_dict(), sort_keys=True)}"
            )
    if observe_stage is not None:
        observe_stage("configuration_ready")
    return status, configuration


def _phase_providers(values: Sequence[str]) -> dict[str, str] | None:
    if not values:
        return None
    result: dict[str, str] = {}
    for value in values:
        if not isinstance(value, str) or "=" not in value:
            raise ValueError("--phase-provider must use phase=provider_id")
        phase, provider_id = value.split("=", 1)
        if phase not in {"chat", "worker", "reviewer"} or not provider_id:
            raise ValueError("--phase-provider contains an unsupported route")
        if phase in result:
            raise ValueError("--phase-provider contains a duplicate phase")
        result[phase] = provider_id
    if set(result) != {"chat", "worker", "reviewer"}:
        raise ValueError("--phase-provider must bind all three harness phases")
    return result


def main() -> int:
    main_started_at_ns = time.time_ns()
    main_started_ns = time.monotonic_ns()
    stages: dict[str, float] = {}

    def observe_stage(stage: str) -> None:
        stages[stage] = round((time.monotonic_ns() - main_started_ns) / 1_000_000, 3)
        # Keep the last confirmed step visible even when startup fails or stalls.
        # stdout remains the single machine-readable success result.
        print(f"[agent-rocko-resources] stage={stage} elapsed_ms={stages[stage]}",
              file=sys.stderr, flush=True)

    observe_stage("imports_ready")
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--phase-provider", action="append", default=[])
    parser.add_argument("--background-slots", type=int, default=1)
    parser.add_argument("--pool-provider-slot", action="append", default=[])
    parser.add_argument("--integrity-check", action="store_true",
                        help="always run the startup quick_check")
    args = parser.parse_args()
    pool_slots = {}
    for value in args.pool_provider_slot:
        provider, separator, count = value.partition("=")
        if not separator or not provider or provider in pool_slots:
            parser.error("--pool-provider-slot requires a unique provider_id=count")
        try:
            pool_slots[provider] = int(count)
        except ValueError:
            parser.error("--pool-provider-slot count must be an integer")
    if pool_slots and not args.phase_provider:
        parser.error("pool provider slots require the three configured phase providers")
    phases = _phase_providers(args.phase_provider)
    if phases:
        # A legacy cap below even one slot per fixed phase cannot be met.
        # Repair only the launch inputs, leaving the saved document intact.
        for provider, minimum in phase_slot_requirements(phases, 1).items():
            if 0 < pool_slots.get(provider, minimum) < minimum:
                _startup_log(f"Raising {provider} pool slots to the fixed phase minimum of {minimum}")
                pool_slots[provider] = minimum
    status, configuration = configure(
        args.output,
        phase_provider_ids=phases,
        background_slots=args.background_slots,
        pool_provider_slots=pool_slots or None,
        database=args.database,
        observe_stage=observe_stage,
        force_integrity_check=True if args.integrity_check else None,
    )
    print(
        json.dumps(
            {
                "status": status,
                "path": str(args.output.resolve(strict=False)),
                "broker_id": configuration.broker_id,
                "owner_instance_id": configuration.owner_instance_id,
                "budget": configuration.budget.as_dict(),
                "activity_profiles": sorted(configuration.activity_resources),
                "startup_main_at_ns": main_started_at_ns,
                "startup_elapsed_ms": stages,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
