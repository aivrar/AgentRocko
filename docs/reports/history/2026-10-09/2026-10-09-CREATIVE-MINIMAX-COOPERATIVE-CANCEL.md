# MiniMax cooperative cancellation: C876

The shadow auditor's current C842 / SA-MINIMAX-CANCEL-WAIT-01 is fixed in source. A signal now marks this worker as stopping without waiting for its generation lock. Native forward boundaries stop the next AR/backbone, diffusion or vocoder step; late stop checks prevent a cancelled output being published. Temporary hooks are always removed, only the exact newly created job directory is cleaned, and existing products stay intact. The worker cannot restart work after this stop flag. Parent exact process containment, stop confirmation and resource-lease release are unchanged.

The installed Diffusers AR loop calls language_model.model directly, so the fix checks that backbone as well as the top-level modules. This does not preempt an executing native kernel, load or offload; parent containment still supplies the final bound. No full MiniMax cancellation-duration or throughput claim, and no changed API, tool catalog, permission, model, dependency or admission limit.

Verification:21 distinct final passing cases. The first final-source run covered20 cases; adding the real worker signal-wiring regression made the new test file6 cases, all6 passing on its final bytes. Do not add those totals together. Ruff clean. The five original new tests fail on saved old source; three expected thread warnings from pytest.fail are retained. Unchanged source-line bytes are exact. Tests used isolated outputs/fake native boundaries, no GPU or weights. The source app is still running for the separate MiniCPM test, not for a MiniMax live claim.

The full remaining operation continues: MiniCPM FSQ buffer restoration has separate source and real-library CPU evidence, but the UI model start is currently encountering intermittent CPU/stale-headroom refusal before effects. That guard has not been bypassed. Remaining optional backend/capacity and installed-delivery gates are unchanged. No build/install/activation.

Evidence: artifacts/maintenance/creative-minimax-cancel-20261009/manifest.json.

