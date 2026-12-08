"""cap1: a CLI login's automatic capacity opens at run time. Through the real GatewayCliRoutes (its line, slots, status
and file) with stand-in adapters: no real CLI. A live-bound login starts at 2, a copied one at 1; a rate refusal of that
login's own call or job drops it to 1 (one naming a window of time does not); calls finding it full and a whole clean
round raise it by one, up to the provider's slots; a saved number is never touched; the value survives a restart."""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko import gateway_cli_routes as gcr, model_route_cooling
from agent_rocko.gateway_cli_routes import GatewayCliRoutes, PROVIDERS, capacity_group, default_routes
from agent_rocko.model_provider import ModelProviderError, ModelRouteBusy

WAIT = 10


@pytest.fixture(autouse=True)
def no_role_roots(monkeypatch):
    for name in ("AR_HARNESS_WORKER_CLI_ROOT", "AR_HARNESS_REVIEWER_CLI_ROOT"):
        monkeypatch.delenv(name, raising=False)


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)

    def capacity(self):
        return [row["details"] for row in self.rows if row["event_type"] == "cli_route.automatic_capacity"]


class Adapter:
    """A stand-in CLI adapter: each call runs the request it is given (a function), so a test scripts the end."""

    def __init__(self, row):
        self.route = SimpleNamespace(provider_id=PROVIDERS[row["transport"]], model="m", endpoint_origin=None)

    def execute(self, request, **kwargs):
        return request() if callable(request) else "answer"


def owner_at(root, rows=None, broker=None, log=None):
    owner = GatewayCliRoutes(root, installed=lambda transport: True, adapter_factory=lambda r, row, log_: Adapter(row),
                             broker=broker, operation_log=log)
    if rows is not None:
        owner.configure(rows)
    return owner


def status(owner, route_id):
    return next(row for row in owner.route_statuses() if row["route_ref"] == "model-route:cli/" + route_id)


def refuse(code="provider_rate_limited", status_code=None, limit=None):
    def call():
        error = ModelProviderError(code, "refused", status_code=status_code)
        if limit is not None:
            error.refused_limit = limit
        raise error
    return call


def call(owner, route_id, request=None):
    return owner.executor("model-route:cli/" + route_id).execute(request)


class Held:
    """Calls held in their slots until released."""

    def __init__(self, owner, route_id, count):
        self.release, self.inside, self.threads, self.errors = threading.Event(), threading.Semaphore(0), [], []

        def request():
            self.inside.release()
            assert self.release.wait(WAIT)
            return "answer"

        def run():
            try:
                call(owner, route_id, request)
            except BaseException as error:  # noqa: BLE001
                self.errors.append(error)
        for _ in range(count):
            thread = threading.Thread(target=run)
            thread.start()
            self.threads.append(thread)
        for _ in range(count):
            assert self.inside.acquire(timeout=WAIT), "a held call never got its slot"

    def end(self):
        self.release.set()
        for thread in self.threads:
            thread.join(WAIT)
        assert not self.errors


def key(owner, route_id):
    return owner.executor("model-route:cli/" + route_id).key


def test_start_values_by_login_kind_and_the_status_says_automatic(tmp_path):
    owner = owner_at(tmp_path)
    shown = {row["route_ref"].rsplit("/", 1)[1]: (row["capacity"], row["available_capacity"], row["automatic_capacity"])
             for row in owner.route_statuses()}
    assert shown == {"codex": (2, 2, 2), "claude": (2, 2, 2), "grok": (1, 1, 1), "antigravity": (1, 1, 1)}
    # Decided by the login kind, never a provider's name: a CLI whose login turns live starts at 2.
    from agent_rocko import cli_job_sandbox
    original = dict(cli_job_sandbox.LOGIN_LIVE)
    try:
        cli_job_sandbox.LOGIN_LIVE.update({"grok": True, "codex": False})
        assert (status(owner, "grok")["capacity"], status(owner, "codex")["capacity"]) == (2, 1)
    finally:
        cli_job_sandbox.LOGIN_LIVE.clear()
        cli_job_sandbox.LOGIN_LIVE.update(original)


def test_two_calls_at_once_pass_and_a_third_is_busy(tmp_path):
    owner = owner_at(tmp_path)
    held = Held(owner, "codex", 2)
    try:
        assert status(owner, "codex")["active_invocation_count"] == 2
        with pytest.raises(ModelRouteBusy):
            call(owner, "codex")
    finally:
        held.end()
    assert call(owner, "codex") == "answer"


