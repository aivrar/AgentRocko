# Creative donor feature disposition ledger

Date: 2026-08-30

> Updated 2026-09-04 after the creative side-audit remediation. The exact
> current implementation report is
> `docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-AUDIT-REMEDIATION.md`.

## Outcome

Agent Rocko now fails closed unless every retained non-UI creative donor file
has exactly one explicit disposition. Following the 2026-08-31 behavioral
preservation tranche, the ledger covers all 185 files and 4,881,030 bytes in
the hash-verified Omni, VME, TTS backend, installer, skill, reference, helper,
and prompt archive. It does not import or execute donor source, import skills,
activate prompts, or change production routing.

The authoritative records are:

- `config/product/donor-source/source-manifests.json` for exact provenance,
  aggregate hashes, bytes, and preserved feature families;
- `config/product/donor-source/feature-dispositions.json` for exactly-once
  feature disposition;
- `src/agent_rocko/donor_source_archive.py` for inert archive verification;
- `src/agent_rocko/donor_feature_dispositions.py` for coverage and truthful
  disposition verification.

## Current exact truth

| Disposition | Files | Meaning |
|---|---:|---|
| `adapted_bound` | 3 | The VME animation/render-contract core is used by production AR code. |
| `adapted_partial` | 93 | AR has named replacements or bounded partial adaptations. This includes seven explicitly split Omni gateway families in addition to the TTS, Comfy, Audio Lab, VME beat, and subtitle subsets; no whole partial donor file is claimed equivalent. |
| `superseded_by_unified_ar` | 11 | Three TTS regressions and eight Omni gateway files now have explicit active unified replacements for routing, audio, devices, jobs, remote credentials, and product sessions. Donor source remains inert. |
| `preserved_unbound` | 69 | Exact behavior remains available for adaptation but cannot import, execute, activate, or route in production. Donor skill and prompt packages remain inert even where native AR replacements are now composed. |
| `installer_evidence_only` | 9 | Dependency/acquisition programs are evidence for immutable AR component transactions and cannot run directly. |

The ledger now contains 40 groups. The unresolved count is deliberately 171 rather than a flattering completion
number. A group remains unresolved if any sophisticated behavior within it has
not received an exact AR-owned adaptation or an evidence-backed retirement.

## High-value preserved work

The ledger keeps these particularly important gaps visible:

- the complete six-file TTS skill package, all six Omni skill packages and 22
  files, and nine authoritative Linux VME role prompts. These donor packages
  remain exact inert evidence. Native prompt-only AR replacements are now
  composed or conditionally composed through the reviewed routing policy; the
  unsafe VME timeline JSON builder is intentionally rejected. No old path,
  port, helper, or VME-local orchestrator is activated. The separate Windows
  VME build is excluded;

- exact optional component locks and representative weighted qualification for
  the eleven non-MiniMax Omni engines. Their shared production supervisor,
  typed path-free invocation, CAS artifact conversion, supported cancellation,
  cleanup, and the general reviewed-lock acquisition/cache/H2 transaction
  foundation are now bound; no missing engine lock is counted as installable;
- the useful retained Audio Lab `generate_ranked` behavior is now composed only
  inside the existing `omni.generate` application service. The direct private
  ranked mode and donor gateway route remain unavailable. A bounded read-only
  `/audio_lab/state` projection verifies the already loaded Stable Audio and
  CLAP identities; `clap_variant` is only a match assertion and never a load or
  swap. One bounded exclusive per-worker session owns that state read, one to
  sixteen existing generation calls, and all scoring calls; its acquisition is
  part of the one overall deadline. Ordinary load, unload, and invocation stay
  serialized, while exact abort and process stop remain independently callable.
  Generation forces exactly one waveform and uses deterministic incrementing
  seeds when a base seed is supplied.
  Every successful WAV is immediately qualified and assigned its exact
  operation-owned CAS reference before the next round; existing CLAP scoring
  then runs serially and produces stable score-descending, unscored-last ranks.
  Schema-v1 partial progress, exact replay fences, fixed-reference recovery,
  one overall deadline, and active/between-round cancellation preserve known
  candidates without repeating an ambiguous call. Results contain only
  bounded rank, finite-score, seed, immutable WAV, and CAS facts; never prompt
  text, scoring text, raw private errors, paths, base64, URLs, or a copied best
  artifact. Optional packs and representative weighted qualification remain
  separate blockers;
