# C1046 — Accepted local research, incomplete delivery

R15 proves a narrower unknown-source research task can be answered by the local 27B worker and independently approved by Grok. It does **not** prove one-request completion: the lead's Codex CLI failed while delivering the accepted result, and one explicit assisted follow-up failed too. No blind retry follows.

## Setup and result

One visible Edge window used AR's browser controller and normal UI Send. The user-style request asked about cancelling a running Python Future versus executor shutdown with cancel_futures, with no URLs, tool names, plan or answer provided. The operator selected this smaller task and prepared the routes/owner/Full auto grant; the hidden acceptance criteria were frozen before inference. Sol used gpt-6.1-sol medium, Grok reviewed, and stock Qwen3.8-27B Q4_K_M ran with two 32K sequences, q8 KV and the existing 2:1 GPU split. This is the source development composition, not an installed-app or build qualification.

The lead created and started `r15-stop-guidance-v1`. Qwen made four successful official-page reads and returned a correct distinction: cancellation does not interrupt an already running function; cancel_futures affects queued work; wait=False does not kill work; cooperative stop and cleanup are needed. Grok independently approved the exact saved output in round 1. No manual approvals or operator follow-up were used before this result.

The completion notification's lead call failed at turn 2 with `_NativeCliTerminalFailure`. The redacted event records error/turn.failed and a 497-byte stdout fingerprint, but no recognized structured reason. The adapter's -15 return code follows its terminal handling and is not evidence of an external kill. Authentication, network or context causes are not established. A single separate UI request to report the already completed work also failed; it did not rerun research or review. The UI briefly reconnected, then showed live updates and an accepted team result alongside the model failure; causality with the CLI error is not established.

## Costs and evidence

Completed observed calls only: Sol 8 calls, 171.99 provider seconds and 444,453 reported tokens; Qwen 5, 90.14 seconds and 40,883 tokens; Grok 1, 87.78 seconds and 35,900 tokens. Failed-call usage is unknown. The terminal observation was 444.23 seconds after Send; there is no final-answer latency because no final answer was delivered. Cold setup is excluded from that interval. No controlled speedup or attribution to C1045 is claimed.

Initial incremental export preserves 7,891 prior events, adding 165. The assisted export preserves all 8,056 and adds 17; hash chains and direct/nested artifact references verify. Worker output `f6661d9e9e5657715816d17c163290880f9d04d024bde16a816f43d7d58c4f69`; review `76aa67f80cb193ccb99aafe4ad333f319c9a59094ca947ed37127f7e51e14697`. Source hashes stayed unchanged throughout. Normal UI shutdown and controller cleanup report clean; the scoped Linux inventory found no test app, llama server or known browser worker command lines. No global WSL shutdown or unrelated workload changes.

## Audit and next work

C117's entire letter and linked report were read, hash-ACKed and the letter archived. It confirms the recent saved-evidence boundaries and identifies browser open holding the runtime lock during resource admission. Fix that boundary with deterministic concurrency/shutdown tests; preserve admission/refusal, lease and cleanup safeguards. CLI delivery remains an open provider-recovery qualification, not a reason to discard the accepted research or rerun the worker. Broader research, concurrent speedup, held-out learning and installed/native qualification remain open.

Evidence: `artifacts/maintenance/harness-cancellation-research-live-20261013/`. Start with final-qualification.json, qualification.json, both export receipts, saved-delivery-diagnostic.json, assisted-delivery.json, audit-C117-ack.json, linux-cleanup.json and operator-ui. r15-sent.png and r15-terminal.png were visually inspected; the later DOM records the recovered live connection. The source launcher, prompts, configuration and frozen oracle are included. Earlier sealed evidence is unchanged.
