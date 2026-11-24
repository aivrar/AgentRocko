"""Source332a (item 2, baby step 5 with the hosted endpoints): where the provider offers a balance check (DeepSeek
today), the balance is saved with its time, read again before a paid call at most every 10 minutes and after any 402.
At zero the route is out until a check shows funds, and the call is refused before anything is sent. The saved
balance shows where "balance unknown" showed (Rocko's provider list and models list, the connections page).

Before: AR read the balance only during a connection check; it was not saved and steered nothing, so a DeepSeek
account at zero failed each call with a 402 and was then held out for a fixed hour.

What is a stand-in, and only that: the balance server (a real child process on a local socket, answering
/user/balance as DeepSeek documents it), the key ("stand-in-key"), and the model call itself (the adapter's own
sending step). The check goes through AR's own credential path: the adapter's own key handed to
endpoint_account_balance, the code the connection check uses. No real key, login or provider is touched.
"""
import http.client
import json
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from agent_rocko import account_facts
from agent_rocko import model_route_cooling as cooling
from agent_rocko.model_provider import (ModelMessage, ModelProviderError, ModelRequest, ModelRoute,
                                        OpenAICompatibleModelAdapter)

KEY = "stand-in-key"

SERVER = r'''
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
plan_path, log_path = Path(sys.argv[1]), Path(sys.argv[2])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def _answer(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        with log_path.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"method": self.command, "path": self.path,
                                  "authorization": self.headers.get("Authorization")}) + "\n")
        reply = json.loads(plan_path.read_text(encoding="utf-8")).get(self.path, {"status": 404})
        body = json.dumps(reply.get("body", {})).encode()
        self.send_response(reply.get("status", 200))
        for name, value in (reply.get("headers") or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()
'''


@pytest.fixture
def stand_in(tmp_path):
    """A stand-in server in its own child process: plan(paths) sets its answers, seen() lists what it was sent."""
    plan, log = tmp_path / "plan.json", tmp_path / "seen.jsonl"
    plan.write_text("{}", encoding="utf-8")
    log.write_text("", encoding="utf-8")
    script = tmp_path / "stand_in_server.py"
    script.write_text(SERVER, encoding="utf-8")
    child = subprocess.Popen([sys.executable, "-I", str(script), str(plan), str(log)], stdout=subprocess.PIPE,
                             text=True)
    try:
        port = int(child.stdout.readline())
        yield SimpleNamespace(
            port=port, plan=lambda value: plan.write_text(json.dumps(value), encoding="utf-8"),
            seen=lambda: [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line])
    finally:
        child.kill()  # The test's own stand-in server.
        child.wait(timeout=10)


def _balance(total, available=True):
    return {"/user/balance": {"status": 200, "body": {"is_available": available, "balance_infos": [
        {"currency": "USD", "total_balance": total, "granted_balance": "0.00", "topped_up_balance": total}]}}}


@pytest.fixture
def deepseek(stand_in, tmp_path, monkeypatch):
    """The official DeepSeek connection, its balance check sent to the stand-in server instead of the internet."""
    hosts = []

    class ToStandIn:
        def __init__(self, seconds, scope):
            self.seconds = seconds

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def connection(self, host, port, *, secure):
            hosts.append((host, secure))
            return http.client.HTTPConnection("127.0.0.1", stand_in.port, timeout=self.seconds)

        def check(self):
            return None

    monkeypatch.setattr("agent_rocko.endpoint_account_balance.HTTPExecutionControl", ToStandIn)
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    cooling.use_path(tmp_path / "route-state.json")
    account_facts.use_path(tmp_path / "account-facts.json")
    adapter = OpenAICompatibleModelAdapter(ModelRoute("deepseek", "https://api.deepseek.com", "deepseek-flash",
                                                      "remote_allowed"), api_key=KEY)
    sent = []

    def answer(*_args, **_kwargs):  # The model call itself: a stand-in for the adapter's own sending step.
        sent.append(time.time())
        if adapter.next_status is not None:
            raise ModelProviderError("upstream_status", f"provider returned HTTP {adapter.next_status}",
                                     status_code=adapter.next_status)
        return "answered"

    adapter.next_status = None
    adapter._execute = answer
    return SimpleNamespace(adapter=adapter, sent=sent, hosts=hosts, server=stand_in, root=tmp_path)


def _call(adapter):
    return adapter.execute(ModelRequest("paid-call", (ModelMessage("user", "hello"),), stream=False))


