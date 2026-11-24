# Claude live audit: creative orchestration C442–C449

2026-10-04, written while Codex was still working (C450 `creative-comfy-cancel-restart-20261004` had just started and is not covered).
This audit was read-only and did not touch the running app. Evidence: `artifacts/maintenance/claude-creative-c442-c449-review-20261004/README.md`.

## Bottom line

Codex's work is careful and honest, and integrity is clean. Every product claim I checked matches the saved bytes. All changed code passes its tests, including the parts Codex did not rerun.

The trouble is a loop. Each new product attempt hits the same four product-side walls, gets past them with operator help, and the next attempt hits them again:

- The C443 16.6-second story needed **18 distinct operator prompts**.
- The C447 and C449 images each needed a manual **Stop** plus a second prompt, just to collect a picture that had already finished.

None of the four walls is a model or Codex failure. Each has a small fix using existing code. Fixing W1 and the examples soft-fail first will help more than any further live qualification run.

Measured across all 18 saved chat turns in C443–C449 (`runs.json`):

| Measure | Value |
|---|---|
| Model calls | 122 |
| Model time | 2,379 s |
| Tool calls | 352 |
| Tool run time | **55 s** (1.5% of the time) |
| Human approval waits | 918 s |
| Discovery calls (examples, schemas, catalogs) | 164 of 352 (47%) |
| Failed tool calls | 37, of which 23 were contract or example lookups |
| Approvals | 17, of which 6 were pure Comfy `wait` polls and 3 were Comfy output collection |
| Turns that ended failed or stopped | 8 of 18 |
| Turns that used all 8 model calls | 8 of 18 |

The 8 failed or stopped turns break down as:
- 4 `context_budget_exhausted`
- 1 `task_timeout`
- 1 `unauthorized_tool_call`
- 2 approvals that expired and needed a human Stop

## The four walls (ranked by payoff)

### W1. Comfy polling needs human approval (defect, high)

`comfy.workflows` `wait` is documented as an observation "without resubmission, output import or durable writes" (`comfy_workflow_runtime.py:2348`). It is still missing from `_COMFY_WORKFLOW_READ_ACTIONS` (`mediated_application_services.py:297-309`), so every poll goes to the human. The same is true of `preview`, and of `status` with `refresh:false`, which calls `runtime.operation` (`comfy_application_services.py:799-806`).

Effect on the runs:
- 6 of the 17 approvals were `wait` polls.
- In C449 the turn died waiting for a `wait` approval.
- In C447 it died waiting for the `status refresh:true` collection approval.
- Each death cost a Stop, a new prompt and a second discovery pass. The C447 follow-up alone sent 333,092 provider tokens.

**Minimal fix:** add `wait` and `preview` to the Comfy observe projection behind the next discovery version (the same `_read_projections` pattern C443 used for version 59). Then one image costs two approvals: submit, then the `status refresh:true` collection.

**Optional next step:** let the approved `submit` take a bounded `collect_within_seconds` (for example ≤120) that waits and imports outputs. One approval would then cover the whole generation. This reuses the existing `wait` and `refresh` paths.

**Regressions to add:**
- `wait` through `application.comfy.workflows.observe` runs without approval;
- it refuses another owner's operation;
- `refresh:true`, `submit` and `cancel` still require approval;
- the projection inventory count changes;
- coding-role catalogs are unchanged.

### W2. Approval time uses the model's 5-minute clock, and expired turns are dead ends (open; needs your decision)

C443 added a visible deadline and refuses expired approval; both work. But waiting for the human still burns the 300-second model budget. After expiry, the turn stays in "waiting approval" until a human clicks Stop and types a new request (`app.js:8828`, `conversation-client.js:1966-1967`).

This ended the C446 postcard (timeout), the C447 image and the C449 repair. Approval waits totalled 918 s across the runs. In the C449 first turn, the model worked for 131 s and the approval wait took another 131 s.

Codex correctly left the timer decision to you ("No timer-pause decision was silently applied"). Recommendation:
- (a) Pause the model budget while a request awaits approval. Keep the approval's own expiry (`expires_at_ns`, 15 minutes in the saved approvals) as the outer bound.
- (b) In any case, when the host sees an expired waiting turn, close it through the existing cancel path. That path already writes the saved-work note. Then offer "Continue from saved work" instead of requiring Stop plus a typed prompt.

(b) alone removes the manual Stop. (a) removes most of the expiries.

### W3. Discovery fills the context window (setup choice plus a small defect)