- Omni gateway behavior is now split by exact source family instead of hidden
  in one omnibus record. Unified AR authorities supersede gateway plumbing,
  audio, devices, jobs, remote-client keys, and product sessions; ACE-Step,
  creator chat, logs, maintenance, MiniMax, MOSS-SFX, and workers are truthful
  partial adaptations; bounded live Comfy preview streaming remains unbound.
  The reusable Comfy API-workflow catalog and its static safe model-
  reference discovery subset are now production-composed through the one AR
  service and singular CAS. Its strict no-effect materializer binds an exact
  catalog revision/change token, resolves all scalar selectors before copying,
  rejects ambiguous title/alias and graph-edge targets, and returns a revalidated
  graph for separate explicit save or submit. The same existing
  `comfy.workflows` public route now exposes read-only `catalog_search` over only
  saved AR API-format CAS graphs. Case-insensitive query plus all-of tags match
  stored catalog fields, node classes/model references, and bounded node-title/
  Note text after CAS verification. One deterministic keyset page is bounded to
  100 rows, 16 MiB graph bytes, 2 MiB searchable text, 64 KiB per entry, 4 KiB
  per value, depth 24, and 10,000 visited items. Results contain metadata,
  matched field/class names, and honest cursor/count/budget/truncation truth,
  never graphs, snippets, paths, Note text, or secrets; corrupt CAS fails
  closed. Root adversarial review made these limits operational: nested
  traversal stops at the item cap, large strings are sliced before
  normalization, stored sizes over the 8 MiB graph invariant fail before
  pagination, composite sensitive keys are excluded, and row/CAS/text work
  cooperatively checks cancellation/deadlines. Donor filesystem/template
  crawling, caches, package workflows, an
  index daemon, UI-export conversion, model scanning/install/delete, and
  preview streaming are not claimed. Its exact durable lifecycle intent now covers new
  reference/document commit plus post-commit superseded/tombstoned-reference
  release without scanning CAS prefixes or removing an active reference. The
  accepted catalog-search gate passes 24 focused tests plus Ruff. No schema,
  migration, service,
  process, dependency, model/GPU work, or UI was added;
- the existing `comfy.workflows` `analyze` path now retains the donor's useful
  category-aware requirement readiness without its filesystem scans, Manager
  lookup, installer controls, or recursive generic walker. The flat
  `model_references` response remains compatible. One bounded direct API-node
  input pass applies only the donor's 19 fixed field/category mappings,
  numeric-suffix handling, and explicit class-sensitive exceptions. Static
  results report safe category/name/selectors and explicit unclassified
  weight-looking inputs; unknown non-weight custom fields remain outside
  claims. Live analysis resolves one selected ready instance, reads
  `object_info` once, then makes one existing bounded `models(category)` read
  for each distinct recognized category. Safe relative names compare
  case-insensitively while exact display spelling remains visible. Missing,
  ambiguous, unclassified, or missing-node truth blocks `execution_ready`.
  No host paths, URLs, install actions, hashes, loadability/qualification
  claims, weights, model loads, service, process, dependency, port, GPU work,
  or UI were added. The focused API/runtime gate passes 83 tests plus targeted
  Ruff;
- the useful `routers/comfy.py` live node-search subset is now bound through
  the existing authenticated `comfy.manage` action. It reads exactly one
  explicitly named ready instance's bounded `object_info`, sorts deterministic
  exact/fuzzy matches before limiting, and optionally projects bounded path-
  safe recognized schema. It adds no start, stats/model scan, prompt, queue,
  artifact, H2, listener, process, dependency, or framework behavior; the rest
  of that donor router remains unresolved;
