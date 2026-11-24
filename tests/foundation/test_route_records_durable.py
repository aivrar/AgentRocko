"""Source332a review F10: AR keeps its own record of each step it takes about a route's limits or an account, in its
operation log, durable (synced to disk), with typed fields only: a mark set (its reason, its end, and whether that end
is the provider's reset or growing wait number n), a mark cleared (and by what), a balance read (or a check that
failed), a call refused before sending, a learned window or ceiling saved, replaced or cleared, and Claude's limit
facts when their status changes. Not one row per call.

Before: the marks were written as ordinary log rows (lost with a crash), and the balance reads, refusals, learned
limits and Claude's limit facts left no record at all. The log here is AR's real operation log in a test folder; the
logins are names and the readings are stand-ins. No key exists anywhere in this test.
"""
import json
import time

import pytest

from agent_rocko import account_facts
from agent_rocko import model_call_watch
from agent_rocko import model_request_context as request_context
from agent_rocko import model_route_cooling as cooling
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute
from agent_rocko.operation_debug_log import OperationDebugLog

ROUTE = ModelRoute("stand-in.hosted", "https://hosted.example.invalid/v1", "stand-in-model", "remote_allowed")
TPM_REFUSAL = json.dumps({"error": {"message": "Request too large for stand-in-model: tokens per minute (TPM): "
                                               "Limit 30000, Requested 41000."}})


@pytest.fixture
def log(tmp_path, monkeypatch):
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    monkeypatch.setattr(request_context, "_LEARNED_WINDOWS", {})
    cooling.use_path(tmp_path / "route-state.json")
    account_facts.use_path(tmp_path / "account-facts.json")
    request_context.use_limits_root(tmp_path)
    log = OperationDebugLog(tmp_path / "logs")
    log.durable_flags = []
    emit = log.emit

    def watched(**fields):
        log.durable_flags.append((fields["event_type"], fields.get("durable", False)))
        return emit(**fields)

    log.emit = watched
    monkeypatch.setattr(model_call_watch, "_log", log)
    yield log
    request_context._LIMITS_ROOT.clear()


def _rows(log, event_type):
    if not log.path.exists():
        return []
    rows = [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if row["event_type"] == event_type]


def _reading(total, available=True):
    return {"observed_at_ns": time.time_ns(), "is_available": available,
            "balance_infos": [{"currency": "USD", "total_balance": total}]}


def test_a_mark_set_says_where_its_end_came_from_and_a_clear_says_by_what(log):
    cooling.cool("login.a")
    cooling.mark_out("login.b", reset_at=time.time() + 3600)
    cooling.cool("login.c", seconds=90)
    cooling.clear("login.a")
    cooling.note_call("login.z", None)  # A call that worked with no mark: no row.
    rows = _rows(log, "model_route.marked")
    assert [(row["correlation"]["provider_id"], row["outcome"]) for row in rows] == [
        ("login.a", "cooling"), ("login.b", "out"), ("login.c", "cooling"), ("login.a", "clear")]
    grown, reset, set_wait, cleared = (row["details"] for row in rows)
    assert (grown["until_from"], grown["wait_number"], grown["scope"]) == ("growing_wait", 1, "login")
    assert grown["reason"] == "rate_limited" and grown["until"] > time.time()
    assert reset["until_from"] == "provider_reset" and reset["reason"] == "account"
    assert set_wait["until_from"] == "set_wait"
    assert cleared["by"] == "person" and cleared["cleared"] == [{"reason": "rate_limited", "scope": "login"}]
    assert all(durable for event, durable in log.durable_flags if event == "model_route.marked")


def test_a_model_s_own_mark_names_its_model(log):
    cooling.note_call("stand-in.hosted", ModelProviderError("upstream_status", "provider returned HTTP 429",
                                                           status_code=429),
                      model="stand-in-model", origin=ROUTE.endpoint_origin)
    rows = _rows(log, "model_route.marked")
    assert len(rows) == 1 and rows[0]["details"]["scope"] == "model"
    assert rows[0]["details"]["model"] == "stand-in-model"


