"""Source327a (item 13): an own-tools job's end is told to the cooling record, as a call's end is.

Before, only AR-tools calls told it anything (note_call, cool): a login an own-tools job found rate limited, signed
out or out of quota stayed unmarked, so the spread gave it to the next job, and a job that ended well never cleared
an older mark.

The "real_child" tests run AR's real worker step, the route's real run_job and the real job runner, with a stand-in
CLI as a real child in the real sandbox; only the route's waiting line is left out (the job is called at once). The
spread's choice is the real one, reading the real cooling record (kept in memory here). No login file is opened: the
stand-in CLI has none.
"""
from __future__ import annotations

import time
from types import SimpleNamespace as NS

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_route_spread as spread
from agent_rocko import model_route_cooling as cooling
from agent_rocko.cli_job_sandbox import SandboxUnavailable
from .test_cli_route_spread import CODEX, GROK, RUNTIME, _routes, _statuses
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    _fresh_lock_proof, _real, _runs, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX

ENDS = r'''
if scenario == "limit":            # The provider's rate limit, named in a line; the watch stops the job.
    out(type="error", code="rate_limit_exceeded", message="slow down")
    time.sleep(30)
if scenario == "signed_out":
    out(type="error", code="invalid_api_key", message="sign in again")
    time.sleep(30)
if scenario == "done":
    out(type="item.completed", item={"id": "m", "type": "agent_message", "text": "done"})
    sys.exit(0)
if scenario == "dies":             # Ends with an error and names nothing.
    sys.exit(3)
'''


@pytest.fixture(autouse=True)
def record(monkeypatch):
    """The cooling record, empty and in memory only."""
    monkeypatch.setattr(cooling, "_rows", {})
    monkeypatch.setattr(cooling, "_last_failure", {})
    monkeypatch.setattr(cooling, "_path", None)


