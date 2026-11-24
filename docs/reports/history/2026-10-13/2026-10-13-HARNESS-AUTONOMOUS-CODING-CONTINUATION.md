# C1077: autonomous coding completion, with an efficiency miss

One visible browser request finished both download-queue helpers, including independent review and automatic final delivery, without a follow-up prompt, manual retry, model substitution, or renewed permission. This is a bounded autonomy pass, not an efficiency pass: the final reply took 1,955.20 seconds (32 minutes 35 seconds), exceeding the original 1,500-second observation allowance. The extra 300-second read-only observation also expired. Subsequent read-only collection established completion; no execution budget was extended.

## Setup and outcome

The operator selected a portable Grok medium lead, local Qwen3.8-27B Q4_K_M workers on two 32K slots with reasoning disabled, and an independent Codex gpt-6.1-sol medium reviewer. There were four frozen files, not the five mistakenly mentioned in the early auditor letter. The user prompt requested both implementations, concurrent workers where useful, the supplied tests, review, and correction. It did not prescribe the graph or implementation. Grok itself supplied detailed implementation bodies to its workers; this is not evidence that the workers independently designed the algorithms.

Grok chose two concurrent editors, a dependent test worker, and one shared reviewer. It requested Run after 587.85 seconds and 33 earlier tool calls. Local provider-call intervals overlapped for 92.17 seconds. This is real overlap, not a matched speedup measurement.

The first implementation passed the eleven frozen tests, but Sol found that Unicode digits could reach an invalid integer conversion. The first repair still failed on an oversized integer string, which Sol also identified. Qwen then fixed the conversion correctly. In the next test step, however, Qwen read an older test receipt and falsely named a nonexistent new run. Sol detected the mismatch and the workflow blocked at its existing repair limit.

Grok received that result and independently created a test-only continuation. Qwen executed the exact approved command against the repaired files, all eleven tests passed, Sol approved, and Grok delivered the result. The original blocked workflow remains unchanged. Four of eight allowed writes and three of four test attempts were consumed. Three executions of eleven tests are not 33 distinct tests.

The test tool was advertised on all three questioned checker turns. This was not a missing-tool defect. The original test assignment's instruction to reuse an identical saved run was ambiguous about changed source; current-source evidence should be explicit rather than inferred from a worker's prose.

## Evidence and verification

- Packet: `artifacts/maintenance/harness-lean-code-task-20261013/`.
- `criteria.json` freezes the prompt, four original files, grants, models and observation limit before Send.
- `qualification.json` joins the unique owner user event to both workflow definitions, their operation rounds, and the lead's actual request IDs. It excludes unrelated history from usage and timing.
- `code-export/receipt.json` verifies 9,817 prior events as unchanged prefixes, 684 new events, all event hashes and referenced artifacts. The incremental export stores 235 new blobs rather than duplicating old history.
- `deliverable/` contains the two final implementations and the unchanged test/README files. `self-audit.json` records final source pins, protected files, signatures/docstrings and the two reviewer-discovered edge cases.
- Final `retry_delay.py`: `9d49dac42e49d627f51ee163efbd3a378b83a3d6b5464e3eb4b0f4f3507d9a2e`. Final `chunks.py`: `e219dce75d6e5724368ad0d3b57239fc84dd84f0e877d394df849c2c6bcb874c`.
- The fresh passing receipt is `run-checks-current-1`, record `f1b11d7ebeb943f91cd685363a2efaa49a6540fa959c07b2fe908be3d5ec174e`, tested source `bd8c73d1f9dffdeccbde829625d7662b58f36fc83ea7de45ed7d4cce1b32ad31`.

There were 59 completed provider calls: Grok 16, local Qwen 33, Sol 10. Reported prompt/completion counts were respectively 814,230/54,213, 316,887/8,664 and 470,560/4,837. These are provider counters, not measured billing, cached-token savings, or a diagnosis of latency.

The final accepted answer was present automatically in the browser DOM before refresh. The final screenshots retained an older chat scroll position and do not visually prove the accepted answer. The DOM export does. One visible Edge window was used, then closed through AR's browser controller. Normal UI shutdown left zero owned processes, broker reservations and activities; the 3090 returned to zero MiB. No global WSL shutdown or Omni mutation occurred. No application build, install, activation, or production edit occurred in C1077.

## Self-audit and limitations

C139 and C140 letters and linked main reports were read in full, acknowledged with their exact identities, and archived. C140's historical C1062 correction is retained: that earlier tester read old results; another worker had actually run the repaired suite. It was not a demonstrated false acceptance or a same-ID execution replay.

Helper corrections are retained: a setup source-pin shape assumption was fixed before Send; a partially written UI result caused a read-only JSON decode error and the same result was read after completion; initial time-window observation was replaced by exact owner/request/round attribution in the final qualifier. The auxiliary tool observer is not the authoritative complete lead trace. The final seal covers the final helper bytes, not just their copied ancestors. Neither an observer timeout nor a settled terminal status is treated as success by itself.

The fixtures are small. This does not establish arbitrary project completion, general local-model competence, faster orchestration than competitors, or installed/native acceptance. The next focused improvement is current-source test evidence using existing workspace reads and receipts, preserving historical results and exact execution idempotency. Do not rerun this long task unchanged.
