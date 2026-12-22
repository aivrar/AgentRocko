"""Source332a (items 3 and 4, baby step 5 with the hosted endpoints): a 429's Retry-After or x-ratelimit-reset goes
into the saved cooling record; mark_out and cool take the reset time when one is known; with none known the wait grows
on each repeat with no success in between, and a call that works clears it.

Before: a 429 was not counted in the saved record at all (only the endpoint pool's own 30-second memory wait), a rate
limit always cooled 300 s and an out mark always lasted 3600 s, so a login out for the day or the week failed again
every hour, and a free endpoint out for the day was tried again 30 s later.
Review: F2, a 429 on a hosted endpoint holds that route's model, not the provider (account marks stay on the login);
F3, a 429 with no reset starts at 30 s and doubles up to an hour; F6, a reset in milliseconds is read as such, and a
past or unreadable reset is no reset known (the growing wait), not a wait of zero. The waits are settings.

What is a stand-in, and only that: the hosted endpoint (a real child process on a local socket answering 429 with the
headers named in each test) and the login names. The adapter, its reply reading and the cooling record are AR's own.
"""
import json
import time

import pytest

from agent_rocko import model_route_cooling as cooling
from agent_rocko.endpoint_quota import reset_seconds
from agent_rocko.model_provider import (ModelMessage, ModelProviderError, ModelRequest, ModelRoute,
                                        OpenAICompatibleModelAdapter)
from .test_account_balance_steers import stand_in  # noqa: F401  (a fixture, used by name)

LOGIN = "stand-in.hosted"


@pytest.fixture
def record(tmp_path, monkeypatch):
    from agent_rocko import harness_settings_live
    harness_settings_live.use_root(None)
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    path = tmp_path / "route-state.json"
    cooling.use_path(path)
    return path


def refused(status, code="upstream_status", reset_at=None):
    error = ModelProviderError(code, "x", status_code=status)
    if reset_at is not None:
        error.reset_at = reset_at
    return error


def _ended(login=LOGIN):
    """The wait ran out (with no call in between), in the saved file the record reads before each change."""
    cooling._rows[login]["until"] = time.time() - 1
    cooling._path.write_text(json.dumps(cooling._rows), encoding="utf-8")


def _waits(mark, times, login=LOGIN):
    found = []
    for _ in range(times):
        mark()
        found.append(round(cooling.left(login)))
        _ended(login)
    return found


def test_a_429_with_a_reset_goes_into_the_saved_record_and_survives_a_restart(record):
    reset = time.time() + 900
    cooling.note_call(LOGIN, refused(429, reset_at=reset))
    row = json.loads(record.read_text(encoding="utf-8"))[LOGIN]
    assert (row["state"], row["reason"]) == ("cooling", "rate_limited") and abs(row["until"] - reset) < 1
    cooling._rows.clear()
    cooling.use_path(record)
    assert 890 < cooling.left(LOGIN) <= 900


def test_a_429_without_a_reset_starts_at_thirty_seconds_and_doubles_to_an_hour(record):
    # Review F3 (before: 5 minutes first).
    assert _waits(lambda: cooling.note_call(LOGIN, refused(429)), 9) == [30, 60, 120, 240, 480, 960, 1920, 3600, 3600]
    cooling.note_call(LOGIN, None, started_at=time.time())
    assert LOGIN not in cooling._rows, "a call that worked cleared the count"
    cooling.note_call(LOGIN, refused(429))
    assert round(cooling.left(LOGIN)) == 30


def test_calls_failing_side_by_side_count_once(record):
    cooling.note_call(LOGIN, refused(429))
    cooling.note_call(LOGIN, refused(429))
    cooling.note_call(LOGIN, refused(429))
    assert 25 < cooling.left(LOGIN) <= 30 and cooling._rows[LOGIN]["strikes"] == 1


def test_the_count_survives_a_restart_while_nothing_is_held(record):
    cooling.note_call(LOGIN, refused(429))
    _ended()
    cooling._rows.clear()
    cooling.use_path(record)
    assert cooling.left(LOGIN) == 0.0, "an ended wait holds nothing"
    assert cooling.overlay([{"route_ref": "endpoint:x", "available_capacity": 1}],
                           lambda: [{"route_ref": "endpoint:x", "provider_id": LOGIN}])[0]["available_capacity"] == 1
    cooling.note_call(LOGIN, refused(429))
    assert round(cooling.left(LOGIN)) == 60


def test_an_out_mark_with_no_reset_grows_from_an_hour_to_a_day(record):
    assert [round(wait / 60) for wait in _waits(lambda: cooling.note_call(LOGIN, refused(401)), 7)] == [
        60, 120, 240, 480, 960, 1440, 1440]
    cooling.note_call(LOGIN, None, started_at=time.time())
    cooling.mark_out(LOGIN)
    assert round(cooling.left(LOGIN) / 60) == 60


