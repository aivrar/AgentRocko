# C860 ? bounded pack admission and explicit cancellation outcomes

Source-only; full CL105 UI connection remains in progress. Cache/local acquisition locks now refuse contention before staging rather than waiting behind another download. The general component lock remains blocking by default; this acquisition path opts out.

An exact review/operation progress lookup retains the last 128 process-local terminal outcomes. Completed, cancelled and failed outcomes include explicit cleanup confirmation. A partial-file removal failure, staging sweep failure or resource cleanup failure cannot be presented as clean cancellation. Restart/eviction returns inactive (unknown), not proof of cleanup. No persistent new authority or grant; verified blobs remain reusable.

Validation on final bytes: 55 Python acquisition/transaction cases; 22 components-client cases; Ruff clean. Initial run had four failures: a new fixture forgot to restore its cancelling downloader, and three existing cases expected the old inactive result. Those expectations/setup were corrected, with no weakening of cleanup assertions. All unchanged line bytes checked. New terminal client validation checks exact identity and actual boolean cleanup flags.

Not claimed: real Edge cancel, reload recovery, server process survival or full UI wiring. C858 and C859 provide the control seams; the UI work must retain the operation handle and original response. No native build, installation, model call, download or app restart for these tests.

