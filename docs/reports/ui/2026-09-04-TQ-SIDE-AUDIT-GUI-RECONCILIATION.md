# TQ side-audit reconciliation for GUI qualification

Date: 2026-09-04

## Authority and scope

`side_auditor/TQ-PORT-COMPLETENESS-AUDIT-2026-09-04.md` was read in
full. It is advisory evidence, not an implementation directive and not a
replacement for the Agent Rocko design, current user directives, donor
disposition decisions, or live product truth.

The audit usefully measures exact TQ behavior parity. That is different from
both:

- correctness of the AR-native replacement architecture; and
- completeness and robustness of the unified GUI.

An intentionally retired donor behavior, an optional component that is not
installed, and an enabled GUI control that routes nowhere are three different
outcomes. GUI qualification must keep those outcomes separate.

## Confirmed finding and repair

The audit correctly identified a stale production-basis digest in
`config/product/four-donor-behavior-dispositions.json`. The current
`config/product/application-services.json` SHA-256 is
`f533bae8c2269a47c0b240ac77ee19a6754a065908caa45f434d3e16e6f219ae`.
Every other generated production-basis field and aggregate semantic count was
unchanged.

The deterministic four-donor index was regenerated from its source
authorities. Its new file SHA-256 is
`8d020a900c5d9b684c5e9bf656d950b09ecfa86846c232551688558014035cb2`.
The generator's currentness check and all six focused four-donor truth tests
then passed.

## GUI-facing defects found while replaying the audit warnings

The side report did not name these defects, but its history/memory and exact
composition warnings correctly identified History as a route that required a
real live replay instead of a presence check.

1. The History page originally asked for archive `status` after later live
   operations had advanced canonical streams. That status correctly returned
   a conflict because the archive was stale, but the GUI offered no automatic
   reconciliation. Route entry, search, and Evaluation now call the explicit
   archive refresh action.
2. Returning a full deep archive verification from every refresh would have
   made ordinary UI reads unnecessarily expensive. The backend now has a fast
   `status()` check for bindings, stream heads/cursors, document/FTS counts,
   and generation. Full `verify()` remains a separate explicit deep audit.
   Refresh is serialized by one backend lock.
3. A rapid double-click on the History refresh button could invoke the event
   handler on its just-detached predecessor after the replacement button was
   disabled. A local single-flight promise now makes both clicks share the
   same capability/read pair.
4. Real SQLite FTS5 `bm25()` values are signed and normally negative for
   matches. The History browser validator incorrectly required a non-negative
   `score_microunits`, so every real result page failed client validation. It
   now requires a bounded signed safe integer and still rejects fractional or
   malformed values.
5. The Media Library double-refresh qualifier occasionally measured while the
   route's initial read was still in flight. The product was correctly
   suppressing Refresh at that point. The qualifier now waits for the visible
   Refresh-ready state before proving that two rapid clicks issue one read.
6. A settled Settings > System read initially reported `Component updates
   response is invalid`. The startup update authority was healthy, but the
   browser client incorrectly required nanosecond timestamps to fit within
   JavaScript's exact-safe integer range. Timestamp validators now accept
   positive integral JSON timestamps while counts, revisions, sizes, and IDs
   retain their stricter safe-integer rules.
7. The same timestamp-category error existed in four Omni client projections:
   lease expiry, worker-start observation, and operation create/update clocks.
   Those paths now use the timestamp rule before a live creative runtime can
   encounter the latent rejection.

These are narrow, ordinary fixes: no polling, retry loop, hidden cache, or
duplicate donor service was introduced.

## What the report predicts for the GUI

The report does not identify a broken UI implementation. It does identify
capability states that the GUI must present honestly:

- TTS, Omni, Comfy, browser-control, native CLI, and specialist engine actions
  may be unavailable or degraded until their exact optional components are
  installed and qualified.
