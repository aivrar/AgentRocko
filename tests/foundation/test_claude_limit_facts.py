"""Source332a (items 4 and 5, baby step 5 with the hosted endpoints): Claude's own limit facts (resets_at,
rate_limit_type, utilization) are kept and shown in Rocko's models list and to the person ("82% of the 5-hour limit
used", "out until Thu 09:00"), and a login Claude refuses for its limit is out until the reset Claude named.

Before: the worker kept only status == "rejected" from the SDK's rate-limit event, on the job path, and dropped the
rest; the chat path dropped the event. A refusal cooled Claude for a flat 300 s, even when it was out until the
weekly reset, so every 5 minutes another call or job was given to it and refused again.

Review F1: a rejected event alone fails nothing (a job went on failing on it, even while extra usage carried the work
on); the failure comes from the assistant error or the terminal result that says rate limit, and the reset an out mark
waits for is the REJECTED event's own, never a later allowed event's. Review F2: a limit on one model family holds the
refused route's model only. Review F11: a login near its limit gets new work after the other free logins.

What is a stand-in, and only that: the claude_agent_sdk package (its messages, its RateLimitEvent and RateLimitInfo
as the managed runtime's SDK 0.2.176 has them, overage_status included, and its query) and, for the job, its bundled
CLI. The worker runs as a real child process (the chat call through the adapter; the job in AR's real job sandbox);
the adapter, the job runner, the cooling record and the saved facts are AR's own. No login of any kind is read or
written here.
"""
from __future__ import annotations

import json
import sys
import time
from types import SimpleNamespace

import pytest

from agent_rocko import account_facts
from agent_rocko import claude_sdk_worker as worker
from agent_rocko import model_route_cooling as cooling
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from .test_cli_job_live_checks import _claude_runtime, area  # noqa: F401  (area: a fixture, used by name)
from .test_job_vouched_limit import SANDBOX

CLAUDE = "anthropic.claude-sdk"

CHAT_SDK = r'''"""A stand-in for claude_agent_sdk: one chat turn, with the rate-limit events PLAN names."""
import json


class _Bag:
    def __init__(self, **values):
        self.__dict__.update(values)


class ClaudeAgentOptions(_Bag):
    pass


class AssistantMessage(_Bag):
    pass


class SystemMessage(_Bag):
    pass


class ResultMessage(_Bag):
    pass


class ToolUseBlock(_Bag):
    pass


class RateLimitInfo(_Bag):
    pass


class RateLimitEvent(_Bag):
    pass


PLAN = json.loads(PLAN_TEXT)


async def query(*, prompt, options):
    yield SystemMessage(subtype="init", data={"tools": [], "mcp_servers": []})
    for limit in PLAN.get("limits", [PLAN["limit"]] if PLAN.get("limit") else []):
        yield RateLimitEvent(rate_limit_info=RateLimitInfo(**limit), uuid="u", session_id="s")
    failed = PLAN.get("error")
    refused = failed or PLAN.get("status_429")  # status_429: the terminal result alone says 429 (second review S3).
    yield AssistantMessage(error=failed, parent_tool_use_id=None, content=[], model="claude-sonnet-qualified",
                           stop_reason=None if refused else "end_turn", message_id="msg_stand_in")
    if refused:
        yield ResultMessage(subtype="success", is_error=True, num_turns=1, stop_reason=None, terminal_reason="api_error",
                            permission_denials=[], deferred_tool_use=None, result="refused", api_error_status=429,
                            usage=None)
    else:
        yield ResultMessage(subtype="success", is_error=False, num_turns=1, stop_reason="end_turn",
                            terminal_reason="completed", permission_denials=[], deferred_tool_use=None,
                            result="Exact answer", usage={"input_tokens": 12, "cache_read_input_tokens": 8,
                                                              "cache_creation_input_tokens": 4, "output_tokens": 6})
'''

RUNNER = r'''import runpy, sys
sys.path.insert(0, SDK_PARENT)
worker = sys.argv[2]  # The adapter runs: <python> -I <worker> <arguments>
sys.argv = [worker] + sys.argv[3:]
runpy.run_path(worker, run_name="__main__")
'''


@pytest.fixture
def clean(monkeypatch):
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {})
    monkeypatch.setattr(cooling, "_path", None)


