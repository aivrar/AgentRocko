# C1205: saved-analysis continuation, review and bounded repair

The new admission code ran in one visible UI continuation. Both local workers completed initial answers; Sol 6.1 independently rejected factual errors, and AR automatically ran a repair round. The CLI repair completed, but the runtime repair reached its 300-second task limit. The final review did not run. The lead delivered a useful, explicitly unaccepted result without another operator prompt.

## What this qualifies

One UI Send in the existing C1203 owner/copy; automatic planning, two local authors, exact independent review, affected-work repair and honest final delivery. The original blocked workflow and its outputs remain unchanged. This is an explicitly assisted continuation: the operator supplied defect categories and native counter semantics, chose the existing two-slot/32K Qwen profile, and requested local-only authors plus Sol review. No numerical solution or tool sequence was supplied before Send.

There were no follow-up prompts, manual worker retries, file changes, test executions, builds or installations. The accepted C1201 utility was not rerun. Start and terminal screenshots were inspected; active feedback and the final unaccepted status were visible. The existing native reasoning controls remained on, budget 1024, effort medium, MTP3; no sampling/context/deadline settings changed.

## Review and failure

The first independent review bound both exact initial outputs and found real errors: incorrect 12-call totals and nesting paths, wrong provider/call populations, wrong comparison counts, unsupported elapsed-minus-summed-call attribution, and an incorrect statement that the saved sizing check ran no projector. The runtime repair received only its own three blocking findings; there is no cross-worker finding leak.

The runtime repair completed five model calls in **202.170 seconds**, reading its scoped files and then the CLI records. One oversized page request was rejected and corrected. Its sixth call began with a saved host notice of **91 seconds remaining** and was cancelled after **91.341 seconds** by the task deadline. The final native cancelled task was actively generating (last progress sample 4,682 generated tokens); no completed answer was saved, so its content or correctness cannot be claimed. The record shows `task_timeout`, not another capacity refusal, native crash, or demonstrated context overflow.

The CLI repair and final lead's reported figures incorporate the review corrections. They are not a substitute for the missing final independent approval. The lead explicitly reported the timeout, exhausted recovery budget and unaccepted status.

## Cost and setup

- **32 completed model calls:** 19 local, 13 Sol 6.1; one additional local call cancelled by the task budget.
- **711.118 seconds** from Send to final saved reply; **734.638 seconds** to settled observation. These are blocked-result delivery times.
- Managed plan **224.442 seconds** and load **222.400 seconds**, separately from the task.
- Local completed-call counters: 18,799 output tokens / 524.639 seconds decode, approximately **35.832 tokens/s**; 141,635 newly evaluated prompt tokens / 202.003 seconds, approximately **701.152 tokens/s**. Under overlap these summed per-call rates are not aggregate throughput or a matched performance comparison.
- Twelve of 19 local completed calls report cached input, totaling 109,516 tokens. This does not establish causal time saved.
- Periodic 3090 samples peaked at **20579 MiB**; this is card usage, not isolated allocation or an exhaustive peak.

Two operator helper assumptions were caught before model loading: an inherited source-pin list lacked the newly changed wrapper, and a workflow equality check included an ephemeral supervisor observation absent after restart. Both were corrected; the already-started app/browser were reused. There was one managed load, no extra cold start and no failed model setup. A later offline console print needed Unicode-safe output; it caused no model/app action.

## Limits and next useful work

The numeric-analysis test explicitly prohibited calculation commands. Workers therefore had to total records through text reasoning; this contributes to the evaluation's limitations and should not become a blanket judgment about coding ability. Do not add a special model rule, raise deadlines or repeat this report until it passes.

The next bounded step is an offline inspection of the failed call's actual evidence/context and the assignment's rewrite cost. Check whether a generic evidence-packaging defect exists before editing code. If inputs are correct and fully available, prefer a smaller correction job or existing deterministic calculation capability for numeric work; no new arithmetic framework is justified by this one task. Keep all accepted work and both blocked workflows.

## Integrity and audit

All **41 source pins**, **six fixture files** and the old workflow's durable fields are unchanged. Incremental export preserves **21,619 events across 1,260 streams**, with **308 new events and 158 verified artifact blobs**. Owned app, browser, model and resource counters closed normally; resource configuration, Omni and the 3060 workload were not altered. Source-development startup remains distinct from installed-image qualification.

C218's complete report/mail were whole-read as FULL288; its source qualification of C1204 stands. C219's setup note was whole-read and archived. No additional green suites were run. Ratings and the existing 11 open / 23 source-scoped closure counts remain unchanged.

Evidence: `artifacts/maintenance/harness-saved-analysis-completion-ui-20261015/manifest.json`, `qualification.json`, `repair-diagnosis.json`, `local-request-sequence.json`, `terminal-operations.json`, `saved-outputs/`, `code-export/receipt.json`, and `actual-shutdown-receipt.json`.
