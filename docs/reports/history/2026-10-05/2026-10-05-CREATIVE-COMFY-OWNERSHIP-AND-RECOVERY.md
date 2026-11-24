# C506: Comfy ownership, recovery and admission

The shadow audit's AR-C01, AR-C02, AR-C10 and AR-C11 are fixed in source.

- Every job-specific mutation checks the actor's ownership or a human's explicit
  capsule read/control grants. Mixed-owner batches are rejected before effects.
  Shared history does not grant control; private prompt and generation fences remain.
- A known prompt with a temporarily indeterminate observation can later reconcile
  the same generation, collect its completed media once and retain its identity.
  Unknown submissions still cannot silently retry; replacement generations cannot
  supply the old job's output.
- Both raw and symbolic submissions propagate cancellation/deadline checks through
  schema/stats/resource/input preflight to immediately before the upstream submit.
  A pre-submit stop releases admitted capacity and never claims an upstream prompt.
- New symbolic submissions retain the bounded exact plan-request fingerprint.
  Exact replay can return durable truth without an engine or schema call. Changed
  requests/owners/idempotency keys conflict. Omni bridge permission is rechecked.
  Legacy jobs without this proof retain their previous compilation behavior.
- Wait range validation precedes job lookup, preserving the existing 400 response
  for malformed bounds without making a private HTTP call.

## Verification and self-audit

103 distinct targeted cases passed across final-code logs. The first broad run
retains the validation-order failure and the known analysis baseline failure.
The next run passed 97 cases but exposed a frozen-mapping serialization error in
the new fingerprint helper. That was corrected using the platform's thaw helper;
21 relevant cases then passed. The new stopped-instance fixture initially used
the wrong expected graph; after correcting only that fixture, its final case
passes and a valid old-binding reproduction fails at the stopped-engine lookup.
Successful unrelated cases were not repeated after that helper-only change.
See targeted-after.txt, targeted-final-verified.txt, replay-final-verified.txt,
replay-fixture-final.txt and replay-valid-fixture-before.txt.

AST and exact unchanged-line endings pass. Ruff has no new findings; the existing
E731 in model_assets is retained. No tool catalog, routing policy, API contract,
dependency, native host, package build, install or activation changed. Source app
restart is still needed before these imports can be qualified live. No new model
or Comfy instance was launched, and unrelated Omni remains untouched.

## What remains

C505 already fixed render retry/fresh review/narration timing, and enrolled final
render notices. AR-C05 awaiting-review/paused-stage continuation remains open.
AR-C07 device semantics, AR-C08/C09 Omni output publication/validation and AR-C12
model-plan transport remain open. The fresh saved-boat story made zero effects
because discovery exhausted context; it will not be repeated unchanged.

Audit: shadow_auditor/2026-10-05_creative_orchestration/CREATIVE_ORCHESTRATION_AUDIT.md
Evidence: artifacts/maintenance/creative-comfy-reliability-20261005/manifest.json
Plan: 2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md
Edit and recording scripts are one-time records, not recovery commands.
