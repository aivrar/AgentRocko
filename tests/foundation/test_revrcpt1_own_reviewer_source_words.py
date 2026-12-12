"""revrcpt1: an own-tools reviewer is told how the host's source-review requirement is met in its copy.

Try 60: two own-tools reviewers of a mediated worker's copy blocked because the requirement (workflow_workspace_review
.guidance) asks for application.workspaces.file reads while their header says application.* tools are not available.
AR's evidence for an own-tools review is its record of the checked copy (own_review_evidence); the duty to read each
changed file in full stays. The words are only in the own-tools reviewer's header: guidance() and so a mediated
reviewer's brief are unchanged.

Real: run_reviewer itself (test_cli_job_phase2's seam: AR's area, state, copies and judgment check), and guidance()
on a real workflow config shape. Stand-ins: the CLI job, the candidate and the route's result.
"""
from __future__ import annotations

import hashlib
import json

from agent_rocko import cli_job_fabric as fab
from agent_rocko.workflow_workspace_review import guidance

from .test_cli_job_phase2 import EVIDENCE, PLAN, _judgment, _review_change, _reviewer_seam, area  # noqa: F401

FILES = ["index.html", "images/hero.png", "old.css"]
CONFIG = {"policy": {"file_scopes": {"edit": FILES}, "remove_paths": ["old.css"]},
          "original_workloads": [{"workload_id": "edit", "depends_on": []},
                                 {"workload_id": "review1", "depends_on": ["edit"]}]}
SPEC = {"workload_id": "review1", "role": "reviewer", "depends_on": ["edit"]}
# guidance()'s text for CONFIG/SPEC as live (batch S) gives it: a mediated reviewer's brief, byte for byte.
GUIDANCE_SHA256 = "fa3132a8ec49f6bfe2558d2c8aeedb07a3af870319784ef3f7ac2b4c6d7b1082"


def test_the_header_says_how_the_requirement_is_met_and_keeps_the_duty():
    words = fab.OWN_SOURCE_REVIEW
    assert "read each changed file it names in full, in this copy" in words  # (a) the duty stays
    assert "AR's record of the copy you read is the evidence" in words  # (b)
    assert "no additional application.* receipt is needed" in words
    assert "Do not block for a missing receipt; block only for what you find in the files" in words  # (c)
    assert "do not claim a read you did not make" in words
    assert "absent in this copy: check that it is gone and say so" in words  # (d)
    assert not any(name in words.lower() for name in ("claude", "codex", "grok", "deepseek"))


def test_a_real_reviewer_prompt_holding_the_requirement_gets_the_words_before_it(area, monkeypatch):
    review, asked = _reviewer_seam(area, monkeypatch, [_judgment("approved")],
                                   [(b"patch", [_review_change(b"print('two')\n")])])
    brief = guidance(CONFIG, SPEC) + "Assignment."
    assert "Host source-review requirement" in brief and "application.workspaces.file" in brief
    fab.run_reviewer(type("F", (), {"workspace_experiments": None})(), executor=review.cli, capsule_id="r1",
                     workload_id="review1", request=type("R", (), {"request_id": "r"})(), prompt=brief,
                     worker_experiment_id="exp-1", plan_sha256=PLAN, evidence_sha256=EVIDENCE, worker_ids=["edit"],
                     test_files={})
    prompt = asked[0]["prompt"]
    assert fab.OWN_SOURCE_REVIEW in prompt and brief in prompt
    assert prompt.index(fab.OWN_SOURCE_REVIEW) < prompt.index("Host source-review requirement")
    assert prompt.index("with your own tools") < prompt.index("no additional application.* receipt is needed")


def test_a_mediated_reviewer_s_brief_is_unchanged_byte_for_byte():
    text = guidance(CONFIG, SPEC)
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == GUIDANCE_SHA256, json.dumps(text)
    assert fab.OWN_SOURCE_REVIEW not in text
