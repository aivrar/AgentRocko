from pathlib import Path
import subprocess

import pytest

from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko import speech_cache
from .test_tts_application_services import _registry, _context


def runtime(tmp_path, monkeypatch):
    value = AgentRockoRuntimeSupervisor(source_root=tmp_path / "source", cache_root=tmp_path / "cache",
        state_root=tmp_path / "state", run_root=tmp_path / "run", log_root=tmp_path / "logs")
    monkeypatch.setattr(value, "_owned_process_ids", lambda **_: ())
    root = value.cache_root / "tts"
    for name in (*speech_cache.DIRECTORIES, "home", "xdg-state", "xdg-config", "models", "jobs"):
        (root / name).mkdir(parents=True)
        (root / name / "keep-or-clean").write_bytes(b"abc")
    return value, root


def test_public_review_and_guarded_cleanup_preserve_data_and_replay(tmp_path, monkeypatch):
    owner, root = runtime(tmp_path, monkeypatch)
    registry, _, _ = _registry(tmp_path, owner)
    context = _context()
    preview = registry.invoke("tts.manage", context, {"action": "cache_preview"})
    assert preview.ok, preview.error_message
    plan = preview.result["upstream"]
    assert plan["files"] == 6 and plan["reclaimable_bytes"] == 18
    assert len(plan["review_id"]) == 64 and not plan["mutates"]
    payload = {"action": "cache_clear", "review_id": plan["review_id"],
        "confirmation": "clear-speech-cache:" + plan["review_id"],
        "operation_id": "cache-clean-one", "idempotency_key": "cache-clean-one"}
    result = registry.invoke("tts.manage", context, payload)
    assert result.ok, result.error_message
    assert result.result["upstream"]["deleted_files"] == 6
    assert result.result["upstream"]["freed_bytes"] == 18
    assert result.result["upstream"]["complete"]
    assert registry.invoke("tts.manage", context, payload).result["upstream"] == result.result["upstream"]
    for name in ("home", "xdg-state", "xdg-config", "models", "jobs"):
        assert (root / name / "keep-or-clean").read_bytes() == b"abc"


def test_active_or_changed_cache_cannot_apply_review(tmp_path, monkeypatch):
    owner, root = runtime(tmp_path, monkeypatch)
    plan = owner.speech_cache_maintenance()
    child = subprocess.Popen(["sleep", "30"])  # A real running child stands for the Speech gateway.
    try:
        owner._process = child
        with pytest.raises(ValueError, match="Stop the Speech"):
            owner.speech_cache_maintenance(review_id=plan["review_id"])
    finally:
        owner._process = None
        child.kill()
        child.wait(timeout=10)
    monkeypatch.setattr(owner, "_owned_process_ids", lambda **_: (124,))
    with pytest.raises(ValueError, match="Stop the Speech"):
        owner.speech_cache_maintenance()
    monkeypatch.setattr(owner, "_owned_process_ids", lambda **_: ())
    (root / "tmp" / "new-file").write_text("changed")
    with pytest.raises(ValueError, match="changed"):
        owner.speech_cache_maintenance(review_id=plan["review_id"])
    assert (root / "tmp" / "keep-or-clean").exists()


def test_incomplete_or_linked_scan_fails_without_deleting(tmp_path, monkeypatch):
    owner, root = runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(speech_cache, "MAX_ENTRIES", 2)
    with pytest.raises(ValueError, match="incomplete"):
        owner.speech_cache_maintenance()
    monkeypatch.setattr(speech_cache, "MAX_ENTRIES", 20000)
    outside = tmp_path / "outside"
    outside.write_text("protected")
    try:
        (root / "tmp" / "link").symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation unavailable")
    with pytest.raises(ValueError, match="link"):
        owner.speech_cache_maintenance()
    assert outside.read_text() == "protected"


