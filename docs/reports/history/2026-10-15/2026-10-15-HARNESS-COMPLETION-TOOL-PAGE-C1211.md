# C1211: compact tools for validated completion messages

New workflow-completion turns now offer the saved-workflow reader and discovery without filling the remaining page with unused workflow-creation tools. Explicitly requested tools, required tools, earlier calls, promoted schemas and archived-result reads stay available. Recovery tools can still be discovered and used. Permissions, complete catalogs, routing versions, reply reserves and context limits are unchanged.

This applies only to the host's validated completion signal. Ordinary chat text and Full auto do not enable it. New eligible runs save `completion_tool_page: 1`; existing runs without that field retain their old selection, including completed replay. Native CLI ownership and absent-reader fallback stay unchanged.

## Evidence

- The new regression failed on original production bytes because unused setup schemas were offered.
- The first final-source cohort recorded **73 passed, 7 failed**. Six failures came from my test-state directory being inside the source workspace, which the ownership check correctly refused. The seventh compared a discovery-67 digest against today's catalog. These were test setup/baseline errors, not seven product regressions.
- The original and edited selectors produce byte-identical legacy pages for discovery 67, 68 and 69. Version 67 reproduces the original expected digest exactly; the historical test now explicitly uses it rather than silently changing its expected hash.
- **17 affected cases passed** after that test correction and using an external temporary directory. Across the two final-production cohorts, **all 80 distinct selected cases pass**. Do not add 73 and 17 as distinct tests. Green unchanged cases were not rerun.
- Coverage includes real fabric notification composition, current and older completed replay, invalid saved-policy rejection, ordinary-chat exclusion, discovery promotion, small contexts, explicit steering, mandatory schemas, missing-reader fallback and granted-work planning.

## Self-review and limitations

The filter runs before optional candidates consume count/bytes, and the existing selection still builds aligned definitions, advertised names, bindings and byte accounting. The full legal catalog remains intact. Saved-policy validation rejects a completion flag outside the validated host path. No new grant, effect, model call or native process is introduced.

C222/C224 full audit pairs and the implementation addendum were retained and acknowledged. C225's two progress messages and note agree with the setup diagnosis and are retained separately; they are not additional full audit pairs.

No live speed improvement is claimed. C1208's accepted work was not rerun. No app build, installation, model load or browser run occurred in this slice. Test-state remnants are listed and excluded from the sealed source packet; earlier cleanup-policy refusal was not bypassed. Next: exercise the new completion page on a distinct useful UI task, with current source and portable CLI checks before loading models.
