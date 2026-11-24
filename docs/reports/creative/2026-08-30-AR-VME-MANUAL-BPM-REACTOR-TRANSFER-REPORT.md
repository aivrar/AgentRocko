# AR VME deterministic manual-BPM reactor transfer — 2026-08-30

## Result

Agent Rocko now production-compiles the deterministic manual-BPM subset of
the preserved VME beat-reactor behavior. It is AR-owned, import-safe, bounded,
and reached by the existing `vme.render` FFmpeg compiler. It adds no process,
cache, job, port, venv, model, GPU, filesystem-write, or donor-runtime path.
The later deterministic effect tranches extend that same authority; they do
not add a parallel effect runtime.

## Exact provenance and disposition

- Preserved donor files for the strobe extension:
  `config/product/donor-source/vme-backend/bridge_anim.py`,
  `config/product/donor-source/vme-backend/bridge_beats.py`, and
  `config/product/donor-source/vme-backend/bridge_tools.py`
- Preserved donor SHA-256 identities:
  `bridge_anim.py` is
  `8352b3521b42e79b8149e33003001dcb24eb16630a979f5bb718ef754e79f89c`,
  `bridge_beats.py` is
  `f6132af9e7d7ad70ea17e814d40e1294a2922e8b0b87ffdac332794cf9d8f36c`,
  and `bridge_tools.py` is
  `3d82ac22fbdca280ed4fba29886cca6f01c8aeae00a22fc3e48b4c2867601cc5`.
- Adapted feature family: numeric `manual_bpm` envelope generation, scoped
  reactor selection, target bounds, target mix modes, five expression-safe
  effect targets, and ten whole donor presets whose targets are all qualified.
  The fifth effect target is `strobe.strength`; the tenth preset is
  `club_flash`.
- AR implementation:
  `src/vme_core/manual_beat_reactors.py`
- Production compiler:
  `src/agent_rocko/vme_ffmpeg_compiler.py`
- Focused evidence:
  `tests/foundation/test_vme_ffmpeg_compiler.py`

This transfer does not make any whole donor file production-equivalent.
Audio analysis, audio-derived sources, generated/mix sources, donor caches and
jobs, remaining effect/background beat targets, and donor process/global side
effects remain unbound. Source preservation is not counted as production
parity.

The exactly-once donor ledger now assigns `bridge_beats.py` to its own
`vme-manual-bpm-beat-reactor-subset` group with status `adapted_partial` and
whole-file `production_enabled: false`. The bound subset is named in the
reason and AR paths, while the unresolved behavior above stays explicit. The
archive remains exactly covered once: 148/148 files, 16 groups, 3
adapted-bound files, 83 adapted-partial, 50 preserved-unbound, 9 installer
evidence, and 3 superseded by unified AR. The current unresolved count is 142
at whole-file granularity.

## Qualified behavior

- source mode: `manual_bpm` only, with finite numeric BPM, offset, time
  signature, and duration;
- scopes: `project`, `track`, and `clip`;
- deterministic context order: timeline, matching track, then exact clip;
- clip `override_track` inheritance is explicit and bounded;
- targets: generic opacity, transform scale/x/y/rotation/opacity, text
  scale/opacity, and brightness-contrast/exposure/saturation/hue-shift/strobe
  strength;
- presets: `bass_bounce`, `snare_slide`, `wobble`, `offscreen_hit`,
  `beat_fade`, `text_bounce`, `soft_pulse`, `kick_flash`,
  `kick_punch_zoom`, and `club_flash`;
- strobe output is exactly the compiler-owned donor expression
  `eq=brightness='min(0.95\,0.65*(value))':eval=frame`; repeated strobe
  bindings combine once in deterministic context order before emission;
- target mix: override, add, and multiply, combined with existing keyframes;
- visual filters use clip-local FFmpeg time projected onto the absolute beat
  grid; drawtext uses timeline time;
- transition planning receives exact projected reactor context and rejects an
  incoming visual reactor that cannot be frozen at official local time zero;
  and
- public plan descriptors report exact configured source/reactor, enabled
  reactor, applied reactor, and applied target-binding counts.

## Fail-closed boundaries

The AR compiler rejects audio/analyzed/generated/mix source modes,
background scope, unqualified effect/background/unknown targets or presets
(including `club_strobe`), ambiguous source selection, unknown
clip/track/source identities, caller expression
fields, randomness and unsupported response controls, duplicate identities,
unsupported synthetic context fields, and every source/reactor/fanout/binding
or expression limit breach. It truncates none of these inputs.

The support contract publishes the exact limits and keeps
`accepts_filter_expressions: false`; all FFmpeg syntax is built from validated
numbers and fixed compiler grammar.

## Verification

Focused pure compilation evidence passed without FFmpeg perceptual execution:

- existing VME compilation and every qualified transition remained green;
- timeline, track, and clip source/reactor context projected to exact clips;
- transform, text, and opacity expressions appeared in the compiled graph;
- nonmanual sources, unsupported scopes/targets/presets, expression injection,
  and excess reactor fanout failed closed; and
- reactive incoming transition pre-roll was rejected.

Verification command at completion:

`python -m pytest tests/foundation/test_vme_ffmpeg_compiler.py -q -k "not small_cpu_only_render"`

Original result: `39 passed, 1 deselected`.

After the deterministic color-effect extension, the manual-BPM-focused slice
passed `22 tests`; the complete pure compiler slice passed `54 tests with the
one native CPU render intentionally deselected`. A focused application-service
proof also showed that the new configuration persists and exactly replays
through the existing revision, idempotency, inverse, and ordered-event
authority. The two exact donor ledgers passed `11 tests`. Ruff reported no
findings.

A wider VME application-service, render-runtime, production, render-contract,
compiler, and creative-ledger regression tranche also passed:
`59 passed, 1 deselected`.

The unified creative CPU convergence and finished-media contract tranche also
passed: `28 passed`.

After the exactly-once disposition reconciliation, the source archive,
disposition ledger, self-awareness page, creative transfer ledger, and focused
VME compiler gate passed `52 tests with 1 CPU-render fixture deselected`; Ruff
reported no findings. At that historical checkpoint, the exact file counts
were 3 adapted-bound, 79 adapted-partial, 57 preserved-unbound, and 9
installer-evidence-only, with all 148 archive files covered once and 145
deliberately unresolved; current corrected ledger truth is recorded above.

The bounded strobe extension then passed `59 tests with the one native CPU
render intentionally deselected`; focused coverage includes the explicit
target, exact `club_flash` expansion, one-filter repeated-target combination,
capability truth, `club_strobe` rejection, raw-expression rejection, nonmanual
source rejection, and incoming-transition pre-roll rejection. Ruff remained
clean. No FFmpeg process was launched.
