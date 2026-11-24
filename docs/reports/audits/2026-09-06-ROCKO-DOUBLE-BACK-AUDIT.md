# Agent Rocko latest-code double-back audit

September 6, 2026. Requested scope: audit the latest code written by Rocko and
repair bugs. This is a bounded regression audit of the recent implementation,
not completion of the four-donor creative/UI campaign.

## Scope and provenance

Reviewed the exact before/after sources for 21 recorded repair batches across
20 files. The inventory verifies each latest receipt against workspace bytes;
it does not treat unrelated pre-existing Git modifications as today's work.
Evidence: `artifacts/qa/rocko-double-back-20260906/inventory.json` and its 20 diffs.

The reviewed areas include native CLI process/cancellation/reasoning handling,
complete Codex package extraction and size limits, routing and retained capsule
recovery, reviewer contracts, chat progress/context, self-build read/patch/plan
transport, narrow UI layout and approval feedback, and Linux runtime packages.

Also reviewed the recorded compatibility edits for all 11 currently installed
Rocko creative forks, including the successive Parler repairs. Verified every
hashed distribution RECORD entry in the retained creative candidate: 3,333
files match and `pip check` passes. No creative package was changed or installed
during this double-back. Candidate integrity is separate from engine feature
qualification and managed activation.

## Bugs repaired

| Finding | Reproduction and correction |
| --- | --- |
| Accepted chat could remain stuck awaiting a reply after context preparation failed. | A bounded context-capacity regression reproduced failure before provider dispatch without a terminal receipt. Rocko moved post-acceptance context, routing and request preparation inside the durable failed-turn boundary. A subsequent new request can run once context fits; the old identity remains terminal. No context deletion, automatic compaction or automatic replay was added. |
| Unexpected activity callback failures also stranded chat. | Both running and completed callback failures reproduced missing failed-turn receipts. Ordinary exceptions now use the existing failure transition, preserving the original exception and releasing route activity. |
| The first proposed error-boundary repair could misclassify an uncertain paused attempt. | External regression testing caught paused routing mismatch being marked failed. Rocko corrected the proposal with an explicit `IndeterminateModelAttempt` rethrow. Pause, cancellation, completed replay and the final completion commit retain their distinct behavior. This regression was caught before installation. |
| Excessively nested reviewer JSON escaped normal validation. | A 20,001-character nested value raised `RecursionError` instead of the expected validation exception. Rocko catches it at JSON decoding and returns the existing `ValueError` path. Strict fields, exact artifact citations, duplicate/nonfinite checks and verdict consistency remain enforced. |
| The self-build source reader checked the path but not the opened file. | A file substituted between validation and open could bypass the checked identity/type; a FIFO could block before the byte bound. Rocko uses standard `os.open`/`fstat`/`fdopen`, nonblocking/no-follow flags where available, regular-file and device/inode checks, and explicit closure on rejection. Existing scope, size and final expected SHA checks remain. Linux tests exercised real regular-file, FIFO and symlink substitutions within temporary fixtures. |

Production edits are confined to `model_harness_runtime.py`,
`reviewer_contract.py` and `self_build_workspace.py`.

## Authorship and independent review

Actual AR chat authored both production repair replies using Codex CLI's
configured default. External Codex diagnosed, wrote regressions, reviewed and
applied the exact returned replacements. Receipts explicitly identify an
external bootstrap; no sealed release or guardian promotion is claimed.

Author receipts in `artifacts/qa/harness-reliability-20260905/`:

- `doubleback-harness-repair-bootstrap-receipt.json` (67.95-second author call).
- `doubleback-reader-repair-bootstrap-receipt.json` (129.593-second author call).

