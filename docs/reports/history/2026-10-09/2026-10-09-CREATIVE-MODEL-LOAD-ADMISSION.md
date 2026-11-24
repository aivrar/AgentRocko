# C802: durable pending model-load admission

The resource broker now fences one cold model allocation at a time across processes. This covers native inference startup, generic Omni model loading and MiniMax loading. A successful readiness response ends the exact loading phase while keeping the model's resource reservation. Already-ready models can continue under the existing capacity checks; this is not a permanent one-agent limit.

A lost response or timeout retains the phase. Reopening the broker does not forget it, and an expired lease with live owned processes remains cleanup_required and continues to hold it. Confirmed owned process cleanup releases the lease and permits a later load. An exact phase token and lease owner prevent a stale completion from releasing a newer load. Only one bounded phase record exists. No extra resource reservation is created.

The phase is claimed before a fresh headroom probe, which still runs outside SQLite's write lock. If pressure refuses before dispatch, only the phase is released. New heavy batch admissions and other existing-lease batch effects see a waiting-for-model-load reason; exact admission replay, lightweight controls and recovery remain available. Generic Omni stays ready on pre-dispatch refusal. Native inference retains its existing unavailable error contract and cleans its unused startup reservation. Standalone MiniMax's explicit no-broker mode is preserved; normal configured product paths use the broker.

Verification: the first five-file selection passed73 cases and the broker file passed25. Final follow-up tests passed15 after the MiniMax compatibility adjustment, then29 after the inference error-contract adjustment and added uncertain-outcome test. These selections overlap and are not summed as unique cases. After restoring one unchanged line ending (AST identical), the complete affected six-file selection passed101 cases on final bytes; Ruff is clean. Tests include competing broker instances, reopen, stale/foreign tokens, active-process expiry, pressure rejection outside the write lock, old-store migration, a real no-weight Omni child with a simulated lost load response and exact cleanup, and both native inference stand-in lifecycles. No real weights, GPU work, stress load, build, install or activation.

Self-review found and fixed two integration details before sealing: preserve standalone MiniMax mode, and map native load deferral to its established unavailable error type. Earlier test logs are retained. Unchanged source-line bytes are exact. No tool/catalog/permission/API contract changes.

The internal broker SQLite version advances3 to4 for the loading-phase table. Existing receipts are unchanged; an older broker binary refuses the newer database. Parent and engine processes must therefore restart together on this source batch. The running parent still serves C799 and has not opened a version4 store. No installed state was migrated.

Limits: this is cold-load burst control, not a hard memory quota or a fair durable waiting queue. Speech lifetime resource booking and Comfy's in-workflow model-load boundary remain separate pending integrations. A process must still be bound by its existing owner after launch; this does not eliminate that prior spawn-to-bind crash window. Windows CPU sampling interval and cross-interop timeout cleanup remain unqualified. The original desktop freeze remains unattributed. Heavy creative checks remain paused while those material paths are addressed.

The creative operation remains active: retained normalization203, MiniCPM speech quality, Last Beacon caption/30fps correction, and the full26-row checklist are not completed by this receipt.

Evidence: artifacts/maintenance/creative-model-load-admission-20261009/manifest.json.

