"""Portable CLI status writes keep atomic replacement and POSIX durability."""

import json
import os
import stat
from types import SimpleNamespace

import pytest

from agent_rocko import native_cli_runtime as runtime


def test_document_write_and_replace_leave_only_the_complete_document(tmp_path, monkeypatch):
    destination = tmp_path / "cli.codex" / "status.json"
    first = {"phase": "checking", "detail": "Checking this startup."}
    second = {"phase": "failed", "detail": "No resource broker is configured."}
    original_replace = os.replace
    original_fsync = os.fsync
    replacements = []
    synced_files = []

    def observe_fsync(descriptor):
        original_fsync(descriptor)
        if stat.S_ISREG(os.fstat(descriptor).st_mode):
            synced_files.append(descriptor)

    def observe_replace(source, target):
        assert target == destination
        assert len(synced_files) == len(replacements) + 1
        assert json.loads(runtime.Path(source).read_text()) == (second if replacements else first)
        if replacements:
            assert json.loads(destination.read_text()) == first
        original_replace(source, target)
        replacements.append(str(source))

    monkeypatch.setattr(runtime.os, "replace", observe_replace)
    monkeypatch.setattr(runtime.os, "fsync", observe_fsync)
    runtime.write_document(destination, first)
    runtime.write_document(destination, second)

    assert json.loads(destination.read_text()) == second
    assert len(replacements) == 2
    assert list(destination.parent.iterdir()) == [destination]


@pytest.mark.parametrize("failed", [False, True])
def test_posix_directory_sync_preserves_fsync_and_closes_on_failure(tmp_path, monkeypatch, failed):
    observed = []

    def open_directory(path, flags):
        observed.append(("open", path, flags))
        return 17

    def fsync(descriptor):
        observed.append(("fsync", descriptor))
        if failed:
            raise OSError("directory sync failed")

    monkeypatch.setattr(runtime, "os", SimpleNamespace(
        name="posix", O_RDONLY=os.O_RDONLY, open=open_directory, fsync=fsync,
        close=lambda descriptor: observed.append(("close", descriptor)),
    ))
    if failed:
        with pytest.raises(OSError, match="directory sync failed"):
            runtime.sync_directory(tmp_path)
    else:
        runtime.sync_directory(tmp_path)
    assert observed == [("open", tmp_path, os.O_RDONLY), ("fsync", 17), ("close", 17)]
