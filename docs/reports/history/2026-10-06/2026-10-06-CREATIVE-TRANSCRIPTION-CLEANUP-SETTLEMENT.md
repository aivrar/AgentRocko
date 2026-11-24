# C637: retained transcription cleanup follows durable outcomes

Recorded the shadow review of C636 and fixed AR-C636-01 through AR-C636-03. Settlement now checks the committed receipt state. A receipt-read failure after proven completion preserves cleanup; an ambiguous dispatch commit or failed settlement write keeps the worker/input reserved. Released known pre-dispatch failures from earlier gateway generations can be retired without making their old IDs admissible again. Confirmed creation refusal releases the logical input reservation while preserving any foreign file; uncertain removal of owned input stays charged.

Six fault/cleanup/restart cases pass on final code. The prior23 receipt cases also passed after the source change:29 distinct cases across separate runs. Five initial new assertions mistakenly expected a private quota field in the public observation; corrected tests inspect only their isolated SQLite state. Ruff is clean and unchanged source-line bytes are exact. No app, model, GPU, build or activation. Application recovery is being integrated separately; this does not settle C628's older uncorrelated attempt. CR01-CR10 remain in progress.

Shadow reference: shadow_auditor/2026-10-07_C636_retained_ASR_protocol/RETAINED_ASR_PROTOCOL_AUDIT.md. Evidence: artifacts/maintenance/creative-transcription-cleanup-settlement-20261006/manifest.json.
