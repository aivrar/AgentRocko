"""Source253: a call that failed before anything arrived waits for the host's network and goes again on its route."""
import threading

import pytest

from agent_rocko import host_network_wait as wait
from agent_rocko import model_route_cooling as cooling
from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError, ModelRouteBusy

ORIGIN = "https://api.example.test"


class Signal:
    def __init__(self):
        self.event = threading.Event()
        self.reason = None
        self.held = []

    def is_set(self):
        return self.event.is_set()

    def hold_clock(self):
        self.held.append("held")
        return lambda: self.held.append("resumed")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def failure(code="name_resolution_failed", first=None, status=None):
    error = ModelProviderError(code, "failed", status_code=status)
    if first is not None:
        error.first_event_seen = first
    return error


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    wait._recent.clear()
    monkeypatch.setattr(wait, "_outage", None)
    events = []
    monkeypatch.setattr(wait, "_log", type("Log", (), {"emit": lambda self, **row: events.append(row)})())
    yield events
    wait._recent.clear()


def run(outcomes, probes, *, budget=180, signal=None, stop=None):
    """outcomes: what each attempt does in turn; probes: what each probe answers in turn."""
    clock, calls, asked = Clock(), [], []
    signal = signal or Signal()

    def call():
        calls.append(clock())
        outcome = outcomes[min(len(calls), len(outcomes)) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def probe(host):
        asked.append(host)
        return probes[min(len(asked), len(probes)) - 1]

    try:
        return wait.call_through_outage(call, provider_id="p1", origin=ORIGIN, cancellation=signal, stop=stop,
            probe=probe, sleep=clock.sleep, clock=clock, budget_seconds=budget), calls, asked, signal
    except BaseException as error:
        error.trace = (calls, asked, signal)
        raise


def test_a_dns_failure_while_offline_waits_and_goes_again_on_the_same_route(clean):
    value, calls, asked, signal = run([failure(), "answer"], [False, False, True])
    assert value == "answer" and len(calls) == 2 and asked[0] == "api.example.test"
    assert calls[1] >= 2.0 and signal.held == ["held", "resumed"]  # The phase clock paused while it waited.
    record = [row for row in clean if row["event_type"] == "host_network.outage"]
    assert len(record) == 1 and record[0]["outcome"] == "recovered" and record[0]["details"]["calls_held"] == 1


def test_a_failure_after_output_or_with_a_status_is_the_routes_own(clean):
    for error in (failure("provider_server_error", first=True), failure("provider_server_error", first=False, status=503),
                  failure("context_budget_exhausted", first=False), ModelRouteBusy("full")):
        with pytest.raises(ModelProviderError) as caught:
            run([error, "answer"], [False])
        assert len(caught.value.trace[0]) == 1 and caught.value.trace[1] == []  # No probe, no second call.


def test_a_cli_failure_with_nothing_arrived_waits_when_the_probe_fails():
    value, calls, _, _ = run([failure("provider_server_error", first=False), "answer"], [False, True])
    assert value == "answer" and len(calls) == 2


def test_the_network_up_means_the_failure_stands():
    with pytest.raises(ModelProviderError) as caught:
        run([failure("provider_server_error", first=False), "answer"], [True])
    assert len(caught.value.trace[0]) == 1


def test_two_providers_failing_before_any_byte_mean_the_host_even_if_one_probe_connects():
    assert wait.network_down("p0", ORIGIN, probe=lambda host: True, clock=lambda: 10.0) is False
    assert wait.network_down("p1", ORIGIN, probe=lambda host: True, clock=lambda: 20.0) is True
    assert wait.network_down("p2", ORIGIN, probe=lambda host: True, clock=lambda: 200.0) is False


def test_a_failure_that_repeats_after_the_host_answers_is_the_routes_own_and_raises_at_once(clean):
    """Source254: two providers failing at once start a wait; once the probe connects, a resend that fails the same
    way is a fault of the route (sign-in, a crash), so it stands instead of resending until the deadline."""
    wait._recent["p0"] = 0.0
    with pytest.raises(ModelProviderError) as caught:
        run([failure("cli_exit_error", first=False)], [True])
    calls, asked, _ = caught.value.trace
    assert len(calls) == 2 and len(asked) == 1 and calls[-1] <= wait.BACKOFF_SECONDS[0] + 1
    assert [row["outcome"] for row in clean if row["event_type"] == "host_network.outage"] == ["failed_again"]
    assert [row["durable"] for row in clean if row["event_type"] == "host_network.outage"] == [True]


def test_the_wait_ends_at_the_setting_and_raises_the_last_failure(clean):
    with pytest.raises(ModelProviderError) as caught:
        run([failure()], [False], budget=30)
    calls, _, _ = caught.value.trace
    assert 2 <= len(calls) and calls[-1] <= 30.0 + wait.BACKOFF_SECONDS[-1]
    assert [row["outcome"] for row in clean if row["event_type"] == "host_network.outage"] == ["gave_up"]


def test_zero_turns_waiting_off(clean):
    with pytest.raises(ModelProviderError) as caught:
        run([failure(), "answer"], [False], budget=0)
    calls, asked, _ = caught.value.trace
    assert len(calls) == 1 and asked == [] and not [row for row in clean if row["event_type"] == "host_network.outage"]


def test_stop_ends_the_wait():
    signal = Signal()
    signal.event.set()
    with pytest.raises(ModelExecutionCancelled):
        run([failure(), "answer"], [False], signal=signal)


def test_a_local_route_is_never_probed():
    assert wait.remote_host("http://127.0.0.1:1234") is None and wait.remote_host("http://localhost:8080") is None
    assert wait.remote_host("http://192.168.1.5:11434") is None and wait.remote_host("https://claude.ai") == "claude.ai"
    assert wait.network_down("p1", "http://127.0.0.1:1234", probe=lambda host: False) is False


def test_the_hosted_pool_leaves_its_slot_waits_for_the_network_and_sends_the_same_request(monkeypatch, clean):
    from types import SimpleNamespace
    from agent_rocko.endpoint_model_pool import _PoolExecutor
    attempts = []

    class Adapter:
        route = SimpleNamespace(provider_id="gemini", endpoint_origin=ORIGIN, model="m")
        context_tokens = 8192
        timeout_seconds = 30

        def execute(self, request, **kwargs):
            attempts.append((request, executor.status("r")["active_invocation_count"]))
            if len(attempts) == 1:
                raise failure()
            return "answer"

    probes = iter([False, True])
    monkeypatch.setattr(wait, "reachable", lambda host, timeout=wait.PROBE_SECONDS: next(probes))
    monkeypatch.setattr(wait, "BACKOFF_SECONDS", (0.01,))
    monkeypatch.setattr(wait, "_TICK", 0.01)
    executor = _PoolExecutor(Adapter(), 1)
    assert executor.execute("request", cancellation=Signal()) == "answer"
    assert attempts == [("request", 1), ("request", 1)] and executor.status("r")["active_invocation_count"] == 0
    assert [row["outcome"] for row in clean if row["event_type"] == "host_network.outage"] == ["recovered"]


def test_marks_made_during_the_outage_are_dropped_and_others_stay():
    cooling._rows.clear()
    cooling._last_failure.clear()
    cooling.cool("p1", reason="repeated_failures")
    since = cooling._rows["p1"]["seen_at"]
    cooling.cool("p2", reason="rate_limited")
    cooling.forgive_since("p1", since)
    cooling.forgive_since("p2", since)
    assert "p1" not in cooling._rows and cooling._rows["p2"]["reason"] == "rate_limited"
    cooling._rows.clear()


def test_the_setting_is_saved_checked_and_exported():
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}
    assert wait.WAIT_ENV not in startup_environment(snapshot(defaults()), {})
    saved = normalize_settings({**defaults(), "network_wait_seconds": 0})
    environment = startup_environment(snapshot(saved), {})
    assert environment[wait.WAIT_ENV] == "0" and wait.wait_seconds(environment) == 0
    for bad in (-1, 901, "30", True, 1.5):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), "network_wait_seconds": bad})
    assert wait.wait_seconds({}) == wait.DEFAULT_WAIT_SECONDS