- Exact TQ profile, prompt, skill, connector, memory, knowledge, and advanced
  browser breadth is not fully production-composed. A GUI must not imply that
  an absent backend behavior works merely because a destination tab exists.
- Retired or rejected TQ behaviors should remain absent or explicitly
  described; they are not automatically UI defects.
- An enabled control is a defect if it silently drops fields, targets no
  production service, crosses identity, or performs an effect without its
  required review. An unavailable control is correct when the authoritative
  capability state explains why it is unavailable.

The exact donor-parity counts in the side audit remain useful backlog evidence,
but they are not a GUI completion score. In particular, the statement that no
TQ profile is an *exact* production-composed equivalent does not mean AR has no
native roles or orchestrators. It means exact donor prompt/tool-floor parity
has not been claimed.

## Live native GUI evidence after reconciliation

The visible `AgentRocko.exe --gui` product was controlled through its own
WebView2 surface. No external browser was created.

- 53 of 53 declared routes passed.
- 48 safe typed control interactions passed, including History refresh,
  signed-score search, canonical exact recall, and a live System Settings
  refresh.
- Intelligence, Creation, System, and Advanced Settings were held open until
  their complete authoritative reads settled; all four reached `Live
  authority` rather than being counted from their loading shells.
- All nine themes passed contrast and durable switching checks.
- Keyboard/focus checks and 64-click bounded rapid workspace/tab churn passed.
- No console errors, page errors, bad HTTP responses, or unexpected request
  failures were observed.
- A real History query returned 19 bounded results. Two rapid Refresh clicks
  were coalesced to one two-request capability/read pair; search issued one
  refresh plus one bounded query; exact recall issued one request and returned
  the selected canonical document with stream, sequence, hashes, and receipt.
- The startup CLI release check is now visible in System Settings: Codex
  0.153.2 and Grok 1.0.13 were both checked against live upstream authorities
  and reported current. The screen also states the intended policy: the check
  is automatic at startup, but replacement/download/install remains explicit.
- The Model Hub returned the expected live Qwen3.8 27B repository/revision,
  exact Q4_K_M SHA-256, all format/sort options, a no-effect reviewed download
  plan, and the existing 16.6 GiB shared single-copy local model.
- All 225 UI client/view-model tests passed after the current changes.
- The running Linux server settled near 2% of one reported WSL CPU sample;
  WSL as a whole was 99.6% idle, with no swap use and no extra AR Python
  worker process present.

Evidence:

- `docs/qualification/2026-09-04-native-full-ui-advisory-replay.json`
- `docs/qualification/2026-09-04-native-full-ui-advisory-replay.png`
- `docs/qualification/2026-09-04-native-full-ui-side-audit-final.json`
- `docs/qualification/2026-09-04-native-full-ui-side-audit-final.png`
- `docs/qualification/2026-09-04-native-history-search-recall.png`
- `docs/qualification/2026-09-04-native-settings-system-cli-updates.png`
- `docs/qualification/2026-09-04-native-model-hub-advisory-replay.json`
- `docs/qualification/2026-09-04-native-model-hub-advisory-replay.png`

The final replay used the visible native `AgentRocko.exe --gui` WebView2 on
port 10190 with the Codex-worker/Grok-reviewer profile configured. It created
no external browser and started no local model or creative engine merely to
walk the shell.

## Relevant live capability evidence the parity audit did not include

The audit's aggregate conditional/missing counts predate or deliberately do
not score these GUI qualification runs:

- OpenRouter chat returned an exact marker, and an OpenRouter worker completed
  two workloads that an independently identified OpenRouter reviewer approved.
- Native Codex chat completed through the AR-required MCP server after its
  standards-reserved `_meta` request field was accepted without being
  interpreted.
- A Codex worker completed two workloads that an isolated Grok reviewer
  approved. Grok's documented `bubblewrap` runtime dependency is now part of
  the Linux base packages; no nested virtual environment was introduced.
