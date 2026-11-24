# Comfy memory-mode and text-encoder guidance: C661

C658 ran a short Wan video with lowvram and explicit CLIPLoader device=cpu. The installed source proves that explicit CPU overrides normal GPU mode, while normal/default allows the installed allocator to select GPU text encoding when supported. C658 sampled in about 10.86 seconds but its full engine prompt took 584.10 seconds. Untimestamped logs do not prove exactly how much of the remainder was encoding.

The existing start_options read now carries this placement guidance, the manual VRAM-mode help explains the speed tradeoff, and the existing symbolic Wan example says to prefer normal/default when reviewed headroom supports it and retain CPU/offload for genuinely tight budgets. Neither the engine, default mode, reservation math, allocator, node plan, permissions nor launch validation changes. There is no automatic memory heuristic, extra model load or permission widening. Guidance explicitly forbids enlarging reservations or changing someone else's instance merely for speed.

Five distinct focused checks pass: launch-control discovery without contacting a worker, the real native-node symbolic compiler, example/schema validation, deterministic OpenAPI regeneration and the public-schema manifest. Four request schemas and every other example are byte-identical; only the two derived API files change. Unchanged source-line bytes are preserved. The old source has the same lone Ruff E731 lambda finding; no new lint issue is claimed fixed. No low-value string-only tests were added.

The first expansion exceeded the existing 1024-byte example-note bound. Generation/contract tests refused it before any app launch. The corrected 925-byte note passes without raising limits. The one launch-discovery success from that first run remains valid because its source bytes were already final; only the four affected checks were rerun. The small help-text change reuses existing controls and layout; no redundant screenshot or UI suite was run for wording alone.

This is source guidance, not measured GPU-encoder acceleration. A bounded normal/default live probe is next. No build, installation, activation, downloads, live SQL or model calls were performed by this receipt. C658's autonomous weighted-video delivery remains genuine; CL01/02/08/11 and broader creative/reuse/fit qualification remain open. CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-comfy-encoder-placement-guidance-20261007/manifest.json.

