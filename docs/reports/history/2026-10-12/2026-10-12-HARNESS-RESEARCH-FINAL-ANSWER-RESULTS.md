# C1017 — Reject a research non-answer before review

The R3 research worker's final output was only a printed `<tool_call>` block. It was not executed, but the old runner accepted it as completed work and spent an independent review discovering that it contained no answer. New public-research runs now persist `public_research_final_format: 1` before execution.

That guard applies only to the public-research worker phase, a non-JSON final response, no structured tool calls, and a turn whose tools are closed. The entire unquoted response must consist of closed call-template blocks naming an actually registered host tool. It recognizes the observed XML-style block and the corresponding JSON-in-tool-call template. It never executes the text or turns it into an action.

The runner reports `invalid_tool_protocol` before recording a completed workload. The raw provider result remains durably observed with its real `stop` finish reason; there is no invented transport failure. Existing time, action, context and turn limits remain. There is no ninth turn or automatic permission extension.

Quoted/fenced examples, explanatory prose, arbitrary XML/JSON, unknown tool names, other phases and open-tool turns remain outside this narrow check. Older runs without the new saved marker still replay their prior result. This does not claim to detect every unusable answer or change historical R3 acceptance.

## Evidence

- The exact 137-byte R3 output hashes to `21f99fdf01149c3955c236d9a93eec88c35efead2c068bf57699fa2d73ce088d`.
- A no-network, no-real-model comparison executed the saved pre-change runner and current runner with that same response. Before: completed, one provider fixture call, no tools. After: typed refusal, one provider fixture call, no tools and no completed receipt.
- The final new regression file passes **14 tests**. It covers raw-receipt preservation, exact replay, prior effects not repeating, legacy completed replay, quoted examples, phase/format boundaries and an actual workflow blocking before the independent reviewer starts.
- **25 related protocol-recovery, empty-response and public-research cases** passed in the earlier combined run on the same final production code. That run also exposed a test-only assertion that compared an initial outcome with a replay outcome without accounting for its `replayed` flag; the final file corrects it. Do not add overlapping runs as unique tests.
- The comparison helper initially referenced the composition function in the wrong module, before any fixture provider call. Its corrected comparison and original error log are retained.

No tool schemas, routing version, published API, dependencies or permissions changed. Unchanged line endings are preserved. No real model run, browser launch, app build, installation or activation was needed for this slice.

The next bounded qualification is a different, coherent known-URL research task with the smaller ready local worker. The lead and reviewer remain separate, and the new source evidence must support the verdict. No repeated search-provider denial loop or fabricated learning candidate is justified. Useful learning remains unproven: the current repeat failures called for product fixes or controls already in the standard instructions.

Evidence: `artifacts/maintenance/harness-final-answer-20261012/checkpoint-C1017/manifest.json`.
