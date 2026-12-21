"""GC (baby step 7): the person's switch for the Windows guardian's options. AR only leaves a request in the folder it
shares with the guardian and shows what the guardian confirmed; only the local Connections screen may ask. The
guardian here is a stand-in folder: nothing in Windows is touched."""
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import guardian_options
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration_service import (
    EFFECT_ACTIONS, READ_ACTIONS, handle_endpoint_configuration,
)


def _context(principal_id="first-party-ui:local", *, remote=False, transport="http"):
    return SimpleNamespace(principal=SimpleNamespace(authenticated=True, remote=remote, transport=transport,
                                                     principal_id=principal_id))


@pytest.fixture
def shared(tmp_path, monkeypatch):
    folder = tmp_path / "application-source"
    folder.mkdir()
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", str(folder))
    return folder


def test_with_no_guardian_answer_both_options_read_off(shared):
    value = guardian_options.status()
    assert value == {"schema_version": 1, "available": True, "pending": None,
                     "approve_once": {"chosen": "off", "confirmed": "off", "on": False},
                     "start_with_windows": {"chosen": "off", "confirmed": "off", "on": False}, "last": None,
                     "written_at_ns": None}
    assert list(shared.iterdir()) == []


def test_the_screen_shows_only_what_the_guardian_confirmed(shared):
    (shared / "options.status").write_text(json.dumps({
        "schema_version": 1, "approve_once": {"chosen": "on", "confirmed": "missing"},
        "start_with_windows": {"chosen": "on", "confirmed": "ready"},
        "last": {"option": "start-with-windows", "outcome": "on"}, "written_at_ns": "1"}), encoding="utf-8")
    value = guardian_options.status()
    assert value["approve_once"] == {"chosen": "on", "confirmed": "missing", "on": False}
    assert value["start_with_windows"] == {"chosen": "on", "confirmed": "ready", "on": True}
    assert value["last"] == {"option": "start-with-windows", "outcome": "on"}
    assert value["written_at_ns"] == "1"
    for damaged in ("{", json.dumps({"schema_version": 2}), json.dumps({"schema_version": 1, "approve_once":
                    {"chosen": "on", "confirmed": "whatever"}, "last": {"option": "rm", "outcome": "on"}})):
        (shared / "options.status").write_text(damaged, encoding="utf-8")
        value = guardian_options.status()
        assert not value["approve_once"]["on"] and value["approve_once"]["confirmed"] == "off" and value["last"] is None
        assert value["written_at_ns"] is None
    for odd in ("12a", "", 12, "1" * 25, "١"):
        (shared / "options.status").write_text(json.dumps({"schema_version": 1, "written_at_ns": odd}), encoding="utf-8")
        assert guardian_options.status()["written_at_ns"] is None, odd


def test_a_temporary_name_collision_leaves_the_existing_file_intact(shared, monkeypatch):
    original = shared / ".options.request.taken.tmp"
    original.write_bytes(b"original contents")
    names = iter(("taken", "unique"))
    monkeypatch.setattr(guardian_options, "uuid4", lambda: SimpleNamespace(hex=next(names)))

    value = guardian_options.request("approve-once", "on")

    assert value["pending"] == "approve-once on"
    assert (shared / "options.request").read_bytes() == b"approve-once on\n"
    assert original.read_bytes() == b"original contents"
    assert not (shared / ".options.request.unique.tmp").exists()


def test_the_local_screen_leaves_one_plain_request_and_a_later_wish_replaces_an_untaken_one(shared):
    result = handle_endpoint_configuration(None, _context(), {"action": "endpoints.guardian_option",
                                                              "option": "approve-once", "value": "on"})
    assert (shared / "options.request").read_bytes() == b"approve-once on\n"
    assert result["pending"] == "approve-once on" and not result["approve_once"]["on"]
    handle_endpoint_configuration(None, _context(), {"action": "endpoints.guardian_option",
                                                     "option": "start-with-windows", "value": "off"})
    assert (shared / "options.request").read_bytes() == b"start-with-windows off\n"
    assert sorted(path.name for path in shared.iterdir()) == ["options.request"]
    read = handle_endpoint_configuration(None, _context("agent:any"), {"action": "endpoints.guardian_options"})
    assert read["pending"] == "start-with-windows off"


