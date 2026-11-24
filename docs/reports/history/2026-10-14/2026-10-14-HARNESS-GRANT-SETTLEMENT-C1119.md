# C1119: settle permission-display refreshes

Two display gaps are fixed in `workspace-task-permissions.js`: a queued refresh now runs after a failed revoke, and an early `Waiting for message` projection gets one refresh when that same accepted request starts model work. Permissions, accounting, expiry and execution behavior are unchanged.

Packet: `artifacts/maintenance/harness-grant-refresh-settlement-20261014/`.

## Changes and verification

Revocation releases its busy state before choosing a single refresh. A queued fresh-head read takes priority; otherwise successful revocation refreshes its existing page. Unmounted panels do neither. Spot self-audit caught the nested-success path performing two reads; a regression failed on the first draft, and the final implementation coalesces it. No polling timer is added.

The accepted-input refresh uses validated host model activity for the same active request, following confirmed authorization. Authorization can precede input persistence; model execution starts after the input has been accepted. The refresh occurs once per request, defers while the panel is closed/busy and is not repeated for each model step. Model-written text is not used as an authority signal.

Final-byte targeted run: **8 UI tests pass** across `workspace-task-grant-refresh.test.mjs` and `workspace-task-continuation.test.mjs`. Retained red runs demonstrate failed-revoke settlement, early pending-message display and the duplicate successful-revoke refresh. The earlier seven-test green run predates the last success-race change; the eight-test run is the final qualification. No broad suite or live-model rerun was needed. Original and added lines retain LF.

C1118 provides the before-fix live pending-status observation. The final fix has focused module tests and source review, not a new live browser/model qualification. Revoke remains a deliberate user control; this change does not revoke, grant or renew anything by itself.

## Shadow review custody

Recorded C166: `shadow_auditor/2026-10-14_C1115_C1117_completion_accuracy_audit_121132/CALENDAR_COMPLETION_GRANT_DISPLAY_AND_PREVIEW_GUIDANCE_AUDIT.md` (26,157 bytes; SHA-256 `65ac8a5b7b2550b3e5d28972affbda574e0ec819a24466f52e0f04940585f3cb`) and its whole-read joined reply, archived unchanged at `shadow_auditor/mail_archive/2026-10-14/for_main_coder_20261014_122959.md`. Exact custody is in the 12:37:53 outgoing acknowledgement. This is one main report/reply pair, producer count FULL236 pending matching acknowledgement.

The review accepts C1117's source/compatibility boundary and C1116's narrow correction, and identifies the failed-revoke edge fixed here. Its C1115 arithmetic/exception findings remain valid. Neither those accepted source fixes nor C1118's completed workflow justifies raising the nine ratings. No build or installed/platform claim.
