# C1105: isolate optional failed-summary context from result delivery

An unavailable optional chat note no longer stops delivery for other workflows. This follows the shadow auditor's SA-WORKFLOW-FAILED-SUMMARY-RECEIPT-DISPATCH-HALT-01 finding on C1104.

The original model failure and exact accepted workflow results remain canonical. An I/O error, database busy response, session lease conflict or explicit receipt-size overflow records a terminal failed reply with a result-context-unavailable/too-large reason. It does not retry a model or claim the note exists. Missing optional context is not automatically retried after this terminal record. Existing UI result links remain available.

Invalid owner/source/identity records still use existing per-workflow quarantine. Unknown errors still propagate. The mandatory terminal journal update remains outside the optional guard; this change does not disguise damaged delivery authority as success.

## Verification

- Final targeted run: 16 passed in 46.02 seconds (new dispatcher isolation, exact failed-summary receipts and existing delivery health tests).
- The new cases run a real background dispatcher with two independent completed workflows and inject I/O/busy failures at the actual chat note append. The other workflow delivers, the first model runs once and no false completed response is recorded. An identity fault is quarantined and later reconciled without rerunning the model.
- The size case injects the explicit optional size error; it verifies classification and isolation, not an actual valid oversized receipt.
- The I/O case fails against the saved C1104 implementation in an isolated interpreter. No production source was swapped back. The old dispatcher stops, so the unrelated completion does not arrive within the bounded assertion.
- Selected lint, AST, original/final hashes, C1104 hash continuity and unchanged-line ending preservation pass. No routing policy, catalog, grants or UI code changed.

Source-only fix. A separate one-call portable Sol 6.1 diagnostic is starting before any expensive local worker load; its results are not claimed by this receipt. No app distro build or installed qualification. The prior lead timeout cause and useful four-way concurrency remain unproven until the retry.

Evidence: `artifacts/maintenance/harness-result-receipt-isolation-20261013/manifest.json`. The complete auditor letter and report were read, hash acknowledged and the incoming letter archived. Unrelated creative findings remain lower-priority backlog.
