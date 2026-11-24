"""Bounded source-handoff admission for explicitly declared retained formats.

These declarations cover capsule memory only. They are not a migration engine,
an inventory of live records, or permission to install a portable envelope.
"""

import hashlib
import json

from .bounded_json import loads_bounded_json

CONTRACT_PATH = "config/product/retained-data-formats.json"
MAX_CONTRACT_BYTES = 8192
MEMORY_DATABASE_READ_VERSIONS = (1, 2)
MEMORY_DOCUMENT_READ_VERSIONS = (1, 2, 3, 4, 5)


def current_contract():
    """Return a fresh declaration for this host; never trust candidate Python."""
    return {"schema_version": 1, "formats": {
        "capsule_memory.database": {"read": list(MEMORY_DATABASE_READ_VERSIONS), "write": [2]},
        "capsule_memory.document": {"read": list(MEMORY_DOCUMENT_READ_VERSIONS), "write": [1, 2, 3, 4, 5]},
    }}


def contract_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def parse_contract(payload):
    value = loads_bounded_json(payload, max_bytes=MAX_CONTRACT_BYTES)
    if (type(value) is not dict or set(value) != {"schema_version", "formats"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or type(value["formats"]) is not dict or not 1 <= len(value["formats"]) <= 32):
        raise ValueError("Retained-data declaration has an unsupported shape or version")
    for name, versions in value["formats"].items():
        if (not name or len(name) > 96 or not name.isascii()
                or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789._-" for c in name)
                or type(versions) is not dict or set(versions) != {"read", "write"}):
            raise ValueError("Retained-data format declaration is invalid")
        for entries in versions.values():
            if (type(entries) is not list or not 1 <= len(entries) <= 32
                    or any(type(n) is not int or not 1 <= n <= 65535 for n in entries)
                    or entries != sorted(set(entries))):
                raise ValueError("Retained-data versions must be sorted unique positive integers")
        if not set(versions["write"]) <= set(versions["read"]):
            raise ValueError("A build must read every retained-data format it writes")
    return value


def assess_compatibility(active_payload, candidate_payload):
    """Conservatively preserve every format the active reader may encounter.

    Checking only current writer versions would overlook old archived revisions.
    A new writer must also remain readable by the active recovery build. Missing
    declarations require explicit work, never an assumed downgrade or data loss.
    """
    active, candidate = parse_contract(active_payload), parse_contract(candidate_payload)
    blockers = []
    for name in sorted(active["formats"].keys() | candidate["formats"].keys()):
        before, after = active["formats"].get(name), candidate["formats"].get(name)
        if before is None or after is None:
            blockers.append({"format": name, "reason": "missing_declaration",
                             "build": "active" if before is None else "candidate"})
            continue
        missing = sorted(set(before["read"]) - set(after["read"]))
        if missing:
            blockers.append({"format": name, "reason": "candidate_cannot_read_retained",
                             "versions": missing})
        missing = sorted(set(after["write"]) - set(before["read"]))
        if missing:
            blockers.append({"format": name, "reason": "recovery_cannot_read_candidate_writes",
                             "versions": missing})
    return {"schema_version": 1, "compatible": not blockers,
            "scope": "declared_source_formats", "formats": sorted(active["formats"]),
            "active_contract_sha256": hashlib.sha256(contract_bytes(active)).hexdigest(),
            "candidate_contract_sha256": hashlib.sha256(contract_bytes(candidate)).hexdigest(),
            "blockers": blockers, "installed_guardian_admission": False}
