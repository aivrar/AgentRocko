# Compact local research: C1027

R10 completed from one visible UI Send: two Qwen3-8B workers read the assigned public pages, Grok rejected one inexact quotation, AR repaired only that worker, Grok approved, and Sol 6.1 delivered the requested four bullets. No follow-up prompt, manual approval, model reload, source edit during the run, or increased model budget was used. This closes the accepted two-worker **known-source** research gate. It does not prove general research or a universal 10/10 harness.

## Results and limits

| | R9 single-source check | R10 two-source retry |
|---|---|---|
| Warm Send to final response | 403.296 s | 372.363 s |
| Workflow | Blocked after one automatic repair | Accepted after one automatic repair |
| Delivered automatically | Yes | Yes |
| Qwen calls / reported tokens | 4 / 19,148 | 6 / 28,363 |
| Qwen provider time, summed | 26.527 s | 55.774 s |
| Sol 6.1 calls / tokens / provider time | 8 / 425,963 / 193.420 s | 10 / 533,684 / 149.039 s |
| Configured Grok reviewer calls / tokens / time | 2 / 55,584 / 158.544 s | 2 / 61,434 / 157.965 s |

R10's initial two workers overlap for **18.013 seconds of provider calls**. The repair has only the copy worker; the accepted tomllib output is reused unchanged. Every local attempt makes exactly one successful complete page read and one answer call, with no discovery lookup or redundant read within an attempt. Three public-read actions were used out of eight. The saved model policies carry `public_research_complete_tools=1`; the workflow uses context 8. No failed read occurred, so this does not live-test C1023's failure-detail branch.

R7's same two-topic prompt needed 15 local calls and ended blocked; R10 needs six and is accepted. The eliminated discovery/redundant calls are directly observable, but the runs also differ in source policy and model choices/output. The elapsed reduction is not a controlled serial/parallel speedup or a causal benchmark. Planning and review still dominate latency and reported token usage; no cached-token or billing saving is inferred.

R9 produced a factually correct final answer, but its worker draft remained formally rejected because the link was in a later evidence section rather than inside its two answer bullets. The owner disclosed the rejection and supplied the link itself. That is useful delivery, not independently accepted worker output or an approved owner rewrite. R10's first rejection instead identifies a real quotation omission: the draft dropped “(to the extent possible)” while claiming to quote the copy documentation. The repaired output restores it. I read both reviews and worker outputs against the saved complete source pages; the final definitions and nested-list example are correct. A small offline Python oracle separately confirms file/string loading and shallow/deep nested-list behavior.

Operator assistance remains explicit: known URLs, requested concurrency, prepared routes, public-research permission, and a no-model browser preflight. Sol chose assignments, review and repair, including more detailed evidence instructions. This is not unknown-source discovery or a zero-configuration onboarding test. The model is the already-loaded stock Qwen3-8B, two 16K slots; the independent reviewer uses Grok. No local coding, learned-skill improvement, other hardware or installed-app claim follows.

## Evidence and self-audit

- R9 packet: `artifacts/maintenance/harness-compact-research-check-20261012/`. `r9-observation-resumed.json` is the terminal observation; `r9-small-source-run-b.json` preserves the original interrupted observer. The two helper assertions (transient operation-not-found, then an incorrect global-pagination assumption) were corrected without sending another chat message or changing execution. All failure logs are retained.
- R10 packet: `artifacts/maintenance/harness-compact-research-pair-20261012/`. `qualification.json` contains exact outputs, reviews, costs and provider overlap. Its observer follows the exact workflow once known and tolerates only the specific transient operation-not-found response.
- Export: R9 preserves 6,676 prior events and adds 175; R10 preserves those 6,851 events and adds 217. All journal links validate; 40 + 51 newly required blobs are hashed, prior reused blobs are explicitly resolved, and neither export has unresolved artifact references. The final export covers 433 streams. Incremental exports avoid copying the whole old history again.
- Current production hashes remained at C1026 throughout both trials; pyproject.toml is unchanged. No new production test suite was needed for this evidence-only checkpoint.
- The visible Edge screenshot shows the accepted badge and final answer. It also confirms that citations remain literal Markdown in the existing deliberately limited renderer. That is a UI follow-up, not a missing source or task failure.
- Normal UI shutdown reports stopped. Source app and UI controller both exited 0. Controller reports no remaining workers/resources; read-only Linux process check finds no owned source/model/browser command lines. The 3090 reports 0 MiB allocated; the unrelated 3060 workload remains. A first shell process-query had a quoting error and printed CLI help; the corrected read-only Python query is saved. No distro build/install/activation occurred.

## Shadow C110 and next scope

The complete C110 letter and linked report were read and hashed before archiving. C1023/C1024 are source-supported; R7's block is correctly qualified. The auditor's seven open items remain explicit: CL-133 resource-pressure qualification, dynamic host-note prefix cost, native modal actionability, mixed-artifact destination, typed proxy-refusal evidence, startup phase evidence, and redundant completed-page reads. None is silently closed by R10. Redundant reads were absent within R10 attempts; a repair's new read is legitimate and must not be globally suppressed.

Next work: make source citations usable through the existing safe chat renderer; add bounded browser startup-stage diagnostics where they can explain real delays; then address the remaining native modal boundary with exact browser evidence. Preserve current permission checks, saved-run behavior, resource accounting and finite limits. Do not reopen successful model trials merely to chase a better score. The broader roadmap and ledger remain the source of truth.
