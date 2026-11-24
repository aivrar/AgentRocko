# C485-C486: representative stock-Comfy split works; collection gap remains

Grok authored a two-GPU launch and a ten-node SD1.5 symbolic plan from a natural
request. The first generation failed because stock Comfy lacks the donor's
component reload API. A bounded retry after the first source repair failed on
stock CLIP's built-in immutable manual_cast_dtype. Both failures, their exact
requests and the model's honest reports remain saved. Zero approval clicks.
The operator created the scoped conversation, granted local-user chat access,
and supplied natural continuations; this was not one-prompt autonomy.

The repaired CLIP/VAE wrappers accept only fresh static CPU-offloaded components
without applied patches, hooks or loaded state, allowing only CLIP's native dtype
setting. They create independent module and tensor storage with Comfy's native
model override. Fork reload and same-device identity paths stay unchanged.
Diffusion does not acquire a generic copy fallback. The adapted node fingerprint
was updated; original donor fingerprints and whole-payload qualification did not.

Visible Workflows UI compiled and executed the exact model-authored plan.
Its first image was malformed: the model's 10 GiB/4 GiB reservations translated
to one 14 GiB reserve, exceeding the smaller GPU's total memory. A primary-only
control was coherent. A new compatible 16 GiB/4 GiB instance translated to 8 GiB
reserve and produced a coherent 512x512 split postcard from the same prompt,
seed and settings. These final executions and comparisons were operator-assisted.
The saved operation is sd15-compatible-reserve-split-20261005; image SHA-256 is
f60fa73752e65c6881f0a361f030f22c9fb968667e1a87cdaf9ea5469f6daf36.

The shared reserve is now checked at dry-run/start before a lease or process is
created. Incompatible budgets fail clearly; they are never silently loosened.
GPU observations show a 1,896 MiB rise on the 3090 and 663 MiB on the 3060.
These are device totals including desktop/browser, not isolated allocations.
Embedded execution inputs match the saved graph semantically; transport and PNG
canonical hashes differ because native Comfy removes metadata/normalizes numbers.
The split and primary images are visually coherent but not pixel-identical.
This qualifies representative stock SD1.5 CLIP/VAE routing with feasible reserve,
not all Omni nodes, auxiliary CPU offload or multi-job concurrency.

32 distinct targeted cases pass across saved logs, plus actual CPU Torch/native
ModelPatcher clone checks. Failed test assertions/helpers are retained and corrected.
No new lint finding; the existing application-service E731 is unchanged.
Ten matching lines whose endings changed mechanically were restored to originals;
that restoration changed no logical code. Unchanged line endings now all match.
Permissions, tool catalogs and routing are unchanged. No build or new download.

A final natural request to find the completed image failed on context: full history
records and guessed filters consumed the long conversation. It generated nothing.
Next: compact newest-created Comfy history, one exact example and a versioned
request recipe, then one fresh visible collection check without regeneration.

Cleanup is clean: both owned Comfy processes, source app, governed browser and
all owned leases stopped. Installed app, guardian and unrelated Omni were untouched.
Evidence is the manifest in artifacts/maintenance/creative-comfy-weighted-recipe-live-20261005.
Read route-self-audit.json, the operation summaries, provenance-check.json,
gpu-use-summary.json, native/test logs and source/browser shutdown receipts.
Scripts record one-time edits and probes; do not rerun them blindly.