def test_a_counted_refusal_drops_to_1_and_the_row_says_why(tmp_path):
    log = Log()
    owner = owner_at(tmp_path, log=log)
    held = Held(owner, "codex", 1)  # One call still running when the other is refused.
    try:
        with pytest.raises(ModelProviderError):
            call(owner, "codex", refuse())
        row = status(owner, "codex")
        assert row["automatic_capacity"] == 1
        # The running call keeps its slot; every slot is still accounted for (fleet status's own check).
        assert (row["capacity"], row["active_invocation_count"], row["available_capacity"]) == (1, 1, 0)
        with pytest.raises(ModelRouteBusy):
            call(owner, "codex")
    finally:
        held.end()
    group = capacity_group(key(owner, "codex"))
    # Then the busy call above found it full and the held call ended well: a whole round at 1, so it rose again.
    assert log.capacity() == [
        {"login": group, "provider_id": "openai.codex-cli", "from": 2, "to": 1, "reason": "rate_refused"},
        {"login": group, "provider_id": "openai.codex-cli", "from": 1, "to": 2, "reason": "demand_clean_round"}]
    assert all(set(row["details"]) <= {"login", "provider_id", "from", "to", "reason"} for row in log.rows)
    # A bare HTTP 429 counts the same.
    claude = owner_at(tmp_path / "b", log=log)
    with pytest.raises(ModelProviderError):
        call(claude, "claude", refuse("upstream_status", 429))
    assert status(claude, "claude")["automatic_capacity"] == 1


@pytest.mark.parametrize("request_", [
    refuse(limit={"status": "rejected", "rate_limit_type": "five_hour", "resets_at": 2_000_000_000}),
    refuse("provider_account_unavailable", 429),
    refuse("provider_account_unavailable", 401),
    refuse("provider_failed"),
    refuse("capacity_exhausted"),
    refuse("task_timeout"),
], ids=["window_quota", "account_429", "signed_out", "failed", "not_the_login", "timeout"])
def test_what_is_not_a_concurrency_refusal_leaves_the_value(tmp_path, request_):
    log = Log()
    owner = owner_at(tmp_path, log=log)
    for _ in range(2):  # Twice: repeated failures are no drop either.
        with pytest.raises(ModelProviderError):
            call(owner, "claude", request_)
    assert status(owner, "claude")["automatic_capacity"] == 2 and log.capacity() == []


def test_the_claude_call_s_error_carries_its_refused_limit():
    import inspect
    from agent_rocko import claude_sdk_provider
    source = inspect.getsource(claude_sdk_provider)
    assert "error.refused_limit = refused" in source
    assert gcr.capacity_verdict(error=SimpleNamespace(code="provider_rate_limited", status_code=429,
                                                      refused_limit={"status": "rejected"})) == "refused"
    assert gcr.capacity_verdict(error=SimpleNamespace(code="provider_rate_limited", status_code=429,
                                                      refused_limit={"rate_limit_type": "seven_day"})) is None


def test_calls_finding_it_full_and_a_clean_round_raise_it_up_to_the_provider_s_slots(tmp_path):
    log = Log()
    owner = owner_at(tmp_path, log=log)
    for _ in range(4):  # Clean calls with no call ever finding it full: no change.
        assert call(owner, "grok") == "answer"
    assert status(owner, "grok")["automatic_capacity"] == 1 and log.capacity() == []
    held = Held(owner, "grok", 1)
    with pytest.raises(ModelRouteBusy):
        call(owner, "grok")  # Found full.
    held.end()  # One clean end = a whole round at 1.
    assert status(owner, "grok")["automatic_capacity"] == 2
    assert log.capacity()[-1] == {"login": capacity_group(key(owner, "grok")), "provider_id": "xai.grok-cli",
                                  "from": 1, "to": 2, "reason": "demand_clean_round"}
    # At 2: found full, then ONE clean end is not a whole round; the second one is.
    first, second = Held(owner, "grok", 1), Held(owner, "grok", 1)
    with pytest.raises(ModelRouteBusy):
        call(owner, "grok")
    first.end()
    assert status(owner, "grok")["automatic_capacity"] == 2
    second.end()
    assert status(owner, "grok")["automatic_capacity"] == 3
    # A refusal resets the round: found full, one clean end, a refusal, then clean ends with no new demand: stays 1.
    owner2 = owner_at(tmp_path / "b", log=Log())
    held = Held(owner2, "codex", 2)
    with pytest.raises(ModelRouteBusy):
        call(owner2, "codex")
    held.end()
    held = Held(owner2, "codex", 1)
    held.end()
    assert status(owner2, "codex")["automatic_capacity"] == 3
    with pytest.raises(ModelProviderError):
        call(owner2, "codex", refuse())
    for _ in range(3):
        call(owner2, "codex")
    assert status(owner2, "codex")["automatic_capacity"] == 1