def test_mark_out_and_cool_take_a_known_reset(record):
    reset = time.time() + 5 * 3600
    cooling.mark_out("out.login", reset_at=reset)
    cooling.cool("cool.login", reset_at=time.time() + 90)
    assert abs(cooling._rows["out.login"]["until"] - reset) < 1
    assert 85 < cooling.left("cool.login") <= 90
    cooling.note_call("account.login", refused(402, reset_at=reset))
    assert cooling._rows["account.login"]["state"] == "out" and abs(cooling._rows["account.login"]["until"] - reset) < 1


def test_a_reset_far_away_is_bounded_to_a_week(record):
    cooling.mark_out(LOGIN, reset_at=time.time() + 30 * 86400)
    assert cooling.left(LOGIN) <= cooling.MAX_RESET_SECONDS + 1


def test_a_reset_in_milliseconds_or_already_past_is_read_as_such(record):
    # Review F6: a plain number above 1e12 is milliseconds; a past reset is no reset known (the growing wait).
    cooling.cool("ms.login", reset_at=(time.time() + 600) * 1000)
    assert 590 < cooling.left("ms.login") <= 600
    cooling.cool("past.login", reset_at=time.time() - 60)
    assert round(cooling.left("past.login")) == 30
    cooling.mark_out("past.out", reset_at=time.time() - 60)
    assert round(cooling.left("past.out") / 60) == 60


def test_a_held_login_says_until_which_day_and_time(record):
    reset = time.time() + 3 * 86400
    cooling.mark_out(LOGIN, reset_at=reset, reason="limit")
    day = time.strftime("%a %H:%M", time.localtime(reset))
    assert cooling.held_note(LOGIN) == f"out (allowance used) until {day}"
    assert f"out until {day}" in cooling.out_note(LOGIN, "stand-in-model")
    cooling.cool("soon.login", reset_at=time.time() + 120)
    assert cooling.held_note("soon.login") == "rate limited until " + time.strftime(
        "%H:%M", time.localtime(cooling._rows["soon.login"]["until"]))


def test_reset_headers_are_read_as_the_provider_gives_them():
    now = 1_800_000_000.0
    assert reset_seconds({"retry_after_seconds": 45.0, "reset_requests": "10m"}) == 45.0
    assert reset_seconds({"reset_requests": "6m0s", "reset_tokens": "1.5s", "remaining_requests": 0}) == 360.0
    assert reset_seconds({"reset_requests": "1s", "reset_tokens": "17ms", "remaining_tokens": 0}) == pytest.approx(0.017)
    assert reset_seconds({"reset_requests": "2m", "reset_tokens": "1h"}) == 3600.0, "none named as run out: the later"
    assert reset_seconds({"reset": "30"}, now=now) == 30.0
    assert reset_seconds({"reset": str(int(now + 600))}, now=now) == 600.0, "a Unix time"
    assert reset_seconds({"reset": str(int((now + 600) * 1000))}, now=now) == 600.0, "review F6: in milliseconds"
    assert reset_seconds({"reset": str(int(now - 600))}, now=now) is None, "review F6: past is none known"
    assert reset_seconds({"retry_after_seconds": 0.0, "reset": "20"}, now=now) == 20.0, "a Retry-After of 0 names none"
    assert reset_seconds({"reset_requests": "0s"}) is None
    assert reset_seconds({"reset_requests": "soon"}) is None
    assert reset_seconds({}) is None and reset_seconds(None) is None


def _limited(stand_in, headers, model="stand-in-model", status=429):
    stand_in.plan({"/v1/chat/completions": {"status": status, "headers": headers,
                                            "body": {"error": {"message": "slow down"}}}})
    adapter = OpenAICompatibleModelAdapter(ModelRoute(LOGIN, f"http://127.0.0.1:{stand_in.port}/v1", model,
                                                      "local_only"), max_rate_limit_retries=0)
    with pytest.raises(ModelProviderError) as failed:
        adapter.execute(ModelRequest("limited", (ModelMessage("user", "hello"),), stream=False))
    assert failed.value.status_code == status
    return failed.value


def test_real_http_a_429_s_reset_header_reaches_the_saved_record(record, stand_in):
    error = _limited(stand_in, {"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "2m0s",
                                "x-ratelimit-reset-tokens": "1s"})
    assert 115 < error.reset_at - time.time() <= 120
    assert 115 < cooling.left(LOGIN, "stand-in-model") <= 120
    assert json.loads(record.read_text(encoding="utf-8"))  # Saved.