@pytest.mark.parametrize("context", [_context("agent:rocko"), _context(remote=True), _context(transport="mcp"),
                                     _context("first-party-ui:local", transport="internal")])
def test_a_models_or_remote_request_can_never_change_an_option(shared, context):
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(None, context, {"action": "endpoints.guardian_option",
                                                      "option": "start-with-windows", "value": "on"})
    assert refused.value.status == 403 and "local Connections screen" in str(refused.value)
    assert list(shared.iterdir()) == []


@pytest.mark.parametrize("payload", [
    {"action": "endpoints.guardian_option", "option": "everything", "value": "on"},
    {"action": "endpoints.guardian_option", "option": "approve-once", "value": "yes"},
    {"action": "endpoints.guardian_option", "option": "approve-once", "value": "on", "extra": 1},
    {"action": "endpoints.guardian_options", "option": "approve-once"}])
def test_anything_but_an_option_and_on_or_off_is_refused_and_writes_nothing(shared, payload):
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(None, _context(), payload)
    assert refused.value.status == 400
    assert list(shared.iterdir()) == []


def test_without_the_guardians_folder_the_screen_says_so_and_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_ROCKO_SOURCE_UPDATE_ROOT", str(tmp_path / "absent"))
    value = handle_endpoint_configuration(None, _context(), {"action": "endpoints.guardian_options"})
    assert value["available"] is False and "not available" in value["reason"]
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(None, _context(), {"action": "endpoints.guardian_option",
                                                         "option": "approve-once", "value": "on"})
    assert refused.value.status == 400 and not (tmp_path / "absent").exists()


def test_the_two_actions_are_listed_read_and_effect():
    assert "endpoints.guardian_options" in READ_ACTIONS and "endpoints.guardian_options" not in EFFECT_ACTIONS
    assert "endpoints.guardian_option" in EFFECT_ACTIONS and "endpoints.guardian_option" not in READ_ACTIONS


UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"
SCRIPT = """
  import assert from 'node:assert/strict';
  const { guardianAnswered, confirmedAsOf } = await import(process.argv[1]);
  const read = (written, option = 'approve-once', pending = null) =>
    ({ available: true, pending, written_at_ns: written, last: { option, outcome: 'on' } });
  // The guardian takes the request file before the person answers: the earlier answer for this option is not new.
  assert.equal(guardianAnswered('100', read('100'), 'approve-once'), false);
  assert.equal(guardianAnswered('100', read('200'), 'approve-once'), true);
  assert.equal(guardianAnswered(null, read('200'), 'approve-once'), true);
  assert.equal(guardianAnswered('100', read('200', 'start-with-windows'), 'approve-once'), false);
  assert.equal(guardianAnswered('100', read('200', 'approve-once', 'approve-once on'), 'approve-once'), false);
  assert.equal(guardianAnswered('100', read(null), 'approve-once'), false);
  assert.equal(guardianAnswered('100', { available: false }, 'approve-once'), false);
  assert.equal(confirmedAsOf('1794766553757544800'), ' (as of 18:15)');
  for (const odd of [null, undefined, '', '12a', 1794766553757544800, '1'.repeat(25)]) assert.equal(confirmedAsOf(odd), '');
"""


def test_the_panel_counts_only_a_new_answer_and_shows_the_confirmed_state_with_its_time():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped screen")
    result = subprocess.run([node, "--input-type=module", "--eval", SCRIPT, (UI / "endpoint-settings.js").as_uri()],
                            text=True, capture_output=True, timeout=30, env={**os.environ, "TZ": "UTC"})
    assert result.returncode == 0, result.stderr
    page = (UI / "endpoint-settings.js").read_text(encoding="utf-8")
    assert "const baseline = await readStartOptions();" in page
    assert "const before = baseline.written_at_ns ?? null;" in page
    assert "if (guardianAnswered(before, read, option)) {" in page
    assert "confirmedAsOf(value.written_at_ns)" in page
