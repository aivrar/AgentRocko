# C1209: avoid replaying artifacts for settled result deliveries

The delivery scan now reads and validates the saved delivery receipt first. If delivery is irreversibly delivered, failed, cancelled, blocked or indeterminate, it skips reconstruction of that workflow's configuration and round artifacts. It rereads the receipt on every scan; nothing is cached as permanently healthy.

This addresses a concrete part of `SA-WORKFLOW-TERMINAL-HISTORY-RESCAN-01`. It does not close the whole finding: the separate runtime eligibility/integrity scan is unchanged, and there is no new live latency measurement or rating increase.

## Change and boundaries

- Production: `src/agent_rocko/workflow_completion_delivery.py`, only `_scan` changes.
- Regression coverage: `tests/foundation/test_settled_workflow_delivery_scan.py`, seven cases.
- Missing or nonterminal receipts still require the workflow read. Missing configuration and repeat-parent exclusions remain. Pending work stays bounded at 32.
- A corrupted receipt is freshly detected and isolated without hiding a healthy sibling. A newly reserved workflow remains discoverable after an older one settles.
- Recoverable `cleanup_required` remains nonterminal, including artifact validation and normal successful delivery after repair.
- The existing journal forbids reopening a terminal delivery. Separate runtime checks still validate completed workflow artifacts. No policy, catalog, permission, schema, deadline or model configuration changes.
- Intentional behavior: this delivery scan no longer continuously revalidates old workflow artifacts after a valid terminal delivery receipt. Direct workflow/runtime integrity paths remain authoritative for those artifacts.

## Verification and self-audit

The final six-file targeted run passed **53 tests in 162.53 seconds**. The runner recorded and rechecked the exact final source and test fingerprints. An AST comparison confirms no production method outside `_scan` changed, and unchanged lines retain their exact bytes.

The first old-source run had six failures and one pass. Five failures reproduce needless artifact reads, one for each terminal state. The sixth was my supporting-test mistake: a scan alone does not clear a diagnostic originating in the wider delivery path. I corrected that test to exercise actual canonical delivery before checking that diagnostic; the changed case then passed on the original source. These are five demonstrated old-code regression failures, not six product defects.

No models, app, browser, WSL, build, installation or activation ran for this change. The previous accepted UI exercise is not repeated. The final suite also covers delivery health, journal state, contention and the separate terminal runtime integrity path.

## C221 review intake and clarification

The complete C221 shadow report and mail are retained under this packet's `shadow-intake`, with their identities in `shadow-c221-intake.json`; the mail was archived after reading. The auditor found no defect in C1208's accepted correction.

For precision, the earlier shorthand “unprojected estimate” should be read as: **the saved 32K-budget projected request, retaining all ten messages, was compared against 16K/32K fit limits. A separate 16K-budget reprojection remains untested.** This is an additive clarification; no sealed report, result or audit is edited.

## Evidence and remaining work

Packet: `artifacts/maintenance/harness-settled-delivery-scan-20261015/`. It retains the original source, final source, diff, before/final logs, exact test receipts, self-audit and shadow intake. Temporary pytest folders are listed separately and excluded from evidence membership. Automatic approval review rejected their removal as “blocked by policy” without a detailed reason; they remain on disk. The logs and final-source evidence are retained regardless.

Continue with the remaining observed harness efficiency and autonomy boundaries. C1208's narrow correction is accepted; both older full-report workflows remain blocked history. Do not repeat accepted work, broaden into unrelated cleanup, or claim the whole harness is 10/10 from this source-only change.
