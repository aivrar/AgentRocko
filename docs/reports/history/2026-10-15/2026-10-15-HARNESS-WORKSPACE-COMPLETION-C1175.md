# C1175: retain exact workspace guidance after workflow completion

C1174 accepted implementation but its lead guessed a test command and proposed a broad, approval-requiring workflow action. Completion notifications restored Full auto guidance, but omitted the original exact workspace permission card. This change restores that card for new workspace completion notifications. It neither approves the proposed wrong command nor makes broad management actions automatic.

The projection checks the canonical completion, owner, reserved notification turn, original user event/hash/session, and exact grant binding before displaying immutable original options. It explicitly distinguishes original ceilings from remaining attempts, gives the existing typed create_workflow/run names, and tells the lead to preserve completed files and use the exact authorized command. Actual effect checks are unchanged: expiry, revocation, copy state, exact command matching and spent attempts still apply. No grants or budgets are created or renewed.

Accepted contexts return at their existing exact hash before new text is appended, including the previous C1172 synthesis text. New accepted cards remain exact after revocation/expiry because they include no mutable counters or current-copy lookup. Both routing character and UTF-8 notification limits bound the optional card. Oversize cards are omitted whole rather than truncating commands. No catalog, routing policy, role, model-specific behavior or dependency changed.

## Verification and self-audit

- New regression failed before the production change on missing original workspace guidance. An initial test setup mistakenly used an in-repository temp path; the existing outside-source rule refused it. Corrected external temp setup reproduced the intended failure before editing. Both logs retained.
- One focused batch: 77 passed, 2 failed on final production bytes. Both failures were stale expectations in the existing notification budget test: it assumed the execution card followed the C1172 final-response paragraph. Replacing only the runtime method with the saved pre-C1175 method reproduced both failures unchanged.
- Corrected that test to measure the actual pre-synthesis boundary. Its final three cases passed. Across the selected files, **79 distinct cases now pass**; this is not a claim that one 79-case run was green. All production bytes stayed unchanged between the two final runs. Source fingerprints/commands/times are recorded in both receipts.
- Eight new cases cover exact command/copy projection without spending, wrong owner/request, missing grant, exact new/old accepted contexts after revoke/expiry, and both size bounds. Existing workspace authorization/continuation and notification tests cover actual effects, counters and replay.

This is guidance restoration, not proof the model will select the correct next tool. No app/model/browser ran in this source slice. The next UI qualification will explicitly continue preserved C1174 code to perform its missing verification, without rerunning authors. It is assisted continuation, not retroactive autonomous success. Ratings remain unchanged.

Evidence: artifacts/maintenance/harness-workspace-completion-context-20261015. The source diff/originals/final bytes, before-regression, old-budget reproduction and final test receipts are sealed with this report. No app distro build/install/activation.
