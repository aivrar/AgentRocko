"""Durable inference-team adoption for already-configured model routes.

The authority is a small compensating transaction over the existing CEO agent
graph.  It owns only the capsules and logical team created for one reviewed
plan.  Configured model routes remain adopted, never owned or stopped here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

from .harness_routing import (
    HarnessRoutingPolicy,
    default_harness_routing_policy,
    inference_team_harness_binding,
)
from .inference_team_specs import normalize_inference_model_routes
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog
from .orchestrator_fabric import AGENT_ROCKO_MASTER_CAPSULE_ID


INFERENCE_TEAM_ADOPTION_SCHEMA_VERSION = 1
MAX_INFERENCE_TEAM_ADOPTIONS = 4_096
MAX_INFERENCE_TEAM_ADOPTION_BYTES = 2 * 1024 * 1024
_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_TERMINAL_CAPSULE_STATES = frozenset(
    {"completed", "failed", "cancelled", "archived"}
)
_ADOPTION_STATES = frozenset(
    {
        "applying",
        "active",
        "apply_failed",
        "rollback_incomplete",
        "releasing",
        "release_failed",
        "released",
    }
)
_SEMANTIC_PLAN_FIELDS = (
    "plan_algorithm_version",
    "catalog_fingerprint",
    "fleet_catalog_fingerprint",
    "component_state_change_token",
    "team_spec_ref",
    "team_name",
    "topology",
    "completion_authority_role_id",
    "reviewer_independence_required",
    "default_max_parallel_tasks",
    "roles",
    "edges",
    "actions",
    "component_plan",
    "resource_preview",
    "blockers",
    "approvals_required",
    "warnings",
)
_HARNESS_ROUTING_FIELDS = frozenset(
    {
        "policy_id",
        "policy_version",
        "policy_sha256",
        "routing_phase",
        "workload_role",
        "role_profile_id",
        "role_profile_version",
        "skill_ids",
    }
)


class InferenceTeamAdoptionError(RuntimeError):
    """A reviewed team could not be adopted without violating ownership."""


class InferenceTeamFabric(Protocol):
    def snapshot(self) -> Mapping[str, Any]: ...

    def create_capsule(self, **values: Any) -> Mapping[str, Any]: ...

    def transition_capsule(self, **values: Any) -> Mapping[str, Any]: ...

    def create_team(self, **values: Any) -> Mapping[str, Any]: ...

    def delete_team(self, **values: Any) -> Mapping[str, Any]: ...


def _identity(value: Any, field: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise InferenceTeamAdoptionError(f"{field} is invalid")
    return value


def _bounded_text(value: Any, field: str, *, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode("utf-8")) > maximum
        or "\0" in value
    ):
        raise InferenceTeamAdoptionError(f"{field} is invalid")
    return value.strip()


def _positive_integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InferenceTeamAdoptionError(f"{field} is invalid")
    return value


def _canonical_bytes(value: Any) -> bytes:
    try:
        raw = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as error:
        raise InferenceTeamAdoptionError("adoption data must be JSON") from error
    if len(raw) > MAX_INFERENCE_TEAM_ADOPTION_BYTES:
        raise InferenceTeamAdoptionError("adoption data exceeds its byte limit")
    return raw


def _detached(value: Any) -> Any:
    return json.loads(_canonical_bytes(value))


def _hash_id(prefix: str, *parts: str, length: int = 24) -> str:
    digest = hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:length]}"


def _capsule_kind(role_kind: str) -> str:
    if role_kind in {"orchestrator", "planner"}:
        return "sub_orchestrator"
    if role_kind == "verification":
        return "verifier"
    if role_kind == "reviewer":
        return "reviewer"
    return "worker"


def _validated_harness_routing(value: Any) -> dict[str, Any]:
    """Validate one immutable routing receipt without assuming it is current."""

    if not isinstance(value, Mapping) or set(value) != _HARNESS_ROUTING_FIELDS:
        raise InferenceTeamAdoptionError(
            "reviewed plan harness routing fields are invalid"
        )
    receipt = _detached(dict(value))
    for field in ("policy_id", "routing_phase", "role_profile_id"):
        _identity(receipt[field], f"reviewed plan harness {field}")
    for field in ("policy_version", "role_profile_version"):
        _bounded_text(
            receipt[field], f"reviewed plan harness {field}", maximum=64
        )
    if _SHA256.fullmatch(str(receipt["policy_sha256"])) is None:
        raise InferenceTeamAdoptionError(
            "reviewed plan harness policy_sha256 is invalid"
        )
    workload_role = receipt["workload_role"]
    if workload_role not in {"worker", "reviewer"}:
        raise InferenceTeamAdoptionError(
            "reviewed plan harness workload_role is invalid"
        )
    expected_suffix = ".worker" if workload_role == "worker" else ".reviewer"
    if not receipt["routing_phase"].endswith(expected_suffix):
        raise InferenceTeamAdoptionError(
            "reviewed plan harness routing phase differs from its workload role"
        )
    skill_ids = receipt["skill_ids"]
    if (
        not isinstance(skill_ids, list)
        or not skill_ids
        or len(skill_ids) > 64
        or len(skill_ids) != len(set(skill_ids))
    ):
        raise InferenceTeamAdoptionError(
            "reviewed plan harness skill_ids are invalid"
        )
    for skill_id in skill_ids:
        _identity(skill_id, "reviewed plan harness skill_id")
    return receipt


def _validated_plan(
    value: Mapping[str, Any],
    *,
    require_current_harness_routing: bool = True,
    routing_policy: HarnessRoutingPolicy | None = None,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InferenceTeamAdoptionError("reviewed_plan must be an object")
    plan = _detached(dict(value))
    if plan.get("schema_version") != 1:
        raise InferenceTeamAdoptionError("reviewed plan schema is unsupported")
    plan_sha256 = plan.get("plan_sha256")
    if not isinstance(plan_sha256, str) or _SHA256.fullmatch(plan_sha256) is None:
        raise InferenceTeamAdoptionError("reviewed plan SHA-256 is invalid")
    missing = [field for field in _SEMANTIC_PLAN_FIELDS if field not in plan]
    if missing:
        raise InferenceTeamAdoptionError(
            f"reviewed plan is missing semantic field {missing[0]!r}"
        )
    semantic = {field: plan[field] for field in _SEMANTIC_PLAN_FIELDS}
    observed_sha256 = hashlib.sha256(_canonical_bytes(semantic)).hexdigest()
    if observed_sha256 != plan_sha256:
        raise InferenceTeamAdoptionError("reviewed plan content differs from its hash")
    if plan.get("plan_id") != "team-plan-" + plan_sha256[:24]:
        raise InferenceTeamAdoptionError("reviewed plan identity differs from its hash")
    if plan.get("status") != "review_ready":
        raise InferenceTeamAdoptionError("only a review-ready plan can be applied")
    if plan.get("blockers") or plan.get("approvals_required"):
        raise InferenceTeamAdoptionError("reviewed plan retains blockers or approvals")
    roles = plan.get("roles")
    if not isinstance(roles, list) or not roles or len(roles) > 16:
        raise InferenceTeamAdoptionError("reviewed plan roles are invalid")
    actions = plan.get("actions")
    if not isinstance(actions, list) or len(actions) != len(roles):
        raise InferenceTeamAdoptionError("reviewed plan actions are invalid")
    role_ids: set[str] = set()
    coordinator_count = 0
    total_seats = 0
    for role in roles:
        if not isinstance(role, dict):
            raise InferenceTeamAdoptionError("reviewed plan role is invalid")
        role_id = _identity(role.get("role_id"), "reviewed plan role_id")
        if role_id in role_ids:
            raise InferenceTeamAdoptionError("reviewed plan role_id is duplicated")
        role_ids.add(role_id)
        if role.get("binding_mode") != "adopt_existing_route":
            raise InferenceTeamAdoptionError(
                "new local routes require the separate model-worker transaction"
            )
        route = role.get("route")
        if not isinstance(route, dict) or not route.get("route_ref"):
            raise InferenceTeamAdoptionError("reviewed plan route is invalid")
        _identity(route["route_ref"], "reviewed plan route_ref")
        count = _positive_integer(role.get("count"), "reviewed plan role count")
        total_seats += count
        if total_seats > 64:
            raise InferenceTeamAdoptionError("reviewed plan exceeds 64 seats")
        if not isinstance(role.get("coordinator"), bool):
            raise InferenceTeamAdoptionError("reviewed plan coordinator flag is invalid")
        coordinator_count += int(role["coordinator"])
        capabilities = role.get("required_product_capabilities")
        if not isinstance(capabilities, list) or len(capabilities) > 64:
            raise InferenceTeamAdoptionError(
                "reviewed plan capability declarations are invalid"
            )
        if len(set(capabilities)) != len(capabilities):
            raise InferenceTeamAdoptionError(
                "reviewed plan capability declarations are duplicated"
            )
        for capability_id in capabilities:
            _identity(capability_id, "reviewed plan capability_id")
        expected_harness_routing = inference_team_harness_binding(
            _identity(role.get("role_kind"), "reviewed plan role_kind"),
            capabilities,
            routing_policy=routing_policy,
        )
        observed_harness_routing = _validated_harness_routing(
            role.get("harness_routing")
        )
        if (
            require_current_harness_routing
            and observed_harness_routing != expected_harness_routing
        ):
            raise InferenceTeamAdoptionError(
                "reviewed plan harness routing is absent or differs from policy"
            )
    if coordinator_count != 1:
        raise InferenceTeamAdoptionError(
            "reviewed plan must have exactly one coordinator role"
        )
    reviewer_independence_required = plan.get("reviewer_independence_required")
    if not isinstance(reviewer_independence_required, bool):
        raise InferenceTeamAdoptionError(
            "reviewed plan reviewer_independence_required flag is invalid"
        )
    if reviewer_independence_required:
        non_reviewer_routes: set[str] = set()
        non_reviewer_models: set[tuple[str, str]] = set()
        independent_reviewers: list[dict[str, Any]] = []
        for role in roles:
            route = role["route"]
            r_ref = route["route_ref"]
            if role.get("role_kind") == "reviewer" and role.get("independent") is True:
                independent_reviewers.append(role)
            elif role.get("role_kind") != "reviewer":
                non_reviewer_routes.add(r_ref)
                if isinstance(route.get("provider_id"), str) and isinstance(route.get("model"), str):
                    non_reviewer_models.add((route["provider_id"], route["model"]))
        if not independent_reviewers:
            raise InferenceTeamAdoptionError(
                "reviewed plan requires an independent reviewer role"
            )
        for reviewer_role in independent_reviewers:
            r_route = reviewer_role["route"]
            r_ref = r_route["route_ref"]
            r_pair = (r_route.get("provider_id"), r_route.get("model"))
            if r_ref in non_reviewer_routes or (
                isinstance(r_pair[0], str)
                and isinstance(r_pair[1], str)
                and r_pair in non_reviewer_models
            ):
                raise InferenceTeamAdoptionError(
                    f"independent reviewer role {reviewer_role['role_id']!r} cannot share route {r_ref!r} with non-reviewer roles"
                )
    if any(
        not isinstance(action, dict)
        or action.get("action") != "adopt_existing_model_route"
        or action.get("owned_after_apply") is not False
        for action in actions
    ):
        raise InferenceTeamAdoptionError(
            "reviewed plan contains a non-adopted or owned model-route action"
        )
    summary = plan.get("summary")
    if (
        not isinstance(summary, dict)
        or summary.get("new_route_groups") != 0
        or summary.get("seats") != total_seats
    ):
        raise InferenceTeamAdoptionError("reviewed plan summary is inconsistent")
    return plan


def _capability_evidence(
    value: Mapping[str, Mapping[str, Any]], plan: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    if not isinstance(value, Mapping):
        raise InferenceTeamAdoptionError("capability evidence must be an object")
    required = sorted(
        {
            capability_id
            for role in plan["roles"]
            for capability_id in role["required_product_capabilities"]
        }
    )
    if set(value) != set(required):
        raise InferenceTeamAdoptionError(
            "capability evidence differs from reviewed plan requirements"
        )
    normalized: dict[str, dict[str, Any]] = {}
    for capability_id in required:
        raw = value[capability_id]
        if not isinstance(raw, Mapping):
            raise InferenceTeamAdoptionError("capability evidence row is invalid")
        accepts = raw.get("accepts_requests")
        if not isinstance(accepts, bool):
            raise InferenceTeamAdoptionError(
                "capability evidence accepts_requests is invalid"
            )
        row = {
            "capability_id": capability_id,
            "availability": _bounded_text(
                raw.get("availability"), "capability availability", maximum=64
            ),
            "lifecycle_state": _bounded_text(
                raw.get("lifecycle_state"), "capability lifecycle", maximum=64
            ),
            "confidence_grade": _bounded_text(
                raw.get("confidence_grade"), "capability confidence", maximum=64
            ),
            "accepts_requests": accepts,
        }
        if not accepts:
            raise InferenceTeamAdoptionError(
                f"required capability {capability_id!r} is not request-ready"
            )
        normalized[capability_id] = row
    return normalized


def _capsule_specs(plan: Mapping[str, Any], adoption_id: str) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for role in plan["roles"]:
        route_ref = role["route"]["route_ref"]
        for seat in range(role["count"]):
            capsule_id = _hash_id(
                "inference-capsule", adoption_id, role["role_id"], str(seat)
            )
            specs.append(
                {
                    "capsule_id": capsule_id,
                    "role_id": role["role_id"],
                    "role_kind": role["role_kind"],
                    "seat": seat,
                    "coordinator": role["coordinator"] and seat == 0,
                    "route_ref": route_ref,
                    "harness_routing": _detached(role["harness_routing"]),
                    "capsule_kind": _capsule_kind(role["role_kind"]),
                    "origin": "delegated",
                    "parent_capsule_id": AGENT_ROCKO_MASTER_CAPSULE_ID,
                    "name": f"{plan['team_name']} / {role['role_id']} {seat + 1}",
                    "objective": (
                        f"Serve role {role['role_kind']} through adopted route "
                        f"{route_ref} under reviewed plan {plan['plan_id']}."
                    ),
                    "isolation_level": "logical",
                    "project_ids": [],
                    "capability_ids": list(role["required_product_capabilities"]),
                    "can_create_children": False,
                    "max_descendant_depth": 0,
                }
            )
    return specs


def _record(
    value: Mapping[str, Any],
    *,
    routing_policy: HarnessRoutingPolicy | None = None,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InferenceTeamAdoptionError("adoption record must be an object")
    record = _detached(dict(value))
    expected = {
        "schema_version",
        "adoption_id",
        "generation",
        "state",
        "apply_idempotency_key",
        "release_idempotency_key",
        "principal_id",
        "apply_operation_id",
        "release_operation_id",
        "plan",
        "team_id",
        "capsule_specs",
        "capability_evidence",
        "failure_code",
        "rollback_incomplete_owned_ids",
        "created_at_ns",
        "updated_at_ns",
        "applied_at_ns",
        "released_at_ns",
    }
    if set(record) != expected:
        raise InferenceTeamAdoptionError("adoption record fields differ")
    if record["schema_version"] != INFERENCE_TEAM_ADOPTION_SCHEMA_VERSION:
        raise InferenceTeamAdoptionError("adoption record schema is unsupported")
    for field in (
        "adoption_id",
        "apply_idempotency_key",
        "principal_id",
        "apply_operation_id",
        "team_id",
    ):
        _identity(record[field], f"adoption {field}")
    if record["release_idempotency_key"] is not None:
        _identity(record["release_idempotency_key"], "release idempotency key")
    if record["release_operation_id"] is not None:
        _identity(record["release_operation_id"], "release operation_id")
    _positive_integer(record["generation"], "adoption generation")
    if record["state"] not in _ADOPTION_STATES:
        raise InferenceTeamAdoptionError("adoption state is invalid")
    # A policy upgrade must not strand already-owned capsules or prevent their
    # release.  New applies are checked against the current policy before a
    # record is created; persisted plans retain their exact reviewed receipt
    # and status reports any current-policy drift.
    record["plan"] = _validated_plan(
        record["plan"],
        require_current_harness_routing=False,
        routing_policy=routing_policy,
    )
    specs = record["capsule_specs"]
    if not isinstance(specs, list) or not specs or len(specs) > 64:
        raise InferenceTeamAdoptionError("adoption capsule specs are invalid")
    capsule_ids = []
    for spec in specs:
        if not isinstance(spec, dict):
            raise InferenceTeamAdoptionError("adoption capsule spec is invalid")
        capsule_ids.append(_identity(spec.get("capsule_id"), "capsule_id"))
    if len(set(capsule_ids)) != len(capsule_ids):
        raise InferenceTeamAdoptionError("adoption capsule identities are duplicated")
    if not isinstance(record["capability_evidence"], dict):
        raise InferenceTeamAdoptionError("adoption capability evidence is invalid")
    rollback_ids = record["rollback_incomplete_owned_ids"]
    if not isinstance(rollback_ids, list) or len(rollback_ids) > 64:
        raise InferenceTeamAdoptionError("adoption rollback identities are invalid")
    for capsule_id in rollback_ids:
        _identity(capsule_id, "rollback capsule_id")
    for field in ("created_at_ns", "updated_at_ns"):
        _positive_integer(record[field], f"adoption {field}")
    for field in ("applied_at_ns", "released_at_ns"):
        value = record[field]
        if value is not None:
            _positive_integer(value, f"adoption {field}")
    if record["failure_code"] is not None:
        _identity(record["failure_code"], "adoption failure_code")
    return record


_ADOPTION_TABLE = "inference_team_adoptions"
_ADOPTION_COLUMNS = (
    "adoption_id",
    "apply_idempotency_key",
    "record_json",
    "updated_at_ns",
)


def _preflight_adoption_database(connection: sqlite3.Connection) -> None:
    """Read-only integrity and schema checks for an existing adoption store."""
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        objects = connection.execute(
            "SELECT type,name,sql FROM sqlite_master"
        ).fetchall()
        integrity = [
            tuple(row)
            for row in connection.execute("PRAGMA integrity_check(1)").fetchall()
        ]
        if integrity != [("ok",)]:
            raise InferenceTeamAdoptionError(
                "adoption database failed its integrity check"
            )
        if not objects:
            return
        tables = [
            row
            for row in objects
            if row[1] == _ADOPTION_TABLE
        ]
        if (
            len(tables) != 1
            or tables[0][0] != "table"
            or not isinstance(tables[0][2], str)
            or not tables[0][2].lstrip().upper().startswith("CREATE TABLE")
        ):
            raise InferenceTeamAdoptionError(
                "adoption database schema is incompatible"
            )
        # table_xinfo, unlike table_info, also lists generated and hidden
        # columns, so the complete ordered column list is compared.
        columns = connection.execute(
            f"PRAGMA table_xinfo({_ADOPTION_TABLE})"
        ).fetchall()
        if tuple(row[1] for row in columns) != _ADOPTION_COLUMNS or any(
            row[6] != 0 for row in columns
        ):
            raise InferenceTeamAdoptionError(
                "adoption database schema is incompatible"
            )
    except sqlite3.DatabaseError as error:
        raise InferenceTeamAdoptionError(
            "adoption database could not be read"
        ) from error


class InferenceTeamAdoptionAuthority:
    """Idempotent logical-team apply/status/release with owned-only rollback."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        fabric: InferenceTeamFabric,
        operation_log: OperationDebugLog | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
        routing_policy: HarnessRoutingPolicy | None = None,
    ) -> None:
        root = Path(os.path.abspath(os.fspath(state_root)))
        if not callable(getattr(fabric, "snapshot", None)) or any(
            not callable(getattr(fabric, name, None))
            for name in (
                "create_capsule",
                "transition_capsule",
                "create_team",
                "delete_team",
            )
        ):
            raise TypeError("fabric does not implement the inference-team graph plane")
        if operation_log is not None and not isinstance(
            operation_log, OperationDebugLog
        ):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if not callable(clock_ns):
            raise TypeError("clock_ns must be callable")
        if routing_policy is not None and not isinstance(
            routing_policy, HarnessRoutingPolicy
        ):
            raise TypeError("routing_policy must be a HarnessRoutingPolicy or null")
        self.root = root
        self.database_path = root / "team-adoptions.sqlite3"
        self.lock_path = root / "team-adoptions.lock"
        self.fabric = fabric
        self.operation_log = operation_log
        self.clock_ns = clock_ns
        self.routing_policy = (
            default_harness_routing_policy()
            if routing_policy is None
            else routing_policy
        )
        self._lock = threading.RLock()
        self._ensure_root()
        self._initialize()

    def _ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.root.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise InferenceTeamAdoptionError("adoption root must be a real directory")
        for path, label in (
            (self.database_path, "database"),
            (self.lock_path, "lock"),
        ):
            if path.exists() or path.is_symlink():
                path_mode = path.lstat().st_mode
                if stat.S_ISLNK(path_mode) or not stat.S_ISREG(path_mode):
                    raise InferenceTeamAdoptionError(
                        f"adoption {label} must be a regular file"
                    )

    @contextmanager
    def _process_lock(self) -> Iterator[None]:
        self._ensure_root()
        descriptor = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    @contextmanager
    def _connection(self, *, durable: bool = True) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA trusted_schema=OFF")
            if durable:
                connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    def _preflight_existing(self) -> None:
        """Validate a saved store with reads that cannot change or add files.

        The caller holds the same cross-process lock as apply and release, so
        no adoption writer can start, commit or remove its rollback journal
        while this runs.  Without a rollback journal or WAL file, the saved
        store is opened through an immutable read-only URI: SQLite then takes
        no locks, runs no recovery and creates no -wal/-shm/-journal files.
        When such a file already exists it was left by an interrupted writer,
        so its recovery is run on a private copy instead, and the saved store
        and its sidecars are left exactly as found until every check passed.
        """
        sidecars = [
            suffix
            for suffix in ("-journal", "-wal")
            if Path(f"{self.database_path}{suffix}").exists()
        ]
        if not sidecars:
            uri = self.database_path.as_uri() + "?mode=ro&immutable=1"
            connection = sqlite3.connect(uri, uri=True, isolation_level=None)
            try:
                _preflight_adoption_database(connection)
            finally:
                connection.close()
            return
        with tempfile.TemporaryDirectory(
            prefix=".team-adoptions-preflight-", dir=self.root
        ) as directory:
            copy = Path(directory) / self.database_path.name
            shutil.copyfile(self.database_path, copy)
            for suffix in sidecars:
                shutil.copyfile(
                    Path(f"{self.database_path}{suffix}"), Path(f"{copy}{suffix}")
                )
            connection = sqlite3.connect(copy, isolation_level=None)
            try:
                _preflight_adoption_database(connection)
            finally:
                connection.close()

    def _initialize(self) -> None:
        # Sidecar discovery, the read-only checks and initialization all run
        # under the lock apply and release hold for their writes, so startup
        # never sees a writer's journal appear or vanish mid-check.
        with self._lock, self._process_lock():
            self._initialize_locked()

    def _initialize_locked(self) -> None:
        # A saved store is checked before any connection that could write to
        # it is opened: a corrupt, damaged or incompatible store is left
        # byte-for-byte as saved, with no -wal/-shm/-journal files created.
        try:
            existing = self.database_path.stat().st_size > 0
        except FileNotFoundError:
            existing = False
        if existing:
            self._preflight_existing()
        with self._connection(durable=False) as connection:
            if (
                str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                != "delete"
                and str(
                    connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
                ).lower()
                != "delete"
            ):
                raise InferenceTeamAdoptionError(
                    "adoption database must use DELETE journal mode"
                )
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS inference_team_adoptions("
                "adoption_id TEXT PRIMARY KEY COLLATE BINARY,"
                "apply_idempotency_key TEXT NOT NULL UNIQUE COLLATE BINARY,"
                "record_json BLOB NOT NULL,"
                "updated_at_ns INTEGER NOT NULL CHECK(updated_at_ns>0))"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS inference_team_adoptions_updated "
                "ON inference_team_adoptions(updated_at_ns,adoption_id)"
            )
        if (
            os.name != "nt"
            and stat.S_IMODE(self.database_path.stat().st_mode) != 0o600
        ):
            os.chmod(self.database_path, 0o600)

    def _now(self) -> int:
        return _positive_integer(self.clock_ns(), "adoption clock")

    def _load_by_key(self, key: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT record_json FROM inference_team_adoptions "
                "WHERE apply_idempotency_key=?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(bytes(row["record_json"]).decode("utf-8"))
        except (TypeError, UnicodeError, json.JSONDecodeError) as error:
            raise InferenceTeamAdoptionError(
                "adoption record is invalid JSON"
            ) from error
        return _record(value, routing_policy=self.routing_policy)

    def _load(self, adoption_id: str) -> dict[str, Any] | None:
        adoption_id = _identity(adoption_id, "adoption_id")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT record_json FROM inference_team_adoptions WHERE adoption_id=?",
                (adoption_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(bytes(row["record_json"]).decode("utf-8"))
        except (TypeError, UnicodeError, json.JSONDecodeError) as error:
            raise InferenceTeamAdoptionError(
                "adoption record is invalid JSON"
            ) from error
        return _record(value, routing_policy=self.routing_policy)

    def _save(self, record: Mapping[str, Any], *, insert: bool = False) -> dict[str, Any]:
        value = _record(record, routing_policy=self.routing_policy)
        raw = _canonical_bytes(value)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if insert:
                    count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM inference_team_adoptions"
                        ).fetchone()[0]
                    )
                    if count >= MAX_INFERENCE_TEAM_ADOPTIONS:
                        raise InferenceTeamAdoptionError(
                            "inference-team adoption store is full"
                        )
                    connection.execute(
                        "INSERT INTO inference_team_adoptions"
                        "(adoption_id,apply_idempotency_key,record_json,updated_at_ns) "
                        "VALUES(?,?,?,?)",
                        (
                            value["adoption_id"],
                            value["apply_idempotency_key"],
                            raw,
                            value["updated_at_ns"],
                        ),
                    )
                else:
                    cursor = connection.execute(
                        "UPDATE inference_team_adoptions SET record_json=?,"
                        "updated_at_ns=? WHERE adoption_id=? AND "
                        "apply_idempotency_key=?",
                        (
                            raw,
                            value["updated_at_ns"],
                            value["adoption_id"],
                            value["apply_idempotency_key"],
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise InferenceTeamAdoptionError(
                            "adoption record disappeared during update"
                        )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return value

    @staticmethod
    def _graph_indexes(snapshot: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        capsules = snapshot.get("capsules")
        teams = snapshot.get("teams")
        if not isinstance(capsules, list) or not isinstance(teams, list):
            raise InferenceTeamAdoptionError("agent graph snapshot is malformed")
        return (
            {item["capsule_id"]: item for item in capsules},
            {item["team_id"]: item for item in teams},
        )

    @staticmethod
    def _capsule_drift(spec: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
        expected_fields = (
            "capsule_kind",
            "origin",
            "parent_capsule_id",
            "name",
            "objective",
            "isolation_level",
            "project_ids",
            "capability_ids",
            "can_create_children",
            "max_descendant_depth",
        )
        drift = [field for field in expected_fields if current.get(field) != spec[field]]
        if current.get("model_route_ref") != spec["route_ref"]:
            drift.append("model_route_ref")
        return drift

    @staticmethod
    def _team_drift(
        record: Mapping[str, Any], current: Mapping[str, Any]
    ) -> list[str]:
        specs = record["capsule_specs"]
        coordinator = next(item["capsule_id"] for item in specs if item["coordinator"])
        expected = {
            "name": record["plan"]["team_name"],
            "coordinator_capsule_id": coordinator,
            "member_capsule_ids": sorted(item["capsule_id"] for item in specs),
            "project_ids": [],
        }
        return [
            field
            for field, value in expected.items()
            if (
                sorted(current.get(field, []))
                if field == "member_capsule_ids"
                else current.get(field)
            )
            != value
        ]

    def _emit(
        self,
        event_type: str,
        message: str,
        record: Mapping[str, Any],
        *,
        outcome: str,
        level: str = "INFO",
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="models.inference-team-adoption",
            message=message,
            correlation={
                "operation_id": record.get("release_operation_id")
                or record["apply_operation_id"],
                "principal_id": record["principal_id"],
            },
            details={
                "adoption_id": record["adoption_id"],
                "generation": record["generation"],
                "plan_id": record["plan"]["plan_id"],
                "plan_sha256": record["plan"]["plan_sha256"],
                "team_id": record["team_id"],
                "state": record["state"],
                "capsule_count": len(record["capsule_specs"]),
                "failure_code": record["failure_code"],
            },
            outcome=outcome,
            durable=True,
        )

    def _create_or_adopt_capsule(
        self, record: Mapping[str, Any], spec: Mapping[str, Any], index: int
    ) -> None:
        capsules, _teams = self._graph_indexes(self.fabric.snapshot())
        current = capsules.get(spec["capsule_id"])
        if current is not None:
            drift = self._capsule_drift(spec, current)
            if drift or current.get("status") != "active":
                raise InferenceTeamAdoptionError(
                    "owned capsule identity collided or drifted: "
                    + spec["capsule_id"]
                )
            return
        self.fabric.create_capsule(
            capsule_id=spec["capsule_id"],
            parent_capsule_id=spec["parent_capsule_id"],
            capsule_kind=spec["capsule_kind"],
            origin=spec["origin"],
            name=spec["name"],
            objective=spec["objective"],
            isolation_level=spec["isolation_level"],
            project_ids=spec["project_ids"],
            capability_ids=spec["capability_ids"],
            can_create_children=spec["can_create_children"],
            max_descendant_depth=spec["max_descendant_depth"],
            command_id=_hash_id(
                "team-capsule-create", record["adoption_id"], str(index), length=20
            ),
            model_route_ref=spec["route_ref"],
        )

    def _create_or_adopt_team(self, record: Mapping[str, Any]) -> None:
        _capsules, teams = self._graph_indexes(self.fabric.snapshot())
        current = teams.get(record["team_id"])
        if current is not None:
            if self._team_drift(record, current):
                raise InferenceTeamAdoptionError(
                    "owned logical team identity collided or drifted"
                )
            return
        specs = record["capsule_specs"]
        coordinator = next(item["capsule_id"] for item in specs if item["coordinator"])
        self.fabric.create_team(
            team_id=record["team_id"],
            name=record["plan"]["team_name"],
            coordinator_capsule_id=coordinator,
            member_capsule_ids=[item["capsule_id"] for item in specs],
            project_ids=[],
            command_id=_hash_id(
                "team-create", record["adoption_id"], length=20
            ),
        )

    def _cancel_owned_capsules(
        self, record: Mapping[str, Any], *, command_prefix: str
    ) -> list[str]:
        incomplete: list[str] = []
        for index, spec in reversed(list(enumerate(record["capsule_specs"]))):
            capsules, _teams = self._graph_indexes(self.fabric.snapshot())
            current = capsules.get(spec["capsule_id"])
            if current is None:
                continue
            if self._capsule_drift(spec, current):
                incomplete.append(spec["capsule_id"])
                continue
            if current.get("status") in _TERMINAL_CAPSULE_STATES:
                continue
            try:
                self.fabric.transition_capsule(
                    capsule_id=spec["capsule_id"],
                    status="cancelled",
                    checkpoint_id=None,
                    command_id=_hash_id(
                        command_prefix,
                        record["adoption_id"],
                        str(index),
                        length=20,
                    ),
                )
            except Exception as noted:
                note_failure("models.inference_team.capsule_transition_failed",
                             "A team capsule could not be closed during rollback or release; the team is left incomplete.",
                             component="models.inference-team-adoption", error=noted,
                             code="team.capsule_transition_failed",
                             correlation={"operation_id": record.get("release_operation_id")
                                          or record.get("apply_operation_id"),
                                          "adoption_id": record.get("adoption_id"),
                                          "capsule_index": str(index)})
                incomplete.append(spec["capsule_id"])
        return sorted(set(incomplete))

    def _delete_owned_team(
        self, record: Mapping[str, Any], *, command_prefix: str
    ) -> bool:
        _capsules, teams = self._graph_indexes(self.fabric.snapshot())
        current = teams.get(record["team_id"])
        if current is None:
            return True
        if self._team_drift(record, current):
            return False
        try:
            self.fabric.delete_team(
                team_id=record["team_id"],
                command_id=_hash_id(
                    command_prefix, record["adoption_id"], length=20
                ),
            )
        except Exception as noted:
            note_failure("models.inference_team.team_delete_failed",
                         "The logical team could not be deleted during rollback or release; the team is left incomplete.",
                         component="models.inference-team-adoption", error=noted, code="team.delete_failed",
                         correlation={"operation_id": record.get("release_operation_id")
                                      or record.get("apply_operation_id"),
                                      "adoption_id": record.get("adoption_id")})
            return False
        return True

    def apply(
        self,
        reviewed_plan: Mapping[str, Any],
        *,
        capability_evidence: Mapping[str, Mapping[str, Any]],
        idempotency_key: str,
        principal_id: str,
        operation_id: str,
        confirmed: bool,
    ) -> dict[str, Any]:
        if confirmed is not True:
            raise InferenceTeamAdoptionError(
                "logical team adoption requires explicit confirmation"
            )
        plan = _validated_plan(
            reviewed_plan, routing_policy=self.routing_policy
        )
        key = _identity(idempotency_key, "apply idempotency_key")
        principal = _identity(principal_id, "principal_id")
        operation = _identity(operation_id, "operation_id")
        adoption_id = _hash_id("inference-team", plan["plan_sha256"], key)
        with self._lock, self._process_lock():
            existing = self._load_by_key(key)
            if existing is not None:
                if existing["adoption_id"] != adoption_id:
                    raise InferenceTeamAdoptionError(
                        "apply idempotency key belongs to a different reviewed plan"
                    )
                if existing["principal_id"] != principal:
                    raise InferenceTeamAdoptionError(
                        "apply idempotency key belongs to a different principal"
                    )
                if existing["state"] in {"active", "released"}:
                    return self.status(
                        existing["adoption_id"], model_routes=(), replayed=True
                    )
                if existing["state"] in {
                    "apply_failed",
                    "rollback_incomplete",
                    "releasing",
                    "release_failed",
                }:
                    raise InferenceTeamAdoptionError(
                        f"prior adoption attempt is {existing['state']}"
                    )
                evidence = _capability_evidence(capability_evidence, plan)
                now = self._now()
                record = self._save(
                    {
                        **existing,
                        "apply_operation_id": operation,
                        "capability_evidence": evidence,
                        "updated_at_ns": now,
                    }
                )
            else:
                evidence = _capability_evidence(capability_evidence, plan)
                now = self._now()
                specs = _capsule_specs(plan, adoption_id)
                record = self._save(
                    {
                        "schema_version": INFERENCE_TEAM_ADOPTION_SCHEMA_VERSION,
                        "adoption_id": adoption_id,
                        "generation": 1,
                        "state": "applying",
                        "apply_idempotency_key": key,
                        "release_idempotency_key": None,
                        "principal_id": principal,
                        "apply_operation_id": operation,
                        "release_operation_id": None,
                        "plan": plan,
                        "team_id": _hash_id("inference-team-graph", adoption_id),
                        "capsule_specs": specs,
                        "capability_evidence": evidence,
                        "failure_code": None,
                        "rollback_incomplete_owned_ids": [],
                        "created_at_ns": now,
                        "updated_at_ns": now,
                        "applied_at_ns": None,
                        "released_at_ns": None,
                    },
                    insert=True,
                )
                self._emit(
                    "models.inference_team.apply.started",
                    "Started one reviewed inference-team adoption.",
                    record,
                    outcome="applying",
                )
            try:
                for index, spec in enumerate(record["capsule_specs"]):
                    self._create_or_adopt_capsule(record, spec, index)
                self._create_or_adopt_team(record)
                now = self._now()
                record = self._save(
                    {
                        **record,
                        "state": "active",
                        "updated_at_ns": now,
                        "applied_at_ns": now,
                        "failure_code": None,
                        "rollback_incomplete_owned_ids": [],
                    }
                )
            except BaseException as error:
                team_deleted = self._delete_owned_team(
                    record, command_prefix="team-apply-rollback-delete"
                )
                incomplete = self._cancel_owned_capsules(
                    record, command_prefix="team-apply-rollback"
                )
                if not team_deleted:
                    incomplete.append(record["team_id"])
                now = self._now()
                record = self._save(
                    {
                        **record,
                        "state": (
                            "rollback_incomplete" if incomplete else "apply_failed"
                        ),
                        "updated_at_ns": now,
                        "failure_code": (
                            "team.apply_rollback_incomplete"
                            if incomplete
                            else "team.apply_failed_rolled_back"
                        ),
                        "rollback_incomplete_owned_ids": incomplete,
                    }
                )
                self._emit(
                    "models.inference_team.apply.failed",
                    "Inference-team adoption failed and owned effects were compensated.",
                    record,
                    outcome=record["state"],
                    level="ERROR",
                )
                if isinstance(error, Exception):
                    raise InferenceTeamAdoptionError(
                        "inference-team adoption failed; inspect durable status"
                    ) from error
                raise
            self._emit(
                "models.inference_team.apply.completed",
                "Applied one reviewed inference team.",
                record,
                outcome="active",
            )
            return self.status(record["adoption_id"], model_routes=())

    def status(
        self,
        adoption_id: str,
        *,
        model_routes: Sequence[Mapping[str, Any]],
        current_capability_evidence: Mapping[str, Mapping[str, Any]] | None = None,
        replayed: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(replayed, bool):
            raise TypeError("replayed must be boolean")
        record = self._load(adoption_id)
        if record is None:
            raise KeyError(adoption_id)
        capsules, teams = self._graph_indexes(self.fabric.snapshot())
        capsule_rows = []
        graph_drift: list[str] = []
        for spec in record["capsule_specs"]:
            current = capsules.get(spec["capsule_id"])
            if current is None:
                drift = ["missing"]
                state = "missing"
            else:
                drift = self._capsule_drift(spec, current)
                state = current.get("status", "unknown")
                if record["state"] == "active" and state in _TERMINAL_CAPSULE_STATES:
                    drift.append("status")
            current_harness_routing = inference_team_harness_binding(
                spec["role_kind"],
                spec["capability_ids"],
                routing_policy=self.routing_policy,
            )
            if spec["harness_routing"] != current_harness_routing:
                drift.append("harness_routing")
            graph_drift.extend(
                f"capsule:{spec['capsule_id']}:{field}" for field in drift
            )
            capsule_rows.append(
                {
                    "capsule_id": spec["capsule_id"],
                    "role_id": spec["role_id"],
                    "role_kind": spec["role_kind"],
                    "seat": spec["seat"],
                    "coordinator": spec["coordinator"],
                    "route_ref": spec["route_ref"],
                    "harness_routing": _detached(spec["harness_routing"]),
                    "state": state,
                    "drift": drift,
                }
            )
        current_team = teams.get(record["team_id"])
        team_drift = (
            ["missing"]
            if current_team is None
            else self._team_drift(record, current_team)
        )
        graph_drift.extend(f"team:{field}" for field in team_drift)

        routes = {
            item["route_ref"]: item
            for item in normalize_inference_model_routes(model_routes)
        }
        expected_routes = {
            role["route"]["route_ref"]: role["route"]
            for role in record["plan"]["roles"]
        }
        route_rows = []
        route_drift: list[str] = []
        for route_ref in sorted(expected_routes):
            current = routes.get(route_ref)
            if current is None:
                drift = ["missing"] if model_routes else ["not_observed"]
            else:
                drift = (
                    [] if current == expected_routes[route_ref] else ["definition_changed"]
                )
            if drift != ["not_observed"]:
                route_drift.extend(f"route:{route_ref}:{field}" for field in drift)
            route_rows.append(
                {
                    "route_ref": route_ref,
                    "configured_state": (
                        "not_observed"
                        if drift == ["not_observed"]
                        else "missing"
                        if drift == ["missing"]
                        else "changed"
                        if drift
                        else "configured_exact"
                    ),
                    "drift": drift,
                    "owned_by_adoption": False,
                    "endpoint_included": False,
                    "active_health_state": "not_observed",
                }
            )

        capability_rows = []
        capability_drift: list[str] = []
        for capability_id, applied in sorted(record["capability_evidence"].items()):
            current = (
                None
                if current_capability_evidence is None
                else current_capability_evidence.get(capability_id)
            )
            accepts = None if current is None else current.get("accepts_requests")
            drift = [] if current is None or accepts is True else ["not_request_ready"]
            capability_drift.extend(
                f"capability:{capability_id}:{field}" for field in drift
            )
            capability_rows.append(
                {
                    "capability_id": capability_id,
                    "accepted_at_apply": applied["accepts_requests"],
                    "currently_accepts_requests": accepts,
                    "drift": drift,
                }
            )

        all_drift = sorted(set(graph_drift + route_drift + capability_drift))
        if record["state"] == "released":
            readiness = "released"
        elif record["state"] != "active":
            readiness = record["state"]
        elif all_drift:
            readiness = "drifted"
        else:
            readiness = "configured_unverified"
        return {
            "schema_version": INFERENCE_TEAM_ADOPTION_SCHEMA_VERSION,
            "adoption_id": record["adoption_id"],
            "generation": record["generation"],
            "state": record["state"],
            "plan_id": record["plan"]["plan_id"],
            "plan_sha256": record["plan"]["plan_sha256"],
            "team_spec_ref": record["plan"]["team_spec_ref"],
            "team_name": record["plan"]["team_name"],
            "team_id": record["team_id"],
            "logical_team": {
                "present": current_team is not None,
                "drift": team_drift,
            },
            "capsules": capsule_rows,
            "routes": route_rows,
            "capabilities": capability_rows,
            "request_readiness_state": readiness,
            "drift": all_drift,
            "failure_code": record["failure_code"],
            "rollback_incomplete_owned_ids": list(
                record["rollback_incomplete_owned_ids"]
            ),
            "created_at_ns": record["created_at_ns"],
            "applied_at_ns": record["applied_at_ns"],
            "released_at_ns": record["released_at_ns"],
            "replayed": replayed,
            "adopted_routes_owned": False,
            "active_health_probes_performed": False,
            "private_endpoints_included": False,
            "mutates_state": False,
        }

    def required_capability_ids(self, adoption_id: str) -> tuple[str, ...]:
        record = self._load(adoption_id)
        if record is None:
            raise KeyError(adoption_id)
        return tuple(sorted(record["capability_evidence"]))

    def release(
        self,
        adoption_id: str,
        *,
        idempotency_key: str,
        operation_id: str,
        confirmed: bool,
    ) -> dict[str, Any]:
        if confirmed is not True:
            raise InferenceTeamAdoptionError(
                "logical team release requires explicit confirmation"
            )
        key = _identity(idempotency_key, "release idempotency_key")
        operation = _identity(operation_id, "release operation_id")
        with self._lock, self._process_lock():
            record = self._load(adoption_id)
            if record is None:
                raise KeyError(adoption_id)
            existing_key = record["release_idempotency_key"]
            if existing_key is not None and existing_key != key:
                raise InferenceTeamAdoptionError(
                    "release idempotency key differs from the recorded release"
                )
            if record["state"] == "released":
                return self.status(record["adoption_id"], model_routes=(), replayed=True)
            if record["state"] in {"applying", "releasing"} and existing_key is None:
                raise InferenceTeamAdoptionError(
                    f"adoption cannot be released while {record['state']}"
                )
            if record["state"] == "apply_failed" and not record[
                "rollback_incomplete_owned_ids"
            ]:
                raise InferenceTeamAdoptionError(
                    "failed adoption has no retained owned effects to release"
                )
            now = self._now()
            record = self._save(
                {
                    **record,
                    "state": "releasing",
                    "release_idempotency_key": key,
                    "release_operation_id": operation,
                    "updated_at_ns": now,
                }
            )
            self._emit(
                "models.inference_team.release.started",
                "Started release of one inference-team generation.",
                record,
                outcome="releasing",
            )
            incomplete = self._cancel_owned_capsules(
                record, command_prefix="team-release"
            )
            if not self._delete_owned_team(
                record, command_prefix="team-release-delete"
            ):
                incomplete.append(record["team_id"])
            now = self._now()
            record = self._save(
                {
                    **record,
                    "state": "release_failed" if incomplete else "released",
                    "updated_at_ns": now,
                    "released_at_ns": None if incomplete else now,
                    "failure_code": (
                        "team.release_incomplete" if incomplete else None
                    ),
                    "rollback_incomplete_owned_ids": incomplete,
                }
            )
            self._emit(
                (
                    "models.inference_team.release.failed"
                    if incomplete
                    else "models.inference_team.release.completed"
                ),
                (
                    "Inference-team release retained owned capsule survivors."
                    if incomplete
                    else "Released one inference-team generation."
                ),
                record,
                outcome=record["state"],
                level="ERROR" if incomplete else "INFO",
            )
            if incomplete:
                raise InferenceTeamAdoptionError(
                    "inference-team release is incomplete; inspect durable status"
                )
            return self.status(record["adoption_id"], model_routes=())

    def integrity_check(self) -> dict[str, Any]:
        with self._connection() as connection:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise InferenceTeamAdoptionError(
                    "inference-team adoption SQLite integrity check failed"
                )
            rows = connection.execute(
                "SELECT adoption_id,apply_idempotency_key,record_json,updated_at_ns "
                "FROM inference_team_adoptions ORDER BY adoption_id"
            ).fetchall()
        if len(rows) > MAX_INFERENCE_TEAM_ADOPTIONS:
            raise InferenceTeamAdoptionError("inference-team adoption store is overfull")
        state_counts: dict[str, int] = {}
        for row in rows:
            try:
                value = json.loads(bytes(row["record_json"]).decode("utf-8"))
            except (TypeError, UnicodeError, json.JSONDecodeError) as error:
                raise InferenceTeamAdoptionError(
                    "inference-team adoption record is invalid JSON"
                ) from error
            record = _record(value, routing_policy=self.routing_policy)
            if (
                record["adoption_id"] != row["adoption_id"]
                or record["apply_idempotency_key"] != row["apply_idempotency_key"]
                or record["updated_at_ns"] != row["updated_at_ns"]
            ):
                raise InferenceTeamAdoptionError(
                    "inference-team adoption row identity differs from its record"
                )
            state_counts[record["state"]] = state_counts.get(record["state"], 0) + 1
        return {
            "schema_version": INFERENCE_TEAM_ADOPTION_SCHEMA_VERSION,
            "adoption_count": len(rows),
            "state_counts": dict(sorted(state_counts.items())),
            "clean": not any(
                state in {"rollback_incomplete", "release_failed"}
                for state in state_counts
            ),
        }


def open_inference_team_adoption_authority(
    state_root: str | Path,
    *,
    fabric: InferenceTeamFabric,
    operation_log: OperationDebugLog | None = None,
    **kwargs: Any,
) -> InferenceTeamAdoptionAuthority | None:
    """The serve start's adoption authority, or None when its store cannot be opened.

    None is what the application services already read as "inference-team
    adoption is unavailable"; the reason goes to the failure log, the saved
    store is left untouched, and the rest of AR starts.
    """
    try:
        return InferenceTeamAdoptionAuthority(
            state_root, fabric=fabric, operation_log=operation_log, **kwargs
        )
    except Exception as exc:
        note_failure(
            "models.team_adoption.store_unavailable",
            "The saved inference-team adoption store could not be opened at start; "
            "inference-team adoption is unavailable until the store is repaired or "
            "removed.",
            component="models.team_adoption",
            error=exc,
            code="models.team_adoption.store_unavailable",
            outcome="degraded",
            log=operation_log,
        )
        return None


__all__ = [
    "INFERENCE_TEAM_ADOPTION_SCHEMA_VERSION",
    "InferenceTeamAdoptionAuthority",
    "InferenceTeamAdoptionError",
    "MAX_INFERENCE_TEAM_ADOPTIONS",
    "open_inference_team_adoption_authority",
]
