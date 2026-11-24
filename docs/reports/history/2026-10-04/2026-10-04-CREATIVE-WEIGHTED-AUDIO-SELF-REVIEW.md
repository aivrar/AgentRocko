# C473: weighted ACE-Step audio, acquisition and placement

The exact ACE-Step 1.5 pack was acquired and installed through the visible source
UI: 10,092,121,943 logical bytes, 29 projected files, shared hardlinks and no live
Python dependency mutation. Model-pack acquisition was authorized; this was not
an app build or installed-app activation. The installed encrypted Hugging Face
vault is used in place, with no token copied or printed. Configured credentials
do not certify upstream gated-model access.

One operator-driven generation produced a 12-second 48 kHz stereo WAV in 14.299 s.
The exact artifact is sha256:3f05d0041db48fc1e231dab5a167c9a0fb5a886e077f130f194939036e0bcdb5.
Its bytes/hash, 576,000 frames and format are verified; no samples reach the int16
limits. Visible native Edge playback reached 0:12/0:12. Raw loudness is -17.96
LUFS and true peak -0.98 dBTP, so final-product loudness criteria are NOT claimed
to pass. Existing finishing/normalization remains the composition step. Musical
quality, no-vocal adherence and independent listening are not certified.

The core FP32 model ran on the selected RTX 3090, no LM/CPU offload/compilation.
The worker's 4,096 MiB GPU headroom yielded a 20,225 MiB admitted budget. An
initial 12,288 MiB headroom choice was corrected by stopping the owned first
worker before any generation and creating generation 2. The runtime reports an
11.95 GB allocation peak; independent GPU sampling ended before generation and
does NOT establish a generation peak. Multi-GPU, concurrency, other variants,
ranked generation and editing are still unqualified. The global catalog's
weighted qualification flag remains unchanged.

## Model attempt and next gap

One natural Full-auto chat request made seven model calls and prepared 37 tool
calls (32 succeeded, five failed), then exhausted its context. It generated
nothing, consumed zero creative effects, and received zero follow-ups or approval
clicks. This failure is separate from the successful manual generation. The
creative recipe calls procedural VME generation simply "Music", and focused
weighted ACE-Step examples are missing. Next: distinguish the routes and add
typed, concise discovery/schema/dry-run/generation examples, then test one fresh
request. No blind repeated model retry or token-import detour is needed.

## Source changes and self-review

HTTP 401/403 model-pack failures now give explicit upstream access guidance;
other non-200 statuses are unchanged. Three regression cases exercise the real
transport/service without reading response bodies or exposing secrets. Corrected
before run: two fail and one passes; final acquisition file: 33 pass, Ruff clean.
An initial fixture error is retained and corrected before production editing.
Transport, cancellation and resource-release checks remain intact.

The placement input now says "GPU headroom (MiB)" and explains that the remaining
budget is reserved for the worker. Values and behavior are unchanged. Three
focused UI tests pass. This label is changed in source but the active server
still serves its startup-cached old UI; live-label verification requires the
next source restart. Unchanged source/test line endings are preserved.

Self-review checked the actual media hash/lineage, exact worker configuration,
selected physical GPU, final model operation and costs, real playback screenshot,
test logs and source fingerprints. Two timed-out checkbox actions, one expired
browser context, stale navigation references and fresh-profile media reselection
are disclosed as operator/automation observations, not guessed product defects.
The browser was cleanly replaced. Source session 18804 and owned browser console
28355 remain active outside this sealed packet for continuation. Unrelated Omni,
the installed app and guardian are untouched. No app build, activation or Astra.

Evidence: artifacts/maintenance/creative-weighted-audio-20261004/manifest.json.
Read model-attempt-summary.json, weighted-audio-checks.json, weighted-operation-
completed.json, resource-qualification.json, engine-runtime.log and ui-evidence.
One-time scripts are records, not instructions to rerun. Active helper queues,
databases, CURRENT.md and retained pytest scratch are excluded from the manifest.