def _adapter(tmp_path, plan, model="sonnet"):
    package = tmp_path / "sdk" / "claude_agent_sdk"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(CHAT_SDK.replace("PLAN_TEXT", repr(json.dumps(plan))))
    (package / "types.py").write_text("class StreamEvent:\n    pass\n")
    runner = tmp_path / "stand-in-python"
    runner.write_text("#!" + sys.executable + "\n" + RUNNER.replace("SDK_PARENT", repr(str(package.parent))))
    runner.chmod(0o755)
    return ClaudeSdkModelAdapter(model=model, executable=str(runner), workspace_root=tmp_path, scratch_root=tmp_path)


def _chat(tmp_path, plan, model="sonnet"):
    """One chat call through the real adapter, its worker a real child process on the stand-in SDK."""
    adapter = _adapter(tmp_path, plan, model)
    return adapter.execute(ModelRequest("claude-limits", (ModelMessage("user", "hello"),), stream=False))


def _at(moment):
    return cooling.local_time(moment)


def test_real_child_a_chat_call_keeps_and_shows_claude_s_limit_use(tmp_path, clean):
    reset = int(time.time()) + 2 * 3600
    _chat(tmp_path, {"limit": {"status": "allowed_warning", "resets_at": reset, "rate_limit_type": "five_hour",
                               "utilization": 0.82}})
    assert account_facts.note(CLAUDE) == f"82% of the 5-hour limit used, resets {_at(reset)}"
    assert not cooling._rows, "a warning holds nothing"


def test_real_child_a_chat_call_refused_for_the_limit_is_out_until_claude_s_reset(tmp_path, clean):
    reset = int(time.time()) + 3 * 3600
    with pytest.raises(ModelProviderError) as refused:
        _chat(tmp_path, {"limit": {"status": "rejected", "resets_at": reset, "rate_limit_type": "five_hour",
                                   "utilization": 1.0}, "error": "rate_limit"})
    assert refused.value.code == "provider_rate_limited"
    row = cooling._rows[CLAUDE]
    assert (row["state"], row["reason"], row["until"]) == ("out", "limit", reset)  # Before: cooling for 300 s.
    assert account_facts.note(CLAUDE) == f"5-hour limit reached, resets {_at(reset)}"
    assert f"out until {_at(reset)}" in cooling.out_note(CLAUDE, "sonnet")


def test_real_child_a_refusal_waits_for_the_rejected_limit_s_reset_not_a_later_allowed_one(tmp_path, clean):
    # Review F1 (b): the 5-hour limit refused; a weekly "allowed" event came after it. The out mark waits for the
    # 5-hour reset (before: the last event seen won, so it waited for the weekly reset, days later).
    five_hour, weekly = int(time.time()) + 2 * 3600, int(time.time()) + 5 * 86400
    with pytest.raises(ModelProviderError):
        _chat(tmp_path, {"limits": [{"status": "rejected", "resets_at": five_hour, "rate_limit_type": "five_hour"},
                                    {"status": "allowed", "resets_at": weekly, "rate_limit_type": "seven_day",
                                     "utilization": 0.3}], "error": "rate_limit"})
    assert cooling._rows[CLAUDE]["until"] == five_hour
    assert account_facts.note(CLAUDE) == (f"5-hour limit reached, resets {_at(five_hour)}; "
                                          f"30% of the weekly limit used, resets {_at(weekly)}")


def test_real_child_a_one_model_limit_holds_that_model_until_its_reset(tmp_path, clean):
    # Review F2: the record holds a model on its own, so a weekly Opus refusal holds the Opus route until the reset
    # and the login's other models stay free (before: the whole login cooled as a rate limit with no reset).
    reset = int(time.time()) + 3 * 86400
    with pytest.raises(ModelProviderError):
        _chat(tmp_path, {"limit": {"status": "rejected", "resets_at": reset, "rate_limit_type": "seven_day_opus"},
                         "error": "rate_limit"}, model="opus")
    assert CLAUDE not in cooling._rows
    assert abs(cooling.left(CLAUDE, "opus") - (reset - time.time())) < 5
    assert cooling.left(CLAUDE, "sonnet") == 0.0 and cooling.left(CLAUDE) == 0.0
    assert cooling.held_note(CLAUDE, "opus") == f"out (allowance used) until {_at(reset)}"
    assert account_facts.note(CLAUDE) == f"weekly Opus limit reached, resets {_at(reset)}"


