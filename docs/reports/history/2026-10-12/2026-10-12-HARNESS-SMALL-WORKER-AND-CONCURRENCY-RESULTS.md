# Small-worker and concurrency checkpoint: C980

The 27B one-request success in C979 remains valid. This checkpoint records the next failures honestly: an 8B local-worker qualification is not yet passed, and the measured parallel speedup produced no accepted work. No production source changed, no distribution was built or installed, and unchanged test suites were not rerun.

## Completed trials

| Trial | Actual work and outcome | Qualification |
|---|---|---|
| H2 | Grok created a local worker, then its CLI returned cancelled before workflow creation. No local inference occurred. | Lead/provider failure; cause unknown |
| H2b | Grok chose the fixed hosted worker alias despite the local-worker request. Sol implemented the timer, eight frozen tests passed, Grok approved and the final was delivered automatically. | Correct code and delivery; local-worker requirement failed |
| H2c | Sol's CLI returned a terminal failure before creating a workflow. No local inference occurred. | Provider failure; cause unknown |
| H3 serial | Two 8B source-inspection workers ran serially; Grok rejected incorrect or unsupported claims. | Quality failed |
| H3 parallel | Same independent tasks on two real 8B slots; Grok again rejected incorrect or unsupported claims. | Real overlap, quality failed |

H2b's edited file is `64ec1e13427eef19c6e1a6d686dcc66b7a727a86d5b14bfddc0bb4a7d874db38`; the README and tests still match the frozen originals. Public saved test evidence contains eight passes, exit zero. The operator inspected the implementation and saved records; this checkpoint did not rerun those tests. Recorded worker identity is `openai.codex-cli / gpt-6.1-sol`, not local Qwen. Fixed route names describe roles, not locality.

H2's CLI exited zero with an explicit cancelled result, without a caller stop or elapsed task deadline. H2c's terminal failure led AR to stop its CLI child; the resulting process signal is not proof of user cancellation. Neither record justifies assuming expired credentials or a specific upstream fault. Bounded diagnostics did not recover a useful cause; no repeated blind retries were sent.

## Concurrency and resources

Both H3 trials used Qwen3 8B Q4_K_M, stock llama.cpp, reasoning off, two available 16K slots and Q8 cache. They were operator-planned read-only workflows, not autonomous lead planning. Each worker inspected one frozen source extract; the reviewer inspected both. An eight-case private oracle was frozen before inference. No workspace edits, test commands or network fetches occurred.

| Measure | Serial | Parallel |
|---|---:|---:|
| Worker model-call envelope | 37.131 s | 24.753 s |
| Overlapping worker model calls | 0 s | 8.727 s |
| All-model envelope, including review | 244.392 s | 150.607 s |
| Accepted workflow outputs | 0 | 0 |

The worker envelope is about 33% shorter in this one pair. Runtime logs also show two slots processing concurrently. This is not a reliability rate or an accepted-throughput improvement. Errors included invented URL decoding, unsupported safety claims and missing source references. Both reviews are valid rejected verdicts, with no review-frame error. A rejected review may be absent from the workflow's accepted-output projection while remaining available in the public operation record.

The resource observer recorded 18 successful host reads, slowest 609.6 ms. The 3090 used roughly 7.4 GiB and reached 84% GPU utilization; the 3060 remained on its desktop load. WSL reported substantial available RAM. These are WSL/GPU observations, not a Windows-wide responsiveness or CPU-pressure proof. Live Stop during concurrent inference has not yet been qualified.

## Setup and evidence limits

The serial helper made three pre-inference setup mistakes: an unsupported preview argument, a reviewer with the wrong capsule kind, and a conversation option not accepted for reviewers. Corrected setup used the normal public Run request. Failed setup records and the unused test agent are retained. No failed workflow was relabelled successful, and no operator modified model-written solutions.

`worker-wave-export/` contains 553 new harness events across 64 streams, preserving 433 baseline events, and 146 new blobs with no unresolved references. Counts include intermediate H2 exports, so those must not be added again. This proves this harness store's exported history, not every app store. C978 and C979 manifest identities are pinned explicitly in this checkpoint.

C76 shadow letter and its complete linked report were read, acknowledged and the letter archived. It confirms the narrow C979 pass and identifies worker-route compliance and clickable artifact access as remaining gaps. It recommends an explicit user-set worker constraint instead of parsing arbitrary prompt prose or trusting route names.

## Work continuing

H2d is a fresh one-request Grok-led coding trial using the same 8B model with normal reasoning enabled, with no operator follow-up. It is deliberately excluded from this sealed checkpoint. One justified profile change is not permission to retry indefinitely. S2 remains in progress; S3 has mechanical overlap evidence but lacks accepted useful parallel work. Steering, bounded research, other distinct ready model lanes, efficiency fixes and final ratings remain open. No universal 10/10 claim.