@pytest.fixture
def route(stand_in, monkeypatch):
    """The worker step on a Codex route whose run_job is the real one."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    # Keep the fixture's interpreter under /usr, visible inside the job sandbox.
    with stand_in.fake.open("a") as script:
        script.write(ENDS)
    run, _ = _real(stand_in, monkeypatch)
    cli = run.__closure__ and next(cell.cell_contents for cell in run.__closure__
                                   if isinstance(cell.cell_contents, _CliExecutor))
    del cli.run_job  # The stand-in of the other tests' seam; the class's own run_job is under test here.
    cli.route = NS(provider_id=CODEX)
    # 06ccab4: run_job also names the slot's owner, purpose and wait observer; the stand-in slot ignores them.
    cli._invoke = lambda call, request, *, cancellation=None, **_slot: call(request, cancellation=cancellation)
    return run


def _next_login():
    """The spread's choice for a new worker when Codex is the default and nothing has been given out: None is the
    default's own login (Codex), else the other login's route."""
    return spread.choose(role="worker", routes=_routes(), statuses=_statuses(), capsules=[], runtime=RUNTIME)


@SANDBOX
def test_real_child_a_job_that_ends_rate_limited_cools_its_login_and_the_spread_gives_another(route):
    assert _next_login() is None
    with pytest.raises(fab.OwnToolsError) as stopped:
        route(prompt="limit")
    assert stopped.value.code == "provider_rate_limited"
    # Before Source327a: the record was empty and the spread's next choice was Codex again (None).
    assert cooling._rows[CODEX]["reason"] == "rate_limited" and cooling.left(CODEX) > 0
    assert _next_login() == "model-route:cli/grok"


@SANDBOX
def test_real_child_a_job_that_ends_signed_out_marks_its_login_out(route):
    with pytest.raises(fab.OwnToolsError) as stopped:
        route(prompt="signed_out")
    assert stopped.value.code == "provider_account_unavailable"
    assert (cooling._rows[CODEX]["state"], cooling._rows[CODEX]["reason"]) == ("out", "account")
    assert _next_login() == "model-route:cli/grok"


@SANDBOX
def test_real_child_a_job_that_ends_well_clears_a_mark_made_before_it_began(route):
    cooling.cool(CODEX)
    cooling._rows[CODEX]["seen_at"] -= 5  # The mark is older than the job's start.
    route(prompt="done")
    assert CODEX not in cooling._rows and _next_login() is None


@SANDBOX
def test_real_child_one_death_marks_nothing_and_a_second_within_the_window_cools(route):
    with pytest.raises(fab.OwnToolsError) as first:
        route(prompt="dies")
    assert first.value.code == "cli_exit_error" and CODEX not in cooling._rows, "one death: no mark, the retry stands"
    with pytest.raises(fab.OwnToolsError):
        route(prompt="dies")
    assert cooling._rows[CODEX]["reason"] == "repeated_failures" and _next_login() == "model-route:cli/grok"


def _end(ok=False, code=None, stopped_by=None, cancel_reason=None):
    return NS(ok=ok, code=code, stopped_by=stopped_by, cancel_reason=cancel_reason)


@pytest.mark.parametrize("stopped_by", sorted(cooling._JOB_OWN_STOPS) if hasattr(cooling, "_JOB_OWN_STOPS") else ["?"])
def test_a_stop_of_the_job_s_own_watch_says_nothing_about_the_login(stopped_by):
    for _ in range(2):  # Twice within the window: never counted as a failure either.
        cooling.note_job(CODEX, _end(code="timeout", stopped_by=stopped_by), started_at=time.time())
    assert cooling._rows == {} and cooling._last_failure == {}


@pytest.mark.parametrize("end", [
    _end(code="ModelExecutionCancelled", cancel_reason="user_cancelled"),
    _end(code="ModelExecutionCancelled", cancel_reason="workflow_deadline"),
    _end(code="context_budget_exhausted", stopped_by="context_full"),
    _end(code="cli_start_busy"), _end(code="cli_job_project_changed"), _end(code=None),
], ids=["person_s_stop", "workflow_limit", "context_full", "start_busy", "changed_project", "no_code"])
def test_ends_that_say_nothing_about_the_login(end):
    for _ in range(2):
        cooling.note_job(CODEX, end, started_at=time.time())
    assert cooling._rows == {} and cooling._last_failure == {}


def test_the_job_s_end_is_counted_as_a_call_s_end_is():
    """Two failures within the window cool; a job that worked in between starts the count again; a mark made after a
    job began is not cleared by that job."""
    died = _end(code="provider_failed", stopped_by="provider_failed")
    cooling.note_job(GROK, died, started_at=time.time())
    cooling.note_job(GROK, _end(ok=True), started_at=time.time())
    cooling.note_job(GROK, died, started_at=time.time())
    assert GROK not in cooling._rows, "a job that worked in between: one failure again"
    cooling.note_job(GROK, _end(code="provider_unavailable", stopped_by="never_connected"), started_at=time.time(),
                     network_up=lambda: True)  # Review F3: counted only while the host's network is up.
    assert cooling._rows[GROK]["reason"] == "repeated_failures"
    began = time.time() - 60
    cooling.note_job(GROK, _end(ok=True), started_at=began)
    assert GROK in cooling._rows, "that job began before the mark and proves nothing about it"
    cooling.note_job(None, died) or cooling.note_job(GROK, object())  # Neither can fail a job.


def test_a_job_that_never_ran_tells_the_record_nothing():
    """The route's real run_job: a job that raises before any CLI ran (no sandbox) reaches no note."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.adapter, cli.route = NS(provider_name="codex"), NS(provider_id=CODEX)
    # 06ccab4: run_job also names the slot's owner, purpose and wait observer; the stand-in slot ignores them.
    cli._invoke = lambda call, request, *, cancellation=None, **_slot: call(request, cancellation=cancellation)

    def refused(adapter, cancellation):
        raise SandboxUnavailable("no sandbox here")
    for _ in range(2):
        with pytest.raises(SandboxUnavailable):
            cli.run_job(refused)
    assert cooling._rows == {} and cooling._last_failure == {}
    assert cli.run_job(lambda adapter, cancellation: _end(code="provider_rate_limited", stopped_by="rate_limited"))
    assert cooling._rows[CODEX]["reason"] == "rate_limited"
    # A job is timed from its own start: one that ends well does not clear a mark made while it ran.
    cooling.clear(CODEX)

    def marked_meanwhile(adapter, cancellation):
        time.sleep(0.05)
        cooling.cool(CODEX)
        return _end(ok=True)
    cli.run_job(marked_meanwhile)
    assert CODEX in cooling._rows
