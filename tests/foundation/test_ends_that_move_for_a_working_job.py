"""Source327a (baby step 5), items 1 and 2: three ends that cut a job its watch vouched for.

Item 1: a workflow's own limit moves for a running job its watch vouches for (Source317a). A campaign's end and the
request's own expiry did not: when one of them was the near end, the move was refused and the job was cut there.
Item 2: a job outside a workflow step ended at its first ceiling however well it was working.

The records are the real ones (a real workflow record, the real request record behind it). No model call, no CLI.
"""
from __future__ import annotations

from agent_rocko.cli_job_runner import job_hard_seconds
from agent_rocko.cli_job_watch import JobLimits
from agent_rocko.global_resource_contracts import MAX_RESOURCE_LEASE_DURATION_NS
from agent_rocko.orchestration_workflow import catch_all_of
from agent_rocko.workflow_delivery_journal import MAX_ROOT_LIFETIME_SECONDS
from .test_job_vouched_limit import S, _end, _series
from .test_job_window import _Clock, _run, _step, _watch


# --- Item 1: a campaign's end ------------------------------------------------------------------------------------------

def _in_campaign(state, campaign_end):
    """The workflow's record as it reads when it is one version of a campaign that ends at `campaign_end`."""
    return {**state, "config": {**state["config"], "campaign": {"root": {"deadline_unix_ns": campaign_end}}}}


def test_a_campaign_s_end_moves_by_what_a_running_job_added(tmp_path):
    _scenario, _runtime, journal, own_end = _series(tmp_path)
    state, near = journal.snapshot(), own_end - 600 * S
    assert catch_all_of(_in_campaign(state, near))["ends_at_ns"] == near, "the campaign's end is the near one"
    moved = {**state, "job_extension_s": 3600}
    # Before Source327a: still `near`; the campaign's end stood whatever a job had added.
    assert catch_all_of(_in_campaign(moved, near))["ends_at_ns"] == near + 3600 * S
    assert catch_all_of(moved)["ends_at_ns"] == own_end + 3600 * S, "the workflow's own end moves as before"
    assert catch_all_of(_in_campaign(state, own_end + 600 * S))["ends_at_ns"] == own_end, "a far campaign end: no change"


def test_the_real_record_takes_a_move_of_a_near_campaign_end(tmp_path):
    """The record's own write (extend_for_job), asked to move the campaign's end when that is the near one."""
    _scenario, _runtime, journal, own_end = _series(tmp_path)
    near = own_end - 600 * S

    def end_of(state):
        return catch_all_of(_in_campaign(state, near))["ends_at_ns"]
    state = journal.extend_for_job(3600, from_end_ns=near, end_of=end_of)
    # Before: nothing was written (the move "would not move the end"), and the job was cut at the campaign's end.
    assert (state.get("job_extensions"), state.get("job_moved_from_ns")) == (1, near)
    assert end_of(state) == near + 3600 * S
    again = journal.extend_for_job(3600, from_end_ns=near, end_of=end_of)
    assert again["job_extensions"] == 1, "the same move asked again writes nothing"


# --- Item 1: the request's own end --------------------------------------------------------------------------------------

def _request(tmp_path):
    """A real workflow whose own limit has been moved by a running job past its request's expiry (six hours after
    the request was made), as a long job does: the request's expiry is now the near end."""
    scenario, runtime, journal, _ = _series(tmp_path)
    for _ in range(2):
        journal.extend_for_job(4 * 3600, from_end_ns=_end(journal.snapshot()), end_of=_end)
    own_end = _end(journal.snapshot())
    config = journal.snapshot()["config"]
    roots = scenario.controller.delivery_journal
    root_id = config["completion_delivery"]["root_id"]
    expiry = roots.root(root_id)["expires_at_ns"]
    assert expiry < own_end and runtime.nested.deadline(config) == expiry, "the request's expiry is the near end"
    return scenario.controller, runtime, journal, config, roots, root_id, expiry, own_end


