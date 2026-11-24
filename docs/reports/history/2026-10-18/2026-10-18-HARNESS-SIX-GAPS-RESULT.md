# Harness six-gap result — C1236

2026-10-18. This completes the six-item follow-up to C1235. The changes are in source; no application distribution was built or installed. The sealed C1235 game and evidence were not changed.

Plan: [2026-10-18-HARNESS-SIX-GAPS-PLAN.md](2026-10-18-HARNESS-SIX-GAPS-PLAN.md). Evidence: [packet README](artifacts/maintenance/harness-six-gaps-20261018/README.md), [self-audit](artifacts/maintenance/harness-six-gaps-20261018/SELF-AUDIT.json), [source changes](artifacts/maintenance/harness-six-gaps-20261018/source-changes.json).

## Item-by-item outcome

| Item | What changed or was qualified | Evidence and practical limit |
|---|---|---|
| Autonomous continuation | Fixed Full auto's handling of current structured tool inputs. Added an explicit, optional grant for controlling a preview browser started by that same request. Reused the existing finite 24-turn/900-second owner profile, notification continuation, action cap and expiry. | The lead planned and started the workflow, yielded, continued automatically after its completion, and exercised the preview without another prompt. Later browser-only follow-ups were assisted and are described below. No unbounded continuation or renewed write budget was added. |
| Evidence-backed review | Scoped coding approvals now require successful canonical full-source reads matching the current file hashes. Requirements follow editing dependencies through intermediate host test stages. Partial, stale, unrelated or inflated read coverage does not qualify. | The distinct reviewer read the current local worker's source and the actual passing test result before approving. Negative tests cover unsupported approval. This proves source inspection and evidence binding, not that every semantic mistake will be caught. |
| Local-worker sizing and escalation | The preview shows each assignment's source bytes, 200-line page count, real route context/turn limits and available source room. Assignment context follows its file scope. Existing bounded fallback remains in use. | Qwen3.8-27B completed the small assignment with one write and one test. Controlled recovery tests cover bounded fallback and preservation of completed peers. This is not proof that a small-context worker can reliably perform large, open-ended coding tasks. |
| Browser efficiency | `observe_after` combines a browser action with a fresh bounded view. An observation failure preserves the receipt for an already completed action. Added standard `+`/`-` key normalization. Optional preview sessions have exact loopback-origin and HTTP-method restrictions. | Seventeen action-plus-observation requests were recorded. The model used real buttons, a select, a form and hotkeys. Final browser verification passed after the corrections below. This authority does not include arbitrary sites, uploads, JavaScript execution or unrestricted authenticated browsing. |
| Free-endpoint resilience | Corrected a cooling zero-capacity route's classification to `rate_limited`. Qualified existing cooldown suppression, two-slot local standby, slot release and free-route re-entry. Added HTTP 413 fallback qualification alongside existing failure cases. | Controlled tests simulate exhausted free routes and their return. No real provider quota was deliberately exhausted, no balance was inferred, and the configured free backup was not needed in the live job. |
| Per-worker file boundaries | Optional `policy.file_scopes` binds every editing assignment to exact files within the existing workspace grant. Runtime authorization enforces it before consuming a write attempt. Concurrent overlapping scopes are refused; dependency handoffs are supported. UI revision preserves the scopes. | The local worker could edit only `engine.js`; the other three fixture files and frozen test remained unchanged. Tests cover scope refusal, overlap, handoff and review boundaries. Older unscoped workflows retain their existing behavior. |

## What actually ran

The visible source UI ran on port 10270, with a private preview on 10271. The operator browser used AR's BrowserControlRuntime with a visible Edge window. This was isolated qualification state, not the installed application's normal state.

The existing Qwen3.8-27B Q4_K_M GGUF was loaded through stock CUDA llama.cpp on the 3090 with two 32K slots, Q8 KV, reasoning off and four threads. The model SHA-256 was `e103abf9d914d1d7b2f2592f055f2759a71195c350a01c135f71aaae86bca52b`. Planning and cold loading took roughly nine minutes on the existing storage; this work makes no cold-start speedup claim. No model was downloaded or put on the 3060.

The fixture was a small styled counter with an intentionally unfinished arithmetic engine, not a new complex game. The operator supplied the visual starter, route preferences, exact editable file, bounded permissions and a frozen six-case oracle. Its baseline failed on the stub before the model worked. The model then received three write attempts and two test attempts; it used one of each.

