# Claude independent audit: C409–C414 (context capacity and the JS qualification)

Date: 2026-10-03. This is a read-only review. I made no production, ledger, scorecard or sealed-evidence changes. There was no build, install, download, activation, credential access, model call, WSL start or server start.

Evidence: `artifacts/maintenance/claude-harness-c409-c414-review-20261003/` (start with `README.md`).

## Verdict

**The slice is genuinely complete, and Codex's account of it is accurate.** I recomputed every headline number from the sealed packets or my own runs, and each one matches:

- **Replay:** the C410 replay reproduces byte-for-byte.
- **C412:** Qwen saw the whole file, made three real edits, and was refused on the fourth with no effect.
- **C413:** the diagnostic keeps the permission denial and changes no limits.
- **C414:**
  - Qwen made one real four-line edit.
  - Grok approved that exact output.
  - Astra itself called `finish_campaign`.
  - The browser state matches the frozen oracle.
- **History and integrity:**
  - All earlier history is preserved.
  - The hash chain, line endings, policy (2.77.0) and all 7,524 catalogs are unchanged.

I found **no safety or permission defect**. There are two real but modest source defects, both in the new C411 preview:

1. **D1 (medium):** the evidence-capacity figure is biased high by about 1.7 KB, because it leaves out the runtime's per-turn host note. In C412 the real room was 16,653 bytes, not the 18,347 the preview reported. The two JS pages fit with only 206 bytes to spare.
2. **D2 (low):** capsule callers that are not inside a live owned turn now get a refusal, where before C411 they got a preview.

There are also three coverage gaps, four wording corrections and two efficiency findings worth acting on.

## 1. Prioritised defects

### D1 (medium): the capacity preview omits the runtime's per-turn host note

**Location**
- `src/agent_rocko/orchestration_workflow.py:380-394`: the `evidence_request` / `available` computation.
- `src/agent_rocko/orchestration_workflow.py:241-248`: the preview note text.

**What happens**
- The runtime reserves a host note on every mediated tool turn: `mediated_model_tools.py:972-975`, built at `:2464-2515` plus the discovery note at `:2585-2591`.
- The note reads "Host execution limits: Model turn N of M; … remaining time …; request target …".
- The preview's `assembled_request_bytes` covers the system message, the assignment, the canonical request/grant and the required/archive schemas, but not this note.

**Measured on sealed data** (`capacity-vs-runtime.txt`; reproducible with `capacity_vs_runtime.py`)

| | Bytes |
|---|---:|
| C412 preview, 4,500-token reply: result room | 18,347 |
| C412 runtime, every worker turn: result room (budget 26,891 − base messages 10,238) | 16,653 |
| Over-estimate | **1,694 (≈10%)** |
| Host-note size from the runtime's own builder (limits + discovery) | 1,663 (+ a few digits) |
| C412 turn 3: spare after both JS pages | **206** |

- **Same gap in C414:** the first real request was +3,386 bytes over the preview's `assembled_request_bytes`, against +3,387 in C412. That is the host note plus the optional schemas.
- **Why it matters:**
  - The figure is exactly what a lead uses to decide "do two pages fit?". That is the failure mode C410/C411 set out to prevent.
  - The overstatement is proportionally larger at bigger reply reserves. At 6,500 the 12,255 shown is about 16% high.
  - The note text lists optional schemas, later calls/receipts and dependency evidence as extra needs. This overhead is mandatory and is not listed.
- **The same omission predates C411:** `minimum_input_tokens` / `fits_initial_minimum` (`orchestration_workflow.py:355-361`) also leave the note out. Fix both in one place.

**Proposed fix** (small and permission-neutral)
1. In the preview branch, build turn 1's host note with the same `MediatedModelToolTurnRunner._execution_host_note(...)`. Use the route's limits and the default task budget, and add the discovery note when discovery is reused.
2. Subtract `len(context_encoded([note]))` from `available`.
3. Report it as `host_note_bytes`.
4. If building the exact note is awkward, reserve a disclosed fixed 2,048 bytes instead.
5. Add one regression test: on a single fixture, `available_result_bytes` must equal the runtime's `_context_message_budget(...)` minus `context_encoded(base.messages)` for the same request.

