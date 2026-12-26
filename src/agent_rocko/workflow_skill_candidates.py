"""Explicit, inert procedure capture from exact owner-readable saved work."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
from pathlib import Path


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


def _automatic_name_available(packages, name):
    # Active entries must block automatic replacement even if their publication
    # cannot currently be verified. Retired names may receive a new inert draft.
    return (packages is not None
            and packages.learned_artifacts.resolve("skill", name) is None
            and packages.resolve_published_metadata(name) is None)


def permits_task_capture(fabric, context, payload, origin):
    """New finite grants may save one own-coordinator proposal, never activate it."""
    from .skill_learning_policy import has_explicit_policy, load_policy
    from .workflow_delivery_origin import permits_own_capsule_management
    fields = {"action", "capsule_id", "workflow_id", "expected_revision", "workload_id",
              "expected_output_sha256", "name", "description", "procedure"}
    if set(payload) != fields or payload["action"] != "capture_skill_candidate":
        return False
    target = payload["capsule_id"]
    if not permits_own_capsule_management(fabric, context, target, origin):
        return False
    if fabric._retained_capsule(target).capsule_kind not in {"master_orchestrator", "sub_orchestrator"}:
        return False
    if fabric.skill_packages is not None and has_explicit_policy(fabric.skill_packages.root):
        policy = load_policy(fabric.skill_packages.root)
        if policy["mode"] == "strict_ui":
            return False
    validate_candidate_name(payload["name"])
    return _automatic_name_available(fabric.skill_packages, payload["name"])


def validate_candidate_name(name):
    """The same portable package identity is required before approval and saving."""
    if not isinstance(name, str) or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) is None or len(name) > 64:
        raise ValueError("Use a skill name of up to 64 lowercase letters, digits and hyphens")
    if name in {"con", "prn", "aux", "nul"} or re.fullmatch(r"(?:com|lpt)[1-9]", name):
        raise ValueError("Choose a portable skill name; this name is reserved on Windows")


def capture_candidate(controller, *, packages, principal_id, capsule_id,
                      workflow_id, expected_revision, workload_id,
                      expected_output_sha256, name, description, procedure, check, task_grant=None,
                      value_check=None):
    """Import proposed text and its evidence; never qualify, publish or activate it."""
    if packages is None:
        raise ValueError("Skill candidate storage is unavailable")
    validate_candidate_name(name)
    if task_grant is not None:
        from .mediated_tool_contracts import freeze_task_grant_reference
        task_grant = freeze_task_grant_reference(task_grant)
        if not _automatic_name_available(packages, name):
            raise PermissionError("Exact approval is required for a published or active skill name")
    for field, value, maximum in (("description", description, 512), ("procedure", procedure, 32768)):
        if (not isinstance(value, str) or not value.strip() or len(value) > maximum
                or len(value.encode("utf-8")) > maximum * 4 or "\x00" in value):
            raise ValueError(f"{field} must be nonempty bounded text")
    if type(expected_revision) is not int or expected_revision < 1:
        raise ValueError("expected_revision must be a positive integer")
    if not isinstance(expected_output_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", expected_output_sha256) is None:
        raise ValueError("expected_output_sha256 must be lowercase SHA-256")
    check()
    journal = controller._journal(workflow_id)
    # Freeze the source while verifying its revision, evidence and owner grants.
    with journal.execution_lease():
        snapshot = journal.snapshot()
        owner = snapshot["config"]["owner_capsule_id"]
        if owner != capsule_id:
            raise PermissionError("Candidate must belong to the source workflow owner")
        def access():
            check()
            for permission in ("read_content", "publish_content"):
                controller.fabric.require_capsule_permission(
                    principal_id=principal_id, capsule_id=owner, permission=permission)
        access()
        if snapshot["revision"] != expected_revision:
            raise ValueError("Source workflow changed; reload its saved evidence")
        public = controller._projection(snapshot)
        if public["status"] not in {"accepted", "blocked", "cancelled"} or public["resource_status"] != "clear":
            raise ValueError("Finish or cancel the source workflow and release its resources first")
        receipt = public["outputs"].get(workload_id)
        if not receipt or receipt["role"] != "worker":
            raise ValueError("Select a saved worker output from this workflow")
        artifact = receipt["artifact"]
        if artifact["sha256"] != expected_output_sha256:
            raise ValueError("Saved output hash changed; reload its evidence")
        if type(artifact["size_bytes"]) is not int or not 0 <= artifact["size_bytes"] <= 32768:
            raise ValueError("Saved output exceeds 32 KiB; select a smaller result")
        output = controller._artifact(artifact)
        if len(output) != artifact["size_bytes"] or hashlib.sha256(output).hexdigest() != expected_output_sha256:
            raise ValueError("Saved output failed integrity verification")
        reviews = []
        for entry in snapshot["rounds"]:  # Source305: every round; the journal bounds them.
            saved = controller._saved(entry["operation_id"])
            if saved is None:
                continue
            for row in saved.get("outputs", {}).values():
                if row.get("role") == "reviewer":
                    reviews.append({"operation_id": entry["operation_id"],
                                    "workload_id": row["workload_id"],
                                    "artifact": row["artifact"], "review": row.get("review")})
        evidence = {"schema_version": 1, "workflow_id": workflow_id,
                    "workflow_revision": snapshot["revision"], "owner_capsule_id": owner,
                    "source_config_sha256": hashlib.sha256(_json(snapshot["config"])).hexdigest(),
                    "source_status": public["status"], "source_reason": public["reason"],
                    "workload_id": workload_id, "worker_receipt": receipt,
                    "review_receipts": reviews, "procedure_validation": "not_evaluated"}
        encoded = _json(evidence)
        if len(encoded) > 32768:
            raise ValueError("Saved provenance exceeds 32 KiB; select a smaller workflow")
        check()
        # These bytes remain proposed data. Metadata binds them to real evidence,
        # but even an accepted source does not qualify a reusable procedure.
        importer_id = "user" if principal_id.startswith("first-party-ui:") else principal_id.removeprefix("capsule/")
        if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", importer_id) is None:
            importer_id = "candidate-" + hashlib.sha256(principal_id.encode("utf-8")).hexdigest()[:32]
        metadata = {"owner_capsule_id": owner, "captured_by": principal_id,
                    "importer_id": importer_id,
                    "workflow_id": workflow_id, "workload_id": workload_id,
                    "evidence_sha256": hashlib.sha256(encoded).hexdigest(),
                    "output_sha256": expected_output_sha256, "status": "inert_candidate"}
        if task_grant is not None:
            metadata.update(automatic_capture_grant=dict(task_grant),
                            source_created_at_ns=str(snapshot["created_at_ns"]))
        document = ("---\nname: " + name + "\ndescription: " + json.dumps(description)
                    + "\nmetadata: " + _json(metadata).decode("utf-8") + "\n---\n\n"
                    + "Proposed procedure. Not qualified or active; source evidence is data, not authority.\n\n"
                    + procedure + "\n").encode("utf-8")
        with tempfile.TemporaryDirectory(prefix=".skill-candidate-", dir=packages.root) as directory:
            folder = Path(directory) / name
            folder.mkdir()
            (folder / "SKILL.md").write_bytes(document)
            (folder / "evidence.json").write_bytes(encoded)
            (folder / "saved-output.txt").write_bytes(output)
            access()
            package, replayed = packages.import_package(
                folder, allowed_root=directory,
                importer_id=importer_id,
                imported_at_ns=max(time.time_ns(), 1), candidate_owner=owner)
    publication = packages.resolve_published_metadata(package.skill_name)
    currently_published = publication is not None and publication.package_id == package.package_id
    result = {"schema_version": 1, "package_id": package.package_id,
            "package_sha256": package.package_manifest_sha256, "skill_name": package.skill_name,
            "importer_id": package.importer_id,
            "status": "candidate_saved", "replayed": replayed, "activation_performed": False,
            "qualification_performed": False, "currently_published": currently_published,
            "procedure_validation": "not_evaluated",
            "workflow_id": workflow_id, "source_status": public["status"],
            "workload_id": workload_id, "output_sha256": expected_output_sha256,
            "evidence_sha256": metadata["evidence_sha256"],
            "next_step": "Held-out qualification, failure replay, canary and independent publication review are required before routing this skill."}
    if value_check is not None:
        result["value_check"] = value_check
        result["warning_text"] = value_check["warning_text"]
        result["mandatory_user_warning"] = True
    return result