The gpt-6.1-sol lead created and ran workflow `console-counter-qualification-v1`. Local assignment `counter-code` implemented delta addition and 0–100 clamping. A distinct gpt-6.1-sol reviewer inspected the current source and actual test result, then approved. The lead resumed automatically and checked buttons, the ten-unit selector, a target-value form, the upper clamp and reset.

Final `engine.js` SHA-256: `64fadea109fc540b97e248f87656269a1db72a73d8d3598a5955de5591285953`.

The runtime initially rejected literal plus/minus key names. The model reported that honestly. After the small key correction and source-server restart, the first browser-only follow-up hit a stale operator preview-helper cookie and received HTTP 503. Restarting only that helper restored HTTP 200. The final browser-only request verified **50 → 60 → 50 → 60 → 50** using `+`, `-`, `+`, `R`, captured a screenshot and closed its session. The coding worker, behavior test and accepted review were not repeated.

[Final screenshot](artifacts/maintenance/harness-six-gaps-20261018/browser-artifacts/ad44546ae24dd289192f489e2382aa551d5e4f0bd062660f9ef1298d203bd33b.png). [Preserved counter files and exact test-source manifest](artifacts/maintenance/harness-six-gaps-20261018/final-counter/manifest.json).

Operator assistance also included composing the source UI with installed dependencies, provisioning routes and a workspace, correcting two browser setup selections, and adding the user's normal chat permission through the public management API. The complete record contains 68 model calls across setup, work, review, automatic continuation and follow-ups. It is not a zero-touch onboarding or one-prompt final-code end-to-end claim.

## Verification and self-audit

- **130 targeted Python tests and 212 UI tests passed on the final source.** A further 17-case API run passed after regeneration; it overlaps the Python coverage and is not an additional unique total.
- All six generated API outputs reproduce byte-for-byte when the scratch generation includes the same static schema inputs as the real package.
- The 1,041 affected historical browser/orchestrator tool definitions across discovery versions 1–74 are unchanged. This is a focused comparison of 148 groups, not an all-tool/all-role matrix. New policy 2.99.0 selects discovery 75.
- All 34 source/test/generated-file changes have final snapshots and exact predecessor hashes: 27 existing files and seven new files. All 27 existing predecessors trace to the active ledger. Unchanged lines keep their original bytes and line endings.
- Final exports contain 18 streams, 576 events and 165 verified immutable blobs. All 16 phase-one streams remain exact prefixes. The accepted coding workflow and its test were preserved through the browser follow-ups.
- Self-audit found and corrected transitive-review coverage, Unicode line-separator coverage inflation, UI scope validation/preservation, and repeated permission-probe event IDs. Final regression runs cover these changes. The initial successful coding run preceded the last edge-case corrections; only the later browser follow-up used the final runtime throughout.
- A successful test-summary printer failed under Windows' console encoding; the child test processes both returned zero and their passing logs were retained. Tests were not rerun to fix printing. A scratch contract comparison initially omitted static schemas; the verification fixture was corrected rather than changing product code.

The recovered frozen test was taken from the exact pre-run baseline after ephemeral Linux state had ended. Reconstructing all four files' recorded test manifest reproduced the passing run's complete source hash, `6e3770a51e8b4990a2b7e28c7d814462f6bc69d5c20e1cb977d131f4d6dfbe61`. The report does not claim that this file was copied from already-removed runtime state.

## Cleanup and remaining limits

Both source UI processes exited normally. All 14 resource reservations are released and all 66 recorded managed processes are stopped. Ports 10270, 10271 and 18562 are closed; the 3090's model memory returned to zero. Owned browser sessions closed. The isolated credential state is absent. Existing portable login profiles, the user's keys file and unrelated workloads were not modified.

Cache advice targeted only the unloaded model file; no global cache drop or WSL shutdown was performed. The old Windows browser temporary directory retained after C1235's policy rejection remains on disk. This run did not retry its deletion through another mechanism. Retained files are distinct from a running process or active model leak.

All six items now have implementation or qualification appropriate to their actual gap. The remaining limits are larger-task model reliability, semantic review quality, real-provider quota/balance behavior, a fresh completely unassisted final-code coding-to-browser run, the installed/native application and other operating systems. Those are qualification boundaries, not a claim of universal 10/10 capability. No additional engine, dependency, broad refactor or application build was introduced.