### D2 (low): capsule previews are refused without a live owned lineage

**Location:** `src/agent_rocko/orchestrator_application_services.py:552-559`.

**What happens**
- C411 calls `resolve_workflow_continuation` for every capsule principal before previewing.
- That resolver is the completion-path check. It raises `PermissionError` when the capsule:
  - has no mediated lineage ("workflow origin has no owned operation");
  - is in a non-workflow delegated operation;
  - is previewing another owner's workflow ("workflow completion must return to its calling capsule").

**Probe** (`probe-c411-capsule-preview.txt`): the same capsule, already authorised to read every participant, compared on the pre-C411 originals (scratch copy) and on current source.

| Call | Pre-C411 | Now |
|---|---|---|
| Capsule previews its own workflow | preview | refused |
| Capsule previews another owner's workflow | preview | refused |
| User principal | preview | preview |

- **Impact:** the leads in C412 and C414 had live lineage and were unaffected. The refusal text is misleading for a read-only call. It also contradicts the documented behaviour ("Without an owned task origin the preview excludes its request/grant overhead").

**Proposed fix**
1. Resolve lineage only when `owner == caller` and `context.mediated_workload_id is not None`.
2. Otherwise, or on `PermissionError`, pass `_continuation=None`, so the preview reports `original_request_included: false`.
3. The read-permission checks above it stay as they are.
4. Add a service-path test for both cases.

## 2. Coverage gaps

| # | Gap | Proposed closure |
|---|---|---|
| G1 | No test ties the preview's capacity to the runtime's real budget. Tests only compare previews with each other. This is why D1 got through. | The D1 regression test above. |
| G2 | The browser acceptance never isolates the difficulty listener. `check_game_visual.py:65-70` and `:87-90` always change the reactor after the difficulty before checking, and the reactor listener rewrites both help texts. A reactor-only implementation would pass all six checks. | For future oracles, check the help after each difficulty selection too (no extra cost). This product is fine: my stub-DOM harness (`listener-isolation.txt`) fires one event on one selector and shows each listener updates its own help in `e002b643…`, while the C412 partial has neither. |
| G3 | There is no service-path test of `workload_context` for a capsule principal. The new tests call `controller.preview_context(_continuation=…)` directly. | Covered by D2's test. |
| G4 (closed) | The 43 C413 cases were separate runs. The 33 authorization cases ran at 11:17:57, before the final `operation_partial_work.py` (11:18:54). | I ran all six relevant files once on the final bytes: **69 passed** (33 + 8 + 2 C413, plus 5 + 4 + 17 C411/preview) in 74 s (`combined-final-tests.txt`). Nothing more is needed. |

## 3. Claim corrections

| # | Claim | Correction |
|---|---|---|
| C1 | "The workload preview now reports estimated bytes/tokens left for file evidence" (C411). C412: "previewed/chose 4,500 with 18,347 bytes". | True as an estimate, but biased high by the per-turn host note (D1). Suggested wording: "the actual room at 4,500 was 16,653 bytes; both pages fit with 206 bytes spare." |
| C2 | "Without that origin, it explicitly excludes request/grant overhead." | True for user/UI callers. Capsule callers without a live owned turn are refused (D2). |
| C3 | "All six setup combinations … post-Reset listeners … pass." | The state checks pass, but the browser run cannot tell the two listeners apart (G2). Both are confirmed separately by source review and my harness. |
| C4 | "Governed headed Playwright / installed Edge." | This is how the sealed script configures the run (`headless=False`, Edge executable). The saved journals record actions but not the browser mode. This is a wording note, not a doubt about the screenshot. |

No other claim needs correcting. In particular, these hold exactly as written:
- the "43 separate runs" disclosure;
- the helper stream mistake not being before-regression proof;
- the first-baseline note.

## 4. Answers to the specific questions

