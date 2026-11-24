# C1086: exact-source local workers and bounded comparison

The serial assignment passed all eleven cases and independent Sol 6.1 review. The parallel assignment returned ten correct cases; Sol correctly rejected the remaining answer. **No accepted speedup is claimed.** The experiment ended without repair or repeated attempts.

## What actually ran

Two existing Python helpers were supplied in full to Qwen3.8-27B workers using the existing evidence-only analysis phase, with no worker tools. Sol independently read both exact workspace files. The operator created both plans and used normal public `run_workflow` requests. This tests supplied-source reasoning, not source discovery, autonomous planning or coding.

The frozen oracle has five chunking cases and six Retry-After cases, including booleans, a Unicode digit, naive dates and fractional-second rounding. Both graphs use identical assignments, budgets and sources, differing only in IDs and worker concurrency. The unchanged stock Q4_K_M model uses two 32K slots; reply ceilings are 2,048 for workers and 3,072 for review. There are no repair rounds.

| Result | Serial | Parallel |
|---|---:|---:|
| Exact cases | 11/11 | 10/11 |
| Independent verdict | Approved | Rejected |
| Worker call envelope | 15.19 s | 7.02 s |
| Worker call overlap | 0 s | 6.42 s |
| Observed workflow completion | 81.02 s | 48.55 s |
| Local calls / reviewer calls | 2 / 2 | 2 / 2 |
| Reviewer full source reads | 2 | 2 |

The parallel worker returned `[["ab"],["c"]]` instead of `[["a","b"],["c"]]`. Review identified precisely that mistake; the blocked original is preserved. A single pair cannot establish that concurrency caused the error. The serial-first order also prevents a fair general cache/performance claim.

Compared with C1080, supplying source eliminated the observed rereading loop in this attempt. It does not establish general worker reliability. Most end-to-end time still lies outside the short local calls, including independent CLI review.

## Engine observations and cold loading

Four C1082 response observations now have live evidence, tied to the exact request IDs and response hashes. They report 1,442–1,649 prompt tokens, 37–113 generated tokens, and zero cached prompt tokens. Engine prefill/decode timings are optional engine-reported observations, not independently measured phases or durable invocation receipts. Zero reported cache is not proof of the cause of performance.

The separate cold-load plan took 228.95 seconds; load took 226.01 seconds. Neither is included in workflow times. This experiment did not optimize loading.

## Setup, UI and evidence limits

- Initial worker creation encountered the unloaded route and was resumed after readiness; no model call was spent.
- The test probe, then the server, refused a full-source context-preview URL over 4,096 bytes. The public HTTP adapter supports a separate larger query, but the outer transport does not. No preview is claimed. Normal workflow creation retained its validation; nothing bypassed service authority. This is the next concrete correction.
- Baseline export initially mishandled SQLite bytes; the corrected exporter verified every previous row and saved only new events. All attempts are disclosed in `setup-corrections.json`.
- The first screenshot showed the workflow selector before the detail was opened. The parallel detail was subsequently opened and visually verified as blocked with resources clear. An attempted serial view under the parallel owner was correctly refused for identity mismatch. This packet does not claim a continuous visible task-detail view or a successful serial-detail screenshot.
- An immediate post-shutdown check observed the source process finishing its exit, with port closed and all resource counts zero. The check after process exit confirms no owned model/app process, browser worker or active broker lease. The early observation remains saved.

No production code, routing policy, tool catalog, installed app, dependency or model changed. No build, download or unrelated process stop occurred. Existing portable credentials were used in place. The two small experiment copies remain in isolated test state as retained evidence.

## Integrity and next work

The compact export proves 10,728 earlier events across 656 streams unchanged, validates all chains, and captures 155 new events plus 23 exact referenced artifacts. The oracle predates inference. Source pins remain exact; final model and browser cleanup is verified. No unchanged unit suite was rerun for this evidence-only experiment.

Packet: `artifacts/maintenance/harness-supplied-source-comparison-20261013/`; start with `qualification.json`, `self-audit.json`, `engine-observations.json`, `code-export/receipt.json`, and `setup-corrections.json`. C146/C147 audit pairs were read and archived; their acknowledgments are included.

Continue with the bounded preview-transport correction and targeted tests. Keep this model pair closed; do not repeat it merely to obtain a faster accepted score. Broader autonomy, learning and cross-machine qualifications remain in the active roadmap.