def test_failed_delete_reports_partial_cleanup(tmp_path, monkeypatch):
    owner, root = runtime(tmp_path, monkeypatch)
    plan = owner.speech_cache_maintenance()
    original = Path.unlink
    def unlink(path, *args, **kwargs):
        if path.parent.name == "tmp":
            raise PermissionError("busy")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", unlink)
    result = owner.speech_cache_maintenance(review_id=plan["review_id"])
    assert result == {"schema_version": 1, "deleted_files": 5, "freed_bytes": 15,
                      "failed_files": 1, "complete": False, "preserved_site_data": True}
    assert (root / "tmp" / "keep-or-clean").exists()


def _socket_and_pipe(folder):
    """Source352: a real unix socket (bound, then closed: the file stays, as a killed vLLM-omni worker leaves it in
    tts/tmp) and a real FIFO. The bind uses a relative name, since a socket path is limited to 108 bytes."""
    import os
    import socket
    import stat
    folder.mkdir(parents=True, exist_ok=True)
    here = os.getcwd()
    os.chdir(folder)
    try:
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind("36e49c04-stale.sock")
        listener.close()
    finally:
        os.chdir(here)
    os.mkfifo(folder / "pipe.fifo")
    made = (folder / "36e49c04-stale.sock", folder / "pipe.fifo")
    assert stat.S_ISSOCK(made[0].lstat().st_mode) and stat.S_ISFIFO(made[1].lstat().st_mode)
    return made


def test_stale_sockets_and_pipes_are_reviewed_and_removed_like_files(tmp_path, monkeypatch):
    """Source352: a socket or a named pipe holds no data and the cleanup runs only under quiescence, so they are
    listed in the review as files of 0 bytes and removed by the reviewed effect; everything else is as before."""
    owner, root = runtime(tmp_path, monkeypatch)
    made = (*_socket_and_pipe(root / "tmp"), *_socket_and_pipe(root / "tmp" / "vllm-run"))
    plan = owner.speech_cache_maintenance()
    assert plan["files"] == 6 + 4 and plan["reclaimable_bytes"] == 18
    tmp_row = next(row for row in plan["categories"] if row["category"] == "tmp")
    assert tmp_row == {"category": "tmp", "files": 5, "bytes": 3}
    result = owner.speech_cache_maintenance(review_id=plan["review_id"])
    assert result["complete"] and result["deleted_files"] == 10 and result["freed_bytes"] == 18
    assert not any(path.exists() or path.is_symlink() for path in made)
    assert not (root / "tmp" / "vllm-run").exists()
    for name in ("home", "xdg-state", "xdg-config", "models", "jobs"):
        assert (root / name / "keep-or-clean").read_bytes() == b"abc"


def test_a_socket_swapped_after_the_review_is_not_removed(tmp_path, monkeypatch):
    """Source352: sockets are identity-checked like files; a changed one fails the review and nothing is removed."""
    owner, root = runtime(tmp_path, monkeypatch)
    sock, _pipe = _socket_and_pipe(root / "tmp")
    plan = owner.speech_cache_maintenance()
    sock.unlink()
    _socket_and_pipe(root / "tmp-again")
    (root / "tmp-again" / "36e49c04-stale.sock").rename(sock)
    with pytest.raises(ValueError, match="changed"):
        owner.speech_cache_maintenance(review_id=plan["review_id"])
    assert sock.exists() and (root / "tmp" / "keep-or-clean").exists()


def test_a_device_in_the_speech_cache_still_refuses(tmp_path, monkeypatch):
    """Source352: only sockets and pipes are added; a character device still refuses the review, nothing deleted.
    Made with mknod, which needs root (the mirror runs as root)."""
    import os
    import stat
    if os.geteuid() != 0:
        pytest.skip("a device node needs root; shown by reading _info only")
    owner, root = runtime(tmp_path, monkeypatch)
    device = root / "tmp" / "null-like"
    os.mknod(device, stat.S_IFCHR | 0o600, os.makedev(1, 3))
    try:
        with pytest.raises(ValueError, match="special file"):
            owner.speech_cache_maintenance()
        assert (root / "tmp" / "keep-or-clean").read_bytes() == b"abc"
    finally:
        device.unlink()