- **Fixed cost per call:** about 18,400–18,900 prompt tokens before any work (C449 `result-summary.json`, first call of each turn).
- **One read dominates:** in both C449 turns, one 12.9 KB Comfy `examples` read raised every later prompt in that turn by about 25,000 tokens. The collection turn did not need that read; it only needed `status`. Because the jump is larger than the result itself, promoted schemas probably make up most of it. Measure it from the saved `model_prepared` request before changing anything.
- **Cost of one image:** the C449 first turn sent 359,550 prompt tokens to submit one image. The model wrote only 3,236 tokens.
- **Failed lookups (defect, medium):** 20 failed calls were `contracts.read examples` lookups. 16 used a valid capability with an `example_action` that has no published example (history, events, get, preview, apply, setup, resume, status). 4 used a tool name such as `comfy.workflows.observe` or `media.finish.observe` as the capability. Each failure costs a full model round.
  - Fix: when filters match nothing, return success with zero matches plus that capability's available example IDs and actions, and point to the action schema.
  - Also accept a `<capability>.observe` name by mapping it to its base capability.
- **Declared window (setup, your decision):** the four `context_budget_exhausted` deaths happened at a *declared* 65,536-token window for Grok 4.6 and gpt-6-sol. That is an operator choice in `harness_settings.py:80` (allowed range 512–2,097,152), not a product limit. Codex rightly avoided "raising limits". But declaring the provider's documented window corrects a setting; it does not raise a product limit. The trade-off is cost per call. Decide this explicitly rather than leaving the test value in place.

### W4. Seven working rounds per message (by design; no change recommended)

The 8th model call may only answer, with no tool calls (`mediated_model_tools.py:2473`, `:2638`). 8 of 18 turns used all 8 calls. With discovery taking two to four rounds, three to five are left for work.

I do not recommend raising the limit. W1 and W3 give rounds back. For long work, the durable recipe is the right tool, but it exists only for narrated video; images have no background equivalent. Auto-collect on submit (W1) closes most of that gap.

## Image quality: why the repaired postcard failed

My own look at the PNG agrees with both Qwen reviews: the C447 picture is an abstract target, and the C449 picture is a yellow bulb on a lattice tower over farmland. C449 concludes "use a different image model". That is **not established yet**, because the repair prompt had three avoidable problems:

1. **The negative prompt names the wanted objects.** It contains "telescope absent, tube absent, unrecognizable building". Text encoders don't understand negation, so this steers *away* from telescopes, tubes and buildings.
2. **The positive prompt is too long.** It is about 120 tokens of prose. SD 1.5's text encoder reads 77-token chunks, so the style words at the end (rainbow horizon, lavender sky, picture-book art) land in a weaker second chunk. The output lost that style.
3. **One sample at 640×640** on a 512-native model.

**Fix, with no code change:** add short SD 1.5 guidance to the Comfy submit example:
- a keyword prompt with the subject first, e.g. `(observatory dome:1.3), (telescope:1.2), children's book illustration, pastel clouds`;
- negatives listing only unwanted things (text, watermark, photo, dark);
- 512×512;
- `batch_size` 4 under the one existing approval, then pick the best.

One such batch on the existing checkpoint is a fair test. It costs seconds on a warm GPU. Run it before spending a download (your decision) on a different model.

**Review-loop gap (defect, medium):** a model cannot run the pixel review itself without broad rights. `vision.describe` is reachable only through `browser.control`, where it is classed `external_effect` (`mediated_application_services.py:133-162`). A review/repair loop would therefore need browser navigate/upload/interact rights plus an approval per review. Both C448 and C449 reviews were started by the operator for this reason.

**Smallest fix:** a narrow read projection for creative roles that allows only `vision.routes` and `vision.describe`, with `artifact_id` only (no `session_id`), using the existing bounded 1,024-token describe path.

## Resource tuning

- **Admission refusal.** C449's refusal came from a 24 GiB host-RAM reservation for Qwen 27B Q4, which sits fully on the 3090 (18,316 MiB VRAM) and needs far less host RAM. Measure its actual RSS and size the preset to it. That frees batch RAM for Comfy and Speech. I agree with Codex's note that the route's load review should predict global admission.
- **Vision load time.** 217 s in C448 (about 76 MB/s for 16.5 GB from `/var/cache/agent-rocko`) and 141 s in C449. Keeping the model resident between review and repair, as C449 did, is the right approach.
- **Separate-GPU placement works.** The 3060 peaked at 4,825 MiB total (about 2.3 GiB above the desktop) running SD 1.5, while Qwen stayed resident on the 3090.
- **Optional.** The llama.cpp log warns that Qwen-VL needs at least 1,024 image tokens for grounding. The reviews used about 400. Try `--image-min-tokens 1024` only if reviews miss detail.

## Code review of C443–C447 changes

