# C795: keep streaming controls open while editing

The native MiniCPM checks exposed a small UI problem: editing a field or checking a request rebuilt the streaming/timeout disclosure in its default closed state. A user then had to reopen it to finish the next setting. The panel now remembers the user's open/closed choice using the same local-state pattern as the existing advanced controls. No request, timeout, generation, cancellation or permission behavior changes.

One regression fails on the previous code at the lost open state, then passes on final source.43 relevant UI/client tests pass. Unchanged source line bytes are preserved. This change is source-only until the next ordinary app restart; no rebuild is required. The active native run used C793's cancellation UI, not this follow-up.

The current MiniCPM native sequence has completed speech (4.565s WAV), cancelled a running stream directly without Refresh, and answered a subsequent image request on the same worker. Worker stop was requested through the UI. The WAV is technically valid but quiet (-39LUFS); raw loudness is not a final-product quality pass. Playback, independent transcription and final cleanup are being checked in the separate active packet.

Operator mistakes are retained: a closed-panel click failed, followed by a premature Chat click because the shell sequence did not gate its dependent step. The corrected run reopened the panel, changed streaming, checked the request and then generated once. Future dependent actions are gated/separate. No new model download, app build/install/activation, catalog or grant changes.

Evidence: artifacts/maintenance/creative-omni-transport-panel-20261008/manifest.json. Full creative queue continues.