- the same donor router's image-upload behavior and the private proxy are now
  narrowed into CAS-native PNG workflow inputs without restoring either
  filesystem API. Optional `input_artifacts` records are path-free, bounded by
  the workflow node ceiling, canonically ordered, and restricted to exact
  `LoadImage.image` selectors whose graph value already equals the supplied
  immutable product artifact ID. Duplicate/conflicting selectors, missing or
  different nodes/inputs, caller filenames/subfolders/paths, URLs, base64,
  masks, audio/video, and unknown fields fail before effects. AR verifies the
  pinned CAS manifest, complete hash and size, `image/png` media type, bounded
  PNG structure, live instance generation, and graph target. Pins are created
  before atomic streaming into one digest-named, operation-owned subdirectory
  under the selected supervisor's exact real input root. Request identity,
  durable provenance, and terminal receipts retain ordered artifact/selectors,
  never private paths. Exact replay neither stages nor submits twice. Definite
  rejection cleans only the operation-owned files and pins; ambiguous submit
  retains them. Completion, failure, cancellation, generation change, and
  restart reuse the existing durable terminal-cleanup transition, with
  idempotent exact removal after terminal truth. Shared/CAS bytes are never
  deleted, and no parallel lifecycle authority, service, port, dependency,
  model/GPU work, or UI was added;
- the useful installed-model search subset of `routers/registry.py` is likewise
  bound through `comfy.manage`. One exact ready instance and safe relative
  folder cause one bounded `/models/<folder>` read. Safe relative names sort
  before limiting with honest counts; no host path, size, hash, compatibility,
  qualification, loadability, readiness, stats/node scan, process, artifact,
  H2, or new framework is claimed. The rest of that router remains unresolved;
- the donor `output_meta.py` and `routers/outputs.py` organization subset is
  now production-composed as principal-derived artifact curation on the
  singular CAS: bounded full desired tags, collections, notes, and real
  indefinite opaque per-artifact pins; exact revision/change-token checks;
  all-or-none batches; bounded replay receipts with durable request-hash
  tombstones; indexed caller-only pages and collection counts; and no changes
  to immutable manifests, artifact inventory, bytes, or `product.state`.
  Two more exact subsets of `routers/outputs.py` are now adapted at existing
  generic Omni CAS boundary: byte-bounded WAV output is parsed in memory before
  import, and its finite duration, channels, sample rate, and sample width are
  derived into immutable metadata. A malformed or unsupported WAVE header
  leaves no output artifact/reference. At the Comfy CAS boundary, fixed
  33-byte header and 12-byte tail captures from the authoritative stream verify
  PNG signature plus IHDR fields and CRC. AR then walks and hash-reads every
  chunk in the receipt-bound staged file, requires a parsed zero-length IEND at
  the exact file boundary, and compares the same bytes' full size and SHA-256
  to the stream receipt before import. Dimensions, channels, explicit
  alpha-channel presence, and color type are immutable facts. The at-most-256
  output batch is aggregate-byte-bounded and fully staged and structurally
  validated before publication; atomic created/existing truth plus expected
  size and SHA-256 bind each stream receipt to its CAS import. Duplicate bytes
  reuse verified content while each bounded output receipt retains index,
  descriptor, and reference identity. Definite publication/core-save failure
  removes only state created by that attempt. Exact save replay/read preserves
  a completion after response loss, ambiguous outcomes retain outputs, and H2
  release follows durable core completion. Interrupted release/save cleanup is
  retried by terminal refresh and resource reconciliation with one deterministic
  command until known/released truth is durable. Within fixed encoded-byte and
  4,096-chunk scan budgets over each receipt-bound staged PNG, AR recognizes at
  most one Comfy `prompt` and one
  `workflow` `tEXt`, `zTXt`, or `iTXt` chunk, validates recognized-chunk CRC and
  supported encoding/compression, and admits only duplicate-key-free finite
  UTF-8 JSON capped at 8 MiB, depth 64, and 250,000 items. A token-content-free
  lexical pass enforces depth/item ceilings before `json.loads`, and the
  post-parse walker checks its remaining budget before enqueueing children.
  Immutable metadata retains only presence/validity, canonical JSON SHA-256
  and byte size, item count, and maximum depth. Raw or parsed embedded JSON is not separately copied
  into metadata, receipt data, or logs; its source bytes remain only inside the
  immutable PNG artifact. The operation-relative receipt separately reports
  whether the embedded `prompt` identity matches the submitted API workflow.
  This does not
  decode IDAT or infer `tRNS` transparency. Filesystem probing, path metadata,
  extracted raw or parsed embedded-metadata delivery, remaining non-WAV/non-PNG
  probes, thumbnails, downloads, preview delivery, output deletion, reconciliation,
  and the rest of the donor router are still
  unresolved, so the exact two-file disposition remains
  `adapted_partial` rather than claiming whole-file parity;
