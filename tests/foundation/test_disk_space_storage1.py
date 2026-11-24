"""storage1: a large download is refused before it starts when the disk it lands on lacks the room."""
import json
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import disk_space, model_hub_download_worker as worker
from agent_rocko.component_pack_acquisition import ComponentPackAcquisitionError, ComponentPackNotEnoughSpace
from agent_rocko.disk_space import (DOWNLOAD_SAFETY_MARGIN_BYTES, UNKNOWN_SIZE_MINIMUM_BYTES, NotEnoughDiskSpace,
                                    require_free)
from agent_rocko.native_artifact_acquisition import NativeArtifactAcquisitionError, NativeArtifactNotEnoughSpace

GiB = 1024**3
Usage = namedtuple("Usage", "total used free")


def _free(monkeypatch, free):
    seen = []
    monkeypatch.setattr(disk_space.shutil, "disk_usage", lambda path: seen.append(path) or Usage(0, 0, free))
    return seen


def test_enough_room_passes_and_the_nearest_existing_folder_is_measured(tmp_path, monkeypatch):
    seen = _free(monkeypatch, 10 * GiB)
    assert require_free(tmp_path / "not/yet/made/file.bin", 7 * GiB) == 10 * GiB
    assert seen == [tmp_path]


def test_too_little_room_refuses_in_plain_words(tmp_path, monkeypatch):
    _free(monkeypatch, 5 * GiB)
    with pytest.raises(NotEnoughDiskSpace) as caught:
        require_free(tmp_path, 4 * GiB, what="This model download")
    message = str(caught.value)
    assert message.startswith("This model download needs 4.0 GiB, plus 2.0 GiB kept free")
    assert "has only 5.0 GiB free" in message and str(tmp_path) in message
    assert caught.value.public_message == message
    assert (caught.value.needed_bytes, caught.value.free_bytes) == (4 * GiB, 5 * GiB)


def test_an_unknown_size_assumes_the_stated_minimum(tmp_path, monkeypatch):
    _free(monkeypatch, UNKNOWN_SIZE_MINIMUM_BYTES + DOWNLOAD_SAFETY_MARGIN_BYTES - 1)
    with pytest.raises(NotEnoughDiskSpace, match="has no known size, so at least 1.0 GiB is assumed"):
        require_free(tmp_path, None)


def test_an_unreadable_file_system_is_not_a_refusal(tmp_path, monkeypatch):
    def broken(path):
        raise OSError("gone")
    monkeypatch.setattr(disk_space.shutil, "disk_usage", broken)
    assert require_free(tmp_path, 100 * GiB) == -1


def test_callers_errors_keep_their_own_handling():
    assert issubclass(ComponentPackNotEnoughSpace, ComponentPackAcquisitionError)
    assert issubclass(NativeArtifactNotEnoughSpace, NativeArtifactAcquisitionError)
    assert issubclass(ComponentPackNotEnoughSpace, NotEnoughDiskSpace)


def test_the_model_download_is_refused_before_any_byte_is_fetched(tmp_path, monkeypatch, capsys):
    _free(monkeypatch, 3 * GiB)
    monkeypatch.setattr(worker, "_open", lambda *a, **k: pytest.fail("the network was used"))
    destination = tmp_path / "models/file.safetensors"
    with pytest.raises(NotEnoughDiskSpace):
        worker.download("https://huggingface.co/x", destination, maximum_bytes=8 * GiB, expected_size=2 * GiB,
                        expected_sha256="0" * 64)
    assert not destination.parent.exists()
    code = worker.main(["w", "file", "https://huggingface.co/x", str(destination), str(8 * GiB), str(2 * GiB), "0" * 64])
    event = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code == 1 and event["error_type"] == "NotEnoughDiskSpace"
    assert event["message"].startswith("This model download needs 2.0 GiB")


def test_a_resumed_model_download_only_needs_what_is_left(tmp_path, monkeypatch):
    seen = _free(monkeypatch, 3 * GiB)
    destination = tmp_path / "file.bin"
    (tmp_path / "file.bin.part").write_bytes(b"x" * 1024)
    monkeypatch.setattr("agent_rocko.model_hub_xet.try_xet_download", lambda *a, **k: pytest.fail("past the check"))
    with pytest.raises(NotEnoughDiskSpace, match=r"needs 2\.0 GiB"):
        worker.download("https://huggingface.co/x", destination, maximum_bytes=8 * GiB,
                        expected_size=2 * GiB + 1024, expected_sha256="0" * 64)
    assert seen == [tmp_path]


@pytest.mark.parametrize("info,expected", [
    (SimpleNamespace(st_size=3 * GiB, st_blocks=2), 1024),  # sparse: the logical size is far above what is on disk
    (SimpleNamespace(st_size=1000, st_blocks=8), 1000),  # preallocated beyond the size: never more than the size
    (SimpleNamespace(st_size=5000), 5000),  # no st_blocks (Windows): the size
], ids=["sparse", "preallocated", "no-blocks"])
def test_a_partial_file_counts_for_the_bytes_on_disk_not_its_logical_size(info, expected):
    assert worker._bytes_on_disk(info) == expected


def test_a_sparse_partial_model_file_does_not_hide_what_the_download_still_needs(tmp_path, monkeypatch):
    seen = _free(monkeypatch, 3 * GiB)
    destination, part = tmp_path / "file.bin", tmp_path / "file.bin.part"
    part.write_bytes(b"x" * 1024)
    real_stat = Path.stat

    def stat(self, *args, **kwargs):  # the part claims 3 GiB logically while holding 1 KiB of blocks
        if self == part:
            return SimpleNamespace(st_size=3 * GiB, st_blocks=2, st_mode=real_stat(self).st_mode)
        return real_stat(self, *args, **kwargs)
    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr("agent_rocko.model_hub_xet.try_xet_download", lambda *a, **k: pytest.fail("past the check"))
    # By logical size 1 GiB is left and 3 GiB free would pass (1 + 2 margin); by blocks nearly 4 GiB is left.
    with pytest.raises(NotEnoughDiskSpace, match=r"needs 4\.0 GiB"):
        worker.download("https://huggingface.co/x", destination, maximum_bytes=8 * GiB, expected_size=4 * GiB,
                        expected_sha256="0" * 64)
    assert seen == [tmp_path]
