# C1061: bounded CLI timeout evidence

Native Codex/Grok timeouts now retain the same bounded, privacy-safe diagnostics already used for response failures. Capture is frozen only after the owned process tree and pipe threads are retired. The timeout keeps its original error type and code; cleanup failures still take precedence and retain the original timeout. Cancellation and prelaunch expiry do not acquire fabricated process evidence.

The saved record contains byte counts/hashes, allowlisted protocol labels and observed timing. It contains no raw prompt, answer, reasoning or arbitrary error prose. Quiet timeouts explicitly have no observed protocol events. Missing terminal events remain unknown; this cannot explain historical C1060, reconstruct discarded output, identify server-side stalls or prove model incapability. No deadlines, retries, permissions, successful responses, catalogs or routing policy changed.

## Verification and self-audit

- Four real-child regressions fail on old source: quiet and emitting processes for both adapters. All seven new cases pass on Windows and Linux, including cancellation, prelaunch expiry and cleanup-observer failure with preserved primary error. Children, pipes and reader threads are checked after return. Linux exercises the real bwrap containment path.
- 97 Windows diagnostic/timing cases pass on the final relevant source. After correcting the new test's process-tracking fixture, its seven cases were rerun on final bytes; the other 90 cases were unchanged.
- 105 Linux lifecycle/provider/start-retry/early-failure/timeout cases plus two subtests pass across the relevant final runs. The first run passed 101 cases but four new assertions missed bwrap because my test tracker only recognized Python directly. Tracking the actual piped owner process fixes the test; the seven new cases pass on the final rerun. No production change was needed for those failures. Do not add these platform totals as distinct tests.
- Linux had no pytest. Existing pure-Python runner dependencies were copied to isolated temporary state, with no download or install. The first bootstrap omitted the `py` shim; its import failure is retained. The initial Windows test also used the wrong cleanup-error attribute and an unsuitable child tracker; the corrected old-source baseline is `baseline-tests.log` (four diagnostic failures, three boundary passes).
- Final lint passes. Unchanged source lines retain their line endings; the larger-looking diff mostly indents the existing lifecycle under the outer error boundary. Other function bodies and `pyproject.toml` remain unchanged. Full source and test preimages/hashes are itemized in `source-changes.json`.

No app/model/browser was launched for this slice and no distro build occurred. Prior policy-refused temporary cleanup remains unattempted. C1060 stays blocked and independently unapproved; this change is not a claimed live recovery.

Evidence: `artifacts/maintenance/harness-cli-timeout-evidence-20261013/`. Continue the active harness roadmap with a bounded, materially different local-worker acceptance task or a demonstrated efficiency defect, not another unchanged comparison retry.