def _balance_reads(server):
    return [row for row in server.seen() if row["path"] == "/user/balance"]


def _age_the_reading():
    """As if the last reading and the last try were made 10 minutes and a second ago."""
    account_facts._balances["deepseek"]["observed_at"] -= account_facts.recheck_seconds() + 1
    account_facts._tried["deepseek"] -= account_facts.recheck_seconds() + 1


def test_a_balance_at_zero_refuses_the_call_before_anything_is_sent(deepseek):
    deepseek.server.plan(_balance("0.00"))
    with pytest.raises(ModelProviderError) as refused:
        _call(deepseek.adapter)
    assert refused.value.code == "provider_account_unavailable" and "not sent" in str(refused.value)
    assert deepseek.sent == [], "nothing was sent"
    reads = _balance_reads(deepseek.server)
    assert [row["authorization"] for row in reads] == ["Bearer " + KEY], "AR's own key, on its own check"
    assert deepseek.hosts == [("api.deepseek.com", True)]
    row = cooling._rows["deepseek"]
    assert (row["state"], row["reason"]) == ("out", "balance")
    assert account_facts.RECHECK_SECONDS - 5 < cooling.left("deepseek") <= account_facts.RECHECK_SECONDS
    saved = (deepseek.root / "account-facts.json").read_text(encoding="utf-8")
    assert '"0.00"' in saved and "observed_at" in saved and KEY not in saved


def test_the_balance_is_read_again_at_most_every_ten_minutes(deepseek):
    deepseek.server.plan(_balance("12.34"))
    assert _call(deepseek.adapter) == "answered"
    assert _call(deepseek.adapter) == "answered"
    assert len(_balance_reads(deepseek.server)) == 1, "a fresh reading is used as it is"
    _age_the_reading()
    assert _call(deepseek.adapter) == "answered"
    assert len(_balance_reads(deepseek.server)) == 2
    assert len(deepseek.sent) == 3 and not cooling._rows


def test_a_402_reads_the_balance_and_zero_holds_the_route_out_until_a_check_shows_funds(deepseek):
    deepseek.server.plan(_balance("1.00"))
    assert _call(deepseek.adapter) == "answered"
    deepseek.server.plan(_balance("0.00"))
    deepseek.adapter.next_status = 402
    with pytest.raises(ModelProviderError):
        _call(deepseek.adapter)
    assert len(_balance_reads(deepseek.server)) == 2, "read again right after the 402"
    assert cooling._rows["deepseek"]["reason"] == "balance"
    assert cooling.left("deepseek") <= account_facts.RECHECK_SECONDS, "not the 402's own hour"
    # The wait ends; the next call reads the balance again before it is sent, and funds let it go.
    cooling._rows["deepseek"]["until"] = time.time() - 1
    cooling._save()  # Review F7: every change starts from the saved file, so the ended wait is saved too.
    _age_the_reading()
    deepseek.server.plan(_balance("5.00"))
    deepseek.adapter.next_status = None
    assert _call(deepseek.adapter) == "answered"
    assert len(_balance_reads(deepseek.server)) == 3
    assert "deepseek" not in cooling._rows, "a call that worked cleared the mark"


def test_a_402_with_funds_left_is_the_login_s_own_out_mark(deepseek):
    deepseek.server.plan(_balance("9.00"))
    deepseek.adapter.next_status = 402
    with pytest.raises(ModelProviderError):
        _call(deepseek.adapter)
    assert len(_balance_reads(deepseek.server)) == 2  # Before the call (none saved yet), and after the 402.
    assert cooling._rows["deepseek"]["reason"] == "account"


def test_the_saved_balance_survives_a_restart_and_shows_where_unknown_showed(deepseek):
    deepseek.server.plan(_balance("12.34"))
    _call(deepseek.adapter)
    account_facts._balances.clear()
    account_facts.use_path(deepseek.root / "account-facts.json")  # A restart reads the saved file.
    from agent_rocko.endpoint_model_pool import _account_note
    from agent_rocko.hosted_providers import hosted_providers
    shown = next(row for row in hosted_providers() if row["provider_id"] == "deepseek")["balance"]
    assert shown["status"] == "checked" and shown["remaining"] == "12.34 USD"
    assert account_facts.note("deepseek").startswith("balance 12.34 USD (checked ")
    assert _account_note("deepseek") == {"account_note": account_facts.note("deepseek")}
    other = next(row for row in hosted_providers() if row["provider_id"] != "deepseek")["balance"]
    assert other == {"status": "unknown", "remaining": None}, "no check, no claim"


