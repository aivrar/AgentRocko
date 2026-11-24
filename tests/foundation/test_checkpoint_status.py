"""Tests for the checkpoint status surface.

Covers interrupted, review-blocked, completed, missing, and malformed
checkpoints, and proves that read-only status inspection preserves the
checkpoint's bytes and filesystem metadata.
"""

import json

import pytest

from agent_rocko.legacy_api import ReviewVerdict
from agent_rocko.cli import main as cli_main
from agent_rocko.checkpoint_status import (
    CheckpointMalformedError,
    CheckpointMissingError,
    CheckpointStatusAdapter,
    CheckpointStatusError,
    create_status_adapter,
)
from agent_rocko.bounded_json import DEFAULT_DURABLE_JSON_MAX_BYTES
from agent_rocko.single_assignment_runner import run_operation

BASE_CHECKPOINT = {
    "session_id": "session-0001",
    "operation_type": "single-assignment",
    "work_path": "/tmp/work/assignment-0001",
    "assignment": {"id": "assignment-0001", "name": "alpha"},
    "receipt_ids": ["receipt-1", "receipt-2"],
}


def _write_checkpoint(path, **overrides):
    """Write a valid checkpoint file (with overrides applied) and return its data."""
    data = dict(BASE_CHECKPOINT)
    data.update(overrides)
    path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    return data


def _expect(overrides):
    """Return the exact stable status dict to_json_serializable() must produce."""
    expected = {
        "session": BASE_CHECKPOINT["session_id"],
        "operation_status": overrides.get("status"),
        "operation_type": BASE_CHECKPOINT["operation_type"],
        "work_path": overrides.get("work_path", BASE_CHECKPOINT["work_path"]),
        "assignment": overrides.get("assignment", BASE_CHECKPOINT["assignment"]),
        "receipt_ids": overrides.get("receipt_ids", BASE_CHECKPOINT["receipt_ids"]),
        "resumable": bool(overrides.get("resumable", False)),
    }
    if overrides.get("progress") is not None:
        expected["progress"] = overrides["progress"]
    if overrides.get("inspected_paths"):
        expected["inspected_paths"] = overrides["inspected_paths"]
    return expected