def test_real_http_a_429_s_retry_after_reaches_the_saved_record(record, stand_in):
    _limited(stand_in, {"Retry-After": "45"})
    assert 40 < cooling.left(LOGIN, "stand-in-model") <= 45


def test_real_http_a_429_with_no_reset_waits_thirty_seconds(record, stand_in):
    _limited(stand_in, {})
    assert round(cooling.left(LOGIN, "stand-in-model")) == 30  # Review F3 (before: 5 minutes).


def test_real_http_a_429_with_a_past_reset_takes_the_growing_wait(record, stand_in):
    # Review F6: before, a past reset was read as a wait of 0 and the 429 held nothing.
    error = _limited(stand_in, {"x-ratelimit-reset": str(int(time.time()) - 120)})
    assert getattr(error, "reset_at", None) is None
    assert round(cooling.left(LOGIN, "stand-in-model")) == 30


def _routes(port):
    origin = f"http://127.0.0.1:{port}/v1"
    return [{"route_ref": "endpoint:a", "provider_id": LOGIN, "model": "stand-in-model", "endpoint": origin},
            {"route_ref": "endpoint:b", "provider_id": LOGIN, "model": "other-model", "endpoint": origin}]


def test_real_http_a_429_holds_that_route_s_model_and_not_the_provider(record, stand_in):
    # Review F2: before, a 429 on one model held every route of the provider.
    _limited(stand_in, {"Retry-After": "60"})
    rows = [{"route_ref": "endpoint:a", "available_capacity": 1}, {"route_ref": "endpoint:b", "available_capacity": 1}]
    shown = cooling.overlay(rows, lambda: _routes(stand_in.port))
    assert shown[0]["available_capacity"] == 0 and shown[0]["cooldown_scope"] == "this_model"
    assert shown[0]["held_note"].startswith("rate limited until ")
    assert shown[1] == rows[1], "the provider's other model is not held"
    assert cooling.left(LOGIN, "other-model") == 0.0 and cooling.left(LOGIN) == 0.0
    assert cooling.held_note(LOGIN, "other-model") is None
    assert LOGIN not in json.loads(record.read_text(encoding="utf-8")), "saved under the model's key"


def test_real_http_an_account_refusal_still_holds_the_whole_login(record, stand_in):
    # Review F2: 401, 402 and 403 are the account's, so they stay on the login.
    _limited(stand_in, {}, status=401)
    shown = cooling.overlay([{"route_ref": "endpoint:a"}, {"route_ref": "endpoint:b"}], lambda: _routes(stand_in.port))
    assert all(row["available_capacity"] == 0 and row["cooldown_scope"] == "this_login" for row in shown)


def test_a_call_that_works_clears_only_its_own_model_s_mark(record):
    cooling.note_call(LOGIN, refused(429), model="a", origin="https://h.example")
    cooling.note_call(LOGIN, refused(429), model="b", origin="https://h.example")
    cooling.note_call(LOGIN, None, started_at=time.time() + 1, model="a", origin="https://h.example")
    assert cooling.left(LOGIN, "a") == 0.0 and cooling.left(LOGIN, "b") > 0


def test_a_person_s_fix_clears_the_login_and_its_models(record):
    cooling.note_call(LOGIN, refused(429), model="a", origin="https://h.example")
    cooling.mark_out(LOGIN)
    cooling.clear(LOGIN)
    assert not cooling._rows and json.loads(record.read_text(encoding="utf-8")) == {}


def test_the_waits_are_settings(record, monkeypatch):
    # The user: "anything that can be a user specified option for dynamic adaption is welcomed".
    from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment
    saved = normalize_settings({**defaults(), "rate_wait_first_seconds": 45, "rate_wait_cap_seconds": 90,
                                "out_wait_first_seconds": 600, "reset_cap_days": 2, "balance_recheck_seconds": 120,
                                "cli_avoid_near_limit": False})
    changes = startup_environment({"revision": 1, "sha256": "x", "settings": saved}, {})
    assert {key: changes[key] for key in changes if key.startswith(("AR_HARNESS_RATE", "AR_HARNESS_OUT",
                                                                    "AR_HARNESS_RESET", "AR_HARNESS_BALANCE",
                                                                    "AR_HARNESS_CLI_AVOID"))} == {
        "AR_HARNESS_RATE_WAIT_FIRST_SECONDS": "45", "AR_HARNESS_RATE_WAIT_CAP_SECONDS": "90",
        "AR_HARNESS_OUT_WAIT_FIRST_SECONDS": "600", "AR_HARNESS_RESET_CAP_DAYS": "2",
        "AR_HARNESS_BALANCE_RECHECK_SECONDS": "120", "AR_HARNESS_CLI_AVOID_NEAR_LIMIT": "0"}
    with pytest.raises(ValueError):
        normalize_settings({**defaults(), "rate_wait_first_seconds": 0})
    for key, value in changes.items():
        monkeypatch.setenv(key, value)
    assert _waits(lambda: cooling.note_call(LOGIN, refused(429)), 3) == [45, 90, 90]
    cooling.mark_out("out.login")
    assert round(cooling.left("out.login")) == 600
    cooling.mark_out("far.login", reset_at=time.time() + 5 * 86400)
    assert cooling.left("far.login") <= 2 * 86400 + 1
    monkeypatch.setenv("AR_HARNESS_RATE_WAIT_FIRST_SECONDS", "999999")
    assert cooling.setting("rate_wait_first_seconds") == 30, "a value out of range is the default"


