# C544: production narration selected and executed on the 3090

The explicit-device production path passes a real two-GPU UI check on C543 source.
A fresh six-second production selected cuda:1 in Narration device, while an
existing same-model Kokoro worker was ready on cuda:0. Additional Speech overrides
were {}, and the separate voice device was blank. AR inherited the selection
into its saved Speech batch without a fixed worker ID.

The private completed job binds worker kokoro-f409f293e83d41f0a0e00d145b73299d,
PID 29536 and its exact Linux process incarnation. Its log records Physical GPU:
NVIDIA GeForce RTX 3090, CUDA_VISIBLE_DEVICES=1, and completed inference. The
worker's local cuda:0 is the remapped selected physical cuda:1, not the 3060.
Owned cleanup stopped that worker; its PID is gone. The pre-existing 3060 Kokoro
worker, PID 29263, is byte-identical in the public before/after records and ready.
Whisper also started on the 3060 for captions and remains ready for continued tests.

The operator reviewed and rendered project Narration GPU selection probe revision
2 through the UI. Output sha256:0ef600cab7408a06066bc163cb35e245df312ee4f40d37f40b7796b873be047b
is 1,955,746 bytes, H.264/AAC, 1920x1080, 30 fps, 180 frames, exactly 6.000 s.
Artifact verification, narration lineage, full decode and native Edge playback
through 0:06/0:06 pass. The CPU FFmpeg execution lasted 48.98 seconds. No new
weights, LLM loads, model calls, downloads, app build or activation occurred.

This is operator resource-boundary qualification, not autonomous resource
selection or perceptual acceptance. The saved review warns that one caption is
20.45 characters/s, above the 20 target; this probe does not claim caption-quality
acceptance. Narration normalization was selected, but no new loudness claim is
made. C542 retains its distinct measured loudness pass. Precision still configures
extra-worker capacity rather than filtering the shared pool. Old device-less
prepared jobs remain unmodified; C543 binds new explicitly selected previews.

## Self-audit and assistance

The frozen criteria preceded the run. Exactly one new production, synthesis and
render ran. The original Calming Narrated Postcard supplied a saved image; its
project was not edited. Prepared device, persisted batch, exact real job binding,
physical worker log and cleanup are separate evidence. The C543 source/test
fingerprints are unchanged, so successful suites were not rerun.

Operator helper errors are retained: an incorrect tab role, a non-ASCII PowerShell
pipe, Windows-to-WSL inline quoting, a SQLite byte-value assumption and a guessed
production document key caused refusals or failed read-only exports. Media-card
clicks twice timed out and closed only their test browser session; one search
raced a redraw and returned a stale-reference refusal. Exact-ID search in separate
observed steps then opened the native player successfully. These failures did
not repeat synthesis or rendering. Corrections: observed control roles, ASCII
JSON escapes, file-based Linux probes and awaiting commands before dependent UI
steps. A direct unauthenticated private-gateway worker observation returned 401;
public governed reads and durable job records supplied the proof instead.

Shadow mail 0320 was read and archived unchanged. Its 45 isolated source checks
confirm the affinity change; they are not added to app test totals. The native
output check and saved-selection check pass. Source and the current governed
browser remain running deliberately for the next creative gate; no operation
stop, installed-host readiness or other-engine qualification is claimed.

Evidence: artifacts/maintenance/creative-production-gpu-live-20261006/manifest.json.
Continue broader creative campaign/review, auxiliary placement and useful skill
qualification/reuse, with CR01-CR10 still in progress.
