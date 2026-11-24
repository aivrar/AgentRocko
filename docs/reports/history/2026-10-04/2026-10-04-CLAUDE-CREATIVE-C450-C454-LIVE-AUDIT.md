# Claude live audit: creative orchestration C450–C454

2026-10-04, about 17:30, written while Codex was still working. The audit was read-only. It also covers a snapshot of the in-progress `creative-auto-video-20261004` run and Codex's uncommitted discovery edits from 17:21.
Evidence: `artifacts/maintenance/claude-creative-c450-c454-review-20261004/README.md`.

## Bottom line

Good progress. Codex acted on the last audit quickly and correctly:
- Comfy `wait`/`preview` are now read-only and owner-checked.
- Missing examples return the available choices instead of an error.
- Recovery notes survive a bad entry.
- Production listing is paged.
- Full auto removed approval waiting: 5 s in total across these runs, against 918 s in C443–C449.

Integrity is clean.

The new bottleneck is **discovery inside a short turn**. The fresh one-prompt video run (live, 17:12–17:17) spent all 7 working rounds on reading examples, schemas and history, and ran **0 of its 32** allowed actions. The C454 image turn spent 4 of its 6 rounds on discovery, then hit the 5-minute deadline before collecting. Each new turn starts discovery from scratch.

Full auto is well designed, but one safety gap needs closing before it is used widely (F1 below).

## Integrity

- **Chain:** C450–C454 contain 54 changes to 44 files with no breaks. One file entered the ledger for the first time (`tests/ui/api-client.test.mjs`) and its original matches. Current bytes equal the recorded hashes.
- **Line endings:** no added line is off its file's convention. That problem from the last audit did not recur.
- **Packets:** all 5 verify (590 files), with no unlisted files and no caches.
- **Labeling:** C454's `pytest-final/` and `pytest-temp/` are pytest scratch folders inside sealed evidence. They are listed, but keep scratch out of packets.
- **Labeling:** C453's `originals/src/agent_rocko/task_execution_authorization.py` is a mid-slice draft, not a pre-change original; the ledger correctly records the file as new. Diffing that "original" understates the change.
- **Uncommitted at 17:26:** `src/agent_rocko/api_contracts.py`, `config/product/api-examples-v1.json`, both generated contracts and the new `tests/foundation/test_creative_music_discovery.py`. Their originals are saved in the auto-video packet and their endings are preserved. Its log `discovery-tests.txt` shows 1 failure, then `generation-example-final-test.txt` shows a pass. Not yet recorded.

## Findings

| ID | Severity | Finding | Minimal fix |
|---|---|---|---|
| F1 | **High (full-auto safety)** | Full auto auto-approves lifecycle stop/unload/release on **any** instance, with no ownership check (see details below). The UI says "destructive actions still ask", but these don't. | In `authorize`, auto-approve these actions only for an instance started or loaded by an effect reserved under the **same grant**; otherwise return `None` so normal approval applies. Changing `_ACTIONS_V1` requires a new policy version (its own comment says v1 is immutable). Add regressions: stopping or releasing a foreign instance asks; stopping one's own does not. |
| F2 | Medium | Discovery uses up the turn (live video: 17 of 25 calls were discovery and 0 effects; C454: rounds 1–4 discovery). Each turn re-reads examples and schemas, and the per-action examples are added reactively, one run at a time. | Add one compact **creative recipe card**, about 1–2 KB in the creative skill instructions. It would give the exact call sequence for image (instances → submit plan → observe wait → status collect → `browser.control.effects` `vision.describe`), music (`vme.audio generate` → operation) and narrated video (`vme.production` preview → start → status summary → approve). It would also name the effect tools versus their observe projections, which C454's continuation confused six times. |
| F3 | Medium | The SD 1.5 prompt guidance (short subject-first prompt, nothing wanted in the negative prompt, 512²) appeared only in the operator's C454 prompt, along with the exact instance and route IDs. No example contains it. | Put it in the Comfy submit example notes. Also tell the model to use `batch_size` N in one job, not N separate submits: the fourth separate submit was refused with `insufficient_resources`. |
| F4 | Medium (your decision) | Grok and Sol are still declared at 65,536 context tokens, and C454's continuation again died of `context_budget_exhausted` | Declare the provider's documented window, or accept these failures; this is a configuration choice, not raising a product limit |
| F5 | Medium | Even with zero approval waits, the 300-second chat turn is binding. Grok 4.6 (medium reasoning) averaged 30–36 s per model call (music 182 s/6 calls, images 217 s/6, video 256 s/8), so a turn affords about 8 calls. | For multi-step full-auto work, have the lead start the durable path early: `vme.production start`, or a delegated workflow workload, which allows up to 900 s and shares the grant. Full-auto delegation is designed but untested live. Separately, try the lead at low reasoning effort, or Sol, which averaged about 18 s per call in C449, and measure. |
| F6 | Low | The Full auto selection is sticky: `executionPolicyDraft` is not cleared after send, so every later request in that chat silently gets a fresh 32-action grant | Show the mode on each sent message, or reset it to Guided after each send or reload |
| F7 | Low | `vme.production approve` is in the full-auto list, so a model can approve its own review gate, which was designed as the human or perceptual checkpoint | Decide explicitly; if allowed, record that the approver was the full-auto grant (already in the approval record) and call it out in the result |
| F8 | Very low | A human's production `next_cursor` can be another owner's internal document ID | Acceptable for the local user; note only |

