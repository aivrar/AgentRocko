"""Source335a X3: the times AR writes for the person (the hold notes, "Waiting for X until 14:05", account notes) are on
the person's clock. The page sends its browser's zone name when it opens its session; AR keeps a zone it knows, in
memory and in its state (a restart has it before any page loads), and logs a change once. With none known yet: the
system zone, as before.

Before: every such time used the distro's own zone. WSL maps the user's Windows zone to America/Chihuahua, an hour
ahead, so Rocko told the person Codex rested "until 18:54" when it was 17:54 on their clock (Run 11B)."""
from __future__ import annotations

import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from agent_rocko import model_call_watch
from agent_rocko import model_route_cooling as cooling
from agent_rocko import person_clock

from .test_cli_usage_read import Log

PAGE_ZONE = "Asia/Kolkata"  # Far from any test machine's own zone, with a half hour.


@pytest.fixture
def clock(tmp_path, monkeypatch):
    monkeypatch.setattr(person_clock, "_zone", None)
    monkeypatch.setattr(person_clock, "_path", None)
    monkeypatch.setattr(person_clock, "_unsaved", False)
    for name in ("_rows", "_last_failure", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    monkeypatch.setattr(cooling, "_path", None, raising=False)
    person_clock.use_path(tmp_path / "harness" / "person-clock.json")
    (tmp_path / "harness").mkdir()
    log = Log(tmp_path / "logs")
    monkeypatch.setattr(model_call_watch, "_log", log)
    return log


def _on(zone, moment):
    return datetime.fromtimestamp(moment, ZoneInfo(zone)).strftime("%H:%M")


def _zone_rows(log):
    return [(row["outcome"], row["details"].get("time_zone")) for row in log.rows
            if row["event_type"] == "person_clock.zone"]


def _open_page(zone):
    """The page opens its session, as the browser sends it (the zone in its own header when it has one)."""
    from .test_first_party_ui import _browser_headers, _composition, _request
    adapter, _authority, _observed = _composition()
    headers = _browser_headers("session-open")
    if zone is not None:
        headers["X-Agent-Rocko-Time-Zone"] = zone
    return adapter.open_session(_request("GET", "/api/ui/session", headers=headers))


def test_a_zone_from_the_page_is_used_for_the_next_written_time(clock):
    moment = time.time() + 120
    assert _open_page(PAGE_ZONE).status == 200
    assert cooling.local_time(moment, now=moment) == _on(PAGE_ZONE, moment)
    assert _zone_rows(clock) == [("changed", PAGE_ZONE)]
    _open_page(PAGE_ZONE)
    assert _zone_rows(clock) == [("changed", PAGE_ZONE)], "the same zone again is not a change"


@pytest.mark.parametrize("bad", ["Not/AZone", "../../etc/passwd", "/etc/localtime", "x" * 65, "Asia/Kolkäta", "America"])
def test_a_bad_name_is_refused_and_the_old_one_kept(clock, bad):
    _open_page(PAGE_ZONE)
    response = _open_page(bad)
    assert response.status == 200, "the page opens whatever it sent"
    moment = time.time()
    assert cooling.local_time(moment, now=moment) == _on(PAGE_ZONE, moment)
    assert [outcome for outcome, _ in _zone_rows(clock)] == ["changed", "refused"]
    assert bad not in str(clock.rows), "a refused name is not written"


def test_after_a_restart_the_saved_zone_is_used_before_any_page_loads(clock, tmp_path, monkeypatch):
    _open_page(PAGE_ZONE)
    assert [row["details"]["saved"] for row in clock.rows if row["event_type"] == "person_clock.zone"] == [True]
    monkeypatch.setattr(person_clock, "_zone", None)  # A restart: nothing in memory.
    person_clock.use_path(tmp_path / "harness" / "person-clock.json")
    moment = time.time()
    assert cooling.local_time(moment, now=moment) == _on(PAGE_ZONE, moment)


def test_with_no_zone_known_the_system_s_own_zone_as_before(clock):
    _open_page(None)
    for moment in (time.time(), time.time() + 3 * 86400):
        before = time.strftime("%H:%M" if time.localtime(moment)[:3] == time.localtime()[:3] else "%a %H:%M",
                               time.localtime(moment))
        assert cooling.local_time(moment) == before
    assert _zone_rows(clock) == [], "no header: nothing to log"


def test_a_hold_note_is_written_on_the_person_s_clock(clock):
    _open_page(PAGE_ZONE)
    cooling.cool("provider.held", seconds=600)
    until = time.time() + cooling.left("provider.held")
    note = cooling.held_note("provider.held")
    assert note.endswith(_on(PAGE_ZONE, until)) or note.endswith(_on(PAGE_ZONE, until + 60)), note


def test_a_save_that_failed_is_tried_again_when_the_same_zone_comes_back(clock, tmp_path):
    # Fix Z3: before, a zone whose save failed lived in memory only and the same zone again never saved it, so a
    # restart started with no zone. The save really fails: the state folder isn't there yet.
    person_clock.use_path(tmp_path / "later" / "person-clock.json")
    _open_page(PAGE_ZONE)
    _open_page(PAGE_ZONE)  # Still failing: no row for the retry.
    (tmp_path / "later").mkdir()
    _open_page(PAGE_ZONE)
    _open_page(PAGE_ZONE)  # Saved: nothing more to do.
    assert json.loads((tmp_path / "later" / "person-clock.json").read_text(encoding="utf-8")) == {"time_zone": PAGE_ZONE}
    assert [(row["outcome"], row["details"].get("saved")) for row in clock.rows
            if row["event_type"] == "person_clock.zone"] == [("changed", False), ("saved", None)]
