"""Read-only advice projection over strict reviews and real immutable artifacts."""

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_plan import make_context
from agent_rocko.workflow_failure_recovery import WorkflowFailureRecovery


def _spec(key, role, deps):
    return dict(workload_id=key, capsule_id="capsule-" + key, role=role,
                routing_phase="operation.repository-analysis." + role,
                prompt="Perform " + key, depends_on=deps, max_output_tokens=512)


def _task(worker, title):
    return dict(title=title, reason="Advisory only", workload_ids=[worker])


class _Projection:
    def __init__(self, tmp_path, specs=None):
        self.specs = specs or [_spec("wa", "worker", []), _spec("wb", "worker", []),
                               _spec("ra", "reviewer", ["wa"]),
                               _spec("rb", "reviewer", ["wb"])]
        self.index = {s["workload_id"]: s for s in self.specs}
        self.config = dict(workflow_id="suggestion-test", original_workloads=self.specs, policy={})
        self.controller = object.__new__(OrchestrationWorkflowController)
        self.store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
        self.controller.fabric = SimpleNamespace(artifact_store=self.store)
        self.controller.failure_recovery = WorkflowFailureRecovery(self.controller)
        self.outputs, self.rounds = {}, []

    def receipt(self, key, operation, content):
        spec = self.index[key]
        review = spec["role"] == "reviewer"
        ref = self.store.put_bytes(content.encode(), media_type=(
            "application/json" if review else "text/plain; charset=utf-8"))
        return dict(workload_id=key, capsule_id=spec["capsule_id"], role=spec["role"],
                    routing_phase=spec["routing_phase"], operation_id=operation,
                    artifact=ref.as_dict())

    def add(self, selected, suggestions, *, rejected=(), summary="Checked."):
        index = len(self.rounds)
        operation = "round-" + str(index)
        context = make_context("suggestion-test", index, self.specs, self.outputs, [])
        workers = {key for key in selected if self.index[key]["role"] == "worker"}
        specs = [{**self.index[key], "depends_on": [
            d for d in self.index[key]["depends_on"] if d in workers
        ]} for key in selected]
        receipts = {}
        for key in workers:
            receipts[key] = self.receipt(key, operation, key + " output " + str(index))
        self.outputs.update(receipts)
        for key in selected:
            spec = self.index[key]
            if spec["role"] != "reviewer":
                continue
            review = dict(
                schema_version=2, plan_sha256=context["plan_sha256"],
                verdict="rejected" if key in rejected else "approved", summary=summary,
                evidence_sha256=[self.outputs[d]["artifact"]["sha256"]
                                 for d in spec["depends_on"]],
                blocking_findings=[dict(workload_id=spec["depends_on"][0],
                                        kind="repairable", detail="Repair dependency.")]
                if key in rejected else [], suggested_tasks=suggestions.get(key, []))
            receipts[key] = self.receipt(key, operation, json.dumps(review))
        entry = dict(round_index=index, operation_id=operation,
                     workloads=specs, context=context)
        saved = dict(operation=dict(status="failed" if rejected else "completed", workloads=[
            dict(workload_id=key, state="failed" if key in rejected else "completed")
            for key in selected]), outputs=receipts)
        self.rounds.append((entry, saved))
        return entry, saved

    def replace_review(self, index, key, **changes):
        entry, saved = self.rounds[index]
        body = json.loads(self.controller._text_artifact(saved["outputs"][key]["artifact"]))
        saved["outputs"][key] = self.receipt(
            key, entry["operation_id"], json.dumps({**body, **changes}))

    def result(self):
        return self.controller._suggestions(self.config, self.rounds)


@pytest.fixture
def projection(tmp_path):
    value = _Projection(tmp_path)
    value.add(["wa", "wb", "ra", "rb"], {
        "ra": [_task("wa", "Old A")], "rb": [_task("wb", "Keep B")],
    }, rejected=["ra"])
    value.add(["wa", "ra"], {"ra": [_task("wa", "New A")]})
    # Source312a: every finished review of the job counts, oldest first; the repair round's doesn't replace it.
    assert value.result() == [_task("wa", "Old A"), _task("wb", "Keep B"), _task("wa", "New A")]
    return value


@pytest.mark.parametrize("failure", [
    "missing_review", "invalid_json", "wrong_plan", "wrong_evidence", "state",
    "missing_blob", "size", "dependency_missing", "dependency_state",
    "dependency_changed", "dependency_blob", "assignment",
])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_unaffected_advice_requires_current_valid_evidence(projection, failure):
    entry, saved = projection.rounds[0]
    if failure == "missing_review":
        saved["outputs"].pop("rb")
    elif failure == "invalid_json":
        saved["outputs"]["rb"] = projection.receipt("rb", "round-0", "not JSON")
    elif failure == "wrong_plan":
        projection.replace_review(0, "rb", plan_sha256="0" * 64)
    elif failure == "wrong_evidence":
        projection.replace_review(0, "rb", evidence_sha256=["0" * 64])
    elif failure == "state":
        next(w for w in saved["operation"]["workloads"]
             if w["workload_id"] == "rb")["state"] = "failed"
    elif failure in {"missing_blob", "dependency_blob"}:
        key = "rb" if failure == "missing_blob" else "wb"
        ref = saved["outputs"][key]["artifact"]
        (projection.store.root / ref["relative_path"]).unlink()
    elif failure == "size":
        saved["outputs"]["rb"]["artifact"]["size_bytes"] += 1
    elif failure == "dependency_missing":
        saved["outputs"].pop("wb")
    elif failure == "dependency_state":
        next(w for w in saved["operation"]["workloads"]
             if w["workload_id"] == "wb")["state"] = "pending"
    elif failure == "dependency_changed":
        saved["outputs"]["wb"] = projection.receipt("wb", "round-0", "Different B")
    elif failure == "assignment":
        next(s for s in entry["workloads"] if s["workload_id"] == "wb")["prompt"] = "Other scope"
    assert projection.result() == [_task("wa", "Old A"), _task("wa", "New A")]