def test_real_child_a_refusal_with_no_reset_named_takes_the_growing_wait(tmp_path, clean):
    with pytest.raises(ModelProviderError):
        _chat(tmp_path, {"error": "rate_limit"})
    assert cooling._rows[CLAUDE]["reason"] == "rate_limited" and 25 < cooling.left(CLAUDE) <= 30  # Review F3.
    assert account_facts.note(CLAUDE) is None


def test_only_typed_limit_facts_pass():
    info = SimpleNamespace(status="rejected", resets_at=1_900_000_000, rate_limit_type="five_hour", utilization=0.5,
                           overage_status="allowed", overage_disabled_reason="free text from the provider")
    assert worker._limit_facts(info) == {"status": "rejected", "resets_at": 1_900_000_000,
                                         "rate_limit_type": "five_hour", "utilization": 0.5,
                                         "overage_status": "allowed"}
    assert worker._limit_facts(SimpleNamespace(status="odd")) == {}
    assert account_facts.clean_limit({"status": "allowed", "rate_limit_type": "<b>", "resets_at": "soon",
                                      "utilization": 7, "note": "x", "overage_status": "odd"}) == {"status": "allowed"}
    assert account_facts.clean_limit({"status": "rejected", "resets_at": 1_900_000_000_000})["resets_at"] == \
        1_900_000_000, "milliseconds are read as seconds"
    assert account_facts.clean_limit("rejected") is None
    assert account_facts.refusing({"status": "rejected"}) and not account_facts.refusing(
        {"status": "rejected", "overage_status": "allowed"})


def test_a_passed_reset_is_no_longer_shown():
    account_facts.note_limit("stand-in.claude", {"status": "rejected", "resets_at": int(time.time()) - 5,
                                                 "rate_limit_type": "five_hour"})
    assert account_facts.note("stand-in.claude") is None


def test_the_facts_survive_a_restart(tmp_path):
    path = tmp_path / "account-facts.json"
    account_facts.use_path(path)
    reset = int(time.time()) + 4 * 86400
    account_facts.note_limit(CLAUDE, {"status": "allowed", "resets_at": reset, "rate_limit_type": "seven_day",
                                      "utilization": 0.4})
    account_facts._limits.clear()
    account_facts.use_path(path)
    assert account_facts.note(CLAUDE) == f"40% of the weekly limit used, resets {_at(reset)}"


def test_rocko_s_models_list_and_the_cli_page_show_them(clean):
    reset = int(time.time()) + 3600
    account_facts.note_limit(CLAUDE, {"status": "allowed_warning", "resets_at": reset, "rate_limit_type": "five_hour",
                                      "utilization": 0.82})
    cooling.mark_out(CLAUDE, reset_at=reset, reason="limit")
    from agent_rocko.component_application_services import _route_account
    from agent_rocko.gateway_cli_routes import _login_notes
    words = f"82% of the 5-hour limit used, resets {_at(reset)}"
    assert _route_account(CLAUDE) == {"held": f"out (allowance used) until {_at(reset)}", "account": words}
    assert _login_notes(CLAUDE) == {"held_note": f"out (allowance used) until {_at(reset)}", "account_note": words}
    assert _route_account("nothing.known") == {} and _login_notes("nothing.known") == {}


def test_a_model_s_hold_shows_on_that_route_only(clean):
    # Review F2: Rocko's models list and the CLI page read the model's own mark with the login's.
    reset = int(time.time()) + 86400
    cooling.mark_out(CLAUDE, reset_at=reset, reason="limit", model="opus")
    from agent_rocko.component_application_services import _route_account
    from agent_rocko.gateway_cli_routes import _login_notes
    assert _route_account(CLAUDE, "opus") == {"held": f"out (allowance used) until {_at(reset)}"}
    assert _route_account(CLAUDE, "sonnet") == {} and _login_notes(CLAUDE, "sonnet") == {}
    # The pool's view (model_route_execution.route_statuses): the held model's route only.
    rows = [{"route_ref": "model-route:opus", "available_capacity": 1},
            {"route_ref": "model-route:sonnet", "available_capacity": 1}]
    shown = cooling.overlay(rows, lambda: [{"route_ref": "model-route:opus", "provider_id": CLAUDE, "model": "opus"},
                                           {"route_ref": "model-route:sonnet", "provider_id": CLAUDE, "model": "sonnet"}])
    assert (shown[0]["available_capacity"], shown[0]["cooldown_scope"]) == (0, "this_model") and shown[1] == rows[1]