- VME generated/mix and zero- or multi-clip `audio_track` beat-source
  resolution, remaining effect/background beat targets, donor
  cache/singleflight/global-stat behavior, advanced AI
  media/model workflows, provider controls, TTS/Omni timeline tools, and
  specialist orchestration. Three `bridge_beats.py` subsets are now
  production-bound: deterministic envelopes for numeric `manual_bpm` and exact
  CAS-attached analyzed events compile transform/text/opacity plus eight
  expression-safe effects: brightness-contrast, exposure, saturation,
  hue-shift, strobe, vignette strength, canonical vignette radius, and
  canonical light flash. `strobe.strength` uses the donor's fixed capped
  beat-flash expression, repeated bindings combine once, and `club_flash` is
  the tenth preset composed entirely from qualified targets. `club_strobe`
  remains unavailable because its `rgb_jitter` target is not qualified.
  `vignette.strength` uses the donor's fixed dark/forward centered expression,
  exact 0.025 enable threshold, and combines repeated bindings once. The same
  fixed expression now accepts donor-proven `vignette.radius` only with its
  canonical base 0, amount 1, 0..2 bounds, override mixing, and response
  intensity 1. Canonical `light_flash.strength` is the eighth qualified effect:
  base 0, amount 1, min 0, max 1.5, override mixing, response intensity 1, and
  at most one applicable binding per target clip. Its compiler-owned fixed
  white filter emits brightness `0.450*value` only when its identical value/
  envelope exceeds 0.025. Every generalized radius form, noncanonical or
  repeated light-flash binding, color/black/invert/cyclic light-flash mode, and
  `drop_flash` remain closed. The
  second bound subset is artifact-native fixed-frequency-focus `audio_clip`
  onset analysis through `vme.beats`. The latter accepts exactly `full`, `low`,
  `mid`, or `high`; maps them privately to no filter, `lowpass=f=220`,
  `highpass=f=200,lowpass=f=2500`, or `highpass=f=2500`, respectively; and
  preserves the donor's linear half-frame `rolling_mapmul_rms_v1` semantic
  under AR-owned CAS, exact outer H2, fixed-argv contained FFmpeg, durable
  operation, cancellation, recovery, and shutdown authorities. Frequency focus
  is part of the immutable plan/idempotency identity and the beat-map, receipt,
  and public result, while raw filter grammar stays private. Its 360-second
  whole-operation deadline bounds source verification, decode, analysis,
  persistence, and cleanup; caller deadlines can only shorten it. Internal
  fencing evidence is exact while every remote projection and CAS receipt
  redacts the mutation-authorizing token. Restart
  cleanup is derived from exact terminal operation documents and never performs
  a broad prefix deletion. It explicitly rejects input beyond the requested
  duration instead of silently returning a truncated window. The third bound
  subset attaches an explicit beat-map/receipt pair to a timeline-level
  `audio_clip` or single-concrete-clip `audio_track` selector. Project
  persistence retains both CAS products, render analysis and execution verify
  the complete current source/map/receipt lineage, and the pure compiler emits
  envelopes from no more than 48 exact selected events per target clip. Missing,
  filtered-empty, truncated, stale, or mismatched maps fail closed; no silent
  zero response or estimated-BPM grid is substituted. Map and receipt IDs are
  immutable render dependencies and output/receipt parents, never positional
  FFmpeg inputs. The whole donor
  file disposition correctly remains `adapted_partial`. The bounded SRT/cue
  projection subset is likewise production-bound as ordinary text clips while
  the much broader `bridge.py` remains `adapted_partial`. The core
  `vme.transcription` boundary now composes verified timing artifacts from the
  shared `tts.transcribe` authority into that cue path; it remains honestly
  unavailable until the singular `tts.whisper` model/runtime pack qualifies.
  Arbitrary subtitle sidecar attachment is not claimed. A separate bounded
  `bridge_project.py`/`bridge_tools.py` subset now binds the static `pixelate`
  effect through the existing compiler. It clamps strength to 0..2,
  `pixel_size` to 1..128, and mix to 0..1; permits only `avg`, `min`, or `max`
  with `avg` fallback; preserves the donor's exact
  `1 + round((pixel_size - 1) * strength * mix)` effective size; and is inert
  at strength at or below 0.001 or effective size at or below 1. It adds no
  beat-reactive target, keyframe, caller expression, renderer process, or
  broader effect parity. The adjacent static `posterize` subset is likewise
  bound through that compiler for ordered track-before-clip filters. Strength
  clamps to 0..2 and mix to 0..1, with either value at or below 0.001 inert;
  levels, steps, and seed retain donor defaults and bounds, and the effective
  codebook remains exactly
  `max(2, min(256, round(256 - (256 - requested) * strength * mix)))`. Only
  color and luma modes are recognized, invalid modes fall back to color, and
  luma emits fixed `hue=s=0` before fixed `elbg` grammar. It adds no beat
  target, keyframe, caller expression, renderer process, or broader parity. A
  third adjacent subset binds ordered static `edge_detect`. Strength clamps to
  0..2 and is inert at or below 0.01. Omitted low/high thresholds retain the
  donor's strength-derived runtime defaults; explicit values clamp to
  0.01..0.5 and 0.05..1.0, with high raised to low when necessary. Only wires,
  color, and canny are recognized, invalid modes fall back to wires, and color
  maps to fixed `colormix`. Mix clamps to 0..1 and below 0.999 appends the exact
  bounded donor post-edge `eq` adjustment. No caller threshold, mode, mix, beat,
  keyframe, or expression enters filter grammar. A fourth adjacent subset binds
  ordered static `emboss`. Strength clamps to 0..2 and is inert at or below
  0.01. Low/high default to 0.08/0.36, clamp to 0.01..0.5/0.05..1, and high is
  raised to low. Modes are wires, color, or canny with color fallback and fixed
  `colormix`. Contrast defaults to 1.12 and clamps to 0.1..3; mix defaults to 1
  and clamps to 0..1; the fixed post-edge contrast is
  `contrast * max(0.1, mix)`. This is the donor's edge-plus-contrast meaning,
  not directional-convolution emboss; caller expressions, beat, keyframes, and
  dynamics remain excluded. A fifth adjacent subset binds ordered static
  `lens_distortion`. Strength clamps to 0..2 and is inert at or
  below 0.001. Distortion defaults to 0.25 and clamps to 0..1; edge stretch
  defaults to 0 and clamps to -1..1; each is multiplied by strength, and the
  filter is inert when both effective values remain within 0.001. Only barrel
  and pincushion are recognized, invalid modes fall back to barrel, and their
  fixed signs feed the donor's exact 0.65/0.35 factors with -1..1 coefficient
  clamps. Centers default to 0.5 and clamp to 0..1. Emission fixes bilinear
  interpolation and `black@0` fill; caller interpolation, fill, preset,
  beat/keyframe, and expression fields never enter grammar. A sixth adjacent
  subset binds ordered static `mirror`. Strength clamps to 0..2 and is inert at
  or below 0.001; above that threshold it only gates emission and never changes
  geometry. Split center defaults to 0.5 and clamps to 0..1. Horizontal,
  vertical, and quadrant are the only modes, with horizontal fallback. The
  compiler preserves fixed RGBA per-channel GEQ sampling, including alpha, by
  mirroring X, Y, or both axes around the split center. Caller coordinate or
  channel expressions, presets, beat targets, and keyframes never enter the
  grammar. A seventh adjacent subset binds ordered static `glow`. Strength
  clamps to 0..2 and is inert at or below 0.001. Radius defaults to 10, clamps
  to 0..32, and strength-scales into fixed two-step blur. Intensity defaults to
  0.65, clamps to 0..2, and emits fixed bounded brightness/contrast/saturation.
  Color mix defaults to 0, clamps to 0..1, accepts exact `#RRGGBB` only with
  white fallback, and emits donor-exact HSL colorize grammar. Each effective
  gate may remain independently inert; caller enable/expression/keyframe/beat/
  preset fields never enter grammar. The already-bound static `grain` branch
  now retains the remaining donor fine controls: missing/invalid noise defaults
  from bounded strength while explicit noise can emit at strength zero; noise
  rounds before bounded blend opacity scales and rounds it again; temporal and
  uniform use fixed thresholded t-then-u flags with uniform fallback; positive
  bounded seed alone enters fixed noise grammar. Caller flags, enable
  expressions, beat/keyframe fields, and presets remain excluded. The existing
  static `sharpen` branch now retains donor kernel, chroma, and threshold
  controls. Omitted sharpness uses bounded strength; present invalid/nonfinite
  sharpness defaults to 1. Kernel clamp/rounding yields odd 3..11. Threshold
  above 0.001 applies the donor's fixed sharpness/chroma attenuation before
  three-decimal `unsharp`; strength zero remains active. Dynamic/keyframe/beat/
  caller grammar stays excluded. The existing static `cinematic` branch now
  uses donor grade formulas for omitted contrast/saturation/brightness, declared
  constants for present invalid/nonfinite values, and unscaled valid overrides.
  Strength zero emits neutral fixed grade grammar. The `.62` production look
  reaches compilation as `eq=contrast=1.099:saturation=0.913:brightness=-0.015`.
  Film-warm/cool and dynamic/keyframe/beat/caller grammar remain
  excluded. The existing static `scanlines` branch now retains donor spacing,
  opacity, thickness, scrolling, flicker, and RGB-split controls. Strength only
  supplies the omitted/invalid opacity default, so explicit opacity may emit at
  strength zero; zero opacity is inert. Fixed scrolling/flicker grammar and the
  same optional enable on drawgrid/RGBA rgbashift exclude caller, beat,
  keyframe, preset, and enable expressions. The existing static `blur` branch
  now retains donor radius scaling/rounding, pass bounds, and box, Gaussian,
  and directional modes. Zoom and radial remain explicitly donor aliases to
  the same `dblur` grammar: centered values retain the bounded angle, while
  center offsets beyond 0.001 derive a normalized angle. Zero effective radius
  is inert. Caller/beat/keyframe/preset/enable grammar, separate `zoom_blur`,
  and claims of genuine radial/zoom kernels remain excluded. The existing
  static `vignette` branch now retains donor dark/spotlight/light modes,
  strength/intensity default-angle formulas, explicit-angle semantics, centers,
  and independent color mix. Light maps to backward; dark/spotlight map to
  forward. Strength zero may emit only exact-hex/black-fallback HSL colorize;
  both inactive gates emit nothing. Caller/beat/keyframe/preset/enable grammar
  remains excluded, and the qualified manual-beat vignette path is unchanged.
  The existing static `saturate` branch now distinguishes omitted saturation's
  bounded `1 + strength` formula from the declared constant 2 fallback for a
  present invalid/nonfinite field. Valid values clamp to 0..4 unscaled, and
  strength zero remains active under fixed three-decimal grammar. Caller/beat/
  keyframe/preset/enable grammar stays excluded; the qualified manual-beat
  saturation path is unchanged. The existing static `temperature` branch now
  emits the donor's fixed three-decimal four-channel color balance. Omitted
  shift derives from bounded `strength - 1`; a present invalid/nonfinite shift
  and invalid/nonfinite tint each use declared zero, while valid -1..1 values
  stay unscaled. Strength zero therefore remains active. Caller dynamics stay
  excluded and existing manual-beat paths are unchanged. The static
  `brightness_contrast` branch now distinguishes omitted strength-derived
  formulas from present-invalid defaults 0/1 and unscaled valid brightness
  -0.6..0.6 / contrast 0.1..3 overrides. Strength zero remains active under
  fixed three-decimal grammar. Its separately qualified manual-beat path is
  unchanged. The bounded static `chromatic_aberration` branch now preserves
  donor offset/strength rounding, angle and per-channel scales, wrap/smear
  edges, fixed integer RGBA `rgbashift`, and optional compiler-owned jitter
  gating. Zero effective shift is inert. Donor GEQ keyframes, beat fields,
  caller expressions, and presets remain excluded. The bounded static `matte`
  branch now preserves donor strength-derived omitted
  contrast/saturation/brightness formulas, distinct declared constants for
  present invalid/nonfinite fields, unscaled valid overrides, and fixed
  three-decimal `eq` grammar. Strength zero remains active and neutral. Named
  preset values are only a test vector; film-warm/cool, dynamic, keyframe,
  beat, preset-registry, and caller grammar remain excluded. The Linux optional-
  dependency ledger proves the 36 NumPy/SFX recipes share the exact media
  graph and exposes separate non-installable MIDI-Python, FluidSynth,
  SoundFont, and shared Whisper gates; it does not upgrade any other unbound
  donor behavior;
