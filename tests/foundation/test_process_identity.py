import os
import io
from pathlib import Path
import time

import pytest

from agent_rocko.process_identity import ProcessIdentityObservation, observe_process_identity
from agent_rocko.process_identity import _linux_process_identity


@pytest.mark.parametrize("state, expected", [("Z", "absent"), ("X", "absent"), ("x", "absent"), ("S", "running"), ("T", "running")])
def test_linux_process_state_distinguishes_exited_from_sleeping_or_stopped(monkeypatch, state, expected):
    fields = [state] + ["0"] * 18 + ["123456"]
    raw = ("42 (command with ) spaces) " + " ".join(fields)).encode()
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: io.BytesIO(raw))
    retained = _linux_process_identity(42, 1)
    assert retained.exact_identity == (42, "linux-proc-startticks-123456")
    observed = _linux_process_identity(42, 1, require_live=True)
    assert observed.state == expected
    assert observed.process_start_token == (None if expected == "absent" else "linux-proc-startticks-123456")


def test_current_process_has_stable_exact_incarnation_identity():
    first = observe_process_identity(os.getpid(), observed_at_ns=time.time_ns())
    second = observe_process_identity(os.getpid(), observed_at_ns=time.time_ns())

    assert first.state == "running"
    assert first.exact_identity == (os.getpid(), first.process_start_token)
    assert second.process_start_token == first.process_start_token
    assert first.reason is None


def test_impossible_process_id_is_absent_or_conservatively_inaccessible():
    observation = observe_process_identity(
        4_294_967_295,
        observed_at_ns=time.time_ns(),
    )

    assert observation.state in {"absent", "inaccessible"}
    assert observation.process_start_token is None
    assert observation.reason is not None


def test_process_observation_contract_rejects_ambiguous_states():
    with pytest.raises(ValueError, match="require only a start token"):
        ProcessIdentityObservation(
            pid=1,
            state="running",
            observed_at_ns=1,
            method="test",
            process_start_token=None,
        )
    with pytest.raises(ValueError, match="cannot contain"):
        ProcessIdentityObservation(
            pid=1,
            state="absent",
            observed_at_ns=1,
            method="test",
            process_start_token="start-1",
            reason="missing",
        )
