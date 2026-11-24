# C531: expired production resume and exact transition undo

Two tracked creative reliability findings are fixed in source before one combined restart.

## PR-R01: fresh owner work after expiry

Explicit `resume` now checks the saved producer enrollment synchronously. A still-valid root is retained unchanged. For an expired root, the existing enrollment resolver must prove a distinct, currently active canonical owner message with its own valid Full auto grant and exact live resource lease before a replacement intent is saved. Guided, unbound, other-owner, revoked or stopped old authority cannot silently renew this path. Existing explicit cancel/fresh-resume behavior remains available.

The producer's existing inactive admission and revision checks remain. Old deadlines, grants, automatic-turn counters, reservations, child IDs, media and receipts are not reset or overwritten. Background notifications and restarted workers keep their original expiry checks. A replacement cannot bypass saved failed/uncertain render recovery, the render-attempt cap or current review approval.

A composed regression failed before the fix: a fresh owner request still retained the expired root and paused before work. It now selects a new root and returns to review with the saved project; the old root is byte-value unchanged. The paired live-root case proves no renewal while valid. Added current-source checks refuse a fresh Guided task, a missing live origin and another owner without changing saved production/root state. Existing cancellation/replacement settlement and live-signal fences remain covered.

## TP-F01: ID-selected transition undo

An update that adds an optional field now returns an inverse removing that field, rather than writing `null`. The native ID path accepts validated `remove_fields`, refuses identity removal and overlap with the patch, and keeps collection ordering. Both legacy transitions and transition pairs pass exact undo/redo against the real project authority. The endpoint-selected path remains unchanged. Current project validation, revisions, idempotency and permissions still govern every edit.

## Verification and qualification

- Before: two native undo regressions and the expired-root composed regression failed; the valid-root control passed.
- Final source: **55 cases passed** across producer/reliability/stage/transition files. After adding five boundary cases, a focused **7-case run passed**, including two overlaps: **60 distinct cases**, not 62. No production code changed between those runs.
- Ruff is clean. Matched unchanged lines retain their exact endings. Authority, enrollment journal/origin, examples and pyproject fingerprints match their previous receipts. No policy, tool catalog, API schema or dependency change.
- Source verified, not a live expiry/crash qualification. The completed C529 draft and its historical failures are untouched. No app build, installation, activation, model call or media regeneration for these fixes.

Evidence: `artifacts/maintenance/creative-production-resume-and-transition-undo-20261006/manifest.json`. Next: one source-only restart for C530/C531, then a bounded fresh UI production using existing image/music assets. Independent perceptual review, current draft loudness finishing, skill reuse and other creative engine/resource modes remain open.
