"""Conservative source admission without executing candidates or changing memory."""
from pathlib import Path
import sqlite3

import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.retained_data_compatibility import (
    CONTRACT_PATH, assess_compatibility, contract_bytes, current_contract, parse_contract,
)
from .test_capsule_memory import save
from .test_production_behavioral_gate import authority, change, propose


def test_current_declaration_matches_real_readers_and_writers(tmp_path):
    root = Path(__file__).resolve().parents[2]
    declaration = parse_contract((root / CONTRACT_PATH).read_bytes())
    assert declaration == current_contract()
    store = CapsuleMemoryStore(tmp_path / "memory.sqlite3")
    save(store, capsule_id="parent", memory_id="block", command_id="parent-block", kind="block")
    variations = [{}, {"attributes": {}}, {"attributes": {"recall_mode": "off"}},
        {"kind": "block", "content": "", "attributes": {"source_block": {
            "capsule_id": "parent", "memory_id": "block"}}, "check_source": lambda owner: None},
        {"kind": "episode", "episode": {"score": 0.8, "learnings": "Retain older revisions"}}]
    hashes = []
    for version, options in enumerate(variations, 1):
        record = save(store, memory_id=f"v{version}", command_id=f"v{version}", **options)["record"]
        assert record["schema_version"] == version
        hashes.append(record["sha256"])
    reopened = CapsuleMemoryStore(store.database_path)
    for version, digest in enumerate(hashes, 1):
        assert reopened.get(capsule_id="rocko", memory_id=f"v{version}", check=lambda: None)["sha256"] == digest
    with sqlite3.connect(store.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
    report = assess_compatibility(contract_bytes(declaration), contract_bytes(declaration))
    assert report["compatible"] and report["installed_guardian_admission"] is False


def test_old_recovery_rejects_episode_writer_and_downgrade_rejects_retained_episodes():
    old = current_contract()
    old["formats"]["capsule_memory.document"] = {"read": [1, 2, 3, 4], "write": [1, 2, 3, 4]}
    current = contract_bytes(current_contract())
    upgrade = assess_compatibility(contract_bytes(old), current)
    assert upgrade["blockers"] == [{"format": "capsule_memory.document",
        "reason": "recovery_cannot_read_candidate_writes", "versions": [5]}]
    downgrade = assess_compatibility(current, contract_bytes(old))
    assert downgrade["blockers"] == [{"format": "capsule_memory.document",
        "reason": "candidate_cannot_read_retained", "versions": [5]}]


def test_reader_expansion_precedes_new_writes_and_preserves_historical_revisions():
    active = current_contract()
    candidate = current_contract()
    candidate["formats"]["capsule_memory.document"]["read"].append(6)
    assert assess_compatibility(contract_bytes(active), contract_bytes(candidate))["compatible"]
    candidate["formats"]["capsule_memory.document"]["write"].append(6)
    assert not assess_compatibility(contract_bytes(active), contract_bytes(candidate))["compatible"]
    active["formats"]["capsule_memory.document"]["read"].append(6)
    assert assess_compatibility(contract_bytes(active), contract_bytes(candidate))["compatible"]
    # An old format may remain in history even after the writer stops using it.
    active["formats"]["capsule_memory.document"]["write"] = [5]
    candidate["formats"]["capsule_memory.document"] = {"read": [5, 6], "write": [5]}
    assert assess_compatibility(contract_bytes(active), contract_bytes(candidate))["blockers"][0]["versions"] == [1, 2, 3, 4]


@pytest.mark.parametrize("versions", [[], [True], [0], [1, 1], [2, 1], [65536], list(range(1, 34))])
def test_invalid_versions_are_not_admitted(versions):
    value = current_contract()
    value["formats"]["capsule_memory.document"]["read"] = versions
    with pytest.raises(ValueError):
        parse_contract(contract_bytes(value))


def test_missing_unknown_and_ambiguous_contracts_fail_closed():
    active = contract_bytes(current_contract())
    candidate = current_contract()
    del candidate["formats"]["capsule_memory.document"]
    assert not assess_compatibility(active, contract_bytes(candidate))["compatible"]
    candidate = current_contract()
    candidate["formats"]["new_store.document"] = {"read": [1], "write": [1]}
    assert not assess_compatibility(active, contract_bytes(candidate))["compatible"]
    for payload in (b'{"schema_version":1,"schema_version":1,"formats":{}}', b' ' * 8193, b'{}', b'\xff'):
        with pytest.raises((ValueError, UnicodeError)):
            parse_contract(payload)


@pytest.mark.parametrize("declaration", [None, b"{}", contract_bytes(current_contract())])
def test_sealed_source_readiness_uses_exact_declaration_without_execution(authority, declaration, monkeypatch):
    owner, _ = authority
    # The minimal proposal fixture normally does not seal a tree. Keep declared
    # source directories nonempty so the real assembler can preserve them.
    for relative in ("config/fixture.json", "contracts/fixture.json", "engines/fixture.py", "native/windows_guardian/src/fixture.rs"):
        (owner.source_root / relative).write_text("{}\n")
    capacity = ResourceVector(1000, 1_000_000_000, 16, 100_000_000, 100_000_000, {})
    empty = ResourceVector(0, 0, 0, 0, 0, {})
    owner.resource_broker = GlobalResourceBroker(owner.state_root / "resources.sqlite3", ResourceBudget(capacity, empty, empty))
    owner.qualification_resources = ResourceVector(100, 256 * 1024 * 1024, 1, 10_000_000, 10_000_000, {})
    if declaration is not None:
        path = owner.source_root / CONTRACT_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(declaration)
    proposed = propose(authority, [change("contracts/fixture-added.json", "{}\n")])
    prepared = owner.prepare(proposed["proposal"], expected_request_sha256=proposed["request_sha256"],
                             approval_id="approval-admission", approved_by="operator")
    candidate = prepared["candidate_id"]
    # No provider or candidate executable is involved in readiness.
    def forbidden(*args, **kwargs):
        raise AssertionError("Readiness must not execute qualification")
    monkeypatch.setattr(owner, "qualify", forbidden)
    result = owner.promotion_readiness(candidate)
    expected = declaration == contract_bytes(current_contract())
    assert result["retained_data_admission"]["compatible"] is expected
    assert not result["ready_for_portable_envelope_build"]  # No review approval.
    assert not result["ready_for_installed_promotion"]
    if expected:
        # Changed bytes in a sealed declaration cannot authorize a handoff.
        build = owner.assembler.load_candidate(candidate)
        path = Path(build.immutable_path) / CONTRACT_PATH
        path.chmod(0o600)
        path.write_bytes(b"{}")
        with pytest.raises(RuntimeError):
            owner.retained_data_admission(candidate)
