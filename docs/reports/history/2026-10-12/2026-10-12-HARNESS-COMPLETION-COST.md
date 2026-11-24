# C1033: repair-result visibility and measured completion cost

The existing operation read now includes bounded previews of unchanged worker outputs reused by a repair. These are separate from the current operation's output receipts. No output is marked accepted merely because it is inherited; workflow completion and independent review remain authoritative.

## Why this change

Recomputed from sealed R10 evidence, without another model call:

| Role | Calls | Provider seconds, summed | Reported tokens |
|---|---:|---:|---:|
| Sol 6.1 lead | 10 | 149.039 | 533,684 |
| Grok review | 2 | 157.965 | 61,434 |
| Qwen3-8B workers | 6 | 55.774 | 28,363 |

Warm send-to-answer was 372.363 seconds. The union of provider intervals was 339.284 seconds; summed intervals overlap and cannot be added as wall time. Token counts do not measure billed tokens, cached tokens or prefill cost.

During completion, the lead read the repair operation, then the workflow to find a reused result, then that result's original operation. These were legitimate reads, not repeated polling. The new preview makes the reused result discoverable in the first read when it fits. Removing later calls or improving latency is a counterfactual until a live run exercises it; no speedup is claimed here.

## Boundaries

- Existing owner `read_content` check runs before previews and again before returning. Metadata-only readers receive no new plan or output content.
- Each inherited receipt must exactly match a completed worker attempt in a source operation with the same owner. Changed/foreign receipts refuse.
- Every workload present in the current plan is excluded from inheritance, even if its replacement result is absent. Old failed or superseded work cannot silently become the current answer.
- Current previews retain priority. Inherited pages use only the remainder of the existing 16,000 encoded-byte preview budget, with at most eight references. This is a page budget, not a claim that the entire operation envelope is 16,000 bytes.
- Truncated pages keep character offsets, original operation IDs and exact artifact/model provenance. Read locators remain available if no page fits.
- No prompts, policy versions, tool contracts, permissions, stored notices or completed records change. Actual future observations may include the additive preview fields; saved results remain exact.

## Verification and self-audit

The pre-fix regression failed because `inherited_output_pages` was absent. Final source is covered by 68 distinct targeted cases: the initial combined run had 65 passes and three fixture mistakes; after correcting only the new test file, all nine cases in that file passed. The other 59 cases need no repeat because their source/tests were unchanged. These cover operation observation, preview capacity, assignment reads, partial work and review history.

Fixture mistakes are retained: the denied-reader probe initially prohibited the graph artifact needed to reconstruct metadata, and two partial-page cases provided less space than the page's provenance metadata. The corrected tests still require no unauthorized plan/output reads and exact byte-bounded continuation. They do not relax production checks. Final F-lint is clean; unchanged source lines preserve their endings and `pyproject.toml` remains unchanged.

Self-audit: reviewed original receipt validation, permission loss during inherited reads, same-owner boundary, missing current results, Unicode/control-character encoding, tiny budgets and source continuation IDs. Existing completion/repair authority remains separate. The extra source verification is bounded but has not been benchmarked; a repaired read may verify up to eight prior outputs. There was no model/browser/app build, install or activation for this change.

## Shadow review and next work

Read the complete C112 letter and linked report, including the middle section omitted by the first tool display. The exact pair is pinned in this packet and the read letter is archived. C112 supports the prior scoped corrections and identifies four browser correctness gaps plus repeated terminal-history projection. Browser timeout, custom checkbox state/action and live upload guards are next. History and host-prefix performance changes require evidence and safe invalidation; no guessed cache policy is introduced.

Evidence: `artifacts/maintenance/harness-completion-cost-20261012/checkpoint-C1033/manifest.json`. The broader one-request local-worker/autonomy objective remains active. Installed/native, unknown-source research, broadly useful learned skills and universal model quality are not qualified by this checkpoint.
