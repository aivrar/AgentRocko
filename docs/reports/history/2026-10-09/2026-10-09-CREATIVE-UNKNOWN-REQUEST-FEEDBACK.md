# C840: Accurate pending-request guidance and conflict reconciliation

Normal pending Omni generation no longer displays the lost-outcome warning. Unknown-outcome help directs users to restore the original settings or refresh status; it no longer recommends a disabled Cancel control. Resource-wait cancellation guidance remains, because Cancel is available there.

The accepted-original replay UI fixture now receives the actual typed HTTP409 `omni.indeterminate_prior_attempt` failure and reconciles through read-only operation status. It preserves both request identities and payload, permits recovery of the accepted original and prevents a replacement until terminal status. No automatic retry, permission or backend change.

39 final UI cases pass, including pending feedback, lost acknowledgement, stale clicks, changed settings, typed conflict and terminal reconciliation. No additional model call. Source files preserve all unchanged line bytes. The current visible app has not yet reloaded this UI revision; normal restart/reload qualification remains in the full-closure packet. Full26-row operation remains OPEN.