JOB_SDK = r'''"""A stand-in for claude_agent_sdk: a job whose messages STEPS names."""
import json
from dataclasses import dataclass, field


class ClaudeAgentOptions:
    def __init__(self, **options):
        self.__dict__.update(options)


@dataclass
class AssistantMessage:
    content: list
    error: object = None


@dataclass
class UserMessage:
    content: list


@dataclass
class SystemMessage:
    subtype: str = ""


@dataclass
class ResultMessage:
    result: str
    subtype: str = "success"
    is_error: bool = False
    terminal_reason: str = "completed"
    num_turns: int = 1
    usage: dict = field(default_factory=dict)
    api_error_status: int = None


@dataclass
class RateLimitInfo:
    status: str
    resets_at: int = None
    rate_limit_type: str = None
    utilization: float = None
    overage_status: str = None


@dataclass
class RateLimitEvent:
    rate_limit_info: RateLimitInfo
    uuid: str = ""
    session_id: str = ""


class ToolUseBlock:
    pass


class ToolResultBlock:
    pass


STEPS = json.loads(STEPS_TEXT)


async def query(*, prompt, options):
    for step in STEPS:
        if "limit" in step:
            yield RateLimitEvent(RateLimitInfo(**step["limit"]))
        elif "error" in step:
            yield AssistantMessage([], error=step["error"])
        elif "assistant" in step:
            yield AssistantMessage([])
        else:
            yield ResultMessage(**step["result"])
'''

REFUSED = {"result": {"result": "refused", "subtype": "success", "is_error": True, "terminal_reason": "api_error",
                      "api_error_status": 429}}
DONE = {"result": {"result": "done"}}


def _job(area, steps, provider="test.fake-claude"):
    from agent_rocko.cli_job_runner import JobSettings, make_job_copy, run_cli_job
    from agent_rocko.cli_job_watch import JobLimits
    release = _claude_runtime(area.root / "state")
    inside = f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages/claude_agent_sdk"
    (release / inside / "__init__.py").write_text(JOB_SDK.replace("STEPS_TEXT", repr(json.dumps(steps))))
    claude = SimpleNamespace(provider_name="claude-sdk", login_environment_name=None, reasoning_effort="medium",
                             process_group_recovery_supported=True, service_tier=None, environment={},
                             executable="/nonexistent/python", managed_sdk_state_root=area.root / "state",
                             route=SimpleNamespace(model="stand-in", provider_id=provider))
    copy = make_job_copy(area.project, area.root / "claude" / "copy")
    return run_cli_job(claude, copy=copy, prompt="do the job", job_root=area.root / "claude" / "job",
                       settings=JobSettings(limits=JobLimits(no_progress_seconds=60.0)))


@SANDBOX
def test_real_child_a_claude_job_refused_for_its_limit_keeps_the_facts_and_is_out_until_the_reset(area, clean):
    reset = int(time.time()) + 3 * 3600
    outcome = _job(area, [{"limit": {"status": "rejected", "resets_at": reset, "rate_limit_type": "five_hour",
                                     "utilization": 1.0}}, {"error": "rate_limit"}, REFUSED])
    assert outcome.code == "provider_rate_limited", (outcome.code, outcome.stopped_by, outcome.message)
    assert outcome.refused_limit == {"status": "rejected", "rate_limit_type": "five_hour", "resets_at": reset,
                                     "utilization": 1.0}
    assert account_facts.note("test.fake-claude") == f"5-hour limit reached, resets {_at(reset)}"
    cooling.note_job("test.fake-claude", outcome)  # As the route's run_job wrapper tells the cooling record.
    row = cooling._rows["test.fake-claude"]
    assert (row["state"], row["reason"], row["until"]) == ("out", "limit", reset)  # Before: cooling for 300 s.