- VME reliability, discovery, project/render details, and generated contracts
  not yet proven equivalent to AR replacements;
- TTS and Omni dependency/model install evidence that still must become exact
  per-engine locks flattened into the one shared Python. The shared acquisition
  and managed-view machinery exists, but it intentionally has no real creative
  pack to acquire until those locks are reviewed. The new strict Omni/Comfy
  inventory binds all locally provable source pins, retained payload hashes,
  twelve engine/variant families, ACE-Step/Audio Lab registries, and explicit
  dependency/file/license/SBOM blockers. It authors zero installable locks and
  keeps the donor installer group `installer_evidence_only`.

The broad TTS runtime group remains `adapted_partial`, but its disposition now
names bounded production-composed subsets explicitly. First, public synthesis dry
run and the live private engine share one AR-owned, side-effect-free model-aware
text planner, including VibeVoice/Dia/VoxCPM2 prefix semantics; the plan works
with the gateway stopped and starts no process. Second, submitted and recovery
attempts own fenced logical activity leases, and reusable worker
PID-incarnation assignments are retained without falsely assigning the shared
worker process to one job. These close bounded high-value gaps without claiming
all engines, routes, dependencies, installers, or models.

The same gateway-independent catalog is now version `1.5.0` and preserves 46
safe public fields, ten safe donor text examples, five validated default voice
identifiers, and nine editable audio-profile defaults plus read-only
`sample_rate` for every engine.
The complete donor-exact profile table has one AR-owned authority shared by the
public planner and private engine compatibility export. Bark-private
`history_reset_every`, donor free-form notes, and all path/raw/private fields
remain excluded publicly; the metadata does not imply installation, loading,
readiness, or automatic voice choice.

