# C1153: unfamiliar public research exposes two bounded weaknesses

One visible UI request asked Sol 6.1 to compare documented tool selection in Hermes Agent and Pi, using local Qwen workers, a task list and independent Grok review. AR received no source URLs or hidden oracle answers. This did **not** produce an accepted comparison. The original failed workflow remains unchanged.

## What actually happened

The lead created two independent public-research workers, chose two-way concurrency, 4,500-token worker replies, a 700-second workflow deadline and one repair round. It previewed, created and ran the workflow normally. The operator had supplied only the available routes, the fresh research-scoped owner and a visible 32-action public-research grant. No edit/test permission, follow-up, rescue result or extra grant was supplied.

Both local workers performed real research: together they made three searches and eleven page reads. They reached official Hermes and Pi documentation. Some extracts were truncated, with offsets and section hints retained. After several archived-result recalls, both workers used their final turns to emit only two textual `context_read_tool_result` templates. The 423/429-byte outputs contain no sourced answer. These templates were recorded, never executed.

Grok reviewed the exact first-round outputs and saved source evidence and **rejected** them. Its feedback identifies the non-answers and distinguishes missing/truncated passages from fetched evidence. No acceptance is claimed for its auxiliary comparison prose. AR automatically prepared one repair round. Both repair assignments then failed with `context_budget_exhausted` before any further local inference: their initial message bodies were 43,331 and 67,331 bytes, before the configured reply reserve and remaining request overhead.

Automatic final delivery worked, but the final wording only described the second round: it said review was skipped and the operation had no outputs. That is true for round one, not the entire workflow. Grok did review/reject round zero, and earlier public receipts remain preserved. The user was correctly told the task was incomplete; do not call the report a complete account of its history.

## Material follow-up

1. **Final-answer guard omission.** Public-research checks recognize static catalog tool names but omit the separately injected archive-recall tool. The existing parser already recognizes these multiple closed blocks when given that name. Shadow C187 independently confirmed the narrow gap. Fix new runs through a saved format version, preserving old absent/v1/v2 behavior; do not execute textual calls or grant extra turns.
2. **Repair input fit.** The repair starts with too much fixed evidence for the declared local context. Inspect the exact source assembly and preserve necessary evidence through a bounded supported representation. Do not simply raise limits or retry unchanged.
3. **Recall efficiency and reporting scope.** Investigate the actual trace before changing retention or archive views. The templates alone do not prove lost content. Preserve the earlier round when reporting the terminal result.

## Timing and counting

The saved user-to-final interval was **452.112 seconds**. There were **27 observed provider exchanges**: 16 local calls, nine successfully parsed Sol calls, one Grok review and one rejected Sol response during completion. The existing bounded response-format correction recovered that last exchange. The two failed repair assignments made no additional model calls. Automatic effects used the granted public-research path; no manual approval clicks occurred.

Local engine counters sum to 121,247 new prompt tokens, 12,944 cached tokens and 1,510 generated tokens. The ratios of summed per-call counters are about 599.74 prefill and 16.44 decode tokens/second. Under overlapping calls these are **not aggregate wall-clock throughput**, nor a matched speed comparison with C1151.

Cold setup is separate: an initial resource preflight refused a stale sample in 4.797 seconds, before model verification or generation. One supported fresh attempt then spent 240.491 seconds planning and 234.203 seconds loading the unchanged 4x16K Qwen profile. The guard and configuration were unchanged. No outage investigation, model download or distro build occurred.

## Evidence and cleanup

The packet is `artifacts/maintenance/harness-research-comparison-20261014/`. It contains the frozen operator-only oracle, one UI Send, source/request captures, both exact operations and reviewer output, public-page observations, corrected exchange counting, transcripts, screenshots and bounded observers. The terminal chat was read in the live UI; no screenshot alone is used as proof of review or correctness.

All 30 nominated source files remained byte-exact. The incremental export verifies all 16,795 previous events across 986 streams, plus 317 new events and 145 exact artifacts, with no unresolved references. Normal UI shutdown and browser closure left no owned model/app processes, active resource workloads, process bindings, activities or provider reservations. The source resource configuration is unchanged; no global WSL stop or unrelated workload mutation was performed.

No production code or test suite changed in this qualification. The C1152 audit was wholly read and acknowledged with exact report/mail identities; subsequent C187 material mail was read, recorded and archived. Ratings remain 9 / 8.5 / 8.5 / 9 / 9 / 8 / 8.5 / 6.5 / 6. This run supplies actionable failure evidence, not a higher research-completion rating or a measured C1152 speedup.
