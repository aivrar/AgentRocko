# C1200: keep relevant historical source visible during bounded repair

The C1198 repair failure exposed a context-allocation weakness: the worker's three-file read batch missed the existing reply-floor envelope by 412 bytes. The fallback retained edit receipts but archived the implementation. The worker then guessed a nonexistent edit span. C1200 retains one exact historical read for the most recent qualified workspace edit before spending spare context on unrelated older results.

This is source-qualified, not a live completion result. C1198 remains blocked, its final utility remains untested and unapproved, and its sealed evidence is unchanged. No app build, installation, model load or model call occurred in this slice.

## Change and boundaries

- New runs use context version 35 and saved reply-budget policy 7. Existing contexts and saved policies retain their previous behavior. The exact archive reader is unchanged; version 35 aliases the existing definition.
- Selection requires a recognized successful typed write receipt, a valid saved hash, and matching copy/path arguments and result. A matching read must precede that edit. A newer read takes precedence; a newer unqualified write or deletion removes the preference.
- The retained text keeps its original hash, content hash, physical starting line and full/partial coverage. It is explicitly historical, not current file contents or instructions. Later edit observations remain separate. No patched source is synthesized.
- At most one such source is preferred. It must fit beside the existing task, recent results, required schemas and host status, while preserving the caller's reply ceiling and existing 2,048-token floor. Oversized, missing, invalid and mismatched cases retain normal archive access and fallback.
- Original exchanges can still be restored when they fit. An already-retained affected-source body is not duplicated by the optional exact-result filler.
- No routing-policy, tool catalog, permission, write-attempt, test-attempt, recovery, sampler or engine setting changed.

## Verification

The relevant cohort has **77 distinct passing cases**, covered without repeating its unchanged green files:

1. Nine-file run: 75 passed, one obsolete assertion failed because it treated the newly supported policy 7 as invalid.
2. After changing that assertion to reject policy 8 and adding a regression rejecting policy 7 on an older context, the two changed test files passed all 24 cases. This overlaps the earlier run; it is not 99 distinct passes.

The real-runner regression uses a different multi-file batch at 16K, two exact approved fixture writes, and a simulated process interruption. It proves relevant source retention, bounded complete HTTP requests, unchanged legacy allocation and no repeated handler/model execution after resume. Additional cases cover cross-copy/path mismatch, failed or invalid writes, deletion, unknown tools, partial source identity, newer partial reads, oversized source, forged saved projections and the reply-policy version boundary.

The exact saved C1198 repair case also passes the real projector, validator and HTTP encoder offline:

| Measurement | Result |
|---|---:|
| Reply allowance | 4,766 tokens |
| Projected messages | 24,617 bytes |
| Complete HTTP request | 33,315 bytes |
| Conservative total, including reply and overhead | 16,383 / 16,384 tokens |
| Historical source SHA | `7e9f4ccc1a1f2ddafa8409c582f66367b3c5fdf4e3629ccab0161a57cd179dae` |
| Later saved write SHA | `c55ef6e08dcf5ac1a5fd9008b82f416c380e89c5fd3488790fda0b53f488cbe7` |

The actual helper/loop source is visible and the guessed replacement span remains absent. This exact-case check keeps the captured selected catalog and host note. It does not claim a replay of the original live selector; new selection is separately exercised through the real-runner regression.

All eight C1198 saved context projections reconstruct byte-identically. All 34 earlier archive-reader definitions remain identical. Every unchanged source line retains its original bytes and line ending.

## Self-audit and setup corrections

Before model startup, offline tests caught an omitted version-35 reader alias. The shadow auditor independently flagged the same unfinished wiring. It is fixed and covered by real initialization and old-definition comparison.

Early fixture errors are retained, not hidden: an invalid effect enum, missing exact fixture approvals, insufficient fixture pressure to demonstrate the old source-loss case, and an analysis helper missing the repository import path. These cost offline development time; none caused a model load or live retry. The source-budget case now uses real approval/resume machinery and the complete provider encoder.

C213's full report/mail was read, matched, retained and archived (FULL283). Its two subsequent preflight messages and linked note were also read and archived. No default, permission-refund, token-counter, cache-checkpoint or sampler change was bundled into this fix.

## What remains

The next useful live check is a bounded continuation that finishes the saved utility, runs its authorized checks against the final revision and obtains independent Sol 6.1 review. It must declare any renewed permission or operator assistance and preserve the original blocked workflow. A passed context test does not establish model reliability, causal time savings or autonomous completion.

Ratings remain 9 / 8.5 / 8.5 / 9 / 9 / 8 / 8.5 / 6.5 / 6. The wider ledger remains 11 open / 23 source-scoped closures. This slice addresses a concrete completion/context weakness; it does not close the broader gates.

Evidence: `artifacts/maintenance/harness-affected-source-retention-20261015/manifest.json`.
