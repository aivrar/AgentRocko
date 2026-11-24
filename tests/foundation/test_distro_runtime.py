from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_rocko.distro_containment import DistroContainmentError
from agent_rocko.distro_runtime import DistroRuntimeComposition


def _environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("AR_RUN_ROOT", str(tmp_path / "run"))
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "logs"))
    monkeypatch.delenv("AR_DISTRO_INSTANCE_ID", raising=False)
    monkeypatch.delenv("AR_REQUIRE_CGROUP_V2", raising=False)
    monkeypatch.delenv("AR_WORKLOAD_CGROUP", raising=False)
    monkeypatch.setenv("AR_ENABLE_GLOBAL_RESOURCE_BROKER", "0")


class _Flaky:
    participant_id = "flaky-test-owner"

    def __init__(self, failures):
        self.failures, self.calls = failures, 0

    def stop(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("still joining")
        return {"stopped": True}


@pytest.mark.parametrize("failures, clean", [(1, True), (3, True), (99, False)])
def test_an_incomplete_shutdown_retries_by_itself_within_its_window(monkeypatch, tmp_path, failures, clean):
    # Source170 (P157S live): a second Shut down press was clean; the service now makes it itself, bounded.
    from agent_rocko import distro_runtime
    from agent_rocko.distro_containment import DistroShutdownIncomplete
    _environment(monkeypatch, tmp_path)
    composition = DistroRuntimeComposition.from_environment()
    owner, now, pauses = _Flaky(failures), [0.0], []

    def sleep(seconds):
        pauses.append(seconds)
        now[0] += seconds
    if clean:
        receipt = composition.shutdown_with_retry((owner,), started_at_ns=100, clock=lambda: now[0], sleep=sleep)
        assert receipt.clean and owner.calls == failures + 1 and len(pauses) == failures
    else:
        with pytest.raises(DistroShutdownIncomplete):
            composition.shutdown_with_retry((owner,), started_at_ns=100, clock=lambda: now[0], sleep=sleep)
        assert sum(pauses) <= distro_runtime.SHUTDOWN_TOTAL_SECONDS
        assert owner.calls == len(pauses) + 1 == int(distro_runtime.SHUTDOWN_TOTAL_SECONDS
                                                    // distro_runtime.SHUTDOWN_RETRY_PAUSE_SECONDS) + 1


def test_a_slow_first_shutdown_pass_leaves_only_what_is_left_of_the_budget(monkeypatch, tmp_path):
    # Source172 (auditor 024150): one total budget. P157S's first pass took about 26 s.
    from agent_rocko import distro_runtime
    from agent_rocko.distro_containment import DistroShutdownIncomplete
    _environment(monkeypatch, tmp_path)
    composition = DistroRuntimeComposition.from_environment()
    now, pauses = [0.0], []

    class _Slow(_Flaky):
        def stop(self):
            if self.calls == 0:
                now[0] += 26.0
            return super().stop()
    owner = _Slow(99)

    def sleep(seconds):
        pauses.append(seconds)
        now[0] += seconds
    with pytest.raises(DistroShutdownIncomplete):
        composition.shutdown_with_retry((owner,), started_at_ns=100, clock=lambda: now[0], sleep=sleep)
    assert now[0] <= distro_runtime.SHUTDOWN_TOTAL_SECONDS
    assert 1 <= len(pauses) <= 2 and owner.calls == len(pauses) + 1


def test_composition_uses_exact_durable_instance_and_replays_shutdown(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    _environment(monkeypatch, tmp_path)
    run_root = tmp_path / "run"
    run_root.mkdir()
    (run_root / "distro-instance-id").write_text("distro-test-1\n")

    composition = DistroRuntimeComposition.from_environment()
    assert composition.instance_id == "distro-test-1"
    assert composition.cgroup_path is None
    assert composition.containment.database_path.is_file()
    assert composition.private_workers.database_path.is_file()
    assert composition.resource_broker is None
    assert composition.resource_configuration is None

    first = composition.shutdown(started_at_ns=100)
    second = composition.shutdown(started_at_ns=200)
    assert first == second
    assert first.clean is True
    assert first.shutdown_id == "shutdown-distro-test-1"

    log_events = [
        json.loads(line)
        for line in (tmp_path / "logs" / "operations.jsonl").read_text().splitlines()
    ]
    assert log_events[0]["event_type"] == "distro.runtime.composed"
    assert any(item["event_type"] == "distro.shutdown.completed" for item in log_events)


def test_composition_rejects_disagreeing_instance_authorities(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    _environment(monkeypatch, tmp_path)
    run_root = tmp_path / "run"
    run_root.mkdir()
    (run_root / "distro-instance-id").write_text("distro-file\n")
    monkeypatch.setenv("AR_DISTRO_INSTANCE_ID", "distro-environment")

    with pytest.raises(DistroContainmentError, match="disagree"):
        DistroRuntimeComposition.from_environment()


def test_packaged_composition_requires_explicit_cgroup_leaf(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_REQUIRE_CGROUP_V2", "1")
    monkeypatch.setenv("AR_DISTRO_INSTANCE_ID", "distro-test-2")

    with pytest.raises(DistroContainmentError, match="cgroup-v2 workload leaf"):
        DistroRuntimeComposition.from_environment()


def test_composition_rejects_ambiguous_boolean_configuration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    _environment(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_REQUIRE_CGROUP_V2", "perhaps")

    with pytest.raises(ValueError, match="boolean environment flag"):
        DistroRuntimeComposition.from_environment()
