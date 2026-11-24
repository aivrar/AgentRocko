# C1042 — saved research live trial R14

R14 did not complete the user's research request. Sol6.1 created and ran the workflow from one ordinary UI message, Qwen3.8-27B fetched seven official-source pages, and the worker reached its task deadline before saving an answer. Independent review and saved-source repair never ran. The final chat correctly reported incomplete research; this is not a live qualification of C1041.

The operator prepared the routes, loaded the existing stock 2x32K Qwen configuration, opted into eight shared public actions and sent the request once. No source URLs, offsets, answer, tool names, follow-up prompts or approval clicks were supplied by the operator. The lead itself supplied three official URLs and a detailed assignment. Criteria were frozen before Send. No source changes occurred during the run.

## Evidence and cost

- Packet: `artifacts/maintenance/harness-saved-research-live-20261012/`.
- Normal UI request to final chat: 490.240 seconds, excluding cold setup. Sol: nine observed calls, 175.881 provider seconds, 492,382 reported tokens. Qwen: seven observed calls, 136.505 provider seconds, 101,791 reported tokens. These are observed result totals, not a complete billing account of any interrupted call.
- Seven public reads succeeded; the eighth failed during the task timeout. Four successful reads used nonzero source offsets. All successful page text hashes verify. No recommendation artifact was saved; no reviewer was called. Timing attribution beyond the observed calls is not inferred.
- All 7,704 previous events are exact prefixes. 187 new events, 50 new blobs, 484 streams; event chains and referenced artifacts verify. Frozen source fingerprints match.
- Visible Edge used AR's BrowserControlRuntime. The terminal screenshot shows the earlier queued message within the chat scroll viewport; it does not itself show the final failure. The saved transcript and shutdown-confirmation DOM show the actual final failure message. No screenshot claim of success.
- Normal UI shutdown completed. Source process exited; scoped Linux inspection found no test app/llama-server/browser worker processes. AR's Windows browser controller reports zero remaining owned sessions, workers or resources. This is scoped cleanup, not a whole-system ownership proof.

## Audit and next work

C115's entire letter and linked report were read; hashes and archive location are in `audit-C115-ack.json`. The letter was archived exactly. Its remaining material requests are explicit prepared-round membership, foreign-output provenance and recovery reassignment, interrupted reply-budget replay, and real worker/reviewer fit. C1041's source tests remain valid; R14 provides no evidence for the last live gate.

Do not repeat this run unchanged or call research complete. First finish the bounded evidence/replay checks. Then use the saved trace to choose a small intervention that addresses deadline consumption and repeated retrieval, with explicit freshness semantics if saved-source recall is added. No full distro build, activation, new model or dependency was used.