**Details of F1.** The affected actions and their handlers:
- `comfy.manage stop` stops any instance at once, killing its running jobs (`comfy_private_supervisor.py:1522`; C450 showed that stopping kills active jobs).
- `models.fleet.effects route_release` refuses only while a call is active, not by owner (`inference_model_fleet.py:1472`). It could unload a model the user or another agent loaded.
- The TTS `worker_stop`/`worker_unload`/`unload` and Omni `unload`/`worker_stop`/`worker_abort` actions have the same pattern.

In guided mode a human saw each of these requests; in full auto nobody does.

**Verified sound** (code read):
- **Grant binding:** a grant applies only to the local human, needs `publish_content`, is recorded before the message, and is bound to the exact user-message hash and sequence.
- **Limits:** finite reservations per invocation, capped at 128; expiry within 24 h and the workflow root; revocation stops future effects.
- **Router:** the task router never falls back after a denial, and coding and build tools keep their own authority.
- **Pixel review:** auto-approval requires `artifact_id` and refuses `session_id`.
- **Lineage:** the chain is verified back to the canonical user message.
- **Download, paid and destructive paths:** none found in the checked handlers. Omni `load` refuses uninstalled content (MiniMax only); `ingest_media` takes inline bytes only; TTS `connect` is local.
- **C451:** the `wait` owner check, the `.observe` aliases and bounded example fallbacks.
- **C452:** partial recovery notes and indexed paging.
- **C454:** refusal guidance that names correct tools without rerouting or granting.

## Claim checks and corrections

| Claim | Check |
|---|---|
| C453: "zero operator approval clicks and zero follow-up prompts" for music | Correct: 1 effect, approved by the task grant (`runs.json`) |
| C453 UI help: "destructive actions still ask" | Not true for lifecycle stop/release/unload (F1) |
| C454: "Assisted 3-of-4 image selection" | Correct, with these qualifiers: the operator's first prompt supplied prompt-engineering rules plus instance and route IDs, and the third prompt named the job IDs and exact effect tools. That is operator ID and tool handoff, so recovery from the failed-turn note is still unproven. |
| C454 selection | I agree postcard 2 is the best of the three. It is a recognizable yellow dome above a sea of clouds, but it reads as a photographic domed rotunda, not a cheerful retro postcard or a clear observatory: there is no telescope or slit. Postcard 1 is a card mock-up; postcard 3 is a glass dome in clouds. A useful draft illustration, not final quality. |
| Auto-video intent: "No resource-lifecycle code change is warranted" for the denied fourth Comfy activity | Plausible, given the cited pinned test; not re-verified |

## Live run numbers (`runs.json`, 5 turns)

| Run | Model calls | Tools | Discovery | Failed | Effects (auto) | Wall | Model time | Outcome |
|---|---|---|---|---|---|---|---|---|
| C453 music | 6 | 15 | 9 | 1 | 1 | 195 s | 182 s | Completed, one prompt |
| C454 images turn 1 | 6 | 35 | 12 | 2 | 4 (1 refused) | 301 s | 217 s | Timed out before collection |
| C454 continuation | 4 | 34 | 10 | 9 | 0 | 140 s | 123 s | Context exhausted |
| C454 assisted | 4 | 9 | 3 | 1 | 6 | 165 s | 101 s | Completed |
| Live video turn 1 | 8 | 25 | 17 | 2 | **0** | 280 s | 256 s | Forced final answer, nothing made |

Totals: model time 878 s of 1,081 s wall (81%), tool time 144 s, approval wait 5 s.

## Not done

I reran no tests for this batch: I stopped early at the user's request, so I relied on Codex's saved logs. There were no live actions. The auto-video run is ongoing and was audited only to its 17:18 export.

## Recommended next slice

1. **F1:** scope full-auto lifecycle stops and releases to the grant's own instances, using a new policy version. Do this before more full-auto runs.
2. **F2 and F3:** add the creative recipe card plus SD prompt and batch guidance in the product, not in operator prompts. Codex's in-progress music examples fit here.
3. **F5:** have the lead start durable production early for video; test one full-auto delegated workflow.
4. **Your decisions:** the F4 context window, the F6 sticky mode and F7 self-approval of review.
5. Then rerun the fresh one-prompt video test and count prompts, effects and time.