- The Model Hub holds one shared, content-verified 16.6 GiB Q4_K_M copy of
  `bartowski/Qwen3.8-27B-GGUF`, with exact repository revision and SHA-256
  evidence. Download presence is separate from loading or GPU inference.

Evidence:

- `docs/qualification/2026-09-04-native-openrouter-ui.json`
- `docs/qualification/2026-09-04-native-openrouter-roles.json`
- `docs/qualification/2026-09-04-native-codex-ui.json`
- `docs/qualification/2026-09-04-native-codex-grok-roles.json`
- `docs/qualification/2026-09-04-native-cli-install.json`

## Current state distinctions observed in the product

The current default native launch deliberately started no optional engine or
model harness. The GUI therefore truthfully reported:

- `harness.chat`, `harness.operations`, `models.inference`, and
  `orchestrators.chat` unavailable in that process;
- Speech runtime unavailable because the private TTS runtime was disabled;
- Comfy and Omni creator capabilities degraded while their private runtimes
  were stopped or absent;
- browser control unavailable because the optional product browser pack and/or
  its resource governance was not available;
- the downloaded Qwen model present as one shared cache copy, independent of
  model loading.

Those results are not shell breakage. They become product-completeness gaps if
the final ordinary startup/configuration experience cannot enable and configure
the desired capability from AR itself. Provider configuration, app-local CLI
installation/authentication, creator-pack installation, and the exact retained
TQ role/skill set must therefore be judged as separate functional gates during
the remaining GUI qualification.

## How this audit will be used

The remaining GUI work will use the side report as a triage map only:

1. Keep structural, navigation, theme, focus, rapid-interaction, and cleanup
   qualification independent from optional-engine availability.
2. Trace every enabled effectful GUI control to its exact typed AR application
   service and verify the returned identity/variables.
3. Verify that unavailable optional behavior stays disabled, explicit, and
   non-effectful rather than being simulated.
4. Test configured OpenRouter, Grok, Codex, local-model, browser, and creative
   paths only through their real AR compositions.
5. Keep exact TQ breadth gaps in the port ledger instead of mislabeling them as
   completed merely to improve a score.

This preserves the report's useful warning without allowing its parity metric
to derail or redefine the unified Agent Rocko GUI build.

## Resource-truth finding from the live Qwen check

The side-audit follow-through also exposed a capability-contract defect that a
route-only UI check would have missed. The installed
`inference.llama-cpp.stock` lock is explicitly the lean Linux x86_64 CPU
archive, but the former Load & Place contract accepted a stable GPU reservation
and `gpu_layers=all`. The route loaded and returned the exact inference marker,
yet NVIDIA residency remained zero while the contained `llama-server` reached
approximately 27 GiB host RSS. Therefore the run was CPU inference and is not
valid GPU qualification evidence.

The route was released through the native UI immediately after discovery. Its
release receipt reported `state=stopped` and `contained_process_count=0`; the
private port 18500 closed, WSL returned to roughly 1 GiB used memory, and swap
remained zero.

The correction is intentionally small and explicit:

- the Python launch contract rejects every GPU UUID/VRAM reservation,
  non-zero/all GPU-layer value, and tensor split for the exact stock preset;
- the JavaScript launch validator enforces the same boundary before an API
  request can be submitted;
- selecting the stock preset clears prior GPU placement state and shows its GPU
  controls disabled with a CPU-only explanation;
- the Qwen stock-runtime qualifier is again CPU-only and will fail if those
  controls are exposed; and
- a GPU-capable llama.cpp package must be independently locked and qualified as
  a separate optional engine preset before AR can claim GPU execution.

The original run record is retained as tell-all defect evidence at
`docs/qualification/2026-09-04-native-qwen-gpu-load-infer.json`, but now carries
`qualification_valid=false` and an explicit invalidation reason.

### Persisted-state repair and final resource-truth replay

