# Four local slots loaded; useful four-way work remains unqualified

C1100 uses unchanged C1096 production source. The stock llama.cpp runtime loaded the existing Qwen3.8-27B Q4_K_M model with four slots, 65,536 shared context and an actual 16,384 tokens per request. Runtime readback and the visible Models screen agree. This qualifies loading and reported capacity only: no local model call occurred.

## Frozen task and resources

The operator supplied four independent stub modules, explicit interfaces, 21 frozen unittest methods, eight writes and three test attempts. The untouched stubs fail with 49 subcase errors across those 21 methods; this is fixture validation, not a model result. The single UI prompt asks Rocko to implement the modules concurrently with local workers, run the checks and obtain independent review. The lead chooses its graph. No operator follow-up, code repair, deadline increase or unchanged retry followed Send.

The managed load is s7-qwen27b / local.s7-qwen27b / qwen3.8-27b-s7. It uses four slots, q8 KV, reasoning off, no speculation, flash attention, four CPU threads and a 2:1 split across the 3090 and 3060. Existing admission reserves 20GiB RAM and 22GiB/8GiB VRAM. Plan-time checking took 246.65s, loading 221.64s and readback 0.21s. These setup costs are separate from task timing. No new model or engine was downloaded, built or installed.

## Failure before any local work

Sol 6.1 low completed five calls and 19 tool calls, created four local workers and an independent reviewer, then its sixth call timed out at 120.006s. No workflow or Run request was created. No file was changed and no test ran.

Completed calls report 152,328 input tokens, 2,561 output tokens and 112.146 summed call-seconds. The failed call has no terminal usage and is not included as a successful call. Failure occurred 247.723s after the saved user event; the observer settled 272.594s after Send, well before its nominal 900s observation limit. The observation limit did not force a 15-minute wait after failure.

The bounded native diagnostic captures 301 stdout bytes and 143 stderr bytes, with thread/start protocol activity but no terminal answer. First stdout was observed around 1.94s. The child was terminated and its owned cleanup confirmed. Captured counts and hashes do not identify the upstream cause. This is not evidence of a Qwen, local-context or four-slot execution failure. No raw credential or unrecognized provider text was copied into the packet.

## Evidence and limits

The compact export preserves 11,662 old events across 733 streams, validates 98 new events and 25 artifacts, and resolves every artifact reference. failure-self-audit.json and qualification.json record the absence of local work. C1101 is a separate operator-selected Grok-lead attempt on the same loaded pool, not automatic fallback or completion of C1100.

Both attempts shared one visible AR-governed Edge and one source app. After them the exact idle route was released through the UI, the app shut down normally, and browser/controller and Linux cleanup report no owned workers, source listener or broker reservations. Resource configuration is unchanged. No global WSL stop or Omni mutation occurred. Immutable installed-image startup was not exercised: the source-development launcher validates actual shared dependencies while bypassing packaging reconciliation in test composition. This is not installed-app qualification.

Evidence: artifacts/maintenance/harness-four-slot-code-20261013/. Source, frozen criteria, original fixture, model configuration, runtime readback, failures and cleanup are retained. There is no four-way quality/throughput pass or general rating increase.