# Second review S5 and Q1 ------------------------------------------------------------------------------------------

def test_a_first_wait_set_above_the_cap_stops_at_the_cap(record, monkeypatch):
    # S5: before, min(max(first, cap), ...) let a first wait above the cap win.
    monkeypatch.setenv("AR_HARNESS_RATE_WAIT_FIRST_SECONDS", "600")
    monkeypatch.setenv("AR_HARNESS_RATE_WAIT_CAP_SECONDS", "60")
    assert _waits(lambda: cooling.note_call(LOGIN, refused(429)), 2) == [60, 60]


def test_two_hosts_under_one_provider_name_keep_their_own_model_holds(record):
    # Q1: two saved endpoint rows may share a provider name on different hosts (only route refs must differ). A 429
    # on one host's model holds that host's route only; the pool, recovery and the chat backup ask with the host.
    cooling.cool("shared.name", model="m", origin="https://one.example")
    configured = lambda: [{"route_ref": "endpoint:one", "provider_id": "shared.name", "model": "m"},
                          {"route_ref": "endpoint:two", "provider_id": "shared.name", "model": "m"}]
    hosts = {"endpoint:one": "https://one.example", "endpoint:two": "https://two.example"}
    rows = [{"route_ref": "endpoint:one", "available_capacity": 1}, {"route_ref": "endpoint:two", "available_capacity": 1}]
    shown = cooling.overlay(rows, configured, hosts.get)
    assert shown[0]["available_capacity"] == 0 and shown[1] == rows[1]
    assert cooling.left("shared.name", "m", "https://two.example") == 0.0
    assert cooling.left("shared.name", "m", "https://one.example") > 0


def _two_host_pool():
    from types import SimpleNamespace
    from agent_rocko.endpoint_model_pool import EndpointModelPool
    rows = [{"route_ref": "endpoint:" + name, "provider_id": "shared.name", "endpoint": f"https://{name}.example/v1",
             "model": "m", "privacy": "remote_allowed", "context_tokens": 8192, "capacity": 1, "credential_ref": None,
             "timeout_seconds": 60} for name in ("one", "two")]
    return EndpointModelPool(rows, {}, provider_limits={"shared.name": 1}, adapter_factory=lambda route, **options:
                             SimpleNamespace(route=route, context_tokens=options["context_tokens"]))


def test_a_pool_route_keeps_its_row_fields_and_its_host_is_asked_by_ref(tmp_path):
    # Q1, after the wide run: a host field on the route rows broke the strict route-row checks (team plans, fleet
    # status). The rows keep their exact fields; the pool that runs a route gives its host by its ref.
    from types import SimpleNamespace
    from agent_rocko.endpoint_model_pool import route_host
    pool = _two_host_pool()
    assert [set(row) for row in pool.configured_model_routes()] == [
        {"route_ref", "provider_id", "model", "privacy", "transport", "supported_roles", "capacity",
         "context_tokens"}] * 2
    resolver = SimpleNamespace(endpoint_pool=pool)
    assert route_host(resolver, "endpoint:one") == "https://one.example"
    assert route_host(resolver, "endpoint:two") == "https://two.example"
    assert route_host(resolver, "endpoint:gone") is None and route_host(resolver, "model-route:cli/codex") is None
    assert route_host(SimpleNamespace(endpoint_pool=None), "endpoint:one") is None and route_host(None, "x") is None


def test_the_route_page_shows_a_model_hold_on_its_own_host_only(record):
    # Q1 through the real resolver: its route statuses ask the pool for each endpoint route's host.
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.endpoint_pool = _two_host_pool()
    cooling.cool("shared.name", model="m", origin="https://one.example")
    shown = {row["route_ref"]: row for row in resolver.route_statuses()}
    assert shown["endpoint:one"]["available_capacity"] == 0 and "held_note" in shown["endpoint:one"]
    assert shown["endpoint:two"]["available_capacity"] == 1 and "held_note" not in shown["endpoint:two"]
