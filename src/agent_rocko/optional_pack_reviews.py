"""Durable license reviews for a prepared exact optional Python closure."""
import hashlib
import json

from .contract_spine.json_value import thaw_json_value
from .job_document_store import JobDocumentConflict

SCHEMA = "components.optional-pack-review"


def digest(review):
    return hashlib.sha256(json.dumps(review, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def document_id(reference):
    from .optional_native_releases import _REF
    match = _REF.fullmatch(reference) if isinstance(reference, str) else None
    if match is None:
        raise ValueError("A saved exact source review is required")
    return "optional-pack-review-" + match[1]


def save_pack_review(releases, reference, scope_id, review, *, owner_id):
    releases.read(reference, owner_id=owner_id)
    if releases.prepared(reference, owner_id=owner_id) != scope_id:
        raise ValueError("Prepared license review belongs to another source")
    body = {"review_reference": reference, "scope_id": scope_id, "review": review, "review_sha256": digest(review)}
    identity = document_id(reference)
    try:
        row = releases.store.load(identity)
    except KeyError:
        releases.store.create(identity, body, document_schema=SCHEMA, document_schema_version=1,
            command_id="prepare-" + identity + "-" + body["review_sha256"])
    else:
        if row.document_schema != SCHEMA or row.document_schema_version != 1:
            raise ValueError("Prepared license review has an invalid schema")
        if thaw_json_value(row.document) != body:
            releases.store.save(identity, body, expected_revision=row.revision,
                command_id="refresh-" + identity + "-" + body["review_sha256"])
    return body


def read_pack_review(releases, reference, *, owner_id):
    releases.read(reference, owner_id=owner_id)
    row = releases.store.load(document_id(reference))
    body = thaw_json_value(row.document)
    if (row.deleted or row.document_schema != SCHEMA or row.document_schema_version != 1
            or not isinstance(body, dict) or set(body) != {"review_reference", "scope_id", "review", "review_sha256"}
            or body["review_reference"] != reference or not isinstance(body["review"], dict)
            or body["review_sha256"] != digest(body["review"])
            or releases.prepared(reference, owner_id=owner_id) != body["scope_id"]):
        raise ValueError("Prepared optional license review differs from its exact source")
    return body


def validate_pack_approval(releases, reference, reviewed_sha256, licenses, *, owner_id):
    body = read_pack_review(releases, reference, owner_id=owner_id)
    required = body["review"].get("required_license_acceptances")
    if (not isinstance(required, dict) or not isinstance(licenses, dict) or licenses != required
            or reviewed_sha256 != body["review_sha256"]):
        raise JobDocumentConflict("Approve the exact prepared runtime's current license review before installation")
    return body


def public_pack_review(releases, saved):
    """Include the actual small, hash-bound notices in the user's review."""
    from .bounded_json import read_bounded_bytes
    body, directory = releases.scopes.read(saved["scope_id"])
    notices = []
    for license in body["lock"]["licenses"]:
        digest = license["notice_sha256"]
        if digest is None:
            continue
        row = next((item for item in body["lock"]["files"] if item["role"] == "license" and item["sha256"] == digest), None)
        if row is None or row["size_bytes"] > 256 * 1024:
            raise ValueError("Prepared runtime notice is unavailable or exceeds its display bound")
        payload = read_bounded_bytes(directory / "inputs" / digest, max_bytes=256 * 1024)
        if len(payload) != row["size_bytes"] or hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError("Prepared runtime notice differs from its exact license review")
        notices.append({"license_id": license["id"], "sha256": digest, "text": payload.decode("utf-8")})
    return {"review": saved["review"], "review_sha256": saved["review_sha256"], "notices": notices}
