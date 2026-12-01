"""LRN1a: the person sends one captured skill candidate to held-out qualification as an inactive shadow artifact.

Proposing never qualifies, activates, publishes or routes it; failure replays, the held-out gate, canary and an
independent publication review stay required. The owner's unarchived inbox row, the exact hash and any replay are
resolved inside the package store's serialized write transaction, the one archive and delete take.
"""
import time

from .agent_skill_packages import _identifier, _sha256
from .benchmarked_learning import BenchmarkedLearningAuthority
from .historical_failure_curriculum import HistoricalFailureCurriculum

REQUEST_FIELDS = frozenset({"action", "capsule_id", "package_id", "expected_package_sha256"})


def exact_request(payload):
    """LRN1a-r1: exactly these fields. Unlike the shared field check, a stray `limit` is refused too."""
    unexpected = sorted(set(payload) - REQUEST_FIELDS)
    if unexpected:
        raise ValueError("Request contains unsupported fields: " + ", ".join(unexpected)
                         + ". Allowed: " + ", ".join(sorted(REQUEST_FIELDS)))


def propose_candidate(packages, owner, *, package_id, expected_package_sha256):
    if packages is None:
        raise ValueError("Skill candidate storage is unavailable")
    package_id = _identifier(package_id, "package_id")
    expected = _sha256(expected_package_sha256, "expected_package_sha256")
    learned = packages.learned_artifacts
    curriculum = HistoricalFailureCurriculum(packages.root.parent.parent, operation_log=packages.operation_log)
    artifact_id, replayed = packages.propose_owned_candidate(
        package_id, BenchmarkedLearningAuthority(learned, curriculum), owner=owner,
        expected_package_sha256=expected, version=1, created_at_ns=max(time.time_ns(), 1))
    record = learned.state(artifact_id)
    return {"schema_version": 1, "package_id": package_id, "package_sha256": expected,
            "learned_artifact_id": artifact_id, "learned_status": record.status, "replayed": replayed,
            "qualification_performed": False, "activation_performed": False,
            "next_step": "Held-out failure replays and an independently reviewed evaluation must pass "
                         "before canary, activation or publication."}
