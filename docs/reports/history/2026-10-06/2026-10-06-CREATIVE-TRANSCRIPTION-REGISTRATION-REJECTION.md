# C635: known transcription registration rejection

The shadow auditor's AR-C633-01 finding is real. After the TTS reservation committed, a global identity collision or an already registered local source could reject before any inference yet leave state reserved. The prospective same-work fence then correctly protected what appeared unresolved, falsely preventing a later unique request.

Synchronous registration refusal now commits rejected with a specific failure code before tombstoning. Durable identity conflicts retain their existing public conflict response. Directory ValueError refusals receive tts.operation_registration_failed rather than being mislabeled as invalid transcription input. This includes directory-capacity refusal; it does not change uncertain crashes, restored preexisting documents or deleted unknown attempts. Failed rejection persistence remains conservative. The colliding ID stays unusable, and global foreign ownership is unchanged.

Two meaningful regressions use the actual durable registry and actual directory registration functions through the real application binding. Both fail on prior source. Final production bytes pass11 selected cases and, after correcting three tests' store-history action expectation from update to save, the remaining3 cases pass. These are14 distinct cases across separate logs, not one combined green run. The correction changes tests only. Coverage includes zero inference on both refusals, durable rejection and retirement, exact collision refusal, one later unique-ID POST, prior startup uncertainty, restart/default/owner/settings/concurrent-authority behavior and deleted unknown protection. Ruff passes; unchanged source-line bytes are exact.

Two edit preparation errors (nested Python quotes and a test LF/CRLF assumption) refused before any mutation and caused no test run. Their note is retained. Incoming mail was read and archived unchanged; reports and hashes are pinned. The auditor also independently closed C634's render-log finding for current context23.

No build, install, download, activation, model/GPU call, app launch, live database read or video change. C628's canonical retained ASR recovery remains next; this fixes admission classification, not missing-result recovery. CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-transcription-registration-rejection-20261006/manifest.json.
