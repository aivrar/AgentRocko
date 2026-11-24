"""Limits B1: harness settings keep saving past revision 1024; the bound is the store's own (SQLite INTEGER)."""
import pytest

from agent_rocko.harness_settings import MAX_REVISIONS, HarnessSettingsStore, defaults
from agent_rocko.job_document_store import JobDocumentConflict


def test_bound_is_the_store_integer_range():
    assert MAX_REVISIONS == 2**63 - 1


def test_a_revision_past_the_old_ceiling_reaches_the_store(tmp_path):
    store = HarnessSettingsStore(tmp_path)
    store.save(defaults(), expected_revision=0, command_id="first", actor_id="operator")
    # Before: "Expected revision must be an integer between 0 and 1023" (ValueError) before the store was asked.
    # Now the store answers: revision 1 is current, so 1024 is stale.
    with pytest.raises(JobDocumentConflict):
        store.save(defaults(), expected_revision=1024, command_id="late", actor_id="operator")


def test_out_of_range_revisions_are_refused(tmp_path):
    store = HarnessSettingsStore(tmp_path)
    for value in (-1, MAX_REVISIONS, True, "3"):
        with pytest.raises(ValueError):
            store.save(defaults(), expected_revision=value, command_id="bad", actor_id="operator")


def test_saves_continue_across_the_old_ceiling(tmp_path):
    store = HarnessSettingsStore(tmp_path)
    store.save(defaults(), expected_revision=0, command_id="c0", actor_id="operator")
    revision = 1
    # Walk the real store up to and past 1024; each save is one ordinary revision.
    while revision < 1026:
        saved = store.save({**defaults(), "background_slots": 1 + revision % 2}, expected_revision=revision,
                           command_id=f"c{revision}", actor_id="operator")
        revision = saved["revision"]
    assert HarnessSettingsStore(tmp_path).snapshot()["revision"] == 1026
