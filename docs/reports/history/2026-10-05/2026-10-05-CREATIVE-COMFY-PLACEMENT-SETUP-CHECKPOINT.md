# C481: Comfy placement setup exposed an unhelpful mode diagnostic

One visible Full auto request asked for an existing-model 512 x 512 postcard,
3090 diffusion and 3060 CLIP/VAE, without downloads or unrelated changes. Grok
discovered hardware, instance state and examples, but its two dry-start attempts
used gpu and normalvram. AR accepts normal, highvram, lowvram, novram and cpu.
Both attempts were refused before any process start. The task then exhausted
its existing deadline. No Comfy worker, image, download or project edit occurred.
This is not multi-GPU qualification and not a completed postcard.

The validator now names vram_mode and lists its exact accepted constants. No
alias is accepted; validation, resource limits, control schema, scopes and tool
versions are unchanged. Both new regressions failed before; the two cases and
an existing configuration-safety case pass after (3 distinct). Ruff passes.
The edit replaces exactly one error expression and preserves all other bytes.
The live request used the prior message; restart source once to load the fix.

The initial automation used an unsupported select action before Send. It was
corrected before any model call. This started the observer early, so its saved
unresolved snapshot predates the actual task timeout. Final canonical transcript
is failed, and the exact close request reports already failed, accepted=false.
There is no evidence of a stuck chat or a required manual stop. Two read-only
helper mistakes are retained in final-summary.json; neither changed app state.

Follow-up: one bounded continuation on the saved setup using the corrected
diagnostic. Record operator assistance. Require actual routed graph, physical
device mapping, output and GPU measurements before claiming split execution.
The existing worker-wide reserve-vram calculation is another constraint to
check when choosing asymmetric GPU budgets; a valid planner is not runtime proof.
Donor manual 19-gpu-placement.md distinguishes Comfy components from layer
sharding, and ACE-Step's core/5 Hz LM split. Do not claim ACE's generic component
map is implemented just because its catalog advertises component_split.

C479's normalized video remains delivered; C480's host-notice fix is now loaded
in the source server but awaits a new live workflow render. No app build,
installation, activation, new weights or unrelated process changes.
Evidence: artifacts/maintenance/creative-comfy-component-placement-20261005/manifest.json.
Read final-summary.json, placement-operation.json, GPU observations, acceptance,
source changes, tests and ui-evidence. One-time preparation/edit/record scripts
must not be rerun. Mutable operator queues are excluded from sealing.
