# ADR 0057: behavior-proven foundation and product tool transfer

Date: 2026-08-30

Status: accepted

## Context

The 2026-08-30 sweeping audit found that Agent Rocko's contracts, catalogs,
routing policy, safety kernels, and tests were stronger than its production
capability composition. Several earlier reports used "complete" for mechanisms
whose product backend, installer, runtime consumer, or current Linux artifact
was still absent.

The same audit confirmed that TQ's Playwright/Camoufox browser stack is a
product capability. AR had retained only external Playwright UI qualification
and browser role/skill/backend contracts, not a Rocko-callable browser tool.

## Decision

1. Foundation completion is behavior-proven. A capability is complete only
   when its production handler is composed, its declared modes are executable,
   dependencies and install/update lifecycle are available, resources and
   processes are owned, remote exposure exists where promised, status is
   truthful, and the current portable generation contains matching qualified
   code.
2. Contracts, catalog records, route/profile/skill names, unit-test fixtures,
   and isolated libraries are evidence of mechanisms, not product completion.
3. TQ behavior is transferred through an itemized disposition ledger. Every
   useful tool/profile/skill behavior is classified `adapt`, `unify`,
   `optional`, `retire`, or `reject`; retained behavior gets an AR-owned
   contract, authority, implementation, role/skill binding, lifecycle, logging,
   and qualification. TQ's decorator/file counts are not copied blindly.
4. Playwright/Camoufox browser automation is an optional first-class Agent
   Rocko product capability. It must run through the one mediated-tool, H2,
   artifact, cancellation, logging, and containment plane, use the one direct
   Python unless a proven incompatibility boundary is approved, and add no
   public listener.
5. The external Playwright qualification runner remains separate from the
   product browser backend. One does not prove or replace the other.
6. Current unavailable or narrow services must remain visibly unavailable or
   partial. Health, implementation, component, and orchestrator projections
   may not infer implementation from catalog presence alone.
7. No current foundation-complete or release-ready claim survives this ADR.
   Closure requires resolving the findings in
   `docs/reports/audits/2026-08-30-AR-SWEEPING-FOUNDATION-FUNCTION-TRUTH-AUDIT.md` and producing a
   current portable promotion/qualification record.

## Consequences

- Work returns to non-UI foundation closure before the next UI tranche.
- The browser product slice and full tool/skill/profile transfer are explicit
  foundation work.
- Existing strong kernels are preserved and reused; missing payloads are
  composed through them rather than introducing parallel ports, schedulers,
  Python environments, or command planes.
- Future completion reports must state separately what is declared, bound,
  request-ready, installed, and portable-qualified.
