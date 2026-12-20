"""Production composition for explicit, isolated Agent Rocko self-building.

The authority joins the existing H4 candidate, H2 qualification, independent
evaluation, and review primitives.  It never edits the active source and it has
no promotion method: installed replacement remains an out-of-process guardian
transaction over a separately built complete portable envelope.
"""

from __future__ import annotations

import ast
import codecs
import difflib
import hashlib
import json
import os
import re
import stat
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from .candidate_qualification_authority import (
    create_candidate_qualification,
    record_candidate_evaluation,
    record_candidate_review,
)
from .bounded_json import read_bounded_bytes
from .group_launch import base_interpreter
from .contract_spine.candidate_delta import (
    CandidateQualification,
    candidate_content_hash,
)
from .contract_spine import SessionIdentity
from .distro_containment import DistroProcessContainment
from .global_resource_broker import GlobalResourceBroker
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from .harness_artifacts import ImmutableHarnessArtifact, ImmutableHarnessArtifactStore, _fsync_directory
from .harness_event_store import (
    HarnessEventSpec,
    HarnessEventStore,
    operation_stream_id,
)
from .mediated_self_build import (
    MediatedSelfBuildCandidatePreparer,
    mediated_self_build_plan_definition,
)
from .mediated_self_build_qualification import (
    IndependentMediatedSelfBuildPlanCompiler,
)
from .mediated_tool_contracts import MEDIATED_TOOL_SCHEMA_VERSION, MediatedToolContext
from .operation_debug_log import OperationDebugLog
from .installed_product_replacement import INSTALLED_PRODUCT_ENVELOPE_PATHS
from .retained_data_compatibility import (
    CONTRACT_PATH, MAX_CONTRACT_BYTES, assess_compatibility, contract_bytes, current_contract,
)
from .resource_contracts import AdmissionClass, ResourceVector
from .resource_governed_native_process import (
    DEFAULT_NATIVE_PROCESS_LOG_BYTES, ResourceGovernedNativeProcessRunner,
)
from .implementation_graph import ImplementationGraphIndex
from .self_build_qualification import (
    SelfBuildQualificationExecutor,
    SelfBuildQualificationOutcome,
    SelfBuildQualificationSpec,
)
from .self_build_workspace import (
    MAX_SELF_BUILD_CHANGES,
    MAX_SELF_BUILD_FILE_BYTES,
    SELF_BUILD_SCHEMA_VERSION,
    SelfBuildAssessmentRefused,
    SelfBuildGapAssessment,
    SelfBuildFileChange,
    SelfBuildEffectPolicy,
    SelfBuildCandidatePlan,
    SelfBuildCandidateNotFound,
    SelfBuildInvalidCandidateId,
    SelfBuildProposalReferenceError,
    SelfBuildSbom,
    SelfBuildWorkspaceAssembler,
    assess_capability_gap,
    self_build_refresh_guidance,
)


PRODUCTION_SELF_BUILD_SCHEMA_VERSION = 1


def _job_changes(rows: Any) -> tuple:
    """way2-2: a job author's rows as SelfBuildFileChange, unique paths, within the assembler's own change bound."""
    if isinstance(rows, (str, bytes)) or not isinstance(rows, Sequence) or not rows:
        raise ValueError("a job author's proposal needs at least one changed file")
    if len(rows) > MAX_SELF_BUILD_CHANGES:
        raise ValueError(f"a self-build takes at most {MAX_SELF_BUILD_CHANGES} changed files")
    changes = tuple(SelfBuildFileChange.from_dict(row) for row in rows)
    if len({change.path for change in changes}) != len(changes):
        raise ValueError("changes must target unique paths")
    return changes


def _job_base(assembler: Any, expected_base: str, changes: tuple) -> Any:
    """way2-2: the installed base is still the job's, and every row's before hash is the base's own."""
    observed = assembler.inspect_base()
    if observed.tree_sha256 != expected_base:
        raise ValueError("AR's installed source changed after the author job's copy was made; run the author step "
                         "again on a fresh copy")
    hashes = {path: digest for path, _size, digest in observed.files}
    for change in changes:
        if change.action == "add" and change.path in hashes:
            raise ValueError(f"add target already exists: {change.path}")
        if change.action in {"replace", "delete"} and hashes.get(change.path) != change.before_sha256:
            raise ValueError(f"candidate before hash differs: {change.path}")
    return observed


def _job_bytes(copy: Path, changes: tuple) -> dict:
    """way2-2: each add/replace row's bytes from the job's copy (a regular file, never a link), checked against its
    after_sha256 and size."""
    from .cli_job_fabric import _read_copy_file
    content: dict = {}
    for change in changes:
        if change.action == "delete":
            continue
        data = _read_copy_file(copy, change.path, MAX_SELF_BUILD_FILE_BYTES)
        if data is None or len(data) != change.size_bytes or hashlib.sha256(data).hexdigest() != change.after_sha256:
            raise ValueError(f"{change.path} in the job's copy differs from its row; run the author step again")
        content[change.path] = data
    return content


def host_self_build_resources(worker: ResourceVector) -> ResourceVector:
    """Derive offline H4 host capacity without reserving inference twice."""
    if not isinstance(worker, ResourceVector):
        raise TypeError("worker resources must be a ResourceVector")
    return replace(worker, vram_bytes_by_device={}, provider_slots_by_provider={},
        network_receive_bytes_per_second=0, network_send_bytes_per_second=0)


MAX_PRODUCTION_SELF_BUILD_JOURNAL_BYTES = 4 * 1024 * 1024
# Cover the served UI asset ceiling while retaining bounded line matching.
# Review output pages keep their separate, much smaller encoded-byte limit.
MAX_CANDIDATE_DIFF_FILE_BYTES = 512 * 1024
MAX_CANDIDATE_DIFF_FILE_LINES = 16384
MAX_CANDIDATE_REVIEW_PAGE_CHARACTERS = 16384
MAX_CANDIDATE_REVIEW_CONTENT_BYTES = 32 * 1024


def _review_page_end(text: str, offset: int, limit: int) -> int:
    """Keep escaped UTF-8 content bounded, leaving room for the tool envelope."""
    def fits(end):
        return len(json.dumps(text[offset:end], ensure_ascii=False).encode("utf-8")) <= MAX_CANDIDATE_REVIEW_CONTENT_BYTES

    end = min(offset + limit, len(text))
    if fits(end):
        return end
    low, high = offset, end
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low


_CHECK_IDS = ("check-product-contract", "check-python-static", "check-harness-behavior")
# Wave12: above the behavioral sandbox's own 240 s deadline, so that deadline reports cleanly first.
HARNESS_BEHAVIOR_TIMEOUT_SECONDS = 270
_LOCK_PATHS = (
    "packaging/linux/requirements/qualified-core-cp314.lock",
    "packaging/linux/requirements/qualified-foundation-cp314.lock",
)
_SOURCE_PATH_CANDIDATES = (
    "pyproject.toml",
    "src",
    "config",
    "contracts",
    "engines",
    "packaging",
    "native/windows_guardian/Cargo.toml",
    "native/windows_guardian/Cargo.lock",
    "native/windows_guardian/src",
    # Source146: the updater compares every guardian file, so a candidate must carry all of them.
    "native/windows_guardian/build.rs",
    "native/windows_guardian/resources",
)


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        _json_value(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dependency_lock_sha256(root: Path) -> str:
    rows = []
    for relative in _LOCK_PATHS:
        path = root.joinpath(*relative.split("/"))
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"qualified dependency lock is unavailable: {relative}")
        rows.append({"path": relative, "sha256": _file_sha256(path)})
    return _hash(rows)


def _identifier(value: Any, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 256
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-"
            for character in value
        )
    ):
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _nanosecond_timestamp(value: Any, field: str) -> int:
    """Return an exact positive nanosecond timestamp from its JSON representation.

    Hash-bound proposals use a decimal string because current nanosecond epoch
    values exceed JavaScript's exact integer range.  Positive integers remain
    accepted so proposals issued by an earlier local build can still be replayed.
    """

    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive integer or decimal string")
    if isinstance(value, int):
        selected = value
    elif (
        isinstance(value, str)
        and 1 <= len(value) <= 20
        and all("0" <= character <= "9" for character in value)
    ):
        selected = int(value)
    else:
        raise ValueError(f"{field} must be a positive integer or decimal string")
    if selected < 1:
        raise ValueError(f"{field} must be positive")
    return selected


