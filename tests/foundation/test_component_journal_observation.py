"""Status listing does not create missing/replaced journal directories."""
from pathlib import Path

import pytest

from agent_rocko.component_transaction import ComponentTransactionError, ComponentTransactionJournalStore


def test_listing_existing_or_missing_root_never_creates_it(tmp_path, monkeypatch):
    store = ComponentTransactionJournalStore(tmp_path)
    store.root.mkdir(parents=True)
    def refused(*args, **kwargs):
        raise AssertionError("read must never create storage")
    monkeypatch.setattr(Path, "mkdir", refused)
    assert store.list() == []
    store.root.rmdir()
    assert store.list() == []
    assert not store.root.exists()


def test_listing_refuses_a_file_in_place_of_the_directory(tmp_path):
    store = ComponentTransactionJournalStore(tmp_path)
    store.root.parent.mkdir(parents=True)
    store.root.write_bytes(b"not a journal directory")
    with pytest.raises(ComponentTransactionError, match="real directory"):
        store.list()
