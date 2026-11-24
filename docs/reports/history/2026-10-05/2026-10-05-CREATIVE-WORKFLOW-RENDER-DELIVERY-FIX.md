# C480: workflow-return render completion follows the original user task

Renders submitted during a workflow completion turn now use the workflow's
already-validated root user event for the existing host media notice. Previously
those turns had a root ID rather than a direct origin, so they were skipped.
Ownership, live lease/fencing, canonical notification and exact event/hash
checks remain in force. Manual workflows remain unenrolled. Old render jobs
are not retroactively attached to chats. No permissions, scopes, policy, catalog,
document format or scheduler changed, and the notice invokes no model.

The real service-binding regression failed before on a workflow-return origin,
then passed after. Thirty-three existing/new cases passed in one targeted run;
one new integrity fixture was blocked because it had a synthetic user event but
no completed chat. Correcting that fixture to a real completed user turn yields
its one passing case: 34 distinct relevant passes. Successful cases were not
rerun. Tests cover canonical provenance refusal, manual roots, exact-once restart,
unchanged old jobs, native owner release and no extra model call. Ruff is clean.
No generated product, external model call or installed application was tested
again for this host-only fix. Future live workflow renders will qualify it.

Self-audit: every function outside origin is AST-identical; replacement preserves
unchanged line endings. C479's 67 sealed files verify. Its delivered normalized
music video remains intact. Next: source-only restart, then existing Comfy model
component placement across the two GPUs with truthful physical-device evidence.
Do not confuse component splitting with diffusion-model layer sharding.

Source only; no build, installation, activation or dependency download.
Evidence: artifacts/maintenance/creative-render-followup-delivery-20261005/manifest.json.
Read source-changes.json, source-self-audit.json, before-tests.txt, final-tests.txt
and origin-test-fixed.txt. One-time edit/record scripts must not be rerun.
