# Harness C1022-C1024: parallel small research, review evidence and tool efficiency

The larger harness operation continues. This batch proves concurrent small-worker execution and honest automatic delivery, but **does not qualify the two-worker result as accepted**. It also fixes a real review-evidence omission and removes redundant discovery when all usable schemas already fit. No distro build, install or activation occurred.

## C1022: one UI request, two small local workers

Packet: `artifacts/maintenance/harness-small-research-parallel-20261012/`.

One normal visible UI Send asked two Qwen3-8B-Q4_K_M workers to read the official Python tomllib and copy pages concurrently, with independent Grok review and four final bullets. Sol 6.1 led. The existing stock llama route provided two 16K slots (32K total, q8_0 KV) on the 3090. The 3060's unrelated activity was untouched. Operator setup supplied known URLs, routes, an eight-action public-research grant and a browser preflight; the lead chose the assignments and repair plan. No follow-up prompt or manual approval was supplied.

The first round and one automatic repair both produced worker answers. The workflow correctly remained `blocked / repair_budget_exhausted`; its completion was automatically delivered with the reviewer's supported four bullets and an explicit warning that the workers' outputs were not approved.

| Observation | Measured result |
|---|---:|
| Send to saved final answer | 687.823 s |
| Worker provider-call overlap, round 0 | 41.792 s |
| Worker provider-call overlap, repair | 18.991 s |
| Qwen calls / summed provider seconds / reported tokens | 15 / 171.990 / 96,174 |
| Sol calls / summed provider seconds / reported tokens | 10 / 293.862 / 555,556 |
| Grok calls / summed provider seconds / reported tokens | 2 / 248.321 / 67,938 |

Provider seconds overlap and are not a partition of wall time. Tokens are provider-reported usage, not billing. Grok receipts say `configured-default`; its label comes from the configured route. There is no matched serial comparison or speedup claim.

Seven page-read attempts include five complete HTTP-200 reads and two real out-of-bounds attempts. The first worker pair needlessly requested further pages after complete results. The first review rejected both outputs: copy overstated the documentation's examples, and tomllib added an unsupported explanation for binary mode. However, the review also wrongly challenged the worker's account of an offset failure because AR omitted the actual diagnostic from the review bundle. The repair fixed the copy wording. The tomllib repair still asserted an old failure despite two successful reads in that round, and retained its unsupported causal explanation. That second rejection is justified. Do not turn this into either a pure model failure or a pure harness failure.

`qualification.json` verifies the exact outputs, read hashes, reviews and real provider intervals. The incremental export preserves all 6,402 preceding events, adds 274 events, verifies 401 stream heads and 67 new blobs, with no unresolved references. C1021's extended previews returned all worker outputs completely in the observed results; no measured saved-call claim follows.

Two helper errors occurred before the actual Send: using route status as configuration, and assuming the collapsed Agent ID field was visible. Their failed logs, corrected helpers and disclosures are retained. There was one model task, not repeated task launches. The independent nested-list oracle and criteria were frozen before Send.

UI text inspection confirms the final reply and blocked label. The screenshots show the scrollable chat/badge, not a full visual proof of every final bullet. A stale pixel click was refused. Source Markdown links are still displayed literally. All owned app/model/browser processes stopped; the controller reports zero remaining resources/workers, source and controller exited 0, and a subsequent WSL process inventory contained only init/relay/observation. Credentials remained in their portable profiles.

## C1023: preserve failed-read evidence for review

Packet: `artifacts/maintenance/harness-review-failure-evidence-20261012/`.

New workflows use context version 8. Their public-source bundles bind the bounded, already-redacted diagnostic from the exact failed tool event alongside its status and error code. The reviewer receives what the worker actually saw; neither worker prose nor a fresh web request supplies this evidence. Diagnostics remain data, not source content or instructions. The existing 128 KiB aggregate bound and 6,000-byte diagnostic bound fail explicitly rather than silently omitting evidence.

Contexts 1-7 retain their exact prior prompts and citations. The controller, executor, campaign/suggestion reconstruction and journal accept the new version consistently, including existing repair-history behavior. No permissions, effects, retries or context limits changed.

Verification: **48 distinct targeted cases passed** across the final successful runs, including real failed reads, latest and v7 replay, review reconstruction, oversized diagnostics, repair history and prior context fixtures. The first 17-case run had one test-only malformed-event fixture failure (integrity validation rejected the synthetic changed payload before the intended bound); corrected. The 31-case history run found one stale current-version assertion; it now tests the declared current version. All other successful cases were not rerun unnecessarily. An additional **224 offline old/new prompt comparisons were byte-identical** across versions 1-7, optional contexts, worker/reviewer roles and public/non-public assignments. These comparisons are not model runs or catalog counts.

## C1024: omit redundant discovery only on complete research pages

Packet: `artifacts/maintenance/harness-compact-research-tools-20261012/`.

New mediated public-research runs save a separate `public_research_complete_tools=1` policy marker. After normal tool selection, AR omits catalog/schema lookup only if every other legal schema, including recall when needed, is already present in full. Partial pages retain discovery unchanged, as do explicitly required discovery tools and older markerless runs. No limits, model identity, tool definitions, routing policy, permission or authority change. An attempted omitted call is refused before execution.

Verification: **37 distinct targeted cases passed** (36 initially, then five final-file cases including one added interrupted markerless-resume case). Tests drive actual provider requests through the workflow path, missing-schema fallback, refusal, replay, research final-format checks and budget exhaustion. A newline-only restoration in the mixed-ending source had identical AST; the final five-case run used final source bytes. The test file also had an unused import removed before its final run. Live time or answer-quality improvement is **not yet measured**.

## Self-audit, custody and next work

All unchanged source lines retain their original endings. `pyproject.toml` remains `2a7c58710a429ca95a668407bff1a14b0ec5313b316464b6a898bc0220cace8d`. Focused F-class lint is clean. New files, preimages, final bytes and exact hashes are listed in each source packet; test scratch is excluded explicitly from seals. The edit helper's initial expected occurrence count was wrong for one file; it stopped before writing that file, and the remaining edit was completed without rerunning earlier mutations. No product failure is attributed to that helper mistake.

Shadow C108 and its whole linked report were read and the incoming letter archived; `shadow-C108-ack.json` records exact identities. Its selected C1020/C1021 review supports those qualifications and identifies bounded browser diagnostic/implicit-modal gaps. A substantive handoff reports the new evidence omission. No audit ACK-only loop was requested.

Next: preserve safe broker-refusal diagnostics, qualify the malformed Chromium DNS mapper defense, and investigate native modal state using bounded browser evidence, not focus/DOM-order guesses. A later nominated local research run can measure the two new policies together; do not repeat R7 blindly. Broader small-model coding, unknown-source research, useful learned-skill benefit, installed/native and other-rig acceptance remain open. These results do not justify a universal 10/10 or a GitHub popularity claim.

An earlier automatic approval review refused deletion of an inactive Linux test-runner scratch folder with `blocked by policy` and no detailed reason. It remains inactive; no deletion workaround was used, and it does not block harness work.
