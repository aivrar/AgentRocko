# C1201: local cache-usage utility continuation completed

One visible source-UI request completed the preserved cache-usage helper, including a genuine reviewer rejection, automatic repair, final verification and delivery. Qwen 3.8 27B made the edits; Codex Sol 6.1 independently reviewed. No app production files changed in this receipt. C1200 was the source under test.

Evidence: `artifacts/maintenance/harness-cache-utility-continuation-ui-20261015/manifest.json`.

## Scope and assistance

This was an explicitly requested continuation of blocked C1198, using its existing owner `c1198-cache-lead` and copy `c1198-cache-copy`. The operator selected a local worker and Sol 6.1 reviewer, provided three fresh writes and two test attempts for the same single editable file, and asked for a new task using the saved review. No solution, tool schemas or exact repair were supplied in the UI prompt. There were no follow-up messages, manual code edits or manual retries after Send. The lead prepared the detailed assignments.

The original workflow remains blocked and its grant remains unchanged. The new workflow `c1198-cache-helper-finish` is accepted after two rounds, with its completion delivered normally. This is not evidence that the original request succeeded unattended or that C1200 alone caused success.

## Delivered result and verification

- Only `summarize_cli_usage.py` changed; README and supplied tests are byte-identical.
- Final implementation: 3,847 bytes, SHA-256 `d93fd8e5e8eeb3d2d4eb3272b0f4c6bdc4b642813730ed608b9e3107a0cfeb15`. Readable retained copy: `delivered/summarize_cli_usage.py` in the packet.
- The helper aggregates provider-reported CLI cache records in one pass, validates counts, suppresses identical duplicate request IDs, refuses conflicting duplicates, and computes a weighted cache fraction. Its CLI reads UTF-8 JSONL and rejects malformed JSON with physical line numbers, no partial result and exit code 2.
- Qwen's first revision rejected nonstandard numeric JSON constants but omitted their line numbers. All ten supplied tests passed; Sol correctly rejected the uncovered defect.
- Automatic repair added the line-number wrapper. Final run `c1198-cache-finish-qwen-run-2` passed all ten supplied tests in 0.277 s. Its complete source-manifest hash `71fe8b0eec95a7bb62fe4cb4b0af74b3a5ea0beefd399d5fe0abfbaadfdc1886` matches the later current-copy scan, including file modes and unchanged tests. Sol approved this exact final file.
- Root source inspection agrees with the review. Four separate operator boundary probes on that file reject NaN, Infinity and -Infinity on physical line 3 and accept a quoted `"NaN"` string. These four probes are not part of AR's supplied test suite or reviewer execution. No unchanged green suite was rerun.
- Three writes and two test attempts were used. Each suite execution covered a different source revision. Reviewers made no edits or test executions.

The final 206-word reply identifies the exact file, test and review, gives usage, and distinguishes tested behavior from source inspection. The owned copy is the deliverable; the source repository was not silently updated.

## Context and timing

Three actual local requests contain C1200's `observed_edit_source`: exact historical source and hash, clearly marked as historical/non-authoritative, with the later saved-write hash separate. The worker even refers to that distinction in its report. All nine captured local envelopes stay within the conservative 16K accounting. This qualifies live availability; it does not establish causal necessity or a matched speed improvement.

One UI Send reached the final saved reply in **399.138 s**; terminal observation settled at 427.205 s. There were 21 completed calls (nine local, twelve Sol CLI), no recorded failed model exchange and no failed tool event. The first review rejection was a correct quality gate. Summed call time was 352.817 s. Local response counters report 68.878 generated tokens/s, 906.774 prompt tokens/s, and cache reuse in four of nine calls. These are sums of per-call counters, not concurrent fleet throughput or a causal MTP benchmark. The managed engine still used four 16K slots, MTP3 and reasoning on/1024/medium; this task does not qualify four simultaneous workers.

Cold preparation is separate: managed plan 280.543 s and load 229.300 s. The warm task still exceeds the practical 300 s target. Setup and model latency remain material; acceptance does not justify a blanket efficiency rating increase.

## Integrity, UI and cleanup

The visible browser showed active progress and then the final answer; the two retained screenshots were inspected. Normal UI shutdown closed the owned source app, managed model and browser. Cleanup reports no matching processes, closed source port, zero resource/provider reservations and unchanged resource configuration. No global WSL shutdown, Omni mutation, installed-app activation or distro build occurred.

Forty source pins are unchanged at close. Incremental export preserves all 21,166 previous events in 1,234 streams, validates all new hash links and retains 250 new events plus 106 referenced artifacts, with no unresolved references. C1198 and C1200 sealed packets remain untouched.

The shadow auditor's C214/FULL284 review accepted C1200 with no blocking defect. Its C1201 pre-send metadata correction was made before Send: the inherited starting implementation was not an unimplemented stub, and its old passing test did not cover the changed starting bytes. Both versions are retained. C215 progress mail was read, retained and archived; no final C215 report was available at that intake. Two evidence-helper preparation assertions were corrected offline; no runtime/model retry resulted. A later read-only lookup used an incorrect tracking-file path, then read the actual root file; it had no runtime effect.

## Next bounded work

The utility is complete; do not rerun it for another green result. Continue the measured efficiency work. A saved C1198 CLI-input diagnostic identifies a possible stable-prefix improvement, but it is a byte comparison, not evidence of provider cache hits or latency savings. Review the actual CLI serialization and replay contracts before any change. Keep quotas, remaining-attempt guidance and sampler changes separate unless fresh evidence makes them necessary. Broad ratings remain engineering judgments, not completion percentages or competitor benchmarks.