@pytest.mark.parametrize("key", ["wb", "rb"])
@pytest.mark.parametrize("field", ["workload_id", "capsule_id", "role", "operation_id", "routing_phase"])
def test_receipt_identity_cannot_be_borrowed(projection, key, field):
    projection.rounds[0][1]["outputs"][key][field] = "foreign"
    assert projection.result() == [_task("wa", "Old A"), _task("wa", "New A")]


@pytest.mark.parametrize("failure", ["missing", "invalid", "pending", "active", "context", "assignment"])
def test_an_unreadable_later_review_loses_only_its_own_advice(projection, failure):
    entry, saved = projection.rounds[1]
    if failure == "missing":
        saved["outputs"].pop("ra")
    elif failure == "invalid":
        projection.replace_review(1, "ra", plan_sha256="0" * 64)
    elif failure == "pending":
        projection.rounds[1] = entry, None
    elif failure == "active":
        saved["operation"]["status"] = "active"
    elif failure == "context":
        entry["context"]["plan_sha256"] = "0" * 64
    elif failure == "assignment":
        next(s for s in entry["workloads"] if s["workload_id"] == "ra")["prompt"] = "Other scope"
    assert projection.result() == [_task("wa", "Old A"), _task("wb", "Keep B")]


def test_prior_context_cannot_replace_missing_current_dependency(projection):
    entry, saved = projection.rounds[1]
    saved["outputs"].pop("wa")
    previous_hash = entry["context"]["prior_outputs"]["wa"]["artifact"]["sha256"]
    projection.replace_review(1, "ra", evidence_sha256=[previous_hash])
    assert projection.result() == [_task("wa", "Old A"), _task("wb", "Keep B")]


def test_a_dependency_rerun_keeps_what_was_already_recommended(projection):
    entry, _ = projection.add(["wb"], {})
    projection.rounds[-1] = entry, None
    assert projection.result() == [_task("wa", "Old A"), _task("wb", "Keep B"), _task("wa", "New A")]


def test_changed_original_plan_cannot_reauthorize_saved_advice(projection):
    projection.config = deepcopy(projection.config)
    projection.config["original_workloads"][0]["prompt"] = "New assignment"
    assert projection.result() == []


def test_advice_is_deduplicated_deterministic_and_limited_to_64(tmp_path):
    specs = [_spec("w", "worker", [])] + [
        _spec(f"r{i:02}", "reviewer", ["w"]) for i in range(12)]
    projection = _Projection(tmp_path, specs)
    suggestions = {
        f"r{i:02}": [_task("w", "Shared")] + [
            _task("w", f"Advice {i:02}-{j}") for j in range(7)]
        for i in range(12)
    }
    entry, saved = projection.add(list(reversed(projection.index)), suggestions)
    expected = [_task("w", "Shared")] + [
        _task("w", f"Advice {i:02}-{j}") for i in range(9) for j in range(7)]
    info = {}
    assert projection.controller._suggestions(projection.config, projection.rounds, info=info) == expected
    assert info["omitted"] == 21  # 85 were made; the 21 not kept are counted, not silently dropped.
    entry["workloads"].reverse()
    saved["operation"]["workloads"].reverse()
    saved["outputs"] = dict(reversed(list(saved["outputs"].items())))
    assert projection.result() == expected


def test_review_read_budget_is_shared_across_retained_rounds(tmp_path, monkeypatch):
    specs = [_spec("wa", "worker", []), _spec("wb", "worker", [])] + [
        _spec(key, "reviewer", ["wa" if key == "ra" else "wb"])
        for key in ("ra", "rb", "rc", "rd")]
    projection = _Projection(tmp_path, specs)
    suggestions = {key: [_task("wa" if key == "ra" else "wb", key)]
                   for key in ("ra", "rb", "rc", "rd")}
    projection.add(list(projection.index), suggestions, rejected=["ra"], summary="s" * 16384)
    projection.add(["wa", "ra"], suggestions, summary="s" * 16384)
    reads = []
    original = projection.controller._artifact

    def read(ref):
        if ref["media_type"] == "application/json":
            reads.append(ref["size_bytes"])
        return original(ref)

    monkeypatch.setattr(projection.controller, "_artifact", read)
    from agent_rocko import orchestration_workflow
    monkeypatch.setattr(orchestration_workflow, "REVIEW_READ_BUDGET", 65536)
    assert projection.result() == [suggestions[key][0] for key in ("ra", "rb", "rc")]
    assert len(reads) == 3
    assert sum(reads) <= 65536
    omitted = projection.rounds[0][1]["outputs"]["rd"]["artifact"]["size_bytes"]
    assert sum(reads) + omitted > 65536


def test_oversized_dependency_is_rejected_before_artifact_read(projection, monkeypatch):
    ref = projection.rounds[0][1]["outputs"]["wb"]["artifact"]
    ref["size_bytes"] = 256 * 1024 + 1
    original = projection.controller._artifact

    def read(actual):
        assert actual != ref, "Oversized dependency must not be read"
        return original(actual)

    monkeypatch.setattr(projection.controller, "_artifact", read)
    assert projection.result() == [_task("wa", "Old A"), _task("wa", "New A")]
