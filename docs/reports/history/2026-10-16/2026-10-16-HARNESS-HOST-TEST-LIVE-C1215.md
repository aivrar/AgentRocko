# C1215: native author, exact host test, independent review

One visible AR browser request completed without a follow-up or manual retry. Qwen3.8-27B implemented the offline retry planner; the exact granted host test ran without a model; Codex gpt-6.1-sol independently reviewed and approved; the lead delivered the result. Source only: no app build, installation or activation.

## Evidence and limits
- Final delivery: 316.892 seconds; settled observation: 342.581 seconds. Four native Qwen calls and ten Sol calls; no Grok/Astra call. One authorized file write, one test run, eight frozen tests pass. Only retry_plan.py changed, SHA-256 e18a3b369cd0a4b7affed028a0fa07f1a628216381d560bdbd4989d0a3148015.
- Host stage: 1.723 seconds from running to completed, zero model calls, one original-grant reservation. Exact typed output matches the canonical test record; no model-result fingerprint is fabricated. Native test output: 106 bytes, SHA-256 698d16d7b93c4bd9707d3cfacda6fb1e0fea99ed0cda6e69bedc42772940540a. The reported 0.001-second unittest body is not total sandbox/stage time.
- Qwen generated at a weighted 68.211 tokens/second over four calls; this is per-call engine decoding, not parallel fleet throughput. Three calls reused prefix cache. The immutable final source and all four request/wire envelopes were checked against the actual 32K capacity.
- Cold preparation remains separate: plan 222.705 seconds, load 224.057 seconds. This run does not prove a cold-start optimization or a matched end-to-end speedup over C1213.
- The user/operator supplied the fixture, frozen contract/tests, roles, explicit host-stage request and four-write/two-test grant. Sol built the actual task plan. This proves execution of that mode, not unprompted discovery of it.
- Complete implementation, frozen tests, review and final answer were read manually. Input validation, unused-tail validation, exact integer arithmetic, inclusive budget and no mutation agree. Mixed numeric native rounding/overflow and bounded test coverage are disclosed. No project tests were rerun after success.
- The new source feature's restart/reviewer-repair boundaries remain C1214's targeted-test claims; they were not exercised by this successful one-round run.

## Integrity and cleanup
All 60 launch pins match at clean close. All 22,823 prior events across 1,332 streams remain exact prefixes; 205 new events and 56 referenced artifacts verify. The old C1213 workflow remains blocked with the exact original completion. Its settled disposable copy was retained completely (five files, three canonical test records), then normally retired to free the 64-copy test limit; physical copy/test rows were intentionally removed, not claimed untouched.

Normal UI shutdown closed the source app, owned model and visible Edge. Broker workloads, processes, activities and provider reservations are zero. Omni and the 3060 were not changed. The terminal screenshot was visually inspected. No copied credentials, model download or extra provider test was needed.

Preparation mistakes and the initial guarded close refusal are retained in operator-setup-corrections.json and operator-finalization-notes.json. None resulted in a duplicated Send, model load retry or changed task evidence.

## Next material issue
Shadow C233/NEW-19 identifies a real coordination risk: an author still has run_tests and can consume a test attempt intended for a dependent host stage. It did not occur here (zero author test reservations), with explicit task guidance. Next: a versioned, host-aware author tool exclusion, with ordinary and older saved workflows preserved; targeted tests before any new live experiment. Do not increase grants or hide a refusal.

The nine ratings remain evidence-weighted, not a claim of perfect reliability or GitHub superiority. This strengthens the speed/flow evidence, while useful learned-skill transfer, broader autonomy and tail latency remain qualification limits.

Packet: artifacts/maintenance/harness-host-test-live-20261016. Key files: qualification.json, host-stage-proof.json, actual-plans.json, actual-outputs.json, canonical-test-results.json, final-answer.md, measurements.json, code-export/receipt.json, prior-workflow-preservation.json, source-at-clean-close.json and operator-ui-resumed/code-terminal.png.
