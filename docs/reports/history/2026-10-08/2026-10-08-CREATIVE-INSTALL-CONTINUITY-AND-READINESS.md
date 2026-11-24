# C770: installation continuity and accurate engine readiness failures

The three immediate C769 follow-ups were addressed without another model download or generation. The full 26-row creative checklist remains open; this is a reliability slice supporting the next engine tests.

## Changes

- ACE prerequisite reads that fail before any private generation effect now produce rejected / `omni.prerequisites_unavailable`, release the reserved result slot and give an actionable, sanitized message. Actual inference/protocol failures after an effect remain indeterminate. Exact replay does not call the worker again.
- The Models Install UI keeps the original operation ID and plan digest across navigation and tab reload, with no saved confirmation, license acceptance or executable review. A lost response clears approval. A finite read-only status query checks the original durable journal. Completed/rolled-back results clear uncertainty; unknown results do not authorize another mutation. Recovery is an explicit user action only when the observed journal requires it.
- Installation completion belongs to the overall Install summary, not whichever unrelated package is selected. The browser check exposed and corrected that presentation error. Session storage denial falls back to bounded in-memory identity; it cannot resurrect an already-reconciled installation during navigation. Full reload persistence cannot be guaranteed when the browser refuses storage.
- Cold CAS import now checks exact expected SHA/size while copying; projection copying hashes its own stream. This removes the standalone source pre-hash and post-copy reread. All five full tree verification barriers, exact modes/shapes/digests and recovery checks remain. This reduces logical byte work; no large-pack wall-time improvement was measured.

## Self-audit and verification

A proposed transaction-local timestamp cache was rejected. On actual Linux, a rapid same-size edit with restored mtime could pass that cache. The entire cache and its Windows stat changes were removed; the failed prototype/logs are retained as rejected work. Final tests explicitly require all five full reads, another fresh recovery read, and rejection of altered contents, replacement inodes, missing/extra files, modes, links and corrupt streaming imports. This is why an apparent performance improvement was not shipped.

Targeted results:

- ACE prerequisites/application: 42 passing Windows cases, including four old-code failures and the post-effect indeterminate control.
- Components: the relevant final Windows runs pass; 26 cases in the final pack/status/integrity run, with two POSIX-only skips. Related transaction and application cases passed in the preceding combined run; its one new negative-case expectation failure was corrected and rerun in that final 26. These overlapping runs are not added together.
- Actual Linux: all 43 pack/transaction/status/integrity cases pass, no skips. Existing runner packages were temporarily copied and removed; no download or installation.
- UI/client: all 28 final cases pass, including hidden/disposed panels, restored tab identity, unknown status, fresh approval, storage denial, exact read identity and malformed progress refusal.
- Two published-contract regeneration/identity cases pass; lint clean. No routing policy, published schema, tool catalog, dependencies or permissions changed.

One old transaction test still expected vanilla vLLM 0.28.0 after the catalog moved to 0.28.0+agentrocko.1. It now asserts the exact reviewed catalog target. An incomplete editing-script run, an initial negative-test exception mismatch, an incorrect Linux Python path, and a diagnostic shell quoting mistake are retained as operator mistakes, not product passes. Final unchanged source lines preserve their original byte endings; the mechanical ending restoration did not change normalized source behavior.

## Visible UI check

Using AR's BrowserControlRuntime with one visible Edge at a time, the operator restored only the two browser-tab identifiers from C769's real completed MOSS installation. The UI queried the live read-only status and displayed completion in the overall Install summary. This deliberately seeded recovery check is not a newly interrupted native installation and is not an autonomous model run. No install/download/recovery mutation was dispatched.

The exact transaction is `tx-7e397e9968584dbb972efe5127b04ebf`, operation `components-pack-install-a930391b-2541-4d3e-8f22-d9b9da28c5eb`; the final API result reports completed, one of one steps verified. The served final app.js SHA matches current source. Screenshots were inspected. The intermediate UI server snapshot still served earlier JavaScript; its hash exposed that, and a normal source restart loaded the final display fix. No application packaging or installed replacement occurred.

Final owned browser cleanup reports zero remaining workers, resources and cleanup tasks. The source app intentionally remains running for the next engine batch. No GPU model was loaded. The prior source process and intermediate replacement exited through exact-PID/launcher-verified SIGTERM.

Shadow report 193458 and its complete linked report were read and archived with exact hashes. Its 50 assertions are independent and not added to our counts. The rejected timestamp cache was disclosed in outgoing mail. Further mail is handled at subsequent milestones.

Next: resume R06-R11's remaining affordable engines, understanding modes and controlled placement/offload checks; preserve the already qualified MOSS output. Installed/fresh-machine gates and the remaining orchestration, full-product, caption/listening and skill checks are still open.

Evidence: `artifacts/maintenance/creative-install-readiness-20261008/manifest.json`. Helpers are one-time records; do not rerun effect/launcher scripts.

