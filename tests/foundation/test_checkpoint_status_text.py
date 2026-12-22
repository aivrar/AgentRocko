import pytest

from agent_rocko.checkpoint_status_text import render_status_text


def test_render_status_text_is_deterministic_and_includes_present_facts():
    status = {
        "session": "session-1",
        "operation_status": "completed",
        "operation_type": "single-assignment",
        "work_path": "/tmp/checkpoint.json",
        "assignment": {"target": "alpha", "kind": "inspect"},
        "resumable": False,
        "progress": 100,
        "inspected_paths": ["src/a.py", "tests/a.py"],
        "receipt_ids": ["receipt-1"],
    }
    assert render_status_text(status) == "\n".join(
        [
            "Operation status: completed",
            "Progress: 100%",
            "Resumable: False",
            "Session: session-1",
            "Operation type: single-assignment",
            "Work path: /tmp/checkpoint.json",
            'Assignment: {"kind": "inspect", "target": "alpha"}',
            "Inspection paths:",
            "- src/a.py",
            "- tests/a.py",
            "Completion receipt IDs:",
            "- receipt-1",
        ]
    )


def test_render_status_text_omits_absent_optional_facts():
    output = render_status_text({"operation_status": "interrupted", "assignment": {}})
    assert output == "Operation status: interrupted\nAssignment: {}"
    assert "Progress" not in output
    assert "Receipt" not in output




def test_render_status_text_empty_status_is_empty():
    assert render_status_text({}) == ""


def test_render_status_text_partial_status_has_stable_order():
    assert render_status_text(
        {
            "operation_status": "running",
            "progress": 0,
            "resumable": True,
            "assignment": {"z": 1, "a": 2},
        }
    ) == "\n".join(
        [
            "Operation status: running",
            "Progress: 0%",
            "Resumable: True",
            'Assignment: {"a": 2, "z": 1}',
        ]
    )


def test_render_status_text_boundary_progress_is_rendered_deterministically():
    status = {"operation_status": "completed", "progress": 1.0, "resumable": False}
    assert render_status_text(status) == "\n".join(
        ["Operation status: completed", "Progress: 1.0%", "Resumable: False"]
    )
    assert render_status_text(dict(reversed(status.items()))) == render_status_text(status)


def test_render_status_text_rejects_non_sequence_lists_and_legacy_adapter_validates(tmp_path):
    import json
    from agent_rocko.checkpoint_status import CheckpointMalformedError, CheckpointStatusAdapter

    for field in ("inspected_paths", "receipt_ids"):
        for bad in ("a/b", {"k": 1}, 42, True):
            with pytest.raises(ValueError, match=field):
                render_status_text({"operation_status": "ok", field: bad})

    cp = tmp_path / "legacy.json"
    cp.write_text(json.dumps({
        "session_id": "s1",
        "operation_type": "op",
        "work_path": "/tmp/w",
        "assignment": {},
        "receipt_ids": [],
        "inspected_paths": "not/a/list",
    }), encoding="utf-8")
    with pytest.raises(CheckpointMalformedError, match="inspected_paths"):
        CheckpointStatusAdapter(cp).load()