Actual AR operation `doubleback-core-review-01` then ran a Codex CLI worker and
independent Grok 4.6 xhigh reviewer against the exact final source. Both completed
in 175.07 seconds total, with no failed, indeterminate, backpressured or cleanup
error workloads. The reviewer approved with no blocking findings and cited the
exact worker artifact `c5445fb6bbb0c46ef61e3c2d7d98423251cf2d34b28cb0316e256b39dd781751`.
Both model inspections correctly distinguished externally reported tests from
tests they had run themselves. Full inputs, hashes, output pages and verdict
are retained under the new audit QA directory.

## Verification

- Changed runtime/reviewer/workspace suites: **78 passed** in 16.63 seconds.
- Broader native CLI, routing, recursive orchestration, self-build mediation,
  component extraction/transaction and context suites: **246 passed, 3 skipped**
  in 271.79 seconds. Warnings came from inspected retained upstream creative
  sources; no test failure was hidden.
- Conversation/orchestrator/workspace/Canvas UI suites: **32 passed**.
- Ruff on all three production files and their regression test files: passed.
- Linux CPython 3.14.7 standalone checks: **7 passed**, including real descriptor
  substitution, handle closure and deeply nested JSON. The full pytest attempt
  could not start because the live runtime has no pytest installed; this is
  recorded in `linux-regressions.json`, not reported as a test pass. No live
  dependency was installed to accommodate QA.
- Creative candidate: **11 distributions / 3,333 hashed files verified**;
  dependency consistency passed in 12.928 seconds. CPU concurrency was bounded
  and no model import or download was needed for this integrity check.

## Installed and native continuation

All three repaired production files are installed through the normal launcher.
`installed-source.json` verifies **52 workspace/source/site-package hashes across
the 20 audited files**, including the exact final independently reviewed bytes.
The normal launch used profile `codex-grok`, wrapper PID 21752 and launcher PID
9808, starting `2026-09-06T09:26:37.3172916Z`. Static UI availability was first
observed 147.1 seconds after launch; that observation is an upper bound, not a
precise instrumented startup-duration measurement.

A new actual Harness Builder chat completed in 36.768 seconds through Codex CLI
after restart. The final native screenshot shows the full dark 1441-by-901 Chat
surface, no horizontal overflow, no dialogs and an empty composer. Final broker
revision 132 has **zero active leases, processes, activities or required cleanup**.
The DOM read took 17.748 ms and resource API read 868.764 ms in that observation.
No viewport emulation was used. The user remains on the original main Chat page.

The post-startup Welcome screenshot caught a Settings read timeout. Its existing
Retry Settings control recovered with HTTP 200 in 0.317 seconds, without changing
preferences. Both failure and recovery screenshots are retained. This verifies
the existing recovery control; it does not repair the five-second startup read
budget or establish the cause of the initial delay. Startup/read performance
remains a tracked gap. Main Chat's old raw JSON wall is also still visible and
remains a presentation gap rather than being reported as polished UI.

Final evidence: `native-final.json/.png`, `settings-retry.json/.png`,
`startup-settings-timeout.json/.png`, `installed-source.json`,
`review-verified.json` and the launch receipts in the new audit QA directory.
The normal chat result is
`artifacts/qa/harness-reliability-20260905/doubleback-installed-chat-smoke-api.json`.
No model, library probe, test, review or installation task from this audit remains
running. The app is open and idle; the creative candidate remains unpromoted.

## Remaining boundaries

The new chat failure transition makes failure recoverable; it does not create
automatic context checkpointing. Full unsupervised self-build, reviewed portable
promotion, ACE compatibility, creative component activation, pretrained/GPU
qualification, and broader video/browser/Canvas/UI parity remain separate work.

Optional donor extras are not equivalent to the tested base libraries. F5's
legacy UI extra and Chatterbox's donor web UI still carry pins incompatible with
the current shared candidate graph; they were not part of the passing base
installation. Parler's advanced/static-cache, training and pretrained modes are
not qualified by the prior tiny conditional/causal generation checks. MOSS's
installed descriptor still requires its separately verified source checkout.
The main Chat's historical raw-JSON presentation and startup delay remain known
UI/efficiency gaps. No claim of all-library or complete donor-port success is made.
