# C1136: scope repair work without repeating the assignment

New workflows save context version12. Worker context keeps one exact original assignment; previous_own_output references it instead of copying the same assignment a second time. Prior output text, identity/hash, original user request, workspace grant and findings are preserved. Dependencies still include their own assignments, and independent reviewers still receive current evidence and required citations.

Only worker repair rounds with scoped blocking findings add the new guidance: resolve those findings within the original assignment, reuse valid work and saved checks, verify needed source evidence, and correct an inaccurate explanation without inventing features or rerunning unaffected tests. Earlier output remains a claim, not proof. Findings cannot widen permission or task scope. Initial rounds and saved versions1-11 retain their existing wording.

## Verification and self-audit

- 112 frozen version5-11 prompt/citation combinations remain byte-exact, alongside the existing legacy fixtures. The new durable workflow test finishes its repair and replays without repeating the unaffected worker.
- The86-case integration run passed84 and caught two failures: I missed a version gate on the existing public-research cross-workflow repair leaf. That gate now accepts12 with the same ownership/evidence rules. All12 cases in the two affected public-repair files then passed on final source in44.20seconds. Unchanged successful cohorts were not rerun; there are86 distinct covered cases, not96 new passes.
- The actual C1132 repair prompt rebuilds byte-for-byte under version11. Version12 reduces it from8,066 to7,274UTF-8 bytes (792 fewer), preserving the exact assignment, findings, prior output/hash, grant and original request. The first replay helper assumed a separately exported old input artifact; it now verifies the input text already present in the saved source manifest against that artifact identity. No live database is opened.
- Five production files change to register the new version at every relevant journal/fabric/research boundary. No tool catalog, routing policy, permission, retry count, deadline or model profile changes. Existing workflow creation replay preserves its saved version.

Evidence: `artifacts/maintenance/harness-scoped-repair-20261014/manifest.json`. No model calls or distro build. This is source-qualified framing, not proof that a model will obey it. Next is one fresh UI request from the original timing-helper fixture, combining this change with C1135 allocation. No rescue prompt or manual code repair is planned. Broader ratings remain unchanged pending that evidence.
