# C1191: exact saved-output measurements for reviewers

New workflow reviews now receive measured output lengths rather than having to estimate them from a large request. This addresses C1190's false claim that every answer exceeded 180 words. It does **not** override a verdict, infer length limits from prose, or automatically accept work.

## Change

Workflow context 14 adds `output_measurements` to each reviewer's dependency: UTF-8 byte length, Unicode code-point count and the count of nonempty runs separated by Unicode whitespace. Values are computed from the verified saved output body. Assignment text, source evidence and request wrappers are excluded. The instructions define the metric, distinguish code points from tokens/graphemes, honor explicitly different counting conventions, and retain all substantive review requirements.

Worker prompts gain no measurement instructions or new authority. Public-source/lifecycle evidence keeps its existing binding and citations. The current version, journal validation, operation validation and public-repair gates all accept context 14 together. Saved contexts 1–13 retain their exact behavior. Routing policy, tool catalogs, permissions, budgets, review parser and API contracts are unchanged.

Production files: `orchestration_workflow.py`, `orchestration_workflow_plan.py`, `orchestration_workflow_journal.py`, `orchestrator_fabric.py`, `workflow_public_repair_evidence.py` under `src/agent_rocko/`. Most changes simply admit the new saved-context version; no unrelated refactor was made.

## Verification

- Before the change, the targeted real-answer regression failed because reviewer evidence had no measurements.
- **80 targeted tests passed on final bytes**, in 129.72 seconds. The cohort covers exact real-answer counts, Unicode separators, untrusted claimed counts, current replacement versus prior evidence, worker scope, persisted execution/repair, public-source repair and existing routing/review boundaries.
- **640 old context/prompt/citation combinations remain byte-identical** to fingerprints frozen before this change. No historical run is rewritten.
- Offline projection of C1190's four exact saved outputs yields 160, 173, 179 and 156 whitespace words. Full evidence/citations remain identical; the new review prompt adds 927 bytes. Worker prompts differ only in the required new plan identity.
- All unchanged lines retain their exact line endings. Source and test identities remained fixed during the final cohort. The test's initial manually entered code-point expectation was corrected from 970 to the measured 980 before that cohort; no production edit followed it.
- No model, browser, server, WSL service or app build was started for this source slice. No successful tests were rerun. C1190's owned resources remain stopped.

## Limits and next use

This is host-measured evidence, not a guarantee that an LLM reviewer will reason correctly. The original C1190 workflow remains blocked and its candidate remains inactive. The original task did not define its word-count convention; the report preserves that ambiguity for the two borderline answers.

The existing revision API copies prior output into new worker assignments. Campaign reuse applies to an accepted continuing campaign; it cannot silently convert C1190's blocked non-campaign workflow into a new review. Do not force an internal state rewrite or rerun all four workers just to obtain a green result. Verify live adoption on the next materially useful new workflow. Ratings remain unchanged; review quality, end-to-end efficiency and earned learning benefit remain open.

Evidence: `artifacts/maintenance/harness-review-output-measurements-20261015/manifest.json`.