def test_the_provider_s_global_slots_bound_the_rise(tmp_path):
    broker = SimpleNamespace(budget=SimpleNamespace(total=SimpleNamespace(provider_slots_by_provider={
        "xai.grok-cli": 1, "openai.codex-cli": 2, "anthropic.claude-sdk": 1})))
    owner = owner_at(tmp_path, broker=broker, log=Log())
    assert status(owner, "claude")["capacity"] == 1, "a start above the provider's slots runs at the slots"
    held = Held(owner, "codex", 2)
    with pytest.raises(ModelRouteBusy):
        call(owner, "codex")
    held.end()
    assert status(owner, "codex")["automatic_capacity"] == 2
    assert owner.operation_log.capacity() == [], "never past the provider's slots, not even in the record"
    assert not (tmp_path / "gateway/cli-capacity.json").exists()


def test_a_saved_number_is_untouched_by_both(tmp_path):
    log = Log()
    rows = [dict(default_routes()[0], capacity=3)]
    owner = owner_at(tmp_path, rows, log=log)
    with pytest.raises(ModelProviderError):
        call(owner, "codex", refuse())
    held = Held(owner, "codex", 3)
    with pytest.raises(ModelRouteBusy):
        call(owner, "codex")
    held.end()
    row = status(owner, "codex")
    assert (row["capacity"], row["automatic_capacity"]) == (3, None) and log.capacity() == []
    saved = json.loads((tmp_path / "gateway/cli-routes.json").read_text(encoding="utf-8"))
    assert saved["routes"][0]["capacity"] == 3 and not (tmp_path / "gateway/cli-capacity.json").exists()


def test_two_logins_of_one_cli_a_refusal_on_one_leaves_the_other(tmp_path):
    codex = default_routes()[0]
    owner = owner_at(tmp_path, [codex, dict(codex, id="codex-review", profile="reviewer")], log=Log())
    assert key(owner, "codex") != key(owner, "codex-review")
    with pytest.raises(ModelProviderError):
        call(owner, "codex", refuse())
    assert (status(owner, "codex")["automatic_capacity"], status(owner, "codex-review")["automatic_capacity"]) == (1, 2)


def test_a_job_s_end_counts_as_a_call_s(tmp_path, monkeypatch):
    monkeypatch.setattr(model_route_cooling, "note_job", lambda *args, **kwargs: None)  # Not this test's record.
    owner = owner_at(tmp_path, log=Log())
    executor = owner.executor("model-route:cli/codex")
    window = SimpleNamespace(ok=False, code="provider_rate_limited", stopped_by="rate_limited", cancel_reason=None,
                             refused_limit={"status": "rejected", "rate_limit_type": "primary"})
    executor.run_job(lambda adapter, cancellation: window)
    assert status(owner, "codex")["automatic_capacity"] == 2, "a quota with a window"
    for stop in ("no_progress", "looping"):
        executor.run_job(lambda adapter, cancellation: SimpleNamespace(
            ok=False, code="job_stopped", stopped_by=stop, cancel_reason=None, refused_limit=None))
    assert status(owner, "codex")["automatic_capacity"] == 2, "the job's own stops"
    executor.run_job(lambda adapter, cancellation: SimpleNamespace(
        ok=False, code="provider_rate_limited", stopped_by="rate_limited", cancel_reason=None, refused_limit=None))
    assert status(owner, "codex")["automatic_capacity"] == 1


def test_restart_reads_the_value_back_and_a_bad_file_means_start_values(tmp_path):
    owner = owner_at(tmp_path, log=Log())
    with pytest.raises(ModelProviderError):
        call(owner, "codex", refuse())
    path = tmp_path / "gateway/cli-capacity.json"
    text = path.read_text(encoding="utf-8")
    document = json.loads(text)
    assert document == {"schema_version": 1, "logins": {capacity_group(key(owner, "codex")): 1}}
    assert str(tmp_path) not in text and "native-cli" not in text, "no login folder's path on disk"
    again = owner_at(tmp_path)
    assert (status(again, "codex")["automatic_capacity"], status(again, "claude")["automatic_capacity"]) == (1, 2)
    for bad in ("{", json.dumps({"schema_version": 9, "logins": {}}),
                json.dumps({"schema_version": 1, "logins": {"/home/x": 5}}),
                json.dumps({"schema_version": 1, "logins": {capacity_group(key(owner, "codex")): 0}}),
                json.dumps({"schema_version": 1, "logins": {capacity_group(key(owner, "codex")): 65}}),
                json.dumps({"schema_version": 1, "logins": {capacity_group(key(owner, "codex")): True}})):
        path.write_text(bad, encoding="utf-8")
        assert status(owner_at(tmp_path), "codex")["automatic_capacity"] == 2
    # A change of the login's route forgets the learned value.
    path.write_text(text, encoding="utf-8")
    changed = owner_at(tmp_path)
    changed.configure([dict(default_routes()[0], model="gpt-x")])
    assert status(changed, "codex")["automatic_capacity"] == 2
    assert json.loads(path.read_text(encoding="utf-8"))["logins"] == {}


