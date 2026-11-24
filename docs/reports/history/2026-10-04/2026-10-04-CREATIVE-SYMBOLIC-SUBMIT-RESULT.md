# C447: model-owned symbolic Comfy submission and delivery

Grok selected a seven-node image plan, submitted it after exact approval,
and collected its PNG in one follow-up. AR constructed the executable graph
from the named nodes, typed parameters and connections. Neither the operator
nor the model copied a raw graph into the submission. The graph hash and the
PNG's embedded prompt match exactly. The saved image opens in Media.

This is technical delivery, **not single-prompt autonomous completion or visual
acceptance**. The image has bright clouds and stars, but the requested observatory
or telescope is not clearly depicted. Independent visual review and repair remain
open; do not repeat generation merely to improve a qualification number.

## Changes and the coding orchestrator

`comfy.workflows` submit now accepts exactly one of `plan` or the existing
`workflow`. A plan is compiled using the existing live-schema compiler and then
submitted on that exact resolved instance through the existing durable runtime.
Cancellation/deadline checks bracket compilation. Bridge authorization,
resource admission, input bindings, placement, operation ownership and duplicate
submission checks remain in place. Raw graph clients remain compatible. Explicit
parameter values keep repeats stable if upstream node defaults later change.

The submit example teaches this path and the actual wait/status collection
actions. The generated OpenAPI and manifest were refreshed. No example was added.

No shared scheduler, coding flow, file/edit/test permissions, recovery,
model routing, tool catalog or deadline rule changed. The only shared chat
change is expiry wording: Stop the expired response before sending another
request. This advice applies to coding and creative chats alike; it does not
change what either can execute.

## Live result and limitations

- Agent: `creative-image-symbolic-grok`, a fresh, operator-configured
  sub-orchestrator on the actual portable Grok 4.6 route. Its capabilities were
  limited to Comfy, contracts and artifact reads. Setup used the existing
  management/grant APIs; this is not proof of Rocko choosing its own team.
- The prompt explicitly pointed to `comfy-workflow-submit`. No node parameters,
  graph, file path or model-generated answer were supplied by the operator.
- Existing SD 1.5 checkpoint; explicitly selected 3090; 8 GiB CPU and VRAM
  reservations. No new download, extension install or paid media service.
- Comfy operation: `observatory-postcard-20261004`, owned by the model capsule.
- Artifact: `sha256:dd111e0311dca24dfc91eb71025bdbbfbbdeecaad3278ccaf989df8af95ebbbe`
- Product: `artifacts/maintenance/creative-symbolic-submit-20261004/products/observatory-postcard.png`
- 512 x 512 PNG, 427,639 bytes; 20 Euler steps. Comfy logs 63.26 seconds,
  including weight preparation. This is not a matched speed comparison with C446.

The first turn made seven Grok calls and twenty prepared tool calls, with one
malformed read-only request. It submitted once and observed completion. Waiting
for approvals still consumes the five-minute turn deadline. The final collection
approval expired without executing, so the operator stopped that turn and sent
one ordinary follow-up asking to collect its existing image. The expired UI
correctly refused a grant, but its advice omitted the Stop step while Send was
disabled; the two help strings now state the actual procedure.

The follow-up made eight Grok calls and nineteen prepared tools, with six failed
lookups/invalid read requests. It waited, requested status refresh, collected the
existing output and reported the exact artifact. No second submit occurred.
Four approvals were granted across the two turns: submit, wait, wait, collect.
The UI's first-turn count of 21 includes the unexecuted final approval request.
Provider-reported totals were 276,318 and 333,092 tokens, including re-sent
context. Discovery/recovery remain expensive; this is not an efficiency pass.

Operator setup also had one browser timeout in the child-creation form and one
incorrect management URL (404). Neither ran generation or granted model tools.
The owned browser was closed and reopened with role-aware control matching;
the exact fresh child was then created through the documented first-party API.
One attempt to send after expiry failed because Send was disabled. These errors
remain in the packet, rather than being counted as model failures.

## Verification and resume

33 distinct relevant Python cases and 65 chat/approval UI cases pass. The new
submission regression fails on the old code. Tests cover raw compatibility,
duplicate/changed requests, exact instance selection, invalid input,
cancellation after compilation and Omni bridge denial. A new cancellation test
initially expected 499; Comfy's established 409 was retained and the test fixed.
Ruff reports only the pre-existing E731 at Comfy service line 325; no new findings.
All unchanged line endings are preserved. No full suite or app build was run.

The selected Comfy instance, source app and governed browser shut down cleanly:
no surviving processes, active leases or resource bindings. The 3090 returned
to 6 MiB. No GPU peak was captured. Comfy's multiprocessing tracker emitted a
one-semaphore cleanup warning; the app's shutdown receipt still verifies no
survivors. No installed app, native delivery or global WSL shutdown was performed.

Evidence: `artifacts/maintenance/creative-symbolic-submit-20261004/manifest.json`.
Read `product-check.json`, both final operation exports, the PNG and Media
screenshot, then the targeted test logs and source diffs. Scripts are one-time
records and must not be rerun after sealing.

Continue the ten-block creative plan. Next priorities are approval/discovery
friction, independent visual review with a bounded repair, a chosen weighted
Omni music engine, cancel/crash recovery and multi-GPU/offload qualification.
The existing story and these two images must be reused where appropriate.
Shared timer/recovery changes would require checking the affected coding paths;
engine-only controls stay within creative services.
