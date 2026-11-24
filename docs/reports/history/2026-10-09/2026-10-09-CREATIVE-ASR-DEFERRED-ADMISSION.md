# C873: retained ASR resource deferrals

A real final-mix transcription received503 from Whisper; the uploaded-ASR gateway discarded its response body and exposed500. No transcript was saved. The exact resource reason in that original response is unproven; the native endpoint has a typed no-effect pressure refusal path, separately reproduced in tests. The older unknown attempt is not rewritten or silently retried.

Uploaded ASR now shares the existing explicit no-effect pressure validator. Its async wait is capped at30 seconds, within the unchanged600-second private-call deadline. Each attempt rechecks the same process/reservation; cancellation and ownership changes stop waiting. Only503 with the exact worker ID, native_effect_started=false and host-pressure code is retryable. Unknown failures, transport errors and malformed responses retain uncertainty. Results/error bodies remain bounded. The public180-second upload budget is unchanged; retained-result recovery still applies after response loss.

If every reply refused before inference, the gateway durably records that exact-worker refusal, then releases its reservation and staged input. The app reports a known rejection; an explicit new request is possible. Losing that refusal response is recoverable by reading the saved receipt without inference. This cannot retroactively settle unknown or mismatched-worker attempts.

Verification: two regressions fail on the saved old _asr_infer.83 distinct targeted tests pass across the gateway, receipts, recovery, terminal errors and existing synthesis pressure paths. After test-only fixture-import/style cleanup, all13 new cases passed again; the other production/test bytes are unchanged since the83-case run. Ruff clean. A post-test byte audit restored one unchanged CRLF blank line; no executable content changed and no test was repeated for that newline-only correction. Unchanged source lines keep exact line bytes, including the server's existing mixed endings. No protocol version, database schema, permission, dependency or routing change.

Live status: the original CPU Whisper was observed at one-core affinity, nice10, native thread pools1. Source C872 exited0 through UI shutdown; its visible browser closed with zero workers/resources. New source startup and final mixed-audio verification follow. No package build, installation, activation, paid generation or GPU LLM.

Limits: old unknown ASR outcomes still require honest reconciliation; this patch does not infer non-execution from a bare503 or forge an old completion. Final-mix intelligibility, music-only cancellation and final checklist reconciliation remain open.

