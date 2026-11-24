"""storage1: the System page's storage preview finishes on a real installation and says what each place is.

Every folder the code writes is registered with plain words; an unknown place is listed as not recognised with its
size (metadata only, never opened) and makes the count partial instead of stopping the run; leftovers of old test
runs and loose files at the top are listed."""
from agent_rocko import harness_retention_preview as preview
from agent_rocko.harness_retention_preview import ABOUT, FOLDERS, LOOSE, NOT_RECOGNISED, retention_preview

from .test_retention_preview import B, _orphans, _state
from .test_retention_preview_volumes import _mountinfo, _untouched, _watch

# Top-level names found on the owner's installation on 2026-11-23.
INSTALLATION = ("application-updates artifacts awareness backups canvases cli-job-cache cli-jobs component-pack-views "
                "component-updates components connectors content controls creator credentials dev-tests ecosystem "
                "engines gateway harness hosted-media identity inference-fleet ingress jobs learning lifecycle "
                "lm-studio maintenance managed models observability output own-tools-source private-results product "
                "projects qa qualification recovery-inbox resources rootfs-component-reviews rootfs-lifecycle secrets "
                "self-build settings workflows workspaces").split()


def test_every_folder_found_on_the_installation_and_written_by_the_code_is_registered():
    assert not set(INSTALLATION) - set(FOLDERS)
    # Written by the code: cli_job_fabric.py _area, cli_job_copy_cache.CACHE_DIR, chat_native_turn.SOURCE_VIEW,
    # omni_runtime_supervisor output_root.
    assert {"cli-jobs", "cli-job-cache", "own-tools-source", "outputs"} <= set(FOLDERS)


def test_every_registered_folder_says_what_it_is_and_what_trims_it():
    assert set(ABOUT) == set(FOLDERS)
    assert all(isinstance(what, str) and what and isinstance(trims, str) and trims for what, trims in ABOUT.values())


def test_an_unknown_folder_is_listed_with_its_size_never_read_and_the_totals_are_still_given(tmp_path):
    artifacts = _state(tmp_path)
    (tmp_path / "mystery/deep").mkdir(parents=True)
    (tmp_path / "mystery/deep/names-b.sqlite3").write_bytes(B.encode() + b"x" * 5000)  # would name B if read
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "complete" and result["orphans"]["scope"] == "partial"
    assert B in _orphans(result)  # it was not read
    (row,) = result["not_recognised"]
    assert row["name"] == "mystery" and row["kind"] == "folder" and row["what"] == NOT_RECOGNISED
    assert row["size_complete"] is True and row["bytes"] >= 5000 + 64


def test_found_folders_are_listed_in_plain_words(tmp_path):
    artifacts = _state(tmp_path)
    (tmp_path / "cli-jobs/abc").mkdir(parents=True)
    result = retention_preview(tmp_path, artifacts)
    rows = {row["name"]: row for row in result["folders"]}
    assert set(rows) == {"backups", "cli-jobs", "credentials", "harness", "resources", "secrets"}
    assert rows["cli-jobs"] == dict(name="cli-jobs", read="not read", what=ABOUT["cli-jobs"][0],
                                    trims=ABOUT["cli-jobs"][1])
    assert rows["credentials"]["read"] == "never opened"
    assert [row["folder"] for row in result["not_read"]] == ["cli-jobs"]


