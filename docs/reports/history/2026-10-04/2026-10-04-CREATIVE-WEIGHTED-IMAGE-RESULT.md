# C446: one weighted Comfy image, with autonomy limits

The visible Models Library downloaded one reviewed SD 1.5 fp16 checkpoint:
`Comfy-Org/stable-diffusion-v1-5-archive/v1-5-pruned-emaonly-fp16.safetensors`.
The exact 2,132,696,762-byte file completed in 49.16 seconds and matched SHA-256
`e9476a13728cd75d8279f6ec8bad753a66a1957ca375a1464dc63b37db6e3916`.
Comfy's Model files controls bound it into checkpoints through shared storage.
No other creative pack was restored and no application build or activation ran.

The operator used the ordinary Comfy startup fields, selecting the idle 3090 by
its exact UUID, with 8 GiB VRAM and 8 GiB CPU-memory reservations. The private
server started in approximately 68 seconds. Its log identifies `cuda:0` as the
3090 inside the restricted process; Windows and WSL both identify that physical
device as GPU 1. The 3060 was not selected. Only the stock nodes and the existing
preserved Omni bridge loaded. No extension was installed.

Rocko/Grok received an ordinary request for a cheerful square retro space
lighthouse postcard. It discovered the live model and six required node classes,
chose 512 x 512, twelve Euler steps and a fixed seed, and successfully compiled
a seven-node symbolic plan. The operator did not supply a graph or node wiring.

**The model did not complete the image autonomously.** Its submit argument had
an extra closing brace. After exact approval, strict JSON parsing rejected it
before any job began. The chat deadline then expired. Operator UI mistakes
consumed approval time: checkbox `check` encountered a replaced element, and
attempting to click an underlying control while the activity drawer was open
timed out. Subsequent controls used fresh visible references and ordinary clicks.
The product kept its permission and JSON checks; none were loosened.

One corrective follow-up exhausted its context while searching for the earlier
compiled result. It made no effects. There was no third model retry. The first
turn used five Grok calls, nineteen tool calls and 223,882 provider-reported total
tokens; the follow-up used six calls, thirty-nine tools and 304,042 tokens. These
counts include re-sent context and are not unique input sizes. Discovery and
cross-turn reuse are still costly; the image model itself is fast.

To isolate runtime readiness, the operator inserted Rocko's saved symbolic plan
into the visible compiler, checked all seven requirements, clicked Run workflow,
then Collect outputs. This is explicitly assisted. Comfy executed it in 11.01
seconds and AR saved a 512 x 512 PNG in Media:

- Operation: `comfy-ui-operation-6f7c8a6b-b0e6-4888-803f-45c2e15f755c`
- Artifact: `sha256:c3c85de38ad5eaea6f52d049134594d9d8c5b910a5635f414b579a7920353c26`
- Size: 401,583 bytes
- Product copy: `artifacts/maintenance/creative-weighted-image-20261004/products/retro-space-lighthouse.png`

The operator opened and activated that exact image in the Media player and
captured a screenshot. It visibly contains a bright striped lighthouse, colorful
clouds and a sky, suitable as a draft story illustration. No independent model
review was run and high-quality final illustration is not certified.

The result checker proves that the executed graph matches Rocko's compiler
output after the UI's ordinary integral-float serialization and AR's owned output
prefix binding. The embedded PNG prompt has identical values. Its strict
byte-hash comparison is nevertheless false because Comfy converts `cfg: 7` and
`denoise: 1` back to `7.0` and `1.0`. This distinction is preserved in the receipt;
no production hash rule changed. Early evidence-check attempts assumed identical
numeric representations or tried to parse a snapshot's bounded textarea value;
the corrected checker verifies the saved operation's exact hash instead.

The GPU sampler expired before the eventual assisted generation. **No peak
memory claim is made.** The 3090 held 2,388 MiB after generation and returned to
6 MiB after stopping the selected instance. Comfy's workflow resource lease,
owned output copies and instance lease were released. Source shutdown reports
clean with no survivors, and the governed visible browser also stopped cleanly.
The checkpoint remains downloaded for subsequent work.

This checkpoint changes no production code, coding orchestrator, routing policy,
tools, approvals, recovery or budgets. No unchanged test suite was rerun. Live
evidence is in `artifacts/maintenance/creative-weighted-image-20261004/manifest.json`,
with the two model exports, exact plan, download/binding/start/cleanup receipts,
PNG, result checker, screenshots and runtime log.

Next: remove the need to copy a complete raw graph between compilation and
submission. A small Comfy-only submit option can compile an approved symbolic
plan through the existing compiler and submit its result, preserving raw-graph
compatibility and all bridge/resource checks. Then qualify model-owned delivery
in a fresh bounded conversation. Do not repeat these failed broad searches or
raise context/turn limits. Weighted music, multi-GPU, cancellation/crash recovery,
independent review/repair, music-video assembly and skill reuse remain open in
the ten-block creative plan.