def test_after_a_drop_the_calls_still_running_keep_every_slot_accounted_for(tmp_path):
    first = owner_at(tmp_path)
    group = capacity_group(key(first, "codex"))
    (tmp_path / "gateway").mkdir(exist_ok=True)
    (tmp_path / "gateway/cli-capacity.json").write_text(json.dumps({"schema_version": 1, "logins": {group: 3}}),
                                                        encoding="utf-8")
    owner = owner_at(tmp_path, log=Log())
    held = Held(owner, "codex", 2)
    try:
        with pytest.raises(ModelProviderError):
            call(owner, "codex", refuse())
        row = status(owner, "codex")
        assert (row["automatic_capacity"], row["capacity"], row["active_invocation_count"],
                row["available_capacity"]) == (1, 2, 2, 0)
        with pytest.raises(ModelRouteBusy):
            call(owner, "codex")
    finally:
        held.end()
    assert status(owner, "codex")["capacity"] == status(owner, "codex")["automatic_capacity"]


# --- fix round 1 ------------------------------------------------------------------------------------------------------

def test_a_refused_call_s_slot_comes_free_only_after_the_drop_so_a_call_at_the_gate_waits(tmp_path):
    owner = owner_at(tmp_path, log=Log())
    login = key(owner, "codex")
    seen = []
    real_apply = owner._capacity_apply

    def apply(key_, row, verdict):
        # The verdict is applied under the owner's lock while the ending call still holds its slot.
        seen.append((verdict, owner._lock._is_owned(), owner._active.get(key_)))
        return real_apply(key_, row, verdict)
    owner._capacity_apply = apply
    held = Held(owner, "codex", 1)
    go, inside = threading.Event(), threading.Event()

    def refused():
        inside.set()
        assert go.wait(WAIT)
        refuse()()
    errors, entered = [], threading.Event()
    refusing = threading.Thread(target=lambda: pytest.raises(ModelProviderError, call, owner, "codex", refused))
    refusing.start()
    assert inside.wait(WAIT)
    waiting = threading.Thread(target=lambda: owner.executor("model-route:cli/codex").execute(
        lambda: entered.set() or "answer", cancellation=threading.Event()))
    waiting.start()
    for _ in range(200):
        if owner.line.waiting(login) == 1:
            break
        threading.Event().wait(0.02)
    assert owner.line.waiting(login) == 1, "the third call waits at the gate"
    go.set()
    refusing.join(WAIT)
    assert seen[0] == ("refused", True, 2)
    assert not entered.wait(1.0), "no call is admitted at the old value after the refusal"
    assert status(owner, "codex")["automatic_capacity"] == 1
    held.end()  # A clean end after the gate's call found it full: the round at 1, so the waiting call goes in.
    assert entered.wait(WAIT)
    waiting.join(WAIT)
    assert not errors


def test_clean_ends_before_the_login_was_found_full_do_not_count(tmp_path):
    owner = owner_at(tmp_path, log=Log())
    for _ in range(2):
        call(owner, "codex")  # Clean, but nobody waited.
    first, second = Held(owner, "codex", 1), Held(owner, "codex", 1)
    with pytest.raises(ModelRouteBusy):
        call(owner, "codex")
    first.end()
    assert status(owner, "codex")["automatic_capacity"] == 2, "one clean end after the sighting is not a round of 2"
    second.end()
    assert status(owner, "codex")["automatic_capacity"] == 3


def test_configure_forgets_every_login_that_changed(tmp_path):
    codex = default_routes()[0]
    pair = [codex, dict(codex, id="codex-review", profile="reviewer")]
    owner = owner_at(tmp_path, pair, log=Log())
    for route_id in ("codex", "codex-review"):
        with pytest.raises(ModelProviderError):
            call(owner, route_id, refuse())
    assert len(json.loads((tmp_path / "gateway/cli-capacity.json").read_text(encoding="utf-8"))["logins"]) == 2
    owner.configure(default_routes()[1:])  # Both Codex logins go.
    assert json.loads((tmp_path / "gateway/cli-capacity.json").read_text(encoding="utf-8"))["logins"] == {}
    owner.configure(pair)  # Back: each at its start.
    assert (status(owner, "codex")["automatic_capacity"], status(owner, "codex-review")["automatic_capacity"]) == (2, 2)


def test_nothing_with_ok_false_is_clean_whatever_its_shape():
    assert gcr.capacity_verdict(result=SimpleNamespace(ok=False)) is None
    assert gcr.capacity_verdict(result=SimpleNamespace(ok=False, code="provider_failed")) is None
    assert gcr.capacity_verdict(result=SimpleNamespace(ok=False, code="provider_rate_limited")) == "refused"
    assert gcr.capacity_verdict(result=SimpleNamespace(ok=True)) == "clean"
    assert gcr.capacity_verdict(result="answer") == "clean"
