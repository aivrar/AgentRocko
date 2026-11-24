# Component download deadline margins: C852

Three follow-up edge cases from the shadow 172420 pack-timeout review are corrected. The UI bridge's omitted timeout now honors a smaller configured per-action maximum instead of rejecting its own default. At actual pack-acquire dispatch the service clips the download allowance to the remaining request deadline less five seconds; fewer than one useful second refuses before acquisition. This accounts for time already spent before the handler and keeps cancellation wired to the original context. No deadline means the existing requested duration remains unchanged. The margin helps return a cleanup result; it is not a guarantee that every cleanup takes under five seconds.

Custom shorter H2 leases still refuse oversized acquisition timeouts before I/O and now state their actual maximum (for example, 895 seconds for a 900-second lease). No custom lease, native/archive timeout, permission, contract or download scope is enlarged.

71 targeted bridge/acquisition/deadline tests pass on final code, and Ruff is clean. These include a delayed request with clipped allowance, a shorter caller ceiling, insufficient remaining time with zero effects, omitted custom UI default, and exact shorter-lease refusal. Unchanged source lines retain their original bytes, including pre-existing mixed line endings. No new model, download, build or activation was needed for these fixes. Current source process predates them; next normal restart will pick them up.

The existing AnyGPT installation remains the same pending UI transaction, never resubmitted. Its tokenizer-only check has now matched five plain-text SentencePiece samples and every one of 21,523 added token IDs; the trained text terminator is included. That live diagnostic is recorded separately with the remaining AnyGPT work. Full creative operation remains OPEN.

Evidence: artifacts/maintenance/creative-pack-deadline-margin-20261009/manifest.json.