The donor's useful named-output grouping is now bound without exposing its raw
`save_path`. Optional bounded `project_name` and `output_stem` components are
validated by the shared static/live authority before reservation or private
submission, then resolved with explicit containment only beneath the private
`PROJECTS_OUTPUT` root. Dry-run touches no filesystem and reports only logical
names. AR operations and CAS artifacts remain authoritative; this directory is
only a donor-compatible grouping/view. `output_stem` requires `project_name`,
omission preserves temporary jobs, and ordered VibeVoice CAS references fail
closed with project assignment so their proven `JOBS_DIR` staging/recovery
contract is unchanged.

A later bounded VibeVoice subset is now production-composed without reviving
the donor path transport. The existing `tts.synthesize` authority accepts one
to four ordered CAS artifact identities, including repeated slots, requires
explicit consent, and streams only verified WAV/FLAC through one private
job-owned multipart seam. Durable public state contains descriptors and hashes,
not paths or audio. Worker preparation/cache, recovery validation, exact pin
ownership, H2 release, and deletion are bounded. Malformed successful replies
remain indeterminate; a lost committed 202 is intentionally not retried and is
the explicit residual rather than an invented non-atomic registry.

The three archived TTS regression files now have narrower, independently
verified dispositions. AR-owned tests execute only the live unified TTS code:
recorded subtitle sidecars remain confined to one job directory; VibeVoice,
Dia, and VoxCPM2 keep their required speaker or voice-design prefixes across
bounded chunks; and intentional TTS shutdown stops heartbeat supervision before
one graceful private-gateway request, with repeat stops remaining idempotent.
The donor bridge and donor tests are neither imported nor executed, and these
regressions do not upgrade the broader TTS runtime disposition.

