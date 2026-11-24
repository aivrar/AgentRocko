# C985: delegated inference keeps its own worker admission

The S5 research continuation failed before its Sol review reached the provider. C984 preserved the failure as a resource-admission error. This follow-up corrects a reproduced cause: a model-mediated inference call was asking for a second foreground allocation while its parent already held that allocation.

## Source change and boundary

`harness_application_services.py` now selects the worker resource profile only when its host-created application context identifies a mediated call. The HTTP/tool payload cannot select this profile. `model_harness_runtime.py` records that choice before dispatch and acquires a fresh bounded lease through the existing resource governor. It never borrows, releases or enlarges its parent's lease. Busy worker capacity still refuses the request before any model call. Ordinary manual requests retain their foreground profile and their original request hashes.

Both explicit-route and default-route completed requests return their existing saved result before considering the new admission profile. Changed requests still fail identity checks. No API, tool catalog, routing policy, permission or Full auto grant changes. Direct inference still has its existing approval requirement.

## Verification and self-audit

- The original nested-admission reproduction failed on the earlier source for both normal and streaming calls.
- Final focused run: **38 passed in 9.28 seconds**, covering the new admission tests, resource feedback, application services, endpoint inference and runtime output limits. These are one run, not added to overlapping earlier totals.
- Cases cover real governor admission, fully occupied worker capacity, no provider invocation on refusal, parent lease preservation, child lease release, explicit/default-route replay, changed replay rejection and refusal of a caller-supplied resource profile.
- Self-audit found and corrected a default-route replay regression in the first draft. Its new regression failed before that correction. Both failed and passing logs are retained.
- Final Ruff check passes. Unchanged source lines retain their original endings. No build, package, install or activation.

Evidence and exact file identities are in `artifacts/maintenance/harness-swarms-20261012/checkpoint-C985/manifest.json`. The correction is source-tested. The currently running source server started on C984, so the ongoing H2f NInfer trial does **not** live-qualify these new branches. A later source restart is required to exercise them.

## Autonomy target and remaining work

The user reaffirmed one-request completion with steering. The current H2f trial measures local implementation, exact tests, an independent review and automatic final delivery from one visible UI Send. Operator setup, model loading and bounded grants are disclosed. It is still running when this source receipt is sealed.

Useful concurrency, task-list repair/steering, autonomous research completion, reduced instruction overhead and further prepared model lanes remain open. This correction removes one demonstrated obstacle; it does not by itself prove those broader capabilities.
