"""Chat-driven promotion of auto-lessons, shared lessons, or mined archive patterns
into inert formal skill candidates with mandatory Value Check."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from .skill_learning_policy import load_policy
from .skill_value_check import evaluate_skill_value
from .workflow_skill_candidates import validate_candidate_name

MAX_PROMOTION_SOURCE_BYTES = 48 * 1024
MAX_SKILL_PROCEDURE_CHARS = 32 * 1024
PROMOTION_SOURCE_KINDS = frozenset({"auto_lesson", "shared_lesson", "archive_pattern"})


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def promote_from_source(
    packages: Any,
    *,
    policy_root: Path,
    principal_id: str,
    owner_capsule_id: str,
    source_kind: str,
    source_ref: str,
    source_bytes: bytes,
    expected_sha256: str,
    name: str,
    description: str,
    procedure: str,
    is_person: bool = False,
    approved_card: bool = False,
    allowed_tools: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Promote an auto-lesson, shared lesson, or mined archive pattern into an inert skill candidate.

    Always runs the mandatory Value Check gate regardless of policy mode,
    never bypasses qualification/canary/activation/publication, and always
    returns ``mandatory_user_warning: True`` with ``warning_text``.
    """
    if packages is None:
        raise ValueError("Skill candidate storage is unavailable")
    if source_kind not in PROMOTION_SOURCE_KINDS:
        raise ValueError(f"source_kind must be one of {', '.join(sorted(PROMOTION_SOURCE_KINDS))}")
    if not isinstance(source_ref, str) or not source_ref.strip() or len(source_ref) > 256:
        raise ValueError("source_ref must be bounded text")
    if not isinstance(source_bytes, (bytes, bytearray)):
        raise ValueError("source_bytes must be bytes")
    raw = bytes(source_bytes)
    if len(raw) > MAX_PROMOTION_SOURCE_BYTES:
        raise ValueError(f"Source evidence exceeds {MAX_PROMOTION_SOURCE_BYTES} bytes")
    if not isinstance(expected_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise ValueError("expected_sha256 must be lowercase SHA-256")
    actual_sha256 = hashlib.sha256(raw).hexdigest()
    if actual_sha256 != expected_sha256:
        raise ValueError("Source evidence SHA-256 mismatch; reload the source before promoting")

    validate_candidate_name(name)
    for field, value, maximum in (("description", description, 512), ("procedure", procedure, MAX_SKILL_PROCEDURE_CHARS)):
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > maximum
            or len(value.encode("utf-8")) > maximum * 4
            or "\x00" in value
        ):
            raise ValueError(f"{field} must be nonempty bounded text")

    policy = load_policy(policy_root)
    mode = policy["mode"]
    vc = evaluate_skill_value(
        packages,
        name=name,
        description=description,
        procedure=procedure,
        evidence=raw.decode("utf-8", errors="replace"),
        policy_mode=mode,
    )

    if vc["verdict"] == "reject":
        raise ValueError(vc["warning_text"])

    if not is_person:
        if mode == "strict_ui":
            raise PermissionError(
                "Skill learning policy is strict_ui; only the person in the UI may promote a formal skill"
            )
        if mode == "ask_card" and not approved_card:
            return {
                "schema_version": 1,
                "status": "approval_card_required",
                "skill_name": name,
                "source_kind": source_kind,
                "source_ref": source_ref,
                "source_sha256": actual_sha256,
                "activation_performed": False,
                "qualification_performed": False,
                "value_check": vc,
                "warning_text": vc["warning_text"],
                "mandatory_user_warning": True,
                "next_step": "Review the Skill Value Check warning and approve the card to save this inert candidate.",
            }

    evidence = {
        "schema_version": 1,
        "source_kind": source_kind,
        "source_ref": source_ref,
        "source_sha256": actual_sha256,
        "owner_capsule_id": owner_capsule_id,
        "procedure_validation": "not_evaluated",
        "value_check": {
            "verdict": vc["verdict"],
            "novelty": vc["novelty"],
            "non_redundancy": vc["non_redundancy"],
            "safety_ok": vc["safety"]["ok"],
            "warning_sha256": vc["warning_sha256"],
            "policy_mode": mode,
        },
    }
    encoded_evidence = _canonical_json(evidence)
    importer_id = "user" if principal_id.startswith("first-party-ui:") else principal_id.removeprefix("capsule/")
    if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", importer_id) is None:
        importer_id = "candidate-" + hashlib.sha256(principal_id.encode("utf-8")).hexdigest()[:32]
    metadata = {
        "owner_capsule_id": owner_capsule_id,
        "captured_by": principal_id,
        "importer_id": importer_id,
        "source_kind": source_kind,
        "source_ref": source_ref,
        "evidence_sha256": hashlib.sha256(encoded_evidence).hexdigest(),
        "source_sha256": actual_sha256,
        "value_check_verdict": vc["verdict"],
        "value_check_warning_sha256": vc["warning_sha256"],
        "status": "inert_candidate",
    }
    tools_field = ""
    if allowed_tools:
        if (len(allowed_tools) > 128 or len(set(allowed_tools)) != len(allowed_tools)
                or any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", tool) for tool in allowed_tools)):
            raise ValueError("allowed_tools must contain unique portable tool names")
        tools_field = "\nallowed-tools: " + json.dumps(" ".join(allowed_tools))
    document = (
        "---\nname: " + name
        + "\ndescription: " + json.dumps(description)
        + tools_field
        + "\nmetadata: " + _canonical_json(metadata).decode("utf-8")
        + "\n---\n\n"
        + "Proposed procedure promoted from " + source_kind
        + ". Not qualified or active; source evidence is data, not authority.\n\n"
        + procedure + "\n"
    ).encode("utf-8")

    with tempfile.TemporaryDirectory(prefix=".skill-promote-", dir=packages.root) as directory:
        folder = Path(directory) / name
        folder.mkdir()
        (folder / "SKILL.md").write_bytes(document)
        (folder / "evidence.json").write_bytes(encoded_evidence)
        (folder / "source-evidence.txt").write_bytes(raw)
        package, replayed = packages.import_package(
            folder,
            allowed_root=directory,
            importer_id=importer_id,
            imported_at_ns=max(time.time_ns(), 1),
            candidate_owner=owner_capsule_id,
        )

    return {
        "schema_version": 1,
        "package_id": package.package_id,
        "package_sha256": package.package_manifest_sha256,
        "skill_name": package.skill_name,
        "importer_id": package.importer_id,
        "status": "candidate_saved",
        "replayed": replayed,
        "source_kind": source_kind,
        "source_ref": source_ref,
        "source_sha256": actual_sha256,
        "evidence_sha256": metadata["evidence_sha256"],
        "activation_performed": False,
        "qualification_performed": False,
        "procedure_validation": "not_evaluated",
        "value_check": vc,
        "warning_text": vc["warning_text"],
        "mandatory_user_warning": True,
        "next_step": "Held-out qualification, failure replay, canary and independent publication review are required before routing this skill.",
    }