class TestStableStatusJson:
    """Interrupted, review-blocked, and completed checkpoints yield stable status JSON."""

    def test_interrupted_checkpoint(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        data = _write_checkpoint(
            path,
            status="interrupted",
            progress=0.5,
            resumable=True,
            inspected_paths=["input/data.json"],
        )
        adapter = create_status_adapter(path)

        assert adapter.status == "interrupted"
        assert adapter.progress == 0.5
        assert adapter.resumable is True
        assert adapter.to_json_serializable() == _expect(data)
        assert adapter.to_json_serializable() == adapter.to_json_serializable()

    def test_review_blocked_checkpoint(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        data = _write_checkpoint(
            path,
            status="review_blocked",
            progress=0.8,
            resumable=True,
            inspected_paths=["src/main.py", "src/util.py"],
        )
        adapter = create_status_adapter(path)

        assert adapter.status == "review_blocked"
        assert adapter.to_json_serializable() == _expect(data)

    def test_completed_checkpoint(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        data = _write_checkpoint(path, status="completed", progress=1.0, resumable=False)
        adapter = create_status_adapter(path)

        assert adapter.status == "completed"
        assert adapter.progress == 1.0
        assert adapter.resumable is False
        assert adapter.to_json_serializable() == _expect(data)

    @pytest.mark.parametrize(
        "serialized_path",
        [
            "/opt/agent-rocko/work/assignment-0001",
            "E:/AgentRocko/work/assignment-0001",
            r"E:\\AgentRocko\\work\\assignment-0001",
        ],
    )
    def test_foreign_platform_work_path_is_preserved_verbatim(
        self, tmp_path, serialized_path
    ):
        path = tmp_path / "checkpoint.json"
        _write_checkpoint(path, work_path=serialized_path)

        payload = create_status_adapter(path).to_json_serializable()

        assert payload["work_path"] == serialized_path

    @pytest.mark.parametrize(
        "status,progress,resumable",
        [
            ("interrupted", 0.5, True),
            ("review_blocked", 0.8, True),
            ("completed", 1.0, False),
        ],
    )
    def test_status_json_is_stable_and_serializable(self, tmp_path, status, progress, resumable):
        path = tmp_path / "checkpoint.json"
        _write_checkpoint(path, status=status, progress=progress, resumable=resumable)
        adapter = create_status_adapter(path)

        payload = adapter.to_json_serializable()
        first = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        second = json.dumps(adapter.to_json_serializable(), sort_keys=True, separators=(",", ":"))
        # Rebuilding from the serialized string round-trips to the same payload.
        assert json.loads(first) == payload
        assert first == second


class TestFailureBehavior:
    """Missing and malformed checkpoints raise the expected errors."""

    def test_missing_checkpoint(self, tmp_path):
        path = tmp_path / "does-not-exist.json"
        adapter = create_status_adapter(path)

        with pytest.raises(CheckpointMissingError):
            adapter.load()
        with pytest.raises(CheckpointMissingError):
            adapter.to_json_serializable()
        with pytest.raises(CheckpointMissingError):
            adapter.validate_checkpoint()

    def test_missing_checkpoint_message_mentions_path(self, tmp_path):
        path = tmp_path / "missing.json"
        with pytest.raises(CheckpointMissingError) as excinfo:
            create_status_adapter(path).load()
        assert str(path) in str(excinfo.value)

    def test_malformed_invalid_json(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        path.write_text("{not valid json", encoding="utf-8")
        adapter = create_status_adapter(path)

        with pytest.raises(CheckpointMalformedError) as excinfo:
            adapter.load()
        assert "Invalid JSON" in str(excinfo.value)

    def test_malformed_non_object_root(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        path.write_text(json.dumps(["not", "an", "object"]), encoding="utf-8")
        adapter = create_status_adapter(path)

        with pytest.raises(CheckpointMalformedError) as excinfo:
            adapter.load()
        assert "must be a JSON object" in str(excinfo.value)

    def test_malformed_missing_required_fields(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        path.write_text(json.dumps({"session_id": "session-0001"}), encoding="utf-8")
        adapter = create_status_adapter(path)

        with pytest.raises(CheckpointMalformedError) as excinfo:
            adapter.load()
        assert "Missing required fields" in str(excinfo.value)
        assert "work_path" in str(excinfo.value)

    def test_duplicate_keys_are_rejected_before_status_interpretation(self, tmp_path):
        path = tmp_path / "duplicate.json"
        path.write_text(
            '{"session_id":"first","session_id":"second",'
            '"operation_type":"single-assignment","work_path":"/tmp/work",'
            '"assignment":{},"receipt_ids":[]}',
            encoding="utf-8",
        )

        with pytest.raises(CheckpointMalformedError, match="duplicate JSON object key"):
            create_status_adapter(path).load()

    def test_oversized_checkpoint_is_rejected_without_full_buffering(self, tmp_path):
        path = tmp_path / "oversized.json"
        path.write_bytes(b"{" + (b" " * DEFAULT_DURABLE_JSON_MAX_BYTES))

        with pytest.raises(CheckpointMalformedError, match="exceeds max_bytes"):
            create_status_adapter(path).load()

    def test_legacy_checkpoint_does_not_pretend_to_have_an_operation(self, tmp_path):
        path = tmp_path / "legacy.json"
        _write_checkpoint(path, status="completed", resumable=False)

        with pytest.raises(CheckpointStatusError, match="legacy checkpoints"):
            _ = create_status_adapter(path).operation

    @pytest.mark.parametrize(
        "payload, expected_detail",
        [
            ("{not valid json", "Invalid JSON"),
            (json.dumps(["not", "an", "object"]), "must be a JSON object"),
            (json.dumps({"session_id": "session-0001"}), "Missing required fields"),
        ],
    )
    def test_all_status_entry_points_reject_malformed_checkpoint(
        self, tmp_path, payload, expected_detail
    ):
        path = tmp_path / "checkpoint.json"
        path.write_text(payload, encoding="utf-8")

        for inspect in ("load", "to_json_serializable", "validate_checkpoint"):
            with pytest.raises(CheckpointMalformedError) as excinfo:
                getattr(create_status_adapter(path), inspect)()
            assert expected_detail in str(excinfo.value)


class TestInspectionIsReadOnly:
    """Status inspection must not alter checkpoint contents or filesystem metadata."""

    def test_inspection_preserves_bytes_and_metadata(self, tmp_path):
        path = tmp_path / "checkpoint.json"
        _write_checkpoint(
            path,
            status="completed",
            progress=1.0,
            resumable=False,
            inspected_paths=["src/main.py"],
        )

        before_bytes = path.read_bytes()
        before_stat = path.stat()

        adapter: CheckpointStatusAdapter = create_status_adapter(path)
        assert adapter.load() is True
        adapter.to_json_serializable()
        # Exercise the remaining read paths used by inspection.
        assert adapter.validate_checkpoint() is True
        _ = (
            adapter.session_id,
            adapter.operation_type,
            adapter.work_path,
            adapter.assignment,
            adapter.receipt_ids,
            adapter.status,
            adapter.progress,
            adapter.inspected_paths,
            adapter.resumable,
        )

        after_bytes = path.read_bytes()
        after_stat = path.stat()

        assert after_bytes == before_bytes
        assert after_stat.st_size == before_stat.st_size
        assert after_stat.st_mtime_ns == before_stat.st_mtime_ns
        assert after_stat.st_ctime_ns == before_stat.st_ctime_ns
        assert after_stat.st_ino == before_stat.st_ino


def _approved_verdict() -> ReviewVerdict:
    return ReviewVerdict(
        reviewer_identity="reviewer:independent",
        worker_identity="worker:single-assignment",
        assignment_id="single-assignment",
        verification_receipt_id="completion-receipt",
        verdict="approved",
        evidence_ids=("worker-result",),
    )


class TestRunnerGeneratedCheckpoints:
    """The status command inspects checkpoints produced by the real runner."""

    @pytest.mark.parametrize("kind", ["interrupted", "review_blocked", "completed"])
    def test_runner_checkpoint_has_stable_status_json(self, tmp_path, capsys, kind):
        path = tmp_path / f"{kind}.json"
        if kind == "interrupted":
            with pytest.raises(InterruptedError):
                run_operation(
                    path,
                    interrupt_after="worker_result",
                    allow_synthetic_demo=True,
                )
        elif kind == "review_blocked":
            with pytest.raises(ValueError, match="review verdict is required"):
                run_operation(path, allow_synthetic_demo=True)
        else:
            run_operation(
                path,
                review_verdict=_approved_verdict(),
                allow_synthetic_demo=True,
            )

        assert cli_main(["operation", "status", "--checkpoint", str(path)]) == 0
        output = capsys.readouterr().out
        assert json.loads(output) == json.loads(output)
        assert json.dumps(json.loads(output), sort_keys=True, separators=(",", ":")) == output.strip()
        assert json.loads(output)["operation_status"] == {
            "interrupted": "running",
            "review_blocked": "reviewing",
            "completed": "completed",
        }[kind]
        assert json.loads(output)["work_path"] is None

    def test_cli_status_omitted_format_preserves_json_contract(self, tmp_path, capsys):
        path = tmp_path / "completed.json"
        _write_checkpoint(path, status="completed", progress=1.0, resumable=False)

        assert cli_main(["operation", "status", "--checkpoint", str(path)]) == 0
        omitted = capsys.readouterr().out
        assert cli_main(["operation", "status", "--checkpoint", str(path), "--format", "json"]) == 0
        explicit = capsys.readouterr().out

        assert omitted == explicit
        assert json.loads(omitted) == _expect({"status": "completed", "progress": 1.0})

    @pytest.mark.parametrize("payload", ["{not valid json", json.dumps(["not", "an", "object"])])
    def test_cli_status_missing_and_malformed_checkpoints_fail(self, tmp_path, capsys, payload):
        path = tmp_path / "checkpoint.json"
        if payload != "{not valid json":
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(payload, encoding="utf-8")
        assert cli_main(["operation", "status", "--checkpoint", str(path)]) == 1
        assert "error:" in capsys.readouterr().err

    def test_cli_status_missing_checkpoint_fails(self, tmp_path, capsys):
        path = tmp_path / "missing.json"
        assert cli_main(["operation", "status", "--checkpoint", str(path)]) == 1
        assert str(path) in capsys.readouterr().err

    def test_runner_checkpoint_status_preserves_bytes_and_metadata(self, tmp_path, capsys):
        path = tmp_path / "completed.json"
        run_operation(
            path,
            review_verdict=_approved_verdict(),
            allow_synthetic_demo=True,
        )
        before_bytes, before_stat = path.read_bytes(), path.stat()
        assert cli_main(["operation", "status", "--checkpoint", str(path)]) == 0
        capsys.readouterr()
        after_stat = path.stat()
        assert path.read_bytes() == before_bytes
        assert (after_stat.st_size, after_stat.st_mtime_ns, after_stat.st_ino) == (
            before_stat.st_size,
            before_stat.st_mtime_ns,
            before_stat.st_ino,
        )