The retained TTS installer now also has a strict, non-executable dependency
lock-status projection at `config/product/tts-engine-lock-status.json`. It
accounts for all 19 synthesis engines and the separate Whisper auxiliary,
including every locally retained full source commit, exact donor dependency
pin, unresolved range/bare requirement, and remote file selector. The shared
portion is composed through the existing graph: amended `python.media-core`,
new `python.service-core`, and new `python.speech-transcription` exact roots are
all constrained by the already qualified direct-CPython 3.14.7 foundation.
There is no TTS engine component pack: all 20 entries explicitly retain
missing-hash, missing-size, license, SBOM, runtime-qualification, and pack-lock
blockers. No donor override directory or venv was transferred.

## Safety and architecture

The ledger cannot enable production imports, donor execution, or installer
execution. `adapted_bound` and `superseded_by_unified_ar` are the only states
that may declare production enablement, and both require named AR-owned paths.
Every unresolved status must declare `production_enabled: false`.

The ledger is exposed through AR self-awareness and the authenticated
`implementation.read` action `donor_feature_dispositions`. It therefore gives
the master orchestrator and remote operators the same bounded truth without a
second daemon, Python, environment, or port.

## Verification

- seven static Omni/Comfy lock-inventory tests bind exact files, source pins,
  all twelve engine families, ACE-Step/Audio Lab registries, dependency-range
  mismatches, and fail-closed planning without executing donor code;