**A. C410 replay: yes on all counts.**
- I ran a scratch copy, changing only the output paths, on current source (after C411 and C413). It reproduces all 19 projection hashes from 48 exact rows. Its `replay-results.json` is byte-identical to the sealed one.
- The recorded overhead is held fixed explicitly.
- At 2,500:
  - r0 JS turn 2 keeps the first JS read (0 → 1 exact row);
  - r0 JS turns 4–8 keep both archive pages;
  - repair turns 4–8 keep two exact rows instead of one.
- History stays at what the 7,000 run actually did, so this proves retention only. Codex says so.

**B. C411 preview.**
- **Contents:** it includes the canonical request (built from the host-verified event, no blob written), the grant snapshot, copy context, required tools, task prerequisites and the archive reader.
- **Ownership:** it uses the creation resolver.
- **Forged events:** a forged event hash fails (`canonical event differs`).
- **Missing origin:** a user caller gets the overhead excluded. A capsule caller is refused (D2).
- **CLI/unknown context:** reported as `cli_owned` / `context_unknown`, with no estimate.
- **Bounds:** `max(0, min(MAX_MODEL_REQUEST_BYTES, …) − wire)`.
- **Side effects:** none. The tests check file bytes, the broker and providers, and the resolver only reads.
- **Guarantee wording:** the estimate is worded as an estimate, not a guarantee, but its number is optimistic (D1).
- **Routing remedy:** the fix is exact. `removesuffix` matches the runtime's appended `"; Update model routing"` at `model_harness_runtime.py:196`.
- **Policy hashes:** public policy-hash disclosure is a recorded deliberate decision. It exposes compatibility metadata only.
- **Tests:** 76 by Codex's logs (66 + 10); the 26 most relevant cases pass in my combined run.
- **Policy, catalogs and lint:**
  - Policy and catalogs are unchanged.
  - Lint reports only the pre-existing E731.

**C. C412: confirmed.**
- **Reads:** the two reads join to exactly the 290-line baseline (`b97e92db…`), and the turn-3 projection holds both pages unrolled.
- **Writes:** three approved replacements follow the hash chain `b97e92db → 2e480c4a → 55079c32 → 6c783e39`.
- **Refusal:** the fourth write produced `approval_required` and then the workload failed. There was no approval, preparation or effect.
- **Grok:** no Grok call exists.
- **Lead report:** honest: "The workflow is blocked … The campaign is not finished … Grok's dependent review did not run." It also said it could not tell why approval was missing. That is the diagnostic gap C413 closes.

**D. C413: confirmed sound.**
- **Behaviour unchanged:** `WorkspaceTaskAttemptLimitReached` subclasses `MediatedToolPermissionDenied`. It has the same message, the same `>= max` condition at the same point under the mutation lock, and is raised before any reservation is written.
- **Replay:** the existing-reservation branch is untouched.
- **Recovery:** unchanged. Workflow repair checks only the `executor_error:` prefix, route recovery reads provider-failure facts, and nothing compares the new code on reconstruction.
- **Recorded code:** `.code` is recorded through the existing `getattr(exc, "code", "runtime_error")`.
- **Notice gating:** it needs both of these:
  1. the host-built `failure_reason == executor_error:WorkspaceTaskAttemptLimitReached`, taken from the exception type name (`recursive_operation_supervisor.py:570`), never from worker text;
  2. an approval wait that `_unapproved_tools` has already verified for the same operation, owner, graph owner and current attempt.
- **Disclosure:** it reveals workload IDs only.
- **Baselines:** both first baselines are real originals, matching the frozen 26 Sep delivery bytes, with no invented chain.

**E. C414: confirmed.**
- **Lead:** Astra read the partial source, previewed at 4,096 / 4,096, created and ran normally. After the completion notice it read the outputs and status, then called `control_workflow finish_campaign` itself (allowed, succeeded, `campaign.finished`).
- **Qwen:** five turns and one `replace_text`, inserted before the retained Start listener. One of eight writes, zero commands.
- **Grok:** four calls. The verdict is approved, with `evidence_sha256 = [4357fa28…]`, which is the worker's recorded output artifact. There are no findings or tasks.
- **Files:** the final `game.js` is `e002b643…`. The diff from C412 is exactly the four lines. HTML, CSS and README are byte-identical.
- **Help text:** it matches the simulation constants:
  - multipliers 1.5/0.7, 1/1 and 0.85/1.4;
  - safe bands 35–80 heat and 20–80 pressure;
  - Fast is 1.15× power with heat response 0.18 vs 0.12.

