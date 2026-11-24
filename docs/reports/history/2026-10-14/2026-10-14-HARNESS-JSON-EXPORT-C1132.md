# C1132: local JSON export works; automatic report repair times out

One visible UI Send used an operator-selected Codex CLI gpt-6.1-sol low lead, the unchanged Qwen27B four-slot/16K local profile and independent Grok low review. There were no operator follow-up prompts, code repairs, extra grants or manual retries. This was source development composition, not a distro build or installed-app qualification.

Qwen changed only `timing_report.py` and executed the exact approved test command once. All eleven frozen checks passed. The initial implementation remains unchanged after the automatic repair round: SHA-256 `16b7a5c4f78610560caa56b160abdcb06f5ba93a528b6dc313b0fc032c1ced67`. README, tests and input are unchanged. Saved output is in `artifacts/maintenance/harness-json-export-20261014/delivered/`.

The new worker output was prose, not unexecuted tool markup, but it falsely claimed support for `-o`, console output during file export and atomic replacement. Grok checked the actual code, correctly rejected those claims, and explicitly said they were not required by the README or passing tests. AR started its one permitted repair round automatically. That round reread files and repeatedly paged their archived results without making another edit or saving a corrected final report. The lead's 600-second workflow deadline expired. Sol delivered an accurate blocked result without another user message. This is **not an independently approved completed task**.

## Timing and boundaries

- Send to saved final blocked report: 740.008 seconds. Planning reached Run about 91.1 seconds after Send. Different task and lead from C1128; no matched speedup claim.
- 31 completed model exchanges: 10 Sol, 18 local Qwen, 3 Grok; 582,048 reported tokens and 642.018 seconds summed completed-call latency. A deadline-interrupted call is not counted as a completed exchange.
- Local completed calls: 184.938 seconds prefill, 188.405 seconds decode; 4,459 generated tokens, aggregate 23.667 tokens/sec. Positive prefix cache on 9/18 calls. Raw generation speed is only part of the delay.
- One successful edit, one actual test run, no extra test execution in repair. Qwen's first round consumed twelve turns, including many post-pass reads. The repair's six completed model exchanges were all reading; it then hit the workflow deadline.
- Sixteen context snapshots are retained. Some earlier write/test facts survive, but they disappear under later multi-page pressure. Workspace-file reads have no `observed_read` hints: that existing path handles `repository_read_range` only. Two-group allocation therefore does not by itself solve this loop.

The first-round source meets the frozen cases. Its `open(..., 'w')` write is not atomic and must not be described as crash-safe. No extra unrequested code features or tests were added to make it look successful. The completion screenshot was visually checked: the blocked report and one-write/one-test usage were visible.

## Integrity, audit and next work

All nine launch-source files remained exact. The export preserves 14,665 prior events across 874 streams and verifies 351 new events plus 230 referenced artifacts. Browser, isolated source app and local model stopped cleanly, with zero owned broker resources and unchanged resource configuration; Omni was untouched. No completed fixture test was rerun by Codex.

C170 and its mail were wholly read, including the initially display-truncated middle, and archived with exact identities. Matched custody is FULL240/C170. Its scope corrections are accepted; no rating or broad closure is added.

Next: improve exact archived workspace-file recall and its file/range hints, preserving old run versions and the full original exchange. This targets the demonstrated serialized-source paging loop rather than increasing deadlines, limits, permissions or retry counts. The broader harness operation remains active; useful learned benefit and dependable fast completion remain unproven.