def test_balance_reads_failures_and_refusals_are_kept(log):
    account_facts.note_balance("deepseek", _reading("0.00"))
    account_facts._note_failed_check("deepseek")
    account_facts.note_balance("deepseek", _reading("0.00"))
    account_facts._hold("deepseek", "balance", account_facts.balance("deepseek"))
    account_facts._hold("deepseek", "balance", account_facts.balance("deepseek"))  # Already held: no second row.
    reads = _rows(log, "account.balance_read")
    assert [row["outcome"] for row in reads] == ["read", "failed", "read"]
    assert reads[0]["details"]["balances"] == [{"currency": "USD", "total": "0.00"}]
    refused = _rows(log, "account.refused_before_sending")
    assert len(refused) == 1 and refused[0]["outcome"] == "balance"
    assert refused[0]["details"]["balances"] == [{"currency": "USD", "total": "0.00"}]
    assert [row["details"]["reason"] for row in _rows(log, "model_route.marked")] == ["balance"]
    assert all(durable for event, durable in log.durable_flags if event.startswith("account."))


def test_learned_limits_saved_replaced_and_cleared_are_kept(log):
    request = ModelRequest("learned", (ModelMessage("user", "hello"),), stream=False)
    request_context.learn_window(ROUTE, request, 40000)
    request_context.learn_window(ROUTE, request, 30000)
    request_context.learn_window(ROUTE, request, 60000)  # Not lower: nothing learned, no row.
    request_context.learn_refusal(ROUTE, request, 413, TPM_REFUSAL)
    request_context.forget_learned(ROUTE.provider_id, ROUTE.endpoint_origin)
    rows = _rows(log, "route_limits.learned")
    assert [(row["details"]["kind"], row["outcome"], row["details"]["by"], row["details"]["value"])
            for row in rows] == [("window", "saved", "refusal", 40000), ("window", "replaced", "refusal", 30000),
                                 ("ceiling", "saved", "refusal", 30000),
                                 ("window and ceiling", "cleared", "person", None)]
    assert all(row["details"]["model"] == "stand-in-model" for row in rows)
    assert all(durable for event, durable in log.durable_flags if event == "route_limits.learned")


def test_claude_s_limit_facts_are_kept_when_their_status_changes_not_on_every_call(log):
    reset = int(time.time()) + 3600
    for used, status in ((0.4, "allowed"), (0.5, "allowed"), (0.8, "allowed_warning"), (0.9, "allowed_warning")):
        account_facts.note_limit("anthropic.claude-sdk", {"status": status, "rate_limit_type": "five_hour",
                                                          "utilization": used, "resets_at": reset})
    rows = _rows(log, "account.limit_facts")
    assert [(row["outcome"], row["details"]["utilization"]) for row in rows] == [("allowed", 0.4),
                                                                                ("allowed_warning", 0.8)]
    assert all(durable for event, durable in log.durable_flags if event == "account.limit_facts")


def test_every_row_written_is_valid_for_the_log(log):
    # The log refuses an outcome that is not a lowercase identifier, and a refused row is lost without a word (the
    # record can't fail a call). So each kind written above must be accepted.
    cooling.cool("login.a")
    account_facts.note_balance("deepseek", _reading("5.00", available=False))
    account_facts._hold("deepseek", "not_available", account_facts.balance("deepseek"))
    account_facts._note_failed_check("deepseek")
    request = ModelRequest("learned", (ModelMessage("user", "hello"),), stream=False)
    request_context.learn_window(ROUTE, request, 40000)
    request_context.replace_learned_windows(ROUTE.provider_id, ROUTE.endpoint_origin, {"stand-in-model": 50000})
    written = [json.loads(line)["event_type"] for line in log.path.read_text(encoding="utf-8").splitlines()]
    assert len(written) == len(log.durable_flags), "every row offered was written"
    replaced = _rows(log, "route_limits.learned")[-1]
    assert (replaced["outcome"], replaced["details"]["by"], replaced["details"]["value"]) == (
        "replaced", "model_list", 50000)