**Sound:**
- approval-window expiry and refusal;
- the bounded failed-turn note (16 receipts, 16 KiB, non-instruction prefix, `service_ids`);
- observe skills for the master and recursive roles, with effects still approval-gated;
- newest-first Speech history and its owner index, which existing stores also get;
- the loudnorm-before-volume fix (the full 5,251-line compiler suite passes, not only the new case);
- the production `normalize` options;
- delegated human access (grants checked, child ownership kept, actual approver recorded);
- compact production status;
- plan-based Comfy submit.

**Findings:**

| ID | Severity | Finding | Minimal fix |
|---|---|---|---|
| N1 | High | W1: Comfy `wait`/`preview` need approval | Add them to the observe projection behind the next discovery version |
| N2 | Medium | W3: unmatched `examples` filters and `.observe` names fail hard (20 calls) | Return zero matches plus available IDs and actions; alias `.observe` |
| N3 | Medium | No narrow model-callable pixel review | `vision.describe` read projection, saved artifacts only |
| N4 | Low | `saved_effect_receipts` raises if any one effect lacks a terminal receipt or fails authority revalidation, losing the whole note (`mediated_tool_control.py:174-178`) | Skip or mark that entry and keep the rest |
| N5 | Low | Production `list` reads the first 100 productions of all owners by ID and then filters (`creator_production.py`, `list` branch). With more than 100, the caller's own productions can vanish, and delegation widened this. | Use the owner index and paginate |
| N6 | Hygiene | Added lines break the file's line-ending convention: `harness_context.py:18-19` (CRLF in LF file), `job_document_store.py:334-337`, `mediated_tool_control.py:166-180,196-202`, `test_vme_ffmpeg_compiler.py:7-10,29-77` (LF in CRLF file) | Normalize the added lines only |
| N7 | Hygiene | Ledger `checkpoint` still names C442, whose "next" (approval/read/recovery fixes) was done in C443; the log is at C449 | Update with the next receipt |

## Claim corrections

| ID | Claim | Correction |
|---|---|---|
| K1 | C449: "The original collection approval expired" | The expired approval was a `wait` poll. Collection succeeded later through `status refresh:true`. This matters because `wait` should not need approval at all (W1). |
| K2 | C449: "A collection-only follow-up recovered the already-generated output" | The follow-up prompt gave the exact Comfy operation ID (`observatory-postcard-repair-20261004`). Record it as operator ID handoff. C449 exported only operation streams, so it does not show whether the saved-work note carried that ID; its live recovery value for Comfy is unproven. |
| K3 | C449: "Use a different image model" | Not established; the prompt defects above are a confound. |
| K4 | C443: "Every unchanged line keeps its original ending" | True, but four files gained added lines in the other convention (N6). |
| K5 | C443: color-card failed-turn note | The live note (`await-67d1…`) has no `service_ids`; it predates the final code. The final code and its test do include them. Live proof of `service_ids` rests only on the Grok render note. |

The plan's status table is honest. CR06 stays `planned` despite narrow C449 placement evidence, and nothing is claimed `live_verified`.

## Verified, rerun, open

**Integrity:**
- The chain over C443–C449 is clean: 76 changes to 52 files. 8 files were recorded in the ledger for the first time, and their originals match.
- Current bytes equal the last recorded hash for every file.
- All 7 packets verify: 2,069 listed files, no mismatches, missing files, unlisted files or caches. My earlier H1 is fixed.

**Rerun on final bytes, offline in scratch state:**

| Run | Result |
|---|---|
| Python, 18 targeted files | 145 passed |
| Python, full `test_vme_ffmpeg_compiler.py` + `test_vme_layers.py` | 312 passed |
| UI, 5 changed files | 76 passed |

**Not done:**
- no live runs, listening or ASR;
- no audit of C450, which started at 14:36;
- the gpt-6-sol 92,304-token prompt in a call (C449 call 5) against a declared 65,536-token window is unexplained. The route may have had a larger declared window; check before relying on the token estimate.

## Recommended next slice

Run these in order and stop to report after each:

1. **W1:** make Comfy `wait`/`preview` read-only, then optionally auto-collect on submit. Test that coding catalogs are unchanged.
2. **N2:** soft-fail example lookups and alias `.observe`. Then measure why one examples read adds about 25,000 tokens, and trim that.
3. **Decisions for you:** W2(a) pause the clock during approval and W2(b) auto-close expired turns; W3 declare the provider's real context window.
4. **N3 plus the prompt guidance:** one bounded model-run loop on the existing SD 1.5 checkpoint: generate a batch of 4, review it, pick the best, and preserve the old artifacts.
5. **One fresh end-to-end product** from one prompt, with the operator saying only "continue". Count prompts, approvals and tokens against C443's 18 prompts.
6. **Cancel/restart** (Codex's current C450) is worthwhile but does not unblock final products. It is cheaper after 1 and 2.
