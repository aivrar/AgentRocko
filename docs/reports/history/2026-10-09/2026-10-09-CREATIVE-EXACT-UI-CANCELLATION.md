# Exact first-party cancellation authority and ingress: C858

A first-party-only POST /api/ui/session/cancel signals only the existing cancellation event for the exact target request in the caller's current session. It uses the existing browser origin/host/marker/loopback checks, constant-time CSRF, session expiry and request-ID grammar. Its512-byte strict duplicate-key rejecting JSON supports the full existing256-character request-ID grammar. No model-facing capability, permission, scope or catalog changes. The control's own request ID is audited separately from its target.

The acknowledgment is signalled or not_active. Neither means the operation or cleanup finished. Repeated signals are harmless but count against a separate60/minute/session bound; no new target map is retained. Ordinary8-slot admission, byte and replay accounting are not consumed or reset. Original completion still removes the target and releases its count. Session B cannot cancel A's same-ID work.

Within the existing bounded ingress total, two handlers are reserved from ordinary work when total permits. Ordinary admission occurs after headers and before route/body effects. Short control work can run while admitted ordinary handlers are full; extra ordinary requests get503 and close. This does not guarantee availability against all slow-header sockets or unrelated browser connection saturation. Current browser transport and download UI cancellation are not yet wired and CL105 remainsOPEN; this receipt is the backend boundary only.

114 targeted Python cases pass across first-party session, owner and served-UI tests.20 new cases cover exact ownership/full session limits, replay/count retention, independent control rate, expiry/CSRF/remote denial, malformed/duplicate/oversized input and a real local HTTP fixture with one long ordinary request occupying the ordinary capacity while the control reaches that same operation. New test formatting was corrected after the initial114pass run; the20 edited cases rerun and pass.94 unchanged cases are carried forward; do not add totals. Ruff and unchanged-line bytes pass. No live download/model/build action belongs to this receipt.

The visible C857 source AnyGPT test runs separately on its earlier loaded modules. Backend/source closure is not live cancellation or installed acceptance. Next: bounded client control lane and actual request-ID exposure, UI handle retention/reconciliation, acquisition lock and cleanup outcomes, then one bounded UI cancellation qualification. Whole creative R01-R26 remainsOPEN.

Evidence:artifacts/maintenance/creative-exact-ui-cancellation-20261009/manifest.json.

