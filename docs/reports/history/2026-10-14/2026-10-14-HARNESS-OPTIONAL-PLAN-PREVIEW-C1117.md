# C1117 — avoid an unnecessary planning round for understood simple work

Both the workflow-create description and its routing-phase help required a separate context preview. The leads in C1111/C1114 were following that instruction. Creation already performs plan, initial-context and independent-review validation and consumes no preview receipt.

New policy **2.90.0**, discovery **67**, makes preview conditional: create directly after child creation for a simple plan with understood routes, tools and context; preview first for uncertainty about context, tool access, recovery or capacity. Run still follows successful creation. All execution, permission, resource, deadline, recovery and initial-context checks remain unchanged.

The two changed tool definitions have new explicit versions: workflow creation 1.4.0 and operation creation 1.2.0. The coordination contract admits only those exact new versions under its unchanged authority ceiling. Old definitions, mappings and saved sessions retain their wording and behavior. No session is silently updated.

Verification:
- 1,217 actual tool definitions across discovery versions 1–66 and four relevant capability groups remain byte-identical. This compares real service projections, not empty/unavailable catalogs. New version changes only the two creation definitions; argument/effect/limit/default contracts are unchanged apart from help text/version identity.
- 64 targeted tests passed in the first final-source run. Eight workspace tests failed before reaching the tested behavior because the operator put pytest temporary state inside the source workspace. Rerunning only those eight with an external temporary directory passed. **72 distinct cases pass across two cohorts**, not a combined rerun.
- Coverage includes actual current capability compilation, scoped discovery, workflow preflight refusal before queuing/model calls, recovery previews and workspace tool selection. The initial selection command named a nonexistent test file and ran no tests; retained separately.
- Self-audit checks preserved line endings, exact historical mappings and the unchanged role/skill/phase/permission graph. An initial projection check caught the new versions missing from the strict coordination allowlist; that was fixed before final checks.

Evidence: `artifacts/maintenance/harness-optional-planning-preview-20261014/manifest.json`. No live speedup claim: C1115 used the old guidance. No model call, app build, install or migration occurs in this source slice. Reviewers missing incorrect usage examples and the warm five-minute target remain real boundaries; no ratings are inflated.
