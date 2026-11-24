"""Source275: a checkpoint commit says where its time goes: the routing lock wait, the artifact write, the stream
lease, the append and the verified-prefix save, on the existing committed event. Nothing else changes."""
import time

from .test_routing_rebind_off_chat_path import _stale_master

PARTS = {"lock_wait_ms", "publish_ms", "lease_ms", "append_ms", "save_ms"}


def _checkpoint(fabric, number):
    return fabric.create_context_checkpoint(
        capsule_id="rocko", checkpoint_id=f"c-{number}", trigger="manual", summary="New chat.",
        max_projected_bytes=128 * 1024, observed_at_ns=time.time_ns(), command_id=f"checkpoint-{number}",
        retain_recent=False)


def test_the_committed_event_splits_commit_ms_into_its_parts(tmp_path):
    fabric, _runtime, _session = _stale_master(tmp_path, finished=0)
    emitted, emit = [], fabric._emit

    def recording(**kwargs):
        emitted.append(kwargs)
        return emit(**kwargs)
    fabric._emit = recording
    slow, publish = [], fabric.context_checkpoints.publish

    def slow_publish(checkpoint):
        slow.append(True)
        time.sleep(0.05)  # The artifact write is the part that took the time.
        return publish(checkpoint)
    fabric.context_checkpoints.publish = slow_publish
    assert _checkpoint(fabric, 1)["replayed"] is False and slow == [True]
    details = next(row["details"] for row in emitted
                   if row["event_type"] == "orchestrator.context.checkpoint.committed")
    parts = details["commit_parts"]
    assert set(parts) == PARTS and all(type(value) is int and value >= 0 for value in parts.values())
    assert parts["publish_ms"] >= 50 and sum(parts.values()) <= details["commit_ms"]


def test_a_caller_without_timings_is_unchanged(tmp_path):
    fabric, _runtime, session = _stale_master(tmp_path, finished=0)
    commit, seen = fabric.context_checkpoints.commit, []

    def committing(*args, **kwargs):
        seen.append(sorted(kwargs))
        kwargs.pop("timings")
        return commit(*args, **kwargs)  # The store's own default: no dict, nothing filled, same result.
    fabric.context_checkpoints.commit = committing
    assert _checkpoint(fabric, 2)["replayed"] is False
    assert seen and "timings" in seen[0]