@SANDBOX
def test_real_child_a_rejected_limit_while_extra_usage_carries_on_fails_nothing(area, clean):
    # Review F1 (a): the 5-hour limit is rejected but extra usage carries the work on, and the job finishes. Before:
    # the rejected event itself failed the job as rate limited.
    reset = int(time.time()) + 2 * 3600
    outcome = _job(area, [{"limit": {"status": "rejected", "resets_at": reset, "rate_limit_type": "five_hour",
                                     "overage_status": "allowed"}}, {"assistant": True}, DONE])
    assert outcome.ok and outcome.code is None, (outcome.code, outcome.stopped_by, outcome.message)
    assert outcome.refused_limit is None
    cooling.note_job("test.fake-claude", outcome, started_at=time.time() - 60)
    assert not cooling._rows
    assert account_facts.note("test.fake-claude") == (f"5-hour limit reached, resets {_at(reset)}; "
                                                      "extra usage carries on")


@SANDBOX
def test_real_child_a_job_waits_for_the_rejected_limit_s_reset_not_a_later_allowed_one(area, clean):
    # Review F1 (b) on the job path: the failure line names the rejected event's facts.
    five_hour, weekly = int(time.time()) + 2 * 3600, int(time.time()) + 5 * 86400
    outcome = _job(area, [{"limit": {"status": "rejected", "resets_at": five_hour, "rate_limit_type": "five_hour"}},
                          {"limit": {"status": "allowed", "resets_at": weekly, "rate_limit_type": "seven_day"}},
                          {"error": "rate_limit"}, REFUSED])
    assert outcome.code == "provider_rate_limited"
    cooling.note_job("test.fake-claude", outcome)
    assert cooling._rows["test.fake-claude"]["until"] == five_hour



def test_an_outcome_that_cannot_be_read_never_fails_the_job_s_record():
    # Review F9: the outcome's limit facts are read inside the try. Before: read outside it, so an outcome that
    # raised there failed the job's record.
    from agent_rocko import cli_job_runner

    class Unreadable:
        def __getattr__(self, name):
            raise RuntimeError(f"unreadable {name}")

    seen = []
    adapter = SimpleNamespace(route=SimpleNamespace(provider_id="anthropic.claude-sdk", model="sonnet"),
                              provider_name="claude_agent_sdk", note_answering_model=seen.append)
    cli_job_runner._note_job(adapter, Unreadable())
    assert account_facts.notes("anthropic.claude-sdk") == []


# Second review S3, S4, S6 -----------------------------------------------------------------------------------------

def test_real_child_a_one_model_limit_refused_with_status_429_holds_that_model_not_the_login(tmp_path, clean):
    # S3: the adapter marked the model, then the call's end saw status 429 with no origin and cooled the whole login.
    reset = int(time.time()) + 3 * 86400
    with pytest.raises(ModelProviderError) as refused:
        _chat(tmp_path, {"limit": {"status": "rejected", "resets_at": reset, "rate_limit_type": "seven_day_opus"},
                         "status_429": True}, model="opus")
    assert refused.value.status_code == 429
    assert CLAUDE not in cooling._rows and cooling.left(CLAUDE, "sonnet") == 0.0, "marked once: the model only"
    assert abs(cooling.left(CLAUDE, "opus") - (reset - time.time())) < 5


def test_a_warning_with_no_reset_never_passes_a_login_over(clean, monkeypatch):
    # S4: before, a warning with no reset counted as near its limit for ever.
    monkeypatch.setattr(account_facts, "_limits", {})
    account_facts.note_limit(CLAUDE, {"status": "allowed_warning", "rate_limit_type": "five_hour", "utilization": 0.9})
    assert account_facts.near_limit(CLAUDE) is False
    account_facts.note_limit(CLAUDE, {"status": "allowed_warning", "rate_limit_type": "seven_day", "utilization": 0.9,
                                      "resets_at": int(time.time()) + 3600})
    assert account_facts.near_limit(CLAUDE) is True


def test_a_claude_default_route_shows_the_hold_kept_under_its_adapter_s_model(tmp_path, clean):
    # S6: the CLI page asked by "configured-default"; the mark is kept under the model the adapter runs ("sonnet").
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    reset = int(time.time()) + 3600
    cooling.mark_out(CLAUDE, reset_at=reset, reason="limit", model="sonnet")
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True, adapter_factory=lambda *args: None)
    row = next(row for row in owner.route_statuses() if row["route_ref"] == "model-route:cli/claude")
    assert row["model"] == "sonnet" and row["held_note"] == f"out (allowance used) until {_at(reset)}"