class ProductionSelfBuildAuthority:
    """Durable two-phase candidate preparation and independent qualification."""

    def __init__(
        self,
        *,
        source_root: str | Path,
        state_root: str | Path,
        build_id: str,
        event_store: HarnessEventStore,
        artifact_store: ImmutableHarnessArtifactStore,
        event_session: SessionIdentity,
        resource_broker: GlobalResourceBroker | None,
        qualification_resources: ResourceVector | None,
        operation_log: OperationDebugLog,
        containment: DistroProcessContainment | None = None,
        implementation_graph: ImplementationGraphIndex | None = None,
    ) -> None:
        self.implementation_graph = implementation_graph
        self.source_root = Path(source_root).resolve(strict=True)
        self.state_root = Path(state_root).resolve(strict=False)
        self.build_id = _identifier(build_id, "build_id")
        if not isinstance(event_store, HarnessEventStore):
            raise TypeError("event_store must be a HarnessEventStore")
        if not isinstance(artifact_store, ImmutableHarnessArtifactStore):
            raise TypeError("artifact_store must be an ImmutableHarnessArtifactStore")
        if not isinstance(event_session, SessionIdentity):
            raise TypeError("event_session must be a SessionIdentity")
        if resource_broker is not None and not isinstance(
            resource_broker, GlobalResourceBroker
        ):
            raise TypeError("resource_broker must be a GlobalResourceBroker or null")
        if qualification_resources is not None and not isinstance(
            qualification_resources, ResourceVector
        ):
            raise TypeError("qualification_resources must be a ResourceVector or null")
        if (resource_broker is None) != (qualification_resources is None):
            raise ValueError(
                "resource_broker and qualification_resources must be enabled together"
            )
        if not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog")
        if containment is not None and not isinstance(
            containment, DistroProcessContainment
        ):
            raise TypeError("containment must be a DistroProcessContainment or null")
        source_paths = tuple(
            relative
            for relative in _SOURCE_PATH_CANDIDATES
            if self.source_root.joinpath(*relative.split("/")).exists()
        )
        if set(source_paths) != set(_SOURCE_PATH_CANDIDATES):
            missing = sorted(set(_SOURCE_PATH_CANDIDATES) - set(source_paths))
            raise ValueError(f"self-build source boundary is incomplete: {missing[0]}")
        self.policy = SelfBuildEffectPolicy(
            SELF_BUILD_SCHEMA_VERSION,
            "agent-rocko-production-self-build-v1",
            source_paths,
            (
                "artifact.write",
                "candidate.process",
                "candidate.read",
                "candidate.write",
            ),
            ("python",),
            False,
            50_000,
            512 * 1024 * 1024,
            4 * 1024 * 1024,
        )
        self.event_store = event_store
        self.artifact_store = artifact_store
        self.event_session = event_session
        self.resource_broker = resource_broker
        self.qualification_resources = qualification_resources
        self.operation_log = operation_log
        self.containment = containment
        self.dependency_lock_sha256 = _dependency_lock_sha256(self.source_root)
        self.sbom = SelfBuildSbom(
            SELF_BUILD_SCHEMA_VERSION,
            "sbom-agent-rocko-" + self.dependency_lock_sha256[:32],
            self.dependency_lock_sha256,
            (),
        )
        self.assembler = SelfBuildWorkspaceAssembler(
            self.source_root,
            self.state_root,
            policy=self.policy,
            operation_log=self.operation_log,
        )
        checker = self.source_root / "src/agent_rocko/self_build_static_qualification.py"
        if checker.is_symlink() or not checker.is_file():
            raise ValueError("host-owned self-build qualification executable is missing")
        common = (
            str(checker.resolve(strict=True)),
            "--candidate-root",
            ".",
        )
        behavioral_checker = Path(__file__).resolve().with_name(
            "self_build_behavioral_qualification.py"
        )
        regression_checker = behavioral_checker.with_name("self_build_regression_checks.py")
        if any(path.is_symlink() or not path.is_file() for path in (behavioral_checker, regression_checker)):
            raise ValueError("host-owned behavioral qualification executable is missing")
        self.qualification_templates = {
            "template-harness-behavior": SelfBuildQualificationSpec(
                SELF_BUILD_SCHEMA_VERSION,
                "check-harness-behavior",
                "agent-rocko-harness-behavior-evaluator",
                "python",
                (str(behavioral_checker), "--candidate-root", "."),
                None,
                HARNESS_BEHAVIOR_TIMEOUT_SECONDS,
            ),
            "template-product-contract": SelfBuildQualificationSpec(
                SELF_BUILD_SCHEMA_VERSION,
                "check-product-contract",
                "agent-rocko-product-contract-evaluator",
                "python",
                (
                    *common,
                    "--check",
                    "product",
                    "--expected-dependency-lock-sha256",
                    self.dependency_lock_sha256,
                ),
                None,
                120,
            ),
            "template-python-static": SelfBuildQualificationSpec(
                SELF_BUILD_SCHEMA_VERSION,
                "check-python-static",
                "agent-rocko-python-static-evaluator",
                "python",
                (
                    *common,
                    "--check",
                    "python",
                    "--expected-dependency-lock-sha256",
                    self.dependency_lock_sha256,
                ),
                None,
                300,
            ),
        }
        self.journal_root = self.state_root / "self-build" / "production"
        self.assessment_root = self.state_root / "self-build" / "assessments"
        self.journal_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.assessment_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.journal_root.is_symlink() or not self.journal_root.is_dir():
            raise ValueError("production self-build journal root must be real")
        if self.assessment_root.is_symlink() or not self.assessment_root.is_dir():
            raise ValueError("self-build assessment root must be real")

    @property
    def available(self) -> bool:
        return self.resource_broker is not None

    def _journal_path(self, candidate_id: str) -> Path:
        try:
            identifier = _identifier(candidate_id, "candidate_id")
        except ValueError as error:
            raise SelfBuildInvalidCandidateId(str(error)) from error
        token = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
        return self.journal_root / f"{token}.json"

    def _assessment_path(self, assessment_sha256: str) -> Path:
        if (
            not isinstance(assessment_sha256, str)
            or len(assessment_sha256) != 64
            or any(item not in "0123456789abcdef" for item in assessment_sha256)
        ):
            raise ValueError("assessment_sha256 must be lowercase SHA-256")
        return self.assessment_root / f"{assessment_sha256}.json"

    def record_assessment(
        self, assessment: Mapping[str, Any], *, assessment_sha256: str
    ) -> dict[str, Any]:
        """Persist one exact implementation-gap decision for candidate binding."""

        if not isinstance(assessment, Mapping):
            raise TypeError("assessment must be an object")
        normalized = _json_value(assessment)
        if _hash(normalized) != assessment_sha256:
            raise ValueError("assessment hash differs from its canonical content")
        path = self._assessment_path(assessment_sha256)
        encoded = _canonical_json(normalized)
        if len(encoded) > 64 * 1024:
            raise ValueError("assessment exceeds its byte bound")
        if path.is_file():
            observed = path.read_bytes()
            if observed != encoded:
                raise ValueError("assessment hash already identifies other content")
            return normalized
        handle, temporary_name = tempfile.mkstemp(prefix=".assessment-", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            _fsync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)
        return normalized

    def assessment(self, assessment_sha256: str) -> dict[str, Any]:
        path = self._assessment_path(assessment_sha256)
        if path.is_symlink() or not path.is_file():
            raise KeyError(assessment_sha256)
        payload = read_bounded_bytes(path, max_bytes=64 * 1024)
        value = json.loads(payload)
        if not isinstance(value, dict) or _hash(value) != assessment_sha256:
            raise ValueError("assessment failed integrity verification")
        return value

    def require_current_gap(self, assessment_sha256: str) -> dict[str, Any]:
        try:
            receipt = self.assessment(assessment_sha256)
        except KeyError as error:
            raise SelfBuildAssessmentRefused(
                "No recorded assessment matches gap_assessment_sha256. Call "
                "application.self_build.assess first, then copy its returned assessment_sha256 "
                "into propose. Do not invent a hash or repeat this proposal unchanged."
            ) from error
        except (TypeError, ValueError) as error:
            raise SelfBuildAssessmentRefused("Invalid assessment receipt. Run a fresh assessment.") from error
        refresh = "Refresh the implementation index and reassess."
        if receipt.get("observed_status") != "unknown" and not receipt.get("source_revision"):
            raise SelfBuildAssessmentRefused(
                f"{refresh} The recorded assessment predates source revision verification."
            )
        try:
            saved = SelfBuildGapAssessment.from_dict(receipt)
        except (KeyError, TypeError, ValueError) as error:
            raise SelfBuildAssessmentRefused(f"{refresh} The assessment receipt has an invalid shape.") from error
        if saved.unknown_reason is not None:
            raise SelfBuildAssessmentRefused(self_build_refresh_guidance(saved.unknown_reason))
        if not saved.gap_present:
            raise SelfBuildAssessmentRefused("self-build requires a recorded unresolved capability gap")
        if self.implementation_graph is None:
            raise SelfBuildAssessmentRefused(self_build_refresh_guidance("not_reconciled"))
        current = assess_capability_gap(
            self.implementation_graph,
            assessment_id=saved.assessment_id,
            requested_capability_id=saved.requested_capability_id,
            requirement_ids=saved.requirement_ids,
            evidence_sha256=saved.evidence_sha256,
            assessed_at_ns=saved.assessed_at_ns,
        )
        if current.unknown_reason is not None:
            raise SelfBuildAssessmentRefused(self_build_refresh_guidance(current.unknown_reason))
        if current != saved:
            raise SelfBuildAssessmentRefused(
                f"{refresh} The recorded gap differs from the current source revision or capability reconciliation."
            )
        return receipt

    def _write_journal(self, value: Mapping[str, Any]) -> None:
        normalized = dict(value)
        normalized.pop("journal_sha256", None)
        normalized["journal_sha256"] = _hash(normalized)
        encoded = _canonical_json(normalized)
        if len(encoded) > MAX_PRODUCTION_SELF_BUILD_JOURNAL_BYTES:
            raise ValueError("production self-build journal exceeds its byte bound")
        target = self._journal_path(normalized["candidate_id"])
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary_name = tempfile.mkstemp(prefix=".self-build-", dir=target.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            _fsync_directory(target.parent)
        finally:
            temporary.unlink(missing_ok=True)

    def _read_journal(self, candidate_id: str) -> dict[str, Any]:
        path = self._journal_path(candidate_id)
        if path.is_symlink():
            raise KeyError(candidate_id)
        if not path.is_file():
            if path.exists():
                raise KeyError(candidate_id)
            raise SelfBuildCandidateNotFound(candidate_id)
        payload = read_bounded_bytes(path, max_bytes=MAX_PRODUCTION_SELF_BUILD_JOURNAL_BYTES)
        try:
            value = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("production self-build journal is corrupt") from exc
        if not isinstance(value, dict) or value.get("candidate_id") != candidate_id:
            raise ValueError("production self-build journal identity is invalid")
        observed = value.pop("journal_sha256", None)
        if observed != _hash(value):
            raise ValueError("production self-build journal failed integrity verification")
        value["journal_sha256"] = observed
        return value

    def _candidate_lease(self, candidate_id):
        # Existing OS leases are nonblocking, cross-process and released on crash.
        # Serialize the whole read/execute/commit cycle only for this candidate.
        candidate_id = _identifier(candidate_id, 'candidate_id')
        digest = hashlib.sha256(candidate_id.encode('utf-8')).hexdigest()
        return self.event_store.acquire_execution_lease('self-build-candidate/' + digest)

    def _read_for_update(self, candidate_id):
        journal = self._read_journal(candidate_id)
        self._finish_pending_event(journal)
        return journal

    def _finish_pending_event(self, journal):
        pending = journal.get('pending_event')
        if pending is None:
            return
        self._emit(operation_id=journal['operation_id'], candidate_id=journal['candidate_id'],
            command_suffix=pending['command_suffix'], event_type=pending['event_type'],
            payload=pending['payload'], event_session=SessionIdentity(**pending['event_session']))
        journal.pop('pending_event')
        self._write_journal(journal)

    def _commit_event(self, journal, *, command_suffix, event_type, payload):
        # Save the result and its event together. An interrupted append/ack is
        # replayed with the original session and idempotent H1 command identity.
        if journal.get('pending_event') is not None:
            raise RuntimeError('candidate still has a pending completion event')
        journal['pending_event'] = dict(command_suffix=command_suffix, event_type=event_type,
            payload=payload, event_session=self.event_session.as_dict())
        self._write_journal(journal)
        self._finish_pending_event(journal)

    def _emit(
        self,
        *,
        operation_id: str,
        candidate_id: str,
        command_suffix: str,
        event_type: str,
        payload: Mapping[str, Any],
        event_session: SessionIdentity | None = None,
    ) -> None:
        session = self.event_session if event_session is None else event_session
        self.event_store.append_command(
            command_id=f"self-build:{candidate_id}:{command_suffix}",
            command={"candidate_id": candidate_id, "payload_sha256": _hash(payload)},
            stream_id=operation_stream_id(session, operation_id),
            stream_kind="operation",
            session=session,
            operation_id=operation_id,
            correlation_id=f"self-build/{candidate_id}",
            events=(HarnessEventSpec(event_type, dict(payload)),),
        )

    def _log(
        self,
        *,
        event_type: str,
        operation_id: str,
        candidate_id: str | None,
        details: Mapping[str, Any],
        outcome: str,
    ) -> None:
        correlation = {"operation_id": operation_id}
        if candidate_id is not None:
            correlation["candidate_id"] = candidate_id
        self.operation_log.emit(
            level="INFO" if outcome not in {"failed", "rejected"} else "ERROR",
            event_type=event_type,
            component="self_build.production",
            message="Processed an explicit production self-build phase.",
            correlation=correlation,
            details=dict(details),
            outcome=outcome,
            durable=True,
        )

    def status(self) -> dict[str, Any]:
        base = self.assembler.inspect_base()
        return {
            "schema_version": PRODUCTION_SELF_BUILD_SCHEMA_VERSION,
            "available": self.available,
            "base_build_id": self.build_id,
            "base_tree_sha256": base.tree_sha256,
            "base_manifest_sha256": base.manifest_sha256,
            "base_file_count": base.file_count,
            "base_total_bytes": base.total_bytes,
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "effect_policy": self.policy.as_dict(),
            "effect_policy_sha256": self.policy.sha256(),
            "required_check_ids": list(_CHECK_IDS),
            "regression_requirement": {
                "trigger": "new proposals changing Python files under src/agent_rocko/ or JavaScript/CSS/HTML under src/agent_rocko/ui/",
                "directory": "src/agent_rocko/self_build_tests",
                "pattern": "test_*.py",
                "direct_children_only": True,
                "required_actions": ["add", "replace", "patch"],
                "requirement": "An executable test change is required in at least one added, replaced or patched direct test_*.py child of src/agent_rocko/self_build_tests. Comments, formatting and leading docstrings do not qualify. Added files must contain a test_ function or method. Every regression module must contribute at least one test. This structural floor is not semantic proof; test relevance requires independent review.",
                "behavioral_coverage": "fixed host harness regressions and candidate unittest regressions, including Media request overlap, draft preservation, backend label parity, save retries and bounded batch cancellation; UI changes still require separate visual evidence",
                "javascript_tests": {
                    "command_factory": "agent_rocko.javascript_runtime.javascript_test_command",
                    "recipe": "From a direct test_*.py unittest, call javascript_test_command() + ['--input-type=module'], pass JavaScript source as subprocess.run input with text=True, capture_output=True and a bounded timeout, and assert a zero return code. Use import.meta or an explicit candidate file URL for imports. This runs the checksum-verified Linux Node interpreter with JIT disabled and a32MiB heap inside the existing sandbox; no Windows executable or npm is needed.",
                    "visual_evidence_required": True,
                },
            },
            "actions": [
                "candidate",
                "prepare",
                "promotion_handoff",
                "promotion_readiness",
                "propose",
                "qualify",
                "review",
                "status",
            ],
            "candidate_only": True,
            "network_allowed": False,
            "exact_approval_required": True,
            "qualification_uses_global_broker": self.available,
            "independent_review_required": True,
            "in_process_promotion_allowed": False,
            "installed_promotion_authority": "native_guardian",
        }

    def _preparer(
        self, *, proposer_capsule_id: str, gap_assessment_sha256: str
    ) -> MediatedSelfBuildCandidatePreparer:
        return MediatedSelfBuildCandidatePreparer(
            self.assembler,
            _identifier(proposer_capsule_id, "proposer_capsule_id"),
            self.build_id,
            gap_assessment_sha256,
            self.sbom,
            _CHECK_IDS,
            self.qualification_templates,
        )

    @staticmethod
    def _qualification_checks() -> list[dict[str, Any]]:
        return [
            {
                "check_id": "check-product-contract",
                "template_id": "template-product-contract",
                "depends_on_check_ids": [],
            },
            {
                "check_id": "check-python-static",
                "template_id": "template-python-static",
                "depends_on_check_ids": [],
            },
            {
                "check_id": "check-harness-behavior",
                "template_id": "template-harness-behavior",
                "depends_on_check_ids": ["check-product-contract", "check-python-static"],
            },
        ]

    def _require_executable_regression(self, preparer, arguments):
        changes, content_by_path = preparer._changes(arguments["changes"])
        self._require_regression_rows(changes, content_by_path)

    def _validate_plan_and_regression(self, preparer, arguments):
        try:
            preparer.validate_plan_arguments(arguments)
        except ValueError as exc:
            if str(exc).startswith("candidate change is outside declared source scope:"):
                self._require_executable_regression(preparer, arguments)
            raise
        self._require_executable_regression(preparer, arguments)

    def _delivered_config(self) -> frozenset:
        """way2-2 (order A): the config/ paths a candidate's install delivers, from the installed source's own updater
        (packaging/linux/update_application_source.py, EDITABLE_CONFIG): imported, never a copied list. Read only when
        a change touches config/."""
        import importlib.util
        helper = self.source_root / "packaging/linux/update_application_source.py"
        if helper.is_symlink() or not helper.is_file():
            raise ValueError("AR's installed source updater is missing, so no config/ change can be sealed")
        spec = importlib.util.spec_from_file_location("_agent_rocko_self_build_delivered_config", helper)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return frozenset("config/product/" + name for name in module.EDITABLE_CONFIG)

    def _require_delivered_config(self, changes) -> None:
        """way2-2 (order A): the install (update_application_source.plan, non-local) delivers src/, contracts/, engines/
        and EDITABLE_CONFIG only, and compares no other config/ file. A change to any other config/ file would be sealed,
        qualified and reviewed, and then never installed, with no word. Refused here, for both authors."""
        touched = [change.path for change in changes if change.path.startswith("config/")]
        if not touched:
            return
        outside = sorted(set(touched) - self._delivered_config())
        if outside:
            more = f" and {len(outside) - 1} more" if len(outside) > 1 else ""
            raise ValueError(f"{outside[0]}{more}: a self-build's install never delivers this configuration file; it "
                             "needs its own delivery, so nothing was sealed. Change only src/ files, or "
                             + " or ".join(sorted(self._delivered_config())))

    def _require_regression_rows(self, changes, content_by_path):
        """way2-2: _require_executable_regression's check on rows and their bytes, for the JSON author and the job.
        Order A: first, the config/ files the install delivers (the one point every author's path passes)."""
        self._require_delivered_config(changes)
        if not any(
            (change.path.startswith("src/agent_rocko/") and change.path.endswith(".py"))
            or (change.path.startswith("src/agent_rocko/ui/")
                and Path(change.path).suffix in {".js", ".mjs", ".css", ".html"})
            for change in changes
        ):
            return

        def structure(content, source_path):
            if not isinstance(content, bytes) or len(content) > 64 * 1024:
                raise ValueError("regression source must be bounded to 64 KiB")
            try:
                tree = ast.parse(content.decode("utf-8"))
                nodes = list(ast.walk(tree))
                if len(nodes) > 32768:
                    raise ValueError("regression AST exceeds node bound")
                has_test = any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_") for node in nodes)
                # Source143: qualification runs module-level test_ functions with unittest, so they must be plain,
                # take no arguments (no pytest fixtures) and not yield; a test class must be a TestCase (it has a
                # base). Say so now, not after qualification.
                def yields(function):
                    stack = list(function.body)
                    while stack:
                        current = stack.pop()
                        if isinstance(current, (ast.Yield, ast.YieldFrom)):
                            return True
                        if not isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                            stack.extend(ast.iter_child_nodes(current))
                    return False

                for node in tree.body:
                    problem = None
                    if isinstance(node, ast.ClassDef) and node.name.startswith("Test") and not node.bases:
                        methods = [item.name for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                                   and item.name.startswith("test_")]
                        if methods:
                            problem = f"{node.name}.{methods[0]} is in a class that is not a unittest.TestCase"
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                        positional = node.args.posonlyargs + node.args.args
                        required = [item.arg for item in positional[:len(positional) - len(node.args.defaults)]]
                        required += [item.arg for item, default in zip(node.args.kwonlyargs, node.args.kw_defaults)
                                     if default is None]
                        if isinstance(node, ast.AsyncFunctionDef):
                            problem = f"{node.name} is async"
                        elif yields(node):
                            problem = f"{node.name} is a generator"
                        elif required:
                            problem = f"{node.name} takes arguments ({', '.join(required)[:200]})"
                    if problem is not None:
                        raise ValueError(
                            f"Regression source {source_path}: {problem}. Qualification runs tests with unittest, so "
                            "pytest fixtures, plain test classes, async and generator tests do not run. Write a "
                            "no-argument test_ function or a unittest.TestCase method.")
                for node in nodes:
                    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                        if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
                            node.body = node.body[1:]
                return ast.dump(tree, include_attributes=False), has_test
            except SyntaxError as exc:
                # Report location and parser reason, never echo source text or
                # reinterpret escapes. Models must correct their exact proposal.
                raise ValueError(
                    f"Regression source {source_path} has invalid Python syntax at "
                    f"line {exc.lineno or 1}, column {exc.offset or 1}: {str(exc.msg)[:240]}. "
                    "after_content must contain source text with actual line breaks; "
                    "JSON-encode the source only once."
                ) from exc
            except (UnicodeError, RecursionError, MemoryError, OverflowError) as exc:
                raise ValueError("regression source has invalid or excessively deep AST") from exc

        qualifies = False
        for change in changes:
            path = Path(change.path)
            if not (
                path.parent == Path("src/agent_rocko/self_build_tests")
                and path.name.startswith("test_")
                and path.suffix == ".py"
                and path.stem.isidentifier()
                and change.action in {"add", "replace"}
            ):
                continue
            after, has_test = structure(content_by_path[change.path], change.path)
            if change.action == "add":
                qualifies = qualifies or has_test
            else:
                before_content = self.assembler.read_source_file(
                    change.path,
                    expected_sha256=change.before_sha256,
                )
                before, _ = structure(before_content, change.path)
                qualifies = qualifies or before != after
        if not qualifies:
            misplaced = [change.path for change in changes
                         if Path(change.path).name.startswith("test_")
                         and Path(change.path).suffix == ".py"
                         and Path(change.path).parent != Path("src/agent_rocko/self_build_tests")]
            location_hint = (
                " Provided test paths outside that directory: "
                + json.dumps(misplaced[:4], ensure_ascii=True)[:1024]
                + ". Every path is relative to the repository root; include "
                "src/agent_rocko/self_build_tests/ before the test filename."
            ) if misplaced else ""
            raise ValueError(
                "Python or UI source changes under src/agent_rocko/ require an executable test change "
                "in a direct src/agent_rocko/self_build_tests/test_*.py file. "
                "Comments, formatting and leading docstrings do not qualify; added files "
                "must contain a test_ function or method. Relevance requires independent review."
                + location_hint
            )

    def propose(
        self,
        *,
        operation_id: str,
        proposer_capsule_id: str,
        gap_assessment_sha256: str,
        changes: Sequence[Mapping[str, Any]],
        proposed_at_ns: int | None = None,
        request_operation_id: str | None = None,
        request_workload_id: str | None = None,
    ) -> dict[str, Any]:
        operation_id = _identifier(operation_id, "operation_id")
        proposer_capsule_id = _identifier(
            proposer_capsule_id, "proposer_capsule_id"
        )
        if request_operation_id is not None or request_workload_id is not None:
            request_operation_id = _identifier(request_operation_id, "request_operation_id")
            request_workload_id = _identifier(request_workload_id, "request_workload_id")
        assessment = self.require_current_gap(gap_assessment_sha256)
        preparer = self._preparer(
            proposer_capsule_id=proposer_capsule_id,
            gap_assessment_sha256=gap_assessment_sha256,
        )
        arguments = {
            "expected_base_tree_sha256": self.assembler.inspect_base().tree_sha256,
            "changes": [_json_value(dict(item)) for item in changes],
            "qualification_checks": self._qualification_checks(),
        }
        mediated_self_build_plan_definition().validate_arguments(arguments)
        # A proposal already contains the exact new UTF-8 text. Resolve its
        # digest on the host before sealing the proposal for approval. Supplied
        # hashes remain assertions: the preparer must still verify them, along
        # with every required preimage and the unchanged content/path bounds.
        for change in arguments["changes"]:
            if (change["action"] in {"add", "replace"}
                    and "expected_after_sha256" not in change
                    and "after_content" in change):
                change["expected_after_sha256"] = hashlib.sha256(
                    change["after_content"].encode("utf-8")
                ).hexdigest()
        # Validate all hashes, actions, paths, uniqueness, and the fixed independent
        # check DAG without assembling or writing a candidate.
        self._validate_plan_and_regression(preparer, arguments)
        timestamp = max(time.time_ns(), 1) if proposed_at_ns is None else proposed_at_ns
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp < 1:
            raise ValueError("proposed_at_ns must be positive")
        proposal = {
            "schema_version": PRODUCTION_SELF_BUILD_SCHEMA_VERSION,
            "operation_id": operation_id,
            "proposer_capsule_id": proposer_capsule_id,
            "gap_assessment_sha256": gap_assessment_sha256,
            "arguments": arguments,
            # JSON numbers cannot preserve current epoch nanoseconds in browser
            # clients.  This value participates in the approval hash, so expose
            # its exact decimal representation rather than a lossy number.
            "proposed_at_ns": str(timestamp),
            "candidate_only": True,
            "qualification_required": True,
            "review_required": True,
            "promotion_performed": False,
        }
        request_sha256 = _hash(proposal)
        saved = {}
        if request_operation_id is not None:
            # Publish only after validating the entire proposal. The reference is
            # content-addressed, but access remains bound to the actual workload.
            artifact = self.artifact_store.put_bytes(
                _canonical_json(proposal),
                media_type="application/vnd.agent-rocko.self-build-proposal+json",
            )
            record = dict(schema_version=1, proposal_ref=request_sha256,
                proposer_capsule_id=proposer_capsule_id,
                request_operation_id=request_operation_id, request_workload_id=request_workload_id,
                artifact=artifact.as_dict())
            self.event_store.append_command(
                command_id="self-build-proposal:" + _hash(record), command=record,
                stream_id=operation_stream_id(self.event_session, request_operation_id),
                stream_kind="operation", session=self.event_session,
                operation_id=request_operation_id,
                correlation_id="self-build-proposal:" + _hash(
                    [request_workload_id, proposer_capsule_id, request_sha256]),
                events=(HarnessEventSpec("self_build.proposal.saved", record),),
            )
            saved = {"proposal_ref": request_sha256, "next_tool": "application.self_build.prepare_saved"}
        self._log(
            event_type="self_build.production.proposed",
            operation_id=operation_id,
            candidate_id=None,
            details={
                "request_sha256": request_sha256,
                "proposer_capsule_id": proposer_capsule_id,
                "change_count": len(arguments["changes"]),
                "changed_paths": sorted(item["path"] for item in arguments["changes"]),
                "requested_capability_id": assessment.get(
                    "requested_capability_id"
                ),
            },
            outcome="approval_required",
        )
        return {
            **saved,
            "proposal": proposal,
            "request_sha256": request_sha256,
            "approval_required": True,
            "approval_effect": "seal_candidate_only",
            "source_mutation_allowed": False,
            "qualification_execution_performed": False,
            "promotion_performed": False,
        }

    def saved_proposal(
        self, proposal_ref: str, *, request_operation_id: str,
        request_workload_id: str, proposer_capsule_id: str,
    ) -> dict[str, Any]:
        """Resolve immutable bytes in the trusted caller's workload, including after restart."""
        if not isinstance(proposal_ref, str) or re.fullmatch("[0-9a-f]{64}", proposal_ref) is None:
            raise SelfBuildProposalReferenceError("proposal_ref must be the exact reference returned by propose")
        for name, value in (("request_operation_id", request_operation_id),
                            ("request_workload_id", request_workload_id),
                            ("proposer_capsule_id", proposer_capsule_id)):
            _identifier(value, name)
        records = self.event_store.read_correlation(
            operation_stream_id(self.event_session, request_operation_id),
            "self-build-proposal:" + _hash([request_workload_id, proposer_capsule_id, proposal_ref]),
            limit=1,
        )
        if not records:
            raise SelfBuildProposalReferenceError("No saved proposal matches this caller and workload")
        event = records[0]
        record = dict(event.payload)
        expected = dict(schema_version=1, proposal_ref=proposal_ref,
            proposer_capsule_id=proposer_capsule_id, request_operation_id=request_operation_id,
            request_workload_id=request_workload_id, artifact=record.get("artifact"))
        if event.event_type != "self_build.proposal.saved" or record != expected:
            raise ValueError("saved proposal ownership record failed integrity verification")
        artifact = ImmutableHarnessArtifact(**record["artifact"])
        raw = self.artifact_store.read(artifact)
        proposal = json.loads(raw)
        if (artifact.sha256 != proposal_ref or _hash(proposal) != proposal_ref
                or not isinstance(proposal, dict)
                or proposal.get("proposer_capsule_id") != proposer_capsule_id):
            raise ValueError("saved proposal bytes failed integrity verification")
        return proposal

    def prepare(
        self,
        proposal: Mapping[str, Any],
        *,
        expected_request_sha256: str,
        approval_id: str,
        approved_by: str,
        authored_by: str | None = None,
        task_grant: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        if not self.available:
            raise RuntimeError("candidate preparation requires the global H2 broker")
        # Source156: under a task grant the record names the grant, its exact reference and the author separately.
        authority = {} if task_grant is None else {"authored_by": _identifier(authored_by, "authored_by"),
                                                   "task_grant": dict(task_grant)}
        if not isinstance(proposal, Mapping):
            raise TypeError("proposal must be an object")
        normalized = dict(proposal)
        expected_fields = {
            "schema_version",
            "operation_id",
            "proposer_capsule_id",
            "gap_assessment_sha256",
            "arguments",
            "proposed_at_ns",
            "candidate_only",
            "qualification_required",
            "review_required",
            "promotion_performed",
        }
        if set(normalized) != expected_fields:
            raise ValueError("proposal has an invalid shape")
        if (
            normalized["schema_version"] != PRODUCTION_SELF_BUILD_SCHEMA_VERSION
            or normalized["candidate_only"] is not True
            or normalized["qualification_required"] is not True
            or normalized["review_required"] is not True
            or normalized["promotion_performed"] is not False
        ):
            raise ValueError("proposal authority claims are invalid")
        request_sha256 = _hash(normalized)
        if expected_request_sha256 != request_sha256:
            raise ValueError("approval hash differs from the exact proposal")
        approval_id = _identifier(approval_id, "approval_id")
        approved_by = _identifier(approved_by, "approved_by")
        operation_id = _identifier(normalized["operation_id"], "operation_id")
        preparer = self._preparer(
            proposer_capsule_id=normalized["proposer_capsule_id"],
            gap_assessment_sha256=normalized["gap_assessment_sha256"],
        )
        arguments = mediated_self_build_plan_definition().validate_arguments(
            normalized["arguments"]
        )
        proposed_at_ns = _nanosecond_timestamp(
            normalized["proposed_at_ns"], "proposal.proposed_at_ns"
        )
        now_ns = max(time.time_ns(), proposed_at_ns)
        preview_context = MediatedToolContext(
            self.source_root,
            operation_id,
            "self-build-prepare-" + request_sha256[:32],
            "self-build-" + request_sha256[:40],
            "self-build-preview-" + request_sha256[:32],
            1,
            now_ns,
        )
        try:
            candidate_id = preparer.candidate_id_for_plan(preview_context, arguments)
        except ValueError:
            self.require_current_gap(normalized["gap_assessment_sha256"])
            raise
        with self._candidate_lease(candidate_id):
            try:
                replay = self._read_for_update(candidate_id)
            except SelfBuildCandidateNotFound:
                replay = None
            if replay is not None:
                approval = replay["approval"]
                if (
                    replay["request_sha256"] != request_sha256
                    or approval["approval_id"] != approval_id
                    or approval["approved_by"] != approved_by
                ):
                    raise ValueError("candidate already belongs to another exact approval")
                self.assembler.load_candidate(candidate_id)
                return {
                    **replay["prepared"],
                    "approval": approval,
                    "preparation_artifact": replay["preparation_artifact"],
                    "replayed": True,
                }
            self.require_current_gap(normalized["gap_assessment_sha256"])
            self._validate_plan_and_regression(preparer, arguments)
            resource_request = GlobalResourceRequest(
                GLOBAL_RESOURCE_SCHEMA_VERSION,
                "self-build-prepare-" + request_sha256[:40],
                operation_id,
                "self-build-prepare-" + request_sha256[:32],
                "build",
                normalized["proposer_capsule_id"],
                AdmissionClass("batch"),
                self.qualification_resources,
                now_ns,
                10 * 60 * 1_000_000_000,
                100,
                False,
                exclusive_workspace_ids=("agent-rocko-self-build-source",),
            )
            admission = self.resource_broker.admit(resource_request, now_ns=now_ns)
            if not admission.admitted or admission.receipt is None:
                raise RuntimeError(f"self-build preparation backpressured: {admission.reason}")
            receipt = admission.receipt
            context = MediatedToolContext(
                self.source_root,
                operation_id,
                resource_request.workload_id,
                "self-build-" + request_sha256[:40],
                receipt.lease_id,
                receipt.fencing_token,
                now_ns,
            )
            preparation_succeeded = False
            try:
                prepared = dict(preparer.prepare_plan(context, arguments))
                preparation_succeeded = True
            finally:
                self.resource_broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=resource_request.owner_instance_id,
                    operation_id=operation_id,
                    now_ns=max(time.time_ns(), now_ns),
                    reason=(
                        "self_build_candidate_preparation_completed"
                        if preparation_succeeded
                        else "self_build_candidate_preparation_failed"
                    ),
                )
            artifact = self.artifact_store.put_bytes(
                _canonical_json(prepared),
                media_type="application/vnd.agent-rocko.self-build-preparation+json",
            )
            journal = {
                "schema_version": PRODUCTION_SELF_BUILD_SCHEMA_VERSION,
                "candidate_id": prepared["candidate_id"],
                "operation_id": operation_id,
                "request_sha256": request_sha256,
                "proposal_artifact": self.artifact_store.put_bytes(
                    _canonical_json(normalized),
                    media_type="application/vnd.agent-rocko.self-build-proposal+json",
                ).as_dict(),
                "approval": {
                    "approval_id": approval_id,
                    "approved_by": approved_by,
                    "approved_at_ns": now_ns,
                    **authority,
                },
                "preparation_artifact": artifact.as_dict(),
                "prepared": prepared,
                "qualification_started_at_ns": None,
                "qualification_outcome": None,
                "candidate_qualification": None,
                "promotion_handoff": None,
                "updated_at_ns": max(time.time_ns(), now_ns),
            }
            event_payload = {
                "candidate_id": prepared["candidate_id"],
                "build_id": prepared["build_id"],
                "request_sha256": request_sha256,
                "approval_id": approval_id,
                "approved_by": approved_by,
                "preparation_artifact": artifact.as_dict(),
                "resource_receipt_sha256": receipt.request_sha256,
                "source_repository_unchanged": prepared["source_repository_unchanged"],
            }
            self._commit_event(
                journal,
                command_suffix="prepared",
                event_type="self_build.production.candidate_prepared",
                payload=event_payload,
            )
            self._log(
                event_type="self_build.production.candidate_prepared",
                operation_id=operation_id,
                candidate_id=prepared["candidate_id"],
                details={
                    "build_id": prepared["build_id"],
                    "request_sha256": request_sha256,
                    "change_count": prepared["change_count"],
                    "preparation_artifact_sha256": artifact.sha256,
                },
                outcome="sealed",
            )
            return {
                **prepared,
                "approval": journal["approval"],
                "preparation_artifact": artifact.as_dict(),
                "replayed": False,
            }

    def propose_job(
        self,
        *,
        operation_id: str,
        proposer_capsule_id: str,
        gap_assessment_sha256: str,
        job_run: str,
        base_tree_sha256: str,
        rows: Sequence[Mapping[str, Any]],
        copy: Path,
        request_operation_id: str,
        request_workload_id: str,
        proposed_at_ns: int | None = None,
    ) -> dict[str, Any]:
        """way2-2 (road line 6): the host's proposal for a CLI job author's rows (cli_job_fabric.self_build_job_plan),
        saved for the author's own workload exactly as propose() saves one, so prepare_saved's grant check and
        staged_self_build's author check read it unchanged. Whole-file add/replace/delete rows with their hashes; the
        bytes stay in the job's copy. Fix round (point 3): before anything is saved, each row's bytes are read from the
        copy and checked, and the regression rule is applied, so a change the seal would refuse never reaches
        prepare_saved's grant check and never takes a candidate slot; prepare_from_job checks both again. The same
        recorded-gap rule as propose(); the assembler's own bounds, not the JSON tool's 8 changes."""
        operation_id = _identifier(operation_id, "operation_id")
        proposer_capsule_id = _identifier(proposer_capsule_id, "proposer_capsule_id")
        request_operation_id = _identifier(request_operation_id, "request_operation_id")
        request_workload_id = _identifier(request_workload_id, "request_workload_id")
        job_run = _identifier(job_run, "job_run")
        self.require_current_gap(gap_assessment_sha256)
        changes = _job_changes(rows)
        _job_base(self.assembler, base_tree_sha256, changes)
        self._require_regression_rows(changes, _job_bytes(Path(copy), changes))
        timestamp = max(time.time_ns(), 1) if proposed_at_ns is None else proposed_at_ns
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp < 1:
            raise ValueError("proposed_at_ns must be positive")
        proposal = {
            "schema_version": PRODUCTION_SELF_BUILD_SCHEMA_VERSION,
            "operation_id": operation_id,
            "proposer_capsule_id": proposer_capsule_id,
            "gap_assessment_sha256": gap_assessment_sha256,
            "arguments": {
                "expected_base_tree_sha256": base_tree_sha256,
                "job": {"run": job_run, "rows": [change.as_dict() for change in changes]},
                "qualification_checks": self._qualification_checks(),
            },
            "proposed_at_ns": str(timestamp),
            "candidate_only": True,
            "qualification_required": True,
            "review_required": True,
            "promotion_performed": False,
        }
        request_sha256 = _hash(proposal)
        artifact = self.artifact_store.put_bytes(
            _canonical_json(proposal),
            media_type="application/vnd.agent-rocko.self-build-proposal+json",
        )
        record = dict(schema_version=1, proposal_ref=request_sha256,
            proposer_capsule_id=proposer_capsule_id,
            request_operation_id=request_operation_id, request_workload_id=request_workload_id,
            artifact=artifact.as_dict())
        self.event_store.append_command(
            command_id="self-build-proposal:" + _hash(record), command=record,
            stream_id=operation_stream_id(self.event_session, request_operation_id),
            stream_kind="operation", session=self.event_session,
            operation_id=request_operation_id,
            correlation_id="self-build-proposal:" + _hash(
                [request_workload_id, proposer_capsule_id, request_sha256]),
            events=(HarnessEventSpec("self_build.proposal.saved", record),),
        )
        self._log(
            event_type="self_build.production.proposed",
            operation_id=operation_id,
            candidate_id=None,
            details={
                "request_sha256": request_sha256,
                "proposer_capsule_id": proposer_capsule_id,
                "change_count": len(changes),
                "changed_paths": [change.path for change in changes][:64],
                "author": "cli_job",
                "job_run": job_run,
            },
            outcome="approval_required",
        )
        return {"proposal_ref": request_sha256, "proposal": proposal, "request_sha256": request_sha256}

    def prepare_from_job(
        self,
        proposal: Mapping[str, Any],
        *,
        expected_request_sha256: str,
        copy: Path,
        approval_id: str,
        approved_by: str,
        authored_by: str,
        task_grant: Mapping[str, str],
    ) -> dict[str, Any]:
        """way2-2 (road line 6): prepare()'s sealed candidate from a job author's saved proposal (propose_job). The
        same journal, event, log, resource admission and replay as prepare(); the same regression rule; the base tree
        checked again and every add/replace row's bytes read from the job's copy and checked against after_sha256.
        Its approval is the task grant prepare_saved's own check returned (approved_by "task-grant/<event_id>")."""
        if not self.available:
            raise RuntimeError("candidate preparation requires the global H2 broker")
        authority = {"authored_by": _identifier(authored_by, "authored_by"), "task_grant": dict(task_grant)}
        if not isinstance(proposal, Mapping):
            raise TypeError("proposal must be an object")
        normalized = _json_value(proposal)
        if set(normalized) != {"schema_version", "operation_id", "proposer_capsule_id", "gap_assessment_sha256",
                               "arguments", "proposed_at_ns", "candidate_only", "qualification_required",
                               "review_required", "promotion_performed"}:
            raise ValueError("proposal has an invalid shape")
        if (
            normalized["schema_version"] != PRODUCTION_SELF_BUILD_SCHEMA_VERSION
            or normalized["candidate_only"] is not True
            or normalized["qualification_required"] is not True
            or normalized["review_required"] is not True
            or normalized["promotion_performed"] is not False
        ):
            raise ValueError("proposal authority claims are invalid")
        request_sha256 = _hash(normalized)
        if expected_request_sha256 != request_sha256:
            raise ValueError("approval hash differs from the exact proposal")
        arguments = normalized["arguments"]
        if (not isinstance(arguments, dict)
                or set(arguments) != {"expected_base_tree_sha256", "job", "qualification_checks"}
                or not isinstance(arguments["job"], dict) or set(arguments["job"]) != {"run", "rows"}):
            raise ValueError("job proposal has an invalid shape")
        if arguments["qualification_checks"] != self._qualification_checks():
            raise ValueError("job proposal must use the fixed independent checks")
        approval_id = _identifier(approval_id, "approval_id")
        approved_by = _identifier(approved_by, "approved_by")
        operation_id = _identifier(normalized["operation_id"], "operation_id")
        job_run = _identifier(arguments["job"]["run"], "job_run")
        preparer = self._preparer(
            proposer_capsule_id=normalized["proposer_capsule_id"],
            gap_assessment_sha256=normalized["gap_assessment_sha256"],
        )
        changes = _job_changes(arguments["job"]["rows"])
        expected_base = arguments["expected_base_tree_sha256"]
        qualification_plan = preparer._qualification_plan(arguments["qualification_checks"])
        qualification_plan_sha256 = hashlib.sha256(_canonical_json(list(qualification_plan))).hexdigest()
        now_ns = max(time.time_ns(), _nanosecond_timestamp(normalized["proposed_at_ns"], "proposal.proposed_at_ns"))
        preview_context = MediatedToolContext(
            self.source_root,
            operation_id,
            "self-build-prepare-" + request_sha256[:32],
            "self-build-" + request_sha256[:40],
            "self-build-preview-" + request_sha256[:32],
            1,
            now_ns,
        )
        candidate_id = preparer._candidate_id_for_validated_plan(
            preview_context, expected_base=expected_base, changes=changes,
            qualification_plan_sha256=qualification_plan_sha256)
        with self._candidate_lease(candidate_id):
            try:
                replay = self._read_for_update(candidate_id)
            except SelfBuildCandidateNotFound:
                replay = None
            if replay is not None:
                approval = replay["approval"]
                if (
                    replay["request_sha256"] != request_sha256
                    or approval["approval_id"] != approval_id
                    or approval["approved_by"] != approved_by
                ):
                    raise ValueError("candidate already belongs to another exact approval")
                self.assembler.load_candidate(candidate_id)
                return {
                    **replay["prepared"],
                    "approval": approval,
                    "preparation_artifact": replay["preparation_artifact"],
                    "replayed": True,
                }
            self.require_current_gap(normalized["gap_assessment_sha256"])
            observed_base = _job_base(self.assembler, expected_base, changes)
            content_by_path = _job_bytes(Path(copy), changes)
            self._require_regression_rows(changes, content_by_path)
            resource_request = GlobalResourceRequest(
                GLOBAL_RESOURCE_SCHEMA_VERSION,
                "self-build-prepare-" + request_sha256[:40],
                operation_id,
                "self-build-prepare-" + request_sha256[:32],
                "build",
                normalized["proposer_capsule_id"],
                AdmissionClass("batch"),
                self.qualification_resources,
                now_ns,
                10 * 60 * 1_000_000_000,
                100,
                False,
                exclusive_workspace_ids=("agent-rocko-self-build-source",),
            )
            admission = self.resource_broker.admit(resource_request, now_ns=now_ns)
            if not admission.admitted or admission.receipt is None:
                raise RuntimeError(f"self-build preparation backpressured: {admission.reason}")
            receipt = admission.receipt
            preparation_succeeded = False
            try:
                plan = SelfBuildCandidatePlan(
                    SELF_BUILD_SCHEMA_VERSION,
                    candidate_id,
                    operation_id,
                    preparer.proposer_capsule_id,
                    preparer.base_build_id,
                    expected_base,
                    self.assembler.policy.sha256(),
                    preparer.gap_assessment_sha256,
                    preparer.sbom.dependency_lock_sha256,
                    changes,
                    preparer.required_check_ids,
                    now_ns,
                )
                build = self.assembler.assemble_and_seal(
                    plan, content_by_path=content_by_path, sbom=preparer.sbom, sealed_at_ns=now_ns)
                self.assembler.verify_build(build)
                # The same fields prepare_plan returns (mediated_self_build.py), so qualify and review read it alike.
                prepared = {
                    "schema_version": MEDIATED_TOOL_SCHEMA_VERSION,
                    "candidate_id": build.candidate_id,
                    "build_id": build.build_id,
                    "build_sha256": build.sha256(),
                    "plan_sha256": build.plan_sha256,
                    "base_tree_sha256": build.base_tree_sha256,
                    "candidate_tree_sha256": build.tree.tree_sha256,
                    "candidate_manifest_sha256": build.tree.manifest_sha256,
                    "sbom_sha256": build.sbom_sha256,
                    "dependency_lock_sha256": build.dependency_lock_sha256,
                    "required_check_ids": list(build.required_check_ids),
                    "file_count": build.tree.file_count,
                    "total_bytes": build.tree.total_bytes,
                    "changes": [item.as_dict() for item in plan.changes],
                    "change_count": len(plan.changes),
                    "candidate_plan": plan.as_dict(),
                    "qualification_plan": list(qualification_plan),
                    "qualification_plan_sha256": qualification_plan_sha256,
                    "source_repository_unchanged": self.assembler.inspect_base() == observed_base,
                    "qualification_execution_performed": False,
                    "review_performed": False,
                    "promotion_performed": False,
                }
                preparation_succeeded = True
            finally:
                self.resource_broker.release(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=resource_request.owner_instance_id,
                    operation_id=operation_id,
                    now_ns=max(time.time_ns(), now_ns),
                    reason=(
                        "self_build_candidate_preparation_completed"
                        if preparation_succeeded
                        else "self_build_candidate_preparation_failed"
                    ),
                )
            artifact = self.artifact_store.put_bytes(
                _canonical_json(prepared),
                media_type="application/vnd.agent-rocko.self-build-preparation+json",
            )
            journal = {
                "schema_version": PRODUCTION_SELF_BUILD_SCHEMA_VERSION,
                "candidate_id": prepared["candidate_id"],
                "operation_id": operation_id,
                "request_sha256": request_sha256,
                "proposal_artifact": self.artifact_store.put_bytes(
                    _canonical_json(normalized),
                    media_type="application/vnd.agent-rocko.self-build-proposal+json",
                ).as_dict(),
                "approval": {
                    "approval_id": approval_id,
                    "approved_by": approved_by,
                    "approved_at_ns": now_ns,
                    **authority,
                },
                "preparation_artifact": artifact.as_dict(),
                "prepared": prepared,
                "qualification_started_at_ns": None,
                "qualification_outcome": None,
                "candidate_qualification": None,
                "promotion_handoff": None,
                "updated_at_ns": max(time.time_ns(), now_ns),
            }
            event_payload = {
                "candidate_id": prepared["candidate_id"],
                "build_id": prepared["build_id"],
                "request_sha256": request_sha256,
                "approval_id": approval_id,
                "approved_by": approved_by,
                "preparation_artifact": artifact.as_dict(),
                "resource_receipt_sha256": receipt.request_sha256,
                "source_repository_unchanged": prepared["source_repository_unchanged"],
            }
            self._commit_event(
                journal,
                command_suffix="prepared",
                event_type="self_build.production.candidate_prepared",
                payload=event_payload,
            )
            self._log(
                event_type="self_build.production.candidate_prepared",
                operation_id=operation_id,
                candidate_id=prepared["candidate_id"],
                details={
                    "build_id": prepared["build_id"],
                    "request_sha256": request_sha256,
                    "change_count": prepared["change_count"],
                    "preparation_artifact_sha256": artifact.sha256,
                    "author": "cli_job",
                    "job_run": job_run,
                },
                outcome="sealed",
            )
            return {
                **prepared,
                "approval": journal["approval"],
                "preparation_artifact": artifact.as_dict(),
                "replayed": False,
            }

    def candidate(self, candidate_id: str) -> dict[str, Any]:
        journal = self._read_journal(candidate_id)
        self.assembler.load_candidate(candidate_id)
        return journal

    def baseline(self, candidate_id: str, *, cancellation=None) -> dict[str, Any]:
        from .self_build_baseline import run_baseline
        with self._candidate_lease(candidate_id):
            self._read_for_update(candidate_id)
            return run_baseline(self, candidate_id, cancellation=cancellation)

    def _qualification_summaries(self, outcome):
        from .self_build_baseline import execution_summary
        return [dict(log_sha256=row['log_sha256'], status=row['status'],
                     returncode=row['returncode'], summary=execution_summary(self, row))
                for row in (outcome or {}).get('native_results', ())]

    def review_summary(self, candidate_id: str) -> dict[str, Any]:
        from .self_build_task_tools import candidate_review_projection, baseline_result_projection
        from .self_build_baseline import execution_summary
        journal = self.candidate(candidate_id)
        summaries = self._qualification_summaries(journal.get('qualification_outcome'))
        baseline = journal.get('baseline_result')
        if baseline is not None:
            baseline = baseline_result_projection(baseline)
            # Older saved summaries omitted diagnostics for completed but invalid
            # baseline runs. Re-read the exact bounded log without rerunning tests
            # or changing the journal; unavailable summaries stay explicit.
            if baseline.get('native_result') is not None:
                baseline['summary'] = execution_summary(self, journal['baseline_result']['native_result'])
        return {**candidate_review_projection(journal), 'schema_version': 2,
                'check_summaries': summaries, 'baseline_result': baseline,
                'preparation_evidence': {
                    'tool_id': 'application.self_build.review_provenance',
                    'candidate_id': candidate_id,
                    'documents': ['assessment', 'proposal', 'preparation', 'source'],
                    'guidance': 'Read only preparation evidence needed by the task. Follow next_offset '
                        'for complete documents. Source is a read-time observation, not installation readiness.',
                },
                'review_guidance': 'This includes review_state identities; another state read is unnecessary. '
                    'Use check counts and failure_log_tail already supplied here. Read qualification_log only '
                    'for missing diagnostics or a specific unresolved question; do not repeat a supplied page. '
                    'A verified blocking failure is sufficient to reject: inspect only the source needed for '
                    'actionable repair findings, record your independent rejection and return the workflow verdict. '
                    'Approval requires review of every changed diff and all required checks. '
                    'For UI changes, check overlapping requests, preserved drafts, cancellation, lost-response retries '
                    'and client/backend agreement where affected; isolated callback or copy assertions do not prove integration. '
                    'Copy review_inputs into review with your stable review_id and independent verdict. '
                    'Baseline evidence is separate from passing candidate qualification; neither is approval.'}

    def candidate_provenance(self, candidate_id: str, *, document: str, offset=0, limit=2048):
        from .self_build_provenance import candidate_provenance
        return candidate_provenance(self, candidate_id, document=document, offset=offset, limit=limit)

    def _review_plan(self, candidate_id: str, *, verify_tree: bool = True):
        journal = self._read_journal(candidate_id)
        prepared = journal["prepared"]
        plan = SelfBuildCandidatePlan.from_dict(prepared["candidate_plan"])
        has_journal_bindings = all(
            key in prepared for key in ("build_id", "build_sha256", "candidate_tree_sha256")
        )
        effective_verify = verify_tree or not has_journal_bindings
        build = self.assembler.load_candidate(candidate_id, verify_tree=effective_verify)
        if plan.candidate_id != candidate_id or plan.sha256() != build.plan_sha256:
            raise ValueError("candidate file plan differs from the sealed build")
        if has_journal_bindings and (
            prepared["build_id"] != build.build_id
            or prepared["build_sha256"] != build.sha256()
            or prepared["candidate_tree_sha256"] != build.tree.tree_sha256
        ):
            raise ValueError("candidate file plan differs from the sealed build")
        return plan, build

    def _review_change(self, candidate_id: str, path: str):
        plan, build = self._review_plan(candidate_id, verify_tree=False)
        change = next((item for item in plan.changes if item.path == path), None)
        if change is None:
            raise ValueError("path must name an exact changed file in this candidate")
        return change, build

    def _review_file_bytes(self, change, build, side: str) -> bytes:
        expected = change.before_sha256 if side == "before" else change.after_sha256
        if expected is None:
            raw = b""
        elif side == "before":
            raw = self.assembler.read_source_file(change.path, expected_sha256=expected)
        else:
            raw = self.assembler.read_candidate_file(build, change.path)
            if hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError("candidate file differs from its exact change hash")
        return raw

    def _review_text(self, candidate_id: str, path: str, side: str) -> tuple[str | None, str]:
        if side not in {"before", "after"}:
            raise ValueError("side must be before or after")
        plan, build = self._review_plan(candidate_id, verify_tree=False)
        change = next((item for item in plan.changes if item.path == path), None)
        if change is None:
            if side != "after":
                raise ValueError("unchanged context requires side=after from the sealed candidate")
            # Manifest path, size, regular-file and digest checks apply to context too.
            raw = self.assembler.read_candidate_file(build, path)
            expected = hashlib.sha256(raw).hexdigest()
        else:
            expected = change.before_sha256 if side == "before" else change.after_sha256
            raw = self._review_file_bytes(change, build, side)
        return expected, raw.decode("utf-8")

    def candidate_file(self, candidate_id: str, *, path: str, side: str = "after",
                       offset: int = 0, limit: int = 2048) -> dict[str, Any]:
        """Read bounded changed-file text or supporting context from the sealed tree."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_CANDIDATE_REVIEW_PAGE_CHARACTERS:
            raise ValueError("offset must be nonnegative and limit between 1 and 16384 characters")
        expected, text = self._review_text(candidate_id, path, side)
        if offset > len(text):
            raise ValueError("offset exceeds the file text length")
        end = _review_page_end(text, offset, limit)
        return dict(candidate_id=candidate_id, path=path, side=side, exists=expected is not None,
                    sha256=expected, encoding="utf-8", offset=offset, content=text[offset:end],
                    total_characters=len(text), complete=end == len(text),
                    next_offset=None if end == len(text) else end)

    def candidate_search(self, candidate_id: str, *, path: str, query: str,
                         side: str = "after", offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """Find bounded literal matches in one hash-verified sealed candidate file."""
        if (not isinstance(query, str) or not query or "\x00" in query
                or len(query.encode("utf-8")) > 256):
            raise ValueError("query must contain 1..256 UTF-8 bytes and no NUL")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("offset must be nonnegative and limit between 1 and 20 matches")
        expected, text = self._review_text(candidate_id, path, side)
        if offset > len(text):
            raise ValueError("offset exceeds the file text length")
        matches = []
        cursor = offset
        for _ in range(limit):
            found = text.find(query, cursor)
            if found < 0:
                break
            start = max(0, found - 80)
            end = min(len(text), found + len(query) + 80)
            matches.append({"offset": found, "excerpt_offset": start,
                            "excerpt": text[start:end]})
            cursor = found + 1
        more = text.find(query, cursor) >= 0
        return dict(candidate_id=candidate_id, path=path, side=side,
                    exists=expected is not None, sha256=expected, query=query,
                    offset=offset, matches=matches, total_characters=len(text),
                    complete=not more, next_offset=cursor if more else None)

    def candidate_diff(self, candidate_id: str, *, path: str,
                       offset: int = 0, limit: int = 2048) -> dict[str, Any]:
        """Read an exact unified diff with bounded line matching and output pages.

        Both full file identities are verified. Larger files remain available
        through candidate_file; no input is silently truncated for comparison.
        """
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_CANDIDATE_REVIEW_PAGE_CHARACTERS:
            raise ValueError("offset must be nonnegative and limit between 1 and 16384 characters")
        change, build = self._review_change(candidate_id, path)
        before = self._review_file_bytes(change, build, "before")
        after = self._review_file_bytes(change, build, "after")
        if max(len(before), len(after)) > MAX_CANDIDATE_DIFF_FILE_BYTES:
            raise ValueError("candidate diff exceeds its per-file byte limit; use candidate_file pages")
        before_lines = before.decode("utf-8").splitlines(keepends=True)
        after_lines = after.decode("utf-8").splitlines(keepends=True)
        if max(len(before_lines), len(after_lines)) > MAX_CANDIDATE_DIFF_FILE_LINES:
            raise ValueError("candidate diff exceeds its per-file line limit; use candidate_file pages")
        parts = []
        for line in difflib.unified_diff(before_lines, after_lines,
                fromfile=f"a/{path}" if change.before_sha256 is not None else "/dev/null",
                tofile=f"b/{path}" if change.after_sha256 is not None else "/dev/null", n=3):
            parts.append(line)
            if not line.endswith("\n"):
                parts.append("\n\\ No newline at end of file\n")
        text = "".join(parts)
        if offset > len(text):
            raise ValueError("offset exceeds the candidate diff text length")
        end = _review_page_end(text, offset, limit)
        return dict(candidate_id=candidate_id, path=path, action=change.action,
                    format="unified-diff-v1", before_sha256=change.before_sha256,
                    after_sha256=change.after_sha256, plan_sha256=build.plan_sha256,
                    diff_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    offset=offset, content=text[offset:end], total_characters=len(text),
                    complete=end == len(text), next_offset=None if end == len(text) else end)

    def qualification_log(self, candidate_id: str, *, log_sha256: str,
                          offset: int | None = None, limit: int = 2048) -> dict[str, Any]:
        """Read verified saved check output; omitted offset selects the log tail."""
        if not isinstance(log_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", log_sha256) is None:
            raise ValueError("log_sha256 must be an exact saved log digest")
        if ((offset is not None and (type(offset) is not int or offset < 0))
                or type(limit) is not int or not 1 <= limit <= 4096):
            raise ValueError("offset must be nonnegative and limit between 1 and 4096 characters")
        journal = self.candidate(candidate_id)
        outcome = journal.get("qualification_outcome")
        receipt = next((row for row in (outcome or {}).get("native_results", ())
                        if row["log_sha256"] == log_sha256), None)
        if receipt is None:
            baseline = (journal.get('baseline_result') or {}).get('native_result')
            if baseline is not None and baseline['log_sha256'] == log_sha256:
                receipt = baseline
        if receipt is None:
            raise ValueError("log digest is not registered to this candidate qualification")
        root = self.state_root / "self-build" / "native-logs"
        path = Path(receipt["log_path"])
        if (root.is_symlink() or not path.is_absolute() or path.parent != root
                or path.is_symlink() or path.resolve().parent != root.resolve()):
            raise ValueError("qualification log must be a direct file in its owned log directory")
        expected_bytes = receipt["log_bytes"]
        if type(expected_bytes) is not int or not 0 <= expected_bytes <= DEFAULT_NATIVE_PROCESS_LOG_BYTES:
            raise ValueError("qualification log exceeds its capture bound")
        digest, total_bytes, total_characters, content = hashlib.sha256(), 0, 0, ""
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        # Fixed-size streaming verifies the whole receipt without retaining a large
        # log in memory. Nonblocking/no-follow open also rejects special files.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(descriptor, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != expected_bytes:
                raise ValueError("qualification log size or file type differs from its receipt")
            while True:
                raw = stream.read(min(65536, expected_bytes - total_bytes + 1))
                total_bytes += len(raw)
                if total_bytes > expected_bytes:
                    raise ValueError("qualification log grew beyond its receipt")
                digest.update(raw)
                decoded = decoder.decode(raw, final=not raw)
                if offset is None:
                    content = (content + decoded)[-limit:]
                else:
                    start, end = max(0, offset - total_characters), min(len(decoded), offset + limit - total_characters)
                    if end > start:
                        content += decoded[start:end]
                total_characters += len(decoded)
                if not raw:
                    break
        if total_bytes != expected_bytes or digest.hexdigest() != log_sha256:
            raise ValueError("qualification log differs from its saved digest")
        if offset is None:
            offset = max(0, total_characters - limit)
        if offset > total_characters:
            raise ValueError("offset exceeds the qualification log text length")
        end = offset + len(content)
        return dict(candidate_id=candidate_id, log_sha256=log_sha256, log_bytes=total_bytes,
                    log_truncated=receipt["log_truncated"], encoding="utf-8", decoding_errors="replace",
                    offset=offset, content=content, total_characters=total_characters,
                    complete=end == total_characters, next_offset=None if end == total_characters else end)

    def _resource_requests(
        self, *, operation_id: str, candidate_id: str, submitted_at_ns: int
    ) -> dict[str, GlobalResourceRequest]:
        return {
            check_id: GlobalResourceRequest(
                GLOBAL_RESOURCE_SCHEMA_VERSION,
                f"self-build-q-{candidate_id}-{index}",
                operation_id,
                f"self-build-q-{candidate_id}-{index}",
                "verification",
                "agent-rocko-independent-qualification",
                AdmissionClass("batch"),
                self.qualification_resources,
                submitted_at_ns,
                10 * 60 * 1_000_000_000,
                100,
                False,
                exclusive_workspace_ids=(f"self-build-candidate-{candidate_id}",),
            )
            for index, check_id in enumerate(_CHECK_IDS, 1)
        }

    def qualify(self, candidate_id: str, *, cancellation=None) -> dict[str, Any]:
        with self._candidate_lease(candidate_id):
            return self._qualify(candidate_id, cancellation=cancellation)

    def _qualify(self, candidate_id: str, *, cancellation=None) -> dict[str, Any]:
        if not self.available:
            raise RuntimeError("candidate qualification requires the global H2 broker")
        journal = self._read_for_update(candidate_id)
        if journal["qualification_outcome"] is not None:
            self.assembler.load_candidate(candidate_id)
            return {
                "candidate_id": candidate_id,
                "qualification_outcome": journal["qualification_outcome"],
                "candidate_qualification": journal["candidate_qualification"],
                "check_summaries": self._qualification_summaries(journal["qualification_outcome"]),
                "replayed": True,
                "promotion_performed": False,
            }
        started_at_ns = journal["qualification_started_at_ns"]
        if started_at_ns is None:
            started_at_ns = max(time.time_ns(), 1)
            journal["qualification_started_at_ns"] = started_at_ns
            journal["updated_at_ns"] = started_at_ns
            self._write_journal(journal)
        requests = self._resource_requests(
            operation_id=journal["operation_id"],
            candidate_id=candidate_id,
            submitted_at_ns=started_at_ns,
        )
        compiled = IndependentMediatedSelfBuildPlanCompiler(
            self.assembler,
            self.qualification_templates,
            requests,
        ).compile(journal["prepared"])
        executor = SelfBuildQualificationExecutor(
            self.assembler,
            ResourceGovernedNativeProcessRunner(
                self.resource_broker,
                self.state_root / "self-build" / "native-logs",
                containment=self.containment,
            ),
            # The running interpreter may be invoked through the standard
            # python3 symlink. Bind its real target; caller-supplied executable
            # paths still face the executor's unchanged no-symlink policy.
            executable_paths={"python": Path(base_interpreter()).resolve(strict=True)},
            max_parallel=2,
            operation_log=self.operation_log,
        )
        outcome = executor.run(
            compiled.plan,
            compiled.build,
            compiled.graph,
            compiled.specs_by_workload_id,
            started_at_ns=started_at_ns,
            cancellation=cancellation,
        )
        evidence_id = "qualification-" + outcome.sha256()[:32]
        payload = {
            "build_sha256": compiled.build.sha256(),
            "plan_sha256": compiled.build.plan_sha256,
            "sbom_sha256": compiled.build.sbom_sha256,
            "qualification_sha256": outcome.sha256(),
        }
        qualification = create_candidate_qualification(
            {
                "schema_version": 1,
                "candidate_id": compiled.build.candidate_id,
                "candidate_type": "code_build",
                "base_version": compiled.plan.base_build_id,
                "candidate_version": compiled.build.build_id,
                "proposer_id": f"capsule/{compiled.plan.proposer_capsule_id}",
                "created_at_ms": compiled.plan.created_at_ns // 1_000_000,
                "content_hash": candidate_content_hash(payload),
                "payload": payload,
                "provenance_ids": [
                    "preparation-" + journal["preparation_artifact"]["sha256"][:32]
                ],
            }
        )
        update = record_candidate_evaluation(
            qualification,
            {
                "schema_version": 1,
                "evaluation_id": "evaluation-" + outcome.sha256()[:32],
                "candidate_id": candidate_id,
                "evaluator_id": "agent-rocko-independent-qualification",
                "passed": outcome.accepted,
                "case_ids": [item.check_id for item in outcome.check_results],
                "evidence_ids": [evidence_id],
                "observed_at_ms": outcome.completed_at_ns // 1_000_000,
            },
            expected_revision=0,
        )
        journal["qualification_outcome"] = outcome.as_dict()
        journal["candidate_qualification"] = update.qualification.as_dict()
        journal["updated_at_ns"] = max(time.time_ns(), outcome.completed_at_ns)
        self._commit_event(
            journal,
            command_suffix="qualified",
            event_type="self_build.production.qualification_completed",
            payload={
                "candidate_id": candidate_id,
                "build_id": compiled.build.build_id,
                "accepted": outcome.accepted,
                "qualification_sha256": outcome.sha256(),
                "candidate_status": update.qualification.status,
            },
        )
        return {
            "candidate_id": candidate_id,
            "qualification_outcome": outcome.as_dict(),
            "candidate_qualification": update.qualification.as_dict(),
            "check_summaries": self._qualification_summaries(outcome.as_dict()),
            "replayed": False,
            "promotion_performed": False,
        }

    def review(
        self,
        candidate_id: str,
        *,
        review_id: str,
        reviewer_id: str,
        verdict: str,
        evidence_ids: Sequence[str],
    ) -> dict[str, Any]:
        with self._candidate_lease(candidate_id):
            return self._review(candidate_id, review_id=review_id, reviewer_id=reviewer_id,
                                verdict=verdict, evidence_ids=evidence_ids)

    def _review(
        self,
        candidate_id: str,
        *,
        review_id: str,
        reviewer_id: str,
        verdict: str,
        evidence_ids: Sequence[str],
    ) -> dict[str, Any]:
        journal = self._read_for_update(candidate_id)
        if journal["candidate_qualification"] is None:
            raise ValueError("candidate must complete independent qualification first")
        current = CandidateQualification.from_dict(journal["candidate_qualification"])
        outcome = SelfBuildQualificationOutcome.from_dict(
            journal["qualification_outcome"]
        )
        required_evidence = "qualification-" + outcome.sha256()[:32]
        normalized_evidence = tuple(
            sorted(_identifier(item, "evidence_id") for item in evidence_ids)
        )
        if len(normalized_evidence) != len(set(normalized_evidence)):
            raise ValueError("review evidence IDs must be unique")
        if required_evidence not in normalized_evidence:
            raise ValueError("review must cite the exact qualification evidence")
        if current.review is not None:
            def _norm_actor(actor: str) -> str:
                return actor.removeprefix("capsule/")
            normalized_review_id = _identifier(review_id, "review_id")
            normalized_reviewer_id = _identifier(reviewer_id, "reviewer_id")
            if (
                current.review.review_id == normalized_review_id
                and current.review.reviewer_id == normalized_reviewer_id
                and current.review.verdict == verdict
                and current.review.evidence_ids == normalized_evidence
            ):
                return {
                    "candidate_id": candidate_id,
                    "candidate_qualification": current.as_dict(),
                    "review_status": "duplicate",
                    "promotion_performed": False,
                }
            # Same reviewer (with or without capsule/ prefix) or colliding primary
            # review_id must fail closed.
            if (
                _norm_actor(current.review.reviewer_id) == _norm_actor(normalized_reviewer_id)
                or current.review.review_id == normalized_review_id
            ):
                raise ValueError("candidate already has another independent review")
            # OW15: allow a distinct independent co-reviewer (e.g., dual independent
            # review) without overwriting the canonical primary review or permitting
            # an approval to override an existing rejection (primary or co-review).
            if verdict not in {"approved", "rejected"}:
                raise ValueError("review verdict must be approved or rejected")
            additional = list(journal.get("additional_reviews") or ())
            prior_rejected = current.review.verdict == "rejected" or any(
                not isinstance(item, dict) or item.get("verdict") != "approved"
                for item in additional
            )
            if prior_rejected and verdict == "approved":
                raise ValueError("candidate was already rejected by an independent review")
            disallowed = {
                current.delta.proposer_id,
                *(item.evaluator_id for item in current.evaluations),
            }
            if any(_norm_actor(normalized_reviewer_id) == _norm_actor(a) for a in disallowed):
                raise ValueError("independent_reviewer_required")
            for existing in additional:
                if not isinstance(existing, dict):
                    raise ValueError("persisted additional review is invalid")
                if _norm_actor(str(existing.get("reviewer_id") or "")) == _norm_actor(normalized_reviewer_id):
                    if (
                        existing.get("reviewer_id") == normalized_reviewer_id
                        and existing.get("review_id") == normalized_review_id
                        and existing.get("verdict") == verdict
                        and tuple(existing.get("evidence_ids") or ()) == normalized_evidence
                    ):
                        return {
                            "candidate_id": candidate_id,
                            "candidate_qualification": current.as_dict(),
                            "additional_reviews": additional,
                            "review_status": "duplicate",
                            "promotion_performed": False,
                        }
                    raise ValueError("candidate already has another independent review")
                if existing.get("review_id") == normalized_review_id:
                    raise ValueError("candidate already has another independent review")
            if len(additional) >= 8:
                raise ValueError("candidate independent co-review limit reached")
            co_review = {
                "schema_version": 1,
                "review_id": normalized_review_id,
                "candidate_id": candidate_id,
                "reviewer_id": normalized_reviewer_id,
                "verdict": verdict,
                "evidence_ids": list(normalized_evidence),
                "observed_at_ms": max(time.time_ns(), outcome.completed_at_ns) // 1_000_000,
            }
            additional.append(co_review)
            journal["additional_reviews"] = additional
            journal["updated_at_ns"] = max(time.time_ns(), outcome.completed_at_ns)
            self._commit_event(
                journal,
                command_suffix="co-reviewed-" + hashlib.sha256(
                    f"{normalized_reviewer_id}\0{normalized_review_id}".encode("utf-8")
                ).hexdigest()[:16],
                event_type="self_build.production.review_recorded",
                payload={
                    "candidate_id": candidate_id,
                    "review_id": normalized_review_id,
                    "reviewer_id": normalized_reviewer_id,
                    "verdict": verdict,
                    "candidate_status": current.status,
                    "evidence_ids": list(normalized_evidence),
                    "co_review": True,
                },
            )
            return {
                "candidate_id": candidate_id,
                "candidate_qualification": current.as_dict(),
                "additional_reviews": additional,
                "review_status": "co_reviewed",
                "promotion_performed": False,
            }
        update = record_candidate_review(
            current,
            {
                "schema_version": 1,
                "review_id": _identifier(review_id, "review_id"),
                "candidate_id": candidate_id,
                "reviewer_id": _identifier(reviewer_id, "reviewer_id"),
                "verdict": verdict,
                "evidence_ids": list(normalized_evidence),
                "observed_at_ms": max(time.time_ns(), outcome.completed_at_ns)
                // 1_000_000,
            },
            expected_revision=current.revision,
        )
        if update.status not in {"applied", "duplicate"}:
            raise ValueError(update.reason)
        journal["candidate_qualification"] = update.qualification.as_dict()
        journal["updated_at_ns"] = max(time.time_ns(), outcome.completed_at_ns)
        self._commit_event(
            journal,
            command_suffix="reviewed",
            event_type="self_build.production.review_recorded",
            payload={
                "candidate_id": candidate_id,
                "review_id": review_id,
                "reviewer_id": reviewer_id,
                "verdict": verdict,
                "candidate_status": update.qualification.status,
                "evidence_ids": list(normalized_evidence),
            },
        )
        return {
            "candidate_id": candidate_id,
            "candidate_qualification": update.qualification.as_dict(),
            "review_status": update.status,
            "promotion_performed": False,
        }

    def retained_data_admission(self, candidate_id: str) -> dict[str, Any]:
        """Inspect sealed declaration bytes without executing candidate code."""
        build = self.assembler.load_candidate(candidate_id)
        declaration = next((row for row in build.tree.files if row[0] == CONTRACT_PATH), None)
        if declaration is None or declaration[1] > MAX_CONTRACT_BYTES:
            return {"schema_version": 1, "compatible": False,
                    "scope": "declared_source_formats", "installed_guardian_admission": False,
                    "blockers": [{"reason": "missing_or_oversized_candidate_declaration"}]}
        payload = self.assembler.read_candidate_file(build, CONTRACT_PATH)
        try:
            return assess_compatibility(contract_bytes(current_contract()), payload)
        except (ValueError, UnicodeError, RecursionError) as error:
            return {"schema_version": 1, "compatible": False,
                    "scope": "declared_source_formats", "installed_guardian_admission": False,
                    "blockers": [{"reason": "invalid_candidate_declaration", "detail": str(error)[:512]}]}

    def promotion_readiness(self, candidate_id: str) -> dict[str, Any]:
        journal = self._read_journal(candidate_id)
        qualification_value = journal["candidate_qualification"]
        qualification = (
            None
            if qualification_value is None
            else CandidateQualification.from_dict(qualification_value)
        )
        additional_reviews = journal.get("additional_reviews") or ()
        co_review_veto = any(
            not isinstance(item, dict) or item.get("verdict") != "approved"
            for item in additional_reviews
        )
        source_qualified = (
            qualification is not None
            and qualification.status == "qualified"
            and not co_review_veto
        )
        admission = self.retained_data_admission(candidate_id)
        handoff = journal.get("promotion_handoff")
        return {
            "candidate_id": candidate_id,
            "source_candidate_qualified": source_qualified,
            "source_candidate_build_id": journal["prepared"]["build_id"],
            "ready_for_installed_promotion": False,
            "ready_for_portable_envelope_build": source_qualified and admission["compatible"],
            "retained_data_admission": admission,
            "promotion_handoff_created": handoff is not None,
            "promotion_handoff_sha256": (
                None if handoff is None else _hash(handoff)
            ),
            "remaining_required_boundary": (
                "For ordinary Python/UI changes, use self_build.application_update to "
                "check the exact installed source baseline and apply through the guardian. "
                "Dependency/bootstrap/native changes still require the qualified portable envelope."
            ),
            "native_guardian_required": True,
            "serving_process_can_promote": False,
            "promotion_performed": False,
        }

    def _promotion_admission(self, candidate_id):
        """Shared exact qualification gate; caller holds the candidate lease."""
        journal = self._read_for_update(candidate_id)
        qualification_value = journal.get('candidate_qualification')
        if qualification_value is None:
            raise ValueError('candidate must complete independent qualification first')
        qualification = CandidateQualification.from_dict(qualification_value)
        if qualification.status != 'qualified' or qualification.review is None:
            raise ValueError('candidate must have an approved independent review')
        additional_reviews = journal.get('additional_reviews') or ()
        if any(not isinstance(item, dict) or item.get('verdict') != 'approved' for item in additional_reviews):
            raise ValueError('candidate was rejected by an independent co-review')
        outcome = SelfBuildQualificationOutcome.from_dict(journal['qualification_outcome'])
        if not outcome.accepted:
            raise ValueError('candidate qualification outcome is not accepted')
        admission = self.retained_data_admission(candidate_id)
        if not admission['compatible']:
            raise ValueError('Candidate retained-data formats are incompatible or undeclared; '
                             'check promotion_readiness before creating a handoff')
        return journal, qualification, outcome, admission

    def promotion_handoff(
        self,
        candidate_id: str,
        *,
        checkpoint_id: str,
        requested_by: str,
        requested_at_ns: int | None = None,
    ) -> dict[str, Any]:
        """Create the serialized, durable source-to-portable handoff."""
        with self._candidate_lease(candidate_id):
            return self._promotion_handoff(candidate_id, checkpoint_id=checkpoint_id,
                requested_by=requested_by, requested_at_ns=requested_at_ns)

    def _promotion_handoff(
        self,
        candidate_id: str,
        *,
        checkpoint_id: str,
        requested_by: str,
        requested_at_ns: int | None = None,
    ) -> dict[str, Any]:
        """Seal the reviewed source-to-portable boundary without promoting anything.

        The resulting artifact is deliberately path-free.  A host-side portable
        builder must consume it, produce and independently qualify the complete
        envelope, and only then construct the exact native-guardian replacement
        request.  The serving process never arms or executes that request.
        """

        candidate_id = _identifier(candidate_id, "candidate_id")
        checkpoint_id = _identifier(checkpoint_id, "checkpoint_id")
        requested_by = _identifier(requested_by, "requested_by")
        journal, qualification, outcome, admission = self._promotion_admission(candidate_id)
        prepared = journal["prepared"]
        existing = journal.get("promotion_handoff")
        if existing is not None:
            if (
                existing.get("checkpoint_id") != checkpoint_id
                or existing.get("requested_by") != requested_by
            ):
                raise ValueError(
                    "candidate already has another exact promotion handoff"
                )
            return {
                "candidate_id": candidate_id,
                "handoff": existing,
                "handoff_sha256": _hash(existing),
                "handoff_artifact": journal["promotion_handoff_artifact"],
                "replayed": True,
                "portable_envelope_built": False,
                "promotion_performed": False,
            }
        observed_at_ns = (
            max(time.time_ns(), outcome.completed_at_ns)
            if requested_at_ns is None
            else requested_at_ns
        )
        if (
            isinstance(observed_at_ns, bool)
            or not isinstance(observed_at_ns, int)
            or observed_at_ns < outcome.completed_at_ns
        ):
            raise ValueError(
                "requested_at_ns must be an integer at or after qualification"
            )
        identity = {
            "candidate_id": candidate_id,
            "operation_id": journal["operation_id"],
            "checkpoint_id": checkpoint_id,
            "candidate_build_id": prepared["build_id"],
            "candidate_tree_sha256": prepared["candidate_tree_sha256"],
            "qualification_sha256": outcome.sha256(),
            "review_id": qualification.review.review_id,
        }
        handoff_id = "self-build-handoff-" + _hash(identity)[:32]
        handoff = {
            "schema_version": PRODUCTION_SELF_BUILD_SCHEMA_VERSION,
            "handoff_id": handoff_id,
            "candidate_id": candidate_id,
            "base_build_id": self.build_id,
            "candidate_build_id": prepared["build_id"],
            "operation_id": journal["operation_id"],
            "checkpoint_id": checkpoint_id,
            "candidate_build_sha256": prepared["build_sha256"],
            "candidate_plan_sha256": prepared["plan_sha256"],
            "candidate_tree_sha256": prepared["candidate_tree_sha256"],
            "candidate_manifest_sha256": prepared["candidate_manifest_sha256"],
            "dependency_lock_sha256": prepared["dependency_lock_sha256"],
            "sbom_sha256": prepared["sbom_sha256"],
            "qualification_sha256": outcome.sha256(),
            "candidate_qualification_sha256": _hash(qualification.as_dict()),
            "review_id": qualification.review.review_id,
            "reviewer_id": qualification.review.reviewer_id,
            "review_verdict": qualification.review.verdict,
            "review_evidence_ids": list(qualification.review.evidence_ids),
            "retained_data_admission": admission,
            "requested_by": requested_by,
            "requested_at_ns": observed_at_ns,
            "required_envelope_paths": list(INSTALLED_PRODUCT_ENVELOPE_PATHS),
            "next_authority": "host_portable_builder_then_native_guardian",
            "native_guardian_id": "agent-rocko.windows-guardian/1",
            "portable_envelope_built": False,
            "promotion_performed": False,
        }
        artifact = self.artifact_store.put_bytes(
            _canonical_json(handoff),
            media_type="application/vnd.agent-rocko.self-build-promotion-handoff+json",
        )
        journal["promotion_handoff"] = handoff
        journal["promotion_handoff_artifact"] = artifact.as_dict()
        journal["updated_at_ns"] = max(time.time_ns(), observed_at_ns)
        self._commit_event(
            journal,
            command_suffix="promotion-handoff",
            event_type="self_build.production.promotion_handoff_created",
            payload={
                "candidate_id": candidate_id,
                "handoff_id": handoff_id,
                "handoff_sha256": _hash(handoff),
                "checkpoint_id": checkpoint_id,
                "qualification_sha256": outcome.sha256(),
                "review_id": qualification.review.review_id,
                "promotion_performed": False,
            },
        )
        self._log(
            event_type="self_build.production.promotion_handoff_created",
            operation_id=journal["operation_id"],
            candidate_id=candidate_id,
            details={
                "handoff_id": handoff_id,
                "handoff_sha256": _hash(handoff),
                "checkpoint_id": checkpoint_id,
                "artifact_sha256": artifact.sha256,
                "next_authority": handoff["next_authority"],
                "promotion_performed": False,
            },
            outcome="handoff_ready",
        )
        return {
            "candidate_id": candidate_id,
            "handoff": handoff,
            "handoff_sha256": _hash(handoff),
            "handoff_artifact": artifact.as_dict(),
            "replayed": False,
            "portable_envelope_built": False,
            "promotion_performed": False,
        }


__all__ = [
    "MAX_PRODUCTION_SELF_BUILD_JOURNAL_BYTES",
    "PRODUCTION_SELF_BUILD_SCHEMA_VERSION",
    "ProductionSelfBuildAuthority",
]
