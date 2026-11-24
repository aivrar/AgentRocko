# C483-C484: Comfy launch works; native-image discovery repaired

C483's fresh Grok conversation selected valid launch values and started a ready
private Comfy worker on the 3090/3060 pool. Its first turn timed out just after
readiness. One natural follow-up then exhausted context without generating:
broad CLIP/VAE/UNET searches and unrelated history added large results. No image,
download or project edit occurred. This is launch proof, not split execution.
The operator created a fresh scoped conversation and explicitly granted the
local user chat access after a rejected Send; that rejection ran no model.
Zero human approval clicks; one follow-up. Both canonical failures are retained.

C484 exposes the validator's existing memory/precision/preview choices in
start_options. A compact SD1.5 symbolic example connects one installed checkpoint
through explicit model/CLIP/VAE routes to sampling and image output. Code still
constructs and validates transport JSON. New Full auto grants use recipe 8,
pointing at that one example and exact schemas rather than broad searches.
Old recipes 1-7 remain byte-identical; authority, tool definitions, budgets and
routing are unchanged. The example is SD1.5-specific, not a universal model graph.

47 distinct targeted cases pass across the recorded logs. Failed note-size and
tuple assertions were corrected; successful unchanged cases were not rerun.
The new example compiles against captured live contracts, preserves requested
routes and rejects an unavailable auxiliary device. Final source and tests have
no new lint findings; an existing E731 warning remains. Only two API output files
changed on regeneration. Unchanged lines preserve their original endings.

Source shutdown is clean, including the owned Comfy worker and all leases.
No app build, install, activation or new weights. The new guidance is source-only;
next load it once, then run one bounded fresh UI request at the same model limits.
Require a routed graph, physical GPU mapping, actual output and cleanup before
claiming weighted split execution. Do not repeat an unchanged failed request.

Evidence: artifacts/maintenance/creative-comfy-fresh-placement-20261005/manifest.json
and artifacts/maintenance/creative-comfy-launch-discovery-20261005/manifest.json.
Read the final summaries, two operation exports, acceptance, source changes,
captured schema fixture and test logs. Scripts are one-time records, not to rerun.