def test_the_request_s_end_moves_for_a_running_job_its_watch_vouches_for(tmp_path):
    controller, runtime, journal, config, roots, root_id, expiry, own_end = _request(tmp_path)
    recorded, end = controller._move_for_job(journal, 3600, expiry)
    # Before Source327a: (False, own_end). The request's end was "in no workflow's record to move: it stands".
    assert (recorded, end) == (True, own_end)
    root = roots.root(root_id)
    assert root["expires_at_ns"] == expiry + 3600 * S and runtime.nested.deadline(config) == expiry + 3600 * S
    assert journal.snapshot()["job_extensions"] == 2, "the workflow's own limit was not the near end: not moved again"
    limits = root["limits"]
    events = len(roots._events("root", root_id))
    assert controller._move_for_job(journal, 3600, expiry) == (True, own_end), "asked again: it is in the record"
    assert len(roots._events("root", root_id)) == events and roots.root(root_id)["limits"] == limits
    assert roots.extend_root(root_id, workflow_id=config["workflow_id"], kind="accepted")["expires_at_ns"] \
        >= expiry + 3600 * S, "the record still reads, and progress extends it as before"


def test_the_request_s_end_does_not_move_from_an_end_it_does_not_have_or_for_a_stranger(tmp_path):
    controller, _runtime, journal, config, roots, root_id, expiry, own_end = _request(tmp_path)
    assert roots.extend_for_job(root_id, workflow_id=config["workflow_id"], seconds=3600,
                                from_end_ns=expiry - S) is False
    assert roots.extend_for_job(root_id, workflow_id="another-workflow", seconds=3600, from_end_ns=expiry) is False
    assert roots.root(root_id)["expires_at_ns"] == expiry and len(roots._events("root", root_id)) >= 1
    assert controller._move_for_job(journal, 3600, expiry - S) == (False, own_end)


def test_the_request_s_end_never_moves_past_its_far_bound(tmp_path):
    """24 hours after the request was made: the bound its record already had for every extension."""
    _controller, _runtime, _journal, config, roots, root_id, expiry, _own = _request(tmp_path)
    lifetime = roots.root(root_id)["limits"]["lifetime_seconds"]
    bound = expiry - lifetime * S + MAX_ROOT_LIFETIME_SECONDS * S
    end, moves = expiry, 0
    while roots.extend_for_job(root_id, workflow_id=config["workflow_id"], seconds=4 * 3600, from_end_ns=end):
        end, moves = roots.root(root_id)["expires_at_ns"], moves + 1
        assert moves <= 12
    assert end == bound and roots.root(root_id)["expires_at_ns"] == bound and moves >= 1


# --- Item 2: a job outside a workflow step ------------------------------------------------------------------------------

def test_a_job_outside_a_step_that_keeps_making_new_ground_passes_its_ceiling():
    clock = _Clock()
    watch = _watch(clock, hard_end=None)
    stopped = _run(watch, clock, 3700, lambda tick: _step(watch, "probe", f"result {tick}") if tick % 30 == 0 else None)
    # Before Source327a: (3600, "timeout", "job_ceiling", ...), with a new step result every half minute.
    assert stopped is None and watch.ceiling_extensions == 1


def test_outside_a_step_the_other_limits_still_end_a_job_that_makes_no_new_ground():
    clock = _Clock()
    watch = _watch(clock, hard_end=None)
    stopped = _run(watch, clock, 3700, lambda tick: watch.model_event() if tick % 2 == 0 else None)
    assert stopped is not None and stopped[1:3] == ("timeout", "nothing_new") and stopped[0] <= 601
    clock = _Clock()
    watch = _watch(clock, hard_end=None)
    stopped = _run(watch, clock, 3700)
    assert stopped is not None and stopped[1:3] == ("timeout", "no_progress")


def test_the_job_process_s_own_far_limit_is_the_same_with_and_without_a_step():
    limits, far = JobLimits(), MAX_RESOURCE_LEASE_DURATION_NS / 1e9

    class _Step:
        deadline_unix_ns = 10 ** 30
    # Before: 3600.0 with no step, so the process ended at one ceiling whatever its watch said.
    assert job_hard_seconds(limits, None) == far and job_hard_seconds(limits, _Step()) == far
