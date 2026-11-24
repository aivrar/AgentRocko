# Managed tqLLM/Magnitude and simpler model tool inputs

User authorization: complete both managed optional engines, improve tool input assembly in the shared native inference harness, and check every local engine for tool-calling behavior. Work starts 2026-10-17 UTC (2026-10-16 local workspace date).

## Completion conditions

1. Both engines have optional install/setup and fleet load/release support accessible through normal AR services and the UI. No model download or large unselected engine payload is added to the base image. Exact portable runtime closure, reservations, owned process cleanup and model identity remain authoritative.
2. Shared tool inputs remove unnecessary nested JSON encoding where a known request contract permits a narrow typed action. Reuse current typed projections and validation; do not introduce a free-text tool language or speculative JSON repair. Backend constraint claims require evidence for the exact version. Native CLI adapters are outside this change.
3. Record a finite engine matrix: available/compatible engine versions, exact model/configuration, native tool argument validity, code-built payload validity, task result and cleanup. Distinguish improved interface from measured model improvement and from unchanged passes. Incompatible or absent combinations must be explicit, not counted as passing.
4. Targeted regression/compatibility checks and a source/UI self-audit cover final bytes. Report any qualification limits honestly; no repeated successful broad suites.

## Work sequence

- Inventory actual runtime/model installations and preserve relevant source originals and catalog identities.
- Implement the smallest shared typed-tool changes, preserving historical catalogs and saved runs.
- Add both optional engines through existing component transactions and inference fleet; isolate native dependencies and keep paths portable.
- Run targeted tests, then visible source-UI install/load/use/release checks and a bounded local-engine tool matrix. Reuse retained models; any genuinely new model files must be downloaded through AR's Model Library UI.
- Inspect failures once for a concrete harness/setup cause, fix material defects, and recheck affected cases. Do not keep retrying incapable models to manufacture a pass.
- Verify owned process/resource cleanup; write results, exact evidence and remaining limits.

No app/distro-image build, global package replacement, global cache drop, foreign process shutdown is included. Shadow-auditor collaboration was restarted by the user for this slice. Inference-library packaging/builds are authorized. Existing dirty unrelated source is preserved, and unchanged line endings must remain intact.

Evidence/checkpoint: `artifacts/maintenance/managed-engines-typed-tools-20261017/`.

## Completion

Completed in source as C1223. See `2026-10-17-MANAGED-ENGINES-AND-TYPED-TOOLS-RESULTS.md` and the task evidence `RESULTS.md` / `final-engine-matrix.json`. Both new managed UI paths passed; finite checks, honest partial/unqualified rows and owned cleanup are recorded. No app/distro image build or further retry is pending.