def test_leftovers_and_loose_files_are_listed_and_do_not_make_the_count_partial(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    # What the owner's installation holds (tests/foundation/test_live_state_fence.py made them): files of 0 and 1 byte.
    (tmp_path / "fence-probe-0123abcd").write_text("")
    (tmp_path / "fence-probe-4567ef").write_text("")
    (tmp_path / "fence-probe-cdef01").write_text("x")
    (tmp_path / "fence-probe-89ab").mkdir()  # a folder is a leftover only with no database name in its listing
    (tmp_path / "fence-probe-89ab/not-a-database.txt").write_text("x" * 4096)
    (tmp_path / "fence-probe-89cd").mkdir()
    (tmp_path / "model-storage.json").write_text("{}")
    (tmp_path / "notes.txt").write_text("hello")
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "complete" and result["orphans"]["scope"] == "every folder"
    assert [row["name"] for row in result["leftovers"]] == ["fence-probe-0123abcd", "fence-probe-4567ef",
                                                            "fence-probe-89ab", "fence-probe-89cd", "fence-probe-cdef01"]
    assert [row["bytes"] is not None for row in result["leftovers"]] == [True] * 5
    assert not [path for path in opened if "fence-probe" in path]  # a leftover is never opened
    assert all("live-state fence test" in row["what"] for row in result["leftovers"])
    assert result["loose_files"] == [dict(name="model-storage.json", what=LOOSE["model-storage.json"], bytes=2),
                                     dict(name="notes.txt", what=NOT_RECOGNISED, bytes=5)]
    assert result["not_recognised"] == []


def test_a_large_unknown_folder_gives_a_lower_bound_and_only_a_few_are_sized(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    for name in ("one", "two"):
        for index in range(5):
            (tmp_path / name / str(index)).mkdir(parents=True)
    monkeypatch.setattr(preview, "SIZE_ENTRIES", 2)
    monkeypatch.setattr(preview, "SIZED", 1)
    result = retention_preview(tmp_path, artifacts)
    one, two = result["not_recognised"]
    assert one["name"] == "one" and one["size_complete"] is False and one["bytes"] is not None
    assert two["name"] == "two" and two["bytes"] is None and two["size_complete"] is False
    assert result["status"] == "complete"


def test_a_leftover_name_is_not_trusted_when_the_entry_can_name_evidence(tmp_path, monkeypatch):
    """The label 'safe to remove' is for a plain file or a folder with no database name inside. A folder with a database
    inside and a database file that only carry the name are treated as not recognised, and the count says it is
    partial."""
    artifacts = _state(tmp_path)
    (tmp_path / "fence-probe-aa/deep").mkdir(parents=True)
    (tmp_path / "fence-probe-aa/deep/names-b.sqlite3").write_bytes(B.encode())  # would name B if read
    (tmp_path / "fence-probe-bb.sqlite3").write_bytes(B.encode())
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "complete" and result["orphans"]["scope"] == "partial"
    assert B in _orphans(result)  # nothing inside was read
    assert result["leftovers"] == [] and not [path for path in opened if "fence-probe" in path]
    rows = {row["name"]: row for row in result["not_recognised"]}
    assert set(rows) == {"fence-probe-aa", "fence-probe-bb.sqlite3"}
    assert rows["fence-probe-aa"]["kind"] == "folder" and rows["fence-probe-aa"]["what"] == NOT_RECOGNISED
    assert rows["fence-probe-aa"]["size_complete"] is True and rows["fence-probe-aa"]["bytes"] >= 64
    assert rows["fence-probe-bb.sqlite3"]["kind"] == "database"


def test_a_leftover_folder_whose_listing_was_cut_short_is_not_trusted(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    for index in range(3):
        (tmp_path / f"fence-probe-dd/{index}").mkdir(parents=True)
    monkeypatch.setattr(preview, "SIZE_ENTRIES", 2)
    result = retention_preview(tmp_path, artifacts)
    assert result["leftovers"] == [] and result["orphans"]["scope"] == "partial"
    (row,) = result["not_recognised"]
    assert row["name"] == "fence-probe-dd" and row["size_complete"] is False


def test_a_mounted_leftover_folder_is_never_listed_or_sized(tmp_path, monkeypatch):
    """Another volume under a leftover name is reported as any unrecognised folder on another volume is: no size, and
    nothing inside it is listed or opened."""
    artifacts = _state(tmp_path)
    mounted = tmp_path / "fence-probe-ee"
    mounted.mkdir()
    (mounted / "names-b.sqlite3").write_bytes(B.encode())
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts, mountinfo=_mountinfo(tmp_path, str(mounted)))
    assert result["leftovers"] == [] and result["orphans"]["scope"] == "partial"
    assert result["not_recognised"] == [dict(name="fence-probe-ee", kind="folder", bytes=None, size_complete=False,
                                             what=f"{NOT_RECOGNISED}; {preview.OTHER_VOLUME}")]
    assert _untouched(opened, listed, mounted)


def test_a_mounted_leftover_file_is_not_labelled_a_leftover(tmp_path):
    """A file bound over from another place is not what the fence test made; it is listed as an unrecognised loose file."""
    artifacts = _state(tmp_path)
    (tmp_path / "fence-probe-ff").write_text("x")
    result = retention_preview(tmp_path, artifacts, mountinfo=_mountinfo(tmp_path, str(tmp_path / "fence-probe-ff")))
    assert result["leftovers"] == []
    assert dict(name="fence-probe-ff", what=NOT_RECOGNISED, bytes=1) in result["loose_files"]