Applying the stricter stock-runtime contract also revealed one old released
route record whose stored configuration still claimed GPU placement. Startup
correctly failed closed instead of silently accepting it. A schema-v2 to
schema-v3 migration now repairs only that narrow legacy shape: the record must
be hash-consistent, use the exact stock preset, be stopped, and carry a real
prior release receipt/generation. Active, unknown, malformed, or unproved
records are never rewritten. The migration removes the impossible GPU
reservation, fixes GPU layers at zero, clears tensor split, recomputes the
configuration hash, commits atomically, and emits the durable
`inference.fleet.state.migrated` warning event.

The live store subsequently opened at schema version 3 with the Qwen route
stopped and its GPU UUID list, VRAM map, and tensor split empty. A browser-level
attempt to bypass the disabled controls with the former GPU-shaped payload was
rejected by the server with HTTP 400 and `models.fleet.invalid_request`; no
worker process was created.

The final native resource-truth replay passed:

- 53 of 53 routes, 48 safe controls, all nine themes, and 64 bounded rapid
  interactions;
- zero console errors, page errors, request failures, or bad HTTP responses;
- one finite JSON state read for two rapid Media Library Refresh clicks (the
  qualifier now distinguishes that read from the independent SSE reconnect on
  the same URL);
- live History search and canonical exact recall; and
- 225 of 225 UI tests plus 66 of 66 focused Python application-service,
  inference-contract, fleet, preset, resolution, and route-execution tests.

After release, no `llama-server` remained and private port 18500 was closed.
The AR Linux instance held about 984 MiB of 52,211 MiB with zero swap. The
visible native app remains intentionally open on public port 10190 and its
WebView2 debugging endpoint on 9229.

Final evidence:

- `docs/qualification/2026-09-04-native-qwen-cpu-review-resource-truth.json`
- `docs/qualification/2026-09-04-native-qwen-cpu-review-resource-truth.png`
- `docs/qualification/2026-09-04-native-full-ui-resource-truth-final.json`
- `docs/qualification/2026-09-04-native-full-ui-resource-truth-final.png`

## Exact optional-capability boundary seen during GUI qualification

The live component authority currently reports three installed optional
components: `cli.codex` 0.153.2, `cli.grok` 1.0.13, and the CPU-only
`inference.llama-cpp.stock` b10621 archive. Browser control, TTS engines, and
the Comfy/Omni stack are not secretly installable behind their GUI panels:
their catalog records still report pending AR qualification and one or more
missing locks, activation drivers, or qualified shared dependency groups.

This distinction explains several apparently unavailable creator/browser
screens before they are mistaken for route failures. The GUI shell and typed
local forms are present. The full native replay proves that unavailable Speech
and Omni readiness panels do not issue effectful requests, while Comfy remains
preview/review gated. Actual generation or browser-control qualification
cannot honestly pass until those optional component records become qualified
and installable. Building those component locks is foundation/component work,
not a cosmetic GUI repair, and the side audit does not itself authorize or
define that work.

## Current AR harness rating

- Working AR harness core: **8.5/10**. Master/sub-orchestrator composition,
  managed worker/reviewer execution, Codex, Grok, OpenRouter, MCP mediation,
  cancellation, receipts, resource ownership, and durable history have live
  evidence.
- Harness verification coverage: **8/10**. The principal remote-provider and
  CLI paths are qualified, but a true GPU-backed local route, every compacted
  low-context scenario, and every optional provider/tool combination have not
  yet been exercised live.
- Exact desired TQ breadth: **about 6.5/10**. AR has the important execution
  kernel, but retained profile/skill/tool parity, connectors, web-search and
  advanced browser breadth, and some memory/knowledge/workspace semantics are
  still partial or conditional. Retired and rejected TQ behaviors are not
  counted as defects.

The combined honest harness-completeness rating is therefore **about 8/10**,
excluding unfinished optional creative engines and purely visual GUI work.
