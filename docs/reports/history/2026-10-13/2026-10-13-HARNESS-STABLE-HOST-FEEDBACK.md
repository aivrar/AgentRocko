# C1059: stable host feedback and preserved replay

New mediated runs keep constant host guidance before changing turn/count/time feedback. Both remain in the same trusted system message, so strict one-system-message templates still work. The saved feedback version is now 4; versions 1–3 retain their exact text and placement. No limits, permissions, tool catalogs, routes, context versions or provider configuration changed. The workflow capacity preview uses the same current feedback version as execution.

This is a small prefix improvement, not a cache redesign. In a two-call scripted-provider fixture, the actual HTTP request's common byte prefix grows from **135 to 1,329 bytes**. Total request sizes are unchanged: 1,862 and 2,204 bytes. That establishes 1,194 additional stable bytes in this fixture, not token savings, cache hits, reduced latency or improved model quality. Changing feedback still precedes conversation history; the broader early-prefix concern remains partially open.

## Verification and corrections

- 151 distinct targeted cases pass across the final relevant runs: strict templates, exact tool effects, replay, interrupted process recovery, archived context, turn/deadline bounds, Full-auto approval/cancellation and workflow capacity. This is not a claim that one combined 151-case run occurred. `final-selected-cases.log` inventories the cases; each run's log is retained.
- 48 frozen pre-change notes remain byte-identical across old feedback/context versions, owner/worker conditions and first/final turns. Version-4 notes contain exactly the same whitespace-delimited words as version 3 in the checked conditions; only order changes. Real runner tests retain user/assistant/tool roles, enforce answer-only final turns and replay without another model call or effect.
- Two new regressions fail before the change. The wire-prefix regression shows the old 135-byte boundary, rather than merely checking a version number.
- Four preview tests initially failed because I put their temporary experiment state inside the source checkout. Re-running just those four with external temporary state passes; the product's source/storage separation was correct.
- Seven Full-auto cases also failed on both exact pre-change production files. Their scripted model called undiscovered optional tools after C1051. Two test functions now advertise their already-authorized fixture tools as recent preferences; the real authorization, approval, budget and replay paths remain. All 25 cases in that file pass. The first baseline attempt loaded only one of the paired old files and failed during import; it is not a product reproduction.
- One existing test expected the old feedback version, and another expected the old counter position. Both retain their role/limit checks with the new format. Final lint passes, unchanged lines retain their endings, and `pyproject.toml` is untouched.

Eight changed/new source and test files are itemized with preimages and hashes in `source-changes.json`. No app build, installation, real model call or browser launch occurred in this source slice. New-model behavior and cache performance remain unqualified.

## Other boundaries checked

C124's whole incoming letter/report were previously read and archived. Its acknowledgement is sealed here: the C1057 owner-list client composition is confirmed, with no new defect. C1058 remains an operator-assisted, source-checked correction; the original independent review remains blocked.

The remaining Camoufox implicit-modal gap is still open. Windows has Camoufox 0.4.11, outside AR's qualified 0.5 line, with an executable present. The installed Playwright 1.58.0 exposes no `Page.accessibility` API. A DOM-only scan cannot establish native top-modal identity through closed shadow roots or stacked dialogs. No browser code, package, download or fallback guessing was introduced. Chromium's existing qualified guards remain intact.

Automatic approval review rejected removal of this slice's owned temporary test folders with **“blocked by policy”**, without further detail. No deletion command executed and no alternative deletion was attempted. The retained scratch state is not part of the sealed evidence manifest. It does not contain a running app or loaded model.

## Continue from here

Active roadmap: `docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md`.

Use the next justified ordinary task to observe new feedback behavior; do not load a large model solely to claim a speedup from this small reorder. The substantive open priorities remain reliable autonomous result delivery, local answer/review quality, accepted-work concurrency comparisons, earned skill benefit, and the qualified non-Chromium boundary. Do not rerun the blocked C1053 workers or reinterpret the assisted C1058 correction as independent approval.

Evidence: `artifacts/maintenance/harness-stable-host-cue-20261013/`.
