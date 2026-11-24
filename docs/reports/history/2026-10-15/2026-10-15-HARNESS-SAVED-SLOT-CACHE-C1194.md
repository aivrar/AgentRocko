# C1194: existing native slot/cache evidence

No app, model, test or build was started. Existing engine logs were sufficient to attribute all nine C1180 and five C1193 requests to specific slots. Each match is unique across the retained log using exact prompt/predicted token counts and both engine timing values within0.006ms of their rounded printed values. This is a checked counter/time join, not a server-echoed request-ID join. C1180's log contains older loads too; those were retained and excluded by the unique joins rather than assuming the whole file belonged to C1180.

C1180 used slots3,3,2,2,2,1,1,2,2. Its3016-token cache hit returned to slot2, whose last preceding C1180 use was request5; request6/7 used slot1. This supports the auditor's non-adjacent resident-state correction. The selected slot used LCP similarity0.300 for that hit. Other similarity-selected calls still had zero cache, so similarity selection alone does not establish a reusable checkpoint. The historical source/tool equality and exact tokenized prefix remain different facts.

C1193 used slot3 for all five calls: first selected by LRU, then four similarity selections. Reported cached tokens were0,2859,3657,1915,3734. Therefore slot hopping did not cause a problem in this latest single-worker task, and caching was visibly active. Local prefill totaled11.776s versus131.181s of generation; those are per-call engine sums, not overall workflow speed or a causal saving estimate.

Neither log contains checkpoint restore/reset/n_past diagnostics. Existing evidence cannot explain every prior zero-cache result or quantify a hypothetical optimization. On a later already justified load, supported bounded slot/checkpoint diagnostics can distinguish the missing mechanism. There is no reason to restart a model solely to restate the present hit counts, freeze all tool schemas, enlarge every context, or claim a general cache bug.

A separate discovery gap was found while inspecting C1193's inaccurate line citations: the generic workspaces.read description advertises paged reads but omits the already-supported find_text/matched_line option. Typed workspace reads disclose it, but the read-only worker in this task uses the generic tool. A small versioned help addition could make exact line lookup discoverable without adding APIs, authority, numbered duplicate source or automatic rewrites. This is a prospective scoped fix, not proof it would cure every citation error or shorten every task.

Evidence: `artifacts/maintenance/harness-saved-slot-cache-trace-20261015/manifest.json`.
