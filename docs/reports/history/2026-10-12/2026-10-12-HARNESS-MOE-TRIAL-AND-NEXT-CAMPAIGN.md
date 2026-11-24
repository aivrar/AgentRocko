# C994: MoE trial outcome and next campaign

H2i did not pass. From one UI request Grok autonomously created four workflows
using Qwen3-30B-A3B on ik_llama, but there was no verified implementation or
independent approval. No follow-up prompt or grant renewal was supplied.

| Attempt | Observed outcome |
|---|---|
| H2h, Sol lead | First CLI call failed before tools or local work. Its redacted diagnostic establishes a provider terminal error, not its cause. |
| H2i workflow 1 | Local worker exhausted its 4,096-token reply allowance after reading. |
| H2i workflow 2 | With 8,192 reply tokens it wrote code, then made a defective patch and repeated reads/invalid result lookups until its deadline. |
| H2i workflow 3 | Local worker exhausted its reply allowance. |
| H2i workflow 4 | Local worker returned an answer after another patch. Sol read the work but failed during a later CLI call, without a verdict. |

The saved final file is `29229deacf5b7932e4e9d5783356c9d6748b1d2ffa7becb54225d787421a9015`.
Code inspection still finds the hours/minutes/seconds branch accepting Unicode
digits and not enforcing the README's field widths. The real test history is
empty. A returned worker answer is not a quality pass.

Two product gaps were exposed: the authorized test executor was absent on all
12 inspected first-two-workflow tool pages (fixed in C992), and Chat offered no
Stop for the active background response without its transcript notice (fixed in
C993). These contributed to the failure; neither fix proves this model will now
complete the task. The native CLI failures remain unclassified.

The operator stopped the fourth completion response using the supported user
cancel endpoint, then shut down the source app in its UI. Its durable delivery
now says cancelled; all four workflows remain blocked. A read-only check after
restart confirms four workflows, no active requests, and no test runs. The old
source/model generation and both listeners were absent before the restart.
No fifth workflow or successful completion is inferred.

## Evidence and next gate

The final incremental export preserves all 2,726 prior events and adds 246 events
across 178 total streams. All event hashes and prefixes verify; 81 new blobs are
verified and no referenced artifacts are missing. Earlier progress export and
failed attempts stay intact. H2i ran C989, not the later source fixes.

S4 uses the previously successful dense 27B model and a fresh two-part shared-bill
library. Acceptance tests and the user steering requirement were frozen before
models. A separate held-out rotation check was also frozen before S4 inference
and is not in the worker copy. The new profile requests two 32K slots, Q8 cache,
layer split across both GPUs, and four CPU threads. This profile still needs
runtime readback and useful-work qualification; the earlier one-slot pass is not
a two-slot pass.

Setup provides three editable files, twelve write attempts, eight exact offline
test attempts and 32 automatic actions. The first prompt requests a task list,
local workers where useful, tests, review and completion. One planned user
message changes how leftover cents are distributed. No implementation, canned
workflow, test answer or review verdict is supplied. No distro build or activation.

References: `2026-10-12-HARNESS-EFFICIENCY-AND-SWARMS.md` and
`artifacts/maintenance/harness-swarms-20261012/checkpoint-C994/manifest.json`.
The final observation helper's first attempt had a local Python parameter-name
collision before its file read; it made only read-only API calls. It was corrected.
Browser setup also needed a fresh operator browser session and corrected selectors;
neither is credited as agent behavior. UI receipts preserve those failed setup steps.
