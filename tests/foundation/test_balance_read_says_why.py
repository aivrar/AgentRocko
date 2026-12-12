"""Source335a X2: a failed balance read says why. The account.balance_read row of a failed read carries its kind:
not_asked, timed_out, connect_failed, status_NNN, too_large, unknown_shape or stopped. Never a value, a header or
response text. The callers keep their behaviour: a failed read says nothing about the account, and the call goes.

Before: endpoint_account_balance returned None for every failure and the row said only "failed" (Run 11A's read
before the paid call). The DeepSeek balance address is answered by a stand-in server in its own child process,
reached through AR's real HTTP control (its time limit and stop are real); no real key or provider is touched."""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time

import pytest

from agent_rocko import account_facts
from agent_rocko import endpoint_account_balance as balance
from agent_rocko import model_call_watch
from agent_rocko import model_route_cooling as cooling
from agent_rocko.model_http_control import HTTPExecutionControl
from agent_rocko.model_provider import ModelRoute, OpenAICompatibleModelAdapter

from .test_cli_usage_read import Log

KEY = "stand-in-key"
SECRET = "secret-text"
SERVER = r'''
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
mode_path = Path(sys.argv[1])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def do_GET(self):
        mode = mode_path.read_text(encoding="utf-8")
        if mode == "hang":
            time.sleep(30)
            return
        good = {"is_available": True, "balance_infos": [{"currency": "USD", "total_balance": "5.00",
                                                          "granted_balance": "0.00", "topped_up_balance": "5.00"}]}
        body = json.dumps({"ok": good, "status_503": {"error": "secret-text 503"},
                           "too_large": {"pad": "secret-text " + "x" * 9000},
                           "unknown_shape": {"is_available": "secret-text yes"}}[mode]).encode()
        self.send_response(503 if mode == "status_503" else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Account", "secret-text-header")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
print(server.server_address[1], flush=True)
server.serve_forever()
'''


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """The balance address answered by a stand-in server child; mode(name) sets how it answers."""
    mode = tmp_path / "mode.txt"
    mode.write_text("ok", encoding="utf-8")
    script = tmp_path / "balance_server.py"
    script.write_text(SERVER, encoding="utf-8")
    child = subprocess.Popen([sys.executable, "-I", str(script), str(mode)], stdout=subprocess.PIPE, text=True)
    port = {"value": int(child.stdout.readline())}

    class ToStandIn(HTTPExecutionControl):
        """AR's real HTTP control, its one connection sent to the stand-in instead of the internet."""
        def connection(self, host, _port, *, secure, validate=None):
            assert (host, secure) == ("api.deepseek.com", True)
            return super().connection("127.0.0.1", port["value"], secure=False)

    monkeypatch.setattr(balance, "HTTPExecutionControl", ToStandIn)
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    monkeypatch.setattr(cooling, "_path", None, raising=False)
    for name in ("_limits", "_balances", "_tried", "_checking"):
        monkeypatch.setattr(account_facts, name, {})
    monkeypatch.setattr(account_facts, "_path", account_facts._path)  # Put back after the test.
    account_facts.use_path(tmp_path / "account-facts.json")
    log = Log(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    try:
        yield type("StandIn", (), {"log": log, "port": port,
                                   "mode": staticmethod(lambda name: mode.write_text(name, encoding="utf-8"))})
    finally:
        child.kill()  # The test's own stand-in server.
        child.wait(timeout=10)


def _adapter(endpoint="https://api.deepseek.com", key=KEY):
    return OpenAICompatibleModelAdapter(ModelRoute("deepseek", endpoint, "deepseek-flash", "remote_allowed"),
                                        api_key=key)


def _failed_row(log):
    row, = [row for row in log.rows if row["event_type"] == "account.balance_read"]
    assert row["outcome"] == "failed"
    return row


def _closed_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.mark.parametrize("mode, why", [("status_503", "status_503"), ("too_large", "too_large"),
                                       ("unknown_shape", "unknown_shape"), ("hang", "timed_out"),
                                       ("closed", "connect_failed"), ("no_key", "not_asked")])
def test_real_server_a_failed_balance_read_says_why_and_never_what_it_was_told(stand_in, monkeypatch, mode, why):
    monkeypatch.setattr(account_facts, "CHECK_SECONDS", 1.0)  # The balance check's own 3 s, shorter for the test.
    if mode == "closed":
        stand_in.port["value"] = _closed_port()
    elif mode != "no_key":
        stand_in.mode(mode)
    began = time.monotonic()
    assert account_facts._check(_adapter(key=None if mode == "no_key" else KEY), force=True) is None
    assert time.monotonic() - began < 5, "the check's own time limit holds"
    row = _failed_row(stand_in.log)
    assert row["details"]["why"] == why
    assert SECRET not in json.dumps(row) and KEY not in json.dumps(row)


@pytest.mark.parametrize("mode", ["status_503", "too_large", "unknown_shape", "hang"])
def test_the_connection_check_s_reading_is_still_none_for_each_failure(stand_in, mode):
    stand_in.mode(mode)
    scope = account_facts._Scope(1.0)
    assert balance.observe_account_balance(scope, provider_id="deepseek", endpoint="https://api.deepseek.com",
                                           secret=KEY) is None


def test_real_server_a_good_reading_has_no_why_and_is_kept(stand_in):
    reading, why = balance.read_account_balance(account_facts._Scope(3.0), provider_id="deepseek",
                                                endpoint="https://api.deepseek.com/v1", secret=KEY)
    assert why is None and reading["balance_infos"][0]["total_balance"] == "5.00"


@pytest.mark.parametrize("provider, endpoint, key", [("groq", "https://api.deepseek.com", KEY),
                                                     ("deepseek", "https://example.invalid", KEY),
                                                     ("deepseek", "https://api.deepseek.com", None)])
def test_a_read_that_is_not_the_documented_one_is_not_asked(stand_in, provider, endpoint, key):
    assert balance.read_account_balance(account_facts._Scope(3.0), provider_id=provider, endpoint=endpoint,
                                        secret=key) == (None, "not_asked")


def test_real_server_a_read_stopped_while_time_is_left_says_stopped(stand_in):
    stand_in.mode("hang")

    class Stop:  # The connection check's own stop: set by the person, with time left.
        def __init__(self):
            self.flag = threading.Event()

        def is_set(self):
            return self.flag.is_set()

        def remaining(self):
            return 20.0

    stop = Stop()
    threading.Timer(0.5, stop.flag.set).start()
    began = time.monotonic()
    assert balance.read_account_balance(stop, provider_id="deepseek", endpoint="https://api.deepseek.com",
                                        secret=KEY) == (None, "stopped")
    assert time.monotonic() - began < 5, "the stop is seen at once"
