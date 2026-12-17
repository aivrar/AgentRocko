"""Owner-scoped candidate inbox and explicit reclamation of unqualified proposals."""

import hashlib
import os
from pathlib import Path
import stat

from .agent_skill_packages import AgentSkillPackageError, _is_reparse, _read_bounded_file, MAX_SKILL_PACKAGE_FILE_BYTES

from .agent_skill_packages import _identifier, _sha256


def _available(packages):
    if packages is None:
        raise ValueError("Skill candidate storage is unavailable")


def _entry(packages, row, *, inspect=False):
    if row["cleanup_complete"] is not None:
        return {"package_id": row["package_id"], "archived": True,
                "name": "Deletion awaiting cleanup",
                "description": "Retry the exact deletion to finish cleanup.",
                "package_sha256": row["deletion_sha256"], "cleanup_pending": True}
    package = packages.load(row["package_id"]) if inspect else packages._package_record(row)
    value = {"package_id": package.package_id, "package_sha256": package.package_manifest_sha256,
             "name": package.skill_name, "description": package.description,
             "archived": bool(row["archived"]), "qualification_performed": False,
             "activation_performed": False, "content_verified": inspect}
    if inspect:
        value.update(instructions=package.instructions, metadata_json=package.metadata_json,
                     files=[item.as_dict() for item in package.files])
    return value


def read_candidates(packages, owner, *, package_id=None, after_package_id=None,
                    include_archived=False, query=None):
    from .skill_search import search_terms, matches
    _available(packages)
    terms = search_terms(query)
    if type(include_archived) is not bool:
        raise ValueError("include_archived must be boolean")
    if package_id is not None:
        package_id = _identifier(package_id, "package_id")
        if terms:
            raise ValueError("Search applies to the inbox, not exact inspection")
    if after_package_id is not None:
        after_package_id = _identifier(after_package_id, "after_package_id")
    connection = packages._connect()
    try:
        sql = ("SELECT i.*,p.package_json,p.package_sha256,d.complete AS cleanup_complete,"
               "d.package_sha256 AS deletion_sha256 FROM skill_candidate_inbox i "
               "LEFT JOIN skill_packages p ON p.package_id=i.package_id "
               "LEFT JOIN skill_candidate_deletions d ON d.package_id=i.package_id "
               "WHERE i.owner_capsule_id=? ")
        if package_id is not None:
            rows = connection.execute(sql + "AND i.package_id=?", (owner, package_id)).fetchall()
            if not rows:
                deleted = connection.execute("SELECT * FROM skill_candidate_deletions WHERE owner_capsule_id=? AND package_id=?",
                                             (owner, package_id)).fetchone()
                if deleted is not None:
                    return {"schema_version": 1, "candidates": [], "deleted": True,
                            "cleanup_complete": bool(deleted["complete"]), "package_id": package_id,
                            "package_sha256": deleted["package_sha256"]}
                raise ValueError("Candidate is unavailable in this owner's inbox")
        else:
            rows = connection.execute(sql + "AND i.package_id>? AND (? OR i.archived=0) "
                "ORDER BY i.package_id LIMIT 129", (owner, after_package_id or "", include_archived)).fetchall()
        indexed = connection.execute("SELECT legacy_complete FROM skill_candidate_index_state WHERE singleton=1").fetchone()
        count = connection.execute("SELECT COUNT(*) FROM skill_candidate_inbox WHERE owner_capsule_id=?", (owner,)).fetchone()[0]
        pending_count = connection.execute(
            "SELECT COUNT(*) FROM skill_candidate_inbox i JOIN skill_candidate_deletions d "
            "ON d.package_id=i.package_id WHERE i.owner_capsule_id=? AND d.complete=0", (owner,)).fetchone()[0]
    finally:
        connection.close()
    selected = []
    last_scanned, scanned = after_package_id, 0
    for row in rows[:128]:
        last_scanned, scanned = row["package_id"], scanned + 1
        value = _entry(packages, row, inspect=package_id is not None)
        search_fields = (value["name"], value["description"])
        if terms and value.get("cleanup_pending") and row["package_json"] is not None:
            package = packages._package_record(row)
            search_fields += (package.skill_name, package.description)
        if matches(terms, *search_fields):
            selected.append(value)
            if len(selected) == 16:
                break
    return {"schema_version": 1, "candidates": selected[:16],
            "next_after_package_id": last_scanned if scanned < len(rows) else None,
            "pending_cleanup_count": pending_count,
            "retained_count": count, "retained_limit": 128, "legacy_index_complete": bool(indexed and indexed[0]),
            "query": query or "", "instructions_included": package_id is not None,
            "retention": "Archive hides a candidate from the inbox; exact evidence is retained. "
                         "It does not revoke a published skill or perform qualification."}


def archive_candidate(packages, owner, *, package_id, expected_package_sha256):
    _available(packages)
    package_id = _identifier(package_id, "package_id")
    expected_package_sha256 = _sha256(expected_package_sha256, "expected_package_sha256")
    connection = packages._connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM skill_candidate_inbox WHERE owner_capsule_id=? AND package_id=?",
            (owner, package_id)).fetchone()
        if row is None:
            raise ValueError("Candidate is unavailable in this owner's inbox")
        package = packages.load(package_id)
        if package.package_manifest_sha256 != expected_package_sha256:
            raise ValueError("Candidate changed; reload its exact evidence")
        connection.execute("UPDATE skill_candidate_inbox SET archived=1 WHERE package_id=?", (package_id,))
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
    return {"package_id": package_id, "archived": True, "evidence_retained": True,
            "activation_changed": False, "replayed": bool(row["archived"])}


