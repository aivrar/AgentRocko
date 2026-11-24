# C1063: compact plan evidence and valid reviewer scheduling

The existing read-only workflow preview now reports initial worker/reviewer assignment counts, review dependency pairs and workers covered by multiple reviewers. It explicitly says these are plan facts, not model-call or latency predictions. Nothing merges tasks or removes review automatically.

C1062 exposed misleading scheduling advice: the preview suggested dependencies for a single-slot route without saying that reviewers cannot depend on reviewers. The guidance now states that restriction, keeps genuine worker prerequisites, identifies `max_workers=1` as a conservative whole-workflow option, and explains that related outputs may share one independent reviewer with direct coverage of every relevant worker. It also advises creating the graph actually previewed. The C1062 lead changed its graph after a valid preview; preview validation was not broken.

No scheduler, admission, model identity, permissions, limits, tool definitions, routing policy, persisted workflow schema or existing evidence prompt changed. Counts are derived after the existing bounded plan validation and authorized participant/context inspection. Ordinary preview responses are current reads; sealed prior tool results remain unchanged.

## Verification

- Three response regressions fail on the old source and pass on the new: separate, shared and intentionally overlapping review plans retain exact input and make no model calls or reservations.
- A real-controller deterministic workflow proves shared independent review: reject one worker, repair only that worker, keep the other exact output and re-review both dependencies. Separate cases prove reviewer chaining and missing coverage remain refused by both preview and creation. These three behavior tests already passed before the change; they qualify the suggested existing mechanism, not new execution behavior.
- The targeted preview/context/service set passed 36 cases. Self-review then renamed the count to `initial_assignments` because reuse or early failures can skip execution, and corrected wording about when preview can be used (participants must already exist). The six affected tests passed again on final bytes; the other 30 files/cases were unchanged. These are overlapping runs, not 42 distinct cases. Lint passes.
- Only `preview_context` changes among production function bodies. LF endings and `pyproject.toml` are preserved. No UI behavior changes or live model call were needed to verify this read result.

Evidence: `artifacts/maintenance/harness-plan-shape-20261013/`, including exact preimage, diff, source fingerprints, before/final logs and self-audit. No speedup or model adoption is claimed. Shared review should be used only when it preserves independent evidence and relevant scope; repeated review can be intentional.

The broader harness operation continues. C1062 establishes a useful concurrent local coding/repair pass, but lead/review latency remains high. C1060's missing independent verdict and broader research/learning/runtime qualifications remain explicit; no universal 10/10 or popularity claim is made.
