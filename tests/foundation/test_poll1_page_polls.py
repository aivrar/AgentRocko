"""poll1: the rows of the page's timed reads are sampled unless a person chose otherwise (a saved choice wins: from the
saved settings through the start's environment to the mode the start reads). The three timed GETs poll1 marks (the
capsule directory's continuation pages, the workflow panel's read, the Logs page's auto refresh) are paths the existing
server rule and sampler already take as page polls (that part held before poll1 too; it is kept to show the paths
qualify as they are)."""
import pytest

from tests.foundation.test_log_keep_and_polls_340a import EMPTY, _rows, two_logs  # noqa: F401 (a fixture)

TIMED = [("/api/v1/product/state/supplemental", "provider_id=orchestrator-graph&after_item_id=a&limit=99"),
         ("/api/v1/orchestrators", "action=workflow&workflow_id=flow%3A1"),
         ("/api/v1/logs", "action=records&span=24h&store=main&limit=50")]


@pytest.mark.parametrize("saved,mode", [(None, "sampled"), ("own_log", "own_log"), ("off", "off"),
                                        ("sampled", "sampled")])
def test_a_saved_choice_goes_from_the_settings_through_the_start_s_environment_and_none_saved_is_sampled(
        monkeypatch, saved, mode):
    """The round trip the default needs, with the real functions: the saved harness settings, startup_environment
    (what the start exports), and the mode the start reads from that environment."""
    from agent_rocko import cli
    from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment
    settings = normalize_settings({**defaults(), **({} if saved is None else {"page_poll_rows": saved})})
    exported = startup_environment({"settings": settings, "revision": 1, "sha256": "0" * 64}, {})
    monkeypatch.delenv(cli.PAGE_POLL_ROWS_ENV, raising=False)
    if saved is None:
        assert cli.PAGE_POLL_ROWS_ENV not in exported, "nothing saved: nothing exported, the code's default holds"
    else:
        assert exported[cli.PAGE_POLL_ROWS_ENV] == saved
        monkeypatch.setenv(cli.PAGE_POLL_ROWS_ENV, exported[cli.PAGE_POLL_ROWS_ENV])
    assert cli._page_poll_rows_mode() == mode
    assert cli._PagePollRows(cli._page_poll_rows_mode()).mode == mode
    assert cli._PagePollRows("not-a-mode").mode == "sampled"


@pytest.mark.parametrize("path,query", TIMED)
def test_the_existing_rule_and_sampler_take_the_three_timed_paths_as_page_polls_and_a_click_is_not(
        two_logs, monkeypatch, path, query):
    from agent_rocko import first_party_ui as fpu
    from agent_rocko.first_party_ui import FirstPartyUiSessionAuthority
    cli, main, reads, root = two_logs
    assert cli._page_poll_allowed(path, query), "the server's rule takes this timed read as it is"
    monkeypatch.setattr(fpu, "_PAGE_POLL_RULE", cli._page_poll_allowed)  # As AR's start sets it.
    sampler = cli._PagePollRows("sampled")
    monkeypatch.setattr(cli, "_PAGE_POLLS", sampler)
    authority = FirstPartyUiSessionAuthority(("system:read",), audit_sink=cli._first_party_ui_audit_sink(main, reads))
    issued = authority.issue_or_resume(None)
    common = dict(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token, body_sha256=EMPTY, request_bytes=0,
                  method="GET", path=path, query=query)

    def read(request_id, timed):
        admission = authority.authorize(request_id=request_id, page_poll=timed, **common)
        assert admission.page_poll is timed
        authority.release(admission, outcome="completed", status=200)
    for n in range(3):
        read(f"poll-{n}", True)
    for key in sampler._last:
        sampler._last[key] -= cli.PAGE_POLL_SAMPLE_SECONDS + 1  # A minute later.
    read("poll-3", True)
    read("click-1", False)
    polls = [row for row in _rows(root / "reads") if row["details"].get("poll")]
    assert [row["correlation"]["request_id"] for row in polls] == ["poll-0", "poll-0", "poll-3", "poll-3"]
    assert [row["details"].get("poll_rows_left_out") for row in polls] == [None, None, 2, 2]
    clicks = [row for row in _rows(root) + _rows(root / "reads") if row["correlation"].get("request_id") == "click-1"]
    assert len(clicks) == 2 and not any(row["details"].get("poll") for row in clicks)
    assert not [row for row in _rows(root) if row["details"].get("poll")], "no timed read in the main log"
