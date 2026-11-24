# C1177: actionable dependency refusal without dropping verification

C1174 first proposed a tester depending on reviewers. AR correctly refused that graph, but only said "invalid dependency scope". The lead recovered by removing testing, then later lost the command while recreating the missing milestone. C1175 restored the command card; C1176 finished verification through an explicitly assisted continuation.

This small follow-up makes the existing refusal explain that dependencies must name existing workers, never reviewers. For integration tests it suggests a test worker depending on implementation workers, followed by review of that result, and explicitly says to keep required verification when correcting the plan. The graph is still refused; no automatic graph rewrite, new permissions, extra budget or changed task requirement is introduced.

Only one production string constant changed. Replacing that constant with its old value produces a whole-module AST identical to the saved original. All valid-plan normalization/hashing, repair selection and evidence behavior are unchanged. Routing and tool catalogs are untouched.

Verification: twelve focused planning/repair tests pass on final source bytes in11.92s. The new controller regression exercises both preview and creation: an invalid worker-after-review graph is refused without recording a workflow or making model calls, then a corrected plan retains the verifier, original work and independent review coverage and is accepted without execution. The before run reproduced missing actionable guidance for the observed reviewer dependency. An extra missing-ID parameter initially expected the wrong diagnostic; it already fails earlier with the clear "outside the operation" message and was removed from the new regression, leaving that existing behavior unchanged. Both original logs remain.

No model, UI, build or install was repeated for this wording-only change. Better planning or speed is not yet proven live. C1176 remains assisted completion, and ratings remain unchanged. Evidence: artifacts/maintenance/harness-dependency-guidance-20261015.