def test_no_check_without_a_key_or_on_another_connection(deepseek, stand_in):
    deepseek.server.plan(_balance("0.00"))
    for adapter in (OpenAICompatibleModelAdapter(ModelRoute("deepseek", "https://api.deepseek.com", "deepseek-flash",
                                                            "remote_allowed")),
                    OpenAICompatibleModelAdapter(ModelRoute("other", "https://api.other.invalid", "m",
                                                            "remote_allowed"), api_key=KEY)):
        adapter._execute = lambda *_a, **_k: "answered"
        assert _call(adapter) == "answered"
    assert _balance_reads(deepseek.server) == []


def test_a_balance_check_that_fails_says_nothing_and_the_call_goes(deepseek):
    deepseek.server.plan({"/user/balance": {"status": 500}})
    assert _call(deepseek.adapter) == "answered"
    assert _call(deepseek.adapter) == "answered"
    assert len(_balance_reads(deepseek.server)) == 1, "one try per 10 minutes, even when it fails"
    assert account_facts.balance("deepseek") is None and not cooling._rows


def test_the_connection_check_s_reading_is_saved(deepseek):
    reading = {"source": "provider_api", "observed_at_ns": time.time_ns(), "is_available": True,
               "balance_infos": [{"currency": "CNY", "total_balance": "88.10", "granted_balance": "0",
                                  "topped_up_balance": "88.10"}], "note": "x"}
    account_facts.note_balance("deepseek", reading)
    assert account_facts.balance("deepseek")["balances"] == [{"currency": "CNY", "total": "88.10"}]
    account_facts.note_balance("deepseek", None)
    assert account_facts.balance("deepseek") is not None, "no reading changes nothing"


def test_an_old_zero_whose_re_read_fails_is_unknown_and_the_call_goes(deepseek):
    # Review F4: only a reading made within the recheck time steers. Before: a zero read hours ago still refused the
    # call when the check failed, and the call was never sent.
    deepseek.server.plan(_balance("0.00"))
    with pytest.raises(ModelProviderError):
        _call(deepseek.adapter)
    cooling.clear("deepseek")  # The out mark's wait is over (a person's fix stands in for the 10 minutes).
    _age_the_reading()
    deepseek.server.plan({"/user/balance": {"status": 500}})
    assert _call(deepseek.adapter) == "answered", "unknown: the call goes"
    assert len(deepseek.sent) == 1 and len(_balance_reads(deepseek.server)) == 2
    assert account_facts.note("deepseek").startswith("balance unknown (a check failed at ")
    from agent_rocko.hosted_providers import hosted_providers
    assert next(row for row in hosted_providers() if row["provider_id"] == "deepseek")["balance"]["status"] == "unknown"
    # The next call reads nothing new (one try per recheck time) and still goes: the failed check's reading is unknown.
    assert _call(deepseek.adapter) == "answered"
    assert len(deepseek.sent) == 2 and len(_balance_reads(deepseek.server)) == 2


def test_an_account_the_provider_says_cannot_make_calls_is_said_as_that_not_as_zero(deepseek):
    # Review F4: is_available false with funds left. Before: "the balance was at zero".
    deepseek.server.plan(_balance("9.00", available=False))
    with pytest.raises(ModelProviderError) as refused:
        _call(deepseek.adapter)
    words = str(refused.value)
    assert "cannot make calls" in words and "balance 9.00 USD" in words and "zero" not in words
    assert deepseek.sent == [] and cooling._rows["deepseek"]["reason"] == "not_available"
    assert cooling.held_note("deepseek").startswith("out (the provider says this account cannot make calls) until ")
    assert account_facts.note("deepseek").startswith("the provider says this account cannot make calls (balance 9.00 USD")
    from agent_rocko.hosted_providers import hosted_providers
    shown = next(row for row in hosted_providers() if row["provider_id"] == "deepseek")["balance"]
    assert shown["status"] == "not_available" and shown["remaining"] == "9.00 USD"


def test_a_refused_pinned_route_writes_one_mark_not_one_per_call(deepseek):
    deepseek.server.plan(_balance("0.00"))
    for _ in range(3):
        with pytest.raises(ModelProviderError):
            _call(deepseek.adapter)
    marks = json.loads((deepseek.root / "route-state.json").read_text(encoding="utf-8"))
    assert list(marks) == ["deepseek"] and len(_balance_reads(deepseek.server)) == 1