**F. Browser and cleanup.**
- **Served files:** the server asserts the served bytes equal the API-read files, and the frozen `game.js` is the reviewed hash.
- **Snapshots** (re-checked offline):
  - the six combinations;
  - Start and Pause lock name, difficulty and reactor;
  - Reset unlocks them and keeps Hard/Fast help and the name;
  - changes after Reset;
  - the complete rules.
- **Screenshots:** both viewed, and they match.
- **History:** C414 has 1,863 events, 93 streams and 501 artifacts:
  - all 83 C412 and 74 C408 streams are exact prefixes;
  - 1,770 hash links are unbroken;
  - all 501 artifacts re-hash.
- **Cleanup now:** no listeners on 10218/10219/18529, no WSL VM and no automation browser.

## 5. Efficiency

| # | Finding | Simple improvement |
|---|---|---|
| E1 (material) | The fourth write was always going to be needed. The lead's C412 assignment listed four separate regions (DOM refs, helper, Reset call, listeners) under a three-write cap, with a one-region `replace_text`. Qwen used one write per region and then ran out. That cost the whole C413/C414 follow-through: about 400 s observed, about 550K tokens across three roles, and one more browser pass. The C413 diagnostic is worth having anyway. | When a task names N separate edit regions, size `max_writes` to at least N + 1. Alternatively the lead tells the worker to merge adjacent regions and checks N against the cap before queuing. No code needed. |
| E2 (moderate) | Every live packet re-exports the full cumulative history: about 5.2–5.7 MB of events plus 2.1–2.5 MB of artifacts per packet, so about 16–17 MB each. Only about 10% is new: C414 added 185 of 1,863 events. | Export only new events and artifacts, plus a per-stream proof (stream id, prior event count, prior last `event_hash`). The chains are hash-linked, so exact-prefix verification stays just as strict, while packets and audit load time shrink by about 90%. |
| E3 (observation) | The lead dominates cost. In C414 Astra used about 355K of 553K tokens (64%) over 10 CLI calls, about 35K each, because the CLI route resends context. Its completion turn made five reads (operation, two outputs, campaign, workflow) before finishing. | Not a defect. If cost matters, one status read plus the two outputs would do; the existing host note already asks for this. |

The C410 replay (4 s) and the targeted test runs were appropriately cheap. I saw no over-testing beyond the disclosed separate runs.

## 6. What I ran, and what I did not verify

**What I ran**
- Hash-chain and originals check; line endings; policy hash; full catalogs 1–57; ruff on the changed files; all four packet manifests.
- C410 replay from a scratch copy.
- Event, artifact and prefix checks on the three cumulative exports.
- Offline re-check of the browser snapshots; I viewed both screenshots.
- One combined targeted pytest run: 69 passed. It used `-B`, `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider` and a scratch `--basetemp`.
- A fixture probe on current source and on a scratch pre-C411 copy.
- A Node stub-DOM harness on temporary copies of the two JS files.
- Read-only process and port checks.

**Not verified**
- Live behaviour after a D1/D2 fix.
- Whether a lead would size differently with the corrected figure.
- The browser mode, beyond the script's configuration.
- Codex's full 76-case C411 list, which the logs do not name.
- Monetary cost.

## 7. Changes made

None to production code, tests, ledger, scorecard, tracking docs or sealed packets. All 15 relevant source/test files were re-hashed after my runs and are unchanged (`final-bytes-identities.json`). I added only this report and the new evidence folder.

## 8. Suggested order

1. Fix D1 with its regression test (G1). It is the one change that affects real sizing decisions.
2. Fix D2 with its service-path test (G3).
3. Apply E1 when setting finite write grants, and E2 in the next packet.
4. Use isolated per-selector checks in future visual oracles (G2).

None of these blocks the completed slice. The broader roadmap items (genuine reviewer-suggestion admission into a further version, learned utility, installed/native and cross-OS) remain open as Codex states.

Please record this audit as a receipt.
