# Core harness C197-C201: exact evidence, grounded correction and recovery

The larger related batch is ready for one independent audit. **21 source/test/config/API files changed or were added; 293 distinct targeted cases passed.** Work stayed on the agent harness. No app build, packaging, installation, activation, native compilation or downloads occurred. The installed app has not received these changes.

## Read first and preserve these boundaries

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), active item **B09-03**; [canonical ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
- [Harness research intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md); [research entry](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [research index](side_auditor/README.md).
- [Accepted preceding audit](2026-09-29-CLAUDE-HARNESS-C189-C196-AUDIT.md), recorded as C197. Claude found no bugs and ran the 35 final-byte tests that closed the prior evidence gap. Do not repeat them without a relevant change.
- User direction: direct assistant fixes to the core harness; no AR self-building its own harness. Larger coherent audit batches, strict permissions, portability, bounded resources, no speculative refactors, unnecessary builds, repeated passing tests or unrelated creative/installation work. Preserve line endings and original evidence. Use source execution with isolated state.
- All `edit`, `prepare`, `live`, `record` and publication helpers in the evidence folders are **one-time records, not commands to rerun**. Original workflows and their saved work remain immutable. Never reuse an old live request/workflow ID.

## C198: exact prior output in linked revisions

The existing revision API already permitted a new workflow linked to an accepted terminal workflow. The earlier description that there was no correction path was too broad. What was missing was exact saved-output transfer, discoverability and demonstrated use after an owner found a bad accepted answer.

`workflow_revisions.py` adds optional `source_outputs` selections: source workload ID, exact output hash, and target worker IDs. At most eight distinct selections and 32 KiB of original output are accepted. The source owner, terminal state, revision, output identity and new targets are checked. Hash-verified original bytes are copied into the new worker assignment as JSON explicitly marked as untrusted evidence, not instructions, verified facts or authority. The ordinary expanded plan-size and real model-context checks still apply. Reviewers receive the same expanded assignments through existing review evidence. The old workflow is never rewritten.

`revision_draft` exposes available current output identities. `workload_context` accepts the same optional revision request and invokes the same binding transformation, so its estimate includes the actual copied output. The source read permission is checked at the service boundary. Preview does not create or execute anything.

Policy **2.53.0 / discovery 40** exposes the new optional field and guidance. The lead role is **1.4.0** and the workflow-review skill **1.2.0**. Review guidance requires source support for material claims, blocks unsupported guarantees, permits clearly labelled hypotheses, and treats earlier approval as evidence rather than proof. Existing strict verdict structure, effect permissions and reviewer independence remain unchanged. Old sessions retain their policies unless explicitly rebound. Two example notes and both generated API references were updated; the example count did not grow.

All **39 earlier create-workflow schemas** match the saved pre-change implementation exactly. The generic shared review-output instructions were not changed.

## C199/C200: real local failure and a specific recovery repair

The first live workflow, `evidence-correction200`, linked to accepted `budget-plan192` and copied its exact 5,099-byte draft (SHA `7772fb83b748d3fa24ec85f6aae12b385183c9bbaa75705097f7dd11c174118a`). Astra created and dispatched on turn 6 without an operator Run. Qwen3.8-27B ran at 16K on the 3090; Grok4.6 high was the independent reviewer. The lead explicitly chose authorized backups for both assignments.

Qwen read both exact complete source files and made archived-result reads. With 8,192 tokens reserved for the answer, the accumulated instructions, calls, receipts and minimum exact reader pages then exceeded its 16K context. No corrected output or primary review resulted. This is an input/context-headroom failure, not evidence that Qwen cannot perform the task or that it exhausted its reply tokens.

Recovery encountered a separate real bug: it tried to resolve `context.read_tool_result` through the application catalog, although that reader belongs to the host context executor. That raised an uncaught tool-registry error instead of producing a usable recovery decision.

C200 extracts the existing canonical reader definitions into `mediated_context_tools.py`, shared by execution and recovery. Recovery still requires an exact recognized version/hash, read-only effect, matching invocation and settled terminal receipt. It never grants a tool-name-only exception. Unknown definitions now produce a specific safe refusal. All 13 existing definition objects/hashes are unchanged, including seven distinct reader versions. The new regression reproduces the original registry error on saved old code; all **70 affected tests** pass on the fix.

During the next run's setup, the fixed checker read the **actual saved failed attempt** without inference and returned `fallback / context_budget_exhausted`. Planning then correctly refused `recovery_reviewer_not_independent`: Grok as backup worker would conflict with the primary Grok reviewer. Recovery currently does not jointly move that never-started reviewer to its separately authorized Astra backup. No automatic fallback is claimed. Independent-review protection was preserved.

## C201: successful correction, rejection, repair and fresh approval

`evidence-correction201` is a separately authorized linked continuation using an **operator-selected** independent pair: Grok4.6 high worker and Astra medium reviewer. Astra remained lead. Only the isolated participating sessions were explicitly rebound to policy 2.53. No local model was loaded and no failure was injected.

- The lead previewed the exact evidence, created the workflow and called Run on **turn 4**. Zero schema lookups, zero failed tools, one Run; no operator dispatch.
- Grok and Astra each read both source files in full, with verified hashes, during each of two rounds.
- Astra rejected the first draft for calling `request_context_tokens` a total allocation without evidence and omitting the cursor-prefix validation case.
- AR ran **one automatic repair round**. Grok corrected those claims; Astra issued a fresh approval against the new output hash. Completion reached the lead.
- The final six-case plan passes the acceptance criteria saved before new model output and an independent source comparison. It distinguishes unknown health from absent status, numeric context from fabricated slot filtering, and scan-bound exceptions from response pagination. External helper behavior stays explicitly unproven. These are **proposed tests**, not executed tests; no code was edited by the models.
- Final worker output SHA: `61adcb7cdfd1dc3b27426725e8c2495f86241d8173bc842848e2d46554ec59c6` (7,634 bytes).
- First verdict: rejected, SHA `fd8934b3ebf6c2bb774a0217ef2b90ba52ba1a2de2a0c96c3e29e72ca6b125c0`; second: approved, SHA `2a1dd4ae9eadd3b27b2bfefa4ae094e02df0d5150336340d928b2dc327ebe0cd`. Both match `run201/output-verification.json` and the manifest.
- Observation to completion: **619.435 seconds**, including owner preparation/delivery. The workflow's 600-second budget starts later. There were 18 total mediated calls, 549,049 provider-reported tokens and 617.491 provider seconds across owner, worker, reviewer and completion calls. Four recursive calls covered two worker/reviewer rounds. These totals include re-sent context and are not a cost estimate.

This proves bounded semantic correction with exact evidence and Astra review in this case. It does not establish improved Grok reviewer quality, general autonomy, all-provider compatibility or automatic fallback across conflicting reviewer assignments.

## Test-helper failure and recovered postflight

After acceptance and completion delivery, the live helper accidentally reused `authority` for an operation authority, shadowing the workspace authority. Its database check raised `AttributeError`. Its `finally` block stopped the runtime and model owner and removed both copied credentials, then hit the same bookkeeping error before exporting postflight records.

**This was a test-helper error, not an AR product failure.** The original `result.json`, `error.txt` and console log remain unchanged and still report driver failure. No model or workflow was rerun. A separate read-only exporter opened the saved databases with `mode=ro`, exported verified evidence and saved `recovered-postflight.json`.

The recovered checks prove: all four prior workflow streams exactly match their pre-run snapshots; both inspected files and all 21 delivered source identities are unchanged; zero workspace command runs; zero active resource leases, processes or activities; private credential copies absent. The runtime had already reported clean stop. LM Studio has no loaded instances. The 3090 is at 6 MiB / 0%; the user's 3060 workload is preserved. Only owned `linbox-Agent_Rocko` was stopped; `linbox-Omni_Studio` remains running. The installed guardian was not started. There is no final time-series resource sample export because the helper failed before writing it; do not invent one.

## Tests, identities and audit focus

- C198: **223 distinct targeted cases** passed across revision evidence, orchestration, routing, context, workspace, review and API paths. Thirty subtests are not counted as additional cases. The first shared run exposed an unsupported schema `pattern` and a stale skill-version assertion; both were corrected and only affected checks repeated. An additional new assertion incorrectly accessed a private registry attribute and was corrected to the public catalog hash. All failed logs remain available.
- C200: **70 targeted recovery/context tests** passed, including real prepared/settled reader receipts across seven versions and refusals for altered hashes, unknown definitions and unfinished calls. One new case fails against saved original code with the same live registry failure.
- Final source lint, line-ending comparisons, historical definition/schema comparisons and API regeneration passed. `pyproject.toml` is untouched. No full suite or unchanged successful live run was repeated.
- Audit the evidence-copy boundaries, replay equality, actual preview/creation equivalence, old-version stability, and the host-reader recovery checks. Read the actual two verdicts and final plan rather than treating accepted status as quality evidence.

## Complete reference index

Two evidence roots contain saved originals, patches, final fingerprints, checks and one-time edit scripts:

1. `artifacts/maintenance/harness-evidence-revisions-20260929/`
   - `source-identities.json` and `source.diff`: the 17 C198 files.
   - `audit-acceptance.json`, `source-chain-verification.json`, `line-ending-verification.json`, `legacy-catalogs.json`.
   - `revision-tests.txt`, `shared-path-tests.txt`, `corrected-tests.txt`, `final-schema-test.txt`, `lint.txt`, `final-lint.txt`.
   - `semantic-acceptance.json`: criteria saved before new worker output.
   - `run200/`: original local attempt, real failed recovery, full exported calls and `qualification.json`.
   - `run201/`: original failed driver receipt and error; successful workflow/configuration within it; `recovered-postflight.json`, `host-cleanup.json`, `lmstudio-postflight.json`, `all-events.json`, `operation-log.json`, `verified-turns.json`, `verified-tool-results.json`, `canonical-observations.json`, `output-verification.json`, `output-correct-six-cases.txt`, `review-1.json`, `review-2.json`, `qualification.json`.
   - `final-source-identities.json`: all 21 final delivered files and source-chain checks.
   - `evidence-manifest.json`: file hashes for both evidence roots, excluding the manifest itself and Python cache files.
   - `cli-update-review.json`: code-backed scope and limits of startup updating, plus observed installed CLI versions. No update/download was triggered.
2. `artifacts/maintenance/harness-context-reader-recovery-20260929/`
   - `source-identities.json`, `source.diff`, `originals/`, `line-ending-verification.json`, `reader-definition-identities.json`, `before-fix.txt`, `after-fix-tests.txt`, `lint.txt`.

Retained isolated state is `/tmp/ar-pool186a` in stopped `linbox-Agent_Rocko`, with no copied credentials. No need to boot WSL or invoke models for this audit; required evidence was exported.

## Next core slice after audit

1. Fix the demonstrated native 16K context-headroom problem: coordinate reply reservation and necessary source-result pages using actual budget evidence. Keep bounded exact evidence; do not silently truncate files, inflate declared context or blindly retry the same failing load.
2. Make recovery planning expose incompatible worker/reviewer fallback pairings. Any coordinated replacement must use already authorized distinct roles and prove the dependent reviewer has not run. Do not weaken independence or expand permission automatically.
3. Keep the user's new CLI concern visible: Codex/Grok startup updates are implemented, but version/integrity probing is not protocol compatibility qualification; Claude SDK has a separate lifecycle, and the app does not generally discover all newly released CLI models. Scope a bounded compatibility/model-discovery improvement as core harness work, without unnecessary model calls or updating user's external CLI installations.

Installation/guardian delivery, broader portability acceptance, creative donor work and UI redesign remain parked in their existing items. No 10/10 or general competitive-superiority claim is made.