def delete_candidate(packages, owner, *, package_id, expected_package_sha256):
    """Delete only explicitly archived packages with no learned/publication references.

    The durable marker fences import, qualification and publication before unlink.
    Partial cleanup retains the quota and is retryable; completed deletion retains
    only its identity receipt. Source workflow artifacts are never removed.
    """
    _available(packages)
    package_id = _identifier(package_id, "package_id")
    expected_package_sha256 = _sha256(expected_package_sha256, "expected_package_sha256")
    connection = packages._connect()
    learned = packages.learned_artifacts._connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        learned.execute("BEGIN IMMEDIATE")
        deletion = connection.execute("SELECT * FROM skill_candidate_deletions WHERE package_id=?", (package_id,)).fetchone()
        if deletion is not None:
            if deletion["owner_capsule_id"] != owner or deletion["package_sha256"] != expected_package_sha256:
                raise ValueError("Candidate is unavailable or its exact hash changed")
            if deletion["complete"]:
                return {"package_id": package_id, "deleted": True, "cleanup_complete": True,
                        "source_evidence_retained": True, "activation_changed": False, "replayed": True}
        row = connection.execute("SELECT * FROM skill_candidate_inbox WHERE owner_capsule_id=? AND package_id=?",
                                 (owner, package_id)).fetchone()
        if row is None or not row["archived"]:
            raise ValueError("Archive this owner's candidate before explicitly deleting it")
        stored = connection.execute("SELECT * FROM skill_packages WHERE package_id=?", (package_id,)).fetchone()
        encoded = bytes(stored["package_json"])
        if hashlib.sha256(encoded).hexdigest() != stored["package_sha256"]:
            raise AgentSkillPackageError("Stored candidate record hash mismatch")
        package = packages._package_record(stored)
        if package.package_manifest_sha256 != expected_package_sha256:
            raise ValueError("Candidate changed; reload its exact evidence")
        digest = hashlib.sha256(package.promotion_content()).hexdigest()
        # Protect all states, including rejected, shadow and rolled-back skills:
        # their evaluation/replay records still depend on this immutable package.
        referenced = learned.execute("SELECT 1 FROM learned_artifacts WHERE artifact_type='skill' "
            "AND (instr(CAST(candidate_json AS TEXT),?) OR instr(CAST(candidate_json AS TEXT),?)) LIMIT 1",
            (digest, package.package_manifest_sha256)).fetchone()
        if referenced or connection.execute("SELECT 1 FROM published_skills WHERE package_id=?", (package_id,)).fetchone():
            raise ValueError("Candidate is retained by qualification or publication evidence")
        root = packages.content_root / package.package_manifest_sha256
        if Path(package.immutable_root).absolute() != root.absolute():
            raise AgentSkillPackageError("Candidate path escaped its content store")
        # Validate every existing entry, including incomplete retries, before any
        # unlink. No arbitrary extra file, junction or symbolic link is removed.
        entries = []
        manifest = {item.relative_path: item for item in package.files}
        directories = {parent.as_posix() for relative in manifest
                       for parent in Path(relative).parents if parent != Path('.')}
        if root.exists() or root.is_symlink():
            metadata = root.lstat()
            if not stat.S_ISDIR(metadata.st_mode) or _is_reparse(metadata):
                raise AgentSkillPackageError("Candidate content root is unsafe")
            for path in root.rglob("*"):
                metadata = path.lstat()
                if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
                    raise AgentSkillPackageError("Candidate contains a link")
                if stat.S_ISDIR(metadata.st_mode):
                    if path.relative_to(root).as_posix() not in directories:
                        raise AgentSkillPackageError("Candidate contains an unexpected directory")
                    entries.append(path)
                    continue
                item = manifest.get(path.relative_to(root).as_posix())
                if item is None or not stat.S_ISREG(metadata.st_mode):
                    raise AgentSkillPackageError("Candidate contains unexpected content")
                content = _read_bounded_file(path, MAX_SKILL_PACKAGE_FILE_BYTES)
                if len(content) != item.size_bytes or hashlib.sha256(content).hexdigest() != item.sha256:
                    raise AgentSkillPackageError("Candidate content changed")
                entries.append(path)
        connection.execute("INSERT OR IGNORE INTO skill_candidate_deletions VALUES (?,?,?,0)",
                           (package_id, owner, expected_package_sha256))
        connection.commit()  # Fence survives a crash or unlink failure.
        learned.rollback()
        # Keep cleanup exclusive without holding two database locks in reverse
        # order during the second transaction. Another completed retry is final.
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT complete FROM skill_candidate_deletions WHERE package_id=?",
                              (package_id,)).fetchone()[0]:
            return {"package_id": package_id, "deleted": True, "cleanup_complete": True,
                    "source_evidence_retained": True, "activation_changed": False, "replayed": True}
        for path in sorted(entries, key=lambda value: len(value.parts), reverse=True):
            if not path.exists() and not path.is_symlink():
                continue
            metadata = path.lstat()
            if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
                raise AgentSkillPackageError("Candidate changed to a link during cleanup")
            if path.is_dir():
                path.rmdir()
            else:
                os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
                path.unlink()
        if root.exists():
            root.rmdir()
        connection.execute("DELETE FROM skill_packages WHERE package_id=?", (package_id,))
        connection.execute("DELETE FROM skill_candidate_inbox WHERE package_id=?", (package_id,))
        connection.execute("UPDATE skill_candidate_deletions SET complete=1 WHERE package_id=?", (package_id,))
        connection.commit()
        return {"package_id": package_id, "deleted": True, "cleanup_complete": True,
                "source_evidence_retained": True, "activation_changed": False, "replayed": deletion is not None}
    finally:
        learned.rollback()
        learned.close()
        connection.rollback()
        connection.close()
