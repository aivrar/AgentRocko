# C1079: Rocko correctly distinguishes fresh and historical test evidence

In the visible source UI, the existing Grok lead received one ordinary follow-up: "Before I use these helpers, check the files as they are now and tell me which saved test result covers them. Do not edit files or rerun tests."

It correctly identified `run-checks-current-1` as the only retained test matching the current files, read its exact command and result, and rejected the two older receipts as coverage for the repaired source. It explicitly explained the new distinction: the receipt's `current_source_checked: false` describes historical execution, while the current copy comparison binds that receipt to today's files. This was an actual tool read, not a repeated answer from chat history.

The current source digest, all four files, retained test records and permission counters were identical before and after. All 15 tools were reads or schema lookups; no approval was requested. There was no local-model load, worker delegation, code edit, test execution or added grant. The visible screenshot shows the delivered answer and completed state, and the full DOM/transcript retain the answer.

## Time and limits

The user event to final answer interval was **135.49 seconds**; the observer noticed terminal state at 143.43 seconds. Four Grok calls totalled 125.77 seconds of reported model latency, while the 15 tools totalled 4.46 seconds. These are separate measurements, not an attribution of every remaining millisecond.

Four schema lookups were needed because their schemas were not exposed yet. The initial page preferred previously used workflow tools from this conversation. That is a possible selection-efficiency tradeoff, not evidence of lost permission or a failed tool. Do not change ranking rules or reasoning levels blindly from this one example. Model speed remains a material limit; this result does not establish a general speedup from C1078.

This is a small, operator-requested read-only qualification on completed work. It is not a second autonomous coding task or an independent quality review. The setup retained the prior Grok medium portable route, 131K declared context and finite 240-second call limit. No full application build or installed/native qualification occurred.

## Evidence and cleanup

Packet: `artifacts/maintenance/harness-test-evidence-ui-20261013/`. Criteria and source identities were frozen before Send. `qualification.json` joins the exact new request to its model/tool stream and verifies the actual `test_evidence` response. `code-export/` verifies prior history as unchanged prefixes and saves only new events/blobs. `tool-visibility.json` contains the four exact catalog selections for this request.

The first UI-view command was queued while source startup was still in progress; its command helper returned pending, and the same completed view was subsequently read. No action was resent. The offline qualifier initially omitted two legitimate read tools from its allowlist; inspecting the actual calls corrected that reporting helper. No production change or live retry was needed.

Normal UI shutdown and browser closure completed. `linux-cleanup.json` confirms no source/model processes, no active broker workload/process/activity/quota reservations, a closed source port and an unchanged resource configuration. No global WSL shutdown, credential copy or Omni mutation occurred.

The next useful performance qualification is a bounded matched serial/parallel comparison with correct, independently checked local-worker output. Existing overlap alone is not a speedup, and repeated successful coding exercises are unnecessary.
