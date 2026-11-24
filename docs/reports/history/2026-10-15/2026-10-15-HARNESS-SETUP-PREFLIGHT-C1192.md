# C1192: offline qualification setup guard

An operator preparation tool now catches unsupported task phases and malformed workflow graphs before an expensive model load. It delegates to the current AR workload, plan and policy validators and looks up phases in the current routing policy. It does not duplicate their rules or alter app behavior.

Run `python -B scripts/qualification_workflow_preflight.py saved-request.json`. The result includes the plan and routing-policy fingerprints, selected phases/skills and authority ceilings. It explicitly returns `ready_to_run: false`: live preview must still check ownership, session policies, permissions, backend bindings, independent models and context; fresh resource admission and ready routes remain necessary. In particular, this static guard catches C1190's invented analysis phase, but does not claim to detect its second, missing live backend binding. Duplicate JSON keys and oversized inputs are refused. No network, credentials, model, resource mutation or app startup occurs.

Eight targeted cases passed on final bytes in 1.71 seconds. They cover the actual invented phase, invalid coverage/dependencies/budget/policy, a valid unchanged request, the application-service binding boundary and duplicate-key read-only CLI behavior. The previously passing product suites were not rerun. All eight C1191 source/test/fixture identities remain unchanged. Only a maintenance script and its focused test file were added; no app build or runtime change.

Shadow C210's full report and mail were read, their identities retained, and the incoming mail archived exactly (FULL280 acknowledgement after FULL279). It found no C1191 source blocker. Its recommendation is to verify context14 on useful new work, not repeat the four-worker screen, activate the tied candidate, rewrite blocked history or claim broad ratings improved.

Next: a normal visible UI task asks a local worker to assess this real utility's readiness and limits, with an independent Sol 6.1 review and automatic delivery. Read-only, no repeated test run or implementation restart. That will qualify new reviewer measurements only within the observed task. Ratings remain unchanged.

Evidence: `artifacts/maintenance/harness-offline-setup-preflight-20261015/manifest.json`.