- nineteen AR-owned reusable Comfy workflow catalog/recovery tests passed
  without Comfy, network, model load, GPU or donor execution;
- the CAS-native Comfy PNG-input acceptance gates passed 27 API tests and 52
  workflow-runtime tests. The non-launch supervisor slice passed 2 tests, with
  1 Windows host-symlink-privilege skip and 4 unrelated deselections. Targeted
  Ruff passed; no Comfy process, model, GPU, network, or donor execution ran;
- the Audio Lab ranked application slice passed all 27 Omni application-service
  tests; the exact typed-state/session-ownership/private-worker slice passed 3
  tests, covering bounded contention, load/unload/invoke serialization, exact
  abort during a ranked call, and release after errors/cancellation. Targeted
  Ruff passed. The private tests used only the bounded fake
  worker fixture; no donor gateway, model, GPU, download, or network service was
  used;
- seven AR-owned TTS regression tests passed;
- twenty-five AR-owned static TTS planning cases passed, including fixed
  planning/execution limits and path-like voice rejection;
- the TTS dependency tranche adds schema, exact-lock-hash, catalog/group,
  deterministic no-effect planning, evidence, spoof-rejection, and ledger
  coverage for 19 synthesis engines plus Whisper;
- ten disposition-ledger tests passed;
- Ruff passed all affected Python files.

Superseding direct-port verification on 2026-08-31 passed 167 bounded tests
covering generated API truth, live Comfy node/model searches, TTS static and
private-compatibility profile authority, the VME manual-BPM compiler, and both
donor ledgers. Only the intentional native FFmpeg render was deselected;
targeted Ruff passed. This used no Comfy process, model, GPU, network, or donor
execution.

No UI, model load, model download, GPU execution, donor process, gateway
request, environment, or public listener was added by the static-planning
slice.

## Qualified VME transparent key-color tranche

The VME render group now also binds one deliberately narrow donor `key_color`
subset through the existing production compiler. Static track/clip ordering is
preserved, but a key must be the final enabled effect so alpha is not silently
discarded. Only transparent mode, exact `#RRGGBB` color (default `#00ff00`),
normal blend, cut endpoints, transition-free participation, canonical finite
strength 1, and absent/zero spill suppression qualify. Similarity defaults to
0.25 and clamps to 0.01..1; blend defaults to 0.05 and clamps to 0..1. The
compiler emits only fixed `format=rgba,colorkey=0xRRGGBB:S:B` grammar.

Matte, inverse/invert modes, spill processing, later effects, keyframes, beat
expressions, caller fields, and other composition paths remain preserved but
unbound. A tiny two-layer CPU render proves keyed green reveals the background
while a non-key foreground control remains visible. This adds no renderer,
framework, route, process, service, dependency, GPU/model work, port, or UI.

The saved-voice transcription subset is now production-composed through the
existing `tts.manage` authority. A safe filename segment and canonical Whisper
controls are validated before durable reservation; AR calls only the retained
fixed private route, fences exact replay and ambiguous outcomes, and returns a
sanitized path-free projection. This reuses the existing optional Whisper
worker/model qualification and adds no capability, listener, worker, queue,
dependency, public port, or UI. The broad TTS runtime group remains
`adapted_partial` because this does not qualify every engine, route, model, or
installer.

## 2026-08-31 behavioral preservation verification

The singular archive/disposition boundary now also covers the complete TTS
skill package, all six Omni skill packages, and all nine authoritative Linux
VME role prompts. All 37 files are byte-identical to the donor sources and have
exactly one `preserved_unbound` disposition. Both machine policies explicitly
deny skill import, helper execution, prompt activation, and production routing.

The focused archive/disposition selection passed 27 tests; the exact
self-awareness integration test passed separately; targeted Ruff passed. No
donor helper, process, browser, model, GPU workload, listener, installer, or UI
was started.
